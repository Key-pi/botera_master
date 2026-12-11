"""The master's Telegram workspace offers the admin-only operations through the same services."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.client_booking import reschedule_client_appointment
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import propose_appointment_times
from apps.appointments.services import (
    AppointmentServiceItemInput,
    create_manual_appointment,
    transition_appointment_status,
)
from apps.audit.models import AuditEvent
from apps.bot.master_change import (
    MasterChangeDraft,
    apply_master_change_input,
    master_change_result_from_callback,
)
from apps.bot.master_parity import MASTER_WORKSPACE_INPUT_CORRECTION, client_request_markup
from apps.bot.master_workspace import (
    build_master_appointment_detail_reply,
    master_workspace_reply_from_callback_data,
)
from apps.bot.routers import MasterWorkspaceCorrectionFlowState, build_partner_router
from apps.catalog.services import create_service, create_service_category
from apps.clients.services import (
    create_manual_client_profile,
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.finance.models import Penalty, PenaltyApplication
from apps.finance.services import create_penalty, update_penalty_settings
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import BookingResource
from apps.schedule.services import create_availability_window


@pytest.fixture
def bot_parity():
    superuser = User.objects.create_superuser(username="bot-parity-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Bot Parity Partner",
        owner_username="bot-parity-owner",
        owner_password="secret",
    )
    resource = BookingResource.objects.get(partner=created.partner, is_default=True)
    category = create_service_category(actor=created.owner, partner=created.partner, name="Nails")
    service = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Manicure",
        price_amount=50_000,
        duration_minutes=60,
    )
    identity = upsert_telegram_identity(telegram_user_id=881001, first_name="Daria")
    client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    return {
        "superuser": superuser,
        "partner": created.partner,
        "owner": created.owner,
        "resource": resource,
        "service": service,
        "client": client,
    }


def _appointment(context, *, start_in: timedelta, client=None) -> Appointment:
    return create_manual_appointment(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        client_profile=client or context["client"],
        start_at=(timezone.now() + start_in).replace(minute=0, second=0, microsecond=0),
        service_items=[AppointmentServiceItemInput(service=context["service"])],
    )


def _detail(context, appointment):
    return build_master_appointment_detail_reply(
        partner=context["partner"],
        actor=context["owner"],
        appointment_id=appointment.id,
        return_period="u",
    )


def _callbacks(reply) -> list[str]:
    return [
        button.callback_data
        for row in reply.reply_markup.inline_keyboard
        for button in row
        if button.callback_data
    ]


def _press(context, data):
    return master_workspace_reply_from_callback_data(
        partner=context["partner"],
        actor=context["owner"],
        data=data,
    )


def _callback_with(reply, prefix: str) -> str:
    return next(data for data in _callbacks(reply) if data.startswith(prefix))


@pytest.mark.django_db
def test_master_accepts_and_declines_client_reschedule_request_in_bot(bot_parity):
    from apps.schedule.services import update_schedule_settings

    update_schedule_settings(
        actor=bot_parity["owner"],
        partner=bot_parity["partner"],
        confirmation_mode="manual",
    )
    appointment = _appointment(bot_parity, start_in=timedelta(days=2))
    new_start = appointment.start_at + timedelta(days=1)
    create_availability_window(
        actor=bot_parity["owner"],
        partner=bot_parity["partner"],
        booking_resource=bot_parity["resource"],
        start_at=new_start - timedelta(hours=1),
        end_at=new_start + timedelta(hours=3),
    )
    result = reschedule_client_appointment(
        partner=bot_parity["partner"],
        client_profile=bot_parity["client"],
        appointment=appointment,
        start_at=new_start,
    )
    assert getattr(result, "proposal", None) is not None or AppointmentProposal.objects.filter(
        appointment=appointment,
        created_by__isnull=True,
    ).exists()

    request = AppointmentProposal.objects.get(appointment=appointment, created_by__isnull=True)
    detail = _detail(bot_parity, appointment)
    assert "Клієнт просить перенести запис" in detail.text
    markup = client_request_markup(proposal_id=request.id, language="uk")
    markup_callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert markup_callbacks == [
        f"mw:rqok:{request.id.hex}:u:1",
        f"mw:rqno:{request.id.hex}:u:1",
    ]
    assert f"mw:rqok:{request.id.hex}:u:1" in _callbacks(detail)

    accepted = _press(bot_parity, _callback_with(detail, "mw:rqok:"))

    appointment.refresh_from_db()
    assert appointment.start_at == new_start
    assert "Перенесення прийнято" in accepted.text
    assert not any(data.startswith("mw:rqok:") for data in _callbacks(accepted))


@pytest.mark.django_db
def test_master_withdraws_pending_proposal_in_bot(bot_parity):
    appointment = _appointment(bot_parity, start_in=timedelta(days=2))
    proposal = propose_appointment_times(
        actor=bot_parity["owner"],
        appointment=appointment,
        start_ats=[appointment.start_at + timedelta(days=1)],
    )
    detail = _detail(bot_parity, appointment)
    assert "Ваша пропозиція чекає відповіді клієнта" in detail.text

    reply = _press(bot_parity, _callback_with(detail, "mw:pxc:"))

    proposal.refresh_from_db()
    assert proposal.status == AppointmentProposal.Status.CANCELLED
    assert "Пропозицію відкликано" in reply.text


@pytest.mark.django_db
def test_master_changes_services_directly_for_client_without_telegram(bot_parity):
    manual = create_manual_client_profile(
        actor=bot_parity["owner"],
        partner=bot_parity["partner"],
        name="Phone client",
    )
    appointment = _appointment(bot_parity, start_in=timedelta(days=3), client=manual)
    detail = _detail(bot_parity, appointment)
    entry = _callback_with(detail, "ac:s:")

    started = master_change_result_from_callback(
        partner=bot_parity["partner"],
        actor=bot_parity["owner"],
        data=entry,
        draft=None,
    )
    assert "збережуться одразу" in started.reply.text
    prompt = master_change_result_from_callback(
        partner=bot_parity["partner"],
        actor=bot_parity["owner"],
        data=f"ac:p:{started.draft.key}:0",
        draft=MasterChangeDraft.from_state(started.draft.to_state()),
    )
    priced = apply_master_change_input(
        partner=bot_parity["partner"],
        actor=bot_parity["owner"],
        draft=prompt.draft,
        text="450",
    )
    saved = master_change_result_from_callback(
        partner=bot_parity["partner"],
        actor=bot_parity["owner"],
        data=f"ac:g:{priced.draft.key}",
        draft=priced.draft,
    )

    appointment.refresh_from_db()
    assert saved.draft is None
    assert "Клієнта не повідомлено" in saved.reply.text
    assert appointment.total_amount == 45_000
    assert not AppointmentProposal.objects.filter(appointment=appointment).exists()
    assert AuditEvent.objects.filter(
        partner=bot_parity["partner"],
        event_type="appointment.changed_directly",
    ).exists()


@pytest.mark.django_db
def test_master_adds_client_debts_to_appointment_in_bot(bot_parity):
    update_penalty_settings(
        actor=bot_parity["owner"],
        partner=bot_parity["partner"],
        penalties_enabled=True,
    )
    debt = create_penalty(
        actor=bot_parity["owner"],
        partner=bot_parity["partner"],
        client_profile=bot_parity["client"],
        reason=Penalty.Reason.NO_SHOW,
        amount=5_000,
    )
    appointment = _appointment(bot_parity, start_in=timedelta(days=2))
    detail = _detail(bot_parity, appointment)
    debt_callback = _callback_with(detail, "mw:debt:")
    assert any(
        "50.00 UAH" in button.text
        for row in detail.reply_markup.inline_keyboard
        for button in row
    )

    confirm = _press(bot_parity, debt_callback)
    applied = _press(bot_parity, _callback_with(confirm, "mw:debtgo:"))

    assert "До запису додано боргів: 1" in applied.text
    assert PenaltyApplication.objects.filter(
        penalty=debt,
        appointment=appointment,
        status=PenaltyApplication.Status.ACTIVE,
    ).exists()
    appointment.refresh_from_db()
    assert appointment.total_amount == 55_000
    assert not any(data.startswith("mw:debt:") for data in _callbacks(applied))


@pytest.mark.django_db
def test_master_corrects_final_status_with_reason_in_bot(bot_parity):
    appointment = _appointment(bot_parity, start_in=timedelta(hours=-3))
    transition_appointment_status(
        actor=bot_parity["owner"],
        appointment=appointment,
        new_status=Appointment.Status.NO_SHOW,
    )
    detail = _detail(bot_parity, appointment)

    targets = _press(bot_parity, _callback_with(detail, "mw:fix:"))
    completed_callback = f"mw:fixto:{appointment.id.hex}:c:u:1"
    assert completed_callback in _callbacks(targets)
    prompt = _press(bot_parity, completed_callback)
    assert prompt.wait_for_text is True
    assert prompt.input_mode == MASTER_WORKSPACE_INPUT_CORRECTION
    assert prompt.input_value == Appointment.Status.COMPLETED

    from apps.bot.master_parity import correct_status_reply

    empty = correct_status_reply(
        partner=bot_parity["partner"],
        actor=bot_parity["owner"],
        appointment_id=appointment.id,
        target_status=Appointment.Status.COMPLETED,
        reason="   ",
        return_period="u",
    )
    assert empty.wait_for_text is True
    done = correct_status_reply(
        partner=bot_parity["partner"],
        actor=bot_parity["owner"],
        appointment_id=appointment.id,
        target_status=Appointment.Status.COMPLETED,
        reason="Client came late, marked by mistake",
        return_period="u",
    )

    appointment.refresh_from_db()
    assert appointment.status == Appointment.Status.COMPLETED
    assert "Статус виправлено" in done.text
    assert AuditEvent.objects.filter(
        partner=bot_parity["partner"],
        event_type="appointment.status_corrected",
        reason="Client came late, marked by mistake",
    ).exists()


def test_correction_callback_enters_reason_input_state(monkeypatch):
    appointment_id = "5fd8e2f7632849358d40b8fb6af777cd"
    reply = SimpleNamespace(
        text="Надішліть причину",
        reply_markup=SimpleNamespace(inline_keyboard=[]),
        wait_for_text=True,
        appointment_id=UUID(appointment_id),
        return_period="u",
        return_page=1,
        input_mode=MASTER_WORKSPACE_INPUT_CORRECTION,
        input_value="completed",
    )
    callback = SimpleNamespace(
        data=f"mw:fixto:{appointment_id}:c:u:1",
        from_user=SimpleNamespace(id=771001),
        message=SimpleNamespace(edit_text=AsyncMock()),
        answer=AsyncMock(),
    )
    state = SimpleNamespace(clear=AsyncMock(), set_state=AsyncMock(), set_data=AsyncMock())
    monkeypatch.setattr(
        "apps.bot.routers.master_telegram_contact_for_user",
        lambda **_kwargs: SimpleNamespace(user=SimpleNamespace()),
    )
    monkeypatch.setattr(
        "apps.bot.routers.master_workspace_reply_from_callback_data",
        lambda **_kwargs: reply,
    )
    handler = next(
        handler.callback
        for handler in build_partner_router().callback_query.handlers
        if handler.callback.__name__ == "master_workspace_callback_handler"
    )

    asyncio.run(
        handler(callback=callback, partner=SimpleNamespace(default_language="uk"), state=state)
    )

    state.set_state.assert_awaited_once_with(MasterWorkspaceCorrectionFlowState.waiting_for_text)
    state.set_data.assert_awaited_once_with(
        {
            "master_workspace_message_appointment_id": appointment_id,
            "master_workspace_message_period": "u",
            "master_workspace_message_page": 1,
            "master_workspace_correction_target": "completed",
        }
    )
