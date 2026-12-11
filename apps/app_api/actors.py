"""Resolve who acts in an App API request, the same way the bot does.

A client is the partner-scoped ``ClientProfile`` of the Telegram identity. A master
is an active ``PartnerTelegramContact`` with a linked user; ``contact.user`` is the
actor passed to services, which re-check tenant access themselves.
"""

from __future__ import annotations

from apps.accounts.models import User
from apps.accounts.selectors import user_can_access_partner
from apps.app_api.errors import AppApiError
from apps.app_api.sessions import AppSession
from apps.bot.selectors import master_telegram_contact_for_user
from apps.clients.models import ClientProfile
from apps.clients.selectors import client_profile_for_telegram_identity

ROLE_CLIENT = "client"
ROLE_MASTER = "master"


def session_roles(session: AppSession) -> list[str]:
    roles = []
    if client_profile_for_telegram_identity(
        partner=session.partner,
        telegram_identity=session.telegram_identity,
    ):
        roles.append(ROLE_CLIENT)
    if master_user(session, required=False) is not None:
        roles.append(ROLE_MASTER)
    return roles


def client_profile(session: AppSession) -> ClientProfile:
    profile = client_profile_for_telegram_identity(
        partner=session.partner,
        telegram_identity=session.telegram_identity,
    )
    if profile is None:
        raise AppApiError(status=403, code="not_a_client", message="No client profile here.")
    return profile


def master_user(session: AppSession, *, required: bool = True) -> User | None:
    contact = master_telegram_contact_for_user(
        partner=session.partner,
        telegram_user_id=session.telegram_identity.telegram_user_id,
    )
    # The linked user must still own the partner: reads call no service, so a deactivated
    # user or a revoked membership is refused here, as the bot's workspace refuses it.
    if (
        contact is None
        or contact.user is None
        or not user_can_access_partner(contact.user, session.partner)
    ):
        if required:
            raise AppApiError(status=403, code="not_a_master", message="Not a linked master.")
        return None
    return contact.user
