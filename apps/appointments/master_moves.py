"""Move a booking to another master of the same salon (salons phase 4).

The owner (or a team member allowed to manage bookings on both calendars) gives a booking to
another master, for example when a master is ill. The booking keeps its time, services, price
and duration: the client agreed to them, and the owner can change them separately. The new
master must perform every service of the booking, work at that time, and be free.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.selectors import confirmed_appointments_overlapping
from apps.appointments.services import acquire_booking_resource_advisory_lock_if_supported
from apps.audit.services import record_audit_event
from apps.schedule.models import BookingResource, MasterService
from apps.schedule.selectors import (
    _appointment_fits_availability,
    _merge_availability_windows,
    active_booking_resources_for_partner,
    availability_windows_for_resource,
    blocked_times_for_resource,
    schedule_settings_for_partner,
)
from apps.team.access import (
    ensure_appointment_permission,
    ensure_team_permission,
    team_access_for_user,
)

if TYPE_CHECKING:
    from apps.accounts.models import User

MOVABLE_STATUSES = frozenset({Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED})
MAX_MOVE_REASON_LENGTH = 500


def appointment_allows_master_move(appointment: Appointment, *, now: datetime | None = None):
    """A future requested or confirmed booking in a salon with another master."""

    current_time = now or timezone.now()
    return (
        appointment.status in MOVABLE_STATUSES
        and appointment.start_at > current_time
        and active_booking_resources_for_partner(appointment.partner)
        .exclude(id=appointment.booking_resource_id)
        .exists()
    )


def masters_for_move(appointment: Appointment) -> tuple[BookingResource, ...]:
    """Other active masters who perform every service of the booking (time not checked)."""

    service_ids = _service_ids(appointment)
    not_offered = set(
        MasterService.objects.filter(
            booking_resource__partner=appointment.partner,
            service_id__in=service_ids,
            is_offered=False,
        ).values_list("booking_resource_id", flat=True)
    )
    return tuple(
        master
        for master in active_booking_resources_for_partner(appointment.partner)
        if master.id != appointment.booking_resource_id and master.id not in not_offered
    )


@dataclass(frozen=True, slots=True)
class MasterMoveOptions:
    """Who ``actor`` may give the booking to right now, or why nobody (every channel uses this)."""

    masters: tuple[BookingResource, ...]
    blocked_reason: str = ""
    blocked_code: str = ""  # not_movable | pending_proposal | no_free_master (for the Mini App)


def actor_may_offer_master_move(*, actor: User, appointment: Appointment, now=None) -> bool:
    """Show the move action: a movable booking the actor manages, and another calendar they manage.

    Cheap enough for every booking card; who actually fits is ``master_move_options``.
    """

    if not appointment_allows_master_move(appointment, now=now):
        return False
    access = team_access_for_user(actor, appointment.partner)
    if access is None or access.read_only:
        return False
    if not access.can("bookings.manage", booking_resource_id=appointment.booking_resource_id):
        return False
    return any(
        access.can("bookings.manage", booking_resource_id=master.id)
        for master in active_booking_resources_for_partner(appointment.partner)
        if master.id != appointment.booking_resource_id
    )


def master_move_options(
    *, actor: User, appointment: Appointment, now: datetime | None = None
) -> MasterMoveOptions:
    """Masters the actor may manage who do every service, work then and are free.

    The admin, the bot and the Mini App all list these, so a choice offered anywhere passes
    ``move_appointment_to_master`` unless something changed meanwhile.
    """

    if not actor_may_offer_master_move(actor=actor, appointment=appointment, now=now):
        return MasterMoveOptions(
            masters=(),
            blocked_reason=gettext("Only a future requested or confirmed booking can be moved."),
            blocked_code="not_movable",
        )
    if appointment.proposals.filter(status=AppointmentProposal.Status.PENDING).exists():
        return MasterMoveOptions(
            masters=(),
            blocked_reason=gettext("Cancel the pending proposal before moving this booking."),
            blocked_code="pending_proposal",
        )
    access = team_access_for_user(actor, appointment.partner)
    masters = []
    for master in masters_for_move(appointment):
        if not access.can("bookings.manage", booking_resource_id=master.id):
            continue
        try:
            _ensure_master_free(appointment=appointment, booking_resource=master)
        except ValidationError:
            continue
        masters.append(master)
    return MasterMoveOptions(
        masters=tuple(masters),
        blocked_reason=(
            ""
            if masters
            else gettext("No other master does every service of this booking and is free then.")
        ),
        blocked_code="" if masters else "no_free_master",
    )


def move_appointment_to_master(
    *,
    actor: User,
    appointment: Appointment,
    booking_resource: BookingResource,
    reason: str = "",
    now: datetime | None = None,
) -> Appointment:
    """Give the booking to ``booking_resource``; time, services and price stay the same."""

    current_time = now or timezone.now()
    ensure_appointment_permission(actor, appointment, "bookings.manage")
    if booking_resource.partner_id != appointment.partner_id or not booking_resource.is_active:
        raise ValidationError(
            {"booking_resource": gettext("Choose an active master of this salon.")}
        )
    ensure_team_permission(
        actor, appointment.partner, "bookings.manage", booking_resource=booking_resource
    )
    cleaned_reason = (reason or "").strip()
    if len(cleaned_reason) > MAX_MOVE_REASON_LENGTH:
        raise ValidationError({"reason": gettext("Keep the reason under 500 characters.")})

    with transaction.atomic():
        locked = (
            Appointment.objects.select_for_update()
            .select_related("partner", "booking_resource", "client_profile")
            .get(id=appointment.id)
        )
        previous = locked.booking_resource
        if previous.id == booking_resource.id:
            raise ValidationError(
                {"booking_resource": gettext("The booking is already with this master.")}
            )
        if locked.status not in MOVABLE_STATUSES or locked.start_at <= current_time:
            raise ValidationError(
                {
                    "appointment": gettext(
                        "Only a future requested or confirmed booking can be moved."
                    )
                }
            )
        if locked.proposals.filter(status=AppointmentProposal.Status.PENDING).exists():
            raise ValidationError(
                {"appointment": gettext("Cancel the pending proposal before moving this booking.")}
            )
        if booking_resource not in masters_for_move(locked):
            raise ValidationError(
                {
                    "booking_resource": gettext(
                        "This master does not do every service of the booking."
                    )
                }
            )
        acquire_booking_resource_advisory_lock_if_supported(booking_resource)
        _ensure_master_free(appointment=locked, booking_resource=booking_resource)

        locked.booking_resource = booking_resource
        locked.save(update_fields=["booking_resource", "updated_at"])
        record_audit_event(
            partner=locked.partner,
            actor=actor,
            event_type="appointment.master_changed",
            target=locked,
            message="Booking moved to another master.",
            payload={
                "previous_booking_resource_id": str(previous.id),
                "previous_master": previous.name,
                "booking_resource_id": str(booking_resource.id),
                "master": booking_resource.name,
            },
            reason=cleaned_reason,
        )
        appointment_id = locked.id
        transaction.on_commit(lambda: _notify_after_move(appointment_id), robust=True)
    return locked


def _ensure_master_free(*, appointment: Appointment, booking_resource: BookingResource) -> None:
    partner = appointment.partner
    start_at, end_at = appointment.start_at, appointment.end_at
    if confirmed_appointments_overlapping(
        booking_resource=booking_resource,
        start_at=start_at,
        end_at=end_at,
        exclude_appointment=appointment,
    ).exists():
        raise ValidationError(
            {"booking_resource": gettext("This master has another booking then.")}
        )
    if blocked_times_for_resource(
        partner=partner, booking_resource=booking_resource, start_at=start_at, end_at=end_at
    ).exists():
        raise ValidationError({"booking_resource": gettext("This master's time is blocked then.")})
    settings = schedule_settings_for_partner(partner)
    tolerance = timedelta(minutes=settings.near_fit_tolerance_minutes if settings else 0)
    windows = list(
        availability_windows_for_resource(
            partner=partner,
            booking_resource=booking_resource,
            start_at=start_at - timedelta(days=1),
            end_at=end_at + timedelta(days=1),
        )
    )
    if not _appointment_fits_availability(
        appointment=appointment,
        merged_windows=_merge_availability_windows(windows),
        near_fit_tolerance=tolerance,
    ):
        raise ValidationError(
            {"booking_resource": gettext("This master does not work at that time.")}
        )


def _service_ids(appointment: Appointment) -> set:
    return {
        service_id
        for service_id in appointment.service_items.values_list("service_id", flat=True)
        if service_id is not None
    }


def _notify_after_move(appointment_id) -> None:
    from apps.notifications.services import schedule_notifications_after_master_move

    appointment = (
        Appointment.objects.select_related("partner", "booking_resource", "client_profile")
        .filter(id=appointment_id)
        .first()
    )
    if appointment is not None:
        schedule_notifications_after_master_move(appointment)
