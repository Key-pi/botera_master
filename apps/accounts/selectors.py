from __future__ import annotations

from typing import TYPE_CHECKING

from django.db.models import QuerySet

from apps.accounts.models import PartnerMembership

if TYPE_CHECKING:
    from apps.accounts.models import User
    from apps.partners.models import Partner


def active_owner_memberships_for_user(user: User) -> QuerySet[PartnerMembership]:
    """Return active owner memberships for an authenticated admin user."""

    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return PartnerMembership.objects.none()

    return PartnerMembership.objects.filter(
        user=user,
        role=PartnerMembership.Role.OWNER,
        is_active=True,
    ).select_related("partner", "user")


def partner_ids_for_user(user: User) -> QuerySet:
    """Return partner ids the user may operate inside."""

    return active_owner_memberships_for_user(user).values_list("partner_id", flat=True)


def user_can_access_partner(user: User, partner: Partner) -> bool:
    """Check tenant access using trusted membership records, not request payloads."""

    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_superuser:
        return True

    return active_owner_memberships_for_user(user).filter(partner=partner).exists()


def partner_is_read_only_for_user(user: User, partner: Partner) -> bool:
    """Return whether a partner owner may only view this partner's data.

    A platform-suspended partner keeps admin access for viewing, but only a
    superuser may change its data until the suspension is lifted.
    """

    from apps.partners.models import Partner

    if getattr(user, "is_superuser", False):
        return False
    return partner.status == Partner.Status.SUSPENDED


def user_has_only_read_only_partners(user: User) -> bool:
    """Return whether every partner the owner can access is suspended.

    MVP owners have one partner, so this decides whether admin write
    permissions apply to the user at all. The result is cached on the user
    object for the current request.
    """

    from apps.partners.models import Partner

    if not getattr(user, "is_authenticated", False) or not user.is_active or user.is_superuser:
        return False
    cached = getattr(user, "_botera_read_only_partner_access", None)
    if cached is not None:
        return cached
    statuses = set(
        active_owner_memberships_for_user(user).values_list("partner__status", flat=True)
    )
    read_only = bool(statuses) and statuses == {Partner.Status.SUSPENDED}
    user._botera_read_only_partner_access = read_only
    return read_only
