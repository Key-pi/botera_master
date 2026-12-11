"""Master schedule endpoints: availability windows, blocked time, templates, copy, conflicts.

Times come in as the partner's local date and wall-clock times, the same way the
admin calendar's quick-create form takes them, and every change goes through
``schedule.services`` with the linked master as the actor. Changing or deleting a
window that would leave confirmed appointments outside availability needs
``confirm_conflicts``, as the admin window form asks; the appointments never change
and show up among the schedule conflicts.
"""

from __future__ import annotations

from datetime import datetime, time

from django.core.exceptions import ValidationError
from django.http import Http404
from ninja import Header, Router, Status

from apps.app_api.actors import staff_access
from apps.app_api.common import parse_date, parse_uuids, selected_calendar, uuid_or_404
from apps.app_api.errors import AppApiError
from apps.app_api.idempotency import run_idempotent
from apps.app_api.master import appointment_summary_out, master_actor
from apps.app_api.master_schemas import (
    BlockedTimeIn,
    CalendarEntryOut,
    ConflictActionOut,
    ConflictOut,
    ConflictSelectionIn,
    CopyIn,
    CopyOut,
    MasterAppointmentOut,
    ScheduleIntervalIn,
    TemplateApplyIn,
    TemplateApplyOut,
    TemplateOut,
    WindowUpdateIn,
)
from apps.app_api.schemas import ErrorOut
from apps.schedule.selectors import (
    availability_template_for_partner,
    availability_templates_for_partner,
    availability_window_change_conflicts,
    availability_window_for_partner,
    blocked_time_for_partner,
    upcoming_schedule_conflicts_for_partner,
)
from apps.schedule.services import (
    acknowledge_schedule_conflicts,
    apply_availability_template,
    copy_schedule_day,
    copy_schedule_week,
    create_availability_window,
    create_blocked_time,
    delete_availability_window,
    delete_blocked_time,
    reopen_schedule_conflicts,
    request_schedule_conflict_reschedules,
    update_availability_window,
)
from core.timezones import get_zone

router = Router(tags=["master schedule"])
ERRORS = {400: ErrorOut, 401: ErrorOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut, 422: ErrorOut}
COPY_SCOPES = ("day", "week")
CONFLICT_VIEWS = ("active", "kept")


# Availability windows -------------------------------------------------------------


@router.post(
    "/windows",
    response={201: CalendarEntryOut, 200: CalendarEntryOut, **ERRORS},
    summary="Add an availability window (send the Idempotency-Key header)",
)
def create_window(
    request,
    payload: ScheduleIntervalIn,
    master: str | None = None,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    booking_resource = selected_calendar(request, master, codes=("schedule.hours",))

    def handler():
        start_at, end_at = _interval(partner, payload)
        window = create_availability_window(
            actor=actor,
            partner=partner,
            booking_resource=booking_resource,
            start_at=start_at,
            end_at=end_at,
        )
        return 201, _interval_out("availability", window)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope="schedule-window",
        payload=payload.dict(),
        handler=handler,
    )
    return Status(status, body)


@router.get(
    "/windows/{window_id}/conflicts",
    response={200: list[MasterAppointmentOut], **ERRORS},
    summary="Confirmed appointments a change (or, without times, the deletion) would "
    "leave outside availability",
)
def window_conflicts(
    request,
    window_id: str,
    date: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
):
    master_actor(request)
    window = _window(request, window_id)
    if date is None and start_time is None and end_time is None:
        affected = availability_window_change_conflicts(window=window)
    else:
        start_at, end_at = _interval(
            request.auth.partner,
            ScheduleIntervalIn(
                date=date or "", start_time=start_time or "", end_time=end_time or ""
            ),
        )
        affected = availability_window_change_conflicts(
            window=window,
            start_at=start_at,
            end_at=end_at,
        )
    return [appointment_summary_out(appointment) for appointment in affected]


@router.patch(
    "/windows/{window_id}",
    response={200: CalendarEntryOut, **ERRORS},
    summary="Move or resize a window that has not started",
)
def update_window(request, window_id: str, payload: WindowUpdateIn):
    actor = master_actor(request)
    window = _window(request, window_id)
    start_at, end_at = _interval(request.auth.partner, payload)
    if not payload.confirm_conflicts and availability_window_change_conflicts(
        window=window,
        start_at=start_at,
        end_at=end_at,
    ):
        raise _conflicts_need_confirmation()
    window = update_availability_window(
        actor=actor,
        window=window,
        start_at=start_at,
        end_at=end_at,
    )
    return _interval_out("availability", window)


@router.delete(
    "/windows/{window_id}",
    response={204: None, **ERRORS},
    summary="Delete a window that has not started",
)
def delete_window(request, window_id: str, confirm_conflicts: bool = False):
    actor = master_actor(request)
    window = _window(request, window_id)
    if not confirm_conflicts and availability_window_change_conflicts(window=window):
        raise _conflicts_need_confirmation()
    delete_availability_window(actor=actor, window=window)
    return Status(204, None)


# Blocked time -------------------------------------------------------------------


@router.post(
    "/blocked",
    response={201: CalendarEntryOut, 200: CalendarEntryOut, **ERRORS},
    summary="Block time so no slots are offered there (send the Idempotency-Key header)",
)
def create_blocked(
    request,
    payload: BlockedTimeIn,
    master: str | None = None,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    booking_resource = selected_calendar(request, master, codes=("schedule.hours",))

    def handler():
        start_at, end_at = _interval(partner, payload)
        blocked = create_blocked_time(
            actor=actor,
            partner=partner,
            booking_resource=booking_resource,
            start_at=start_at,
            end_at=end_at,
            reason=payload.reason.strip(),
        )
        return 201, _interval_out("blocked", blocked)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope="schedule-blocked",
        payload=payload.dict(),
        handler=handler,
    )
    return Status(status, body)


@router.delete(
    "/blocked/{blocked_time_id}",
    response={204: None, **ERRORS},
    summary="Remove blocked time",
)
def delete_blocked(request, blocked_time_id: str):
    actor = master_actor(request)
    blocked = blocked_time_for_partner(
        partner=request.auth.partner,
        blocked_time_id=uuid_or_404(blocked_time_id),
    )
    if blocked is None:
        raise Http404
    delete_blocked_time(actor=actor, blocked_time=blocked)
    return Status(204, None)


# Templates and copying ----------------------------------------------------------------


@router.get(
    "/templates",
    response={200: list[TemplateOut], **ERRORS},
    summary="Active weekly templates",
)
def templates(request):
    master_actor(request)
    return [
        {
            "id": str(template.id),
            "name": template.name,
            "windows": [
                {
                    "weekday": window.weekday,
                    "start_time": window.start_time.strftime("%H:%M"),
                    "end_time": window.end_time.strftime("%H:%M"),
                }
                for window in template.windows.order_by("weekday", "start_time")
            ],
        }
        for template in availability_templates_for_partner(
            request.auth.partner,
            include_inactive=False,
        )
    ]


@router.post(
    "/templates/{template_id}/apply",
    response={200: TemplateApplyOut, **ERRORS},
    summary="Create the template's windows for a date range (existing ones are kept)",
)
def apply_template(
    request, template_id: str, payload: TemplateApplyIn, master: str | None = None
):
    actor = master_actor(request)
    partner = request.auth.partner
    template = availability_template_for_partner(
        partner=partner,
        template_id=uuid_or_404(template_id),
    )
    if template is None:
        raise Http404
    created = apply_availability_template(
        actor=actor,
        partner=partner,
        template=template,
        booking_resource=selected_calendar(request, master, codes=("schedule.hours",)),
        start_date=parse_date(payload.start_date, field="start_date"),
        end_date=parse_date(payload.end_date, field="end_date"),
    )
    return {"created_count": len(created)}


@router.post(
    "/copy",
    response={200: CopyOut, **ERRORS},
    summary="Copy a day's or a week's windows and blocked time (never appointments)",
)
def copy_schedule(request, payload: CopyIn, master: str | None = None):
    actor = master_actor(request)
    partner = request.auth.partner
    if payload.scope not in COPY_SCOPES:
        raise ValidationError({"scope": "Use day or week."})
    copy = copy_schedule_day if payload.scope == "day" else copy_schedule_week
    source = parse_date(payload.source_date, field="source_date")
    target = parse_date(payload.target_date, field="target_date")
    arguments = (
        {"source_day": source, "target_day": target}
        if payload.scope == "day"
        else {"source_week_start": source, "target_week_start": target}
    )
    result = copy(
        actor=actor,
        partner=partner,
        booking_resource=selected_calendar(request, master, codes=("schedule.hours",)),
        **arguments,
    )
    return {
        "availability_created": result.availability_created,
        "blocked_created": result.blocked_created,
        "skipped_existing": result.skipped_existing,
    }


# Conflicts ------------------------------------------------------------------------


@router.get(
    "/conflicts",
    response={200: list[ConflictOut], **ERRORS},
    summary="Upcoming confirmed appointments the schedule no longer covers",
)
def conflicts(request, show: str = "active"):
    master_actor(request)
    if show not in CONFLICT_VIEWS:
        raise ValidationError({"show": "Use active or kept."})
    found = upcoming_schedule_conflicts_for_partner(
        partner=request.auth.partner,
        include_acknowledged=show == "kept",
    )
    access = staff_access(request.auth)
    found = [
        conflict
        for conflict in found
        if access.can("bookings.view", booking_resource_id=conflict.appointment.booking_resource_id)
    ]
    return [
        {
            "appointment": appointment_summary_out(conflict.appointment),
            "reasons": list(conflict.reasons),
            "kept": conflict.is_acknowledged,
        }
        for conflict in found
        if conflict.is_acknowledged == (show == "kept")
    ]


@router.post(
    "/conflicts/keep",
    response={200: ConflictActionOut, **ERRORS},
    summary="Keep the selected conflicts as they are",
)
def keep_conflicts(request, payload: ConflictSelectionIn):
    actor = master_actor(request)
    kept = acknowledge_schedule_conflicts(
        actor=actor,
        partner=request.auth.partner,
        appointment_ids=_ids(payload),
    )
    return {"count": len(kept)}


@router.post(
    "/conflicts/reopen",
    response={200: ConflictActionOut, **ERRORS},
    summary="Return conflicts kept as they are to the active list",
)
def reopen_conflicts(request, payload: ConflictSelectionIn):
    actor = master_actor(request)
    count = reopen_schedule_conflicts(
        actor=actor,
        partner=request.auth.partner,
        appointment_ids=_ids(payload),
    )
    return {"count": count}


@router.post(
    "/conflicts/request-reschedule",
    response={200: ConflictActionOut, **ERRORS},
    summary="Ask the selected clients to choose another time",
)
def request_reschedules(request, payload: ConflictSelectionIn):
    actor = master_actor(request)
    result = request_schedule_conflict_reschedules(
        actor=actor,
        partner=request.auth.partner,
        appointment_ids=_ids(payload),
    )
    return {
        "count": result.requested_count,
        "skipped_without_telegram_count": result.skipped_without_telegram_count,
    }


# Helpers ----------------------------------------------------------------------------


def _window(request, window_id: str):
    access = staff_access(request.auth)
    window = availability_window_for_partner(
        partner=request.auth.partner,
        window_id=uuid_or_404(window_id),
    )
    if window is None or not access.can(
        "schedule.hours", booking_resource_id=window.booking_resource_id
    ):
        raise Http404
    return window


def _interval(partner, payload) -> tuple[datetime, datetime]:
    """Turn a local date and wall-clock times into aware datetimes, as the admin form does."""

    day = parse_date(payload.date)
    zone = get_zone(partner.timezone)
    start_at = datetime.combine(day, _time(payload.start_time, field="start_time"), tzinfo=zone)
    end_at = datetime.combine(day, _time(payload.end_time, field="end_time"), tzinfo=zone)
    return start_at, end_at


def _time(value: str, *, field: str) -> time:
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError as exc:
        raise ValidationError({field: "Use HH:MM."}) from exc


def _interval_out(kind: str, record) -> dict:
    return {
        "kind": kind,
        "id": str(record.id),
        "start_at": record.start_at.isoformat(),
        "end_at": record.end_at.isoformat(),
        "continues_before": False,
        "continues_after": False,
        "editable": True,
        "reason": getattr(record, "reason", ""),
    }


def _ids(payload: ConflictSelectionIn) -> list:
    return parse_uuids(payload.appointment_ids, field="appointment_ids")


def _conflicts_need_confirmation() -> AppApiError:
    return AppApiError(
        status=409,
        code="confirm_conflicts",
        message="Confirmed appointments would end up outside availability; confirm to save.",
    )
