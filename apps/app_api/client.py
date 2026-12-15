"""Client endpoints of the App API: booking, my appointments, proposals, profile.

Every endpoint resolves the client from the session, loads objects only through
client-scoped selectors, and calls the same services as the client bot
(``ARCHITECTURE_DECISIONS.md`` > Channel Parity). Objects of other clients or
partners are reported as 404.
"""

from __future__ import annotations

from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404
from django.utils import timezone
from ninja import Header, Router, Status

from apps.app_api.actors import client_profile as client_profile_for_session
from apps.app_api.common import (
    dates_out,
    lines_out,
    parse_date,
    parse_datetime,
    parse_uuids,
    proposal_out,
    slots_out,
    uuid_or_404,
)
from apps.app_api.idempotency import run_idempotent
from apps.app_api.schemas import (
    AcceptOptionIn,
    AppointmentDetailOut,
    AppointmentPageOut,
    BookingIn,
    BookingMastersOut,
    BookingResultOut,
    BookingSummaryOut,
    CancelIn,
    CancellationPolicyOut,
    CancelOut,
    CatalogOut,
    ClientConversationOut,
    ClientDebtsOut,
    ClientMessageIn,
    DatesOut,
    ErrorOut,
    MeOut,
    ProfileIn,
    RescheduleOut,
    ServiceSelectionIn,
    SlotsOut,
    StartAtIn,
)
from apps.appointments.actions import client_appointment_actions
from apps.appointments.client_booking import (
    available_booking_dates,
    available_booking_slots,
    available_client_requested_alternative_dates,
    available_client_requested_alternative_slots,
    available_client_reschedule_dates,
    available_client_reschedule_slots,
    booking_horizon,
    booking_masters_for_services,
    build_booking_summary,
    client_appointment_history_page,
    client_future_appointments_page,
    client_reschedule_horizon,
    confirm_client_booking,
    missing_booking_profile_fields,
    reschedule_client_appointment,
    resolve_booking_master,
    select_client_requested_alternative_time,
)
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import (
    accept_appointment_proposal_option,
    decline_appointment_proposal,
)
from apps.appointments.selectors import (
    client_appointment_by_id,
    live_master_proposal_for_client,
    master_proposal_option_for_client,
)
from apps.appointments.services import cancel_appointment_by_client, client_cancellation_policy
from apps.catalog.selectors import active_categories_for_booking, active_services_for_booking
from apps.clients.services import (
    set_marketing_opt_out,
    update_client_profile_language,
    update_client_profile_name_from_telegram,
    update_client_profile_phone_from_telegram,
)
from apps.finance.selectors import outstanding_penalties_for_client
from apps.messaging.selectors import messages_for_client
from apps.messaging.services import create_client_message_to_master
from apps.schedule.selectors import (
    active_booking_resources_for_partner,
    effective_schedule_settings,
    master_service_rows_by_id,
)

router = Router(tags=["client"])
ERRORS = {400: ErrorOut, 401: ErrorOut, 403: ErrorOut, 404: ErrorOut, 409: ErrorOut, 422: ErrorOut}
APPOINTMENT_PAGE_SIZE = 10


# Booking ------------------------------------------------------------------------


@router.get("/catalog", response={200: CatalogOut, **ERRORS}, summary="Bookable services")
def catalog(request, master: str = ""):
    """The salon's services; with ``master`` (salons, master first) only theirs, at their terms."""

    _client(request)
    partner = request.auth.partner
    chosen = resolve_booking_master(partner=partner, booking_resource_id=master) if master else None
    rows = master_service_rows_by_id(chosen) if chosen is not None else {}
    services_by_category: dict = {}
    for service in active_services_for_booking(partner).order_by("sort_order", "name"):
        row = rows.get(service.id)
        if row is not None and not row.is_offered:
            continue
        services_by_category.setdefault(service.category_id, []).append(
            {
                "id": str(service.id),
                "name": service.name,
                "description": service.description,
                "price_amount": row.price_amount
                if row is not None and row.price_amount is not None
                else service.price_amount,
                "currency": service.currency,
                "duration_minutes": row.duration_minutes
                if row is not None and row.duration_minutes is not None
                else service.duration_minutes,
            }
        )
    settings_ = effective_schedule_settings(partner)
    return {
        "categories": [
            {
                "id": str(category.id),
                "name": category.name,
                "services": services_by_category.get(category.id, []),
            }
            for category in active_categories_for_booking(partner)
            if category.id in services_by_category
        ],
        "masters": [
            {"id": str(item.id), "name": item.name, "description": item.description}
            for item in active_booking_resources_for_partner(partner)
        ],
        "booking_flow": settings_.booking_flow,
        "offer_any_master": settings_.offer_any_master,
    }


@router.get(
    "/booking/masters",
    response={200: BookingMastersOut, **ERRORS},
    summary="Masters who perform the chosen services (salons)",
)
def booking_masters(request, services: str):
    _client(request)
    partner = request.auth.partner
    options = booking_masters_for_services(
        partner=partner, selected_service_ids=_service_ids_param(services)
    )
    currency = build_booking_summary(
        partner=partner, selected_service_ids=_service_ids_param(services)
    ).currency
    return {
        "masters": [
            {
                "id": str(option.booking_resource.id),
                "name": option.booking_resource.name,
                "description": option.booking_resource.description,
                "service_total_amount": option.service_total_amount,
                "duration_minutes": option.duration_minutes,
                "currency": currency,
            }
            for option in options
        ],
        "offer_any_master": effective_schedule_settings(partner).offer_any_master,
    }


@router.post(
    "/booking/summary",
    response={200: BookingSummaryOut, **ERRORS},
    summary="Check selected services and total",
)
def booking_summary(request, payload: ServiceSelectionIn):
    profile = _client(request)
    partner = request.auth.partner
    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=parse_uuids(payload.service_ids, field="service_ids"),
        booking_resource=resolve_booking_master(
            partner=partner, booking_resource_id=payload.master_id
        ),
    )
    return {
        "lines": [
            {
                "service_id": str(line.service_id),
                "category_name": line.category_name,
                "name": line.name,
                "price_amount": line.price_amount,
                "currency": line.currency,
                "duration_minutes": line.duration_minutes,
            }
            for line in summary.service_lines
        ],
        "duration_minutes": summary.duration_minutes,
        "service_total_amount": summary.service_total_amount,
        "currency": summary.currency,
        "missing_profile_fields": list(
            missing_booking_profile_fields(partner=partner, client_profile=profile)
        ),
    }


@router.get(
    "/booking/dates",
    response={200: DatesOut, **ERRORS},
    summary="Dates with free slots in the booking horizon",
)
def booking_dates(request, services: str, master: str = ""):
    """``master``: a master's id, ``any`` for any free master, empty for the first master."""

    _client(request)
    partner = request.auth.partner
    now = timezone.now()
    horizon = booking_horizon(partner=partner, now=now)
    page = available_booking_dates(
        partner=partner,
        selected_service_ids=_service_ids_param(services),
        start_date=horizon.start_date,
        days=horizon.days,
        **_master_param(partner, master),
        per_page=None,
        now=now,
    )
    return dates_out(horizon, page.items)


@router.get("/booking/slots", response={200: SlotsOut, **ERRORS}, summary="Free slots on a date")
def booking_slots(request, services: str, date: str, master: str = ""):
    _client(request)
    local_date = parse_date(date)
    partner = request.auth.partner
    page = available_booking_slots(
        partner=partner,
        selected_service_ids=_service_ids_param(services),
        local_date=local_date,
        **_master_param(partner, master),
        per_page=None,
    )
    return slots_out(local_date, page.items)


@router.post(
    "/bookings",
    response={201: BookingResultOut, 200: BookingResultOut, **ERRORS},
    summary="Book (send the Idempotency-Key header)",
)
def create_booking(
    request,
    payload: BookingIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    profile = _client(request)
    partner = request.auth.partner

    def handler():
        result = confirm_client_booking(
            partner=partner,
            client_profile=profile,
            selected_service_ids=parse_uuids(payload.service_ids, field="service_ids"),
            start_at=parse_datetime(payload.start_at),
            booking_resource=resolve_booking_master(
                partner=partner, booking_resource_id=payload.master_id
            ),
            client_comment=payload.comment,
        )
        return 201, {
            "appointment": _appointment_detail(result.appointment),
            "requires_master_confirmation": result.requires_master_confirmation,
            "is_near_fit": result.is_near_fit,
        }

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope="booking",
        payload=payload.dict(),
        handler=handler,
    )
    return Status(status, body)


# My appointments ----------------------------------------------------------------


@router.get(
    "/appointments",
    response={200: AppointmentPageOut, **ERRORS},
    summary="Future bookings, or history (newest first)",
)
def appointments(request, scope: str = "future", page: int = 1):
    profile = _client(request)
    if scope == "future":
        result = client_future_appointments_page(
            client_profile=profile,
            page=page,
            per_page=APPOINTMENT_PAGE_SIZE,
        )
    elif scope == "history":
        result = client_appointment_history_page(
            client_profile=profile,
            page=page,
            per_page=APPOINTMENT_PAGE_SIZE,
        )
    else:
        raise ValidationError({"scope": "Use future or history."})
    return {
        "items": [_appointment_out(item) for item in result.items],
        "page": result.page,
        "total_pages": result.total_pages,
        "total_items": result.total_items,
    }


@router.get(
    "/appointments/{appointment_id}",
    response={200: AppointmentDetailOut, **ERRORS},
    summary="One booking with what the client can do",
)
def appointment_detail(request, appointment_id: str):
    return _appointment_detail(_appointment(request, appointment_id))


@router.get(
    "/appointments/{appointment_id}/cancellation",
    response={200: CancellationPolicyOut, **ERRORS},
    summary="Whether cancelling is allowed now and at what cost",
)
def cancellation_policy(request, appointment_id: str):
    profile = _client(request)
    policy = client_cancellation_policy(
        client_profile=profile,
        appointment=_appointment(request, appointment_id),
    )
    return {
        "allowed": policy.allowed,
        "reason_code": policy.reason_code,
        "requires_penalty_confirmation": policy.requires_penalty_confirmation,
        "penalty_amount": policy.penalty_amount,
        "currency": policy.currency,
        "deadline_hours": policy.deadline_hours,
    }


@router.post(
    "/appointments/{appointment_id}/cancel",
    response={200: CancelOut, **ERRORS},
    summary="Cancel (a late cancellation needs accept_late_penalty)",
)
def cancel(request, appointment_id: str, payload: CancelIn):
    profile = _client(request)
    appointment = _appointment(request, appointment_id)
    policy = client_cancellation_policy(client_profile=profile, appointment=appointment)
    if policy.requires_penalty_confirmation and not payload.accept_late_penalty:
        raise ValidationError(
            {"accept_late_penalty": "This late cancellation needs the penalty to be accepted."}
        )
    result = cancel_appointment_by_client(
        client_profile=profile,
        appointment=appointment,
        accept_late_penalty=payload.accept_late_penalty,
    )
    appointment.refresh_from_db()
    return {
        "appointment": _appointment_detail(appointment),
        "penalty_amount": result.penalty.amount if result.penalty is not None else 0,
    }


@router.get(
    "/appointments/{appointment_id}/reschedule/dates",
    response={200: DatesOut, **ERRORS},
    summary="Dates the confirmed booking can move to",
)
def reschedule_dates(request, appointment_id: str):
    profile = _client(request)
    partner = request.auth.partner
    now = timezone.now()
    horizon = client_reschedule_horizon(partner=partner, now=now)
    page = available_client_reschedule_dates(
        partner=partner,
        client_profile=profile,
        appointment=_appointment(request, appointment_id),
        start_date=horizon.start_date,
        days=horizon.days,
        per_page=None,
        now=now,
    )
    return dates_out(horizon, page.items)


@router.get(
    "/appointments/{appointment_id}/reschedule/slots",
    response={200: SlotsOut, **ERRORS},
    summary="Slots the confirmed booking can move to on a date",
)
def reschedule_slots(request, appointment_id: str, date: str):
    profile = _client(request)
    local_date = parse_date(date)
    page = available_client_reschedule_slots(
        partner=request.auth.partner,
        client_profile=profile,
        appointment=_appointment(request, appointment_id),
        local_date=local_date,
        per_page=None,
    )
    return slots_out(local_date, page.items)


@router.post(
    "/appointments/{appointment_id}/reschedule",
    response={201: RescheduleOut, 200: RescheduleOut, **ERRORS},
    summary="Move the booking or ask the master (send the Idempotency-Key header)",
)
def reschedule(
    request,
    appointment_id: str,
    payload: StartAtIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    profile = _client(request)

    def handler():
        appointment = _appointment(request, appointment_id)
        result = reschedule_client_appointment(
            partner=request.auth.partner,
            client_profile=profile,
            appointment=appointment,
            start_at=parse_datetime(payload.start_at),
        )
        result.appointment.refresh_from_db()
        return 201, {
            "appointment": _appointment_detail(result.appointment),
            "requires_master_confirmation": result.requires_master_confirmation,
        }

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope=f"reschedule:{appointment_id}",
        payload=payload.dict(),
        handler=handler,
    )
    return Status(status, body)


# The master's proposals -----------------------------------------------------------


@router.post(
    "/proposals/{proposal_id}/accept",
    response={200: AppointmentDetailOut, **ERRORS},
    summary="Accept one option of the master's proposal",
)
def accept_proposal(request, proposal_id: str, payload: AcceptOptionIn):
    profile = _client(request)
    proposal = _live_proposal(request, proposal_id)
    option = master_proposal_option_for_client(
        partner=request.auth.partner,
        client_profile=profile,
        option_id=payload.option_id,
    )
    if option is None or option.proposal_id != proposal.id:
        raise Http404
    appointment = accept_appointment_proposal_option(client_profile=profile, option=option)
    appointment.refresh_from_db()
    return _appointment_detail(appointment)


@router.post(
    "/proposals/{proposal_id}/decline",
    response={200: AppointmentDetailOut, **ERRORS},
    summary="Decline the master's proposal",
)
def decline_proposal(request, proposal_id: str):
    profile = _client(request)
    proposal = _live_proposal(request, proposal_id)
    decline_appointment_proposal(client_profile=profile, proposal=proposal)
    appointment = proposal.appointment
    appointment.refresh_from_db()
    return _appointment_detail(appointment)


@router.get(
    "/proposals/{proposal_id}/alternative/dates",
    response={200: DatesOut, **ERRORS},
    summary="Dates for choosing another time instead of the master's options",
)
def alternative_dates(request, proposal_id: str):
    profile = _client(request)
    partner = request.auth.partner
    now = timezone.now()
    horizon = booking_horizon(partner=partner, now=now)
    page = available_client_requested_alternative_dates(
        partner=partner,
        client_profile=profile,
        proposal=_live_proposal(request, proposal_id),
        start_date=horizon.start_date,
        days=horizon.days,
        per_page=None,
        now=now,
    )
    return dates_out(horizon, page.items)


@router.get(
    "/proposals/{proposal_id}/alternative/slots",
    response={200: SlotsOut, **ERRORS},
    summary="Slots for choosing another time on a date",
)
def alternative_slots(request, proposal_id: str, date: str):
    profile = _client(request)
    local_date = parse_date(date)
    page = available_client_requested_alternative_slots(
        partner=request.auth.partner,
        client_profile=profile,
        proposal=_live_proposal(request, proposal_id),
        local_date=local_date,
        per_page=None,
    )
    return slots_out(local_date, page.items)


@router.post(
    "/proposals/{proposal_id}/alternative",
    response={201: RescheduleOut, 200: RescheduleOut, **ERRORS},
    summary="Choose another time (send the Idempotency-Key header)",
)
def choose_alternative(
    request,
    proposal_id: str,
    payload: StartAtIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    profile = _client(request)

    def handler():
        # Inside the handler: success supersedes the proposal, and a retry with the same
        # key must get the stored response instead of 404.
        result = select_client_requested_alternative_time(
            partner=request.auth.partner,
            client_profile=profile,
            proposal=_live_proposal(request, proposal_id),
            start_at=parse_datetime(payload.start_at),
        )
        result.appointment.refresh_from_db()
        return 201, {
            "appointment": _appointment_detail(result.appointment),
            "requires_master_confirmation": result.requires_master_confirmation,
        }

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request,
        scope=f"alternative:{proposal_id}",
        payload=payload.dict(),
        handler=handler,
    )
    return Status(status, body)


# Profile --------------------------------------------------------------------------


# Debts ------------------------------------------------------------------------------


@router.get(
    "/debts",
    response={200: ClientDebtsOut, **ERRORS},
    summary="Unpaid penalties, including ones already added to a booking",
)
def my_debts(request):
    profile = _client(request)
    debts = list(outstanding_penalties_for_client(profile).order_by("-created_at"))
    totals: dict[str, int] = {}
    for debt in debts:
        totals[debt.currency] = totals.get(debt.currency, 0) + debt.amount
    return {
        "items": [
            {
                "id": str(debt.id),
                "reason": debt.reason,
                "status": debt.status,
                "amount": debt.amount,
                "currency": debt.currency,
                "created_at": debt.created_at.isoformat(),
                "late_by_minutes": debt.late_by_minutes,
            }
            for debt in debts
        ],
        "totals": [{"amount": amount, "currency": currency} for currency, amount in totals.items()],
    }


# Messages to the master --------------------------------------------------------------


@router.get(
    "/messages",
    response={200: ClientConversationOut, **ERRORS},
    summary="Your messages with the salon (latest 50)",
)
def my_messages(request):
    profile = _client(request)
    recent = list(messages_for_client(profile).order_by("-created_at")[:50])
    return {
        "messages": [
            {
                "id": str(message.id),
                "direction": message.direction,
                "text": message.text,
                "created_at": message.created_at.isoformat(),
            }
            for message in reversed(recent)
        ]
    }


@router.post(
    "/messages",
    response={201: ClientConversationOut, 200: ClientConversationOut, **ERRORS},
    summary="Write to the salon (send the Idempotency-Key header)",
)
def write_to_salon(
    request,
    payload: ClientMessageIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    profile = _client(request)

    def handler():
        create_client_message_to_master(
            partner=request.auth.partner, client_profile=profile, text=payload.text
        )
        return 201, my_messages(request)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="client-message", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.patch(
    "/profile",
    response={200: MeOut, **ERRORS},
    summary="Update name, phone, language, broadcasts",
)
def update_profile(request, payload: ProfileIn):
    from apps.app_api.api import me_payload

    profile = _client(request)
    with transaction.atomic():
        # All or nothing: a refused phone must not leave a new name saved.
        if payload.name is not None:
            profile = update_client_profile_name_from_telegram(
                client_profile=profile,
                name=payload.name,
            )
        if payload.phone is not None:
            profile = update_client_profile_phone_from_telegram(
                client_profile=profile,
                phone=payload.phone,
            )
        if payload.language is not None:
            profile = update_client_profile_language(
                client_profile=profile,
                language=payload.language,
            )
        if payload.marketing_opt_out is not None:
            profile = set_marketing_opt_out(
                client_profile=profile, opt_out=payload.marketing_opt_out
            )
    return me_payload(request.auth)


# Helpers ----------------------------------------------------------------------------


def _client(request):
    return client_profile_for_session(request.auth)


def _appointment(request, appointment_id: str) -> Appointment:
    appointment = client_appointment_by_id(
        partner=request.auth.partner,
        client_profile=_client(request),
        appointment_id=uuid_or_404(appointment_id),
    )
    if appointment is None:
        raise Http404
    return appointment


def _live_proposal(request, proposal_id: str) -> AppointmentProposal:
    proposal = live_master_proposal_for_client(
        partner=request.auth.partner,
        client_profile=_client(request),
        proposal_id=uuid_or_404(proposal_id),
    )
    if proposal is None:
        raise Http404
    return proposal


def _master_param(partner, value: str) -> dict:
    """Search arguments for a master's id, ``any`` (any free master), or the first master."""

    if value == "any":
        return {"any_master": True}
    return {"booking_resource": resolve_booking_master(partner=partner, booking_resource_id=value)}


def _service_ids_param(value: str) -> list[UUID]:
    values = [item for item in value.split(",") if item]
    if not values or len(values) > 20:
        raise ValidationError({"services": "Choose 1-20 services."})
    return parse_uuids(values, field="services")


def _appointment_out(appointment: Appointment) -> dict:
    return {
        "id": str(appointment.id),
        "status": appointment.status,
        "start_at": appointment.start_at.isoformat(),
        "end_at": appointment.end_at.isoformat(),
        "lines": lines_out(appointment.service_items.all()),
        "service_total_amount": appointment.service_total_amount,
        "penalties_total_amount": appointment.penalties_total_amount,
        "total_amount": appointment.total_amount,
        "currency": appointment.currency,
        "comment": appointment.client_comment,
        "client_visible_reason": appointment.client_visible_reason,
        "master_name": appointment.booking_resource.name,
    }


def _appointment_detail(appointment: Appointment) -> dict:
    actions = client_appointment_actions(appointment)
    return {
        **_appointment_out(appointment),
        "actions": {"can_cancel": actions.can_cancel, "can_reschedule": actions.can_reschedule},
        "master_proposal": proposal_out(actions.pending_master_proposal, appointment=appointment),
        "own_request": proposal_out(actions.pending_own_request, appointment=appointment),
    }
