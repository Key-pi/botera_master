from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from datetime import timezone as datetime_timezone
from hashlib import sha256
from uuid import UUID

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.appointments.client_booking import (
    BOOKING_PROFILE_FIELD_PHONE,
    BookingServiceLine,
    BookingSummary,
    available_booking_dates,
    available_booking_months,
    available_booking_slots,
    booking_category_page,
    booking_horizon,
    booking_masters_for_services,
    booking_month_window,
    booking_services_page,
    build_booking_summary,
    confirm_client_booking,
    missing_booking_profile_fields,
)
from apps.bot.pagination import paginate_telegram_entities
from apps.catalog.models import Service, ServiceCategory
from apps.catalog.selectors import active_services_for_booking
from apps.clients.models import ClientProfile
from apps.partners.models import Partner
from apps.schedule.models import PartnerScheduleSettings
from apps.schedule.selectors import (
    active_booking_resources_for_partner,
    effective_schedule_settings,
    partner_has_several_masters,
)
from core.money import Money
from core.timezones import to_partner_time

from .content import common_label, system_text
from .mini_app import ENTRY_AFTER_BOOKING, client_app_row
from .services import appointment_master_line, master_line_text, render_content_template

BOOKING_CALLBACK_PREFIX = "bk"
ANY_MASTER_TOKEN = "any"
MASTER_TOKEN_LENGTH = 12
BOOKING_SUMMARY_PAGE_SIZE = 5
MAX_BOOKING_COMMENT_LENGTH = 1000
NEAREST_DATE_SOURCE = "n"


@dataclass(frozen=True, slots=True)
class BookingMasterChoice:
    """Which calendar a bot booking uses (salons, SALONS_PLAN.md).

    ``resource`` is a chosen master; ``any_master`` searches every suitable master; neither
    means the salon's first master (a solo master's only calendar).
    """

    resource: object | None = None
    any_master: bool = False

    def search(self) -> dict:
        if self.any_master:
            return {"any_master": True}
        return {"booking_resource": self.resource}


FIRST_MASTER = BookingMasterChoice()


def master_token(resource) -> str:
    """A short callback token for a master (a UUID prefix, unique within one salon)."""

    return resource.id.hex[:MASTER_TOKEN_LENGTH]


def master_choice_from_token(*, partner: Partner, token: str) -> BookingMasterChoice:
    """Resolve a callback or state token; unknown or switched-off masters are refused."""

    if not token:
        return FIRST_MASTER
    if token == ANY_MASTER_TOKEN:
        return BookingMasterChoice(any_master=True)
    if len(token) != MASTER_TOKEN_LENGTH or any(c not in "0123456789abcdef" for c in token):
        raise ValidationError({"callback": "Invalid master token."})
    matches = [
        master
        for master in active_booking_resources_for_partner(partner)
        if master.id.hex.startswith(token)
    ]
    if len(matches) != 1:
        raise ValidationError({"callback": "Unknown master."})
    return BookingMasterChoice(resource=matches[0])


def salon_booking_flow(partner: Partner) -> str:
    """``""`` for a salon with one working master, else its booking order."""

    if not partner_has_several_masters(partner):
        return ""
    return effective_schedule_settings(partner).booking_flow


def build_booking_masters_reply(
    *,
    partner: Partner,
    language: str,
    selected_service_ids: Iterable[UUID | str] = (),
    master_first: bool = False,
    back_callback: str = "",
) -> BotBookingReply:
    """Choose a master (salons): with totals after the services, or first of all."""

    settings = effective_schedule_settings(partner)
    rows: list[list[InlineKeyboardButton]] = []
    if master_first:
        options = [(master, "") for master in active_booking_resources_for_partner(partner)]
    else:
        currency = _summary_currency(partner, selected_service_ids)
        options = [
            (
                option.booking_resource,
                f" · {_money_label(option.service_total_amount, currency)}",
            )
            for option in booking_masters_for_services(
                partner=partner, selected_service_ids=selected_service_ids
            )
        ]
    if settings.offer_any_master and len(options) > 1:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("any_master", language),
                    callback_data=_callback("master", ANY_MASTER_TOKEN),
                )
            ]
        )
    rows.extend(
        [
            [
                InlineKeyboardButton(
                    text=f"{master.name}{detail}"[:64],
                    callback_data=_callback("master", master_token(master)),
                )
            ]
            for master, detail in options
        ]
    )
    if not back_callback:
        back_callback = "pf:main" if master_first else _callback("sum", 1)
    rows.append([_back_button(back_callback, language)])
    lines = [
        f"• {master.name}" + (f" — {master.description}" if master.description else "")
        for master, _ in options
    ]
    text = _label("choose_master", language)
    if not options:
        text = _label("no_master", language)
    elif any(master.description for master, _ in options):
        text = f"{text}\n\n" + "\n".join(lines)
    return BotBookingReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def build_booking_start_reply(*, partner: Partner, language: str) -> BotBookingReply:
    """The first booking screen: masters in a master-first salon, else categories."""

    if salon_booking_flow(partner) == PartnerScheduleSettings.BookingFlow.MASTER_FIRST:
        return build_booking_masters_reply(partner=partner, language=language, master_first=True)
    return build_booking_categories_reply(partner=partner, language=language)


def _with_master_line(
    reply: BotBookingReply, *, partner: Partner, master: BookingMasterChoice, language: str
) -> BotBookingReply:
    """Put the chosen master above a step's text and offer changing them (salons)."""

    if master.any_master:
        line = master_line_text(
            partner=partner, master_name=_label("any_master_short", language), language=language
        )
    else:
        line = _master_line(partner, master.resource, language)
    if not line:
        return reply
    rows = list(reply.reply_markup.inline_keyboard) if reply.reply_markup else []
    change = [
        InlineKeyboardButton(
            text=_label("change_master", language),
            callback_data=_callback("masters", 1),
        )
    ]
    rows.insert(max(len(rows) - 1, 0), change)
    return BotBookingReply(
        text=f"{line}\n\n{reply.text}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def _slot_master_parts(master: BookingMasterChoice) -> list[str]:
    """The concrete master travels in callbacks after a slot is picked (salons)."""

    return [master_token(master.resource)] if master.resource is not None else []


def master_does_services(
    *, partner: Partner, master: BookingMasterChoice, selected_service_ids
) -> bool:
    """Whether the chosen master (or any master) performs every selected service."""

    options = booking_masters_for_services(
        partner=partner, selected_service_ids=selected_service_ids
    )
    if master.any_master:
        return bool(options)
    if master.resource is None:
        return True
    return any(option.booking_resource.id == master.resource.id for option in options)


def slot_master_from_token(
    *, partner: Partner, token: str | None, chosen: BookingMasterChoice
) -> BookingMasterChoice:
    """The concrete master of a picked slot: from its callback, else the chosen one."""

    if token is not None:
        master = master_choice_from_token(partner=partner, token=token)
        if master.resource is None:
            raise ValidationError({"callback": "A slot needs a concrete master."})
        return master
    if chosen.any_master:
        raise ValidationError({"callback": "A slot needs a concrete master."})
    return chosen


def _summary_currency(partner: Partner, selected_service_ids) -> str:
    summary = build_booking_summary(partner=partner, selected_service_ids=selected_service_ids)
    return summary.currency


def _master_line(partner: Partner, resource, language: str) -> str:
    """``Майстер: Анна`` in a salon; nothing for a solo master."""

    return appointment_master_line(partner=partner, booking_resource=resource, language=language)


@dataclass(frozen=True, slots=True)
class BotBookingReply:
    """Text and inline keyboard ready for a bot booking adapter response."""

    text: str
    reply_markup: InlineKeyboardMarkup | None = None


@dataclass(frozen=True, slots=True)
class BookingSelectionChange:
    """Validated ephemeral selection update for the Telegram adapter."""

    selected_service_ids: tuple[UUID, ...]
    category_id: UUID


def build_booking_categories_reply(
    *,
    partner: Partner,
    language: str,
    page: int = 1,
    selected_service_ids: Iterable[UUID | str] = (),
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render the first booking screen with active service categories."""

    selected_ids = _coerce_service_ids(selected_service_ids)
    category_page = booking_category_page(
        partner=partner, page=page, booking_resource=master.resource
    )
    if not category_page.items:
        return _reply(
            partner=partner,
            key="booking.no_categories",
            language=language,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=_empty_catalog_rows(language=language),
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=category.name,
                callback_data=_callback("svc", category.id.hex, 1),
            )
        ]
        for category in category_page.items
    ]
    rows.extend(_pagination_rows("cat", category_page.page, category_page))
    rows.extend(
        _selection_control_rows(
            selected_count=len(selected_ids),
            language=language,
            done_callback=_callback("sum", 1),
            clear_callback=_callback("clearcat", category_page.page),
        )
    )
    reply = _reply(
        partner=partner,
        key="booking.category_select",
        language=language,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    return _with_master_line(reply, partner=partner, master=master, language=language)


def build_booking_services_reply(
    *,
    partner: Partner,
    category_id: UUID,
    language: str,
    page: int = 1,
    selected_service_ids: Iterable[UUID | str] = (),
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render services for one trusted partner category."""

    selected_ids = _coerce_service_ids(selected_service_ids)
    selected_id_set = set(selected_ids)
    category = _category_for_partner(partner=partner, category_id=category_id)
    services_page = booking_services_page(
        partner=partner,
        booking_resource=master.resource,
        category=category,
        page=page,
    )
    if not services_page.items:
        return _reply(
            partner=partner,
            key="booking.no_services",
            language=language,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [_back_button(_callback("cat", 1), language)],
                    *_empty_catalog_rows(language=language),
                ],
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_service_button_label(
                    service,
                    language,
                    selected=service.id in selected_id_set,
                ),
                callback_data=_callback("toggle", service.id.hex, services_page.page),
            )
        ]
        for service in services_page.items
    ]
    rows.extend(_pagination_rows("svc", services_page.page, services_page, category.id.hex))
    rows.extend(
        _selection_control_rows(
            selected_count=len(selected_ids),
            language=language,
            done_callback=_callback("sum", 1),
            clear_callback=_callback("clear", category.id.hex, services_page.page),
        )
    )
    rows.append([_back_button(_callback("cat", 1), language)])
    return _reply(
        partner=partner,
        key="booking.service_select",
        language=language,
        context={"category_name": category.name},
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_booking_summary_reply(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    language: str,
    page: int = 1,
    selection_changed: bool = False,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render a paginated multi-service summary before date selection."""

    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=selected_service_ids,
        booking_resource=master.resource,
    )
    service_page = paginate_telegram_entities(
        summary.service_lines,
        page=page,
        per_page=BOOKING_SUMMARY_PAGE_SIZE,
    )
    rows = [
        [
            InlineKeyboardButton(
                text=f"{_label('remove', language)}: {line.name}",
                callback_data=_callback("remove", line.service_id.hex, service_page.page),
            )
        ]
        for line in service_page.items
    ]
    rows.extend(_pagination_rows("sum", service_page.page, service_page))
    rows.extend(
        [
            [
                InlineKeyboardButton(
                    text=_label("choose_date", language),
                    callback_data=_callback("dates", 1),
                )
            ],
            [
                InlineKeyboardButton(
                    text=_label("clear", language),
                    callback_data=_callback("clearcat", 1),
                )
            ],
            [_back_button(_callback("restart", 1), language)],
        ]
    )
    reply = _reply(
        partner=partner,
        key="booking.summary",
        language=language,
        context=_summary_context(
            summary=summary,
            language=language,
            visible_lines=service_page.items,
            page_indicator=(service_page.indicator if service_page.total_pages > 1 else ""),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    reply = _with_master_line(reply, partner=partner, master=master, language=language)
    if not selection_changed:
        return reply
    notice = _render(partner=partner, key="booking.selection_changed", language=language)
    return BotBookingReply(
        text=f"{notice}\n\n{reply.text}",
        reply_markup=reply.reply_markup,
    )


def build_booking_dates_reply(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    language: str,
    page: int = 1,
    now: datetime | None = None,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render local dates with slots for the selected service set."""

    current_time = now or timezone.now()
    horizon = booking_horizon(partner=partner, now=current_time)
    dates_page = available_booking_dates(
        partner=partner,
        **master.search(),
        selected_service_ids=selected_service_ids,
        start_date=horizon.start_date,
        days=horizon.days,
        page=page,
        now=current_time,
    )
    if not dates_page.items:
        return _reply(
            partner=partner,
            key="booking.no_dates",
            language=language,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=_no_dates_rows(language=language),
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_date_button_label(option.local_date, option.slot_count, language),
                callback_data=_callback(
                    "slots",
                    option.local_date.strftime("%Y%m%d"),
                    1,
                    NEAREST_DATE_SOURCE,
                ),
            )
        ]
        for option in dates_page.items
    ]
    rows.extend(_pagination_rows("dates", dates_page.page, dates_page))
    rows.append(
        [
            InlineKeyboardButton(
                text=_label("choose_month", language),
                callback_data=_callback("months", 1),
            )
        ]
    )
    rows.append([_back_button(_callback("sum", 1), language)])
    reply = _reply(
        partner=partner,
        key="booking.date_select",
        language=language,
        context={"booking_horizon_days": str(horizon.days)},
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    return _with_master_line(reply, partner=partner, master=master, language=language)


def build_booking_months_reply(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    language: str,
    page: int = 1,
    now: datetime | None = None,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render months that contain available dates inside the booking horizon."""

    current_time = now or timezone.now()
    horizon = booking_horizon(partner=partner, now=current_time)
    months_page = available_booking_months(
        partner=partner,
        **master.search(),
        selected_service_ids=selected_service_ids,
        start_date=horizon.start_date,
        days=horizon.days,
        page=page,
        now=current_time,
    )
    if not months_page.items:
        return _reply(
            partner=partner,
            key="booking.no_dates",
            language=language,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=_no_dates_rows(language=language),
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_month_button_label(
                    option.month_start,
                    option.available_date_count,
                    language,
                ),
                callback_data=_callback("month", _month_token(option.month_start), 1),
            )
        ]
        for option in months_page.items
    ]
    rows.extend(_pagination_rows("months", months_page.page, months_page))
    rows.append([_back_button(_callback("dates", 1), language)])
    return _reply(
        partner=partner,
        key="booking.month_select",
        language=language,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_booking_month_dates_reply(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    month_start: date,
    language: str,
    page: int = 1,
    now: datetime | None = None,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render available dates within one selected local calendar month."""

    current_time = now or timezone.now()
    window = booking_month_window(partner=partner, month_start=month_start, now=current_time)
    dates_page = available_booking_dates(
        partner=partner,
        **master.search(),
        selected_service_ids=selected_service_ids,
        start_date=window.start_date,
        days=window.days,
        page=page,
        now=current_time,
    )
    month_token = _month_token(month_start)
    if not dates_page.items:
        return _reply(
            partner=partner,
            key="booking.no_dates",
            language=language,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [_back_button(_callback("months", 1), language)],
                    *_no_dates_rows(language=language),
                ]
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_date_button_label(option.local_date, option.slot_count, language),
                callback_data=_callback(
                    "slots",
                    option.local_date.strftime("%Y%m%d"),
                    1,
                    month_token,
                ),
            )
        ]
        for option in dates_page.items
    ]
    rows.extend(_pagination_rows("month", dates_page.page, dates_page, month_token))
    rows.append([_back_button(_callback("months", 1), language)])
    return _reply(
        partner=partner,
        key="booking.date_select",
        language=language,
        context={"booking_horizon_days": str(booking_horizon(partner=partner).days)},
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_booking_slots_reply(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    local_date: date,
    language: str,
    page: int = 1,
    date_source: str = NEAREST_DATE_SOURCE,
    now: datetime | None = None,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render slots for one selected local date."""

    validate_date_source_token(date_source=date_source, local_date=local_date)
    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=selected_service_ids,
        booking_resource=master.resource,
    )
    slots_page = available_booking_slots(
        partner=partner,
        selected_service_ids=selected_service_ids,
        local_date=local_date,
        **master.search(),
        page=page,
        now=now,
    )
    if not slots_page.items:
        return _reply(
            partner=partner,
            key="error.no_slots",
            language=language,
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [_back_button(_date_list_callback(date_source), language)],
                    [
                        InlineKeyboardButton(
                            text=_label("change_services", language),
                            callback_data=_callback("restart", 1),
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text=_label("contact_master", language),
                            callback_data="pf:contact",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text=_label("main_menu", language),
                            callback_data="pf:main",
                        )
                    ],
                ]
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_slot_button_label(
                    slot.start_at,
                    partner.timezone,
                    slot.is_near_fit,
                    language,
                )
                + (f" · {slot.booking_resource.name}" if master.any_master else ""),
                callback_data=_callback(
                    "final",
                    _timestamp_token(slot.start_at),
                    date_source,
                    *(
                        [master_token(slot.booking_resource)]
                        if master.any_master or master.resource is not None
                        else []
                    ),
                ),
            )
        ]
        for slot in slots_page.items
    ]
    rows.extend(
        _pagination_rows(
            "slots",
            slots_page.page,
            slots_page,
            # The dispatcher reads bk:slots:<date>:<page>:<source>.
            page_callback=lambda number: _callback(
                "slots", local_date.strftime("%Y%m%d"), number, date_source
            ),
        )
    )
    rows.append([_back_button(_date_list_callback(date_source), language)])
    return _reply(
        partner=partner,
        key="booking.time_select",
        language=language,
        context={
            "date": local_date.isoformat(),
            "services": _services_label(summary.service_lines),
            "duration": _duration_label(summary.duration_minutes, language),
        },
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_booking_final_confirm_reply(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    start_at: datetime,
    language: str,
    date_source: str = NEAREST_DATE_SOURCE,
    client_comment: str = "",
    now: datetime | None = None,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Render final confirmation for a selected slot after fresh slot validation."""

    local_date = to_partner_time(start_at, partner.timezone).date()
    validate_date_source_token(date_source=date_source, local_date=local_date)
    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=selected_service_ids,
        booking_resource=master.resource,
    )
    selected_slot = _find_slot_for_final_confirm(
        partner=partner,
        selected_service_ids=selected_service_ids,
        local_date=local_date,
        start_at=start_at,
        now=now,
        master=master,
    )
    if selected_slot is None:
        return build_booking_slot_taken_reply(
            partner=partner,
            start_at=start_at,
            language=language,
            date_source=date_source,
        )

    cleaned_comment = normalize_booking_comment(client_comment)
    text = _render(
        partner=partner,
        key="booking.final_confirm",
        language=language,
        context=_summary_context(summary=summary, language=language)
        | _datetime_context(partner=partner, start_at=start_at)
        | {"comment": _booking_comment_line(cleaned_comment, language)},
    )
    master_line = _master_line(partner, master.resource, language)
    if master_line:
        text = f"{master_line}\n\n{text}"
    if selected_slot.is_near_fit:
        settings = _schedule_settings(partner)
        near_fit_notice = _render(
            partner=partner,
            key="booking.near_fit_notice",
            language=language,
            context={"tolerance_minutes": str(settings.near_fit_tolerance_minutes)},
        )
        text = f"{text}\n\n{near_fit_notice}"

    rows = [
        [
            InlineKeyboardButton(
                text=_label("confirm", language),
                callback_data=_callback(
                    "create",
                    _timestamp_token(start_at),
                    date_source,
                    *_slot_master_parts(master),
                ),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("change_comment" if cleaned_comment else "add_comment", language),
                callback_data=_callback(
                    "comment",
                    _timestamp_token(start_at),
                    date_source,
                    *_slot_master_parts(master),
                ),
            )
        ],
    ]
    if cleaned_comment:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("remove_comment", language),
                    callback_data=_callback(
                        "uncomment",
                        _timestamp_token(start_at),
                        date_source,
                        *_slot_master_parts(master),
                    ),
                )
            ]
        )
    rows.append(
        [
            _back_button(
                _callback(
                    "slots",
                    local_date.strftime("%Y%m%d"),
                    1,
                    date_source,
                ),
                language,
            )
        ]
    )
    return BotBookingReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def build_booking_comment_prompt_reply(
    *,
    partner: Partner,
    start_at: datetime,
    language: str,
    date_source: str,
    client_comment: str = "",
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Ask for an optional booking comment while preserving the chosen slot."""

    local_date = to_partner_time(start_at, partner.timezone).date()
    validate_date_source_token(date_source=date_source, local_date=local_date)
    cleaned_comment = normalize_booking_comment(client_comment)
    rows: list[list[InlineKeyboardButton]] = []
    if cleaned_comment:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("remove_comment", language),
                    callback_data=_callback(
                        "uncomment",
                        _timestamp_token(start_at),
                        date_source,
                        *_slot_master_parts(master),
                    ),
                )
            ]
        )
    rows.append(
        [
            _back_button(
                _callback(
                    "final", _timestamp_token(start_at), date_source, *_slot_master_parts(master)
                ),
                language,
            )
        ]
    )
    return _reply(
        partner=partner,
        key="booking.comment_prompt",
        language=language,
        context={"max_length": str(MAX_BOOKING_COMMENT_LENGTH)},
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_booking_required_phone_reply(
    *,
    partner: Partner,
    start_at: datetime,
    language: str,
    date_source: str,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Ask for a missing partner-required phone before creating the booking."""

    local_date = to_partner_time(start_at, partner.timezone).date()
    validate_date_source_token(date_source=date_source, local_date=local_date)
    return _reply(
        partner=partner,
        key="profile.missing_fields_prompt",
        language=language,
        context={"missing_fields": _label("phone_number", language)},
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _back_button(
                        _callback(
                            "final",
                            _timestamp_token(start_at),
                            date_source,
                            *_slot_master_parts(master),
                        ),
                        language,
                    )
                ]
            ]
        ),
    )


def build_booking_slot_taken_reply(
    *,
    partner: Partner,
    start_at: datetime,
    language: str,
    date_source: str,
) -> BotBookingReply:
    """Return a stale-slot error with navigation back to the originating date list."""

    local_date = to_partner_time(start_at, partner.timezone).date()
    validate_date_source_token(date_source=date_source, local_date=local_date)
    return _reply(
        partner=partner,
        key="error.slot_taken",
        language=language,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _back_button(
                        _callback(
                            "slots",
                            local_date.strftime("%Y%m%d"),
                            1,
                            date_source,
                        ),
                        language,
                    )
                ]
            ]
        ),
    )


def confirm_booking_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    selected_service_ids: Iterable[UUID | str],
    start_at: datetime,
    language: str,
    client_comment: str = "",
    now: datetime | None = None,
    master: BookingMasterChoice = FIRST_MASTER,
) -> BotBookingReply:
    """Create a booking from Telegram final confirmation and render result text."""

    result = confirm_client_booking(
        partner=partner,
        client_profile=client_profile,
        selected_service_ids=selected_service_ids,
        start_at=start_at,
        booking_resource=master.resource,
        client_comment=normalize_booking_comment(client_comment),
        now=now,
    )
    key = (
        "booking.requested_created"
        if result.requires_master_confirmation
        else "booking.confirmed_created"
    )
    appointment = result.appointment
    reply = _reply(
        partner=partner,
        key=key,
        language=language,
        context={
            "partner_name": partner.name,
            "services": _appointment_services_label(appointment),
        }
        | _datetime_context(partner=partner, start_at=appointment.start_at),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=_booking_created_rows(
                partner=partner,
                appointment_id=appointment.id,
                is_requested=result.requires_master_confirmation,
                language=language,
            ),
        ),
    )
    master_line = _master_line(partner, appointment.booking_resource, language)
    if not master_line:
        return reply
    return BotBookingReply(text=f"{reply.text}\n\n{master_line}", reply_markup=reply.reply_markup)


def booking_requires_phone(*, partner: Partner, client_profile: ClientProfile) -> bool:
    """Return whether this client is missing the partner-required booking phone."""

    return BOOKING_PROFILE_FIELD_PHONE in missing_booking_profile_fields(
        partner=partner,
        client_profile=client_profile,
    )


def normalize_booking_comment(value: str) -> str:
    """Normalize one optional bot comment and keep final messages Telegram-safe."""

    if not isinstance(value, str):
        raise ValidationError({"client_comment": "Booking comment must be text."})
    cleaned = value.strip()
    if len(cleaned) > MAX_BOOKING_COMMENT_LENGTH:
        raise ValidationError(
            {
                "client_comment": (
                    f"Booking comment must be {MAX_BOOKING_COMMENT_LENGTH} characters or shorter."
                )
            }
        )
    return cleaned


def parse_uuid_token(value: str) -> UUID:
    """Parse compact UUID callback token."""

    try:
        return UUID(hex=value)
    except ValueError as exc:
        raise ValidationError({"callback": "Invalid callback identifier."}) from exc


def parse_date_token(value: str) -> date:
    """Parse compact local date callback token."""

    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError as exc:
        raise ValidationError({"callback": "Invalid callback date."}) from exc


def parse_month_token(value: str) -> date:
    """Parse a compact local calendar month callback token."""

    try:
        return datetime.strptime(value, "%Y%m").date().replace(day=1)
    except ValueError as exc:
        raise ValidationError({"callback": "Invalid callback month."}) from exc


def parse_timestamp_token(value: str) -> datetime:
    """Parse UTC timestamp callback token."""

    try:
        return datetime.fromtimestamp(int(value), tz=datetime_timezone.utc)
    except (TypeError, ValueError, OSError) as exc:
        raise ValidationError({"callback": "Invalid callback time."}) from exc


def parse_page_token(value: str) -> int:
    """Parse a positive callback page number."""

    try:
        return max(1, int(value))
    except (TypeError, ValueError) as exc:
        raise ValidationError({"callback": "Invalid callback page."}) from exc


def toggle_booking_service_selection(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    service_id: UUID,
) -> BookingSelectionChange:
    """Toggle one active partner service in an ephemeral booking selection."""

    service = _active_service_for_partner(partner=partner, service_id=service_id)
    selected_ids = list(_coerce_service_ids(selected_service_ids))
    if service.id in selected_ids:
        selected_ids.remove(service.id)
    else:
        selected_ids.append(service.id)
    return BookingSelectionChange(
        selected_service_ids=tuple(selected_ids),
        category_id=service.category_id,
    )


def remove_booking_service_selection(
    *,
    selected_service_ids: Iterable[UUID | str],
    service_id: UUID,
) -> tuple[UUID, ...]:
    """Remove one selected service without trusting a callback-only identifier."""

    selected_ids = list(_coerce_service_ids(selected_service_ids))
    if service_id not in selected_ids:
        raise ValidationError({"service": "Service is not part of this booking selection."})
    selected_ids.remove(service_id)
    return tuple(selected_ids)


def booking_selection_signature(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
) -> str:
    """Fingerprint the client-visible service values reviewed in the summary."""

    summary = build_booking_summary(
        partner=partner,
        selected_service_ids=selected_service_ids,
    )
    values = sorted(
        (
            line.service_id.hex,
            line.name,
            line.description,
            str(line.price_amount),
            line.currency,
            str(line.duration_minutes),
        )
        for line in summary.service_lines
    )
    serialized = "\x1f".join("\x1e".join(value) for value in values)
    return sha256(serialized.encode("utf-8")).hexdigest()


def _reply(
    *,
    partner: Partner,
    key: str,
    language: str,
    context: dict | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> BotBookingReply:
    return BotBookingReply(
        text=_render(partner=partner, key=key, language=language, context=context),
        reply_markup=reply_markup,
    )


def _render(
    *,
    partner: Partner,
    key: str,
    language: str,
    context: dict | None = None,
) -> str:
    return render_content_template(
        partner=partner,
        key=key,
        language=language,
        context=context or {},
    ).body


def _callback(*parts: object) -> str:
    return ":".join([BOOKING_CALLBACK_PREFIX, *(str(part) for part in parts)])


def _pagination_rows(
    action: str, current_page: int, page, *extra_parts: object, page_callback=None
):
    if not page.has_previous and not page.has_next:
        return []
    if page_callback is None:

        def page_callback(number: int) -> str:
            return _callback(action, *extra_parts, number)

    row: list[InlineKeyboardButton] = []
    if page.has_previous:
        row.append(
            InlineKeyboardButton(
                text=system_text("common.previous", "uk"),
                callback_data=page_callback(current_page - 1),
            )
        )
    row.append(
        InlineKeyboardButton(
            text=page.indicator,
            callback_data=_callback("noop"),
        )
    )
    if page.has_next:
        row.append(
            InlineKeyboardButton(
                text=system_text("common.next", "uk"),
                callback_data=page_callback(current_page + 1),
            )
        )
    return [row]


def _selection_control_rows(
    *,
    selected_count: int,
    language: str,
    done_callback: str,
    clear_callback: str,
) -> list[list[InlineKeyboardButton]]:
    if selected_count <= 0:
        return []
    return [
        [
            InlineKeyboardButton(
                text=f"{_label('done', language)} ({selected_count})",
                callback_data=done_callback,
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("clear", language),
                callback_data=clear_callback,
            )
        ],
    ]


def _no_dates_rows(*, language: str) -> list[list[InlineKeyboardButton]]:
    return [
        [
            InlineKeyboardButton(
                text=_label("change_services", language),
                callback_data=_callback("restart", 1),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("contact_master", language),
                callback_data="pf:contact",
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("main_menu", language),
                callback_data="pf:main",
            )
        ],
    ]


def _empty_catalog_rows(*, language: str) -> list[list[InlineKeyboardButton]]:
    return [
        [
            InlineKeyboardButton(
                text=_label("contact_master", language),
                callback_data="pf:contact",
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("main_menu", language),
                callback_data="pf:main",
            )
        ],
    ]


def _booking_created_rows(
    *,
    partner: Partner,
    appointment_id: UUID,
    is_requested: bool,
    language: str,
) -> list[list[InlineKeyboardButton]]:
    # The new booking in the Mini App, when the partner switched it on for clients.
    rows: list[list[InlineKeyboardButton]] = client_app_row(
        partner=partner,
        language=language,
        route=f"a_{appointment_id.hex}",
        entry=ENTRY_AFTER_BOOKING,
    )
    if is_requested:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("cancel_request", language),
                    callback_data=(
                        f"pf:cancel:{appointment_id.hex}:future:1"
                    ),
                )
            ]
        )
    rows.extend(
        [
            [
                InlineKeyboardButton(
                    text=_label("open_appointment", language),
                    callback_data=(
                        f"pf:details:{appointment_id.hex}:future:1"
                    ),
                )
            ],
            [
                InlineKeyboardButton(
                    text=_label("main_menu", language),
                    callback_data="pf:main",
                )
            ],
        ]
    )
    return rows


def _back_button(callback_data: str, language: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=_label("back", language), callback_data=callback_data)


def _category_for_partner(*, partner: Partner, category_id: UUID) -> ServiceCategory:
    try:
        return ServiceCategory.objects.get(partner=partner, id=category_id)
    except ServiceCategory.DoesNotExist as exc:
        raise ValidationError({"category": "Category is not available."}) from exc


def _active_service_for_partner(*, partner: Partner, service_id: UUID) -> Service:
    try:
        return active_services_for_booking(partner).select_related("category").get(id=service_id)
    except Service.DoesNotExist as exc:
        raise ValidationError({"service": "Service is not available."}) from exc


def _schedule_settings(partner: Partner) -> PartnerScheduleSettings:
    settings = effective_schedule_settings(partner)
    return settings


def _find_slot_for_final_confirm(
    *,
    partner: Partner,
    selected_service_ids: Iterable[UUID | str],
    local_date: date,
    start_at: datetime,
    now: datetime | None,
    master: BookingMasterChoice = FIRST_MASTER,
):
    page_number = 1
    while True:
        slot_page = available_booking_slots(
            partner=partner,
            selected_service_ids=selected_service_ids,
            local_date=local_date,
            **master.search(),
            page=page_number,
            now=now,
        )
        for slot in slot_page.items:
            if slot.start_at == start_at:
                return slot
        if not slot_page.has_next:
            return None
        page_number += 1


def _summary_context(
    *,
    summary: BookingSummary,
    language: str,
    visible_lines: Iterable[BookingServiceLine] | None = None,
    page_indicator: str = "",
) -> dict[str, str]:
    services = _services_label(visible_lines or summary.service_lines)
    if page_indicator:
        services = f"{services}\n{page_indicator}"
    return {
        "services": services,
        "duration": _duration_label(summary.duration_minutes, language),
        "service_total": _money_label(summary.service_total_amount, summary.currency),
        "currency": summary.currency,
    }


def _datetime_context(*, partner: Partner, start_at: datetime) -> dict[str, str]:
    partner_time = to_partner_time(start_at, partner.timezone)
    return {
        "date": partner_time.date().isoformat(),
        "time": partner_time.strftime("%H:%M"),
    }


def _services_label(lines: Iterable[BookingServiceLine]) -> str:
    return "\n".join(line.name for line in lines)


def _appointment_services_label(appointment) -> str:
    return ", ".join(item.service_name_snapshot for item in appointment.service_items.all())


def _service_button_label(service, language: str, *, selected: bool) -> str:
    marker = "✓" if selected else "○"
    return (
        f"{marker} {service.name} · "
        f"{_duration_label(service.duration_minutes, language)} · "
        f"{_money_label(service.price_amount, service.currency)} {service.currency}"
    )


def _date_button_label(local_date: date, slot_count: int, language: str) -> str:
    return f"{local_date.isoformat()} · {slot_count} {_label('slots', language)}"


def _month_button_label(month_start: date, date_count: int, language: str) -> str:
    return (
        f"{_month_name(month_start.month, language)} {month_start.year} · "
        f"{date_count} {_available_dates_label(date_count, language)}"
    )


def _slot_button_label(
    start_at: datetime,
    timezone_name: str,
    is_near_fit: bool,
    language: str,
) -> str:
    partner_time = to_partner_time(start_at, timezone_name)
    label = partner_time.strftime("%H:%M")
    if is_near_fit:
        label = f"{label} · {_label('needs_confirmation', language)}"
    return label


def _duration_label(minutes: int, language: str) -> str:
    unit = _label("minutes", language)
    return f"{minutes} {unit}"


def _money_label(amount: int, currency: str) -> str:
    return str(Money(amount=amount, currency=currency).to_major_decimal())


def _timestamp_token(value: datetime) -> int:
    return int(value.astimezone(datetime_timezone.utc).timestamp())


def _month_token(value: date) -> str:
    return value.strftime("%Y%m")


def validate_date_source_token(*, date_source: str, local_date: date) -> None:
    """Validate a callback return target without trusting callback state."""

    if date_source == NEAREST_DATE_SOURCE:
        return
    if parse_month_token(date_source) != local_date.replace(day=1):
        raise ValidationError({"callback": "Date does not belong to the selected month."})


def _date_list_callback(date_source: str) -> str:
    if date_source == NEAREST_DATE_SOURCE:
        return _callback("dates", 1)
    parse_month_token(date_source)
    return _callback("month", date_source, 1)


def _coerce_service_ids(values: Iterable[UUID | str]) -> tuple[UUID, ...]:
    service_ids: list[UUID] = []
    seen: set[UUID] = set()
    for value in values:
        try:
            service_id = value if isinstance(value, UUID) else UUID(str(value))
        except (TypeError, ValueError) as exc:
            raise ValidationError({"services": "Invalid service selection."}) from exc
        if service_id not in seen:
            service_ids.append(service_id)
            seen.add(service_id)
    return tuple(service_ids)


def _label(key: str, language: str) -> str:
    common = common_label(key, language)
    if common is not None:
        return common
    labels = {
        "choose_date": {"uk": "Обрати дату", "ru": "Выбрать дату", "en": "Choose date"},
        "choose_master": {
            "uk": "Оберіть майстра",
            "ru": "Выберите мастера",
            "en": "Choose a master",
        },
        "any_master": {
            "uk": "Будь-який вільний майстер",
            "ru": "Любой свободный мастер",
            "en": "Any free master",
        },
        "no_master": {
            "uk": "Немає майстра, який робить усі обрані послуги разом. Оберіть менше послуг.",
            "ru": "Нет мастера, который делает все выбранные услуги вместе. Выберите меньше услуг.",
            "en": "No master does all the chosen services together. Choose fewer services.",
        },
        "any_master_short": {
            "uk": "будь-який вільний",
            "ru": "любой свободный",
            "en": "any free master",
        },
        "change_master": {
            "uk": "Змінити майстра",
            "ru": "Сменить мастера",
            "en": "Change master",
        },
        "choose_month": {
            "uk": "Обрати місяць",
            "ru": "Выбрать месяц",
            "en": "Choose month",
        },
        "change_services": {
            "uk": "Змінити послуги",
            "ru": "Изменить услуги",
            "en": "Change services",
        },
        "add_comment": {
            "uk": "Додати коментар",
            "ru": "Добавить комментарий",
            "en": "Add comment",
        },
        "change_comment": {
            "uk": "Змінити коментар",
            "ru": "Изменить комментарий",
            "en": "Change comment",
        },
        "main_menu": {
            "uk": "Головне меню",
            "ru": "Главное меню",
            "en": "Main menu",
        },
        "open_appointment": {
            "uk": "Відкрити запис",
            "ru": "Открыть запись",
            "en": "Open appointment",
        },
        "cancel_request": {
            "uk": "Скасувати заявку",
            "ru": "Отменить заявку",
            "en": "Cancel request",
        },
        "remove": {"uk": "Прибрати", "ru": "Убрать", "en": "Remove"},
        "remove_comment": {
            "uk": "Прибрати коментар",
            "ru": "Убрать комментарий",
            "en": "Remove comment",
        },
        "phone_number": {
            "uk": "номер телефону одним текстовим повідомленням",
            "ru": "номер телефона одним текстовым сообщением",
            "en": "your phone number as one text message",
        },
        "slots": {"uk": "слотів", "ru": "слотов", "en": "slots"},
        "minutes": {"uk": "хв", "ru": "мин", "en": "min"},
        "needs_confirmation": {
            "uk": "потрібне підтвердження",
            "ru": "нужно подтверждение",
            "en": "needs confirmation",
        },
    }
    translations = labels[key]
    return translations.get(language, translations["uk"])


def _booking_comment_line(comment: str, language: str) -> str:
    if not comment:
        return ""
    labels = {"uk": "Коментар", "ru": "Комментарий", "en": "Comment"}
    return f"\n{labels.get(language, labels['uk'])}: {comment}"


def _available_dates_label(count: int, language: str) -> str:
    if language == "en":
        return "available date" if count == 1 else "available dates"

    last_digit = count % 10
    last_two_digits = count % 100
    if language == "ru":
        if last_digit == 1 and last_two_digits != 11:
            return "доступная дата"
        if 2 <= last_digit <= 4 and not 12 <= last_two_digits <= 14:
            return "доступные даты"
        return "доступных дат"

    if last_digit == 1 and last_two_digits != 11:
        return "доступна дата"
    if 2 <= last_digit <= 4 and not 12 <= last_two_digits <= 14:
        return "доступні дати"
    return "доступних дат"


def _month_name(month: int, language: str) -> str:
    names = {
        "uk": (
            "Січень",
            "Лютий",
            "Березень",
            "Квітень",
            "Травень",
            "Червень",
            "Липень",
            "Серпень",
            "Вересень",
            "Жовтень",
            "Листопад",
            "Грудень",
        ),
        "ru": (
            "Январь",
            "Февраль",
            "Март",
            "Апрель",
            "Май",
            "Июнь",
            "Июль",
            "Август",
            "Сентябрь",
            "Октябрь",
            "Ноябрь",
            "Декабрь",
        ),
        "en": (
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ),
    }
    language_names = names.get(language, names["uk"])
    return language_names[month - 1]
