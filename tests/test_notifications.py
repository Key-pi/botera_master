from datetime import datetime, time, timedelta
from datetime import timezone as datetime_timezone

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import (
    AppointmentProposalOptionInput,
    create_appointment_proposal,
)
from apps.appointments.services import (
    AppointmentServiceItemInput,
    confirm_requested_appointment,
    correct_final_appointment_status,
    create_confirmed_appointment,
    create_manual_appointment,
    create_requested_appointment,
    transition_appointment_status,
)
from apps.audit.models import AuditEvent
from apps.bot.models import BotInstance
from apps.catalog.services import create_service, create_service_category
from apps.clients.services import (
    create_manual_client_profile,
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.finance.models import Penalty
from apps.finance.services import (
    apply_penalties_to_appointment,
    create_penalty,
    mark_penalty_paid,
    waive_penalty,
)
from apps.notifications.models import (
    DeliveryAttempt,
    PartnerNotificationSettings,
    ReminderRule,
    ScheduledNotification,
)
from apps.notifications.services import (
    DeliveryResult,
    apply_quiet_hours,
    cancel_pending_notifications_for_appointment,
    dispatch_notification,
    get_or_create_notification_settings,
    retry_failed_notification,
    schedule_client_schedule_conflict_reschedule_request,
    schedule_failed_delivery_to_master,
    schedule_reminders_for_confirmed_appointment,
)
from apps.partners.models import Partner
from apps.partners.services import create_partner_with_owner
from apps.schedule.selectors import (
    default_booking_resource_for_partner,
    schedule_conflicts_for_partner_period,
)
from apps.schedule.services import create_availability_window
from core.timezones import get_zone


@pytest.fixture
def notification_context():
    superuser = User.objects.create_superuser(username="root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Notifications Partner",
        owner_username="notifications-owner",
        owner_password="secret",
    )
    category = create_service_category(
        actor=created.owner,
        partner=created.partner,
        name="Nails",
    )
    service = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Manicure",
        price_amount=50000,
        duration_minutes=60,
    )
    telegram_identity = upsert_telegram_identity(telegram_user_id=12345, username="ira")
    telegram_client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=telegram_identity,
    )
    manual_client = create_manual_client_profile(
        actor=created.owner,
        partner=created.partner,
        name="Manual",
        phone="+380501111111",
    )
    return {
        "partner": created.partner,
        "owner": created.owner,
        "resource": default_booking_resource_for_partner(created.partner),
        "service": service,
        "telegram_client": telegram_client,
        "manual_client": manual_client,
    }


@pytest.fixture
def future_start():
    return (timezone.now() + timedelta(days=5)).replace(
        hour=12,
        minute=0,
        second=0,
        microsecond=0,
    )


def _service_input(service):
    return AppointmentServiceItemInput(service=service)


def _enable_partner_delivery(partner):
    """Make the partner and its bot active; delivery is held otherwise."""

    Partner.objects.filter(id=partner.id).update(status=Partner.Status.ACTIVE)
    BotInstance.objects.update_or_create(
        partner=partner,
        defaults={"status": BotInstance.Status.ACTIVE},
    )
    partner.refresh_from_db()


@pytest.mark.django_db
def test_partner_creation_initializes_notification_defaults(notification_context):
    partner = notification_context["partner"]

    assert PartnerNotificationSettings.objects.filter(partner=partner).exists()
    assert set(
        ReminderRule.objects.filter(partner=partner).values_list("target", "offset_minutes")
    ) == {
        (ReminderRule.Target.CLIENT, 24 * 60),
        (ReminderRule.Target.CLIENT, 2 * 60),
        (ReminderRule.Target.MASTER, 45),
    }


@pytest.mark.django_db
def test_confirmed_appointment_schedules_client_and_master_reminders_after_commit(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context

    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )

    notifications = ScheduledNotification.objects.filter(appointment=appointment)

    assert notifications.count() == 3
    assert (
        notifications.filter(type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER).count()
        == 2
    )
    assert (
        notifications.filter(type=ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER).count()
        == 1
    )


@pytest.mark.django_db
def test_far_future_reminder_retention_starts_from_its_due_time(
    notification_context,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    far_start = (timezone.now() + timedelta(days=200)).replace(
        hour=12,
        minute=0,
        second=0,
        microsecond=0,
    )
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=far_start,
            service_items=[_service_input(context["service"])],
        )

    for notification in ScheduledNotification.objects.filter(appointment=appointment):
        assert notification.retain_until == notification.due_at + timedelta(days=90)


@pytest.mark.django_db
def test_manual_client_confirmed_appointment_skips_client_reminders(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context

    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["manual_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )

    notifications = ScheduledNotification.objects.filter(appointment=appointment)

    assert notifications.count() == 1
    assert notifications.get().type == ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER


@pytest.mark.django_db
def test_manual_appointment_queues_immediate_notice_for_linked_client(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context

    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_manual_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )

    notifications = ScheduledNotification.objects.filter(appointment=appointment)

    assert notifications.count() == 4
    assert (
        notifications.filter(
            type=ScheduledNotification.Type.CLIENT_APPOINTMENT_CREATED,
            client_profile=context["telegram_client"],
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_requested_appointment_schedules_initial_master_notice_and_stale_reminder(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context

    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_requested_appointment(
            actor=None,
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )

    notifications = ScheduledNotification.objects.filter(appointment=appointment)

    assert set(notifications.values_list("type", flat=True)) == {
        ScheduledNotification.Type.MASTER_BOOKING_REQUEST,
        ScheduledNotification.Type.STALE_REQUESTED,
    }
    assert set(notifications.values_list("status", flat=True)) == {
        ScheduledNotification.Status.QUEUED
    }
    initial = notifications.get(type=ScheduledNotification.Type.MASTER_BOOKING_REQUEST)
    stale = notifications.get(type=ScheduledNotification.Type.STALE_REQUESTED)
    assert stale.due_at > initial.due_at


@pytest.mark.django_db
def test_confirming_request_stales_master_actions_and_notifies_client(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_requested_appointment(
            actor=None,
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )

    with django_capture_on_commit_callbacks(execute=True):
        confirm_requested_appointment(actor=context["owner"], appointment=appointment)

    assert ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_CONFIRMED,
        status=ScheduledNotification.Status.QUEUED,
    ).exists()
    assert not ScheduledNotification.objects.filter(
        appointment=appointment,
        type__in=(
            ScheduledNotification.Type.MASTER_BOOKING_REQUEST,
            ScheduledNotification.Type.STALE_REQUESTED,
        ),
        status=ScheduledNotification.Status.QUEUED,
    ).exists()


@pytest.mark.django_db
def test_declining_request_stales_master_actions_and_notifies_client(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_requested_appointment(
            actor=None,
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )

    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.CANCELLED_BY_MASTER,
        )

    assert ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_DECLINED,
        status=ScheduledNotification.Status.QUEUED,
    ).exists()
    assert not ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_CANCELLED_BY_MASTER,
    ).exists()
    assert not ScheduledNotification.objects.filter(
        appointment=appointment,
        type__in=(
            ScheduledNotification.Type.MASTER_BOOKING_REQUEST,
            ScheduledNotification.Type.STALE_REQUESTED,
        ),
        status=ScheduledNotification.Status.QUEUED,
    ).exists()


@pytest.mark.django_db
def test_final_status_stales_pending_reminders(
    notification_context,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=timezone.now() - timedelta(hours=2),
            service_items=[_service_input(context["service"])],
        )

    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.COMPLETED,
        )

    assert ScheduledNotification.objects.filter(
        appointment=appointment,
        status=ScheduledNotification.Status.QUEUED,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_COMPLETED,
    ).exists()
    assert (
        ScheduledNotification.objects.filter(
            appointment=appointment,
            status=ScheduledNotification.Status.STALE,
        ).count()
        == 3
    )


@pytest.mark.django_db
def test_final_status_correction_stales_old_notice_and_queues_current_one(
    notification_context,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=timezone.now() - timedelta(hours=2),
            service_items=[_service_input(context["service"])],
        )
    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.COMPLETED,
        )
    with django_capture_on_commit_callbacks(execute=True):
        correct_final_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.NO_SHOW,
            reason="Completion was marked by mistake.",
        )

    assert ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_COMPLETED,
        status=ScheduledNotification.Status.STALE,
    ).exists()
    assert ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_NO_SHOW,
        status=ScheduledNotification.Status.QUEUED,
    ).exists()


@pytest.mark.django_db
def test_final_status_does_not_queue_client_notice_without_telegram(
    notification_context,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["manual_client"],
            start_at=timezone.now() - timedelta(hours=2),
            service_items=[_service_input(context["service"])],
        )
    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.NO_SHOW,
        )

    assert not ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_NO_SHOW,
    ).exists()


@pytest.mark.django_db
def test_created_penalty_notice_becomes_stale_after_penalty_is_paid(
    notification_context,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    appointment = create_confirmed_appointment(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        client_profile=context["telegram_client"],
        start_at=timezone.now() + timedelta(days=2),
        service_items=[_service_input(context["service"])],
    )
    with django_capture_on_commit_callbacks(execute=True):
        penalty = create_penalty(
            actor=context["owner"],
            partner=context["partner"],
            client_profile=context["telegram_client"],
            source_appointment=appointment,
            reason=Penalty.Reason.NO_SHOW,
            amount=5000,
        )
    created_notice = ScheduledNotification.objects.get(
        penalty=penalty,
        type=ScheduledNotification.Type.CLIENT_PENALTY_CREATED,
    )
    with django_capture_on_commit_callbacks(execute=True):
        mark_penalty_paid(actor=context["owner"], penalty=penalty)

    calls = []

    def deliver(_notification):
        calls.append(_notification.id)
        return DeliveryResult(success=True)

    result = dispatch_notification(
        notification=created_notice,
        deliver=deliver,
        now=created_notice.due_at + timedelta(seconds=1),
    )

    created_notice.refresh_from_db()
    assert result == ScheduledNotification.Status.SKIPPED
    assert created_notice.status == ScheduledNotification.Status.STALE
    assert calls == []


@pytest.mark.django_db
def test_quiet_hours_move_due_time_to_quiet_hours_end(notification_context):
    partner = notification_context["partner"]
    settings = get_or_create_notification_settings(partner=partner)
    settings.quiet_hours_start_local = time(22, 0)
    settings.quiet_hours_end_local = time(8, 0)
    settings.save(update_fields=["quiet_hours_start_local", "quiet_hours_end_local", "updated_at"])
    partner_zone = get_zone(partner.timezone)
    due_at = datetime(2026, 10, 13, 7, 0, tzinfo=partner_zone).astimezone(datetime_timezone.utc)

    adjusted = apply_quiet_hours(due_at=due_at, partner=partner, settings=settings)

    assert adjusted.astimezone(partner_zone).time() == time(8, 0)


@pytest.mark.django_db
def test_dispatch_notification_is_idempotent(notification_context):
    context = notification_context
    calls = []
    notification = ScheduledNotification.objects.create(
        partner=context["partner"],
        type=ScheduledNotification.Type.MASTER_MORNING_DIGEST,
        due_at=timezone.now() - timedelta(minutes=1),
        idempotency_key="digest-once",
    )

    def deliver(_notification):
        calls.append(_notification.id)
        return DeliveryResult(success=True)

    first_status = dispatch_notification(notification=notification, deliver=deliver)
    second_status = dispatch_notification(notification=notification, deliver=deliver)

    assert first_status == ScheduledNotification.Status.SENT
    assert second_status == ScheduledNotification.Status.SKIPPED
    assert calls == [notification.id]
    assert DeliveryAttempt.objects.filter(notification=notification).count() == 1


@pytest.mark.django_db
def test_transient_delivery_failure_retries_then_becomes_partner_visible(
    notification_context,
):
    context = notification_context
    due_at = timezone.now() - timedelta(minutes=1)
    notification = ScheduledNotification.objects.create(
        partner=context["partner"],
        client_profile=context["telegram_client"],
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        due_at=due_at,
        idempotency_key="retry-client-reminder",
    )

    def fail(_notification):
        return DeliveryResult(success=False, failure_code="telegram_timeout")

    status_1 = dispatch_notification(notification=notification, deliver=fail, now=due_at)
    notification.refresh_from_db()
    status_2 = dispatch_notification(
        notification=notification,
        deliver=fail,
        now=notification.due_at,
    )
    notification.refresh_from_db()
    status_3 = dispatch_notification(
        notification=notification,
        deliver=fail,
        now=notification.due_at,
    )
    notification.refresh_from_db()

    assert status_1 == ScheduledNotification.Status.QUEUED
    assert status_2 == ScheduledNotification.Status.QUEUED
    assert status_3 == ScheduledNotification.Status.FAILED
    assert notification.attempt_count == 3
    assert notification.failed_visible_to_partner is True


@pytest.mark.django_db
def test_exhausted_client_reminder_creates_one_durable_master_marker(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    PartnerNotificationSettings.objects.filter(partner=context["partner"]).update(
        quiet_hours_enabled=False,
    )
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    source = ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
    ).first()
    now = timezone.now()
    source.due_at = now
    source.max_attempts = 1
    source.save(update_fields=["due_at", "max_attempts", "updated_at"])

    with django_capture_on_commit_callbacks(execute=True):
        status = dispatch_notification(
            notification=source,
            deliver=lambda _notification: DeliveryResult(
                success=False,
                failure_code="telegram_timeout",
            ),
            now=now,
        )

    source.refresh_from_db()
    marker = ScheduledNotification.objects.get(
        type=ScheduledNotification.Type.FAILED_DELIVERY_TO_MASTER,
        source_notification=source,
    )
    duplicate = schedule_failed_delivery_to_master(source_notification=source, now=now)

    assert status == ScheduledNotification.Status.FAILED
    assert source.failed_visible_to_partner is True
    assert marker.partner == context["partner"]
    assert marker.appointment == appointment
    assert marker.client_profile == context["telegram_client"]
    assert marker.status == ScheduledNotification.Status.QUEUED
    assert duplicate.id == marker.id


@pytest.mark.django_db
def test_reminder_outcomes_are_recorded_in_partner_activity_log(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    PartnerNotificationSettings.objects.filter(partner=context["partner"]).update(
        quiet_hours_enabled=False,
    )
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    client_reminder = ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
    ).first()
    master_reminder = ScheduledNotification.objects.get(
        appointment=appointment,
        type=ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER,
    )
    now = timezone.now()
    ScheduledNotification.objects.filter(
        id__in=[client_reminder.id, master_reminder.id],
    ).update(due_at=now, max_attempts=1)
    client_reminder.refresh_from_db()
    master_reminder.refresh_from_db()

    with django_capture_on_commit_callbacks(execute=True):
        dispatch_notification(
            notification=client_reminder,
            deliver=lambda _notification: DeliveryResult(
                success=False,
                failure_code="telegram_timeout",
                failure_message="token 123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ failed",
            ),
            now=now,
        )
        dispatch_notification(
            notification=master_reminder,
            deliver=lambda _notification: DeliveryResult(success=True),
            now=now,
        )

    failed_event = AuditEvent.objects.get(event_type="reminder.failed")
    sent_event = AuditEvent.objects.get(event_type="reminder.sent")

    assert failed_event.partner == context["partner"]
    assert failed_event.actor is None
    assert failed_event.target_type == "Appointment"
    assert failed_event.target_id == str(appointment.id)
    assert failed_event.payload_masked["status"] == ScheduledNotification.Status.FAILED
    assert failed_event.payload_masked["failure_code"] == "telegram_timeout"
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ" not in str(failed_event.payload_masked)
    assert failed_event.message.startswith("Client appointment reminder")
    assert sent_event.target_id == str(appointment.id)
    assert sent_event.message.startswith("Master appointment reminder")
    assert not AuditEvent.objects.filter(
        event_type__in=["reminder.sent", "reminder.failed"],
    ).exclude(id__in=[failed_event.id, sent_event.id]).exists()


@pytest.mark.django_db
def test_successful_manual_retry_makes_queued_failure_marker_stale(
    notification_context,
    future_start,
):
    context = notification_context
    _enable_partner_delivery(context["partner"])
    PartnerNotificationSettings.objects.filter(partner=context["partner"]).update(
        quiet_hours_enabled=False,
    )
    appointment = create_confirmed_appointment(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        client_profile=context["telegram_client"],
        start_at=future_start,
        service_items=[_service_input(context["service"])],
    )
    now = timezone.now()
    source = ScheduledNotification.objects.create(
        partner=context["partner"],
        appointment=appointment,
        client_profile=context["telegram_client"],
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        due_at=now,
        status=ScheduledNotification.Status.FAILED,
        failed_visible_to_partner=True,
        idempotency_key="manual-retry-source",
    )
    marker = schedule_failed_delivery_to_master(source_notification=source, now=now)

    retried = retry_failed_notification(
        notification=source,
        deliver=lambda _notification: DeliveryResult(success=True),
        now=now,
    )
    marker_status = dispatch_notification(
        notification=marker,
        deliver=lambda _notification: pytest.fail("stale marker must not be delivered"),
        now=now,
    )

    marker.refresh_from_db()
    assert retried.status == ScheduledNotification.Status.SENT
    assert retried.failed_visible_to_partner is False
    assert marker_status == ScheduledNotification.Status.SKIPPED
    assert marker.status == ScheduledNotification.Status.STALE


@pytest.mark.django_db
def test_terminal_delivery_failure_marks_client_unreachable(notification_context):
    context = notification_context
    notification = ScheduledNotification.objects.create(
        partner=context["partner"],
        client_profile=context["telegram_client"],
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        due_at=timezone.now() - timedelta(minutes=1),
        idempotency_key="blocked-client-reminder",
    )

    def blocked(_notification):
        return DeliveryResult(
            success=False,
            failure_code="bot_blocked",
            failure_message="Forbidden: bot was blocked by the user",
            terminal=True,
        )

    status = dispatch_notification(notification=notification, deliver=blocked)
    context["telegram_client"].refresh_from_db()

    assert status == ScheduledNotification.Status.FAILED
    assert context["telegram_client"].bot_unreachable is True
    assert context["telegram_client"].last_delivery_failure_code == "bot_blocked"


@pytest.mark.django_db
def test_terminal_master_delivery_failure_does_not_mark_client_unreachable(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_requested_appointment(
            actor=None,
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    notification = ScheduledNotification.objects.get(
        appointment=appointment,
        type=ScheduledNotification.Type.MASTER_BOOKING_REQUEST,
    )

    def blocked(_notification):
        return DeliveryResult(
            success=False,
            failure_code="bot_blocked",
            failure_message="Forbidden: bot was blocked by the user",
            terminal=True,
        )

    status = dispatch_notification(
        notification=notification,
        deliver=blocked,
        now=notification.due_at,
    )
    context["telegram_client"].refresh_from_db()

    assert status == ScheduledNotification.Status.FAILED
    assert context["telegram_client"].bot_unreachable is False
    assert context["telegram_client"].last_delivery_failure_code == ""


@pytest.mark.django_db
def test_obsolete_reminder_is_skipped_without_delivery(
    notification_context,
    future_start,
):
    context = notification_context
    appointment = create_confirmed_appointment(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        client_profile=context["telegram_client"],
        start_at=future_start,
        service_items=[_service_input(context["service"])],
    )
    now = future_start + timedelta(minutes=1)
    notification = ScheduledNotification.objects.create(
        partner=context["partner"],
        appointment=appointment,
        client_profile=context["telegram_client"],
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        due_at=now - timedelta(minutes=1),
        idempotency_key="obsolete-client-reminder",
    )

    def deliver(_notification):
        raise AssertionError("obsolete notification should not be delivered")

    status = dispatch_notification(notification=notification, deliver=deliver, now=now)
    notification.refresh_from_db()

    assert status == ScheduledNotification.Status.SKIPPED
    assert notification.status == ScheduledNotification.Status.SKIPPED


@pytest.mark.django_db
def test_superseded_proposal_notification_becomes_stale_before_delivery(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    appointment = create_confirmed_appointment(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        client_profile=context["telegram_client"],
        start_at=future_start,
        service_items=[_service_input(context["service"])],
    )
    with django_capture_on_commit_callbacks(execute=True):
        first = create_appointment_proposal(
            actor=context["owner"],
            appointment=appointment,
            proposal_type=AppointmentProposal.Type.RESCHEDULE_CONFIRMED,
            options=[AppointmentProposalOptionInput(start_at=future_start + timedelta(days=1))],
        )
    with django_capture_on_commit_callbacks(execute=True):
        create_appointment_proposal(
            actor=context["owner"],
            appointment=appointment,
            proposal_type=AppointmentProposal.Type.RESCHEDULE_CONFIRMED,
            options=[AppointmentProposalOptionInput(start_at=future_start + timedelta(days=2))],
        )
    first_notice = ScheduledNotification.objects.get(
        appointment_proposal=first,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL,
    )
    dispatch_at = timezone.now()
    first_notice.due_at = dispatch_at - timedelta(seconds=1)
    first_notice.save(update_fields=["due_at", "updated_at"])

    def deliver(_notification):
        raise AssertionError("superseded proposal should not be delivered")

    status = dispatch_notification(
        notification=first_notice,
        deliver=deliver,
        now=dispatch_at,
    )

    first_notice.refresh_from_db()
    assert status == ScheduledNotification.Status.SKIPPED
    assert first_notice.status == ScheduledNotification.Status.STALE


@pytest.mark.django_db
def test_schedule_conflict_reschedule_request_becomes_stale_when_conflict_is_resolved(
    notification_context,
    future_start,
):
    context = notification_context
    appointment = create_confirmed_appointment(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        client_profile=context["telegram_client"],
        start_at=future_start,
        service_items=[_service_input(context["service"])],
    )
    conflict = schedule_conflicts_for_partner_period(
        partner=context["partner"],
        booking_resource=context["resource"],
        start_at=appointment.start_at,
        end_at=appointment.end_at + timedelta(microseconds=1),
    )[0]
    notification = schedule_client_schedule_conflict_reschedule_request(
        appointment=appointment,
        conflict_fingerprint=conflict.fingerprint,
    )
    assert notification is not None
    notification.due_at = timezone.now() - timedelta(seconds=1)
    notification.save(update_fields=["due_at", "updated_at"])
    create_availability_window(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        start_at=appointment.start_at,
        end_at=appointment.end_at,
    )

    def deliver(_notification):
        raise AssertionError("resolved schedule conflict should not be delivered")

    status = dispatch_notification(
        notification=notification,
        deliver=deliver,
    )

    notification.refresh_from_db()
    assert status == ScheduledNotification.Status.SKIPPED
    assert notification.status == ScheduledNotification.Status.STALE


@pytest.mark.django_db
def test_sent_stale_requested_reminder_schedules_next_repeat(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_requested_appointment(
            actor=None,
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    first = ScheduledNotification.objects.get(
        appointment=appointment,
        type=ScheduledNotification.Type.STALE_REQUESTED,
    )
    first.due_at = timezone.now() - timedelta(minutes=1)
    first.save(update_fields=["due_at", "updated_at"])

    status = dispatch_notification(
        notification=first,
        deliver=lambda _notification: DeliveryResult(success=True),
    )

    assert status == ScheduledNotification.Status.SENT
    assert ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.STALE_REQUESTED,
        status=ScheduledNotification.Status.QUEUED,
        stale_sequence=1,
    ).exists()


def _queued_types(appointment) -> list[str]:
    return sorted(
        ScheduledNotification.objects.filter(
            appointment=appointment,
            status=ScheduledNotification.Status.QUEUED,
        ).values_list("type", flat=True)
    )


@pytest.mark.django_db
def test_restoring_cancelled_appointment_requeues_reminders_and_notifies_client(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.CANCELLED_BY_MASTER,
        )
    assert ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER not in _queued_types(
        appointment
    )

    with django_capture_on_commit_callbacks(execute=True):
        correct_final_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.CONFIRMED,
            reason="Cancelled by mistake.",
            client_visible_reason="Sorry, the slot is yours again.",
        )

    appointment.refresh_from_db()
    assert appointment.client_visible_reason == "Sorry, the slot is yours again."
    assert appointment.last_correction_reason == "Cancelled by mistake."
    assert _queued_types(appointment) == sorted(
        [
            ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
            ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
            ScheduledNotification.Type.CLIENT_APPOINTMENT_RESTORED,
            ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER,
        ]
    )
    revived = ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
    )
    assert all(reminder.attempt_count == 0 for reminder in revived)


@pytest.mark.django_db
def test_rescheduling_reminders_does_not_repeat_an_already_sent_reminder(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    sent_reminder = ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
    ).first()
    ScheduledNotification.objects.filter(id=sent_reminder.id).update(
        status=ScheduledNotification.Status.SENT,
    )
    cancel_pending_notifications_for_appointment(appointment=appointment)

    schedule_reminders_for_confirmed_appointment(appointment=appointment)

    sent_reminder.refresh_from_db()
    assert sent_reminder.status == ScheduledNotification.Status.SENT
    assert _queued_types(appointment) == sorted(
        [
            ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
            ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER,
        ]
    )


@pytest.mark.django_db
def test_correction_to_cancelled_by_client_notifies_client_once(
    notification_context,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=timezone.now() - timedelta(hours=2),
            service_items=[_service_input(context["service"])],
        )
    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.NO_SHOW,
        )
    with django_capture_on_commit_callbacks(execute=True):
        correct_final_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.CANCELLED_BY_CLIENT,
            reason="Client called to cancel before the visit.",
        )

    assert _queued_types(appointment) == [
        ScheduledNotification.Type.CLIENT_APPOINTMENT_CORRECTED_TO_CANCELLED_BY_CLIENT
    ]
    assert ScheduledNotification.objects.filter(
        appointment=appointment,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_NO_SHOW,
        status=ScheduledNotification.Status.STALE,
    ).exists()


@pytest.mark.django_db
def test_restore_notice_is_not_created_for_manual_client(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        appointment = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["manual_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.CANCELLED_BY_MASTER,
        )
    with django_capture_on_commit_callbacks(execute=True):
        correct_final_appointment_status(
            actor=context["owner"],
            appointment=appointment,
            new_status=Appointment.Status.CONFIRMED,
            reason="Cancelled by mistake.",
        )

    assert _queued_types(appointment) == [ScheduledNotification.Type.MASTER_APPOINTMENT_REMINDER]


@pytest.mark.django_db
def test_penalty_lifecycle_queues_master_notices_and_applied_client_notice(
    notification_context,
    future_start,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        source = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=timezone.now() - timedelta(days=2),
            service_items=[_service_input(context["service"])],
        )
        next_visit = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["telegram_client"],
            start_at=future_start,
            service_items=[_service_input(context["service"])],
        )
    with django_capture_on_commit_callbacks(execute=True):
        penalty = create_penalty(
            actor=context["owner"],
            partner=context["partner"],
            client_profile=context["telegram_client"],
            source_appointment=source,
            reason=Penalty.Reason.NO_SHOW,
            amount=5000,
        )
    with django_capture_on_commit_callbacks(execute=True):
        apply_penalties_to_appointment(
            actor=context["owner"],
            appointment=next_visit,
            penalties=[penalty],
        )

    penalty_types = set(
        ScheduledNotification.objects.filter(penalty=penalty).values_list("type", flat=True)
    )
    assert penalty_types == {
        ScheduledNotification.Type.CLIENT_PENALTY_CREATED,
        ScheduledNotification.Type.MASTER_PENALTY_CREATED,
        ScheduledNotification.Type.CLIENT_PENALTY_APPLIED,
    }
    applied = ScheduledNotification.objects.get(
        penalty=penalty,
        type=ScheduledNotification.Type.CLIENT_PENALTY_APPLIED,
    )
    assert applied.appointment_id == next_visit.id

    with django_capture_on_commit_callbacks(execute=True):
        transition_appointment_status(
            actor=context["owner"],
            appointment=next_visit,
            new_status=Appointment.Status.CANCELLED_BY_MASTER,
        )
    applied.refresh_from_db()
    if applied.status == ScheduledNotification.Status.QUEUED:
        status = dispatch_notification(
            notification=applied,
            deliver=lambda _notification: pytest.fail("released penalty must not be announced"),
        )
        assert status == ScheduledNotification.Status.STALE


@pytest.mark.django_db
def test_master_penalty_notice_is_created_for_manual_client(
    notification_context,
    django_capture_on_commit_callbacks,
):
    context = notification_context
    with django_capture_on_commit_callbacks(execute=True):
        source = create_confirmed_appointment(
            actor=context["owner"],
            partner=context["partner"],
            booking_resource=context["resource"],
            client_profile=context["manual_client"],
            start_at=timezone.now() - timedelta(days=2),
            service_items=[_service_input(context["service"])],
        )
    with django_capture_on_commit_callbacks(execute=True):
        penalty = create_penalty(
            actor=context["owner"],
            partner=context["partner"],
            client_profile=context["manual_client"],
            source_appointment=source,
            reason=Penalty.Reason.NO_SHOW,
            amount=5000,
        )
    with django_capture_on_commit_callbacks(execute=True):
        waive_penalty(actor=context["owner"], penalty=penalty)

    assert sorted(
        ScheduledNotification.objects.filter(penalty=penalty).values_list("type", flat=True)
    ) == sorted(
        [
            ScheduledNotification.Type.MASTER_PENALTY_CREATED,
            ScheduledNotification.Type.MASTER_PENALTY_WAIVED,
        ]
    )
