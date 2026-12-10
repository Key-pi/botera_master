import uuid
from datetime import timedelta

import pytest
from django.db import IntegrityError
from django.utils import timezone

from apps.integrations.models import IntegrationEvent
from apps.integrations.selectors import pending_events
from apps.integrations.services import (
    DEFAULT_INTEGRATION_MAX_ATTEMPTS,
    IntegrationDeliveryResult,
    dispatch_integration_event,
    dispatch_pending_events,
    record_integration_event,
)
from apps.integrations.tasks import deliver_pending_events_task


@pytest.mark.django_db
def test_record_integration_event_defaults_to_pending() -> None:
    event = record_integration_event(
        event_type="appointment.completed",
        payload={"appointment_id": "appt-1"},
    )

    assert event.status == IntegrationEvent.Status.PENDING
    assert event.source_product == "botera_master"
    assert event.payload == {"appointment_id": "appt-1"}


@pytest.mark.django_db
def test_event_id_is_unique_for_idempotency() -> None:
    event_id = uuid.uuid4()
    record_integration_event(
        event_id=event_id,
        event_type="appointment.completed",
        payload={},
    )

    with pytest.raises(IntegrityError):
        record_integration_event(
            event_id=event_id,
            event_type="appointment.completed",
            payload={},
        )


@pytest.mark.django_db
def test_pending_events_selector_excludes_terminal_statuses() -> None:
    pending = record_integration_event(event_type="appointment.completed", payload={})
    retry = record_integration_event(event_type="appointment.cancelled", payload={})
    retry.status = IntegrationEvent.Status.RETRY
    retry.save(update_fields=["status"])
    sent = record_integration_event(event_type="appointment.no_show", payload={})
    sent.status = IntegrationEvent.Status.SENT
    sent.save(update_fields=["status"])

    assert list(pending_events()) == [pending, retry]


@pytest.mark.django_db
def test_pending_events_selector_respects_retry_time() -> None:
    due_retry = record_integration_event(event_type="appointment.completed", payload={})
    due_retry.status = IntegrationEvent.Status.RETRY
    due_retry.next_retry_at = timezone.now() - timedelta(minutes=1)
    due_retry.save(update_fields=["status", "next_retry_at"])
    future_retry = record_integration_event(event_type="appointment.cancelled", payload={})
    future_retry.status = IntegrationEvent.Status.RETRY
    future_retry.next_retry_at = timezone.now() + timedelta(minutes=5)
    future_retry.save(update_fields=["status", "next_retry_at"])

    assert list(pending_events()) == [due_retry]


@pytest.mark.django_db
def test_dispatch_integration_event_success_marks_sent_and_retained() -> None:
    event = record_integration_event(
        event_type="appointment.completed",
        payload={"appointment_id": "appt-1"},
    )
    calls = []

    def deliver(prepared_event):
        calls.append(prepared_event.event_id)
        return IntegrationDeliveryResult(success=True)

    status = dispatch_integration_event(event=event, deliver=deliver)
    second_status = dispatch_integration_event(event=event, deliver=deliver)
    event.refresh_from_db()

    assert status == IntegrationEvent.Status.SENT
    assert second_status == IntegrationEvent.Status.SENT
    assert calls == [event.event_id]
    assert event.attempts == 1
    assert event.processed_at is not None
    assert event.retain_until is not None


@pytest.mark.django_db
def test_dispatch_integration_event_failure_retries_with_masked_error() -> None:
    now = timezone.now()
    event = record_integration_event(event_type="appointment.completed", payload={})

    def deliver(_event):
        return IntegrationDeliveryResult(
            success=False,
            failure_code="partnership_unavailable",
            failure_message=(
                "Token 123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi "
                "failed for +380501111111"
            ),
            retry_after_seconds=120,
        )

    status = dispatch_integration_event(event=event, deliver=deliver, now=now)
    event.refresh_from_db()

    assert status == IntegrationEvent.Status.RETRY
    assert event.attempts == 1
    assert event.next_retry_at == now + timedelta(seconds=120)
    assert event.last_error_code == "partnership_unavailable"
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ" not in event.last_error_message_masked
    assert "+380501111111" not in event.last_error_message_masked
    assert event.processed_at is None
    assert event.retain_until is None


@pytest.mark.django_db
def test_dispatch_integration_event_terminal_failure_marks_failed() -> None:
    event = record_integration_event(event_type="appointment.completed", payload={})

    def deliver(_event):
        return IntegrationDeliveryResult(
            success=False,
            failure_code="bad_request",
            failure_message="Invalid event schema",
            terminal=True,
        )

    status = dispatch_integration_event(event=event, deliver=deliver)
    event.refresh_from_db()

    assert status == IntegrationEvent.Status.FAILED
    assert event.attempts == 1
    assert event.processed_at is not None
    assert event.retain_until is not None


@pytest.mark.django_db
def test_dispatch_integration_event_fails_after_max_attempts() -> None:
    event = record_integration_event(event_type="appointment.completed", payload={})
    event.attempts = DEFAULT_INTEGRATION_MAX_ATTEMPTS - 1
    event.save(update_fields=["attempts"])

    def deliver(_event):
        return IntegrationDeliveryResult(
            success=False,
            failure_code="timeout",
            failure_message="Partnership timeout",
        )

    status = dispatch_integration_event(event=event, deliver=deliver)
    event.refresh_from_db()

    assert status == IntegrationEvent.Status.FAILED
    assert event.attempts == DEFAULT_INTEGRATION_MAX_ATTEMPTS


@pytest.mark.django_db
def test_dispatch_pending_events_summarizes_due_results() -> None:
    first = record_integration_event(event_type="appointment.completed", payload={})
    second = record_integration_event(event_type="appointment.cancelled", payload={})
    second.status = IntegrationEvent.Status.RETRY
    second.next_retry_at = timezone.now() - timedelta(minutes=1)
    second.save(update_fields=["status", "next_retry_at"])

    def deliver(event):
        return IntegrationDeliveryResult(success=event.id == first.id)

    summary = dispatch_pending_events(deliver=deliver)

    assert summary.sent == 1
    assert summary.queued_for_retry == 1
    assert summary.failed == 0


@pytest.mark.django_db
def test_deliver_pending_events_task_is_disabled_until_target_exists(settings) -> None:
    event = record_integration_event(event_type="appointment.completed", payload={})
    settings.INTEGRATION_EVENT_DELIVERY_ENABLED = False

    processed = deliver_pending_events_task()
    event.refresh_from_db()

    assert processed == 0
    assert event.status == IntegrationEvent.Status.PENDING


@pytest.fixture
def lifecycle_context():
    from apps.accounts.models import User
    from apps.catalog.services import create_service, create_service_category
    from apps.partners.services import create_partner_with_owner
    from apps.schedule.selectors import default_booking_resource_for_partner

    superuser = User.objects.create_superuser(username="outbox-root", password="secret")
    created = create_partner_with_owner(
        actor=superuser,
        partner_name="Outbox Partner",
        owner_username="outbox-owner",
        owner_password="secret",
    )
    category = create_service_category(actor=created.owner, partner=created.partner, name="N")
    service = create_service(
        actor=created.owner,
        partner=created.partner,
        category=category,
        name="Manicure",
        price_amount=50_000,
        duration_minutes=60,
    )
    return {
        "created": created,
        "service": service,
        "resource": default_booking_resource_for_partner(created.partner),
    }


@pytest.mark.django_db
def test_record_integration_fact_is_idempotent_per_fact() -> None:
    from apps.integrations.services import record_integration_fact

    first = record_integration_fact(event_type="client.created", fact_key="x", payload={"a": 1})
    second = record_integration_fact(event_type="client.created", fact_key="x", payload={"a": 2})
    other = record_integration_fact(event_type="client.created", fact_key="y", payload={})

    assert first.id == second.id
    assert second.payload == {"a": 1}
    assert other.id != first.id


@pytest.mark.django_db
def test_appointment_lifecycle_and_new_clients_are_recorded_without_personal_data(
    lifecycle_context,
):
    from apps.appointments.models import Appointment
    from apps.appointments.services import (
        AppointmentServiceItemInput,
        confirm_requested_appointment,
        correct_final_appointment_status,
        create_requested_appointment,
        transition_appointment_status,
    )
    from apps.clients.services import (
        create_manual_client_profile,
        resolve_client_profile_for_telegram_identity,
        upsert_telegram_identity,
    )

    created = lifecycle_context["created"]
    telegram_client = resolve_client_profile_for_telegram_identity(
        partner=created.partner,
        telegram_identity=upsert_telegram_identity(telegram_user_id=770001, username="olena"),
    )
    manual_client = create_manual_client_profile(
        actor=created.owner,
        partner=created.partner,
        name="Olena Manual",
        phone="+380501112233",
    )
    appointment = create_requested_appointment(
        actor=None,
        partner=created.partner,
        booking_resource=lifecycle_context["resource"],
        client_profile=telegram_client,
        start_at=timezone.now() + timedelta(days=3),
        service_items=[AppointmentServiceItemInput(service=lifecycle_context["service"])],
    )
    confirm_requested_appointment(actor=created.owner, appointment=appointment)
    appointment.refresh_from_db()
    transition_appointment_status(
        actor=created.owner,
        appointment=appointment,
        new_status=Appointment.Status.CANCELLED_BY_MASTER,
    )
    correct_final_appointment_status(
        actor=created.owner,
        appointment=appointment,
        new_status=Appointment.Status.CONFIRMED,
        reason="Mistake.",
    )

    events = list(IntegrationEvent.objects.order_by("created_at", "id"))
    types = [event.event_type for event in events]
    assert types == [
        "client.created",
        "client.created",
        "appointment.created",
        "appointment.confirmed",
        "appointment.cancelled",
        "appointment.confirmed",
    ]
    assert {event.status for event in events} == {IntegrationEvent.Status.PENDING}
    assert events[1].payload["source"] == "manual"
    assert events[4].payload["cancelled_by"] == "master"
    assert events[5].payload["correction"] is True
    assert events[2].source_business_id == created.partner.id
    serialized = str([event.payload for event in events])
    assert "Olena" not in serialized
    assert "380501112233" not in serialized
    assert manual_client.id is not None


@pytest.mark.django_db
def test_outbox_event_rolls_back_with_its_business_transaction(lifecycle_context):
    from django.db import transaction

    from apps.clients.services import create_manual_client_profile

    created = lifecycle_context["created"]
    with pytest.raises(RuntimeError), transaction.atomic():
        create_manual_client_profile(actor=created.owner, partner=created.partner, name="Gone")
        raise RuntimeError("abort the business change")

    assert not IntegrationEvent.objects.filter(event_type="client.created").exists()
