from __future__ import annotations

from dataclasses import dataclass

from aiogram import Bot


@dataclass(frozen=True, slots=True)
class TelegramBotIdentity:
    telegram_bot_id: int
    username: str
    first_name: str


async def fetch_bot_identity(raw_token: str) -> TelegramBotIdentity:
    """Fetch Telegram bot identity for explicit connection checks."""

    bot = Bot(token=raw_token)
    try:
        me = await bot.get_me()
    finally:
        await bot.session.close()

    return TelegramBotIdentity(
        telegram_bot_id=me.id,
        username=me.username or "",
        first_name=me.first_name or "",
    )


# A settings call, not a conversation: fail fast instead of aiogram's 60 seconds, so a
# deploy (init runs sync_bot_menu_buttons) is never held up by an unreachable Telegram.
MENU_BUTTON_TIMEOUT_SECONDS = 10


async def set_menu_button(raw_token: str, *, url: str, text: str) -> None:
    """Point the bot's chat menu button at the Mini App, or back to Telegram's default.

    Without a chat id the button applies to every private chat with the bot.
    """

    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.types import MenuButtonDefault, MenuButtonWebApp, WebAppInfo

    bot = Bot(token=raw_token, session=AiohttpSession(timeout=MENU_BUTTON_TIMEOUT_SECONDS))
    try:
        if url:
            button = MenuButtonWebApp(text=text, web_app=WebAppInfo(url=url))
        else:
            button = MenuButtonDefault()
        await bot.set_chat_menu_button(menu_button=button)
    finally:
        await bot.session.close()
