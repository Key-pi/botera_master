from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlencode
from uuid import UUID

from django.conf import settings as django_settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _

from apps.accounts.selectors import partner_is_read_only_for_user
from apps.audit.presentation import activity_actor_label, activity_title
from apps.audit.selectors import recent_audit_events_for_partner
from apps.bot.content import (
    SYSTEM_TEMPLATE_DEFINITION_BY_KEY,
    SYSTEM_TEMPLATE_DEFINITIONS,
    TemplateDefinition,
)
from apps.bot.forms import (
    BOT_WORKSPACE_ACTION_CHECK_CONNECTION,
    BOT_WORKSPACE_ACTION_CREATE_MASTER_LINK,
    BOT_WORKSPACE_ACTION_LAUNCH,
    BOT_WORKSPACE_ACTION_PAUSE,
    BOT_WORKSPACE_ACTION_PREVIEW_CONTENT,
    BOT_WORKSPACE_ACTION_RESET_CONTENT,
    BOT_WORKSPACE_ACTION_RESET_MENUS,
    BOT_WORKSPACE_ACTION_SAVE_BOOKING_SETTINGS,
    BOT_WORKSPACE_ACTION_SAVE_CONTENT,
    BOT_WORKSPACE_ACTION_SAVE_MENUS,
    BOT_WORKSPACE_ACTION_SAVE_MINI_APP,
    BOT_WORKSPACE_ACTION_SAVE_MINI_APP_LOOK,
    BOT_WORKSPACE_ACTION_SAVE_MINI_APP_TEXTS,
    BOT_WORKSPACE_ACTION_SAVE_NOTIFICATION_SETTINGS,
    BOT_WORKSPACE_ACTION_SAVE_PARTNER_SETTINGS,
    BOT_WORKSPACE_ACTION_SAVE_PENALTY_SETTINGS,
    BOT_WORKSPACE_ACTION_SAVE_REMINDER_RULES,
    BotBookingSettingsWorkspaceForm,
    BotContentWorkspaceActionForm,
    BotContentWorkspaceForm,
    BotMenusWorkspaceForm,
    BotMiniAppLookWorkspaceForm,
    BotMiniAppTextsWorkspaceForm,
    BotMiniAppWorkspaceForm,
    BotNotificationSettingsWorkspaceForm,
    BotPartnerSettingsWorkspaceForm,
    BotPenaltySettingsWorkspaceForm,
    BotReminderRulesWorkspaceForm,
    BotTokenWorkspaceForm,
    BotWorkspaceActionForm,
)
from apps.bot.menus import (
    CLIENT_MENU,
    CLIENT_MENU_ITEMS,
    MASTER_MENU,
    MASTER_MENU_ITEMS,
    menu_items_for_partner,
)
from apps.bot.mini_app_texts import (
    MINI_APP_TEXT_LANGUAGES,
    default_mini_app_texts,
    mini_app_text_groups,
)
from apps.bot.models import DEFAULT_TEMPLATE_LANGUAGE, SUPPORTED_TEMPLATE_LANGUAGES, BotInstance
from apps.bot.selectors import (
    MINI_APP_AUDIENCE_CLIENT,
    bot_instance_for_partner,
    mini_app_settings_for_partner,
    mini_app_url,
    template_override_for_partner,
    template_overrides_for_partner,
)
from apps.bot.services import (
    MINI_APP_SWITCHES,
    activate_partner_bot,
    check_bot_connection,
    create_master_contact_link,
    preview_template_body,
    render_content_template,
    request_bot_menu_button_sync,
    reset_partner_template_override,
    set_bot_status,
    set_bot_token,
    set_partner_template_override,
    update_bot_menus,
    update_mini_app_look,
    update_mini_app_settings,
    update_mini_app_texts,
)
from apps.finance.models import (
    DEFAULT_LATE_ARRIVAL_PENALTY_AMOUNT,
    DEFAULT_LATE_ARRIVAL_THRESHOLD_MINUTES,
    DEFAULT_LATE_CANCEL_PENALTY_AMOUNT,
    DEFAULT_NO_SHOW_PENALTY_AMOUNT,
    PartnerPenaltySettings,
)
from apps.finance.selectors import penalty_settings_for_partner
from apps.finance.services import update_penalty_settings
from apps.notifications.models import (
    DEFAULT_MORNING_DIGEST_TIME_LOCAL,
    DEFAULT_QUIET_HOURS_END_LOCAL,
    DEFAULT_QUIET_HOURS_START_LOCAL,
    DEFAULT_STALE_REQUESTED_INTERVAL_MINUTES,
    PartnerNotificationSettings,
    ReminderRule,
)
from apps.notifications.selectors import (
    notification_settings_for_partner,
    reminder_rules_for_partner,
)
from apps.notifications.services import (
    replace_partner_reminder_rules,
    update_partner_notification_settings,
)
from apps.partners.models import Partner
from apps.partners.selectors import (
    partner_onboarding_snapshot,
    partner_settings_warnings,
    visible_partners_for_user,
)
from apps.partners.services import update_partner_settings
from apps.schedule.models import (
    DEFAULT_BOOKING_HORIZON_DAYS,
    DEFAULT_CANCELLATION_DEADLINE_HOURS,
    DEFAULT_NEAR_FIT_TOLERANCE_MINUTES,
    DEFAULT_SLOT_STEP_MINUTES,
    PartnerScheduleSettings,
)
from apps.schedule.selectors import schedule_settings_for_partner
from apps.schedule.services import update_schedule_settings
from core.money import Money

BOT_WORKSPACE_DEFAULT_TAB = "instance"
SUSPENDED_PARTNER_READ_ONLY_MESSAGE = _(
    "This partner is suspended. Changes are disabled until the platform restores it."
)
BOT_WORKSPACE_TAB_LABELS = {
    "instance": _("Instance"),
    "settings": _("Settings"),
    "content": _("Content"),
    "notifications": _("Notifications"),
    "booking": _("Booking"),
    "penalties": _("Penalties"),
    "menu": _("Menus"),
    "mini_app": _("Mini App"),
}
MENU_ITEM_LABELS = {
    "open_app": _("Open the app (Mini App)"),
    "book": _("Book"),
    "my_appointments": _("My bookings"),
    "history": _("History"),
    "edit_profile": _("Edit profile"),
    "contact_master": _("Message the master"),
    "marketing": _("News subscription"),
    "penalties": _("Penalties"),
    "language": _("Language"),
    "requests": _("Booking requests"),
    "today": _("Today's bookings"),
    "tomorrow": _("Tomorrow's bookings"),
    "upcoming": _("Upcoming bookings"),
}
MINI_APP_TEXT_GROUP_LABELS = {
    "app": _("General"),
    "home": _("Client: home"),
    "status": _("Client: booking statuses"),
    "booking": _("Client: booking"),
    "appointments": _("Client: booking lists"),
    "detail": _("Client: booking details"),
    "cancel": _("Client: cancellation"),
    "reschedule": _("Client: moving a booking"),
    "alternative": _("Client: another time"),
    "profile": _("Client: profile"),
    "master": _("Master: home and calendar"),
    "list": _("Master: lists"),
    "mstatus": _("Master: booking statuses"),
    "mcard": _("Master: appointment card"),
    "penaltyReason": _("Master: penalty reasons"),
    "times": _("Master: proposing times"),
    "change": _("Master: changing services"),
    "schedule": _("Master: working hours"),
    "tools": _("Master: templates and copying"),
    "conflicts": _("Master: schedule conflicts"),
    "errors": _("Errors"),
}
CONTENT_GROUP_LABELS = {
    "start": _("Start and welcome"),
    "booking": _("Booking"),
    "appointment": _("Appointments"),
    "master": _("Master notifications"),
    "reminder": _("Reminders"),
    "profile": _("Client profile"),
    "penalty": _("Penalties"),
    "messaging": _("Messaging"),
    "broadcast": _("Broadcast buttons"),
    "menu": _("Menu buttons"),
}
CONTENT_TEMPLATE_LABELS = {
    "start.welcome": _("Welcome"),
    "start.choose_language": _("Language selection"),
    "start.profile_incomplete": _("Incomplete profile"),
    "booking.category_select": _("Category selection"),
    "booking.service_select": _("Service selection"),
    "booking.summary": _("Booking summary"),
    "booking.date_select": _("Date selection"),
    "booking.time_select": _("Time selection"),
    "booking.near_fit_notice": _("Near-fit notice"),
    "booking.comment_prompt": _("Booking comment prompt"),
    "booking.final_confirm": _("Final booking confirmation"),
    "booking.requested_created": _("Booking request created"),
    "booking.confirmed_created": _("Booking confirmed"),
    "booking.request_cancelled_by_client": _("Request cancelled by client"),
    "booking.request_confirmed_by_master": _("Request confirmed by master"),
    "booking.request_declined_by_master": _("Request declined by master"),
    "appointment.master_line": _("Master line (salons)"),
    "appointment.cancel_confirm_prompt": _("Cancellation confirmation"),
    "appointment.cancelled_by_client": _("Cancelled by client"),
    "appointment.cancelled_by_master": _("Cancelled by master"),
    "appointment.completed": _("Appointment completed"),
    "appointment.no_show": _("Appointment no-show"),
    "appointment.late_cancel_penalty_warning": _("Late cancellation warning"),
    "appointment.late_cancelled_with_penalty": _("Late cancellation with penalty"),
    "appointment.reschedule_start": _("Reschedule start"),
    "appointment.schedule_conflict_reschedule_requested": _(
        "Schedule conflict reschedule requested"
    ),
    "appointment.reschedule_requested": _("Reschedule requested"),
    "appointment.reschedule_auto_confirmed": _("Reschedule auto-confirmed"),
    "appointment.restored_by_master": _("Appointment restored by master"),
    "appointment.corrected_to_cancelled_by_client": _(
        "Appointment status corrected to cancelled by client"
    ),
    "appointment.reschedule_proposed": _("Reschedule proposed"),
    "appointment.reschedule_proposal_accepted": _("Reschedule proposal accepted"),
    "appointment.reschedule_proposal_declined": _("Reschedule proposal declined"),
    "appointment.reschedule_proposal_expired": _("Reschedule proposal expired"),
    "master.booking_request": _("New booking request"),
    "master.open_app": _("Mini App button for the master"),
    "profile.open_app": _("Mini App button for clients"),
    "profile.menu_button": _("Mini App chat menu button"),
    "master.client_booked_appointment": _("Client booked appointment"),
    "master.client_cancelled_appointment": _("Client cancelled appointment"),
    "master.client_requested_reschedule": _("Client requested reschedule"),
    "master.client_accepted_reschedule": _("Client accepted reschedule"),
    "master.client_declined_reschedule": _("Client declined reschedule"),
    "master.appointment_proposal_expired": _("Appointment proposal expired"),
    "master.proposal_delivery_failed": _("Proposal not delivered to client"),
    "master.client_accepted_change": _("Client accepted appointment changes"),
    "master.client_declined_change": _("Client declined appointment changes"),
    "master.change_proposal_expired": _("Appointment change proposal expired"),
    "appointment.change_proposed": _("Appointment changes proposed"),
    "appointment.change_proposal_accepted": _("Appointment changes accepted"),
    "appointment.change_proposal_declined": _("Appointment changes declined"),
    "appointment.change_proposal_expired": _("Appointment change offer expired"),
    "reminder.client_before_appointment": _("Client appointment reminder"),
    "reminder.master_before_appointment": _("Master appointment reminder"),
    "reminder.master_morning_digest_empty": _("Empty morning digest"),
    "reminder.master_morning_digest": _("Morning digest"),
    "reminder.stale_requested": _("Pending request reminder"),
    "reminder.failed_delivery_to_master": _("Failed delivery to master"),
    "profile.main": _("Profile main screen"),
    "profile.missing_fields_prompt": _("Missing profile fields"),
    "profile.future_appointments_empty": _("No future appointments"),
    "profile.future_appointments_list": _("Future appointments list"),
    "profile.history_empty": _("Empty appointment history"),
    "profile.history_list": _("Appointment history list"),
    "profile.appointment_details": _("Appointment details"),
    "profile.penalties_empty": _("No active penalties"),
    "profile.penalties_list": _("Active penalties list"),
    "profile.contact_master_prompt": _("Contact master prompt"),
    "penalty.created_late_cancel": _("Late-cancellation penalty created"),
    "penalty.created_no_show": _("No-show penalty created"),
    "penalty.created_late_arrival": _("Late-arrival penalty created"),
    "penalty.applied_to_appointment": _("Penalty applied to appointment"),
    "penalty.paid": _("Penalty paid"),
    "penalty.waived": _("Penalty waived"),
    "master.penalty_created": _("Penalty created for client"),
    "master.penalty_paid": _("Client penalty paid"),
    "master.penalty_waived": _("Client penalty waived"),
    "messaging.client_message_received_for_master": _("Client message for master"),
    "messaging.master_reply_received_for_client": _("Master reply for client"),
    "broadcast.default_cta_book": _("Default Book button"),
    "broadcast.default_cta_my_appointments": _("Default My appointments button"),
    "broadcast.default_cta_external_link": _("Default external link button"),
}
# Menu button labels: "Client menu: Book", "Master menu: Booking requests".
CONTENT_TEMPLATE_LABELS.update(
    {
        f"menu.{menu}.{item}": format_lazy("{}: {}", menu_label, MENU_ITEM_LABELS[item])
        for menu, menu_label, items in (
            (CLIENT_MENU, _("Client menu"), CLIENT_MENU_ITEMS),
            (MASTER_MENU, _("Master menu"), MASTER_MENU_ITEMS),
        )
        for item in items
        if item != "open_app"
    }
)


@dataclass(frozen=True, slots=True)
class BotWorkspaceTab:
    slug: str
    label: str
    url: str


@staff_member_required
def workspace(request):
    """Render one tenant-safe operational surface for partner bot configuration."""

    partners = tuple(visible_partners_for_user(request.user).order_by("name", "id"))
    selected_partner = _selected_partner(request=request, partners=partners)
    selected_tab = _selected_tab(request)
    generated_master_link = None
    content_preview = None
    selected_content_definition = None
    selected_content_language = ""
    content_form = None
    notification_settings_form = None
    reminder_rules_form = None
    booking_settings_form = None
    penalty_settings_form = None
    partner_settings_form = None
    token_form = (
        BotTokenWorkspaceForm(partner=selected_partner) if selected_partner is not None else None
    )
    if selected_partner is not None and selected_tab == "content":
        selected_content_definition = _selected_content_definition(request)
        selected_content_language = _selected_content_language(
            request=request,
            partner=selected_partner,
        )
        selected_override = template_override_for_partner(
            partner=selected_partner,
            key=selected_content_definition.key,
            language=selected_content_language,
        )
        content_form = BotContentWorkspaceForm(
            definition=selected_content_definition,
            initial={"body": selected_override.body if selected_override else ""},
        )
    if selected_partner is not None and selected_tab == "notifications":
        notification_settings = notification_settings_for_partner(partner=selected_partner)
        reminder_rules = tuple(reminder_rules_for_partner(partner=selected_partner))
        notification_settings_form = _notification_settings_form(notification_settings)
        reminder_rules_form = _reminder_rules_form(reminder_rules)
    if selected_partner is not None and selected_tab == "booking":
        booking_settings_form = _booking_settings_form(
            schedule_settings_for_partner(selected_partner)
        )
    if selected_partner is not None and selected_tab == "penalties":
        penalty_settings_form = _penalty_settings_form(
            penalty_settings_for_partner(partner=selected_partner)
        )
    if selected_partner is not None and selected_tab == "settings":
        partner_settings_form = _partner_settings_form(selected_partner)
    mini_app_form = None
    mini_app_look_form = None
    mini_app_texts_form = None
    mini_app_text_language = ""
    mini_app_text_group = ""
    menus_form = None
    if selected_partner is not None and selected_tab == "mini_app":
        stored_mini_app = mini_app_settings_for_partner(selected_partner)
        mini_app_form = BotMiniAppWorkspaceForm(
            initial={name: getattr(stored_mini_app, name) for name in MINI_APP_SWITCHES}
        )
        mini_app_look_form = _mini_app_look_form(stored_mini_app)
        mini_app_text_language, mini_app_text_group = _selected_mini_app_texts(
            request,
            partner=selected_partner,
        )
        mini_app_texts_form = _mini_app_texts_form(
            stored_mini_app,
            language=mini_app_text_language,
            group=mini_app_text_group,
        )
    if selected_partner is not None and selected_tab == "menu":
        menus_form = BotMenusWorkspaceForm(menus=_partner_menus(selected_partner))

    if request.method == "POST":
        if selected_partner is None:
            raise Http404(_("Partner not found."))
        if partner_is_read_only_for_user(request.user, selected_partner):
            messages.error(request, SUSPENDED_PARTNER_READ_ONLY_MESSAGE)
            return HttpResponseRedirect(request.get_full_path())
        action = request.POST.get("action", "").strip()
        if selected_tab == "instance":
            if action == "replace_token":
                token_form = BotTokenWorkspaceForm(request.POST, partner=selected_partner)
                if token_form.is_valid():
                    set_bot_token(
                        actor=request.user,
                        partner=selected_partner,
                        raw_token=token_form.cleaned_data["new_token"],
                    )
                    messages.success(
                        request,
                        _("Bot token saved securely. Check the connection next."),
                    )
                    return HttpResponseRedirect(
                        _workspace_url(partner_id=selected_partner.id, tab="instance")
                    )
            else:
                action_form = BotWorkspaceActionForm(request.POST)
                if not action_form.is_valid():
                    messages.error(request, _("Unknown bot action."))
                else:
                    try:
                        generated_master_link = _perform_instance_action(
                            actor=request.user,
                            partner=selected_partner,
                            action=action_form.cleaned_data["action"],
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        messages.warning(request, _error_text(exc))
                    else:
                        if generated_master_link is None:
                            messages.success(request, _instance_action_success(action))
                            return HttpResponseRedirect(
                                _workspace_url(partner_id=selected_partner.id, tab="instance")
                            )
        elif selected_tab == "settings":
            if action != BOT_WORKSPACE_ACTION_SAVE_PARTNER_SETTINGS:
                messages.error(request, _("Unknown partner settings action."))
            else:
                partner_settings_form = BotPartnerSettingsWorkspaceForm(request.POST)
                if partner_settings_form.is_valid():
                    try:
                        update_partner_settings(
                            actor=request.user,
                            partner=selected_partner,
                            timezone=partner_settings_form.cleaned_data["timezone"],
                            default_language=partner_settings_form.cleaned_data["default_language"],
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        partner_settings_form.add_error(None, _error_text(exc))
                    else:
                        # The chat menu button's label is in the partner's default language.
                        request_bot_menu_button_sync(partner=selected_partner)
                        messages.success(request, _("Partner defaults saved."))
                        return HttpResponseRedirect(
                            _workspace_url(
                                partner_id=selected_partner.id,
                                tab="settings",
                            )
                        )
        elif selected_tab == "mini_app":
            if action == BOT_WORKSPACE_ACTION_SAVE_MINI_APP:
                mini_app_form = BotMiniAppWorkspaceForm(request.POST)
                if mini_app_form.is_valid():
                    try:
                        saved = update_mini_app_settings(
                            actor=request.user,
                            partner=selected_partner,
                            **mini_app_form.cleaned_data,
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        mini_app_form.add_error(None, _error_text(exc))
                    else:
                        messages.success(request, _("Mini App settings saved."))
                        if saved.menu_button_error:
                            messages.warning(
                                request,
                                _("Telegram did not accept the chat menu button: %(error)s.")
                                % {"error": saved.menu_button_error},
                            )
                        return HttpResponseRedirect(
                            _workspace_url(partner_id=selected_partner.id, tab="mini_app")
                        )
            elif action == BOT_WORKSPACE_ACTION_SAVE_MINI_APP_LOOK:
                mini_app_look_form = BotMiniAppLookWorkspaceForm(request.POST)
                if mini_app_look_form.is_valid():
                    try:
                        update_mini_app_look(
                            actor=request.user,
                            partner=selected_partner,
                            accent_color=mini_app_look_form.cleaned_data["accent_color"],
                            tint_background=mini_app_look_form.cleaned_data["tint_background"],
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        mini_app_look_form.add_error(None, _error_text(exc))
                    else:
                        messages.success(request, _("Mini App colors saved."))
                        return HttpResponseRedirect(
                            _workspace_url(partner_id=selected_partner.id, tab="mini_app")
                        )
            elif action == BOT_WORKSPACE_ACTION_SAVE_MINI_APP_TEXTS:
                stored_mini_app = mini_app_settings_for_partner(selected_partner)
                mini_app_texts_form = _mini_app_texts_form(
                    stored_mini_app,
                    language=mini_app_text_language,
                    group=mini_app_text_group,
                    data=request.POST,
                )
                if mini_app_texts_form.is_valid():
                    try:
                        update_mini_app_texts(
                            actor=request.user,
                            partner=selected_partner,
                            language=mini_app_text_language,
                            texts=mini_app_texts_form.cleaned_data,
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        _add_mini_app_text_errors(mini_app_texts_form, exc)
                    else:
                        messages.success(request, _("Mini App texts saved."))
                        return HttpResponseRedirect(request.get_full_path())
            else:
                messages.error(request, _("Unknown Mini App action."))
        elif selected_tab == "menu":
            if action == BOT_WORKSPACE_ACTION_RESET_MENUS:
                update_bot_menus(
                    actor=request.user,
                    partner=selected_partner,
                    client_items=[],
                    master_items=[],
                )
                messages.success(request, _("Built-in menus restored."))
                return HttpResponseRedirect(
                    _workspace_url(partner_id=selected_partner.id, tab="menu")
                )
            if action != BOT_WORKSPACE_ACTION_SAVE_MENUS:
                messages.error(request, _("Unknown menu action."))
            else:
                menus_form = BotMenusWorkspaceForm(
                    request.POST,
                    menus=_partner_menus(selected_partner),
                )
                if menus_form.is_valid():
                    try:
                        update_bot_menus(
                            actor=request.user,
                            partner=selected_partner,
                            client_items=menus_form.menu_items(CLIENT_MENU),
                            master_items=menus_form.menu_items(MASTER_MENU),
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        menus_form.add_error(None, _error_text(exc))
                    else:
                        messages.success(request, _("Menus saved."))
                        return HttpResponseRedirect(
                            _workspace_url(partner_id=selected_partner.id, tab="menu")
                        )
        elif selected_tab == "content":
            action_form = BotContentWorkspaceActionForm(request.POST)
            if not action_form.is_valid():
                messages.error(request, _("Unknown content action."))
            elif action == BOT_WORKSPACE_ACTION_RESET_CONTENT:
                try:
                    reset_partner_template_override(
                        actor=request.user,
                        partner=selected_partner,
                        key=selected_content_definition.key,
                        language=selected_content_language,
                    )
                except (PermissionDenied, ValidationError) as exc:
                    messages.warning(request, _error_text(exc))
                else:
                    messages.success(request, _("Content reset to the system default."))
                    return HttpResponseRedirect(
                        _workspace_url(
                            partner_id=selected_partner.id,
                            tab="content",
                            content_key=selected_content_definition.key,
                            language=selected_content_language,
                        )
                    )
            else:
                content_form = BotContentWorkspaceForm(
                    request.POST,
                    definition=selected_content_definition,
                )
                if content_form.is_valid():
                    try:
                        if action == BOT_WORKSPACE_ACTION_PREVIEW_CONTENT:
                            content_preview = preview_template_body(
                                key=selected_content_definition.key,
                                language=selected_content_language,
                                body=content_form.cleaned_data["body"],
                            )
                        elif action == BOT_WORKSPACE_ACTION_SAVE_CONTENT:
                            if content_form.cleaned_data["body"]:
                                set_partner_template_override(
                                    actor=request.user,
                                    partner=selected_partner,
                                    key=selected_content_definition.key,
                                    language=selected_content_language,
                                    body=content_form.cleaned_data["body"],
                                )
                            else:
                                reset_partner_template_override(
                                    actor=request.user,
                                    partner=selected_partner,
                                    key=selected_content_definition.key,
                                    language=selected_content_language,
                                )
                    except (PermissionDenied, ValidationError) as exc:
                        content_form.add_error(None, _error_text(exc))
                    else:
                        if action == BOT_WORKSPACE_ACTION_SAVE_CONTENT:
                            messages.success(request, _("Localized bot content saved."))
                            return HttpResponseRedirect(
                                _workspace_url(
                                    partner_id=selected_partner.id,
                                    tab="content",
                                    content_key=selected_content_definition.key,
                                    language=selected_content_language,
                                )
                            )
        elif selected_tab == "notifications":
            if action == BOT_WORKSPACE_ACTION_SAVE_NOTIFICATION_SETTINGS:
                notification_settings_form = BotNotificationSettingsWorkspaceForm(request.POST)
                if notification_settings_form.is_valid():
                    try:
                        update_partner_notification_settings(
                            actor=request.user,
                            partner=selected_partner,
                            quiet_hours_enabled=notification_settings_form.cleaned_data[
                                "quiet_hours_enabled"
                            ],
                            quiet_hours_start_local=notification_settings_form.cleaned_data[
                                "quiet_hours_start_local"
                            ],
                            quiet_hours_end_local=notification_settings_form.cleaned_data[
                                "quiet_hours_end_local"
                            ],
                            morning_digest_enabled=notification_settings_form.cleaned_data[
                                "morning_digest_enabled"
                            ],
                            morning_digest_time_local=notification_settings_form.cleaned_data[
                                "morning_digest_time_local"
                            ],
                            stale_requested_base_interval_minutes=(
                                notification_settings_form.cleaned_data[
                                    "stale_requested_base_interval_minutes"
                                ]
                            ),
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        notification_settings_form.add_error(None, _error_text(exc))
                    else:
                        messages.success(request, _("Notification schedule saved."))
                        return HttpResponseRedirect(
                            _workspace_url(
                                partner_id=selected_partner.id,
                                tab="notifications",
                            )
                        )
            elif action == BOT_WORKSPACE_ACTION_SAVE_REMINDER_RULES:
                reminder_rules_form = BotReminderRulesWorkspaceForm(request.POST)
                if reminder_rules_form.is_valid():
                    try:
                        replace_partner_reminder_rules(
                            actor=request.user,
                            partner=selected_partner,
                            client_offsets_minutes=reminder_rules_form.cleaned_data[
                                "client_offsets_minutes"
                            ],
                            master_offset_minutes=reminder_rules_form.cleaned_data[
                                "master_offset_minutes"
                            ],
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        reminder_rules_form.add_error(None, _error_text(exc))
                    else:
                        messages.success(request, _("Appointment reminder rules saved."))
                        return HttpResponseRedirect(
                            _workspace_url(
                                partner_id=selected_partner.id,
                                tab="notifications",
                            )
                        )
            else:
                messages.error(request, _("Unknown notification settings action."))
        elif selected_tab == "booking":
            if action != BOT_WORKSPACE_ACTION_SAVE_BOOKING_SETTINGS:
                messages.error(request, _("Unknown booking settings action."))
            else:
                booking_settings_form = BotBookingSettingsWorkspaceForm(request.POST)
                if booking_settings_form.is_valid():
                    try:
                        update_schedule_settings(
                            actor=request.user,
                            partner=selected_partner,
                            confirmation_mode=booking_settings_form.cleaned_data[
                                "confirmation_mode"
                            ],
                            slot_step_minutes=booking_settings_form.cleaned_data[
                                "slot_step_minutes"
                            ],
                            booking_horizon_days=booking_settings_form.cleaned_data[
                                "booking_horizon_days"
                            ],
                            near_fit_tolerance_minutes=(
                                booking_settings_form.cleaned_data["near_fit_tolerance_minutes"]
                            ),
                            cancellation_deadline_hours=(
                                booking_settings_form.cleaned_data["cancellation_deadline_hours"]
                            ),
                            require_phone_for_booking=booking_settings_form.cleaned_data[
                                "require_phone_for_booking"
                            ],
                            booking_flow=booking_settings_form.cleaned_data["booking_flow"],
                            offer_any_master=booking_settings_form.cleaned_data["offer_any_master"],
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        booking_settings_form.add_error(None, _error_text(exc))
                    else:
                        messages.success(request, _("Booking settings saved."))
                        return HttpResponseRedirect(
                            _workspace_url(
                                partner_id=selected_partner.id,
                                tab="booking",
                            )
                        )
        elif selected_tab == "penalties":
            if action != BOT_WORKSPACE_ACTION_SAVE_PENALTY_SETTINGS:
                messages.error(request, _("Unknown penalty settings action."))
            else:
                penalty_settings_form = BotPenaltySettingsWorkspaceForm(request.POST)
                if penalty_settings_form.is_valid():
                    try:
                        update_penalty_settings(
                            actor=request.user,
                            partner=selected_partner,
                            penalties_enabled=penalty_settings_form.cleaned_data[
                                "penalties_enabled"
                            ],
                            late_cancel_penalty_amount=penalty_settings_form.cleaned_data[
                                "late_cancel_penalty_amount"
                            ],
                            no_show_penalty_amount=penalty_settings_form.cleaned_data[
                                "no_show_penalty_amount"
                            ],
                            late_arrival_threshold_minutes=penalty_settings_form.cleaned_data[
                                "late_arrival_threshold_minutes"
                            ],
                            late_arrival_penalty_amount=penalty_settings_form.cleaned_data[
                                "late_arrival_penalty_amount"
                            ],
                        )
                    except (PermissionDenied, ValidationError) as exc:
                        penalty_settings_form.add_error(None, _error_text(exc))
                    else:
                        messages.success(request, _("Penalty settings saved."))
                        return HttpResponseRedirect(
                            _workspace_url(
                                partner_id=selected_partner.id,
                                tab="penalties",
                            )
                        )
        else:
            messages.error(request, _("This bot workspace tab is read-only for now."))

    context = {
        **admin.site.each_context(request),
        "is_nav_sidebar_enabled": False,
        "title": _("Bot"),
        "partners": partners,
        "selected_partner": selected_partner,
        "selected_tab": selected_tab,
        "token_form": token_form,
        "generated_master_link": generated_master_link,
    }
    if selected_partner is not None:
        context["recent_setting_changes"] = _recent_setting_changes(
            partner=selected_partner,
            tab=selected_tab,
        )
        context["settings_warnings"] = partner_settings_warnings(selected_partner)
        context.update(
            _workspace_context(
                partner=selected_partner,
                content_definition=selected_content_definition,
                content_language=selected_content_language,
                content_form=content_form,
                content_preview=content_preview,
                notification_settings_form=notification_settings_form,
                reminder_rules_form=reminder_rules_form,
                booking_settings_form=booking_settings_form,
                penalty_settings_form=penalty_settings_form,
                partner_settings_form=partner_settings_form,
            )
        )
        context["mini_app_form"] = mini_app_form
        context["mini_app_look_form"] = mini_app_look_form
        context["mini_app_settings"] = (
            mini_app_settings_for_partner(selected_partner) if selected_tab == "mini_app" else None
        )
        context["mini_app_texts_form"] = mini_app_texts_form
        context["mini_app_text_language"] = mini_app_text_language
        context["mini_app_text_group"] = mini_app_text_group
        context["mini_app_text_languages"] = MINI_APP_TEXT_LANGUAGES
        context["mini_app_text_groups"] = [
            (group, MINI_APP_TEXT_GROUP_LABELS.get(group, group))
            for group in mini_app_text_groups("uk")
        ]
        context["menus_form"] = menus_form
        context["menu_sections"] = (
            [
                (
                    _("Client menu"),
                    [
                        (MENU_ITEM_LABELS[code], show, order, inline)
                        for code, show, order, inline in menus_form.bound_rows(CLIENT_MENU)
                    ],
                ),
                (
                    _("Master menu"),
                    [
                        (MENU_ITEM_LABELS[code], show, order, inline)
                        for code, show, order, inline in menus_form.bound_rows(MASTER_MENU)
                    ],
                ),
            ]
            if menus_form is not None
            else []
        )
        context["mini_app_platform_ready"] = bool(django_settings.MINI_APP_URL)
        context["mini_app_client_link"] = mini_app_url(
            selected_partner,
            audience=MINI_APP_AUDIENCE_CLIENT,
        )
    return TemplateResponse(request, "bot/workspace.html", context)


# Audit event types that make up the short local change history of each tab.
BOT_WORKSPACE_TAB_AUDIT_EVENTS = {
    "instance": (
        "bot.token_updated",
        "bot.status_changed",
        "bot.connection_checked",
        "bot.master_contact_link_created",
    ),
    "settings": ("partner.settings_updated",),
    "content": ("bot.content_override_saved", "bot.content_override_reset"),
    "notifications": ("notification.settings_updated", "notification.reminder_rules_updated"),
    "booking": ("schedule.settings_updated",),
    "penalties": ("penalty.settings_updated",),
    "menu": ("bot.menus_updated",),
    "mini_app": (
        "bot.mini_app_settings_updated",
        "bot.mini_app_look_updated",
        "bot.mini_app_texts_updated",
    ),
}
RECENT_SETTING_CHANGES_LIMIT = 5


@dataclass(frozen=True, slots=True)
class RecentSettingChange:
    created_at: object
    title: str
    actor: str


def _recent_setting_changes(*, partner, tab: str) -> tuple[RecentSettingChange, ...]:
    event_types = BOT_WORKSPACE_TAB_AUDIT_EVENTS.get(tab, ())
    if not event_types:
        return ()
    return tuple(
        RecentSettingChange(
            created_at=event.created_at,
            title=activity_title(event.event_type),
            actor=activity_actor_label(event),
        )
        for event in recent_audit_events_for_partner(
            partner,
            event_types=event_types,
            limit=RECENT_SETTING_CHANGES_LIMIT,
        )
    )


def _perform_instance_action(*, actor, partner, action: str):
    bot_instance = bot_instance_for_partner(partner)
    if bot_instance is None:
        raise ValidationError(_("Save a bot token before using this action."))

    if action == BOT_WORKSPACE_ACTION_CHECK_CONNECTION:
        checked = check_bot_connection(bot_instance, actor=actor)
        if checked.last_error_code:
            raise ValidationError(
                checked.last_error_message_masked
                or _("Telegram did not accept the current bot configuration.")
            )
        return None
    if action == BOT_WORKSPACE_ACTION_LAUNCH:
        activate_partner_bot(actor=actor, bot_instance=bot_instance)
        return None
    if action == BOT_WORKSPACE_ACTION_PAUSE:
        set_bot_status(
            actor=actor,
            bot_instance=bot_instance,
            status=BotInstance.Status.PAUSED,
        )
        return None
    if action == BOT_WORKSPACE_ACTION_CREATE_MASTER_LINK:
        return create_master_contact_link(actor=actor, partner=partner)
    raise ValidationError(_("Unknown bot action."))


def _workspace_context(
    *,
    partner,
    content_definition: TemplateDefinition | None = None,
    content_language: str = "",
    content_form: BotContentWorkspaceForm | None = None,
    content_preview=None,
    notification_settings_form: BotNotificationSettingsWorkspaceForm | None = None,
    reminder_rules_form: BotReminderRulesWorkspaceForm | None = None,
    booking_settings_form: BotBookingSettingsWorkspaceForm | None = None,
    penalty_settings_form: BotPenaltySettingsWorkspaceForm | None = None,
    partner_settings_form: BotPartnerSettingsWorkspaceForm | None = None,
) -> dict:
    onboarding = partner_onboarding_snapshot(partner=partner)
    bot_instance = onboarding.bot_instance
    overrides = tuple(template_overrides_for_partner(partner))

    context = {
        "bot_instance": bot_instance,
        "setup_status": onboarding.setup_status,
        "setup_steps": tuple((step.label, step.is_complete) for step in onboarding.all_steps),
        "primary_contact": onboarding.primary_contact,
        "notification_settings_form": notification_settings_form,
        "reminder_rules_form": reminder_rules_form,
        "booking_settings_form": booking_settings_form,
        "penalty_settings_form": penalty_settings_form,
        "partner_settings_form": partner_settings_form,
        "content_groups": _content_groups(
            overrides=overrides,
            partner_id=partner.id,
            selected_key=content_definition.key if content_definition else "",
            language=content_language or partner.default_language,
        ),
        "content_override_count": len(overrides),
        "workspace_tabs": _workspace_tabs(
            partner_id=partner.id,
        ),
    }
    if content_definition is not None:
        context.update(
            _content_editor_context(
                partner=partner,
                definition=content_definition,
                language=content_language,
                overrides=overrides,
                content_form=content_form,
                preview=content_preview,
            )
        )
    return context


def _mini_app_look_form(stored) -> BotMiniAppLookWorkspaceForm:
    return BotMiniAppLookWorkspaceForm(
        initial={
            "use_accent_color": bool(stored.accent_color),
            "accent_color": stored.accent_color or "#2481cc",
            "tint_background": stored.tint_background,
        }
    )


def _partner_menus(partner: Partner) -> dict:
    return {menu: menu_items_for_partner(partner, menu) for menu in (CLIENT_MENU, MASTER_MENU)}


def _selected_mini_app_texts(request, *, partner: Partner) -> tuple[str, str]:
    language = request.GET.get("text_language", "").strip() or partner.default_language
    if language not in MINI_APP_TEXT_LANGUAGES:
        language = MINI_APP_TEXT_LANGUAGES[0]
    groups = mini_app_text_groups(language)
    group = request.GET.get("text_group", "").strip()
    if group not in groups:
        group = next(iter(groups))
    return language, group


def _mini_app_texts_form(stored, *, language: str, group: str, data=None):
    return BotMiniAppTextsWorkspaceForm(
        data,
        keys=mini_app_text_groups(language)[group],
        defaults=default_mini_app_texts(language),
        overrides=(stored.text_overrides or {}).get(language, {}),
    )


def _add_mini_app_text_errors(form, exc: ValidationError) -> None:
    for key, errors in getattr(exc, "message_dict", {"__all__": exc.messages}).items():
        form.add_error(key if key in form.fields else None, errors)


def _partner_settings_form(partner: Partner) -> BotPartnerSettingsWorkspaceForm:
    return BotPartnerSettingsWorkspaceForm(
        initial={
            "default_language": partner.default_language,
            "timezone": partner.timezone,
        }
    )


def _notification_settings_form(
    settings: PartnerNotificationSettings | None,
) -> BotNotificationSettingsWorkspaceForm:
    return BotNotificationSettingsWorkspaceForm(
        initial={
            "quiet_hours_enabled": (settings.quiet_hours_enabled if settings is not None else True),
            "quiet_hours_start_local": (
                settings.quiet_hours_start_local
                if settings is not None
                else DEFAULT_QUIET_HOURS_START_LOCAL
            ),
            "quiet_hours_end_local": (
                settings.quiet_hours_end_local
                if settings is not None
                else DEFAULT_QUIET_HOURS_END_LOCAL
            ),
            "morning_digest_enabled": (
                settings.morning_digest_enabled if settings is not None else True
            ),
            "morning_digest_time_local": (
                settings.morning_digest_time_local
                if settings is not None
                else DEFAULT_MORNING_DIGEST_TIME_LOCAL
            ),
            "stale_requested_base_interval_minutes": (
                settings.stale_requested_base_interval_minutes
                if settings is not None
                else DEFAULT_STALE_REQUESTED_INTERVAL_MINUTES
            ),
        }
    )


def _reminder_rules_form(rules: tuple[ReminderRule, ...]) -> BotReminderRulesWorkspaceForm:
    active_client_rules = sorted(
        (rule for rule in rules if rule.is_active and rule.target == ReminderRule.Target.CLIENT),
        key=lambda rule: rule.offset_minutes,
        reverse=True,
    )
    active_master_rule = next(
        (rule for rule in rules if rule.is_active and rule.target == ReminderRule.Target.MASTER),
        None,
    )
    initial: dict[str, object] = {
        "master_enabled": active_master_rule is not None,
    }
    for index, rule in enumerate(active_client_rules[:5], start=1):
        value, unit = _duration_parts(rule.offset_minutes)
        initial[f"client_{index}_value"] = value
        initial[f"client_{index}_unit"] = unit
    if active_master_rule is not None:
        value, unit = _duration_parts(active_master_rule.offset_minutes)
        initial["master_value"] = value
        initial["master_unit"] = unit
    return BotReminderRulesWorkspaceForm(initial=initial)


def _duration_parts(offset_minutes: int) -> tuple[int, str]:
    if offset_minutes % (24 * 60) == 0:
        return offset_minutes // (24 * 60), "days"
    if offset_minutes % 60 == 0:
        return offset_minutes // 60, "hours"
    return offset_minutes, "minutes"


def _booking_settings_form(
    settings: PartnerScheduleSettings | None,
) -> BotBookingSettingsWorkspaceForm:
    return BotBookingSettingsWorkspaceForm(
        initial={
            "confirmation_mode": settings.confirmation_mode if settings is not None else "",
            "slot_step_minutes": (
                settings.slot_step_minutes if settings is not None else DEFAULT_SLOT_STEP_MINUTES
            ),
            "booking_horizon_days": (
                settings.booking_horizon_days
                if settings is not None
                else DEFAULT_BOOKING_HORIZON_DAYS
            ),
            "near_fit_tolerance_minutes": (
                settings.near_fit_tolerance_minutes
                if settings is not None
                else DEFAULT_NEAR_FIT_TOLERANCE_MINUTES
            ),
            "cancellation_deadline_hours": (
                settings.cancellation_deadline_hours
                if settings is not None
                else DEFAULT_CANCELLATION_DEADLINE_HOURS
            ),
            "require_phone_for_booking": (
                settings.require_phone_for_booking if settings is not None else False
            ),
            "booking_flow": (
                settings.booking_flow
                if settings is not None
                else PartnerScheduleSettings.BookingFlow.SERVICE_FIRST
            ),
            "offer_any_master": settings.offer_any_master if settings is not None else True,
        }
    )


def _penalty_settings_form(
    settings: PartnerPenaltySettings | None,
) -> BotPenaltySettingsWorkspaceForm:
    return BotPenaltySettingsWorkspaceForm(
        initial={
            "penalties_enabled": settings.penalties_enabled if settings is not None else False,
            "late_cancel_penalty": _major_amount(
                settings.late_cancel_penalty_amount
                if settings is not None
                else DEFAULT_LATE_CANCEL_PENALTY_AMOUNT
            ),
            "no_show_penalty": _major_amount(
                settings.no_show_penalty_amount
                if settings is not None
                else DEFAULT_NO_SHOW_PENALTY_AMOUNT
            ),
            "late_arrival_threshold_minutes": (
                settings.late_arrival_threshold_minutes
                if settings is not None
                else DEFAULT_LATE_ARRIVAL_THRESHOLD_MINUTES
            ),
            "late_arrival_penalty": _major_amount(
                settings.late_arrival_penalty_amount
                if settings is not None
                else DEFAULT_LATE_ARRIVAL_PENALTY_AMOUNT
            ),
        }
    )


def _major_amount(amount: int) -> Decimal:
    return Money(amount=amount).to_major_decimal()


def _content_groups(
    *,
    overrides,
    partner_id,
    selected_key: str,
    language: str,
) -> tuple[dict, ...]:
    override_pairs = {
        (override.key, override.language)
        for override in overrides
        if override.is_active and override.body
    }
    override_keys = {key for key, _language in override_pairs}
    groups: dict[str, dict[str, object]] = {}
    for definition in SYSTEM_TEMPLATE_DEFINITIONS:
        if not definition.editable:
            continue
        prefix = definition.key.split(".", 1)[0]
        group = groups.setdefault(
            prefix,
            {
                "slug": prefix,
                "label": CONTENT_GROUP_LABELS.get(prefix, prefix.replace("_", " ").title()),
                "key_count": 0,
                "overridden_key_count": 0,
                "items": [],
                "is_selected": False,
            },
        )
        group["key_count"] += 1
        if definition.key in override_keys:
            group["overridden_key_count"] += 1
        item = {
            "key": definition.key,
            "label": _template_label(definition.key),
            "overridden_language_count": sum(
                (definition.key, template_language) in override_pairs
                for template_language in SUPPORTED_TEMPLATE_LANGUAGES
            ),
            "is_selected": definition.key == selected_key,
            "url": _workspace_url(
                partner_id=partner_id,
                tab="content",
                content_key=definition.key,
                language=language,
            ),
        }
        group["items"].append(item)
        if item["is_selected"]:
            group["is_selected"] = True
    return tuple(groups.values())


def _content_editor_context(
    *,
    partner,
    definition: TemplateDefinition,
    language: str,
    overrides,
    content_form: BotContentWorkspaceForm | None,
    preview,
) -> dict:
    selected_override = next(
        (
            override
            for override in overrides
            if override.key == definition.key and override.language == language
        ),
        None,
    )
    if content_form is None:
        content_form = BotContentWorkspaceForm(
            definition=definition,
            initial={"body": selected_override.body if selected_override else ""},
        )
    effective_preview = preview or render_content_template(
        partner=partner,
        key=definition.key,
        language=language,
        context=definition.sample_context,
    )
    active_override_pairs = {
        (override.key, override.language)
        for override in overrides
        if override.is_active and override.body
    }
    return {
        "content_form": content_form,
        "selected_content_definition": definition,
        "selected_content_key": definition.key,
        "selected_content_label": _template_label(definition.key),
        "selected_content_language": language,
        "selected_content_override": selected_override,
        "content_languages": tuple(
            {
                "code": template_language,
                "label": template_language.upper(),
                "is_selected": template_language == language,
                "has_override": (definition.key, template_language) in active_override_pairs,
                "url": _workspace_url(
                    partner_id=partner.id,
                    tab="content",
                    content_key=definition.key,
                    language=template_language,
                ),
            }
            for template_language in SUPPORTED_TEMPLATE_LANGUAGES
        ),
        "content_system_default": definition.translations.get(
            language,
            definition.translations[DEFAULT_TEMPLATE_LANGUAGE],
        ),
        "content_allowed_placeholders": definition.placeholders,
        "content_preview": effective_preview,
        "content_preview_is_draft": preview is not None,
        "content_preview_source": {
            "draft": _("Unsaved draft"),
            "partner_override": _("Partner override"),
            "system_default": _("System default"),
        }.get(effective_preview.source, effective_preview.source),
        "content_type_label": _content_type_label(definition.content_type),
    }


def _workspace_tabs(*, partner_id) -> tuple[BotWorkspaceTab, ...]:
    return tuple(
        BotWorkspaceTab(
            slug=slug,
            label=label,
            url=_workspace_url(partner_id=partner_id, tab=slug),
        )
        for slug, label in BOT_WORKSPACE_TAB_LABELS.items()
    )


def _instance_action_success(action: str) -> str:
    return {
        BOT_WORKSPACE_ACTION_CHECK_CONNECTION: _("Telegram connection checked."),
        BOT_WORKSPACE_ACTION_LAUNCH: _("Bot launched. Restart the polling runner if needed."),
        BOT_WORKSPACE_ACTION_PAUSE: _("Bot paused."),
    }[action]


def _workspace_url(
    *,
    partner_id,
    tab: str,
    content_key: str = "",
    language: str = "",
) -> str:
    params = {"partner": partner_id, "tab": tab}
    if content_key:
        params["key"] = content_key
    if language:
        params["language"] = language
    return f"{reverse('bot:workspace')}?{urlencode(params)}"


def _selected_partner(*, request, partners):
    selected_partner_id = request.GET.get("partner", "").strip()
    if not selected_partner_id:
        return partners[0] if partners else None
    try:
        selected_uuid = UUID(selected_partner_id)
    except (TypeError, ValueError) as exc:
        raise Http404(_("Partner not found.")) from exc
    for partner in partners:
        if partner.id == selected_uuid:
            return partner
    raise Http404(_("Partner not found."))


def _selected_tab(request) -> str:
    selected_tab = request.GET.get("tab", BOT_WORKSPACE_DEFAULT_TAB).strip()
    if selected_tab not in BOT_WORKSPACE_TAB_LABELS:
        raise Http404(_("Bot workspace tab not found."))
    return selected_tab


def _selected_content_definition(request) -> TemplateDefinition:
    editable_definitions = tuple(
        definition for definition in SYSTEM_TEMPLATE_DEFINITIONS if definition.editable
    )
    selected_key = request.GET.get("key", "").strip()
    if not selected_key:
        return editable_definitions[0]
    definition = SYSTEM_TEMPLATE_DEFINITION_BY_KEY.get(selected_key)
    if definition is None or not definition.editable:
        raise Http404(_("Editable content template not found."))
    return definition


def _selected_content_language(*, request, partner) -> str:
    selected_language = request.GET.get("language", "").strip().lower()
    if not selected_language:
        selected_language = partner.default_language or DEFAULT_TEMPLATE_LANGUAGE
    if selected_language not in SUPPORTED_TEMPLATE_LANGUAGES:
        raise Http404(_("Content language not found."))
    return selected_language


def _template_label(key: str) -> str:
    label = CONTENT_TEMPLATE_LABELS.get(key)
    if label is not None:
        return label
    suffix = key.split(".", 1)[-1]
    return suffix.replace("_", " ").strip().title()


def _content_type_label(content_type: str) -> str:
    return {
        "button": _("Button"),
        "message": _("Message"),
    }.get(content_type, content_type.replace("_", " ").title())


def _error_text(exc: PermissionDenied | ValidationError) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(exc.messages)
    return str(exc)
