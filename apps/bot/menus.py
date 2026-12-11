"""The bot's button menus, configurable per partner (decision 2026-12-11).

A menu is an ordered list of ``{"item": <code>, "inline": <bool>}``: the item code
picks the button, ``inline`` puts it in the same row as the button before (at most
``MAX_BUTTONS_PER_ROW``). A partner without a saved menu gets the built-in one. The
client menu is shown on ``/start`` and in the personal area; the master menu is the
master workspace home.
"""

from __future__ import annotations

from collections.abc import Sequence

from django.core.exceptions import ValidationError

from apps.partners.models import Partner

CLIENT_MENU = "client"
MASTER_MENU = "master"
MAX_BUTTONS_PER_ROW = 3

# Codes in their built-in order. "open_app" shows only while the Mini App is on.
CLIENT_MENU_ITEMS = (
    "open_app",
    "book",
    "my_appointments",
    "history",
    "edit_profile",
    "contact_master",
    "marketing",
    "penalties",
    "language",
)
MASTER_MENU_ITEMS = ("open_app", "requests", "today", "tomorrow", "upcoming", "language")
MENU_ITEMS = {CLIENT_MENU: CLIENT_MENU_ITEMS, MASTER_MENU: MASTER_MENU_ITEMS}

DEFAULT_MENUS = {
    CLIENT_MENU: (
        {"item": "open_app", "inline": False},
        {"item": "book", "inline": False},
        {"item": "my_appointments", "inline": False},
        {"item": "history", "inline": True},
        {"item": "edit_profile", "inline": False},
        {"item": "contact_master", "inline": False},
        {"item": "marketing", "inline": False},
        {"item": "penalties", "inline": False},
        {"item": "language", "inline": False},
    ),
    MASTER_MENU: (
        {"item": "open_app", "inline": False},
        {"item": "requests", "inline": False},
        {"item": "today", "inline": False},
        {"item": "tomorrow", "inline": True},
        {"item": "upcoming", "inline": False},
        {"item": "language", "inline": False},
    ),
}


def menu_items_for_partner(partner: Partner, menu: str) -> tuple[dict, ...]:
    """The partner's saved menu, or the built-in one; never writes."""

    from apps.bot.models import PartnerBotMenu

    stored = PartnerBotMenu.objects.filter(partner=partner).first()
    items = None
    if stored is not None:
        items = stored.client_items if menu == CLIENT_MENU else stored.master_items
    return tuple(items) if items else DEFAULT_MENUS[menu]


def menu_label(*, partner: Partner, menu: str, item: str, language: str) -> str:
    """The partner's wording of a menu button: content key ``menu.<menu>.<item>``."""

    from apps.bot.services import render_content_template

    return render_content_template(
        partner=partner,
        key=f"menu.{menu}.{item}",
        language=language,
    ).body


def menu_rows(items: Sequence[dict]) -> list[list[str]]:
    """Item codes grouped into keyboard rows."""

    rows: list[list[str]] = []
    for entry in items:
        if entry.get("inline") and rows and len(rows[-1]) < MAX_BUTTONS_PER_ROW:
            rows[-1].append(entry["item"])
        else:
            rows.append([entry["item"]])
    return rows


def clean_menu_items(menu: str, items: Sequence[dict]) -> list[dict]:
    """Validate one menu from any channel; return it in the stored form."""

    known = MENU_ITEMS[menu]
    cleaned: list[dict] = []
    seen: set[str] = set()
    for entry in items:
        code = str(entry.get("item", ""))
        if code not in known:
            raise ValidationError({"items": f"Unknown menu button: {code or '?'}."})
        if code in seen:
            raise ValidationError({"items": f"The button {code} is listed twice."})
        seen.add(code)
        cleaned.append({"item": code, "inline": bool(entry.get("inline")) and bool(cleaned)})
    if not seen - {"open_app"}:
        raise ValidationError(
            {"items": "Keep at least one button besides the app button in the menu."}
        )
    return cleaned
