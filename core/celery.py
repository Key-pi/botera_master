import os

from celery import Celery
from celery.signals import task_failure

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings.local")

app = Celery("botera_master")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@task_failure.connect
def record_task_failure(sender=None, exception=None, **_kwargs) -> None:
    """Record a `job.task_failed` platform diagnostic for any failed Celery task.

    Only the task name and exception class are stored: exception messages can
    contain client data.
    """

    try:
        from apps.audit.emitters import emit_task_failure

        emit_task_failure(
            task_name=getattr(sender, "name", "") or "unknown",
            error_class=type(exception).__name__ if exception else "unknown",
        )
    except Exception:  # noqa: BLE001 - diagnostics must never mask the original failure
        pass
