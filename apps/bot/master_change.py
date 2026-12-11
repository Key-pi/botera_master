"""Master Telegram flow for proposing service, price, duration, and comment changes.

The draft lives in the Telegram FSM data (``MasterChangeDraft``) like the booking
draft; nothing is stored until the master sends the proposal. The client then
accepts or declines it in the bot, and the appointment stays unchanged meanwhile.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from uuid import UUID

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator

from apps.accounts.models import User
from apps.appointments.direct_changes import (
    appointment_allows_direct_change,
    change_appointment_directly,
)
from apps.appointments.models import Appointment
from apps.appointments.proposals import (
    appointment_allows_change_proposal,
    create_appointment_change_proposal,
)
from apps.appointments.selectors import appointment_for_partner_by_id
from apps.appointments.services import MAX_APPOINTMENT_AMOUNT, AppointmentServiceItemInput
from apps.catalog.models import MAX_SERVICE_DURATION_MINUTES, Service
from apps.partners.models import Partner
from apps.team.access import staff_can
from core.money import Money

from .content import common_label, system_text

MASTER_CHANGE_CALLBACK_PREFIX = "ac"
MASTER_CHANGE_SERVICE_PAGE_SIZE = 8
MASTER_CHANGE_MAX_LINES = 10
MAX_MASTER_CHANGE_COMMENT_LENGTH = 1000
INPUT_COMMENT = "comment"
INPUT_LINE_PREFIX = "line:"
_LINE_INPUT_PATTERN = re.compile(r"^\s*(\d+(?:[.,]\d{1,2})?)?\s*(?:[/;\s]\s*(\d+))?\s*$")


class StaleMasterChangeButton(ValidationError):
    """A button from an older draft message; the current draft must stay as it is."""


@dataclass(frozen=True, slots=True)
class MasterChangeLine:
    """One service line of the draft, in minor units and minutes."""

    name: str
    price_amount: int
    duration_minutes: int
    currency: str
    service_id: UUID | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class MasterChangeDraft:
    """Serializable draft of one appointment change proposal."""

    appointment_id: UUID
    lines: tuple[MasterChangeLine, ...] = ()
    client_comment: str | None = None
    input_mode: str = ""
    # Random per draft; every ``ac:`` button carries it, so a button from an older
    # draft message cannot act on the draft that is in the FSM now.
    key: str = ""

    def to_state(self) -> dict:
        return {
            "appointment_id": self.appointment_id.hex,
            "key": self.key,
            "lines": [
                {
                    "name": line.name,
                    "price_amount": line.price_amount,
                    "duration_minutes": line.duration_minutes,
                    "currency": line.currency,
                    "service_id": line.service_id.hex if line.service_id else None,
                    "description": line.description,
                }
                for line in self.lines
            ],
            "client_comment": self.client_comment,
            "input_mode": self.input_mode,
        }

    @classmethod
    def from_state(cls, data: object) -> MasterChangeDraft | None:
        if not isinstance(data, dict):
            return None
        try:
            lines = tuple(
                MasterChangeLine(
                    name=str(line["name"]),
                    price_amount=int(line["price_amount"]),
                    duration_minutes=int(line["duration_minutes"]),
                    currency=str(line["currency"]),
                    service_id=UUID(line["service_id"]) if line.get("service_id") else None,
                    description=str(line.get("description") or ""),
                )
                for line in data.get("lines") or ()
            )
            comment = data.get("client_comment")
            return cls(
                appointment_id=UUID(str(data["appointment_id"])),
                lines=lines,
                client_comment=None if comment is None else str(comment),
                input_mode=str(data.get("input_mode") or ""),
                key=str(data.get("key") or ""),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True, slots=True)
class BotMasterChangeReply:
    """Text and keyboard for one step of the master change flow."""

    text: str
    reply_markup: InlineKeyboardMarkup | None = None
    wait_for_text: bool = False


@dataclass(frozen=True, slots=True)
class MasterChangeResult:
    """A reply plus the draft to keep (None ends the flow)."""

    reply: BotMasterChangeReply
    draft: MasterChangeDraft | None = None
    extra: dict = field(default_factory=dict)


def master_change_start_callback(appointment_id: UUID) -> str:
    """Return the entry callback used by the master's appointment details."""

    return f"{MASTER_CHANGE_CALLBACK_PREFIX}:s:{appointment_id.hex}"


def start_master_change(
    *,
    partner: Partner,
    actor: User,
    appointment_id: UUID,
) -> MasterChangeResult:
    """Start a fresh draft from the appointment as it is now."""

    appointment = _changeable_appointment(
        partner=partner,
        actor=actor,
        appointment_id=appointment_id,
    )
    draft = MasterChangeDraft(
        appointment_id=appointment.id,
        key=secrets.token_hex(4),
        lines=tuple(
            MasterChangeLine(
                name=item.service_name_snapshot,
                price_amount=item.price_amount,
                duration_minutes=item.duration_minutes,
                currency=item.currency,
                service_id=item.service_id,
                description=item.description_snapshot,
            )
            for item in appointment.service_items.order_by("sort_order")
        ),
    )
    return MasterChangeResult(
        reply=build_master_change_overview(partner=partner, actor=actor, draft=draft),
        draft=draft,
    )


def build_master_change_overview(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
    notice: str = "",
) -> BotMasterChangeReply:
    """Show the draft next to the current booking with editing actions."""

    appointment = _changeable_appointment(
        partner=partner,
        actor=actor,
        appointment_id=draft.appointment_id,
    )
    language = partner.default_language
    current_lines = [
        _line_text(
            name=item.service_name_snapshot,
            amount=item.price_amount,
            currency=item.currency,
            duration=item.duration_minutes,
        )
        for item in appointment.service_items.order_by("sort_order")
    ]
    draft_lines = [
        _line_text(
            name=line.name,
            amount=line.price_amount,
            currency=line.currency,
            duration=line.duration_minutes,
        )
        for line in draft.lines
    ]
    comment = (
        appointment.client_comment if draft.client_comment is None else draft.client_comment
    )
    parts = [
        _label("title_direct" if _saves_directly(appointment) else "title", language)
        % {"client": appointment.client_profile.display_name},
        "",
        f"{_label('now', language)}:",
        *current_lines,
        f"{_label('total', language)}: {_money(appointment.total_amount, appointment.currency)}",
        "",
        f"{_label('proposed', language)}:",
        *(draft_lines or [_label("no_lines", language)]),
        f"{_label('total', language)}: {_draft_total_label(appointment, draft)}",
        f"{_label('comment', language)}: {comment or '-'}",
    ]
    if notice:
        parts.extend(["", notice])
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=f"✏️ {line.name[:40]}",
                callback_data=_callback(draft, "l", index),
            )
        ]
        for index, line in enumerate(draft.lines)
    ]
    if len(draft.lines) < MASTER_CHANGE_MAX_LINES:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("add_service", language),
                    callback_data=_callback(draft, "a", 1),
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=_label("edit_comment", language),
                callback_data=_callback(draft, "c"),
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text=_label("save_directly" if _saves_directly(appointment) else "send", language),
                callback_data=_callback(draft, "g"),
            )
        ]
    )
    rows.append([_appointment_back_button(appointment.id, language)])
    return BotMasterChangeReply(
        text="\n".join(parts),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_master_change_service_list(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
    page: int,
) -> BotMasterChangeReply:
    """List active catalog services the master can add to the draft."""

    _changeable_appointment(partner=partner, actor=actor, appointment_id=draft.appointment_id)
    language = partner.default_language
    services = Paginator(
        _active_services(partner),
        MASTER_CHANGE_SERVICE_PAGE_SIZE,
    ).get_page(page)
    rows = [
        [
            InlineKeyboardButton(
                text=(
                    f"{service.name[:40]} · {_money(service.price_amount, service.currency)} · "
                    f"{service.duration_minutes} {_label('minutes', language)}"
                ),
                callback_data=_callback(draft, "+", service.id.hex),
            )
        ]
        for service in services
    ]
    navigation: list[InlineKeyboardButton] = []
    if services.has_previous():
        navigation.append(
            InlineKeyboardButton(
                text=system_text("common.previous", "uk"),
                callback_data=_callback(draft, "a", services.previous_page_number()),
            )
        )
    if services.has_next():
        navigation.append(
            InlineKeyboardButton(
                text=system_text("common.next", "uk"),
                callback_data=_callback(draft, "a", services.next_page_number()),
            )
        )
    if navigation:
        rows.append(navigation)
    rows.append([_overview_button(draft, language)])
    text = _label("choose_service", language) if rows[:-1] else _label("no_services", language)
    return BotMasterChangeReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def add_master_change_service(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
    service_id: UUID,
) -> MasterChangeResult:
    """Add one catalog service at its catalog price and duration."""

    _changeable_appointment(partner=partner, actor=actor, appointment_id=draft.appointment_id)
    if len(draft.lines) >= MASTER_CHANGE_MAX_LINES:
        raise ValidationError({"service_items": "Too many service lines."})
    service = _active_services(partner).filter(id=service_id).first()
    if service is None:
        raise ValidationError({"service": "Service is not available."})
    updated = replace(
        draft,
        lines=(
            *draft.lines,
            MasterChangeLine(
                name=service.name,
                price_amount=service.price_amount,
                duration_minutes=service.duration_minutes,
                currency=service.currency,
                service_id=service.id,
                description=service.description,
            ),
        ),
        input_mode="",
    )
    return MasterChangeResult(
        reply=build_master_change_overview(partner=partner, actor=actor, draft=updated),
        draft=updated,
    )


def build_master_change_line(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
    index: int,
) -> BotMasterChangeReply:
    """Show one draft line with its edit and remove actions."""

    _changeable_appointment(partner=partner, actor=actor, appointment_id=draft.appointment_id)
    line = _line(draft, index)
    language = partner.default_language
    rows = [
        [
            InlineKeyboardButton(
                text=_label("edit_price", language),
                callback_data=_callback(draft, "p", index),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("remove_line", language),
                callback_data=_callback(draft, "-", index),
            )
        ],
        [_overview_button(draft, language)],
    ]
    return BotMasterChangeReply(
        text=_line_text(
            name=line.name,
            amount=line.price_amount,
            currency=line.currency,
            duration=line.duration_minutes,
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def remove_master_change_line(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
    index: int,
) -> MasterChangeResult:
    """Remove one line; at least one service must stay."""

    _changeable_appointment(partner=partner, actor=actor, appointment_id=draft.appointment_id)
    _line(draft, index)
    if len(draft.lines) <= 1:
        return MasterChangeResult(
            reply=build_master_change_overview(
                partner=partner,
                actor=actor,
                draft=draft,
                notice=_label("keep_one_line", partner.default_language),
            ),
            draft=draft,
        )
    updated = replace(
        draft,
        lines=tuple(line for position, line in enumerate(draft.lines) if position != index),
        input_mode="",
    )
    return MasterChangeResult(
        reply=build_master_change_overview(partner=partner, actor=actor, draft=updated),
        draft=updated,
    )


def build_master_change_input_prompt(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
    input_mode: str,
    invalid_input: bool = False,
) -> MasterChangeResult:
    """Ask for a line's price/duration or for the client-visible comment."""

    appointment = _changeable_appointment(
        partner=partner,
        actor=actor,
        appointment_id=draft.appointment_id,
    )
    language = partner.default_language
    if input_mode == INPUT_COMMENT:
        current = (
            appointment.client_comment if draft.client_comment is None else draft.client_comment
        )
        text = _label("comment_prompt", language) % {"current": current or "-"}
    else:
        line = _line(draft, _line_index(input_mode))
        text = _label("price_prompt", language) % {
            "name": line.name,
            "price": Money(amount=line.price_amount, currency=line.currency).to_major_decimal(),
            "duration": line.duration_minutes,
        }
    if invalid_input:
        text = f"{_label('invalid_input', language)}\n\n{text}"
    updated = replace(draft, input_mode=input_mode)
    return MasterChangeResult(
        reply=BotMasterChangeReply(
            text=text,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[_overview_button(draft, language)]]
            ),
            wait_for_text=True,
        ),
        draft=updated,
    )


def apply_master_change_input(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
    text: str,
) -> MasterChangeResult:
    """Apply the master's typed price/duration or comment to the draft."""

    if draft.input_mode == INPUT_COMMENT:
        value = text.strip()
        if value == "-":
            value = ""
        if len(value) > MAX_MASTER_CHANGE_COMMENT_LENGTH:
            return build_master_change_input_prompt(
                partner=partner,
                actor=actor,
                draft=draft,
                input_mode=INPUT_COMMENT,
                invalid_input=True,
            )
        updated = replace(draft, client_comment=value, input_mode="")
    elif draft.input_mode.startswith(INPUT_LINE_PREFIX):
        index = _line_index(draft.input_mode)
        line = _line(draft, index)
        parsed = _parse_price_and_duration(text)
        if parsed is None:
            return build_master_change_input_prompt(
                partner=partner,
                actor=actor,
                draft=draft,
                input_mode=draft.input_mode,
                invalid_input=True,
            )
        price_amount, duration_minutes = parsed
        changed_line = replace(
            line,
            price_amount=line.price_amount if price_amount is None else price_amount,
            duration_minutes=(
                line.duration_minutes if duration_minutes is None else duration_minutes
            ),
        )
        updated = replace(
            draft,
            lines=tuple(
                changed_line if position == index else existing
                for position, existing in enumerate(draft.lines)
            ),
            input_mode="",
        )
    else:
        raise ValidationError({"input": "No input is expected."})
    return MasterChangeResult(
        reply=build_master_change_overview(partner=partner, actor=actor, draft=updated),
        draft=updated,
    )


def send_master_change_proposal(
    *,
    partner: Partner,
    actor: User,
    draft: MasterChangeDraft,
) -> MasterChangeResult:
    """Create the proposal; the client is notified through the normal queue."""

    appointment = _changeable_appointment(
        partner=partner,
        actor=actor,
        appointment_id=draft.appointment_id,
    )
    language = partner.default_language
    save_directly = _saves_directly(appointment)
    change_service = change_appointment_directly if save_directly else (
        create_appointment_change_proposal
    )
    try:
        change_service(
            actor=actor,
            appointment=appointment,
            start_at=appointment.start_at,
            service_items=[
                AppointmentServiceItemInput(
                    service=_service_for_line(partner, line),
                    service_name="" if line.service_id else line.name,
                    description=line.description,
                    price_amount=line.price_amount,
                    currency=line.currency,
                    duration_minutes=line.duration_minutes,
                    sort_order=index,
                )
                for index, line in enumerate(draft.lines)
            ],
            client_comment=(
                appointment.client_comment
                if draft.client_comment is None
                else draft.client_comment
            ),
        )
    except ValidationError as exc:
        notice_key = (
            "nothing_changed"
            if "Nothing was changed." in exc.messages
            else "time_taken"
            if "This time is already occupied." in exc.messages
            else "amount_too_large"
            if "The appointment total is too large." in exc.messages
            else "comment_too_long"
            if any(message.startswith("Keep this text within") for message in exc.messages)
            else ""
        )
        if not notice_key:
            raise
        return MasterChangeResult(
            reply=build_master_change_overview(
                partner=partner,
                actor=actor,
                draft=draft,
                notice=_label(notice_key, language),
            ),
            draft=draft,
        )
    return MasterChangeResult(
        reply=BotMasterChangeReply(
            text=_label("saved_directly" if save_directly else "sent", language)
            % {"client": appointment.client_profile.display_name},
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[_appointment_back_button(appointment.id, language)]]
            ),
        ),
        draft=None,
    )


def master_change_result_from_callback(
    *,
    partner: Partner,
    actor: User,
    data: str,
    draft: MasterChangeDraft | None,
) -> MasterChangeResult:
    """Dispatch one ``ac:`` callback against the stored draft."""

    parts = data.split(":")
    if len(parts) < 2 or parts[0] != MASTER_CHANGE_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})
    action = parts[1]
    if action == "s" and len(parts) == 3:
        return start_master_change(
            partner=partner,
            actor=actor,
            appointment_id=_parse_uuid(parts[2]),
        )
    if draft is None:
        raise ValidationError({"callback": "The change draft has expired."})
    if len(parts) < 3 or not draft.key or parts[2] != draft.key:
        raise StaleMasterChangeButton({"callback": "This button belongs to an older draft."})
    draft = replace(draft, input_mode="")
    # Drop the draft key so the action arguments keep their positions.
    parts = [parts[0], parts[1], *parts[3:]]
    if action == "o" and len(parts) == 2:
        return MasterChangeResult(
            reply=build_master_change_overview(partner=partner, actor=actor, draft=draft),
            draft=draft,
        )
    if action == "a" and len(parts) == 3:
        return MasterChangeResult(
            reply=build_master_change_service_list(
                partner=partner,
                actor=actor,
                draft=draft,
                page=_parse_int(parts[2], minimum=1),
            ),
            draft=draft,
        )
    if action == "+" and len(parts) == 3:
        return add_master_change_service(
            partner=partner,
            actor=actor,
            draft=draft,
            service_id=_parse_uuid(parts[2]),
        )
    if action == "l" and len(parts) == 3:
        return MasterChangeResult(
            reply=build_master_change_line(
                partner=partner,
                actor=actor,
                draft=draft,
                index=_parse_int(parts[2], minimum=0),
            ),
            draft=draft,
        )
    if action == "-" and len(parts) == 3:
        return remove_master_change_line(
            partner=partner,
            actor=actor,
            draft=draft,
            index=_parse_int(parts[2], minimum=0),
        )
    if action == "p" and len(parts) == 3:
        index = _parse_int(parts[2], minimum=0)
        _line(draft, index)
        return build_master_change_input_prompt(
            partner=partner,
            actor=actor,
            draft=draft,
            input_mode=f"{INPUT_LINE_PREFIX}{index}",
        )
    if action == "c" and len(parts) == 2:
        return build_master_change_input_prompt(
            partner=partner,
            actor=actor,
            draft=draft,
            input_mode=INPUT_COMMENT,
        )
    if action == "g" and len(parts) == 2:
        return send_master_change_proposal(partner=partner, actor=actor, draft=draft)
    raise ValidationError({"callback": "Unsupported callback."})


def master_change_stale_button_text(*, partner: Partner) -> str:
    """Short alert for a button from an older draft message."""

    return _label("stale_button", partner.default_language)


def build_master_change_action_failed_reply(*, partner: Partner) -> BotMasterChangeReply:
    """Return a business-safe reply for a stale draft or appointment."""

    return BotMasterChangeReply(text=_label("action_failed", partner.default_language))


def _changeable_appointment(*, partner: Partner, actor: User, appointment_id: UUID) -> Appointment:
    appointment = appointment_for_partner_by_id(partner=partner, appointment_id=appointment_id)
    if appointment is None or not staff_can(actor, appointment, "bookings.manage"):
        raise ValidationError({"appointment": "This appointment cannot be changed here."})
    if not (
        appointment_allows_change_proposal(appointment)
        or appointment_allows_direct_change(appointment)
    ):
        raise ValidationError({"appointment": "This appointment cannot be changed here."})
    return appointment


def _saves_directly(appointment: Appointment) -> bool:
    """A client the bot cannot reach gets the change at once, like in admin."""

    return not appointment_allows_change_proposal(appointment)


def _active_services(partner: Partner):
    return (
        Service.objects.filter(partner=partner, is_active=True, category__is_active=True)
        .select_related("category")
        .order_by("category__sort_order", "sort_order", "name")
    )


def _service_for_line(partner: Partner, line: MasterChangeLine) -> Service | None:
    if line.service_id is None:
        return None
    service = Service.objects.filter(partner=partner, id=line.service_id).first()
    if service is None:
        raise ValidationError({"service": "Service is not available."})
    return service


def _draft_total_label(appointment: Appointment, draft: MasterChangeDraft) -> str:
    currencies = {line.currency for line in draft.lines} or {appointment.currency}
    if len(currencies) != 1:
        return "-"
    total = sum(line.price_amount for line in draft.lines) + appointment.penalties_total_amount
    return _money(total, currencies.pop())


def _parse_price_and_duration(value: str) -> tuple[int | None, int | None] | None:
    match = _LINE_INPUT_PATTERN.match(value or "")
    if match is None or (match.group(1) is None and match.group(2) is None):
        return None
    price_amount = None
    if match.group(1) is not None:
        try:
            price_amount = int(Decimal(match.group(1).replace(",", ".")) * 100)
        except InvalidOperation:
            return None
        if price_amount > MAX_APPOINTMENT_AMOUNT:
            return None
    duration_minutes = None
    if match.group(2) is not None:
        duration_minutes = int(match.group(2))
        if not 1 <= duration_minutes <= MAX_SERVICE_DURATION_MINUTES:
            return None
    return price_amount, duration_minutes


def _line(draft: MasterChangeDraft, index: int) -> MasterChangeLine:
    if not 0 <= index < len(draft.lines):
        raise ValidationError({"line": "Unknown service line."})
    return draft.lines[index]


def _line_index(input_mode: str) -> int:
    if not input_mode.startswith(INPUT_LINE_PREFIX):
        raise ValidationError({"input": "Unknown input."})
    return _parse_int(input_mode.removeprefix(INPUT_LINE_PREFIX), minimum=0)


def _line_text(*, name: str, amount: int, currency: str, duration: int) -> str:
    return f"• {name} · {_money(amount, currency)} · {duration} min"


def _money(amount: int, currency: str) -> str:
    return f"{Money(amount=amount, currency=currency).to_major_decimal()} {currency}"


def _callback(draft: MasterChangeDraft, action: str, *parts: object) -> str:
    return ":".join(
        [MASTER_CHANGE_CALLBACK_PREFIX, action, draft.key, *(str(part) for part in parts)]
    )


def _parse_uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"callback": "Invalid identifier."}) from exc


def _parse_int(value: str, *, minimum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"callback": "Invalid number."}) from exc
    if number < minimum:
        raise ValidationError({"callback": "Invalid number."})
    return number


def _overview_button(draft: MasterChangeDraft, language: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=_label("back", language),
        callback_data=_callback(draft, "o"),
    )


def _appointment_back_button(appointment_id: UUID, language: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=_label("to_appointment", language),
        callback_data=f"mw:view:{appointment_id.hex}:u:1",
    )


def _label(key: str, language: str) -> str:
    common = common_label(key, language)
    if common is not None:
        return common
    labels = {
        "title": {
            "uk": "Зміни запису для %(client)s. Клієнт отримає їх у Telegram і зможе прийняти "
            "або відхилити; до відповіді запис не зміниться.",
            "ru": "Изменения записи для %(client)s. Клиент получит их в Telegram и сможет "
            "принять или отклонить; до ответа запись не изменится.",
            "en": "Booking changes for %(client)s. The client gets them in Telegram and can "
            "accept or decline; the booking stays as it is until then.",
        },
        "title_direct": {
            "uk": "Зміни запису для %(client)s. Бот не може зв'язатися з клієнтом, тому зміни "
            "збережуться одразу, без підтвердження, і потраплять у журнал дій.",
            "ru": "Изменения записи для %(client)s. Бот не может связаться с клиентом, поэтому "
            "изменения сохранятся сразу, без подтверждения, и попадут в журнал действий.",
            "en": "Booking changes for %(client)s. The bot cannot reach the client, so the "
            "changes are saved at once without confirmation and go to the activity log.",
        },
        "save_directly": {
            "uk": "Зберегти зміни",
            "ru": "Сохранить изменения",
            "en": "Save changes",
        },
        "saved_directly": {
            "uk": "Запис %(client)s змінено. Клієнта не повідомлено.",
            "ru": "Запись %(client)s изменена. Клиент не уведомлён.",
            "en": "The booking of %(client)s is changed. The client was not notified.",
        },
        "now": {"uk": "Зараз", "ru": "Сейчас", "en": "Now"},
        "proposed": {"uk": "Пропозиція", "ru": "Предложение", "en": "Proposal"},
        "total": {"uk": "Разом", "ru": "Итого", "en": "Total"},
        "comment": {"uk": "Коментар", "ru": "Комментарий", "en": "Comment"},
        "no_lines": {"uk": "немає послуг", "ru": "нет услуг", "en": "no services"},
        "minutes": {"uk": "хв", "ru": "мин", "en": "min"},
        "add_service": {
            "uk": "➕ Додати послугу",
            "ru": "➕ Добавить услугу",
            "en": "➕ Add service",
        },
        "edit_comment": {
            "uk": "💬 Змінити коментар",
            "ru": "💬 Изменить комментарий",
            "en": "💬 Change comment",
        },
        "send": {
            "uk": "Надіслати клієнту",
            "ru": "Отправить клиенту",
            "en": "Send to the client",
        },
        "to_appointment": {"uk": "До запису", "ru": "К записи", "en": "To the booking"},
        "choose_service": {
            "uk": "Оберіть послугу, щоб додати її з ціною та тривалістю з каталогу.",
            "ru": "Выберите услугу, чтобы добавить её с ценой и длительностью из каталога.",
            "en": "Choose a service to add it with its catalog price and duration.",
        },
        "no_services": {
            "uk": "Немає активних послуг у каталозі.",
            "ru": "В каталоге нет активных услуг.",
            "en": "There are no active services in the catalog.",
        },
        "edit_price": {
            "uk": "Змінити ціну або тривалість",
            "ru": "Изменить цену или длительность",
            "en": "Change price or duration",
        },
        "remove_line": {"uk": "Прибрати послугу", "ru": "Убрать услугу", "en": "Remove service"},
        "keep_one_line": {
            "uk": "У записі має залишитися хоча б одна послуга.",
            "ru": "В записи должна остаться хотя бы одна услуга.",
            "en": "The booking must keep at least one service.",
        },
        "price_prompt": {
            "uk": "%(name)s: зараз %(price)s і %(duration)s хв. Надішліть нову ціну, або ціну й "
            "тривалість у хвилинах через пробіл, наприклад: 650 або 650 90. Лише тривалість: / 90.",
            "ru": "%(name)s: сейчас %(price)s и %(duration)s мин. Отправьте новую цену или цену и "
            "длительность в минутах через пробел, например: 650 или 650 90. Только длительность: "
            "/ 90.",
            "en": "%(name)s: now %(price)s and %(duration)s min. Send a new price, or a price and "
            "duration in minutes separated by a space, for example: 650 or 650 90. Duration only: "
            "/ 90.",
        },
        "comment_prompt": {
            "uk": "Коментар, який бачить клієнт (зараз: %(current)s). Надішліть новий текст або "
            "«-», щоб прибрати коментар.",
            "ru": "Комментарий, который видит клиент (сейчас: %(current)s). Отправьте новый текст "
            "или «-», чтобы убрать комментарий.",
            "en": "Comment the client sees (now: %(current)s). Send the new text, or “-” to "
            "remove it.",
        },
        "invalid_input": {
            "uk": "Не вдалося розпізнати значення.",
            "ru": "Не удалось распознать значение.",
            "en": "The value could not be read.",
        },
        "nothing_changed": {
            "uk": "Ви ще нічого не змінили.",
            "ru": "Вы ещё ничего не изменили.",
            "en": "Nothing has been changed yet.",
        },
        "stale_button": {
            "uk": "Ця кнопка зі старого повідомлення. Користуйтеся останнім повідомленням зі "
            "змінами.",
            "ru": "Эта кнопка из старого сообщения. Пользуйтесь последним сообщением с "
            "изменениями.",
            "en": "This button is from an older message. Use the latest changes message.",
        },
        "comment_too_long": {
            "uk": "Коментар задовгий: до 1000 символів. Скоротіть його.",
            "ru": "Комментарий слишком длинный: до 1000 символов. Сократите его.",
            "en": "The comment is too long: up to 1000 characters. Please shorten it.",
        },
        "amount_too_large": {
            "uk": "Сума запису завелика. Зменшіть ціни.",
            "ru": "Сумма записи слишком большая. Уменьшите цены.",
            "en": "The booking total is too large. Lower the prices.",
        },
        "time_taken": {
            "uk": "З новою тривалістю запис перетинається з іншим підтвердженим записом.",
            "ru": "С новой длительностью запись пересекается с другой подтверждённой записью.",
            "en": "With the new duration the booking overlaps another confirmed booking.",
        },
        "sent": {
            "uk": "Пропозицію змін надіслано клієнту %(client)s. Запис зміниться, коли клієнт "
            "прийме зміни.",
            "ru": "Предложение изменений отправлено клиенту %(client)s. Запись изменится, когда "
            "клиент примет изменения.",
            "en": "The change proposal was sent to %(client)s. The booking changes once the client "
            "accepts.",
        },
        "action_failed": {
            "uk": "Цю дію вже не можна виконати: запис змінився або чернетка застаріла.",
            "ru": "Это действие уже недоступно: запись изменилась или черновик устарел.",
            "en": "This action is no longer available: the booking changed or the draft expired.",
        },
    }
    value = labels[key]
    return value.get(language, value["uk"])
