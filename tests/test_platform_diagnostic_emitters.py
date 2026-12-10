from datetime import timedelta

import pytest
from aiogram.exceptions import TelegramNetworkError
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.emitters import emit_telegram_failure
from apps.audit.models import PlatformDiagnostic, WorkerHeartbeat
from apps.audit.selectors import EXPECTED_RUNTIME_COMPONENTS
from apps.audit.services import (
    record_platform_diagnostic,
    record_stranded_delivery_diagnostics,
    record_worker_heartbeat,
    refresh_worker_heartbeat_statuses,
)
from apps.audit.tasks import refresh_worker_health_task
from apps.bot.delivery import deliver_scheduled_notification
from apps.bot.models import BotInstance, PartnerTelegramContact
from apps.bot.services import set_bot_token
from apps.clients.services import upsert_telegram_identity
from apps.notifications.models import ScheduledNotification
from apps.notifications.services import DeliveryResult, dispatch_notification
from apps.partners.models import Partner
from apps.partners.services import create_partner_with_owner

VALID_TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"


@pytest.fixture
def partner_context(settings):
    from cryptography.fernet import Fernet

    settings.BOT_TOKEN_ENCRYPTION_KEYS = {"main": Fernet.generate_key().decode("utf-8")}
    settings.BOT_TOKEN_CURRENT_KEY_ID = "main"
    settings.TOKEN_FINGERPRINT_KEY = "emitter-fingerprint"
    superuser = User.objects.create_superuser(username="emit-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Emitter Partner",
        owner_username="emit-owner",
        owner_password="secret",
    )
    return {"superuser": superuser, "created": created, "partner": created.partner}


@pytest.mark.django_db
def test_repeated_diagnostics_are_aggregated_inside_the_dedupe_window(partner_context):
    partner = partner_context["partner"]
    for _ in range(3):
        record_platform_diagnostic(
            code="telegram.network_error",
            severity=PlatformDiagnostic.Severity.WARNING,
            component=PlatformDiagnostic.Component.TELEGRAM,
            message="Network trouble.",
            partner=partner,
            dedupe_window=timedelta(hours=1),
        )

    diagnostic = PlatformDiagnostic.objects.get(code="telegram.network_error")
    assert diagnostic.metadata["occurrences"] == 3

    diagnostic.resolved_at = timezone.now()
    diagnostic.save(update_fields=["resolved_at"])
    record_platform_diagnostic(
        code="telegram.network_error",
        severity=PlatformDiagnostic.Severity.WARNING,
        component=PlatformDiagnostic.Component.TELEGRAM,
        message="Network trouble again.",
        partner=partner,
        dedupe_window=timedelta(hours=1),
    )
    assert PlatformDiagnostic.objects.filter(code="telegram.network_error").count() == 2


@pytest.mark.django_db
def test_superuser_marks_diagnostics_resolved_and_reopens_them(client, partner_context):
    diagnostic = record_platform_diagnostic(
        code="job.task_failed",
        severity=PlatformDiagnostic.Severity.ERROR,
        component=PlatformDiagnostic.Component.QUEUE,
        message="Task failed.",
    )
    client.force_login(partner_context["superuser"])
    url = reverse("admin:audit_platformdiagnostic_changelist")

    client.post(url, {"action": "mark_resolved", "_selected_action": [str(diagnostic.id)]})
    diagnostic.refresh_from_db()
    assert diagnostic.resolved_at is not None

    client.post(url, {"action": "reopen", "_selected_action": [str(diagnostic.id)]})
    diagnostic.refresh_from_db()
    assert diagnostic.resolved_at is None


def test_telegram_failure_codes_map_to_taxonomy():
    from apps.audit.emitters import TELEGRAM_FAILURE_DIAGNOSTICS

    assert TELEGRAM_FAILURE_DIAGNOSTICS["telegram_429"][0] == "telegram.rate_limited"
    assert TELEGRAM_FAILURE_DIAGNOSTICS["bot_blocked"][0] == "telegram.bot_blocked_by_user"


@pytest.mark.django_db
def test_failed_telegram_delivery_emits_a_masked_telegram_diagnostic(
    partner_context,
    monkeypatch,
):
    created = partner_context["created"]
    set_bot_token(actor=created.owner, partner=created.partner, raw_token=VALID_TOKEN)
    PartnerTelegramContact.objects.create(
        partner=created.partner,
        telegram_identity=upsert_telegram_identity(telegram_user_id=880001, username="m"),
        user=created.owner,
        is_primary=True,
    )
    digest = ScheduledNotification.objects.create(
        partner=created.partner,
        type=ScheduledNotification.Type.MASTER_MORNING_DIGEST,
        due_at=timezone.now(),
        idempotency_key="emit:digest",
    )

    async def failing_send(*_args, **_kwargs):
        raise TelegramNetworkError(method=None, message="connect to 10.0.0.1 failed")

    monkeypatch.setattr("apps.bot.delivery._send_telegram_payload", failing_send)

    result = deliver_scheduled_notification(digest)

    assert result.success is False
    diagnostic = PlatformDiagnostic.objects.get(code="telegram.network_error")
    assert diagnostic.partner_id == created.partner.id
    assert diagnostic.metadata["channel"] == "notification"
    assert "10.0.0.1" not in str(diagnostic.metadata)
    emit_telegram_failure(partner=created.partner, failure_code="", channel="notification")
    assert PlatformDiagnostic.objects.count() == 1


@pytest.mark.django_db
def test_exhausted_notification_retries_emit_a_warning(partner_context):
    partner = partner_context["partner"]
    notification = ScheduledNotification.objects.create(
        partner=partner,
        type=ScheduledNotification.Type.MASTER_MORNING_DIGEST,
        due_at=timezone.now(),
        idempotency_key="emit:retries",
        attempt_count=2,
    )

    status = dispatch_notification(
        notification=notification,
        deliver=lambda _notification: DeliveryResult(
            success=False,
            failure_code="telegram_network_error",
        ),
    )

    assert status == ScheduledNotification.Status.FAILED
    diagnostic = PlatformDiagnostic.objects.get(code="notification.max_retries_exhausted")
    assert diagnostic.severity == PlatformDiagnostic.Severity.WARNING
    assert diagnostic.metadata["failure_code"] == "telegram_network_error"


@pytest.mark.django_db
def test_celery_task_failure_signal_records_job_diagnostic():
    from core.celery import record_task_failure

    class FakeTask:
        name = "notifications.dispatch_due_notifications"

    record_task_failure(sender=FakeTask(), exception=ValueError("client phone +380501112233"))

    diagnostic = PlatformDiagnostic.objects.get(code="job.task_failed")
    assert diagnostic.metadata == {
        "task_name": "notifications.dispatch_due_notifications",
        "error_class": "ValueError",
    }


@pytest.mark.django_db
def test_health_refresh_records_stale_components_and_recovery():
    now = timezone.now()
    for component, _label in EXPECTED_RUNTIME_COMPONENTS:
        record_worker_heartbeat(component=component, seen_at=now)
    WorkerHeartbeat.objects.filter(component=PlatformDiagnostic.Component.CELERY_BEAT).update(
        last_seen_at=now - timedelta(hours=2),
    )

    refresh_worker_health_task()

    beat = PlatformDiagnostic.objects.get(code="health.beat_stale")
    assert beat.severity == PlatformDiagnostic.Severity.CRITICAL

    record_worker_heartbeat(component=PlatformDiagnostic.Component.CELERY_BEAT, seen_at=now)
    refresh_worker_heartbeat_statuses()
    assert PlatformDiagnostic.objects.filter(code="health.worker_recovered").exists()


@pytest.mark.django_db
def test_records_stuck_in_sending_are_reported_as_stranded(partner_context):
    partner = partner_context["partner"]
    stuck = ScheduledNotification.objects.create(
        partner=partner,
        type=ScheduledNotification.Type.MASTER_MORNING_DIGEST,
        due_at=timezone.now(),
        status=ScheduledNotification.Status.SENDING,
        idempotency_key="emit:stuck",
    )
    ScheduledNotification.objects.filter(id=stuck.id).update(
        updated_at=timezone.now() - timedelta(minutes=30),
    )

    record_stranded_delivery_diagnostics()

    diagnostic = PlatformDiagnostic.objects.get(code="scheduler.stranded_notification")
    assert diagnostic.metadata["count"] == 1


@pytest.mark.django_db
def test_runner_command_records_lifecycle_and_skipped_configs(partner_context):
    created = partner_context["created"]
    bot = set_bot_token(actor=created.owner, partner=created.partner, raw_token=VALID_TOKEN)
    BotInstance.objects.filter(id=bot.id).update(status=BotInstance.Status.ACTIVE)
    Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.ACTIVE)

    call_command("run_partner_bots")

    codes = set(PlatformDiagnostic.objects.values_list("code", flat=True))
    assert {
        "bot_runner.startup_started",
        "bot_runner.startup_completed",
        "bot_runner.partner_not_active",
        "bot_runner.shutdown_started",
        "bot_runner.shutdown_completed",
    } <= codes
    PlatformDiagnostic.objects.all().delete()
    call_command("run_partner_bots", "--dry-run")
    assert not PlatformDiagnostic.objects.exists()
