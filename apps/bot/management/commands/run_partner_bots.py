from __future__ import annotations

import asyncio

from django.core.management.base import BaseCommand

from apps.audit.emitters import (
    emit_runner_config_loaded,
    emit_runner_config_skipped,
    emit_runner_lifecycle,
)
from apps.bot.models import BotInstance
from apps.bot.runner import run_polling
from apps.bot.runtime import load_runtime_bot_configs


class Command(BaseCommand):
    help = "Run polling for eligible active partner bots."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Load runtime configs and report skipped bots without starting polling.",
        )
        parser.add_argument(
            "--wait",
            action="store_true",
            help=(
                "Stay alive when no bot is eligible. Restart the process after bot "
                "token/status changes so runtime configs are loaded again."
            ),
        )

    def handle(self, *args, **options) -> None:
        dry_run = options["dry_run"]
        if not dry_run:
            emit_runner_lifecycle(code="bot_runner.startup_started")
        result = load_runtime_bot_configs()
        self.stdout.write(f"Loaded {len(result.configs)} eligible bot(s).")
        for skipped in result.skipped:
            self.stdout.write(
                self.style.WARNING(
                    f"Skipped bot={skipped.bot_instance_id} partner={skipped.partner_id} "
                    f"reason={skipped.reason_code}"
                )
            )

        if dry_run:
            return
        _record_runtime_load_diagnostics(result)
        emit_runner_lifecycle(
            code="bot_runner.startup_completed",
            metadata={"loaded": len(result.configs), "skipped": len(result.skipped)},
        )
        try:
            self._run(result, wait=options["wait"])
        finally:
            emit_runner_lifecycle(code="bot_runner.shutdown_started")
            emit_runner_lifecycle(code="bot_runner.shutdown_completed")

    def _run(self, result, *, wait: bool) -> None:
        if not result.configs:
            self.stdout.write(self.style.WARNING("No eligible bots to run."))
            if wait:
                self.stdout.write(
                    self.style.WARNING(
                        "Bot runner is idle; restart it after launching a partner bot."
                    )
                )
                try:
                    asyncio.run(wait_until_stopped())
                except KeyboardInterrupt:
                    pass
            return

        asyncio.run(run_polling(result.configs))


def _record_runtime_load_diagnostics(result) -> None:
    bot_ids = [config.bot_instance_id for config in result.configs] + [
        skipped.bot_instance_id for skipped in result.skipped
    ]
    bots = BotInstance.objects.select_related("partner").in_bulk(bot_ids)
    for config in result.configs:
        bot_instance = bots.get(config.bot_instance_id)
        if bot_instance is not None:
            emit_runner_config_loaded(bot_instance=bot_instance)
    for skipped in result.skipped:
        bot_instance = bots.get(skipped.bot_instance_id)
        if bot_instance is not None:
            emit_runner_config_skipped(
                bot_instance=bot_instance,
                reason_code=skipped.reason_code,
            )


async def wait_until_stopped() -> None:
    """Keep an empty runner container healthy without polling configuration."""

    await asyncio.Event().wait()
