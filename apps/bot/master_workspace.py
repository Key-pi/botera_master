from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from uuid import UUID

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone, translation

from apps.accounts.models import User
from apps.appointments.actions import appointment_actions
from apps.appointments.direct_changes import client_is_unreachable_by_bot
from apps.appointments.master_moves import (
    actor_may_offer_master_move,
    master_move_options,
    move_appointment_to_master,
)
from apps.appointments.models import Appointment
from apps.appointments.selectors import (
    PARTNER_LIST_REQUESTS,
    PARTNER_LIST_TODAY,
    PARTNER_LIST_TOMORROW,
    PARTNER_LIST_UPCOMING,
    appointment_for_partner_by_id,
    partner_appointment_list,
)
from apps.appointments.services import (
    MAX_APPOINTMENT_PRIVATE_NOTE_LENGTH,
    available_appointment_status_targets,
    transition_appointment_status,
    update_appointment_private_master_note,
)
from apps.bot.master import master_booking_request_markup
from apps.bot.master_change import master_change_start_callback
from apps.bot.master_parity import (
    answer_client_request_reply,
    apply_debts_reply,
    build_apply_debts_confirmation_reply,
    build_correction_reason_prompt_reply,
    build_correction_targets_reply,
    build_waive_outdated_penalty_confirmation_reply,
    correction_status_from_token,
    detail_parity_lines,
    detail_parity_rows,
    waive_outdated_penalty_reply,
    withdraw_master_proposal_reply,
)
from apps.bot.master_reschedule import master_reschedule_start_callback
from apps.finance.models import Penalty
from apps.finance.selectors import (
    active_penalty_applications_for_appointment,
    penalty_offer_for_appointment,
)
from apps.finance.services import (
    create_late_arrival_penalty_for_appointment,
    create_late_cancel_penalty_for_appointment,
    create_no_show_penalty_for_appointment,
    settle_active_penalty_applications_for_appointment,
)
from apps.messaging.services import create_master_reply_to_client
from apps.partners.models import SUPPORTED_PARTNER_LANGUAGES, Partner
from apps.partners.services import update_partner_settings
from apps.schedule.models import BookingResource
from apps.team.access import TeamAccess, ensure_team_permission
from apps.team.selectors import staff_workspace_counts
from core.money import Money
from core.timezones import to_partner_time

from .appointment_display import appointment_service_details, telegram_safe_appointment_text
from .content import common_label
from .menus import MASTER_MENU, menu_items_for_partner, menu_label, menu_rows
from .mini_app import mini_app_button
from .selectors import MINI_APP_AUDIENCE_MASTER
from .services import render_content_template

MASTER_WORKSPACE_CALLBACK_PREFIX = "mw"
MASTER_WORKSPACE_PAGE_SIZE = 5
MASTER_WORKSPACE_INPUT_MESSAGE = "message"
MASTER_WORKSPACE_INPUT_LATE_ARRIVAL = "late_arrival"
MASTER_WORKSPACE_INPUT_PRIVATE_NOTE = "private_note"

PERIOD_REQUESTS = "r"
PERIOD_TODAY = "d0"
PERIOD_TOMORROW = "d1"
PERIOD_UPCOMING = "u"
MASTER_WORKSPACE_PERIODS = frozenset(
    {
        PERIOD_REQUESTS,
        PERIOD_TODAY,
        PERIOD_TOMORROW,
        PERIOD_UPCOMING,
    }
)


@dataclass(frozen=True, slots=True)
class BotMasterWorkspaceReply:
    """Text and keyboard for the linked master's Telegram workspace."""

    text: str
    reply_markup: InlineKeyboardMarkup | None = None
    wait_for_text: bool = False
    appointment_id: UUID | None = None
    return_period: str = ""
    return_page: int = 1
    input_mode: str = ""
    input_value: str = ""


@dataclass(frozen=True, slots=True)
class MasterAppointmentPage:
    """Bounded appointment page without loading the whole partner history."""

    items: tuple[Appointment, ...]
    page: int
    total_items: int
    total_pages: int

    @property
    def has_previous(self) -> bool:
        return self.page > 1

    @property
    def has_next(self) -> bool:
        return self.page < self.total_pages

    @property
    def indicator(self) -> str:
        return f"{self.page}/{self.total_pages}"


@dataclass(frozen=True, slots=True)
class MasterAppliedPenaltySummary:
    """Active applied penalties that the master may explicitly mark paid."""

    count: int
    amount: int
    currency: str


def build_master_workspace_reply(
    *,
    partner: Partner,
    actor: User,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Render the operational landing screen for a verified master contact."""

    access = _staff_access(actor, partner)
    counts = staff_workspace_counts(partner=partner, access=access, now=now)
    language = partner.default_language
    text = _render(
        partner=partner,
        key="master.workspace_main",
        language=language,
        context={
            "partner_name": partner.name,
            "requested_count": str(counts.requests),
            "today_count": str(counts.today),
            "tomorrow_count": str(counts.tomorrow),
            "failed_count": str(counts.failed),
            "conflict_count": str(counts.conflicts),
        },
    )
    def label(item: str) -> str:
        return menu_label(partner=partner, menu=MASTER_MENU, item=item, language=language)

    buttons = {
        "open_app": mini_app_button(
            partner=partner,
            audience=MINI_APP_AUDIENCE_MASTER,
            language=language,
            route="cal",
        ),
        "requests": InlineKeyboardButton(
            text=f"{label('requests')} ({counts.requests})",
            callback_data=_list_callback(PERIOD_REQUESTS, 1),
        ),
        "today": InlineKeyboardButton(
            text=f"{label('today')} ({counts.today})",
            callback_data=_list_callback(PERIOD_TODAY, 1),
        ),
        "tomorrow": InlineKeyboardButton(
            text=f"{label('tomorrow')} ({counts.tomorrow})",
            callback_data=_list_callback(PERIOD_TOMORROW, 1),
        ),
        "upcoming": InlineKeyboardButton(
            text=label("upcoming"),
            callback_data=_list_callback(PERIOD_UPCOMING, 1),
        ),
        # The bot's language is the salon's: only for those who may change salon settings.
        "language": InlineKeyboardButton(
            text=label("language"),
            callback_data=_callback("lang"),
        )
        if access.can_all("salon.settings")
        else None,
    }
    # The menu in the order and rows the partner chose (``apps.bot.menus``).
    rows = []
    for codes in menu_rows(menu_items_for_partner(partner, MASTER_MENU)):
        row = [buttons[code] for code in codes if buttons[code] is not None]
        if row:
            rows.append(row)
    return BotMasterWorkspaceReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_master_appointment_list_reply(
    *,
    partner: Partner,
    actor: User,
    period: str,
    page: int = 1,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Render one paginated operational appointment list."""

    access = _staff_access(actor, partner)
    _validate_period(period)
    current_time = now or timezone.now()
    appointments_page = _appointment_page(
        partner=partner,
        period=period,
        page=page,
        now=current_time,
        booking_resource_ids=access.resource_ids("bookings.view"),
    )
    language = partner.default_language
    period_label = _period_label(period, language)
    key = "master.workspace_list" if appointments_page.items else "master.workspace_empty"
    text = _render(
        partner=partner,
        key=key,
        language=language,
        context={
            "period": period_label,
            "count": str(appointments_page.total_items),
        },
    )
    rows = [
        [
            InlineKeyboardButton(
                text=_appointment_button_label(appointment, language=language),
                callback_data=_view_callback(
                    appointment_id=appointment.id,
                    period=period,
                    page=appointments_page.page,
                ),
            )
        ]
        for appointment in appointments_page.items
    ]
    rows.extend(_pagination_rows(period=period, page=appointments_page, language=language))
    rows.append([_main_button(language)])
    return BotMasterWorkspaceReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_master_appointment_detail_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Render a tenant-scoped appointment and its currently safe actions."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        appointment_id=appointment_id,
        access=access,
    )
    resource_id = appointment.booking_resource_id

    def allowed(code: str) -> bool:
        return access.can(code, booking_resource_id=resource_id)

    can_decide = allowed("bookings.requests")
    can_manage = allowed("bookings.manage")
    can_penalize = allowed("finance.penalties")

    language = partner.default_language
    current_time = now or timezone.now()
    actions = appointment_actions(appointment, now=current_time)
    local_start = to_partner_time(appointment.start_at, partner.timezone)
    local_end = to_partner_time(appointment.end_at, partner.timezone)
    comment = appointment.client_comment.strip()
    comment_block = f"\n{_label('comment', language)}: {comment}" if comment else ""
    reason = appointment.client_visible_reason.strip()
    service_amount = Money(
        amount=appointment.service_total_amount,
        currency=appointment.currency,
    ).to_major_decimal()
    penalties_amount = Money(
        amount=appointment.penalties_total_amount,
        currency=appointment.currency,
    ).to_major_decimal()
    services_block = "\n".join(
        [
            appointment_service_details(
                appointment=appointment,
                language=language,
            ),
            (
                f"{_label('service_total', language)}: "
                f"{service_amount} {appointment.currency}"
            ),
            (
                f"{_label('applied_penalties', language)}: "
                f"{penalties_amount} {appointment.currency}"
            ),
        ]
    )
    text = _render(
        partner=partner,
        key="master.workspace_appointment_details",
        language=language,
        context={
            "client_name": appointment.client_profile.display_name,
            "client_phone": appointment.client_profile.phone or _label("not_set", language),
            "status": _status_label(appointment.status, language),
            "date": local_start.date().isoformat(),
            "start_time": local_start.strftime("%H:%M"),
            "end_time": local_end.strftime("%H:%M"),
            "services": services_block,
            "total": str(
                Money(
                    amount=appointment.total_amount,
                    currency=appointment.currency,
                ).to_major_decimal()
            ),
            "currency": appointment.currency,
            "comment": comment_block,
        },
    )
    private_note = appointment.private_master_note.strip()
    if private_note:
        text = f"{text}\n{_label('private_note', language)}: {private_note}"
    if reason:
        text = f"{text}\n{_label('reason', language)}: {reason}"
    parity_lines = detail_parity_lines(appointment=appointment, actions=actions, language=language)
    if parity_lines:
        text = "\n".join([text, "", *parity_lines])
    text = telegram_safe_appointment_text(text)
    rows: list[list[InlineKeyboardButton]] = []
    if appointment.status == Appointment.Status.REQUESTED:
        if can_decide:
            rows.extend(
                master_booking_request_markup(
                    appointment_id=appointment.id,
                    language=language,
                    can_propose_time=actions.can_propose_time,
                ).inline_keyboard
            )
    elif can_manage:
        rows.extend(
            _status_action_rows(
                appointment=appointment,
                return_period=return_period,
                return_page=return_page,
                language=language,
                now=current_time,
            )
        )
        if appointment.status == Appointment.Status.CONFIRMED and actions.can_propose_time:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=_label("propose_reschedule", language),
                        callback_data=master_reschedule_start_callback(appointment.id),
                    )
                ]
            )
        if actions.can_propose_changes:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=_label("propose_changes", language),
                        callback_data=master_change_start_callback(appointment.id),
                    )
                ]
            )
    if actor_may_offer_master_move(actor=actor, appointment=appointment, now=current_time):
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("move_master", language),
                    callback_data=_appointment_callback(
                        "mv",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    penalty_settings = actions.no_show_penalty if can_penalize else None
    if penalty_settings is not None:
        amount = Money(
            amount=penalty_settings.no_show_penalty_amount,
            currency=penalty_settings.currency,
        ).to_major_decimal()
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        f"{_label('no_show_penalty', language)} · "
                        f"{amount} {penalty_settings.currency}"
                    ),
                    callback_data=_appointment_callback(
                        "penalty",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    late_cancel_settings = actions.late_cancel_penalty if can_penalize else None
    if late_cancel_settings is not None:
        amount = Money(
            amount=late_cancel_settings.late_cancel_penalty_amount,
            currency=late_cancel_settings.currency,
        ).to_major_decimal()
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        f"{_label('late_cancel_penalty', language)} · "
                        f"{amount} {late_cancel_settings.currency}"
                    ),
                    callback_data=_appointment_callback(
                        "lcpen",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    late_arrival_settings = actions.late_arrival_penalty if can_penalize else None
    if late_arrival_settings is not None:
        amount = Money(
            amount=late_arrival_settings.late_arrival_penalty_amount,
            currency=late_arrival_settings.currency,
        ).to_major_decimal()
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        f"{_label('late_arrival_penalty', language)} · "
                        f"{amount} {late_arrival_settings.currency}"
                    ),
                    callback_data=_appointment_callback(
                        "late",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    active_penalties = _active_applied_penalty_summary(appointment) if can_penalize else None
    if active_penalties is not None:
        amount = Money(
            amount=active_penalties.amount,
            currency=active_penalties.currency,
        ).to_major_decimal()
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        f"{_label('mark_penalties_paid', language)} · "
                        f"{amount} {active_penalties.currency}"
                    ),
                    callback_data=_appointment_callback(
                        "pay",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    if can_manage:
        rows.extend(
            detail_parity_rows(
                appointment=appointment,
                actions=actions,
                language=language,
                return_period=return_period,
                return_page=return_page,
            )
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("edit_private_note", language),
                    callback_data=_appointment_callback(
                        "note",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    if actions.can_message_client and allowed("bookings.message"):
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("message_client", language),
                    callback_data=_appointment_callback(
                        "message",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=_label("back", language),
                callback_data=_list_callback(return_period, return_page),
            )
        ]
    )
    rows.append([_main_button(language)])
    return BotMasterWorkspaceReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_master_status_confirmation_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    target_status: str,
    return_period: str,
    return_page: int = 1,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Require a second click before a master changes appointment status."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="status",
        appointment_id=appointment_id,
    )
    if target_status not in available_appointment_status_targets(
        appointment=appointment,
        now=now,
    ):
        raise ValidationError({"status": "Appointment status action is unavailable."})

    language = partner.default_language
    return BotMasterWorkspaceReply(
        text=_render(
            partner=partner,
            key="master.workspace_status_confirm",
            language=language,
            context={
                "action": _status_action_label(target_status, language),
                "client_name": appointment.client_profile.display_name,
            },
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("confirm_action", language),
                        callback_data=_status_callback(
                            "statusgo",
                            appointment=appointment,
                            target_status=target_status,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=_label("back", language),
                        callback_data=_view_callback(
                            appointment_id=appointment.id,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [_main_button(language)],
            ]
        ),
    )


def transition_master_appointment_status_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    target_status: str,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Run a status transition through the appointment owner service."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="status",
        appointment_id=appointment_id,
    )
    stored = transition_appointment_status(
        actor=actor,
        appointment=appointment,
        new_status=target_status,
    )
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=stored.id,
        return_period=return_period,
        return_page=return_page,
    )
    confirmation = _render(
        partner=partner,
        key="master.workspace_status_updated",
        language=partner.default_language,
        context={"status": _status_label(stored.status, partner.default_language)},
    )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def build_master_penalty_payment_confirmation_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Require confirmation before settling applied penalties from Telegram."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="finance.penalties",
        appointment_id=appointment_id,
    )
    summary = _active_applied_penalty_summary(appointment)
    if summary is None:
        raise ValidationError({"penalties": "No active applied penalties remain."})

    amount = Money(
        amount=summary.amount,
        currency=summary.currency,
    ).to_major_decimal()
    language = partner.default_language
    return BotMasterWorkspaceReply(
        text=_render(
            partner=partner,
            key="master.workspace_penalty_payment_confirm",
            language=language,
            context={
                "client_name": appointment.client_profile.display_name,
                "penalty_count": str(summary.count),
                "penalty_amount": str(amount),
                "currency": summary.currency,
            },
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("mark_penalties_paid", language),
                        callback_data=_appointment_callback(
                            "paygo",
                            appointment=appointment,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=_label("back", language),
                        callback_data=_view_callback(
                            appointment_id=appointment.id,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [_main_button(language)],
            ]
        ),
    )


def settle_master_appointment_penalties_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Settle all active applications through the finance owner service."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="finance.penalties",
        appointment_id=appointment_id,
    )
    settled = settle_active_penalty_applications_for_appointment(
        actor=actor,
        appointment=appointment,
    )
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
    )
    language = partner.default_language
    if not settled:
        confirmation = _render(
            partner=partner,
            key="master.workspace_penalties_already_paid",
            language=language,
        )
    else:
        amount = sum(application.amount_snapshot for application in settled)
        currency = settled[0].currency
        confirmation = _render(
            partner=partner,
            key="master.workspace_penalties_paid",
            language=language,
            context={
                "penalty_count": str(len(settled)),
                "penalty_amount": str(
                    Money(amount=amount, currency=currency).to_major_decimal()
                ),
                "currency": currency,
            },
        )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def build_master_no_show_penalty_confirmation_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Confirm the optional configured no-show penalty before creating it."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="finance.penalties",
        appointment_id=appointment_id,
    )
    settings = penalty_offer_for_appointment(
        appointment=appointment,
        reason=Penalty.Reason.NO_SHOW,
    )
    if settings is None:
        raise ValidationError({"penalty": "No-show penalty action is unavailable."})
    amount = Money(
        amount=settings.no_show_penalty_amount,
        currency=settings.currency,
    ).to_major_decimal()
    language = partner.default_language
    return BotMasterWorkspaceReply(
        text=_render(
            partner=partner,
            key="master.workspace_no_show_penalty_confirm",
            language=language,
            context={
                "client_name": appointment.client_profile.display_name,
                "penalty_amount": str(amount),
                "currency": settings.currency,
            },
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("create_penalty", language),
                        callback_data=_appointment_callback(
                            "penaltygo",
                            appointment=appointment,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=_label("back", language),
                        callback_data=_view_callback(
                            appointment_id=appointment.id,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [_main_button(language)],
            ]
        ),
    )


def create_master_no_show_penalty_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Create the configured no-show penalty through the finance owner service."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="finance.penalties",
        appointment_id=appointment_id,
    )
    penalty = create_no_show_penalty_for_appointment(
        actor=actor,
        appointment=appointment,
    )
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
    )
    amount = Money(amount=penalty.amount, currency=penalty.currency).to_major_decimal()
    confirmation = _render(
        partner=partner,
        key="master.workspace_no_show_penalty_created",
        language=partner.default_language,
        context={
            "penalty_amount": str(amount),
            "currency": penalty.currency,
        },
    )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def build_master_late_cancel_penalty_confirmation_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Confirm the optional late-cancellation penalty after a late cancellation."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner, appointment_id=appointment_id, access=access, code="finance.penalties"
    )
    settings = penalty_offer_for_appointment(
        appointment=appointment,
        reason=Penalty.Reason.LATE_CANCEL,
    )
    if settings is None:
        raise ValidationError({"penalty": "Late-cancellation penalty action is unavailable."})
    amount = Money(
        amount=settings.late_cancel_penalty_amount,
        currency=settings.currency,
    ).to_major_decimal()
    language = partner.default_language
    return BotMasterWorkspaceReply(
        text=_render(
            partner=partner,
            key="master.workspace_late_cancel_penalty_confirm",
            language=language,
            context={
                "client_name": appointment.client_profile.display_name,
                "penalty_amount": str(amount),
                "currency": settings.currency,
            },
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("create_penalty", language),
                        callback_data=_appointment_callback(
                            "lcpengo",
                            appointment=appointment,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=_label("back", language),
                        callback_data=_view_callback(
                            appointment_id=appointment.id,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ],
                [_main_button(language)],
            ]
        ),
    )


def create_master_late_cancel_penalty_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Create the late-cancellation penalty through the finance owner service."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner, appointment_id=appointment_id, access=access, code="finance.penalties"
    )
    penalty = create_late_cancel_penalty_for_appointment(actor=actor, appointment=appointment)
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
    )
    amount = Money(amount=penalty.amount, currency=penalty.currency).to_major_decimal()
    confirmation = _render(
        partner=partner,
        key="master.workspace_late_cancel_penalty_created",
        language=partner.default_language,
        context={"penalty_amount": str(amount), "currency": penalty.currency},
    )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def build_master_private_note_prompt_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    invalid_input: bool = False,
) -> BotMasterWorkspaceReply:
    """Prompt a verified master for one appointment-only private note."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="bookings.manage",
        appointment_id=appointment_id,
    )
    language = partner.default_language
    context = {
        "client_name": appointment.client_profile.display_name,
        "current_note": appointment.private_master_note.strip()
        or _label("not_set", language),
        "max_length": str(MAX_APPOINTMENT_PRIVATE_NOTE_LENGTH),
    }
    prompt = _render(
        partner=partner,
        key="master.workspace_private_note_prompt",
        language=language,
        context=context,
    )
    if invalid_input:
        invalid = _render(
            partner=partner,
            key="master.workspace_private_note_invalid",
            language=language,
            context={"max_length": str(MAX_APPOINTMENT_PRIVATE_NOTE_LENGTH)},
        )
        prompt = f"{invalid}\n\n{prompt}"

    rows: list[list[InlineKeyboardButton]] = []
    if appointment.private_master_note.strip():
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("clear_private_note", language),
                    callback_data=_appointment_callback(
                        "noteclear",
                        appointment=appointment,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=_label("back", language),
                callback_data=_view_callback(
                    appointment_id=appointment.id,
                    period=return_period,
                    page=return_page,
                ),
            )
        ]
    )
    return BotMasterWorkspaceReply(
        text=prompt,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        wait_for_text=True,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        input_mode=MASTER_WORKSPACE_INPUT_PRIVATE_NOTE,
    )


def update_master_private_note_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    private_master_note: str,
) -> BotMasterWorkspaceReply:
    """Persist a private note through the appointment owner service."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="bookings.manage",
        appointment_id=appointment_id,
    )
    stored = update_appointment_private_master_note(
        actor=actor,
        appointment=appointment,
        private_master_note=private_master_note,
    )
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=stored.id,
        return_period=return_period,
        return_page=return_page,
    )
    confirmation = _render(
        partner=partner,
        key="master.workspace_private_note_updated",
        language=partner.default_language,
    )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def build_master_appointment_message_prompt_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    invalid_message: bool = False,
) -> BotMasterWorkspaceReply:
    """Prompt for one direct message to the appointment's tenant-owned client."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="bookings.message",
        appointment_id=appointment_id,
    )
    if not _client_messaging_available(appointment):
        raise ValidationError({"client": "Client is unavailable through Telegram."})
    language = partner.default_language
    prompt = _render(
        partner=partner,
        key="master.workspace_message_prompt",
        language=language,
        context={"client_name": appointment.client_profile.display_name},
    )
    if invalid_message:
        invalid = _render(
            partner=partner,
            key="master.workspace_message_invalid",
            language=language,
        )
        prompt = f"{invalid}\n\n{prompt}"
    return BotMasterWorkspaceReply(
        text=prompt,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("cancel", language),
                        callback_data=_view_callback(
                            appointment_id=appointment.id,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ]
            ]
        ),
        wait_for_text=True,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        input_mode=MASTER_WORKSPACE_INPUT_MESSAGE,
    )


def queue_master_appointment_message_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    text: str,
) -> BotMasterWorkspaceReply:
    """Queue a direct message and return to the same appointment context."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="bookings.message",
        appointment_id=appointment_id,
    )
    if not _client_messaging_available(appointment):
        raise ValidationError({"client": "Client is unavailable through Telegram."})
    create_master_reply_to_client(
        actor=actor,
        client_profile=appointment.client_profile,
        text=text,
    )
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
    )
    confirmation = _render(
        partner=partner,
        key="master.workspace_message_queued",
        language=partner.default_language,
        context={"client_name": appointment.client_profile.display_name},
    )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def build_master_late_arrival_prompt_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    invalid_input: bool = False,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Prompt for lateness minutes and an optional business note."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="finance.penalties",
        appointment_id=appointment_id,
    )
    settings = penalty_offer_for_appointment(
        appointment=appointment,
        reason=Penalty.Reason.LATE_ARRIVAL,
        now=now or timezone.now(),
    )
    if settings is None:
        raise ValidationError({"penalty": "Late-arrival penalty action is unavailable."})

    amount = Money(
        amount=settings.late_arrival_penalty_amount,
        currency=settings.currency,
    ).to_major_decimal()
    language = partner.default_language
    context = {
        "client_name": appointment.client_profile.display_name,
        "threshold_minutes": str(settings.late_arrival_threshold_minutes),
        "penalty_amount": str(amount),
        "currency": settings.currency,
    }
    prompt = _render(
        partner=partner,
        key="master.workspace_late_arrival_prompt",
        language=language,
        context=context,
    )
    if invalid_input:
        invalid = _render(
            partner=partner,
            key="master.workspace_late_arrival_invalid",
            language=language,
            context=context,
        )
        prompt = f"{invalid}\n\n{prompt}"
    return BotMasterWorkspaceReply(
        text=prompt,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("cancel", language),
                        callback_data=_view_callback(
                            appointment_id=appointment.id,
                            period=return_period,
                            page=return_page,
                        ),
                    )
                ]
            ]
        ),
        wait_for_text=True,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        input_mode=MASTER_WORKSPACE_INPUT_LATE_ARRIVAL,
    )


def create_master_late_arrival_penalty_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    text: str,
) -> BotMasterWorkspaceReply:
    """Parse master input and create one late-arrival penalty via finance."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner,
        access=access,
        code="finance.penalties",
        appointment_id=appointment_id,
    )
    late_by_minutes, note = _parse_late_arrival_input(text)
    penalty = create_late_arrival_penalty_for_appointment(
        actor=actor,
        appointment=appointment,
        late_by_minutes=late_by_minutes,
        note=note,
    )
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
    )
    amount = Money(amount=penalty.amount, currency=penalty.currency).to_major_decimal()
    confirmation = _render(
        partner=partner,
        key="master.workspace_late_arrival_created",
        language=partner.default_language,
        context={
            "late_minutes": str(penalty.late_by_minutes),
            "penalty_amount": str(amount),
            "currency": penalty.currency,
        },
    )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def build_master_language_reply(
    *,
    partner: Partner,
    actor: User,
) -> BotMasterWorkspaceReply:
    """Render the language picker for a verified partner owner."""

    _staff_access(actor, partner, "salon.settings", require_all=True)
    language = partner.default_language
    rows = [
        [
            InlineKeyboardButton(
                text=_language_label(choice),
                callback_data=_callback("langset", choice),
            )
        ]
        for choice in ("uk", "ru", "en")
        if choice in SUPPORTED_PARTNER_LANGUAGES
    ]
    rows.append([_main_button(language)])
    return BotMasterWorkspaceReply(
        text=_render(
            partner=partner,
            key="master.workspace_choose_language",
            language=language,
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def set_master_language_reply(
    *,
    partner: Partner,
    actor: User,
    language: str,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Persist the partner/master bot language through the owning service."""

    cleaned_language = language.strip().lower()
    if cleaned_language not in SUPPORTED_PARTNER_LANGUAGES:
        raise ValidationError({"language": "Unsupported partner language."})
    updated_partner = update_partner_settings(
        actor=actor,
        partner=partner,
        default_language=cleaned_language,
    )
    workspace = build_master_workspace_reply(
        partner=updated_partner,
        actor=actor,
        now=now,
    )
    confirmation = _render(
        partner=updated_partner,
        key="master.workspace_language_updated",
        language=cleaned_language,
        context={"language": _language_label(cleaned_language)},
    )
    return BotMasterWorkspaceReply(
        text=f"{confirmation}\n\n{workspace.text}",
        reply_markup=workspace.reply_markup,
    )


def build_master_move_choice_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Masters the booking can go to (``appointments.master_moves.master_move_options``)."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner, access=access, code="bookings.manage", appointment_id=appointment_id
    )
    language = partner.default_language
    with translation.override(language):
        options = master_move_options(actor=actor, appointment=appointment, now=now)
    back = _view_callback(appointment_id=appointment.id, period=return_period, page=return_page)
    local_start = to_partner_time(appointment.start_at, partner.timezone)
    text = _render(
        partner=partner,
        key="master.workspace_move_choose",
        language=language,
        context={
            "client_name": appointment.client_profile.display_name,
            "date": local_start.date().isoformat(),
            "time": local_start.strftime("%H:%M"),
        },
    )
    if options.blocked_reason:
        text = f"{text}\n\n{options.blocked_reason}"
    rows = [
        [
            InlineKeyboardButton(
                text=master.name,
                callback_data=_move_callback(
                    "mvto", appointment=appointment, master=master, period=return_period,
                    page=return_page,
                ),
            )
        ]
        for master in options.masters
    ]
    rows.append([InlineKeyboardButton(text=_label("back", language), callback_data=back)])
    rows.append([_main_button(language)])
    return BotMasterWorkspaceReply(
        text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )


def build_master_move_confirmation_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    booking_resource_id: UUID,
    return_period: str,
    return_page: int = 1,
) -> BotMasterWorkspaceReply:
    """Ask before the client is told about a new master."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner, access=access, code="bookings.manage", appointment_id=appointment_id
    )
    master = _move_target(partner=partner, booking_resource_id=booking_resource_id)
    language = partner.default_language
    local_start = to_partner_time(appointment.start_at, partner.timezone)
    return BotMasterWorkspaceReply(
        text=_render(
            partner=partner,
            key="master.workspace_move_confirm",
            language=language,
            context={
                "client_name": appointment.client_profile.display_name,
                "date": local_start.date().isoformat(),
                "time": local_start.strftime("%H:%M"),
                "master_name": master.name,
            },
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("move_master_go", language),
                        callback_data=_move_callback(
                            "mvgo", appointment=appointment, master=master,
                            period=return_period, page=return_page,
                        ),
                    )
                ],
                [
                    InlineKeyboardButton(
                        text=_label("back", language),
                        callback_data=_appointment_callback(
                            "mv", appointment=appointment, period=return_period, page=return_page
                        ),
                    )
                ],
                [_main_button(language)],
            ]
        ),
    )


def move_master_appointment_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    booking_resource_id: UUID,
    return_period: str,
    return_page: int = 1,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Give the booking to the chosen master through the shared service."""

    access = _staff_access(actor, partner)
    _validate_period(return_period)
    appointment = _workspace_appointment(
        partner=partner, access=access, code="bookings.manage", appointment_id=appointment_id
    )
    master = _move_target(partner=partner, booking_resource_id=booking_resource_id)
    language = partner.default_language
    try:
        with translation.override(language):
            moved = move_appointment_to_master(
                actor=actor, appointment=appointment, booking_resource=master, now=now
            )
    except ValidationError as exc:
        with translation.override(language):
            reason = " ".join(str(message) for message in exc.messages)
        choice = build_master_move_choice_reply(
            partner=partner,
            actor=actor,
            appointment_id=appointment.id,
            return_period=return_period,
            return_page=return_page,
            now=now,
        )
        return BotMasterWorkspaceReply(
            text=f"{reason}\n\n{choice.text}", reply_markup=choice.reply_markup
        )
    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=moved.id,
        return_period=return_period,
        return_page=return_page,
        now=now,
    )
    done = _render(
        partner=partner,
        key="master.workspace_move_done",
        language=language,
        context={"master_name": master.name},
    )
    return BotMasterWorkspaceReply(
        text=f"{done}\n\n{details.text}", reply_markup=details.reply_markup
    )


def _move_target(*, partner: Partner, booking_resource_id: UUID) -> BookingResource:
    master = BookingResource.objects.filter(partner=partner, id=booking_resource_id).first()
    if master is None:
        raise ValidationError({"booking_resource": "Master was not found."})
    return master


def _move_callback(
    action: str, *, appointment: Appointment, master: BookingResource, period: str, page: int
) -> str:
    # Two ids do not fit Telegram's 64 bytes as hex; base64url keeps them at 22 characters each.
    return _callback(action, _short_uuid(appointment.id), _short_uuid(master.id), period, page)


def _short_uuid(value: UUID) -> str:
    return base64.urlsafe_b64encode(value.bytes).rstrip(b"=").decode("ascii")


def _parse_short_uuid(value: str) -> UUID:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        return UUID(bytes=raw)
    except (ValueError, TypeError) as exc:
        raise ValidationError({"callback": "Unsupported callback."}) from exc


def master_workspace_reply_from_callback_data(
    *,
    partner: Partner,
    actor: User,
    data: str,
    now: datetime | None = None,
) -> BotMasterWorkspaceReply:
    """Resolve one compact callback only after trusted master identification."""

    parts = data.split(":")
    if not parts or parts[0] != MASTER_WORKSPACE_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})
    if parts == [MASTER_WORKSPACE_CALLBACK_PREFIX, "main"]:
        return build_master_workspace_reply(partner=partner, actor=actor, now=now)
    if parts == [MASTER_WORKSPACE_CALLBACK_PREFIX, "lang"]:
        return build_master_language_reply(partner=partner, actor=actor)
    if len(parts) == 3 and parts[1] == "langset":
        return set_master_language_reply(
            partner=partner,
            actor=actor,
            language=parts[2],
            now=now,
        )
    if len(parts) == 4 and parts[1] == "list":
        return build_master_appointment_list_reply(
            partner=partner,
            actor=actor,
            period=parts[2],
            page=_parse_page(parts[3]),
            now=now,
        )
    if len(parts) == 5 and parts[1] == "view":
        return build_master_appointment_detail_reply(
            partner=partner,
            actor=actor,
            appointment_id=_parse_uuid(parts[2]),
            return_period=parts[3],
            return_page=_parse_page(parts[4]),
        )
    if len(parts) == 6 and parts[1] in {"status", "statusgo"}:
        kwargs = {
            "partner": partner,
            "actor": actor,
            "appointment_id": _parse_uuid(parts[2]),
            "target_status": _status_from_token(parts[3]),
            "return_period": parts[4],
            "return_page": _parse_page(parts[5]),
        }
        if parts[1] == "status":
            return build_master_status_confirmation_reply(now=now, **kwargs)
        return transition_master_appointment_status_reply(**kwargs)
    if len(parts) == 5 and parts[1] in {"penalty", "penaltygo"}:
        kwargs = {
            "partner": partner,
            "actor": actor,
            "appointment_id": _parse_uuid(parts[2]),
            "return_period": parts[3],
            "return_page": _parse_page(parts[4]),
        }
        if parts[1] == "penalty":
            return build_master_no_show_penalty_confirmation_reply(**kwargs)
        return create_master_no_show_penalty_reply(**kwargs)
    if len(parts) == 5 and parts[1] in {"rqok", "rqno", "pxc"}:
        # These carry the proposal id, not the appointment id.
        kwargs = {
            "partner": partner,
            "actor": actor,
            "proposal_id": _parse_uuid(parts[2]),
            "return_period": parts[3],
            "return_page": _parse_page(parts[4]),
        }
        _validate_period(kwargs["return_period"])
        if parts[1] == "pxc":
            return withdraw_master_proposal_reply(**kwargs)
        return answer_client_request_reply(accept=parts[1] == "rqok", **kwargs)
    if len(parts) == 6 and parts[1] == "debtgo":
        period = parts[4]
        _validate_period(period)
        return apply_debts_reply(
            partner=partner,
            actor=actor,
            appointment_id=_parse_uuid(parts[2]),
            fingerprint=parts[3],
            return_period=period,
            return_page=_parse_page(parts[5]),
        )
    if len(parts) == 5 and parts[1] in {"pwv", "pwvgo"}:
        # These carry the penalty id.
        kwargs = {
            "partner": partner,
            "actor": actor,
            "penalty_id": _parse_uuid(parts[2]),
            "return_period": parts[3],
            "return_page": _parse_page(parts[4]),
        }
        _validate_period(kwargs["return_period"])
        if parts[1] == "pwv":
            return build_waive_outdated_penalty_confirmation_reply(**kwargs)
        return waive_outdated_penalty_reply(**kwargs)
    if len(parts) == 5 and parts[1] in {"debt", "fix"}:
        kwargs = {
            "partner": partner,
            "actor": actor,
            "appointment_id": _parse_uuid(parts[2]),
            "return_period": parts[3],
            "return_page": _parse_page(parts[4]),
        }
        _validate_period(kwargs["return_period"])
        if parts[1] == "debt":
            return build_apply_debts_confirmation_reply(**kwargs)
        return build_correction_targets_reply(**kwargs)
    if len(parts) == 6 and parts[1] == "fixto":
        period = parts[4]
        _validate_period(period)
        return build_correction_reason_prompt_reply(
            partner=partner,
            actor=actor,
            appointment_id=_parse_uuid(parts[2]),
            target_status=correction_status_from_token(parts[3]),
            return_period=period,
            return_page=_parse_page(parts[5]),
        )
    if len(parts) == 5 and parts[1] in {"lcpen", "lcpengo"}:
        kwargs = {
            "partner": partner,
            "actor": actor,
            "appointment_id": _parse_uuid(parts[2]),
            "return_period": parts[3],
            "return_page": _parse_page(parts[4]),
        }
        if parts[1] == "lcpen":
            return build_master_late_cancel_penalty_confirmation_reply(**kwargs)
        return create_master_late_cancel_penalty_reply(**kwargs)
    if len(parts) == 5 and parts[1] in {"pay", "paygo"}:
        kwargs = {
            "partner": partner,
            "actor": actor,
            "appointment_id": _parse_uuid(parts[2]),
            "return_period": parts[3],
            "return_page": _parse_page(parts[4]),
        }
        if parts[1] == "pay":
            return build_master_penalty_payment_confirmation_reply(**kwargs)
        return settle_master_appointment_penalties_reply(**kwargs)
    if len(parts) == 5 and parts[1] in {"note", "noteclear"}:
        kwargs = {
            "partner": partner,
            "actor": actor,
            "appointment_id": _parse_uuid(parts[2]),
            "return_period": parts[3],
            "return_page": _parse_page(parts[4]),
        }
        if parts[1] == "note":
            return build_master_private_note_prompt_reply(**kwargs)
        return update_master_private_note_reply(private_master_note="", **kwargs)
    if len(parts) == 5 and parts[1] == "mv":
        return build_master_move_choice_reply(
            partner=partner,
            actor=actor,
            appointment_id=_parse_uuid(parts[2]),
            return_period=parts[3],
            return_page=_parse_page(parts[4]),
            now=now,
        )
    if len(parts) == 6 and parts[1] in {"mvto", "mvgo"}:
        kwargs = {
            "partner": partner,
            "actor": actor,
            "appointment_id": _parse_short_uuid(parts[2]),
            "booking_resource_id": _parse_short_uuid(parts[3]),
            "return_period": parts[4],
            "return_page": _parse_page(parts[5]),
        }
        if parts[1] == "mvto":
            return build_master_move_confirmation_reply(**kwargs)
        return move_master_appointment_reply(now=now, **kwargs)
    if len(parts) == 5 and parts[1] == "message":
        return build_master_appointment_message_prompt_reply(
            partner=partner,
            actor=actor,
            appointment_id=_parse_uuid(parts[2]),
            return_period=parts[3],
            return_page=_parse_page(parts[4]),
        )
    if len(parts) == 5 and parts[1] == "late":
        return build_master_late_arrival_prompt_reply(
            partner=partner,
            actor=actor,
            appointment_id=_parse_uuid(parts[2]),
            return_period=parts[3],
            return_page=_parse_page(parts[4]),
            now=now,
        )
    raise ValidationError({"callback": "Unsupported callback."})


def _appointment_page(
    *,
    partner: Partner,
    period: str,
    page: int,
    now: datetime,
    booking_resource_ids=None,
) -> MasterAppointmentPage:
    queryset = _appointments_for_period(
        partner=partner,
        period=period,
        now=now,
        booking_resource_ids=booking_resource_ids,
    )
    total_items = queryset.count()
    total_pages = max(1, ceil(total_items / MASTER_WORKSPACE_PAGE_SIZE))
    current_page = min(max(page, 1), total_pages)
    start = (current_page - 1) * MASTER_WORKSPACE_PAGE_SIZE
    end = start + MASTER_WORKSPACE_PAGE_SIZE
    return MasterAppointmentPage(
        items=tuple(queryset[start:end]),
        page=current_page,
        total_items=total_items,
        total_pages=total_pages,
    )


def _appointments_for_period(
    *, partner: Partner, period: str, now: datetime, booking_resource_ids=None
):
    return partner_appointment_list(
        partner=partner,
        period=_PERIOD_TO_PARTNER_LIST[period],
        now=now,
        booking_resource_ids=booking_resource_ids,
    )


_PERIOD_TO_PARTNER_LIST = {
    PERIOD_REQUESTS: PARTNER_LIST_REQUESTS,
    PERIOD_TODAY: PARTNER_LIST_TODAY,
    PERIOD_TOMORROW: PARTNER_LIST_TOMORROW,
    PERIOD_UPCOMING: PARTNER_LIST_UPCOMING,
}


def _pagination_rows(
    *,
    period: str,
    page: MasterAppointmentPage,
    language: str,
) -> list[list[InlineKeyboardButton]]:
    if page.total_pages <= 1:
        return []
    row: list[InlineKeyboardButton] = []
    if page.has_previous:
        row.append(
            InlineKeyboardButton(
                text=_label("previous", language),
                callback_data=_list_callback(period, page.page - 1),
            )
        )
    row.append(InlineKeyboardButton(text=page.indicator, callback_data="mw:noop"))
    if page.has_next:
        row.append(
            InlineKeyboardButton(
                text=_label("next", language),
                callback_data=_list_callback(period, page.page + 1),
            )
        )
    return [row]


def _appointment_button_label(appointment: Appointment, *, language: str) -> str:
    local_start = to_partner_time(appointment.start_at, appointment.partner.timezone)
    client_name = appointment.client_profile.display_name.strip() or _label("client", language)
    if len(client_name) > 28:
        client_name = f"{client_name[:27]}…"
    marker = _status_marker(appointment.status)
    return f"{marker} {local_start:%d.%m %H:%M} · {client_name}"


def _workspace_appointment(
    *,
    partner: Partner,
    appointment_id: UUID,
    access: TeamAccess | None = None,
    code: str = "bookings.view",
) -> Appointment:
    """A booking the actor may see, and (with ``code``) act on; else "not found".

    ``code="status"`` is a request decision for a request and booking management otherwise.
    """

    appointment = appointment_for_partner_by_id(
        partner=partner,
        appointment_id=appointment_id,
    )
    if appointment is None:
        raise ValidationError({"appointment": "Appointment was not found."})
    if access is not None:
        resource_id = appointment.booking_resource_id
        if not access.can("bookings.view", booking_resource_id=resource_id):
            raise ValidationError({"appointment": "Appointment was not found."})
        if code == "status":
            code = (
                "bookings.requests"
                if appointment.status == Appointment.Status.REQUESTED
                else "bookings.manage"
            )
        if not access.can(code, booking_resource_id=resource_id):
            raise ValidationError({"permission": "This role does not allow that."})
    return appointment


def _staff_access(
    actor: User, partner: Partner, code: str = "bookings.view", *, require_all: bool = False
) -> TeamAccess:
    """The owner or a team member allowed ``code``; refusals read as an invalid action."""

    try:
        return ensure_team_permission(
            actor, partner, code, require_all=require_all, change=False
        )
    except PermissionDenied as exc:
        raise ValidationError({"permission": "This role does not allow that."}) from exc


def _status_action_rows(
    *,
    appointment: Appointment,
    return_period: str,
    return_page: int,
    language: str,
    now: datetime | None,
) -> list[list[InlineKeyboardButton]]:
    if appointment.status != Appointment.Status.CONFIRMED:
        return []
    targets = available_appointment_status_targets(
        appointment=appointment,
        now=now,
    )
    rows: list[list[InlineKeyboardButton]] = []
    completion_row: list[InlineKeyboardButton] = []
    for target in (Appointment.Status.COMPLETED, Appointment.Status.NO_SHOW):
        if target in targets:
            completion_row.append(
                InlineKeyboardButton(
                    text=_status_action_label(target, language),
                    callback_data=_status_callback(
                        "status",
                        appointment=appointment,
                        target_status=target,
                        period=return_period,
                        page=return_page,
                    ),
                )
            )
    if completion_row:
        rows.append(completion_row)
    if Appointment.Status.CANCELLED_BY_MASTER in targets:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_status_action_label(
                        Appointment.Status.CANCELLED_BY_MASTER,
                        language,
                    ),
                    callback_data=_status_callback(
                        "status",
                        appointment=appointment,
                        target_status=Appointment.Status.CANCELLED_BY_MASTER,
                        period=return_period,
                        page=return_page,
                    ),
                )
            ]
        )
    return rows


def _active_applied_penalty_summary(
    appointment: Appointment,
) -> MasterAppliedPenaltySummary | None:
    applications = tuple(
        active_penalty_applications_for_appointment(appointment=appointment)
    )
    if not applications:
        return None
    return MasterAppliedPenaltySummary(
        count=len(applications),
        amount=sum(application.amount_snapshot for application in applications),
        currency=appointment.currency,
    )


def _parse_late_arrival_input(value: str) -> tuple[int, str]:
    cleaned = value.strip()
    parts = cleaned.split(maxsplit=1)
    minutes_text = parts[0] if parts else ""
    note = parts[1] if len(parts) == 2 else ""
    try:
        late_by_minutes = int(minutes_text)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"late_by_minutes": "Late minutes must be a number."}) from exc
    if late_by_minutes <= 0:
        raise ValidationError({"late_by_minutes": "Late minutes must be positive."})
    return late_by_minutes, note.strip()


def _client_messaging_available(appointment: Appointment) -> bool:
    return not client_is_unreachable_by_bot(appointment)


def _status_marker(status: str) -> str:
    return {
        Appointment.Status.REQUESTED: "?",
        Appointment.Status.CONFIRMED: "+",
        Appointment.Status.COMPLETED: "✓",
        Appointment.Status.NO_SHOW: "!",
    }.get(status, "·")


def _status_label(status: str, language: str) -> str:
    labels = {
        Appointment.Status.REQUESTED: {
            "uk": "очікує підтвердження",
            "ru": "ожидает подтверждения",
            "en": "awaiting confirmation",
        },
        Appointment.Status.CONFIRMED: {
            "uk": "підтверджено",
            "ru": "подтверждено",
            "en": "confirmed",
        },
        Appointment.Status.CANCELLED_BY_CLIENT: {
            "uk": "скасовано клієнтом",
            "ru": "отменено клиентом",
            "en": "cancelled by client",
        },
        Appointment.Status.CANCELLED_BY_MASTER: {
            "uk": "скасовано майстром",
            "ru": "отменено мастером",
            "en": "cancelled by master",
        },
        Appointment.Status.COMPLETED: {
            "uk": "завершено",
            "ru": "завершено",
            "en": "completed",
        },
        Appointment.Status.NO_SHOW: {
            "uk": "клієнт не прийшов",
            "ru": "клиент не пришёл",
            "en": "no-show",
        },
    }
    translations = labels.get(status)
    if translations is None:
        return status
    return translations.get(language, translations["uk"])


def _status_action_label(status: str, language: str) -> str:
    key = {
        Appointment.Status.COMPLETED: "complete",
        Appointment.Status.NO_SHOW: "no_show",
        Appointment.Status.CANCELLED_BY_MASTER: "cancel_appointment",
    }.get(status)
    if key is None:
        raise ValidationError({"status": "Unsupported workspace status action."})
    return _label(key, language)


def _period_label(period: str, language: str) -> str:
    return _label(
        {
            PERIOD_REQUESTS: "requests",
            PERIOD_TODAY: "today",
            PERIOD_TOMORROW: "tomorrow",
            PERIOD_UPCOMING: "upcoming",
        }[period],
        language,
    )


def _main_button(language: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=_label("main", language),
        callback_data=_callback("main"),
    )


def _list_callback(period: str, page: int) -> str:
    return _callback("list", period, page)


def _view_callback(*, appointment_id: UUID, period: str, page: int) -> str:
    return _callback("view", appointment_id.hex, period, page)


def _appointment_callback(
    action: str,
    *,
    appointment: Appointment,
    period: str,
    page: int,
) -> str:
    return _callback(action, appointment.id.hex, period, page)


def _status_callback(
    action: str,
    *,
    appointment: Appointment,
    target_status: str,
    period: str,
    page: int,
) -> str:
    return _callback(
        action,
        appointment.id.hex,
        _status_token(target_status),
        period,
        page,
    )


def _callback(action: str, *parts: object) -> str:
    values = (MASTER_WORKSPACE_CALLBACK_PREFIX, action, *(str(part) for part in parts))
    return ":".join(values)


def _parse_page(value: str) -> int:
    try:
        page = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"page": "Invalid page."}) from exc
    if page < 1:
        raise ValidationError({"page": "Invalid page."})
    return page


def _parse_uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"appointment": "Invalid appointment."}) from exc


def _status_token(status: str) -> str:
    token = {
        Appointment.Status.COMPLETED: "c",
        Appointment.Status.NO_SHOW: "n",
        Appointment.Status.CANCELLED_BY_MASTER: "x",
    }.get(status)
    if token is None:
        raise ValidationError({"status": "Unsupported workspace status action."})
    return token


def _status_from_token(token: str) -> str:
    status = {
        "c": Appointment.Status.COMPLETED,
        "n": Appointment.Status.NO_SHOW,
        "x": Appointment.Status.CANCELLED_BY_MASTER,
    }.get(token)
    if status is None:
        raise ValidationError({"status": "Unsupported workspace status action."})
    return status


def _validate_period(period: str) -> None:
    if period not in MASTER_WORKSPACE_PERIODS:
        raise ValidationError({"period": "Unsupported appointment period."})


def _language_label(language: str) -> str:
    return {
        "uk": "Українська",
        "ru": "Русский",
        "en": "English",
    }.get(language, language.upper())


def _render(
    *,
    partner: Partner,
    key: str,
    language: str,
    context: dict[str, str] | None = None,
) -> str:
    return render_content_template(
        partner=partner,
        key=key,
        language=language,
        context=context,
    ).body


def _label(key: str, language: str) -> str:
    common = common_label(key, language)
    if common is not None:
        return common
    labels = {
        "requests": {"uk": "Заявки", "ru": "Заявки", "en": "Requests"},
        "propose_changes": {
            "uk": "Запропонувати зміни послуг",
            "ru": "Предложить изменения услуг",
            "en": "Propose service changes",
        },
        "move_master": {
            "uk": "Передати іншому майстру",
            "ru": "Передать другому мастеру",
            "en": "Move to another master",
        },
        "move_master_go": {
            "uk": "Передати запис",
            "ru": "Передать запись",
            "en": "Move booking",
        },
        "today": {"uk": "Сьогодні", "ru": "Сегодня", "en": "Today"},
        "tomorrow": {"uk": "Завтра", "ru": "Завтра", "en": "Tomorrow"},
        "upcoming": {"uk": "Найближчі", "ru": "Ближайшие", "en": "Upcoming"},
        "language": {"uk": "Мова", "ru": "Язык", "en": "Language"},
        "main": {"uk": "Головна", "ru": "Главная", "en": "Home"},
        "comment": {"uk": "Коментар", "ru": "Комментарий", "en": "Comment"},
        "reason": {"uk": "Причина", "ru": "Причина", "en": "Reason"},
        "service_total": {
            "uk": "Послуги",
            "ru": "Услуги",
            "en": "Services",
        },
        "not_set": {"uk": "не вказано", "ru": "не указано", "en": "not set"},
        "client": {"uk": "Клієнт", "ru": "Клиент", "en": "Client"},
        "complete": {"uk": "Завершити", "ru": "Завершить", "en": "Complete"},
        "no_show": {"uk": "Не прийшов", "ru": "Не пришёл", "en": "No-show"},
        "cancel_appointment": {
            "uk": "Скасувати запис",
            "ru": "Отменить запись",
            "en": "Cancel appointment",
        },
        "confirm_action": {
            "uk": "Підтвердити",
            "ru": "Подтвердить",
            "en": "Confirm",
        },
        "no_show_penalty": {
            "uk": "Штраф за неявку",
            "ru": "Штраф за неявку",
            "en": "No-show penalty",
        },
        "late_cancel_penalty": {
            "uk": "Штраф за пізнє скасування",
            "ru": "Штраф за позднюю отмену",
            "en": "Late-cancellation penalty",
        },
        "late_arrival_penalty": {
            "uk": "Зафіксувати запізнення",
            "ru": "Зафиксировать опоздание",
            "en": "Record late arrival",
        },
        "applied_penalties": {
            "uk": "Застосовані штрафи",
            "ru": "Применённые штрафы",
            "en": "Applied penalties",
        },
        "mark_penalties_paid": {
            "uk": "Позначити штрафи сплаченими",
            "ru": "Отметить штрафы оплаченными",
            "en": "Mark penalties paid",
        },
        "private_note": {
            "uk": "Приватна нотатка",
            "ru": "Приватная заметка",
            "en": "Private note",
        },
        "edit_private_note": {
            "uk": "Редагувати приватну нотатку",
            "ru": "Редактировать приватную заметку",
            "en": "Edit private note",
        },
        "clear_private_note": {
            "uk": "Очистити приватну нотатку",
            "ru": "Очистить приватную заметку",
            "en": "Clear private note",
        },
        "create_penalty": {
            "uk": "Створити штраф",
            "ru": "Создать штраф",
            "en": "Create penalty",
        },
        "message_client": {
            "uk": "Написати клієнту",
            "ru": "Написать клиенту",
            "en": "Message client",
        },
        "propose_reschedule": {
            "uk": "Запропонувати перенесення",
            "ru": "Предложить перенос",
            "en": "Propose reschedule",
        },
    }
    translations = labels[key]
    return translations.get(language, translations["uk"])
