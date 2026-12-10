from __future__ import annotations

from celery import shared_task

from apps.audit.emitters import emit_cleanup_failed, emit_health_problems
from apps.audit.models import PlatformDiagnostic
from apps.audit.selectors import platform_health_snapshot
from apps.audit.services import (
    cleanup_expired_retained_records,
    record_stranded_delivery_diagnostics,
    record_worker_heartbeat,
    refresh_worker_heartbeat_statuses,
)


@shared_task(name="audit.cleanup_expired_retained_records")
def cleanup_expired_retained_records_task() -> int:
    """Delete expired cleanup-eligible records from the approved allowlist."""

    try:
        return cleanup_expired_retained_records().total_deleted
    except Exception as exc:
        emit_cleanup_failed(error_class=type(exc).__name__)
        raise


@shared_task(name="audit.refresh_worker_health")
def refresh_worker_health_task() -> int:
    """Recompute worker health and record platform diagnostics for current problems."""

    updated = refresh_worker_heartbeat_statuses()
    emit_health_problems(platform_health_snapshot())
    record_stranded_delivery_diagnostics()
    return updated


@shared_task(name="audit.heartbeat")
def heartbeat_task(component: str = PlatformDiagnostic.Component.DEFAULT_WORKER) -> str:
    """Record a simple heartbeat for low-priority maintenance/default worker checks."""

    heartbeat = record_worker_heartbeat(component=component)
    return str(heartbeat.id)
