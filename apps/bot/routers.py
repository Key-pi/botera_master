from __future__ import annotations

import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, ErrorEvent, Message
from asgiref.sync import sync_to_async
from django.core.exceptions import PermissionDenied, ValidationError

from apps.bot.booking import (
    BOOKING_CALLBACK_PREFIX,
    FIRST_MASTER,
    BotBookingReply,
    booking_requires_phone,
    booking_selection_signature,
    build_booking_categories_reply,
    build_booking_comment_prompt_reply,
    build_booking_dates_reply,
    build_booking_final_confirm_reply,
    build_booking_masters_reply,
    build_booking_month_dates_reply,
    build_booking_months_reply,
    build_booking_required_phone_reply,
    build_booking_services_reply,
    build_booking_slot_taken_reply,
    build_booking_slots_reply,
    build_booking_start_reply,
    build_booking_summary_reply,
    confirm_booking_reply,
    master_choice_from_token,
    master_does_services,
    normalize_booking_comment,
    parse_date_token,
    parse_month_token,
    parse_page_token,
    parse_timestamp_token,
    parse_uuid_token,
    remove_booking_service_selection,
    salon_booking_flow,
    slot_master_from_token,
    toggle_booking_service_selection,
    validate_date_source_token,
)
from apps.bot.broadcasts import BROADCAST_CALLBACK_PREFIX, build_broadcast_action_reply
from apps.bot.content import system_text
from apps.bot.delivery import deliver_scheduled_notification
from apps.bot.master import (
    MASTER_REQUEST_CALLBACK_PREFIX,
    BotMasterReply,
    build_master_booking_request_action_failed_reply,
    build_master_booking_request_decline_reply,
    build_master_booking_request_reply,
    build_master_requested_alternative_dates_reply,
    build_master_requested_alternative_review_reply,
    build_master_requested_alternative_slots_reply,
    confirm_master_booking_request_reply,
    decline_master_booking_request_reply,
    parse_master_proposal_date_token,
    parse_master_proposal_page_token,
    parse_master_proposal_timestamp_token,
    parse_master_request_appointment_id,
    send_master_requested_alternative_proposal_reply,
    toggle_master_requested_alternative_slot_reply,
)
from apps.bot.master_change import (
    MASTER_CHANGE_CALLBACK_PREFIX,
    MasterChangeDraft,
    StaleMasterChangeButton,
    apply_master_change_input,
    build_master_change_action_failed_reply,
    master_change_result_from_callback,
    master_change_stale_button_text,
)
from apps.bot.master_parity import MASTER_WORKSPACE_INPUT_CORRECTION, correct_status_reply
from apps.bot.master_reschedule import (
    MASTER_RESCHEDULE_CALLBACK_PREFIX,
    BotMasterRescheduleReply,
    build_master_reschedule_action_failed_reply,
    build_master_reschedule_dates_reply,
    build_master_reschedule_review_reply,
    build_master_reschedule_slots_reply,
    send_master_reschedule_proposal_reply,
    toggle_master_reschedule_slot_reply,
)
from apps.bot.master_workspace import (
    MASTER_WORKSPACE_CALLBACK_PREFIX,
    MASTER_WORKSPACE_INPUT_LATE_ARRIVAL,
    MASTER_WORKSPACE_INPUT_PRIVATE_NOTE,
    MASTER_WORKSPACE_PERIODS,
    PERIOD_REQUESTS,
    PERIOD_TODAY,
    PERIOD_TOMORROW,
    build_master_appointment_list_reply,
    build_master_appointment_message_prompt_reply,
    build_master_language_reply,
    build_master_late_arrival_prompt_reply,
    build_master_private_note_prompt_reply,
    build_master_workspace_reply,
    create_master_late_arrival_penalty_reply,
    master_workspace_reply_from_callback_data,
    queue_master_appointment_message_reply,
    update_master_private_note_reply,
)
from apps.bot.messaging import (
    MASTER_MESSAGE_CALLBACK_PREFIX,
    BotConversationReply,
    build_master_conversation_reply_prompt,
    cancel_master_conversation_reply,
    parse_master_message_id,
    queue_master_conversation_reply,
)
from apps.bot.models import DEFAULT_TEMPLATE_LANGUAGE
from apps.bot.notification_failures import (
    FAILED_NOTIFICATION_CALLBACK_PREFIX,
    BotFailedDeliveryReply,
    build_failed_client_message_prompt_reply,
    build_failed_client_summary_reply,
    cancel_failed_client_message_reply,
    parse_failed_notification_id,
    queue_failed_client_message_reply,
    retry_failed_client_reminder_reply,
)
from apps.bot.profile import (
    PROFILE_CALLBACK_PREFIX,
    PROFILE_EDIT_FIELD_EXTRA,
    PROFILE_EDIT_FIELD_NAME,
    PROFILE_EDIT_FIELD_PHONE,
    BotProfileReply,
    accept_appointment_proposal_reply,
    build_appointment_details_reply,
    build_appointment_history_reply,
    build_appointment_proposal_reply,
    build_cancel_appointment_reply,
    build_client_start_reply,
    build_contact_master_prompt_reply,
    build_future_appointments_reply,
    build_marketing_preferences_reply,
    build_profile_edit_prompt_reply,
    build_profile_edit_reply,
    build_profile_language_reply,
    build_profile_main_reply,
    build_profile_penalties_reply,
    build_requested_alternative_dates_reply,
    build_requested_alternative_final_confirm_reply,
    build_requested_alternative_slots_reply,
    build_reschedule_dates_reply,
    build_reschedule_final_confirm_reply,
    build_reschedule_slots_reply,
    clear_profile_field_reply,
    confirm_cancel_appointment_reply,
    confirm_requested_alternative_reply,
    confirm_reschedule_reply,
    decline_appointment_proposal_reply,
    parse_return_action_token,
    send_client_message_to_master_reply,
    set_marketing_preference_reply,
    set_profile_language_reply,
    update_profile_field_reply,
)
from apps.bot.profile import (
    parse_integer_token as parse_profile_integer_token,
)
from apps.bot.profile import (
    parse_page_token as parse_profile_page_token,
)
from apps.bot.profile import (
    parse_uuid_token as parse_profile_uuid_token,
)
from apps.bot.selectors import StaffContact, staff_contact_for_user
from apps.bot.services import (
    MASTER_CONTACT_LINK_PREFIX,
    handle_start_command,
    mark_master_contact_reachable,
    render_content_template,
    render_invalid_master_contact_link_message,
    resolve_client_profile_from_telegram_user,
)
from apps.clients.models import ClientProfile
from apps.clients.services import update_client_profile_phone_from_telegram
from apps.partners.models import Partner
from apps.schedule.models import PartnerScheduleSettings
from apps.schedule.selectors import effective_schedule_settings
from core.timezones import to_partner_time


class ClientMessageState(StatesGroup):
    """Ephemeral input state before a durable conversation message exists."""

    waiting_for_text = State()


class ClientProfileEditState(StatesGroup):
    """Ephemeral input state for one client-owned profile field."""

    waiting_for_name = State()
    waiting_for_phone = State()
    waiting_for_extra = State()


class BookingFlowState(StatesGroup):
    """Ephemeral multi-service selection for one active booking conversation."""

    active = State()
    waiting_for_comment = State()
    waiting_for_phone = State()


class MasterProposalFlowState(StatesGroup):
    """Ephemeral alternative-slot selection for one master booking request."""

    active = State()


class MasterChangeFlowState(StatesGroup):
    """Ephemeral draft of a master's appointment change proposal."""

    editing = State()
    waiting_for_text = State()


class MasterMessageFlowState(StatesGroup):
    """Ephemeral master input before a durable reply is queued."""

    waiting_for_text = State()


class MasterWorkspaceMessageFlowState(StatesGroup):
    """Ephemeral input state for a direct client message from appointment details."""

    waiting_for_text = State()


class MasterWorkspaceLateArrivalFlowState(StatesGroup):
    """Ephemeral input state for late-arrival minutes and an optional note."""

    waiting_for_text = State()


class MasterWorkspaceCorrectionFlowState(StatesGroup):
    """Ephemeral input state for the reason of a final-status correction."""

    waiting_for_text = State()


class MasterWorkspacePrivateNoteFlowState(StatesGroup):
    """Ephemeral input state for one appointment-only private note."""

    waiting_for_text = State()


class FailedNotificationMessageFlowState(StatesGroup):
    """Ephemeral master input for a client whose reminder failed."""

    waiting_for_text = State()


logger = logging.getLogger(__name__)

@dataclass(frozen=True, slots=True)
class BookingCallbackResult:
    """Booking adapter response plus the next ephemeral FSM state."""

    reply: BotBookingReply
    selected_service_ids: tuple[UUID, ...]
    summary_signature: str = ""
    client_comment: str | None = None
    input_mode: str = ""
    pending_start_at: datetime | None = None
    date_source: str = ""
    complete: bool = False
    # Salons: the chosen master ("", "any" or a token); None keeps the stored one.
    master_token: str | None = None
    pending_master_token: str = ""


@dataclass(frozen=True, slots=True)
class BookingStateValues:
    """Validated values restored from one Telegram FSM booking conversation."""

    selected_service_ids: tuple[UUID, ...] = ()
    summary_signature: str = ""
    client_comment: str = ""
    pending_start_at: datetime | None = None
    date_source: str = ""
    master_token: str = ""
    pending_master_token: str = ""


@dataclass(frozen=True, slots=True)
class MasterCallbackResult:
    """Master adapter response plus its next ephemeral proposal state."""

    reply: BotMasterReply
    appointment_id: UUID | None = None
    selected_start_ats: tuple[datetime, ...] = ()
    keep_proposal_state: bool = False


@dataclass(frozen=True, slots=True)
class MasterRescheduleCallbackResult:
    """Master reschedule response plus its next ephemeral proposal state."""

    reply: BotMasterRescheduleReply
    appointment_id: UUID | None = None
    selected_start_ats: tuple[datetime, ...] = ()
    keep_proposal_state: bool = False


@dataclass(frozen=True, slots=True)
class MasterProposalStateValues:
    """Validated values restored from one master proposal conversation."""

    appointment_id: UUID | None = None
    selected_start_ats: tuple[datetime, ...] = ()


@dataclass(frozen=True, slots=True)
class MasterMessageCallbackResult:
    """Master messaging response plus the next ephemeral input state."""

    reply: BotConversationReply
    source_message_id: UUID | None = None
    wait_for_text: bool = False


@dataclass(frozen=True, slots=True)
class FailedNotificationCallbackResult:
    """Failed-reminder response plus its next Telegram presentation mode."""

    reply: BotFailedDeliveryReply
    source_notification_id: UUID | None = None
    wait_for_text: bool = False
    send_new_message: bool = False


BOOKING_SERVICE_IDS_STATE_KEY = "booking_service_ids"
BOOKING_SUMMARY_SIGNATURE_STATE_KEY = "booking_summary_signature"
BOOKING_COMMENT_STATE_KEY = "booking_comment"
BOOKING_PENDING_START_STATE_KEY = "booking_pending_start"
BOOKING_DATE_SOURCE_STATE_KEY = "booking_date_source"
BOOKING_MASTER_STATE_KEY = "booking_master"
BOOKING_PENDING_MASTER_STATE_KEY = "booking_pending_master"
BOOKING_INPUT_COMMENT = "comment"
BOOKING_INPUT_PHONE = "phone"
MASTER_PROPOSAL_APPOINTMENT_STATE_KEY = "master_proposal_appointment_id"
MASTER_PROPOSAL_STARTS_STATE_KEY = "master_proposal_start_ats"
MASTER_MESSAGE_SOURCE_STATE_KEY = "master_message_source_id"
MASTER_WORKSPACE_MESSAGE_APPOINTMENT_STATE_KEY = "master_workspace_message_appointment_id"
MASTER_WORKSPACE_MESSAGE_PERIOD_STATE_KEY = "master_workspace_message_period"
MASTER_WORKSPACE_MESSAGE_PAGE_STATE_KEY = "master_workspace_message_page"
FAILED_NOTIFICATION_SOURCE_STATE_KEY = "failed_notification_source_id"
MASTER_CHANGE_STATE_KEY = "master_change"
MASTER_WORKSPACE_CORRECTION_TARGET_STATE_KEY = "master_workspace_correction_target"


def build_partner_router() -> Router:
    """Build bot handlers that rely on trusted partner context middleware."""

    router = Router(name="partner")

    @router.message(CommandStart())
    async def start_handler(
        message: Message,
        command: CommandObject,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await state.clear()
        if message.from_user is None:
            return

        user = message.from_user
        payload = command.args or ""
        if not payload.startswith(f"{MASTER_CONTACT_LINK_PREFIX}_"):
            contact = await sync_to_async(staff_contact_for_user)(
                partner=partner,
                telegram_user_id=user.id,
            )
            if contact is not None and contact.user is not None:
                if not isinstance(contact, StaffContact):  # the owner's delivery contact
                    await sync_to_async(mark_master_contact_reachable)(contact=contact)
                reply = await sync_to_async(build_master_workspace_reply)(
                    partner=partner,
                    actor=contact.user,
                )
                await message.answer(reply.text, reply_markup=reply.reply_markup)
                return
        try:
            result = await sync_to_async(handle_start_command)(
                partner=partner,
                telegram_user_id=user.id,
                username=user.username or "",
                first_name=user.first_name or "",
                last_name=user.last_name or "",
                is_premium=bool(getattr(user, "is_premium", False)),
                language_code=user.language_code or "",
                start_payload=payload,
            )
            if result.team_invite_failed:
                await message.answer(result.text)
                return
            if result.team_member_id:
                # Joined the team: their workspace, by their role, right away.
                staff = await sync_to_async(staff_contact_for_user)(
                    partner=partner, telegram_user_id=user.id
                )
                if staff is None:
                    await message.answer(result.text)
                    return
                reply = await sync_to_async(build_master_workspace_reply)(
                    partner=partner, actor=staff.user
                )
                await message.answer(
                    f"{result.text}\n\n{reply.text}", reply_markup=reply.reply_markup
                )
                return
            if result.master_contact_bound:
                contact = await sync_to_async(staff_contact_for_user)(
                    partner=partner,
                    telegram_user_id=user.id,
                )
                if contact is None or contact.user is None:
                    await message.answer(result.text)
                    return
                reply = await sync_to_async(build_master_workspace_reply)(
                    partner=partner,
                    actor=contact.user,
                )
                await message.answer(
                    f"{result.text}\n\n{reply.text}",
                    reply_markup=reply.reply_markup,
                )
                return

            # Reads the partner's menu and Mini App settings: not on the event loop.
            reply = await sync_to_async(build_client_start_reply)(
                partner=partner,
                text=result.text,
                language=result.client_language or partner.default_language,
            )
            await message.answer(reply.text, reply_markup=reply.reply_markup)
        except (ValidationError, PermissionDenied):
            text = await sync_to_async(render_invalid_master_contact_link_message)(partner=partner)
            await message.answer(text)

    @router.message(Command("master"))
    async def master_workspace_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await state.clear()
        contact = await _master_contact_for_message(message=message, partner=partner)
        if contact is None or contact.user is None:
            return
        reply = await sync_to_async(build_master_workspace_reply)(
            partner=partner,
            actor=contact.user,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(Command("today"))
    async def master_today_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await state.clear()
        contact = await _master_contact_for_message(message=message, partner=partner)
        if contact is None or contact.user is None:
            return
        reply = await sync_to_async(build_master_appointment_list_reply)(
            partner=partner,
            actor=contact.user,
            period=PERIOD_TODAY,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(Command("tomorrow"))
    async def master_tomorrow_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await state.clear()
        contact = await _master_contact_for_message(message=message, partner=partner)
        if contact is None or contact.user is None:
            return
        reply = await sync_to_async(build_master_appointment_list_reply)(
            partner=partner,
            actor=contact.user,
            period=PERIOD_TOMORROW,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(Command("requests"))
    async def master_requests_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await state.clear()
        contact = await _master_contact_for_message(message=message, partner=partner)
        if contact is None or contact.user is None:
            return
        reply = await sync_to_async(build_master_appointment_list_reply)(
            partner=partner,
            actor=contact.user,
            period=PERIOD_REQUESTS,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(Command("book"))
    async def book_handler(message: Message, partner: Partner, state: FSMContext) -> None:
        await state.clear()
        profile = await _client_profile_for_message(message=message, partner=partner)
        if profile is None:
            return
        reply = await sync_to_async(build_booking_start_reply)(
            partner=partner,
            language=profile.language,
        )
        await _store_booking_state(
            state=state,
            selected_service_ids=(),
            summary_signature="",
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(Command("profile"))
    async def profile_handler(message: Message, partner: Partner, state: FSMContext) -> None:
        await state.clear()
        profile = await _client_profile_for_message(message=message, partner=partner)
        if profile is None:
            return
        reply = await sync_to_async(build_profile_main_reply)(
            partner=partner,
            client_profile=profile,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(Command("history"))
    async def history_handler(message: Message, partner: Partner, state: FSMContext) -> None:
        await state.clear()
        profile = await _client_profile_for_message(message=message, partner=partner)
        if profile is None:
            return
        reply = await sync_to_async(build_appointment_history_reply)(
            partner=partner,
            client_profile=profile,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(Command("language"))
    async def language_handler(message: Message, partner: Partner, state: FSMContext) -> None:
        await state.clear()
        contact = await _master_contact_for_message(message=message, partner=partner)
        if contact is not None and contact.user is not None:
            reply = await sync_to_async(build_master_language_reply)(
                partner=partner,
                actor=contact.user,
            )
            await message.answer(reply.text, reply_markup=reply.reply_markup)
            return
        profile = await _client_profile_for_message(message=message, partner=partner)
        if profile is None:
            return
        reply = await sync_to_async(build_profile_language_reply)(
            partner=partner,
            client_profile=profile,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(BookingFlowState.waiting_for_comment)
    async def booking_comment_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        profile = await _client_profile_for_message(message=message, partner=partner)
        booking_state = _booking_state_values(await state.get_data())
        if profile is None:
            await state.clear()
            return

        try:
            if message.text is None:
                raise ValidationError({"client_comment": "Booking comment must be text."})
            result = await sync_to_async(_booking_reply_from_comment_input)(
                partner=partner,
                client_profile=profile,
                booking_state=booking_state,
                text=message.text,
            )
        except (ValidationError, PermissionDenied):
            if booking_state.pending_start_at is None or not booking_state.date_source:
                await state.clear()
                reply = await sync_to_async(_invalid_booking_action_reply)(
                    partner=partner,
                    language=profile.language,
                )
            else:
                reply = await sync_to_async(_booking_comment_prompt_from_state)(
                    partner=partner,
                    language=profile.language,
                    booking_state=booking_state,
                )
        else:
            reply = result.reply
            await _apply_booking_result_to_state(
                state=state,
                previous=booking_state,
                result=result,
            )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(BookingFlowState.waiting_for_phone)
    async def booking_phone_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        profile = await _client_profile_for_message(message=message, partner=partner)
        booking_state = _booking_state_values(await state.get_data())
        if profile is None:
            await state.clear()
            return

        phone = _phone_from_message(message)
        try:
            if phone is None:
                raise ValidationError({"phone": "Phone must be sent as text or own contact."})
            result = await sync_to_async(_booking_reply_from_phone_input)(
                partner=partner,
                client_profile=profile,
                booking_state=booking_state,
                phone=phone,
            )
        except (ValidationError, PermissionDenied) as exc:
            if (
                "phone" not in getattr(exc, "message_dict", {})
                or booking_state.pending_start_at is None
                or not booking_state.date_source
            ):
                await state.clear()
                reply = await sync_to_async(_invalid_booking_action_reply)(
                    partner=partner,
                    language=profile.language,
                )
            else:
                reply = await sync_to_async(_booking_phone_prompt_from_state)(
                    partner=partner,
                    language=profile.language,
                    booking_state=booking_state,
                )
        else:
            reply = result.reply
            await _apply_booking_result_to_state(
                state=state,
                previous=booking_state,
                result=result,
            )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(ClientProfileEditState.waiting_for_name)
    async def client_profile_name_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await _handle_client_profile_edit_message(
            message=message,
            partner=partner,
            state=state,
            field=PROFILE_EDIT_FIELD_NAME,
        )

    @router.message(ClientProfileEditState.waiting_for_phone)
    async def client_profile_phone_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await _handle_client_profile_edit_message(
            message=message,
            partner=partner,
            state=state,
            field=PROFILE_EDIT_FIELD_PHONE,
        )

    @router.message(ClientProfileEditState.waiting_for_extra)
    async def client_profile_extra_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        await _handle_client_profile_edit_message(
            message=message,
            partner=partner,
            state=state,
            field=PROFILE_EDIT_FIELD_EXTRA,
        )

    @router.message(ClientMessageState.waiting_for_text)
    async def contact_master_message_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        profile = await _client_profile_for_message(message=message, partner=partner)
        if profile is None:
            await state.clear()
            return

        if message.text is None:
            reply = await sync_to_async(build_contact_master_prompt_reply)(
                partner=partner,
                client_profile=profile,
                invalid_message=True,
            )
        else:
            try:
                reply = await sync_to_async(send_client_message_to_master_reply)(
                    partner=partner,
                    client_profile=profile,
                    text=message.text,
                )
            except (ValidationError, PermissionDenied):
                reply = await sync_to_async(build_contact_master_prompt_reply)(
                    partner=partner,
                    client_profile=profile,
                    invalid_message=True,
                )
            else:
                await state.clear()
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(MasterMessageFlowState.waiting_for_text)
    async def master_conversation_reply_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            await state.clear()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=message.from_user.id,
        )
        source_message_id = _master_message_state_id(await state.get_data())
        if contact is None or contact.user is None or source_message_id is None:
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
            await message.answer(reply.text)
            return

        try:
            if message.text is None:
                reply = await sync_to_async(build_master_conversation_reply_prompt)(
                    partner=partner,
                    actor=contact.user,
                    source_message_id=source_message_id,
                    invalid_message=True,
                )
            else:
                reply = await sync_to_async(queue_master_conversation_reply)(
                    partner=partner,
                    actor=contact.user,
                    source_message_id=source_message_id,
                    text=message.text,
                )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
        else:
            if message.text is not None:
                await state.clear()
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(MasterWorkspaceMessageFlowState.waiting_for_text)
    async def master_workspace_message_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            await state.clear()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=message.from_user.id,
        )
        message_context = _master_workspace_message_state_values(await state.get_data())
        if contact is None or contact.user is None or message_context is None:
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
            await message.answer(reply.text)
            return

        appointment_id, return_period, return_page = message_context
        try:
            if message.text is None:
                reply = await sync_to_async(build_master_appointment_message_prompt_reply)(
                    partner=partner,
                    actor=contact.user,
                    appointment_id=appointment_id,
                    return_period=return_period,
                    return_page=return_page,
                    invalid_message=True,
                )
            else:
                try:
                    reply = await sync_to_async(queue_master_appointment_message_reply)(
                        partner=partner,
                        actor=contact.user,
                        appointment_id=appointment_id,
                        return_period=return_period,
                        return_page=return_page,
                        text=message.text,
                    )
                except (ValidationError, PermissionDenied):
                    reply = await sync_to_async(build_master_appointment_message_prompt_reply)(
                        partner=partner,
                        actor=contact.user,
                        appointment_id=appointment_id,
                        return_period=return_period,
                        return_page=return_page,
                        invalid_message=True,
                    )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
        else:
            if not reply.wait_for_text:
                await state.clear()
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(MasterWorkspaceLateArrivalFlowState.waiting_for_text)
    async def master_workspace_late_arrival_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            await state.clear()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=message.from_user.id,
        )
        message_context = _master_workspace_message_state_values(await state.get_data())
        if contact is None or contact.user is None or message_context is None:
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
            await message.answer(reply.text)
            return

        appointment_id, return_period, return_page = message_context
        try:
            if message.text is None:
                reply = await sync_to_async(build_master_late_arrival_prompt_reply)(
                    partner=partner,
                    actor=contact.user,
                    appointment_id=appointment_id,
                    return_period=return_period,
                    return_page=return_page,
                    invalid_input=True,
                )
            else:
                try:
                    reply = await sync_to_async(create_master_late_arrival_penalty_reply)(
                        partner=partner,
                        actor=contact.user,
                        appointment_id=appointment_id,
                        return_period=return_period,
                        return_page=return_page,
                        text=message.text,
                    )
                except (ValidationError, PermissionDenied):
                    reply = await sync_to_async(build_master_late_arrival_prompt_reply)(
                        partner=partner,
                        actor=contact.user,
                        appointment_id=appointment_id,
                        return_period=return_period,
                        return_page=return_page,
                        invalid_input=True,
                    )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
        else:
            if not reply.wait_for_text:
                await state.clear()
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(MasterWorkspacePrivateNoteFlowState.waiting_for_text)
    async def master_workspace_private_note_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            await state.clear()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=message.from_user.id,
        )
        message_context = _master_workspace_message_state_values(await state.get_data())
        if contact is None or contact.user is None or message_context is None:
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
            await message.answer(reply.text)
            return

        appointment_id, return_period, return_page = message_context
        try:
            if message.text is None or not message.text.strip():
                reply = await sync_to_async(build_master_private_note_prompt_reply)(
                    partner=partner,
                    actor=contact.user,
                    appointment_id=appointment_id,
                    return_period=return_period,
                    return_page=return_page,
                    invalid_input=True,
                )
            else:
                try:
                    reply = await sync_to_async(update_master_private_note_reply)(
                        partner=partner,
                        actor=contact.user,
                        appointment_id=appointment_id,
                        return_period=return_period,
                        return_page=return_page,
                        private_master_note=message.text,
                    )
                except (ValidationError, PermissionDenied):
                    reply = await sync_to_async(build_master_private_note_prompt_reply)(
                        partner=partner,
                        actor=contact.user,
                        appointment_id=appointment_id,
                        return_period=return_period,
                        return_page=return_page,
                        invalid_input=True,
                    )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
        else:
            if not reply.wait_for_text:
                await state.clear()
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(MasterWorkspaceCorrectionFlowState.waiting_for_text)
    async def master_workspace_correction_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            await state.clear()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=message.from_user.id,
        )
        data = await state.get_data()
        message_context = _master_workspace_message_state_values(data)
        target_status = str(data.get(MASTER_WORKSPACE_CORRECTION_TARGET_STATE_KEY) or "")
        if contact is None or contact.user is None or message_context is None or not target_status:
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
            await message.answer(reply.text)
            return
        appointment_id, return_period, return_page = message_context
        try:
            reply = await sync_to_async(correct_status_reply)(
                partner=partner,
                actor=contact.user,
                appointment_id=appointment_id,
                target_status=target_status,
                reason=message.text or "",
                return_period=return_period,
                return_page=return_page,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_master_message_action_reply)(partner=partner)
            await message.answer(reply.text)
            return
        if not reply.wait_for_text:
            await state.clear()
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message(MasterChangeFlowState.waiting_for_text)
    async def master_change_text_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            await state.clear()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=message.from_user.id,
        )
        draft = MasterChangeDraft.from_state((await state.get_data()).get(MASTER_CHANGE_STATE_KEY))
        if contact is None or contact.user is None or draft is None:
            await state.clear()
            reply = await sync_to_async(build_master_change_action_failed_reply)(partner=partner)
            await message.answer(reply.text)
            return
        try:
            result = await sync_to_async(apply_master_change_input)(
                partner=partner,
                actor=contact.user,
                draft=draft,
                text=message.text or "",
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(build_master_change_action_failed_reply)(partner=partner)
            await message.answer(reply.text)
            return
        await _store_master_change_state(state=state, result_draft=result.draft, reply=result.reply)
        await message.answer(result.reply.text, reply_markup=result.reply.reply_markup)

    @router.callback_query(F.data.startswith(f"{MASTER_CHANGE_CALLBACK_PREFIX}:"))
    async def master_change_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=callback.from_user.id,
        )
        if contact is None or contact.user is None or callback.message is None:
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return
        draft = MasterChangeDraft.from_state((await state.get_data()).get(MASTER_CHANGE_STATE_KEY))
        try:
            result = await sync_to_async(master_change_result_from_callback)(
                partner=partner,
                actor=contact.user,
                data=callback.data or "",
                draft=draft,
            )
        except StaleMasterChangeButton:
            # A button from an older draft message: keep the current draft untouched.
            text = await sync_to_async(master_change_stale_button_text)(partner=partner)
            await callback.answer(text[:200], show_alert=True)
            return
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(build_master_change_action_failed_reply)(partner=partner)
        else:
            reply = result.reply
            await _store_master_change_state(state=state, result_draft=result.draft, reply=reply)
        await callback.message.edit_text(reply.text, reply_markup=reply.reply_markup)
        await callback.answer()

    @router.message(FailedNotificationMessageFlowState.waiting_for_text)
    async def failed_notification_message_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if message.from_user is None:
            await state.clear()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=message.from_user.id,
        )
        source_notification_id = _failed_notification_state_id(await state.get_data())
        if contact is None or contact.user is None or source_notification_id is None:
            await state.clear()
            reply = await sync_to_async(_invalid_failed_notification_action_reply)(partner=partner)
            await message.answer(reply.text)
            return

        try:
            if message.text is None:
                reply = await sync_to_async(build_failed_client_message_prompt_reply)(
                    partner=partner,
                    actor=contact.user,
                    source_notification_id=source_notification_id,
                    invalid_message=True,
                )
            else:
                reply = await sync_to_async(queue_failed_client_message_reply)(
                    partner=partner,
                    actor=contact.user,
                    source_notification_id=source_notification_id,
                    text=message.text,
                )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_failed_notification_action_reply)(partner=partner)
        else:
            if message.text is not None or not reply.wait_for_text:
                await state.clear()
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.message()
    async def fallback_client_menu_handler(
        message: Message,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        """Keep unmatched client input from ending in a silent bot response."""

        await state.clear()
        contact = await _master_contact_for_message(message=message, partner=partner)
        if contact is not None and contact.user is not None:
            reply = await sync_to_async(build_master_workspace_reply)(
                partner=partner,
                actor=contact.user,
            )
            await message.answer(reply.text, reply_markup=reply.reply_markup)
            return
        profile = await _client_profile_for_message(message=message, partner=partner)
        if profile is None:
            return
        reply = await sync_to_async(build_profile_main_reply)(
            partner=partner,
            client_profile=profile,
        )
        await message.answer(reply.text, reply_markup=reply.reply_markup)

    @router.callback_query(F.data.startswith(f"{BROADCAST_CALLBACK_PREFIX}:"))
    async def broadcast_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        profile = await _client_profile_for_callback(callback=callback, partner=partner)
        if profile is None or callback.message is None or callback.data is None:
            return

        try:
            reply = await sync_to_async(build_broadcast_action_reply)(
                partner=partner,
                client_profile=profile,
                callback_data=callback.data,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=profile.language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return

        if reply.starts_booking_flow:
            await _store_booking_state(
                state=state,
                selected_service_ids=(),
                summary_signature="",
            )
        else:
            await state.clear()
        # Broadcasts may contain a photo, so their original message is not a
        # reliable edit target. Open the selected flow in a fresh bot message.
        await callback.message.answer(reply.text, reply_markup=reply.reply_markup)
        await callback.answer()

    @router.callback_query(F.data.startswith(f"{BOOKING_CALLBACK_PREFIX}:"))
    async def booking_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if callback.data == f"{BOOKING_CALLBACK_PREFIX}:noop":
            await callback.answer()
            return

        profile = await _client_profile_for_callback(callback=callback, partner=partner)
        if profile is None or callback.message is None or callback.data is None:
            return

        booking_state = _booking_state_values(await state.get_data())
        try:
            result = await sync_to_async(_booking_reply_from_callback_data)(
                partner=partner,
                client_profile=profile,
                data=callback.data,
                selected_service_ids=booking_state.selected_service_ids,
                summary_signature=booking_state.summary_signature,
                client_comment=booking_state.client_comment,
                master_token=booking_state.master_token,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_booking_action_reply)(
                partner=partner,
                language=profile.language,
            )
        else:
            reply = result.reply
            await _apply_booking_result_to_state(
                state=state,
                previous=booking_state,
                result=result,
            )

        await callback.message.edit_text(reply.text, reply_markup=reply.reply_markup)
        await callback.answer()

    @router.callback_query(F.data.startswith(f"{MASTER_WORKSPACE_CALLBACK_PREFIX}:"))
    async def master_workspace_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if callback.data == f"{MASTER_WORKSPACE_CALLBACK_PREFIX}:noop":
            await callback.answer()
            return
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=callback.from_user.id,
        )
        if contact is None or contact.user is None:
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return
        if callback.message is None or callback.data is None:
            await callback.answer()
            return

        try:
            reply = await sync_to_async(master_workspace_reply_from_callback_data)(
                partner=partner,
                actor=contact.user,
                data=callback.data,
            )
        except (ValidationError, PermissionDenied):
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return

        await state.clear()
        if reply.wait_for_text and reply.appointment_id is not None:
            if getattr(reply, "input_mode", "") == MASTER_WORKSPACE_INPUT_PRIVATE_NOTE:
                await state.set_state(MasterWorkspacePrivateNoteFlowState.waiting_for_text)
            elif getattr(reply, "input_mode", "") == MASTER_WORKSPACE_INPUT_CORRECTION:
                await state.set_state(MasterWorkspaceCorrectionFlowState.waiting_for_text)
            elif getattr(reply, "input_mode", "") == MASTER_WORKSPACE_INPUT_LATE_ARRIVAL:
                await state.set_state(MasterWorkspaceLateArrivalFlowState.waiting_for_text)
            else:
                await state.set_state(MasterWorkspaceMessageFlowState.waiting_for_text)
            state_data = {
                MASTER_WORKSPACE_MESSAGE_APPOINTMENT_STATE_KEY: reply.appointment_id.hex,
                MASTER_WORKSPACE_MESSAGE_PERIOD_STATE_KEY: reply.return_period,
                MASTER_WORKSPACE_MESSAGE_PAGE_STATE_KEY: reply.return_page,
            }
            if getattr(reply, "input_value", ""):
                state_data[MASTER_WORKSPACE_CORRECTION_TARGET_STATE_KEY] = reply.input_value
            await state.set_data(state_data)
        await callback.message.edit_text(reply.text, reply_markup=reply.reply_markup)
        await callback.answer()

    @router.callback_query(F.data.startswith(f"{PROFILE_CALLBACK_PREFIX}:"))
    async def profile_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if callback.data == f"{PROFILE_CALLBACK_PREFIX}:noop":
            await callback.answer()
            return

        profile = await _client_profile_for_callback(callback=callback, partner=partner)
        if profile is None or callback.message is None or callback.data is None:
            return

        try:
            reply = await sync_to_async(_profile_reply_from_callback_data)(
                partner=partner,
                client_profile=profile,
                data=callback.data,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(_invalid_profile_action_reply)(
                partner=partner,
                language=profile.language,
            )
        else:
            if callback.data == f"{PROFILE_CALLBACK_PREFIX}:contact":
                await state.set_state(ClientMessageState.waiting_for_text)
            elif edit_state := _profile_edit_state_for_callback(callback.data):
                await state.set_state(edit_state)
            else:
                await state.clear()

        await callback.message.edit_text(reply.text, reply_markup=reply.reply_markup)
        await callback.answer()

    @router.callback_query(F.data.startswith(f"{MASTER_MESSAGE_CALLBACK_PREFIX}:"))
    async def master_message_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=callback.from_user.id,
        )
        if contact is None or contact.user is None:
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return
        if callback.message is None or callback.data is None:
            await callback.answer()
            return

        try:
            result = await sync_to_async(_master_message_result_from_callback_data)(
                partner=partner,
                actor=contact.user,
                data=callback.data,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return

        if result.wait_for_text and result.source_message_id is not None:
            await _store_master_message_state(
                state=state,
                source_message_id=result.source_message_id,
            )
            await callback.message.answer(
                result.reply.text,
                reply_markup=result.reply.reply_markup,
            )
        else:
            await state.clear()
            await callback.message.edit_text(
                result.reply.text,
                reply_markup=result.reply.reply_markup,
            )
        await callback.answer()

    @router.callback_query(F.data.startswith(f"{FAILED_NOTIFICATION_CALLBACK_PREFIX}:"))
    async def failed_notification_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=callback.from_user.id,
        )
        if contact is None or contact.user is None:
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return
        if callback.message is None or callback.data is None:
            await callback.answer()
            return

        try:
            result = await sync_to_async(_failed_notification_result_from_callback_data)(
                partner=partner,
                actor=contact.user,
                data=callback.data,
                deliver=deliver_scheduled_notification,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return

        if result.wait_for_text and result.source_notification_id is not None:
            await _store_failed_notification_state(
                state=state,
                source_notification_id=result.source_notification_id,
            )
            await callback.message.answer(
                result.reply.text,
                reply_markup=result.reply.reply_markup,
            )
        elif result.send_new_message:
            await state.clear()
            await callback.message.answer(
                result.reply.text,
                reply_markup=result.reply.reply_markup,
            )
        else:
            await state.clear()
            await callback.message.edit_text(
                result.reply.text,
                reply_markup=result.reply.reply_markup,
            )
        await callback.answer()

    @router.callback_query(F.data.startswith(f"{MASTER_RESCHEDULE_CALLBACK_PREFIX}:"))
    async def master_reschedule_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if callback.data == f"{MASTER_RESCHEDULE_CALLBACK_PREFIX}:noop":
            await callback.answer()
            return

        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=callback.from_user.id,
        )
        if contact is None or contact.user is None:
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return
        if callback.message is None or callback.data is None:
            await callback.answer()
            return

        proposal_state = _master_proposal_state_values(await state.get_data())
        try:
            result = await sync_to_async(_master_reschedule_result_from_data)(
                partner=partner,
                actor=contact.user,
                data=callback.data,
                proposal_state=proposal_state,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(build_master_reschedule_action_failed_reply)(
                partner=partner,
            )
        else:
            reply = result.reply
            if result.keep_proposal_state and result.appointment_id is not None:
                await _store_master_proposal_state(
                    state=state,
                    appointment_id=result.appointment_id,
                    selected_start_ats=result.selected_start_ats,
                )
            else:
                await state.clear()

        await callback.message.edit_text(reply.text, reply_markup=reply.reply_markup)
        await callback.answer()

    @router.callback_query(F.data.startswith(f"{MASTER_REQUEST_CALLBACK_PREFIX}:"))
    async def master_request_callback_handler(
        callback: CallbackQuery,
        partner: Partner,
        state: FSMContext,
    ) -> None:
        if callback.data == f"{MASTER_REQUEST_CALLBACK_PREFIX}:noop":
            await callback.answer()
            return

        contact = await sync_to_async(staff_contact_for_user)(
            partner=partner,
            telegram_user_id=callback.from_user.id,
        )
        if contact is None or contact.user is None:
            rendered = await sync_to_async(render_content_template)(
                partner=partner,
                key="error.invalid_action",
                language=partner.default_language,
            )
            await callback.answer(rendered.body[:200], show_alert=True)
            return
        if callback.message is None or callback.data is None:
            await callback.answer()
            return

        proposal_state = _master_proposal_state_values(await state.get_data())
        try:
            result = await sync_to_async(_master_callback_result_from_data)(
                partner=partner,
                actor=contact.user,
                data=callback.data,
                proposal_state=proposal_state,
            )
        except (ValidationError, PermissionDenied):
            await state.clear()
            reply = await sync_to_async(build_master_booking_request_action_failed_reply)(
                partner=partner,
                appointment_id=_master_request_id_from_callback(callback.data),
                actor=contact.user,
            )
        else:
            reply = result.reply
            if result.keep_proposal_state and result.appointment_id is not None:
                await _store_master_proposal_state(
                    state=state,
                    appointment_id=result.appointment_id,
                    selected_start_ats=result.selected_start_ats,
                )
            else:
                await state.clear()

        await callback.message.edit_text(reply.text, reply_markup=reply.reply_markup)
        await callback.answer()

    @router.errors()
    async def unexpected_error_handler(event: ErrorEvent, **data) -> bool:
        """Tell the user something went wrong instead of failing silently.

        Only the exception class is logged: the message may contain client text,
        phones, or Telegram payload fragments.
        """

        logger.error(
            "Partner bot handler failed: %s",
            type(event.exception).__name__,
        )
        partner = data.get("partner")
        await _answer_generic_error(update=event.update, partner=partner)
        return True

    return router


async def _answer_generic_error(*, update, partner) -> None:
    message = update.message
    callback = update.callback_query
    user = (message.from_user if message else None) or (callback.from_user if callback else None)
    language = await sync_to_async(_generic_error_language)(
        partner=partner,
        telegram_user_id=user.id if user else None,
    )
    text = system_text("error.generic", language)
    with suppress(Exception):
        if callback is not None:
            await callback.answer()
            if callback.message is not None:
                await callback.message.answer(text)
        elif message is not None:
            await message.answer(text)


def _generic_error_language(*, partner, telegram_user_id: int | None) -> str:
    if partner is None:
        return DEFAULT_TEMPLATE_LANGUAGE
    if telegram_user_id is not None:
        language = (
            ClientProfile.objects.filter(
                partner=partner,
                telegram_identity__telegram_user_id=telegram_user_id,
            )
            .values_list("language", flat=True)
            .first()
        )
        if language:
            return language
    return partner.default_language or DEFAULT_TEMPLATE_LANGUAGE


def _booking_reply_from_callback_data(
    *,
    partner: Partner,
    client_profile,
    data: str,
    selected_service_ids: tuple[UUID, ...] = (),
    summary_signature: str = "",
    client_comment: str = "",
    master_token: str = "",
) -> BookingCallbackResult:
    parts = data.split(":")
    if len(parts) < 2 or parts[0] != BOOKING_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})

    action = parts[1]
    language = client_profile.language
    # Salons (SALONS_PLAN.md): "" for one working master, else the salon's booking order.
    flow = salon_booking_flow(partner)
    master_first = flow == PartnerScheduleSettings.BookingFlow.MASTER_FIRST
    chosen = (
        master_choice_from_token(partner=partner, token=master_token) if flow else FIRST_MASTER
    )
    master_chosen = chosen.resource is not None or chosen.any_master
    # Service first keeps the whole catalog; master first shows the chosen master's part.
    catalog_master = chosen if master_first else FIRST_MASTER
    # Changing services in service-first order drops the master: they may not do the new set.
    reset_master = "" if flow and not master_first else None

    if action == "masters" and len(parts) == 3:
        if not flow:
            raise ValidationError({"callback": "Unsupported callback."})
        return BookingCallbackResult(
            reply=_booking_masters_step(
                partner=partner,
                language=language,
                master_first=master_first,
                selected_service_ids=selected_service_ids,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
    if action == "master" and len(parts) == 3:
        if not flow:
            raise ValidationError({"callback": "Unsupported callback."})
        choice = master_choice_from_token(partner=partner, token=parts[2])
        if choice.any_master and not effective_schedule_settings(partner).offer_any_master:
            raise ValidationError({"callback": "Any master is not offered."})
        fits = bool(selected_service_ids) and master_does_services(
            partner=partner, master=choice, selected_service_ids=selected_service_ids
        )
        if master_first:
            if not fits:
                return BookingCallbackResult(
                    reply=build_booking_categories_reply(
                        partner=partner, language=language, master=choice
                    ),
                    selected_service_ids=(),
                    client_comment="",
                    master_token=parts[2],
                )
            current_signature = booking_selection_signature(
                partner=partner, selected_service_ids=selected_service_ids
            )
            return BookingCallbackResult(
                reply=build_booking_summary_reply(
                    partner=partner,
                    selected_service_ids=selected_service_ids,
                    language=language,
                    master=choice,
                ),
                selected_service_ids=selected_service_ids,
                summary_signature=current_signature,
                master_token=parts[2],
            )
        if not selected_service_ids:
            return BookingCallbackResult(
                reply=build_booking_categories_reply(partner=partner, language=language),
                selected_service_ids=(),
                master_token="",
            )
        if not fits:
            return BookingCallbackResult(
                reply=_booking_masters_step(
                    partner=partner,
                    language=language,
                    master_first=False,
                    selected_service_ids=selected_service_ids,
                ),
                selected_service_ids=selected_service_ids,
                summary_signature=summary_signature,
                master_token="",
            )
        review_result = _booking_selection_review_result(
            partner=partner,
            language=language,
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
        if review_result is not None:
            return review_result
        return BookingCallbackResult(
            reply=build_booking_dates_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                language=language,
                master=choice,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
            master_token=parts[2],
        )
    if action == "cat" and len(parts) == 3:
        if master_first and not master_chosen:
            return BookingCallbackResult(
                reply=_booking_masters_step(
                    partner=partner,
                    language=language,
                    master_first=True,
                    selected_service_ids=selected_service_ids,
                ),
                selected_service_ids=selected_service_ids,
                summary_signature=summary_signature,
            )
        return BookingCallbackResult(
            reply=build_booking_categories_reply(
                partner=partner,
                language=language,
                page=parse_page_token(parts[2]),
                selected_service_ids=selected_service_ids,
                master=catalog_master,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
    if action == "svc" and len(parts) == 4:
        return BookingCallbackResult(
            reply=build_booking_services_reply(
                partner=partner,
                category_id=parse_uuid_token(parts[2]),
                language=language,
                page=parse_page_token(parts[3]),
                selected_service_ids=selected_service_ids,
                master=catalog_master,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
    if action == "toggle" and len(parts) == 4:
        change = toggle_booking_service_selection(
            partner=partner,
            selected_service_ids=selected_service_ids,
            service_id=parse_uuid_token(parts[2]),
        )
        return BookingCallbackResult(
            reply=build_booking_services_reply(
                partner=partner,
                category_id=change.category_id,
                language=language,
                page=parse_page_token(parts[3]),
                selected_service_ids=change.selected_service_ids,
                master=catalog_master,
            ),
            selected_service_ids=change.selected_service_ids,
            master_token=reset_master,
        )
    if action == "clear" and len(parts) == 4:
        category_id = parse_uuid_token(parts[2])
        return BookingCallbackResult(
            reply=build_booking_services_reply(
                partner=partner,
                category_id=category_id,
                language=language,
                page=parse_page_token(parts[3]),
                master=catalog_master,
            ),
            selected_service_ids=(),
            client_comment="",
            master_token=reset_master,
        )
    if action == "clearcat" and len(parts) == 3:
        return BookingCallbackResult(
            reply=build_booking_categories_reply(
                partner=partner,
                language=language,
                page=parse_page_token(parts[2]),
                master=catalog_master,
            ),
            selected_service_ids=(),
            client_comment="",
            master_token=reset_master,
        )
    if action == "restart" and len(parts) == 3:
        if master_first:
            reply = build_booking_start_reply(partner=partner, language=language)
        else:
            reply = build_booking_categories_reply(
                partner=partner,
                language=language,
                page=parse_page_token(parts[2]),
            )
        return BookingCallbackResult(
            reply=reply,
            selected_service_ids=(),
            client_comment="",
            master_token="",
        )
    if action == "sum" and len(parts) == 3:
        current_signature = booking_selection_signature(
            partner=partner,
            selected_service_ids=selected_service_ids,
        )
        selection_changed = bool(summary_signature and current_signature != summary_signature)
        return BookingCallbackResult(
            reply=build_booking_summary_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                language=language,
                page=parse_page_token(parts[2]),
                selection_changed=selection_changed,
                master=chosen,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=current_signature,
        )
    if action == "remove" and len(parts) == 4:
        selection_changed = False
        if summary_signature:
            selection_changed = (
                booking_selection_signature(
                    partner=partner,
                    selected_service_ids=selected_service_ids,
                )
                != summary_signature
            )
        updated_ids = remove_booking_service_selection(
            selected_service_ids=selected_service_ids,
            service_id=parse_uuid_token(parts[2]),
        )
        if not updated_ids:
            return BookingCallbackResult(
                reply=build_booking_categories_reply(
                    partner=partner, language=language, master=catalog_master
                ),
                selected_service_ids=(),
                client_comment="",
                master_token=reset_master,
            )
        current_signature = booking_selection_signature(
            partner=partner,
            selected_service_ids=updated_ids,
        )
        return BookingCallbackResult(
            reply=build_booking_summary_reply(
                partner=partner,
                selected_service_ids=updated_ids,
                language=language,
                page=parse_page_token(parts[3]),
                selection_changed=selection_changed,
                master=chosen,
            ),
            selected_service_ids=updated_ids,
            summary_signature=current_signature,
        )

    if action in {
        "dates",
        "months",
        "month",
        "slots",
        "final",
        "comment",
        "uncomment",
        "create",
    }:
        review_result = _booking_selection_review_result(
            partner=partner,
            language=language,
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
        if review_result is not None:
            return review_result

    if action in {"dates", "months", "month", "slots"} and flow and not master_chosen:
        # A salon picks the master before the calendar: whose time is being shown.
        return BookingCallbackResult(
            reply=_booking_masters_step(
                partner=partner,
                language=language,
                master_first=master_first,
                selected_service_ids=selected_service_ids,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )

    if action == "dates" and len(parts) == 3:
        return BookingCallbackResult(
            reply=build_booking_dates_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                language=language,
                page=parse_page_token(parts[2]),
                master=chosen,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
    if action == "months" and len(parts) == 3:
        return BookingCallbackResult(
            reply=build_booking_months_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                language=language,
                page=parse_page_token(parts[2]),
                master=chosen,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
    if action == "month" and len(parts) == 4:
        return BookingCallbackResult(
            reply=build_booking_month_dates_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                month_start=parse_month_token(parts[2]),
                language=language,
                page=parse_page_token(parts[3]),
                master=chosen,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )
    if action == "slots" and len(parts) == 5:
        return BookingCallbackResult(
            reply=build_booking_slots_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                local_date=parse_date_token(parts[2]),
                language=language,
                page=parse_page_token(parts[3]),
                date_source=parts[4],
                master=chosen,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
        )

    # After a slot: the concrete master (the chosen one, or the slot's under "any master")
    # travels as an optional fifth callback part.
    if action in {"final", "comment", "uncomment", "create"} and len(parts) in {4, 5}:
        slot_token = parts[4] if len(parts) == 5 else None
        slot_master = slot_master_from_token(partner=partner, token=slot_token, chosen=chosen)
        start_at = parse_timestamp_token(parts[2])
        date_source = parts[3]
    if action == "final" and len(parts) in {4, 5}:
        return BookingCallbackResult(
            reply=build_booking_final_confirm_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                start_at=start_at,
                language=language,
                date_source=date_source,
                client_comment=client_comment,
                master=slot_master,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
            client_comment=client_comment,
        )
    if action == "comment" and len(parts) in {4, 5}:
        return BookingCallbackResult(
            reply=build_booking_comment_prompt_reply(
                partner=partner,
                start_at=start_at,
                language=language,
                date_source=date_source,
                client_comment=client_comment,
                master=slot_master,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
            input_mode=BOOKING_INPUT_COMMENT,
            pending_start_at=start_at,
            date_source=date_source,
            pending_master_token=slot_token or "",
        )
    if action == "uncomment" and len(parts) in {4, 5}:
        return BookingCallbackResult(
            reply=build_booking_final_confirm_reply(
                partner=partner,
                selected_service_ids=selected_service_ids,
                start_at=start_at,
                language=language,
                date_source=date_source,
                master=slot_master,
            ),
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
            client_comment="",
        )
    if action == "create" and len(parts) in {4, 5}:
        validate_date_source_token(
            date_source=date_source,
            local_date=to_partner_time(start_at, partner.timezone).date(),
        )
        if booking_requires_phone(partner=partner, client_profile=client_profile):
            return BookingCallbackResult(
                reply=build_booking_required_phone_reply(
                    partner=partner,
                    start_at=start_at,
                    language=language,
                    date_source=date_source,
                    master=slot_master,
                ),
                selected_service_ids=selected_service_ids,
                summary_signature=summary_signature,
                input_mode=BOOKING_INPUT_PHONE,
                pending_start_at=start_at,
                date_source=date_source,
                pending_master_token=slot_token or "",
            )
        try:
            reply = confirm_booking_reply(
                partner=partner,
                client_profile=client_profile,
                selected_service_ids=selected_service_ids,
                start_at=start_at,
                language=language,
                client_comment=client_comment,
                master=slot_master,
            )
        except (ValidationError, PermissionDenied) as exc:
            if "start_at" not in getattr(exc, "message_dict", {}):
                raise
            return BookingCallbackResult(
                reply=build_booking_slot_taken_reply(
                    partner=partner,
                    start_at=start_at,
                    language=language,
                    date_source=date_source,
                ),
                selected_service_ids=selected_service_ids,
                summary_signature=summary_signature,
            )
        return BookingCallbackResult(
            reply=reply,
            selected_service_ids=selected_service_ids,
            summary_signature=summary_signature,
            complete=True,
        )

    raise ValidationError({"callback": "Unsupported callback."})


def _booking_masters_step(
    *,
    partner: Partner,
    language: str,
    master_first: bool,
    selected_service_ids: tuple[UUID, ...],
):
    """The master list: all masters first, or those doing the chosen services after."""

    if master_first:
        back = f"{BOOKING_CALLBACK_PREFIX}:sum:1" if selected_service_ids else ""
        return build_booking_masters_reply(
            partner=partner, language=language, master_first=True, back_callback=back
        )
    if not selected_service_ids:
        return build_booking_categories_reply(partner=partner, language=language)
    return build_booking_masters_reply(
        partner=partner, language=language, selected_service_ids=selected_service_ids
    )


def _booking_selection_review_result(
    *,
    partner: Partner,
    language: str,
    selected_service_ids: tuple[UUID, ...],
    summary_signature: str,
) -> BookingCallbackResult | None:
    current_signature = booking_selection_signature(
        partner=partner,
        selected_service_ids=selected_service_ids,
    )
    if current_signature == summary_signature:
        return None
    return BookingCallbackResult(
        reply=build_booking_summary_reply(
            partner=partner,
            selected_service_ids=selected_service_ids,
            language=language,
            selection_changed=True,
        ),
        selected_service_ids=selected_service_ids,
        summary_signature=current_signature,
    )


def _booking_reply_from_comment_input(
    *,
    partner: Partner,
    client_profile,
    booking_state: BookingStateValues,
    text: str,
) -> BookingCallbackResult:
    """Return the refreshed final confirmation after validating a comment message."""

    comment = normalize_booking_comment(text)
    result = _booking_reply_from_callback_data(
        partner=partner,
        client_profile=client_profile,
        data=_pending_booking_callback("final", booking_state),
        selected_service_ids=booking_state.selected_service_ids,
        summary_signature=booking_state.summary_signature,
        client_comment=comment,
        master_token=booking_state.master_token,
    )
    return result


def _booking_reply_from_phone_input(
    *,
    partner: Partner,
    client_profile,
    booking_state: BookingStateValues,
    phone: str,
) -> BookingCallbackResult:
    """Save a client-supplied phone, then resume the already-confirmed booking."""

    updated_profile = update_client_profile_phone_from_telegram(
        client_profile=client_profile,
        phone=phone,
    )
    return _booking_reply_from_callback_data(
        partner=partner,
        client_profile=updated_profile,
        data=_pending_booking_callback("create", booking_state),
        selected_service_ids=booking_state.selected_service_ids,
        summary_signature=booking_state.summary_signature,
        client_comment=booking_state.client_comment,
        master_token=booking_state.master_token,
    )


def _pending_booking_callback(action: str, booking_state: BookingStateValues) -> str:
    if booking_state.pending_start_at is None or not booking_state.date_source:
        raise ValidationError({"callback": "Pending booking input has expired."})
    timestamp = int(booking_state.pending_start_at.timestamp())
    data = f"{BOOKING_CALLBACK_PREFIX}:{action}:{timestamp}:{booking_state.date_source}"
    if booking_state.pending_master_token:
        data = f"{data}:{booking_state.pending_master_token}"
    return data


def _pending_master(*, partner: Partner, booking_state: BookingStateValues):
    try:
        return master_choice_from_token(
            partner=partner, token=booking_state.pending_master_token
        )
    except (ValidationError, PermissionDenied):
        return FIRST_MASTER


def _booking_comment_prompt_from_state(
    *, partner: Partner, language: str, booking_state: BookingStateValues
):
    return build_booking_comment_prompt_reply(
        partner=partner,
        start_at=booking_state.pending_start_at,
        language=language,
        date_source=booking_state.date_source,
        client_comment=booking_state.client_comment,
        master=_pending_master(partner=partner, booking_state=booking_state),
    )


def _booking_phone_prompt_from_state(
    *, partner: Partner, language: str, booking_state: BookingStateValues
):
    return build_booking_required_phone_reply(
        partner=partner,
        start_at=booking_state.pending_start_at,
        language=language,
        date_source=booking_state.date_source,
        master=_pending_master(partner=partner, booking_state=booking_state),
    )


def _invalid_booking_action_reply(*, partner: Partner, language: str):
    rendered = render_content_template(
        partner=partner,
        key="booking.selection_changed",
        language=language,
    )
    categories = build_booking_start_reply(partner=partner, language=language)
    return BotBookingReply(
        text=f"{rendered.body}\n\n{categories.text}",
        reply_markup=categories.reply_markup,
    )


def _profile_reply_from_callback_data(*, partner: Partner, client_profile, data: str):
    parts = data.split(":")
    if len(parts) < 2 or parts[0] != PROFILE_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})

    action = parts[1]
    if action == "main" and len(parts) == 2:
        return build_profile_main_reply(partner=partner, client_profile=client_profile)
    if action == "contact" and len(parts) == 2:
        return build_contact_master_prompt_reply(
            partner=partner,
            client_profile=client_profile,
        )
    if action == "edit" and len(parts) == 2:
        return build_profile_edit_reply(
            partner=partner,
            client_profile=client_profile,
        )
    if action == "edit" and len(parts) == 3:
        return build_profile_edit_prompt_reply(
            partner=partner,
            client_profile=client_profile,
            field=parts[2],
        )
    if action == "editclear" and len(parts) == 3:
        return clear_profile_field_reply(
            partner=partner,
            client_profile=client_profile,
            field=parts[2],
        )
    if action == "marketing" and len(parts) == 2:
        return build_marketing_preferences_reply(
            partner=partner,
            client_profile=client_profile,
        )
    if action == "marketing" and len(parts) == 3:
        if parts[2] not in {"0", "1"}:
            raise ValidationError({"callback": "Invalid marketing preference."})
        return set_marketing_preference_reply(
            partner=partner,
            client_profile=client_profile,
            opt_out=parts[2] == "1",
        )
    if action == "penalties" and len(parts) == 3:
        return build_profile_penalties_reply(
            partner=partner,
            client_profile=client_profile,
            page=parse_profile_page_token(parts[2]),
        )
    if action == "future" and len(parts) == 3:
        return build_future_appointments_reply(
            partner=partner,
            client_profile=client_profile,
            page=parse_profile_page_token(parts[2]),
        )
    if action == "history" and len(parts) == 3:
        return build_appointment_history_reply(
            partner=partner,
            client_profile=client_profile,
            page=parse_profile_page_token(parts[2]),
        )
    if action == "details" and len(parts) == 5:
        return_action = parts[3]
        _validate_profile_return_action(return_action)
        return build_appointment_details_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=parse_profile_uuid_token(parts[2]),
            return_action=return_action,
            return_page=parse_profile_page_token(parts[4]),
        )
    if action == "cancel" and len(parts) == 5:
        return_action = parts[3]
        _validate_profile_return_action(return_action)
        return build_cancel_appointment_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=parse_profile_uuid_token(parts[2]),
            return_action=return_action,
            return_page=parse_profile_page_token(parts[4]),
        )
    if action == "cancelgo" and len(parts) == 6:
        return_action = parts[3]
        _validate_profile_return_action(return_action)
        if parts[5] not in {"0", "1"}:
            raise ValidationError({"callback": "Invalid cancellation confirmation."})
        return confirm_cancel_appointment_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=parse_profile_uuid_token(parts[2]),
            return_action=return_action,
            return_page=parse_profile_page_token(parts[4]),
            accept_late_penalty=parts[5] == "1",
        )
    if action == "rsd" and len(parts) == 5:
        return build_reschedule_dates_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=parse_profile_uuid_token(parts[2]),
            return_page=parse_profile_page_token(parts[3]),
            page=parse_profile_page_token(parts[4]),
        )
    if action == "rss" and len(parts) == 6:
        return build_reschedule_slots_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=parse_profile_uuid_token(parts[2]),
            local_date=parse_date_token(parts[3]),
            return_page=parse_profile_page_token(parts[4]),
            page=parse_profile_page_token(parts[5]),
        )
    if action == "rsf" and len(parts) == 5:
        return build_reschedule_final_confirm_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=parse_profile_uuid_token(parts[2]),
            start_at=parse_timestamp_token(parts[3]),
            return_page=parse_profile_page_token(parts[4]),
        )
    if action == "rsg" and len(parts) == 5:
        return confirm_reschedule_reply(
            partner=partner,
            client_profile=client_profile,
            appointment_id=parse_profile_uuid_token(parts[2]),
            start_at=parse_timestamp_token(parts[3]),
            return_page=parse_profile_page_token(parts[4]),
        )
    if action == "pad" and len(parts) == 6:
        return build_requested_alternative_dates_reply(
            partner=partner,
            client_profile=client_profile,
            proposal_id=parse_profile_uuid_token(parts[2]),
            return_action=parse_return_action_token(parts[3]),
            return_page=parse_profile_page_token(parts[4]),
            page=parse_profile_page_token(parts[5]),
        )
    if action == "pas" and len(parts) == 7:
        return build_requested_alternative_slots_reply(
            partner=partner,
            client_profile=client_profile,
            proposal_id=parse_profile_uuid_token(parts[2]),
            local_date=parse_date_token(parts[3]),
            return_action=parse_return_action_token(parts[4]),
            return_page=parse_profile_page_token(parts[5]),
            page=parse_profile_page_token(parts[6]),
        )
    if action == "paf" and len(parts) == 6:
        return build_requested_alternative_final_confirm_reply(
            partner=partner,
            client_profile=client_profile,
            proposal_id=parse_profile_uuid_token(parts[2]),
            start_at=parse_timestamp_token(parts[3]),
            return_action=parse_return_action_token(parts[4]),
            return_page=parse_profile_page_token(parts[5]),
        )
    if action == "pag" and len(parts) == 6:
        return confirm_requested_alternative_reply(
            partner=partner,
            client_profile=client_profile,
            proposal_id=parse_profile_uuid_token(parts[2]),
            start_at=parse_timestamp_token(parts[3]),
            return_action=parse_return_action_token(parts[4]),
            return_page=parse_profile_page_token(parts[5]),
        )
    if action == "proposal" and len(parts) == 5:
        return_action = parts[3]
        _validate_profile_return_action(return_action)
        return build_appointment_proposal_reply(
            partner=partner,
            client_profile=client_profile,
            proposal_id=parse_profile_uuid_token(parts[2]),
            return_action=return_action,
            return_page=parse_profile_page_token(parts[4]),
        )
    if action == "proposalgo" and len(parts) == 5:
        return_action = parts[3]
        _validate_profile_return_action(return_action)
        return accept_appointment_proposal_reply(
            partner=partner,
            client_profile=client_profile,
            option_id=parse_profile_integer_token(parts[2]),
            return_action=return_action,
            return_page=parse_profile_page_token(parts[4]),
        )
    if action == "proposalno" and len(parts) == 5:
        return_action = parts[3]
        _validate_profile_return_action(return_action)
        return decline_appointment_proposal_reply(
            partner=partner,
            client_profile=client_profile,
            proposal_id=parse_profile_uuid_token(parts[2]),
            return_action=return_action,
            return_page=parse_profile_page_token(parts[4]),
        )
    if action == "lang" and len(parts) == 2:
        return build_profile_language_reply(partner=partner, client_profile=client_profile)
    if action == "langset" and len(parts) == 3:
        return set_profile_language_reply(
            partner=partner,
            client_profile=client_profile,
            language=parts[2],
        )

    raise ValidationError({"callback": "Unsupported callback."})


def _master_reschedule_result_from_data(
    *,
    partner: Partner,
    actor,
    data: str,
    proposal_state: MasterProposalStateValues | None = None,
) -> MasterRescheduleCallbackResult:
    parts = data.split(":")
    if len(parts) < 3 or parts[0] != MASTER_RESCHEDULE_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})

    appointment_id = parse_master_request_appointment_id(parts[2])
    proposal_state = proposal_state or MasterProposalStateValues()
    selected_start_ats = (
        proposal_state.selected_start_ats if proposal_state.appointment_id == appointment_id else ()
    )
    action = parts[1]
    if action == "d" and len(parts) == 4:
        return MasterRescheduleCallbackResult(
            reply=build_master_reschedule_dates_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                selected_start_ats=selected_start_ats,
                page=parse_master_proposal_page_token(parts[3]),
            ),
            appointment_id=appointment_id,
            selected_start_ats=selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "s" and len(parts) == 5:
        return MasterRescheduleCallbackResult(
            reply=build_master_reschedule_slots_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                local_date=parse_master_proposal_date_token(parts[3]),
                selected_start_ats=selected_start_ats,
                page=parse_master_proposal_page_token(parts[4]),
            ),
            appointment_id=appointment_id,
            selected_start_ats=selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "t" and len(parts) == 6:
        selection = toggle_master_reschedule_slot_reply(
            partner=partner,
            actor=actor,
            appointment_id=appointment_id,
            start_at=parse_master_proposal_timestamp_token(parts[3]),
            local_date=parse_master_proposal_date_token(parts[4]),
            selected_start_ats=selected_start_ats,
            page=parse_master_proposal_page_token(parts[5]),
        )
        return MasterRescheduleCallbackResult(
            reply=selection.reply,
            appointment_id=appointment_id,
            selected_start_ats=selection.selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "v" and len(parts) == 3:
        return MasterRescheduleCallbackResult(
            reply=build_master_reschedule_review_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                selected_start_ats=selected_start_ats,
            ),
            appointment_id=appointment_id,
            selected_start_ats=selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "g" and len(parts) == 3:
        return MasterRescheduleCallbackResult(
            reply=send_master_reschedule_proposal_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                selected_start_ats=selected_start_ats,
            )
        )
    raise ValidationError({"callback": "Unsupported callback."})


def _master_callback_result_from_data(
    *,
    partner: Partner,
    actor,
    data: str,
    proposal_state: MasterProposalStateValues | None = None,
) -> MasterCallbackResult:
    parts = data.split(":")
    if len(parts) < 3 or parts[0] != MASTER_REQUEST_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})

    appointment_id = parse_master_request_appointment_id(parts[2])
    proposal_state = proposal_state or MasterProposalStateValues()
    selected_start_ats = (
        proposal_state.selected_start_ats if proposal_state.appointment_id == appointment_id else ()
    )
    action = parts[1]
    if action == "view" and len(parts) == 3:
        return MasterCallbackResult(
            reply=build_master_booking_request_reply(
                partner=partner,
                appointment_id=appointment_id,
                actor=actor,
            )
        )
    if action == "confirm" and len(parts) == 3:
        return MasterCallbackResult(
            reply=confirm_master_booking_request_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
            )
        )
    if action == "decline" and len(parts) == 3:
        return MasterCallbackResult(
            reply=build_master_booking_request_decline_reply(
                partner=partner,
                appointment_id=appointment_id,
                actor=actor,
            )
        )
    if action == "declinego" and len(parts) == 3:
        return MasterCallbackResult(
            reply=decline_master_booking_request_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
            )
        )
    if action == "propose" and len(parts) == 3:
        return MasterCallbackResult(
            reply=build_master_requested_alternative_dates_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
            ),
            appointment_id=appointment_id,
            keep_proposal_state=True,
        )
    if action == "pdates" and len(parts) == 4:
        return MasterCallbackResult(
            reply=build_master_requested_alternative_dates_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                selected_start_ats=selected_start_ats,
                page=parse_master_proposal_page_token(parts[3]),
            ),
            appointment_id=appointment_id,
            selected_start_ats=selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "pslots" and len(parts) == 5:
        return MasterCallbackResult(
            reply=build_master_requested_alternative_slots_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                local_date=parse_master_proposal_date_token(parts[3]),
                selected_start_ats=selected_start_ats,
                page=parse_master_proposal_page_token(parts[4]),
            ),
            appointment_id=appointment_id,
            selected_start_ats=selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "ptoggle" and len(parts) == 5:
        selection = toggle_master_requested_alternative_slot_reply(
            partner=partner,
            actor=actor,
            appointment_id=appointment_id,
            start_at=parse_master_proposal_timestamp_token(parts[3]),
            selected_start_ats=selected_start_ats,
            page=parse_master_proposal_page_token(parts[4]),
        )
        return MasterCallbackResult(
            reply=selection.reply,
            appointment_id=appointment_id,
            selected_start_ats=selection.selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "preview" and len(parts) == 3:
        return MasterCallbackResult(
            reply=build_master_requested_alternative_review_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                selected_start_ats=selected_start_ats,
            ),
            appointment_id=appointment_id,
            selected_start_ats=selected_start_ats,
            keep_proposal_state=True,
        )
    if action == "psend" and len(parts) == 3:
        return MasterCallbackResult(
            reply=send_master_requested_alternative_proposal_reply(
                partner=partner,
                actor=actor,
                appointment_id=appointment_id,
                selected_start_ats=selected_start_ats,
            )
        )
    raise ValidationError({"callback": "Unsupported callback."})


def _master_reply_from_callback_data(*, partner: Partner, actor, data: str) -> BotMasterReply:
    """Compatibility helper for stateless master actions and focused adapter tests."""

    return _master_callback_result_from_data(
        partner=partner,
        actor=actor,
        data=data,
    ).reply


def _master_message_result_from_callback_data(
    *,
    partner: Partner,
    actor,
    data: str,
) -> MasterMessageCallbackResult:
    """Resolve one master messaging callback inside trusted partner scope."""

    parts = data.split(":")
    if len(parts) != 3 or parts[0] != MASTER_MESSAGE_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})
    source_message_id = parse_master_message_id(parts[2])
    if parts[1] == "reply":
        return MasterMessageCallbackResult(
            reply=build_master_conversation_reply_prompt(
                partner=partner,
                actor=actor,
                source_message_id=source_message_id,
            ),
            source_message_id=source_message_id,
            wait_for_text=True,
        )
    if parts[1] == "cancel":
        return MasterMessageCallbackResult(
            reply=cancel_master_conversation_reply(
                partner=partner,
                actor=actor,
                source_message_id=source_message_id,
            )
        )
    raise ValidationError({"callback": "Unsupported callback."})


def _failed_notification_result_from_callback_data(
    *,
    partner: Partner,
    actor,
    data: str,
    deliver=deliver_scheduled_notification,
) -> FailedNotificationCallbackResult:
    """Resolve one failed-reminder action inside trusted partner scope."""

    parts = data.split(":")
    if len(parts) != 3 or parts[0] != FAILED_NOTIFICATION_CALLBACK_PREFIX:
        raise ValidationError({"callback": "Unsupported callback."})
    source_notification_id = parse_failed_notification_id(parts[2])
    action = parts[1]
    if action == "retry":
        return FailedNotificationCallbackResult(
            reply=retry_failed_client_reminder_reply(
                partner=partner,
                actor=actor,
                source_notification_id=source_notification_id,
                deliver=deliver,
            )
        )
    if action == "client":
        return FailedNotificationCallbackResult(
            reply=build_failed_client_summary_reply(
                partner=partner,
                actor=actor,
                source_notification_id=source_notification_id,
            ),
            send_new_message=True,
        )
    if action == "message":
        reply = build_failed_client_message_prompt_reply(
            partner=partner,
            actor=actor,
            source_notification_id=source_notification_id,
        )
        return FailedNotificationCallbackResult(
            reply=reply,
            source_notification_id=(source_notification_id if reply.wait_for_text else None),
            wait_for_text=reply.wait_for_text,
            send_new_message=True,
        )
    if action == "cancel":
        return FailedNotificationCallbackResult(
            reply=cancel_failed_client_message_reply(
                partner=partner,
                actor=actor,
                source_notification_id=source_notification_id,
            )
        )
    raise ValidationError({"callback": "Unsupported callback."})


def _master_request_id_from_callback(data: str) -> UUID | None:
    parts = data.split(":")
    if len(parts) < 3 or parts[0] != MASTER_REQUEST_CALLBACK_PREFIX:
        return None
    try:
        return parse_master_request_appointment_id(parts[2])
    except (ValidationError, PermissionDenied):
        return None


def _invalid_profile_action_reply(*, partner: Partner, language: str):
    rendered = render_content_template(
        partner=partner,
        key="error.invalid_action",
        language=language,
    )
    return BotProfileReply(text=rendered.body)


def _profile_edit_state_for_callback(data: str) -> State | None:
    return {
        f"{PROFILE_CALLBACK_PREFIX}:edit:{PROFILE_EDIT_FIELD_NAME}": (
            ClientProfileEditState.waiting_for_name
        ),
        f"{PROFILE_CALLBACK_PREFIX}:edit:{PROFILE_EDIT_FIELD_PHONE}": (
            ClientProfileEditState.waiting_for_phone
        ),
        f"{PROFILE_CALLBACK_PREFIX}:edit:{PROFILE_EDIT_FIELD_EXTRA}": (
            ClientProfileEditState.waiting_for_extra
        ),
    }.get(data)


def _validate_profile_return_action(return_action: str) -> None:
    if return_action not in {"future", "history"}:
        raise ValidationError({"callback": "Unsupported return target."})


async def _store_booking_state(
    *,
    state: FSMContext,
    selected_service_ids: tuple[UUID, ...],
    summary_signature: str,
    client_comment: str = "",
    pending_start_at: datetime | None = None,
    date_source: str = "",
    master_token: str = "",
    pending_master_token: str = "",
    next_state: State = BookingFlowState.active,
) -> None:
    await state.set_state(next_state)
    await state.set_data(
        {
            BOOKING_SERVICE_IDS_STATE_KEY: [service_id.hex for service_id in selected_service_ids],
            BOOKING_SUMMARY_SIGNATURE_STATE_KEY: summary_signature,
            BOOKING_COMMENT_STATE_KEY: client_comment,
            BOOKING_PENDING_START_STATE_KEY: (
                int(pending_start_at.timestamp()) if pending_start_at is not None else ""
            ),
            BOOKING_DATE_SOURCE_STATE_KEY: date_source,
            BOOKING_MASTER_STATE_KEY: master_token,
            BOOKING_PENDING_MASTER_STATE_KEY: pending_master_token,
        }
    )


async def _apply_booking_result_to_state(
    *,
    state: FSMContext,
    previous: BookingStateValues,
    result: BookingCallbackResult,
) -> None:
    if result.complete:
        await state.clear()
        return

    next_state = BookingFlowState.active
    if result.input_mode == BOOKING_INPUT_COMMENT:
        next_state = BookingFlowState.waiting_for_comment
    elif result.input_mode == BOOKING_INPUT_PHONE:
        next_state = BookingFlowState.waiting_for_phone

    client_comment = (
        previous.client_comment if result.client_comment is None else result.client_comment
    )
    await _store_booking_state(
        state=state,
        selected_service_ids=result.selected_service_ids,
        summary_signature=result.summary_signature,
        client_comment=client_comment,
        pending_start_at=result.pending_start_at,
        date_source=result.date_source,
        master_token=(
            previous.master_token if result.master_token is None else result.master_token
        ),
        pending_master_token=result.pending_master_token,
        next_state=next_state,
    )


def _booking_state_values(data: dict) -> BookingStateValues:
    raw_ids = data.get(BOOKING_SERVICE_IDS_STATE_KEY, ())
    if not isinstance(raw_ids, (list, tuple)):
        return BookingStateValues()
    try:
        service_ids = tuple(UUID(str(value)) for value in raw_ids)
    except (TypeError, ValueError):
        return BookingStateValues()
    summary_signature = data.get(BOOKING_SUMMARY_SIGNATURE_STATE_KEY, "")
    if not isinstance(summary_signature, str):
        summary_signature = ""
    raw_comment = data.get(BOOKING_COMMENT_STATE_KEY, "")
    try:
        client_comment = normalize_booking_comment(raw_comment)
    except (ValidationError, PermissionDenied):
        client_comment = ""

    pending_start_at = None
    raw_start = data.get(BOOKING_PENDING_START_STATE_KEY)
    if raw_start not in (None, ""):
        try:
            pending_start_at = parse_timestamp_token(str(raw_start))
        except (ValidationError, PermissionDenied):
            pending_start_at = None

    date_source = data.get(BOOKING_DATE_SOURCE_STATE_KEY, "")
    if not isinstance(date_source, str):
        date_source = ""
    return BookingStateValues(
        selected_service_ids=service_ids,
        summary_signature=summary_signature,
        client_comment=client_comment,
        pending_start_at=pending_start_at,
        date_source=date_source,
        master_token=_state_token(data.get(BOOKING_MASTER_STATE_KEY)),
        pending_master_token=_state_token(data.get(BOOKING_PENDING_MASTER_STATE_KEY)),
    )


def _state_token(value) -> str:
    """A stored master token, shape-checked only: it is resolved again on every use."""

    if not isinstance(value, str) or len(value) > 12 or not value.isalnum():
        return ""
    return value


async def _store_master_change_state(
    *,
    state: FSMContext,
    result_draft: MasterChangeDraft | None,
    reply,
) -> None:
    if result_draft is None:
        await state.clear()
        return
    await state.set_state(
        MasterChangeFlowState.waiting_for_text
        if reply.wait_for_text
        else MasterChangeFlowState.editing
    )
    await state.set_data({MASTER_CHANGE_STATE_KEY: result_draft.to_state()})


async def _store_master_proposal_state(
    *,
    state: FSMContext,
    appointment_id: UUID,
    selected_start_ats: tuple[datetime, ...],
) -> None:
    await state.set_state(MasterProposalFlowState.active)
    await state.set_data(
        {
            MASTER_PROPOSAL_APPOINTMENT_STATE_KEY: appointment_id.hex,
            MASTER_PROPOSAL_STARTS_STATE_KEY: [
                int(start_at.timestamp()) for start_at in selected_start_ats
            ],
        }
    )


async def _store_master_message_state(
    *,
    state: FSMContext,
    source_message_id: UUID,
) -> None:
    await state.set_state(MasterMessageFlowState.waiting_for_text)
    await state.set_data({MASTER_MESSAGE_SOURCE_STATE_KEY: source_message_id.hex})


async def _store_failed_notification_state(
    *,
    state: FSMContext,
    source_notification_id: UUID,
) -> None:
    await state.set_state(FailedNotificationMessageFlowState.waiting_for_text)
    await state.set_data({FAILED_NOTIFICATION_SOURCE_STATE_KEY: source_notification_id.hex})


def _master_message_state_id(data: dict) -> UUID | None:
    raw_message_id = data.get(MASTER_MESSAGE_SOURCE_STATE_KEY)
    if not raw_message_id:
        return None
    try:
        return parse_master_message_id(str(raw_message_id))
    except (ValidationError, PermissionDenied):
        return None


def _master_workspace_message_state_values(
    data: dict,
) -> tuple[UUID, str, int] | None:
    raw_appointment_id = data.get(MASTER_WORKSPACE_MESSAGE_APPOINTMENT_STATE_KEY)
    period = data.get(MASTER_WORKSPACE_MESSAGE_PERIOD_STATE_KEY)
    raw_page = data.get(MASTER_WORKSPACE_MESSAGE_PAGE_STATE_KEY)
    if not raw_appointment_id or period not in MASTER_WORKSPACE_PERIODS:
        return None
    try:
        appointment_id = UUID(str(raw_appointment_id))
        page = int(raw_page)
    except (TypeError, ValueError):
        return None
    if page < 1:
        return None
    return appointment_id, str(period), page


def _failed_notification_state_id(data: dict) -> UUID | None:
    raw_notification_id = data.get(FAILED_NOTIFICATION_SOURCE_STATE_KEY)
    if not raw_notification_id:
        return None
    try:
        return parse_failed_notification_id(str(raw_notification_id))
    except (ValidationError, PermissionDenied):
        return None


def _invalid_master_message_action_reply(*, partner: Partner) -> BotConversationReply:
    rendered = render_content_template(
        partner=partner,
        key="error.invalid_action",
        language=partner.default_language,
    )
    return BotConversationReply(text=rendered.body)


def _invalid_failed_notification_action_reply(*, partner: Partner) -> BotFailedDeliveryReply:
    rendered = render_content_template(
        partner=partner,
        key="error.invalid_action",
        language=partner.default_language,
    )
    return BotFailedDeliveryReply(text=rendered.body)


def _master_proposal_state_values(data: dict) -> MasterProposalStateValues:
    raw_appointment_id = data.get(MASTER_PROPOSAL_APPOINTMENT_STATE_KEY)
    try:
        appointment_id = (
            parse_master_request_appointment_id(str(raw_appointment_id))
            if raw_appointment_id
            else None
        )
    except (ValidationError, PermissionDenied):
        return MasterProposalStateValues()

    raw_start_ats = data.get(MASTER_PROPOSAL_STARTS_STATE_KEY, ())
    if not isinstance(raw_start_ats, (list, tuple)):
        return MasterProposalStateValues(appointment_id=appointment_id)
    try:
        selected_start_ats = tuple(
            parse_master_proposal_timestamp_token(str(value)) for value in raw_start_ats
        )
    except (ValidationError, PermissionDenied):
        return MasterProposalStateValues(appointment_id=appointment_id)
    return MasterProposalStateValues(
        appointment_id=appointment_id,
        selected_start_ats=selected_start_ats,
    )


def _phone_from_message(message: Message) -> str | None:
    contact = message.contact
    if contact is not None:
        if contact.user_id is not None and (
            message.from_user is None or contact.user_id != message.from_user.id
        ):
            return None
        return contact.phone_number
    return message.text


async def _handle_client_profile_edit_message(
    *,
    message: Message,
    partner: Partner,
    state: FSMContext,
    field: str,
) -> None:
    profile = await _client_profile_for_message(message=message, partner=partner)
    if profile is None:
        await state.clear()
        return

    value = _phone_from_message(message) if field == PROFILE_EDIT_FIELD_PHONE else message.text
    try:
        if value is None:
            raise ValidationError({field: "Profile field must be sent as text."})
        reply = await sync_to_async(update_profile_field_reply)(
            partner=partner,
            client_profile=profile,
            field=field,
            value=value,
        )
    except (ValidationError, PermissionDenied):
        reply = await sync_to_async(build_profile_edit_prompt_reply)(
            partner=partner,
            client_profile=profile,
            field=field,
            invalid_value=True,
        )
    else:
        await state.clear()
    await message.answer(reply.text, reply_markup=reply.reply_markup)


async def _client_profile_for_message(*, message: Message, partner: Partner):
    if message.from_user is None:
        return None
    _identity, profile = await sync_to_async(resolve_client_profile_from_telegram_user)(
        partner=partner,
        telegram_user_id=message.from_user.id,
        username=message.from_user.username or "",
        first_name=message.from_user.first_name or "",
        last_name=message.from_user.last_name or "",
        is_premium=bool(getattr(message.from_user, "is_premium", False)),
        language_code=message.from_user.language_code or "",
    )
    return profile


async def _master_contact_for_message(*, message: Message, partner: Partner):
    """Resolve the owner or a team member before generic input can enter client flow."""

    if message.from_user is None:
        return None
    return await sync_to_async(staff_contact_for_user)(
        partner=partner,
        telegram_user_id=message.from_user.id,
    )


async def _client_profile_for_callback(*, callback: CallbackQuery, partner: Partner):
    _identity, profile = await sync_to_async(resolve_client_profile_from_telegram_user)(
        partner=partner,
        telegram_user_id=callback.from_user.id,
        username=callback.from_user.username or "",
        first_name=callback.from_user.first_name or "",
        last_name=callback.from_user.last_name or "",
        is_premium=bool(getattr(callback.from_user, "is_premium", False)),
        language_code=callback.from_user.language_code or "",
    )
    return profile
