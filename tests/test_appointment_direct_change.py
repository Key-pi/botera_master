from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.direct_changes import (
    appointment_allows_direct_change,
    change_appointment_directly,
)
from apps.appointments.models import Appointment, AppointmentServiceItem
from apps.appointments.proposals import (
    AppointmentProposalOptionInput,
    create_appointment_proposal,
)
from apps.appointments.services import (
    AppointmentServiceItemInput,
    create_confirmed_appointment,
    create_manual_appointment,
)
from apps.audit.models import AuditEvent
from apps.catalog.models import Service
from apps.catalog.services import create_service, create_service_category
from apps.clients.services import (
    create_manual_client_profile,
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.integrations.models import IntegrationEvent
from apps.notifications.models import ScheduledNotification
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import BookingResource
from core.timezones import get_zone


@pytest.fixture
def direct_context():
    superuser = User.objects.create_superuser(username="direct-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Direct Change Partner",
        owner_username="direct-owner",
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
    pedicure = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Pedicure",
        price_amount=70_000,
        duration_minutes=90,
    )
    manual_client = create_manual_client_profile(
        actor=created.owner,
        partner=created.partner,
        name="Olena",
        phone="+380671112233",
    )
    start_at = _future_hour(days=3)
    appointment = create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=resource,
        client_profile=manual_client,
        start_at=start_at,
        service_items=[AppointmentServiceItemInput(service=manicure, price_amount=45_000)],
        client_comment="Old comment",
    )
    return {
        "superuser": superuser,
        "created": created,
        "resource": resource,
        "manicure": manicure,
        "pedicure": pedicure,
        "client": manual_client,
        "appointment": appointment,
        "start_at": start_at,
    }


@pytest.mark.django_db
def test_direct_change_saves_time_services_and_comment_with_audit(direct_context):
    context = direct_context
    owner = context["created"].owner
    appointment = context["appointment"]
    new_start = context["start_at"] + timedelta(hours=2)

    changed = change_appointment_directly(
        actor=owner,
        appointment=appointment,
        start_at=new_start,
        service_items=[
            AppointmentServiceItemInput(service=context["manicure"], price_amount=45_000),
            AppointmentServiceItemInput(service=context["pedicure"]),
        ],
        client_comment="  New comment  ",
        reason="Client called",
    )

    changed.refresh_from_db()
    assert changed.start_at == new_start
    assert changed.end_at == new_start + timedelta(minutes=150)
    assert changed.service_total_amount == 115_000
    assert changed.total_amount == 115_000
    assert changed.client_comment == "New comment"
    lines = list(changed.service_items.order_by("sort_order"))
    assert [line.service_name_snapshot for line in lines] == ["Manicure", "Pedicure"]
    assert lines[0].is_overridden is True
    audit = AuditEvent.objects.get(
        partner=changed.partner,
        event_type="appointment.changed_directly",
    )
    assert audit.reason == "Client called"
    assert audit.payload_masked["services_changed"] is True
    assert audit.payload_masked["previous_total_amount"] == 45_000
    event_types = set(
        IntegrationEvent.objects.filter(source_business_id=changed.partner_id).values_list(
            "event_type", flat=True
        )
    )
    assert {"appointment.rescheduled", "appointment.services_changed"} <= event_types
    assert not ScheduledNotification.objects.filter(
        appointment=changed,
        client_profile=context["client"],
        type__startswith="client_",
    ).exists()


@pytest.mark.django_db
def test_unchanged_line_keeps_its_booked_snapshot(direct_context):
    context = direct_context
    appointment = context["appointment"]
    original = appointment.service_items.get()
    Service.objects.filter(id=context["manicure"].id).update(name="Manicure renamed")
    context["manicure"].refresh_from_db()

    change_appointment_directly(
        actor=context["created"].owner,
        appointment=appointment,
        start_at=context["start_at"] + timedelta(hours=1),
        service_items=[
            AppointmentServiceItemInput(service=context["manicure"], price_amount=45_000)
        ],
        client_comment="Old comment",
    )

    line = AppointmentServiceItem.objects.get(appointment=appointment)
    assert line.id == original.id
    assert line.service_name_snapshot == "Manicure"


@pytest.mark.django_db
def test_direct_change_refuses_reachable_overlap_and_no_change(direct_context):
    context = direct_context
    created = context["created"]
    appointment = context["appointment"]
    other_client = create_manual_client_profile(
        actor=created.owner,
        partner=created.partner,
        name="Other",
    )
    create_confirmed_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=context["resource"],
        client_profile=other_client,
        start_at=context["start_at"] + timedelta(hours=3),
        service_items=[AppointmentServiceItemInput(service=context["manicure"])],
        source=Appointment.Source.PARTNER_ADMIN,
    )
    keep = [AppointmentServiceItemInput(service=context["manicure"], price_amount=45_000)]

    with pytest.raises(ValidationError, match="occupied"):
        change_appointment_directly(
            actor=created.owner,
            appointment=appointment,
            start_at=context["start_at"] + timedelta(hours=3),
            service_items=keep,
            client_comment="Old comment",
        )
    with pytest.raises(ValidationError, match="Nothing was changed"):
        change_appointment_directly(
            actor=created.owner,
            appointment=appointment,
            start_at=context["start_at"],
            service_items=keep,
            client_comment="Old comment",
        )

    identity = upsert_telegram_identity(telegram_user_id=771001, first_name="Tg")
    telegram_client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    reachable = create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=context["resource"],
        client_profile=telegram_client,
        start_at=context["start_at"] + timedelta(days=1),
        service_items=[AppointmentServiceItemInput(service=context["manicure"])],
    )
    assert appointment_allows_direct_change(reachable) is False
    with pytest.raises(ValidationError):
        change_appointment_directly(
            actor=created.owner,
            appointment=reachable,
            start_at=reachable.start_at + timedelta(hours=1),
            service_items=[AppointmentServiceItemInput(service=context["manicure"])],
            client_comment="",
        )
    telegram_client.bot_unreachable = True
    telegram_client.save(update_fields=["bot_unreachable"])
    reachable.refresh_from_db()
    assert appointment_allows_direct_change(reachable) is True


@pytest.mark.django_db
def test_direct_change_refuses_pending_proposal_and_other_partner(direct_context):
    context = direct_context
    created = context["created"]
    identity = upsert_telegram_identity(telegram_user_id=771002, first_name="Tg")
    client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    appointment = create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=context["resource"],
        client_profile=client,
        start_at=context["start_at"] + timedelta(days=2),
        service_items=[AppointmentServiceItemInput(service=context["manicure"])],
    )
    create_appointment_proposal(
        actor=created.owner,
        appointment=appointment,
        proposal_type="reschedule_confirmed",
        options=[
            AppointmentProposalOptionInput(start_at=appointment.start_at + timedelta(hours=1))
        ],
    )
    client.bot_unreachable = True
    client.save(update_fields=["bot_unreachable"])
    appointment.refresh_from_db()

    with pytest.raises(ValidationError, match="pending proposal"):
        change_appointment_directly(
            actor=created.owner,
            appointment=appointment,
            start_at=appointment.start_at + timedelta(hours=2),
            service_items=[AppointmentServiceItemInput(service=context["manicure"])],
            client_comment="",
        )

    other = create_partner_with_owner(
        actor=context["superuser"],
        partner_name="Other Direct Partner",
        owner_username="other-direct-owner",
        owner_password="secret",
    )
    with pytest.raises(PermissionDenied):
        change_appointment_directly(
            actor=other.owner,
            appointment=context["appointment"],
            start_at=context["start_at"] + timedelta(hours=1),
            service_items=[AppointmentServiceItemInput(service=context["manicure"])],
            client_comment="",
        )


@pytest.mark.django_db
def test_admin_direct_change_form_prefills_and_saves(direct_context, client):
    context = direct_context
    appointment = context["appointment"]
    client.force_login(context["created"].owner)
    change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
    direct_url = reverse("admin:appointments_appointment_direct_change", args=[appointment.id])

    assert direct_url in client.get(change_url).content.decode()
    page = client.get(direct_url)
    assert page.status_code == 200
    formset = page.context["service_formset"]
    assert formset.forms[0].initial["service"] == context["manicure"].id
    assert str(formset.forms[0].initial["price"]) == "450"
    assert "no Telegram connection" in page.content.decode()

    new_start = context["start_at"] + timedelta(hours=4)
    response = client.post(
        direct_url,
        {
            "start_at_0": new_start.date().isoformat(),
            "start_at_1": new_start.time().isoformat(),
            "client_comment": "Moved by phone",
            "reason": "",
            "service_items-TOTAL_FORMS": "2",
            "service_items-INITIAL_FORMS": "1",
            "service_items-MIN_NUM_FORMS": "0",
            "service_items-MAX_NUM_FORMS": "1000",
            "service_items-0-service": str(context["manicure"].id),
            "service_items-0-custom_name": "",
            "service_items-0-description": "",
            "service_items-0-price": "450.00",
            "service_items-0-duration_minutes": "60",
            "service_items-1-service": "",
            "service_items-1-custom_name": "",
            "service_items-1-description": "",
            "service_items-1-price": "",
            "service_items-1-duration_minutes": "",
        },
    )

    assert response.status_code == 302
    assert response["Location"] == change_url
    appointment.refresh_from_db()
    assert appointment.start_at == new_start
    assert appointment.client_comment == "Moved by phone"
    assert appointment.total_amount == 45_000


@pytest.mark.django_db
def test_admin_direct_change_is_not_offered_for_telegram_clients(direct_context, client):
    context = direct_context
    created = context["created"]
    identity = upsert_telegram_identity(telegram_user_id=771003, first_name="Tg")
    tg_client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    appointment = create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=context["resource"],
        client_profile=tg_client,
        start_at=context["start_at"] + timedelta(days=1),
        service_items=[AppointmentServiceItemInput(service=context["manicure"])],
    )
    client.force_login(created.owner)
    direct_url = reverse("admin:appointments_appointment_direct_change", args=[appointment.id])

    assert direct_url not in client.get(
        reverse("admin:appointments_appointment_change", args=[appointment.id])
    ).content.decode()
    response = client.get(direct_url)
    assert response.status_code == 302


def _future_hour(*, days: int):
    return timezone.localtime(
        timezone.now() + timedelta(days=days),
        get_zone("Europe/Kiev"),
    ).replace(hour=12, minute=0, second=0, microsecond=0)
