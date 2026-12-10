"""One rule per operation, whichever channel (admin, calendar, master bot) asks."""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.actions import appointment_actions
from apps.appointments.client_booking import create_master_reschedule_proposal
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import propose_appointment_times
from apps.appointments.services import (
    AppointmentServiceItemInput,
    create_manual_appointment,
    transition_appointment_status,
)
from apps.audit.models import AuditEvent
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
    create_late_cancel_penalty_for_appointment,
    create_penalty,
    update_penalty_settings,
)
from apps.notifications.models import ScheduledNotification
from apps.notifications.services import DeliveryResult, resend_failed_notification
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import BookingResource


@pytest.fixture
def parity():
    superuser = User.objects.create_superuser(username="parity-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Parity Partner",
        owner_username="parity-owner",
        owner_password="secret",
    )
    resource = BookingResource.objects.get(partner=created.partner, is_default=True)
    category = create_service_category(actor=created.owner, partner=created.partner, name="Hair")
    service = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Haircut",
        price_amount=40_000,
        duration_minutes=60,
    )
    identity = upsert_telegram_identity(telegram_user_id=770001, first_name="Oksana")
    client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    return {
        "superuser": superuser,
        "created": created,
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
        start_at=(timezone.now() + start_in).replace(second=0, microsecond=0),
        service_items=[AppointmentServiceItemInput(service=context["service"])],
    )


@pytest.mark.django_db
def test_time_proposal_accepts_any_free_future_time_in_every_channel(parity):
    appointment = _appointment(parity, start_in=timedelta(days=2))
    # No availability window exists, so this time is outside availability.
    outside_availability = appointment.start_at + timedelta(days=1)

    from_admin = propose_appointment_times(
        actor=parity["owner"],
        appointment=appointment,
        start_ats=[outside_availability],
    )
    from_bot = create_master_reschedule_proposal(
        actor=parity["owner"],
        partner=parity["partner"],
        appointment=appointment,
        selected_start_ats=[outside_availability + timedelta(hours=2)],
    )

    assert from_admin.type == AppointmentProposal.Type.RESCHEDULE_CONFIRMED
    assert from_bot.type == AppointmentProposal.Type.RESCHEDULE_CONFIRMED
    from_admin.refresh_from_db()
    assert from_admin.status == AppointmentProposal.Status.SUPERSEDED


@pytest.mark.django_db
def test_time_proposal_refusals_are_shared(parity):
    appointment = _appointment(parity, start_in=timedelta(days=2))
    other = _appointment(parity, start_in=timedelta(days=3))

    with pytest.raises(ValidationError, match="occupied"):
        propose_appointment_times(
            actor=parity["owner"],
            appointment=appointment,
            start_ats=[other.start_at],
        )
    with pytest.raises(ValidationError, match="different from the current"):
        propose_appointment_times(
            actor=parity["owner"],
            appointment=appointment,
            start_ats=[appointment.start_at],
        )
    with pytest.raises(ValidationError, match="future"):
        propose_appointment_times(
            actor=parity["owner"],
            appointment=appointment,
            start_ats=[timezone.now() - timedelta(hours=1)],
        )

    started = _appointment(parity, start_in=timedelta(hours=-2))
    manual_client = create_manual_client_profile(
        actor=parity["owner"],
        partner=parity["partner"],
        name="No Telegram",
    )
    manual = _appointment(parity, start_in=timedelta(days=4), client=manual_client)
    for refused in (started, manual):
        assert appointment_actions(refused).can_propose_time is False
        with pytest.raises(ValidationError, match="request or a future confirmed"):
            propose_appointment_times(
                actor=parity["owner"],
                appointment=refused,
                start_ats=[refused.start_at + timedelta(days=5)],
            )


@pytest.mark.django_db
def test_appointment_actions_for_typical_states(parity):
    future = appointment_actions(_appointment(parity, start_in=timedelta(days=2)))
    assert future.can_propose_time and future.can_propose_changes
    assert not future.can_change_directly
    assert future.can_message_client
    assert future.status_targets == (Appointment.Status.CANCELLED_BY_MASTER,)

    manual_client = create_manual_client_profile(
        actor=parity["owner"],
        partner=parity["partner"],
        name="Manual",
    )
    manual = appointment_actions(
        _appointment(parity, start_in=timedelta(days=3), client=manual_client)
    )
    assert manual.can_change_directly and not manual.can_propose_changes
    assert not manual.can_message_client


@pytest.mark.django_db
def test_master_late_cancel_penalty_in_admin_and_bot(parity, client):
    update_penalty_settings(
        actor=parity["owner"],
        partner=parity["partner"],
        penalties_enabled=True,
        late_cancel_penalty_amount=5_000,
    )
    appointment = _appointment(parity, start_in=timedelta(hours=2))
    client.force_login(parity["owner"])

    response = client.post(
        reverse("admin:appointments_appointment_status", args=[appointment.id]),
        {"new_status": Appointment.Status.CANCELLED_BY_MASTER, "reason": "Client called"},
    )

    penalty_url = reverse(
        "admin:appointments_appointment_late_cancel_penalty",
        args=[appointment.id],
    )
    assert response.status_code == 302
    assert response["Location"] == penalty_url
    appointment.refresh_from_db()
    actions = appointment_actions(appointment)
    assert actions.late_cancel_penalty is not None

    detail = build_master_appointment_detail_reply(
        partner=parity["partner"],
        actor=parity["owner"],
        appointment_id=appointment.id,
        return_period="u",
    )
    late_cancel_button = next(
        button
        for row in detail.reply_markup.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("mw:lcpen:")
    )
    assert "50.00" in late_cancel_button.text
    confirm = master_workspace_reply_from_callback_data(
        partner=parity["partner"],
        actor=parity["owner"],
        data=late_cancel_button.callback_data,
    )
    create_callback = confirm.reply_markup.inline_keyboard[0][0].callback_data
    created = master_workspace_reply_from_callback_data(
        partner=parity["partner"],
        actor=parity["owner"],
        data=create_callback,
    )

    assert "Штраф за пізнє скасування створено" in created.text
    penalty = Penalty.objects.get(source_appointment=appointment)
    assert penalty.reason == Penalty.Reason.LATE_CANCEL
    assert penalty.amount == 5_000
    assert appointment_actions(appointment).late_cancel_penalty is None
    with pytest.raises(ValidationError):
        create_late_cancel_penalty_for_appointment(
            actor=parity["owner"],
            appointment=appointment,
        )


@pytest.mark.django_db
def test_late_cancel_penalty_is_not_offered_before_the_deadline(parity):
    update_penalty_settings(
        actor=parity["owner"],
        partner=parity["partner"],
        penalties_enabled=True,
    )
    appointment = _appointment(parity, start_in=timedelta(days=3))
    transition_appointment_status(
        actor=parity["owner"],
        appointment=appointment,
        new_status=Appointment.Status.CANCELLED_BY_MASTER,
    )
    appointment.refresh_from_db()

    assert appointment_actions(appointment).late_cancel_penalty is None
    with pytest.raises(ValidationError, match="not cancelled late"):
        create_late_cancel_penalty_for_appointment(actor=parity["owner"], appointment=appointment)


@pytest.mark.django_db
def test_admin_withdraws_pending_proposal_and_settles_applied_penalties(parity, client):
    update_penalty_settings(
        actor=parity["owner"],
        partner=parity["partner"],
        penalties_enabled=True,
    )
    appointment = _appointment(parity, start_in=timedelta(days=2))
    old_debt = create_penalty(
        actor=parity["owner"],
        partner=parity["partner"],
        client_profile=parity["client"],
        reason=Penalty.Reason.NO_SHOW,
        amount=3_000,
    )
    apply_penalties_to_appointment(
        actor=parity["owner"],
        appointment=appointment,
        penalties=[old_debt],
    )
    proposal = propose_appointment_times(
        actor=parity["owner"],
        appointment=appointment,
        start_ats=[appointment.start_at + timedelta(days=1)],
    )
    client.force_login(parity["owner"])
    change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
    cancel_url = reverse("admin:appointments_appointment_cancel_proposal", args=[appointment.id])
    settle_url = reverse("admin:appointments_appointment_settle_penalties", args=[appointment.id])
    message_url = reverse(
        "admin:messaging_conversationmessage_reply",
        args=[parity["client"].id],
    )

    card = client.get(change_url).content.decode()
    assert cancel_url in card and settle_url in card and message_url in card
    # The POST buttons must sit outside the appointment change form: browsers
    # ignore a nested <form>, so the button would submit the outer form.
    main_form_at = card.index('id="appointment_form"')
    assert card.index(cancel_url) < main_form_at
    assert card.index(settle_url) < main_form_at
    assert "430.00 UAH" in card  # 400.00 service + 30.00 applied penalty, in hryvnias
    assert ">43000<" not in card

    assert client.post(cancel_url).status_code == 302
    proposal.refresh_from_db()
    assert proposal.status == AppointmentProposal.Status.CANCELLED
    assert client.post(settle_url).status_code == 302
    old_debt.refresh_from_db()
    assert old_debt.status == Penalty.Status.PAID
    assert not PenaltyApplication.objects.filter(
        appointment=appointment,
        status=PenaltyApplication.Status.ACTIVE,
    ).exists()

    card = client.get(change_url).content.decode()
    assert cancel_url not in card and settle_url not in card


@pytest.mark.django_db
def test_resend_from_bot_and_admin_writes_the_same_audit(parity):
    appointment = _appointment(parity, start_in=timedelta(days=2))
    failed = ScheduledNotification.objects.create(
        partner=parity["partner"],
        appointment=appointment,
        client_profile=parity["client"],
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        due_at=timezone.now(),
        status=ScheduledNotification.Status.FAILED,
        failed_visible_to_partner=True,
        idempotency_key="parity-failed-reminder",
    )

    resend_failed_notification(
        actor=parity["owner"],
        notification=failed,
        deliver=lambda _notification: DeliveryResult(success=True),
    )

    assert AuditEvent.objects.filter(
        partner=parity["partner"],
        event_type="notification.resend_requested",
        target_id=str(failed.id),
    ).count() == 1


@pytest.mark.django_db
def test_partner_appointment_lists_and_booking_fields_are_shared(parity):
    from apps.appointments.client_booking import missing_booking_profile_fields
    from apps.appointments.selectors import (
        PARTNER_LIST_TODAY,
        PARTNER_LIST_TOMORROW,
        PARTNER_LIST_UPCOMING,
        partner_appointment_list,
    )
    from apps.schedule.services import update_schedule_settings

    soon = _appointment(parity, start_in=timedelta(days=5))
    upcoming = list(
        partner_appointment_list(partner=parity["partner"], period=PARTNER_LIST_UPCOMING)
    )
    assert soon in upcoming
    assert soon not in partner_appointment_list(
        partner=parity["partner"],
        period=PARTNER_LIST_TODAY,
    )
    assert soon not in partner_appointment_list(
        partner=parity["partner"],
        period=PARTNER_LIST_TOMORROW,
    )
    with pytest.raises(ValueError):
        partner_appointment_list(partner=parity["partner"], period="yesterday")

    assert missing_booking_profile_fields(
        partner=parity["partner"],
        client_profile=parity["client"],
    ) == ()
    update_schedule_settings(
        actor=parity["owner"],
        partner=parity["partner"],
        require_phone_for_booking=True,
    )
    assert missing_booking_profile_fields(
        partner=parity["partner"],
        client_profile=parity["client"],
    ) == ("phone",)
