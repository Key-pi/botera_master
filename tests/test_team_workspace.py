"""Salon team in the bot: each person works by their role (SALONS_PLAN.md, phase 3 part 2)."""

from datetime import datetime, time

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from apps.appointments.client_booking import confirm_client_booking
from apps.appointments.models import Appointment
from apps.appointments.services import transition_appointment_status
from apps.bot.master_workspace import (
    PERIOD_REQUESTS,
    PERIOD_TODAY,
    PERIOD_TOMORROW,
    build_master_appointment_detail_reply,
    build_master_appointment_list_reply,
    build_master_workspace_reply,
)
from apps.bot.routers import _master_callback_result_from_data
from apps.bot.selectors import StaffContact, staff_contact_for_user
from apps.bot.services import handle_start_command
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.schedule.services import (
    create_availability_template,
    create_availability_window,
    create_master,
    update_schedule_settings,
)
from apps.team.services import (
    add_team_member,
    create_role,
    create_team_invite,
    ensure_preset_roles,
    update_team_member,
)
from tests.app_api_support import _partner, token_keys  # noqa: F401


@pytest.fixture
def salon():
    context = _partner("Workspace Salon", bot_id=790001)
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
    context.update(
        administrator=administrator,
        master_role=master_role,
        anna_calendar=anna_calendar,
        anna=_joined(context, "Anna", master_role, anna_calendar, 891001),
        desk=_joined(context, "Desk", administrator, None, 891002),
    )
    # Requests: one for the first master, one for Anna.
    update_schedule_settings(actor=owner, partner=partner, confirmation_mode="manual")
    context["first_request"] = _book(context, context["resource"], 10, 891101)
    context["anna_request"] = _book(context, anna_calendar, 15, 891102)
    return context


def _joined(context, name, role, calendar, telegram_user_id):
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
    member.refresh_from_db()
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


def _callbacks(reply):
    return [b.callback_data for row in reply.reply_markup.inline_keyboard for b in row]


@pytest.mark.django_db
def test_a_member_who_joined_is_staff_in_the_bot(salon):
    staff = staff_contact_for_user(partner=salon["partner"], telegram_user_id=891001)
    assert isinstance(staff, StaffContact) and staff.user == salon["anna"].user
    update_team_member(
        actor=salon["owner"],
        member=salon["anna"],
        name="Anna",
        role=salon["master_role"],
        booking_resource=salon["anna_calendar"],
        is_active=False,
    )
    assert staff_contact_for_user(partner=salon["partner"], telegram_user_id=891001) is None


@pytest.mark.django_db
def test_a_master_sees_and_decides_only_their_own_requests(salon):
    anna = salon["anna"].user
    main = build_master_workspace_reply(partner=salon["partner"], actor=anna)
    assert "mw:lang" not in _callbacks(main)  # the salon's language is not hers to change
    requests = build_master_appointment_list_reply(
        partner=salon["partner"], actor=anna, period=PERIOD_REQUESTS
    )
    listed = _callbacks(requests)
    assert any(salon["anna_request"].id.hex in data for data in listed)
    assert not any(salon["first_request"].id.hex in data for data in listed)
    tomorrow = build_master_appointment_list_reply(
        partner=salon["partner"], actor=anna, period=PERIOD_TOMORROW
    )
    assert not any(salon["first_request"].id.hex in data for data in _callbacks(tomorrow))

    with pytest.raises(ValidationError):
        build_master_appointment_detail_reply(
            partner=salon["partner"],
            actor=anna,
            appointment_id=salon["first_request"].id,
            return_period=PERIOD_REQUESTS,
        )
    with pytest.raises(ValidationError):
        _master_callback_result_from_data(
            partner=salon["partner"], actor=anna, data=f"mr:view:{salon['first_request'].id.hex}"
        )
    with pytest.raises(PermissionDenied):
        transition_appointment_status(
            actor=anna,
            appointment=salon["first_request"],
            new_status=Appointment.Status.CONFIRMED,
        )

    result = _master_callback_result_from_data(
        partner=salon["partner"], actor=anna, data=f"mr:confirm:{salon['anna_request'].id.hex}"
    )
    assert result.reply.text
    salon["anna_request"].refresh_from_db()
    assert salon["anna_request"].status == Appointment.Status.CONFIRMED


@pytest.mark.django_db
def test_the_front_desk_works_on_every_master_but_not_the_salon_settings(salon):
    desk = salon["desk"].user
    requests = _callbacks(
        build_master_appointment_list_reply(
            partner=salon["partner"], actor=desk, period=PERIOD_REQUESTS
        )
    )
    assert any(salon["first_request"].id.hex in data for data in requests)
    assert any(salon["anna_request"].id.hex in data for data in requests)
    detail = build_master_appointment_detail_reply(
        partner=salon["partner"],
        actor=desk,
        appointment_id=salon["first_request"].id,
        return_period=PERIOD_REQUESTS,
    )
    assert any(data.startswith("mr:confirm:") for data in _callbacks(detail))
    transition_appointment_status(
        actor=desk,
        appointment=salon["first_request"],
        new_status=Appointment.Status.CONFIRMED,
    )
    assert "mw:lang" not in _callbacks(
        build_master_workspace_reply(partner=salon["partner"], actor=desk)
    )


@pytest.mark.django_db
def test_a_role_that_only_looks_gets_no_action_buttons(salon):
    viewer = create_role(
        actor=salon["owner"],
        partner=salon["partner"],
        name="Viewer",
        permissions={"bookings.view": "all"},
    )
    member = _joined(salon, "Viewer", viewer, None, 891003)
    detail = build_master_appointment_detail_reply(
        partner=salon["partner"],
        actor=member.user,
        appointment_id=salon["anna_request"].id,
        return_period=PERIOD_REQUESTS,
    )
    assert not any(data.startswith(("mr:confirm", "mr:decline")) for data in _callbacks(detail))
    with pytest.raises(PermissionDenied):
        transition_appointment_status(
            actor=member.user,
            appointment=salon["anna_request"],
            new_status=Appointment.Status.CANCELLED_BY_MASTER,
        )


@pytest.mark.django_db
def test_working_hours_follow_the_role(salon):
    anna = salon["anna"].user
    day = salon["tomorrow"]
    zone = salon["zone"]
    create_availability_window(
        actor=anna,
        partner=salon["partner"],
        booking_resource=salon["anna_calendar"],
        start_at=datetime.combine(day, time(20, 0), tzinfo=zone),
        end_at=datetime.combine(day, time(21, 0), tzinfo=zone),
    )
    with pytest.raises(PermissionDenied):
        create_availability_window(
            actor=anna,
            partner=salon["partner"],
            booking_resource=salon["resource"],
            start_at=datetime.combine(day, time(20, 0), tzinfo=zone),
            end_at=datetime.combine(day, time(21, 0), tzinfo=zone),
        )
    # Shared weekly templates belong to every master: not for an "own calendar" role.
    with pytest.raises(PermissionDenied):
        create_availability_template(
            actor=anna, partner=salon["partner"], name="Week", is_active=True, sort_order=1
        )
    create_availability_template(
        actor=salon["desk"].user,
        partner=salon["partner"],
        name="Week",
        is_active=True,
        sort_order=1,
    )


@pytest.mark.django_db
def test_the_owner_keeps_seeing_every_master(salon):
    lists = _callbacks(
        build_master_appointment_list_reply(
            partner=salon["partner"], actor=salon["owner"], period=PERIOD_REQUESTS
        )
    )
    assert any(salon["first_request"].id.hex in data for data in lists)
    assert any(salon["anna_request"].id.hex in data for data in lists)
    assert "mw:lang" in _callbacks(
        build_master_workspace_reply(partner=salon["partner"], actor=salon["owner"])
    )
    assert build_master_appointment_list_reply(
        partner=salon["partner"], actor=salon["owner"], period=PERIOD_TODAY
    ).text
