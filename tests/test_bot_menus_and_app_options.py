"""Partner-configurable bot menus, Mini App entry points, chat menu button, and app texts."""

import asyncio
from datetime import datetime, time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlencode

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.appointments.services import AppointmentServiceItemInput, create_requested_appointment
from apps.bot.booking import _booking_created_rows
from apps.bot.delivery import _payload_for_notification, _with_client_app_button
from apps.bot.master import build_master_booking_request_reply
from apps.bot.master_workspace import build_master_workspace_reply
from apps.bot.menus import DEFAULT_MENUS
from apps.bot.models import PartnerBotMenu, PartnerMiniAppSettings
from apps.bot.profile import build_profile_main_reply
from apps.bot.services import (
    reset_partner_template_override,
    set_partner_template_override,
    update_bot_menus,
    update_mini_app_settings,
    update_mini_app_texts,
)
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.notifications.models import ScheduledNotification
from tests.app_api_support import API, Api, _login, _partner, token_keys  # noqa: F401

APP_URL = "https://master.example.test/app/"


@pytest.fixture
def ctx(settings):
    settings.MINI_APP_URL = APP_URL
    context = _partner("Options Partner", bot_id=740001)
    identity = upsert_telegram_identity(telegram_user_id=800001, first_name="Lesia")
    context["client"] = resolve_client_profile_for_telegram_identity(
        partner=context["partner"],
        telegram_identity=identity,
    )
    return context


@pytest.fixture
def menu_calls(monkeypatch):
    calls = []

    async def fake_set_menu_button(raw_token, *, url, text):
        calls.append((url, text))

    monkeypatch.setattr("apps.bot.telegram.set_menu_button", fake_set_menu_button)
    return calls


def _layout(markup) -> list[list[str]]:
    return [
        [button.callback_data or f"app:{button.web_app.url}" for button in row]
        for row in markup.inline_keyboard
    ]


def _request(ctx):
    return create_requested_appointment(
        actor=None,
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=ctx["client"],
        start_at=datetime.combine(ctx["tomorrow"], time(12, 0), tzinfo=ctx["zone"]),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )


@pytest.mark.django_db
def test_partner_menus_set_buttons_order_and_rows(ctx):
    update_bot_menus(
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_items=[
            {"item": "book", "inline": False},
            {"item": "open_app", "inline": True},
            {"item": "my_appointments", "inline": False},
            {"item": "contact_master", "inline": True},
        ],
        master_items=[{"item": "upcoming", "inline": False}, {"item": "requests", "inline": True}],
    )

    client = build_profile_main_reply(partner=ctx["partner"], client_profile=ctx["client"])
    assert _layout(client.reply_markup) == [
        ["bk:cat:1", f"app:{APP_URL}740001/"],
        ["pf:future:1", "pf:contact"],
    ]
    master = build_master_workspace_reply(partner=ctx["partner"], actor=ctx["owner"])
    assert [len(row) for row in master.reply_markup.inline_keyboard] == [2]

    # Without the app switched on, its button simply drops out of the row.
    update_mini_app_settings(actor=ctx["owner"], partner=ctx["partner"], client_app_enabled=False)
    client = build_profile_main_reply(partner=ctx["partner"], client_profile=ctx["client"])
    assert _layout(client.reply_markup)[0] == ["bk:cat:1"]

    update_bot_menus(actor=ctx["owner"], partner=ctx["partner"], client_items=[], master_items=[])
    client = build_profile_main_reply(partner=ctx["partner"], client_profile=ctx["client"])
    assert ["pf:future:1", "pf:history:1"] in _layout(client.reply_markup)
    assert len(_layout(client.reply_markup)) == len(DEFAULT_MENUS["client"]) - 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    "items",
    [
        [{"item": "teleport"}],
        [{"item": "book"}, {"item": "book"}],
        [{"item": "open_app"}],
        [{"item": "requests"}],
    ],
)
def test_menus_refuse_unknown_repeated_or_app_only_buttons(ctx, items):
    with pytest.raises(ValidationError):
        update_bot_menus(actor=ctx["owner"], partner=ctx["partner"], client_items=items)


@pytest.mark.django_db
def test_entry_point_switches_hide_each_app_button(ctx):
    request = _request(ctx)
    update_mini_app_settings(
        actor=ctx["owner"],
        partner=ctx["partner"],
        button_after_booking=False,
        button_on_master_requests=False,
    )
    booked = _booking_created_rows(
        partner=ctx["partner"],
        appointment_id=request.id,
        is_requested=True,
        language="uk",
    )
    assert not any(button.web_app for row in booked for button in row)
    markup = build_master_booking_request_reply(
        partner=ctx["partner"],
        appointment_id=request.id,
    ).reply_markup
    assert not any(button.web_app for row in markup.inline_keyboard for button in row)

    notification = ScheduledNotification.objects.create(
        partner=ctx["partner"],
        client_profile=ctx["client"],
        appointment=request,
        type=ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_CONFIRMED,
        due_at=timezone.now(),
        idempotency_key=f"options-test-{request.id}",
    )
    payload = _with_client_app_button(notification, _payload_for_notification(notification))
    assert payload.reply_markup.inline_keyboard[-1][0].web_app.url == (
        f"{APP_URL}740001/?start=a_{request.id.hex}"
    )
    update_mini_app_settings(
        actor=ctx["owner"],
        partner=ctx["partner"],
        button_on_client_notifications=False,
    )
    payload = _with_client_app_button(notification, _payload_for_notification(notification))
    assert payload.reply_markup is None


@pytest.mark.django_db
def test_chat_menu_button_follows_the_switch_and_its_label(ctx, menu_calls):
    update_mini_app_settings(actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=True)
    assert menu_calls == [(f"{APP_URL}740001/", "Застосунок")]
    stored = PartnerMiniAppSettings.objects.get(partner=ctx["partner"])
    assert stored.menu_button_error == ""
    assert stored.menu_button_synced_at is not None

    update_mini_app_settings(actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=True)
    assert len(menu_calls) == 1  # nothing changed, Telegram is not called again

    set_partner_template_override(
        actor=ctx["owner"],
        partner=ctx["partner"],
        key="profile.menu_button",
        language="uk",
        body="Онлайн-запис",
    )
    assert menu_calls[-1] == (f"{APP_URL}740001/", "Онлайн-запис")
    reset_partner_template_override(
        actor=ctx["owner"],
        partner=ctx["partner"],
        key="profile.menu_button",
        language="uk",
    )
    assert menu_calls[-1] == (f"{APP_URL}740001/", "Застосунок")

    update_mini_app_settings(actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=False)
    assert menu_calls[-1] == ("", "")


@pytest.mark.django_db
def test_a_refused_menu_button_is_recorded_and_retried(ctx, monkeypatch):
    from aiogram.exceptions import TelegramNetworkError
    from aiogram.methods import SetChatMenuButton

    async def failing(raw_token, *, url, text):
        raise TelegramNetworkError(method=SetChatMenuButton(), message="down")

    monkeypatch.setattr("apps.bot.telegram.set_menu_button", failing)
    saved = update_mini_app_settings(
        actor=ctx["owner"],
        partner=ctx["partner"],
        chat_menu_button=True,
    )
    assert saved.menu_button_error == "TelegramNetworkError"
    assert saved.client_app_enabled is True  # the settings themselves were saved

    calls = []

    async def working(raw_token, *, url, text):
        calls.append(url)

    monkeypatch.setattr("apps.bot.telegram.set_menu_button", working)
    saved = update_mini_app_settings(actor=ctx["owner"], partner=ctx["partner"])
    assert calls == [f"{APP_URL}740001/"]
    assert saved.menu_button_error == ""


@pytest.mark.django_db
def test_app_texts_are_checked_and_reach_the_app(client, ctx):
    with pytest.raises(ValidationError):
        update_mini_app_texts(
            actor=ctx["owner"],
            partner=ctx["partner"],
            language="uk",
            texts={"booking.slots": "{count} вікон о {time}"},
        )
    with pytest.raises(ValidationError):
        update_mini_app_texts(
            actor=ctx["owner"],
            partner=ctx["partner"],
            language="uk",
            texts={"no.such.key": "x"},
        )
    update_mini_app_texts(
        actor=ctx["owner"],
        partner=ctx["partner"],
        language="uk",
        texts={"home.book": "Обрати процедуру", "booking.slots": "{count} віконець"},
    )
    api = Api(client, _login(client, ctx, user_id=800001))
    me = api.get("/me").json()
    assert me["text_overrides"] == {
        "uk": {"home.book": "Обрати процедуру", "booking.slots": "{count} віконець"}
    }

    # Empty, or the built-in text again, removes the override.
    update_mini_app_texts(
        actor=ctx["owner"],
        partner=ctx["partner"],
        language="uk",
        texts={"home.book": "", "booking.slots": "{count} вільн."},
    )
    assert api.get("/me").json()["text_overrides"] == {}


@pytest.mark.django_db
def test_owner_edits_menus_options_and_texts_in_the_bot_workspace(client, ctx, menu_calls):
    client.force_login(ctx["owner"])
    base = reverse("bot:workspace")
    menu_url = f"{base}?{urlencode({'partner': ctx['partner'].id, 'tab': 'menu'})}"
    assert client.get(menu_url).status_code == 200
    form = {"action": "save_menus"}
    for order, code in enumerate(("contact_master", "book"), start=1):
        form[f"client__{code}__show"] = "on"
        form[f"client__{code}__order"] = str(order)
    form["client__book__inline"] = "on"
    form.update({"master__requests__show": "on", "master__requests__order": "1"})
    for code in ("open_app", "today", "tomorrow", "upcoming", "language"):
        form[f"master__{code}__order"] = "50"
    for code in (
        "open_app",
        "my_appointments",
        "history",
        "edit_profile",
        "marketing",
        "penalties",
        "language",
    ):
        form[f"client__{code}__order"] = "50"
    assert client.post(menu_url, form).status_code == 302
    stored = PartnerBotMenu.objects.get(partner=ctx["partner"])
    assert stored.client_items == [
        {"item": "contact_master", "inline": False},
        {"item": "book", "inline": True},
    ]
    assert stored.master_items == [{"item": "requests", "inline": False}]
    assert client.post(menu_url, {"action": "reset_menus"}).status_code == 302
    stored.refresh_from_db()
    assert (stored.client_items, stored.master_items) == ([], [])

    app_url = f"{base}?{urlencode({'partner': ctx['partner'].id, 'tab': 'mini_app'})}"
    page = client.get(app_url)
    assert 'name="chat_menu_button"' in page.content.decode()
    saved = client.post(
        app_url,
        {
            "action": "save_mini_app",
            "client_app_enabled": "on",
            "master_app_enabled": "on",
            "button_after_booking": "on",
            "chat_menu_button": "on",
        },
    )
    assert saved.status_code == 302
    options = PartnerMiniAppSettings.objects.get(partner=ctx["partner"])
    assert (options.button_on_client_notifications, options.chat_menu_button) == (False, True)
    assert menu_calls == [(f"{APP_URL}740001/", "Застосунок")]

    texts_url = f"{app_url}&{urlencode({'text_language': 'ru', 'text_group': 'home'})}"
    assert 'name="home.book"' in client.get(texts_url).content.decode()
    refused = client.post(
        texts_url,
        {"action": "save_mini_app_texts", "home.book": "Записаться {nope}"},
    )
    assert refused.status_code == 200
    assert (
        client.post(
            texts_url,
            {"action": "save_mini_app_texts", "home.book": "Выбрать услугу"},
        ).status_code
        == 302
    )
    options.refresh_from_db()
    assert options.text_overrides == {"ru": {"home.book": "Выбрать услугу"}}


@pytest.mark.django_db(transaction=True)
def test_start_in_the_bot_reads_settings_off_the_event_loop(ctx, monkeypatch):
    from apps.bot.routers import build_partner_router

    message = SimpleNamespace(
        from_user=SimpleNamespace(
            id=800001,
            username="",
            first_name="Lesia",
            last_name="",
            is_premium=False,
            language_code="uk",
        ),
        answer=AsyncMock(),
    )
    monkeypatch.setattr(
        "apps.bot.routers.handle_start_command",
        lambda **_kwargs: SimpleNamespace(
            text="Вітаємо",
            client_language="uk",
            master_contact_bound=False,
        ),
    )
    router = build_partner_router()
    start_handler = next(
        handler.callback
        for handler in router.message.handlers
        if handler.callback.__name__ == "start_handler"
    )
    asyncio.run(
        start_handler(
            message=message,
            command=SimpleNamespace(args=None),
            partner=ctx["partner"],
            state=SimpleNamespace(clear=AsyncMock()),
        )
    )
    markup = message.answer.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].web_app.url == f"{APP_URL}740001/"
