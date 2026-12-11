from datetime import timedelta

import pytest
from cryptography.fernet import Fernet
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import (
    appointment_allows_change_proposal,
    create_appointment_change_proposal,
    decline_appointment_proposal,
    expire_pending_appointment_proposals,
)
from apps.appointments.services import AppointmentServiceItemInput, create_manual_appointment
from apps.bot.delivery import deliver_scheduled_notification
from apps.bot.master_change import (
    MasterChangeDraft,
    apply_master_change_input,
    master_change_result_from_callback,
)
from apps.bot.master_workspace import build_master_appointment_detail_reply
from apps.bot.models import BotInstance, PartnerTelegramContact
from apps.bot.profile import (
    accept_appointment_proposal_reply,
    build_appointment_proposal_reply,
)
from apps.bot.services import set_bot_token
from apps.catalog.services import create_service, create_service_category
from apps.clients.services import (
    create_manual_client_profile,
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.integrations.models import IntegrationEvent
from apps.notifications.models import ScheduledNotification
from apps.partners.models import Partner
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import BookingResource

VALID_TOKEN = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"


@pytest.fixture
def change_context():
    superuser = User.objects.create_superuser(username="change-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Change Partner",
        owner_username="change-owner",
        owner_password="secret",
    )
    resource = BookingResource.objects.get(partner=created.partner, is_default=True)
    category = create_service_category(actor=created.owner, partner=created.partner, name="Nails")
    manicure = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Manicure",
        price_amount=50_000,
        duration_minutes=60,
    )
    design = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Design",
        price_amount=20_000,
        duration_minutes=30,
    )
    identity = upsert_telegram_identity(telegram_user_id=660001, first_name="Iryna")
    client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    start_at = (timezone.now() + timedelta(days=3)).replace(second=0, microsecond=0)
    appointment = create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=resource,
        client_profile=client,
        start_at=start_at,
        service_items=[AppointmentServiceItemInput(service=manicure)],
        client_comment="Short nails",
    )
    return {
        "superuser": superuser,
        "created": created,
        "resource": resource,
        "manicure": manicure,
        "design": design,
        "client": client,
        "appointment": appointment,
        "start_at": start_at,
    }


def _propose(context, **overrides):
    values = {
        "actor": context["created"].owner,
        "appointment": context["appointment"],
        "start_at": context["start_at"],
        "service_items": [
            AppointmentServiceItemInput(service=context["manicure"]),
            AppointmentServiceItemInput(service=context["design"]),
        ],
        "client_comment": "Short nails, pastel",
    }
    values.update(overrides)
    return create_appointment_change_proposal(**values)


def _enable_delivery(context, settings):
    settings.BOT_TOKEN_ENCRYPTION_KEYS = {"main": Fernet.generate_key().decode("utf-8")}
    settings.BOT_TOKEN_CURRENT_KEY_ID = "main"
    settings.TOKEN_FINGERPRINT_KEY = "fingerprint-secret"
    created = context["created"]
    bot = set_bot_token(actor=created.owner, partner=created.partner, raw_token=VALID_TOKEN)
    Partner.objects.filter(id=created.partner.id).update(status=Partner.Status.ACTIVE)
    BotInstance.objects.filter(id=bot.id).update(status=BotInstance.Status.ACTIVE)
    created.partner.refresh_from_db()
    PartnerTelegramContact.objects.create(
        partner=created.partner,
        telegram_identity=upsert_telegram_identity(telegram_user_id=660099),
        user=created.owner,
        is_primary=True,
    )


@pytest.mark.django_db
def test_change_proposal_keeps_booking_until_client_accepts(change_context):
    context = change_context
    appointment = context["appointment"]

    proposal = _propose(context)

    assert proposal.type == AppointmentProposal.Type.APPOINTMENT_CHANGE
    option = proposal.options.get()
    assert option.start_at is None
    assert option.total_amount == 70_000
    assert option.total_duration_minutes == 90
    assert option.changes_client_comment is True
    assert option.client_comment == "Short nails, pastel"
    assert [item.service_name_snapshot for item in option.service_items.all()] == [
        "Manicure",
        "Design",
    ]
    appointment.refresh_from_db()
    assert appointment.total_amount == 50_000
    assert appointment.client_comment == "Short nails"

    reply = accept_appointment_proposal_reply(
        partner=context["created"].partner,
        client_profile=context["client"],
        option_id=option.id,
    )

    appointment.refresh_from_db()
    assert appointment.total_amount == 70_000
    assert appointment.end_at == appointment.start_at + timedelta(minutes=90)
    assert appointment.client_comment == "Short nails, pastel"
    assert appointment.service_items.count() == 2
    assert "Зміни запису підтверджено" in reply.text
    assert IntegrationEvent.objects.filter(
        event_type="appointment.services_changed",
        source_business_id=appointment.partner_id,
    ).exists()


@pytest.mark.django_db
def test_change_proposal_refusals(change_context):
    context = change_context
    keep = [AppointmentServiceItemInput(service=context["manicure"])]

    with pytest.raises(ValidationError, match="Nothing was changed"):
        _propose(context, service_items=keep, client_comment="Short nails")

    manual = create_manual_client_profile(
        actor=context["created"].owner,
        partner=context["created"].partner,
        name="Manual",
    )
    manual_appointment = create_manual_appointment(
        actor=context["created"].owner,
        partner=context["created"].partner,
        booking_resource=context["resource"],
        client_profile=manual,
        start_at=context["start_at"] + timedelta(days=1),
        service_items=keep,
    )
    assert appointment_allows_change_proposal(manual_appointment) is False
    with pytest.raises(ValidationError, match="change the appointment directly"):
        _propose(context, appointment=manual_appointment)

    create_manual_appointment(
        actor=context["created"].owner,
        partner=context["created"].partner,
        booking_resource=context["resource"],
        client_profile=manual,
        start_at=context["start_at"] + timedelta(minutes=60),
        service_items=keep,
    )
    with pytest.raises(ValidationError, match="occupied"):
        _propose(context)


@pytest.mark.django_db
def test_change_proposal_texts_for_client_and_master(change_context, settings, monkeypatch):
    context = change_context
    _enable_delivery(context, settings)
    payloads = []

    async def fake_send(token, chat_id, text, photo="", reply_markup=None):
        payloads.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})

    monkeypatch.setattr("apps.bot.delivery._send_telegram_payload", fake_send)

    proposal = _propose(context, message="Added a design as discussed")
    proposal_notice = ScheduledNotification.objects.create(
        partner=proposal.partner,
        appointment=proposal.appointment,
        appointment_proposal=proposal,
        client_profile=context["client"],
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL,
        due_at=timezone.now(),
        idempotency_key="change-proposal-test",
    )
    assert deliver_scheduled_notification(proposal_notice).success is True
    assert "пропонує змінити запис" in payloads[-1]["text"]
    assert "700.00 UAH" in payloads[-1]["text"]
    assert "Added a design as discussed" in payloads[-1]["text"]
    assert payloads[-1]["reply_markup"].inline_keyboard[0][0].text == "Переглянути зміни"

    screen = build_appointment_proposal_reply(
        partner=proposal.partner,
        client_profile=context["client"],
        proposal_id=proposal.id,
    )
    assert "Зараз:" in screen.text
    assert "Новий коментар: Short nails, pastel" in screen.text
    buttons = [row[0].text for row in screen.reply_markup.inline_keyboard]
    assert buttons[:2] == ["Прийняти зміни", "Відхилити зміни"]

    decline_appointment_proposal(client_profile=context["client"], proposal=proposal)
    declined_notice = ScheduledNotification.objects.create(
        partner=proposal.partner,
        appointment=proposal.appointment,
        appointment_proposal=proposal,
        type=ScheduledNotification.Type.MASTER_CLIENT_DECLINED_PROPOSAL,
        due_at=timezone.now(),
        idempotency_key="change-declined-test",
    )
    assert deliver_scheduled_notification(declined_notice).success is True
    assert "Клієнт відхилив зміни запису" in payloads[-1]["text"]
    assert payloads[-1]["chat_id"] == 660099


@pytest.mark.django_db
def test_expired_change_proposal_uses_change_texts(
    change_context,
    settings,
    monkeypatch,
    django_capture_on_commit_callbacks,
):
    context = change_context
    _enable_delivery(context, settings)
    payloads = []

    async def fake_send(token, chat_id, text, photo="", reply_markup=None):
        payloads.append({"chat_id": chat_id, "text": text})

    monkeypatch.setattr("apps.bot.delivery._send_telegram_payload", fake_send)
    proposal = _propose(context)
    AppointmentProposal.objects.filter(id=proposal.id).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )

    with django_capture_on_commit_callbacks(execute=True):
        expire_pending_appointment_proposals()

    for notice in ScheduledNotification.objects.filter(
        appointment_proposal=proposal,
        type__in=[
            ScheduledNotification.Type.CLIENT_APPOINTMENT_PROPOSAL_EXPIRED,
            ScheduledNotification.Type.MASTER_APPOINTMENT_PROPOSAL_EXPIRED,
        ],
    ):
        assert deliver_scheduled_notification(notice).success is True
    texts = " ".join(payload["text"] for payload in payloads)
    assert "Пропозиція змінити запис застаріла" in texts
    assert "Пропозиція змін для Iryna застаріла" in texts


@pytest.mark.django_db
def test_admin_proposes_changes_for_telegram_client(change_context, client):
    context = change_context
    appointment = context["appointment"]
    client.force_login(context["created"].owner)
    change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
    propose_url = reverse("admin:appointments_appointment_propose_change", args=[appointment.id])
    direct_url = reverse("admin:appointments_appointment_direct_change", args=[appointment.id])

    card = client.get(change_url).content.decode()
    assert propose_url in card
    assert direct_url not in card
    page = client.get(propose_url)
    assert page.status_code == 200
    assert "Accept and Decline" in page.content.decode()
    initial = page.context["form"].initial["start_at"]
    response = client.post(
        propose_url,
        {
            "start_at_0": initial.date().isoformat(),
            "start_at_1": initial.time().isoformat(),
            "client_comment": "Short nails",
            "message": "Price update",
            "service_items-TOTAL_FORMS": "1",
            "service_items-INITIAL_FORMS": "1",
            "service_items-MIN_NUM_FORMS": "0",
            "service_items-MAX_NUM_FORMS": "1000",
            "service_items-0-service": str(context["manicure"].id),
            "service_items-0-custom_name": "",
            "service_items-0-description": "",
            "service_items-0-price": "550.00",
            "service_items-0-duration_minutes": "60",
        },
    )

    assert response.status_code == 302
    proposal = AppointmentProposal.objects.get(appointment=appointment)
    assert proposal.type == AppointmentProposal.Type.APPOINTMENT_CHANGE
    assert proposal.message == "Price update"
    assert proposal.options.get().total_amount == 55_000
    appointment.refresh_from_db()
    assert appointment.total_amount == 50_000


@pytest.mark.django_db
def test_master_telegram_flow_builds_and_sends_change_proposal(change_context):
    context = change_context
    partner = context["created"].partner
    owner = context["created"].owner
    appointment = context["appointment"]

    detail = build_master_appointment_detail_reply(
        partner=partner,
        actor=owner,
        appointment_id=appointment.id,
        return_period="u",
    )
    entry = next(
        button.callback_data
        for row in detail.reply_markup.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("ac:s:")
    )
    started = master_change_result_from_callback(
        partner=partner, actor=owner, data=entry, draft=None
    )
    draft = MasterChangeDraft.from_state(started.draft.to_state())
    assert len(draft.lines) == 1

    listing = master_change_result_from_callback(
        partner=partner, actor=owner, data=f"ac:a:{draft.key}:1", draft=draft
    )
    add_callback = next(
        row[0].callback_data
        for row in listing.reply.reply_markup.inline_keyboard
        if row[0].text.startswith("Design")
    )
    added = master_change_result_from_callback(
        partner=partner, actor=owner, data=add_callback, draft=listing.draft
    )
    assert len(added.draft.lines) == 2
    assert all(len(cb.encode()) <= 64 for cb in (entry, add_callback))

    prompt = master_change_result_from_callback(
        partner=partner, actor=owner, data=f"ac:p:{added.draft.key}:1", draft=added.draft
    )
    assert prompt.reply.wait_for_text is True
    invalid = apply_master_change_input(
        partner=partner, actor=owner, draft=prompt.draft, text="cheap"
    )
    assert invalid.reply.wait_for_text is True
    priced = apply_master_change_input(
        partner=partner, actor=owner, draft=prompt.draft, text="250 45"
    )
    assert priced.draft.lines[1].price_amount == 25_000
    assert priced.draft.lines[1].duration_minutes == 45

    comment_prompt = master_change_result_from_callback(
        partner=partner, actor=owner, data=f"ac:c:{priced.draft.key}", draft=priced.draft
    )
    commented = apply_master_change_input(
        partner=partner, actor=owner, draft=comment_prompt.draft, text="-"
    )
    assert commented.draft.client_comment == ""

    sent = master_change_result_from_callback(
        partner=partner, actor=owner, data=f"ac:g:{commented.draft.key}", draft=commented.draft
    )

    assert sent.draft is None
    proposal = AppointmentProposal.objects.get(appointment=appointment)
    option = proposal.options.get()
    assert option.total_amount == 75_000
    assert option.total_duration_minutes == 105
    assert option.changes_client_comment is True
    assert option.client_comment == ""
    appointment.refresh_from_db()
    assert appointment.status == Appointment.Status.CONFIRMED
    assert appointment.total_amount == 50_000


@pytest.mark.django_db
def test_master_telegram_flow_keeps_one_line_and_reports_no_change(change_context):
    context = change_context
    partner = context["created"].partner
    owner = context["created"].owner
    started = master_change_result_from_callback(
        partner=partner,
        actor=owner,
        data=f"ac:s:{context['appointment'].id.hex}",
        draft=None,
    )

    removed = master_change_result_from_callback(
        partner=partner, actor=owner, data=f"ac:-:{started.draft.key}:0", draft=started.draft
    )
    assert len(removed.draft.lines) == 1
    assert "хоча б одна послуга" in removed.reply.text

    unchanged = master_change_result_from_callback(
        partner=partner, actor=owner, data=f"ac:g:{removed.draft.key}", draft=removed.draft
    )
    assert unchanged.draft is not None
    assert "нічого не змінили" in unchanged.reply.text
    assert not AppointmentProposal.objects.filter(appointment=context["appointment"]).exists()

    with pytest.raises(ValidationError):
        master_change_result_from_callback(
            partner=partner, actor=owner, data=f"ac:g:{removed.draft.key}", draft=None
        )
