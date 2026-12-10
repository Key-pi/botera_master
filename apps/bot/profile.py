from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from datetime import timezone as datetime_timezone
from uuid import UUID

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.appointments.client_booking import (
    available_client_requested_alternative_dates,
    available_client_requested_alternative_slots,
    available_client_reschedule_dates,
    available_client_reschedule_slots,
    client_appointment_history_page,
    client_future_appointments_page,
    client_profile_overview,
    reschedule_client_appointment,
    select_client_requested_alternative_time,
)
from apps.appointments.models import Appointment, AppointmentProposal, AppointmentProposalOption
from apps.appointments.proposals import (
    accept_appointment_proposal_option,
    decline_appointment_proposal,
)
from apps.appointments.services import (
    cancel_appointment_by_client,
    client_cancellation_policy,
)
from apps.clients.models import ClientProfile
from apps.clients.services import (
    SUPPORTED_CLIENT_LANGUAGES,
    clear_client_profile_phone_from_telegram,
    set_marketing_opt_out,
    update_client_profile_extra_text_from_telegram,
    update_client_profile_language,
    update_client_profile_name_from_telegram,
    update_client_profile_phone_from_telegram,
)
from apps.finance.models import Penalty
from apps.finance.selectors import outstanding_penalties_for_client
from apps.messaging.services import create_client_message_to_master
from apps.partners.models import Partner
from apps.schedule.models import PartnerScheduleSettings
from core.money import Money
from core.timezones import to_partner_time

from .appointment_display import appointment_service_details, telegram_safe_appointment_text
from .content import common_label, system_text
from .pagination import paginate_telegram_entities
from .services import render_content_template

PROFILE_CALLBACK_PREFIX = "pf"
RESCHEDULE_SEARCH_DAYS = 30
CLIENT_PENALTIES_PAGE_SIZE = 5
PROFILE_EDIT_FIELD_NAME = "name"
PROFILE_EDIT_FIELD_PHONE = "phone"
PROFILE_EDIT_FIELD_EXTRA = "extra"
PROFILE_EDIT_FIELDS = (
    PROFILE_EDIT_FIELD_NAME,
    PROFILE_EDIT_FIELD_PHONE,
    PROFILE_EDIT_FIELD_EXTRA,
)


@dataclass(frozen=True, slots=True)
class BotProfileReply:
    """Text and inline keyboard ready for a bot profile adapter response."""

    text: str
    reply_markup: InlineKeyboardMarkup | None = None


def build_client_start_reply(*, text: str, language: str) -> BotProfileReply:
    """Attach the existing client navigation to the rendered welcome text."""

    return BotProfileReply(
        text=text,
        reply_markup=_profile_main_markup(language=language),
    )


def build_profile_main_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render the client's personal-area landing screen."""

    overview = client_profile_overview(client_profile=client_profile, now=now)
    language = client_profile.language
    text = _render(
        partner=partner,
        key="profile.main",
        language=language,
        context={
            "client_name": client_profile.display_name,
            "phone": client_profile.phone or _label("not_set", language),
            "language": _language_label(language),
            "visit_count": str(overview.visit_count),
            "extra_text": client_profile.extra_client_text,
        },
    )
    return BotProfileReply(
        text=text,
        reply_markup=_profile_main_markup(language=language),
    )


def _profile_main_markup(*, language: str) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=_label("book", language),
                callback_data="bk:cat:1",
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("my_appointments", language),
                callback_data=_callback("future", 1),
            ),
            InlineKeyboardButton(
                text=_label("history", language),
                callback_data=_callback("history", 1),
            ),
        ],
        [
            InlineKeyboardButton(
                text=_label("edit_profile", language),
                callback_data=_callback("edit"),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("contact_master", language),
                callback_data=_callback("contact"),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("marketing", language),
                callback_data=_callback("marketing"),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("penalties", language),
                callback_data=_callback("penalties", 1),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("language", language),
                callback_data=_callback("lang"),
            )
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_profile_edit_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
) -> BotProfileReply:
    """Render client-editable profile fields without exposing master notes."""

    language = client_profile.language
    return BotProfileReply(
        text=_render(
            partner=partner,
            key="profile.edit_data",
            language=language,
            context={
                "name": client_profile.name or _label("not_set", language),
                "phone": client_profile.phone or _label("not_set", language),
                "extra_text": client_profile.extra_client_text
                or _label("not_set", language),
            },
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=_label("profile_name", language),
                        callback_data=_callback("edit", PROFILE_EDIT_FIELD_NAME),
                    ),
                    InlineKeyboardButton(
                        text=_label("phone", language),
                        callback_data=_callback("edit", PROFILE_EDIT_FIELD_PHONE),
                    ),
                ],
                [
                    InlineKeyboardButton(
                        text=_label("extra_text", language),
                        callback_data=_callback("edit", PROFILE_EDIT_FIELD_EXTRA),
                    )
                ],
                [_back_button(_callback("main"), language)],
            ],
        ),
    )


def build_profile_edit_prompt_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    field: str,
    invalid_value: bool = False,
) -> BotProfileReply:
    """Prompt for one whitelisted client-editable profile field."""

    _validate_profile_edit_field(field)
    language = client_profile.language
    field_name = _profile_edit_field_label(field, language)
    current_value = _profile_edit_current_value(client_profile, field)
    text = _render(
        partner=partner,
        key="profile.edit_prompt",
        language=language,
        context={
            "field_name": field_name,
            "current_value": current_value or _label("not_set", language),
        },
    )
    if invalid_value:
        invalid = _render(
            partner=partner,
            key="profile.edit_invalid",
            language=language,
            context={"field_name": field_name},
        )
        text = f"{invalid}\n\n{text}"

    rows: list[list[InlineKeyboardButton]] = []
    if current_value:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("clear_field", language),
                    callback_data=_callback("editclear", field),
                )
            ]
        )
    rows.append([_back_button(_callback("edit"), language)])
    return BotProfileReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def update_profile_field_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    field: str,
    value: str,
) -> BotProfileReply:
    """Persist one client-owned profile field and return the refreshed edit screen."""

    _validate_profile_edit_field(field)
    if not (value or "").strip():
        raise ValidationError({field: "Use the clear action to remove this value."})
    updated_profile = _update_profile_field(
        client_profile=client_profile,
        field=field,
        value=value,
    )
    return _profile_updated_reply(partner=partner, client_profile=updated_profile)


def clear_profile_field_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    field: str,
) -> BotProfileReply:
    """Clear one optional client-owned profile field through an explicit action."""

    _validate_profile_edit_field(field)
    updated_profile = _update_profile_field(
        client_profile=client_profile,
        field=field,
        value="",
    )
    return _profile_updated_reply(partner=partner, client_profile=updated_profile)


def build_contact_master_prompt_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    invalid_message: bool = False,
) -> BotProfileReply:
    """Prompt the client for one free-text message to the partner."""

    language = client_profile.language
    prompt = _render(
        partner=partner,
        key="profile.contact_master_prompt",
        language=language,
        context={"partner_name": partner.name},
    )
    if invalid_message:
        error = _render(
            partner=partner,
            key="profile.contact_master_invalid",
            language=language,
        )
        prompt = f"{error}\n\n{prompt}"
    return BotProfileReply(
        text=prompt,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[_back_button(_callback("main"), language)]],
        ),
    )


def send_client_message_to_master_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    text: str,
) -> BotProfileReply:
    """Queue a client message and return the personal-area confirmation."""

    create_client_message_to_master(
        partner=partner,
        client_profile=client_profile,
        text=text,
    )
    language = client_profile.language
    confirmation = _render(
        partner=partner,
        key="profile.contact_master_sent",
        language=language,
    )
    main = build_profile_main_reply(partner=partner, client_profile=client_profile)
    return BotProfileReply(
        text=f"{confirmation}\n\n{main.text}",
        reply_markup=main.reply_markup,
    )


def build_profile_language_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
) -> BotProfileReply:
    """Render language choices for the partner-scoped client profile."""

    language = client_profile.language
    rows = [
        [
            InlineKeyboardButton(
                text=_language_label(choice),
                callback_data=_callback("langset", choice),
            )
        ]
        for choice in ("uk", "ru", "en")
        if choice in SUPPORTED_CLIENT_LANGUAGES
    ]
    rows.append([_back_button(_callback("main"), language)])
    return BotProfileReply(
        text=_render(partner=partner, key="start.choose_language", language=language),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def set_profile_language_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    language: str,
) -> BotProfileReply:
    """Update profile language and render a localized confirmation."""

    updated_profile = update_client_profile_language(
        client_profile=client_profile,
        language=language,
    )
    text = _render(
        partner=partner,
        key="profile.language_updated",
        language=updated_profile.language,
        context={"language": _language_label(updated_profile.language)},
    )
    main = build_profile_main_reply(partner=partner, client_profile=updated_profile)
    return BotProfileReply(text=f"{text}\n\n{main.text}", reply_markup=main.reply_markup)


def build_marketing_preferences_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
) -> BotProfileReply:
    """Render the partner-scoped marketing subscription state."""

    language = client_profile.language
    if client_profile.marketing_opt_out:
        status = _label("marketing_unsubscribed_status", language)
        action_label = _label("marketing_subscribe", language)
        action_value = "0"
    else:
        status = _label("marketing_subscribed_status", language)
        action_label = _label("marketing_unsubscribe", language)
        action_value = "1"

    return BotProfileReply(
        text=_render(
            partner=partner,
            key="profile.marketing_preferences",
            language=language,
            context={"marketing_status": status},
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=action_label,
                        callback_data=_callback("marketing", action_value),
                    )
                ],
                [_back_button(_callback("main"), language)],
            ],
        ),
    )


def set_marketing_preference_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    opt_out: bool,
) -> BotProfileReply:
    """Update marketing consent without changing service-message delivery."""

    updated_profile = set_marketing_opt_out(
        client_profile=client_profile,
        opt_out=opt_out,
    )
    confirmation = _render(
        partner=partner,
        key=(
            "profile.marketing_unsubscribed"
            if updated_profile.marketing_opt_out
            else "profile.marketing_subscribed"
        ),
        language=updated_profile.language,
    )
    preferences = build_marketing_preferences_reply(
        partner=partner,
        client_profile=updated_profile,
    )
    return BotProfileReply(
        text=f"{confirmation}\n\n{preferences.text}",
        reply_markup=preferences.reply_markup,
    )


def build_profile_penalties_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    page: int = 1,
) -> BotProfileReply:
    """Render outstanding client debt separately from appointment history."""

    language = client_profile.language
    penalties = tuple(outstanding_penalties_for_client(client_profile))
    if not penalties:
        return _reply_with_back(
            partner=partner,
            key="profile.penalties_empty",
            language=language,
        )

    penalty_page = paginate_telegram_entities(
        penalties,
        page=page,
        per_page=CLIENT_PENALTIES_PAGE_SIZE,
    )
    total_penalties, currency = _penalty_total_context(penalties)
    rows = _pagination_rows("penalties", penalty_page.page, penalty_page)
    rows.extend(
        [
            [
                InlineKeyboardButton(
                    text=_label("contact_master", language),
                    callback_data=_callback("contact"),
                )
            ],
            [_back_button(_callback("main"), language)],
        ]
    )
    return BotProfileReply(
        text=_render(
            partner=partner,
            key="profile.penalties_list",
            language=language,
            context={
                "penalties": "\n".join(
                    _penalty_list_line(penalty, language=language) for penalty in penalty_page.items
                ),
                "total_penalties": total_penalties,
                "currency": currency,
            },
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_future_appointments_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render future requested/confirmed appointments with Telegram-safe pagination."""

    language = client_profile.language
    appointment_page = client_future_appointments_page(
        client_profile=client_profile,
        page=page,
        now=now or timezone.now(),
    )
    if not appointment_page.items:
        return _reply_with_back(
            partner=partner,
            key="profile.future_appointments_empty",
            language=language,
        )
    return _appointment_list_reply(
        partner=partner,
        language=language,
        key="profile.future_appointments_list",
        action="future",
        appointment_page=appointment_page,
    )


def build_appointment_history_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    page: int = 1,
) -> BotProfileReply:
    """Render newest-to-oldest appointment history for the client."""

    language = client_profile.language
    appointment_page = client_appointment_history_page(
        client_profile=client_profile,
        page=page,
    )
    if not appointment_page.items:
        return _reply_with_back(
            partner=partner,
            key="profile.history_empty",
            language=language,
        )
    return _appointment_list_reply(
        partner=partner,
        language=language,
        key="profile.history_list",
        action="history",
        appointment_page=appointment_page,
    )


def build_appointment_details_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
    return_action: str = "history",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render full details for one client-owned appointment."""

    appointment = _appointment_for_client(
        partner=partner,
        client_profile=client_profile,
        appointment_id=appointment_id,
    )

    language = client_profile.language
    text = _render(
        partner=partner,
        key="profile.appointment_details",
        language=language,
        context=_appointment_details_context(
            partner=partner,
            appointment=appointment,
            language=language,
        ),
    )
    text = telegram_safe_appointment_text(text)
    rows = []
    pending_proposal = _pending_proposal_for_appointment(
        appointment=appointment,
        now=now or timezone.now(),
    )
    if pending_proposal is not None:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label(
                        "review_changes"
                        if pending_proposal.type == AppointmentProposal.Type.APPOINTMENT_CHANGE
                        else "review_proposal",
                        language,
                    ),
                    callback_data=_callback(
                        "proposal",
                        pending_proposal.id.hex,
                        return_action,
                        return_page,
                    ),
                )
            ]
        )
    if appointment.status in {
        Appointment.Status.REQUESTED,
        Appointment.Status.CONFIRMED,
    } and appointment.start_at > (now or timezone.now()):
        if appointment.status == Appointment.Status.CONFIRMED:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=_label("reschedule_appointment", language),
                        callback_data=_callback(
                            "rsd",
                            appointment.id.hex,
                            return_page,
                            1,
                        ),
                    )
                ]
            )
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("cancel_appointment", language),
                    callback_data=_callback(
                        "cancel",
                        appointment.id.hex,
                        return_action,
                        return_page,
                    ),
                )
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("contact_master", language),
                    callback_data=_callback("contact"),
                )
            ]
        )
    rows.append([_back_button(_callback(return_action, return_page), language)])
    return BotProfileReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def build_reschedule_dates_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
    return_page: int = 1,
    page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render available local dates for a client-initiated reschedule."""

    appointment = _appointment_for_client(
        partner=partner,
        client_profile=client_profile,
        appointment_id=appointment_id,
    )
    current_time = now or timezone.now()
    settings, _created = PartnerScheduleSettings.objects.get_or_create(partner=partner)
    start_date = to_partner_time(current_time, partner.timezone).date()
    dates_page = available_client_reschedule_dates(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        start_date=start_date,
        days=min(settings.booking_horizon_days, RESCHEDULE_SEARCH_DAYS),
        page=page,
        now=current_time,
    )
    language = client_profile.language
    back_callback = _callback("details", appointment.id.hex, "future", return_page)
    if not dates_page.items:
        return BotProfileReply(
            text=_render(partner=partner, key="booking.no_dates", language=language),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[_back_button(back_callback, language)]]
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_reschedule_date_label(option.local_date, option.slot_count, language),
                callback_data=_callback(
                    "rss",
                    appointment.id.hex,
                    option.local_date.strftime("%Y%m%d"),
                    return_page,
                    1,
                ),
            )
        ]
        for option in dates_page.items
    ]
    rows.extend(
        _reschedule_pagination_rows(
            action="rsd",
            appointment=appointment,
            return_page=return_page,
            page=dates_page,
        )
    )
    rows.append([_back_button(back_callback, language)])
    return BotProfileReply(
        text=_render(
            partner=partner,
            key="appointment.reschedule_start",
            language=language,
            context=_appointment_action_context(partner=partner, appointment=appointment),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_reschedule_slots_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
    local_date: date,
    return_page: int = 1,
    page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render concrete slots for a client-initiated reschedule."""

    appointment = _appointment_for_client(
        partner=partner,
        client_profile=client_profile,
        appointment_id=appointment_id,
    )
    slots_page = available_client_reschedule_slots(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        local_date=local_date,
        page=page,
        now=now,
    )
    language = client_profile.language
    dates_callback = _callback("rsd", appointment.id.hex, return_page, 1)
    if not slots_page.items:
        return BotProfileReply(
            text=_render(partner=partner, key="error.no_slots", language=language),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[_back_button(dates_callback, language)]]
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_reschedule_slot_label(
                    start_at=slot.start_at,
                    timezone_name=partner.timezone,
                    is_near_fit=slot.is_near_fit,
                    language=language,
                ),
                callback_data=_callback(
                    "rsf",
                    appointment.id.hex,
                    _timestamp_token(slot.start_at),
                    return_page,
                ),
            )
        ]
        for slot in slots_page.items
    ]
    rows.extend(
        _reschedule_pagination_rows(
            action="rss",
            appointment=appointment,
            return_page=return_page,
            page=slots_page,
            local_date=local_date,
        )
    )
    rows.append([_back_button(dates_callback, language)])
    return BotProfileReply(
        text=_render(
            partner=partner,
            key="appointment.reschedule_start",
            language=language,
            context=_appointment_action_context(partner=partner, appointment=appointment),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_reschedule_final_confirm_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
    start_at: datetime,
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Freshly validate one slot and ask the client for final confirmation."""

    appointment = _appointment_for_client(
        partner=partner,
        client_profile=client_profile,
        appointment_id=appointment_id,
    )
    slot = _find_client_reschedule_slot(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        start_at=start_at,
        now=now,
    )
    local_date = to_partner_time(start_at, partner.timezone).date()
    if slot is None:
        return BotProfileReply(
            text=_render(
                partner=partner,
                key="error.slot_taken",
                language=client_profile.language,
            ),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        _back_button(
                            _callback(
                                "rss",
                                appointment.id.hex,
                                local_date.strftime("%Y%m%d"),
                                return_page,
                                1,
                            ),
                            client_profile.language,
                        )
                    ]
                ]
            ),
        )

    language = client_profile.language
    text = _render(
        partner=partner,
        key="appointment.reschedule_requested",
        language=language,
        context=_reschedule_context(
            partner=partner,
            appointment=appointment,
            old_start_at=appointment.start_at,
            new_start_at=start_at,
        ),
    )
    if slot.is_near_fit:
        settings, _created = PartnerScheduleSettings.objects.get_or_create(partner=partner)
        notice = _render(
            partner=partner,
            key="booking.near_fit_notice",
            language=language,
            context={"tolerance_minutes": str(settings.near_fit_tolerance_minutes)},
        )
        text = f"{text}\n\n{notice}"
    rows = [
        [
            InlineKeyboardButton(
                text=_label("confirm_reschedule", language),
                callback_data=_callback(
                    "rsg",
                    appointment.id.hex,
                    _timestamp_token(start_at),
                    return_page,
                ),
            )
        ],
        [
            _back_button(
                _callback(
                    "rss",
                    appointment.id.hex,
                    local_date.strftime("%Y%m%d"),
                    return_page,
                    1,
                ),
                language,
            )
        ],
    ]
    return BotProfileReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def confirm_reschedule_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
    start_at: datetime,
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Persist a client reschedule through the concurrency-safe owner service."""

    appointment = _appointment_for_client(
        partner=partner,
        client_profile=client_profile,
        appointment_id=appointment_id,
    )
    result = reschedule_client_appointment(
        partner=partner,
        client_profile=client_profile,
        appointment=appointment,
        start_at=start_at,
        now=now,
    )
    key = (
        "appointment.reschedule_requested"
        if result.requires_master_confirmation
        else "appointment.reschedule_auto_confirmed"
    )
    text = _render(
        partner=partner,
        key=key,
        language=client_profile.language,
        context=_reschedule_context(
            partner=partner,
            appointment=result.appointment,
            old_start_at=result.previous_start_at,
            new_start_at=start_at,
        ),
    )
    return BotProfileReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _back_button(
                        _callback("details", appointment.id.hex, "future", return_page),
                        client_profile.language,
                    )
                ]
            ]
        ),
    )


def build_appointment_proposal_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal_id: UUID,
    return_action: str = "future",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render one live proposal and its selectable options."""

    proposal = _proposal_for_client(
        partner=partner,
        client_profile=client_profile,
        proposal_id=proposal_id,
        now=now or timezone.now(),
    )
    options = tuple(proposal.options.order_by("sort_order", "id"))
    if not options:
        raise ValidationError({"proposal": "Proposal has no options."})

    language = client_profile.language
    if proposal.type == AppointmentProposal.Type.APPOINTMENT_CHANGE:
        return _appointment_change_proposal_reply(
            partner=partner,
            proposal=proposal,
            option=options[0],
            language=language,
            return_action=return_action,
            return_page=return_page,
        )
    first_start = _proposal_option_start(proposal=proposal, option=options[0])
    first_local = to_partner_time(first_start, partner.timezone)
    expiry_local = to_partner_time(proposal.expires_at, partner.timezone)
    text = _render(
        partner=partner,
        key="appointment.reschedule_proposed",
        language=language,
        context={
            "partner_name": partner.name,
            "date": first_local.date().isoformat(),
            "time": first_local.strftime("%H:%M"),
            "services": _appointment_services_label(proposal.appointment),
            "proposal_expires_at": expiry_local.strftime("%Y-%m-%d %H:%M"),
        },
    )
    option_lines = "\n".join(
        f"{index}. {_proposal_option_label(partner=partner, proposal=proposal, option=option)}"
        for index, option in enumerate(options, start=1)
    )
    text = f"{text}\n\n{option_lines}"
    if proposal.message.strip():
        text = f"{text}\n\n{_label('master_message', language)}: {proposal.message.strip()}"

    rows = [
        [
            InlineKeyboardButton(
                text=f"{index}. {_label('accept_time', language)}",
                callback_data=_callback(
                    "proposalgo",
                    option.id,
                    return_action,
                    return_page,
                ),
            )
        ]
        for index, option in enumerate(options, start=1)
    ]
    if proposal.type == AppointmentProposal.Type.REQUESTED_ALTERNATIVES:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_label("choose_another_time", language),
                    callback_data=_callback(
                        "pad",
                        proposal.id.hex,
                        _return_action_token(return_action),
                        return_page,
                        1,
                    ),
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text=_label("decline_proposal", language),
                callback_data=_callback(
                    "proposalno",
                    proposal.id.hex,
                    return_action,
                    return_page,
                ),
            )
        ]
    )
    rows.append(
        [
            _back_button(
                _callback(
                    "details",
                    proposal.appointment_id.hex,
                    return_action,
                    return_page,
                ),
                language,
            )
        ]
    )
    return BotProfileReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def _appointment_change_proposal_reply(
    *,
    partner: Partner,
    proposal: AppointmentProposal,
    option: AppointmentProposalOption,
    language: str,
    return_action: str,
    return_page: int,
) -> BotProfileReply:
    """Show the booking as it would be after the change, next to how it is now."""

    appointment = proposal.appointment
    new_start = to_partner_time(
        _proposal_option_start(proposal=proposal, option=option),
        partner.timezone,
    )
    option_items = list(option.service_items.all())
    new_services = (
        ", ".join(item.service_name_snapshot for item in option_items)
        if option_items
        else _appointment_services_label(appointment)
    )
    expiry_local = to_partner_time(proposal.expires_at, partner.timezone)
    text = _render(
        partner=partner,
        key="appointment.change_proposed",
        language=language,
        context={
            "partner_name": partner.name,
            "date": new_start.date().isoformat(),
            "time": new_start.strftime("%H:%M"),
            "services": new_services,
            "total": _money_with_currency(option.total_amount, option.currency),
            "proposal_expires_at": expiry_local.strftime("%Y-%m-%d %H:%M"),
        },
    )
    current_start = to_partner_time(appointment.start_at, partner.timezone)
    lines = [
        text,
        "",
        (
            f"{_label('current_booking', language)}: "
            f"{current_start.strftime('%Y-%m-%d %H:%M')}, "
            f"{_appointment_services_label(appointment)}, "
            f"{_money_with_currency(appointment.total_amount, appointment.currency)}"
        ),
    ]
    if option.changes_client_comment:
        lines.append(
            f"{_label('new_comment', language)}: {option.client_comment}"
            if option.client_comment
            else _label("comment_removed", language)
        )
    if proposal.message.strip():
        lines.append(f"{_label('master_message', language)}: {proposal.message.strip()}")
    rows = [
        [
            InlineKeyboardButton(
                text=_label("accept_changes", language),
                callback_data=_callback("proposalgo", option.id, return_action, return_page),
            )
        ],
        [
            InlineKeyboardButton(
                text=_label("decline_changes", language),
                callback_data=_callback(
                    "proposalno",
                    proposal.id.hex,
                    return_action,
                    return_page,
                ),
            )
        ],
        [
            _back_button(
                _callback("details", appointment.id.hex, return_action, return_page),
                language,
            )
        ],
    ]
    return BotProfileReply(
        text="\n".join(lines),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def _money_with_currency(amount: int, currency: str) -> str:
    return f"{Money(amount=amount, currency=currency).to_major_decimal()} {currency}"


def build_requested_alternative_dates_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal_id: UUID,
    return_action: str = "future",
    return_page: int = 1,
    page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render dates for a client's own choice after offered times do not fit."""

    current_time = now or timezone.now()
    proposal = _proposal_for_client(
        partner=partner,
        client_profile=client_profile,
        proposal_id=proposal_id,
        now=current_time,
    )
    settings, _created = PartnerScheduleSettings.objects.get_or_create(partner=partner)
    start_date = to_partner_time(current_time, partner.timezone).date()
    dates_page = available_client_requested_alternative_dates(
        partner=partner,
        client_profile=client_profile,
        proposal=proposal,
        start_date=start_date,
        days=settings.booking_horizon_days,
        page=page,
        now=current_time,
    )
    language = client_profile.language
    back_callback = _callback(
        "proposal",
        proposal.id.hex,
        return_action,
        return_page,
    )
    if not dates_page.items:
        return BotProfileReply(
            text=_render(partner=partner, key="booking.no_dates", language=language),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[_back_button(back_callback, language)]]
            ),
        )

    return_token = _return_action_token(return_action)
    rows = [
        [
            InlineKeyboardButton(
                text=_reschedule_date_label(option.local_date, option.slot_count, language),
                callback_data=_callback(
                    "pas",
                    proposal.id.hex,
                    option.local_date.strftime("%Y%m%d"),
                    return_token,
                    return_page,
                    1,
                ),
            )
        ]
        for option in dates_page.items
    ]
    rows.extend(
        _requested_alternative_pagination_rows(
            action="pad",
            proposal=proposal,
            return_action=return_action,
            return_page=return_page,
            page=dates_page,
        )
    )
    rows.append([_back_button(back_callback, language)])
    return BotProfileReply(
        text=_render(
            partner=partner,
            key="appointment.reschedule_start",
            language=language,
            context=_appointment_action_context(
                partner=partner,
                appointment=proposal.appointment,
            ),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_requested_alternative_slots_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal_id: UUID,
    local_date: date,
    return_action: str = "future",
    return_page: int = 1,
    page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render slots for a client's own replacement request time."""

    proposal = _proposal_for_client(
        partner=partner,
        client_profile=client_profile,
        proposal_id=proposal_id,
        now=now or timezone.now(),
    )
    slots_page = available_client_requested_alternative_slots(
        partner=partner,
        client_profile=client_profile,
        proposal=proposal,
        local_date=local_date,
        page=page,
        now=now,
    )
    language = client_profile.language
    return_token = _return_action_token(return_action)
    dates_callback = _callback(
        "pad",
        proposal.id.hex,
        return_token,
        return_page,
        1,
    )
    if not slots_page.items:
        return BotProfileReply(
            text=_render(partner=partner, key="error.no_slots", language=language),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[[_back_button(dates_callback, language)]]
            ),
        )

    rows = [
        [
            InlineKeyboardButton(
                text=_reschedule_slot_label(
                    start_at=slot.start_at,
                    timezone_name=partner.timezone,
                    is_near_fit=slot.is_near_fit,
                    language=language,
                ),
                callback_data=_callback(
                    "paf",
                    proposal.id.hex,
                    _timestamp_token(slot.start_at),
                    return_token,
                    return_page,
                ),
            )
        ]
        for slot in slots_page.items
    ]
    rows.extend(
        _requested_alternative_pagination_rows(
            action="pas",
            proposal=proposal,
            return_action=return_action,
            return_page=return_page,
            page=slots_page,
            local_date=local_date,
        )
    )
    rows.append([_back_button(dates_callback, language)])
    return BotProfileReply(
        text=_render(
            partner=partner,
            key="appointment.reschedule_start",
            language=language,
            context=_appointment_action_context(
                partner=partner,
                appointment=proposal.appointment,
            ),
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def build_requested_alternative_final_confirm_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal_id: UUID,
    start_at: datetime,
    return_action: str = "future",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Freshly validate the client's own slot and ask for final confirmation."""

    proposal = _proposal_for_client(
        partner=partner,
        client_profile=client_profile,
        proposal_id=proposal_id,
        now=now or timezone.now(),
    )
    slot = _find_client_requested_alternative_slot(
        partner=partner,
        client_profile=client_profile,
        proposal=proposal,
        start_at=start_at,
        now=now,
    )
    language = client_profile.language
    return_token = _return_action_token(return_action)
    local_date = to_partner_time(start_at, partner.timezone).date()
    if slot is None:
        return BotProfileReply(
            text=_render(
                partner=partner,
                key="error.slot_taken",
                language=language,
            ),
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        _back_button(
                            _callback(
                                "pas",
                                proposal.id.hex,
                                local_date.strftime("%Y%m%d"),
                                return_token,
                                return_page,
                                1,
                            ),
                            language,
                        )
                    ]
                ]
            ),
        )

    text = _render(
        partner=partner,
        key="appointment.reschedule_requested",
        language=language,
        context=_reschedule_context(
            partner=partner,
            appointment=proposal.appointment,
            old_start_at=proposal.appointment.start_at,
            new_start_at=start_at,
        ),
    )
    if slot.is_near_fit:
        settings, _created = PartnerScheduleSettings.objects.get_or_create(partner=partner)
        notice = _render(
            partner=partner,
            key="booking.near_fit_notice",
            language=language,
            context={"tolerance_minutes": str(settings.near_fit_tolerance_minutes)},
        )
        text = f"{text}\n\n{notice}"

    rows = [
        [
            InlineKeyboardButton(
                text=_label("confirm_reschedule", language),
                callback_data=_callback(
                    "pag",
                    proposal.id.hex,
                    _timestamp_token(start_at),
                    return_token,
                    return_page,
                ),
            )
        ],
        [
            _back_button(
                _callback(
                    "pas",
                    proposal.id.hex,
                    local_date.strftime("%Y%m%d"),
                    return_token,
                    return_page,
                    1,
                ),
                language,
            )
        ],
    ]
    return BotProfileReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def confirm_requested_alternative_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal_id: UUID,
    start_at: datetime,
    return_action: str = "future",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Persist the client's own requested time through the owner service."""

    proposal = _proposal_for_client(
        partner=partner,
        client_profile=client_profile,
        proposal_id=proposal_id,
        now=now or timezone.now(),
    )
    result = select_client_requested_alternative_time(
        partner=partner,
        client_profile=client_profile,
        proposal=proposal,
        start_at=start_at,
        now=now,
    )
    key = (
        "appointment.reschedule_requested"
        if result.requires_master_confirmation
        else "appointment.reschedule_auto_confirmed"
    )
    language = client_profile.language
    return BotProfileReply(
        text=_render(
            partner=partner,
            key=key,
            language=language,
            context=_reschedule_context(
                partner=partner,
                appointment=result.appointment,
                old_start_at=result.previous_start_at,
                new_start_at=result.appointment.start_at,
            ),
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _back_button(
                        _callback(
                            "details",
                            result.appointment.id.hex,
                            return_action,
                            return_page,
                        ),
                        language,
                    )
                ]
            ]
        ),
    )


def accept_appointment_proposal_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    option_id: int,
    return_action: str = "future",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Accept one client-owned option through the concurrency-safe owner service."""

    option = _proposal_option_for_client(
        partner=partner,
        client_profile=client_profile,
        option_id=option_id,
    )
    appointment = accept_appointment_proposal_option(
        client_profile=client_profile,
        option=option,
        now=now,
    )
    language = client_profile.language
    partner_time = to_partner_time(appointment.start_at, partner.timezone)
    if option.proposal.type == AppointmentProposal.Type.APPOINTMENT_CHANGE:
        text = _render(
            partner=partner,
            key="appointment.change_proposal_accepted",
            language=language,
            context={
                "date": partner_time.date().isoformat(),
                "time": partner_time.strftime("%H:%M"),
                "services": _appointment_services_label(appointment),
                "total": _money_with_currency(appointment.total_amount, appointment.currency),
            },
        )
    else:
        text = _render(
            partner=partner,
            key="appointment.reschedule_proposal_accepted",
            language=language,
            context={
                "new_date": partner_time.date().isoformat(),
                "new_time": partner_time.strftime("%H:%M"),
                "services": _appointment_services_label(appointment),
            },
        )
    return BotProfileReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _back_button(
                        _callback(
                            "details",
                            appointment.id.hex,
                            return_action,
                            return_page,
                        ),
                        language,
                    )
                ]
            ]
        ),
    )


def decline_appointment_proposal_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal_id: UUID,
    return_action: str = "future",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Decline one live client-owned proposal without changing the appointment."""

    proposal = _proposal_for_client(
        partner=partner,
        client_profile=client_profile,
        proposal_id=proposal_id,
        now=now or timezone.now(),
    )
    declined = decline_appointment_proposal(
        client_profile=client_profile,
        proposal=proposal,
        now=now,
    )
    language = client_profile.language
    partner_time = to_partner_time(declined.appointment.start_at, partner.timezone)
    text = _render(
        partner=partner,
        key=(
            "appointment.change_proposal_declined"
            if declined.type == AppointmentProposal.Type.APPOINTMENT_CHANGE
            else "appointment.reschedule_proposal_declined"
        ),
        language=language,
        context={
            "date": partner_time.date().isoformat(),
            "time": partner_time.strftime("%H:%M"),
            "services": _appointment_services_label(declined.appointment),
        },
    )
    return BotProfileReply(
        text=text,
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _back_button(
                        _callback(
                            "details",
                            declined.appointment_id.hex,
                            return_action,
                            return_page,
                        ),
                        language,
                    )
                ]
            ]
        ),
    )


def build_cancel_appointment_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
    return_action: str = "future",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Render a fresh cancellation confirmation or policy block."""

    appointment = _appointment_for_client(
        partner=partner,
        client_profile=client_profile,
        appointment_id=appointment_id,
    )
    current_time = now or timezone.now()
    policy = client_cancellation_policy(
        client_profile=client_profile,
        appointment=appointment,
        now=current_time,
    )
    language = client_profile.language
    back_callback = _callback("details", appointment.id.hex, return_action, return_page)
    if not policy.allowed:
        if policy.reason_code == "late_cancellation_blocked":
            return BotProfileReply(
                text=_render(
                    partner=partner,
                    key="appointment.late_cancel_blocked",
                    language=language,
                ),
                reply_markup=InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text=_label("contact_master", language),
                                callback_data=_callback("contact"),
                            )
                        ],
                        [_back_button(back_callback, language)],
                    ],
                ),
            )
        raise ValidationError({"appointment": "This appointment cannot be cancelled."})

    text = _render(
        partner=partner,
        key="appointment.cancel_confirm_prompt",
        language=language,
        context=_appointment_action_context(partner=partner, appointment=appointment),
    )
    penalty_acknowledged = "0"
    if policy.requires_penalty_confirmation:
        warning = _render(
            partner=partner,
            key="appointment.late_cancel_penalty_warning",
            language=language,
            context={
                "penalty_amount": _money_label(policy.penalty_amount),
                "currency": policy.currency,
                "deadline_hours": str(policy.deadline_hours),
            },
        )
        text = f"{text}\n\n{warning}"
        penalty_acknowledged = "1"

    rows = [
        [
            InlineKeyboardButton(
                text=_label("confirm_cancel", language),
                callback_data=_callback(
                    "cancelgo",
                    appointment.id.hex,
                    return_action,
                    return_page,
                    penalty_acknowledged,
                ),
            )
        ],
        [_back_button(back_callback, language)],
    ]
    return BotProfileReply(text=text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


def confirm_cancel_appointment_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
    accept_late_penalty: bool,
    return_action: str = "future",
    return_page: int = 1,
    now: datetime | None = None,
) -> BotProfileReply:
    """Persist a cancellation after rechecking policy at confirmation time."""

    appointment = _appointment_for_client(
        partner=partner,
        client_profile=client_profile,
        appointment_id=appointment_id,
    )
    current_time = now or timezone.now()
    policy = client_cancellation_policy(
        client_profile=client_profile,
        appointment=appointment,
        now=current_time,
    )
    if not policy.allowed or (policy.requires_penalty_confirmation and not accept_late_penalty):
        return build_cancel_appointment_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=appointment.id,
            return_action=return_action,
            return_page=return_page,
            now=current_time,
        )

    result = cancel_appointment_by_client(
        client_profile=client_profile,
        appointment=appointment,
        accept_late_penalty=accept_late_penalty,
        now=current_time,
    )
    language = client_profile.language
    if result.penalty is not None:
        key = "appointment.late_cancelled_with_penalty"
        context = {
            "penalty_amount": _money_label(result.penalty.amount),
            "currency": result.penalty.currency,
        }
    elif appointment.status == Appointment.Status.REQUESTED:
        key = "booking.request_cancelled_by_client"
        context = _appointment_action_context(partner=partner, appointment=appointment)
    else:
        key = "appointment.cancelled_by_client"
        context = _appointment_action_context(partner=partner, appointment=appointment)

    return BotProfileReply(
        text=_render(
            partner=partner,
            key=key,
            language=language,
            context=context,
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [_back_button(_callback(return_action, return_page), language)],
            ],
        ),
    )


def parse_uuid_token(value: str) -> UUID:
    """Parse compact UUID callback token."""

    try:
        return UUID(hex=value)
    except ValueError as exc:
        raise ValidationError({"callback": "Invalid callback identifier."}) from exc


def parse_page_token(value: str) -> int:
    """Parse a positive callback page number."""

    try:
        return max(1, int(value))
    except (TypeError, ValueError) as exc:
        raise ValidationError({"callback": "Invalid callback page."}) from exc


def parse_integer_token(value: str) -> int:
    """Parse a positive integer model identifier from callback data."""

    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError({"callback": "Invalid callback identifier."}) from exc
    if parsed < 1:
        raise ValidationError({"callback": "Invalid callback identifier."})
    return parsed


def parse_return_action_token(value: str) -> str:
    """Expand a compact profile return target from Telegram callback data."""

    try:
        return {"f": "future", "h": "history"}[value]
    except KeyError as exc:
        raise ValidationError({"callback": "Unsupported return target."}) from exc


def _appointment_list_reply(
    *,
    partner: Partner,
    language: str,
    key: str,
    action: str,
    appointment_page,
) -> BotProfileReply:
    appointments = "\n".join(
        _appointment_short_line(partner=partner, appointment=appointment, language=language)
        for appointment in appointment_page.items
    )
    rows = [
        [
            InlineKeyboardButton(
                text=f"{index}. {_label('details', language)}",
                callback_data=_callback(
                    "details",
                    appointment.id.hex,
                    action,
                    appointment_page.page,
                ),
            )
        ]
        for index, appointment in enumerate(appointment_page.items, start=1)
    ]
    rows.extend(_pagination_rows(action, appointment_page.page, appointment_page))
    rows.append([_back_button(_callback("main"), language)])
    return BotProfileReply(
        text=_render(
            partner=partner,
            key=key,
            language=language,
            context={"appointments": appointments},
        ),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


def _appointment_for_client(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment_id: UUID,
) -> Appointment:
    try:
        return (
            Appointment.objects.filter(
                partner=partner,
                client_profile=client_profile,
                id=appointment_id,
            )
            .select_related("partner", "client_profile")
            .prefetch_related("service_items")
            .get()
        )
    except Appointment.DoesNotExist as exc:
        raise ValidationError({"appointment": "Appointment is not available."}) from exc


def _pending_proposal_for_appointment(
    *,
    appointment: Appointment,
    now: datetime,
) -> AppointmentProposal | None:
    return (
        AppointmentProposal.objects.filter(
            partner=appointment.partner,
            appointment=appointment,
            created_by__isnull=False,
            status=AppointmentProposal.Status.PENDING,
            expires_at__gt=now,
        )
        .order_by("-created_at")
        .first()
    )


def _proposal_for_client(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal_id: UUID,
    now: datetime,
) -> AppointmentProposal:
    try:
        proposal = (
            AppointmentProposal.objects.filter(
                partner=partner,
                appointment__client_profile=client_profile,
                created_by__isnull=False,
                id=proposal_id,
            )
            .select_related("partner", "appointment", "appointment__client_profile")
            .prefetch_related("options", "appointment__service_items")
            .get()
        )
    except AppointmentProposal.DoesNotExist as exc:
        raise ValidationError({"proposal": "Proposal is not available."}) from exc
    if proposal.status != AppointmentProposal.Status.PENDING or proposal.expires_at <= now:
        raise ValidationError({"proposal": "Proposal is no longer available."})
    return proposal


def _proposal_option_for_client(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    option_id: int,
) -> AppointmentProposalOption:
    try:
        return (
            AppointmentProposalOption.objects.filter(
                id=option_id,
                proposal__partner=partner,
                proposal__appointment__client_profile=client_profile,
                proposal__created_by__isnull=False,
            )
            .select_related(
                "proposal",
                "proposal__partner",
                "proposal__appointment",
                "proposal__appointment__client_profile",
            )
            .get()
        )
    except AppointmentProposalOption.DoesNotExist as exc:
        raise ValidationError({"proposal": "Proposal option is not available."}) from exc


def _find_client_reschedule_slot(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    appointment: Appointment,
    start_at: datetime,
    now: datetime | None,
):
    local_date = to_partner_time(start_at, partner.timezone).date()
    page_number = 1
    while True:
        slots_page = available_client_reschedule_slots(
            partner=partner,
            client_profile=client_profile,
            appointment=appointment,
            local_date=local_date,
            page=page_number,
            now=now,
        )
        for slot in slots_page.items:
            if slot.start_at == start_at:
                return slot
        if not slots_page.has_next:
            return None
        page_number += 1


def _find_client_requested_alternative_slot(
    *,
    partner: Partner,
    client_profile: ClientProfile,
    proposal: AppointmentProposal,
    start_at: datetime,
    now: datetime | None,
):
    local_date = to_partner_time(start_at, partner.timezone).date()
    page_number = 1
    while True:
        slots_page = available_client_requested_alternative_slots(
            partner=partner,
            client_profile=client_profile,
            proposal=proposal,
            local_date=local_date,
            page=page_number,
            now=now,
        )
        for slot in slots_page.items:
            if slot.start_at == start_at:
                return slot
        if not slots_page.has_next:
            return None
        page_number += 1


def _reschedule_pagination_rows(
    *,
    action: str,
    appointment: Appointment,
    return_page: int,
    page,
    local_date: date | None = None,
) -> list[list[InlineKeyboardButton]]:
    if not page.has_previous and not page.has_next:
        return []

    def callback(page_number: int) -> str:
        if local_date is None:
            return _callback(action, appointment.id.hex, return_page, page_number)
        return _callback(
            action,
            appointment.id.hex,
            local_date.strftime("%Y%m%d"),
            return_page,
            page_number,
        )

    row: list[InlineKeyboardButton] = []
    if page.has_previous:
        row.append(
            InlineKeyboardButton(
                text=system_text("common.previous", "uk"),
                callback_data=callback(page.page - 1),
            )
        )
    row.append(InlineKeyboardButton(text=page.indicator, callback_data=_callback("noop")))
    if page.has_next:
        row.append(
            InlineKeyboardButton(
                text=system_text("common.next", "uk"),
                callback_data=callback(page.page + 1),
            )
        )
    return [row]


def _requested_alternative_pagination_rows(
    *,
    action: str,
    proposal: AppointmentProposal,
    return_action: str,
    return_page: int,
    page,
    local_date: date | None = None,
) -> list[list[InlineKeyboardButton]]:
    if not page.has_previous and not page.has_next:
        return []

    return_token = _return_action_token(return_action)

    def callback(page_number: int) -> str:
        if local_date is None:
            return _callback(
                action,
                proposal.id.hex,
                return_token,
                return_page,
                page_number,
            )
        return _callback(
            action,
            proposal.id.hex,
            local_date.strftime("%Y%m%d"),
            return_token,
            return_page,
            page_number,
        )

    row: list[InlineKeyboardButton] = []
    if page.has_previous:
        row.append(
            InlineKeyboardButton(
                text=system_text("common.previous", "uk"),
                callback_data=callback(page.page - 1),
            )
        )
    row.append(InlineKeyboardButton(text=page.indicator, callback_data=_callback("noop")))
    if page.has_next:
        row.append(
            InlineKeyboardButton(
                text=system_text("common.next", "uk"),
                callback_data=callback(page.page + 1),
            )
        )
    return [row]


def _reply_with_back(*, partner: Partner, key: str, language: str) -> BotProfileReply:
    return BotProfileReply(
        text=_render(partner=partner, key=key, language=language),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[_back_button(_callback("main"), language)]],
        ),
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
    return ":".join([PROFILE_CALLBACK_PREFIX, *(str(part) for part in parts)])


def _pagination_rows(action: str, current_page: int, page):
    if not page.has_previous and not page.has_next:
        return []

    row: list[InlineKeyboardButton] = []
    if page.has_previous:
        row.append(
            InlineKeyboardButton(
                text=system_text("common.previous", "uk"),
                callback_data=_callback(action, current_page - 1),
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
                callback_data=_callback(action, current_page + 1),
            )
        )
    return [row]


def _back_button(callback_data: str, language: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=_label("back", language), callback_data=callback_data)


def _appointment_short_line(
    *,
    partner: Partner,
    appointment: Appointment,
    language: str,
) -> str:
    partner_time = to_partner_time(appointment.start_at, partner.timezone)
    return (
        f"{partner_time.date().isoformat()} {partner_time.strftime('%H:%M')} · "
        f"{_appointment_services_label(appointment)} · "
        f"{_status_label(appointment.status, language)}"
    )


def _appointment_details_context(
    *,
    partner: Partner,
    appointment: Appointment,
    language: str,
) -> dict[str, str]:
    partner_time = to_partner_time(appointment.start_at, partner.timezone)
    return {
        "date": partner_time.date().isoformat(),
        "time": partner_time.strftime("%H:%M"),
        "services": appointment_service_details(
            appointment=appointment,
            language=language,
        ),
        "status": _status_label(appointment.status, language),
        "service_total": _money_label(appointment.service_total_amount),
        "penalties_total": _money_label(appointment.penalties_total_amount),
        "total": _money_label(appointment.total_amount),
        "currency": appointment.currency,
        "comment": _optional_line("comment", appointment.client_comment, language),
        "reason": _optional_line("reason", appointment.client_visible_reason, language),
    }


def _appointment_action_context(
    *,
    partner: Partner,
    appointment: Appointment,
) -> dict[str, str]:
    partner_time = to_partner_time(appointment.start_at, partner.timezone)
    return {
        "date": partner_time.date().isoformat(),
        "time": partner_time.strftime("%H:%M"),
        "services": _appointment_services_label(appointment),
    }


def _reschedule_context(
    *,
    partner: Partner,
    appointment: Appointment,
    old_start_at: datetime,
    new_start_at: datetime,
) -> dict[str, str]:
    old_local = to_partner_time(old_start_at, partner.timezone)
    new_local = to_partner_time(new_start_at, partner.timezone)
    return {
        "old_date": old_local.date().isoformat(),
        "old_time": old_local.strftime("%H:%M"),
        "new_date": new_local.date().isoformat(),
        "new_time": new_local.strftime("%H:%M"),
        "services": _appointment_services_label(appointment),
    }


def _appointment_services_label(appointment: Appointment) -> str:
    return ", ".join(item.service_name_snapshot for item in appointment.service_items.all())


def _proposal_option_start(
    *,
    proposal: AppointmentProposal,
    option: AppointmentProposalOption,
) -> datetime:
    return option.start_at or proposal.appointment.start_at


def _proposal_option_label(
    *,
    partner: Partner,
    proposal: AppointmentProposal,
    option: AppointmentProposalOption,
) -> str:
    local_start = to_partner_time(
        _proposal_option_start(proposal=proposal, option=option),
        partner.timezone,
    )
    return local_start.strftime("%Y-%m-%d %H:%M")


def _reschedule_date_label(local_date: date, slot_count: int, language: str) -> str:
    return f"{local_date.isoformat()} · {slot_count} {_label('slots', language)}"


def _reschedule_slot_label(
    *,
    start_at: datetime,
    timezone_name: str,
    is_near_fit: bool,
    language: str,
) -> str:
    label = to_partner_time(start_at, timezone_name).strftime("%H:%M")
    if is_near_fit:
        return f"{label} · {_label('needs_confirmation', language)}"
    return label


def _timestamp_token(value: datetime) -> int:
    return int(value.astimezone(datetime_timezone.utc).timestamp())


def _return_action_token(return_action: str) -> str:
    try:
        return {"future": "f", "history": "h"}[return_action]
    except KeyError as exc:
        raise ValidationError({"callback": "Unsupported return target."}) from exc


def _optional_line(key: str, value: str, language: str) -> str:
    cleaned_value = value.strip()
    if not cleaned_value:
        return ""
    return f"{_label(key, language)}: {cleaned_value}"


def _money_label(amount: int) -> str:
    return str(Money(amount=amount).to_major_decimal())


def _language_label(language: str) -> str:
    labels = {
        "uk": "Українська",
        "ru": "Русский",
        "en": "English",
    }
    return labels.get(language, labels["uk"])


def _status_label(status: str, language: str) -> str:
    labels = {
        Appointment.Status.REQUESTED: {
            "uk": "очікує підтвердження",
            "ru": "ждёт подтверждения",
            "en": "pending confirmation",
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
            "uk": "не прийшов",
            "ru": "не пришёл",
            "en": "no-show",
        },
    }
    translations = labels[status]
    return translations.get(language, translations["uk"])


def _penalty_list_line(penalty: Penalty, *, language: str) -> str:
    late_suffix = ""
    if penalty.reason == Penalty.Reason.LATE_ARRIVAL and penalty.late_by_minutes:
        late_suffix = f" ({penalty.late_by_minutes} {_label('minutes_short', language)})"
    return (
        f"• {_penalty_reason_label(penalty.reason, language)}{late_suffix} — "
        f"{_money_label(penalty.amount)} {penalty.currency} "
        f"({_penalty_status_label(penalty.status, language)})"
    )


def _penalty_total_context(penalties: tuple[Penalty, ...]) -> tuple[str, str]:
    totals_by_currency: dict[str, int] = {}
    for penalty in penalties:
        totals_by_currency[penalty.currency] = (
            totals_by_currency.get(penalty.currency, 0) + penalty.amount
        )
    if len(totals_by_currency) == 1:
        currency, total_amount = next(iter(totals_by_currency.items()))
        return _money_label(total_amount), currency
    return (
        " + ".join(
            f"{_money_label(amount)} {currency}"
            for currency, amount in sorted(totals_by_currency.items())
        ),
        "",
    )


def penalty_reason_label(reason: str, language: str) -> str:
    """Return the localized business label for a penalty reason."""

    return _penalty_reason_label(reason, language)


def _penalty_reason_label(reason: str, language: str) -> str:
    labels = {
        Penalty.Reason.LATE_CANCEL: {
            "uk": "пізнє скасування",
            "ru": "поздняя отмена",
            "en": "late cancellation",
        },
        Penalty.Reason.NO_SHOW: {
            "uk": "неявка",
            "ru": "неявка",
            "en": "no-show",
        },
        Penalty.Reason.LATE_ARRIVAL: {
            "uk": "запізнення",
            "ru": "опоздание",
            "en": "late arrival",
        },
    }
    translations = labels[reason]
    return translations.get(language, translations["uk"])


def _penalty_status_label(status: str, language: str) -> str:
    labels = {
        Penalty.Status.UNPAID: {
            "uk": "не оплачено",
            "ru": "не оплачено",
            "en": "unpaid",
        },
        Penalty.Status.APPLIED_TO_APPOINTMENT: {
            "uk": "додано до запису",
            "ru": "добавлено к записи",
            "en": "applied to booking",
        },
    }
    translations = labels[status]
    return translations.get(language, translations["uk"])


def _validate_profile_edit_field(field: str) -> None:
    if field not in PROFILE_EDIT_FIELDS:
        raise ValidationError({"field": "Unsupported profile field."})


def _profile_edit_field_label(field: str, language: str) -> str:
    return _label(
        {
            PROFILE_EDIT_FIELD_NAME: "profile_name",
            PROFILE_EDIT_FIELD_PHONE: "phone",
            PROFILE_EDIT_FIELD_EXTRA: "extra_text",
        }[field],
        language,
    )


def _profile_edit_current_value(client_profile: ClientProfile, field: str) -> str:
    return {
        PROFILE_EDIT_FIELD_NAME: client_profile.name,
        PROFILE_EDIT_FIELD_PHONE: client_profile.phone,
        PROFILE_EDIT_FIELD_EXTRA: client_profile.extra_client_text,
    }[field]


def _update_profile_field(
    *,
    client_profile: ClientProfile,
    field: str,
    value: str,
) -> ClientProfile:
    if field == PROFILE_EDIT_FIELD_NAME:
        return update_client_profile_name_from_telegram(
            client_profile=client_profile,
            name=value,
        )
    if field == PROFILE_EDIT_FIELD_PHONE:
        if value:
            return update_client_profile_phone_from_telegram(
                client_profile=client_profile,
                phone=value,
            )
        return clear_client_profile_phone_from_telegram(client_profile=client_profile)
    return update_client_profile_extra_text_from_telegram(
        client_profile=client_profile,
        extra_client_text=value,
    )


def _profile_updated_reply(
    *,
    partner: Partner,
    client_profile: ClientProfile,
) -> BotProfileReply:
    confirmation = _render(
        partner=partner,
        key="profile.updated_success",
        language=client_profile.language,
    )
    edit = build_profile_edit_reply(partner=partner, client_profile=client_profile)
    return BotProfileReply(
        text=f"{confirmation}\n\n{edit.text}",
        reply_markup=edit.reply_markup,
    )


def _label(key: str, language: str) -> str:
    common = common_label(key, language)
    if common is not None:
        return common
    labels = {
        "cancel_appointment": {
            "uk": "Скасувати запис",
            "ru": "Отменить запись",
            "en": "Cancel booking",
        },
        "comment": {"uk": "Коментар", "ru": "Комментарий", "en": "Comment"},
        "confirm_cancel": {
            "uk": "Так, скасувати",
            "ru": "Да, отменить",
            "en": "Yes, cancel",
        },
        "confirm_reschedule": {
            "uk": "Підтвердити перенесення",
            "ru": "Подтвердить перенос",
            "en": "Confirm reschedule",
        },
        "choose_another_time": {
            "uk": "Обрати інший час",
            "ru": "Выбрать другое время",
            "en": "Choose another time",
        },
        "details": {"uk": "Деталі", "ru": "Детали", "en": "Details"},
        "edit_profile": {
            "uk": "Редагувати профіль",
            "ru": "Редактировать профиль",
            "en": "Edit profile",
        },
        "extra_text": {
            "uk": "Додаткова інформація",
            "ru": "Дополнительная информация",
            "en": "Additional information",
        },
        "history": {"uk": "Історія", "ru": "История", "en": "History"},
        "language": {"uk": "Мова", "ru": "Язык", "en": "Language"},
        "marketing": {"uk": "Розсилки", "ru": "Рассылки", "en": "Broadcasts"},
        "marketing_subscribe": {
            "uk": "Підписатися на розсилки",
            "ru": "Подписаться на рассылки",
            "en": "Subscribe to broadcasts",
        },
        "marketing_subscribed_status": {
            "uk": "підписка активна",
            "ru": "подписка активна",
            "en": "subscribed",
        },
        "marketing_unsubscribe": {
            "uk": "Відписатися від розсилок",
            "ru": "Отписаться от рассылок",
            "en": "Unsubscribe from broadcasts",
        },
        "marketing_unsubscribed_status": {
            "uk": "ви відписані",
            "ru": "вы отписаны",
            "en": "unsubscribed",
        },
        "minutes_short": {"uk": "хв", "ru": "мин", "en": "min"},
        "not_set": {"uk": "не вказано", "ru": "не указано", "en": "not set"},
        "needs_confirmation": {
            "uk": "потрібне підтвердження",
            "ru": "нужно подтверждение",
            "en": "needs confirmation",
        },
        "penalties": {"uk": "Штрафи", "ru": "Штрафы", "en": "Penalties"},
        "phone": {"uk": "Телефон", "ru": "Телефон", "en": "Phone"},
        "profile_name": {"uk": "Ім'я", "ru": "Имя", "en": "Name"},
        "clear_field": {
            "uk": "Очистити поле",
            "ru": "Очистить поле",
            "en": "Clear field",
        },
        "reason": {"uk": "Причина", "ru": "Причина", "en": "Reason"},
        "reschedule_appointment": {
            "uk": "Перенести запис",
            "ru": "Перенести запись",
            "en": "Reschedule booking",
        },
        "slots": {"uk": "слотів", "ru": "слотов", "en": "slots"},
        "accept_time": {
            "uk": "Обрати цей час",
            "ru": "Выбрать это время",
            "en": "Choose this time",
        },
        "accept_changes": {
            "uk": "Прийняти зміни",
            "ru": "Принять изменения",
            "en": "Accept changes",
        },
        "decline_changes": {
            "uk": "Відхилити зміни",
            "ru": "Отклонить изменения",
            "en": "Decline changes",
        },
        "current_booking": {"uk": "Зараз", "ru": "Сейчас", "en": "Now"},
        "new_comment": {"uk": "Новий коментар", "ru": "Новый комментарий", "en": "New comment"},
        "comment_removed": {
            "uk": "Коментар буде видалено",
            "ru": "Комментарий будет удалён",
            "en": "The comment will be removed",
        },
        "decline_proposal": {
            "uk": "Відхилити пропозицію",
            "ru": "Отклонить предложение",
            "en": "Decline proposal",
        },
        "master_message": {
            "uk": "Повідомлення майстра",
            "ru": "Сообщение мастера",
            "en": "Master message",
        },
        "review_proposal": {
            "uk": "Переглянути запропонований час",
            "ru": "Посмотреть предложенное время",
            "en": "Review proposed time",
        },
        "review_changes": {
            "uk": "Переглянути запропоновані зміни",
            "ru": "Посмотреть предложенные изменения",
            "en": "Review proposed changes",
        },
    }
    translations = labels[key]
    return translations.get(language, translations["uk"])
