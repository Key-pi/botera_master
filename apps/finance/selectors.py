from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as datetime_timezone
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db.models import QuerySet, Sum
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.catalog.models import DEFAULT_CURRENCY
from apps.finance.models import Expense, PartnerPenaltySettings, Penalty, PenaltyApplication
from apps.schedule.models import PartnerScheduleSettings
from core.timezones import get_zone

if TYPE_CHECKING:
    from apps.clients.models import ClientProfile
    from apps.partners.models import Partner


FINANCE_PERIOD_DAY = "day"
FINANCE_PERIOD_WEEK = "week"
FINANCE_PERIOD_MONTH = "month"
FINANCE_PERIODS = (
    FINANCE_PERIOD_DAY,
    FINANCE_PERIOD_WEEK,
    FINANCE_PERIOD_MONTH,
)


@dataclass(frozen=True)
class FinanceReport:
    """Lightweight partner finance totals for one local-date period."""

    period_start: date
    period_end: date
    currency: str
    actual_service_revenue_amount: int
    actual_penalty_revenue_amount: int
    actual_revenue_amount: int
    expected_service_revenue_amount: int
    expected_penalty_revenue_amount: int
    expected_revenue_amount: int
    expense_amount: int
    net_actual_amount: int


@dataclass(frozen=True, slots=True)
class FinancePeriodWindow:
    """Resolved local-date boundaries for one report preset."""

    period: str
    anchor_date: date
    start_date: date
    end_date: date


def penalties_for_client(client_profile: ClientProfile) -> QuerySet[Penalty]:
    """Return all penalties for one partner-scoped client."""

    return Penalty.objects.filter(client_profile=client_profile).select_related(
        "partner",
        "client_profile",
        "source_appointment",
    )


def penalty_for_partner_by_id(*, partner: Partner, penalty_id) -> Penalty | None:
    """Return one partner-scoped penalty with its source appointment."""

    return (
        Penalty.objects.filter(partner=partner, client_profile__partner=partner, id=penalty_id)
        .select_related("partner", "client_profile", "source_appointment")
        .first()
    )


def active_unpaid_penalties_for_client(client_profile: ClientProfile) -> QuerySet[Penalty]:
    """Return penalties visible as active unpaid debt for a client."""

    return penalties_for_client(client_profile).filter(status=Penalty.Status.UNPAID)


def outstanding_penalties_for_client(client_profile: ClientProfile) -> QuerySet[Penalty]:
    """Return unpaid debt, including penalties already attached to an appointment."""

    return penalties_for_client(client_profile).filter(
        status__in=[Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT]
    )


def penalty_applications_for_appointment(
    *,
    appointment: Appointment,
) -> QuerySet[PenaltyApplication]:
    """Return application history for one partner-scoped appointment."""

    return (
        PenaltyApplication.objects.filter(
            partner=appointment.partner,
            appointment=appointment,
        )
        .select_related("penalty", "penalty__client_profile")
        .order_by("-created_at")
    )


def active_penalty_applications_for_appointment(
    *,
    appointment: Appointment,
) -> QuerySet[PenaltyApplication]:
    """Return unsettled penalty applications currently included in an appointment."""

    return penalty_applications_for_appointment(appointment=appointment).filter(
        status=PenaltyApplication.Status.ACTIVE,
    )


def penalty_settings_for_partner(*, partner: Partner) -> PartnerPenaltySettings | None:
    """Return stored penalty configuration without creating data in a read path."""

    return PartnerPenaltySettings.objects.filter(partner=partner).first()


def is_late_cancellation(
    *,
    appointment: Appointment,
    cancelled_at: datetime | None = None,
) -> bool:
    """Return whether cancellation is inside the partner-configured deadline."""

    cancelled_at = cancelled_at or appointment.cancelled_at or timezone.now()
    if timezone.is_naive(cancelled_at):
        raise ValidationError({"cancelled_at": "Datetime must be timezone-aware."})
    settings = PartnerScheduleSettings.objects.filter(partner=appointment.partner).first()
    deadline_hours = settings.cancellation_deadline_hours if settings else 6
    return cancelled_at > appointment.start_at - timedelta(hours=deadline_hours)


def penalty_exists_for_appointment_reason(
    *,
    appointment: Appointment,
    reason: str,
) -> bool:
    """Return whether one appointment incident already produced this penalty reason."""

    return Penalty.objects.filter(
        partner=appointment.partner,
        source_appointment=appointment,
        reason=reason,
    ).exists()


PENALTY_APPLICATION_BLOCKED_STATUSES = frozenset(
    {
        Appointment.Status.CANCELLED_BY_CLIENT,
        Appointment.Status.CANCELLED_BY_MASTER,
        Appointment.Status.NO_SHOW,
    }
)


def penalties_fingerprint(penalties) -> str:
    """Short digest of a set of penalties, for confirmations that must not go stale.

    A channel shows the debts it will add together with this digest; when the master
    confirms, the channel compares the digest of the current debts first, so a list
    that changed in between is shown again instead of being applied (bot and Mini App).
    """

    joined = ",".join(sorted(penalty.id.hex for penalty in penalties))
    return hashlib.sha256(joined.encode()).hexdigest()[:8]


def debts_applicable_to_appointment(*, appointment: Appointment) -> QuerySet[Penalty]:
    """Return the client's unpaid penalties that may be added to this appointment.

    The same rule as ``apply_penalties_to_appointment``: unpaid, same currency, not
    already applied elsewhere, the appointment is not cancelled or a no-show, and not
    a penalty of this appointment that its corrected status no longer supports.
    """

    if appointment.status in PENALTY_APPLICATION_BLOCKED_STATUSES:
        return Penalty.objects.none()
    return (
        penalties_for_client(appointment.client_profile)
        .filter(status=Penalty.Status.UNPAID, currency=appointment.currency)
        .exclude(applications__status=PenaltyApplication.Status.ACTIVE)
        .exclude(
            id__in=[
                penalty.id
                for penalty in penalties_no_longer_matching_status(appointment=appointment)
            ]
        )
        .order_by("created_at", "id")
    )


def penalty_is_outdated_for_appointment(*, penalty: Penalty, appointment: Appointment) -> bool:
    """Whether ``penalty`` belongs to this appointment and its status no longer supports it.

    Such a penalty (for example a no-show penalty after the visit was corrected to
    completed) is offered for waiving, so no channel offers it as a debt of that same
    appointment, and ``apply_penalties_to_appointment`` refuses it there (2026-12-11).
    """

    return penalty.source_appointment_id == appointment.id and not (
        appointment_penalty_status_allows(appointment=appointment, reason=penalty.reason)
    )


LATE_CANCEL_PENALTY_STATUSES = frozenset(
    {Appointment.Status.CANCELLED_BY_CLIENT, Appointment.Status.CANCELLED_BY_MASTER}
)


def appointment_penalty_status_allows(
    *,
    appointment: Appointment,
    reason: str,
    now: datetime | None = None,
) -> bool:
    """Return whether the appointment's state fits this incident penalty.

    Shared by the finance services (which refuse otherwise) and by every channel
    that decides whether to offer the penalty.
    """

    current_time = now or timezone.now()
    if reason == Penalty.Reason.NO_SHOW:
        return appointment.status == Appointment.Status.NO_SHOW
    if reason == Penalty.Reason.LATE_ARRIVAL:
        return (
            appointment.status in {Appointment.Status.CONFIRMED, Appointment.Status.COMPLETED}
            and appointment.start_at <= current_time
        )
    if reason == Penalty.Reason.LATE_CANCEL:
        return appointment.status in LATE_CANCEL_PENALTY_STATUSES and is_late_cancellation(
            appointment=appointment
        )
    return False


def penalty_offer_for_appointment(
    *,
    appointment: Appointment,
    reason: str,
    now: datetime | None = None,
) -> PartnerPenaltySettings | None:
    """Return the penalty settings when a channel may offer this penalty, else None."""

    settings = penalty_settings_for_partner(partner=appointment.partner)
    if settings is None or not settings.penalties_enabled:
        return None
    if not appointment_penalty_status_allows(appointment=appointment, reason=reason, now=now):
        return None
    if penalty_exists_for_appointment_reason(appointment=appointment, reason=reason):
        return None
    return settings


def expenses_for_partner(
    *,
    partner: Partner,
    start_date: date | None = None,
    end_date: date | None = None,
) -> QuerySet[Expense]:
    """Return partner expenses, optionally restricted to local dates."""

    queryset = Expense.objects.filter(partner=partner).select_related("partner", "created_by")
    if start_date is not None:
        queryset = queryset.filter(date__gte=start_date)
    if end_date is not None:
        queryset = queryset.filter(date__lte=end_date)
    return queryset


def finance_period_window(
    *,
    period: str,
    anchor_date: date,
) -> FinancePeriodWindow:
    """Resolve day/week/month report boundaries around a local anchor date."""

    if period == FINANCE_PERIOD_DAY:
        start_date = anchor_date
        end_date = anchor_date
    elif period == FINANCE_PERIOD_WEEK:
        start_date = anchor_date - timedelta(days=anchor_date.weekday())
        end_date = start_date + timedelta(days=6)
    elif period == FINANCE_PERIOD_MONTH:
        start_date = anchor_date.replace(day=1)
        next_month = _shift_month_start(start_date=start_date, months=1)
        end_date = next_month - timedelta(days=1)
    else:
        raise ValueError("Unsupported finance report period.")
    return FinancePeriodWindow(
        period=period,
        anchor_date=anchor_date,
        start_date=start_date,
        end_date=end_date,
    )


def shift_finance_period_anchor(
    *,
    period: str,
    anchor_date: date,
    steps: int,
) -> date:
    """Move a report anchor by whole selected periods."""

    if period == FINANCE_PERIOD_DAY:
        return anchor_date + timedelta(days=steps)
    if period == FINANCE_PERIOD_WEEK:
        return anchor_date + timedelta(days=7 * steps)
    if period == FINANCE_PERIOD_MONTH:
        return _shift_month_start(start_date=anchor_date.replace(day=1), months=steps)
    raise ValueError("Unsupported finance report period.")


def finance_report_for_partner(
    *,
    partner: Partner,
    start_date: date,
    end_date: date,
    currency: str = DEFAULT_CURRENCY,
    now: datetime | None = None,
) -> FinanceReport:
    """Build actual/expected revenue and expense totals using partner local dates.

    Actual revenue: services of completed appointments by their start date, plus
    penalties by the date they were marked paid. Expected revenue: services and
    applied, still unpaid penalties of future confirmed appointments.
    """

    if start_date > end_date:
        raise ValueError("start_date must be before or equal to end_date.")
    now = now or datetime.now(tz=datetime_timezone.utc)
    start_at, end_at = _local_date_bounds(partner=partner, start_date=start_date, end_date=end_date)

    completed_appointments = Appointment.objects.filter(
        partner=partner,
        status=Appointment.Status.COMPLETED,
        start_at__gte=start_at,
        start_at__lt=end_at,
        currency=currency,
    )
    actual_service_revenue = _sum(completed_appointments, "service_total_amount")
    # Penalty money counts when it is marked paid, on that local date: through an
    # appointment or directly from the client card, and even if the appointment is
    # cancelled later. The money was received either way (decision 2026-12-11).
    actual_penalty_revenue = _sum(
        Penalty.objects.filter(
            partner=partner,
            status=Penalty.Status.PAID,
            paid_at__gte=start_at,
            paid_at__lt=end_at,
            currency=currency,
        ),
        "amount",
    )

    expected_appointments = Appointment.objects.filter(
        partner=partner,
        status=Appointment.Status.CONFIRMED,
        start_at__gte=max(start_at, now),
        start_at__lt=end_at,
        currency=currency,
    )
    expected_service_revenue = _sum(expected_appointments, "service_total_amount")
    expected_penalty_revenue = _sum(
        PenaltyApplication.objects.filter(
            partner=partner,
            appointment__status=Appointment.Status.CONFIRMED,
            appointment__start_at__gte=max(start_at, now),
            appointment__start_at__lt=end_at,
            status=PenaltyApplication.Status.ACTIVE,
            currency=currency,
        ),
        "amount_snapshot",
    )
    expense_amount = _sum(
        expenses_for_partner(partner=partner, start_date=start_date, end_date=end_date).filter(
            currency=currency
        ),
        "amount",
    )

    actual_revenue = actual_service_revenue + actual_penalty_revenue
    expected_revenue = expected_service_revenue + expected_penalty_revenue
    return FinanceReport(
        period_start=start_date,
        period_end=end_date,
        currency=currency,
        actual_service_revenue_amount=actual_service_revenue,
        actual_penalty_revenue_amount=actual_penalty_revenue,
        actual_revenue_amount=actual_revenue,
        expected_service_revenue_amount=expected_service_revenue,
        expected_penalty_revenue_amount=expected_penalty_revenue,
        expected_revenue_amount=expected_revenue,
        expense_amount=expense_amount,
        net_actual_amount=actual_revenue - expense_amount,
    )


@dataclass(frozen=True, slots=True)
class MasterFinanceRow:
    """One master's share of a finance period (salons)."""

    master_id: object
    master_name: str
    completed_count: int
    actual_service_revenue_amount: int
    no_show_count: int
    expected_count: int
    expected_service_revenue_amount: int


def finance_report_by_master(
    *,
    partner: Partner,
    start_date: date,
    end_date: date,
    currency: str = DEFAULT_CURRENCY,
    now: datetime | None = None,
) -> tuple[MasterFinanceRow, ...]:
    """Services revenue and visits per master, on the same rules as ``finance_report_for_partner``.

    Actual: completed visits by start date; expected: future confirmed bookings. Penalties and
    expenses stay salon-wide. Masters with nothing in the period and switched off are left out.
    """

    from django.db.models import Count, Q, Sum

    from apps.schedule.models import BookingResource

    if start_date > end_date:
        raise ValueError("start_date must be before or equal to end_date.")
    now = now or datetime.now(tz=datetime_timezone.utc)
    start_at, end_at = _local_date_bounds(partner=partner, start_date=start_date, end_date=end_date)
    in_period = Q(
        appointments__start_at__gte=start_at,
        appointments__start_at__lt=end_at,
        appointments__currency=currency,
    )
    completed = in_period & Q(appointments__status=Appointment.Status.COMPLETED)
    no_show = in_period & Q(appointments__status=Appointment.Status.NO_SHOW)
    expected = (
        in_period
        & Q(appointments__status=Appointment.Status.CONFIRMED)
        & Q(appointments__start_at__gte=max(start_at, now))
    )
    rows = (
        BookingResource.objects.filter(partner=partner)
        .annotate(
            completed_count=Count("appointments", filter=completed),
            actual_amount=Sum("appointments__service_total_amount", filter=completed),
            no_show_count=Count("appointments", filter=no_show),
            expected_count=Count("appointments", filter=expected),
            expected_amount=Sum("appointments__service_total_amount", filter=expected),
        )
        .order_by("sort_order", "name")
    )
    return tuple(
        MasterFinanceRow(
            master_id=row.id,
            master_name=row.name,
            completed_count=row.completed_count,
            actual_service_revenue_amount=row.actual_amount or 0,
            no_show_count=row.no_show_count,
            expected_count=row.expected_count,
            expected_service_revenue_amount=row.expected_amount or 0,
        )
        for row in rows
        if row.is_active or row.completed_count or row.no_show_count or row.expected_count
    )


def _local_date_bounds(
    *,
    partner: Partner,
    start_date: date,
    end_date: date,
) -> tuple[datetime, datetime]:
    zone = get_zone(partner.timezone)
    local_start = datetime.combine(start_date, time.min, tzinfo=zone)
    local_end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=zone)
    return (
        local_start.astimezone(datetime_timezone.utc),
        local_end.astimezone(datetime_timezone.utc),
    )


def _sum(queryset: QuerySet, field_name: str) -> int:
    return queryset.aggregate(total=Sum(field_name))["total"] or 0


def _shift_month_start(*, start_date: date, months: int) -> date:
    month_index = start_date.year * 12 + start_date.month - 1 + months
    year, zero_based_month = divmod(month_index, 12)
    return date(year, zero_based_month + 1, 1)


def penalties_no_longer_matching_status(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> list[Penalty]:
    """Unsettled incident penalties of this appointment that its status no longer supports.

    After a status correction (for example, no-show corrected to completed) the
    penalty created for the old status stays a debt; every channel offers the master
    to waive it. Paid and waived penalties are left alone.
    """

    candidates = Penalty.objects.filter(
        source_appointment=appointment,
        status__in=(Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT),
    ).order_by("created_at", "id")
    return [
        penalty
        for penalty in candidates
        if not appointment_penalty_status_allows(
            appointment=appointment,
            reason=penalty.reason,
            now=now,
        )
    ]
