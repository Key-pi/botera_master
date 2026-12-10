"""Integration outbox facts for the appointment lifecycle.

Payloads carry only integration-safe identifiers, times, statuses, and money
snapshots. Client names, phones, comments, and private notes never leave
BoteraMaster through the outbox. Events are recorded inside the same transaction
as the appointment change; delivery happens later through the integration
worker (disabled until a target product exists).
"""

from __future__ import annotations

from apps.appointments.models import Appointment
from apps.integrations.services import record_integration_fact

STATUS_EVENT_TYPES = {
    Appointment.Status.CONFIRMED: "appointment.confirmed",
    Appointment.Status.CANCELLED_BY_CLIENT: "appointment.cancelled",
    Appointment.Status.CANCELLED_BY_MASTER: "appointment.cancelled",
    Appointment.Status.COMPLETED: "appointment.completed",
    Appointment.Status.NO_SHOW: "appointment.no_show",
}


def appointment_payload(appointment: Appointment) -> dict:
    return {
        "appointment_id": str(appointment.id),
        "partner_id": str(appointment.partner_id),
        "booking_resource_id": str(appointment.booking_resource_id),
        "client_profile_id": str(appointment.client_profile_id),
        "status": appointment.status,
        "source": appointment.source,
        "start_at": appointment.start_at.isoformat(),
        "end_at": appointment.end_at.isoformat(),
        "service_total_amount": appointment.service_total_amount,
        "total_amount": appointment.total_amount,
        "currency": appointment.currency,
        "is_near_fit": appointment.is_near_fit,
    }


def record_appointment_created(appointment: Appointment) -> None:
    record_integration_fact(
        event_type="appointment.created",
        fact_key=str(appointment.id),
        payload=appointment_payload(appointment),
        source_business_id=appointment.partner_id,
    )


def record_appointment_status_changed(
    appointment: Appointment,
    *,
    old_status: str,
    correction: bool = False,
) -> None:
    event_type = STATUS_EVENT_TYPES.get(appointment.status)
    if event_type is None:
        return
    payload = appointment_payload(appointment)
    payload["previous_status"] = old_status
    payload["correction"] = correction
    if appointment.status == Appointment.Status.CANCELLED_BY_CLIENT:
        payload["cancelled_by"] = "client"
    elif appointment.status == Appointment.Status.CANCELLED_BY_MASTER:
        payload["cancelled_by"] = "master"
    record_integration_fact(
        event_type=event_type,
        fact_key=f"{appointment.id}:{old_status}:{appointment.status}:{_version(appointment)}",
        payload=payload,
        source_business_id=appointment.partner_id,
    )


def record_appointment_rescheduled(appointment: Appointment, *, previous_start_at) -> None:
    payload = appointment_payload(appointment)
    payload["previous_start_at"] = previous_start_at.isoformat()
    record_integration_fact(
        event_type="appointment.rescheduled",
        fact_key=(
            f"{appointment.id}:{previous_start_at.isoformat()}:"
            f"{appointment.start_at.isoformat()}:{appointment.updated_at.isoformat()}"
        ),
        payload=payload,
        source_business_id=appointment.partner_id,
    )


def _version(appointment: Appointment) -> str:
    stamp = appointment.status_changed_at or appointment.updated_at
    return stamp.isoformat() if stamp else ""


def record_appointment_services_changed(
    appointment: Appointment,
    *,
    previous_total_amount: int,
) -> None:
    """Record a change of an appointment's service lines, duration, or price."""

    payload = appointment_payload(appointment)
    payload["previous_total_amount"] = previous_total_amount
    record_integration_fact(
        event_type="appointment.services_changed",
        fact_key=f"{appointment.id}:services:{appointment.updated_at.isoformat()}",
        payload=payload,
        source_business_id=appointment.partner_id,
    )
