"""Salons phase 4: the owner's overview (SALONS_PLAN.md)."""

from datetime import datetime, time, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from apps.appointments.client_booking import confirm_client_booking
from apps.appointments.master_moves import masters_for_move, move_appointment_to_master
from apps.appointments.models import Appointment
from apps.audit.models import AuditEvent
from apps.bot import delivery
from apps.bot.services import (
    bind_master_contact_from_start_payload,
    create_master_contact_link,
    handle_start_command,
)
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.notifications.models import ScheduledNotification
from apps.notifications.services import (
    DeliveryResult,
    dispatch_notification,
    ensure_default_reminder_rules,
)
from apps.schedule.services import (
    MasterServiceTermsInput,
    create_availability_window,
    create_blocked_time,
    create_master,
    set_master_service_terms,
)
from apps.team.services import add_team_member, create_team_invite, ensure_preset_roles
from tests.app_api_support import _partner, token_keys  # noqa: F401

Type = ScheduledNotification.Type


@pytest.fixture(autouse=True)
def run_after_commit(monkeypatch):
    monkeypatch.setattr("django.db.transaction.on_commit", lambda func, *a, **k: func())


@pytest.fixture
def salon():
    context = _partner("Owner Salon", bot_id=794001)
    owner, partner = context["owner"], context["partner"]
    identity = upsert_telegram_identity(telegram_user_id=894000, first_name="Owner")
    link = create_master_contact_link(actor=owner, partner=partner)
    bind_master_contact_from_start_payload(
        partner=partner, start_payload=link.start_payload, telegram_identity=identity
    )
    ensure_default_reminder_rules(partner=partner)
    anna = create_master(actor=owner, partner=partner, name="Anna")
    olena = create_master(actor=owner, partner=partner, name="Olena")
    # Olena does not cut hair.
    set_master_service_terms(
        actor=owner,
        master=olena,
        terms=[MasterServiceTermsInput(service_id=context["service"].id, is_offered=False)],
    )
    for master in (anna, olena):
        create_availability_window(
            actor=owner,
            partner=partner,
            booking_resource=master,
            start_at=datetime.combine(context["tomorrow"], time(9, 0), tzinfo=context["zone"]),
            end_at=datetime.combine(context["tomorrow"], time(18, 0), tzinfo=context["zone"]),
        )
    _, master_role = ensure_preset_roles(partner=partner)
    member = add_team_member(
        actor=owner, partner=partner, name="Anna", role=master_role, booking_resource=anna
    )
    invite = create_team_invite(actor=owner, member=member)
    handle_start_command(
        partner=partner, telegram_user_id=894001, start_payload=invite.start_payload
    )
    member.refresh_from_db()
    context.update(anna=anna, olena=olena, anna_member=member)
    return context


def _book(context, calendar, hour, chat, service=None):
    identity = upsert_telegram_identity(telegram_user_id=chat, first_name="Client")
    client = resolve_client_profile_for_telegram_identity(
        partner=context["partner"], telegram_identity=identity
    )
    return confirm_client_booking(
        partner=context["partner"],
        client_profile=client,
        selected_service_ids=[(service or context["service"]).id],
        start_at=datetime.combine(context["tomorrow"], time(hour, 0), tzinfo=context["zone"]),
        booking_resource=calendar,
    ).appointment


@pytest.mark.django_db
def test_the_salon_day_shows_every_master_side_by_side(client, salon):
    booking = _book(salon, salon["anna"], 11, 894101)
    client.force_login(salon["owner"])
    page = client.get(
        reverse("schedule:team_day"),
        {"partner": salon["partner"].id, "date": salon["tomorrow"].isoformat()},
    )
    assert page.status_code == 200
    html = page.content.decode()
    for name in (salon["resource"].name, "Anna", "Olena"):
        assert name in html
    assert f"appointment={booking.id}" in html
    assert "top: 18.182%" in html  # 11:00 on the 9:00-20:00 grid, never "18,182"
    other = _partner("Other Owner Salon", bot_id=794002)
    client.force_login(other["owner"])
    assert (
        client.get(reverse("schedule:team_day"), {"partner": salon["partner"].id}).status_code
        == 404
    )


@pytest.mark.django_db
def test_moving_a_booking_keeps_its_time_and_price_and_tells_people(salon, monkeypatch):
    booking = _book(salon, salon["resource"], 10, 894102)
    assert {master.name for master in masters_for_move(booking)} == {"Anna"}  # Olena: no cuts
    price, start = booking.total_amount, booking.start_at

    moved = move_appointment_to_master(
        actor=salon["owner"], appointment=booking, booking_resource=salon["anna"], reason="Ill"
    )
    assert moved.booking_resource == salon["anna"]
    assert (moved.total_amount, moved.start_at) == (price, start)
    event = AuditEvent.objects.get(event_type="appointment.master_changed")
    assert event.payload_masked["master"] == "Anna" and event.reason == "Ill"

    # The master reminder follows the booking to Anna, who joined the team.
    reminder = ScheduledNotification.objects.get(
        appointment=booking, type=Type.MASTER_APPOINTMENT_REMINDER
    )
    assert reminder.team_member == salon["anna_member"]

    sent = []
    monkeypatch.setattr(
        delivery,
        "_send_payload",
        lambda payload: sent.append(payload) or DeliveryResult(success=True),
    )
    for kind in (Type.CLIENT_APPOINTMENT_MASTER_CHANGED, Type.MASTER_APPOINTMENT_ASSIGNED):
        notification = ScheduledNotification.objects.get(appointment=booking, type=kind)
        dispatch_notification(
            notification=notification,
            deliver=delivery.deliver_scheduled_notification,
            now=notification.due_at + timedelta(minutes=1),
        )
    client_text, anna_text = sent[0].text, sent[1].text
    assert "іншого майстра" in client_text and client_text.endswith("Майстер: Anna")
    assert sent[1].chat_id == 894001 and anna_text.startswith("Вам передали запис")
    # The owner moved it: no handover notice for the owner.
    assert not ScheduledNotification.objects.filter(
        appointment=booking, type=Type.MASTER_APPOINTMENT_ASSIGNED, team_member=None
    ).exists()


@pytest.mark.django_db
def test_a_move_needs_a_master_who_does_the_services_and_is_free(salon):
    booking = _book(salon, salon["resource"], 10, 894103)
    with pytest.raises(ValidationError):
        move_appointment_to_master(
            actor=salon["owner"], appointment=booking, booking_resource=salon["olena"]
        )
    _book(salon, salon["anna"], 10, 894104)  # Anna is busy at 10:00
    with pytest.raises(ValidationError):
        move_appointment_to_master(
            actor=salon["owner"], appointment=booking, booking_resource=salon["anna"]
        )

    later = _book(salon, salon["resource"], 12, 894105)
    create_blocked_time(
        actor=salon["owner"],
        partner=salon["partner"],
        booking_resource=salon["anna"],
        start_at=datetime.combine(salon["tomorrow"], time(12, 0), tzinfo=salon["zone"]),
        end_at=datetime.combine(salon["tomorrow"], time(13, 0), tzinfo=salon["zone"]),
        reason="Lunch",
    )
    with pytest.raises(ValidationError):
        move_appointment_to_master(
            actor=salon["owner"], appointment=later, booking_resource=salon["anna"]
        )
    with pytest.raises(ValidationError):  # already with that master
        move_appointment_to_master(
            actor=salon["owner"], appointment=later, booking_resource=salon["resource"]
        )
    other = _partner("Move Other Salon", bot_id=794003)
    with pytest.raises(ValidationError):
        move_appointment_to_master(
            actor=salon["owner"], appointment=later, booking_resource=other["resource"]
        )


@pytest.mark.django_db
def test_a_master_cannot_take_or_give_away_bookings_outside_their_rights(salon):
    booking = _book(salon, salon["resource"], 10, 894106)
    with pytest.raises(PermissionDenied):
        move_appointment_to_master(
            actor=salon["anna_member"].user, appointment=booking, booking_resource=salon["anna"]
        )
    own = _book(salon, salon["anna"], 14, 894107)
    with pytest.raises(PermissionDenied):
        move_appointment_to_master(
            actor=salon["anna_member"].user, appointment=own, booking_resource=salon["resource"]
        )
    own.refresh_from_db()
    assert own.booking_resource == salon["anna"]


@pytest.mark.django_db
def test_the_owner_moves_a_booking_from_the_calendar_card(client, salon):
    booking = _book(salon, salon["resource"], 10, 894108)
    client.force_login(salon["owner"])
    calendar = client.get(
        reverse("schedule:calendar"),
        {
            "partner": salon["partner"].id,
            "resource": salon["resource"].id,
            "view": "day",
            "date": salon["tomorrow"].isoformat(),
            "appointment": booking.id,
        },
    )
    move_url = reverse("admin:appointments_appointment_move_master", args=[booking.id])
    assert move_url in calendar.content.decode()
    page = client.get(move_url)
    assert "Anna" in page.content.decode() and "Olena" not in page.content.decode()
    done = client.post(move_url, {"booking_resource": str(salon["anna"].id), "reason": ""})
    assert done.status_code == 302 and f"resource={salon['anna'].id}" in done["Location"]
    booking.refresh_from_db()
    assert booking.booking_resource == salon["anna"]
    assert booking.status == Appointment.Status.CONFIRMED


@pytest.mark.django_db
def test_the_finance_report_splits_services_by_master(client, salon):
    from django.utils import timezone

    from apps.finance.selectors import finance_report_by_master

    visit = _book(salon, salon["anna"], 9, 894110)
    missed = _book(salon, salon["resource"], 10, 894111)
    upcoming = _book(salon, salon["anna"], 15, 894112)
    yesterday = timezone.now() - timedelta(days=1)
    Appointment.objects.filter(pk=visit.pk).update(
        status=Appointment.Status.COMPLETED,
        start_at=yesterday,
        end_at=yesterday + timedelta(hours=1),
    )
    Appointment.objects.filter(pk=missed.pk).update(
        status=Appointment.Status.NO_SHOW,
        start_at=yesterday,
        end_at=yesterday + timedelta(hours=1),
    )
    first_day = (yesterday - timedelta(days=1)).date()
    last_day = salon["tomorrow"] + timedelta(days=1)
    rows = {
        row.master_name: row
        for row in finance_report_by_master(
            partner=salon["partner"], start_date=first_day, end_date=last_day
        )
    }
    anna = rows["Anna"]
    assert (anna.completed_count, anna.actual_service_revenue_amount) == (1, visit.total_amount)
    assert (anna.expected_count, anna.expected_service_revenue_amount) == (
        1,
        upcoming.service_total_amount,
    )
    assert rows[salon["resource"].name].no_show_count == 1
    assert rows["Olena"].completed_count == 0  # active masters are listed even when idle

    client.force_login(salon["owner"])
    page = client.get(
        reverse("finance:report"),
        {"partner": salon["partner"].id, "period": "month", "date": salon["tomorrow"].isoformat()},
    ).content.decode()
    assert "Olena" in page and reverse("schedule:master_detail", args=[salon["anna"].id]) in page


@pytest.mark.django_db
def test_mini_app_lists_name_the_master_and_filter_by_master(client, salon, token_keys):  # noqa: F811
    from tests.app_api_support import Api, _login

    _book(salon, salon["anna"], 9, 894120)
    _book(salon, salon["resource"], 10, 894121)
    owner = Api(client, _login(client, salon, user_id=894000))
    rows = owner.get("/master/appointments", period="tomorrow").json()["items"]
    assert {row["master_name"] for row in rows} == {"Anna", salon["resource"].name}

    only_anna = owner.get(
        "/master/appointments", period="tomorrow", master=str(salon["anna"].id)
    ).json()["items"]
    assert [row["master_name"] for row in only_anna] == ["Anna"]

    # A master's role sees only their own calendar: another master's list is not found.
    anna = Api(client, _login(client, salon, user_id=894001))
    assert [
        row["master_name"]
        for row in anna.get("/master/appointments", period="tomorrow").json()["items"]
    ] == ["Anna"]
    response = anna.get("/master/appointments", period="tomorrow", master=str(salon["resource"].id))
    assert response.status_code == 404


def test_every_recorded_audit_event_has_an_activity_title():
    """A new audit event needs a translated title in the activity log (audit.presentation)."""

    import re
    from pathlib import Path

    from apps.audit.presentation import EVENT_PRESENTATIONS

    recorded = set()
    for path in Path("apps").rglob("*.py"):
        source = path.read_text()
        for call in re.finditer(r"record_audit_event\(", source):
            literal = re.search(
                r'event_type\s*=\s*"([a-z_]+\.[a-z_.]+)"', source[call.end() : call.end() + 600]
            )
            if literal:
                recorded.add(literal.group(1))
    assert recorded, "no audit events found"
    assert sorted(recorded - set(EVENT_PRESENTATIONS)) == []


def _buttons(reply):
    return [button for row in reply.reply_markup.inline_keyboard for button in row]


@pytest.mark.django_db
def test_the_bot_moves_a_booking_through_the_shared_service(salon):
    from apps.bot.master_workspace import (
        build_master_appointment_detail_reply,
        master_workspace_reply_from_callback_data,
    )

    partner, owner = salon["partner"], salon["owner"]
    booking = _book(salon, salon["resource"], 10, 894130)
    card = build_master_appointment_detail_reply(
        partner=partner, actor=owner, appointment_id=booking.id, return_period="u"
    )
    move = next(b for b in _buttons(card) if b.callback_data.startswith("mw:mv:"))

    def press(data):
        return master_workspace_reply_from_callback_data(partner=partner, actor=owner, data=data)

    choice = press(move.callback_data)
    targets = [b for b in _buttons(choice) if b.callback_data.startswith("mw:mvto:")]
    # Olena does not do the service; only Anna is offered. Two ids still fit Telegram's 64 bytes.
    assert [b.text for b in targets] == ["Anna"]
    assert all(len(b.callback_data.encode()) <= 64 for b in _buttons(choice))

    confirm = press(targets[0].callback_data)
    assert "Anna" in confirm.text
    go = next(b for b in _buttons(confirm) if b.callback_data.startswith("mw:mvgo:"))
    done = press(go.callback_data)
    booking.refresh_from_db()
    assert booking.booking_resource == salon["anna"]
    assert "Anna" in done.text.splitlines()[0]
    assert AuditEvent.objects.filter(event_type="appointment.master_changed").count() == 1

    # A master's role manages only their own calendar: no move on their card.
    member_card = build_master_appointment_detail_reply(
        partner=partner,
        actor=salon["anna_member"].user,
        appointment_id=booking.id,
        return_period="u",
    )
    assert not any(b.callback_data.startswith("mw:mv:") for b in _buttons(member_card))


@pytest.mark.django_db
def test_the_bot_says_why_nobody_can_take_the_booking(salon):
    from apps.bot.master_workspace import (
        build_master_appointment_detail_reply,
        master_workspace_reply_from_callback_data,
    )

    partner, owner = salon["partner"], salon["owner"]
    booking = _book(salon, salon["resource"], 10, 894131)
    card = build_master_appointment_detail_reply(
        partner=partner, actor=owner, appointment_id=booking.id, return_period="u"
    )
    move = next(b for b in _buttons(card) if b.callback_data.startswith("mw:mv:"))
    choice = master_workspace_reply_from_callback_data(
        partner=partner, actor=owner, data=move.callback_data
    )
    target = next(b for b in _buttons(choice) if b.callback_data.startswith("mw:mvto:"))
    confirm = master_workspace_reply_from_callback_data(
        partner=partner, actor=owner, data=target.callback_data
    )
    go = next(b for b in _buttons(confirm) if b.callback_data.startswith("mw:mvgo:"))

    _book(salon, salon["anna"], 10, 894132)  # Anna is taken meanwhile
    late = master_workspace_reply_from_callback_data(
        partner=partner, actor=owner, data=go.callback_data
    )
    booking.refresh_from_db()
    assert booking.booking_resource == salon["resource"]
    assert late.text.startswith("У цього майстра на цей час інший запис.")
    assert "Немає іншого майстра" in late.text
    assert not any(b.callback_data.startswith("mw:mvto:") for b in _buttons(late))


@pytest.mark.django_db
def test_the_mini_app_moves_a_booking_through_the_shared_service(client, salon, token_keys):  # noqa: F811
    from tests.app_api_support import Api, _login

    booking = _book(salon, salon["resource"], 10, 894140)
    owner = Api(client, _login(client, salon, user_id=894000))
    path = f"/master/appointments/{booking.id}"
    card = owner.get(path).json()
    assert card["actions"]["can_move_master"] is True
    assert card["master_name"] == salon["resource"].name
    options = owner.get(f"{path}/move-masters").json()
    assert options == {"masters": [{"id": str(salon["anna"].id), "name": "Anna"}], "blocked": ""}

    # Olena does not do the service: the service refuses her even if a client sends her id.
    refused = owner.post(f"{path}/move-master", {"master_id": str(salon["olena"].id)})
    assert refused.status_code == 400 and refused.json()["code"] == "validation_error"

    moved = owner.post(f"{path}/move-master", {"master_id": str(salon["anna"].id)})
    assert moved.status_code == 200
    booking.refresh_from_db()
    assert booking.booking_resource == salon["anna"]
    assert moved.json()["master_name"] == "Anna"
    assert moved.json()["actions"]["can_move_master"] is True  # back to the main calendar is fine
    assert AuditEvent.objects.filter(event_type="appointment.master_changed").count() == 1

    # A master's role: no move on the card, and the endpoint refuses.
    anna = Api(client, _login(client, salon, user_id=894001))
    assert anna.get(path).json()["actions"]["can_move_master"] is False
    assert anna.get(f"{path}/move-masters").json() == {"masters": [], "blocked": "not_movable"}
    denied = anna.post(f"{path}/move-master", {"master_id": str(salon["resource"].id)})
    assert denied.status_code == 403
    booking.refresh_from_db()
    assert booking.booking_resource == salon["anna"]


@pytest.mark.django_db
def test_a_manual_booking_takes_the_masters_terms_and_refuses_services_they_skip(salon):
    from datetime import datetime, time

    from django.core.exceptions import ValidationError

    from apps.appointments.services import (
        AppointmentServiceItemInput,
        create_manual_appointment_with_client,
    )
    from apps.schedule.models import MasterService

    MasterService.objects.create(
        partner=salon["partner"],
        booking_resource=salon["anna"],
        service=salon["service"],
        price_amount=61_000,
        duration_minutes=75,
    )
    start = datetime.combine(salon["tomorrow"], time(13, 0), tzinfo=salon["zone"])
    booking = create_manual_appointment_with_client(
        actor=salon["owner"],
        partner=salon["partner"],
        booking_resource=salon["anna"],
        start_at=start,
        service_items=[AppointmentServiceItemInput(service=salon["service"])],
        new_client_name="Caller",
    )
    assert (booking.service_total_amount, booking.end_at - booking.start_at) == (
        61_000,
        timedelta(minutes=75),
    )
    line = booking.service_items.get()
    assert line.is_overridden is False  # the master's own terms are their standard

    # Olena does not do the service at all (fixture), so a manual booking cannot give it to her.
    with pytest.raises(ValidationError):
        create_manual_appointment_with_client(
            actor=salon["owner"],
            partner=salon["partner"],
            booking_resource=salon["olena"],
            start_at=start,
            service_items=[AppointmentServiceItemInput(service=salon["service"])],
            new_client_name="Caller 2",
        )
