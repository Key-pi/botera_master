from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from datetime import timedelta

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.utils.token import TokenValidationError
from asgiref.sync import sync_to_async
from django.utils import timezone

from apps.audit.models import PlatformDiagnostic
from apps.audit.services import record_platform_diagnostic, record_worker_heartbeat
from apps.bot.context import BotRuntimeContext
from apps.bot.middleware import BotActivityMiddleware, PartnerContextMiddleware
from apps.bot.models import BotInstance
from apps.bot.routers import build_partner_router
from apps.bot.runtime import RuntimeBotConfig
from apps.bot.services import mark_bot_error

logger = logging.getLogger(__name__)

BOT_RUNNER_HEARTBEAT_INTERVAL_SECONDS = 60
# How often each running bot re-checks its token with getMe. aiogram keeps
# retrying getUpdates after Telegram revokes a token, so without this check a
# revoked bot would stay `active` until the next restart.
TOKEN_WATCHDOG_INTERVAL_SECONDS = 5 * 60
# Backoff for a bot whose polling fails for a reason other than a rejected
# token (for example a network error during the startup getMe).
POLLING_RETRY_INITIAL_SECONDS = 5
POLLING_RETRY_MAX_SECONDS = 5 * 60
POLLING_FAILURE_DEDUPE_WINDOW = timedelta(hours=1)


async def run_polling(configs: tuple[RuntimeBotConfig, ...]) -> None:
    """Run simple MVP polling for eligible bot configs.

    Each bot gets its own dispatcher so partner context is attached from trusted
    runtime config, not from callback payloads or visible Telegram data. One
    bot's failure never stops the others: every bot task handles its own errors,
    and `gather(return_exceptions=True)` is the last line of defence.
    """

    heartbeat_task = asyncio.create_task(_record_bot_runner_heartbeat_loop())
    try:
        results = await asyncio.gather(
            *(_run_single_bot(config) for config in configs),
            return_exceptions=True,
        )
        for config, result in zip(configs, results, strict=True):
            if isinstance(result, BaseException) and not isinstance(
                result, asyncio.CancelledError
            ):
                logger.error(
                    "Bot task ended unexpectedly: bot=%s error=%s",
                    config.bot_instance_id,
                    type(result).__name__,
                )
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
    try:
        bot = Bot(token=config.token)
    except TokenValidationError:
        await sync_to_async(_record_rejected_bot_token, thread_sensitive=True)(
            bot_instance,
            code="bot_token_invalid",
        )
        return

    retry_delay = POLLING_RETRY_INITIAL_SECONDS
    try:
        while True:
            dispatcher = _build_dispatcher(bot_instance)
            outcome = await _poll_once(bot=bot, dispatcher=dispatcher, bot_instance=bot_instance)
            if outcome != "retry":
                return
            await asyncio.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, POLLING_RETRY_MAX_SECONDS)
    finally:
        await bot.session.close()


def _build_dispatcher(bot_instance: BotInstance) -> Dispatcher:
    context = BotRuntimeContext(partner=bot_instance.partner, bot_instance=bot_instance)
    dispatcher = Dispatcher()
    partner_context = PartnerContextMiddleware(context)
    dispatcher.update.outer_middleware(BotActivityMiddleware(bot_instance_id=bot_instance.id))
    dispatcher.message.middleware(partner_context)
    dispatcher.callback_query.middleware(partner_context)
    dispatcher.include_router(build_partner_router())

    async def on_startup() -> None:
        await sync_to_async(_record_polling_started, thread_sensitive=True)(bot_instance)

    dispatcher.startup.register(on_startup)
    return dispatcher


async def _poll_once(*, bot: Bot, dispatcher: Dispatcher, bot_instance: BotInstance) -> str:
    """Poll until stopped. Return "stopped", "rejected", or "retry"."""

    revoked = asyncio.Event()
    watchdog = asyncio.create_task(
        _token_watchdog(bot=bot, dispatcher=dispatcher, revoked=revoked)
    )
    try:
        await dispatcher.start_polling(bot, handle_signals=False)
    except TelegramUnauthorizedError:
        # One revoked token must not stop polling for every other partner bot.
        await sync_to_async(_record_rejected_bot_token, thread_sensitive=True)(
            bot_instance,
            code="telegram_unauthorized",
        )
        return "rejected"
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - isolate any other failure of one bot
        await sync_to_async(_record_polling_failure, thread_sensitive=True)(
            bot_instance,
            error_class=type(exc).__name__,
        )
        return "retry"
    finally:
        watchdog.cancel()
        with suppress(asyncio.CancelledError):
            await watchdog

    if revoked.is_set():
        await sync_to_async(_record_rejected_bot_token, thread_sensitive=True)(
            bot_instance,
            code="telegram_unauthorized",
            while_running=True,
        )
        return "rejected"
    await sync_to_async(_record_polling_stopped, thread_sensitive=True)(bot_instance)
    return "stopped"


async def _token_watchdog(*, bot: Bot, dispatcher: Dispatcher, revoked: asyncio.Event) -> None:
    """Stop this bot's polling when Telegram stops accepting its token."""

    while True:
        await asyncio.sleep(TOKEN_WATCHDOG_INTERVAL_SECONDS)
        try:
            await bot.get_me()
        except TelegramUnauthorizedError:
            revoked.set()
            with suppress(RuntimeError):
                await dispatcher.stop_polling()
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - network trouble is not a revoked token
            continue


def _record_rejected_bot_token(
    bot_instance: BotInstance,
    *,
    code: str,
    while_running: bool = False,
) -> None:
    """Move a bot Telegram refused into `error` for partner admin and superusers."""

    message = (
        "Telegram stopped accepting the bot token while polling was running."
        if while_running
        else "Telegram rejected the bot token when polling started."
    )
    mark_bot_error(bot_instance, code=code, message=message)
    record_platform_diagnostic(
        code="bot_runner.token_validation_failed",
        severity=PlatformDiagnostic.Severity.ERROR,
        component=PlatformDiagnostic.Component.BOT_RUNNER,
        message=f"Polling for this bot stopped: {message}",
        metadata={
            "reason_code": code,
            "token_masked": bot_instance.token_masked,
            "while_running": while_running,
        },
        partner=bot_instance.partner,
        target=bot_instance,
    )


def _record_polling_started(bot_instance: BotInstance) -> None:
    now = timezone.now()
    BotInstance.objects.filter(id=bot_instance.id).update(last_started_at=now, updated_at=now)
    record_platform_diagnostic(
        code="bot_runner.polling_started",
        severity=PlatformDiagnostic.Severity.INFO,
        component=PlatformDiagnostic.Component.BOT_RUNNER,
        message="Polling started for this bot.",
        partner=bot_instance.partner,
        target=bot_instance,
        dedupe_window=POLLING_FAILURE_DEDUPE_WINDOW,
    )


def _record_polling_stopped(bot_instance: BotInstance) -> None:
    record_platform_diagnostic(
        code="bot_runner.polling_stopped",
        severity=PlatformDiagnostic.Severity.INFO,
        component=PlatformDiagnostic.Component.BOT_RUNNER,
        message="Polling stopped for this bot.",
        partner=bot_instance.partner,
        target=bot_instance,
        dedupe_window=POLLING_FAILURE_DEDUPE_WINDOW,
    )


def _record_polling_failure(bot_instance: BotInstance, *, error_class: str) -> None:
    record_platform_diagnostic(
        code="bot_runner.polling_failed",
        severity=PlatformDiagnostic.Severity.ERROR,
        component=PlatformDiagnostic.Component.BOT_RUNNER,
        message="Polling failed for this bot; the runner retries it with backoff.",
        metadata={"error_class": error_class},
        partner=bot_instance.partner,
        target=bot_instance,
        dedupe_window=POLLING_FAILURE_DEDUPE_WINDOW,
    )

