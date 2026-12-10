from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.partners.services import create_partner_with_owner
from apps.schedule.models import (
    AvailabilityTemplate,
    AvailabilityTemplateWindow,
    AvailabilityWindow,
    BlockedTime,
    BookingResource,
    PartnerScheduleSettings,
)


@pytest.fixture
def schedule_admin_context(client):
    superuser = User.objects.create_superuser(username="root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Schedule Admin",
        owner_username="schedule-admin-owner",
        owner_password="secret",
    )
    resource = BookingResource.objects.get(partner=created.partner, is_default=True)
    client.force_login(created.owner)
    return client, created, resource


@pytest.mark.django_db
def test_partner_owner_manages_blocked_time_through_service_backed_admin(
    schedule_admin_context,
) -> None:
    client, created, resource = schedule_admin_context
    start_at = _future_local_hour(days=2)
    end_at = start_at + timedelta(hours=2)

    response = client.post(
        reverse("admin:schedule_blockedtime_add"),
        {
            "partner": str(created.partner.id),
            "booking_resource": str(resource.id),
            **_split_datetime_fields("start_at", start_at),
            **_split_datetime_fields("end_at", end_at),
            "reason": "Personal time",
            "_save": "Save",
        },
    )

    assert response.status_code == 302
    blocked_time = BlockedTime.objects.get(partner=created.partner)
    assert blocked_time.created_by == created.owner
    assert blocked_time.reason == "Personal time"

    changed_start = start_at + timedelta(hours=1)
    changed_end = end_at + timedelta(hours=1)
    response = client.post(
        reverse("admin:schedule_blockedtime_change", args=[blocked_time.id]),
        {
            "booking_resource": str(resource.id),
            **_split_datetime_fields("start_at", changed_start),
            **_split_datetime_fields("end_at", changed_end),
            "reason": "Updated personal time",
            "_save": "Save",
        },
    )

    assert response.status_code == 302
    blocked_time.refresh_from_db()
    assert blocked_time.start_at == changed_start
    assert blocked_time.end_at == changed_end
    assert blocked_time.reason == "Updated personal time"

    response = client.post(
        reverse("admin:schedule_blockedtime_delete", args=[blocked_time.id]),
        {"post": "yes"},
    )

    assert response.status_code == 302
    assert BlockedTime.objects.filter(id=blocked_time.id).exists() is False


@pytest.mark.django_db
def test_partner_owner_updates_schedule_settings_through_admin(
    schedule_admin_context,
) -> None:
    client, created, _resource = schedule_admin_context
    settings = PartnerScheduleSettings.objects.get(partner=created.partner)

    response = client.post(
        reverse("admin:schedule_partnerschedulesettings_change", args=[settings.id]),
        {
            "confirmation_mode": PartnerScheduleSettings.ConfirmationMode.MANUAL,
            "slot_step_minutes": "30",
            "booking_horizon_days": "90",
            "near_fit_tolerance_minutes": "10",
            "cancellation_deadline_hours": "12",
            "require_phone_for_booking": "on",
            "_save": "Save",
        },
    )

    assert response.status_code == 302
    settings.refresh_from_db()
    assert settings.confirmation_mode == PartnerScheduleSettings.ConfirmationMode.MANUAL
    assert settings.slot_step_minutes == 30
    assert settings.booking_horizon_days == 90
    assert settings.cancellation_deadline_hours == 12
    assert settings.require_phone_for_booking is True


@pytest.mark.django_db
def test_partner_owner_applies_template_idempotently_and_keeps_generated_windows(
    schedule_admin_context,
) -> None:
    client, created, resource = schedule_admin_context
    target_date = timezone.localdate() + timedelta(days=3)

    response = client.post(
        reverse("admin:schedule_availabilitytemplate_add"),
        {
            "partner": str(created.partner.id),
            "name": "Evenings",
            "is_active": "on",
            "sort_order": "0",
            "windows-TOTAL_FORMS": "0",
            "windows-INITIAL_FORMS": "0",
            "windows-MIN_NUM_FORMS": "0",
            "windows-MAX_NUM_FORMS": "0",
            "_save": "Save",
        },
    )

    assert response.status_code == 302
    template = AvailabilityTemplate.objects.get(partner=created.partner)

    response = client.post(
        reverse("admin:schedule_availabilitytemplatewindow_add"),
        {
            "template": str(template.id),
            "weekday": str(target_date.weekday()),
            "start_time": "18:00:00",
            "end_time": "21:00:00",
            "_save": "Save",
        },
    )

    assert response.status_code == 302
    assert AvailabilityTemplateWindow.objects.filter(template=template).count() == 1

    action_payload = {
        "action": "apply_selected_template",
        "_selected_action": str(template.id),
        "select_across": "0",
        "confirm_apply": "1",
        "booking_resource": str(resource.id),
        "start_date": target_date.isoformat(),
        "end_date": target_date.isoformat(),
    }
    changelist_url = reverse("admin:schedule_availabilitytemplate_changelist")

    confirmation = client.post(
        changelist_url,
        {
            "action": "apply_selected_template",
            "_selected_action": str(template.id),
            "select_across": "0",
        },
    )
    assert confirmation.status_code == 200
    assert b"Apply availability template" in confirmation.content

    assert client.post(changelist_url, action_payload).status_code == 302
    assert client.post(changelist_url, action_payload).status_code == 302
    window = AvailabilityWindow.objects.get(
        partner=created.partner,
        source_template=template,
    )
    assert (
        AvailabilityWindow.objects.filter(
            partner=created.partner,
            source_template=template,
        ).count()
        == 1
    )

    response = client.post(
        reverse("admin:schedule_availabilitytemplate_delete", args=[template.id]),
        {"post": "yes"},
    )

    assert response.status_code == 302
    window.refresh_from_db()
    assert window.source_template is None


def _future_local_hour(*, days: int):
    return timezone.localtime(timezone.now() + timedelta(days=days)).replace(
        minute=0,
        second=0,
        microsecond=0,
    )


def _split_datetime_fields(prefix: str, value) -> dict[str, str]:
    return {
        f"{prefix}_0": value.date().isoformat(),
        f"{prefix}_1": value.time().isoformat(),
    }


def _window_with_appointment(created, resource, *, start_at, end_at):
    from apps.appointments.services import (
        AppointmentServiceItemInput,
        create_confirmed_appointment,
    )
    from apps.clients.services import create_manual_client_profile
    from apps.schedule.services import create_availability_window

    window = create_availability_window(
        actor=created.owner,
        partner=created.partner,
        booking_resource=resource,
        start_at=start_at,
        end_at=end_at,
    )
    client_profile = create_manual_client_profile(
        actor=created.owner,
        partner=created.partner,
        name="Window Client",
    )
    appointment = create_confirmed_appointment(
        actor=created.owner,
        partner=created.partner,
        booking_resource=resource,
        client_profile=client_profile,
        start_at=start_at + timedelta(hours=2),
        service_items=[
            AppointmentServiceItemInput(service_name="Visit", price_amount=0, duration_minutes=60)
        ],
    )
    return window, appointment


@pytest.mark.django_db
def test_owner_edits_window_and_must_confirm_when_appointments_lose_availability(
    schedule_admin_context,
) -> None:
    from apps.audit.models import AuditEvent
    from apps.schedule.selectors import upcoming_schedule_conflicts_for_partner

    client, created, resource = schedule_admin_context
    start_at = _future_local_hour(days=3)
    window, appointment = _window_with_appointment(
        created,
        resource,
        start_at=start_at,
        end_at=start_at + timedelta(hours=6),
    )
    change_url = reverse("admin:schedule_availabilitywindow_change", args=[window.id])
    harmless = {
        "booking_resource": str(resource.id),
        **_split_datetime_fields("start_at", start_at - timedelta(hours=1)),
        **_split_datetime_fields("end_at", start_at + timedelta(hours=6)),
        "_save": "Save",
    }
    shrinking = {
        "booking_resource": str(resource.id),
        **_split_datetime_fields("start_at", start_at - timedelta(hours=1)),
        **_split_datetime_fields("end_at", start_at + timedelta(hours=1)),
        "_save": "Save",
    }

    assert client.post(change_url, harmless).status_code == 302
    warned = client.post(change_url, shrinking)
    window.refresh_from_db()

    assert warned.status_code == 200
    assert "confirm_conflicts" in warned.context["adminform"].form.errors
    assert "Window Client" in warned.content.decode()
    assert window.end_at == start_at + timedelta(hours=6)

    confirmed = client.post(change_url, {**shrinking, "confirm_conflicts": "on"})
    window.refresh_from_db()
    appointment.refresh_from_db()

    assert confirmed.status_code == 302
    assert window.end_at == start_at + timedelta(hours=1)
    assert appointment.status == "confirmed"
    conflicts = upcoming_schedule_conflicts_for_partner(partner=created.partner)
    assert [conflict.appointment.id for conflict in conflicts] == [appointment.id]
    assert AuditEvent.objects.filter(
        partner=created.partner,
        event_type="schedule.availability_window_updated",
    ).count() == 2


@pytest.mark.django_db
def test_owner_deletes_window_after_seeing_affected_appointments(schedule_admin_context) -> None:
    from apps.audit.models import AuditEvent

    client, created, resource = schedule_admin_context
    start_at = _future_local_hour(days=3)
    window, _appointment = _window_with_appointment(
        created,
        resource,
        start_at=start_at,
        end_at=start_at + timedelta(hours=6),
    )
    delete_url = reverse("admin:schedule_availabilitywindow_delete", args=[window.id])

    confirmation = client.get(delete_url)
    deleted = client.post(delete_url, {"post": "yes"})

    assert confirmation.status_code == 200
    assert "Window Client" in confirmation.content.decode()
    assert deleted.status_code == 302
    assert not AvailabilityWindow.objects.filter(id=window.id).exists()
    assert AuditEvent.objects.filter(
        partner=created.partner,
        event_type="schedule.availability_window_deleted",
    ).exists()


@pytest.mark.django_db
def test_started_window_is_read_only(schedule_admin_context) -> None:
    from django.core.exceptions import ValidationError

    from apps.schedule.services import delete_availability_window, update_availability_window

    client, created, resource = schedule_admin_context
    window = AvailabilityWindow.objects.create(
        partner=created.partner,
        booking_resource=resource,
        start_at=timezone.now() - timedelta(hours=1),
        end_at=timezone.now() + timedelta(hours=2),
    )

    change_page = client.get(reverse("admin:schedule_availabilitywindow_change", args=[window.id]))
    delete_page = client.get(reverse("admin:schedule_availabilitywindow_delete", args=[window.id]))

    assert "start_at" not in change_page.context["adminform"].form.fields
    assert delete_page.status_code == 403
    with pytest.raises(ValidationError):
        update_availability_window(
            actor=created.owner,
            window=window,
            start_at=window.start_at,
            end_at=window.end_at + timedelta(hours=1),
        )
    with pytest.raises(ValidationError):
        delete_availability_window(actor=created.owner, window=window)
