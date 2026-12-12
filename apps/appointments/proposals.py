from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import timezone as datetime_timezone
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.appointments.integration_events import (
    record_appointment_rescheduled,
    record_appointment_services_changed,
    record_appointment_status_changed,
)
from apps.appointments.models import (
    Appointment,
    AppointmentProposal,
    AppointmentProposalOption,
    AppointmentProposalOptionItem,
)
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
    stale_appointment_notifications_after_commit,
    validate_client_visible_text,
)
from apps.audit.services import record_audit_event
from apps.team.access import ensure_appointment_permission

if TYPE_CHECKING:
    from apps.accounts.models import User
    from apps.clients.models import ClientProfile


PROPOSAL_DEFAULT_LIFETIME = timedelta(hours=48)
# How many times a master picks for one proposal in the bot and the Mini App; the
# client sees each as a button. Admin builds its options with its own formset.
MAX_PROPOSED_TIMES = 5


@dataclass(frozen=True)
class AppointmentProposalOptionInput:
    """Input for one selectable appointment proposal option."""

    start_at: datetime | None = None
    service_items: Sequence[AppointmentServiceItemInput] | None = None
    penalties_total_amount: int | None = None
    is_near_fit: bool = False
    sort_order: int = 0
    # Ready snapshots (for example, unchanged booked lines) win over service_items.
    service_snapshots: Sequence[dict] | None = None
    # None keeps the current client-visible comment; a string replaces it.
    client_comment: str | None = None


def create_appointment_proposal(
    *,
    actor: User | None,
    appointment: Appointment,
    proposal_type: str,
    options: Sequence[AppointmentProposalOptionInput],
    message: str = "",
    reason: str = "",
    expires_at: datetime | None = None,
) -> AppointmentProposal:
    """Create a typed appointment proposal and supersede older pending proposals."""

    if actor is not None:
        ensure_appointment_permission(actor, appointment, _proposal_permission(appointment))
    if proposal_type not in AppointmentProposal.Type.values:
        raise ValidationError({"type": "Unknown appointment proposal type."})
    if not options:
        raise ValidationError({"options": "At least one proposal option is required."})
    message = validate_client_visible_text(message, field="message")
    reason = validate_client_visible_text(reason, field="reason")

    expires_at = expires_at or timezone.now() + PROPOSAL_DEFAULT_LIFETIME
    _validate_aware_datetime(expires_at, "expires_at")
    now = timezone.now()

    with transaction.atomic():
        appointment = (
            Appointment.objects.select_for_update()
            .select_related("partner", "booking_resource", "client_profile")
            .get(id=appointment.id)
        )
        _validate_proposal_type_for_appointment(
            appointment=appointment,
            proposal_type=proposal_type,
        )
        AppointmentProposal.objects.filter(
            appointment=appointment,
            status=AppointmentProposal.Status.PENDING,
        ).update(status=AppointmentProposal.Status.SUPERSEDED, responded_at=now)

        proposal = AppointmentProposal.objects.create(
            partner=appointment.partner,
            appointment=appointment,
            type=proposal_type,
            status=AppointmentProposal.Status.PENDING,
            created_by=actor,
            expires_at=expires_at,
            message=message,
            reason=reason,
        )
        for index, option_input in enumerate(options):
            _create_proposal_option(
                proposal=proposal,
                appointment=appointment,
                option_input=option_input,
                default_sort_order=index,
            )
        record_audit_event(
            partner=appointment.partner,
            actor=actor,
            event_type="appointment.proposal_created",
            target=proposal,
            message="Appointment change proposal created.",
            payload={
                "appointment_id": str(appointment.id),
                "proposal_type": proposal_type,
                "option_count": len(options),
                "expires_at": expires_at.isoformat(),
            },
        )
        if proposal_type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES:
            _on_commit_stale_pending_request_notifications(appointment.id)
        if actor is None:
            _on_commit_schedule_master_client_reschedule_notification(proposal.id)
        else:
            _on_commit_schedule_client_proposal_notification(proposal.id)
    return proposal


def appointment_allows_time_proposal(
    appointment: Appointment,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether any channel may propose new times for this booking.

    A booking request gets alternatives even when its requested time has passed;
    a confirmed booking must still be ahead. The client must be reachable by bot.
    """

    from apps.appointments.direct_changes import client_is_unreachable_by_bot

    current_time = now or timezone.now()
    if appointment.status == Appointment.Status.REQUESTED:
        allowed_by_status = True
    elif appointment.status == Appointment.Status.CONFIRMED:
        allowed_by_status = appointment.start_at > current_time
    else:
        allowed_by_status = False
    return allowed_by_status and not client_is_unreachable_by_bot(appointment)


def propose_appointment_times(
    *,
    actor: User,
    appointment: Appointment,
    start_ats: Iterable[datetime],
    message: str = "",
    reason: str = "",
    now: datetime | None = None,
) -> AppointmentProposal:
    """Propose one or more new times; the one rule for admin, bot, and Mini App.

    Any future time is allowed, inside or outside availability, as long as it does
    not overlap another confirmed appointment. A time that lands on a near-fit slot
    is marked near-fit. Requests get "alternatives", confirmed bookings get a
    reschedule proposal; the booking changes only when the client accepts.
    """

    from apps.appointments.client_booking import matching_bookable_slot

    current_time = now or timezone.now()
    ensure_appointment_permission(actor, appointment, _proposal_permission(appointment))
    unique_start_ats: list[datetime] = []
    for value in start_ats:
        _validate_aware_datetime(value, "start_at")
        normalized = value.astimezone(datetime_timezone.utc)
        if normalized not in unique_start_ats:
            unique_start_ats.append(normalized)
    if not unique_start_ats:
        raise ValidationError({"options": "Select at least one alternative time."})

    with transaction.atomic():
        locked = (
            Appointment.objects.select_for_update()
            .select_related("partner", "booking_resource", "client_profile")
            .prefetch_related("service_items")
            .get(id=appointment.id)
        )
        if not appointment_allows_time_proposal(locked, now=current_time):
            raise ValidationError(
                {
                    "appointment": (
                        "New times can be proposed only for a request or a future confirmed "
                        "appointment of a client the bot can reach."
                    )
                }
            )
        duration = timedelta(
            minutes=sum(item.duration_minutes for item in locked.service_items.all())
        )
        options: list[AppointmentProposalOptionInput] = []
        for index, start_at in enumerate(sorted(unique_start_ats)):
            if start_at <= current_time:
                raise ValidationError({"start_at": "Proposed time must be in the future."})
            if start_at == locked.start_at:
                raise ValidationError(
                    {"start_at": "Choose a time different from the current booking."}
                )
            if confirmed_appointments_overlapping(
                booking_resource=locked.booking_resource,
                start_at=start_at,
                end_at=start_at + duration,
                exclude_appointment=(
                    locked if locked.status == Appointment.Status.CONFIRMED else None
                ),
            ).exists():
                raise ValidationError({"start_at": "This time is already occupied."})
            slot = matching_bookable_slot(appointment=locked, start_at=start_at, now=current_time)
            options.append(
                AppointmentProposalOptionInput(
                    start_at=start_at,
                    is_near_fit=bool(slot and slot.is_near_fit),
                    sort_order=index,
                )
            )
        return create_appointment_proposal(
            actor=actor,
            appointment=locked,
            proposal_type=(
                AppointmentProposal.Type.REQUESTED_ALTERNATIVES
                if locked.status == Appointment.Status.REQUESTED
                else AppointmentProposal.Type.RESCHEDULE_CONFIRMED
            ),
            options=options,
            message=message.strip(),
            reason=reason.strip(),
        )


def appointment_allows_change_proposal(
    appointment: Appointment,
    *,
    now: datetime | None = None,
) -> bool:
    """Return whether admin and Telegram may offer "propose changes" for this booking."""

    from apps.appointments.direct_changes import client_is_unreachable_by_bot

    current_time = now or timezone.now()
    return (
        appointment.status == Appointment.Status.CONFIRMED
        and appointment.start_at > current_time
        and not client_is_unreachable_by_bot(appointment)
    )


def create_appointment_change_proposal(
    *,
    actor: User,
    appointment: Appointment,
    start_at: datetime,
    service_items: Sequence[AppointmentServiceItemInput],
    client_comment: str,
    message: str = "",
    now: datetime | None = None,
) -> AppointmentProposal:
    """Propose client-visible changes to a future confirmed appointment.

    Time, service lines (with price and duration), and the client-visible comment
    may change; the appointment stays as it is until the client accepts. Clients
    the bot cannot reach get a direct change instead (``direct_changes``).
    """

    from apps.appointments.direct_changes import client_is_unreachable_by_bot

    current_time = now or timezone.now()
    ensure_appointment_permission(actor, appointment, "bookings.manage")
    _validate_aware_datetime(start_at, "start_at")
    if start_at <= current_time:
        raise ValidationError({"start_at": "Choose a time in the future."})
    appointment = (
        Appointment.objects.select_related("partner", "booking_resource", "client_profile")
        .prefetch_related("service_items__service")
        .get(id=appointment.id)
    )
    if appointment.status != Appointment.Status.CONFIRMED or appointment.start_at <= current_time:
        raise ValidationError(
            {"appointment": "Only a future confirmed appointment can get a change proposal."}
        )
    if client_is_unreachable_by_bot(appointment):
        raise ValidationError(
            {"appointment": "The bot cannot reach this client; change the appointment directly."}
        )

    old_items = tuple(appointment.service_items.order_by("sort_order"))
    new_snapshots = reuse_unchanged_service_snapshots(
        old_items=old_items,
        new_snapshots=build_service_item_snapshots(
            partner=appointment.partner,
            service_items=service_items,
        ),
    )
    services_changed = [service_snapshot_comparable(item) for item in new_snapshots] != [
        service_snapshot_comparable(service_item_snapshot(item)) for item in old_items
    ]
    duration_minutes = _snapshot_duration_minutes(new_snapshots)
    end_at = start_at + timedelta(minutes=duration_minutes)
    cleaned_comment = client_comment.strip()
    time_changed = start_at != appointment.start_at
    comment_changed = cleaned_comment != appointment.client_comment
    if not (services_changed or time_changed or comment_changed):
        raise ValidationError({"appointment": "Nothing was changed."})
    if confirmed_appointments_overlapping(
        booking_resource=appointment.booking_resource,
        start_at=start_at,
        end_at=end_at,
        exclude_appointment=appointment,
    ).exists():
        raise ValidationError({"start_at": "This time is already occupied."})

    return create_appointment_proposal(
        actor=actor,
        appointment=appointment,
        proposal_type=AppointmentProposal.Type.APPOINTMENT_CHANGE,
        options=[
            AppointmentProposalOptionInput(
                start_at=start_at if time_changed else None,
                service_snapshots=new_snapshots if services_changed else None,
                client_comment=cleaned_comment if comment_changed else None,
            )
        ],
        message=message.strip(),
    )


def accept_appointment_proposal_option(
    *,
    client_profile: ClientProfile,
    option: AppointmentProposalOption,
    now: datetime | None = None,
) -> Appointment:
    """Accept a pending proposal option from the appointment client's bot context."""

    return _accept_appointment_proposal_option(
        option=option,
        client_profile=client_profile,
        actor=None,
        now=now,
    )


def accept_appointment_proposal_option_as_partner(
    *,
    actor: User,
    option: AppointmentProposalOption,
    now: datetime | None = None,
) -> Appointment:
    """Accept a pending proposal option from the partner admin context."""

    return _accept_appointment_proposal_option(
        option=option,
        client_profile=None,
        actor=actor,
        now=now,
    )


def decline_appointment_proposal(
    *,
    client_profile: ClientProfile,
    proposal: AppointmentProposal,
    now: datetime | None = None,
) -> AppointmentProposal:
    """Decline a pending proposal from the appointment client's bot context."""

    now = now or timezone.now()
    with transaction.atomic():
        proposal = (
            AppointmentProposal.objects.select_for_update()
            .select_related("appointment", "appointment__client_profile")
            .get(id=proposal.id)
        )
        if proposal.appointment.client_profile_id != client_profile.id:
            raise ValidationError({"proposal": "Proposal does not belong to this client."})
        if proposal.created_by_id is None:
            raise ValidationError({"proposal": "A client cannot decline their own request."})
        _validate_pending_proposal(proposal=proposal, now=now)
        proposal.status = AppointmentProposal.Status.DECLINED
        proposal.responded_at = now
        proposal.save(update_fields=["status", "responded_at", "updated_at"])
        record_audit_event(
            partner=proposal.partner,
            actor=None,
            event_type="appointment.proposal_declined",
            target=proposal,
            message="Appointment change proposal declined by client.",
            payload={"appointment_id": str(proposal.appointment_id)},
        )
        _on_commit_schedule_proposal_response_notification(proposal.id)
        if (
            proposal.type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES
            and proposal.appointment.status == Appointment.Status.REQUESTED
        ):
            _on_commit_schedule_stale_requested_notification(proposal.appointment_id)
    return proposal


def decline_appointment_proposal_as_partner(
    *,
    actor: User,
    proposal: AppointmentProposal,
    now: datetime | None = None,
) -> AppointmentProposal:
    """Decline a client-created reschedule request from the partner admin."""

    now = now or timezone.now()
    with transaction.atomic():
        proposal = (
            AppointmentProposal.objects.select_for_update()
            .select_related("partner", "appointment")
            .get(id=proposal.id)
        )
        ensure_appointment_permission(actor, proposal.appointment, "bookings.manage")
        if proposal.created_by_id is not None:
            raise ValidationError({"proposal": "Only a client request can be declined here."})
        _validate_pending_proposal(proposal=proposal, now=now)
        proposal.status = AppointmentProposal.Status.DECLINED
        proposal.responded_at = now
        proposal.save(update_fields=["status", "responded_at", "updated_at"])
        record_audit_event(
            partner=proposal.partner,
            actor=actor,
            event_type="appointment.client_reschedule_declined",
            target=proposal,
            message="Client reschedule request declined by partner.",
            payload={"appointment_id": str(proposal.appointment_id)},
        )
        _on_commit_schedule_proposal_response_notification(proposal.id)
    return proposal


def cancel_appointment_proposal(
    *,
    actor: User,
    proposal: AppointmentProposal,
    now: datetime | None = None,
) -> AppointmentProposal:
    """Cancel a pending proposal from the partner admin context."""

    now = now or timezone.now()
    with transaction.atomic():
        proposal = (
            AppointmentProposal.objects.select_for_update()
            .select_related("partner", "appointment")
            .get(id=proposal.id)
        )
        ensure_appointment_permission(actor, proposal.appointment, "bookings.manage")
        _validate_pending_proposal(proposal=proposal, now=now)
        proposal.status = AppointmentProposal.Status.CANCELLED
        proposal.responded_at = now
        proposal.save(update_fields=["status", "responded_at", "updated_at"])
        record_audit_event(
            partner=proposal.partner,
            actor=actor,
            event_type="appointment.proposal_cancelled",
            target=proposal,
            message="Appointment change proposal cancelled by partner.",
            payload={"appointment_id": str(proposal.appointment_id)},
        )
        if (
            proposal.type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES
            and proposal.appointment.status == Appointment.Status.REQUESTED
        ):
            _on_commit_schedule_stale_requested_notification(proposal.appointment_id)
    return proposal


def expire_pending_appointment_proposals(
    *,
    now: datetime | None = None,
    limit: int = 100,
) -> int:
    """Expire due proposals and cancel requested appointments when approved rules require it."""

    now = now or timezone.now()
    proposal_ids = list(
        AppointmentProposal.objects.filter(
            status=AppointmentProposal.Status.PENDING,
            expires_at__lte=now,
        )
        .order_by("expires_at")
        .values_list("id", flat=True)[:limit]
    )
    expired_count = 0
    for proposal_id in proposal_ids:
        with transaction.atomic():
            proposal = (
                AppointmentProposal.objects.select_for_update()
                .select_related("appointment", "appointment__booking_resource")
                .get(id=proposal_id)
            )
            if proposal.status != AppointmentProposal.Status.PENDING or proposal.expires_at > now:
                continue
            appointment = Appointment.objects.select_for_update().get(id=proposal.appointment_id)
            proposal.status = AppointmentProposal.Status.EXPIRED
            proposal.responded_at = now
            proposal.save(update_fields=["status", "responded_at", "updated_at"])
            expired_count += 1

            appointment_cancelled = False
            if (
                proposal.type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES
                and appointment.status == Appointment.Status.REQUESTED
            ):
                appointment.status = Appointment.Status.CANCELLED_BY_MASTER
                appointment.client_visible_reason = proposal.reason or "Proposal expired."
                appointment.cancelled_at = now
                appointment.status_changed_at = now
                appointment.save(
                    update_fields=[
                        "status",
                        "client_visible_reason",
                        "cancelled_at",
                        "status_changed_at",
                        "updated_at",
                    ]
                )
                stale_appointment_notifications_after_commit(appointment.id)
                appointment_cancelled = True
            record_audit_event(
                partner=proposal.partner,
                actor=None,
                event_type="appointment.proposal_expired",
                target=proposal,
                message="Appointment change proposal expired.",
                payload={
                    "appointment_id": str(appointment.id),
                    "appointment_cancelled": appointment_cancelled,
                },
            )
            _on_commit_schedule_expired_proposal_notifications(proposal.id)
    return expired_count


def _accept_appointment_proposal_option(
    *,
    option: AppointmentProposalOption,
    client_profile: ClientProfile | None,
    actor: User | None,
    now: datetime | None,
) -> Appointment:
    now = now or timezone.now()
    with transaction.atomic():
        option = (
            AppointmentProposalOption.objects.select_for_update()
            .select_related("proposal", "proposal__partner")
            .prefetch_related("service_items")
            .get(id=option.id)
        )
        proposal = (
            AppointmentProposal.objects.select_for_update()
            .select_related("appointment", "appointment__booking_resource")
            .get(id=option.proposal_id)
        )
        appointment = (
            Appointment.objects.select_for_update()
            .select_related("partner", "booking_resource", "client_profile")
            .get(id=proposal.appointment_id)
        )
        if client_profile is not None and appointment.client_profile_id != client_profile.id:
            raise ValidationError({"proposal": "Proposal does not belong to this client."})
        if client_profile is not None and proposal.created_by_id is None:
            raise ValidationError({"proposal": "A client cannot accept their own request."})
        if actor is not None:
            ensure_appointment_permission(actor, proposal.appointment, "bookings.manage")
            if proposal.created_by_id is not None:
                raise ValidationError(
                    {"proposal": "Only a client-created request can be accepted here."}
                )
        _validate_pending_proposal(proposal=proposal, now=now)
        _validate_acceptance_status(appointment=appointment, proposal=proposal)

        start_at, end_at = _candidate_interval(appointment=appointment, option=option)
        previous_start_at = appointment.start_at
        previous_status = appointment.status
        previous_total_amount = appointment.total_amount
        option_changes_services = option.service_items.exists()
        acquire_booking_resource_advisory_lock_if_supported(appointment.booking_resource)
        _raise_if_accepted_option_overlaps(
            appointment=appointment,
            start_at=start_at,
            end_at=end_at,
        )

        _apply_option_to_appointment(
            appointment=appointment,
            proposal=proposal,
            option=option,
            start_at=start_at,
            end_at=end_at,
            changed_at=now,
        )
        option.selected_at = now
        option.save(update_fields=["selected_at"])
        proposal.status = AppointmentProposal.Status.ACCEPTED
        proposal.responded_at = now
        proposal.selected_option = option
        proposal.save(update_fields=["status", "responded_at", "selected_option", "updated_at"])
        record_audit_event(
            partner=appointment.partner,
            actor=actor,
            event_type="appointment.proposal_accepted",
            target=proposal,
            message="Appointment change proposal accepted.",
            payload={
                "appointment_id": str(appointment.id),
                "selected_option_id": str(option.id),
            },
        )
        if appointment.status != previous_status:
            record_appointment_status_changed(appointment, old_status=previous_status)
        if appointment.start_at != previous_start_at:
            record_appointment_rescheduled(appointment, previous_start_at=previous_start_at)
        if option_changes_services:
            record_appointment_services_changed(
                appointment,
                previous_total_amount=previous_total_amount,
            )
        refresh_confirmed_notifications_after_commit(appointment.id)
        _on_commit_schedule_proposal_response_notification(proposal.id)
    return appointment


def _create_proposal_option(
    *,
    proposal: AppointmentProposal,
    appointment: Appointment,
    option_input: AppointmentProposalOptionInput,
    default_sort_order: int,
) -> AppointmentProposalOption:
    snapshot_items = _proposal_option_snapshots(
        appointment=appointment,
        option_input=option_input,
    )
    total_duration_minutes = _snapshot_duration_minutes(snapshot_items)
    service_total_amount = _snapshot_service_total(snapshot_items)
    penalties_total_amount = (
        appointment.penalties_total_amount
        if option_input.penalties_total_amount is None
        else option_input.penalties_total_amount
    )
    if penalties_total_amount < 0:
        raise ValidationError({"penalties_total_amount": "Penalties total cannot be negative."})

    start_at = option_input.start_at
    end_at = None
    if start_at is not None:
        _validate_aware_datetime(start_at, "start_at")
        end_at = start_at + timedelta(minutes=total_duration_minutes)

    option = AppointmentProposalOption.objects.create(
        proposal=proposal,
        start_at=start_at,
        end_at=end_at,
        total_duration_minutes=total_duration_minutes,
        service_total_amount=service_total_amount,
        penalties_total_amount=penalties_total_amount,
        total_amount=service_total_amount + penalties_total_amount,
        currency=_snapshot_currency(snapshot_items),
        is_near_fit=option_input.is_near_fit,
        sort_order=option_input.sort_order or default_sort_order,
        changes_client_comment=option_input.client_comment is not None,
        client_comment=validate_client_visible_text(
            option_input.client_comment or "",
            field="client_comment",
        ),
    )
    if option_input.service_items is not None or option_input.service_snapshots is not None:
        AppointmentProposalOptionItem.objects.bulk_create(
            [AppointmentProposalOptionItem(option=option, **item) for item in snapshot_items]
        )
    return option


def _proposal_option_snapshots(
    *,
    appointment: Appointment,
    option_input: AppointmentProposalOptionInput,
) -> tuple[dict, ...]:
    if option_input.service_snapshots is not None:
        if not option_input.service_snapshots:
            raise ValidationError({"service_items": "At least one service item is required."})
        return tuple(option_input.service_snapshots)
    if option_input.service_items is not None:
        return build_service_item_snapshots(
            partner=appointment.partner,
            service_items=option_input.service_items,
        )
    return tuple(_appointment_item_snapshot(item) for item in appointment.service_items.all())


def _appointment_item_snapshot(item) -> dict:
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


def _option_item_snapshot(item: AppointmentProposalOptionItem) -> dict:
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


def _apply_option_to_appointment(
    *,
    appointment: Appointment,
    proposal: AppointmentProposal,
    option: AppointmentProposalOption,
    start_at: datetime,
    end_at: datetime,
    changed_at: datetime,
) -> None:
    update_fields = [
        "start_at",
        "end_at",
        "source",
        "service_total_amount",
        "total_amount",
        "currency",
        "updated_at",
    ]
    appointment.start_at = start_at
    appointment.end_at = end_at
    appointment.source = Appointment.Source.PROPOSAL
    appointment.service_total_amount = option.service_total_amount
    # Applied debts belong to finance and may have changed after the proposal was
    # sent, so the locked appointment keeps its current penalty total.
    appointment.total_amount = option.service_total_amount + appointment.penalties_total_amount
    appointment.currency = option.currency
    appointment.is_near_fit = option.is_near_fit
    update_fields.append("is_near_fit")
    if option.changes_client_comment:
        appointment.client_comment = option.client_comment
        update_fields.append("client_comment")

    if proposal.type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES:
        appointment.status = Appointment.Status.CONFIRMED
        appointment.confirmed_at = changed_at
        appointment.status_changed_at = changed_at
        update_fields.extend(["status", "confirmed_at", "status_changed_at"])

    appointment.save(update_fields=update_fields)
    option_items = tuple(option.service_items.all())
    if option_items:
        replace_appointment_service_items_from_snapshots(
            appointment=appointment,
            snapshot_items=tuple(_option_item_snapshot(item) for item in option_items),
        )


def _candidate_interval(
    *,
    appointment: Appointment,
    option: AppointmentProposalOption,
) -> tuple[datetime, datetime]:
    if option.start_at is not None and option.end_at is not None:
        return option.start_at, option.end_at
    start_at = appointment.start_at
    return start_at, start_at + timedelta(minutes=option.total_duration_minutes)


def _raise_if_accepted_option_overlaps(
    *,
    appointment: Appointment,
    start_at: datetime,
    end_at: datetime,
) -> None:
    exclude_appointment = (
        appointment if appointment.status == Appointment.Status.CONFIRMED else None
    )
    if confirmed_appointments_overlapping(
        booking_resource=appointment.booking_resource,
        start_at=start_at,
        end_at=end_at,
        exclude_appointment=exclude_appointment,
    ).exists():
        raise ValidationError({"start_at": "This time is already occupied."})


def _validate_proposal_type_for_appointment(
    *,
    appointment: Appointment,
    proposal_type: str,
) -> None:
    if (
        proposal_type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES
        and appointment.status != Appointment.Status.REQUESTED
    ):
        raise ValidationError(
            {"appointment": "Requested alternatives require a requested appointment."}
        )
    if (
        proposal_type
        in {
            AppointmentProposal.Type.RESCHEDULE_CONFIRMED,
            AppointmentProposal.Type.APPOINTMENT_CHANGE,
        }
        and appointment.status != Appointment.Status.CONFIRMED
    ):
        raise ValidationError(
            {"appointment": "This proposal type requires a confirmed appointment."}
        )


def _validate_acceptance_status(
    *,
    appointment: Appointment,
    proposal: AppointmentProposal,
) -> None:
    if proposal.type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES:
        if appointment.status != Appointment.Status.REQUESTED:
            raise ValidationError({"appointment": "Appointment is no longer requested."})
        return
    if appointment.status != Appointment.Status.CONFIRMED:
        raise ValidationError({"appointment": "Appointment is no longer confirmed."})


def _validate_pending_proposal(
    *,
    proposal: AppointmentProposal,
    now: datetime,
) -> None:
    if proposal.status != AppointmentProposal.Status.PENDING:
        raise ValidationError({"proposal": "Proposal is not pending."})
    if proposal.expires_at <= now:
        raise ValidationError({"proposal": "Proposal is expired."})


def _validate_aware_datetime(value: datetime, field_name: str) -> None:
    if timezone.is_naive(value):
        raise ValidationError({field_name: "Datetime must be timezone-aware."})


def _snapshot_duration_minutes(snapshot_items: Sequence[dict]) -> int:
    return sum(item["duration_minutes"] for item in snapshot_items)


def _snapshot_service_total(snapshot_items: Sequence[dict]) -> int:
    return sum(item["price_amount"] for item in snapshot_items)


def _snapshot_currency(snapshot_items: Sequence[dict]) -> str:
    currencies = {item["currency"] for item in snapshot_items}
    if len(currencies) != 1:
        raise ValidationError({"currency": "All service items must use one currency."})
    return currencies.pop()


def _on_commit_schedule_client_proposal_notification(proposal_id) -> None:
    transaction.on_commit(lambda: _schedule_client_proposal_notification(proposal_id))


def _on_commit_stale_pending_request_notifications(appointment_id) -> None:
    transaction.on_commit(lambda: _stale_pending_request_notifications(appointment_id))


def _on_commit_schedule_stale_requested_notification(appointment_id) -> None:
    transaction.on_commit(lambda: _schedule_stale_requested_notification(appointment_id))


def _on_commit_schedule_master_client_reschedule_notification(proposal_id) -> None:
    transaction.on_commit(lambda: _schedule_master_client_reschedule_notification(proposal_id))


def _on_commit_schedule_proposal_response_notification(proposal_id) -> None:
    transaction.on_commit(lambda: _schedule_proposal_response_notification(proposal_id))


def _on_commit_schedule_expired_proposal_notifications(proposal_id) -> None:
    transaction.on_commit(lambda: _schedule_expired_proposal_notifications(proposal_id))


def _schedule_client_proposal_notification(proposal_id) -> None:
    from apps.notifications.services import schedule_client_appointment_proposal_notification

    proposal = (
        AppointmentProposal.objects.select_related(
            "partner",
            "appointment",
            "appointment__client_profile",
        )
        .prefetch_related("options", "appointment__service_items")
        .get(id=proposal_id)
    )
    schedule_client_appointment_proposal_notification(proposal=proposal)


def _stale_pending_request_notifications(appointment_id) -> None:
    from apps.notifications.services import stale_pending_request_notifications

    appointment = Appointment.objects.get(id=appointment_id)
    stale_pending_request_notifications(appointment=appointment)


def _schedule_stale_requested_notification(appointment_id) -> None:
    from apps.notifications.services import resume_stale_requested_notification

    appointment = Appointment.objects.select_related("partner", "client_profile").get(
        id=appointment_id
    )
    resume_stale_requested_notification(
        appointment=appointment,
        anchor_at=timezone.now(),
    )


def _schedule_master_client_reschedule_notification(proposal_id) -> None:
    from apps.notifications.services import schedule_master_client_reschedule_notification

    proposal = (
        AppointmentProposal.objects.select_related(
            "partner",
            "appointment",
            "appointment__client_profile",
        )
        .prefetch_related("options", "appointment__service_items")
        .get(id=proposal_id)
    )
    schedule_master_client_reschedule_notification(
        appointment=proposal.appointment,
        proposal=proposal,
    )


def _schedule_proposal_response_notification(proposal_id) -> None:
    from apps.notifications.services import (
        schedule_client_proposal_response_notification,
        schedule_master_proposal_response_notification,
    )

    proposal = AppointmentProposal.objects.select_related(
        "partner",
        "appointment",
        "appointment__client_profile",
        "selected_option",
        "created_by",
    ).get(id=proposal_id)
    if proposal.created_by_id is None:
        schedule_client_proposal_response_notification(proposal=proposal)
        return
    schedule_master_proposal_response_notification(proposal=proposal)


def _schedule_expired_proposal_notifications(proposal_id) -> None:
    from apps.notifications.services import schedule_expired_proposal_notifications

    proposal = AppointmentProposal.objects.select_related(
        "partner",
        "appointment",
        "appointment__client_profile",
    ).get(id=proposal_id)
    schedule_expired_proposal_notifications(proposal=proposal)


def _proposal_permission(appointment: Appointment) -> str:
    """Other times for a request decide the request; for a booking they manage it."""

    if appointment.status == Appointment.Status.REQUESTED:
        return "bookings.requests"
    return "bookings.manage"
