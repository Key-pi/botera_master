"""The owner's Salon tab in the Mini App: masters and their services, the catalog.

Every write calls the same services as the web admin (`schedule.services`, `catalog.services`,
`team.services`), and those check the team rights (`salon.masters`, `salon.services`; the team
itself stays the owner's), so the admin, the bot and the Mini App never disagree.
"""

from __future__ import annotations

from datetime import time as dt_time

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.http import Http404
from django.utils import timezone, translation
from ninja import Header, Router, Status

from apps.app_api.actors import session_language, staff_access
from apps.app_api.common import parse_date, uuid_or_404
from apps.app_api.errors import AppApiError
from apps.app_api.idempotency import run_idempotent
from apps.app_api.master import activity_out, master_actor
from apps.app_api.salon_schemas import (
    BookingSettingsIO,
    ExpenseIn,
    ExpenseOut,
    MasterServicesIn,
    MasterServiceTermOut,
    NotificationSettingsIO,
    PenaltySettingsIO,
    ReminderSettingsIO,
    SalonCatalogOut,
    SalonCategoryIn,
    SalonCategoryOut,
    SalonClientIn,
    SalonClientOut,
    SalonClientPageOut,
    SalonClientUpdateIn,
    SalonFinanceOut,
    SalonInviteOut,
    SalonMasterIn,
    SalonMasterOut,
    SalonMasterUpdateIn,
    SalonServiceIn,
    SalonServiceOut,
    SalonSettingsOut,
    WaiveIn,
)
from apps.app_api.schemas import ErrorOut
from apps.appointments.models import Appointment
from apps.audit.presentation import client_activity_rows
from apps.catalog.models import DEFAULT_CURRENCY, Service, ServiceCategory
from apps.catalog.selectors import categories_for_partner, services_for_partner
from apps.catalog.services import (
    create_service,
    create_service_category,
    update_service,
    update_service_category,
)
from apps.clients.models import ClientProfile
from apps.clients.selectors import (
    client_operational_summary,
    client_profiles_for_partner,
    with_client_operational_annotations,
)
from apps.clients.services import create_manual_client_profile, update_client_profile
from apps.finance.models import Expense, PartnerPenaltySettings, Penalty
from apps.finance.selectors import (
    FINANCE_PERIOD_DAY,
    FINANCE_PERIOD_MONTH,
    FINANCE_PERIOD_WEEK,
    expenses_for_partner,
    finance_period_window,
    finance_report_by_master,
    finance_report_for_partner,
    penalty_settings_for_partner,
    shift_finance_period_anchor,
)
from apps.finance.services import (
    create_expense,
    delete_expense,
    mark_penalty_paid,
    update_expense,
    update_penalty_settings,
    waive_penalty,
)
from apps.notifications.models import (
    MAX_CLIENT_REMINDER_RULES,
    PartnerNotificationSettings,
    ReminderRule,
)
from apps.notifications.selectors import (
    active_reminder_rules_for_partner,
    notification_settings_for_partner,
)
from apps.notifications.services import (
    replace_partner_reminder_rules,
    update_partner_notification_settings,
)
from apps.schedule.models import (
    ALLOWED_SLOT_STEPS,
    MAX_BOOKING_HORIZON_DAYS,
    MAX_CANCELLATION_DEADLINE_HOURS,
    MAX_NEAR_FIT_TOLERANCE_MINUTES,
    BookingResource,
)
from apps.schedule.selectors import (
    effective_schedule_settings,
    master_for_partner,
    master_service_rows,
    partner_has_several_masters,
)
from apps.schedule.services import (
    MasterServiceTermsInput,
    create_master,
    set_master_service_terms,
    update_master,
    update_schedule_settings,
)
from apps.team.access import ensure_client_permission
from apps.team.models import TeamMember
from apps.team.permissions import PRESET_MASTER, SCOPE_ALL
from apps.team.services import add_team_member, create_team_invite, ensure_preset_roles
from core.timezones import get_zone

router = Router(tags=["salon"])
ERRORS = {400: ErrorOut, 401: ErrorOut, 403: ErrorOut, 404: ErrorOut}


def _require(request, code: str):
    """The staff member's access if their role grants ``code`` (salon rights are salon-wide)."""

    access = staff_access(request.auth)
    if not access.can_all(code):
        raise AppApiError(status=403, code="forbidden", message="This role does not allow that.")
    return access


# Masters ----------------------------------------------------------------------------


@router.get("/masters", response={200: list[SalonMasterOut], **ERRORS}, summary="The masters")
def masters(request):
    _require(request, "salon.masters")
    partner = request.auth.partner
    calendars = list(
        BookingResource.objects.filter(partner=partner)
        .annotate(
            upcoming=Count(
                "appointments",
                filter=Q(
                    appointments__status__in=(
                        Appointment.Status.REQUESTED,
                        Appointment.Status.CONFIRMED,
                    ),
                    appointments__end_at__gt=timezone.now(),
                ),
            )
        )
        .order_by("-is_active", "sort_order", "name")
    )
    members = {
        member.booking_resource_id: member
        for member in TeamMember.objects.select_related("role").filter(
            partner=partner, is_active=True, booking_resource__isnull=False
        )
    }
    return [_master_out(item, members.get(item.id), item.upcoming) for item in calendars]


@router.post(
    "/masters",
    response={201: SalonMasterOut, 200: SalonMasterOut, **ERRORS},
    summary="Add a master (send the Idempotency-Key header)",
)
def add_master(
    request,
    payload: SalonMasterIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    _require(request, "salon.masters")

    def handler():
        master = create_master(
            actor=actor, partner=partner, name=payload.name, description=payload.description
        )
        return 201, _master_out(master, None, 0)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-master", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.put(
    "/masters/{master_id}",
    response={200: SalonMasterOut, **ERRORS},
    summary="Rename, describe, reorder, or switch a master on or off",
)
def change_master(request, master_id: str, payload: SalonMasterUpdateIn):
    actor = master_actor(request)
    _require(request, "salon.masters")
    master = _master(request, master_id)
    updated = update_master(
        actor=actor,
        master=master,
        name=payload.name,
        description=payload.description,
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    return _master_out(updated, _member_for(updated), _upcoming(updated))


@router.get(
    "/masters/{master_id}/services",
    response={200: list[MasterServiceTermOut], **ERRORS},
    summary="Every catalog service with whether and at what terms the master does it",
)
def master_services(request, master_id: str):
    _require(request, "salon.masters")
    master = _master(request, master_id)
    return _terms_out(request.auth.partner, master)


@router.put(
    "/masters/{master_id}/services",
    response={200: list[MasterServiceTermOut], **ERRORS},
    summary="Which services the master does, with an own price or duration",
)
def change_master_services(request, master_id: str, payload: MasterServicesIn):
    actor = master_actor(request)
    _require(request, "salon.masters")
    master = _master(request, master_id)
    set_master_service_terms(
        actor=actor,
        master=master,
        terms=[
            MasterServiceTermsInput(
                service_id=uuid_or_404(item.service_id),
                is_offered=item.is_offered,
                price_amount=item.price_amount,
                duration_minutes=item.duration_minutes,
            )
            for item in payload.terms
        ],
    )
    return _terms_out(request.auth.partner, master)


@router.post(
    "/masters/{master_id}/invite",
    response={200: SalonInviteOut, **ERRORS},
    summary="Owner: a Telegram link that lets this master join the team (new link each time)",
)
def invite_master(request, master_id: str):
    actor = master_actor(request)
    access = staff_access(request.auth)
    if not access.is_owner:
        # The team (who joins with which role) stays the owner's, as in the admin.
        raise AppApiError(status=403, code="forbidden", message="Only the owner invites the team.")
    partner = request.auth.partner
    master = _master(request, master_id)
    member = _member_for(master)
    if member is None:
        roles = {role.preset: role for role in ensure_preset_roles(partner=partner)}
        member = add_team_member(
            actor=actor,
            partner=partner,
            name=master.name[:120],
            role=roles[PRESET_MASTER],
            booking_resource=master,
        )
    invite = create_team_invite(actor=actor, member=member)
    return {
        "url": invite.url,
        "expires_at": invite.expires_at.isoformat(),
        "member_name": member.name,
    }


# Catalog ----------------------------------------------------------------------------


@router.get("/services", response={200: SalonCatalogOut, **ERRORS}, summary="Categories, services")
def catalog(request):
    _require(request, "salon.services")
    partner = request.auth.partner
    return {
        "categories": [
            _category_out(item)
            for item in categories_for_partner(partner).order_by("sort_order", "name")
        ],
        "services": [
            _service_out(item)
            for item in services_for_partner(partner).order_by(
                "category__sort_order", "category__name", "sort_order", "name"
            )
        ],
    }


@router.post(
    "/services",
    response={201: SalonServiceOut, 200: SalonServiceOut, **ERRORS},
    summary="Add a service (send the Idempotency-Key header)",
)
def add_service(
    request,
    payload: SalonServiceIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    _require(request, "salon.services")

    def handler():
        service = create_service(
            actor=actor,
            partner=partner,
            category=_category(request, payload.category_id),
            name=payload.name,
            description=payload.description,
            price_amount=payload.price_amount,
            duration_minutes=payload.duration_minutes,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
        )
        return 201, _service_out(service)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-service", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.put(
    "/services/{service_id}",
    response={200: SalonServiceOut, **ERRORS},
    summary="Change a service (past bookings keep their own copy)",
)
def change_service(request, service_id: str, payload: SalonServiceIn):
    actor = master_actor(request)
    _require(request, "salon.services")
    service = Service.objects.filter(
        partner=request.auth.partner, id=uuid_or_404(service_id)
    ).first()
    if service is None:
        raise Http404
    updated = update_service(
        actor=actor,
        service=service,
        category=_category(request, payload.category_id),
        name=payload.name,
        description=payload.description,
        price_amount=payload.price_amount,
        duration_minutes=payload.duration_minutes,
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    return _service_out(Service.objects.select_related("category").get(pk=updated.pk))


@router.post(
    "/categories",
    response={201: SalonCategoryOut, 200: SalonCategoryOut, **ERRORS},
    summary="Add a category (send the Idempotency-Key header)",
)
def add_category(
    request,
    payload: SalonCategoryIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner
    _require(request, "salon.services")

    def handler():
        category = create_service_category(
            actor=actor,
            partner=partner,
            name=payload.name,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
        )
        return 201, _category_out(category)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-category", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.put(
    "/categories/{category_id}",
    response={200: SalonCategoryOut, **ERRORS},
    summary="Rename, reorder, or hide a category",
)
def change_category(request, category_id: str, payload: SalonCategoryIn):
    actor = master_actor(request)
    _require(request, "salon.services")
    category = _category(request, category_id)
    updated = update_service_category(
        actor=actor,
        category=category,
        name=payload.name,
        description=category.description,
        sort_order=payload.sort_order,
        is_active=payload.is_active,
    )
    return _category_out(updated)


# Clients ----------------------------------------------------------------------------

CLIENT_PAGE_SIZE = 20


@router.get(
    "/clients",
    response={200: SalonClientPageOut, **ERRORS},
    summary="Client cards the role may see (own: clients with a booking on the own calendar)",
)
def clients(request, q: str = "", page: int = 1):
    access = staff_access(request.auth)
    if access.scope("clients.view") is None:
        raise AppApiError(status=403, code="forbidden", message="This role does not allow that.")
    partner = request.auth.partner
    queryset = client_profiles_for_partner(partner)
    own = access.resource_ids("clients.view")
    if own is not None:
        queryset = queryset.filter(appointments__booking_resource_id__in=own).distinct()
    query = q.strip()
    if query:
        digits = "".join(ch for ch in query if ch.isdigit())
        match = Q(name__icontains=query) | Q(telegram_identity__first_name__icontains=query)
        match |= Q(telegram_identity__username__icontains=query.lstrip("@"))
        if len(digits) >= 3:
            match |= Q(phone__contains=digits)
        queryset = queryset.filter(match)
    queryset = with_client_operational_annotations(queryset).order_by(
        F("ops_next_appointment_at").asc(nulls_last=True), "-updated_at"
    )
    paginator = Paginator(queryset, CLIENT_PAGE_SIZE)
    current = paginator.get_page(page)
    return {
        "items": [
            {
                "id": str(profile.id),
                "name": profile.display_name,
                "phone": profile.phone,
                "has_telegram": profile.has_telegram_identity,
                "completed_visits": profile.ops_completed_visit_count,
                "upcoming_count": profile.ops_future_appointment_count,
                "next_appointment_at": (
                    profile.ops_next_appointment_at.isoformat()
                    if profile.ops_next_appointment_at
                    else None
                ),
                "outstanding_penalties": profile.ops_outstanding_penalty_count,
            }
            for profile in current.object_list
        ],
        "page": current.number,
        "has_next": current.has_next(),
        "can_add": access.can_all("clients.view"),
    }


@router.post(
    "/clients",
    response={201: SalonClientOut, 200: SalonClientOut, **ERRORS},
    summary="Add a client without Telegram (send the Idempotency-Key header)",
)
def add_client(
    request,
    payload: SalonClientIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner

    def handler():
        profile = create_manual_client_profile(
            actor=actor,
            partner=partner,
            name=payload.name,
            phone=payload.phone,
            private_master_note=payload.private_note,
        )
        return 201, _client_out(request, profile)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-client", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.get(
    "/clients/{client_id}",
    response={200: SalonClientOut, **ERRORS},
    summary="One client card: details, visits, bookings, penalties",
)
def client_card(request, client_id: str):
    return _client_out(request, _client(request, client_id))


@router.put(
    "/clients/{client_id}",
    response={200: SalonClientOut, **ERRORS},
    summary="Change the name, phone, language or private note",
)
def change_client(request, client_id: str, payload: SalonClientUpdateIn):
    actor = master_actor(request)
    profile = _client(request, client_id)
    update_client_profile(
        actor=actor,
        client_profile=profile,
        name=payload.name,
        phone=payload.phone,
        language=payload.language,
        private_master_note=payload.private_note,
        extra_client_text=profile.extra_client_text,
    )
    return _client_out(request, _client(request, client_id))


@router.post(
    "/penalties/{penalty_id}/paid",
    response={200: SalonClientOut, **ERRORS},
    summary="Mark a penalty paid (or settle it on its booking)",
)
def penalty_paid(request, penalty_id: str):
    actor = master_actor(request)
    penalty = _penalty(request, penalty_id)
    mark_penalty_paid(actor=actor, penalty=penalty)
    return _client_out(request, _client(request, str(penalty.client_profile_id)))


@router.post(
    "/penalties/{penalty_id}/waive",
    response={200: SalonClientOut, **ERRORS},
    summary="Waive a penalty (the client is told, as in the admin)",
)
def penalty_waive(request, penalty_id: str, payload: WaiveIn):
    actor = master_actor(request)
    penalty = _penalty(request, penalty_id)
    waive_penalty(actor=actor, penalty=penalty, note=payload.note.strip())
    return _client_out(request, _client(request, str(penalty.client_profile_id)))


# Finance ----------------------------------------------------------------------------

FINANCE_PERIODS = (FINANCE_PERIOD_DAY, FINANCE_PERIOD_WEEK, FINANCE_PERIOD_MONTH)


@router.get(
    "/finance",
    response={200: SalonFinanceOut, **ERRORS},
    summary="Revenue, expected revenue, expenses for a day, week or month (by master in salons)",
)
def finance(request, period: str = FINANCE_PERIOD_MONTH, date: str | None = None):
    access = staff_access(request.auth)
    scope = access.scope("finance.reports")
    if scope is None:
        raise AppApiError(status=403, code="forbidden", message="This role does not allow that.")
    if period not in FINANCE_PERIODS:
        raise ValidationError({"period": "Use day, week or month."})
    partner = request.auth.partner
    now = timezone.now()
    today = timezone.localtime(now, get_zone(partner.timezone)).date()
    anchor = parse_date(date) if date else today
    window = finance_period_window(period=period, anchor_date=anchor)
    everyone = scope == SCOPE_ALL
    masters_rows = finance_report_by_master(
        partner=partner,
        start_date=window.start_date,
        end_date=window.end_date,
        currency=DEFAULT_CURRENCY,
        now=now,
    )
    if not everyone:
        # ``own``: the member's own calendar only; salon totals and expenses stay hidden.
        masters_rows = tuple(
            row for row in masters_rows if row.master_id == access.own_resource_id
        )
    elif not partner_has_several_masters(partner):
        masters_rows = ()
    totals = None
    expenses = []
    if everyone:
        report = finance_report_for_partner(
            partner=partner,
            start_date=window.start_date,
            end_date=window.end_date,
            currency=DEFAULT_CURRENCY,
            now=now,
        )
        totals = {
            field: getattr(report, field)
            for field in (
                "actual_service_revenue_amount",
                "actual_penalty_revenue_amount",
                "actual_revenue_amount",
                "expected_service_revenue_amount",
                "expected_penalty_revenue_amount",
                "expected_revenue_amount",
                "expense_amount",
                "net_actual_amount",
            )
        }
        expenses = [
            _expense_out(item)
            for item in expenses_for_partner(
                partner=partner, start_date=window.start_date, end_date=window.end_date
            ).order_by("-date", "-created_at")
        ]
    return {
        "period": period,
        "date": anchor.isoformat(),
        "start_date": window.start_date.isoformat(),
        "end_date": window.end_date.isoformat(),
        "previous_date": shift_finance_period_anchor(
            period=period, anchor_date=anchor, steps=-1
        ).isoformat(),
        "next_date": shift_finance_period_anchor(
            period=period, anchor_date=anchor, steps=1
        ).isoformat(),
        "currency": DEFAULT_CURRENCY,
        "totals": totals,
        "masters": [
            {
                "master_id": str(row.master_id),
                "master_name": row.master_name,
                "completed_count": row.completed_count,
                "actual_service_revenue_amount": row.actual_service_revenue_amount,
                "no_show_count": row.no_show_count,
                "expected_count": row.expected_count,
                "expected_service_revenue_amount": row.expected_service_revenue_amount,
            }
            for row in masters_rows
        ],
        "expenses": expenses,
        "can_edit_expenses": everyone and not access.read_only,
    }


@router.post(
    "/expenses",
    response={201: ExpenseOut, 200: ExpenseOut, **ERRORS},
    summary="Add an expense (send the Idempotency-Key header)",
)
def add_expense(
    request,
    payload: ExpenseIn,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    actor = master_actor(request)
    partner = request.auth.partner

    def handler():
        expense = create_expense(
            actor=actor,
            partner=partner,
            date=parse_date(payload.date),
            amount=payload.amount,
            description=payload.description,
        )
        return 201, _expense_out(expense)

    del idempotency_key  # read by run_idempotent from the request headers
    status, body = run_idempotent(
        request, scope="salon-expense", payload=payload.dict(), handler=handler
    )
    return Status(status, body)


@router.put("/expenses/{expense_id}", response={200: ExpenseOut, **ERRORS}, summary="Change")
def change_expense(request, expense_id: str, payload: ExpenseIn):
    actor = master_actor(request)
    updated = update_expense(
        actor=actor,
        expense=_expense(request, expense_id),
        date=parse_date(payload.date),
        amount=payload.amount,
        description=payload.description,
    )
    return _expense_out(updated)


@router.delete(
    "/expenses/{expense_id}", response={204: None, **ERRORS}, summary="Delete an expense"
)
def remove_expense(request, expense_id: str):
    delete_expense(actor=master_actor(request), expense=_expense(request, expense_id))
    return Status(204, None)


# Booking and bot settings -------------------------------------------------------------
# The bot token, the bot's content texts, broadcasts and imports stay in the web admin.


@router.get(
    "/settings",
    response={200: SalonSettingsOut, **ERRORS},
    summary="Booking, notification, reminder and penalty settings",
)
def settings(request):
    _require(request, "salon.settings")
    return _settings_out(request.auth.partner)


@router.put(
    "/settings/booking",
    response={200: SalonSettingsOut, **ERRORS},
    summary="Confirmation, slots, horizon, cancellation, phone, booking order",
)
def change_booking_settings(request, payload: BookingSettingsIO):
    _require(request, "salon.settings")
    partner = request.auth.partner
    update_schedule_settings(actor=master_actor(request), partner=partner, **payload.dict())
    return _settings_out(partner)


@router.put(
    "/settings/notifications",
    response={200: SalonSettingsOut, **ERRORS},
    summary="Quiet hours, the morning digest, reminders about waiting requests",
)
def change_notification_settings(request, payload: NotificationSettingsIO):
    _require(request, "salon.settings")
    partner = request.auth.partner
    update_partner_notification_settings(
        actor=master_actor(request),
        partner=partner,
        quiet_hours_enabled=payload.quiet_hours_enabled,
        quiet_hours_start_local=_clock(payload.quiet_hours_start, "quiet_hours_start"),
        quiet_hours_end_local=_clock(payload.quiet_hours_end, "quiet_hours_end"),
        morning_digest_enabled=payload.morning_digest_enabled,
        morning_digest_time_local=_clock(payload.morning_digest_time, "morning_digest_time"),
        stale_requested_base_interval_minutes=payload.stale_requested_minutes,
    )
    return _settings_out(partner)


@router.put(
    "/settings/reminders",
    response={200: SalonSettingsOut, **ERRORS},
    summary="When clients and masters are reminded before a booking",
)
def change_reminders(request, payload: ReminderSettingsIO):
    _require(request, "salon.settings")
    partner = request.auth.partner
    replace_partner_reminder_rules(
        actor=master_actor(request),
        partner=partner,
        client_offsets_minutes=payload.client_offsets_minutes,
        master_offset_minutes=payload.master_offset_minutes,
    )
    return _settings_out(partner)


@router.put(
    "/settings/penalties",
    response={200: SalonSettingsOut, **ERRORS},
    summary="Penalties on or off and their amounts",
)
def change_penalty_settings(request, payload: PenaltySettingsIO):
    _require(request, "salon.settings")
    partner = request.auth.partner
    update_penalty_settings(actor=master_actor(request), partner=partner, **payload.dict())
    return _settings_out(partner)


# Helpers ----------------------------------------------------------------------------


def _master(request, master_id: str) -> BookingResource:
    staff_access(request.auth)  # a client is refused before any lookup
    master = master_for_partner(partner=request.auth.partner, master_id=uuid_or_404(master_id))
    if master is None:
        raise Http404
    return master


def _category(request, category_id: str) -> ServiceCategory:
    staff_access(request.auth)  # a client is refused before any lookup
    category = ServiceCategory.objects.filter(
        partner=request.auth.partner, id=uuid_or_404(category_id)
    ).first()
    if category is None:
        raise Http404
    return category


def _member_for(master: BookingResource) -> TeamMember | None:
    return (
        TeamMember.objects.select_related("role")
        .filter(booking_resource=master, is_active=True)
        .first()
    )


def _upcoming(master: BookingResource) -> int:
    return Appointment.objects.filter(
        booking_resource=master,
        status__in=(Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED),
        end_at__gt=timezone.now(),
    ).count()


def _master_out(master: BookingResource, member: TeamMember | None, upcoming: int) -> dict:
    return {
        "id": str(master.id),
        "name": master.name,
        "description": master.description,
        "sort_order": master.sort_order,
        "is_active": master.is_active,
        "is_default": master.is_default,
        "upcoming_count": upcoming,
        "member": (
            {
                "name": member.name,
                "role_name": member.role.name,
                "joined": member.telegram_identity_id is not None,
            }
            if member is not None
            else None
        ),
    }


def _terms_out(partner, master: BookingResource) -> list[dict]:
    return [
        {
            "service_id": str(service.id),
            "name": service.name,
            "category_name": service.category.name,
            "service_active": service.is_active and service.category.is_active,
            "catalog_price_amount": service.price_amount,
            "catalog_duration_minutes": service.duration_minutes,
            "currency": service.currency,
            "is_offered": row is None or row.is_offered,
            "price_amount": row.price_amount if row is not None else None,
            "duration_minutes": row.duration_minutes if row is not None else None,
        }
        for service, row in master_service_rows(partner=partner, master=master)
    ]


def _category_out(category: ServiceCategory) -> dict:
    return {
        "id": str(category.id),
        "name": category.name,
        "sort_order": category.sort_order,
        "is_active": category.is_active,
    }


def _service_out(service: Service) -> dict:
    return {
        "id": str(service.id),
        "category_id": str(service.category_id),
        "category_name": service.category.name,
        "name": service.name,
        "description": service.description,
        "price_amount": service.price_amount,
        "currency": service.currency,
        "duration_minutes": service.duration_minutes,
        "sort_order": service.sort_order,
        "is_active": service.is_active,
    }


def _client(request, client_id: str) -> ClientProfile:
    """A client card the role may see; any other reads as not found."""

    staff_access(request.auth)  # a client is refused before any lookup
    profile = (
        client_profiles_for_partner(request.auth.partner)
        .filter(id=uuid_or_404(client_id))
        .first()
    )
    if profile is None:
        raise Http404
    try:
        ensure_client_permission(master_actor(request), profile, "clients.view", change=False)
    except PermissionDenied as exc:
        raise Http404 from exc
    return profile


def _penalty(request, penalty_id: str) -> Penalty:
    staff_access(request.auth)  # a client is refused before any lookup
    penalty = (
        Penalty.objects.select_related("source_appointment", "client_profile")
        .filter(partner=request.auth.partner, id=uuid_or_404(penalty_id))
        .first()
    )
    if penalty is None:
        raise Http404
    _client(request, str(penalty.client_profile_id))  # the card must be visible
    return penalty


def _client_out(request, profile: ClientProfile) -> dict:
    access = staff_access(request.auth)
    visible = access.resource_ids("bookings.view")
    bookings = (
        Appointment.objects.filter(partner=profile.partner, client_profile=profile)
        .select_related("booking_resource")
        .prefetch_related("service_items")
        .order_by("-start_at")
    )
    if visible is not None:
        bookings = bookings.filter(booking_resource_id__in=visible)
    penalty_scope = access.resource_ids("finance.penalties")
    see_penalties = access.scope("finance.penalties") is not None
    penalties = Penalty.objects.filter(client_profile=profile).select_related(
        "source_appointment"
    )
    if penalty_scope is not None:
        # ``own``: penalties from the member's own bookings only.
        penalties = penalties.filter(source_appointment__booking_resource_id__in=penalty_scope)
    if visible is None:
        summary = client_operational_summary(client_profile=profile)
        counts = (summary.completed_visit_count, summary.future_appointment_count)
        spent, outstanding = summary.total_spent, summary.outstanding_penalty_totals
    else:
        # A member who sees some calendars only gets figures from those calendars, not the
        # client's spending with the whole salon.
        counts, spent, outstanding = _visible_client_figures(
            bookings, penalties if see_penalties else Penalty.objects.none()
        )
    identity = profile.telegram_identity
    return {
        "id": str(profile.id),
        "name": profile.display_name,
        "phone": profile.phone,
        "telegram_username": identity.username if identity is not None else "",
        "has_telegram": identity is not None,
        "reachable": identity is not None and not profile.bot_unreachable,
        "language": profile.language,
        "private_note": profile.private_master_note,
        "client_text": profile.extra_client_text,
        "completed_visits": counts[0],
        "upcoming_count": counts[1],
        "total_spent": [{"amount": item.amount, "currency": item.currency} for item in spent],
        "outstanding": [
            {"amount": item.amount, "currency": item.currency} for item in outstanding
        ],
        "bookings": [
            {
                "id": str(item.id),
                "start_at": item.start_at.isoformat(),
                "status": item.status,
                "master_name": item.booking_resource.name,
                "service_names": [
                    line.service_name_snapshot
                    for line in sorted(item.service_items.all(), key=lambda line: line.sort_order)
                ],
                "total_amount": item.total_amount,
                "currency": item.currency,
            }
            for item in bookings[:30]
        ],
        "penalties": (
            [_penalty_out(access, item) for item in penalties.order_by("-created_at")[:30]]
            if see_penalties
            else []
        ),
        "can_see_penalties": see_penalties,
        "activity": _client_activity(request, access, profile, visible, penalty_scope),
    }


def _client_activity(request, access, profile, visible, penalty_scope) -> list[dict]:
    with translation.override(session_language(request.auth)):
        return activity_out(
            client_activity_rows(
                profile,
                booking_resource_ids=visible,
                penalty_resource_ids=penalty_scope,
                include_penalties=access.scope("finance.penalties") is not None,
            )
        )


def _visible_client_figures(bookings, penalties):
    """Visits, bookings ahead, services spent and open penalties from these querysets only."""

    from core.money import Money

    now = timezone.now()
    completed = bookings.filter(status=Appointment.Status.COMPLETED)
    upcoming = bookings.filter(
        status__in=(Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED), start_at__gte=now
    )
    spent = completed.values("currency").annotate(total=Sum("service_total_amount"))
    open_penalties = penalties.filter(
        status__in=(Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT)
    )
    owed = open_penalties.values("currency").annotate(total=Sum("amount"))
    return (
        (completed.count(), upcoming.count()),
        [Money(amount=row["total"] or 0, currency=row["currency"]) for row in spent.order_by()],
        [Money(amount=row["total"] or 0, currency=row["currency"]) for row in owed.order_by()],
    )


def _penalty_out(access, penalty: Penalty) -> dict:
    appointment = penalty.source_appointment
    allowed = (
        access.can("finance.penalties", booking_resource_id=appointment.booking_resource_id)
        if appointment is not None
        else access.can_all("finance.penalties")
    )
    open_statuses = (Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT)
    return {
        "id": str(penalty.id),
        "reason": penalty.reason,
        "status": penalty.status,
        "amount": penalty.amount,
        "currency": penalty.currency,
        "created_at": penalty.created_at.isoformat(),
        "note": penalty.note,
        "appointment_id": str(appointment.id) if appointment is not None else None,
        "can_settle": allowed and penalty.status in open_statuses and not access.read_only,
    }


def _expense(request, expense_id: str) -> Expense:
    staff_access(request.auth)  # a client is refused before any lookup
    expense = Expense.objects.filter(
        partner=request.auth.partner, id=uuid_or_404(expense_id)
    ).first()
    if expense is None:
        raise Http404
    return expense


def _expense_out(expense: Expense) -> dict:
    return {
        "id": str(expense.id),
        "date": expense.date.isoformat(),
        "amount": expense.amount,
        "currency": expense.currency,
        "description": expense.description,
    }


def _clock(value: str, field: str) -> dt_time:
    try:
        return dt_time.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError({field: "Use HH:MM."}) from exc


def _settings_out(partner) -> dict:
    schedule = effective_schedule_settings(partner)
    notifications = notification_settings_for_partner(
        partner=partner
    ) or PartnerNotificationSettings(partner=partner)
    penalties = penalty_settings_for_partner(partner=partner) or PartnerPenaltySettings(
        partner=partner
    )
    rules = list(active_reminder_rules_for_partner(partner=partner))
    master_rule = next((r for r in rules if r.target == ReminderRule.Target.MASTER), None)
    return {
        "booking": {
            "confirmation_mode": schedule.confirmation_mode,
            "slot_step_minutes": schedule.slot_step_minutes,
            "booking_horizon_days": schedule.booking_horizon_days,
            "near_fit_tolerance_minutes": schedule.near_fit_tolerance_minutes,
            "cancellation_deadline_hours": schedule.cancellation_deadline_hours,
            "require_phone_for_booking": schedule.require_phone_for_booking,
            "booking_flow": schedule.booking_flow,
            "offer_any_master": schedule.offer_any_master,
        },
        "notifications": {
            "quiet_hours_enabled": notifications.quiet_hours_enabled,
            "quiet_hours_start": notifications.quiet_hours_start_local.strftime("%H:%M"),
            "quiet_hours_end": notifications.quiet_hours_end_local.strftime("%H:%M"),
            "morning_digest_enabled": notifications.morning_digest_enabled,
            "morning_digest_time": notifications.morning_digest_time_local.strftime("%H:%M"),
            "stale_requested_minutes": notifications.stale_requested_base_interval_minutes,
        },
        "reminders": {
            "client_offsets_minutes": [
                r.offset_minutes for r in rules if r.target == ReminderRule.Target.CLIENT
            ],
            "master_offset_minutes": master_rule.offset_minutes if master_rule else None,
        },
        "penalties": {
            "penalties_enabled": penalties.penalties_enabled,
            "late_cancel_penalty_amount": penalties.late_cancel_penalty_amount,
            "no_show_penalty_amount": penalties.no_show_penalty_amount,
            "late_arrival_threshold_minutes": penalties.late_arrival_threshold_minutes,
            "late_arrival_penalty_amount": penalties.late_arrival_penalty_amount,
        },
        "currency": penalties.currency,
        "is_salon": partner_has_several_masters(partner),
        "limits": {
            "slot_steps": list(ALLOWED_SLOT_STEPS),
            "max_booking_horizon_days": MAX_BOOKING_HORIZON_DAYS,
            "max_near_fit_tolerance_minutes": MAX_NEAR_FIT_TOLERANCE_MINUTES,
            "max_cancellation_deadline_hours": MAX_CANCELLATION_DEADLINE_HOURS,
            "max_client_reminders": MAX_CLIENT_REMINDER_RULES,
        },
    }
