"""Guards found by the 2026-12-11 review: stale Telegram buttons, shared limits, parity rules.

Each test pins one rule that must hold in every channel (bot, admin, and the Mini App):
old buttons act only on what they showed, services refuse what the channels hide, and
limits live in the services rather than in one adapter.
"""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.actions import appointment_actions
from apps.appointments.client_booking import (
    available_requested_alternative_dates,
    reschedule_client_appointment,
)
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import (
    accept_appointment_proposal_option,
    create_appointment_change_proposal,
    propose_appointment_times,
)
from apps.appointments.services import (
    MAX_CLIENT_VISIBLE_TEXT_LENGTH,
    AppointmentServiceItemInput,
    available_appointment_status_targets,
    correct_final_appointment_status,
    create_manual_appointment,
    create_requested_appointment,
    transition_appointment_status,
)
from apps.bot.delivery import _bad_request_failure_code, _forbidden_failure_code
from apps.bot.master_change import (
    MasterChangeDraft,
    master_change_result_from_callback,
)
from apps.bot.master_workspace import (
    build_master_appointment_detail_reply,
    master_workspace_reply_from_callback_data,
)
from apps.catalog.services import create_service, create_service_category
from apps.clients.services import (
    create_manual_client_profile,
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.finance.models import Penalty, PenaltyApplication
from apps.finance.services import (
    apply_penalties_to_appointment,
    create_no_show_penalty_for_appointment,
    create_penalty,
    update_penalty_settings,
)
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import BookingResource
from apps.schedule.services import create_availability_window, update_schedule_settings


def _partner_context(suffix: str, telegram_user_id: int) -> dict:
    superuser = User.objects.filter(is_superuser=True).first() or User.objects.create_superuser(
        username="stale-root",
        password="secret",
    )
    created = create_partner_with_owner(
        actor=superuser,
        partner_name=f"Stale Partner {suffix}",
        owner_username=f"stale-owner-{suffix}",
        owner_password="secret",
    )
    resource = BookingResource.objects.get(partner=created.partner, is_default=True)
    category = create_service_category(actor=created.owner, partner=created.partner, name="Hair")
    service = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Cut",
        price_amount=40_000,
        duration_minutes=60,
    )
    identity = upsert_telegram_identity(telegram_user_id=telegram_user_id, first_name="Olha")
    client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    return {
        "partner": created.partner,
        "owner": created.owner,
        "resource": resource,
        "service": service,
        "client": client,
    }


@pytest.fixture
def ctx():
    return _partner_context("a", 991001)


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


def _client_request(context, appointment, *, hours_later: int):
    new_start = appointment.start_at + timedelta(hours=hours_later)
    create_availability_window(
        actor=context["owner"],
        partner=context["partner"],
        booking_resource=context["resource"],
        start_at=new_start - timedelta(hours=1),
        end_at=new_start + timedelta(hours=2),
    )
    reschedule_client_appointment(
        partner=context["partner"],
        client_profile=context["client"],
        appointment=appointment,
        start_at=new_start,
    )
    return AppointmentProposal.objects.filter(
        appointment=appointment,
        created_by__isnull=True,
    ).latest("created_at")


@pytest.mark.django_db
def test_old_accept_button_does_not_accept_a_newer_client_request(ctx):
    update_schedule_settings(actor=ctx["owner"], partner=ctx["partner"], confirmation_mode="manual")
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    original_start = appointment.start_at
    first = _client_request(ctx, appointment, hours_later=24)
    old_accept = f"mw:rqok:{first.id.hex}:u:1"
    second = _client_request(ctx, appointment, hours_later=48)

    reply = _press(ctx, old_accept)

    appointment.refresh_from_db()
    second.refresh_from_db()
    assert appointment.start_at == original_start
    assert second.status == AppointmentProposal.Status.PENDING
    assert "вже не чекає відповіді" in reply.text
    assert f"mw:rqok:{second.id.hex}:u:1" in _callbacks(reply)


@pytest.mark.django_db
def test_old_withdraw_button_does_not_withdraw_a_newer_proposal(ctx):
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    first = propose_appointment_times(
        actor=ctx["owner"],
        appointment=appointment,
        start_ats=[appointment.start_at + timedelta(days=1)],
    )
    second = propose_appointment_times(
        actor=ctx["owner"],
        appointment=appointment,
        start_ats=[appointment.start_at + timedelta(days=2)],
    )

    reply = _press(ctx, f"mw:pxc:{first.id.hex}:u:1")

    second.refresh_from_db()
    assert second.status == AppointmentProposal.Status.PENDING
    assert "вже не чекає відповіді клієнта" in reply.text


@pytest.mark.django_db
def test_parity_buttons_refuse_another_partners_ids(ctx):
    other = _partner_context("b", 991002)
    foreign = _appointment(other, start_in=timedelta(days=2))
    foreign_proposal = propose_appointment_times(
        actor=other["owner"],
        appointment=foreign,
        start_ats=[foreign.start_at + timedelta(days=1)],
    )

    for data in (
        f"mw:pxc:{foreign_proposal.id.hex}:u:1",
        f"mw:rqok:{foreign_proposal.id.hex}:u:1",
        f"mw:debt:{foreign.id.hex}:u:1",
        f"mw:debtgo:{foreign.id.hex}:00000000:u:1",
        f"mw:fix:{foreign.id.hex}:u:1",
        f"mw:fixto:{foreign.id.hex}:x:u:1",
    ):
        with pytest.raises(ValidationError):
            _press(ctx, data)

    foreign_proposal.refresh_from_db()
    assert foreign_proposal.status == AppointmentProposal.Status.PENDING


@pytest.mark.django_db
def test_future_appointment_cannot_be_corrected_to_completed_or_no_show(ctx):
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    transition_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.CANCELLED_BY_MASTER,
    )
    appointment.refresh_from_db()

    targets = available_appointment_status_targets(appointment=appointment)
    assert Appointment.Status.COMPLETED not in targets
    assert Appointment.Status.NO_SHOW not in targets
    assert Appointment.Status.CONFIRMED in targets
    for status in (Appointment.Status.NO_SHOW, Appointment.Status.COMPLETED):
        with pytest.raises(ValidationError):
            correct_final_appointment_status(
                actor=ctx["owner"],
                appointment=appointment,
                new_status=status,
                reason="Wrong button",
            )
    appointment.refresh_from_db()
    assert appointment.status == Appointment.Status.CANCELLED_BY_MASTER


@pytest.mark.django_db
def test_refused_correction_in_bot_shows_why_instead_of_a_generic_error(ctx):
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    transition_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.CANCELLED_BY_MASTER,
    )
    _appointment(ctx, start_in=timedelta(days=2), client=create_manual_client_profile(
        actor=ctx["owner"],
        partner=ctx["partner"],
        name="Took the slot",
    ))
    from apps.bot.master_parity import correct_status_reply

    reply = correct_status_reply(
        partner=ctx["partner"],
        actor=ctx["owner"],
        appointment_id=appointment.id,
        target_status=Appointment.Status.CONFIRMED,
        reason="Cancelled by mistake",
        return_period="u",
    )

    appointment.refresh_from_db()
    assert appointment.status == Appointment.Status.CANCELLED_BY_MASTER
    assert reply.wait_for_text is False
    assert "цей час уже зайнятий" in reply.text


@pytest.mark.django_db
def test_accepting_a_proposal_keeps_debts_applied_after_it_was_sent(ctx):
    update_penalty_settings(actor=ctx["owner"], partner=ctx["partner"], penalties_enabled=True)
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    proposal = create_appointment_change_proposal(
        actor=ctx["owner"],
        appointment=appointment,
        start_at=appointment.start_at,
        service_items=[AppointmentServiceItemInput(service=ctx["service"], price_amount=30_000)],
        client_comment="",
    )
    debt = create_penalty(
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_profile=ctx["client"],
        reason=Penalty.Reason.NO_SHOW,
        amount=5_000,
    )
    apply_penalties_to_appointment(actor=ctx["owner"], appointment=appointment, penalties=[debt])

    accept_appointment_proposal_option(
        client_profile=ctx["client"],
        option=proposal.options.get(),
    )

    appointment.refresh_from_db()
    assert appointment.service_total_amount == 30_000
    assert appointment.penalties_total_amount == 5_000
    assert appointment.total_amount == 35_000
    assert PenaltyApplication.objects.filter(
        appointment=appointment,
        status=PenaltyApplication.Status.ACTIVE,
    ).exists()


@pytest.mark.django_db
def test_direct_change_is_not_offered_while_a_proposal_waits(ctx):
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    propose_appointment_times(
        actor=ctx["owner"],
        appointment=appointment,
        start_ats=[appointment.start_at + timedelta(days=1)],
    )
    ctx["client"].bot_unreachable = True
    ctx["client"].save(update_fields=["bot_unreachable"])
    appointment.refresh_from_db()

    actions = appointment_actions(appointment)

    assert actions.can_change_directly is False
    assert actions.can_cancel_pending_proposal is True
    assert not any(data.startswith("ac:s:") for data in _callbacks(_detail(ctx, appointment)))


@pytest.mark.django_db
def test_change_draft_buttons_from_an_older_draft_are_refused(ctx):
    first = _appointment(ctx, start_in=timedelta(days=2))
    second = _appointment(ctx, start_in=timedelta(days=3))
    old = master_change_result_from_callback(
        partner=ctx["partner"],
        actor=ctx["owner"],
        data=f"ac:s:{first.id.hex}",
        draft=None,
    )
    old_send = next(data for data in _callbacks(old.reply) if data.startswith("ac:g:"))
    current = master_change_result_from_callback(
        partner=ctx["partner"],
        actor=ctx["owner"],
        data=f"ac:s:{second.id.hex}",
        draft=None,
    )
    stored = MasterChangeDraft.from_state(current.draft.to_state())
    assert stored.key == current.draft.key
    assert stored.key != old.draft.key

    with pytest.raises(ValidationError):
        master_change_result_from_callback(
            partner=ctx["partner"],
            actor=ctx["owner"],
            data=old_send,
            draft=stored,
        )
    assert not AppointmentProposal.objects.exists()
    assert all(len(data.encode()) <= 64 for data in _callbacks(current.reply))


@pytest.mark.django_db
def test_request_card_hides_propose_time_when_the_bot_cannot_reach_the_client(ctx):
    appointment = create_requested_appointment(
        actor=None,
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=ctx["client"],
        start_at=(timezone.now() + timedelta(days=2)).replace(minute=0, second=0, microsecond=0),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    assert any(data.startswith("mr:propose:") for data in _callbacks(_detail(ctx, appointment)))
    ctx["client"].bot_unreachable = True
    ctx["client"].save(update_fields=["bot_unreachable"])
    appointment.refresh_from_db()

    assert not any(data.startswith("mr:propose:") for data in _callbacks(_detail(ctx, appointment)))
    with pytest.raises(ValidationError):
        available_requested_alternative_dates(
            actor=ctx["owner"],
            partner=ctx["partner"],
            appointment=appointment,
            start_date=timezone.localdate(),
            days=7,
        )


@pytest.mark.django_db
def test_debt_confirmation_applies_nothing_when_the_debts_changed(ctx):
    update_penalty_settings(actor=ctx["owner"], partner=ctx["partner"], penalties_enabled=True)
    create_penalty(
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_profile=ctx["client"],
        reason=Penalty.Reason.NO_SHOW,
        amount=5_000,
    )
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    confirm = _press(ctx, f"mw:debt:{appointment.id.hex}:u:1")
    confirm_callback = next(data for data in _callbacks(confirm) if data.startswith("mw:debtgo:"))
    create_penalty(
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_profile=ctx["client"],
        reason=Penalty.Reason.LATE_ARRIVAL,
        amount=7_000,
    )

    again = _press(ctx, confirm_callback)

    assert not PenaltyApplication.objects.filter(appointment=appointment).exists()
    assert "Список боргів змінився" in again.text
    assert "120.00 UAH" in again.text
    applied = _press(ctx, next(data for data in _callbacks(again) if data.startswith("mw:debtgo:")))
    assert "До запису додано боргів: 2" in applied.text


@pytest.mark.django_db
def test_no_show_penalty_rechecks_the_status_under_the_lock(ctx):
    update_penalty_settings(actor=ctx["owner"], partner=ctx["partner"], penalties_enabled=True)
    appointment = _appointment(ctx, start_in=timedelta(hours=-3))
    transition_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.NO_SHOW,
    )
    stale_copy = Appointment.objects.get(id=appointment.id)
    correct_final_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.COMPLETED,
        reason="The client came",
    )

    with pytest.raises(ValidationError):
        create_no_show_penalty_for_appointment(actor=ctx["owner"], appointment=stale_copy)
    assert not Penalty.objects.filter(source_appointment=appointment).exists()


@pytest.mark.django_db
def test_services_refuse_out_of_range_prices_durations_and_long_texts(ctx):
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    for service_input in (
        AppointmentServiceItemInput(service=ctx["service"], price_amount=2_147_483_648),
        AppointmentServiceItemInput(service=ctx["service"], duration_minutes=24 * 60 + 1),
    ):
        with pytest.raises(ValidationError):
            create_appointment_change_proposal(
                actor=ctx["owner"],
                appointment=appointment,
                start_at=appointment.start_at,
                service_items=[service_input],
                client_comment="",
            )
    with pytest.raises(ValidationError):
        create_appointment_change_proposal(
            actor=ctx["owner"],
            appointment=appointment,
            start_at=appointment.start_at,
            service_items=[AppointmentServiceItemInput(service=ctx["service"])],
            client_comment="x" * (MAX_CLIENT_VISIBLE_TEXT_LENGTH + 1),
        )
    with pytest.raises(ValidationError):
        propose_appointment_times(
            actor=ctx["owner"],
            appointment=appointment,
            start_ats=[appointment.start_at + timedelta(days=1)],
            message="x" * (MAX_CLIENT_VISIBLE_TEXT_LENGTH + 1),
        )
    with pytest.raises(ValidationError):
        create_service(
            actor=ctx["owner"],
            partner=ctx["partner"],
            category=ctx["service"].category,
            name="All day and night",
            price_amount=1_000,
            duration_minutes=24 * 60 + 1,
        )
    assert not AppointmentProposal.objects.filter(appointment=appointment).exists()


def test_bot_price_input_refuses_amounts_the_database_cannot_hold():
    from apps.bot.master_change import _parse_price_and_duration

    assert _parse_price_and_duration("25000000") is None
    assert _parse_price_and_duration("21474836.47") == (2_147_483_647, None)
    assert _parse_price_and_duration("500 1441") is None


def test_deactivated_telegram_account_is_not_reported_as_a_block():
    method = MagicMock()
    forbidden = TelegramForbiddenError(method=method, message="Forbidden: user is deactivated")
    blocked = TelegramForbiddenError(
        method=method,
        message="Forbidden: bot was blocked by the user",
    )
    bad_request = TelegramBadRequest(method=method, message="Bad Request: user is deactivated")

    assert _forbidden_failure_code(forbidden) == "user_deactivated"
    assert _forbidden_failure_code(blocked) == "bot_blocked"
    assert _bad_request_failure_code(bad_request) == "user_deactivated"


def test_non_master_is_refused_on_master_callbacks_and_text_steps(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from apps.bot.routers import build_partner_router

    called = []
    monkeypatch.setattr("apps.bot.routers.master_telegram_contact_for_user", lambda **_kw: None)
    monkeypatch.setattr(
        "apps.bot.routers.master_workspace_reply_from_callback_data",
        lambda **_kw: called.append("mw"),
    )
    monkeypatch.setattr(
        "apps.bot.routers.master_change_result_from_callback",
        lambda **_kw: called.append("ac"),
    )
    monkeypatch.setattr("apps.bot.routers.correct_status_reply", lambda **_kw: called.append("fix"))
    monkeypatch.setattr(
        "apps.bot.routers.render_content_template",
        lambda **_kw: SimpleNamespace(body="invalid"),
    )
    router = build_partner_router()
    callbacks = {h.callback.__name__: h.callback for h in router.callback_query.handlers}
    messages = {h.callback.__name__: h.callback for h in router.message.handlers}
    partner = SimpleNamespace(default_language="uk")
    for name, data in (
        ("master_workspace_callback_handler", "mw:fixto:" + "a" * 32 + ":c:u:1"),
        ("master_workspace_callback_handler", "mw:rqok:" + "a" * 32 + ":u:1"),
        ("master_workspace_callback_handler", "mw:debtgo:" + "a" * 32 + ":00000000:u:1"),
        ("master_change_callback_handler", "ac:g:abcd1234"),
    ):
        callback = SimpleNamespace(
            data=data,
            from_user=SimpleNamespace(id=1),
            message=SimpleNamespace(edit_text=AsyncMock()),
            answer=AsyncMock(),
        )
        state = SimpleNamespace(
            clear=AsyncMock(),
            set_state=AsyncMock(),
            set_data=AsyncMock(),
            get_data=AsyncMock(return_value={}),
        )
        asyncio.run(callbacks[name](callback=callback, partner=partner, state=state))
    message = SimpleNamespace(text="reason", from_user=SimpleNamespace(id=1), answer=AsyncMock())
    state = SimpleNamespace(
        clear=AsyncMock(),
        get_data=AsyncMock(
            return_value={
                "master_workspace_message_appointment_id": "a" * 32,
                "master_workspace_message_period": "u",
                "master_workspace_message_page": 1,
                "master_workspace_correction_target": "completed",
            }
        ),
    )
    asyncio.run(
        messages["master_workspace_correction_handler"](
            message=message,
            partner=partner,
            state=state,
        )
    )

    assert called == []


@pytest.mark.django_db
def test_direct_change_restore_and_proposal_accept_take_the_booking_lock(ctx, monkeypatch):
    from apps.appointments.direct_changes import change_appointment_directly

    locked = []

    def fake_lock(booking_resource):
        locked.append(booking_resource.id)

    for module in ("services", "direct_changes", "proposals"):
        monkeypatch.setattr(
            f"apps.appointments.{module}.acquire_booking_resource_advisory_lock_if_supported",
            fake_lock,
        )

    manual = create_manual_client_profile(actor=ctx["owner"], partner=ctx["partner"], name="Ivan")
    direct = _appointment(ctx, start_in=timedelta(days=2), client=manual)
    locked.clear()
    change_appointment_directly(
        actor=ctx["owner"],
        appointment=direct,
        start_at=direct.start_at + timedelta(hours=2),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
        client_comment="",
    )
    assert locked == [ctx["resource"].id]

    restored = _appointment(ctx, start_in=timedelta(days=4))
    transition_appointment_status(
        actor=ctx["owner"],
        appointment=restored,
        new_status=Appointment.Status.CANCELLED_BY_MASTER,
    )
    locked.clear()
    correct_final_appointment_status(
        actor=ctx["owner"],
        appointment=restored,
        new_status=Appointment.Status.CONFIRMED,
        reason="Cancelled by mistake",
    )
    assert locked == [ctx["resource"].id]

    moved = _appointment(ctx, start_in=timedelta(days=6))
    proposal = propose_appointment_times(
        actor=ctx["owner"],
        appointment=moved,
        start_ats=[moved.start_at + timedelta(days=1)],
    )
    locked.clear()
    accept_appointment_proposal_option(client_profile=ctx["client"], option=proposal.options.get())
    assert locked == [ctx["resource"].id]


@pytest.mark.django_db
def test_old_change_draft_button_keeps_the_current_draft(ctx, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from apps.bot.routers import MASTER_CHANGE_STATE_KEY, build_partner_router

    first = _appointment(ctx, start_in=timedelta(days=2))
    second = _appointment(ctx, start_in=timedelta(days=4))
    old_draft = master_change_result_from_callback(
        partner=ctx["partner"], actor=ctx["owner"], data=f"ac:s:{first.id.hex}", draft=None
    ).draft
    current_draft = master_change_result_from_callback(
        partner=ctx["partner"], actor=ctx["owner"], data=f"ac:s:{second.id.hex}", draft=None
    ).draft
    monkeypatch.setattr(
        "apps.bot.routers.master_telegram_contact_for_user",
        lambda **_kw: SimpleNamespace(user=ctx["owner"]),
    )
    handler = next(
        h.callback
        for h in build_partner_router().callback_query.handlers
        if h.callback.__name__ == "master_change_callback_handler"
    )
    callback = SimpleNamespace(
        data=f"ac:g:{old_draft.key}",
        from_user=SimpleNamespace(id=1),
        message=SimpleNamespace(edit_text=AsyncMock()),
        answer=AsyncMock(),
    )
    state = SimpleNamespace(
        clear=AsyncMock(),
        set_state=AsyncMock(),
        set_data=AsyncMock(),
        get_data=AsyncMock(return_value={MASTER_CHANGE_STATE_KEY: current_draft.to_state()}),
    )

    asyncio.run(handler(callback=callback, partner=ctx["partner"], state=state))

    state.clear.assert_not_awaited()
    state.set_data.assert_not_awaited()
    callback.message.edit_text.assert_not_awaited()
    assert callback.answer.await_args.kwargs["show_alert"] is True
    assert not AppointmentProposal.objects.exists()


@pytest.mark.django_db
def test_unchanged_long_comment_and_catalog_values_do_not_block_a_change(ctx):
    manual = create_manual_client_profile(actor=ctx["owner"], partner=ctx["partner"], name="Ira")
    appointment = _appointment(ctx, start_in=timedelta(days=3), client=manual)
    Appointment.objects.filter(id=appointment.id).update(client_comment="x" * 1500)
    started = master_change_result_from_callback(
        partner=ctx["partner"], actor=ctx["owner"], data=f"ac:s:{appointment.id.hex}", draft=None
    )
    key = started.draft.key
    prompt = master_change_result_from_callback(
        partner=ctx["partner"], actor=ctx["owner"], data=f"ac:p:{key}:0", draft=started.draft
    )
    from apps.bot.master_change import apply_master_change_input

    priced = apply_master_change_input(
        partner=ctx["partner"], actor=ctx["owner"], draft=prompt.draft, text="450"
    )

    saved = master_change_result_from_callback(
        partner=ctx["partner"], actor=ctx["owner"], data=f"ac:g:{key}", draft=priced.draft
    )

    appointment.refresh_from_db()
    assert saved.draft is None
    assert appointment.service_total_amount == 45_000

    from apps.catalog.models import Service

    Service.objects.filter(id=ctx["service"].id).update(duration_minutes=24 * 60 + 30)
    ctx["service"].refresh_from_db()
    long_visit = _appointment(ctx, start_in=timedelta(days=8))
    assert long_visit.end_at - long_visit.start_at == timedelta(minutes=24 * 60 + 30)


@pytest.mark.django_db
def test_proposal_screens_show_the_total_with_current_debts(ctx):
    from apps.bot.delivery import _change_proposal_template_context

    update_penalty_settings(actor=ctx["owner"], partner=ctx["partner"], penalties_enabled=True)
    appointment = _appointment(ctx, start_in=timedelta(days=2))
    proposal = create_appointment_change_proposal(
        actor=ctx["owner"],
        appointment=appointment,
        start_at=appointment.start_at,
        service_items=[AppointmentServiceItemInput(service=ctx["service"], price_amount=30_000)],
        client_comment="",
    )
    debt = create_penalty(
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_profile=ctx["client"],
        reason=Penalty.Reason.NO_SHOW,
        amount=5_000,
    )
    apply_penalties_to_appointment(actor=ctx["owner"], appointment=appointment, penalties=[debt])
    proposal = AppointmentProposal.objects.select_related("appointment").get(id=proposal.id)

    context = _change_proposal_template_context(
        proposal=proposal,
        option=proposal.options.get(),
    )

    assert context["total"] == "350.00 UAH"


def _no_show_with_penalty(context):
    update_penalty_settings(
        actor=context["owner"],
        partner=context["partner"],
        penalties_enabled=True,
        no_show_penalty_amount=5_000,
    )
    appointment = _appointment(context, start_in=timedelta(hours=-3))
    transition_appointment_status(
        actor=context["owner"],
        appointment=appointment,
        new_status=Appointment.Status.NO_SHOW,
    )
    appointment.refresh_from_db()
    penalty = create_no_show_penalty_for_appointment(
        actor=context["owner"],
        appointment=appointment,
    )
    return appointment, penalty


@pytest.mark.django_db
def test_corrected_no_show_offers_to_waive_its_penalty_in_the_bot(ctx):
    appointment, penalty = _no_show_with_penalty(ctx)
    assert appointment_actions(appointment).outdated_penalties == ()

    correct_final_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.COMPLETED,
        reason="The client came after all",
    )
    appointment.refresh_from_db()
    assert [p.id for p in appointment_actions(appointment).outdated_penalties] == [penalty.id]

    detail = _detail(ctx, appointment)
    assert "уже не відповідає виправленому статусу" in detail.text
    offer = f"mw:pwv:{penalty.id.hex}:u:1"
    assert offer in _callbacks(detail)
    confirm = _press(ctx, offer)
    assert "Списати штраф" in confirm.text
    done = _press(ctx, f"mw:pwvgo:{penalty.id.hex}:u:1")

    penalty.refresh_from_db()
    assert penalty.status == Penalty.Status.WAIVED
    assert "Штраф списано" in done.text
    assert offer not in _callbacks(done)
    assert appointment_actions(appointment).outdated_penalties == ()


@pytest.mark.django_db
def test_waive_offer_is_refused_once_the_status_supports_the_penalty_again(ctx):
    from apps.finance.services import waive_penalty_no_longer_matching_status

    appointment, penalty = _no_show_with_penalty(ctx)
    correct_final_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.COMPLETED,
        reason="Mistake",
    )
    stale_button = f"mw:pwvgo:{penalty.id.hex}:u:1"
    correct_final_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.NO_SHOW,
        reason="It was a no-show after all",
    )

    reply = _press(ctx, stale_button)
    with pytest.raises(ValidationError):
        waive_penalty_no_longer_matching_status(actor=ctx["owner"], penalty=penalty)

    penalty.refresh_from_db()
    assert penalty.status == Penalty.Status.UNPAID
    assert "уже не потребує рішення" in reply.text


@pytest.mark.django_db
def test_corrected_no_show_offers_to_waive_its_penalty_in_admin(ctx, client):
    from django.urls import reverse

    appointment, penalty = _no_show_with_penalty(ctx)
    correct_final_appointment_status(
        actor=ctx["owner"],
        appointment=appointment,
        new_status=Appointment.Status.COMPLETED,
        reason="The client came after all",
    )
    client.force_login(ctx["owner"])
    change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
    waive_url = reverse(
        "admin:appointments_appointment_waive_outdated_penalty",
        args=[appointment.id, penalty.id],
    )

    card = client.get(change_url).content.decode()
    assert waive_url in card
    assert card.index(waive_url) < card.index('id="appointment_form"')
    assert client.post(waive_url).status_code == 302

    penalty.refresh_from_db()
    assert penalty.status == Penalty.Status.WAIVED
    assert waive_url not in client.get(change_url).content.decode()
