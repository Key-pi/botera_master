from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.accounts.services import ensure_partner_access
from apps.clients.models import ClientProfile, TelegramIdentity
from apps.clients.phone import normalize_phone
from apps.integrations.services import record_integration_fact
from apps.team.access import ensure_client_permission, ensure_team_permission

if TYPE_CHECKING:
    from apps.accounts.models import User
    from apps.partners.models import Partner


SUPPORTED_CLIENT_LANGUAGES = {"uk", "ru", "en"}
MAX_CLIENT_NAME_LENGTH = 255
MAX_CLIENT_PHONE_LENGTH = 32
MAX_CLIENT_EXTRA_TEXT_LENGTH = 1000


@dataclass(frozen=True, slots=True)
class ClientProfileDetails:
    """Normalized partner-editable client profile values."""

    name: str
    phone: str
    language: str
    private_master_note: str
    extra_client_text: str


def upsert_telegram_identity(
    *,
    telegram_user_id: int,
    username: str = "",
    first_name: str = "",
    last_name: str = "",
    is_premium: bool = False,
    language_code: str = "",
    seen_at=None,
) -> TelegramIdentity:
    """Create or refresh the global technical identity for a Telegram user."""

    seen_at = seen_at or timezone.now()
    identity, _created = TelegramIdentity.objects.update_or_create(
        telegram_user_id=telegram_user_id,
        defaults={
            "username": username or "",
            "first_name": first_name or "",
            "last_name": last_name or "",
            "is_premium": bool(is_premium),
            "language_code": language_code or "",
            "last_seen_at": seen_at,
        },
    )
    return identity


def resolve_client_profile_for_telegram_identity(
    *,
    partner: Partner,
    telegram_identity: TelegramIdentity,
    marks_reachable: bool = True,
) -> ClientProfile:
    """Return the partner-scoped profile for incoming Telegram activity.

    Incoming bot activity proves the bot channel works again for this partner, so
    delivery-unreachable markers are cleared here rather than on the shared
    Telegram identity. A Mini App can be opened without the bot being able to
    write to the user, so the App API passes ``marks_reachable`` from Telegram's
    ``allows_write_to_pm``.
    """

    default_name = _display_name_from_identity(telegram_identity)
    default_language = _language_for_partner_profile(partner, telegram_identity.language_code)
    with transaction.atomic():
        profile, created = ClientProfile.objects.select_for_update().get_or_create(
            partner=partner,
            telegram_identity=telegram_identity,
            defaults={
                "name": default_name,
                "language": default_language,
            },
        )
        if created:
            _record_client_created_fact(profile, source="telegram")
        update_fields: list[str] = []
        if not created:
            if not profile.name and default_name:
                profile.name = default_name
                update_fields.append("name")
            if not profile.language:
                profile.language = default_language
                update_fields.append("language")
        if marks_reachable and profile.bot_unreachable:
            profile.bot_unreachable = False
            profile.last_delivery_failure_code = ""
            profile.last_delivery_failure_at = None
            update_fields.extend(
                [
                    "bot_unreachable",
                    "last_delivery_failure_code",
                    "last_delivery_failure_at",
                ]
            )
        if update_fields:
            update_fields.append("updated_at")
            profile.save(update_fields=update_fields)
    return profile


def create_manual_client_profile(
    *,
    actor: User,
    partner: Partner,
    name: str = "",
    phone: str = "",
    language: str | None = None,
    private_master_note: str = "",
    extra_client_text: str = "",
) -> ClientProfile:
    """Create a partner-scoped manual client without Telegram linkage.

    The owner, or a team member who sees every client card (``clients.view`` for all masters).
    """

    ensure_team_permission(actor, partner, "clients.view", require_all=True)
    return _create_manual_client(
        partner=partner,
        name=name,
        phone=phone,
        language=language,
        private_master_note=private_master_note,
        extra_client_text=extra_client_text,
    )


def create_client_for_new_booking(
    *, actor: User, partner: Partner, name: str = "", phone: str = ""
) -> ClientProfile:
    """A manual client created together with their first booking (the caller is in its atomic).

    Only ``appointments.services.create_manual_appointment_with_client`` calls this, after it
    checked that the actor manages bookings on the calendar.
    """

    ensure_team_permission(actor, partner, "bookings.manage")
    return _create_manual_client(partner=partner, name=name, phone=phone)


def _create_manual_client(
    *,
    partner: Partner,
    name: str = "",
    phone: str = "",
    language: str | None = None,
    private_master_note: str = "",
    extra_client_text: str = "",
) -> ClientProfile:
    details = validate_client_profile_details(
        partner=partner,
        has_telegram_identity=False,
        name=name,
        phone=phone,
        language=language,
        private_master_note=private_master_note,
        extra_client_text=extra_client_text,
    )
    with transaction.atomic():
        profile = ClientProfile.objects.create(
            partner=partner,
            name=details.name,
            phone=details.phone,
            language=details.language,
            private_master_note=details.private_master_note,
            extra_client_text=details.extra_client_text,
        )
        _record_client_created_fact(profile, source="manual")
    return profile


@dataclass(frozen=True, slots=True)
class ClientMergeResult:
    """What a manual-into-Telegram profile merge moved."""

    client_profile: ClientProfile
    appointment_count: int
    penalty_count: int


def merge_manual_client_into_telegram_client(
    *,
    actor: User,
    manual_profile: ClientProfile,
    telegram_profile: ClientProfile,
) -> ClientMergeResult:
    """Move a manual client's history into the Telegram client and delete the manual profile.

    The master confirms the merge explicitly; nothing is merged automatically.
    Appointments, penalties, and any other partner records move to the Telegram
    profile. Its own name, phone, and language win; empty values and notes are
    filled from the manual profile.
    """

    from apps.appointments.models import Appointment
    from apps.appointments.services import refresh_confirmed_notifications_after_commit
    from apps.audit.services import record_audit_event
    from apps.broadcasts.models import BroadcastRecipient
    from apps.finance.models import Penalty
    from apps.messaging.models import ConversationMessage
    from apps.notifications.models import ScheduledNotification

    ensure_partner_access(actor, telegram_profile.partner)
    with transaction.atomic():
        profiles = {
            profile.id: profile
            for profile in ClientProfile.objects.select_for_update().filter(
                id__in=[manual_profile.id, telegram_profile.id]
            )
        }
        manual = profiles.get(manual_profile.id)
        telegram = profiles.get(telegram_profile.id)
        if manual is None or telegram is None or manual.id == telegram.id:
            raise ValidationError({"client_profile": "Choose two different client profiles."})
        if manual.partner_id != telegram.partner_id:
            raise ValidationError({"client_profile": "Both clients must belong to one partner."})
        if manual.telegram_identity_id is not None:
            raise ValidationError(
                {"client_profile": "The profile to merge must not have a Telegram connection."}
            )
        if telegram.telegram_identity_id is None:
            raise ValidationError(
                {"client_profile": "The profile to keep must have a Telegram connection."}
            )

        appointment_ids = list(
            Appointment.objects.filter(client_profile=manual).values_list("id", flat=True)
        )
        Appointment.objects.filter(id__in=appointment_ids).update(client_profile=telegram)
        penalty_count = Penalty.objects.filter(client_profile=manual).update(
            client_profile=telegram
        )
        ScheduledNotification.objects.filter(client_profile=manual).update(
            client_profile=telegram
        )
        ConversationMessage.objects.filter(client_profile=manual).update(
            client_profile=telegram
        )
        kept_campaigns = BroadcastRecipient.objects.filter(client_profile=telegram).values(
            "campaign_id"
        )
        BroadcastRecipient.objects.filter(client_profile=manual).exclude(
            campaign_id__in=kept_campaigns
        ).update(client_profile=telegram)

        update_fields = ["updated_at"]
        if not telegram.name and manual.name:
            telegram.name = manual.name
            update_fields.append("name")
        if not telegram.phone and manual.phone:
            telegram.phone = manual.phone
            update_fields.append("phone")
        for field_name in ("private_master_note", "extra_client_text"):
            merged_text = _merged_text(getattr(telegram, field_name), getattr(manual, field_name))
            if merged_text != getattr(telegram, field_name):
                setattr(telegram, field_name, merged_text)
                update_fields.append(field_name)
        telegram.save(update_fields=update_fields)

        manual_id = manual.id
        manual.delete()
        record_audit_event(
            partner=telegram.partner,
            actor=actor,
            event_type="client.profiles_merged",
            target=telegram,
            message="Manual client merged into the Telegram client.",
            payload={
                "merged_client_profile_id": str(manual_id),
                "appointment_count": len(appointment_ids),
                "penalty_count": penalty_count,
            },
        )
        record_integration_fact(
            event_type="client.merged",
            fact_key=f"{manual_id}:into:{telegram.id}",
            payload={
                "partner_id": str(telegram.partner_id),
                "client_profile_id": str(telegram.id),
                "merged_client_profile_id": str(manual_id),
            },
            source_business_id=telegram.partner_id,
        )
        now = timezone.now()
        for appointment_id in Appointment.objects.filter(
            id__in=appointment_ids,
            status=Appointment.Status.CONFIRMED,
            start_at__gt=now,
        ).values_list("id", flat=True):
            refresh_confirmed_notifications_after_commit(appointment_id)
    return ClientMergeResult(
        client_profile=telegram,
        appointment_count=len(appointment_ids),
        penalty_count=penalty_count,
    )


def _merged_text(kept: str, merged: str) -> str:
    kept = kept.strip()
    merged = merged.strip()
    if not merged or merged == kept:
        return kept
    if not kept:
        return merged
    return f"{kept}\n\n{merged}"


def _record_client_created_fact(profile: ClientProfile, *, source: str) -> None:
    """Record the integration-safe "new partner client" fact (no name or phone)."""

    record_integration_fact(
        event_type="client.created",
        fact_key=str(profile.id),
        payload={
            "client_profile_id": str(profile.id),
            "partner_id": str(profile.partner_id),
            "source": source,
            "has_telegram": bool(profile.telegram_identity_id),
        },
        source_business_id=profile.partner_id,
    )


def update_client_profile(
    *,
    actor: User,
    client_profile: ClientProfile,
    name: str,
    phone: str,
    language: str,
    private_master_note: str = "",
    extra_client_text: str = "",
) -> ClientProfile:
    """Update only partner-editable client data under a row lock.

    The owner, or a team member whose ``clients.view`` covers this client (``own``: the client
    has a booking on the member's calendar).
    """

    with transaction.atomic():
        profile = (
            ClientProfile.objects.select_for_update(of=("self",))
            .select_related("partner", "telegram_identity")
            .get(id=client_profile.id)
        )
        ensure_client_permission(actor, profile, "clients.view")
        details = validate_client_profile_details(
            partner=profile.partner,
            has_telegram_identity=profile.has_telegram_identity,
            name=name,
            phone=phone,
            language=language,
            private_master_note=private_master_note,
            extra_client_text=extra_client_text,
        )
        profile.name = details.name
        profile.phone = details.phone
        profile.language = details.language
        profile.private_master_note = details.private_master_note
        profile.extra_client_text = details.extra_client_text
        profile.save(
            update_fields=[
                "name",
                "phone",
                "language",
                "private_master_note",
                "extra_client_text",
                "updated_at",
            ]
        )
        return profile


def validate_client_profile_details(
    *,
    partner: Partner,
    has_telegram_identity: bool,
    name: str,
    phone: str,
    language: str | None,
    private_master_note: str = "",
    extra_client_text: str = "",
) -> ClientProfileDetails:
    """Normalize and validate values shared by admin forms and write services."""

    cleaned_name = name.strip()
    raw_phone = (phone or "").strip()
    normalized_phone = normalize_phone(raw_phone)
    if raw_phone and not normalized_phone:
        raise ValidationError({"phone": "Phone must contain at least one digit."})
    if not has_telegram_identity and not cleaned_name and not normalized_phone:
        raise ValidationError({"name": "Manual client needs at least a name or phone."})

    return ClientProfileDetails(
        name=cleaned_name,
        phone=normalized_phone,
        language=_language_or_default(partner, language),
        private_master_note=private_master_note.strip(),
        extra_client_text=extra_client_text.strip(),
    )


def link_client_profile_to_telegram_identity(
    *,
    actor: User,
    client_profile: ClientProfile,
    telegram_identity: TelegramIdentity,
) -> ClientProfile:
    """Attach a manual client profile to a Telegram identity after explicit approval."""

    ensure_partner_access(actor, client_profile.partner)
    with transaction.atomic():
        profile = ClientProfile.objects.select_for_update().get(id=client_profile.id)
        if profile.telegram_identity_id and profile.telegram_identity_id != telegram_identity.id:
            raise ValidationError({"telegram_identity": "Client profile is already linked."})

        existing = (
            ClientProfile.objects.filter(
                partner=profile.partner,
                telegram_identity=telegram_identity,
            )
            .exclude(id=profile.id)
            .exists()
        )
        if existing:
            raise ValidationError(
                {"telegram_identity": "This Telegram identity already has a client profile."}
            )

        update_fields = ["telegram_identity", "bot_unreachable", "updated_at"]
        profile.telegram_identity = telegram_identity
        profile.bot_unreachable = False
        if profile.last_delivery_failure_code or profile.last_delivery_failure_at:
            profile.last_delivery_failure_code = ""
            profile.last_delivery_failure_at = None
            update_fields.extend(["last_delivery_failure_code", "last_delivery_failure_at"])
        profile.save(update_fields=update_fields)
        return profile


def set_marketing_opt_out(*, client_profile: ClientProfile, opt_out: bool) -> ClientProfile:
    """Update marketing subscription without affecting service notifications."""

    client_profile.marketing_opt_out = bool(opt_out)
    client_profile.save(update_fields=["marketing_opt_out", "updated_at"])
    return client_profile


def update_client_profile_language(
    *,
    client_profile: ClientProfile,
    language: str,
) -> ClientProfile:
    """Set the client's preferred bot language in partner scope."""

    cleaned_language = language.strip().lower()
    if cleaned_language not in SUPPORTED_CLIENT_LANGUAGES:
        raise ValidationError({"language": "Unsupported client language."})
    client_profile.language = cleaned_language
    client_profile.save(update_fields=["language", "updated_at"])
    return client_profile


def update_client_profile_phone_from_telegram(
    *,
    client_profile: ClientProfile,
    phone: str,
) -> ClientProfile:
    """Store a phone supplied by the client in this partner bot.

    The caller must resolve ``client_profile`` from trusted partner/runtime
    context first. This narrow service deliberately cannot edit any private
    master-owned profile data.
    """

    raw_phone = (phone or "").strip()
    normalized_phone = normalize_phone(raw_phone)
    if not raw_phone or not normalized_phone:
        raise ValidationError({"phone": "Phone must contain at least one digit."})
    if len(normalized_phone) > MAX_CLIENT_PHONE_LENGTH:
        raise ValidationError({"phone": "Phone is too long."})

    with transaction.atomic():
        profile = ClientProfile.objects.select_for_update().get(id=client_profile.id)
        profile.phone = normalized_phone
        profile.save(update_fields=["phone", "updated_at"])
        return profile


def update_client_profile_name_from_telegram(
    *,
    client_profile: ClientProfile,
    name: str,
) -> ClientProfile:
    """Update only the client-visible name from trusted partner bot context."""

    cleaned_name = (name or "").strip()
    if len(cleaned_name) > MAX_CLIENT_NAME_LENGTH:
        raise ValidationError({"name": "Client name is too long."})
    return _update_client_profile_field_from_telegram(
        client_profile=client_profile,
        field_name="name",
        value=cleaned_name,
    )


def update_client_profile_extra_text_from_telegram(
    *,
    client_profile: ClientProfile,
    extra_client_text: str,
) -> ClientProfile:
    """Update the client's own additional profile text without touching master notes."""

    cleaned_text = (extra_client_text or "").strip()
    if len(cleaned_text) > MAX_CLIENT_EXTRA_TEXT_LENGTH:
        raise ValidationError(
            {"extra_client_text": "Additional client text is too long."}
        )
    return _update_client_profile_field_from_telegram(
        client_profile=client_profile,
        field_name="extra_client_text",
        value=cleaned_text,
    )


def clear_client_profile_phone_from_telegram(
    *,
    client_profile: ClientProfile,
) -> ClientProfile:
    """Clear an optional client phone without exposing broader profile writes."""

    return _update_client_profile_field_from_telegram(
        client_profile=client_profile,
        field_name="phone",
        value="",
    )


def mark_client_unreachable(
    *,
    client_profile: ClientProfile,
    failure_code: str,
) -> ClientProfile:
    """Persist a terminal bot-delivery failure for this partner/client only."""

    client_profile.bot_unreachable = True
    client_profile.last_delivery_failure_code = failure_code[:128]
    client_profile.last_delivery_failure_at = timezone.now()
    client_profile.save(
        update_fields=[
            "bot_unreachable",
            "last_delivery_failure_code",
            "last_delivery_failure_at",
            "updated_at",
        ]
    )
    return client_profile


def _update_client_profile_field_from_telegram(
    *,
    client_profile: ClientProfile,
    field_name: str,
    value: str,
) -> ClientProfile:
    with transaction.atomic():
        profile = ClientProfile.objects.select_for_update().get(id=client_profile.id)
        setattr(profile, field_name, value)
        profile.save(update_fields=[field_name, "updated_at"])
        return profile


def mark_client_reachable(*, client_profile: ClientProfile) -> ClientProfile:
    """Clear partner-scoped bot reachability failure state."""

    client_profile.bot_unreachable = False
    client_profile.last_delivery_failure_code = ""
    client_profile.last_delivery_failure_at = None
    client_profile.save(
        update_fields=[
            "bot_unreachable",
            "last_delivery_failure_code",
            "last_delivery_failure_at",
            "updated_at",
        ]
    )
    return client_profile


def _display_name_from_identity(identity: TelegramIdentity) -> str:
    name = " ".join(part for part in [identity.first_name, identity.last_name] if part).strip()
    return name or identity.username


def _language_for_partner_profile(partner: Partner, language_code: str) -> str:
    if language_code in SUPPORTED_CLIENT_LANGUAGES:
        return language_code
    return partner.default_language


def _language_or_default(partner: Partner, language: str | None) -> str:
    if language is None or not language.strip():
        return partner.default_language
    normalized_language = language.strip().lower()
    if normalized_language not in SUPPORTED_CLIENT_LANGUAGES:
        raise ValidationError({"language": "Unsupported client language."})
    return normalized_language
