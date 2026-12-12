"""Who may do what for one partner: the owner, or a team member under a role.

Every channel asks here with the trusted actor (the bot's or the Mini App's resolved user),
never with ids from a request. A scoped grant of ``own`` covers only the member's own calendar.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.core.exceptions import PermissionDenied

from apps.accounts.selectors import partner_is_read_only_for_user, user_can_access_partner
from apps.partners.models import Partner

from .permissions import PERMISSION_BY_CODE, SCOPE_ALL, SCOPE_OWN


@dataclass(frozen=True, slots=True)
class TeamAccess:
    """One actor's rights for one partner."""

    partner: Partner
    is_owner: bool = False
    member: object | None = None
    grants: dict[str, str] = field(default_factory=dict)
    read_only: bool = False

    @property
    def own_resource_id(self):
        return getattr(self.member, "booking_resource_id", None)

    def scope(self, code: str) -> str | None:
        """``"all"``, ``"own"`` (only with an own calendar), or ``None``."""

        if code not in PERMISSION_BY_CODE:
            raise ValueError(f"Unknown permission: {code}")
        if self.is_owner:
            return SCOPE_ALL
        scope = self.grants.get(code)
        if scope == SCOPE_OWN and self.own_resource_id is None:
            return None
        return scope

    def can(self, code: str, *, booking_resource=None, booking_resource_id=None) -> bool:
        """Whether the actor may do ``code``; for ``own`` the target calendar must be theirs.

        Without a target, ``own`` counts as allowed (lists then filter by ``resource_ids``).
        """

        scope = self.scope(code)
        if scope is None:
            return False
        if scope == SCOPE_ALL:
            return True
        target = booking_resource_id or getattr(booking_resource, "id", None)
        return target is None or target == self.own_resource_id

    def resource_ids(self, code: str):
        """``None`` for every calendar, else the set the actor may use (maybe empty)."""

        scope = self.scope(code)
        if scope == SCOPE_ALL:
            return None
        if scope == SCOPE_OWN:
            return frozenset({self.own_resource_id})
        return frozenset()

    def can_all(self, code: str) -> bool:
        """Granted for every master (partner-wide objects such as shared templates)."""

        return self.scope(code) == SCOPE_ALL

    def ensure(self, code: str, *, booking_resource=None, booking_resource_id=None) -> None:
        if not self.can(
            code, booking_resource=booking_resource, booking_resource_id=booking_resource_id
        ):
            raise PermissionDenied("This role does not allow that.")

    def ensure_can_change(self) -> None:
        if self.read_only:
            raise PermissionDenied(
                "This partner is suspended. Its data is read-only until the platform restores it."
            )


def team_access_for_user(user, partner: Partner) -> TeamAccess | None:
    """The owner's full access, an active member's role, or ``None`` (no access)."""

    if user is None or not getattr(user, "is_active", False):
        return None
    if user_can_access_partner(user, partner):
        return TeamAccess(
            partner=partner,
            is_owner=True,
            read_only=partner_is_read_only_for_user(user, partner),
        )
    member = active_member_for_user(user=user, partner=partner)
    if member is None:
        return None
    return TeamAccess(
        partner=partner,
        member=member,
        grants=dict(member.role.permissions or {}),
        read_only=partner.status == Partner.Status.SUSPENDED,
    )


def active_member_for_user(*, user, partner: Partner):
    from .models import TeamMember

    return (
        TeamMember.objects.select_related("role", "booking_resource")
        .filter(partner=partner, user=user, is_active=True)
        .first()
    )


def ensure_team_permission(
    user,
    partner: Partner,
    code: str,
    *,
    booking_resource=None,
    require_all: bool = False,
    change: bool = True,
) -> TeamAccess:
    """Raise unless ``user`` may do ``code``.

    With ``booking_resource`` an ``own`` grant must be for that calendar; ``require_all`` asks
    for an ``all`` grant (partner-wide objects); ``change`` refuses a suspended salon.
    The owner passes every check, as ``ensure_partner_access`` did.
    """

    access = team_access_for_user(user, partner)
    if access is None:
        raise PermissionDenied("User cannot access this partner.")
    if require_all:
        if not access.can_all(code):
            raise PermissionDenied("This role does not allow that.")
    else:
        access.ensure(code, booking_resource=booking_resource)
    if change:
        access.ensure_can_change()
    return access


def ensure_appointment_permission(user, appointment, code: str, *, change: bool = True):
    """``code`` on one appointment: an ``own`` grant covers the member's calendar only."""

    return ensure_team_permission(
        user,
        appointment.partner,
        code,
        booking_resource=_ResourceRef(appointment.booking_resource_id),
        change=change,
    )


def ensure_client_permission(user, client_profile, code: str, *, change: bool = True):
    """``code`` towards one client: an ``own`` grant needs a booking of theirs on the calendar."""

    from apps.appointments.models import Appointment

    access = team_access_for_user(user, client_profile.partner)
    if access is None:
        raise PermissionDenied("User cannot access this partner.")
    scope = access.scope(code)
    if scope is None:
        raise PermissionDenied("This role does not allow that.")
    if scope == SCOPE_OWN and not Appointment.objects.filter(
        client_profile=client_profile, booking_resource_id=access.own_resource_id
    ).exists():
        raise PermissionDenied("This client has no bookings with this master.")
    if change:
        access.ensure_can_change()
    return access


def staff_can(user, appointment, code: str) -> bool:
    """Whether ``user`` (owner or member) may do ``code`` on this booking (lookups, screens)."""

    access = team_access_for_user(user, appointment.partner)
    return access is not None and access.can(
        code, booking_resource_id=appointment.booking_resource_id
    )


@dataclass(frozen=True, slots=True)
class _ResourceRef:
    id: object
