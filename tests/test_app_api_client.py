"""Client endpoints of the App API run the same services and rules as the client bot."""

import json
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.app_api.init_data import sign_init_data_for_tests
from apps.appointments.actions import client_appointment_actions
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import propose_appointment_times
from apps.appointments.services import (
    AppointmentServiceItemInput,
    create_manual_appointment,
    create_requested_appointment,
)
from apps.bot.models import BotInstance
from apps.bot.profile import build_appointment_details_reply
from apps.bot.services import set_bot_token
from apps.catalog.services import create_service, create_service_category
from apps.clients.models import ClientProfile
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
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


@pytest.fixture
def ctx():
    return _partner("Client Api A", bot_id=700001)


@pytest.fixture
def api(client, ctx):
    return Api(client, _login(client, ctx, user_id=660001))


def _first_slot(api, service_id):
    dates = api.get("/client/booking/dates", services=service_id).json()
    assert dates["dates"], dates
    slots = api.get(
        "/client/booking/slots",
        services=service_id,
        date=dates["dates"][0]["date"],
    ).json()
    return slots["slots"][0]["start_at"]


@pytest.mark.django_db
def test_client_books_from_catalog_to_confirmed_booking(api, ctx):
    service_id = str(ctx["service"].id)
    catalog = api.get("/client/catalog").json()
    assert catalog["categories"][0]["services"][0]["id"] == service_id

    summary = api.post("/client/booking/summary", {"service_ids": [service_id]}).json()
    assert summary["service_total_amount"] == 40_000
    assert summary["duration_minutes"] == 60

    dates = api.get("/client/booking/dates", services=service_id).json()
    assert dates["dates"][0]["date"] == ctx["tomorrow"].isoformat()
    assert dates["horizon_days"] > 0
    start_at = _first_slot(api, service_id)

    created = api.post(
        "/client/bookings",
        {"service_ids": [service_id], "start_at": start_at, "comment": "Short, please"},
        key="booking-key-0001",
    )

    assert created.status_code == 201, created.content
    body = created.json()
    assert body["requires_master_confirmation"] is False
    assert body["appointment"]["status"] == "confirmed"
    assert body["appointment"]["actions"] == {"can_cancel": True, "can_reschedule": True}
    future = api.get("/client/appointments", scope="future").json()
    assert [item["id"] for item in future["items"]] == [body["appointment"]["id"]]


@pytest.mark.django_db
def test_booking_twice_with_one_idempotency_key_creates_one_booking(api, ctx):
    update_schedule_settings(actor=ctx["owner"], partner=ctx["partner"], confirmation_mode="manual")
    service_id = str(ctx["service"].id)
    body = {"service_ids": [service_id], "start_at": _first_slot(api, service_id)}

    first = api.post("/client/bookings", body, key="double-tap-0001")
    second = api.post("/client/bookings", body, key="double-tap-0001")
    reused = api.post("/client/bookings", {**body, "comment": "other"}, key="double-tap-0001")
    missing = api.post("/client/bookings", body)

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json() == first.json()
    assert first.json()["requires_master_confirmation"] is True
    assert reused.status_code == 422
    assert reused.json()["code"] == "idempotency_key_reused"
    assert missing.status_code == 400
    assert missing.json()["code"] == "idempotency_key_required"
    assert Appointment.objects.filter(partner=ctx["partner"]).count() == 1


@pytest.mark.django_db
def test_failed_booking_can_be_retried_with_the_same_key(api, ctx):
    update_schedule_settings(
        actor=ctx["owner"],
        partner=ctx["partner"],
        require_phone_for_booking=True,
    )
    service_id = str(ctx["service"].id)
    body = {"service_ids": [service_id], "start_at": _first_slot(api, service_id)}

    refused = api.post("/client/bookings", body, key="retry-key-0001")
    assert refused.status_code == 400
    assert refused.json()["code"] == "validation_error"
    assert "phone" in refused.json()["fields"]
    me = api.patch("/client/profile", {"phone": "+380671112233"}).json()
    assert me["client"]["missing_booking_fields"] == []

    assert api.post("/client/bookings", body, key="retry-key-0001").status_code == 201


@pytest.mark.django_db
def test_other_clients_and_partners_bookings_are_not_found(client, api, ctx):
    other_client = resolve_client_profile_for_telegram_identity(
        partner=ctx["partner"],
        telegram_identity=upsert_telegram_identity(telegram_user_id=660099, first_name="Ira"),
    )
    theirs = create_manual_appointment(
        actor=ctx["owner"],
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=other_client,
        start_at=datetime.combine(ctx["tomorrow"], time(12, 0), tzinfo=ctx["zone"]),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    other_partner = _partner("Client Api B", bot_id=700002)
    other_api = Api(client, _login(client, other_partner, user_id=660001))

    for path in (
        f"/client/appointments/{theirs.id}",
        f"/client/appointments/{theirs.id}/cancellation",
        f"/client/appointments/{theirs.id}/reschedule/dates",
    ):
        assert api.get(path).status_code == 404
    assert api.post(f"/client/appointments/{theirs.id}/cancel", {}).status_code == 404
    assert other_api.get(f"/client/appointments/{theirs.id}").status_code == 404
    assert other_api.get("/client/catalog").json()["categories"][0]["services"][0]["id"] != str(
        ctx["service"].id
    )
    theirs.refresh_from_db()
    assert theirs.status == Appointment.Status.CONFIRMED


@pytest.mark.django_db
def test_client_cancels_and_reschedules_through_the_same_rules(api, ctx):
    service_id = str(ctx["service"].id)
    booked = api.post(
        "/client/bookings",
        {"service_ids": [service_id], "start_at": _first_slot(api, service_id)},
        key="booking-key-0002",
    ).json()["appointment"]

    dates = api.get(f"/client/appointments/{booked['id']}/reschedule/dates").json()
    later_date = dates["dates"][-1]["date"]
    slots = api.get(
        f"/client/appointments/{booked['id']}/reschedule/slots",
        date=later_date,
    ).json()
    moved = api.post(
        f"/client/appointments/{booked['id']}/reschedule",
        {"start_at": slots["slots"][0]["start_at"]},
        key="move-key-00001",
    )
    assert moved.status_code == 201, moved.content
    assert moved.json()["appointment"]["start_at"] == slots["slots"][0]["start_at"]

    policy = api.get(f"/client/appointments/{booked['id']}/cancellation").json()
    assert policy["allowed"] is True
    cancelled = api.post(f"/client/appointments/{booked['id']}/cancel", {})
    assert cancelled.status_code == 200
    assert cancelled.json()["appointment"]["status"] == "cancelled_by_client"
    assert cancelled.json()["appointment"]["actions"] == {
        "can_cancel": False,
        "can_reschedule": False,
    }
    history = api.get("/client/appointments", scope="history").json()
    assert history["items"][0]["id"] == booked["id"]


@pytest.mark.django_db
def test_client_answers_the_masters_proposal(api, ctx):
    profile = ClientProfile.objects.get(telegram_identity__telegram_user_id=660001)
    appointment = create_manual_appointment(
        actor=ctx["owner"],
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=profile,
        start_at=datetime.combine(ctx["tomorrow"], time(10, 0), tzinfo=ctx["zone"]),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    new_start = datetime.combine(
        ctx["tomorrow"] + timedelta(days=1),
        time(11, 0),
        tzinfo=ctx["zone"],
    )
    proposal = propose_appointment_times(
        actor=ctx["owner"],
        appointment=appointment,
        start_ats=[new_start],
        message="Can we move?",
    )

    detail = api.get(f"/client/appointments/{appointment.id}").json()
    offered = detail["master_proposal"]
    assert offered["id"] == str(proposal.id)
    assert offered["message"] == "Can we move?"
    option_id = offered["options"][0]["id"]
    # "Another time" belongs to a booking request, not to a move of a confirmed booking.
    not_for_moves = api.get(f"/client/proposals/{proposal.id}/alternative/dates")
    assert not_for_moves.status_code == 400

    accepted = api.post(f"/client/proposals/{proposal.id}/accept", {"option_id": option_id})

    assert accepted.status_code == 200, accepted.content
    assert datetime.fromisoformat(accepted.json()["start_at"]) == new_start
    assert accepted.json()["master_proposal"] is None
    proposal.refresh_from_db()
    assert proposal.status == AppointmentProposal.Status.ACCEPTED
    assert api.post(f"/client/proposals/{proposal.id}/decline").status_code == 404


@pytest.mark.django_db
def test_bot_and_api_offer_the_same_client_actions(api, ctx):
    profile = ClientProfile.objects.get(telegram_identity__telegram_user_id=660001)
    future = create_manual_appointment(
        actor=ctx["owner"],
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=profile,
        start_at=datetime.combine(ctx["tomorrow"], time(12, 0), tzinfo=ctx["zone"]),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )

    for appointment in (future,):
        api_actions = api.get(f"/client/appointments/{appointment.id}").json()["actions"]
        bot = build_appointment_details_reply(
            partner=ctx["partner"],
            client_profile=profile,
            appointment_id=appointment.id,
        )
        callbacks = [
            button.callback_data for row in bot.reply_markup.inline_keyboard for button in row
        ]
        shared = client_appointment_actions(appointment)
        assert api_actions == {
            "can_cancel": shared.can_cancel,
            "can_reschedule": shared.can_reschedule,
        }
        assert any(data.startswith("pf:cancel:") for data in callbacks) == shared.can_cancel
        assert any(data.startswith("pf:rsd:") for data in callbacks) == shared.can_reschedule


@pytest.mark.django_db
def test_master_without_client_profile_cannot_use_client_endpoints(client, ctx):
    from apps.bot.services import bind_master_contact_from_start_payload, create_master_contact_link

    identity = upsert_telegram_identity(telegram_user_id=660777, first_name="Owner")
    link = create_master_contact_link(actor=ctx["owner"], partner=ctx["partner"])
    bind_master_contact_from_start_payload(
        partner=ctx["partner"],
        start_payload=link.start_payload,
        telegram_identity=identity,
    )
    master_api = Api(client, _login(client, ctx, user_id=660777))

    response = master_api.get("/client/catalog")

    assert response.status_code == 403
    assert response.json()["code"] == "not_a_client"


@pytest.mark.django_db
def test_client_picks_another_time_instead_of_the_masters_alternatives(api, ctx):
    profile = ClientProfile.objects.get(telegram_identity__telegram_user_id=660001)
    requested = create_requested_appointment(
        actor=None,
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=profile,
        start_at=datetime.combine(ctx["tomorrow"], time(10, 0), tzinfo=ctx["zone"]),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    proposal = propose_appointment_times(
        actor=ctx["owner"],
        appointment=requested,
        start_ats=[datetime.combine(ctx["tomorrow"], time(12, 0), tzinfo=ctx["zone"])],
    )
    assert api.get(f"/client/appointments/{requested.id}").json()["master_proposal"]["id"] == str(
        proposal.id
    )

    dates = api.get(f"/client/proposals/{proposal.id}/alternative/dates").json()
    chosen_date = dates["dates"][-1]["date"]
    slots = api.get(
        f"/client/proposals/{proposal.id}/alternative/slots",
        date=chosen_date,
    ).json()
    chosen = api.post(
        f"/client/proposals/{proposal.id}/alternative",
        {"start_at": slots["slots"][0]["start_at"]},
        key="alt-key-000001",
    )

    assert chosen.status_code == 201, chosen.content
    assert chosen.json()["appointment"]["start_at"] == slots["slots"][0]["start_at"]
    proposal.refresh_from_db()
    assert proposal.status != AppointmentProposal.Status.PENDING


@pytest.mark.django_db
def test_login_is_rate_limited_per_client_address(client, ctx):
    body = json.dumps({"bot_id": ctx["bot_id"], "init_data": "auth_date=1&hash=0"})
    statuses = [
        client.post(
            f"{API}/auth/telegram",
            data=body,
            content_type="application/json",
            HTTP_X_FORWARDED_FOR="198.51.100.7",
        ).status_code
        for _ in range(31)
    ]
    other_address = client.post(
        f"{API}/auth/telegram",
        data=body,
        content_type="application/json",
        HTTP_X_FORWARDED_FOR="198.51.100.8",
    )

    assert statuses[:30] == [401] * 30
    assert statuses[30] == 429
    assert other_address.status_code == 401


@pytest.mark.django_db
def test_change_proposal_that_keeps_the_time_shows_the_bookings_own_time(api, ctx):
    from apps.appointments.proposals import create_appointment_change_proposal

    profile = ClientProfile.objects.get(telegram_identity__telegram_user_id=660001)
    appointment = create_manual_appointment(
        actor=ctx["owner"],
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=profile,
        start_at=datetime.combine(ctx["tomorrow"], time(10, 0), tzinfo=ctx["zone"]),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    create_appointment_change_proposal(
        actor=ctx["owner"],
        appointment=appointment,
        start_at=appointment.start_at,
        service_items=[AppointmentServiceItemInput(service=ctx["service"], price_amount=35_000)],
        client_comment="",
    )

    detail = api.get(f"/client/appointments/{appointment.id}")

    assert detail.status_code == 200, detail.content
    option = detail.json()["master_proposal"]["options"][0]
    assert datetime.fromisoformat(option["start_at"]) == appointment.start_at
    assert option["service_total_amount"] == 35_000
    assert option["lines"]


@pytest.mark.django_db
def test_retrying_another_time_with_the_same_key_returns_the_saved_answer(api, ctx):
    profile = ClientProfile.objects.get(telegram_identity__telegram_user_id=660001)
    requested = create_requested_appointment(
        actor=None,
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=profile,
        start_at=datetime.combine(ctx["tomorrow"], time(10, 0), tzinfo=ctx["zone"]),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    proposal = propose_appointment_times(
        actor=ctx["owner"],
        appointment=requested,
        start_ats=[datetime.combine(ctx["tomorrow"], time(12, 0), tzinfo=ctx["zone"])],
    )
    dates = api.get(f"/client/proposals/{proposal.id}/alternative/dates").json()
    slot = api.get(
        f"/client/proposals/{proposal.id}/alternative/slots",
        date=dates["dates"][-1]["date"],
    ).json()["slots"][0]
    body = {"start_at": slot["start_at"]}

    first = api.post(f"/client/proposals/{proposal.id}/alternative", body, key="alt-retry-0001")
    retry = api.post(f"/client/proposals/{proposal.id}/alternative", body, key="alt-retry-0001")

    assert first.status_code == 201
    assert retry.status_code == 201
    assert retry.json() == first.json()


@pytest.mark.django_db
def test_profile_update_is_all_or_nothing(api):
    profile = ClientProfile.objects.get(telegram_identity__telegram_user_id=660001)

    refused = api.patch("/client/profile", {"name": "New Name", "phone": "abc"})

    assert refused.status_code == 400
    profile.refresh_from_db()
    assert profile.name == "Olena"


def test_cache_uses_its_own_redis_database_by_default():
    from core.settings.env import redis_url_with_db

    assert redis_url_with_db("redis://:secret@redis:6379/0", 2) == "redis://:secret@redis:6379/2"
    assert redis_url_with_db("redis://localhost:6379", 2) == "redis://localhost:6379/2"
