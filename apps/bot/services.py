from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from string import Formatter

from asgiref.sync import async_to_sync
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.accounts.models import User
from apps.accounts.services import ensure_partner_access
from apps.audit.emitters import emit_content_fallback
from apps.audit.services import record_audit_event
from apps.bot.content import SYSTEM_TEMPLATE_DEFINITION_BY_KEY, SYSTEM_TEMPLATE_DEFINITIONS
from apps.bot.models import (
    DEFAULT_TEMPLATE_LANGUAGE,
    SUPPORTED_TEMPLATE_LANGUAGES,
    BotInstance,
    BotTemplateContentType,
    PartnerBotMenu,
    PartnerMiniAppSettings,
    PartnerTelegramContact,
    PartnerTelegramContactLink,
    PartnerTemplateOverride,
    SystemTemplate,
)
from apps.bot.telegram import fetch_bot_identity
from apps.bot.token_validation import validate_bot_token_format
from apps.clients.models import TelegramIdentity
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.partners.models import Partner
from apps.schedule.selectors import partner_has_several_masters
from core.security.crypto import decrypt_text, encrypt_text
from core.security.fingerprints import token_fingerprint
from core.security.masking import mask_sensitive_text, mask_token

MASTER_CONTACT_LINK_PREFIX = "admin"
MASTER_CONTACT_LINK_TTL = timedelta(hours=24)
MASTER_CONTACT_SIGNATURE_LENGTH = 16


@dataclass(frozen=True, slots=True)
class RenderedTemplate:
    """Resolved bot content and metadata useful for previews/debugging."""

    key: str
    language: str
    body: str
    source: str


@dataclass(frozen=True, slots=True)
class MasterContactLink:
    """Signed Telegram deep link for binding the partner owner/master contact."""

    url: str
    start_payload: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class StartCommandResult:
    """Result of processing a Telegram /start command in partner context."""

    text: str
    telegram_identity: TelegramIdentity
    client_profile_id: str = ""
    client_language: str = ""
    master_contact_id: str = ""
    master_contact_bound: bool = False
    # A team invitation was opened: the member's id, or empty with ``team_invite_failed``.
    team_member_id: str = ""
    team_invite_failed: bool = False


def set_bot_token(*, actor: User, partner: Partner, raw_token: str) -> BotInstance:
    """Create or update a partner bot token with encryption and duplicate safety."""

    ensure_partner_access(actor, partner)
    token = validate_bot_token_for_partner(partner=partner, raw_token=raw_token)
    fingerprint = token_fingerprint(token)

    encrypted = encrypt_text(token)
    with transaction.atomic():
        bot_instance, _created = BotInstance.objects.select_for_update().get_or_create(
            partner=partner,
            defaults={"status": BotInstance.Status.PAUSED},
        )
        token_changed = bot_instance.token_fingerprint != fingerprint
        bot_instance.encrypted_token = encrypted.ciphertext
        bot_instance.token_key_id = encrypted.key_id
        bot_instance.token_fingerprint = fingerprint
        bot_instance.token_masked = mask_token(token)
        bot_instance.last_error_code = ""
        bot_instance.last_error_message_masked = ""
        if token_changed:
            bot_instance.telegram_bot_id = None
            bot_instance.telegram_username = ""
            bot_instance.last_checked_at = None
        if bot_instance.status == BotInstance.Status.ERROR:
            bot_instance.status = BotInstance.Status.PAUSED
        elif token_changed and bot_instance.status != BotInstance.Status.SUSPENDED:
            bot_instance.status = BotInstance.Status.PAUSED
        bot_instance.save()
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="bot.token_updated",
            target=bot_instance,
            message="Telegram bot token updated.",
            payload={
                "token_changed": token_changed,
                "status": bot_instance.status,
            },
        )

    return bot_instance


def validate_bot_token_for_partner(*, partner: Partner, raw_token: str) -> str:
    """Validate a token before persistence without exposing another tenant's data."""

    token = validate_bot_token_format(raw_token)
    fingerprint = token_fingerprint(token)
    duplicate = (
        BotInstance.objects.filter(token_fingerprint=fingerprint).exclude(partner=partner).exists()
    )
    if duplicate:
        raise ValidationError({"token": "This Telegram bot token is already used."})
    return token


def handle_start_command(
    *,
    partner: Partner,
    telegram_user_id: int,
    username: str = "",
    first_name: str = "",
    last_name: str = "",
    is_premium: bool = False,
    language_code: str = "",
    start_payload: str = "",
) -> StartCommandResult:
    """Process Telegram `/start` while preserving trusted partner context."""

    identity = upsert_telegram_identity(
        telegram_user_id=telegram_user_id,
        username=username,
        first_name=first_name,
        last_name=last_name,
        is_premium=is_premium,
        language_code=language_code,
    )
    if start_payload.startswith(f"{MASTER_CONTACT_LINK_PREFIX}_"):
        contact = bind_master_contact_from_start_payload(
            partner=partner,
            start_payload=start_payload,
            telegram_identity=identity,
        )
        text = render_content_template(
            partner=partner,
            key="admin.master_contact_linked",
            language=partner.default_language,
        ).body
        return StartCommandResult(
            text=text,
            telegram_identity=identity,
            master_contact_id=str(contact.id),
            master_contact_bound=True,
        )

    from apps.team.services import TEAM_INVITE_PREFIX, accept_team_invite

    if start_payload.startswith(f"{TEAM_INVITE_PREFIX}_"):
        try:
            member = accept_team_invite(
                partner=partner, start_payload=start_payload, telegram_identity=identity
            )
        except ValidationError:
            text = render_content_template(
                partner=partner, key="team.invite_invalid", language=partner.default_language
            ).body
            return StartCommandResult(
                text=text, telegram_identity=identity, team_invite_failed=True
            )
        text = render_content_template(
            partner=partner,
            key="team.joined",
            language=partner.default_language,
            context={"partner_name": partner.name, "role_name": member.role.name},
        ).body
        return StartCommandResult(
            text=text, telegram_identity=identity, team_member_id=str(member.id)
        )

    profile = resolve_client_profile_for_telegram_identity(
        partner=partner,
        telegram_identity=identity,
    )
    text = render_content_template(
        partner=partner,
        key="start.welcome",
        language=profile.language,
        context={"partner_name": partner.name},
    ).body
    missing_fields = _missing_required_profile_fields(partner=partner, profile=profile)
    if missing_fields:
        incomplete = render_content_template(
            partner=partner,
            key="start.profile_incomplete",
            language=profile.language,
            context={"missing_fields": missing_fields},
        ).body
        text = f"{text}\n\n{incomplete}"
    return StartCommandResult(
        text=text,
        telegram_identity=identity,
        client_profile_id=str(profile.id),
        client_language=profile.language,
    )


REQUIRED_PHONE_FIELD_LABELS = {
    "uk": "номер телефону",
    "ru": "номер телефона",
    "en": "phone number",
}


def _missing_required_profile_fields(*, partner: Partner, profile) -> str:
    """Return a localized list of profile fields the partner requires for booking."""

    from apps.appointments.client_booking import missing_booking_profile_fields

    if not missing_booking_profile_fields(partner=partner, client_profile=profile):
        return ""
    return REQUIRED_PHONE_FIELD_LABELS.get(profile.language, REQUIRED_PHONE_FIELD_LABELS["uk"])


def resolve_client_profile_from_telegram_user(
    *,
    partner: Partner,
    telegram_user_id: int,
    username: str = "",
    first_name: str = "",
    last_name: str = "",
    is_premium: bool = False,
    language_code: str = "",
):
    """Resolve global Telegram identity and partner-scoped client profile."""

    identity = upsert_telegram_identity(
        telegram_user_id=telegram_user_id,
        username=username,
        first_name=first_name,
        last_name=last_name,
        is_premium=is_premium,
        language_code=language_code,
    )
    profile = resolve_client_profile_for_telegram_identity(
        partner=partner,
        telegram_identity=identity,
    )
    return identity, profile


def render_invalid_master_contact_link_message(*, partner: Partner) -> str:
    """Return localized text for an invalid/expired admin Telegram link."""

    return render_content_template(
        partner=partner,
        key="admin.master_contact_link_invalid",
        language=partner.default_language,
    ).body


def create_master_contact_link(
    *,
    actor: User,
    partner: Partner,
    now=None,
) -> MasterContactLink:
    """Create a short-lived signed deep link for binding master Telegram delivery.

    Telegram start payloads are intentionally short. We therefore keep only a
    signed nonce in the bot link and store the nonce fingerprint server-side.
    """

    ensure_partner_access(actor, partner)
    bot_instance = BotInstance.objects.filter(partner=partner).first()
    if bot_instance is None or not bot_instance.telegram_username:
        raise ValidationError(
            {"bot": "Bot connection must be checked before creating a Telegram contact link."}
        )

    current_time = now or timezone.now()
    nonce = secrets.token_urlsafe(16)
    signature = _master_contact_nonce_signature(nonce)
    start_payload = f"{MASTER_CONTACT_LINK_PREFIX}_{nonce}_{signature}"
    expires_at = current_time + MASTER_CONTACT_LINK_TTL
    with transaction.atomic():
        PartnerTelegramContactLink.objects.create(
            partner=partner,
            user=actor,
            nonce_fingerprint=_master_contact_nonce_fingerprint(nonce),
            expires_at=expires_at,
        )
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="bot.master_contact_link_created",
            target=bot_instance,
            message="Master Telegram connection link created.",
            payload={"expires_at": expires_at.isoformat()},
        )
    username = bot_instance.telegram_username.lstrip("@")
    return MasterContactLink(
        url=f"https://t.me/{username}?start={start_payload}",
        start_payload=start_payload,
        expires_at=expires_at,
    )


def bind_master_contact_from_start_payload(
    *,
    partner: Partner,
    start_payload: str,
    telegram_identity: TelegramIdentity,
    now=None,
) -> PartnerTelegramContact:
    """Bind a Telegram identity as a partner master contact from a signed payload."""

    current_time = now or timezone.now()
    nonce = _nonce_from_master_contact_payload(start_payload)
    with transaction.atomic():
        try:
            link = (
                PartnerTelegramContactLink.objects.select_for_update()
                .select_related("partner", "user")
                .get(
                    partner=partner,
                    nonce_fingerprint=_master_contact_nonce_fingerprint(nonce),
                )
            )
        except PartnerTelegramContactLink.DoesNotExist as exc:
            raise ValidationError(
                {"start_payload": "Telegram contact link was not found."}
            ) from exc
        if link.consumed_at is not None:
            raise ValidationError({"start_payload": "This Telegram contact link was already used."})
        if link.expires_at <= current_time:
            raise ValidationError({"start_payload": "This Telegram contact link has expired."})

        has_active_primary = PartnerTelegramContact.objects.filter(
            partner=partner,
            is_active=True,
            is_primary=True,
        ).exists()
        contact, created = PartnerTelegramContact.objects.select_for_update().get_or_create(
            partner=partner,
            telegram_identity=telegram_identity,
            defaults={
                "user": link.user,
                "role": PartnerTelegramContact.Role.OWNER_MASTER,
                "is_primary": not has_active_primary,
                "is_active": True,
                "linked_at": current_time,
            },
        )
        update_fields: list[str] = []
        if not created:
            if contact.user_id != link.user_id:
                contact.user = link.user
                update_fields.append("user")
            if not contact.is_active:
                contact.is_active = True
                update_fields.append("is_active")
            if not has_active_primary:
                contact.is_primary = True
                update_fields.append("is_primary")
            contact.linked_at = current_time
            update_fields.append("linked_at")
            if contact.last_delivery_failure_code or contact.last_delivery_failure_at:
                contact.last_delivery_failure_code = ""
                contact.last_delivery_failure_at = None
                update_fields.extend(["last_delivery_failure_code", "last_delivery_failure_at"])
            if update_fields:
                update_fields.append("updated_at")
                contact.save(update_fields=update_fields)

        link.consumed_at = current_time
        link.save(update_fields=["consumed_at", "updated_at"])
        return contact


def update_master_contact(
    *,
    actor: User,
    contact: PartnerTelegramContact,
    role: str,
    is_primary: bool,
    is_active: bool,
) -> PartnerTelegramContact:
    """Change a master contact's role, primary flag, or active state.

    Making a contact the active primary one moves the flag from the previous
    primary contact, so master notifications always have at most one recipient.
    """

    ensure_partner_access(actor, contact.partner)
    if role not in PartnerTelegramContact.Role.values:
        raise ValidationError({"role": "Unknown contact role."})
    with transaction.atomic():
        locked = PartnerTelegramContact.objects.select_for_update().get(id=contact.id)
        before = {
            "role": locked.role,
            "is_primary": locked.is_primary,
            "is_active": locked.is_active,
        }
        if is_primary and is_active:
            PartnerTelegramContact.objects.filter(
                partner=locked.partner,
                is_primary=True,
                is_active=True,
            ).exclude(id=locked.id).update(is_primary=False, updated_at=timezone.now())
        locked.role = role
        locked.is_primary = bool(is_primary)
        locked.is_active = bool(is_active)
        after = {
            "role": locked.role,
            "is_primary": locked.is_primary,
            "is_active": locked.is_active,
        }
        if after == before:
            return locked
        locked.save(update_fields=["role", "is_primary", "is_active", "updated_at"])
        record_audit_event(
            partner=locked.partner,
            actor=actor,
            event_type="bot.master_contact_updated",
            target=locked,
            message="Master Telegram contact settings changed.",
            payload={"before": before, "after": after},
        )
    return locked


def mark_master_contact_delivery_failure(
    *,
    contact: PartnerTelegramContact,
    failure_code: str,
) -> PartnerTelegramContact:
    """Persist the last terminal delivery problem for a master contact."""

    contact.last_delivery_failure_code = failure_code[:128]
    contact.last_delivery_failure_at = timezone.now()
    contact.save(
        update_fields=[
            "last_delivery_failure_code",
            "last_delivery_failure_at",
            "updated_at",
        ]
    )
    return contact


def mark_master_contact_reachable(*, contact: PartnerTelegramContact) -> PartnerTelegramContact:
    """Clear delivery failure markers after successful master-facing contact."""

    contact.last_delivery_failure_code = ""
    contact.last_delivery_failure_at = None
    contact.save(
        update_fields=[
            "last_delivery_failure_code",
            "last_delivery_failure_at",
            "updated_at",
        ]
    )
    return contact


MINI_APP_SWITCHES = (
    "client_app_enabled",
    "master_app_enabled",
    "button_after_booking",
    "button_on_client_notifications",
    "button_on_master_requests",
    "chat_menu_button",
)


def update_mini_app_settings(
    *,
    actor: User,
    partner: Partner,
    **switches: bool,
) -> PartnerMiniAppSettings:
    """Change the partner's Mini App switches; a switch left out keeps its value.

    Switches: ``client_app_enabled``, ``master_app_enabled`` (who may use the app),
    ``button_after_booking``, ``button_on_client_notifications``,
    ``button_on_master_requests`` (where the bot offers it besides the menus), and
    ``chat_menu_button`` (the bot's menu button opens the app). After saving, the
    bot's chat menu button is brought in line through Telegram, outside the
    transaction.
    """

    unknown = set(switches) - set(MINI_APP_SWITCHES)
    if unknown:
        raise ValueError(f"Unknown Mini App switches: {sorted(unknown)}")
    ensure_partner_access(actor, partner)
    with transaction.atomic():
        stored, _created = PartnerMiniAppSettings.objects.select_for_update().get_or_create(
            partner=partner
        )
        previous = {name: getattr(stored, name) for name in MINI_APP_SWITCHES}
        for name, value in switches.items():
            setattr(stored, name, bool(value))
        stored.save(update_fields=[*MINI_APP_SWITCHES, "updated_at"])
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="bot.mini_app_settings_updated",
            target=stored,
            message="Mini App settings updated.",
            payload={
                "previous": previous,
                **{name: getattr(stored, name) for name in MINI_APP_SWITCHES},
            },
        )
    request_bot_menu_button_sync(partner=partner)
    stored.refresh_from_db()
    return stored


def request_bot_menu_button_sync(*, partner: Partner, force: bool = False) -> None:
    """Sync the chat menu button once the current transaction commits (at once without one).

    Callers may sit inside a transaction they do not own (the Django admin wraps every
    save in one); the Telegram call must never run while rows are locked.
    """

    transaction.on_commit(
        lambda: sync_bot_menu_button(partner=partner, force=force),
        robust=True,
    )


def sync_bot_menu_button(
    *,
    partner: Partner,
    force: bool = False,
) -> PartnerMiniAppSettings | None:
    """Set the bot's chat menu button to the app, or back to Telegram's default.

    Telegram is called only when the wanted button differs from the one set last, or
    the last attempt failed, or ``force`` (a new token). The outcome is stored on the
    settings (``menu_button_*``); a failure never blocks saving the settings. Must run
    outside any transaction: services call it through ``request_bot_menu_button_sync``.
    """

    from apps.bot import telegram as telegram_api
    from apps.bot.selectors import bot_instance_for_partner, chat_menu_button_url

    # After commit the caller's Partner object may be stale (a language just changed).
    partner = Partner.objects.get(pk=partner.pk)
    stored = PartnerMiniAppSettings.objects.filter(partner=partner).first()
    if stored is None:
        return None
    url = chat_menu_button_url(partner, settings_=stored)
    text = (
        render_content_template(
            partner=partner,
            key="profile.menu_button",
            language=partner.default_language,
        ).body
        if url
        else ""
    )
    state = f"{url}|{text}" if url else ""
    if not force and state == stored.menu_button_synced_state and not stored.menu_button_error:
        return stored
    if not state and not stored.menu_button_synced_state and not stored.menu_button_error:
        # Nothing was ever set: Telegram's default is already in place.
        return stored
    bot_instance = bot_instance_for_partner(partner)
    error = ""
    if bot_instance is None or not bot_instance.has_token:
        error = "no_bot_token"
    else:
        try:
            async_to_sync(telegram_api.set_menu_button)(
                decrypt_bot_token(bot_instance),
                url=url,
                text=text,
            )
        except Exception as exc:  # any failure is stored and shown on the tab
            # Only the class name: the message may carry the token or the request.
            error = type(exc).__name__[:128]
    updates = {
        "menu_button_error": error,
        "menu_button_synced_at": timezone.now(),
        "updated_at": timezone.now(),
    }
    if not error:
        updates["menu_button_synced_state"] = state
    PartnerMiniAppSettings.objects.filter(id=stored.id).update(**updates)
    stored.refresh_from_db()
    return stored


MINI_APP_COLOR_RE = re.compile(r"^#[0-9a-f]{6}$")


def update_mini_app_look(
    *,
    actor: User,
    partner: Partner,
    accent_color: str,
    tint_background: bool,
) -> PartnerMiniAppSettings:
    """The partner's own colors in the Mini App (decision 2026-12-11).

    ``accent_color`` is ``#rrggbb`` or "" for the accent of the user's Telegram theme;
    ``tint_background`` gives the page a light tint of that color. The app itself keeps
    text readable on light and dark themes (``frontend/src/shared/color.ts``).
    """

    ensure_partner_access(actor, partner)
    color = (accent_color or "").strip().lower()
    if color and not MINI_APP_COLOR_RE.match(color):
        raise ValidationError({"accent_color": "Use a color such as #2481cc."})
    with transaction.atomic():
        stored, _created = PartnerMiniAppSettings.objects.select_for_update().get_or_create(
            partner=partner
        )
        previous = {"accent_color": stored.accent_color, "tint_background": stored.tint_background}
        stored.accent_color = color
        stored.tint_background = bool(tint_background) and bool(color)
        stored.save(update_fields=["accent_color", "tint_background", "updated_at"])
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="bot.mini_app_look_updated",
            target=stored,
            message="Mini App colors updated.",
            payload={
                "previous": previous,
                "accent_color": stored.accent_color,
                "tint_background": stored.tint_background,
            },
        )
    return stored


def update_mini_app_texts(
    *,
    actor: User,
    partner: Partner,
    language: str,
    texts: dict[str, str],
) -> PartnerMiniAppSettings:
    """Set or clear the partner's wording for some Mini App texts in one language.

    An empty value, or one equal to the built-in text, removes the override.
    """

    from apps.bot.mini_app_texts import MINI_APP_TEXT_LANGUAGES, clean_mini_app_text

    if language not in MINI_APP_TEXT_LANGUAGES:
        raise ValidationError({"language": "Choose uk, ru, or en."})
    ensure_partner_access(actor, partner)
    errors: dict[str, list[str]] = {}
    cleaned: dict[str, str] = {}
    for key, value in texts.items():
        try:
            cleaned[key] = clean_mini_app_text(language=language, key=key, value=value)
        except ValidationError as exc:
            errors.update(exc.message_dict)
    if errors:
        raise ValidationError(errors)
    with transaction.atomic():
        stored, _created = PartnerMiniAppSettings.objects.select_for_update().get_or_create(
            partner=partner
        )
        overrides = dict(stored.text_overrides or {})
        current = dict(overrides.get(language, {}))
        changed = []
        for key, value in cleaned.items():
            if value and current.get(key) != value:
                current[key] = value
                changed.append(key)
            elif not value and key in current:
                del current[key]
                changed.append(key)
        if current:
            overrides[language] = current
        else:
            overrides.pop(language, None)
        stored.text_overrides = overrides
        stored.save(update_fields=["text_overrides", "updated_at"])
        if changed:
            record_audit_event(
                partner=partner,
                actor=actor,
                event_type="bot.mini_app_texts_updated",
                target=stored,
                message="Mini App texts updated.",
                payload={"language": language, "keys": sorted(changed)},
            )
    return stored


def update_bot_menus(
    *,
    actor: User,
    partner: Partner,
    client_items: list[dict] | None = None,
    master_items: list[dict] | None = None,
) -> PartnerBotMenu:
    """Save the partner's client and/or master menu; an empty list restores the built-in one."""

    from apps.bot.menus import CLIENT_MENU, MASTER_MENU, clean_menu_items

    ensure_partner_access(actor, partner)
    cleaned = {}
    for name, menu, items in (
        ("client_items", CLIENT_MENU, client_items),
        ("master_items", MASTER_MENU, master_items),
    ):
        if items is not None:
            cleaned[name] = clean_menu_items(menu, items) if items else []
    with transaction.atomic():
        stored, _created = PartnerBotMenu.objects.select_for_update().get_or_create(
            partner=partner
        )
        previous = {"client_items": stored.client_items, "master_items": stored.master_items}
        for name, value in cleaned.items():
            setattr(stored, name, value)
        stored.save(update_fields=["client_items", "master_items", "updated_at"])
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="bot.menus_updated",
            target=stored,
            message="Bot menus updated.",
            payload={
                "previous": previous,
                "client_items": stored.client_items,
                "master_items": stored.master_items,
            },
        )
    return stored


def decrypt_bot_token(bot_instance: BotInstance) -> str:
    """Decrypt a stored bot token through the shared key-ring helper."""

    if not bot_instance.encrypted_token:
        raise ValidationError("Bot token is missing.")
    return decrypt_text(bot_instance.encrypted_token, key_id=bot_instance.token_key_id)


def set_bot_status(*, actor: User, bot_instance: BotInstance, status: str) -> BotInstance:
    """Change bot operational status while protecting superuser-only states."""

    ensure_partner_access(actor, bot_instance.partner)
    if status not in BotInstance.Status.values:
        raise ValidationError({"status": "Unknown bot status."})
    with transaction.atomic():
        locked_bot = (
            BotInstance.objects.select_for_update()
            .select_related("partner")
            .get(pk=bot_instance.pk)
        )
        ensure_partner_access(actor, locked_bot.partner)
        if status == BotInstance.Status.SUSPENDED and not actor.is_superuser:
            raise PermissionDenied("Only a superuser can suspend a bot.")
        if locked_bot.status == BotInstance.Status.SUSPENDED and not actor.is_superuser:
            raise PermissionDenied("Only a superuser can change a suspended bot.")
        if status == BotInstance.Status.ACTIVE and not locked_bot.has_token:
            raise ValidationError({"status": "A bot token is required before activation."})

        previous_status = locked_bot.status
        locked_bot.status = status
        locked_bot.save(update_fields=["status", "updated_at"])
        if previous_status != status:
            record_audit_event(
                partner=locked_bot.partner,
                actor=actor,
                event_type="bot.status_changed",
                target=locked_bot,
                message="Telegram bot status changed.",
                payload={
                    "old_status": previous_status,
                    "new_status": status,
                },
            )
        return locked_bot


def activate_partner_bot(*, actor: User, bot_instance: BotInstance) -> BotInstance:
    """Launch a checked bot and its setup-complete partner in one transaction.

    Telegram verification intentionally happens before this service. The
    transaction only locks local rows, rechecks durable setup state, and
    changes statuses, so no network I/O is performed while database locks are
    held.
    """

    ensure_partner_access(actor, bot_instance.partner)
    with transaction.atomic():
        locked_bot = (
            BotInstance.objects.select_for_update()
            .select_related("partner")
            .get(pk=bot_instance.pk)
        )
        ensure_partner_access(actor, locked_bot.partner)
        if (
            locked_bot.last_checked_at is None
            or locked_bot.telegram_bot_id is None
            or not locked_bot.telegram_username
            or locked_bot.last_error_code
        ):
            raise ValidationError(
                {"bot": "Check the Telegram connection successfully before launch."}
            )

        # Local import avoids coupling partner setup registration to bot module import order.
        from apps.partners.services import activate_partner_after_setup

        activate_partner_after_setup(actor=actor, partner=locked_bot.partner)
        return set_bot_status(
            actor=actor,
            bot_instance=locked_bot,
            status=BotInstance.Status.ACTIVE,
        )


def mark_bot_error(
    bot_instance: BotInstance,
    *,
    code: str,
    message: str,
) -> BotInstance:
    """Persist a business-friendly runtime/configuration error for admin views."""

    bot_instance.status = BotInstance.Status.ERROR
    bot_instance.last_error_code = code
    bot_instance.last_error_message_masked = mask_sensitive_text(message)[:500]
    bot_instance.last_checked_at = timezone.now()
    bot_instance.save(
        update_fields=[
            "status",
            "last_error_code",
            "last_error_message_masked",
            "last_checked_at",
            "updated_at",
        ]
    )
    return bot_instance


def check_bot_connection(bot_instance: BotInstance, *, actor: User | None = None) -> BotInstance:
    """Run an explicit Telegram getMe check and persist safe health fields."""

    if actor is not None:
        ensure_partner_access(actor, bot_instance.partner)

    try:
        token = decrypt_bot_token(bot_instance)
        identity = async_to_sync(fetch_bot_identity)(token)
    except (ImproperlyConfigured, ValidationError) as exc:
        checked = mark_bot_error(
            bot_instance,
            code="bot_config_invalid",
            message=str(exc),
        )
        _record_connection_check(actor=actor, bot_instance=checked, success=False)
        return checked
    except Exception as exc:
        checked = mark_bot_error(
            bot_instance,
            code="telegram_connection_failed",
            message=str(exc),
        )
        _record_connection_check(actor=actor, bot_instance=checked, success=False)
        return checked

    update_fields = [
        "telegram_bot_id",
        "telegram_username",
        "last_error_code",
        "last_error_message_masked",
        "last_checked_at",
        "updated_at",
    ]
    bot_instance.telegram_bot_id = identity.telegram_bot_id
    bot_instance.telegram_username = identity.username
    bot_instance.last_error_code = ""
    bot_instance.last_error_message_masked = ""
    bot_instance.last_checked_at = timezone.now()
    if bot_instance.status == BotInstance.Status.ERROR:
        bot_instance.status = BotInstance.Status.PAUSED
        update_fields.append("status")
    bot_instance.save(update_fields=update_fields)
    _record_connection_check(actor=actor, bot_instance=bot_instance, success=True)
    # A checked (possibly new) token: set the chat menu button again if the partner uses it.
    menu_settings = PartnerMiniAppSettings.objects.filter(partner=bot_instance.partner).first()
    if menu_settings is not None and (
        menu_settings.chat_menu_button or menu_settings.menu_button_synced_state
    ):
        request_bot_menu_button_sync(partner=bot_instance.partner, force=True)
    return bot_instance


def _record_connection_check(
    *,
    actor: User | None,
    bot_instance: BotInstance,
    success: bool,
) -> None:
    """Persist a safe business audit entry without logging the checked token."""

    record_audit_event(
        partner=bot_instance.partner,
        actor=actor,
        event_type="bot.connection_checked",
        target=bot_instance,
        message=(
            "Telegram bot connection checked successfully."
            if success
            else "Telegram bot connection check failed."
        ),
        payload={
            "success": success,
            "status": bot_instance.status,
            "telegram_username": bot_instance.telegram_username,
            "failure_code": bot_instance.last_error_code,
        },
    )


def seed_system_templates() -> int:
    """Synchronize code-owned MVP content defaults into editable DB records."""

    synchronized_count = 0
    with transaction.atomic():
        for definition in SYSTEM_TEMPLATE_DEFINITIONS:
            for language, body in definition.translations.items():
                validate_template_body(
                    body=body,
                    allowed_placeholders=definition.placeholders,
                    sample_context=definition.sample_context,
                    content_type=definition.content_type,
                )
                SystemTemplate.objects.update_or_create(
                    key=definition.key,
                    language=language,
                    defaults={
                        "body": body,
                        "content_type": definition.content_type,
                        "editable": definition.editable,
                        "is_required": definition.is_required,
                        "placeholder_allowlist": list(definition.placeholders),
                        "sample_context": dict(definition.sample_context),
                    },
                )
                synchronized_count += 1
        # Keys removed from the code registry are code-owned defaults, not partner
        # content; drop their copies so admin never shows retired texts. Partner
        # overrides are left untouched.
        SystemTemplate.objects.exclude(key__in=SYSTEM_TEMPLATE_DEFINITION_BY_KEY.keys()).delete()
    return synchronized_count


def validate_partner_template_override(
    *,
    key: str,
    language: str,
    body: str,
) -> tuple[str, str, str]:
    """Validate one partner content override; returns cleaned key, language, body.

    Shared by the Bot workspace, the Django admin form, and the future Mini App,
    so every channel refuses the same unknown keys, system-only keys, and bodies
    with unknown placeholders.
    """

    cleaned_key = key.strip()
    cleaned_language = _normalize_template_language(language)
    system_template = _system_template_for_key_language(
        key=cleaned_key,
        language=cleaned_language,
    )
    if not system_template.editable:
        raise ValidationError({"key": "This template is system-only."})
    cleaned_body = body.strip()
    if cleaned_body:
        validate_template_body(
            body=cleaned_body,
            allowed_placeholders=tuple(system_template.placeholder_allowlist),
            sample_context=system_template.sample_context,
            content_type=system_template.content_type,
        )
    return cleaned_key, cleaned_language, cleaned_body


def set_partner_template_override(
    *,
    actor: User,
    partner: Partner,
    key: str,
    language: str,
    body: str,
    is_active: bool = True,
) -> PartnerTemplateOverride:
    """Create or update a partner localized override after strict validation."""

    ensure_partner_access(actor, partner)
    cleaned_key, cleaned_language, cleaned_body = validate_partner_template_override(
        key=key,
        language=language,
        body=body,
    )

    with transaction.atomic():
        override, _created = PartnerTemplateOverride.objects.update_or_create(
            partner=partner,
            key=cleaned_key,
            language=cleaned_language,
            defaults={
                "body": cleaned_body,
                "is_active": bool(is_active),
                "last_validated_at": timezone.now(),
            },
        )
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="bot.content_override_saved",
            target=override,
            message="Localized bot content override saved.",
            payload={
                "template_key": cleaned_key,
                "language": cleaned_language,
                "content_type": _system_template_for_key_language(
                    key=cleaned_key,
                    language=cleaned_language,
                ).content_type,
            },
        )
    if override.key == "profile.menu_button":
        request_bot_menu_button_sync(partner=partner)
    return override


def reset_partner_template_override(
    *,
    actor: User,
    partner: Partner,
    key: str,
    language: str,
) -> int:
    """Remove a partner override so runtime falls back to the system default."""

    ensure_partner_access(actor, partner)
    cleaned_key = key.strip()
    cleaned_language = _normalize_template_language(language)
    system_template = _system_template_for_key_language(
        key=cleaned_key,
        language=cleaned_language,
    )
    if not system_template.editable:
        raise ValidationError({"key": "This template is system-only."})

    with transaction.atomic():
        deleted_count = PartnerTemplateOverride.objects.filter(
            partner=partner,
            key=cleaned_key,
            language=cleaned_language,
        ).delete()[0]
        if deleted_count:
            record_audit_event(
                partner=partner,
                actor=actor,
                event_type="bot.content_override_reset",
                target=partner,
                message="Localized bot content override reset to the system default.",
                payload={
                    "template_key": cleaned_key,
                    "language": cleaned_language,
                },
            )
    if key.strip() == "profile.menu_button":
        request_bot_menu_button_sync(partner=partner)
    return deleted_count


def preview_template_body(
    *,
    key: str,
    language: str,
    body: str,
) -> RenderedTemplate:
    """Validate and safely render an unsaved localized override with sample data."""

    cleaned_key = key.strip()
    cleaned_language = _normalize_template_language(language)
    system_template = _system_template_for_key_language(
        key=cleaned_key,
        language=cleaned_language,
    )
    if not system_template.editable:
        raise ValidationError({"key": "This template is system-only."})

    cleaned_body = body.strip()
    source = "draft"
    if not cleaned_body:
        cleaned_body = system_template.body
        source = "system_default"
    validate_template_body(
        body=cleaned_body,
        allowed_placeholders=tuple(system_template.placeholder_allowlist),
        sample_context=system_template.sample_context,
        content_type=system_template.content_type,
    )
    return RenderedTemplate(
        key=cleaned_key,
        language=cleaned_language,
        body=_render_template_body(
            cleaned_body,
            _SafeTemplateContext(system_template.sample_context),
        ),
        source=source,
    )


def master_line_text(*, partner: Partner, master_name: str, language: str) -> str:
    """The salon's master line (content ``appointment.master_line``), e.g. "Майстер: Анна"."""

    return render_content_template(
        partner=partner,
        key="appointment.master_line",
        language=language,
        context={"master_name": master_name},
    ).body


def appointment_master_line(*, partner: Partner, booking_resource, language: str) -> str:
    """The master line for a salon booking; nothing for a solo master (one working master)."""

    if booking_resource is None or not partner_has_several_masters(partner):
        return ""
    return master_line_text(partner=partner, master_name=booking_resource.name, language=language)


def render_content_template(
    *,
    partner: Partner | None,
    key: str,
    language: str,
    context: dict | None = None,
) -> RenderedTemplate:
    """Render partner-aware localized content with per-language fallback rules."""

    cleaned_key = key.strip()
    normalized_language = _normalize_template_language(language, allow_default=True)
    render_context = _SafeTemplateContext(context or {})

    override = None
    if partner is not None:
        override = (
            PartnerTemplateOverride.objects.filter(
                partner=partner,
                key=cleaned_key,
                language=normalized_language,
                is_active=True,
            )
            .exclude(body="")
            .first()
        )

    if override is not None:
        system_template = _system_template_for_key_language(
            key=cleaned_key,
            language=normalized_language,
        )
        try:
            validate_template_body(
                body=override.body,
                allowed_placeholders=tuple(system_template.placeholder_allowlist),
                sample_context=system_template.sample_context,
                content_type=system_template.content_type,
            )
            return RenderedTemplate(
                key=cleaned_key,
                language=normalized_language,
                body=_render_template_body(override.body, render_context),
                source="partner_override",
            )
        except ValidationError:
            # Runtime stays defensive even if invalid legacy data somehow exists.
            emit_content_fallback(
                partner=partner,
                key=cleaned_key,
                language=normalized_language,
                reason="override_invalid",
            )

    system_template = _system_template_for_key_language(
        key=cleaned_key,
        language=normalized_language,
    )
    return RenderedTemplate(
        key=cleaned_key,
        language=system_template.language,
        body=_render_template_body(system_template.body, render_context),
        source="system_default",
    )


def validate_template_body(
    *,
    body: str,
    allowed_placeholders: tuple[str, ...],
    sample_context: dict,
    content_type: str = BotTemplateContentType.MESSAGE,
) -> None:
    """Validate placeholder use and basic Telegram-friendly label constraints."""

    if not body.strip():
        raise ValidationError({"body": "Template body cannot be empty."})

    placeholders = extract_template_placeholders(body)
    unknown = sorted(set(placeholders) - set(allowed_placeholders))
    if unknown:
        raise ValidationError({"body": f"Unknown placeholder(s): {', '.join(unknown)}."})

    try:
        _render_template_body(body, _SafeTemplateContext(sample_context))
    except Exception as exc:
        raise ValidationError({"body": "Template cannot be rendered."}) from exc

    if content_type == BotTemplateContentType.BUTTON and len(body.strip()) > 64:
        raise ValidationError({"body": "Button labels must be 64 characters or shorter."})


def extract_template_placeholders(body: str) -> tuple[str, ...]:
    """Return unique Python-format placeholders used by a content template."""

    placeholders: list[str] = []
    for _literal, field_name, _format_spec, _conversion in Formatter().parse(body):
        if not field_name:
            continue
        root_name = field_name.split(".", 1)[0].split("[", 1)[0]
        if root_name and root_name not in placeholders:
            placeholders.append(root_name)
    return tuple(placeholders)


class _SafeTemplateContext(dict):
    def __missing__(self, key):
        return ""


def _render_template_body(body: str, context: _SafeTemplateContext) -> str:
    return body.format_map(context)


def _system_template_for_key_language(*, key: str, language: str) -> SystemTemplate:
    normalized_language = _normalize_template_language(language, allow_default=True)
    template = SystemTemplate.objects.filter(key=key, language=normalized_language).first()
    if template is not None:
        return template

    definition = SYSTEM_TEMPLATE_DEFINITION_BY_KEY.get(key)
    if definition is None:
        raise ValidationError({"key": "Unknown content template key."})

    body = definition.translations.get(normalized_language)
    resolved_language = normalized_language
    if body is None:
        body = definition.translations[DEFAULT_TEMPLATE_LANGUAGE]
        resolved_language = DEFAULT_TEMPLATE_LANGUAGE
        emit_content_fallback(
            partner=None,
            key=key,
            language=normalized_language,
            reason="system_default_missing",
        )

    return SystemTemplate(
        key=definition.key,
        language=resolved_language,
        body=body,
        content_type=definition.content_type,
        editable=definition.editable,
        is_required=definition.is_required,
        placeholder_allowlist=list(definition.placeholders),
        sample_context=dict(definition.sample_context),
    )


def _normalize_template_language(language: str, *, allow_default: bool = False) -> str:
    cleaned_language = (language or "").strip().lower()
    if allow_default and not cleaned_language:
        return DEFAULT_TEMPLATE_LANGUAGE
    if cleaned_language not in SUPPORTED_TEMPLATE_LANGUAGES:
        if allow_default:
            return DEFAULT_TEMPLATE_LANGUAGE
        raise ValidationError({"language": "Unsupported template language."})
    return cleaned_language


def _nonce_from_master_contact_payload(start_payload: str) -> str:
    prefix = f"{MASTER_CONTACT_LINK_PREFIX}_"
    if not start_payload.startswith(prefix):
        raise ValidationError({"start_payload": "Unsupported Telegram start payload."})
    try:
        nonce, signature = start_payload[len(prefix) :].rsplit("_", 1)
    except ValueError as exc:
        raise ValidationError({"start_payload": "Malformed Telegram start payload."}) from exc
    if not nonce or not signature:
        raise ValidationError({"start_payload": "Malformed Telegram start payload."})
    expected = _master_contact_nonce_signature(nonce)
    if not constant_time_compare(signature, expected):
        raise ValidationError({"start_payload": "Invalid Telegram contact link signature."})
    return nonce


def _master_contact_nonce_signature(nonce: str) -> str:
    return salted_hmac(
        "bot.master_contact_link.signature",
        nonce,
    ).hexdigest()[:MASTER_CONTACT_SIGNATURE_LENGTH]


def _master_contact_nonce_fingerprint(nonce: str) -> str:
    return salted_hmac(
        "bot.master_contact_link.fingerprint",
        nonce,
    ).hexdigest()
