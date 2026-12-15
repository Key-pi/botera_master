"""Master endpoints of the App API: summary, calendar, working lists, appointment card.

The actor is the linked master (``PartnerTelegramContact.user``); every change goes
through the owner services with that user, which re-check partner access. What the
card offers comes from ``appointment_actions``, the same answer the master bot and
admin use (``ARCHITECTURE_DECISIONS.md`` > Channel Parity). Objects of another
partner are 404.

Buttons that act on something replaceable carry its id, as in the bot: a proposal
answer or withdrawal names the proposal, and adding debts sends the digest of the
debts that were shown. A stale one gets ``409`` and the app reloads the card.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Max
from django.http import Http404
from django.utils import timezone, translation
from ninja import Header, Router, Status

from apps.accounts.models import User
from apps.app_api.actors import master_user, session_language, staff_access
from apps.app_api.common import (
    dates_out,
    parse_date,
    parse_datetime,
    parse_uuids,
    proposal_out,
    selected_calendar,
    slots_out,
    uuid_or_404,
)
from apps.app_api.errors import AppApiError
from apps.app_api.idempotency import run_idempotent
from apps.app_api.master_schemas import (
    CalendarOut,
    ChangeIn,
    ChangeOut,
    ConversationIn,
    ConversationOut,
    ConversationPageOut,
    CorrectStatusIn,
    DebtsIn,
    FailedNotificationsOut,
    MasterAppointmentDetailOut,
    MasterAppointmentPageOut,
    MasterServiceOut,
    MasterSummaryOut,
    MoveMasterIn,
    MoveMastersOut,
    NewBookingIn,
    NewBookingOptionsOut,
    NoteIn,
    PenaltyIn,
    ProposeTimesIn,
    StatusIn,
)
from apps.app_api.schemas import DatesOut, ErrorOut, SlotsOut
from apps.appointments.actions import appointment_actions
from apps.appointments.client_booking import (
    available_booking_slots,
    available_master_reschedule_dates,
    available_master_reschedule_slots,
    available_requested_alternative_dates,
    available_requested_alternative_slots,
    booking_horizon,
    create_master_reschedule_proposal,
    create_requested_alternative_proposal,
)
from apps.appointments.direct_changes import change_appointment_directly
from apps.appointments.master_moves import (
    actor_may_offer_master_move,
    master_move_options,
    move_appointment_to_master,
)
from apps.appointments.models import Appointment
from apps.appointments.proposals import (
    accept_appointment_proposal_option_as_partner,
    cancel_appointment_proposal,
    create_appointment_change_proposal,
    decline_appointment_proposal_as_partner,
)
from apps.appointments.selectors import (
    PARTNER_LIST_REQUESTS,
    PARTNER_LIST_TODAY,
    PARTNER_LIST_TOMORROW,
    PARTNER_LIST_UPCOMING,
    appointment_for_partner_by_id,
    appointment_proposal_for_partner_by_id,
    partner_appointment_list,
)
from apps.appointments.services import (
    FINAL_APPOINTMENT_STATUSES,
    AppointmentServiceItemInput,
    correct_final_appointment_status,
    create_manual_appointment_with_client,
    transition_appointment_status,
    update_appointment_private_master_note,
)
from apps.audit.presentation import LocalActivityRow, appointment_activity_rows
from apps.bot.notification_failures import delivery_failure_reason_key
from apps.catalog.selectors import active_services_for_booking, services_for_partner
from apps.clients.selectors import client_profiles_for_partner
from apps.finance.models import Penalty
from apps.finance.selectors import penalties_fingerprint, penalty_for_partner_by_id
from apps.finance.services import (
    apply_penalties_to_appointment,
    create_late_arrival_penalty_for_appointment,
    create_late_cancel_penalty_for_appointment,
    create_no_show_penalty_for_appointment,
    settle_active_penalty_applications_for_appointment,
    waive_penalty_no_longer_matching_status,
)
from apps.messaging.models import ConversationMessage
from apps.messaging.selectors import messages_for_client, messages_for_partner
from apps.messaging.services import create_master_reply_to_client
from apps.notifications.models import ScheduledNotification
from apps.notifications.selectors import (
    failed_notifications_visible_to_partner,
    notification_for_partner_by_id,
)
from apps.notifications.services import resend_failed_notification
from apps.schedule.models import BookingResource
from apps.schedule.selectors import (
    CALENDAR_VIEW_WEEK,
    CALENDAR_VIEWS,
    active_booking_resources_for_partner,
    master_service_terms,
    partner_calendar_snapshot,
)
from apps.team.access import ensure_client_permission
from apps.team.models import TeamMember
from apps.team.selectors import staff_workspace_counts
from core.timezones import get_zone

router = Router(tags=["master"])
# A calendar opens with either right; without bookings.view it shows no bookings.
CALENDAR_CODES = ("bookings.view", "schedule.hours")
ERRORS = {400: ErrorOut, 401: ErrorOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut, 422: ErrorOut}
LIST_PAGE_SIZE = 20
WORKING_LISTS = (
    PARTNER_LIST_REQUESTS,
    PARTNER_LIST_TODAY,
    PARTNER_LIST_TOMORROW,
    PARTNER_LIST_UPCOMING,
)


# Summary and calendar --------------------------------------------------------------


@router.get(
    "/summary",
    response={200: MasterSummaryOut, **ERRORS},
    summary="Counts for the master's home: today, tomorrow, requests, conflicts",
)
def summary(request):
    access = staff_access(request.auth)
    partner = request.auth.partner
    counts = staff_workspace_counts(partner=partner, access=access)
    return {
        "today": timezone.localdate(timezone=get_zone(partner.timezone)).isoformat(),
        "today_count": counts.today,
        "tomorrow_count": counts.tomorrow,
        "request_count": counts.requests,
        "conflict_count": counts.conflicts,
        "failed_notification_count": counts.failed,
        "message_count": _recent_client_message_count(request, access),
    }


def _recent_client_message_count(request, access) -> int:
    if access.scope("bookings.message") is None:
        return 0
    return (
        _messageable_messages(request)
        .filter(
            direction=ConversationMessage.Direction.CLIENT_TO_MASTER,
            created_at__gte=timezone.now() - timedelta(days=3),
        )
        .count()
    )


@router.get(
    "/calendar",
    response={200: CalendarOut, **ERRORS},
    summary="Day, week, or month of the calendar (windows, blocked time, appointments)",
)
def calendar(
    request, view: str = CALENDAR_VIEW_WEEK, date: str | None = None, master: str | None = None
):
    access = staff_access(request.auth)
    partner = request.auth.partner
    if view not in CALENDAR_VIEWS:
        raise ValidationError({"view": "Use day, week, or month."})
    local_today = timezone.localdate(timezone=get_zone(partner.timezone))
    selected = parse_date(date) if date else local_today
    booking_resource = selected_calendar(request, master, codes=CALENDAR_CODES)
    # Working hours without the right to see bookings: the calendar shows no bookings.
    shows_bookings = access.can("bookings.view", booking_resource_id=booking_resource.id)
    snapshot = partner_calendar_snapshot(
        partner=partner,
        booking_resource=booking_resource,
        selected_date=selected,
        view=view,
    )
    now = timezone.now()
    conflicted = snapshot.conflicted_appointment_ids
    return {
        "view": snapshot.view,
        "focus_date": snapshot.focus_date.isoformat(),
        "period_start": snapshot.period_start.isoformat(),
        "period_end": snapshot.period_end.isoformat(),
        "previous_date": snapshot.previous_period_start.isoformat(),
        "next_date": snapshot.next_period_start.isoformat(),
        "today_date": local_today.isoformat(),
        "master_id": str(booking_resource.id),
        "master_name": booking_resource.name,
        "can_edit_hours": access.can("schedule.hours", booking_resource_id=booking_resource.id),
        "days": [
            {
                "date": day.day.isoformat(),
                "is_today": day.is_today,
                "entries": [
                    calendar_entry_out(entry, now=now, conflicted=conflicted)
                    for entry in day.entries
                    if shows_bookings or entry.kind != "appointment"
                ],
            }
            for day in snapshot.days
        ],
    }


# Working lists and the appointment card --------------------------------------------


@router.get(
    "/appointments",
    response={200: MasterAppointmentPageOut, **ERRORS},
    summary="Working list: requests, today, tomorrow, or upcoming",
)
def appointment_list(
    request, period: str = PARTNER_LIST_REQUESTS, page: int = 1, master: str | None = None
):
    access = staff_access(request.auth)
    if period not in WORKING_LISTS:
        raise ValidationError({"period": "Use requests, today, tomorrow, or upcoming."})
    resource_ids = access.resource_ids("bookings.view")
    if master:
        # A salon's lists narrowed to one master (only a calendar the role may see).
        resource_ids = {selected_calendar(request, master, codes=("bookings.view",)).id}
    paginator = Paginator(
        partner_appointment_list(
            partner=request.auth.partner,
            period=period,
            booking_resource_ids=resource_ids,
        ),
        LIST_PAGE_SIZE,
    )
    page_obj = paginator.get_page(page)
    return {
        "items": [appointment_summary_out(item) for item in page_obj.object_list],
        "page": page_obj.number,
        "total_pages": paginator.num_pages,
        "total_items": paginator.count,
    }


@router.get(
    "/appointments/{appointment_id}",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="One appointment with the actions available now",
)
def appointment_detail(request, appointment_id: str):
    return _reloaded_detail(request, _appointment(request, appointment_id))


@router.post(
    "/appointments/{appointment_id}/status",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Confirm or decline a request; complete, no-show, or cancel",
)
def change_status(request, appointment_id: str, payload: StatusIn):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    actions = appointment_actions(appointment)
    if (
        appointment.status in FINAL_APPOINTMENT_STATUSES
        or payload.target not in actions.status_targets
    ):
        raise ValidationError({"target": "This status change is not available now."})
    transition_appointment_status(
        actor=actor,
        appointment=appointment,
        new_status=payload.target,
        reason=payload.reason,
    )
    return _reloaded_detail(request, appointment)


@router.post(
    "/appointments/{appointment_id}/correct-status",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Correct a final status (a reason is required)",
)
def correct_status(request, appointment_id: str, payload: CorrectStatusIn):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    if payload.target not in appointment_actions(appointment).correction_targets:
        raise ValidationError({"target": "This correction is not available now."})
    correct_final_appointment_status(
        actor=actor,
        appointment=appointment,
        new_status=payload.target,
        reason=payload.reason,
        client_visible_reason=payload.client_message,
    )
    return _reloaded_detail(request, appointment)


@router.put(
    "/appointments/{appointment_id}/note",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Replace the private note (the client never sees it)",
)
def private_note(request, appointment_id: str, payload: NoteIn):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    update_appointment_private_master_note(
        actor=actor,
        appointment=appointment,
        private_master_note=payload.note,
    )
    return _reloaded_detail(request, appointment)


@router.get(
    "/appointments/{appointment_id}/move-masters",
    response={200: MoveMastersOut, **ERRORS},
    summary="Salon: masters this booking can go to now (they do every service and are free)",
)
def move_masters(request, appointment_id: str):
    appointment = _appointment(request, appointment_id)
    options = master_move_options(actor=master_actor(request), appointment=appointment)
    return {
        "masters": [{"id": str(master.id), "name": master.name} for master in options.masters],
        "blocked": options.blocked_code,
    }


@router.post(
    "/appointments/{appointment_id}/move-master",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Salon: give the booking to another master (time, services and price stay)",
)
def move_master(request, appointment_id: str, payload: MoveMasterIn):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    master = BookingResource.objects.filter(
        partner=request.auth.partner, id=uuid_or_404(payload.master_id)
    ).first()
    if master is None:
        raise Http404
    moved = move_appointment_to_master(
        actor=actor, appointment=appointment, booking_resource=master, reason=payload.reason
    )
    return _reloaded_detail(request, moved)


# New booking by staff -------------------------------------------------------------


def _manageable_masters(request):
    access = staff_access(request.auth)
    return [
        master
        for master in active_booking_resources_for_partner(request.auth.partner)
        if access.can("bookings.manage", booking_resource_id=master.id)
    ]


def _booking_master(request, master_id: str | None):
    masters = _manageable_masters(request)
    if not masters:
        raise AppApiError(status=403, code="forbidden", message="This role does not allow that.")
    if not master_id:
        return masters[0]
    wanted = uuid_or_404(master_id)
    master = next((item for item in masters if item.id == wanted), None)
    if master is None:
        raise Http404
    return master


@router.get(
    "/booking-options",
    response={200: NewBookingOptionsOut, **ERRORS},
    summary="Staff booking: the calendars the role manages and the master's services and terms",
)
def booking_options(request, master: str | None = None):
    partner = request.auth.partner
    chosen = _booking_master(request, master)
    services = list(
        services_for_partner(partner)
        .filter(is_active=True, category__is_active=True)
        .order_by("category__sort_order", "category__name", "sort_order", "name")
    )
    offered = []
    for service in services:
        terms = master_service_terms(partner=partner, master=chosen, services=(service,))
        if terms is None:
            continue
        offered.append(
            {
                "id": str(service.id),
                "name": service.name,
                "category_name": service.category.name,
                "price_amount": terms[0].price_amount,
                "duration_minutes": terms[0].duration_minutes,
                "currency": service.currency,
            }
        )
    access = staff_access(request.auth)
    return {
        "masters": [
            {"id": str(item.id), "name": item.name} for item in _manageable_masters(request)
        ],
        "master_id": str(chosen.id),
        "services": offered,
        "can_pick_client": access.scope("clients.view") is not None,
    }


@router.get(
    "/booking-slots",
    response={200: SlotsOut, **ERRORS},
    summary="Staff booking: free start times for the master and services on a date (a hint)",
)
def booking_slots(request, master: str, date: str, service_ids: str):
    chosen = _booking_master(request, master)
    local_date = parse_date(date)
    ids = parse_uuids([item for item in service_ids.split(",") if item], field="service_ids")
    options = available_booking_slots(
        partner=request.auth.partner,
        selected_service_ids=ids,
        local_date=local_date,
        booking_resource=chosen,
        per_page=None,
    )
    return slots_out(local_date, options.items)


@router.post(
    "/appointments",
    response={201: MasterAppointmentDetailOut, 200: MasterAppointmentDetailOut, **ERRORS},
    summary="Staff booking: create a confirmed booking (and a client), as the admin does",
)
def create_booking(
    request,
    payload: NewBookingIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    chosen = _booking_master(request, payload.master_id)
    client_profile = None
    if payload.client_id:
        client_profile = (
            client_profiles_for_partner(partner).filter(id=uuid_or_404(payload.client_id)).first()
        )
        if client_profile is None:
            raise Http404
        try:
            ensure_client_permission(actor, client_profile, "clients.view", change=False)
        except PermissionDenied as exc:
            raise Http404 from exc
    services = {
        service.id: service
        for service in services_for_partner(partner).filter(
            id__in=parse_uuids(payload.service_ids, field="service_ids")
        )
    }
    ids = parse_uuids(payload.service_ids, field="service_ids")
    if len(services) != len(set(ids)):
        raise ValidationError({"service_ids": "Choose services of this salon."})
    try:
        clock = datetime.strptime(payload.time, "%H:%M").time()
    except ValueError as exc:
        raise ValidationError({"time": "Use HH:MM."}) from exc
    start_at = datetime.combine(
        parse_date(payload.date), clock, tzinfo=get_zone(partner.timezone)
    )

    def handler():
        appointment = create_manual_appointment_with_client(
            actor=actor,
            partner=partner,
            booking_resource=chosen,
            start_at=start_at,
            service_items=[
                AppointmentServiceItemInput(service=services[item], sort_order=index)
                for index, item in enumerate(ids)
            ],
            client_profile=client_profile,
            new_client_name="" if client_profile else payload.new_client_name,
            new_client_phone="" if client_profile else payload.new_client_phone,
            client_comment=payload.client_comment,
            private_master_note=payload.private_note,
        )
        return 201, _reloaded_detail(request, appointment)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="staff-booking", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


# Conversations with clients -------------------------------------------------------

CONVERSATION_PAGE_SIZE = 20
CONVERSATION_HISTORY = 50


def _messageable_messages(request):
    """Messages of clients this role may write to (``bookings.message``)."""

    access = staff_access(request.auth)
    if access.scope("bookings.message") is None:
        raise AppApiError(status=403, code="forbidden", message="This role does not allow that.")
    messages = messages_for_partner(request.auth.partner)
    own = access.resource_ids("bookings.message")
    if own is not None:
        messages = messages.filter(
            client_profile__appointments__booking_resource_id__in=own
        ).distinct()
    return messages


@router.get(
    "/conversations",
    response={200: ConversationPageOut, **ERRORS},
    summary="Clients who wrote or were written to, latest first",
)
def conversations(request, page: int = 1):
    latest = (
        _messageable_messages(request)
        .order_by()
        .values("client_profile_id")
        .annotate(last_at=Max("created_at"))
        .order_by("-last_at")
    )
    paginator = Paginator(latest, CONVERSATION_PAGE_SIZE)
    current = paginator.get_page(page)
    ids = [row["client_profile_id"] for row in current.object_list]
    last_by_client = {}
    for message in (
        messages_for_partner(request.auth.partner)
        .filter(client_profile_id__in=ids)
        .order_by("client_profile_id", "-created_at")
    ):
        last_by_client.setdefault(message.client_profile_id, message)
    return {
        "items": [
            {
                "client_id": str(client_id),
                "client_name": last_by_client[client_id].client_profile.display_name,
                "last_text": last_by_client[client_id].text[:200],
                "last_direction": last_by_client[client_id].direction,
                "last_at": last_by_client[client_id].created_at.isoformat(),
            }
            for client_id in ids
            if client_id in last_by_client
        ],
        "page": current.number,
        "has_next": current.has_next(),
    }


@router.get(
    "/conversations/{client_id}",
    response={200: ConversationOut, **ERRORS},
    summary="The conversation with one client",
)
def conversation(request, client_id: str):
    return _conversation_out(_conversation_client(request, client_id))


@router.post(
    "/conversations/{client_id}",
    response={200: ConversationOut, **ERRORS},
    summary="Write to the client through the bot (send the Idempotency-Key header)",
)
def write_to_client(
    request,
    client_id: str,
    payload: ConversationIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    profile = _conversation_client(request, client_id)

    def handler():
        create_master_reply_to_client(actor=actor, client_profile=profile, text=payload.text)
        return 200, _conversation_out(profile)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope="staff-message",
        payload={"client": client_id, **payload.dict()},
        handler=handler,
    )
    return Status(status, body)


def _conversation_client(request, client_id: str):
    actor = master_actor(request)  # a client is refused before anything is looked up
    profile = (
        client_profiles_for_partner(request.auth.partner)
        .select_related("telegram_identity")
        .filter(id=uuid_or_404(client_id))
        .first()
    )
    if profile is None:
        raise Http404
    try:
        ensure_client_permission(actor, profile, "bookings.message", change=False)
    except PermissionDenied as exc:
        raise Http404 from exc
    return profile


def conversation_messages_out(profile) -> list[dict]:
    recent = list(messages_for_client(profile).order_by("-created_at")[:CONVERSATION_HISTORY])
    return [
        {
            "id": str(message.id),
            "direction": message.direction,
            "text": message.text,
            "created_at": message.created_at.isoformat(),
            "delivery_status": message.delivery_status,
            "author_name": _author_name(message),
        }
        for message in reversed(recent)
    ]


def _author_name(message) -> str:
    author = message.created_by
    if author is None:
        return ""
    member = TeamMember.objects.filter(user=author, partner=message.partner).first()
    return member.name if member is not None else ""


def _conversation_out(profile) -> dict:
    return {
        "client_id": str(profile.id),
        "client_name": profile.display_name,
        "can_reply": bool(profile.telegram_identity_id) and not profile.bot_unreachable,
        "messages": conversation_messages_out(profile),
    }


# Proposing new times ----------------------------------------------------------------


@router.get(
    "/appointments/{appointment_id}/times/dates",
    response={200: DatesOut, **ERRORS},
    summary="Dates with free slots to offer (alternatives for a request, a move otherwise)",
)
def time_dates(request, appointment_id: str):
    actor = master_actor(request)
    partner = request.auth.partner
    appointment = _appointment(request, appointment_id)
    now = timezone.now()
    horizon = booking_horizon(partner=partner, now=now)
    finder = (
        available_requested_alternative_dates
        if appointment.status == Appointment.Status.REQUESTED
        else available_master_reschedule_dates
    )
    page = finder(
        actor=actor,
        partner=partner,
        appointment=appointment,
        start_date=horizon.start_date,
        days=horizon.days,
        per_page=None,
        now=now,
    )
    return dates_out(horizon, page.items)


@router.get(
    "/appointments/{appointment_id}/times/slots",
    response={200: SlotsOut, **ERRORS},
    summary="Free slots to offer on a date",
)
def time_slots(request, appointment_id: str, date: str):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    local_date = parse_date(date)
    finder = (
        available_requested_alternative_slots
        if appointment.status == Appointment.Status.REQUESTED
        else available_master_reschedule_slots
    )
    page = finder(
        actor=actor,
        partner=request.auth.partner,
        appointment=appointment,
        local_date=local_date,
        per_page=None,
    )
    return slots_out(local_date, page.items)


@router.post(
    "/appointments/{appointment_id}/times",
    response={201: MasterAppointmentDetailOut, 200: MasterAppointmentDetailOut, **ERRORS},
    summary="Propose up to 5 times to the client (send the Idempotency-Key header)",
)
def propose_times(
    request,
    appointment_id: str,
    payload: ProposeTimesIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)

    def handler():
        appointment = _appointment(request, appointment_id)
        create = (
            create_requested_alternative_proposal
            if appointment.status == Appointment.Status.REQUESTED
            else create_master_reschedule_proposal
        )
        create(
            actor=actor,
            partner=request.auth.partner,
            appointment=appointment,
            selected_start_ats=[parse_datetime(value) for value in payload.start_ats],
        )
        return 201, _reloaded_detail(request, appointment)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope=f"master-times:{appointment_id}",
        payload=payload.dict(),
        handler=handler,
    )
    return Status(status, body)


# Changing services, price, duration, comment -----------------------------------------


@router.get(
    "/services",
    response={200: list[MasterServiceOut], **ERRORS},
    summary="Active catalog services for the change editor",
)
def services(request):
    master_actor(request)
    return [
        {
            "id": str(service.id),
            "category_name": service.category.name,
            "name": service.name,
            "description": service.description,
            "price_amount": service.price_amount,
            "currency": service.currency,
            "duration_minutes": service.duration_minutes,
        }
        for service in active_services_for_booking(request.auth.partner).order_by(
            "category__sort_order",
            "category__name",
            "sort_order",
            "name",
        )
    ]


@router.post(
    "/appointments/{appointment_id}/changes",
    response={201: ChangeOut, 200: ChangeOut, **ERRORS},
    summary="Propose new services, prices, durations, or comment; saved directly for a "
    "client the bot cannot reach (send the Idempotency-Key header)",
)
def change_appointment(
    request,
    appointment_id: str,
    payload: ChangeIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner

    def handler():
        appointment = _appointment(request, appointment_id)
        actions = appointment_actions(appointment)
        items = [
            _line_input(partner=partner, appointment=appointment, line=line, index=index)
            for index, line in enumerate(payload.lines)
        ]
        if actions.can_propose_changes:
            create_appointment_change_proposal(
                actor=actor,
                appointment=appointment,
                start_at=appointment.start_at,
                service_items=items,
                client_comment=payload.comment,
                message=payload.message,
            )
            proposed = True
        elif actions.can_change_directly:
            change_appointment_directly(
                actor=actor,
                appointment=appointment,
                start_at=appointment.start_at,
                service_items=items,
                client_comment=payload.comment,
                reason=payload.message,
            )
            proposed = False
        else:
            raise ValidationError({"appointment": "This appointment cannot be changed now."})
        return 201, {"appointment": _reloaded_detail(request, appointment), "proposed": proposed}

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope=f"master-change:{appointment_id}",
        payload=payload.dict(),
        handler=handler,
    )
    return Status(status, body)


# Proposals: withdraw the master's own, answer the client's ---------------------------


@router.post(
    "/proposals/{proposal_id}/withdraw",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Withdraw the master's pending proposal",
)
def withdraw_proposal(request, proposal_id: str):
    actor = master_actor(request)
    proposal = _proposal(request, proposal_id)
    live = appointment_actions(proposal.appointment).pending_master_proposal
    if live is None or live.id != proposal.id:
        raise AppApiError(status=409, code="proposal_outdated", message="Reload the appointment.")
    cancel_appointment_proposal(actor=actor, proposal=live)
    return _reloaded_detail(request, proposal.appointment)


@router.post(
    "/proposals/{proposal_id}/accept",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Accept the client's reschedule request",
)
def accept_client_request(request, proposal_id: str):
    actor = master_actor(request)
    live = _live_client_request(request, proposal_id)
    option = live.options.order_by("sort_order", "id").first()
    if option is None:
        raise ValidationError({"proposal": "The request has no time to accept."})
    accept_appointment_proposal_option_as_partner(actor=actor, option=option)
    return _reloaded_detail(request, live.appointment)


@router.post(
    "/proposals/{proposal_id}/decline",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Decline the client's reschedule request",
)
def decline_client_request(request, proposal_id: str):
    actor = master_actor(request)
    live = _live_client_request(request, proposal_id)
    decline_appointment_proposal_as_partner(actor=actor, proposal=live)
    return _reloaded_detail(request, live.appointment)


# Penalties and debts ------------------------------------------------------------------


@router.post(
    "/appointments/{appointment_id}/penalties",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Charge the no-show, late-arrival, or late-cancellation penalty offered",
)
def create_penalty(request, appointment_id: str, payload: PenaltyIn):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    if appointment_actions(appointment).penalty_offer(payload.reason) is None:
        raise ValidationError({"reason": "This penalty is not available now."})
    if payload.reason == Penalty.Reason.NO_SHOW:
        create_no_show_penalty_for_appointment(
            actor=actor,
            appointment=appointment,
            note=payload.note,
        )
    elif payload.reason == Penalty.Reason.LATE_CANCEL:
        create_late_cancel_penalty_for_appointment(
            actor=actor,
            appointment=appointment,
            note=payload.note,
        )
    else:
        if payload.late_by_minutes is None:
            raise ValidationError({"late_by_minutes": "Say how many minutes late."})
        create_late_arrival_penalty_for_appointment(
            actor=actor,
            appointment=appointment,
            late_by_minutes=payload.late_by_minutes,
            note=payload.note,
        )
    return _reloaded_detail(request, appointment)


@router.post(
    "/appointments/{appointment_id}/penalties/settle",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Mark the debts added to this appointment paid",
)
def settle_penalties(request, appointment_id: str):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    if not appointment_actions(appointment).can_settle_penalties:
        raise ValidationError({"penalties": "No added debts to mark paid."})
    settle_active_penalty_applications_for_appointment(actor=actor, appointment=appointment)
    return _reloaded_detail(request, appointment)


@router.post(
    "/appointments/{appointment_id}/debts",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Add the client's unpaid debts that were shown (send their fingerprint)",
)
def apply_debts(request, appointment_id: str, payload: DebtsIn):
    actor = master_actor(request)
    appointment = _appointment(request, appointment_id)
    debts = appointment_actions(appointment).applicable_debts
    if not debts:
        raise ValidationError({"penalties": "The client has no debts to add."})
    if penalties_fingerprint(debts) != payload.fingerprint:
        raise AppApiError(status=409, code="debts_changed", message="Reload the appointment.")
    apply_penalties_to_appointment(actor=actor, appointment=appointment, penalties=list(debts))
    return _reloaded_detail(request, appointment)


@router.post(
    "/penalties/{penalty_id}/waive-outdated",
    response={200: MasterAppointmentDetailOut, **ERRORS},
    summary="Waive a penalty the corrected status no longer supports",
)
def waive_outdated_penalty(request, penalty_id: str):
    actor = master_actor(request)
    penalty = penalty_for_partner_by_id(
        partner=request.auth.partner,
        penalty_id=uuid_or_404(penalty_id),
    )
    if penalty is None or penalty.source_appointment_id is None:
        raise Http404
    waive_penalty_no_longer_matching_status(actor=actor, penalty=penalty)
    return _reloaded_detail(request, penalty.source_appointment)


# Output and lookup helpers --------------------------------------------------------


def appointment_detail_out(appointment: Appointment, access=None, actor=None) -> dict:
    """The card; with ``access`` (a team member) only the actions the role allows."""

    actions = appointment_actions(appointment)
    resource_id = appointment.booking_resource_id

    def allowed(code: str) -> bool:
        return access is None or access.can(code, booking_resource_id=resource_id)

    can_decide = allowed("bookings.requests")
    can_manage = allowed("bookings.manage")
    can_penalize = allowed("finance.penalties")
    status_allowed = (
        can_decide if appointment.status == Appointment.Status.REQUESTED else can_manage
    )
    profile = appointment.client_profile
    identity = profile.telegram_identity
    offers = []
    for reason, amount_field in (
        (Penalty.Reason.NO_SHOW, "no_show_penalty_amount"),
        (Penalty.Reason.LATE_ARRIVAL, "late_arrival_penalty_amount"),
        (Penalty.Reason.LATE_CANCEL, "late_cancel_penalty_amount"),
    ):
        settings = actions.penalty_offer(reason)
        if settings is not None:
            offers.append(
                {
                    "reason": reason,
                    "amount": getattr(settings, amount_field),
                    "currency": settings.currency,
                    "threshold_minutes": (
                        settings.late_arrival_threshold_minutes
                        if reason == Penalty.Reason.LATE_ARRIVAL
                        else None
                    ),
                }
            )
    return {
        "id": str(appointment.id),
        "status": appointment.status,
        "start_at": appointment.start_at.isoformat(),
        "end_at": appointment.end_at.isoformat(),
        "is_near_fit": appointment.is_near_fit,
        "master_id": str(appointment.booking_resource_id),
        "master_name": appointment.booking_resource.name,
        "client": {
            "name": profile.display_name,
            "phone": profile.phone,
            "telegram_username": identity.username if identity is not None else "",
            "has_telegram": identity is not None,
            "reachable": actions.can_message_client and allowed("bookings.message"),
        },
        "lines": [
            {
                "service_id": str(item.service_id) if item.service_id else None,
                "name": item.service_name_snapshot,
                "description": item.description_snapshot,
                "price_amount": item.price_amount,
                "duration_minutes": item.duration_minutes,
            }
            for item in sorted(
                appointment.service_items.all(),
                key=lambda item: (item.sort_order, item.id),
            )
        ],
        "service_total_amount": appointment.service_total_amount,
        "penalties_total_amount": appointment.penalties_total_amount,
        "total_amount": appointment.total_amount,
        "currency": appointment.currency,
        "comment": appointment.client_comment,
        "private_note": appointment.private_master_note,
        "client_visible_reason": appointment.client_visible_reason,
        "actions": {
            "status_targets": (
                []
                if appointment.status in FINAL_APPOINTMENT_STATUSES or not status_allowed
                else list(actions.status_targets)
            ),
            "correction_targets": list(actions.correction_targets) if can_manage else [],
            "can_propose_time": actions.can_propose_time and status_allowed,
            "can_propose_changes": actions.can_propose_changes and can_manage,
            "can_change_directly": actions.can_change_directly and can_manage,
            "can_edit_private_note": actions.can_edit_private_note and can_manage,
            "can_move_master": actor is not None
            and actor_may_offer_master_move(actor=actor, appointment=appointment),
            "penalty_offers": offers if can_penalize else [],
            "applied_penalty_amount": actions.active_penalty_amount if can_penalize else 0,
            "applicable_debts": (
                [_penalty_out(item) for item in actions.applicable_debts] if can_penalize else []
            ),
            "debts_fingerprint": (
                penalties_fingerprint(actions.applicable_debts)
                if actions.applicable_debts and can_penalize
                else ""
            ),
            "outdated_penalties": (
                [_penalty_out(item) for item in actions.outdated_penalties]
                if can_penalize
                else []
            ),
        },
        "master_proposal": proposal_out(actions.pending_master_proposal, appointment=appointment),
        "client_request": (
            proposal_out(actions.pending_client_request, appointment=appointment)
            if can_manage
            else None
        ),
    }


def master_actor(request) -> User:
    return master_user(request.auth)


def _appointment(request, appointment_id: str) -> Appointment:
    """A booking the signed-in staff member may see; anyone else's reads as not found."""

    access = staff_access(request.auth)  # a client is refused before any lookup
    appointment = appointment_for_partner_by_id(
        partner=request.auth.partner,
        appointment_id=uuid_or_404(appointment_id),
    )
    if appointment is None or not access.can(
        "bookings.view", booking_resource_id=appointment.booking_resource_id
    ):
        raise Http404
    return appointment


def _reloaded_detail(request, appointment: Appointment) -> dict:
    access = staff_access(request.auth)
    appointment = _appointment(request, str(appointment.id))
    detail = appointment_detail_out(
        appointment,
        access=None if access.is_owner else access,
        actor=master_actor(request),
    )
    resource_id = appointment.booking_resource_id
    with translation.override(session_language(request.auth)):
        detail["failed_notifications"] = [
            _failed_notification_out(access, item)
            for item in failed_notifications_visible_to_partner(request.auth.partner).filter(
                appointment=appointment
            )
        ]
        detail["activity"] = activity_out(
            appointment_activity_rows(
                appointment,
                include_penalties=access.can(
                    "finance.penalties", booking_resource_id=resource_id
                ),
            )
        )
    return detail


def activity_out(rows: tuple[LocalActivityRow, ...]) -> list[dict]:
    """Card history for the Mini App; call inside ``translation.override``."""

    return [
        {
            "at": row.created_at.isoformat(),
            "title": str(row.title),
            "actor": str(row.actor),
            "reason": row.reason,
        }
        for row in rows
    ]


# Failed notifications --------------------------------------------------------------


@router.get(
    "/failed-notifications",
    response={200: FailedNotificationsOut, **ERRORS},
    summary="Messages to clients that did not arrive, on the calendars the role sees",
)
def failed_notifications(request):
    access = staff_access(request.auth)
    items = failed_notifications_visible_to_partner(request.auth.partner)
    ids = access.resource_ids("bookings.view")
    if ids is not None:
        # The home count works the same way: only bookings on the member's calendars.
        items = items.filter(appointment__booking_resource_id__in=ids)
    with translation.override(session_language(request.auth)):
        return {"items": [_failed_notification_out(access, item) for item in items[:50]]}


@router.post(
    "/failed-notifications/{notification_id}/resend",
    response={200: FailedNotificationsOut, **ERRORS},
    summary="Send a failed message again (the worker sends it on its next pass)",
)
def resend_notification(request, notification_id: str):
    actor = master_actor(request)
    notification = _failed_notification(request, notification_id)
    try:
        resend_failed_notification(actor=actor, notification=notification)
    except ValidationError as exc:
        raise AppApiError(
            status=409,
            code="notification_not_failed",
            message="This message is not waiting to be sent again.",
        ) from exc
    return failed_notifications(request)


def _failed_notification(request, notification_id: str) -> ScheduledNotification:
    access = staff_access(request.auth)  # a client is refused before any lookup
    notification = notification_for_partner_by_id(
        partner=request.auth.partner, notification_id=uuid_or_404(notification_id)
    )
    if notification is None or notification.team_member_id is not None:
        raise Http404
    appointment = notification.appointment
    visible = (
        access.can("bookings.view", booking_resource_id=appointment.booking_resource_id)
        if appointment is not None
        else access.can_all("bookings.view")
    )
    if not visible:
        raise Http404
    return notification


def _failed_notification_out(access, notification: ScheduledNotification) -> dict:
    appointment = notification.appointment
    profile = notification.client_profile or (
        appointment.client_profile if appointment is not None else None
    )
    can_resend = (
        access.can("bookings.message", booking_resource_id=appointment.booking_resource_id)
        if appointment is not None
        else access.can_all("bookings.message")
    )
    return {
        "id": str(notification.id),
        "type": notification.type,
        "title": str(notification.get_type_display()),
        "reason": delivery_failure_reason_key(notification.last_failure_code),
        "failed_at": notification.updated_at.isoformat(),
        "client_id": str(profile.id) if profile is not None else None,
        "client_name": profile.display_name if profile is not None else "",
        "appointment_id": str(appointment.id) if appointment is not None else None,
        "appointment_start_at": (
            appointment.start_at.isoformat() if appointment is not None else None
        ),
        "can_resend": can_resend,
    }


def _proposal(request, proposal_id: str):
    access = staff_access(request.auth)
    proposal = appointment_proposal_for_partner_by_id(
        partner=request.auth.partner,
        proposal_id=uuid_or_404(proposal_id),
    )
    if proposal is None or not access.can(
        "bookings.view", booking_resource_id=proposal.appointment.booking_resource_id
    ):
        raise Http404
    return proposal


def _live_client_request(request, proposal_id: str):
    proposal = _proposal(request, proposal_id)
    live = appointment_actions(proposal.appointment).pending_client_request
    if live is None or live.id != proposal.id:
        raise AppApiError(status=409, code="request_outdated", message="Reload the appointment.")
    return live


def _line_input(*, partner, appointment, line, index: int) -> AppointmentServiceItemInput:
    service = None
    if line.service_id:
        service_id = parse_uuids([line.service_id], field="service_id")[0]
        # New lines come from the active catalog, as in the bot; a line the appointment
        # already has may keep a service hidden since.
        kept = {item.service_id for item in appointment.service_items.all()}
        services = (
            services_for_partner(partner)
            if service_id in kept
            else active_services_for_booking(partner)
        )
        service = services.filter(id=service_id).first()
        if service is None:
            raise ValidationError({"service_id": "Service is not available."})
    elif not line.name.strip():
        raise ValidationError({"name": "Name the custom service."})
    return AppointmentServiceItemInput(
        service=service,
        service_name="" if service is not None else line.name.strip(),
        description=line.description,
        price_amount=line.price_amount,
        currency=service.currency if service is not None else appointment.currency,
        duration_minutes=line.duration_minutes,
        sort_order=index,
    )


def appointment_summary_out(appointment: Appointment) -> dict:
    return {
        "id": str(appointment.id),
        "status": appointment.status,
        "start_at": appointment.start_at.isoformat(),
        "end_at": appointment.end_at.isoformat(),
        "client_name": appointment.client_profile.display_name,
        "service_names": _service_names(appointment),
        "total_amount": appointment.total_amount,
        "currency": appointment.currency,
        "is_near_fit": appointment.is_near_fit,
        "master_id": str(appointment.booking_resource_id),
        "master_name": appointment.booking_resource.name,
    }


def _service_names(appointment: Appointment) -> list[str]:
    return [
        item.service_name_snapshot
        for item in sorted(
            appointment.service_items.all(), key=lambda item: (item.sort_order, item.id)
        )
    ]


def _penalty_out(penalty: Penalty) -> dict:
    return {
        "id": str(penalty.id),
        "reason": penalty.reason,
        "status": penalty.status,
        "amount": penalty.amount,
        "currency": penalty.currency,
    }


def calendar_entry_out(entry, *, now, conflicted) -> dict:
    record = entry.record
    out = {
        "kind": entry.kind,
        "id": str(record.id),
        "start_at": record.start_at.isoformat(),
        "end_at": record.end_at.isoformat(),
        "continues_before": entry.continues_before,
        "continues_after": entry.continues_after,
        # A window that started is read-only (schedule services); blocked time can be
        # removed until it ends.
        "editable": (
            record.start_at > now
            if entry.kind == "availability"
            else record.end_at > now
            if entry.kind == "blocked"
            else False
        ),
    }
    if entry.kind == "appointment":
        out.update(
            status=record.status,
            client_name=record.client_profile.display_name,
            service_names=_service_names(record),
            has_conflict=record.id in conflicted,
        )
    elif entry.kind == "blocked":
        out["reason"] = record.reason
    return out
