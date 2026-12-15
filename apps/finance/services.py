from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.accounts.services import ensure_partner_access
from apps.appointments.models import Appointment
from apps.audit.services import record_audit_event
from apps.catalog.models import DEFAULT_CURRENCY
from apps.finance.models import Expense, PartnerPenaltySettings, Penalty, PenaltyApplication
from apps.finance.selectors import (
    PENALTY_APPLICATION_BLOCKED_STATUSES,
    appointment_penalty_status_allows,
    penalty_is_outdated_for_appointment,
)
from apps.team.access import ensure_appointment_permission, ensure_team_permission

if TYPE_CHECKING:
    from datetime import date

    from apps.accounts.models import User
    from apps.clients.models import ClientProfile
    from apps.partners.models import Partner


APPLICATION_TOTAL_STATUSES = (
    PenaltyApplication.Status.ACTIVE,
    PenaltyApplication.Status.SETTLED,
)


@dataclass(frozen=True, slots=True)
class ExpenseDetails:
    """Normalized partner-controlled expense values."""

    date: date
    amount: int
    currency: str
    description: str


def get_or_create_penalty_settings(*, partner: Partner) -> PartnerPenaltySettings:
    """Return partner penalty settings, creating default disabled settings if needed."""

    settings, _created = PartnerPenaltySettings.objects.get_or_create(partner=partner)
    return settings


def stored_penalty_settings_problems(*, partner: Partner) -> tuple[str, ...]:
    """Return areas whose stored penalty values fail today's validation (read-only)."""

    settings = PartnerPenaltySettings.objects.filter(partner=partner).first()
    if settings is None:
        return ()
    try:
        for field_name in (
            "late_cancel_penalty_amount",
            "no_show_penalty_amount",
            "late_arrival_penalty_amount",
        ):
            _validate_non_negative_money(getattr(settings, field_name), field_name)
        if settings.late_arrival_threshold_minutes <= 0:
            raise ValidationError({"late_arrival_threshold_minutes": "Must be positive."})
    except ValidationError:
        return ("penalties",)
    return ()


def update_penalty_settings(
    *,
    actor: User,
    partner: Partner,
    penalties_enabled: bool | None = None,
    late_cancel_penalty_amount: int | None = None,
    no_show_penalty_amount: int | None = None,
    late_arrival_threshold_minutes: int | None = None,
    late_arrival_penalty_amount: int | None = None,
) -> PartnerPenaltySettings:
    """Update partner penalty behavior through explicit validation."""

    ensure_team_permission(actor, partner, "salon.settings", require_all=True)
    with transaction.atomic():
        settings, _created = PartnerPenaltySettings.objects.select_for_update().get_or_create(
            partner=partner
        )
        if penalties_enabled is not None:
            settings.penalties_enabled = bool(penalties_enabled)
        if late_cancel_penalty_amount is not None:
            _validate_non_negative_money(late_cancel_penalty_amount, "late_cancel_penalty_amount")
            settings.late_cancel_penalty_amount = late_cancel_penalty_amount
        if no_show_penalty_amount is not None:
            _validate_non_negative_money(no_show_penalty_amount, "no_show_penalty_amount")
            settings.no_show_penalty_amount = no_show_penalty_amount
        if late_arrival_threshold_minutes is not None:
            if late_arrival_threshold_minutes <= 0:
                raise ValidationError(
                    {"late_arrival_threshold_minutes": "Late-arrival threshold must be positive."}
                )
            settings.late_arrival_threshold_minutes = late_arrival_threshold_minutes
        if late_arrival_penalty_amount is not None:
            _validate_non_negative_money(
                late_arrival_penalty_amount,
                "late_arrival_penalty_amount",
            )
            settings.late_arrival_penalty_amount = late_arrival_penalty_amount
        settings.currency = DEFAULT_CURRENCY
        settings.save()
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="penalty.settings_updated",
            target=settings,
            message="Penalty settings updated.",
            payload={
                "penalties_enabled": settings.penalties_enabled,
                "late_cancel_penalty_amount": settings.late_cancel_penalty_amount,
                "no_show_penalty_amount": settings.no_show_penalty_amount,
                "late_arrival_threshold_minutes": settings.late_arrival_threshold_minutes,
                "late_arrival_penalty_amount": settings.late_arrival_penalty_amount,
                "currency": settings.currency,
            },
        )
    return settings


def create_penalty(
    *,
    actor: User | None,
    partner: Partner,
    client_profile: ClientProfile,
    reason: str,
    amount: int,
    source_appointment: Appointment | None = None,
    late_by_minutes: int | None = None,
    note: str = "",
    currency: str = DEFAULT_CURRENCY,
    check_source_status: bool = False,
) -> Penalty:
    """Create a partner-scoped client penalty/debt.

    The incident creators below pass ``check_source_status`` so the appointment
    status is checked again under the row lock.
    """

    _ensure_actor_or_runtime_access(actor=actor, partner=partner)
    _validate_penalty_reason(reason)
    _validate_non_negative_money(amount, "amount")
    currency = _normalize_currency(currency)
    if client_profile.partner_id != partner.id:
        raise ValidationError({"client_profile": "Client must belong to this partner."})
    if source_appointment is not None:
        _validate_appointment_scope(
            partner=partner,
            appointment=source_appointment,
            client_profile=client_profile,
        )
    if late_by_minutes is not None:
        if reason != Penalty.Reason.LATE_ARRIVAL:
            raise ValidationError(
                {"late_by_minutes": "Late minutes are only valid for late-arrival penalties."}
            )
        if late_by_minutes <= 0:
            raise ValidationError({"late_by_minutes": "Late minutes must be positive."})

    with transaction.atomic():
        if source_appointment is not None:
            source_appointment = Appointment.objects.select_for_update().get(
                id=source_appointment.id
            )
            _validate_appointment_scope(
                partner=partner,
                appointment=source_appointment,
                client_profile=client_profile,
            )
            # The caller checked the status on an unlocked copy; a concurrent
            # correction may have changed it, so check again under the lock.
            if check_source_status and not appointment_penalty_status_allows(
                appointment=source_appointment,
                reason=reason,
            ):
                raise ValidationError(
                    {"appointment": "The appointment status no longer allows this penalty."}
                )
            if Penalty.objects.filter(
                source_appointment=source_appointment,
                reason=reason,
            ).exists():
                raise ValidationError(
                    {"penalty": "This appointment already has a penalty for this reason."}
                )
        penalty = Penalty.objects.create(
            partner=partner,
            client_profile=client_profile,
            source_appointment=source_appointment,
            reason=reason,
            amount=amount,
            currency=currency,
            late_by_minutes=late_by_minutes,
            note=note,
            created_by=actor,
        )
        _record_penalty_audit(
            penalty=penalty,
            actor=actor,
            event_type="penalty.created",
            message="Penalty created.",
        )
        _on_commit_schedule_penalty_notification(penalty_id=penalty.id, event="created")
    return penalty


def create_late_cancel_penalty_for_appointment(
    *,
    actor: User | None,
    appointment: Appointment,
    note: str = "",
) -> Penalty:
    """Create the configured late-cancellation penalty for an appointment.

    The client's own late cancellation creates it automatically (``actor`` is
    None); a master may create it for an appointment cancelled late by either
    side, for example when the client asked the master to cancel.
    """

    if actor is not None:
        ensure_appointment_permission(actor, appointment, "finance.penalties")
    settings = _penalty_settings_enabled(appointment.partner)
    if appointment.status not in {
        Appointment.Status.CANCELLED_BY_CLIENT,
        Appointment.Status.CANCELLED_BY_MASTER,
    }:
        raise ValidationError(
            {"appointment": "Late-cancel penalty requires a cancelled appointment."}
        )
    if not appointment_penalty_status_allows(
        appointment=appointment,
        reason=Penalty.Reason.LATE_CANCEL,
    ):
        raise ValidationError({"appointment": "Appointment was not cancelled late."})
    return create_penalty(
        actor=actor,
        partner=appointment.partner,
        client_profile=appointment.client_profile,
        source_appointment=appointment,
        reason=Penalty.Reason.LATE_CANCEL,
        amount=settings.late_cancel_penalty_amount,
        currency=settings.currency,
        note=note,
        check_source_status=True,
    )


def create_no_show_penalty_for_appointment(
    *,
    actor: User,
    appointment: Appointment,
    note: str = "",
) -> Penalty:
    """Create the configured no-show penalty after the master marks no-show."""

    ensure_appointment_permission(actor, appointment, "finance.penalties")
    settings = _penalty_settings_enabled(appointment.partner)
    if appointment.status != Appointment.Status.NO_SHOW:
        raise ValidationError({"appointment": "No-show penalty requires no-show status."})
    return create_penalty(
        actor=actor,
        partner=appointment.partner,
        client_profile=appointment.client_profile,
        source_appointment=appointment,
        reason=Penalty.Reason.NO_SHOW,
        amount=settings.no_show_penalty_amount,
        currency=settings.currency,
        note=note,
        check_source_status=True,
    )


def create_late_arrival_penalty_for_appointment(
    *,
    actor: User,
    appointment: Appointment,
    late_by_minutes: int,
    note: str = "",
) -> Penalty:
    """Create the configured late-arrival penalty when lateness crosses the threshold."""

    ensure_appointment_permission(actor, appointment, "finance.penalties")
    settings = _penalty_settings_enabled(appointment.partner)
    if late_by_minutes < settings.late_arrival_threshold_minutes:
        raise ValidationError({"late_by_minutes": "Late-arrival threshold was not reached."})
    if appointment.status not in {Appointment.Status.CONFIRMED, Appointment.Status.COMPLETED}:
        raise ValidationError(
            {"appointment": "Late-arrival penalty requires confirmed or completed status."}
        )
    if appointment.start_at > timezone.now():
        raise ValidationError(
            {"appointment": "Late arrival can only be recorded after the appointment starts."}
        )
    penalty_note = note or f"Late by {late_by_minutes} minutes."
    return create_penalty(
        actor=actor,
        partner=appointment.partner,
        client_profile=appointment.client_profile,
        source_appointment=appointment,
        reason=Penalty.Reason.LATE_ARRIVAL,
        amount=settings.late_arrival_penalty_amount,
        currency=settings.currency,
        late_by_minutes=late_by_minutes,
        note=penalty_note,
        check_source_status=True,
    )


def apply_penalties_to_appointment(
    *,
    actor: User,
    appointment: Appointment,
    penalties: Sequence[Penalty],
) -> tuple[PenaltyApplication, ...]:
    """Apply selected unpaid penalties to an appointment total."""

    ensure_appointment_permission(actor, appointment, "finance.penalties")
    if not penalties:
        raise ValidationError({"penalties": "At least one penalty is required."})

    penalty_ids = [penalty.id for penalty in penalties]
    with transaction.atomic():
        appointment = Appointment.objects.select_for_update().get(id=appointment.id)
        if appointment.status in PENALTY_APPLICATION_BLOCKED_STATUSES:
            raise ValidationError({"appointment": "Cannot apply penalties to this appointment."})
        locked_penalties = list(
            Penalty.objects.select_for_update().filter(id__in=penalty_ids).order_by("created_at")
        )
        if len(locked_penalties) != len(set(penalty_ids)):
            raise ValidationError({"penalties": "One or more penalties were not found."})

        applications: list[PenaltyApplication] = []
        for penalty in locked_penalties:
            _validate_penalty_can_apply(penalty=penalty, appointment=appointment)
            applications.append(
                PenaltyApplication.objects.create(
                    partner=appointment.partner,
                    penalty=penalty,
                    appointment=appointment,
                    amount_snapshot=penalty.amount,
                    currency=penalty.currency,
                    status=PenaltyApplication.Status.ACTIVE,
                )
            )
            penalty.status = Penalty.Status.APPLIED_TO_APPOINTMENT
            penalty.save(update_fields=["status", "updated_at"])
            _record_penalty_audit(
                penalty=penalty,
                actor=actor,
                event_type="penalty.applied",
                message="Penalty applied to appointment.",
                extra_payload={"appointment_id": str(appointment.id)},
            )

        _recalculate_appointment_penalty_total(appointment=appointment)
        for application in applications:
            _on_commit_schedule_penalty_applied_notification(application_id=application.id)
    return tuple(applications)


def settle_penalty_application(
    *,
    actor: User,
    application: PenaltyApplication,
) -> PenaltyApplication:
    """Mark an applied penalty as paid through its appointment."""

    _ensure_penalty_permission(actor, application)
    now = timezone.now()
    with transaction.atomic():
        application = (
            PenaltyApplication.objects.select_for_update()
            .select_related("penalty", "appointment")
            .get(id=application.id)
        )
        if application.status != PenaltyApplication.Status.ACTIVE:
            raise ValidationError({"application": "Only active applications can be settled."})
        penalty = Penalty.objects.select_for_update().get(id=application.penalty_id)
        _settle_locked_application(
            application=application,
            penalty=penalty,
            settled_at=now,
            actor=actor,
        )
    return application


def settle_active_penalty_applications_for_appointment(
    *,
    actor: User,
    appointment: Appointment,
) -> tuple[PenaltyApplication, ...]:
    """Atomically mark every active penalty application on one appointment paid."""

    ensure_appointment_permission(actor, appointment, "finance.penalties")
    settled_at = timezone.now()
    with transaction.atomic():
        locked_appointment = Appointment.objects.select_for_update().get(
            id=appointment.id,
            partner=appointment.partner,
        )
        applications = list(
            PenaltyApplication.objects.select_for_update()
            .filter(
                partner=appointment.partner,
                appointment=locked_appointment,
                status=PenaltyApplication.Status.ACTIVE,
            )
            .order_by("created_at", "id")
        )
        if not applications:
            return ()

        penalty_ids = [application.penalty_id for application in applications]
        penalties_by_id = {
            penalty.id: penalty
            for penalty in Penalty.objects.select_for_update().filter(
                partner=appointment.partner,
                id__in=penalty_ids,
            )
        }
        if len(penalties_by_id) != len(set(penalty_ids)):
            raise ValidationError({"penalties": "One or more applied penalties were not found."})

        for application in applications:
            application.appointment = locked_appointment
            _settle_locked_application(
                application=application,
                penalty=penalties_by_id[application.penalty_id],
                settled_at=settled_at,
                actor=actor,
            )

    return tuple(applications)


def release_penalty_application(
    *,
    actor: User,
    application: PenaltyApplication,
) -> PenaltyApplication:
    """Release an active application and return the penalty to unpaid."""

    _ensure_penalty_permission(actor, application)
    return _release_penalty_application(
        application_id=application.id,
        released_at=timezone.now(),
        actor=actor,
    )


def release_active_penalty_applications_for_appointment(
    *,
    appointment: Appointment,
    released_at: datetime | None = None,
) -> int:
    """Release all still-unsettled penalty applications for a cancelled appointment."""

    released_at = released_at or timezone.now()
    application_ids = list(
        PenaltyApplication.objects.filter(
            appointment=appointment,
            status=PenaltyApplication.Status.ACTIVE,
        ).values_list("id", flat=True)
    )
    released_count = 0
    for application_id in application_ids:
        _release_penalty_application(application_id=application_id, released_at=released_at)
        released_count += 1
    return released_count


def _lock_appointments_before_penalty(*, penalty_id, extra_appointment_ids=()) -> None:
    """Lock the appointments a penalty change will touch before the penalty itself.

    Applying and settling lock the appointment first and its penalties second, so
    every penalty change takes the same order (appointments by id, then the penalty)
    and two of them cannot deadlock on PostgreSQL.
    """

    applied_ids = PenaltyApplication.objects.filter(
        penalty_id=penalty_id,
        status=PenaltyApplication.Status.ACTIVE,
    ).values_list("appointment_id", flat=True)
    appointment_ids = {*applied_ids, *(item for item in extra_appointment_ids if item)}
    if appointment_ids:
        list(
            Appointment.objects.select_for_update()
            .filter(id__in=appointment_ids)
            .order_by("id")
            .values_list("id", flat=True)
        )


def mark_penalty_paid(*, actor: User, penalty: Penalty) -> Penalty:
    """Mark an unpaid penalty paid, or settle its active appointment application."""

    _ensure_penalty_permission(actor, penalty)
    with transaction.atomic():
        _lock_appointments_before_penalty(penalty_id=penalty.id)
        penalty = Penalty.objects.select_for_update().get(id=penalty.id)
        if penalty.status == Penalty.Status.PAID:
            return penalty
        if penalty.status == Penalty.Status.WAIVED:
            raise ValidationError({"penalty": "Waived penalties cannot be paid."})
        active_application = (
            PenaltyApplication.objects.select_for_update()
            .filter(penalty=penalty, status=PenaltyApplication.Status.ACTIVE)
            .select_related("appointment")
            .first()
        )
        if active_application is not None:
            _settle_locked_application(
                application=active_application,
                penalty=penalty,
                settled_at=timezone.now(),
                actor=actor,
            )
            return penalty

        penalty.status = Penalty.Status.PAID
        penalty.paid_at = timezone.now()
        penalty.save(update_fields=["status", "paid_at", "updated_at"])
        _record_penalty_audit(
            penalty=penalty,
            actor=actor,
            event_type="penalty.paid",
            message="Penalty marked as paid.",
        )
        _on_commit_schedule_penalty_notification(penalty_id=penalty.id, event="paid")
    return penalty


def waive_penalty(
    *,
    actor: User,
    penalty: Penalty,
    note: str = "",
    reason: str = "",
) -> Penalty:
    """Forgive an unpaid/applied penalty and release active appointment applications.

    ``note`` replaces the penalty note; ``reason`` only goes to the audit record.
    """

    _ensure_penalty_permission(actor, penalty)
    now = timezone.now()
    with transaction.atomic():
        _lock_appointments_before_penalty(penalty_id=penalty.id)
        penalty = Penalty.objects.select_for_update().get(id=penalty.id)
        if penalty.status == Penalty.Status.PAID:
            raise ValidationError({"penalty": "Paid penalties cannot be waived."})
        if penalty.status == Penalty.Status.WAIVED:
            return penalty
        active_application_ids = list(
            PenaltyApplication.objects.filter(
                penalty=penalty,
                status=PenaltyApplication.Status.ACTIVE,
            ).values_list("id", flat=True)
        )
        for application_id in active_application_ids:
            _release_penalty_application(
                application_id=application_id,
                released_at=now,
                actor=actor,
            )
        penalty.status = Penalty.Status.WAIVED
        penalty.waived_at = now
        if note:
            penalty.note = note
            update_fields = ["status", "waived_at", "note", "updated_at"]
        else:
            update_fields = ["status", "waived_at", "updated_at"]
        penalty.save(update_fields=update_fields)
        _record_penalty_audit(
            penalty=penalty,
            actor=actor,
            event_type="penalty.waived",
            message="Penalty waived.",
            reason=note or reason,
        )
        _on_commit_schedule_penalty_notification(penalty_id=penalty.id, event="waived")
    return penalty


def waive_penalty_no_longer_matching_status(*, actor: User, penalty: Penalty) -> Penalty:
    """Waive an incident penalty after its appointment's status was corrected away.

    Every channel offers this from ``penalties_no_longer_matching_status``; the check
    runs again here under the appointment lock, so a stale button cannot waive a
    penalty the current status supports.
    """

    _ensure_penalty_permission(actor, penalty)
    with transaction.atomic():
        source_id = (
            Penalty.objects.filter(id=penalty.id).values_list("source_appointment_id", flat=True)
        ).first()
        if source_id is None:
            raise ValidationError({"penalty": "This penalty has no source appointment."})
        _lock_appointments_before_penalty(
            penalty_id=penalty.id,
            extra_appointment_ids=(source_id,),
        )
        appointment = Appointment.objects.get(id=source_id)
        locked = Penalty.objects.select_for_update().get(id=penalty.id)
        if locked.status not in (Penalty.Status.UNPAID, Penalty.Status.APPLIED_TO_APPOINTMENT):
            raise ValidationError({"penalty": "Only an unsettled penalty can be waived here."})
        if appointment_penalty_status_allows(appointment=appointment, reason=locked.reason):
            raise ValidationError(
                {"penalty": "The appointment status still supports this penalty."}
            )
        return waive_penalty(
            actor=actor,
            penalty=locked,
            reason="Waived after the appointment status was corrected.",
        )


def create_expense(
    *,
    actor: User,
    partner: Partner,
    date: date,
    amount: int,
    description: str,
    currency: str = DEFAULT_CURRENCY,
) -> Expense:
    """Create a manual partner expense for finance reports (``finance.reports`` for the salon)."""

    ensure_team_permission(actor, partner, "finance.reports", require_all=True)
    details = validate_expense_input(
        date=date,
        amount=amount,
        description=description,
        currency=currency,
    )
    with transaction.atomic():
        expense = Expense.objects.create(
            partner=partner,
            date=details.date,
            amount=details.amount,
            currency=details.currency,
            description=details.description,
            created_by=actor,
        )
        _record_expense_audit(
            expense=expense,
            actor=actor,
            event_type="expense.created",
            message="Expense created.",
        )
        return expense


def update_expense(
    *,
    actor: User,
    expense: Expense,
    date: date,
    amount: int,
    description: str,
    currency: str = DEFAULT_CURRENCY,
) -> Expense:
    """Update an expense under its trusted tenant scope and record the change."""

    details = validate_expense_input(
        date=date,
        amount=amount,
        description=description,
        currency=currency,
    )
    with transaction.atomic():
        stored = Expense.objects.select_for_update().select_related("partner").get(id=expense.id)
        ensure_team_permission(actor, stored.partner, "finance.reports", require_all=True)
        stored.date = details.date
        stored.amount = details.amount
        stored.currency = details.currency
        stored.description = details.description
        stored.save(
            update_fields=[
                "date",
                "amount",
                "currency",
                "description",
                "updated_at",
            ]
        )
        _record_expense_audit(
            expense=stored,
            actor=actor,
            event_type="expense.updated",
            message="Expense updated.",
        )
        return stored


def delete_expense(
    *,
    actor: User,
    expense: Expense,
    reason: str = "",
) -> None:
    """Delete one expense while preserving a partner-visible audit event."""

    with transaction.atomic():
        stored = Expense.objects.select_for_update().select_related("partner").get(id=expense.id)
        ensure_team_permission(actor, stored.partner, "finance.reports", require_all=True)
        _record_expense_audit(
            expense=stored,
            actor=actor,
            event_type="expense.deleted",
            message="Expense deleted.",
            reason=reason,
        )
        stored.delete()


def validate_expense_input(
    *,
    date: date,
    amount: int,
    description: str,
    currency: str = DEFAULT_CURRENCY,
) -> ExpenseDetails:
    """Normalize expense input shared by admin forms and write services."""

    if amount <= 0:
        raise ValidationError({"amount": "Expense amount must be positive."})
    cleaned_description = description.strip()
    if not cleaned_description:
        raise ValidationError({"description": "Expense description is required."})
    return ExpenseDetails(
        date=date,
        amount=amount,
        currency=_normalize_currency(currency),
        description=cleaned_description,
    )


def _record_expense_audit(
    *,
    expense: Expense,
    actor: User,
    event_type: str,
    message: str,
    reason: str = "",
) -> None:
    record_audit_event(
        partner=expense.partner,
        actor=actor,
        event_type=event_type,
        target=expense,
        message=message,
        reason=reason,
        payload={
            "date": expense.date.isoformat(),
            "amount": expense.amount,
            "currency": expense.currency,
        },
    )


def _release_penalty_application(
    *,
    application_id,
    released_at: datetime,
    actor: User | None = None,
) -> PenaltyApplication:
    with transaction.atomic():
        application = (
            PenaltyApplication.objects.select_for_update()
            .select_related("penalty", "appointment")
            .get(id=application_id)
        )
        if application.status != PenaltyApplication.Status.ACTIVE:
            raise ValidationError({"application": "Only active applications can be released."})
        penalty = Penalty.objects.select_for_update().get(id=application.penalty_id)
        application.status = PenaltyApplication.Status.RELEASED
        application.released_at = released_at
        application.save(update_fields=["status", "released_at", "updated_at"])
        penalty.status = Penalty.Status.UNPAID
        penalty.save(update_fields=["status", "updated_at"])
        _recalculate_appointment_penalty_total(appointment=application.appointment)
        _record_penalty_audit(
            penalty=penalty,
            actor=actor,
            event_type="penalty.released",
            message="Penalty removed from appointment and returned to unpaid.",
            extra_payload={"appointment_id": str(application.appointment_id)},
        )
        return application


def _settle_locked_application(
    *,
    application: PenaltyApplication,
    penalty: Penalty,
    settled_at: datetime,
    actor: User,
) -> None:
    application.status = PenaltyApplication.Status.SETTLED
    application.settled_at = settled_at
    application.save(update_fields=["status", "settled_at", "updated_at"])
    penalty.status = Penalty.Status.PAID
    penalty.paid_at = settled_at
    penalty.save(update_fields=["status", "paid_at", "updated_at"])
    _recalculate_appointment_penalty_total(appointment=application.appointment)
    _record_penalty_audit(
        penalty=penalty,
        actor=actor,
        event_type="penalty.paid",
        message="Applied penalty marked as paid.",
        extra_payload={"appointment_id": str(application.appointment_id)},
    )
    _on_commit_schedule_penalty_notification(penalty_id=penalty.id, event="paid")


def _record_penalty_audit(
    *,
    penalty: Penalty,
    actor: User | None,
    event_type: str,
    message: str,
    reason: str = "",
    extra_payload: dict[str, str] | None = None,
) -> None:
    payload = {
        "client_profile_id": str(penalty.client_profile_id),
        "reason": penalty.reason,
        "status": penalty.status,
        "amount": penalty.amount,
        "currency": penalty.currency,
        **(extra_payload or {}),
    }
    record_audit_event(
        partner=penalty.partner,
        actor=actor,
        event_type=event_type,
        target=penalty,
        message=message,
        payload=payload,
        reason=reason,
    )


def _on_commit_schedule_penalty_notification(*, penalty_id, event: str) -> None:
    transaction.on_commit(
        partial(
            _schedule_penalty_notification_after_commit,
            penalty_id=penalty_id,
            event=event,
        )
    )


def _schedule_penalty_notification_after_commit(*, penalty_id, event: str) -> None:
    from apps.notifications.services import (
        schedule_client_penalty_notification,
        schedule_master_penalty_notification,
    )

    penalty = (
        Penalty.objects.select_related(
            "partner",
            "client_profile",
            "client_profile__telegram_identity",
            "source_appointment",
        )
        .filter(id=penalty_id)
        .first()
    )
    if penalty is None:
        return
    schedule_client_penalty_notification(penalty=penalty, event=event)
    schedule_master_penalty_notification(penalty=penalty, event=event)


def _on_commit_schedule_penalty_applied_notification(*, application_id) -> None:
    transaction.on_commit(
        partial(_schedule_penalty_applied_notification_after_commit, application_id=application_id)
    )


def _schedule_penalty_applied_notification_after_commit(*, application_id) -> None:
    from apps.notifications.services import schedule_client_penalty_applied_notification

    application = (
        PenaltyApplication.objects.select_related(
            "partner",
            "appointment",
            "penalty",
            "penalty__client_profile",
        )
        .filter(id=application_id)
        .first()
    )
    if application is None:
        return
    schedule_client_penalty_applied_notification(application=application)


def _recalculate_appointment_penalty_total(*, appointment: Appointment) -> None:
    penalty_total = (
        PenaltyApplication.objects.filter(
            appointment=appointment,
            status__in=APPLICATION_TOTAL_STATUSES,
        ).aggregate(total=Sum("amount_snapshot"))["total"]
        or 0
    )
    appointment.penalties_total_amount = penalty_total
    appointment.total_amount = appointment.service_total_amount + penalty_total
    appointment.save(update_fields=["penalties_total_amount", "total_amount", "updated_at"])


def _validate_penalty_can_apply(*, penalty: Penalty, appointment: Appointment) -> None:
    if penalty.partner_id != appointment.partner_id:
        raise ValidationError({"penalties": "Penalty must belong to this partner."})
    if penalty.client_profile_id != appointment.client_profile_id:
        raise ValidationError({"penalties": "Penalty must belong to the appointment client."})
    if penalty.status != Penalty.Status.UNPAID:
        raise ValidationError({"penalties": "Only unpaid penalties can be applied."})
    if penalty.currency != appointment.currency:
        raise ValidationError({"currency": "Penalty currency must match appointment currency."})
    if PenaltyApplication.objects.filter(
        penalty=penalty,
        status=PenaltyApplication.Status.ACTIVE,
    ).exists():
        raise ValidationError({"penalties": "Penalty is already applied."})
    if penalty_is_outdated_for_appointment(penalty=penalty, appointment=appointment):
        raise ValidationError(
            {"penalties": "This penalty no longer fits the appointment's status; waive it."}
        )


def _penalty_settings_enabled(partner: Partner) -> PartnerPenaltySettings:
    settings = get_or_create_penalty_settings(partner=partner)
    if not settings.penalties_enabled:
        raise ValidationError({"penalties_enabled": "Penalties are disabled for this partner."})
    return settings


def _validate_appointment_scope(
    *,
    partner: Partner,
    appointment: Appointment,
    client_profile: ClientProfile,
) -> None:
    if appointment.partner_id != partner.id:
        raise ValidationError({"appointment": "Appointment must belong to this partner."})
    if appointment.client_profile_id != client_profile.id:
        raise ValidationError({"appointment": "Appointment must belong to this client."})


def _validate_penalty_reason(reason: str) -> None:
    if reason not in Penalty.Reason.values:
        raise ValidationError({"reason": "Unknown penalty reason."})


def _validate_non_negative_money(value: int, field_name: str) -> None:
    if value < 0:
        raise ValidationError({field_name: "Amount cannot be negative."})


def _normalize_currency(currency: str) -> str:
    normalized_currency = currency.strip().upper()
    if len(normalized_currency) != 3:
        raise ValidationError({"currency": "Currency must be a three-letter code."})
    return normalized_currency


def _ensure_actor_or_runtime_access(*, actor: User | None, partner: Partner) -> None:
    if actor is not None:
        ensure_partner_access(actor, partner)


def _ensure_penalty_permission(actor: User, record) -> None:
    """Penalty rights: on the penalty's booking when it has one, else for every master."""

    # A penalty application belongs to a booking; a penalty to the booking that caused it.
    appointment = getattr(record, "appointment", None) or getattr(
        record, "source_appointment", None
    )
    if appointment is not None:
        ensure_appointment_permission(actor, appointment, "finance.penalties")
    else:
        ensure_team_permission(actor, record.partner, "finance.penalties", require_all=True)
