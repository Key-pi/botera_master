"""Direct appointment changes for clients the bot cannot reach.

A client without a Telegram connection (or one whose bot is unreachable) cannot
confirm a proposal, so the master may save time, service, price, duration, and
client-visible comment changes directly. Every such change is audited with an
optional reason, and the client is not notified.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.appointments.integration_events import (
    record_appointment_rescheduled,
    record_appointment_services_changed,
)
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.selectors import confirmed_appointments_overlapping
from apps.appointments.services import (
    AppointmentServiceItemInput,
    acquire_booking_resource_advisory_lock_if_supported,
    build_service_item_snapshots,
    refresh_confirmed_notifications_after_commit,
    replace_appointment_service_items_from_snapshots,
    reuse_unchanged_service_snapshots,
    service_item_snapshot,
    service_snapshot_comparable,
    validate_client_visible_text,
)
from apps.audit.services import record_audit_event
from apps.team.access import ensure_appointment_permission

if TYPE_CHECKING:
    from apps.accounts.models import User

DIRECT_CHANGE_STATUSES = frozenset({Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED})


def client_is_unreachable_by_bot(appointment: Appointment) -> bool:
    """Return whether the appointment's client cannot receive bot messages."""

    profile = appointment.client_profile
    return profile.telegram_identity_id is None or profile.bot_unreachable


def appointment_allows_direct_change(
    appointment: Appointment,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether a channel may offer the direct change action.

    A pending proposal must be withdrawn or answered first, so the direct change and
    the proposal can never disagree about what the client was offered.
    """

    current_time = now or timezone.now()
    return (
        appointment.status in DIRECT_CHANGE_STATUSES
        and appointment.start_at > current_time
        and client_is_unreachable_by_bot(appointment)
        and not _has_pending_proposal(appointment)
    )


def _has_pending_proposal(appointment: Appointment) -> bool:
    return AppointmentProposal.objects.filter(
        appointment=appointment,
        status=AppointmentProposal.Status.PENDING,
    ).exists()


def change_appointment_directly(
    *,
    actor: User,
    appointment: Appointment,
    start_at: datetime,
    service_items: Sequence[AppointmentServiceItemInput],
    client_comment: str,
    reason: str = "",
    now: datetime | None = None,
) -> Appointment:
    """Save a client-visible change without client confirmation, with an audit record."""

    current_time = now or timezone.now()
    ensure_appointment_permission(actor, appointment, "bookings.manage")
    if timezone.is_naive(start_at):
        raise ValidationError({"start_at": "Datetime must be timezone-aware."})
    if start_at <= current_time:
        raise ValidationError({"start_at": "Choose a time in the future."})

    with transaction.atomic():
        locked = (
            Appointment.objects.select_for_update()
            .select_related("partner", "booking_resource", "client_profile")
            .get(id=appointment.id)
        )
        if _has_pending_proposal(locked):
            raise ValidationError(
                {"appointment": "Cancel the pending proposal before changing this appointment."}
            )
        if not appointment_allows_direct_change(locked, now=current_time):
            raise ValidationError(
                {
                    "appointment": (
                        "Only a future requested or confirmed appointment of a client the bot "
                        "cannot reach can be changed directly."
                    )
                }
            )

        old_items = tuple(locked.service_items.select_related("service").order_by("sort_order"))
        new_snapshots = reuse_unchanged_service_snapshots(
            old_items=old_items,
            new_snapshots=build_service_item_snapshots(
                partner=locked.partner,
                service_items=service_items,
            ),
        )
        currencies = {item["currency"] for item in new_snapshots}
        if len(currencies) != 1:
            raise ValidationError({"service_items": "All services must use one currency."})
        duration_minutes = sum(item["duration_minutes"] for item in new_snapshots)
        end_at = start_at + timedelta(minutes=duration_minutes)
        service_total_amount = sum(item["price_amount"] for item in new_snapshots)

        acquire_booking_resource_advisory_lock_if_supported(locked.booking_resource)
        if (
            locked.status == Appointment.Status.CONFIRMED
            and confirmed_appointments_overlapping(
                booking_resource=locked.booking_resource,
                start_at=start_at,
                end_at=end_at,
                exclude_appointment=locked,
            ).exists()
        ):
            raise ValidationError({"start_at": "This time is already occupied."})

        cleaned_comment = client_comment.strip()
        if cleaned_comment != locked.client_comment:
            validate_client_visible_text(cleaned_comment, field="client_comment")
        items_changed = [service_snapshot_comparable(item) for item in new_snapshots] != [
            service_snapshot_comparable(service_item_snapshot(item)) for item in old_items
        ]
        previous = {
            "start_at": locked.start_at,
            "end_at": locked.end_at,
            "total_amount": locked.total_amount,
            "client_comment": locked.client_comment,
        }
        time_changed = start_at != locked.start_at or end_at != locked.end_at
        comment_changed = cleaned_comment != locked.client_comment
        if not (items_changed or time_changed or comment_changed):
            raise ValidationError({"appointment": "Nothing was changed."})

        locked.start_at = start_at
        locked.end_at = end_at
        locked.client_comment = cleaned_comment
        locked.service_total_amount = service_total_amount
        locked.total_amount = service_total_amount + locked.penalties_total_amount
        locked.currency = currencies.pop()
        locked.save(
            update_fields=[
                "start_at",
                "end_at",
                "client_comment",
                "service_total_amount",
                "total_amount",
                "currency",
                "updated_at",
            ]
        )
        if items_changed:
            replace_appointment_service_items_from_snapshots(
                appointment=locked,
                snapshot_items=new_snapshots,
            )

        record_audit_event(
            partner=locked.partner,
            actor=actor,
            event_type="appointment.changed_directly",
            target=locked,
            message="Appointment changed directly; the client could not confirm or be notified.",
            payload={
                "previous_start_at": previous["start_at"].isoformat(),
                "start_at": locked.start_at.isoformat(),
                "previous_end_at": previous["end_at"].isoformat(),
                "end_at": locked.end_at.isoformat(),
                "previous_total_amount": previous["total_amount"],
                "total_amount": locked.total_amount,
                "currency": locked.currency,
                "services_changed": items_changed,
                "client_comment_changed": comment_changed,
                "service_count": len(new_snapshots),
            },
            reason=reason.strip(),
        )
        if locked.start_at != previous["start_at"]:
            record_appointment_rescheduled(locked, previous_start_at=previous["start_at"])
        if items_changed:
            record_appointment_services_changed(
                locked,
                previous_total_amount=previous["total_amount"],
            )
        if locked.status == Appointment.Status.CONFIRMED and time_changed:
            refresh_confirmed_notifications_after_commit(locked.id)
    return locked
