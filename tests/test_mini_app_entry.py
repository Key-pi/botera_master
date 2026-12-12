"""Mini App switches per partner: admin tab, bot buttons, and the App API (phase 5)."""

import json
from datetime import datetime, time
from urllib.parse import urlencode

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.appointments.services import AppointmentServiceItemInput, create_requested_appointment
from apps.audit.models import AuditEvent
from apps.bot.booking import _booking_created_rows
from apps.bot.master import build_master_booking_request_reply
from apps.bot.master_workspace import build_master_workspace_reply
from apps.bot.models import PartnerMiniAppSettings
from apps.bot.profile import build_profile_main_reply
from apps.bot.selectors import mini_app_settings_for_partner
from apps.bot.services import set_partner_template_override, update_mini_app_settings
from apps.clients.models import ClientProfile
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from tests.app_api_support import API, _login, _partner, token_keys  # noqa: F401

APP_URL = "https://master.example.test/app/"


@pytest.fixture
def ctx(settings):
    settings.MINI_APP_URL = APP_URL
    context = _partner("Entry Partner", bot_id=730001)
    update_mini_app_settings(
        actor=context["owner"],
        partner=context["partner"],
        client_app_enabled=False,
        master_app_enabled=False,
    )
    identity = upsert_telegram_identity(telegram_user_id=790001, first_name="Nadia")
    context["client"] = resolve_client_profile_for_telegram_identity(
        partner=context["partner"],
        telegram_identity=identity,
    )
    return context


def _switch(ctx, *, client: bool, master: bool) -> None:
    update_mini_app_settings(
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_app_enabled=client,
        master_app_enabled=master,
    )


def _web_apps(markup) -> list[tuple[str, str]]:
    return [
        (button.text, button.web_app.url)
        for row in markup.inline_keyboard
        for button in row
        if button.web_app is not None
    ]


def _request(ctx):
    start = datetime.combine(ctx["tomorrow"], time(11, 0), tzinfo=ctx["zone"])
    return create_requested_appointment(
        actor=None,
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=ctx["client"],
        start_at=start,
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )


def _screens(ctx):
    request = _request(ctx)
    return {
        "client_menu": build_profile_main_reply(
            partner=ctx["partner"],
            client_profile=ctx["client"],
        ).reply_markup,
        "client_booked": type(
            "Markup",
            (),
            {
                "inline_keyboard": _booking_created_rows(
                    partner=ctx["partner"],
                    appointment_id=request.id,
                    is_requested=True,
                    language="uk",
                )
            },
        ),
        "master_home": build_master_workspace_reply(
            partner=ctx["partner"],
            actor=ctx["owner"],
        ).reply_markup,
        "master_request": build_master_booking_request_reply(
            partner=ctx["partner"],
            appointment_id=request.id,
        ).reply_markup,
        "request": request,
    }


@pytest.mark.django_db
def test_bot_buttons_follow_each_switch(ctx):
    screens = _screens(ctx)
    for name in ("client_menu", "client_booked", "master_home", "master_request"):
        assert _web_apps(screens[name]) == [], name

    _switch(ctx, client=True, master=False)
    screens = _screens(ctx)
    base = f"{APP_URL}730001/"
    assert _web_apps(screens["client_menu"]) == [("Відкрити застосунок", base)]
    assert _web_apps(screens["client_booked"]) == [
        ("Відкрити застосунок", f"{base}?start=a_{screens['request'].id.hex}")
    ]
    assert _web_apps(screens["master_home"]) == []
    assert _web_apps(screens["master_request"]) == []

    _switch(ctx, client=False, master=True)
    screens = _screens(ctx)
    assert _web_apps(screens["client_menu"]) == []
    assert _web_apps(screens["master_home"]) == [("Відкрити в застосунку", f"{base}?start=cal")]
    assert _web_apps(screens["master_request"]) == [
        ("Відкрити в застосунку", f"{base}?start=m_{screens['request'].id.hex}")
    ]


@pytest.mark.django_db
def test_no_buttons_without_the_platform_address_and_labels_are_editable(ctx, settings):
    _switch(ctx, client=True, master=True)
    set_partner_template_override(
        actor=ctx["owner"],
        partner=ctx["partner"],
        key="profile.open_app",
        language="uk",
        body="Записатися онлайн",
    )
    menu = build_profile_main_reply(partner=ctx["partner"], client_profile=ctx["client"])
    assert _web_apps(menu.reply_markup)[0][0] == "Записатися онлайн"

    settings.MINI_APP_URL = ""
    screens = _screens(ctx)
    for name in ("client_menu", "client_booked", "master_home", "master_request"):
        assert _web_apps(screens[name]) == [], name


def _init_data_login(client, ctx, *, user_id: int):
    from apps.app_api.init_data import sign_init_data_for_tests

    fields = {
        "auth_date": str(int(timezone.now().timestamp())),
        "user": json.dumps({"id": user_id, "first_name": "Ola"}, separators=(",", ":")),
    }
    return client.post(
        f"{API}/auth/telegram",
        data=json.dumps(
            {
                "bot_id": ctx["bot_id"],
                "init_data": sign_init_data_for_tests(fields, bot_token=ctx["token"]),
            }
        ),
        content_type="application/json",
    )


@pytest.mark.django_db
def test_app_api_refuses_a_switched_off_audience(client, ctx):
    refused = _init_data_login(client, ctx, user_id=790050)
    assert (refused.status_code, refused.json()["code"]) == (403, "mini_app_disabled")
    # Nobody became a client of the partner through a switched-off app.
    assert not ClientProfile.objects.filter(
        partner=ctx["partner"],
        telegram_identity__telegram_user_id=790050,
    ).exists()

    _switch(ctx, client=True, master=False)
    token = _login(client, ctx, user_id=790001)
    headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
    assert client.get(f"{API}/client/catalog", **headers).status_code == 200

    _switch(ctx, client=False, master=False)
    response = client.get(f"{API}/client/catalog", **headers)
    assert (response.status_code, response.json()["code"]) == (403, "mini_app_disabled")


@pytest.mark.django_db
def test_owner_switches_the_app_in_the_bot_workspace(client, ctx):
    client.force_login(ctx["owner"])
    url = (
        f"{reverse('bot:workspace')}?{urlencode({'partner': ctx['partner'].id, 'tab': 'mini_app'})}"
    )

    page = client.get(url)
    assert page.status_code == 200
    assert 'name="client_app_enabled"' in page.content.decode()

    saved = client.post(url, {"action": "save_mini_app", "master_app_enabled": "on"})
    assert saved.status_code == 302
    stored = mini_app_settings_for_partner(ctx["partner"])
    assert (stored.client_app_enabled, stored.master_app_enabled) == (False, True)
    assert AuditEvent.objects.filter(
        partner=ctx["partner"],
        event_type="bot.mini_app_settings_updated",
    ).exists()
    assert PartnerMiniAppSettings.objects.filter(partner=ctx["partner"]).count() == 1


@pytest.mark.django_db
def test_switches_are_off_for_a_new_partner_and_reading_them_writes_nothing(ctx):
    other = _partner("Entry Partner Two", bot_id=730002)
    PartnerMiniAppSettings.objects.filter(partner=other["partner"]).delete()

    stored = mini_app_settings_for_partner(other["partner"])

    assert (stored.client_app_enabled, stored.master_app_enabled) == (False, False)
    assert not PartnerMiniAppSettings.objects.filter(partner=other["partner"]).exists()
