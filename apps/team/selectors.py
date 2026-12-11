from __future__ import annotations

from apps.partners.models import Partner

from .models import Role, TeamMember


def roles_for_partner(partner: Partner):
    return Role.objects.filter(partner=partner).order_by("sort_order", "name")


def team_members_for_partner(partner: Partner):
    return (
        TeamMember.objects.filter(partner=partner)
        .select_related("role", "booking_resource", "telegram_identity")
        .order_by("-is_active", "name")
    )


def team_member_in_partners(*, partners, member_id) -> TeamMember | None:
    """A member of one of the actor's partners (admin pages), or ``None``."""

    return (
        TeamMember.objects.select_related("partner", "role", "booking_resource", "user")
        .filter(partner__in=partners, pk=member_id)
        .first()
    )


def role_in_partners(*, partners, role_id) -> Role | None:
    return Role.objects.select_related("partner").filter(partner__in=partners, pk=role_id).first()


def team_member_for_telegram(*, partner: Partner, telegram_user_id: int) -> TeamMember | None:
    """The active member whose linked Telegram account this is (bot routing)."""

    return (
        TeamMember.objects.select_related("role", "booking_resource", "user")
        .filter(
            partner=partner,
            is_active=True,
            user__is_active=True,
            telegram_identity__telegram_user_id=telegram_user_id,
        )
        .first()
    )


def team_member_for_calendar(booking_resource) -> TeamMember | None:
    return (
        TeamMember.objects.select_related("role")
        .filter(booking_resource=booking_resource, is_active=True)
        .first()
    )
