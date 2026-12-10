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

from apps.accounts.services import ensure_partner_access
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
)
from apps.audit.services import record_audit_event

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
    """Return whether the admin may offer the direct change action."""

    current_time = now or timezone.now()
    return (
        appointment.status in DIRECT_CHANGE_STATUSES
        and appointment.start_at > current_time
        and client_is_unreachable_by_bot(appointment)
    )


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
    ensure_partner_access(actor, appointment.partner)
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
        if not appointment_allows_direct_change(locked, now=current_time):
            raise ValidationError(
                {
                    "appointment": (
                        "Only a future requested or confirmed appointment of a client the bot "
                        "cannot reach can be changed directly."
                    )
                }
            )
        if AppointmentProposal.objects.filter(
            appointment=locked,
            status=AppointmentProposal.Status.PENDING,
        ).exists():
            raise ValidationError(
                {"appointment": "Cancel the pending proposal before changing this appointment."}
            )

        old_items = tuple(locked.service_items.select_related("service").order_by("sort_order"))
        new_snapshots = _reuse_unchanged_snapshots(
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
        items_changed = [_comparable(item) for item in new_snapshots] != [
            _comparable(_item_snapshot(item)) for item in old_items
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


def _item_snapshot(item) -> dict:
    return {
        "service": item.service,
        "category_name_snapshot": item.category_name_snapshot,
        "service_name_snapshot": item.service_name_snapshot,
        "description_snapshot": item.description_snapshot,
        "price_amount": item.price_amount,
        "currency": item.currency,
        "duration_minutes": item.duration_minutes,
        "is_custom": item.is_custom,
        "is_overridden": item.is_overridden,
        "sort_order": item.sort_order,
    }


def _comparable(snapshot: dict) -> tuple:
    service = snapshot.get("service")
    return (
        service.id if service is not None else None,
        snapshot["service_name_snapshot"],
        snapshot["description_snapshot"],
        snapshot["price_amount"],
        snapshot["currency"],
        snapshot["duration_minutes"],
        snapshot["is_custom"],
        snapshot["is_overridden"],
    )


def _reuse_unchanged_snapshots(*, old_items, new_snapshots) -> tuple[dict, ...]:
    """Keep an unchanged line's original snapshot.

    A line the master left as it was keeps its booked name, category, and
    override marker even if the catalog changed since the booking.
    """

    remaining = [_item_snapshot(item) for item in old_items]
    result: list[dict] = []
    for index, snapshot in enumerate(new_snapshots):
        match = next(
            (old for old in remaining if _same_line(old=old, new=snapshot)),
            None,
        )
        if match is None:
            result.append({**snapshot, "sort_order": index})
            continue
        remaining.remove(match)
        result.append({**match, "sort_order": index})
    return tuple(result)


def _same_line(*, old: dict, new: dict) -> bool:
    same_money = (
        old["price_amount"] == new["price_amount"]
        and old["currency"] == new["currency"]
        and old["duration_minutes"] == new["duration_minutes"]
        and old["description_snapshot"] == new["description_snapshot"]
    )
    if not same_money:
        return False
    if new["service"] is not None:
        return old["service"] is not None and old["service"].id == new["service"].id
    return old["service_name_snapshot"] == new["service_name_snapshot"]
