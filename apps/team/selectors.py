from __future__ import annotations

from dataclasses import dataclass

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


def visible_calendars(*, partner: Partner, access, codes=("bookings.view",)):
    """Active master calendars the actor may use for any of ``codes`` (owner: all)."""

    from apps.schedule.selectors import active_booking_resources_for_partner

    return tuple(
        calendar
        for calendar in active_booking_resources_for_partner(partner)
        if any(access.can(code, booking_resource_id=calendar.id) for code in codes)
    )


@dataclass(frozen=True, slots=True)
class StaffCounts:
    requests: int
    today: int
    tomorrow: int
    failed: int
    conflicts: int


def staff_workspace_counts(*, partner: Partner, access, now=None) -> StaffCounts:
    """Home-screen numbers over the calendars the actor may see (bot and Mini App)."""

    from django.utils import timezone

    from apps.appointments.selectors import (
        PARTNER_LIST_REQUESTS,
        PARTNER_LIST_TODAY,
        PARTNER_LIST_TOMORROW,
        partner_appointment_list,
    )
    from apps.notifications.selectors import failed_notifications_visible_to_partner
    from apps.partners.selectors import partner_dashboard_snapshot
    from apps.schedule.selectors import upcoming_schedule_conflicts_for_partner

    current_time = now or timezone.now()
    ids = access.resource_ids("bookings.view")
    if ids is None:
        snapshot = partner_dashboard_snapshot(partner=partner, now=current_time)
        return StaffCounts(
            requests=snapshot.pending_request_count,
            today=snapshot.today_appointment_count,
            tomorrow=snapshot.tomorrow_appointment_count,
            failed=snapshot.failed_notification_count,
            conflicts=snapshot.schedule_conflict_count,
        )

    def count(period: str) -> int:
        return partner_appointment_list(
            partner=partner, period=period, now=current_time, booking_resource_ids=ids
        ).count()

    return StaffCounts(
        requests=count(PARTNER_LIST_REQUESTS),
        today=count(PARTNER_LIST_TODAY),
        tomorrow=count(PARTNER_LIST_TOMORROW),
        failed=failed_notifications_visible_to_partner(partner)
        .filter(appointment__booking_resource_id__in=ids)
        .count(),
        conflicts=sum(
            1
            for conflict in upcoming_schedule_conflicts_for_partner(
                partner=partner, now=current_time
            )
            if conflict.appointment.booking_resource_id in ids
        ),
    )
