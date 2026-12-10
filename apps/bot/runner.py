from __future__ import annotations

import asyncio
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.utils.token import TokenValidationError
from asgiref.sync import sync_to_async

from apps.audit.models import PlatformDiagnostic
from apps.audit.services import record_platform_diagnostic, record_worker_heartbeat
from apps.bot.context import BotRuntimeContext
from apps.bot.middleware import PartnerContextMiddleware
from apps.bot.models import BotInstance
from apps.bot.routers import build_partner_router
from apps.bot.runtime import RuntimeBotConfig
from apps.bot.services import mark_bot_error

BOT_RUNNER_HEARTBEAT_INTERVAL_SECONDS = 60


async def run_polling(configs: tuple[RuntimeBotConfig, ...]) -> None:
    """Run simple MVP polling for eligible bot configs.

    Each bot gets its own dispatcher so partner context is attached from trusted
    runtime config, not from callback payloads or visible Telegram data.
    """

    heartbeat_task = asyncio.create_task(_record_bot_runner_heartbeat_loop())
    try:
        await asyncio.gather(*(_run_single_bot(config) for config in configs))
    finally:
        heartbeat_task.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat_task


async def _record_bot_runner_heartbeat_loop() -> None:
    """Keep one durable current signal for the polling runner process."""

    while True:
        await sync_to_async(record_worker_heartbeat, thread_sensitive=True)(
            component=PlatformDiagnostic.Component.BOT_RUNNER,
        )
        await asyncio.sleep(BOT_RUNNER_HEARTBEAT_INTERVAL_SECONDS)


async def _run_single_bot(config: RuntimeBotConfig) -> None:
    bot_instance = await sync_to_async(
        lambda: BotInstance.objects.select_related("partner").get(id=config.bot_instance_id)
    )()
    context = BotRuntimeContext(
        partner=bot_instance.partner,
        bot_instance=bot_instance,
    )
    dispatcher = Dispatcher()
    partner_context = PartnerContextMiddleware(context)
    dispatcher.message.middleware(partner_context)
    dispatcher.callback_query.middleware(partner_context)
    dispatcher.include_router(build_partner_router())
    try:
        bot = Bot(token=config.token)
    except TokenValidationError:
        await sync_to_async(_record_rejected_bot_token, thread_sensitive=True)(
            bot_instance,
            code="bot_token_invalid",
        )
        return
    try:
        await dispatcher.start_polling(bot)
    except TelegramUnauthorizedError:
        # One revoked token must not stop polling for every other partner bot.
        await sync_to_async(_record_rejected_bot_token, thread_sensitive=True)(
            bot_instance,
            code="telegram_unauthorized",
        )
    finally:
        await bot.session.close()


def _record_rejected_bot_token(bot_instance: BotInstance, *, code: str) -> None:
    """Move a bot Telegram refused into `error` for partner admin and superusers."""

    mark_bot_error(
        bot_instance,
        code=code,
        message="Telegram rejected the bot token when polling started.",
    )
    record_platform_diagnostic(
        code="bot_runner.token_validation_failed",
        severity=PlatformDiagnostic.Severity.ERROR,
        component=PlatformDiagnostic.Component.BOT_RUNNER,
        message="Polling for this bot stopped because Telegram rejected its token.",
        metadata={"reason_code": code, "token_masked": bot_instance.token_masked},
        partner=bot_instance.partner,
        target=bot_instance,
    )
