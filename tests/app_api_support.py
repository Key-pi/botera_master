"""Shared fixtures for the App API tests: a ready partner, Mini App login, a JSON client."""

import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.app_api.init_data import sign_init_data_for_tests
from apps.bot.models import BotInstance
from apps.bot.services import set_bot_token, update_mini_app_settings
from apps.catalog.services import create_service, create_service_category
from apps.partners.models import Partner
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import BookingResource
from apps.schedule.services import create_availability_window, update_schedule_settings

API = "/api/app/v1"


@pytest.fixture(autouse=True)
def token_keys(settings):
    from cryptography.fernet import Fernet

    settings.BOT_TOKEN_ENCRYPTION_KEYS = {"main": Fernet.generate_key().decode("utf-8")}
    settings.BOT_TOKEN_CURRENT_KEY_ID = "main"
    settings.TOKEN_FINGERPRINT_KEY = "app-api-fingerprint-secret"


def _partner(name: str, *, bot_id: int):
    superuser = User.objects.filter(is_superuser=True).first() or User.objects.create_superuser(
        username="app-client-root",
        password="secret",
    )
    created = create_partner_with_owner(
        actor=superuser,
        partner_name=name,
        owner_username=f"{name.lower().replace(' ', '-')}-owner",
        owner_password="secret",
    )
    token = f"{bot_id}:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
    bot = set_bot_token(actor=created.owner, partner=created.partner, raw_token=token)
    BotInstance.objects.filter(id=bot.id).update(
        status=BotInstance.Status.ACTIVE,
        telegram_bot_id=bot_id,
        telegram_username=f"bot{bot_id}",
        last_checked_at=timezone.now(),
    )
    Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.ACTIVE)
    created.partner.refresh_from_db()
    update_mini_app_settings(
        actor=created.owner,
        partner=created.partner,
        client_app_enabled=True,
        master_app_enabled=True,
    )
    category = create_service_category(actor=created.owner, partner=created.partner, name="Hair")
    service = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Cut",
        price_amount=40_000,
        duration_minutes=60,
    )
    update_schedule_settings(
        actor=created.owner,
        partner=created.partner,
        confirmation_mode="auto",
    )
    resource = BookingResource.objects.get(partner=created.partner, is_default=True)
    zone = ZoneInfo(created.partner.timezone)
    tomorrow = timezone.localtime(timezone.now(), zone).date() + timedelta(days=1)
    for offset in range(0, 5):
        day = tomorrow + timedelta(days=offset)
        create_availability_window(
            actor=created.owner,
            partner=created.partner,
            booking_resource=resource,
            start_at=datetime.combine(day, time(10, 0), tzinfo=zone),
            end_at=datetime.combine(day, time(14, 0), tzinfo=zone),
        )
    return {
        "partner": created.partner,
        "owner": created.owner,
        "token": token,
        "bot_id": bot_id,
        "service": service,
        "resource": resource,
        "tomorrow": tomorrow,
        "zone": zone,
    }


def _login(client, context, *, user_id: int) -> str:
    fields = {
        "auth_date": str(int(timezone.now().timestamp())),
        "user": json.dumps(
            {"id": user_id, "first_name": "Olena", "allows_write_to_pm": True},
            separators=(",", ":"),
        ),
    }
    response = client.post(
        f"{API}/auth/telegram",
        data=json.dumps(
            {
                "bot_id": context["bot_id"],
                "init_data": sign_init_data_for_tests(fields, bot_token=context["token"]),
            }
        ),
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    return response.json()["token"]


class Api:
    def __init__(self, client, token):
        self.client = client
        self.headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def get(self, path, **params):
        return self.client.get(f"{API}{path}", data=params, **self.headers)

    def post(self, path, body=None, *, key=None):
        extra = dict(self.headers)
        if key:
            extra["HTTP_IDEMPOTENCY_KEY"] = key
        return self.client.post(
            f"{API}{path}",
            data=json.dumps(body or {}),
            content_type="application/json",
            **extra,
        )

    def patch(self, path, body):
        return self.client.patch(
            f"{API}{path}",
            data=json.dumps(body),
            content_type="application/json",
            **self.headers,
        )

    def put(self, path, body):
        return self.client.put(
            f"{API}{path}",
            data=json.dumps(body),
            content_type="application/json",
            **self.headers,
        )

    def delete(self, path):
        return self.client.delete(f"{API}{path}", **self.headers)


def login_master(client, context, *, user_id: int) -> "Api":
    """Bind ``user_id`` as the partner's master contact and sign in as them."""

    from apps.bot.services import (
        bind_master_contact_from_start_payload,
        create_master_contact_link,
    )
    from apps.clients.services import upsert_telegram_identity

    identity = upsert_telegram_identity(telegram_user_id=user_id, first_name="Master")
    link = create_master_contact_link(actor=context["owner"], partner=context["partner"])
    bind_master_contact_from_start_payload(
        partner=context["partner"],
        start_payload=link.start_payload,
        telegram_identity=identity,
    )
    return Api(client, _login(client, context, user_id=user_id))
