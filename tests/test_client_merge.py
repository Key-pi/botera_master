from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.appointments.models import Appointment
from apps.appointments.services import AppointmentServiceItemInput, create_manual_appointment
from apps.audit.models import AuditEvent
from apps.catalog.services import create_service, create_service_category
from apps.clients.models import ClientProfile
from apps.clients.selectors import client_merge_suggestions
from apps.clients.services import (
    create_manual_client_profile,
    merge_manual_client_into_telegram_client,
    resolve_client_profile_for_telegram_identity,
    update_client_profile,
    upsert_telegram_identity,
)
from apps.finance.models import Penalty
from apps.finance.services import create_penalty
from apps.integrations.models import IntegrationEvent
from apps.notifications.models import ScheduledNotification
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import BookingResource

PHONE = "+380671234567"


@pytest.fixture
def merge_context():
    superuser = User.objects.create_superuser(username="merge-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Merge Partner",
        owner_username="merge-owner",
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
    manual = create_manual_client_profile(
        actor=created.owner,
        partner=created.partner,
        name="Olena (manual)",
        phone=PHONE,
    )
    update_client_profile(
        actor=created.owner,
        client_profile=manual,
        name=manual.name,
        phone=manual.phone,
        language=manual.language or "uk",
        private_master_note="Prefers mornings",
        extra_client_text="",
    )
    identity = upsert_telegram_identity(telegram_user_id=880001, first_name="Olena")
    telegram = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=identity,
    )
    telegram.phone = PHONE
    telegram.save(update_fields=["phone"])
    future = create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=resource,
        client_profile=manual,
        start_at=timezone.now() + timedelta(days=3),
        service_items=[AppointmentServiceItemInput(service=service)],
    )
    penalty = create_penalty(
        actor=created.owner,
        partner=created.partner,
        client_profile=manual,
        reason=Penalty.Reason.LATE_CANCEL,
        amount=10_000,
    )
    return {
        "superuser": superuser,
        "created": created,
        "manual": manual,
        "telegram": telegram,
        "future": future,
        "penalty": penalty,
    }


@pytest.mark.django_db
def test_suggestions_match_by_phone_in_both_directions(merge_context):
    manual = merge_context["manual"]
    telegram = merge_context["telegram"]

    assert client_merge_suggestions(telegram) == [manual]
    assert client_merge_suggestions(manual) == [telegram]

    other = create_partner_with_owner(
        actor=merge_context["superuser"],
        partner_name="Other Merge Partner",
        owner_username="other-merge-owner",
        owner_password="secret",
    )
    create_manual_client_profile(
        actor=other.owner,
        partner=other.partner,
        name="Elsewhere",
        phone=PHONE,
    )
    assert client_merge_suggestions(telegram) == [manual]


@pytest.mark.django_db
def test_merge_moves_history_deletes_manual_and_schedules_reminders(
    merge_context,
    django_capture_on_commit_callbacks,
):
    context = merge_context
    manual = context["manual"]
    telegram = context["telegram"]
    assert not ScheduledNotification.objects.filter(
        appointment=context["future"],
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
    ).exists()

    with pytest.raises(PermissionDenied):
        merge_manual_client_into_telegram_client(
            actor=create_partner_with_owner(
                actor=context["superuser"],
                partner_name="Foreign",
                owner_username="foreign-owner",
                owner_password="secret",
            ).owner,
            manual_profile=manual,
            telegram_profile=telegram,
        )
    with pytest.raises(ValidationError):
        merge_manual_client_into_telegram_client(
            actor=context["created"].owner,
            manual_profile=telegram,
            telegram_profile=manual,
        )

    with django_capture_on_commit_callbacks(execute=True):
        result = merge_manual_client_into_telegram_client(
            actor=context["created"].owner,
            manual_profile=manual,
            telegram_profile=telegram,
        )

    assert result.appointment_count == 1
    assert result.penalty_count == 1
    assert not ClientProfile.objects.filter(id=manual.id).exists()
    telegram.refresh_from_db()
    assert telegram.private_master_note == "Prefers mornings"
    assert Appointment.objects.get(id=context["future"].id).client_profile_id == telegram.id
    assert Penalty.objects.get(id=context["penalty"].id).client_profile_id == telegram.id
    assert ScheduledNotification.objects.filter(
        appointment=context["future"],
        client_profile=telegram,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
    ).exists()
    audit = AuditEvent.objects.get(event_type="client.profiles_merged")
    assert audit.payload_masked["merged_client_profile_id"] == str(manual.id)
    assert IntegrationEvent.objects.filter(event_type="client.merged").count() == 1


@pytest.mark.django_db
def test_admin_card_suggests_and_merges(merge_context, client):
    context = merge_context
    manual = context["manual"]
    telegram = context["telegram"]
    client.force_login(context["created"].owner)
    card = client.get(reverse("admin:clients_clientprofile_change", args=[manual.id]))
    merge_url = reverse("admin:clients_clientprofile_merge", args=[manual.id, telegram.id])

    assert merge_url in card.content.decode()
    confirm = client.get(merge_url)
    assert confirm.status_code == 200
    assert "cannot be undone" in confirm.content.decode()
    assert ClientProfile.objects.filter(id=manual.id).exists()

    response = client.post(merge_url)

    assert response.status_code == 302
    assert response["Location"] == reverse(
        "admin:clients_clientprofile_change",
        args=[telegram.id],
    )
    assert not ClientProfile.objects.filter(id=manual.id).exists()


@pytest.mark.django_db
def test_admin_merge_refuses_profiles_without_phone_match(merge_context, client):
    context = merge_context
    stranger = create_manual_client_profile(
        actor=context["created"].owner,
        partner=context["created"].partner,
        name="No phone",
    )
    client.force_login(context["created"].owner)

    response = client.post(
        reverse(
            "admin:clients_clientprofile_merge",
            args=[context["telegram"].id, stranger.id],
        )
    )

    assert response.status_code == 404
    assert ClientProfile.objects.filter(id=stranger.id).exists()


@pytest.mark.django_db
def test_dashboard_lists_merge_candidates(merge_context, client):
    context = merge_context
    client.force_login(context["created"].owner)

    response = client.get(
        reverse("partners:dashboard") + f"?partner={context['created'].partner.id}"
    )

    content = response.content.decode()
    assert "same phone" in content
    assert reverse(
        "admin:clients_clientprofile_change",
        args=[context["telegram"].id],
    ) in content
