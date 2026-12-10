"""Admin writes go through the same owner services as the bot and the Mini App."""

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.audit.models import AuditEvent
from apps.bot.models import PartnerTelegramContact, PartnerTemplateOverride
from apps.bot.services import seed_system_templates
from apps.clients.models import ClientProfile
from apps.clients.services import upsert_telegram_identity
from apps.notifications.models import PartnerNotificationSettings, ReminderRule
from apps.notifications.services import (
    ensure_default_reminder_rules,
    get_or_create_notification_settings,
)
from apps.partners.services import create_partner_with_owner


@pytest.fixture
def owner_context(client):
    superuser = User.objects.create_superuser(username="paths-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Paths Partner",
        owner_username="paths-owner",
        owner_password="secret",
    )
    seed_system_templates()
    client.force_login(created.owner)
    return {"superuser": superuser, "created": created, "client": client}


@pytest.mark.django_db
def test_admin_template_override_is_validated_and_audited(owner_context):
    client = owner_context["client"]
    partner = owner_context["created"].partner
    add_url = reverse("admin:bot_partnertemplateoverride_add")

    refused = client.post(
        add_url,
        {
            "partner": str(partner.id),
            "key": "start.welcome",
            "language": "uk",
            "body": "Hello {unknown_placeholder}",
            "is_active": "on",
        },
    )
    assert refused.status_code == 200
    assert not PartnerTemplateOverride.objects.filter(partner=partner).exists()

    system_only = client.post(
        add_url,
        {
            "partner": str(partner.id),
            "key": "common.back",
            "language": "uk",
            "body": "Back",
            "is_active": "on",
        },
    )
    assert system_only.status_code == 200
    assert not PartnerTemplateOverride.objects.filter(partner=partner).exists()

    saved = client.post(
        add_url,
        {
            "partner": str(partner.id),
            "key": "start.welcome",
            "language": "uk",
            "body": "  Вітаємо у {partner_name}!  ",
            "is_active": "on",
        },
    )
    assert saved.status_code == 302
    override = PartnerTemplateOverride.objects.get(partner=partner, key="start.welcome")
    assert override.body == "Вітаємо у {partner_name}!"
    assert override.last_validated_at is not None
    assert AuditEvent.objects.filter(
        partner=partner,
        event_type="bot.content_override_saved",
    ).exists()

    deleted = client.post(
        reverse("admin:bot_partnertemplateoverride_delete", args=[override.id]),
        {"post": "yes"},
    )
    assert deleted.status_code == 302
    assert not PartnerTemplateOverride.objects.filter(id=override.id).exists()
    assert AuditEvent.objects.filter(
        partner=partner,
        event_type="bot.content_override_reset",
    ).exists()


@pytest.mark.django_db
def test_admin_master_contact_moves_primary_flag(owner_context):
    client = owner_context["client"]
    created = owner_context["created"]
    first = PartnerTelegramContact.objects.create(
        partner=created.partner,
        telegram_identity=upsert_telegram_identity(telegram_user_id=880101),
        user=created.owner,
        is_primary=True,
    )
    second = PartnerTelegramContact.objects.create(
        partner=created.partner,
        telegram_identity=upsert_telegram_identity(telegram_user_id=880102),
        user=created.owner,
        is_primary=False,
    )

    response = client.post(
        reverse("admin:bot_partnertelegramcontact_change", args=[second.id]),
        {
            "role": PartnerTelegramContact.Role.OWNER_MASTER,
            "is_primary": "on",
            "is_active": "on",
            "_save": "Save",
        },
    )

    assert response.status_code == 302
    first.refresh_from_db()
    second.refresh_from_db()
    assert second.is_primary is True
    assert first.is_primary is False
    assert AuditEvent.objects.filter(
        partner=created.partner,
        event_type="bot.master_contact_updated",
        target_id=str(second.id),
    ).exists()


@pytest.mark.django_db
def test_admin_creates_client_without_telegram(owner_context):
    client = owner_context["client"]
    partner = owner_context["created"].partner
    add_url = reverse("admin:clients_clientprofile_add")

    page = client.get(add_url)
    assert page.status_code == 200
    empty = client.post(add_url, {"partner": str(partner.id), "language": "uk"})
    assert empty.status_code == 200
    assert not ClientProfile.objects.filter(partner=partner).exists()

    response = client.post(
        add_url,
        {
            "partner": str(partner.id),
            "name": "Marta",
            "phone": "+380 67 765 43 21",
            "language": "uk",
            "private_master_note": "Prefers evenings",
        },
    )

    profile = ClientProfile.objects.get(partner=partner)
    assert response.status_code == 302
    assert response["Location"] == reverse(
        "admin:clients_clientprofile_change",
        args=[profile.id],
    )
    assert profile.telegram_identity_id is None
    assert profile.phone == "+380677654321"
    assert profile.private_master_note == "Prefers evenings"


@pytest.mark.django_db
def test_admin_refuses_client_for_another_partner(owner_context):
    other = create_partner_with_owner(
        actor=owner_context["superuser"],
        partner_name="Foreign Paths",
        owner_username="foreign-paths-owner",
        owner_password="secret",
    )

    response = owner_context["client"].post(
        reverse("admin:clients_clientprofile_add"),
        {"partner": str(other.partner.id), "name": "Intruder", "language": "uk"},
    )

    assert response.status_code == 200
    assert not ClientProfile.objects.filter(partner=other.partner).exists()


@pytest.mark.django_db
def test_notification_settings_and_reminder_rules_are_read_only_in_admin(owner_context, client):
    partner = owner_context["created"].partner
    settings = get_or_create_notification_settings(partner=partner)
    ensure_default_reminder_rules(partner=partner)
    rule = ReminderRule.objects.filter(partner=partner).first()
    client.force_login(owner_context["superuser"])

    settings_page = client.get(
        reverse("admin:notifications_partnernotificationsettings_change", args=[settings.id])
    )
    assert settings_page.status_code == 200
    assert 'name="_save"' not in settings_page.content.decode()
    assert client.get(reverse("admin:notifications_reminderrule_add")).status_code == 403
    response = client.post(
        reverse("admin:notifications_reminderrule_change", args=[rule.id]),
        {"offset_minutes": "1"},
    )
    assert response.status_code == 403
    assert PartnerNotificationSettings.objects.filter(id=settings.id).exists()


@pytest.mark.django_db
def test_cards_show_recent_activity_for_their_own_objects(owner_context):
    from datetime import timedelta

    from django.utils import timezone

    from apps.appointments.services import (
        AppointmentServiceItemInput,
        create_manual_appointment,
        transition_appointment_status,
    )
    from apps.catalog.services import create_service, create_service_category
    from apps.clients.services import create_manual_client_profile
    from apps.schedule.models import BookingResource

    client = owner_context["client"]
    created = owner_context["created"]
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
    profile = create_manual_client_profile(actor=created.owner, partner=created.partner, name="A")
    other = create_manual_client_profile(actor=created.owner, partner=created.partner, name="B")
    appointment = create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=resource,
        client_profile=profile,
        start_at=timezone.now() + timedelta(days=2),
        service_items=[AppointmentServiceItemInput(service=service)],
    )
    create_manual_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=resource,
        client_profile=other,
        start_at=timezone.now() + timedelta(days=4),
        service_items=[AppointmentServiceItemInput(service=service)],
    )
    transition_appointment_status(
        actor=created.owner,
        appointment=appointment,
        new_status="cancelled_by_master",
        reason="Master is ill",
    )

    card = client.get(reverse("admin:appointments_appointment_change", args=[appointment.id]))
    rows = card.context["recent_activity"]
    assert any(row.reason == "Master is ill" for row in rows)
    assert len(rows) == 2

    client_card = client.get(reverse("admin:clients_clientprofile_change", args=[profile.id]))
    assert len(client_card.context["recent_activity"]) == len(rows)
    assert "Recent activity" in client_card.content.decode()
