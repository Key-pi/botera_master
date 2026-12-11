"""Signed App API sessions (decision 2026-12-10: no session model yet).

After initData validation the API issues a signed, stateless token. It names the
partner, the partner bot's Telegram id, and the Telegram user. Every request checks
the signature and age, then loads the partner and bot again: a paused partner, a
stopped bot, or a replaced bot token (even a new token for the same Telegram bot) ends the
session, because the token carries a tag derived from the stored token fingerprint. A
stored session model comes with native app login.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import timedelta

from django.core import signing

from apps.app_api.errors import AppApiError
from apps.bot.models import BotInstance
from apps.bot.selectors import partner_delivery_allowed
from apps.clients.models import TelegramIdentity
from apps.clients.selectors import telegram_identity_by_user_id
from apps.partners.models import Partner

SESSION_TTL = timedelta(hours=12)
SESSION_SALT = "botera.app_api.session"
SESSION_VERSION = 2


@dataclass(frozen=True, slots=True)
class AppSession:
    """The trusted context of one App API request."""

    partner: Partner
    bot_instance: BotInstance
    telegram_identity: TelegramIdentity


def bot_token_tag(bot_instance: BotInstance) -> str:
    """Short tag of the current bot token; it changes whenever the token changes."""

    return hashlib.sha256(bot_instance.token_fingerprint.encode()).hexdigest()[:16]


def issue_session_token(*, bot_instance: BotInstance, telegram_user_id: int) -> str:
    payload = {
        "v": SESSION_VERSION,
        "p": str(bot_instance.partner_id),
        "b": bot_instance.telegram_bot_id,
        "k": bot_token_tag(bot_instance),
        "u": telegram_user_id,
    }
    return signing.dumps(payload, salt=SESSION_SALT, compress=True)


def load_session(token: str) -> AppSession | None:
    """Return the session for a valid token, ``None`` for a bad or expired one.

    Raises ``AppApiError`` (403) when the token is valid but the partner or its
    bot cannot serve clients now.
    """

    try:
        payload = signing.loads(token, salt=SESSION_SALT, max_age=SESSION_TTL)
    except signing.BadSignature:
        return None
    if not isinstance(payload, dict) or payload.get("v") != SESSION_VERSION:
        return None
    try:
        partner_id = str(payload["p"])
        telegram_bot_id = int(payload["b"])
        token_tag = str(payload["k"])
        telegram_user_id = int(payload["u"])
    except (KeyError, TypeError, ValueError):
        return None
    bot_instance = (
        BotInstance.objects.select_related("partner").filter(partner_id=partner_id).first()
    )
    if (
        bot_instance is None
        or bot_instance.telegram_bot_id != telegram_bot_id
        or not bot_instance.token_fingerprint
        or bot_token_tag(bot_instance) != token_tag
    ):
        return None
    identity = telegram_identity_by_user_id(telegram_user_id)
    if identity is None:
        return None
    if not partner_delivery_allowed(bot_instance.partner):
        raise AppApiError(
            status=403,
            code="partner_unavailable",
            message="This partner or its bot is not active now.",
        )
    return AppSession(
        partner=bot_instance.partner,
        bot_instance=bot_instance,
        telegram_identity=identity,
    )
