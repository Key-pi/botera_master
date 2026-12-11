"""App API foundation for the Telegram Mini App: initData login, sessions, roles, errors."""

import json
import time
from datetime import timedelta

import pytest
from django.core import signing
from django.utils import timezone

from apps.accounts.models import User
from apps.app_api.init_data import InitDataError, sign_init_data_for_tests, validate_init_data
from apps.app_api.sessions import SESSION_TTL, issue_session_token
from apps.bot.models import BotInstance
from apps.bot.services import (
    bind_master_contact_from_start_payload,
    create_master_contact_link,
    set_bot_token,
    update_mini_app_settings,
)
from apps.clients.models import ClientProfile
from apps.clients.services import upsert_telegram_identity
from apps.partners.models import Partner
from apps.partners.services import create_partner_with_owner

TOKEN_A = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
TOKEN_B = "987654321:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghj"
BOT_A = 123456789
BOT_B = 987654321
LOGIN_URL = "/api/app/v1/auth/telegram"
ME_URL = "/api/app/v1/me"


def _partner(name: str, *, token: str, bot_id: int):
    superuser = User.objects.filter(is_superuser=True).first() or User.objects.create_superuser(
        username="app-api-root",
        password="secret",
    )
    created = create_partner_with_owner(
        actor=superuser,
        partner_name=name,
        owner_username=f"{name.lower().replace(' ', '-')}-owner",
        owner_password="secret",
    )
    bot = set_bot_token(actor=created.owner, partner=created.partner, raw_token=token)
    BotInstance.objects.filter(id=bot.id).update(
        status=BotInstance.Status.ACTIVE,
        telegram_bot_id=bot_id,
        telegram_username=f"bot{bot_id}",
    )
    Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.ACTIVE)
    created.partner.refresh_from_db()
    update_mini_app_settings(
        actor=created.owner,
        partner=created.partner,
        client_app_enabled=True,
        master_app_enabled=True,
    )
    return created


def _init_data(*, token: str, user_id: int = 551001, auth_date=None, **extra) -> str:
    fields = {
        "auth_date": str(int((auth_date or timezone.now()).timestamp())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(
            {"id": user_id, "first_name": "Marta", "language_code": "uk"},
            separators=(",", ":"),
        ),
        **extra,
    }
    return sign_init_data_for_tests(fields, bot_token=token)


def _login(client, *, bot_id=BOT_A, init_data):
    return client.post(
        LOGIN_URL,
        data=json.dumps({"bot_id": bot_id, "init_data": init_data}),
        content_type="application/json",
    )


@pytest.fixture(autouse=True)
def token_keys(settings):
    from cryptography.fernet import Fernet

    settings.BOT_TOKEN_ENCRYPTION_KEYS = {"main": Fernet.generate_key().decode("utf-8")}
    settings.BOT_TOKEN_CURRENT_KEY_ID = "main"
    settings.TOKEN_FINGERPRINT_KEY = "app-api-fingerprint-secret"


@pytest.fixture
def partner_a():
    return _partner("Api Partner A", token=TOKEN_A, bot_id=BOT_A)


def test_init_data_is_accepted_only_with_the_right_token_fresh_and_unchanged():
    data = _init_data(token=TOKEN_A)
    assert validate_init_data(data, bot_token=TOKEN_A).telegram_user_id == 551001

    with pytest.raises(InitDataError):
        validate_init_data(data, bot_token=TOKEN_B)
    with pytest.raises(InitDataError):
        validate_init_data(data.replace("Marta", "Mallory"), bot_token=TOKEN_A)
    with pytest.raises(InitDataError):
        validate_init_data(
            _init_data(token=TOKEN_A, auth_date=timezone.now() - timedelta(minutes=11)),
            bot_token=TOKEN_A,
        )
    with pytest.raises(InitDataError):
        validate_init_data(data.split("&hash=")[0], bot_token=TOKEN_A)
    with pytest.raises(InitDataError):
        validate_init_data(f"{data}&user=%7B%22id%22%3A1%7D", bot_token=TOKEN_A)
    with pytest.raises(InitDataError):
        validate_init_data("x" * 5000, bot_token=TOKEN_A)


@pytest.mark.django_db
def test_client_logs_in_from_the_partner_bot_and_reads_me(client, partner_a):
    response = _login(client, init_data=_init_data(token=TOKEN_A))

    assert response.status_code == 200
    body = response.json()
    assert body["roles"] == ["client"]
    assert body["partner"]["name"] == "Api Partner A"
    assert body["client"]["display_name"] == "Marta"
    assert body["expires_in"] == int(SESSION_TTL.total_seconds())
    assert ClientProfile.objects.filter(
        partner=partner_a.partner,
        telegram_identity__telegram_user_id=551001,
    ).exists()

    me = client.get(ME_URL, HTTP_AUTHORIZATION=f"Bearer {body['token']}")
    assert me.status_code == 200
    assert me.json()["roles"] == ["client"]
    assert me.json()["client"]["language"] == "uk"


@pytest.mark.django_db
def test_init_data_signed_by_another_partners_bot_is_refused(client, partner_a):
    _partner("Api Partner B", token=TOKEN_B, bot_id=BOT_B)

    # Signed by bot B, but presented as bot A: no session, no client profile.
    response = _login(client, bot_id=BOT_A, init_data=_init_data(token=TOKEN_B))

    assert response.status_code == 401
    assert response.json()["code"] == "init_data_invalid"
    assert not ClientProfile.objects.filter(partner=partner_a.partner).exists()


@pytest.mark.django_db
def test_paused_partner_bot_does_not_start_or_keep_sessions(client, partner_a):
    token = _login(client, init_data=_init_data(token=TOKEN_A)).json()["token"]
    BotInstance.objects.filter(partner=partner_a.partner).update(status=BotInstance.Status.PAUSED)

    me = client.get(ME_URL, HTTP_AUTHORIZATION=f"Bearer {token}")
    login = _login(client, init_data=_init_data(token=TOKEN_A, user_id=551002))

    assert me.status_code == 403
    assert me.json()["code"] == "partner_unavailable"
    assert login.status_code == 403
    assert login.json()["code"] == "partner_unavailable"


@pytest.mark.django_db
def test_bad_expired_or_replaced_bot_tokens_end_the_session(client, partner_a, monkeypatch):
    upsert_telegram_identity(telegram_user_id=551001, first_name="Marta")
    assert client.get(ME_URL).status_code == 401
    assert client.get(ME_URL, HTTP_AUTHORIZATION="Bearer nonsense").json()["code"] == (
        "not_authenticated"
    )

    real_time = time.time
    monkeypatch.setattr(signing.time, "time", lambda: real_time() - SESSION_TTL.total_seconds() - 5)
    expired = issue_session_token(
        bot_instance=BotInstance.objects.get(partner=partner_a.partner),
        telegram_user_id=551001,
    )
    monkeypatch.setattr(signing.time, "time", real_time)
    assert client.get(ME_URL, HTTP_AUTHORIZATION=f"Bearer {expired}").status_code == 401

    fresh = issue_session_token(
        bot_instance=BotInstance.objects.get(partner=partner_a.partner),
        telegram_user_id=551001,
    )
    assert client.get(ME_URL, HTTP_AUTHORIZATION=f"Bearer {fresh}").status_code == 200
    # The partner connected another bot: sessions from the old bot stop working.
    BotInstance.objects.filter(partner=partner_a.partner).update(telegram_bot_id=BOT_B)
    assert client.get(ME_URL, HTTP_AUTHORIZATION=f"Bearer {fresh}").status_code == 401


@pytest.mark.django_db
def test_linked_master_gets_the_master_role_without_a_client_profile(client, partner_a):
    identity = upsert_telegram_identity(telegram_user_id=551077, first_name="Owner")
    link = create_master_contact_link(actor=partner_a.owner, partner=partner_a.partner)
    bind_master_contact_from_start_payload(
        partner=partner_a.partner,
        start_payload=link.start_payload,
        telegram_identity=identity,
    )

    response = _login(client, init_data=_init_data(token=TOKEN_A, user_id=551077))

    assert response.status_code == 200
    assert response.json()["roles"] == ["master"]
    assert response.json()["client"] is None
    assert not ClientProfile.objects.filter(telegram_identity=identity).exists()


@pytest.mark.django_db
def test_role_checks_refuse_the_other_role(partner_a):
    from apps.app_api.actors import client_profile, master_user
    from apps.app_api.errors import AppApiError
    from apps.app_api.sessions import load_session

    upsert_telegram_identity(telegram_user_id=551099, first_name="Nobody")
    session = load_session(
        issue_session_token(
            bot_instance=BotInstance.objects.get(partner=partner_a.partner),
            telegram_user_id=551099,
        )
    )

    with pytest.raises(AppApiError) as not_client:
        client_profile(session)
    with pytest.raises(AppApiError) as not_master:
        master_user(session)
    assert (not_client.value.status, not_client.value.code) == (403, "not_a_client")
    assert (not_master.value.status, not_master.value.code) == (403, "not_a_master")


@pytest.mark.django_db
def test_invalid_request_body_uses_the_common_error_shape(client, partner_a):
    response = client.post(LOGIN_URL, data="{}", content_type="application/json")

    assert response.status_code == 400
    assert response.json()["code"] == "invalid_request"
    assert set(response.json()) == {"code", "message", "fields"}


def test_openapi_schema_lists_the_login_and_me_operations():
    from apps.app_api.api import openapi_schema

    schema = openapi_schema()

    assert "/api/app/v1/auth/telegram" in schema["paths"]
    assert "/api/app/v1/me" in schema["paths"]
    assert schema["components"]["securitySchemes"]


@pytest.mark.django_db
def test_a_new_token_for_the_same_bot_ends_old_sessions(client, partner_a):
    token = _login(client, init_data=_init_data(token=TOKEN_A)).json()["token"]
    rotated = "123456789:ZYXWVUTSRQPONMLKJIHGFEDCBAzyxwvutsr"
    set_bot_token(actor=partner_a.owner, partner=partner_a.partner, raw_token=rotated)
    # The connection check writes the same Telegram bot id back and the bot is relaunched.
    BotInstance.objects.filter(partner=partner_a.partner).update(
        status=BotInstance.Status.ACTIVE,
        telegram_bot_id=BOT_A,
    )

    assert client.get(ME_URL, HTTP_AUTHORIZATION=f"Bearer {token}").status_code == 401
    relogin = _login(client, init_data=_init_data(token=rotated))
    assert relogin.status_code == 200
    assert _login(client, init_data=_init_data(token=TOKEN_A)).status_code == 401


@pytest.mark.django_db
def test_mini_app_login_clears_unreachable_only_when_the_bot_may_write(client, partner_a):
    _login(client, init_data=_init_data(token=TOKEN_A, user_id=551033))
    profile = ClientProfile.objects.get(telegram_identity__telegram_user_id=551033)
    ClientProfile.objects.filter(id=profile.id).update(bot_unreachable=True)

    def init_data(allows_write: bool) -> str:
        user = {"id": 551033, "first_name": "Marta", "allows_write_to_pm": allows_write}
        fields = {
            "auth_date": str(int(timezone.now().timestamp())),
            "user": json.dumps(user, separators=(",", ":")),
        }
        return sign_init_data_for_tests(fields, bot_token=TOKEN_A)

    assert _login(client, init_data=init_data(False)).status_code == 200
    profile.refresh_from_db()
    assert profile.bot_unreachable is True
    assert _login(client, init_data=init_data(True)).status_code == 200
    profile.refresh_from_db()
    assert profile.bot_unreachable is False
