from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from django.conf import settings as django_settings
from django.db.models import Q, QuerySet

from apps.bot.models import (
    BotInstance,
    PartnerMiniAppSettings,
    PartnerTelegramContact,
    PartnerTemplateOverride,
)
from apps.partners.models import Partner


def deliverable_partner_filter(prefix: str = "partner") -> Q:
    """Filter delivery records to partners whose bot may send messages now.

    Outbound Telegram delivery (reminders, notifications, broadcasts, and
    conversation messages) runs only for an active partner with an active bot.
    While the partner is suspended/archived or the bot is paused, suspended, or
    in error, queued records stay queued and are sent after the partner and bot
    are active again; stale work is then skipped by the normal obsolete checks.
    """

    lookup = f"{prefix}__" if prefix else ""
    return Q(
        **{
            f"{lookup}status": Partner.Status.ACTIVE,
            f"{lookup}bot_instance__status": BotInstance.Status.ACTIVE,
        }
    )


def partner_delivery_allowed(partner: Partner) -> bool:
    """Return whether outbound Telegram delivery may run for this partner now."""

    return Partner.objects.filter(id=partner.id).filter(deliverable_partner_filter("")).exists()


def active_polling_bot_instances() -> QuerySet[BotInstance]:
    """Return bot records that are operationally active before setup/token checks."""

    return BotInstance.objects.select_related("partner").filter(
        status=BotInstance.Status.ACTIVE,
        delivery_mode=BotInstance.DeliveryMode.POLLING,
    )


def bot_instances_for_telegram_bot_id(telegram_bot_id: int) -> QuerySet[BotInstance]:
    """Return bot records for one Telegram bot id (normally one; the caller verifies)."""

    return BotInstance.objects.select_related("partner").filter(
        telegram_bot_id=telegram_bot_id,
    ).exclude(encrypted_token="")


def bot_instance_for_partner(partner: Partner) -> BotInstance | None:
    """Return the technical bot state for one partner without creating it."""

    return BotInstance.objects.filter(partner=partner).first()


def active_master_telegram_contacts(partner: Partner) -> QuerySet[PartnerTelegramContact]:
    """Return active partner contacts for master-facing Telegram delivery."""

    return (
        PartnerTelegramContact.objects.filter(partner=partner, is_active=True)
        .select_related("partner", "telegram_identity", "user")
        .order_by("-is_primary", "created_at")
    )


def primary_master_telegram_contact(partner: Partner) -> PartnerTelegramContact | None:
    """Return the primary active master Telegram contact, if configured."""

    return active_master_telegram_contacts(partner).filter(is_primary=True).first()


def master_telegram_contact_for_user(
    *,
    partner: Partner,
    telegram_user_id: int,
) -> PartnerTelegramContact | None:
    """Resolve an active master contact from trusted bot and Telegram contexts."""

    return (
        active_master_telegram_contacts(partner)
        .filter(
            telegram_identity__telegram_user_id=telegram_user_id,
            user__isnull=False,
        )
        .first()
    )


@dataclass(frozen=True, slots=True)
class StaffContact:
    """A team member acting in the bot; shaped like a master contact (``.user``)."""

    user: object
    member: object


def staff_contact_for_user(*, partner: Partner, telegram_user_id: int):
    """The owner's master contact, else an active team member, else ``None``.

    Staff screens and actions then check the user's rights (``team.access``).
    """

    contact = master_telegram_contact_for_user(
        partner=partner, telegram_user_id=telegram_user_id
    )
    if contact is not None:
        return contact
    from apps.team.selectors import team_member_for_telegram

    member = team_member_for_telegram(partner=partner, telegram_user_id=telegram_user_id)
    if member is None:
        return None
    return StaffContact(user=member.user, member=member)


def template_overrides_for_partner(partner: Partner) -> QuerySet[PartnerTemplateOverride]:
    """Return one partner's localized content overrides for workspace summaries."""

    return PartnerTemplateOverride.objects.filter(partner=partner).order_by("key", "language")


def template_override_for_partner(
    *,
    partner: Partner,
    key: str,
    language: str,
) -> PartnerTemplateOverride | None:
    """Return one localized override inside the trusted partner scope."""

    return PartnerTemplateOverride.objects.filter(
        partner=partner,
        key=key,
        language=language,
    ).first()


MINI_APP_AUDIENCE_CLIENT = "client"
MINI_APP_AUDIENCE_MASTER = "master"


def mini_app_settings_for_partner(partner: Partner) -> PartnerMiniAppSettings:
    """Stored Mini App switches, or unsaved defaults (both off) without writing."""

    return PartnerMiniAppSettings.objects.filter(partner=partner).first() or (
        PartnerMiniAppSettings(partner=partner)
    )


def mini_app_enabled_for(partner: Partner, audience: str) -> bool:
    """Whether the partner switched the Mini App on for clients or for the master."""

    settings_ = mini_app_settings_for_partner(partner)
    if audience == MINI_APP_AUDIENCE_CLIENT:
        return settings_.client_app_enabled
    if audience == MINI_APP_AUDIENCE_MASTER:
        return settings_.master_app_enabled
    raise ValueError(f"Unknown Mini App audience: {audience}")


def mini_app_url(partner: Partner, *, audience: str, route: str = "") -> str | None:
    """The address a ``web_app`` button opens, or None when no button should be sent.

    None unless the platform serves the app (``MINI_APP_URL``), the partner's bot is
    known to Telegram, and the partner switched the app on for this audience. The
    route (``a_<hex>``, ``m_<hex>``, ``book``, ``cal``) is only a hint for the
    app's first screen; the App API checks access on every request.
    """

    base = django_settings.MINI_APP_URL
    if not base or not mini_app_enabled_for(partner, audience):
        return None
    bot = bot_instance_for_partner(partner)
    if bot is None or not bot.telegram_bot_id:
        return None
    url = f"{base}{bot.telegram_bot_id}/"
    return f"{url}?{urlencode({'start': route})}" if route else url


def chat_menu_button_url(partner: Partner, *, settings_=None) -> str:
    """The app address the bot's chat menu button should open, or "" for Telegram's default.

    The button is the bot's default for every private chat, and almost every chat is
    a client's, so it is set only when the partner turned it on and the app is on for
    clients. A master-only app is opened from the master's own buttons; the app itself
    decides who signs in as whom.
    """

    stored = settings_ if settings_ is not None else mini_app_settings_for_partner(partner)
    if not stored.chat_menu_button:
        return ""
    return mini_app_url(partner, audience=MINI_APP_AUDIENCE_CLIENT) or ""
