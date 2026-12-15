from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as datetime_timezone
from functools import partial
from typing import TYPE_CHECKING
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.appointments.models import Appointment, AppointmentProposal
from apps.audit.emitters import (
    emit_notification_manual_retry,
    emit_notification_retries_exhausted,
)
from apps.audit.services import record_audit_event
from apps.bot.selectors import partner_delivery_allowed
from apps.clients.services import mark_client_unreachable
from apps.finance.models import Penalty, PenaltyApplication
from apps.notifications.models import (
    DEFAULT_CLIENT_REMINDER_OFFSETS_MINUTES,
    DEFAULT_MASTER_REMINDER_OFFSET_MINUTES,
    DEFAULT_MORNING_DIGEST_TIME_LOCAL,
    DEFAULT_NOTIFICATION_MAX_ATTEMPTS,
    MAX_CLIENT_REMINDER_OFFSET_MINUTES,
    MAX_CLIENT_REMINDER_RULES,
    MAX_MASTER_REMINDER_OFFSET_MINUTES,
    MAX_STALE_REQUESTED_INTERVAL_MINUTES,
    MIN_CLIENT_REMINDER_OFFSET_MINUTES,
    MIN_MASTER_REMINDER_OFFSET_MINUTES,
    MIN_STALE_REQUESTED_INTERVAL_MINUTES,
    MIN_STALE_REQUESTED_REPEAT_MINUTES,
    NOTIFICATION_RETAIN_DAYS,
    DeliveryAttempt,
    PartnerNotificationSettings,
    ReminderRule,
    ScheduledNotification,
)
from apps.notifications.selectors import active_reminder_rules_for_partner, due_notifications
from apps.team.access import ensure_appointment_permission, ensure_team_permission
from apps.team.routing import TEAM_COPY_RIGHTS, owner_gets, team_recipients
from core.security.masking import mask_sensitive_text
from core.timezones import get_zone

if TYPE_CHECKING:
    from apps.accounts.models import User
    from apps.partners.models import Partner


AUTOMATIC_RETRY_BACKOFFS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
TERMINAL_TELEGRAM_FAILURE_CODES = {"bot_blocked", "user_deactivated", "chat_not_found"}
QUEUED_OR_SENDING_STATUSES = (
    ScheduledNotification.Status.QUEUED,
    ScheduledNotification.Status.SENDING,
)
REQUEST_ACTION_NOTIFICATION_TYPES = (
    ScheduledNotification.Type.MASTER_BOOKING_REQUEST,
    ScheduledNotification.Type.STALE_REQUESTED,
)
CLIENT_TARGET_NOTIFICATION_TYPES = frozenset(
    {
        ScheduledNotification.Type.CLIENT_APPOINTMENT_CREATED,
        ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_CONFIRMED,
        ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_DECLINED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_CANCELLED_BY_MASTER,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_COMPLETED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_NO_SHOW,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_RESTORED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_CORRECTED_TO_CANCELLED_BY_CLIENT,
        ScheduledNotification.Type.CLIENT_PENALTY_CREATED,
        ScheduledNotification.Type.CLIENT_PENALTY_PAID,
        ScheduledNotification.Type.CLIENT_PENALTY_WAIVED,
        ScheduledNotification.Type.CLIENT_PENALTY_APPLIED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        ScheduledNotification.Type.CLIENT_SCHEDULE_CONFLICT_RESCHEDULE_REQUEST,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_MASTER_CHANGED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_ACCEPTED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_DECLINED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_EXPIRED,
    }
)
# A morning digest that could not go out within this delay (for example while the
# partner bot was paused) is skipped instead of arriving on a later day.
MORNING_DIGEST_MAX_DELAY = timedelta(hours=12)
# Statuses an appointment change gives to pending reminders. A reminder in one of
# them never reached Telegram, so it may be queued again for the same time.
REVIVABLE_REMINDER_STATUSES = (
    ScheduledNotification.Status.STALE,
    ScheduledNotification.Status.CANCELLED,
)
MASTER_FAILURE_MARKER_SOURCE_TYPES = frozenset(
    {
        ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL,
    }
)
# Appointment reminders whose final send/failure outcome is part of the
# partner-visible Activity Log (PRODUCT_REQUIREMENTS.md > Audit Logs).
AUDITED_REMINDER_NOTIFICATION_TYPES = frozenset(
    {
        ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER,
    }
)


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    """Adapter-neutral result returned by a notification delivery backend."""

    success: bool
    failure_code: str = ""
    failure_message: str = ""
    terminal: bool = False
    skipped: bool = False
    retry_after_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class DispatchSummary:
    sent: int = 0
    failed: int = 0
    queued_for_retry: int = 0
    skipped: int = 0
    ignored: int = 0

    def add(self, status: str) -> DispatchSummary:
        if status == ScheduledNotification.Status.SENT:
            return DispatchSummary(
                sent=self.sent + 1,
                failed=self.failed,
                queued_for_retry=self.queued_for_retry,
                skipped=self.skipped,
                ignored=self.ignored,
            )
        if status == ScheduledNotification.Status.FAILED:
            return DispatchSummary(
                sent=self.sent,
                failed=self.failed + 1,
                queued_for_retry=self.queued_for_retry,
                skipped=self.skipped,
                ignored=self.ignored,
            )
        if status == ScheduledNotification.Status.QUEUED:
            return DispatchSummary(
                sent=self.sent,
                failed=self.failed,
                queued_for_retry=self.queued_for_retry + 1,
                skipped=self.skipped,
                ignored=self.ignored,
            )
        if status in {ScheduledNotification.Status.SKIPPED, ScheduledNotification.Status.STALE}:
            return DispatchSummary(
                sent=self.sent,
                failed=self.failed,
                queued_for_retry=self.queued_for_retry,
                skipped=self.skipped + 1,
                ignored=self.ignored,
            )
        return DispatchSummary(
            sent=self.sent,
            failed=self.failed,
            queued_for_retry=self.queued_for_retry,
            skipped=self.skipped,
            ignored=self.ignored + 1,
        )


DeliverNotification = Callable[[ScheduledNotification], DeliveryResult]


def get_or_create_notification_settings(*, partner: Partner) -> PartnerNotificationSettings:
    """Return partner notification settings with MVP defaults."""

    settings, _created = PartnerNotificationSettings.objects.get_or_create(partner=partner)
    return settings


def ensure_default_reminder_rules(*, partner: Partner) -> tuple[ReminderRule, ...]:
    """Create default client/master reminder rules if they do not exist yet."""

    defaults = [
        (ReminderRule.Target.CLIENT, offset) for offset in DEFAULT_CLIENT_REMINDER_OFFSETS_MINUTES
    ]
    defaults.append((ReminderRule.Target.MASTER, DEFAULT_MASTER_REMINDER_OFFSET_MINUTES))

    rules: list[ReminderRule] = []
    for target, offset in defaults:
        rule, _created = ReminderRule.objects.get_or_create(
            partner=partner,
            target=target,
            offset_minutes=offset,
            defaults={"is_active": True},
        )
        rules.append(rule)
    return tuple(rules)


def update_partner_notification_settings(
    *,
    actor: User,
    partner: Partner,
    quiet_hours_enabled: bool,
    quiet_hours_start_local: time,
    quiet_hours_end_local: time,
    morning_digest_enabled: bool,
    morning_digest_time_local: time,
    stale_requested_base_interval_minutes: int,
) -> PartnerNotificationSettings:
    """Update partner notification timing through one tenant-safe transaction."""

    ensure_team_permission(actor, partner, "salon.settings", require_all=True)
    _validate_notification_settings_input(
        quiet_hours_enabled=quiet_hours_enabled,
        quiet_hours_start_local=quiet_hours_start_local,
        quiet_hours_end_local=quiet_hours_end_local,
        morning_digest_enabled=morning_digest_enabled,
        morning_digest_time_local=morning_digest_time_local,
        stale_requested_base_interval_minutes=stale_requested_base_interval_minutes,
    )
    with transaction.atomic():
        settings, _created = PartnerNotificationSettings.objects.select_for_update().get_or_create(
            partner=partner
        )
        settings.quiet_hours_enabled = quiet_hours_enabled
        settings.quiet_hours_start_local = quiet_hours_start_local
        settings.quiet_hours_end_local = quiet_hours_end_local
        settings.morning_digest_enabled = morning_digest_enabled
        settings.morning_digest_time_local = morning_digest_time_local
        settings.stale_requested_base_interval_minutes = stale_requested_base_interval_minutes
        settings.save()
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="notification.settings_updated",
            target=settings,
            message="Notification settings updated.",
            payload={
                "quiet_hours_enabled": settings.quiet_hours_enabled,
                "quiet_hours_start_local": settings.quiet_hours_start_local.isoformat(
                    timespec="minutes"
                ),
                "quiet_hours_end_local": settings.quiet_hours_end_local.isoformat(
                    timespec="minutes"
                ),
                "morning_digest_enabled": settings.morning_digest_enabled,
                "morning_digest_time_local": settings.morning_digest_time_local.isoformat(
                    timespec="minutes"
                ),
                "stale_requested_base_interval_minutes": (
                    settings.stale_requested_base_interval_minutes
                ),
            },
        )
    return settings


def replace_partner_reminder_rules(
    *,
    actor: User,
    partner: Partner,
    client_offsets_minutes: Iterable[int],
    master_offset_minutes: int | None,
) -> tuple[ReminderRule, ...]:
    """Replace active reminder rules while retaining old rows for delivery history."""

    ensure_team_permission(actor, partner, "salon.settings", require_all=True)
    normalized_client_offsets = _validate_client_reminder_offsets(client_offsets_minutes)
    if master_offset_minutes is not None:
        _validate_reminder_offset(
            master_offset_minutes,
            field_name="master_offset_minutes",
            minimum=MIN_MASTER_REMINDER_OFFSET_MINUTES,
            maximum=MAX_MASTER_REMINDER_OFFSET_MINUTES,
        )

    desired_keys = {(ReminderRule.Target.CLIENT, offset) for offset in normalized_client_offsets}
    if master_offset_minutes is not None:
        desired_keys.add((ReminderRule.Target.MASTER, master_offset_minutes))

    with transaction.atomic():
        settings, _created = PartnerNotificationSettings.objects.select_for_update().get_or_create(
            partner=partner
        )
        existing_rules = {
            (rule.target, rule.offset_minutes): rule
            for rule in ReminderRule.objects.select_for_update().filter(partner=partner)
        }
        for key, rule in existing_rules.items():
            should_be_active = key in desired_keys
            if rule.is_active != should_be_active:
                rule.is_active = should_be_active
                rule.save(update_fields=["is_active", "updated_at"])

        for target, offset_minutes in desired_keys - existing_rules.keys():
            ReminderRule.objects.create(
                partner=partner,
                target=target,
                offset_minutes=offset_minutes,
                is_active=True,
            )

        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="notification.reminder_rules_updated",
            target=settings,
            message="Appointment reminder rules updated.",
            payload={
                "client_offsets_minutes": list(normalized_client_offsets),
                "master_enabled": master_offset_minutes is not None,
                "master_offset_minutes": master_offset_minutes,
            },
        )

    return tuple(active_reminder_rules_for_partner(partner=partner))


def stored_notification_settings_problems(*, partner: Partner) -> tuple[str, ...]:
    """Return areas whose stored notification values fail today's validation.

    The database constraints keep values usable, so runtime never crashes on them;
    this read-only check lets admin warn when validation rules became stricter.
    """

    problems: list[str] = []
    settings = PartnerNotificationSettings.objects.filter(partner=partner).first()
    if settings is not None:
        try:
            _validate_notification_settings_input(
                quiet_hours_enabled=settings.quiet_hours_enabled,
                quiet_hours_start_local=settings.quiet_hours_start_local,
                quiet_hours_end_local=settings.quiet_hours_end_local,
                morning_digest_enabled=settings.morning_digest_enabled,
                morning_digest_time_local=settings.morning_digest_time_local,
                stale_requested_base_interval_minutes=(
                    settings.stale_requested_base_interval_minutes
                ),
            )
        except ValidationError:
            problems.append("notifications")
    rules = tuple(active_reminder_rules_for_partner(partner=partner))
    try:
        _validate_client_reminder_offsets(
            rule.offset_minutes for rule in rules if rule.target == ReminderRule.Target.CLIENT
        )
        for rule in rules:
            if rule.target == ReminderRule.Target.MASTER:
                _validate_reminder_offset(
                    rule.offset_minutes,
                    field_name="master_offset_minutes",
                    minimum=MIN_MASTER_REMINDER_OFFSET_MINUTES,
                    maximum=MAX_MASTER_REMINDER_OFFSET_MINUTES,
                )
    except ValidationError:
        problems.append("reminders")
    return tuple(problems)


def _validate_notification_settings_input(
    *,
    quiet_hours_enabled: bool,
    quiet_hours_start_local: time,
    quiet_hours_end_local: time,
    morning_digest_enabled: bool,
    morning_digest_time_local: time,
    stale_requested_base_interval_minutes: int,
) -> None:
    for field_name, value in (
        ("quiet_hours_enabled", quiet_hours_enabled),
        ("morning_digest_enabled", morning_digest_enabled),
    ):
        if not isinstance(value, bool):
            raise ValidationError({field_name: "This value must be true or false."})
    for field_name, value in (
        ("quiet_hours_start_local", quiet_hours_start_local),
        ("quiet_hours_end_local", quiet_hours_end_local),
        ("morning_digest_time_local", morning_digest_time_local),
    ):
        if not isinstance(value, time):
            raise ValidationError({field_name: "Enter a valid local time."})
    _validate_reminder_offset(
        stale_requested_base_interval_minutes,
        field_name="stale_requested_base_interval_minutes",
        minimum=MIN_STALE_REQUESTED_INTERVAL_MINUTES,
        maximum=MAX_STALE_REQUESTED_INTERVAL_MINUTES,
    )


def _validate_client_reminder_offsets(offsets: Iterable[int]) -> tuple[int, ...]:
    normalized = tuple(offsets)
    if len(normalized) > MAX_CLIENT_REMINDER_RULES:
        raise ValidationError(
            {
                "client_offsets_minutes": (
                    f"Configure at most {MAX_CLIENT_REMINDER_RULES} client reminders."
                )
            }
        )
    if len(set(normalized)) != len(normalized):
        raise ValidationError({"client_offsets_minutes": "Client reminder times must be unique."})
    for offset in normalized:
        _validate_reminder_offset(
            offset,
            field_name="client_offsets_minutes",
            minimum=MIN_CLIENT_REMINDER_OFFSET_MINUTES,
            maximum=MAX_CLIENT_REMINDER_OFFSET_MINUTES,
        )
    return tuple(sorted(normalized, reverse=True))


def _validate_reminder_offset(
    value: int,
    *,
    field_name: str,
    minimum: int,
    maximum: int,
) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError({field_name: "Enter a whole number of minutes."})
    if value < minimum or value > maximum:
        raise ValidationError(
            {field_name: f"Value must be between {minimum} and {maximum} minutes."}
        )


def schedule_reminders_for_confirmed_appointment(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> tuple[ScheduledNotification, ...]:
    """Schedule client/master appointment reminders for a confirmed appointment."""

    if appointment.status != Appointment.Status.CONFIRMED:
        return ()

    current_time = now or timezone.now()
    settings = get_or_create_notification_settings(partner=appointment.partner)
    ensure_default_reminder_rules(partner=appointment.partner)
    scheduled: list[ScheduledNotification] = []

    client_has_telegram = bool(appointment.client_profile.telegram_identity_id)
    for rule in active_reminder_rules_for_partner(partner=appointment.partner):
        if rule.target == ReminderRule.Target.CLIENT and not client_has_telegram:
            continue
        due_at = appointment.start_at - timedelta(minutes=rule.offset_minutes)
        due_at = apply_quiet_hours(
            due_at=due_at,
            partner=appointment.partner,
            settings=settings,
        )
        notification_type = _notification_type_for_reminder_rule(rule)
        notification = _upsert_scheduled_notification(
            partner=appointment.partner,
            appointment=appointment,
            client_profile=appointment.client_profile,
            reminder_rule=rule,
            type=notification_type,
            due_at=due_at,
            idempotency_key=_appointment_reminder_idempotency_key(
                appointment=appointment,
                notification_type=notification_type,
                offset_minutes=rule.offset_minutes,
            ),
            now=current_time,
        )
        scheduled.append(
            _revive_invalidated_reminder(
                notification=notification,
                due_at=due_at,
                now=current_time,
            )
        )
    return tuple(scheduled)


def _revive_invalidated_reminder(
    *,
    notification: ScheduledNotification,
    due_at: datetime,
    now: datetime,
) -> ScheduledNotification:
    """Queue a reminder again when the same appointment time is confirmed again.

    The reminder idempotency key is stable for one appointment time, so a restored
    appointment or a move back to an earlier time finds the old row that an
    appointment change made stale. Only rows that never reached Telegram are
    revived; a reminder that was already sent for this time is not repeated.
    """

    revived = ScheduledNotification.objects.filter(
        id=notification.id,
        status__in=REVIVABLE_REMINDER_STATUSES,
    ).update(
        status=ScheduledNotification.Status.QUEUED,
        due_at=due_at,
        attempt_count=0,
        last_failure_code="",
        last_failure_message_masked="",
        failed_visible_to_partner=False,
        retain_until=max(now, due_at) + timedelta(days=NOTIFICATION_RETAIN_DAYS),
        updated_at=now,
    )
    if revived:
        notification.refresh_from_db()
    return notification


def schedule_manual_appointment_created_notification(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the immediate client notice for a partner-created appointment."""

    if (
        appointment.status != Appointment.Status.CONFIRMED
        or appointment.source != Appointment.Source.PARTNER_ADMIN
        or not appointment.client_profile.telegram_identity_id
    ):
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=appointment.partner,
    )
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_CREATED,
        due_at=due_at,
        idempotency_key=f"appointment:{appointment.id}:client_created",
        now=current_time,
    )


def schedule_master_booking_request_notification(
    *,
    appointment: Appointment,
    request_revision: str = "",
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the initial actionable master notice for a client booking request."""

    if appointment.status != Appointment.Status.REQUESTED:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=appointment.partner,
    )
    idempotency_key = f"appointment:{appointment.id}:master:booking_request"
    if request_revision:
        idempotency_key = f"{idempotency_key}:{request_revision}"
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.MASTER_BOOKING_REQUEST,
        due_at=due_at,
        idempotency_key=idempotency_key,
        now=current_time,
    )


def schedule_master_client_booked_notification(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the master notice for a client-created auto-confirmed booking."""

    if (
        appointment.status != Appointment.Status.CONFIRMED
        or appointment.source != Appointment.Source.CLIENT_BOT
        or appointment.created_by_id is not None
    ):
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=appointment.partner,
    )
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.MASTER_CLIENT_BOOKED_APPOINTMENT,
        due_at=due_at,
        idempotency_key=f"appointment:{appointment.id}:master:client_booked",
        now=current_time,
    )


def schedule_client_booking_request_confirmed_notification(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the client notice produced when a master confirms a request."""

    if (
        appointment.status != Appointment.Status.CONFIRMED
        or not appointment.client_profile.telegram_identity_id
    ):
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=appointment.partner)
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_CONFIRMED,
        due_at=due_at,
        idempotency_key=f"appointment:{appointment.id}:client:request_confirmed",
        now=current_time,
    )


def schedule_client_booking_request_declined_notification(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the client notice produced when a master declines a request."""

    if (
        appointment.status != Appointment.Status.CANCELLED_BY_MASTER
        or not appointment.client_profile.telegram_identity_id
    ):
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=appointment.partner)
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_DECLINED,
        due_at=due_at,
        idempotency_key=f"appointment:{appointment.id}:client:request_declined",
        now=current_time,
    )


def schedule_client_appointment_status_notification(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue a client-visible notice for a master-controlled final status."""

    type_by_status = {
        Appointment.Status.CANCELLED_BY_MASTER: (
            ScheduledNotification.Type.CLIENT_APPOINTMENT_CANCELLED_BY_MASTER
        ),
        Appointment.Status.COMPLETED: ScheduledNotification.Type.CLIENT_APPOINTMENT_COMPLETED,
        Appointment.Status.NO_SHOW: ScheduledNotification.Type.CLIENT_APPOINTMENT_NO_SHOW,
    }
    notification_type = type_by_status.get(appointment.status)
    if notification_type is None or not appointment.client_profile.telegram_identity_id:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=appointment.partner)
    status_version = appointment.status_changed_at or current_time
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=notification_type,
        due_at=due_at,
        idempotency_key=(
            f"appointment:{appointment.id}:client:status:{appointment.status}:"
            f"{status_version.isoformat()}"
        ),
        now=current_time,
    )


def schedule_client_appointment_correction_notification(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue a client notice for a final-status correction that has no normal notice.

    Restoring a future appointment to `confirmed` and correcting an outcome to
    `cancelled_by_client` change what the client sees in the bot, but neither has a
    regular status message. Corrections to other final statuses reuse
    `schedule_client_appointment_status_notification`.
    """

    type_by_status = {
        Appointment.Status.CONFIRMED: ScheduledNotification.Type.CLIENT_APPOINTMENT_RESTORED,
        Appointment.Status.CANCELLED_BY_CLIENT: (
            ScheduledNotification.Type.CLIENT_APPOINTMENT_CORRECTED_TO_CANCELLED_BY_CLIENT
        ),
    }
    notification_type = type_by_status.get(appointment.status)
    if notification_type is None or not appointment.client_profile.telegram_identity_id:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=appointment.partner)
    status_version = appointment.status_changed_at or current_time
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=notification_type,
        due_at=due_at,
        idempotency_key=(
            f"appointment:{appointment.id}:client:correction:{appointment.status}:"
            f"{status_version.isoformat()}"
        ),
        now=current_time,
    )


def schedule_client_penalty_notification(
    *,
    penalty: Penalty,
    event: str,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue one client-visible penalty lifecycle event."""

    type_by_event = {
        "created": ScheduledNotification.Type.CLIENT_PENALTY_CREATED,
        "paid": ScheduledNotification.Type.CLIENT_PENALTY_PAID,
        "waived": ScheduledNotification.Type.CLIENT_PENALTY_WAIVED,
    }
    notification_type = type_by_event.get(event)
    if notification_type is None:
        raise ValidationError({"event": "Unsupported penalty notification event."})
    if not penalty.client_profile.telegram_identity_id:
        return None
    if event == "created":
        if penalty.status not in {
            Penalty.Status.UNPAID,
            Penalty.Status.APPLIED_TO_APPOINTMENT,
        }:
            return None
        if penalty.source_appointment_id is None:
            return None
        if penalty.reason == Penalty.Reason.LATE_ARRIVAL and penalty.late_by_minutes is None:
            return None
    elif event == "paid" and penalty.status != Penalty.Status.PAID:
        return None
    elif event == "waived" and penalty.status != Penalty.Status.WAIVED:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=penalty.partner)
    return _upsert_scheduled_notification(
        partner=penalty.partner,
        appointment=None,
        penalty=penalty,
        client_profile=penalty.client_profile,
        reminder_rule=None,
        type=notification_type,
        due_at=due_at,
        idempotency_key=f"penalty:{penalty.id}:client:{event}",
        now=current_time,
    )


def schedule_master_penalty_notification(
    *,
    penalty: Penalty,
    event: str,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue one master-facing penalty lifecycle notice for the primary contact."""

    type_by_event = {
        "created": ScheduledNotification.Type.MASTER_PENALTY_CREATED,
        "paid": ScheduledNotification.Type.MASTER_PENALTY_PAID,
        "waived": ScheduledNotification.Type.MASTER_PENALTY_WAIVED,
    }
    notification_type = type_by_event.get(event)
    if notification_type is None:
        raise ValidationError({"event": "Unsupported penalty notification event."})
    expected_statuses = {
        "created": {Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT},
        "paid": {Penalty.Status.PAID},
        "waived": {Penalty.Status.WAIVED},
    }[event]
    if penalty.status not in expected_statuses:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=penalty.partner)
    return _upsert_scheduled_notification(
        partner=penalty.partner,
        appointment=None,
        penalty=penalty,
        client_profile=penalty.client_profile,
        reminder_rule=None,
        type=notification_type,
        due_at=due_at,
        idempotency_key=f"penalty:{penalty.id}:master:{event}",
        now=current_time,
    )


def schedule_client_penalty_applied_notification(
    *,
    application: PenaltyApplication,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the client notice that a penalty was added to an appointment total."""

    penalty = application.penalty
    if application.status != PenaltyApplication.Status.ACTIVE:
        return None
    if not penalty.client_profile.telegram_identity_id:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=penalty.partner)
    return _upsert_scheduled_notification(
        partner=penalty.partner,
        appointment=application.appointment,
        penalty=penalty,
        client_profile=penalty.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.CLIENT_PENALTY_APPLIED,
        due_at=due_at,
        idempotency_key=f"penalty-application:{application.id}:client:applied",
        now=current_time,
    )


def schedule_master_client_cancelled_notification(
    *,
    appointment: Appointment,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the immediate master notice for a client cancellation."""

    if appointment.status != Appointment.Status.CANCELLED_BY_CLIENT:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=appointment.partner,
    )
    status_version = appointment.status_changed_at or current_time
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.MASTER_CLIENT_CANCELLED_APPOINTMENT,
        due_at=due_at,
        idempotency_key=(
            f"appointment:{appointment.id}:master_client_cancelled:{status_version.isoformat()}"
        ),
        now=current_time,
    )


def schedule_master_client_reschedule_notification(
    *,
    appointment: Appointment,
    proposal: AppointmentProposal | None = None,
    now: datetime | None = None,
) -> ScheduledNotification:
    """Queue a master notice for an auto-move or a pending client request."""

    if proposal is not None:
        if (
            proposal.appointment_id != appointment.id
            or proposal.status != AppointmentProposal.Status.PENDING
            or proposal.created_by_id is not None
        ):
            raise ValidationError({"proposal": "Proposal is not a pending client request."})
        idempotency_key = f"proposal:{proposal.id}:master:client_requested"
    else:
        if appointment.status != Appointment.Status.CONFIRMED:
            raise ValidationError(
                {"appointment": "Auto-rescheduled appointment must be confirmed."}
            )
        idempotency_key = (
            f"appointment:{appointment.id}:master:client_rescheduled:"
            f"{appointment.start_at.isoformat()}"
        )

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=appointment.partner)
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        appointment_proposal=proposal,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.MASTER_CLIENT_REQUESTED_RESCHEDULE,
        due_at=due_at,
        idempotency_key=idempotency_key,
        now=current_time,
    )


def schedule_client_appointment_proposal_notification(
    *,
    proposal: AppointmentProposal,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue a client-visible appointment change proposal."""

    if (
        proposal.status != AppointmentProposal.Status.PENDING
        or not proposal.appointment.client_profile.telegram_identity_id
    ):
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=proposal.partner,
    )
    return _upsert_scheduled_notification(
        partner=proposal.partner,
        appointment=proposal.appointment,
        appointment_proposal=proposal,
        client_profile=proposal.appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL,
        due_at=due_at,
        idempotency_key=f"proposal:{proposal.id}:client_created",
        now=current_time,
    )


def schedule_client_schedule_conflict_reschedule_request(
    *,
    appointment: Appointment,
    conflict_fingerprint: str,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue one client request to choose a new time for an active schedule conflict."""

    current_time = now or timezone.now()
    if (
        appointment.status != Appointment.Status.CONFIRMED
        or appointment.start_at <= current_time
        or not appointment.client_profile.telegram_identity_id
    ):
        return None
    if len(conflict_fingerprint) != 64 or any(
        character not in "0123456789abcdef" for character in conflict_fingerprint
    ):
        raise ValidationError({"conflict_fingerprint": "Invalid schedule conflict fingerprint."})

    due_at = apply_quiet_hours(due_at=current_time, partner=appointment.partner)
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.CLIENT_SCHEDULE_CONFLICT_RESCHEDULE_REQUEST,
        due_at=due_at,
        idempotency_key=_schedule_conflict_reschedule_idempotency_key(
            appointment=appointment,
            conflict_fingerprint=conflict_fingerprint,
        ),
        now=current_time,
    )


def schedule_master_proposal_response_notification(
    *,
    proposal: AppointmentProposal,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the accepted/declined proposal outcome for the partner contact."""

    type_by_status = {
        AppointmentProposal.Status.ACCEPTED: (
            ScheduledNotification.Type.MASTER_CLIENT_ACCEPTED_PROPOSAL
        ),
        AppointmentProposal.Status.DECLINED: (
            ScheduledNotification.Type.MASTER_CLIENT_DECLINED_PROPOSAL
        ),
    }
    notification_type = type_by_status.get(proposal.status)
    if notification_type is None:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=proposal.partner,
    )
    return _upsert_scheduled_notification(
        partner=proposal.partner,
        appointment=proposal.appointment,
        appointment_proposal=proposal,
        client_profile=proposal.appointment.client_profile,
        reminder_rule=None,
        type=notification_type,
        due_at=due_at,
        idempotency_key=f"proposal:{proposal.id}:master:{proposal.status}",
        now=current_time,
    )


def schedule_client_proposal_response_notification(
    *,
    proposal: AppointmentProposal,
    now: datetime | None = None,
) -> ScheduledNotification | None:
    """Queue the partner's accepted/declined response to a client request."""

    if proposal.created_by_id is not None:
        return None
    type_by_status = {
        AppointmentProposal.Status.ACCEPTED: (
            ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_ACCEPTED
        ),
        AppointmentProposal.Status.DECLINED: (
            ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_DECLINED
        ),
    }
    notification_type = type_by_status.get(proposal.status)
    if notification_type is None or not proposal.appointment.client_profile.telegram_identity_id:
        return None

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(due_at=current_time, partner=proposal.partner)
    return _upsert_scheduled_notification(
        partner=proposal.partner,
        appointment=proposal.appointment,
        appointment_proposal=proposal,
        client_profile=proposal.appointment.client_profile,
        reminder_rule=None,
        type=notification_type,
        due_at=due_at,
        idempotency_key=f"proposal:{proposal.id}:client:{proposal.status}",
        now=current_time,
    )


def schedule_expired_proposal_notifications(
    *,
    proposal: AppointmentProposal,
    now: datetime | None = None,
) -> tuple[ScheduledNotification, ...]:
    """Queue expiry notices for every reachable side of an expired proposal."""

    if proposal.status != AppointmentProposal.Status.EXPIRED:
        return ()

    current_time = now or timezone.now()
    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=proposal.partner,
    )
    scheduled = [
        _upsert_scheduled_notification(
            partner=proposal.partner,
            appointment=proposal.appointment,
            appointment_proposal=proposal,
            client_profile=proposal.appointment.client_profile,
            reminder_rule=None,
            type=ScheduledNotification.Type.MASTER_APPOINTMENT_PROPOSAL_EXPIRED,
            due_at=due_at,
            idempotency_key=f"proposal:{proposal.id}:master:expired",
            now=current_time,
        )
    ]
    if proposal.appointment.client_profile.telegram_identity_id:
        scheduled.append(
            _upsert_scheduled_notification(
                partner=proposal.partner,
                appointment=proposal.appointment,
                appointment_proposal=proposal,
                client_profile=proposal.appointment.client_profile,
                reminder_rule=None,
                type=ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_EXPIRED,
                due_at=due_at,
                idempotency_key=f"proposal:{proposal.id}:client:expired",
                now=current_time,
            )
        )
    return tuple(scheduled)


def schedule_stale_requested_notification(
    *,
    appointment: Appointment,
    sequence: int = 0,
    anchor_at: datetime | None = None,
) -> ScheduledNotification | None:
    """Schedule the next stale requested reminder for the master."""

    if appointment.status != Appointment.Status.REQUESTED or _has_pending_requested_alternatives(
        appointment
    ):
        return None

    settings = get_or_create_notification_settings(partner=appointment.partner)
    anchor = anchor_at or appointment.requested_at or appointment.created_at
    interval = stale_requested_interval_for_sequence(
        base_minutes=settings.stale_requested_base_interval_minutes,
        sequence=sequence,
    )
    due_at = apply_quiet_hours(
        due_at=anchor + timedelta(minutes=interval),
        partner=appointment.partner,
        settings=settings,
    )
    return _upsert_scheduled_notification(
        partner=appointment.partner,
        appointment=appointment,
        client_profile=appointment.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.STALE_REQUESTED,
        due_at=due_at,
        idempotency_key=f"appointment:{appointment.id}:stale_requested:{sequence}",
        stale_sequence=sequence,
        now=timezone.now(),
    )


def resume_stale_requested_notification(
    *,
    appointment: Appointment,
    anchor_at: datetime | None = None,
) -> ScheduledNotification | None:
    """Continue the reminder sequence after a client declines/cancels alternatives."""

    last_sequence = (
        ScheduledNotification.objects.filter(
            appointment=appointment,
            type=ScheduledNotification.Type.STALE_REQUESTED,
        )
        .order_by("-stale_sequence")
        .values_list("stale_sequence", flat=True)
        .first()
    )
    return schedule_stale_requested_notification(
        appointment=appointment,
        sequence=(last_sequence + 1 if last_sequence is not None else 0),
        anchor_at=anchor_at,
    )


def schedule_morning_digest(
    *,
    partner: Partner,
    digest_date: date,
) -> ScheduledNotification | None:
    """Schedule a partner morning digest for one local date."""

    settings = get_or_create_notification_settings(partner=partner)
    if not settings.morning_digest_enabled:
        return None

    partner_zone = get_zone(partner.timezone)
    local_due_at = datetime.combine(
        digest_date,
        settings.morning_digest_time_local or DEFAULT_MORNING_DIGEST_TIME_LOCAL,
        tzinfo=partner_zone,
    )
    due_at = local_due_at.astimezone(datetime_timezone.utc)
    return _upsert_scheduled_notification(
        partner=partner,
        appointment=None,
        client_profile=None,
        reminder_rule=None,
        type=ScheduledNotification.Type.MASTER_MORNING_DIGEST,
        due_at=due_at,
        idempotency_key=f"partner:{partner.id}:morning_digest:{digest_date.isoformat()}",
        now=timezone.now(),
    )


def cancel_pending_notifications_for_appointment(
    *,
    appointment: Appointment,
    status: str = ScheduledNotification.Status.STALE,
) -> int:
    """Make old pending reminders unable to send after appointment changes."""

    if status not in {
        ScheduledNotification.Status.CANCELLED,
        ScheduledNotification.Status.STALE,
        ScheduledNotification.Status.SKIPPED,
    }:
        raise ValidationError({"status": "Unsupported cancellation status."})

    return ScheduledNotification.objects.filter(
        appointment=appointment,
        status__in=QUEUED_OR_SENDING_STATUSES,
    ).update(status=status, updated_at=timezone.now())


def stale_pending_request_notifications(*, appointment: Appointment) -> int:
    """Stop request-action notices while the client considers offered alternatives."""

    return ScheduledNotification.objects.filter(
        appointment=appointment,
        type__in=REQUEST_ACTION_NOTIFICATION_TYPES,
        status__in=QUEUED_OR_SENDING_STATUSES,
    ).update(status=ScheduledNotification.Status.STALE, updated_at=timezone.now())


def dispatch_due_notifications(
    *,
    deliver: DeliverNotification,
    now: datetime | None = None,
    limit: int = 100,
) -> DispatchSummary:
    """Dispatch due queued notifications with durable idempotent state."""

    current_time = now or timezone.now()
    summary = DispatchSummary()
    notification_ids = list(
        due_notifications(now=current_time).values_list("id", flat=True)[:limit]
    )
    for notification_id in notification_ids:
        notification = ScheduledNotification.objects.get(id=notification_id)
        final_status = dispatch_notification(
            notification=notification,
            deliver=deliver,
            now=current_time,
        )
        summary = summary.add(final_status)
    return summary


def dispatch_notification(
    *,
    notification: ScheduledNotification,
    deliver: DeliverNotification,
    now: datetime | None = None,
) -> str:
    """Dispatch one notification without holding DB locks during delivery I/O."""

    current_time = now or timezone.now()
    prepared = _prepare_notification_for_delivery(
        notification=notification,
        now=current_time,
    )
    if prepared is None:
        return ScheduledNotification.Status.SKIPPED

    result = deliver(prepared)
    final_status = _record_delivery_result(
        notification=prepared,
        result=result,
        now=current_time,
    )
    if (
        final_status == ScheduledNotification.Status.SENT
        and prepared.type == ScheduledNotification.Type.STALE_REQUESTED
        and prepared.team_member_id is None
    ):
        prepared.refresh_from_db()
        if prepared.appointment and prepared.appointment.status == Appointment.Status.REQUESTED:
            schedule_stale_requested_notification(
                appointment=prepared.appointment,
                sequence=prepared.stale_sequence + 1,
                anchor_at=current_time,
            )
    return final_status


def resend_failed_notification(
    *,
    actor: User,
    notification: ScheduledNotification,
    deliver: DeliverNotification | None = None,
) -> ScheduledNotification:
    """Send a partner-visible failed notification again; every channel uses this.

    Without ``deliver`` (admin) the worker sends it on its next pass; with it (the
    master's Telegram button) it is sent right away when the bot is active. While
    the partner or bot is stopped it waits in the queue. The delivery history is
    kept, and obsolete notifications are skipped instead of being sent late.
    """

    if notification.appointment_id:
        ensure_appointment_permission(actor, notification.appointment, "bookings.message")
    else:
        ensure_team_permission(
            actor, notification.partner, "bookings.message", require_all=True
        )
    if not notification.failed_visible_to_partner:
        raise ValidationError({"notification": "Only failed notifications can be resent."})
    current_time = timezone.now()
    with transaction.atomic():
        queued = retry_failed_notification(notification=notification, now=current_time)
        record_audit_event(
            partner=notification.partner,
            actor=actor,
            event_type="notification.resend_requested",
            target=queued,
            message="Failed notification queued again.",
            payload={"notification_type": queued.type},
        )
    if deliver is not None:
        # Telegram I/O happens only after the queue change and audit are committed.
        queued = _dispatch_requeued_notification(
            notification=queued,
            deliver=deliver,
            now=current_time,
        )
    return queued


def retry_failed_notification(
    *,
    notification: ScheduledNotification,
    deliver: DeliverNotification | None = None,
    now: datetime | None = None,
) -> ScheduledNotification:
    """Queue or immediately retry a failed notification after a master action."""

    current_time = now or timezone.now()
    with transaction.atomic():
        locked = ScheduledNotification.objects.select_for_update().get(id=notification.id)
        if locked.status != ScheduledNotification.Status.FAILED:
            raise ValidationError({"status": "Only failed notifications can be retried."})
        locked.status = ScheduledNotification.Status.QUEUED
        locked.due_at = current_time
        locked.save(update_fields=["status", "due_at", "updated_at"])
        emit_notification_manual_retry(notification=locked)

    if deliver is not None:
        locked = _dispatch_requeued_notification(
            notification=locked,
            deliver=deliver,
            now=current_time,
        )
    return locked


def _dispatch_requeued_notification(
    *,
    notification: ScheduledNotification,
    deliver: DeliverNotification,
    now: datetime,
) -> ScheduledNotification:
    """Send a just-requeued notification now, unless delivery is on hold."""

    if not partner_delivery_allowed(notification.partner):
        return notification
    dispatch_notification(notification=notification, deliver=deliver, now=now)
    notification.refresh_from_db()
    if (
        notification.status == ScheduledNotification.Status.SKIPPED
        and notification.failed_visible_to_partner
    ):
        notification.failed_visible_to_partner = False
        notification.save(update_fields=["failed_visible_to_partner", "updated_at"])
    return notification


def schedule_failed_delivery_to_master(
    *,
    source_notification: ScheduledNotification,
    now: datetime | None = None,
) -> ScheduledNotification:
    """Create one durable master marker for an exhausted client reminder."""

    current_time = now or timezone.now()
    if source_notification.type not in MASTER_FAILURE_MARKER_SOURCE_TYPES:
        raise ValidationError({"source_notification": "Unsupported failed notification type."})
    if source_notification.status != ScheduledNotification.Status.FAILED:
        raise ValidationError({"source_notification": "Source notification is not failed."})
    if source_notification.appointment_id is None or source_notification.client_profile_id is None:
        raise ValidationError(
            {"source_notification": "Failed reminder requires appointment and client."}
        )

    due_at = apply_quiet_hours(
        due_at=current_time,
        partner=source_notification.partner,
    )
    return _upsert_scheduled_notification(
        partner=source_notification.partner,
        appointment=source_notification.appointment,
        client_profile=source_notification.client_profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.FAILED_DELIVERY_TO_MASTER,
        due_at=due_at,
        idempotency_key=f"failed-delivery-to-master:{source_notification.id}",
        now=current_time,
        source_notification=source_notification,
    )


def apply_quiet_hours(
    *,
    due_at: datetime,
    partner: Partner,
    settings: PartnerNotificationSettings | None = None,
) -> datetime:
    """Move a due time to the first moment after quiet hours if needed."""

    if timezone.is_naive(due_at):
        raise ValidationError({"due_at": "Datetime must be timezone-aware."})

    settings = settings or get_or_create_notification_settings(partner=partner)
    if not settings.quiet_hours_enabled:
        return due_at

    partner_zone = get_zone(partner.timezone)
    local_due = due_at.astimezone(partner_zone)
    start = settings.quiet_hours_start_local
    end = settings.quiet_hours_end_local
    if not _is_inside_quiet_hours(local_due.time(), start=start, end=end):
        return due_at

    quiet_end_date = local_due.date()
    if start > end and local_due.time() >= start:
        quiet_end_date += timedelta(days=1)

    adjusted = datetime.combine(quiet_end_date, end, tzinfo=partner_zone)
    return adjusted.astimezone(datetime_timezone.utc)


def stale_requested_interval_for_sequence(*, base_minutes: int, sequence: int) -> int:
    """Return configured stale-request interval halved down to the 5-minute floor."""

    if sequence < 0:
        raise ValidationError({"sequence": "Sequence cannot be negative."})
    interval = base_minutes / (2**sequence)
    return max(MIN_STALE_REQUESTED_REPEAT_MINUTES, int(interval))


def _prepare_notification_for_delivery(
    *,
    notification: ScheduledNotification,
    now: datetime,
) -> ScheduledNotification | None:
    with transaction.atomic():
        locked = (
            ScheduledNotification.objects.select_for_update(of=("self",))
            .select_related(
                "partner",
                "appointment",
                "appointment_proposal",
                "client_profile",
                "penalty",
                "penalty__source_appointment",
                "reminder_rule",
                "source_notification",
            )
            .get(id=notification.id)
        )
        if locked.status != ScheduledNotification.Status.QUEUED or locked.due_at > now:
            return None
        obsolete_status = _obsolete_status_for_notification(notification=locked, now=now)
        if obsolete_status is not None:
            locked.status = obsolete_status
            locked.save(update_fields=["status", "updated_at"])
            _record_delivery_attempt(
                notification=locked,
                status=DeliveryAttempt.Status.SKIPPED,
                attempted_at=now,
            )
            return None
        locked.status = ScheduledNotification.Status.SENDING
        locked.save(update_fields=["status", "updated_at"])
        return locked


def _record_delivery_result(
    *,
    notification: ScheduledNotification,
    result: DeliveryResult,
    now: datetime,
) -> str:
    with transaction.atomic():
        locked = (
            ScheduledNotification.objects.select_for_update(of=("self",))
            .select_related(
                "partner",
                "appointment",
                "appointment_proposal",
                "client_profile",
                "reminder_rule",
            )
            .get(id=notification.id)
        )
        if locked.status != ScheduledNotification.Status.SENDING:
            return locked.status

        if result.skipped:
            locked.status = ScheduledNotification.Status.SKIPPED
            _record_delivery_attempt(
                notification=locked,
                status=DeliveryAttempt.Status.SKIPPED,
                attempted_at=now,
            )
        elif result.success:
            locked.status = ScheduledNotification.Status.SENT
            locked.sent_at = now
            locked.failed_visible_to_partner = False
            locked.last_failure_code = ""
            locked.last_failure_message_masked = ""
            _record_delivery_attempt(
                notification=locked,
                status=DeliveryAttempt.Status.SENT,
                attempted_at=now,
            )
        else:
            _apply_delivery_failure(notification=locked, result=result, now=now)

        locked.save(
            update_fields=[
                "status",
                "due_at",
                "attempt_count",
                "last_failure_code",
                "last_failure_message_masked",
                "failed_visible_to_partner",
                "sent_at",
                "updated_at",
            ]
        )
        _record_reminder_outcome_audit(notification=locked)
        return locked.status


def _record_reminder_outcome_audit(*, notification: ScheduledNotification) -> None:
    """Record the final reminder outcome in the same transaction as its state."""

    if notification.type not in AUDITED_REMINDER_NOTIFICATION_TYPES:
        return
    recipient = (
        "Client"
        if notification.type == ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER
        else "Master"
    )
    if notification.status == ScheduledNotification.Status.SENT:
        event_type = "reminder.sent"
        message = f"{recipient} appointment reminder sent."
    elif notification.status == ScheduledNotification.Status.FAILED:
        event_type = "reminder.failed"
        message = f"{recipient} appointment reminder was not delivered."
    else:
        return

    appointment = notification.appointment
    record_audit_event(
        partner=notification.partner,
        actor=None,
        event_type=event_type,
        target=appointment,
        target_type="" if appointment is not None else "ScheduledNotification",
        target_id="" if appointment is not None else str(notification.id),
        message=message,
        payload={
            "status": notification.status,
            "notification_type": notification.type,
            "start_at": appointment.start_at.isoformat() if appointment is not None else None,
            "attempt_count": notification.attempt_count,
            "failure_code": notification.last_failure_code,
        },
    )


def _apply_delivery_failure(
    *,
    notification: ScheduledNotification,
    result: DeliveryResult,
    now: datetime,
) -> None:
    notification.attempt_count += 1
    notification.last_failure_code = result.failure_code[:128]
    notification.last_failure_message_masked = mask_sensitive_text(result.failure_message)
    terminal = result.terminal or result.failure_code in TERMINAL_TELEGRAM_FAILURE_CODES

    _record_delivery_attempt(
        notification=notification,
        status=DeliveryAttempt.Status.FAILED,
        attempted_at=now,
        failure_code=notification.last_failure_code,
        failure_message_masked=notification.last_failure_message_masked,
    )

    if (
        terminal
        and notification.client_profile_id
        and notification.type in CLIENT_TARGET_NOTIFICATION_TYPES
    ):
        mark_client_unreachable(
            client_profile=notification.client_profile,
            failure_code=notification.last_failure_code or "terminal_delivery_failure",
        )

    if terminal or notification.attempt_count >= notification.max_attempts:
        notification.status = ScheduledNotification.Status.FAILED
        # A team member's copy that cannot be sent is not a delivery problem for the owner.
        notification.failed_visible_to_partner = notification.team_member_id is None
        if not terminal:
            emit_notification_retries_exhausted(notification=notification)
        if (
            notification.type in MASTER_FAILURE_MARKER_SOURCE_TYPES
            and notification.appointment_id
            and notification.client_profile_id
        ):
            transaction.on_commit(
                partial(
                    _schedule_failed_delivery_to_master_after_commit,
                    source_notification_id=notification.id,
                    now=now,
                )
            )
        return

    backoff = AUTOMATIC_RETRY_BACKOFFS[
        min(notification.attempt_count - 1, len(AUTOMATIC_RETRY_BACKOFFS) - 1)
    ]
    notification.status = ScheduledNotification.Status.QUEUED
    notification.due_at = apply_quiet_hours(
        due_at=now + backoff,
        partner=notification.partner,
    )


def _record_delivery_attempt(
    *,
    notification: ScheduledNotification,
    status: str,
    attempted_at: datetime,
    failure_code: str = "",
    failure_message_masked: str = "",
) -> DeliveryAttempt:
    return DeliveryAttempt.objects.create(
        partner=notification.partner,
        notification=notification,
        status=status,
        failure_code=failure_code,
        failure_message_masked=failure_message_masked,
        attempted_at=attempted_at,
        retain_until=attempted_at + timedelta(days=NOTIFICATION_RETAIN_DAYS),
    )


def _schedule_failed_delivery_to_master_after_commit(
    *,
    source_notification_id: UUID,
    now: datetime,
) -> None:
    source = (
        ScheduledNotification.objects.select_related(
            "partner",
            "appointment",
            "client_profile",
        )
        .filter(id=source_notification_id)
        .first()
    )
    if source is None or source.status != ScheduledNotification.Status.FAILED:
        return
    schedule_failed_delivery_to_master(source_notification=source, now=now)


def _upsert_scheduled_notification(
    *,
    partner: Partner,
    appointment: Appointment | None,
    appointment_proposal: AppointmentProposal | None = None,
    penalty: Penalty | None = None,
    client_profile,
    reminder_rule: ReminderRule | None,
    type: str,
    due_at: datetime,
    idempotency_key: str,
    now: datetime,
    stale_sequence: int = 0,
    source_notification: ScheduledNotification | None = None,
) -> ScheduledNotification:
    if timezone.is_naive(due_at):
        raise ValidationError({"due_at": "Datetime must be timezone-aware."})
    copies = _team_copies(partner=partner, type=type, appointment=appointment, penalty=penalty)
    primary_member = None
    if not owner_gets(partner=partner, notification_type=type, appointment=appointment):
        # A reminder (or a handover) of a joined master's booking goes to that master instead.
        if not copies:
            return None
        primary_member, copies = copies[0], copies[1:]
    notification, created = ScheduledNotification.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={
            "partner": partner,
            "appointment": appointment,
            "appointment_proposal": appointment_proposal,
            "penalty": penalty,
            "client_profile": client_profile,
            "reminder_rule": reminder_rule,
            "type": type,
            "due_at": due_at,
            "status": ScheduledNotification.Status.QUEUED,
            "max_attempts": DEFAULT_NOTIFICATION_MAX_ATTEMPTS,
            "stale_sequence": stale_sequence,
            "source_notification": source_notification,
            "team_member": primary_member,
            # Count retention from the later of creation and due time so a far-future
            # reminder is never eligible for cleanup before it can be delivered.
            "retain_until": max(now, due_at) + timedelta(days=NOTIFICATION_RETAIN_DAYS),
        },
    )
    if created:
        for member in copies:
            ScheduledNotification.objects.get_or_create(
                idempotency_key=f"{idempotency_key}:team:{member.id}",
                defaults={
                    "partner": partner,
                    "appointment": appointment,
                    "appointment_proposal": appointment_proposal,
                    "penalty": penalty,
                    "client_profile": client_profile,
                    "reminder_rule": reminder_rule,
                    "type": type,
                    "due_at": due_at,
                    "status": ScheduledNotification.Status.QUEUED,
                    "max_attempts": DEFAULT_NOTIFICATION_MAX_ATTEMPTS,
                    "stale_sequence": stale_sequence,
                    "source_notification": source_notification,
                    "team_member": member,
                    "retain_until": max(now, due_at) + timedelta(days=NOTIFICATION_RETAIN_DAYS),
                },
            )
    return notification


def _team_copies(*, partner, type: str, appointment, penalty) -> list:
    """Salon team members who get this master notification too (``team.routing``)."""

    if type not in TEAM_COPY_RIGHTS:
        return []
    return team_recipients(
        partner=partner, notification_type=type, appointment=appointment, penalty=penalty
    )


def _notification_type_for_reminder_rule(rule: ReminderRule) -> str:
    if rule.target == ReminderRule.Target.CLIENT:
        return ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER
    return ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER


def _appointment_reminder_idempotency_key(
    *,
    appointment: Appointment,
    notification_type: str,
    offset_minutes: int,
) -> str:
    return (
        f"appointment:{appointment.id}:{notification_type}:"
        f"{offset_minutes}:{appointment.start_at.isoformat()}"
    )


def _schedule_conflict_reschedule_idempotency_key(
    *,
    appointment: Appointment,
    conflict_fingerprint: str,
) -> str:
    return (
        f"appointment:{appointment.id}:client:schedule_conflict_reschedule:{conflict_fingerprint}"
    )


def _obsolete_status_for_notification(
    *,
    notification: ScheduledNotification,
    now: datetime,
) -> str | None:
    if notification.type == ScheduledNotification.Type.FAILED_DELIVERY_TO_MASTER:
        source = notification.source_notification
        if (
            source is None
            or source.status != ScheduledNotification.Status.FAILED
            or not source.failed_visible_to_partner
        ):
            return ScheduledNotification.Status.STALE
        return None

    penalty = notification.penalty
    if notification.type in {
        ScheduledNotification.Type.CLIENT_PENALTY_CREATED,
        ScheduledNotification.Type.MASTER_PENALTY_CREATED,
    }:
        if penalty is None or penalty.status not in {
            Penalty.Status.UNPAID,
            Penalty.Status.APPLIED_TO_APPOINTMENT,
        }:
            return ScheduledNotification.Status.STALE
        return None
    if notification.type == ScheduledNotification.Type.CLIENT_PENALTY_APPLIED:
        if (
            penalty is None
            or notification.appointment_id is None
            or not PenaltyApplication.objects.filter(
                penalty=penalty,
                appointment_id=notification.appointment_id,
                status=PenaltyApplication.Status.ACTIVE,
            ).exists()
        ):
            return ScheduledNotification.Status.STALE
        return None
    penalty_status_by_type = {
        ScheduledNotification.Type.CLIENT_PENALTY_PAID: Penalty.Status.PAID,
        ScheduledNotification.Type.CLIENT_PENALTY_WAIVED: Penalty.Status.WAIVED,
        ScheduledNotification.Type.MASTER_PENALTY_PAID: Penalty.Status.PAID,
        ScheduledNotification.Type.MASTER_PENALTY_WAIVED: Penalty.Status.WAIVED,
    }
    expected_penalty_status = penalty_status_by_type.get(notification.type)
    if expected_penalty_status is not None:
        if penalty is None or penalty.status != expected_penalty_status:
            return ScheduledNotification.Status.STALE
        return None

    appointment = notification.appointment
    proposal = notification.appointment_proposal
    if notification.type == ScheduledNotification.Type.MASTER_MORNING_DIGEST:
        # A digest held while the bot was stopped is useless on a later day.
        if now - notification.due_at > MORNING_DIGEST_MAX_DELAY:
            return ScheduledNotification.Status.SKIPPED
        return None
    if notification.type == ScheduledNotification.Type.CLIENT_SCHEDULE_CONFLICT_RESCHEDULE_REQUEST:
        if appointment is None or appointment.status != Appointment.Status.CONFIRMED:
            return ScheduledNotification.Status.STALE
        if appointment.start_at <= now:
            return ScheduledNotification.Status.SKIPPED
        expected_fingerprint = _schedule_conflict_fingerprint_from_notification(notification)
        current_fingerprint = _active_schedule_conflict_fingerprint(
            appointment=appointment,
        )
        if expected_fingerprint is None or current_fingerprint != expected_fingerprint:
            return ScheduledNotification.Status.STALE
        return None
    if notification.type == ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL:
        if (
            proposal is None
            or proposal.status != AppointmentProposal.Status.PENDING
            or proposal.expires_at <= now
        ):
            return ScheduledNotification.Status.STALE
        return None
    if notification.type == ScheduledNotification.Type.MASTER_CLIENT_REQUESTED_RESCHEDULE:
        if proposal is not None:
            if proposal.status != AppointmentProposal.Status.PENDING:
                return ScheduledNotification.Status.STALE
            return None
        if appointment is None or appointment.status != Appointment.Status.CONFIRMED:
            return ScheduledNotification.Status.STALE
        if appointment.start_at <= now:
            return ScheduledNotification.Status.SKIPPED
        return None
    proposal_status_by_type = {
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_EXPIRED: (
            AppointmentProposal.Status.EXPIRED
        ),
        ScheduledNotification.Type.MASTER_APPOINTMENT_PROPOSAL_EXPIRED: (
            AppointmentProposal.Status.EXPIRED
        ),
        ScheduledNotification.Type.MASTER_CLIENT_ACCEPTED_PROPOSAL: (
            AppointmentProposal.Status.ACCEPTED
        ),
        ScheduledNotification.Type.MASTER_CLIENT_DECLINED_PROPOSAL: (
            AppointmentProposal.Status.DECLINED
        ),
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_ACCEPTED: (
            AppointmentProposal.Status.ACCEPTED
        ),
        ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_DECLINED: (
            AppointmentProposal.Status.DECLINED
        ),
    }
    expected_proposal_status = proposal_status_by_type.get(notification.type)
    if expected_proposal_status is not None:
        if proposal is None or proposal.status != expected_proposal_status:
            return ScheduledNotification.Status.STALE
        return None
    if appointment is None:
        return None
    if notification.type == ScheduledNotification.Type.MASTER_CLIENT_CANCELLED_APPOINTMENT:
        if appointment.status != Appointment.Status.CANCELLED_BY_CLIENT:
            return ScheduledNotification.Status.STALE
        return None
    if notification.type in {
        ScheduledNotification.Type.CLIENT_APPOINTMENT_MASTER_CHANGED,
        ScheduledNotification.Type.MASTER_APPOINTMENT_ASSIGNED,
    }:
        # A booking moved to another master: stale once it is over, closed, or moved again.
        if (
            appointment.status not in (Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED)
            or appointment.start_at <= now
            or f":{appointment.booking_resource_id}" not in notification.idempotency_key
        ):
            return ScheduledNotification.Status.STALE
        return None
    if notification.type == ScheduledNotification.Type.MASTER_BOOKING_REQUEST:
        if appointment.status != Appointment.Status.REQUESTED:
            return ScheduledNotification.Status.STALE
        if _has_pending_requested_alternatives(appointment):
            return ScheduledNotification.Status.STALE
        if appointment.start_at <= now:
            return ScheduledNotification.Status.SKIPPED
        return None
    if notification.type == ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_DECLINED:
        if appointment.status != Appointment.Status.CANCELLED_BY_MASTER:
            return ScheduledNotification.Status.STALE
        return None
    client_status_by_type = {
        ScheduledNotification.Type.CLIENT_APPOINTMENT_CANCELLED_BY_MASTER: (
            Appointment.Status.CANCELLED_BY_MASTER
        ),
        ScheduledNotification.Type.CLIENT_APPOINTMENT_COMPLETED: Appointment.Status.COMPLETED,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_NO_SHOW: Appointment.Status.NO_SHOW,
        ScheduledNotification.Type.CLIENT_APPOINTMENT_CORRECTED_TO_CANCELLED_BY_CLIENT: (
            Appointment.Status.CANCELLED_BY_CLIENT
        ),
    }
    expected_appointment_status = client_status_by_type.get(notification.type)
    if expected_appointment_status is not None:
        if appointment.status != expected_appointment_status:
            return ScheduledNotification.Status.STALE
        return None
    if notification.type == ScheduledNotification.Type.STALE_REQUESTED:
        if appointment.status != Appointment.Status.REQUESTED:
            return ScheduledNotification.Status.STALE
        if _has_pending_requested_alternatives(appointment):
            return ScheduledNotification.Status.STALE
        if appointment.start_at <= now:
            return ScheduledNotification.Status.SKIPPED
        return None
    if appointment.status != Appointment.Status.CONFIRMED:
        return ScheduledNotification.Status.STALE
    if appointment.start_at <= now:
        return ScheduledNotification.Status.SKIPPED
    return None


def _has_pending_requested_alternatives(appointment: Appointment) -> bool:
    return AppointmentProposal.objects.filter(
        appointment=appointment,
        type=AppointmentProposal.Type.REQUESTED_ALTERNATIVES,
        status=AppointmentProposal.Status.PENDING,
    ).exists()


def _schedule_conflict_fingerprint_from_notification(
    notification: ScheduledNotification,
) -> str | None:
    prefix = f"appointment:{notification.appointment_id}:client:schedule_conflict_reschedule:"
    if not notification.idempotency_key.startswith(prefix):
        return None
    fingerprint = notification.idempotency_key.removeprefix(prefix)
    return fingerprint if len(fingerprint) == 64 else None


def _active_schedule_conflict_fingerprint(*, appointment: Appointment) -> str | None:
    # Local import keeps notifications independent from schedule service imports.
    from apps.schedule.selectors import schedule_conflicts_for_partner_period

    conflicts = schedule_conflicts_for_partner_period(
        partner=appointment.partner,
        booking_resource=appointment.booking_resource,
        start_at=appointment.start_at,
        end_at=appointment.end_at + timedelta(microseconds=1),
    )
    return next(
        (
            conflict.fingerprint
            for conflict in conflicts
            if conflict.appointment.id == appointment.id
        ),
        None,
    )


def _is_inside_quiet_hours(value: time, *, start: time, end: time) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= value < end
    return value >= start or value < end


def schedule_default_reminders_for_partners(partners: Iterable[Partner]) -> int:
    """Utility for admin/setup paths that want to initialize defaults eagerly."""

    count = 0
    for partner in partners:
        get_or_create_notification_settings(partner=partner)
        count += len(ensure_default_reminder_rules(partner=partner))
    return count


def schedule_notifications_after_master_move(
    appointment: Appointment, *, now: datetime | None = None
) -> None:
    """After a booking moves to another master (salons phase 4).

    Queued master reminders follow the booking to its new master (or to the owner when the new
    calendar has no joined master); the client hears whose booking it is now; the new master,
    when they joined the team, hears that the booking was handed to them.
    """

    from apps.team.routing import team_recipients

    current_time = now or timezone.now()
    partner = appointment.partner
    reminder_recipients = team_recipients(
        partner=partner,
        notification_type=ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER,
        appointment=appointment,
    )
    ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER,
        status=ScheduledNotification.Status.QUEUED,
    ).update(
        team_member=reminder_recipients[0] if reminder_recipients else None,
        updated_at=current_time,
    )
    due_at = apply_quiet_hours(due_at=current_time, partner=partner)
    suffix = f"{appointment.id}:{current_time.timestamp():.0f}"
    profile = appointment.client_profile
    if profile.telegram_identity_id and not profile.bot_unreachable:
        _upsert_scheduled_notification(
            partner=partner,
            appointment=appointment,
            client_profile=profile,
            reminder_rule=None,
            type=ScheduledNotification.Type.CLIENT_APPOINTMENT_MASTER_CHANGED,
            due_at=due_at,
            idempotency_key=f"appointment:{suffix}:client:master_changed:{appointment.booking_resource_id}",
            now=current_time,
        )
    _upsert_scheduled_notification(
        partner=partner,
        appointment=appointment,
        client_profile=profile,
        reminder_rule=None,
        type=ScheduledNotification.Type.MASTER_APPOINTMENT_ASSIGNED,
        due_at=due_at,
        idempotency_key=f"appointment:{suffix}:master:assigned:{appointment.booking_resource_id}",
        now=current_time,
    )


def schedule_client_message_team_copies(message, *, now: datetime | None = None) -> int:
    """Copies of a client's message for the team members who may answer that client.

    The owner gets the message itself (``messaging``); a member's copy carries a reply button
    in the bot and is re-checked at delivery.
    """

    from apps.team.routing import message_recipients

    current_time = now or timezone.now()
    created = 0
    members = message_recipients(partner=message.partner, client_profile=message.client_profile)
    for member in members:
        _, is_new = ScheduledNotification.objects.get_or_create(
            idempotency_key=f"conversation:{message.id}:member:{member.id}",
            defaults={
                "partner": message.partner,
                "client_profile": message.client_profile,
                "conversation_message": message,
                "team_member": member,
                "type": ScheduledNotification.Type.MASTER_CLIENT_MESSAGE,
                "due_at": current_time,
            },
        )
        created += int(is_new)
    return created
