"""Salon team: who gets master notifications (SALONS_PLAN.md, phase 3 part 4)."""

from datetime import datetime, time, timedelta

import pytest

from apps.appointments.client_booking import confirm_client_booking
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
    schedule_morning_digest,
)
from apps.schedule.services import (
    create_availability_window,
    create_master,
    update_schedule_settings,
)
from apps.team.services import (
    add_team_member,
    create_team_invite,
    ensure_preset_roles,
    update_role,
)
from tests.app_api_support import _partner, token_keys  # noqa: F401

Type = ScheduledNotification.Type
OWNER_CHAT, ANNA_CHAT, DESK_CHAT = 893000, 893001, 893002


@pytest.fixture(autouse=True)
def run_after_commit(monkeypatch):
    """Notifications are scheduled after the booking commits; run that work at once."""

    monkeypatch.setattr("django.db.transaction.on_commit", lambda func, *a, **k: func())


@pytest.fixture
def salon():
    context = _partner("Routing Salon", bot_id=793001)
    owner, partner = context["owner"], context["partner"]
    identity = upsert_telegram_identity(telegram_user_id=OWNER_CHAT, first_name="Owner")
    link = create_master_contact_link(actor=owner, partner=partner)
    bind_master_contact_from_start_payload(
        partner=partner, start_payload=link.start_payload, telegram_identity=identity
    )
    administrator, master_role = ensure_preset_roles(partner=partner)
    anna_calendar = create_master(actor=owner, partner=partner, name="Anna")
    for offset in range(0, 3):
        day = context["tomorrow"] + timedelta(days=offset)
        create_availability_window(
            actor=owner,
            partner=partner,
            booking_resource=anna_calendar,
            start_at=datetime.combine(day, time(15, 0), tzinfo=context["zone"]),
            end_at=datetime.combine(day, time(19, 0), tzinfo=context["zone"]),
        )
    ensure_default_reminder_rules(partner=partner)
    context.update(
        administrator=administrator,
        master_role=master_role,
        anna_calendar=anna_calendar,
        anna=_join(context, "Anna", master_role, anna_calendar, ANNA_CHAT),
        desk=_join(context, "Desk", administrator, None, DESK_CHAT),
    )
    return context


def _join(context, name, role, calendar, chat):
    member = add_team_member(
        actor=context["owner"],
        partner=context["partner"],
        name=name,
        role=role,
        booking_resource=calendar,
    )
    invite = create_team_invite(actor=context["owner"], member=member)
    handle_start_command(
        partner=context["partner"], telegram_user_id=chat, start_payload=invite.start_payload
    )
    member.refresh_from_db()
    return member


def _book(context, calendar, hour, chat, day_offset=0):
    identity = upsert_telegram_identity(telegram_user_id=chat, first_name="Client")
    client = resolve_client_profile_for_telegram_identity(
        partner=context["partner"], telegram_identity=identity
    )
    day = context["tomorrow"] + timedelta(days=day_offset)
    return confirm_client_booking(
        partner=context["partner"],
        client_profile=client,
        selected_service_ids=[context["service"].id],
        start_at=datetime.combine(day, time(hour, 0), tzinfo=context["zone"]),
        booking_resource=calendar,
    ).appointment


def _recipients(appointment, kind):
    return {
        row.team_member.name if row.team_member else "owner"
        for row in ScheduledNotification.objects.filter(appointment=appointment, type=kind)
    }


def _send(monkeypatch, notification):
    sent = []
    monkeypatch.setattr(
        delivery,
        "_send_payload",
        lambda payload: sent.append(payload) or DeliveryResult(success=True),
    )
    notification.refresh_from_db()
    status = dispatch_notification(
        notification=notification,
        deliver=delivery.deliver_scheduled_notification,
        now=notification.due_at + timedelta(minutes=1),  # after quiet hours
    )
    return status, sent


@pytest.mark.django_db
def test_a_request_goes_to_its_master_and_the_desk_with_a_copy_to_the_owner(salon, monkeypatch):
    update_schedule_settings(
        actor=salon["owner"], partner=salon["partner"], confirmation_mode="manual"
    )
    anna_request = _book(salon, salon["anna_calendar"], 15, 893101)
    first_request = _book(salon, salon["resource"], 10, 893102)
    assert _recipients(anna_request, Type.MASTER_BOOKING_REQUEST) == {"owner", "Anna", "Desk"}
    assert _recipients(first_request, Type.MASTER_BOOKING_REQUEST) == {"owner", "Desk"}

    anna_copy = ScheduledNotification.objects.get(
        appointment=anna_request, type=Type.MASTER_BOOKING_REQUEST, team_member=salon["anna"]
    )
    status, sent = _send(monkeypatch, anna_copy)
    assert status == ScheduledNotification.Status.SENT
    assert sent[0].chat_id == ANNA_CHAT
    assert any(
        button.callback_data.startswith("mr:confirm:")
        for row in sent[0].reply_markup.inline_keyboard
        for button in row
    )

    # The role changed before delivery: the copy is skipped, not sent.
    update_role(
        actor=salon["owner"],
        role=salon["administrator"],
        name=salon["administrator"].name,
        permissions={"bookings.view": "all"},
    )
    desk_copy = ScheduledNotification.objects.get(
        appointment=first_request, type=Type.MASTER_BOOKING_REQUEST, team_member=salon["desk"]
    )
    status, sent = _send(monkeypatch, desk_copy)
    assert status == ScheduledNotification.Status.SKIPPED and sent == []

    owner_copy = ScheduledNotification.objects.get(
        appointment=first_request, type=Type.MASTER_BOOKING_REQUEST, team_member=None
    )
    status, sent = _send(monkeypatch, owner_copy)
    assert sent[0].chat_id == OWNER_CHAT


@pytest.mark.django_db
def test_reminders_go_to_the_master_who_does_the_booking(salon):
    anna_booking = _book(salon, salon["anna_calendar"], 15, 893103)
    first_booking = _book(salon, salon["resource"], 10, 893104)
    assert _recipients(anna_booking, Type.MASTER_APPOINTMENT_REMINDER) == {"Anna"}
    assert _recipients(first_booking, Type.MASTER_APPOINTMENT_REMINDER) == {"owner"}
    # A booking made by a client: its master and the desk hear about it, the owner too.
    assert _recipients(anna_booking, Type.MASTER_CLIENT_BOOKED_APPOINTMENT) == {
        "owner",
        "Anna",
        "Desk",
    }


@pytest.mark.django_db
def test_each_person_gets_a_digest_of_what_they_may_see(salon, monkeypatch):
    _book(salon, salon["anna_calendar"], 15, 893105, day_offset=1)
    _book(salon, salon["resource"], 10, 893106, day_offset=1)
    digest_day = salon["tomorrow"] + timedelta(days=1)
    owner_digest = schedule_morning_digest(partner=salon["partner"], digest_date=digest_day)
    rows = ScheduledNotification.objects.filter(type=Type.MASTER_MORNING_DIGEST)
    assert {row.team_member.name if row.team_member else "owner" for row in rows} == {
        "owner",
        "Anna",
        "Desk",
    }
    _status, sent = _send(monkeypatch, rows.get(team_member=salon["anna"]))
    assert sent[0].chat_id == ANNA_CHAT
    assert "15:00" in sent[0].text and "10:00" not in sent[0].text
    _status, sent = _send(monkeypatch, owner_digest)
    assert "15:00" in sent[0].text and "10:00" in sent[0].text


@pytest.mark.django_db
def test_a_copy_does_not_continue_the_stale_reminders_or_count_as_a_failure(salon, monkeypatch):
    update_schedule_settings(
        actor=salon["owner"], partner=salon["partner"], confirmation_mode="manual"
    )
    request = _book(salon, salon["anna_calendar"], 15, 893107)
    stale_copy = ScheduledNotification.objects.get(
        appointment=request, type=Type.STALE_REQUESTED, team_member=salon["anna"]
    )
    _send(monkeypatch, stale_copy)
    assert not ScheduledNotification.objects.filter(
        appointment=request, type=Type.STALE_REQUESTED, stale_sequence=1
    ).exists()

    failing = ScheduledNotification.objects.get(
        appointment=request, type=Type.MASTER_BOOKING_REQUEST, team_member=salon["anna"]
    )
    monkeypatch.setattr(
        delivery,
        "_send_payload",
        lambda payload: DeliveryResult(success=False, failure_code="forbidden", terminal=True),
    )
    dispatch_notification(
        notification=failing,
        deliver=delivery.deliver_scheduled_notification,
        now=failing.due_at + timedelta(minutes=1),
    )
    failing.refresh_from_db()
    assert failing.status == ScheduledNotification.Status.FAILED
    assert failing.failed_visible_to_partner is False


@pytest.mark.django_db
def test_a_solo_master_gets_exactly_what_they_got_before(monkeypatch):
    solo = _partner("Solo Routing", bot_id=793009)
    identity = upsert_telegram_identity(telegram_user_id=893900, first_name="Solo")
    link = create_master_contact_link(actor=solo["owner"], partner=solo["partner"])
    bind_master_contact_from_start_payload(
        partner=solo["partner"], start_payload=link.start_payload, telegram_identity=identity
    )
    ensure_default_reminder_rules(partner=solo["partner"])
    booking = _book(solo, solo["resource"], 10, 893901)
    copies = ScheduledNotification.objects.filter(appointment=booking, team_member__isnull=False)
    assert not copies.exists()
    assert _recipients(booking, Type.MASTER_APPOINTMENT_REMINDER) == {"owner"}
