"""Exchange Telegram Mini App initData for an App API session."""

from __future__ import annotations

from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured, ValidationError
from ninja.security import HttpBearer

from apps.app_api.actors import (
    ROLE_CLIENT,
    ROLE_MASTER,
    linked_master_user,
    mini_app_disabled,
    session_roles,
)
from apps.app_api.errors import AppApiError
from apps.app_api.init_data import InitDataError, TelegramInitData, validate_init_data
from apps.app_api.sessions import AppSession, issue_session_token, load_session
from apps.bot.selectors import (
    MINI_APP_AUDIENCE_CLIENT,
    MINI_APP_AUDIENCE_MASTER,
    bot_instances_for_telegram_bot_id,
    mini_app_enabled_for,
    partner_delivery_allowed,
)
from apps.bot.services import decrypt_bot_token
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)


@dataclass(frozen=True, slots=True)
class TelegramLogin:
    session: AppSession
    token: str
    roles: list[str]


def login_with_telegram_init_data(*, telegram_bot_id: int, init_data: str) -> TelegramLogin:
    """Validate initData for this partner bot and start a session.

    The partner is the one whose bot token validates the data; the bot id from the
    request only says which token to try. A linked master gets the master role
    without a client profile being created; anyone else becomes (or stays) a client
    of this partner, exactly as with ``/start`` in the bot.
    """

    for bot_instance in bot_instances_for_telegram_bot_id(telegram_bot_id):
        try:
            token = decrypt_bot_token(bot_instance)
        except (ValidationError, ImproperlyConfigured):
            # A missing or undecryptable token: the runner reports it; here this bot
            # simply cannot validate anything.
            continue
        try:
            data = validate_init_data(init_data, bot_token=token)
        except InitDataError:
            continue
        return _start_session(bot_instance=bot_instance, data=data)
    raise AppApiError(
        status=401,
        code="init_data_invalid",
        message="initData is not valid for this bot.",
    )


def _start_session(*, bot_instance, data: TelegramInitData) -> TelegramLogin:
    partner = bot_instance.partner
    if not partner_delivery_allowed(partner):
        raise AppApiError(
            status=403,
            code="partner_unavailable",
            message="This partner or its bot is not active now.",
        )
    identity = upsert_telegram_identity(
        telegram_user_id=data.telegram_user_id,
        username=data.username,
        first_name=data.first_name,
        last_name=data.last_name,
        is_premium=data.is_premium,
        language_code=data.language_code,
    )
    session = AppSession(partner=partner, bot_instance=bot_instance, telegram_identity=identity)
    is_master = linked_master_user(session) is not None
    client_app = mini_app_enabled_for(partner, MINI_APP_AUDIENCE_CLIENT)
    if not is_master and client_app:
        resolve_client_profile_for_telegram_identity(
            partner=partner,
            telegram_identity=identity,
            marks_reachable=data.allows_write_to_pm,
        )
    roles = session_roles(session)
    if not {ROLE_CLIENT, ROLE_MASTER} & set(roles):
        master_app = mini_app_enabled_for(partner, MINI_APP_AUDIENCE_MASTER)
        if (is_master and not master_app) or (not is_master and not client_app):
            raise mini_app_disabled()
        raise AppApiError(status=403, code="no_role", message="No client or master role here.")
    return TelegramLogin(
        session=session,
        token=issue_session_token(
            bot_instance=bot_instance,
            telegram_user_id=identity.telegram_user_id,
        ),
        roles=roles,
    )


class AppSessionAuth(HttpBearer):
    """``Authorization: Bearer <token>``; no cookies, so no CSRF, same in Capacitor."""

    openapi_scheme = "bearer"

    def authenticate(self, request, token: str) -> AppSession | None:
        session = load_session(token)
        if session is not None:
            request.app_session = session
        return session
