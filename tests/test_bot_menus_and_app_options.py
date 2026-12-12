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
    update_mini_app_look,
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


@pytest.fixture
def run_on_commit(django_capture_on_commit_callbacks):
    """Run each service call's after-commit work, as a committed request would."""

    def run(call, *args, **kwargs):
        with django_capture_on_commit_callbacks(execute=True):
            result = call(*args, **kwargs)
        return result

    return run


@pytest.mark.django_db
def test_chat_menu_button_follows_the_switch_and_its_label(ctx, menu_calls, run_on_commit):
    run_on_commit(
        update_mini_app_settings, actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=True
    )
    assert menu_calls == [(f"{APP_URL}740001/", "Застосунок")]
    stored = PartnerMiniAppSettings.objects.get(partner=ctx["partner"])
    assert stored.menu_button_error == ""
    assert stored.menu_button_synced_at is not None

    run_on_commit(
        update_mini_app_settings, actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=True
    )
    assert len(menu_calls) == 1  # nothing changed, Telegram is not called again

    run_on_commit(
        set_partner_template_override,
        actor=ctx["owner"],
        partner=ctx["partner"],
        key="profile.menu_button",
        language="uk",
        body="Онлайн-запис",
    )
    assert menu_calls[-1] == (f"{APP_URL}740001/", "Онлайн-запис")
    run_on_commit(
        reset_partner_template_override,
        actor=ctx["owner"],
        partner=ctx["partner"],
        key="profile.menu_button",
        language="uk",
    )
    assert menu_calls[-1] == (f"{APP_URL}740001/", "Застосунок")

    run_on_commit(
        update_mini_app_settings, actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=False
    )
    assert menu_calls[-1] == ("", "")


@pytest.mark.django_db
def test_a_refused_menu_button_is_recorded_and_retried(ctx, monkeypatch, run_on_commit):
    from aiogram.exceptions import TelegramNetworkError
    from aiogram.methods import SetChatMenuButton

    async def failing(raw_token, *, url, text):
        raise TelegramNetworkError(method=SetChatMenuButton(), message="down")

    monkeypatch.setattr("apps.bot.telegram.set_menu_button", failing)
    saved = run_on_commit(
        update_mini_app_settings,
        actor=ctx["owner"],
        partner=ctx["partner"],
        chat_menu_button=True,
    )
    saved.refresh_from_db()
    assert saved.menu_button_error == "TelegramNetworkError"
    assert saved.client_app_enabled is True  # the settings themselves were saved

    calls = []

    async def working(raw_token, *, url, text):
        calls.append(url)

    monkeypatch.setattr("apps.bot.telegram.set_menu_button", working)
    saved = run_on_commit(update_mini_app_settings, actor=ctx["owner"], partner=ctx["partner"])
    saved.refresh_from_db()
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
def test_owner_edits_menus_options_and_texts_in_the_bot_workspace(
    client, ctx, menu_calls, django_capture_on_commit_callbacks
):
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
    # Hiding every button is refused: an empty menu would quietly mean the built-in one.
    emptied = {key: value for key, value in form.items() if not key.endswith("__show")}
    assert client.post(menu_url, emptied).status_code == 200
    stored.refresh_from_db()
    assert stored.master_items == [{"item": "requests", "inline": False}]
    assert client.post(menu_url, {"action": "reset_menus"}).status_code == 302
    stored.refresh_from_db()
    assert (stored.client_items, stored.master_items) == ([], [])

    app_url = f"{base}?{urlencode({'partner': ctx['partner'].id, 'tab': 'mini_app'})}"
    page = client.get(app_url)
    assert 'name="chat_menu_button"' in page.content.decode()
    with django_capture_on_commit_callbacks(execute=True):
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
            team_member_id="",
            team_invite_failed=False,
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


@pytest.mark.django_db(transaction=True)
def test_the_menu_button_waits_for_the_callers_transaction(ctx, monkeypatch):
    from django.db import transaction

    seen = []

    def recording_sync(*, partner, force=False):
        seen.append(transaction.get_connection().in_atomic_block)

    monkeypatch.setattr("apps.bot.services.sync_bot_menu_button", recording_sync)
    # The Django admin wraps every save in a transaction it owns.
    with transaction.atomic():
        set_partner_template_override(
            actor=ctx["owner"],
            partner=ctx["partner"],
            key="profile.menu_button",
            language="uk",
            body="Онлайн-запис",
        )
        assert seen == []
    assert seen == [False]


@pytest.mark.django_db
def test_chat_menu_button_needs_the_client_app(ctx, menu_calls, run_on_commit):
    from apps.bot.selectors import chat_menu_button_url

    run_on_commit(
        update_mini_app_settings, actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=True
    )
    assert menu_calls == [(f"{APP_URL}740001/", "Застосунок")]

    # Only the master's app left on: every client would see a button that refuses them.
    run_on_commit(
        update_mini_app_settings,
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_app_enabled=False,
        master_app_enabled=True,
    )
    assert chat_menu_button_url(ctx["partner"]) == ""
    assert menu_calls[-1] == ("", "")


@pytest.mark.django_db
def test_sync_command_brings_stale_menu_buttons_in_line(ctx, menu_calls, run_on_commit, settings):
    from django.core.management import call_command

    run_on_commit(
        update_mini_app_settings, actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=True
    )
    settings.MINI_APP_URL = "https://new.example.test/app/"
    call_command("sync_bot_menu_buttons")
    assert menu_calls[-1] == ("https://new.example.test/app/740001/", "Застосунок")
    call_command("sync_bot_menu_buttons")
    assert len(menu_calls) == 2  # in line already: Telegram is not called again


@pytest.mark.django_db
def test_another_partners_owner_cannot_change_menus_options_or_texts(client, ctx):
    from django.core.exceptions import PermissionDenied

    other = _partner("Other Options Partner", bot_id=740002)
    for call, kwargs in (
        (update_bot_menus, {"client_items": [{"item": "book", "inline": False}]}),
        (update_mini_app_settings, {"chat_menu_button": True}),
        (update_mini_app_texts, {"language": "uk", "texts": {"home.book": "Чуже"}}),
    ):
        with pytest.raises(PermissionDenied):
            call(actor=other["owner"], partner=ctx["partner"], **kwargs)

    client.force_login(other["owner"])
    url = f"{reverse('bot:workspace')}?{urlencode({'partner': ctx['partner'].id, 'tab': 'menu'})}"
    client.post(
        url, {"action": "save_menus", "client__book__show": "on", "client__book__order": "1"}
    )
    client.post(
        url.replace("tab=menu", "tab=mini_app"),
        {"action": "save_mini_app", "chat_menu_button": "on"},
    )
    assert not PartnerBotMenu.objects.filter(partner=ctx["partner"]).exists()
    assert PartnerMiniAppSettings.objects.get(partner=ctx["partner"]).chat_menu_button is False


@pytest.mark.django_db
def test_popup_texts_stay_within_telegrams_limit(ctx):
    def save(key, text):
        update_mini_app_texts(
            actor=ctx["owner"], partner=ctx["partner"], language="uk", texts={key: text}
        )

    for key in ("cancel.confirm", "mcard.ask.completed", "schedule.ask.deleteWindow"):
        with pytest.raises(ValidationError):
            save(key, "Ж" * 201)
        save(key, "Ж" * 200)
    save("home.noUpcoming", "Ж" * 400)  # texts on screens keep the longer limit


@pytest.mark.django_db
def test_menu_button_labels_are_partner_content(ctx):
    set_partner_template_override(
        actor=ctx["owner"],
        partner=ctx["partner"],
        key="menu.client.book",
        language=ctx["client"].language,
        body="Обрати час",
    )
    set_partner_template_override(
        actor=ctx["owner"],
        partner=ctx["partner"],
        key="menu.master.requests",
        language=ctx["partner"].default_language,
        body="Нові заявки",
    )
    client = build_profile_main_reply(partner=ctx["partner"], client_profile=ctx["client"])
    client_labels = [button.text for row in client.reply_markup.inline_keyboard for button in row]
    assert "Обрати час" in client_labels
    master = build_master_workspace_reply(partner=ctx["partner"], actor=ctx["owner"])
    master_labels = [button.text for row in master.reply_markup.inline_keyboard for button in row]
    assert "Нові заявки (0)" in master_labels


@pytest.mark.django_db
def test_no_app_button_on_notifications_before_the_bot_is_known(ctx):
    from apps.bot.models import BotInstance

    request = _request(ctx)
    BotInstance.objects.filter(partner=ctx["partner"]).update(telegram_bot_id=None)
    notification = ScheduledNotification.objects.create(
        partner=ctx["partner"],
        client_profile=ctx["client"],
        appointment=request,
        type=ScheduledNotification.Type.CLIENT_BOOKING_REQUEST_CONFIRMED,
        due_at=timezone.now(),
        idempotency_key=f"options-no-bot-id-{request.id}",
    )
    payload = _with_client_app_button(notification, _payload_for_notification(notification))
    assert payload.reply_markup is None


@pytest.mark.django_db
def test_partner_colors_are_checked_and_reach_the_app(client, ctx):
    from django.core.exceptions import PermissionDenied

    from apps.audit.models import AuditEvent

    for bad in ("red", "#12345", "#12345g"):
        with pytest.raises(ValidationError):
            update_mini_app_look(
                actor=ctx["owner"], partner=ctx["partner"], accent_color=bad, tint_background=False
            )
    other = _partner("Other Colors Partner", bot_id=740003)
    with pytest.raises(PermissionDenied):
        update_mini_app_look(
            actor=other["owner"],
            partner=ctx["partner"],
            accent_color="#000000",
            tint_background=False,
        )

    saved = update_mini_app_look(
        actor=ctx["owner"], partner=ctx["partner"], accent_color=" #7B3FE4 ", tint_background=True
    )
    assert (saved.accent_color, saved.tint_background) == ("#7b3fe4", True)
    assert AuditEvent.objects.filter(
        partner=ctx["partner"], event_type="bot.mini_app_look_updated"
    ).exists()
    api = Api(client, _login(client, ctx, user_id=800001))
    me = api.get("/me").json()
    assert (me["accent_color"], me["tint_background"]) == ("#7b3fe4", True)

    # Without its own color the app follows the Telegram theme, and there is nothing to tint.
    saved = update_mini_app_look(
        actor=ctx["owner"], partner=ctx["partner"], accent_color="", tint_background=True
    )
    assert (saved.accent_color, saved.tint_background) == ("", False)


@pytest.mark.django_db
def test_owner_sets_the_app_colors_in_the_bot_workspace(client, ctx):
    client.force_login(ctx["owner"])
    url = (
        f"{reverse('bot:workspace')}?{urlencode({'partner': ctx['partner'].id, 'tab': 'mini_app'})}"
    )
    page = client.get(url).content.decode()
    assert 'name="accent_color"' in page and 'type="color"' in page
    form = {
        "action": "save_mini_app_look",
        "use_accent_color": "on",
        "accent_color": "#0a7d5a",
        "tint_background": "on",
    }
    assert client.post(url, form).status_code == 302
    stored = PartnerMiniAppSettings.objects.get(partner=ctx["partner"])
    assert (stored.accent_color, stored.tint_background) == ("#0a7d5a", True)
    # Unticking "own color" goes back to the Telegram theme (the picker always sends a value).
    assert client.post(url, {**form, "use_accent_color": ""}).status_code == 302
    stored.refresh_from_db()
    assert (stored.accent_color, stored.tint_background) == ("", False)


@pytest.mark.django_db
def test_a_language_change_relabels_the_chat_menu_button(
    client, ctx, menu_calls, run_on_commit, django_capture_on_commit_callbacks
):
    run_on_commit(
        update_mini_app_settings, actor=ctx["owner"], partner=ctx["partner"], chat_menu_button=True
    )
    assert menu_calls == [(f"{APP_URL}740001/", "Застосунок")]
    client.force_login(ctx["owner"])
    url = (
        f"{reverse('bot:workspace')}?{urlencode({'partner': ctx['partner'].id, 'tab': 'settings'})}"
    )
    with django_capture_on_commit_callbacks(execute=True):
        saved = client.post(
            url,
            {
                "action": "save_partner_settings",
                "timezone": ctx["partner"].timezone,
                "default_language": "en",
            },
        )
    assert saved.status_code == 302
    assert menu_calls[-1] == (f"{APP_URL}740001/", "App")


@pytest.mark.django_db
def test_sync_command_keeps_going_past_a_broken_partner_and_keeps_to_its_budget(
    ctx, menu_calls, run_on_commit, monkeypatch
):
    from io import StringIO

    from django.core.management import call_command

    other = _partner("Second Menu Partner", bot_id=740004)
    for context in (ctx, other):
        run_on_commit(
            update_mini_app_settings,
            actor=context["owner"],
            partner=context["partner"],
            chat_menu_button=True,
        )
    PartnerMiniAppSettings.objects.update(menu_button_error="TelegramNetworkError")

    from apps.bot import services as bot_services

    real_sync = bot_services.sync_bot_menu_button
    synced = []

    def flaky_sync(*, partner, force=False):
        if partner.pk == ctx["partner"].pk:
            raise RuntimeError("boom")
        synced.append(partner.pk)
        return real_sync(partner=partner, force=force)

    monkeypatch.setattr(
        "apps.bot.management.commands.sync_bot_menu_buttons.sync_bot_menu_button", flaky_sync
    )
    out, err = StringIO(), StringIO()
    call_command("sync_bot_menu_buttons", stdout=out, stderr=err)
    assert synced == [other["partner"].pk]
    assert "RuntimeError" in err.getvalue()
    assert "checked: 2, not set: 1, left for later: 0" in out.getvalue()

    out = StringIO()
    call_command("sync_bot_menu_buttons", "--budget-seconds", "-1", stdout=out)
    assert "checked: 0, not set: 0, left for later: 2" in out.getvalue()


@pytest.mark.django_db
def test_a_menu_with_only_the_app_button_is_refused(client, ctx):
    client.force_login(ctx["owner"])
    url = f"{reverse('bot:workspace')}?{urlencode({'partner': ctx['partner'].id, 'tab': 'menu'})}"
    form = {"action": "save_menus", "master__requests__show": "on", "master__requests__order": "1"}
    form.update({"client__open_app__show": "on", "client__open_app__order": "1"})
    for menu, codes in (
        (
            "client",
            (
                "book",
                "my_appointments",
                "history",
                "edit_profile",
                "contact_master",
                "marketing",
                "penalties",
                "language",
            ),
        ),
        ("master", ("open_app", "today", "tomorrow", "upcoming", "language")),
    ):
        for code in codes:
            form[f"{menu}__{code}__order"] = "50"
    assert client.post(url, form).status_code == 200
    assert not PartnerBotMenu.objects.filter(partner=ctx["partner"]).exists()
