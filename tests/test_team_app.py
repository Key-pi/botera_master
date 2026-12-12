"""Salon team in the Mini App: the master side by role (SALONS_PLAN.md, phase 3 part 3)."""

from datetime import datetime, time

import pytest

from apps.appointments.client_booking import confirm_client_booking
from apps.appointments.models import Appointment
from apps.bot.services import handle_start_command
from apps.clients.models import ClientProfile
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.schedule.models import AvailabilityWindow
from apps.schedule.services import (
    create_availability_window,
    create_master,
    update_schedule_settings,
)
from apps.team.services import (
    add_team_member,
    create_role,
    create_team_invite,
    ensure_preset_roles,
)
from tests.app_api_support import Api, _login, _partner, login_master, token_keys  # noqa: F401


@pytest.fixture
def salon():
    context = _partner("App Team Salon", bot_id=792001)
    owner, partner = context["owner"], context["partner"]
    administrator, master_role = ensure_preset_roles(partner=partner)
    anna_calendar = create_master(actor=owner, partner=partner, name="Anna")
    create_availability_window(
        actor=owner,
        partner=partner,
        booking_resource=anna_calendar,
        start_at=datetime.combine(context["tomorrow"], time(15, 0), tzinfo=context["zone"]),
        end_at=datetime.combine(context["tomorrow"], time(19, 0), tzinfo=context["zone"]),
    )
    context.update(administrator=administrator, master_role=master_role, anna=anna_calendar)
    _join(context, "Anna", master_role, anna_calendar, 892001)
    _join(context, "Desk", administrator, None, 892002)
    update_schedule_settings(actor=owner, partner=partner, confirmation_mode="manual")
    context["first_request"] = _book(context, context["resource"], 10, 892101)
    context["anna_request"] = _book(context, anna_calendar, 15, 892102)
    return context


def _join(context, name, role, calendar, telegram_user_id):
    member = add_team_member(
        actor=context["owner"],
        partner=context["partner"],
        name=name,
        role=role,
        booking_resource=calendar,
    )
    invite = create_team_invite(actor=context["owner"], member=member)
    handle_start_command(
        partner=context["partner"],
        telegram_user_id=telegram_user_id,
        start_payload=invite.start_payload,
    )
    return member


def _book(context, calendar, hour, telegram_user_id):
    identity = upsert_telegram_identity(telegram_user_id=telegram_user_id, first_name="Client")
    client = resolve_client_profile_for_telegram_identity(
        partner=context["partner"], telegram_identity=identity
    )
    return confirm_client_booking(
        partner=context["partner"],
        client_profile=client,
        selected_service_ids=[context["service"].id],
        start_at=datetime.combine(context["tomorrow"], time(hour, 0), tzinfo=context["zone"]),
        booking_resource=calendar,
    ).appointment


def _as(client, salon, telegram_user_id):
    return Api(client, _login(client, salon, user_id=telegram_user_id))


@pytest.mark.django_db
def test_a_master_signs_in_as_staff_with_their_rights(client, salon):
    anna = _as(client, salon, 892001)
    me = anna.get("/me").json()
    assert me["roles"] == ["master"]
    assert not ClientProfile.objects.filter(
        partner=salon["partner"], telegram_identity__telegram_user_id=892001
    ).exists()
    staff = me["staff"]
    assert (staff["is_owner"], staff["role_name"]) == (False, "Майстер")
    assert staff["permissions"]["bookings.manage"] == "own"
    assert "finance.penalties" not in staff["permissions"]
    assert staff["masters"] == [{"id": str(salon["anna"].id), "name": "Anna", "is_own": True}]
    assert staff["own_master_id"] == str(salon["anna"].id)


@pytest.mark.django_db
def test_a_master_sees_and_decides_only_their_own_bookings(client, salon):
    anna = _as(client, salon, 892001)
    requests = anna.get("/master/appointments", period="requests").json()
    assert [item["id"] for item in requests["items"]] == [str(salon["anna_request"].id)]
    assert anna.get("/master/summary").json()["request_count"] == 1

    other = f"/master/appointments/{salon['first_request'].id}"
    assert anna.get(other).status_code == 404
    assert anna.post(f"{other}/status", {"target": "confirmed"}).status_code == 404

    own = f"/master/appointments/{salon['anna_request'].id}"
    detail = anna.get(own).json()
    assert "confirmed" in detail["actions"]["status_targets"]
    assert detail["actions"]["penalty_offers"] == []  # penalties are not in the Master role
    assert anna.post(f"{own}/status", {"target": "confirmed"}).status_code == 200
    salon["anna_request"].refresh_from_db()
    assert salon["anna_request"].status == Appointment.Status.CONFIRMED


@pytest.mark.django_db
def test_a_master_works_on_their_own_calendar_only(client, salon):
    anna = _as(client, salon, 892001)
    calendar = anna.get("/master/calendar", view="day", date=salon["tomorrow"].isoformat())
    body = calendar.json()
    assert (body["master_id"], body["master_name"], body["can_edit_hours"]) == (
        str(salon["anna"].id),
        "Anna",
        True,
    )
    assert anna.get("/master/calendar", master=str(salon["resource"].id)).status_code == 404

    window = {"date": salon["tomorrow"].isoformat(), "start_time": "20:00", "end_time": "21:00"}
    created = anna.post("/master/schedule/windows", window, key="team-window-0001")
    assert created.status_code == 201
    assert AvailabilityWindow.objects.get(id=created.json()["id"]).booking_resource == salon["anna"]
    refused = anna.post(
        f"/master/schedule/windows?master={salon['resource'].id}", window, key="team-window-0002"
    )
    assert refused.status_code == 404


@pytest.mark.django_db
def test_the_front_desk_opens_every_masters_calendar(client, salon):
    desk = _as(client, salon, 892002)
    staff = desk.get("/me").json()["staff"]
    assert {item["name"] for item in staff["masters"]} == {salon["resource"].name, "Anna"}
    first = desk.get("/master/calendar").json()
    assert first["master_id"] == str(salon["resource"].id)  # no own calendar: the first master
    anna_day = desk.get(
        "/master/calendar",
        view="day",
        date=salon["tomorrow"].isoformat(),
        master=str(salon["anna"].id),
    ).json()
    assert any(
        entry["kind"] == "appointment" for day in anna_day["days"] for entry in day["entries"]
    )
    requests = desk.get("/master/appointments", period="requests").json()
    assert {item["id"] for item in requests["items"]} == {
        str(salon["first_request"].id),
        str(salon["anna_request"].id),
    }
    created = desk.post(
        f"/master/schedule/windows?master={salon['anna'].id}",
        {"date": salon["tomorrow"].isoformat(), "start_time": "20:00", "end_time": "21:00"},
        key="team-window-0003",
    )
    assert created.status_code == 201


@pytest.mark.django_db
def test_a_role_that_only_looks_gets_no_actions_and_no_hours(client, salon):
    viewer = create_role(
        actor=salon["owner"],
        partner=salon["partner"],
        name="Viewer",
        permissions={"bookings.view": "all"},
    )
    _join(salon, "Viewer", viewer, None, 892003)
    api = _as(client, salon, 892003)
    detail = api.get(f"/master/appointments/{salon['anna_request'].id}").json()
    actions = detail["actions"]
    assert actions["status_targets"] == [] and not actions["can_propose_time"]
    assert not actions["can_edit_private_note"]
    assert api.get("/master/calendar").json()["can_edit_hours"] is False
    refused = api.post(
        "/master/schedule/windows",
        {"date": salon["tomorrow"].isoformat(), "start_time": "20:00", "end_time": "21:00"},
        key="team-window-0004",
    )
    assert refused.status_code == 403


@pytest.mark.django_db
def test_the_owner_keeps_every_right_and_every_calendar(client, salon):
    owner = login_master(client, salon, user_id=892010)
    staff = owner.get("/me").json()["staff"]
    assert staff["is_owner"] is True
    assert staff["permissions"]["salon.settings"] == "all"
    assert len(staff["masters"]) == 2
    requests = owner.get("/master/appointments", period="requests").json()
    assert requests["total_items"] == 2
