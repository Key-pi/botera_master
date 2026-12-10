from __future__ import annotations

from celery import shared_task

from apps.bot.delivery import deliver_broadcast_recipient
from apps.broadcasts.services import (
    dispatch_due_broadcast_recipients,
    queue_due_scheduled_broadcast_campaigns,
)


@shared_task(name="broadcasts.queue_due_campaigns")
def queue_due_campaigns_task(limit: int = 100) -> int:
    """Materialize recipients for scheduled campaigns whose time has arrived."""

    return queue_due_scheduled_broadcast_campaigns(limit=max(1, limit))


# Partner bots served per Beat tick. Each bot sends at most one recipient per
# tick and never faster than MIN_BROADCAST_SEND_INTERVAL_SECONDS.
BROADCAST_BOTS_PER_TICK = 20


@shared_task(name="broadcasts.dispatch_due_recipients")
def dispatch_due_recipients_task(limit: int = BROADCAST_BOTS_PER_TICK) -> int:
    """Dispatch one due recipient per partner bot through the Telegram adapter.

    Beat invokes this task once per second. Pacing is per bot, so concurrent
    campaigns of different partners no longer share one platform-wide budget.
    Durable recipient state keeps every invocation resumable.
    """

    summary = dispatch_due_broadcast_recipients(
        deliver=deliver_broadcast_recipient,
        limit=max(1, limit),
    )
    return summary.sent + summary.failed + summary.queued_for_retry + summary.skipped
