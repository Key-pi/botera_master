from __future__ import annotations

import time

from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.bot.models import PartnerMiniAppSettings
from apps.bot.services import sync_bot_menu_button


class Command(BaseCommand):
    help = (
        "Bring every partner bot's chat menu button in line with its settings, "
        "MINI_APP_URL, and label (run by init after a deploy). Telegram is called only "
        "for bots whose button differs from the one set last or whose last attempt failed."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--budget-seconds",
            type=int,
            default=60,
            help="Stop after this long (init must not hold the stack); the rest waits for "
            "the next run or a save on the Mini App tab.",
        )

    def handle(self, *args, **options) -> None:
        deadline = time.monotonic() + options["budget_seconds"]
        candidates = PartnerMiniAppSettings.objects.filter(
            Q(chat_menu_button=True) | ~Q(menu_button_synced_state="") | ~Q(menu_button_error="")
        ).select_related("partner")
        checked = failed = left = 0
        for stored in candidates.iterator():
            if time.monotonic() > deadline:
                left += 1
                continue
            checked += 1
            try:
                result = sync_bot_menu_button(partner=stored.partner)
            except Exception as exc:  # one partner must not stop the others
                failed += 1
                self.stderr.write(
                    f"Chat menu button not checked for partner {stored.partner_id}: "
                    f"{type(exc).__name__}"
                )
                continue
            if result is not None and result.menu_button_error:
                failed += 1
                self.stderr.write(
                    f"Chat menu button not set for partner {stored.partner_id}: "
                    f"{result.menu_button_error}"
                )
        self.stdout.write(
            f"Chat menu buttons checked: {checked}, not set: {failed}, left for later: {left}"
        )
