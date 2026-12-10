from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as datetime_timezone
from typing import TYPE_CHECKING

from django.db.models import QuerySet
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import PartnerMembership
from apps.appointments.models import Appointment
from apps.appointments.selectors import (
    appointments_for_partner_period,
    requested_appointments_for_partner,
)
from apps.bot.models import BotInstance, PartnerTelegramContact
from apps.bot.selectors import bot_instance_for_partner, primary_master_telegram_contact
from apps.clients.models import ClientProfile
from apps.clients.selectors import telegram_clients_with_manual_phone_match
from apps.finance.selectors import FinanceReport, finance_report_for_partner
from apps.notifications.models import ScheduledNotification
from apps.notifications.selectors import failed_notifications_visible_to_partner
from apps.partners.models import Partner
from apps.partners.setup import PartnerSetupStatus, SetupStep, get_partner_setup_status
from apps.schedule.selectors import ScheduleConflict, upcoming_schedule_conflicts_for_partner
from core.timezones import get_zone

if TYPE_CHECKING:
    from apps.accounts.models import User


DASHBOARD_LIST_LIMIT = 6
DASHBOARD_APPOINTMENT_STATUSES = (
    Appointment.Status.REQUESTED,
    Appointment.Status.CONFIRMED,
    Appointment.Status.COMPLETED,
    Appointment.Status.NO_SHOW,
)

SETUP_CONNECTION_CHECKED = "telegram_connection_checked"
SETUP_MASTER_CONTACT = "master_telegram_contact"
SETUP_BOT_LAUNCHED = "bot_launched"


@dataclass(frozen=True, slots=True)
class PartnerOnboardingStep:
    """One stable setup fact shared by partner and superuser adapters."""

    key: str
    label: str
    is_complete: bool
    is_required: bool


@dataclass(frozen=True, slots=True)
class PartnerOnboardingSnapshot:
    """Current setup and launch state for one trusted partner scope."""

    partner: Partner
    setup_status: PartnerSetupStatus
    bot_instance: BotInstance | None
    primary_contact: PartnerTelegramContact | None
    required_steps: tuple[PartnerOnboardingStep, ...]
    operational_steps: tuple[PartnerOnboardingStep, ...]

    @property
    def required_completed_count(self) -> int:
        return sum(step.is_complete for step in self.required_steps)

    @property
    def required_total_count(self) -> int:
        return len(self.required_steps)

    @property
    def all_steps(self) -> tuple[PartnerOnboardingStep, ...]:
        return self.required_steps + self.operational_steps


@dataclass(frozen=True, slots=True)
class PartnerDashboardSnapshot:
    """Tenant-scoped operational summary for the partner landing screen."""

    partner: Partner
    onboarding: PartnerOnboardingSnapshot
    setup_status: PartnerSetupStatus
    missing_setup_labels: tuple[str, ...]
    bot_instance: BotInstance | None
    today: date
    tomorrow: date
    today_appointments: tuple[Appointment, ...]
    today_appointment_count: int
    tomorrow_appointments: tuple[Appointment, ...]
    tomorrow_appointment_count: int
    pending_requests: tuple[Appointment, ...]
    pending_request_count: int
    failed_notifications: tuple[ScheduledNotification, ...]
    failed_notification_count: int
    schedule_conflicts: tuple[ScheduleConflict, ...]
    schedule_conflict_count: int
    today_finance: FinanceReport
    merge_candidate_clients: tuple[ClientProfile, ...] = ()
    merge_candidate_count: int = 0


def visible_partners_for_user(user: User) -> QuerySet[Partner]:
    """Return partners visible to a platform or partner-admin user."""

    queryset = Partner.objects.all()
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return queryset.none()
    if user.is_superuser:
        return queryset

    return queryset.filter(
        memberships__user=user,
        memberships__role=PartnerMembership.Role.OWNER,
        memberships__is_active=True,
    ).distinct()


def partner_dashboard_snapshot(
    *,
    partner: Partner,
    now: datetime | None = None,
) -> PartnerDashboardSnapshot:
    """Compose existing owner reads into one bounded partner dashboard snapshot."""

    current_time = now or timezone.now()
    zone = get_zone(partner.timezone)
    local_today = current_time.astimezone(zone).date()
    local_tomorrow = local_today + timedelta(days=1)
    period_start = _local_midnight_utc(day=local_today, zone=zone)
    period_end = _local_midnight_utc(day=local_tomorrow + timedelta(days=1), zone=zone)

    period_appointments = tuple(
        appointments_for_partner_period(
            partner=partner,
            start_at=period_start,
            end_at=period_end,
            statuses=DASHBOARD_APPOINTMENT_STATUSES,
        )
    )
    today_appointments = tuple(
        appointment
        for appointment in period_appointments
        if appointment.start_at.astimezone(zone).date() == local_today
    )
    tomorrow_appointments = tuple(
        appointment
        for appointment in period_appointments
        if appointment.start_at.astimezone(zone).date() == local_tomorrow
    )

    pending_queryset = requested_appointments_for_partner(partner=partner)
    failed_queryset = failed_notifications_visible_to_partner(partner)
    schedule_conflicts = upcoming_schedule_conflicts_for_partner(
        partner=partner,
        now=current_time,
    )
    onboarding = partner_onboarding_snapshot(partner=partner)
    setup_status = onboarding.setup_status
    merge_candidates = telegram_clients_with_manual_phone_match(partner)

    return PartnerDashboardSnapshot(
        partner=partner,
        onboarding=onboarding,
        setup_status=setup_status,
        missing_setup_labels=tuple(_setup_step_label(step) for step in setup_status.missing_steps),
        bot_instance=onboarding.bot_instance,
        today=local_today,
        tomorrow=local_tomorrow,
        today_appointments=today_appointments[:DASHBOARD_LIST_LIMIT],
        today_appointment_count=len(today_appointments),
        tomorrow_appointments=tomorrow_appointments[:DASHBOARD_LIST_LIMIT],
        tomorrow_appointment_count=len(tomorrow_appointments),
        pending_requests=tuple(pending_queryset[:DASHBOARD_LIST_LIMIT]),
        pending_request_count=pending_queryset.count(),
        failed_notifications=tuple(failed_queryset[:DASHBOARD_LIST_LIMIT]),
        failed_notification_count=failed_queryset.count(),
        schedule_conflicts=schedule_conflicts[:DASHBOARD_LIST_LIMIT],
        schedule_conflict_count=len(schedule_conflicts),
        today_finance=finance_report_for_partner(
            partner=partner,
            start_date=local_today,
            end_date=local_today,
            now=current_time,
        ),
        merge_candidate_clients=tuple(merge_candidates[:DASHBOARD_LIST_LIMIT]),
        merge_candidate_count=merge_candidates.count(),
    )


def partner_onboarding_snapshot(*, partner: Partner) -> PartnerOnboardingSnapshot:
    """Compose the launch checklist once for every setup-facing adapter."""

    setup_status = get_partner_setup_status(partner)
    missing_steps = set(setup_status.missing_steps)
    bot_instance = bot_instance_for_partner(partner)
    primary_contact = primary_master_telegram_contact(partner)
    connection_checked = bool(
        bot_instance
        and bot_instance.last_checked_at
        and bot_instance.telegram_bot_id
        and bot_instance.telegram_username
        and not bot_instance.last_error_code
    )
    bot_launched = bool(
        bot_instance
        and bot_instance.status == BotInstance.Status.ACTIVE
        and partner.status == Partner.Status.ACTIVE
    )
    required_steps = tuple(
        PartnerOnboardingStep(
            key=step.value,
            label=step.label,
            is_complete=step not in missing_steps,
            is_required=True,
        )
        for step in SetupStep
    )
    operational_steps = (
        PartnerOnboardingStep(
            key=SETUP_CONNECTION_CHECKED,
            label=_("Telegram connection checked"),
            is_complete=connection_checked,
            is_required=False,
        ),
        PartnerOnboardingStep(
            key=SETUP_MASTER_CONTACT,
            label=_("Master Telegram contact"),
            is_complete=primary_contact is not None,
            is_required=False,
        ),
        PartnerOnboardingStep(
            key=SETUP_BOT_LAUNCHED,
            label=_("Bot launched"),
            is_complete=bot_launched,
            is_required=False,
        ),
    )
    return PartnerOnboardingSnapshot(
        partner=partner,
        setup_status=setup_status,
        bot_instance=bot_instance,
        primary_contact=primary_contact,
        required_steps=required_steps,
        operational_steps=operational_steps,
    )


SETTINGS_PROBLEM_MESSAGES = {
    "booking": _(
        "Booking rules contain a value that current validation no longer accepts. "
        "Open the Booking tab, review the values, and save them again."
    ),
    "notifications": _(
        "Notification timing contains a value that current validation no longer accepts. "
        "Open the Notifications tab and save valid values."
    ),
    "reminders": _(
        "Appointment reminder rules contain a value that current validation no longer accepts. "
        "Open the Notifications tab and save the reminder rules again."
    ),
    "penalties": _(
        "Penalty rules contain a value that current validation no longer accepts. "
        "Open the Penalties tab and save valid values."
    ),
}


def partner_settings_warnings(partner: Partner) -> tuple[str, ...]:
    """Explain stored partner settings that today's validation would reject.

    Stored values stay usable (database constraints guard them), so this is an
    admin warning, not a runtime error.
    """

    from apps.finance.services import stored_penalty_settings_problems
    from apps.notifications.services import stored_notification_settings_problems
    from apps.schedule.services import stored_schedule_settings_problems

    problems = (
        *stored_schedule_settings_problems(partner=partner),
        *stored_notification_settings_problems(partner=partner),
        *stored_penalty_settings_problems(partner=partner),
    )
    return tuple(str(SETTINGS_PROBLEM_MESSAGES[problem]) for problem in problems)


def setup_required_partners() -> QuerySet[Partner]:
    """Partners that are still in onboarding/setup state."""

    return Partner.objects.filter(status=Partner.Status.SETUP_REQUIRED)


def active_partners() -> QuerySet[Partner]:
    """Partners whose runtime-facing background jobs may be scheduled."""

    return Partner.objects.filter(status=Partner.Status.ACTIVE)


def partners_with_missing_setup() -> list[tuple[Partner, tuple[str, ...]]]:
    """Small superuser helper for setup/problem views."""

    result: list[tuple[Partner, tuple[str, ...]]] = []
    for partner in setup_required_partners():
        status = get_partner_setup_status(partner)
        result.append((partner, status.missing_steps))
    return result


def _local_midnight_utc(*, day: date, zone) -> datetime:
    return datetime.combine(day, time.min, tzinfo=zone).astimezone(datetime_timezone.utc)


def _setup_step_label(step: str) -> str:
    try:
        return SetupStep(step).label
    except ValueError:
        return step.replace("_", " ").capitalize()
