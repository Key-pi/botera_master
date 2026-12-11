"""Helpers shared by the client and master routers: parsing and common output shapes."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils import timezone

from apps.app_api.errors import AppApiError
from apps.appointments.models import Appointment, AppointmentProposal


def uuid_or_404(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise Http404 from exc


def parse_uuids(values: list[str], *, field: str) -> list[UUID]:
    try:
        return [UUID(value) for value in values]
    except ValueError as exc:
        raise ValidationError({field: "Use ids the app received."}) from exc


# Dates sent by the app stay within ten years of today; anything farther is a typo or an
# attack and would overflow date arithmetic in the selectors.
MAX_DATE_DISTANCE = timedelta(days=3660)


def parse_date(value: str, *, field: str = "date") -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError({field: "Use YYYY-MM-DD."}) from exc
    check_near_today(parsed, field=field)
    return parsed


def parse_datetime(value: str, *, field: str = "start_at") -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValidationError({field: "Use an ISO 8601 time with an offset."}) from exc
    if timezone.is_naive(parsed):
        raise ValidationError({field: "Use an ISO 8601 time with an offset."})
    check_near_today(parsed.date(), field=field)
    return parsed


def check_near_today(value: date, *, field: str) -> None:
    today = timezone.now().date()
    if abs(value - today) > MAX_DATE_DISTANCE:
        raise ValidationError({field: "Choose a date closer to today."})


def dates_out(horizon, options) -> dict:
    return {
        "horizon_start": horizon.start_date.isoformat(),
        "horizon_days": horizon.days,
        "dates": [
            {
                "date": option.local_date.isoformat(),
                "slot_count": option.slot_count,
                "first_slot_at": option.first_slot_at.isoformat(),
                "has_near_fit": option.has_near_fit,
            }
            for option in options
        ],
    }


def _slot_master(booking_resource) -> dict:
    if booking_resource is None:
        return {}
    return {"master_id": str(booking_resource.id), "master_name": booking_resource.name}


def slots_out(local_date: date, options) -> dict:
    return {
        "date": local_date.isoformat(),
        "slots": [
            {
                "start_at": option.start_at.isoformat(),
                "end_at": option.end_at.isoformat(),
                "is_near_fit": option.is_near_fit,
                **_slot_master(getattr(option, "booking_resource", None)),
            }
            for option in options
        ],
    }


def lines_out(items) -> list[dict]:
    return [
        {
            "name": item.service_name_snapshot,
            "price_amount": item.price_amount,
            "duration_minutes": item.duration_minutes,
        }
        for item in sorted(items, key=lambda item: (item.sort_order, item.id))
    ]


def proposal_out(proposal: AppointmentProposal | None, *, appointment: Appointment):
    if proposal is None:
        return None
    return {
        "id": str(proposal.id),
        "type": proposal.type,
        "expires_at": proposal.expires_at.isoformat(),
        "message": proposal.message,
        "reason": proposal.reason,
        "options": [
            {
                "id": option.id,
                # A change proposal that keeps the time stores no time, and one that keeps
                # the services stores no lines: show the appointment's own, as the bot does.
                "start_at": (option.start_at or appointment.start_at).isoformat(),
                "end_at": (option.end_at or appointment.end_at).isoformat(),
                "is_near_fit": option.is_near_fit,
                "lines": lines_out(option.service_items.all())
                or lines_out(appointment.service_items.all()),
                "service_total_amount": option.service_total_amount,
                # Acceptance keeps the appointment's current debts (2026-12-11).
                "total_amount": option.service_total_amount + appointment.penalties_total_amount,
                "currency": option.currency,
                "comment": option.client_comment if option.changes_client_comment else None,
            }
            for option in proposal.options.order_by("sort_order", "id")
        ],
    }


def selected_calendar(request, master: str | None, *, codes: tuple[str, ...]):
    """The master calendar a staff request works on.

    ``master`` (an id) must be a calendar the actor may use for one of ``codes``; without it,
    the member's own calendar, else the salon's first master, else the first one allowed.
    """

    from apps.app_api.actors import staff_access
    from apps.schedule.selectors import master_for_partner
    from apps.team.selectors import visible_calendars

    partner = request.auth.partner
    access = staff_access(request.auth)
    allowed = visible_calendars(partner=partner, access=access, codes=codes)
    if master:
        calendar = master_for_partner(partner=partner, master_id=uuid_or_404(master))
        if calendar is None or calendar not in allowed:
            raise Http404
        return calendar
    own = next((item for item in allowed if item.id == access.own_resource_id), None)
    first = next((item for item in allowed if item.is_default), None)
    calendar = own or first or (allowed[0] if allowed else None)
    if calendar is None:
        raise AppApiError(
            status=403, code="no_calendar", message="This role has no calendar to show."
        )
    return calendar
