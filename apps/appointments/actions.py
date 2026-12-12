"""Which actions a partner may take on one appointment right now.

This is the single answer for every partner channel (Django admin, the partner
calendar, the master's Telegram workspace, and the future Mini App). Channels
decide only how to show an action; the owner services re-check the same rules,
so a channel that skips this module still cannot do something the rules forbid.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone

from apps.appointments.direct_changes import (
    appointment_allows_direct_change,
    client_is_unreachable_by_bot,
)
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.proposals import (
    appointment_allows_change_proposal,
    appointment_allows_time_proposal,
)
from apps.appointments.services import (
    FINAL_APPOINTMENT_STATUSES,
    available_appointment_status_targets,
)
from apps.finance.models import PartnerPenaltySettings, Penalty, PenaltyApplication
from apps.finance.selectors import (
    active_penalty_applications_for_appointment,
    debts_applicable_to_appointment,
    penalties_no_longer_matching_status,
    penalty_offer_for_appointment,
)


@dataclass(frozen=True, slots=True)
class AppointmentActions:
    """Partner actions available for one appointment at one moment."""

    status_targets: tuple[str, ...]
    can_confirm_request: bool
    can_decline_request: bool
    can_propose_time: bool
    can_propose_changes: bool
    can_change_directly: bool
    can_message_client: bool
    can_edit_private_note: bool
    pending_master_proposal: AppointmentProposal | None
    no_show_penalty: PartnerPenaltySettings | None
    late_arrival_penalty: PartnerPenaltySettings | None
    late_cancel_penalty: PartnerPenaltySettings | None
    active_penalty_applications: tuple[PenaltyApplication, ...]
    pending_client_request: AppointmentProposal | None = None
    applicable_debts: tuple[Penalty, ...] = ()
    correction_targets: tuple[str, ...] = ()
    outdated_penalties: tuple[Penalty, ...] = ()

    @property
    def can_answer_client_request(self) -> bool:
        return self.pending_client_request is not None

    @property
    def can_apply_debts(self) -> bool:
        return bool(self.applicable_debts)

    @property
    def applicable_debt_amount(self) -> int:
        return sum(penalty.amount for penalty in self.applicable_debts)

    @property
    def can_correct_status(self) -> bool:
        return bool(self.correction_targets)

    @property
    def can_waive_outdated_penalties(self) -> bool:
        return bool(self.outdated_penalties)

    @property
    def can_cancel_pending_proposal(self) -> bool:
        return self.pending_master_proposal is not None

    @property
    def can_settle_penalties(self) -> bool:
        return bool(self.active_penalty_applications)

    @property
    def active_penalty_amount(self) -> int:
        return sum(application.amount_snapshot for application in self.active_penalty_applications)

    def penalty_offer(self, reason: str) -> PartnerPenaltySettings | None:
        return {
            Penalty.Reason.NO_SHOW: self.no_show_penalty,
            Penalty.Reason.LATE_ARRIVAL: self.late_arrival_penalty,
            Penalty.Reason.LATE_CANCEL: self.late_cancel_penalty,
        }.get(reason)


def appointment_actions(
    appointment: Appointment,
    *,
    now: datetime | None = None,
) -> AppointmentActions:
    """Return the partner actions allowed for ``appointment`` right now."""

    current_time = now or timezone.now()
    is_request = appointment.status == Appointment.Status.REQUESTED
    return AppointmentActions(
        status_targets=available_appointment_status_targets(
            appointment=appointment,
            now=current_time,
        ),
        can_confirm_request=is_request,
        can_decline_request=is_request,
        can_propose_time=appointment_allows_time_proposal(appointment, now=current_time),
        can_propose_changes=appointment_allows_change_proposal(appointment, now=current_time),
        can_change_directly=appointment_allows_direct_change(appointment, now=current_time),
        can_message_client=not client_is_unreachable_by_bot(appointment),
        can_edit_private_note=True,
        pending_master_proposal=pending_master_proposal(appointment, now=current_time),
        no_show_penalty=penalty_offer_for_appointment(
            appointment=appointment,
            reason=Penalty.Reason.NO_SHOW,
            now=current_time,
        ),
        late_arrival_penalty=penalty_offer_for_appointment(
            appointment=appointment,
            reason=Penalty.Reason.LATE_ARRIVAL,
            now=current_time,
        ),
        late_cancel_penalty=penalty_offer_for_appointment(
            appointment=appointment,
            reason=Penalty.Reason.LATE_CANCEL,
            now=current_time,
        ),
        active_penalty_applications=tuple(
            active_penalty_applications_for_appointment(appointment=appointment)
        ),
        pending_client_request=pending_client_request(appointment, now=current_time),
        applicable_debts=tuple(debts_applicable_to_appointment(appointment=appointment)),
        correction_targets=(
            available_appointment_status_targets(appointment=appointment, now=current_time)
            if appointment.status in FINAL_APPOINTMENT_STATUSES
            else ()
        ),
        outdated_penalties=tuple(
            penalties_no_longer_matching_status(appointment=appointment, now=current_time)
        ),
    )


def pending_client_request(
    appointment: Appointment,
    *,
    now: datetime | None = None,
) -> AppointmentProposal | None:
    """Return the client's live reschedule request waiting for the master, if any."""

    current_time = now or timezone.now()
    return (
        AppointmentProposal.objects.filter(
            appointment=appointment,
            status=AppointmentProposal.Status.PENDING,
            created_by__isnull=True,
            expires_at__gt=current_time,
        )
        .prefetch_related("options")
        .order_by("-created_at", "-id")
        .first()
    )


def pending_master_proposal(
    appointment: Appointment,
    *,
    now: datetime | None = None,
) -> AppointmentProposal | None:
    """Return the master's live proposal waiting for the client's answer, if any."""

    current_time = now or timezone.now()
    return (
        AppointmentProposal.objects.filter(
            appointment=appointment,
            status=AppointmentProposal.Status.PENDING,
            created_by__isnull=False,
            expires_at__gt=current_time,
        )
        .order_by("-created_at", "-id")
        .first()
    )


@dataclass(frozen=True, slots=True)
class ClientAppointmentActions:
    """What the client may do with their own appointment now (bot and Mini App)."""

    pending_master_proposal: AppointmentProposal | None
    pending_own_request: AppointmentProposal | None
    can_reschedule: bool
    can_cancel: bool


def client_appointment_actions(
    appointment: Appointment,
    *,
    now: datetime | None = None,
) -> ClientAppointmentActions:
    """Return the client's actions; services check the same rules again when called.

    A future requested or confirmed booking can be cancelled (the cancellation policy
    then decides about late cancellations and penalties); only a future confirmed
    booking can be moved by the client.
    """

    current_time = now or timezone.now()
    future_active = (
        appointment.status in (Appointment.Status.REQUESTED, Appointment.Status.CONFIRMED)
        and appointment.start_at > current_time
    )
    return ClientAppointmentActions(
        pending_master_proposal=pending_master_proposal(appointment, now=current_time),
        pending_own_request=pending_client_request(appointment, now=current_time),
        can_reschedule=future_active and appointment.status == Appointment.Status.CONFIRMED,
        can_cancel=future_active,
    )
