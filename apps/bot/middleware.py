from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from asgiref.sync import sync_to_async
from django.utils import timezone

from apps.bot.context import BotRuntimeContext
from apps.bot.models import BotInstance

# Write `BotInstance.last_activity_at` at most once per this many seconds per bot.
BOT_ACTIVITY_WRITE_INTERVAL_SECONDS = 60


class BotActivityMiddleware(BaseMiddleware):
    """Record when a bot last received an update, throttled to one write a minute."""

    def __init__(self, *, bot_instance_id: UUID) -> None:
        self.bot_instance_id = bot_instance_id
        self._last_write_monotonic: float | None = None

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        now_monotonic = time.monotonic()
        if (
            self._last_write_monotonic is None
            or now_monotonic - self._last_write_monotonic >= BOT_ACTIVITY_WRITE_INTERVAL_SECONDS
        ):
            self._last_write_monotonic = now_monotonic
            await sync_to_async(_record_bot_activity, thread_sensitive=True)(
                self.bot_instance_id
            )
        return await handler(event, data)


def _record_bot_activity(bot_instance_id: UUID) -> None:
    now = timezone.now()
    BotInstance.objects.filter(id=bot_instance_id).update(last_activity_at=now)


class PartnerContextMiddleware(BaseMiddleware):
    """Inject trusted partner/bot context into aiogram handler data."""

    def __init__(self, context: BotRuntimeContext) -> None:
        self.context = context

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["partner"] = self.context.partner
        data["bot_instance"] = self.context.bot_instance
        data["bot_runtime_context"] = self.context
        return await handler(event, data)
