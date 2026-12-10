"""Master workspace actions that reach parity with admin.

Each reply calls the same owner service as the admin card, after checking the
shared rules in ``apps.appointments.actions.appointment_actions``:

- answer a client's reschedule request (accept or decline);
- withdraw the master's pending proposal;
- add the client's unpaid debts to an appointment;
- correct a final status (with the required reason);
- waive a penalty the corrected status no longer supports.

Direct changes for clients the bot cannot reach reuse the change draft in
``apps.bot.master_change``.
"""

from __future__ import annotations

import hashlib
from uuid import UUID

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.accounts.services import ensure_partner_access
from apps.appointments.actions import appointment_actions
from apps.appointments.models import Appointment
from apps.appointments.proposals import (
    accept_appointment_proposal_option_as_partner,
    cancel_appointment_proposal,
    decline_appointment_proposal_as_partner,
)
from apps.appointments.selectors import appointment_proposal_for_partner_by_id
from apps.appointments.services import correct_final_appointment_status
from apps.finance.selectors import penalty_for_partner_by_id
from apps.finance.services import (
    apply_penalties_to_appointment,
    waive_penalty_no_longer_matching_status,
)
from apps.partners.models import Partner
from core.money import Money
from core.timezones import to_partner_time

MASTER_WORKSPACE_INPUT_CORRECTION = "correction"
MAX_CORRECTION_REASON_LENGTH = 500

CORRECTION_STATUS_TOKENS = {
    Appointment.Status.CONFIRMED: "f",
    Appointment.Status.COMPLETED: "c",
    Appointment.Status.NO_SHOW: "n",
    Appointment.Status.CANCELLED_BY_CLIENT: "k",
    Appointment.Status.CANCELLED_BY_MASTER: "x",
}
CORRECTION_TOKEN_STATUSES = {token: status for status, token in CORRECTION_STATUS_TOKENS.items()}


def correction_status_from_token(token: str) -> str:
    status = CORRECTION_TOKEN_STATUSES.get(token)
    if status is None:
        raise ValidationError({"status": "Unsupported correction status."})
    return status


def detail_parity_lines(*, appointment: Appointment, actions, language: str) -> list[str]:
    """Extra text lines for the appointment details (pending answers, debts)."""

    lines: list[str] = []
    if actions.pending_client_request is not None:
        option = actions.pending_client_request.options.order_by("sort_order", "id").first()
        if option is not None and option.start_at is not None:
            local = to_partner_time(option.start_at, appointment.partner.timezone)
            lines.append(
                _label("client_requests_time", language) % {"time": f"{local:%Y-%m-%d %H:%M}"}
            )
    if actions.pending_master_proposal is not None:
        local = to_partner_time(
            actions.pending_master_proposal.expires_at,
            appointment.partner.timezone,
        )
        lines.append(_label("proposal_waiting", language) % {"time": f"{local:%Y-%m-%d %H:%M}"})
    for penalty in actions.outdated_penalties:
        lines.append(
            _label("penalty_outdated", language)
            % {
                "reason": _penalty_reason_label(penalty.reason, language),
                "amount": _money(penalty.amount, penalty.currency),
            }
        )
    return lines


def detail_parity_rows(
    *,
    appointment: Appointment,
    actions,
    language: str,
    return_period: str,
    return_page: int,
) -> list[list[InlineKeyboardButton]]:
    """Extra buttons for the appointment details.

    Buttons that answer or withdraw a proposal carry the proposal id, so a button
    on an older message cannot act on a newer proposal of the same appointment.
    """

    from apps.bot.master_change import master_change_start_callback

    def callback(action: str, target_id: UUID = appointment.id) -> str:
        return _parity_callback(action, target_id, return_period, return_page)

    rows: list[list[InlineKeyboardButton]] = []
    if actions.can_answer_client_request:
        request_id = actions.pending_client_request.id
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("accept_request", language),
                    callback_data=callback("rqok", request_id),
                ),
                InlineKeyboardButton(
                    text=_label("decline_request", language),
                    callback_data=callback("rqno", request_id),
                ),
            ]
        )
    if actions.can_cancel_pending_proposal:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("withdraw_proposal", language),
                    callback_data=callback("pxc", actions.pending_master_proposal.id),
                )
            ]
        )
    if actions.can_change_directly:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("change_directly", language),
                    callback_data=master_change_start_callback(appointment.id),
                )
            ]
        )
    if actions.can_apply_debts:
        amount = _money(actions.applicable_debt_amount, appointment.currency)
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{_label('apply_debts', language)} · {amount}",
                    callback_data=callback("debt"),
                )
            ]
        )
    if actions.can_correct_status:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("correct_status", language),
                    callback_data=callback("fix"),
                )
            ]
        )
    for penalty in actions.outdated_penalties:
        rows.append(
            [
                InlineKeyboardButton(
                    text=(
                        f"{_label('waive_penalty', language)} · "
                        f"{_penalty_reason_label(penalty.reason, language)}"
                    ),
                    callback_data=callback("pwv", penalty.id),
                )
            ]
        )
    return rows


def answer_client_request_reply(
    *,
    partner: Partner,
    actor: User,
    proposal_id: UUID,
    accept: bool,
    return_period: str,
    return_page: int = 1,
):
    """Accept or decline the client's reschedule request, then show the details.

    Only the request the button was built for is answered. If the client replaced it
    or it was answered elsewhere, the details show the current state instead.
    """

    proposal = _proposal(partner=partner, actor=actor, proposal_id=proposal_id)
    appointment = proposal.appointment
    live_request = appointment_actions(appointment).pending_client_request
    if live_request is None or live_request.id != proposal.id:
        return _details_with_notice(
            partner=partner,
            actor=actor,
            appointment_id=appointment.id,
            return_period=return_period,
            return_page=return_page,
            notice=_label("request_outdated", partner.default_language),
        )
    proposal = live_request
    if accept:
        option = proposal.options.order_by("sort_order", "id").first()
        if option is None:
            raise ValidationError({"proposal": "The request has no time to accept."})
        accept_appointment_proposal_option_as_partner(actor=actor, option=option)
        notice_key = "request_accepted"
    else:
        decline_appointment_proposal_as_partner(actor=actor, proposal=proposal)
        notice_key = "request_declined"
    return _details_with_notice(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        notice=_label(notice_key, partner.default_language),
    )


def withdraw_master_proposal_reply(
    *,
    partner: Partner,
    actor: User,
    proposal_id: UUID,
    return_period: str,
    return_page: int = 1,
):
    """Withdraw the master's pending proposal the button was built for."""

    proposal = _proposal(partner=partner, actor=actor, proposal_id=proposal_id)
    appointment = proposal.appointment
    live_proposal = appointment_actions(appointment).pending_master_proposal
    if live_proposal is None or live_proposal.id != proposal.id:
        return _details_with_notice(
            partner=partner,
            actor=actor,
            appointment_id=appointment.id,
            return_period=return_period,
            return_page=return_page,
            notice=_label("proposal_outdated", partner.default_language),
        )
    cancel_appointment_proposal(actor=actor, proposal=live_proposal)
    return _details_with_notice(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        notice=_label("proposal_withdrawn", partner.default_language),
    )


def debts_fingerprint(penalties) -> str:
    """Short digest of the debts shown for confirmation."""

    joined = ",".join(sorted(penalty.id.hex for penalty in penalties))
    return hashlib.sha256(joined.encode()).hexdigest()[:8]


def build_apply_debts_confirmation_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
    notice: str = "",
):
    """Confirm adding every unpaid debt of the client to this appointment."""

    from apps.bot.master_workspace import BotMasterWorkspaceReply

    appointment = _appointment(partner=partner, actor=actor, appointment_id=appointment_id)
    actions = appointment_actions(appointment)
    if not actions.can_apply_debts:
        raise ValidationError({"penalties": "The client has no debts to add."})
    language = partner.default_language
    lines = [
        _label("apply_debts_confirm", language)
        % {
            "client": appointment.client_profile.display_name,
            "amount": _money(actions.applicable_debt_amount, appointment.currency),
        },
        "",
        *(
            f"• {penalty.get_reason_display()} · {_money(penalty.amount, penalty.currency)}"
            for penalty in actions.applicable_debts
        ),
    ]
    if notice:
        lines[0:0] = [notice, ""]
    return BotMasterWorkspaceReply(
        text="\n".join(lines),
        reply_markup=_confirm_markup(
            appointment=appointment,
            confirm_action="debtgo",
            confirm_parts=(debts_fingerprint(actions.applicable_debts),),
            confirm_label=_label("apply_debts", language),
            return_period=return_period,
            return_page=return_page,
            language=language,
        ),
    )


def apply_debts_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    fingerprint: str,
    return_period: str,
    return_page: int = 1,
):
    """Add the client's unpaid debts that the confirmation showed.

    If the set of debts changed after the confirmation was shown, nothing is applied
    and the confirmation is shown again with the current list.
    """

    appointment = _appointment(partner=partner, actor=actor, appointment_id=appointment_id)
    debts = appointment_actions(appointment).applicable_debts
    if not debts:
        return _details_with_notice(
            partner=partner,
            actor=actor,
            appointment_id=appointment.id,
            return_period=return_period,
            return_page=return_page,
            notice=_label("debts_none", partner.default_language),
        )
    if debts_fingerprint(debts) != fingerprint:
        return build_apply_debts_confirmation_reply(
            partner=partner,
            actor=actor,
            appointment_id=appointment.id,
            return_period=return_period,
            return_page=return_page,
            notice=_label("debts_changed", partner.default_language),
        )
    applications = apply_penalties_to_appointment(
        actor=actor,
        appointment=appointment,
        penalties=list(debts),
    )
    return _details_with_notice(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        notice=_label("debts_applied", partner.default_language) % {"count": len(applications)},
    )


def build_correction_targets_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    return_period: str,
    return_page: int = 1,
):
    """List the statuses a final appointment may be corrected to."""

    from apps.bot.master_workspace import BotMasterWorkspaceReply, _status_label, _view_callback

    appointment = _appointment(partner=partner, actor=actor, appointment_id=appointment_id)
    targets = appointment_actions(appointment).correction_targets
    if not targets:
        raise ValidationError({"status": "This status cannot be corrected."})
    language = partner.default_language
    rows = [
        [
            InlineKeyboardButton(
                text=_status_label(target, language),
                callback_data=_parity_callback(
                    "fixto",
                    appointment.id,
                    CORRECTION_STATUS_TOKENS[target],
                    return_period,
                    return_page,
                ),
            )
        ]
        for target in targets
        if target in CORRECTION_STATUS_TOKENS
    ]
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
        text=_label("correction_choose", language)
        % {"status": _status_label(appointment.status, language)},
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_correction_reason_prompt_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    target_status: str,
    return_period: str,
    return_page: int = 1,
    invalid_input: bool = False,
):
    """Ask for the required correction reason; the next text message is the reason."""

    from apps.bot.master_workspace import BotMasterWorkspaceReply, _status_label, _view_callback

    appointment = _appointment(partner=partner, actor=actor, appointment_id=appointment_id)
    if target_status not in appointment_actions(appointment).correction_targets:
        raise ValidationError({"status": "This correction is not available."})
    language = partner.default_language
    text = _label("correction_reason_prompt", language) % {
        "status": _status_label(target_status, language),
    }
    if invalid_input:
        text = f"{_label('correction_reason_invalid', language)}\n\n{text}"
    return BotMasterWorkspaceReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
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
            ]
        ),
        wait_for_text=True,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        input_mode=MASTER_WORKSPACE_INPUT_CORRECTION,
        input_value=target_status,
    )


def correct_status_reply(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
    target_status: str,
    reason: str,
    return_period: str,
    return_page: int = 1,
):
    """Correct the final status through the same service as admin."""

    cleaned = reason.strip()
    if not cleaned or len(cleaned) > MAX_CORRECTION_REASON_LENGTH:
        return build_correction_reason_prompt_reply(
            partner=partner,
            actor=actor,
            appointment_id=appointment_id,
            target_status=target_status,
            return_period=return_period,
            return_page=return_page,
            invalid_input=True,
        )
    appointment = _appointment(partner=partner, actor=actor, appointment_id=appointment_id)
    try:
        correct_final_appointment_status(
            actor=actor,
            appointment=appointment,
            new_status=target_status,
            reason=cleaned,
        )
    except ValidationError as exc:
        # The booking changed after the prompt (another channel corrected it, or the
        # time is taken now): show why and the current details.
        notice_key = (
            "correction_time_taken"
            if "This time is already occupied." in exc.messages
            else "correction_refused"
        )
        return _details_with_notice(
            partner=partner,
            actor=actor,
            appointment_id=appointment.id,
            return_period=return_period,
            return_page=return_page,
            notice=_label(notice_key, partner.default_language),
        )
    return _details_with_notice(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        notice=_label("status_corrected", partner.default_language),
    )


def build_waive_outdated_penalty_confirmation_reply(
    *,
    partner: Partner,
    actor: User,
    penalty_id: UUID,
    return_period: str,
    return_page: int = 1,
):
    """Confirm waiving a penalty the corrected status no longer supports."""

    from apps.bot.master_workspace import BotMasterWorkspaceReply, _view_callback

    penalty, appointment, current = _outdated_penalty(
        partner=partner,
        actor=actor,
        penalty_id=penalty_id,
    )
    if current is None:
        return _details_with_notice(
            partner=partner,
            actor=actor,
            appointment_id=appointment.id,
            return_period=return_period,
            return_page=return_page,
            notice=_label("penalty_offer_gone", partner.default_language),
        )
    language = partner.default_language
    return BotMasterWorkspaceReply(
        text=_label("waive_penalty_confirm", language)
        % {
            "client": appointment.client_profile.display_name,
            "reason": _penalty_reason_label(penalty.reason, language),
            "amount": _money(penalty.amount, penalty.currency),
        },
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("waive_penalty", language),
                        callback_data=_parity_callback(
                            "pwvgo",
                            penalty.id,
                            return_period,
                            return_page,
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
            ]
        ),
    )


def waive_outdated_penalty_reply(
    *,
    partner: Partner,
    actor: User,
    penalty_id: UUID,
    return_period: str,
    return_page: int = 1,
):
    """Waive the penalty through the same service as admin, then show the details."""

    penalty, appointment, current = _outdated_penalty(
        partner=partner,
        actor=actor,
        penalty_id=penalty_id,
    )
    if current is None:
        notice_key = "penalty_offer_gone"
    else:
        try:
            waive_penalty_no_longer_matching_status(actor=actor, penalty=current)
        except ValidationError:
            notice_key = "penalty_offer_gone"
        else:
            notice_key = "penalty_waived"
    return _details_with_notice(
        partner=partner,
        actor=actor,
        appointment_id=appointment.id,
        return_period=return_period,
        return_page=return_page,
        notice=_label(notice_key, partner.default_language),
    )


def _outdated_penalty(*, partner: Partner, actor: User, penalty_id: UUID):
    """Return the penalty, its appointment, and the penalty if it still needs a decision."""

    ensure_partner_access(actor, partner)
    penalty = penalty_for_partner_by_id(partner=partner, penalty_id=penalty_id)
    if penalty is None or penalty.source_appointment is None:
        raise ValidationError({"penalty": "Penalty was not found."})
    appointment = _appointment(
        partner=partner,
        actor=actor,
        appointment_id=penalty.source_appointment_id,
    )
    current = next(
        (
            outdated
            for outdated in appointment_actions(appointment).outdated_penalties
            if outdated.id == penalty.id
        ),
        None,
    )
    return penalty, appointment, current


def client_request_markup(*, proposal_id: UUID, language: str) -> InlineKeyboardMarkup:
    """Accept/decline buttons for the "client asked to reschedule" notification."""

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=_label("accept_request", language),
                    callback_data=_parity_callback("rqok", proposal_id, "u", 1),
                ),
                InlineKeyboardButton(
                    text=_label("decline_request", language),
                    callback_data=_parity_callback("rqno", proposal_id, "u", 1),
                ),
            ]
        ]
    )


def _appointment(*, partner: Partner, actor: User, appointment_id: UUID) -> Appointment:
    from apps.bot.master_workspace import _workspace_appointment

    ensure_partner_access(actor, partner)
    return _workspace_appointment(partner=partner, appointment_id=appointment_id)


def _proposal(*, partner: Partner, actor: User, proposal_id: UUID):
    ensure_partner_access(actor, partner)
    proposal = appointment_proposal_for_partner_by_id(partner=partner, proposal_id=proposal_id)
    if proposal is None:
        raise ValidationError({"proposal": "Proposal was not found."})
    return proposal


def _details_with_notice(*, partner, actor, appointment_id, return_period, return_page, notice):
    from apps.bot.master_workspace import (
        BotMasterWorkspaceReply,
        build_master_appointment_detail_reply,
    )

    details = build_master_appointment_detail_reply(
        partner=partner,
        actor=actor,
        appointment_id=appointment_id,
        return_period=return_period,
        return_page=return_page,
    )
    return BotMasterWorkspaceReply(
        text=f"{notice}\n\n{details.text}",
        reply_markup=details.reply_markup,
    )


def _confirm_markup(
    *,
    appointment: Appointment,
    confirm_action: str,
    confirm_parts: tuple = (),
    confirm_label: str,
    return_period: str,
    return_page: int,
    language: str,
) -> InlineKeyboardMarkup:
    from apps.bot.master_workspace import _view_callback

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=confirm_label,
                    callback_data=_parity_callback(
                        confirm_action,
                        appointment.id,
                        *confirm_parts,
                        return_period,
                        return_page,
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
        ]
    )


def _parity_callback(action: str, target_id: UUID, *parts: object) -> str:
    return ":".join(["mw", action, target_id.hex, *(str(part) for part in parts)])


def _penalty_reason_label(reason: str, language: str) -> str:
    labels = {
        "no_show": {"uk": "неявка", "ru": "неявка", "en": "no-show"},
        "late_cancel": {
            "uk": "пізнє скасування",
            "ru": "поздняя отмена",
            "en": "late cancellation",
        },
        "late_arrival": {"uk": "запізнення", "ru": "опоздание", "en": "late arrival"},
    }
    value = labels.get(reason)
    if value is None:
        return reason
    return value.get(language, value["uk"])


def _money(amount: int, currency: str) -> str:
    return f"{Money(amount=amount, currency=currency).to_major_decimal()} {currency}"


def _label(key: str, language: str) -> str:
    from apps.bot.content import common_label

    common = common_label(key, language)
    if common is not None:
        return common
    labels = {
        "client_requests_time": {
            "uk": "Клієнт просить перенести запис на %(time)s.",
            "ru": "Клиент просит перенести запись на %(time)s.",
            "en": "The client asks to move the booking to %(time)s.",
        },
        "proposal_waiting": {
            "uk": "Ваша пропозиція чекає відповіді клієнта до %(time)s.",
            "ru": "Ваше предложение ждёт ответа клиента до %(time)s.",
            "en": "Your proposal waits for the client's answer until %(time)s.",
        },
        "accept_request": {"uk": "Прийняти перенесення", "ru": "Принять перенос", "en": "Accept"},
        "decline_request": {"uk": "Відхилити", "ru": "Отклонить", "en": "Decline"},
        "request_accepted": {
            "uk": "Перенесення прийнято, клієнта повідомлено.",
            "ru": "Перенос принят, клиент уведомлён.",
            "en": "The new time is accepted and the client is notified.",
        },
        "request_declined": {
            "uk": "Запит на перенесення відхилено, запис залишився без змін.",
            "ru": "Запрос на перенос отклонён, запись осталась без изменений.",
            "en": "The reschedule request is declined; the booking stays as it was.",
        },
        "withdraw_proposal": {
            "uk": "Відкликати пропозицію",
            "ru": "Отозвать предложение",
            "en": "Withdraw proposal",
        },
        "proposal_withdrawn": {
            "uk": "Пропозицію відкликано. Клієнт більше не зможе її прийняти.",
            "ru": "Предложение отозвано. Клиент больше не сможет его принять.",
            "en": "The proposal is withdrawn. The client can no longer accept it.",
        },
        "change_directly": {
            "uk": "Змінити послуги напряму",
            "ru": "Изменить услуги напрямую",
            "en": "Change services directly",
        },
        "apply_debts": {
            "uk": "Додати борги до запису",
            "ru": "Добавить долги к записи",
            "en": "Add debts to the booking",
        },
        "apply_debts_confirm": {
            "uk": "Додати до запису %(client)s неоплачені борги на %(amount)s?",
            "ru": "Добавить к записи %(client)s неоплаченные долги на %(amount)s?",
            "en": "Add %(client)s's unpaid debts of %(amount)s to this booking?",
        },
        "debts_applied": {
            "uk": "До запису додано боргів: %(count)s.",
            "ru": "К записи добавлено долгов: %(count)s.",
            "en": "Debts added to the booking: %(count)s.",
        },
        "correct_status": {
            "uk": "Виправити статус",
            "ru": "Исправить статус",
            "en": "Correct status",
        },
        "correction_choose": {
            "uk": "Зараз: %(status)s. На який статус виправити?",
            "ru": "Сейчас: %(status)s. На какой статус исправить?",
            "en": "Now: %(status)s. Correct it to which status?",
        },
        "correction_reason_prompt": {
            "uk": "Новий статус: %(status)s. Надішліть причину виправлення, її буде записано в "
            "журнал дій.",
            "ru": "Новый статус: %(status)s. Отправьте причину исправления, она будет записана в "
            "журнал действий.",
            "en": "New status: %(status)s. Send the reason for the correction; it goes to the "
            "activity log.",
        },
        "correction_reason_invalid": {
            "uk": "Потрібна причина до 500 символів.",
            "ru": "Нужна причина до 500 символов.",
            "en": "A reason of up to 500 characters is required.",
        },
        "penalty_outdated": {
            "uk": "Штраф «%(reason)s» на %(amount)s уже не відповідає виправленому статусу.",
            "ru": "Штраф «%(reason)s» на %(amount)s уже не соответствует исправленному статусу.",
            "en": "The %(reason)s penalty of %(amount)s no longer matches the corrected status.",
        },
        "waive_penalty": {"uk": "Списати штраф", "ru": "Списать штраф", "en": "Waive penalty"},
        "waive_penalty_confirm": {
            "uk": "Списати штраф «%(reason)s» на %(amount)s для %(client)s? Клієнт отримає "
            "повідомлення, повернути штраф не можна.",
            "ru": "Списать штраф «%(reason)s» на %(amount)s для %(client)s? Клиент получит "
            "уведомление, вернуть штраф нельзя.",
            "en": "Waive the %(reason)s penalty of %(amount)s for %(client)s? The client is "
            "notified, and the penalty cannot be restored.",
        },
        "penalty_waived": {
            "uk": "Штраф списано.",
            "ru": "Штраф списан.",
            "en": "The penalty is waived.",
        },
        "penalty_offer_gone": {
            "uk": "Цей штраф уже не потребує рішення. Ось запис зараз.",
            "ru": "Этот штраф уже не требует решения. Вот запись сейчас.",
            "en": "This penalty no longer needs a decision. Here is the booking now.",
        },
        "request_outdated": {
            "uk": "Цей запит на перенесення вже не чекає відповіді: клієнт його змінив або "
            "на нього вже відповіли. Ось запис зараз.",
            "ru": "Этот запрос на перенос уже не ждёт ответа: клиент его изменил или на него "
            "уже ответили. Вот запись сейчас.",
            "en": "This reschedule request no longer waits for an answer: the client changed "
            "it or it was answered. Here is the booking now.",
        },
        "proposal_outdated": {
            "uk": "Ця пропозиція вже не чекає відповіді клієнта. Ось запис зараз.",
            "ru": "Это предложение уже не ждёт ответа клиента. Вот запись сейчас.",
            "en": "This proposal no longer waits for the client's answer. Here is the "
            "booking now.",
        },
        "debts_changed": {
            "uk": "Список боргів змінився. Перевірте його ще раз.",
            "ru": "Список долгов изменился. Проверьте его ещё раз.",
            "en": "The list of debts changed. Please check it again.",
        },
        "debts_none": {
            "uk": "У клієнта вже немає боргів, які можна додати до цього запису.",
            "ru": "У клиента уже нет долгов, которые можно добавить к этой записи.",
            "en": "The client has no debts left to add to this booking.",
        },
        "correction_time_taken": {
            "uk": "Статус не виправлено: цей час уже зайнятий іншим записом.",
            "ru": "Статус не исправлен: это время уже занято другой записью.",
            "en": "The status is not corrected: this time is already taken by another booking.",
        },
        "correction_refused": {
            "uk": "Статус не виправлено: запис змінився. Перевірте його зараз.",
            "ru": "Статус не исправлен: запись изменилась. Проверьте её сейчас.",
            "en": "The status is not corrected: the booking changed. Please check it now.",
        },
        "status_corrected": {
            "uk": "Статус виправлено.",
            "ru": "Статус исправлен.",
            "en": "The status is corrected.",
        },
    }
    value = labels[key]
    return value.get(language, value["uk"])
