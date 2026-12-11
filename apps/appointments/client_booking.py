from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as datetime_timezone
from typing import TYPE_CHECKING
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.appointments.integration_events import (
    record_appointment_rescheduled,
    record_appointment_status_changed,
)
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import (
    AppointmentProposalOptionInput,
    appointment_allows_time_proposal,
    create_appointment_proposal,
    propose_appointment_times,
)
from apps.appointments.selectors import (
    appointments_for_client,
    confirmed_busy_intervals_for_resource,
)
from apps.appointments.services import (
    AppointmentServiceItemInput,
    acquire_booking_resource_advisory_lock_if_supported,
    cancel_requested_appointment_by_client,
    create_confirmed_appointment,
    create_requested_appointment,
    refresh_confirmed_notifications_after_commit,
)
from apps.audit.services import record_audit_event
from apps.bot.pagination import (
    DEFAULT_TELEGRAM_ENTITY_PAGE_SIZE,
    Page,
    paginate_sequence,
    paginate_telegram_entities,
)
from apps.catalog.models import DEFAULT_CURRENCY, Service, ServiceCategory
from apps.catalog.selectors import active_categories_for_booking, active_services_for_booking
from apps.schedule.models import PartnerScheduleSettings
from apps.schedule.selectors import (
    availability_windows_for_resource,
    blocked_times_for_resource,
    effective_schedule_settings,
    master_for_partner,
    master_service_rows_by_id,
    master_service_terms,
    masters_for_services,
)
from apps.schedule.services import (
    GeneratedSlot,
    TimeInterval,
    generate_available_slots,
    get_or_create_default_booking_resource,
)
from apps.team.access import ensure_appointment_permission
from core.timezones import get_zone, to_partner_time

if TYPE_CHECKING:
    from apps.accounts.models import User
    from apps.clients.models import ClientProfile
    from apps.partners.models import Partner
    from apps.schedule.models import BookingResource


BOOKING_DATES_PAGE_SIZE = 7
BOOKING_MONTHS_PAGE_SIZE = 6
BOOKING_SLOTS_PAGE_SIZE = 8
CLIENT_HISTORY_PAGE_SIZE = 5


@dataclass(frozen=True, slots=True)
class BookingServiceLine:
    """Client-visible snapshot preview for a selected service."""

    service_id: UUID
    category_id: UUID
    category_name: str
    name: str
    description: str
    price_amount: int
    currency: str
    duration_minutes: int


@dataclass(frozen=True, slots=True)
class BookingSummary:
    """Validated booking selection summary before slot/date selection."""

    service_lines: tuple[BookingServiceLine, ...]
    service_inputs: tuple[AppointmentServiceItemInput, ...]
    duration_minutes: int
    service_total_amount: int
    currency: str


@dataclass(frozen=True, slots=True)
class BookingDateOption:
    """A local date that has at least one available slot."""

    local_date: date
    slot_count: int
    first_slot_at: datetime
    has_near_fit: bool


@dataclass(frozen=True, slots=True)
class BookingMonthOption:
    """A local calendar month containing at least one available booking date."""

    month_start: date
    available_date_count: int


@dataclass(frozen=True, slots=True)
class BookingSlotOption:
    """A concrete client-selectable slot."""

    start_at: datetime
    end_at: datetime
    is_near_fit: bool
    # Salons: the master this slot is with (set when searching "any free master").
    booking_resource: BookingResource | None = None


@dataclass(frozen=True, slots=True)
class BookingMasterOption:
    """A master who performs every selected service, with their total price and time."""

    booking_resource: BookingResource
    service_total_amount: int
    duration_minutes: int


@dataclass(frozen=True, slots=True)
class ClientBookingResult:
    """Result of final client confirmation."""

    appointment: Appointment
    requires_master_confirmation: bool
    is_near_fit: bool


@dataclass(frozen=True, slots=True)
class ClientRescheduleResult:
    """Result of a client request to move an existing confirmed appointment."""

    appointment: Appointment
    proposal: AppointmentProposal | None
    previous_start_at: datetime
    requires_master_confirmation: bool
    is_near_fit: bool


@dataclass(frozen=True, slots=True)
class ClientRequestedAlternativeResult:
    """Result of replacing offered request alternatives with the client's own time."""

    appointment: Appointment
    proposal: AppointmentProposal
    previous_start_at: datetime
    requires_master_confirmation: bool
    is_near_fit: bool


@dataclass(frozen=True, slots=True)
class ClientProfileOverview:
    """Small client personal-area summary."""

    client_profile: ClientProfile
    visit_count: int
    future_appointments: Page[Appointment]


BOOKING_PROFILE_FIELD_PHONE = "phone"
# Search windows. Every channel takes them from here (bot, App API).
CLIENT_RESCHEDULE_SEARCH_DAYS = 30


@dataclass(frozen=True, slots=True)
class BookingHorizon:
    """Partner-local dates a booking flow may offer: ``days`` days from ``start_date``."""

    start_date: date
    days: int

    @property
    def end_date(self) -> date:
        return self.start_date + timedelta(days=self.days)


def booking_horizon(*, partner: Partner, now: datetime | None = None) -> BookingHorizon:
    """New bookings, request alternatives, and master proposals: today plus the horizon."""

    current_time = now or timezone.now()
    return BookingHorizon(
        start_date=to_partner_time(current_time, partner.timezone).date(),
        days=effective_schedule_settings(partner).booking_horizon_days,
    )


def client_reschedule_horizon(*, partner: Partner, now: datetime | None = None) -> BookingHorizon:
    """A client moving a confirmed booking searches at most 30 days ahead."""

    horizon = booking_horizon(partner=partner, now=now)
    return BookingHorizon(
        start_date=horizon.start_date,
        days=min(horizon.days, CLIENT_RESCHEDULE_SEARCH_DAYS),
    )


def booking_month_window(
    *,
    partner: Partner,
    month_start: date,
    now: datetime | None = None,
) -> BookingHorizon:
    """The part of one local calendar month that lies inside the booking horizon."""

    if month_start.day != 1:
        raise ValidationError({"month": "Month must start on its first day."})
    horizon = booking_horizon(partner=partner, now=now)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    search_start = max(horizon.start_date, month_start)
    search_end = min(horizon.end_date, next_month)
    if search_start >= search_end:
        raise ValidationError({"month": "Month is outside the booking horizon."})
    return BookingHorizon(start_date=search_start, days=(search_end - search_start).days)


def _paginate(items, *, page: int, per_page: int | None):
    """Telegram-sized pages for the bot; ``per_page=None`` returns everything (App API)."""

    if per_page is None:
        return paginate_sequence(tuple(items), page=1, per_page=max(1, len(items)))
    return paginate_telegram_entities(items, page=page, per_page=per_page)


def booking_category_page(
    *,
    partner: Partner,
    page: int = 1,
    per_page: int | None = DEFAULT_TELEGRAM_ENTITY_PAGE_SIZE,
    booking_resource: BookingResource | None = None,
) -> Page[ServiceCategory]:
    """Return active booking categories in Telegram-safe pages.

    With a master (salons, master first): only categories with a service that master performs.
    """

    categories = tuple(active_categories_for_booking(partner))
    if booking_resource is not None:
        offered = {
            service.category_id
            for service in _services_offered_by(partner=partner, booking_resource=booking_resource)
        }
        categories = tuple(category for category in categories if category.id in offered)
    return _paginate(categories, page=page, per_page=per_page)


def _services_offered_by(*, partner: Partner, booking_resource: BookingResource) -> list[Service]:
    not_offered = {
        service_id
        for service_id, row in master_service_rows_by_id(booking_resource).items()
        if not row.is_offered
    }
    return [
        service for service in active_services_for_booking(partner) if service.id not in not_offered
    ]


def booking_services_page(
    *,
    partner: Partner,
    category: ServiceCategory,
    page: int = 1,
    per_page: int | None = DEFAULT_TELEGRAM_ENTITY_PAGE_SIZE,
    booking_resource: BookingResource | None = None,
) -> Page[Service]:
    """Return active services for one selected category (one master's only, if given)."""

    _validate_category_available_for_booking(partner=partner, category=category)
    services = tuple(
        active_services_for_booking(partner)
        .filter(category=category)
        .order_by("sort_order", "name")
    )
    if booking_resource is not None:
        offered = {
            service.id
            for service in _services_offered_by(partner=partner, booking_resource=booking_resource)
        }
        services = tuple(service for service in services if service.id in offered)
    return _paginate(services, page=page, per_page=per_page)


def build_booking_summary(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    booking_resource: BookingResource | None = None,
) -> BookingSummary:
    """Validate selected services and build a client-visible summary.

    With a master (salons), lines carry that master's own price and duration; without one,
    the catalog's.
    """

    services = _active_services_for_selection(
        partner=partner,
        selected_service_ids=selected_service_ids,
    )
    if booking_resource is not None:
        return _master_booking_summary(
            partner=partner, booking_resource=booking_resource, services=services
        )
    service_lines = tuple(_service_line(service) for service in services)
    service_total_amount = sum(line.price_amount for line in service_lines)
    duration_minutes = sum(line.duration_minutes for line in service_lines)
    currency = _single_currency(line.currency for line in service_lines)

    return BookingSummary(
        service_lines=service_lines,
        service_inputs=tuple(AppointmentServiceItemInput(service=service) for service in services),
        duration_minutes=duration_minutes,
        service_total_amount=service_total_amount,
        currency=currency,
    )


def booking_masters_for_services(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
) -> tuple[BookingMasterOption, ...]:
    """Active masters who perform every selected service, in the salon's order (salons)."""

    services = _active_services_for_selection(
        partner=partner,
        selected_service_ids=selected_service_ids,
    )
    return tuple(
        BookingMasterOption(
            booking_resource=master,
            service_total_amount=sum(term.price_amount for term in terms),
            duration_minutes=sum(term.duration_minutes for term in terms),
        )
        for master, terms in masters_for_services(partner=partner, services=services)
    )


def resolve_booking_master(
    *,
    partner: Partner,
    booking_resource_id: UUID | str | None,
) -> BookingResource:
    """The master a client named, or the salon's first master when none is named.

    Raises when the id is not an active master of this partner, so callback data or a request
    body can never pick another partner's calendar.
    """

    if booking_resource_id in (None, ""):
        return get_or_create_default_booking_resource(partner=partner)
    try:
        master_id = UUID(str(booking_resource_id))
    except (TypeError, ValueError) as exc:
        raise ValidationError({"master": "Unknown master."}) from exc
    master = master_for_partner(partner=partner, master_id=master_id)
    if master is None or not master.is_active:
        raise ValidationError({"master": "Unknown master."})
    return master


def available_booking_dates(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    start_date: date,
    days: int,
    booking_resource: BookingResource | None = None,
    any_master: bool = False,
    page: int = 1,
    per_page: int | None = BOOKING_DATES_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingDateOption]:
    """Return local dates that have slots for the current service selection."""

    if days <= 0:
        raise ValidationError({"days": "Search window must be positive."})

    options = _available_booking_date_options(
        partner=partner,
        selected_service_ids=selected_service_ids,
        start_date=start_date,
        days=days,
        booking_resource=booking_resource,
        any_master=any_master,
        now=now,
    )
    return _paginate(options, page=page, per_page=per_page)


def available_booking_months(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    start_date: date,
    days: int,
    booking_resource: BookingResource | None = None,
    any_master: bool = False,
    page: int = 1,
    per_page: int | None = BOOKING_MONTHS_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingMonthOption]:
    """Return months that contain at least one available date in the horizon."""

    if days <= 0:
        raise ValidationError({"days": "Search window must be positive."})
    date_options = _available_booking_date_options(
        partner=partner,
        selected_service_ids=selected_service_ids,
        start_date=start_date,
        days=days,
        booking_resource=booking_resource,
        any_master=any_master,
        now=now,
    )
    date_counts: dict[date, int] = {}
    for option in date_options:
        month_start = option.local_date.replace(day=1)
        date_counts[month_start] = date_counts.get(month_start, 0) + 1
    months = tuple(
        BookingMonthOption(month_start=month_start, available_date_count=count)
        for month_start, count in sorted(date_counts.items())
    )
    return _paginate(months, page=page, per_page=per_page)


def available_booking_slots(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    local_date: date,
    booking_resource: BookingResource | None = None,
    any_master: bool = False,
    page: int = 1,
    per_page: int | None = BOOKING_SLOTS_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingSlotOption]:
    """Return concrete slots for a selected local date.

    ``any_master`` (salons): every start time at which some suitable master is free; each
    slot names the first such master in the salon's order, with that master's duration.
    """

    if any_master:
        slots = _any_master_slot_options(
            partner=partner,
            selected_service_ids=selected_service_ids,
            local_date=local_date,
            now=now,
        )
        return _paginate(slots, page=page, per_page=per_page)
    booking_resource = booking_resource or get_or_create_default_booking_resource(partner=partner)
    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=selected_service_ids,
        booking_resource=booking_resource,
    )
    slots = tuple(
        _with_master(slot, booking_resource)
        for slot in _slot_options_for_local_date(
            partner=partner,
            booking_resource=booking_resource,
            duration_minutes=summary.duration_minutes,
            local_date=local_date,
            now=now,
        )
    )
    return _paginate(slots, page=page, per_page=per_page)


def confirm_client_booking(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    selected_service_ids: Iterable[UUID | str],
    start_at: datetime,
    booking_resource: BookingResource | None = None,
    client_comment: str = "",
    now: datetime | None = None,
) -> ClientBookingResult:
    """Create requested/confirmed appointment after final client confirmation."""

    if client_profile.partner_id != partner.id:
        raise ValidationError({"client_profile": "Client profile must belong to this partner."})
    _validate_aware_datetime(start_at, "start_at")

    booking_resource = booking_resource or get_or_create_default_booking_resource(partner=partner)
    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=selected_service_ids,
        booking_resource=booking_resource,
    )
    schedule_settings = _schedule_settings_for_booking(partner)
    if BOOKING_PROFILE_FIELD_PHONE in missing_booking_profile_fields(
        partner=partner,
        client_profile=client_profile,
    ):
        raise ValidationError({"phone": "Phone is required before booking."})
    local_date = to_partner_time(start_at, partner.timezone).date()
    matching_slot = _find_matching_slot(
        partner=partner,
        booking_resource=booking_resource,
        summary=summary,
        local_date=local_date,
        start_at=start_at,
        now=now,
    )

    if (
        matching_slot.is_near_fit
        or schedule_settings.confirmation_mode == PartnerScheduleSettings.ConfirmationMode.MANUAL
    ):
        appointment = create_requested_appointment(
            actor=None,
            partner=partner,
            booking_resource=booking_resource,
            client_profile=client_profile,
            start_at=matching_slot.start_at,
            service_items=summary.service_inputs,
            client_comment=client_comment,
            is_near_fit=matching_slot.is_near_fit,
            confirmation_mode_snapshot=schedule_settings.confirmation_mode,
        )
    else:
        appointment = create_confirmed_appointment(
            actor=None,
            partner=partner,
            booking_resource=booking_resource,
            client_profile=client_profile,
            start_at=matching_slot.start_at,
            service_items=summary.service_inputs,
            client_comment=client_comment,
            confirmation_mode_snapshot=schedule_settings.confirmation_mode,
        )

    return ClientBookingResult(
        appointment=appointment,
        requires_master_confirmation=appointment.status == Appointment.Status.REQUESTED,
        is_near_fit=matching_slot.is_near_fit,
    )


def available_client_reschedule_dates(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment: Appointment,
    start_date: date,
    days: int,
    page: int = 1,
    per_page: int | None = BOOKING_DATES_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingDateOption]:
    """Return dates where the existing appointment snapshots fit another slot."""

    if days <= 0:
        raise ValidationError({"days": "Search window must be positive."})
    current_time = now or timezone.now()
    _validate_client_reschedule(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        now=current_time,
    )
    options = _available_date_options_for_duration(
        partner=partner,
        booking_resource=appointment.booking_resource,
        duration_minutes=_appointment_duration_minutes(appointment),
        start_date=start_date,
        days=days,
        exclude_appointment=appointment,
        excluded_start_ats=frozenset({appointment.start_at}),
        now=current_time,
    )
    return _paginate(options, page=page, per_page=per_page)


def available_client_reschedule_slots(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment: Appointment,
    local_date: date,
    page: int = 1,
    per_page: int | None = BOOKING_SLOTS_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingSlotOption]:
    """Return slots for moving one client-owned confirmed appointment."""

    current_time = now or timezone.now()
    _validate_client_reschedule(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        now=current_time,
    )
    slots = _reschedule_slot_options_for_local_date(
        appointment=appointment,
        duration_minutes=_appointment_duration_minutes(appointment),
        local_date=local_date,
        now=current_time,
    )
    return _paginate(slots, page=page, per_page=per_page)


def available_requested_alternative_dates(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
    start_date: date,
    days: int,
    page: int = 1,
    per_page: int | None = BOOKING_DATES_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingDateOption]:
    """Return dates a partner can offer for one requested appointment."""

    if days <= 0:
        raise ValidationError({"days": "Search window must be positive."})
    current_time = now or timezone.now()
    _validate_requested_alternative_access(
        actor=actor,
        partner=partner,
        appointment=appointment,
    )
    options = _available_date_options_for_duration(
        partner=partner,
        booking_resource=appointment.booking_resource,
        duration_minutes=_appointment_duration_minutes(appointment),
        start_date=start_date,
        days=days,
        excluded_start_ats=frozenset({appointment.start_at}),
        now=current_time,
    )
    return _paginate(options, page=page, per_page=per_page)


def available_requested_alternative_slots(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
    local_date: date,
    page: int = 1,
    per_page: int | None = BOOKING_SLOTS_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingSlotOption]:
    """Return concrete slots a partner can offer for one request."""

    current_time = now or timezone.now()
    _validate_requested_alternative_access(
        actor=actor,
        partner=partner,
        appointment=appointment,
    )
    slots = _requested_alternative_slot_options_for_local_date(
        appointment=appointment,
        local_date=local_date,
        now=current_time,
    )
    return _paginate(slots, page=page, per_page=per_page)


def create_requested_alternative_proposal(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
    selected_start_ats: Iterable[datetime],
    now: datetime | None = None,
) -> AppointmentProposal:
    """Offer alternative times for a booking request (Telegram master flow)."""

    if appointment.partner_id != partner.id:
        raise ValidationError({"appointment": "Appointment is not available to this partner."})
    if appointment.status != Appointment.Status.REQUESTED:
        raise ValidationError({"appointment": "Appointment is no longer requested."})
    return propose_appointment_times(
        actor=actor,
        appointment=appointment,
        start_ats=selected_start_ats,
        now=now,
    )


def available_master_reschedule_dates(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
    start_date: date,
    days: int,
    page: int = 1,
    per_page: int | None = BOOKING_DATES_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingDateOption]:
    """Return dates a master can propose for one future confirmed appointment."""

    if days <= 0:
        raise ValidationError({"days": "Search window must be positive."})
    current_time = now or timezone.now()
    _validate_master_reschedule_access(
        actor=actor,
        partner=partner,
        appointment=appointment,
        now=current_time,
    )
    options = _available_date_options_for_duration(
        partner=partner,
        booking_resource=appointment.booking_resource,
        duration_minutes=_appointment_duration_minutes(appointment),
        start_date=start_date,
        days=days,
        exclude_appointment=appointment,
        excluded_start_ats=frozenset({appointment.start_at}),
        now=current_time,
    )
    return _paginate(options, page=page, per_page=per_page)


def available_master_reschedule_slots(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
    local_date: date,
    page: int = 1,
    per_page: int | None = BOOKING_SLOTS_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingSlotOption]:
    """Return concrete slots a master can propose for a confirmed appointment."""

    current_time = now or timezone.now()
    _validate_master_reschedule_access(
        actor=actor,
        partner=partner,
        appointment=appointment,
        now=current_time,
    )
    slots = _reschedule_slot_options_for_local_date(
        appointment=appointment,
        duration_minutes=_appointment_duration_minutes(appointment),
        local_date=local_date,
        now=current_time,
    )
    return _paginate(slots, page=page, per_page=per_page)


def matching_bookable_slot(
    *,
    appointment: Appointment,
    start_at: datetime,
    now: datetime | None = None,
) -> BookingSlotOption | None:
    """Return the free slot that starts exactly at ``start_at``, or None.

    Used to mark a proposed time as near-fit when it lands on a near-fit slot. A
    proposed time does not have to be a free slot.
    """

    current_time = now or timezone.now()
    finder = (
        _find_matching_requested_alternative_slot
        if appointment.status == Appointment.Status.REQUESTED
        else _find_matching_reschedule_slot
    )
    try:
        return finder(appointment=appointment, start_at=start_at, now=current_time)
    except ValidationError:
        return None


def missing_booking_profile_fields(
    *,
    partner: Partner,
    client_profile: ClientProfile,
) -> tuple[str, ...]:
    """Return client profile fields the partner requires before a booking.

    One rule for the bot, the client Mini App, and ``confirm_client_booking``,
    which refuses the booking while anything is missing. Currently only the phone.
    """

    settings = effective_schedule_settings(partner)
    if settings.require_phone_for_booking and not client_profile.phone.strip():
        return (BOOKING_PROFILE_FIELD_PHONE,)
    return ()


def create_master_reschedule_proposal(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
    selected_start_ats: Iterable[datetime],
    now: datetime | None = None,
) -> AppointmentProposal:
    """Propose new times for a confirmed appointment (Telegram master flow)."""

    if appointment.partner_id != partner.id:
        raise ValidationError({"appointment": "Appointment is not available to this partner."})
    if appointment.status != Appointment.Status.CONFIRMED:
        raise ValidationError({"appointment": "Only a confirmed appointment can be moved."})
    return propose_appointment_times(
        actor=actor,
        appointment=appointment,
        start_ats=selected_start_ats,
        now=now,
    )


def available_client_requested_alternative_dates(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal: AppointmentProposal,
    start_date: date,
    days: int,
    page: int = 1,
    per_page: int | None = BOOKING_DATES_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingDateOption]:
    """Return dates for a client's own choice after master alternatives do not fit."""

    if days <= 0:
        raise ValidationError({"days": "Search window must be positive."})
    current_time = now or timezone.now()
    appointment = proposal.appointment
    _validate_client_requested_alternative_selection(
        partner=partner,
        client_profile=client_profile,
        proposal=proposal,
        appointment=appointment,
        now=current_time,
    )
    options = _available_date_options_for_duration(
        partner=partner,
        booking_resource=appointment.booking_resource,
        duration_minutes=_appointment_duration_minutes(appointment),
        start_date=start_date,
        days=days,
        excluded_start_ats=frozenset({appointment.start_at}),
        now=current_time,
    )
    return _paginate(options, page=page, per_page=per_page)


def available_client_requested_alternative_slots(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal: AppointmentProposal,
    local_date: date,
    page: int = 1,
    per_page: int | None = BOOKING_SLOTS_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[BookingSlotOption]:
    """Return slots a client may choose instead of the master's offered options."""

    current_time = now or timezone.now()
    appointment = proposal.appointment
    _validate_client_requested_alternative_selection(
        partner=partner,
        client_profile=client_profile,
        proposal=proposal,
        appointment=appointment,
        now=current_time,
    )
    slots = _requested_alternative_slot_options_for_local_date(
        appointment=appointment,
        local_date=local_date,
        now=current_time,
    )
    return _paginate(slots, page=page, per_page=per_page)


def select_client_requested_alternative_time(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal: AppointmentProposal,
    start_at: datetime,
    now: datetime | None = None,
) -> ClientRequestedAlternativeResult:
    """Apply a client's own time using the partner's current confirmation mode."""

    _validate_aware_datetime(start_at, "start_at")
    current_time = now or timezone.now()

    with transaction.atomic():
        proposal = (
            AppointmentProposal.objects.select_for_update(of=("self",))
            .select_related("partner", "appointment", "created_by")
            .get(id=proposal.id)
        )
        appointment = (
            Appointment.objects.select_for_update()
            .select_related("partner", "booking_resource", "client_profile")
            .prefetch_related("service_items")
            .get(id=proposal.appointment_id)
        )
        _validate_client_requested_alternative_selection(
            partner=partner,
            client_profile=client_profile,
            proposal=proposal,
            appointment=appointment,
            now=current_time,
        )
        schedule_settings = _schedule_settings_for_booking(partner)

        # Only a path that may create a confirmed appointment needs serialization.
        if schedule_settings.confirmation_mode == PartnerScheduleSettings.ConfirmationMode.AUTO:
            acquire_booking_resource_advisory_lock_if_supported(appointment.booking_resource)
        matching_slot = _find_matching_requested_alternative_slot(
            appointment=appointment,
            start_at=start_at,
            now=current_time,
        )
        should_confirm = (
            schedule_settings.confirmation_mode == PartnerScheduleSettings.ConfirmationMode.AUTO
            and not matching_slot.is_near_fit
        )
        previous_start_at = appointment.start_at

        proposal.status = AppointmentProposal.Status.SUPERSEDED
        proposal.responded_at = current_time
        proposal.save(update_fields=["status", "responded_at", "updated_at"])

        appointment.start_at = matching_slot.start_at
        appointment.end_at = matching_slot.end_at
        appointment.source = Appointment.Source.CLIENT_BOT
        appointment.confirmation_mode_snapshot = schedule_settings.confirmation_mode
        appointment.is_near_fit = matching_slot.is_near_fit
        update_fields = [
            "start_at",
            "end_at",
            "source",
            "confirmation_mode_snapshot",
            "is_near_fit",
            "updated_at",
        ]
        if should_confirm:
            appointment.status = Appointment.Status.CONFIRMED
            appointment.confirmed_at = current_time
            appointment.status_changed_at = current_time
            update_fields.extend(["status", "confirmed_at", "status_changed_at"])
        else:
            # This is a fresh actionable request, so reminder timing starts again here.
            appointment.requested_at = current_time
            update_fields.append("requested_at")
        appointment.save(update_fields=update_fields)

        record_audit_event(
            partner=partner,
            actor=None,
            event_type="appointment.client_selected_alternative_time",
            target=appointment,
            message="Client selected a different time after receiving alternatives.",
            payload={
                "proposal_id": str(proposal.id),
                "previous_start_at": previous_start_at.isoformat(),
                "new_start_at": appointment.start_at.isoformat(),
                "result_status": appointment.status,
                "is_near_fit": appointment.is_near_fit,
            },
        )
        if should_confirm:
            record_appointment_status_changed(
                appointment,
                old_status=Appointment.Status.REQUESTED,
            )
        if appointment.start_at != previous_start_at:
            record_appointment_rescheduled(appointment, previous_start_at=previous_start_at)
        if should_confirm:
            refresh_confirmed_notifications_after_commit(appointment.id)
            transaction.on_commit(
                lambda: _schedule_master_client_reschedule_notification(appointment.id)
            )
        else:
            transaction.on_commit(
                lambda: _schedule_client_selected_requested_notifications(
                    appointment.id,
                    proposal.id,
                )
            )

    return ClientRequestedAlternativeResult(
        appointment=appointment,
        proposal=proposal,
        previous_start_at=previous_start_at,
        requires_master_confirmation=not should_confirm,
        is_near_fit=matching_slot.is_near_fit,
    )


def reschedule_client_appointment(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment: Appointment,
    start_at: datetime,
    now: datetime | None = None,
) -> ClientRescheduleResult:
    """Move immediately or create a master-confirmed proposal per partner settings."""

    _validate_aware_datetime(start_at, "start_at")
    current_time = now or timezone.now()
    _validate_client_reschedule(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        now=current_time,
    )
    matching_slot = _find_matching_reschedule_slot(
        appointment=appointment,
        start_at=start_at,
        now=current_time,
    )
    schedule_settings = _schedule_settings_for_booking(partner)
    previous_start_at = appointment.start_at

    if (
        matching_slot.is_near_fit
        or schedule_settings.confirmation_mode == PartnerScheduleSettings.ConfirmationMode.MANUAL
    ):
        proposal = create_appointment_proposal(
            actor=None,
            appointment=appointment,
            proposal_type=AppointmentProposal.Type.RESCHEDULE_CONFIRMED,
            options=[
                AppointmentProposalOptionInput(
                    start_at=matching_slot.start_at,
                    is_near_fit=matching_slot.is_near_fit,
                )
            ],
        )
        return ClientRescheduleResult(
            appointment=appointment,
            proposal=proposal,
            previous_start_at=previous_start_at,
            requires_master_confirmation=True,
            is_near_fit=matching_slot.is_near_fit,
        )

    moved = _auto_confirm_client_reschedule(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        start_at=start_at,
        now=current_time,
    )
    return ClientRescheduleResult(
        appointment=moved,
        proposal=None,
        previous_start_at=previous_start_at,
        requires_master_confirmation=False,
        is_near_fit=False,
    )


def cancel_client_requested_booking(
    *,
    client_profile: ClientProfile,
    appointment: Appointment,
    reason: str = "",
) -> Appointment:
    """Cancel a requested appointment from the client's personal area."""

    return cancel_requested_appointment_by_client(
        client_profile=client_profile,
        appointment=appointment,
        reason=reason,
    )


def client_appointment_history_page(
    *,
    client_profile: ClientProfile,
    page: int = 1,
    per_page: int | None = CLIENT_HISTORY_PAGE_SIZE,
) -> Page[Appointment]:
    """Return newest-to-oldest appointment history in Telegram-safe pages."""

    appointments = tuple(
        appointments_for_client(client_profile)
        .select_related("booking_resource")
        .prefetch_related("service_items")
        .order_by("-start_at", "-created_at")
    )
    return _paginate(appointments, page=page, per_page=per_page)


def client_future_appointments_page(
    *,
    client_profile: ClientProfile,
    page: int = 1,
    per_page: int | None = CLIENT_HISTORY_PAGE_SIZE,
    now: datetime | None = None,
) -> Page[Appointment]:
    """Return future requested/confirmed appointments for the client profile."""

    current_time = now or timezone.now()
    appointments = tuple(
        appointments_for_client(client_profile)
        .filter(
            status__in=[Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED],
            start_at__gte=current_time,
        )
        .select_related("booking_resource")
        .prefetch_related("service_items")
        .order_by("start_at", "created_at")
    )
    return _paginate(appointments, page=page, per_page=per_page)


def client_profile_overview(
    *,
    client_profile: ClientProfile,
    future_page: int = 1,
    now: datetime | None = None,
) -> ClientProfileOverview:
    """Return basic personal-area profile data for the client."""

    visit_count = (
        appointments_for_client(client_profile).filter(status=Appointment.Status.COMPLETED).count()
    )
    return ClientProfileOverview(
        client_profile=client_profile,
        visit_count=visit_count,
        future_appointments=client_future_appointments_page(
            client_profile=client_profile,
            page=future_page,
            now=now,
        ),
    )


def _available_booking_date_options(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    start_date: date,
    days: int,
    booking_resource: BookingResource | None,
    now: datetime | None,
    any_master: bool = False,
) -> tuple[BookingDateOption, ...]:
    """Compute a date range while loading schedule and busy data only once."""

    if any_master:
        return _any_master_date_options(
            partner=partner,
            selected_service_ids=selected_service_ids,
            start_date=start_date,
            days=days,
            now=now,
        )
    booking_resource = booking_resource or get_or_create_default_booking_resource(partner=partner)
    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=selected_service_ids,
        booking_resource=booking_resource,
    )
    return _available_date_options_for_duration(
        partner=partner,
        booking_resource=booking_resource,
        duration_minutes=summary.duration_minutes,
        start_date=start_date,
        days=days,
        now=now,
    )


def _any_master_date_options(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    start_date: date,
    days: int,
    now: datetime | None,
) -> tuple[BookingDateOption, ...]:
    """Dates on which some suitable master is free; slot counts are distinct start times."""

    by_date: dict[date, list[BookingDateOption]] = {}
    for option in booking_masters_for_services(
        partner=partner, selected_service_ids=selected_service_ids
    ):
        for day in _available_date_options_for_duration(
            partner=partner,
            booking_resource=option.booking_resource,
            duration_minutes=option.duration_minutes,
            start_date=start_date,
            days=days,
            now=now,
        ):
            by_date.setdefault(day.local_date, []).append(day)
    merged = []
    for local_date in sorted(by_date):
        slots = _any_master_slot_options(
            partner=partner,
            selected_service_ids=selected_service_ids,
            local_date=local_date,
            now=now,
        )
        if slots:
            merged.append(
                BookingDateOption(
                    local_date=local_date,
                    slot_count=len(slots),
                    first_slot_at=slots[0].start_at,
                    has_near_fit=any(slot.is_near_fit for slot in slots),
                )
            )
    return tuple(merged)


def _any_master_slot_options(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    local_date: date,
    now: datetime | None,
) -> tuple[BookingSlotOption, ...]:
    """Each free start time once, with the first suitable master in the salon's order.

    A normal fit by a later master wins over a near-fit by an earlier one, so "any master"
    never asks the client to wait for a confirmation another master would not need.
    """

    chosen: dict[datetime, BookingSlotOption] = {}
    for option in booking_masters_for_services(
        partner=partner, selected_service_ids=selected_service_ids
    ):
        for slot in _slot_options_for_local_date(
            partner=partner,
            booking_resource=option.booking_resource,
            duration_minutes=option.duration_minutes,
            local_date=local_date,
            now=now,
        ):
            previous = chosen.get(slot.start_at)
            if previous is None or (previous.is_near_fit and not slot.is_near_fit):
                chosen[slot.start_at] = _with_master(slot, option.booking_resource)
    return tuple(chosen[start] for start in sorted(chosen))


def _with_master(slot: BookingSlotOption, booking_resource: BookingResource) -> BookingSlotOption:
    return BookingSlotOption(
        start_at=slot.start_at,
        end_at=slot.end_at,
        is_near_fit=slot.is_near_fit,
        booking_resource=booking_resource,
    )


def _master_booking_summary(
    *,
    partner: Partner,
    booking_resource: BookingResource,
    services: tuple[Service, ...],
) -> BookingSummary:
    terms = (
        master_service_terms(partner=partner, master=booking_resource, services=services)
        if booking_resource.is_active
        else None
    )
    if terms is None:
        raise ValidationError({"master": "This master does not perform the selected services."})
    service_lines = tuple(
        _service_line(
            term.service, price_amount=term.price_amount, duration_minutes=term.duration_minutes
        )
        for term in terms
    )
    return BookingSummary(
        service_lines=service_lines,
        service_inputs=tuple(
            AppointmentServiceItemInput(
                service=term.service,
                price_amount=term.price_amount if term.is_own_price else None,
                duration_minutes=term.duration_minutes if term.is_own_duration else None,
                standard_price_amount=term.price_amount,
                standard_duration_minutes=term.duration_minutes,
            )
            for term in terms
        ),
        duration_minutes=sum(line.duration_minutes for line in service_lines),
        service_total_amount=sum(line.price_amount for line in service_lines),
        currency=_single_currency(line.currency for line in service_lines),
    )


def _available_date_options_for_duration(
    *,
    partner: Partner,
    booking_resource: BookingResource,
    duration_minutes: int,
    start_date: date,
    days: int,
    now: datetime | None,
    exclude_appointment: Appointment | None = None,
    excluded_start_ats: frozenset[datetime] = frozenset(),
) -> tuple[BookingDateOption, ...]:
    """Compute a date range once for catalog and snapshotted appointment durations."""

    current_time = now or timezone.now()
    schedule_settings = _schedule_settings_for_booking(partner)
    range_start, _first_day_end = _local_date_range(
        partner=partner,
        local_date=start_date,
    )
    _last_day_start, range_end = _local_date_range(
        partner=partner,
        local_date=start_date + timedelta(days=days - 1),
    )
    schedule_windows = tuple(
        availability_windows_for_resource(
            partner=partner,
            booking_resource=booking_resource,
            start_at=range_start,
            end_at=range_end,
        )
    )
    if not schedule_windows:
        return ()

    duration_and_tolerance = timedelta(
        minutes=duration_minutes + schedule_settings.near_fit_tolerance_minutes
    )
    blocked_intervals = tuple(
        TimeInterval(block.start_at, block.end_at)
        for block in blocked_times_for_resource(
            partner=partner,
            booking_resource=booking_resource,
            start_at=range_start,
            end_at=range_end + duration_and_tolerance,
        )
    )
    busy_intervals = confirmed_busy_intervals_for_resource(
        booking_resource=booking_resource,
        start_at=range_start,
        end_at=range_end + duration_and_tolerance,
        exclude_appointment=exclude_appointment,
    )
    options: list[BookingDateOption] = []
    for offset in range(days):
        local_date = start_date + timedelta(days=offset)
        day_start, day_end = _local_date_range(partner=partner, local_date=local_date)
        slots = generate_available_slots(
            partner=partner,
            booking_resource=booking_resource,
            duration_minutes=duration_minutes,
            range_start=day_start,
            range_end=day_end,
            schedule_settings=schedule_settings,
            busy_intervals=busy_intervals,
            schedule_windows=schedule_windows,
            blocked_intervals=blocked_intervals,
            now=current_time,
        )
        slots = tuple(slot for slot in slots if slot.start_at not in excluded_start_ats)
        if slots:
            options.append(
                BookingDateOption(
                    local_date=local_date,
                    slot_count=len(slots),
                    first_slot_at=slots[0].start_at,
                    has_near_fit=any(slot.is_near_fit for slot in slots),
                )
            )
    return tuple(options)


def _slot_options_for_local_date(
    *,
    partner: Partner,
    booking_resource: BookingResource,
    duration_minutes: int,
    local_date: date,
    now: datetime | None,
    exclude_appointment: Appointment | None = None,
) -> tuple[BookingSlotOption, ...]:
    schedule_settings = _schedule_settings_for_booking(partner)
    range_start, range_end = _local_date_range(partner=partner, local_date=local_date)
    busy_intervals = confirmed_busy_intervals_for_resource(
        booking_resource=booking_resource,
        start_at=range_start,
        end_at=range_end
        + timedelta(minutes=duration_minutes + schedule_settings.near_fit_tolerance_minutes),
        exclude_appointment=exclude_appointment,
    )
    slots = generate_available_slots(
        partner=partner,
        booking_resource=booking_resource,
        duration_minutes=duration_minutes,
        range_start=range_start,
        range_end=range_end,
        schedule_settings=schedule_settings,
        busy_intervals=busy_intervals,
        now=now,
    )
    return tuple(_slot_option(slot) for slot in slots)


def _find_matching_slot(
    *,
    partner: Partner,
    booking_resource: BookingResource,
    summary: BookingSummary,
    local_date: date,
    start_at: datetime,
    now: datetime | None,
) -> BookingSlotOption:
    slots = _slot_options_for_local_date(
        partner=partner,
        booking_resource=booking_resource,
        duration_minutes=summary.duration_minutes,
        local_date=local_date,
        now=now,
    )
    for slot in slots:
        if slot.start_at == start_at:
            return slot
    raise ValidationError({"start_at": "Selected slot is no longer available."})


def _reschedule_slot_options_for_local_date(
    *,
    appointment: Appointment,
    duration_minutes: int,
    local_date: date,
    now: datetime,
) -> tuple[BookingSlotOption, ...]:
    slots = _slot_options_for_local_date(
        partner=appointment.partner,
        booking_resource=appointment.booking_resource,
        duration_minutes=duration_minutes,
        local_date=local_date,
        now=now,
        exclude_appointment=appointment,
    )
    return tuple(slot for slot in slots if slot.start_at != appointment.start_at)


def _requested_alternative_slot_options_for_local_date(
    *,
    appointment: Appointment,
    local_date: date,
    now: datetime,
) -> tuple[BookingSlotOption, ...]:
    slots = _slot_options_for_local_date(
        partner=appointment.partner,
        booking_resource=appointment.booking_resource,
        duration_minutes=_appointment_duration_minutes(appointment),
        local_date=local_date,
        now=now,
    )
    return tuple(slot for slot in slots if slot.start_at != appointment.start_at)


def _find_matching_requested_alternative_slot(
    *,
    appointment: Appointment,
    start_at: datetime,
    now: datetime,
) -> BookingSlotOption:
    local_date = to_partner_time(start_at, appointment.partner.timezone).date()
    slots = _requested_alternative_slot_options_for_local_date(
        appointment=appointment,
        local_date=local_date,
        now=now,
    )
    for slot in slots:
        if slot.start_at == start_at:
            return slot
    raise ValidationError({"start_at": "Selected alternative is no longer available."})


def _find_matching_reschedule_slot(
    *,
    appointment: Appointment,
    start_at: datetime,
    now: datetime,
) -> BookingSlotOption:
    local_date = to_partner_time(start_at, appointment.partner.timezone).date()
    slots = _reschedule_slot_options_for_local_date(
        appointment=appointment,
        duration_minutes=_appointment_duration_minutes(appointment),
        local_date=local_date,
        now=now,
    )
    for slot in slots:
        if slot.start_at == start_at:
            return slot
    raise ValidationError({"start_at": "Selected slot is no longer available."})


def _auto_confirm_client_reschedule(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment: Appointment,
    start_at: datetime,
    now: datetime,
) -> Appointment:
    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update()
            .select_related("partner", "booking_resource", "client_profile")
            .prefetch_related("service_items")
            .get(id=appointment.id)
        )
        _validate_client_reschedule(
            partner=partner,
            client_profile=client_profile,
            appointment=appointment,
            now=now,
        )
        acquire_booking_resource_advisory_lock_if_supported(appointment.booking_resource)
        matching_slot = _find_matching_reschedule_slot(
            appointment=appointment,
            start_at=start_at,
            now=now,
        )
        schedule_settings = _schedule_settings_for_booking(partner)
        if (
            matching_slot.is_near_fit
            or schedule_settings.confirmation_mode != PartnerScheduleSettings.ConfirmationMode.AUTO
        ):
            raise ValidationError({"start_at": "Booking settings changed. Choose the time again."})

        previous_start_at = appointment.start_at
        AppointmentProposal.objects.filter(
            appointment=appointment,
            status=AppointmentProposal.Status.PENDING,
        ).update(status=AppointmentProposal.Status.SUPERSEDED, responded_at=now)
        appointment.start_at = matching_slot.start_at
        appointment.end_at = matching_slot.end_at
        appointment.confirmation_mode_snapshot = schedule_settings.confirmation_mode
        appointment.is_near_fit = False
        appointment.save(
            update_fields=[
                "start_at",
                "end_at",
                "confirmation_mode_snapshot",
                "is_near_fit",
                "updated_at",
            ]
        )
        record_audit_event(
            partner=partner,
            actor=None,
            event_type="appointment.client_rescheduled",
            target=appointment,
            message="Client rescheduled a confirmed appointment.",
            payload={
                "previous_start_at": previous_start_at.isoformat(),
                "new_start_at": appointment.start_at.isoformat(),
            },
        )
        record_appointment_rescheduled(appointment, previous_start_at=previous_start_at)
        refresh_confirmed_notifications_after_commit(appointment.id)
        transaction.on_commit(
            lambda: _schedule_master_client_reschedule_notification(appointment.id)
        )
    return appointment


def _schedule_master_client_reschedule_notification(appointment_id) -> None:
    from apps.notifications.services import schedule_master_client_reschedule_notification

    appointment = (
        Appointment.objects.select_related("partner", "client_profile")
        .prefetch_related("service_items")
        .get(id=appointment_id)
    )
    schedule_master_client_reschedule_notification(appointment=appointment)


def _schedule_client_selected_requested_notifications(appointment_id, proposal_id) -> None:
    from apps.notifications.services import (
        resume_stale_requested_notification,
        schedule_master_booking_request_notification,
    )

    appointment = Appointment.objects.select_related("partner", "client_profile").get(
        id=appointment_id
    )
    initial_notice = schedule_master_booking_request_notification(
        appointment=appointment,
        request_revision=proposal_id.hex,
    )
    resume_stale_requested_notification(
        appointment=appointment,
        anchor_at=initial_notice.due_at if initial_notice is not None else None,
    )


def _appointment_duration_minutes(appointment: Appointment) -> int:
    duration_minutes = sum(item.duration_minutes for item in appointment.service_items.all())
    if duration_minutes <= 0:
        raise ValidationError({"appointment": "Appointment has no service duration."})
    return duration_minutes


def _validate_client_reschedule(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment: Appointment,
    now: datetime,
) -> None:
    if client_profile.partner_id != partner.id:
        raise ValidationError({"client_profile": "Client profile must belong to this partner."})
    if appointment.partner_id != partner.id or appointment.client_profile_id != client_profile.id:
        raise ValidationError({"appointment": "Appointment is not available to this client."})
    if appointment.status != Appointment.Status.CONFIRMED:
        raise ValidationError({"appointment": "Only a confirmed appointment can be moved."})
    if appointment.start_at <= now:
        raise ValidationError({"appointment": "Past appointments cannot be moved."})


def _validate_requested_alternative_access(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
) -> None:
    if appointment.partner_id != partner.id:
        raise ValidationError({"appointment": "Appointment is not available to this partner."})
    ensure_appointment_permission(actor, appointment, "bookings.requests")
    if appointment.status != Appointment.Status.REQUESTED:
        raise ValidationError({"appointment": "Appointment is no longer requested."})
    if not appointment_allows_time_proposal(appointment):
        raise ValidationError(
            {"appointment": "The bot cannot reach this client; new times cannot be proposed."}
        )


def _validate_master_reschedule_access(
    *,
    actor: User,
    partner: Partner,
    appointment: Appointment,
    now: datetime,
) -> None:
    if appointment.partner_id != partner.id:
        raise ValidationError({"appointment": "Appointment is not available to this partner."})
    ensure_appointment_permission(actor, appointment, "bookings.manage")
    if appointment.status != Appointment.Status.CONFIRMED:
        raise ValidationError({"appointment": "Only a confirmed appointment can be moved."})
    if appointment.start_at <= now:
        raise ValidationError({"appointment": "Past appointments cannot be moved."})
    if not appointment_allows_time_proposal(appointment, now=now):
        raise ValidationError(
            {"appointment": "The bot cannot reach this client; new times cannot be proposed."}
        )


def _validate_client_requested_alternative_selection(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal: AppointmentProposal,
    appointment: Appointment,
    now: datetime,
) -> None:
    if client_profile.partner_id != partner.id:
        raise ValidationError({"client_profile": "Client profile must belong to this partner."})
    if proposal.partner_id != partner.id or appointment.partner_id != partner.id:
        raise ValidationError({"proposal": "Proposal is not available to this client."})
    if (
        proposal.appointment_id != appointment.id
        or appointment.client_profile_id != client_profile.id
    ):
        raise ValidationError({"proposal": "Proposal is not available to this client."})
    if proposal.created_by_id is None:
        raise ValidationError({"proposal": "Only a master-created proposal can be replaced."})
    if proposal.type != AppointmentProposal.Type.REQUESTED_ALTERNATIVES:
        raise ValidationError({"proposal": "This proposal does not offer request alternatives."})
    if proposal.status != AppointmentProposal.Status.PENDING or proposal.expires_at <= now:
        raise ValidationError({"proposal": "Proposal is no longer available."})
    if appointment.status != Appointment.Status.REQUESTED:
        raise ValidationError({"appointment": "Appointment is no longer requested."})


def _active_services_for_selection(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
) -> tuple[Service, ...]:
    service_ids = _unique_service_ids(selected_service_ids)
    if not service_ids:
        raise ValidationError({"services": "Select at least one service."})

    services = tuple(
        active_services_for_booking(partner)
        .filter(id__in=service_ids)
        .select_related("category")
        .order_by("category__sort_order", "category__name", "sort_order", "name")
    )
    found_ids = {service.id for service in services}
    if found_ids != set(service_ids):
        raise ValidationError({"services": "One or more selected services are unavailable."})
    return services


def _unique_service_ids(selected_service_ids: Iterable[UUID | str]) -> tuple[UUID, ...]:
    ids: list[UUID] = []
    seen: set[UUID] = set()
    for raw_id in selected_service_ids:
        try:
            service_id = raw_id if isinstance(raw_id, UUID) else UUID(str(raw_id))
        except (TypeError, ValueError) as exc:
            raise ValidationError({"services": "Invalid service identifier."}) from exc
        if service_id not in seen:
            seen.add(service_id)
            ids.append(service_id)
    return tuple(ids)


def _service_line(
    service: Service,
    *,
    price_amount: int | None = None,
    duration_minutes: int | None = None,
) -> BookingServiceLine:
    return BookingServiceLine(
        service_id=service.id,
        category_id=service.category_id,
        category_name=service.category.name,
        name=service.name,
        description=service.description,
        price_amount=service.price_amount if price_amount is None else price_amount,
        currency=service.currency,
        duration_minutes=service.duration_minutes if duration_minutes is None else duration_minutes,
    )


def _slot_option(slot: GeneratedSlot) -> BookingSlotOption:
    return BookingSlotOption(
        start_at=slot.start_at,
        end_at=slot.end_at,
        is_near_fit=slot.is_near_fit,
    )


def _local_date_range(*, partner: Partner, local_date: date) -> tuple[datetime, datetime]:
    partner_zone = get_zone(partner.timezone)
    local_start = datetime.combine(local_date, time.min, tzinfo=partner_zone)
    local_end = local_start + timedelta(days=1)
    return (
        local_start.astimezone(datetime_timezone.utc),
        local_end.astimezone(datetime_timezone.utc),
    )


def _schedule_settings_for_booking(partner: Partner) -> PartnerScheduleSettings:
    schedule_settings, _created = PartnerScheduleSettings.objects.get_or_create(partner=partner)
    if schedule_settings.confirmation_mode not in PartnerScheduleSettings.ConfirmationMode.values:
        raise ValidationError({"confirmation_mode": "Booking confirmation mode is not configured."})
    return schedule_settings


def _validate_category_available_for_booking(
    *,
    partner: Partner,
    category: ServiceCategory,
) -> None:
    if category.partner_id != partner.id:
        raise ValidationError({"category": "Category must belong to this partner."})
    if not category.is_active:
        raise ValidationError({"category": "Category is not available for booking."})


def _validate_aware_datetime(value: datetime, field_name: str) -> None:
    if timezone.is_naive(value):
        raise ValidationError({field_name: "Datetime must be timezone-aware."})


def _single_currency(currencies: Iterable[str]) -> str:
    unique_currencies = {currency for currency in currencies}
    if not unique_currencies:
        return DEFAULT_CURRENCY
    if len(unique_currencies) != 1:
        raise ValidationError({"currency": "Selected services must use one currency."})
    return unique_currencies.pop()
