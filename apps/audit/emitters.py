"""Platform diagnostic emitters for runtime events (DIAGNOSTICS_TAXONOMY.md).

Each helper maps one runtime situation to its taxonomy code, severity, and
component, and deduplicates repeats so high-volume events stay readable. Callers
pass only safe identifiers and error class names; `record_platform_diagnostic`
masks text and redacts metadata again before storage.
"""

from __future__ import annotations

from datetime import timedelta

from apps.audit.models import PlatformDiagnostic, WorkerHeartbeat
from apps.audit.services import record_platform_diagnostic

DEFAULT_DEDUPE_WINDOW = timedelta(hours=1)

Severity = PlatformDiagnostic.Severity
Component = PlatformDiagnostic.Component

# Telegram delivery failure codes (apps/bot/delivery.py) -> taxonomy code and severity.
TELEGRAM_FAILURE_DIAGNOSTICS = {
    "bot_blocked": ("telegram.bot_blocked_by_user", Severity.INFO),
    "user_deactivated": ("telegram.user_deactivated", Severity.INFO),
    "chat_not_found": ("telegram.chat_not_found", Severity.WARNING),
    "telegram_429": ("telegram.rate_limited", Severity.WARNING),
    "telegram_network_error": ("telegram.network_error", Severity.WARNING),
    "bot_unauthorized": ("telegram.unauthorized", Severity.ERROR),
}

# Runner skip reasons (apps/bot/runtime.py) -> taxonomy code and severity.
RUNNER_SKIP_DIAGNOSTICS = {
    "partner_not_runtime_eligible": ("bot_runner.partner_not_active", Severity.WARNING),
    "bot_token_missing": ("bot_runner.active_config_skipped", Severity.WARNING),
    "duplicate_token": ("bot_runner.duplicate_token_detected", Severity.ERROR),
    "token_decrypt_failed": ("bot_runner.token_decrypt_failed", Severity.ERROR),
}

HEALTH_SEVERITY = {
    WorkerHeartbeat.Status.WARNING: Severity.WARNING,
    WorkerHeartbeat.Status.CRITICAL: Severity.CRITICAL,
}


def emit(
    *,
    code: str,
    severity: str,
    component: str,
    message: str,
    metadata: dict | None = None,
    partner=None,
    target=None,
    queue: str = "",
    dedupe_window: timedelta | None = DEFAULT_DEDUPE_WINDOW,
) -> PlatformDiagnostic:
    return record_platform_diagnostic(
        code=code,
        severity=severity,
        component=component,
        message=message,
        metadata=metadata,
        partner=partner,
        target=target,
        queue=queue,
        dedupe_window=dedupe_window,
    )


def emit_runner_lifecycle(*, code: str, metadata: dict | None = None) -> None:
    emit(
        code=code,
        severity=Severity.INFO,
        component=Component.BOT_RUNNER,
        message=code.rsplit(".", 1)[-1].replace("_", " ").capitalize() + ".",
        metadata=metadata,
        dedupe_window=None,
    )


def emit_runner_config_loaded(*, bot_instance) -> None:
    emit(
        code="bot_runner.active_config_loaded",
        severity=Severity.INFO,
        component=Component.BOT_RUNNER,
        message="Bot configuration loaded for polling.",
        partner=bot_instance.partner,
        target=bot_instance,
    )


def emit_runner_config_skipped(*, bot_instance, reason_code: str) -> None:
    code, severity = RUNNER_SKIP_DIAGNOSTICS.get(
        reason_code,
        ("bot_runner.active_config_skipped", Severity.WARNING),
    )
    emit(
        code=code,
        severity=severity,
        component=Component.BOT_RUNNER,
        message="Bot configuration was skipped at runner start.",
        metadata={"reason_code": reason_code},
        partner=bot_instance.partner,
        target=bot_instance,
    )
    if reason_code == "token_decrypt_failed":
        emit(
            code="security.decrypt_failed",
            severity=Severity.ERROR,
            component=Component.SECURITY,
            message="A stored bot token could not be decrypted with the configured keys.",
            partner=bot_instance.partner,
            target=bot_instance,
        )


def emit_telegram_failure(*, partner, failure_code: str, channel: str) -> None:
    """Record a Telegram send failure for platform visibility (deduplicated hourly)."""

    if not failure_code:
        return
    code, severity = TELEGRAM_FAILURE_DIAGNOSTICS.get(
        failure_code,
        ("telegram.api_error", Severity.ERROR),
    )
    emit(
        code=code,
        severity=severity,
        component=Component.TELEGRAM,
        message="Telegram did not accept a message from the partner bot.",
        metadata={"failure_code": failure_code, "channel": channel},
        partner=partner,
    )


def emit_task_failure(*, task_name: str, error_class: str, queue: str = "") -> None:
    emit(
        code="job.task_failed",
        severity=Severity.ERROR,
        component=Component.QUEUE,
        message="A background task raised an exception.",
        metadata={"task_name": task_name, "error_class": error_class},
        queue=queue,
    )


def emit_notification_retries_exhausted(*, notification) -> None:
    emit(
        code="notification.max_retries_exhausted",
        severity=Severity.WARNING,
        component=Component.NOTIFICATIONS_WORKER,
        message="A notification failed after all automatic delivery attempts.",
        metadata={
            "notification_type": notification.type,
            "failure_code": notification.last_failure_code,
        },
        partner=notification.partner,
    )


def emit_notification_manual_retry(*, notification) -> None:
    emit(
        code="notification.manual_retry_requested",
        severity=Severity.INFO,
        component=Component.NOTIFICATIONS_WORKER,
        message="A failed notification was queued again by the partner.",
        metadata={"notification_type": notification.type},
        partner=notification.partner,
        target=notification,
        dedupe_window=None,
    )


def emit_broadcast_backoff(*, recipient, retry_after_seconds: int | None) -> None:
    emit(
        code="broadcast.backoff_started",
        severity=Severity.WARNING,
        component=Component.BROADCAST_WORKER,
        message="Broadcast delivery is backing off after a temporary Telegram error.",
        metadata={"retry_after_seconds": retry_after_seconds},
        partner=recipient.partner,
        target=recipient.campaign,
    )


def emit_broadcast_campaign_failed(*, campaign) -> None:
    emit(
        code="broadcast.campaign_failed",
        severity=Severity.WARNING,
        component=Component.BROADCAST_WORKER,
        message="A broadcast finished with failed recipients.",
        metadata={"failed_count": campaign.failed_count, "sent_count": campaign.sent_count},
        partner=campaign.partner,
        target=campaign,
        dedupe_window=None,
    )


def emit_content_fallback(*, partner, key: str, language: str, reason: str) -> None:
    code = (
        "content.partner_override_invalid"
        if reason == "override_invalid"
        else "content.system_default_missing"
    )
    emit(
        code=code,
        severity=Severity.WARNING,
        component=Component.CONTENT,
        message="Bot content fell back to a safe default.",
        metadata={"key": key, "language": language},
        partner=partner,
    )


def emit_cleanup_failed(*, error_class: str) -> None:
    emit(
        code="cleanup.failed",
        severity=Severity.ERROR,
        component=Component.CLEANUP,
        message="Retention cleanup failed.",
        metadata={"error_class": error_class},
    )


def emit_health_problems(snapshot) -> None:
    """Turn non-OK checks of the composed health snapshot into diagnostics."""

    runtime_components = {
        Component.CELERY_BEAT,
        Component.NOTIFICATIONS_WORKER,
        Component.BROADCAST_WORKER,
        Component.DEFAULT_WORKER,
        Component.BOT_RUNNER,
    }
    for check in snapshot.checks:
        severity = HEALTH_SEVERITY.get(check.status)
        if severity is None:
            continue
        level = "critical" if severity == Severity.CRITICAL else "warning"
        if check.key == Component.CELERY_BEAT:
            code, component = "health.beat_stale", Component.CELERY_BEAT
        elif check.key in runtime_components:
            code, component = "health.worker_offline", check.key
        elif check.key == "notification_lag":
            code = f"health.due_reminder_lag_{level}"
            component = Component.NOTIFICATIONS_WORKER
        elif check.key == "broadcast_progress":
            code = f"health.broadcast_no_progress_{level}"
            component = Component.BROADCAST_WORKER
        else:
            continue
        emit(
            code=code,
            severity=severity,
            component=component,
            message=str(check.summary),
            metadata={"check": check.key},
        )


def emit_worker_recovered(*, heartbeat) -> None:
    emit(
        code="health.worker_recovered",
        severity=Severity.INFO,
        component=heartbeat.component,
        message="A worker heartbeat is fresh again.",
        metadata={"component": heartbeat.component},
        queue=heartbeat.queue,
    )


def emit_stranded_work(*, code: str, component: str, count: int) -> None:
    emit(
        code=code,
        severity=Severity.WARNING,
        component=component,
        message="Delivery records have stayed in the sending state for too long.",
        metadata={"count": count},
    )
