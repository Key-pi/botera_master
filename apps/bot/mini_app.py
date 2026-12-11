"""Telegram Mini App buttons in the partner bot (MINI_APP_PLAN.md > Bot Entry Points).

A button appears only when the platform serves the app (``MINI_APP_URL``) and the
partner switched it on for that audience (``PartnerMiniAppSettings``); otherwise the
bot keeps its usual buttons. The label is partner-editable content.
"""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, WebAppInfo

from apps.bot.selectors import MINI_APP_AUDIENCE_CLIENT, MINI_APP_AUDIENCE_MASTER, mini_app_url
from apps.bot.services import render_content_template
from apps.partners.models import Partner

BUTTON_KEYS = {
    MINI_APP_AUDIENCE_CLIENT: "profile.open_app",
    MINI_APP_AUDIENCE_MASTER: "master.open_app",
}


def mini_app_button(
    *,
    partner: Partner,
    audience: str,
    language: str,
    route: str = "",
) -> InlineKeyboardButton | None:
    """A ``web_app`` button opening the app (on ``route``), or None when it is off."""

    url = mini_app_url(partner, audience=audience, route=route)
    if url is None:
        return None
    label = render_content_template(
        partner=partner,
        key=BUTTON_KEYS[audience],
        language=language,
    ).body
    return InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))


def client_app_row(*, partner: Partner, language: str, route: str = "") -> list:
    """Keyboard rows with the client's app button: one row, or none when it is off."""

    button = mini_app_button(
        partner=partner,
        audience=MINI_APP_AUDIENCE_CLIENT,
        language=language,
        route=route,
    )
    return [[button]] if button is not None else []


def master_app_row(*, partner: Partner, route: str = "") -> list:
    """Keyboard rows with the master's app button (partner language), or none."""

    button = mini_app_button(
        partner=partner,
        audience=MINI_APP_AUDIENCE_MASTER,
        language=partner.default_language,
        route=route,
    )
    return [[button]] if button is not None else []
