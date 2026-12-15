"""Resolve who acts in an App API request, the same way the bot does.

A client is the partner-scoped ``ClientProfile`` of the Telegram identity. Staff (the
``master`` role) are the owner's linked ``PartnerTelegramContact`` or an active salon team
member who joined (``team.TeamMember``); their user is the actor passed to services, which
check the actor's rights (``team.access``) themselves. Reads check them here.
"""

from __future__ import annotations

from apps.accounts.models import User
from apps.accounts.selectors import user_can_access_partner
from apps.app_api.errors import AppApiError
from apps.app_api.sessions import AppSession
from apps.bot.selectors import (
    MINI_APP_AUDIENCE_CLIENT,
    MINI_APP_AUDIENCE_MASTER,
    master_telegram_contact_for_user,
    mini_app_enabled_for,
)
from apps.clients.models import ClientProfile
from apps.clients.selectors import client_profile_for_telegram_identity
from apps.team.access import TeamAccess, team_access_for_user
from apps.team.selectors import team_member_for_telegram

ROLE_CLIENT = "client"
ROLE_MASTER = "master"


def session_roles(session: AppSession) -> list[str]:
    roles = []
    if client_profile(session, required=False) is not None:
        roles.append(ROLE_CLIENT)
    if master_user(session, required=False) is not None:
        roles.append(ROLE_MASTER)
    return roles


def client_profile(session: AppSession, *, required: bool = True) -> ClientProfile | None:
    # The partner switches the Mini App on per audience (admin Bot workspace).
    if not mini_app_enabled_for(session.partner, MINI_APP_AUDIENCE_CLIENT):
        if required:
            raise mini_app_disabled()
        return None
    profile = client_profile_for_telegram_identity(
        partner=session.partner,
        telegram_identity=session.telegram_identity,
    )
    if profile is None and required:
        raise AppApiError(status=403, code="not_a_client", message="No client profile here.")
    return profile


def mini_app_disabled() -> AppApiError:
    return AppApiError(
        status=403,
        code="mini_app_disabled",
        message="The partner has not switched the Mini App on for this role.",
    )


def master_user(session: AppSession, *, required: bool = True) -> User | None:
    if not mini_app_enabled_for(session.partner, MINI_APP_AUDIENCE_MASTER):
        if required:
            raise mini_app_disabled()
        return None
    user = linked_master_user(session)
    if user is None and required:
        raise AppApiError(status=403, code="not_a_master", message="Not a linked master.")
    return user


def linked_master_user(session: AppSession) -> User | None:
    """The master's user if this Telegram account is the partner's linked master, else None.

    Independent of the Mini App switch: login uses it so a linked master never becomes
    a client of their own partner.
    """

    contact = master_telegram_contact_for_user(
        partner=session.partner,
        telegram_user_id=session.telegram_identity.telegram_user_id,
    )
    # The linked user must still own the partner: reads call no service, so a deactivated
    # user or a revoked membership is refused here, as the bot's workspace refuses it.
    if (
        contact is not None
        and contact.user is not None
        and user_can_access_partner(contact.user, session.partner)
    ):
        return contact.user
    member = team_member_for_telegram(
        partner=session.partner,
        telegram_user_id=session.telegram_identity.telegram_user_id,
    )
    return member.user if member is not None else None


def staff_access(session: AppSession) -> TeamAccess:
    """The signed-in staff member's rights (the owner has every right)."""

    access = team_access_for_user(master_user(session), session.partner)
    if access is None:
        raise AppApiError(status=403, code="not_a_master", message="Not a linked master.")
    return access


def session_language(session: AppSession) -> str:
    """The Mini App language /me reports: the client profile's, else the partner's."""

    profile = client_profile_for_telegram_identity(
        partner=session.partner,
        telegram_identity=session.telegram_identity,
    )
    return profile.language if profile is not None else session.partner.default_language
