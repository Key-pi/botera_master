from __future__ import annotations

from decimal import Decimal
from zoneinfo import available_timezones

from django import forms
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.translation import gettext_lazy as _

from apps.bot.content import TemplateDefinition
from apps.bot.menus import MENU_ITEMS
from apps.bot.mini_app_texts import mini_app_text_limit
from apps.bot.models import BotInstance, PartnerTemplateOverride
from apps.bot.services import (
    validate_bot_token_for_partner,
    validate_partner_template_override,
    validate_template_body,
)
from apps.notifications.models import (
    MAX_CLIENT_REMINDER_OFFSET_MINUTES,
    MAX_CLIENT_REMINDER_RULES,
    MAX_MASTER_REMINDER_OFFSET_MINUTES,
    MAX_STALE_REQUESTED_INTERVAL_MINUTES,
    MIN_CLIENT_REMINDER_OFFSET_MINUTES,
    MIN_MASTER_REMINDER_OFFSET_MINUTES,
    MIN_STALE_REQUESTED_INTERVAL_MINUTES,
)
from apps.partners.models import PARTNER_LANGUAGE_CHOICES
from apps.schedule.models import (
    ALLOWED_SLOT_STEPS,
    MAX_BOOKING_HORIZON_DAYS,
    MAX_CANCELLATION_DEADLINE_HOURS,
    MAX_NEAR_FIT_TOLERANCE_MINUTES,
    PartnerScheduleSettings,
)
from apps.schedule.services import validate_schedule_settings_input
from core.money import MAX_MAJOR_AMOUNT, Money

BOT_WORKSPACE_ACTION_CHECK_CONNECTION = "check_connection"
BOT_WORKSPACE_ACTION_LAUNCH = "launch"
BOT_WORKSPACE_ACTION_PAUSE = "pause"
BOT_WORKSPACE_ACTION_CREATE_MASTER_LINK = "create_master_link"
BOT_WORKSPACE_ACTION_SAVE_CONTENT = "save_content"
BOT_WORKSPACE_ACTION_PREVIEW_CONTENT = "preview_content"
BOT_WORKSPACE_ACTION_RESET_CONTENT = "reset_content"
BOT_WORKSPACE_ACTION_SAVE_NOTIFICATION_SETTINGS = "save_notification_settings"
BOT_WORKSPACE_ACTION_SAVE_REMINDER_RULES = "save_reminder_rules"
BOT_WORKSPACE_ACTION_SAVE_BOOKING_SETTINGS = "save_booking_settings"
BOT_WORKSPACE_ACTION_SAVE_PENALTY_SETTINGS = "save_penalty_settings"
BOT_WORKSPACE_ACTION_SAVE_PARTNER_SETTINGS = "save_partner_settings"
BOT_WORKSPACE_ACTION_SAVE_MINI_APP = "save_mini_app"
BOT_WORKSPACE_ACTION_SAVE_MINI_APP_TEXTS = "save_mini_app_texts"
BOT_WORKSPACE_ACTION_SAVE_MINI_APP_LOOK = "save_mini_app_look"
BOT_WORKSPACE_ACTION_SAVE_MENUS = "save_menus"
BOT_WORKSPACE_ACTION_RESET_MENUS = "reset_menus"

PARTNER_TIMEZONE_CHOICES = tuple(
    (timezone_name, timezone_name) for timezone_name in sorted(available_timezones())
)

DURATION_UNIT_CHOICES = (
    ("minutes", _("Minutes")),
    ("hours", _("Hours")),
    ("days", _("Days")),
)
DURATION_UNIT_MULTIPLIERS = {
    "minutes": 1,
    "hours": 60,
    "days": 24 * 60,
}


class PartnerTemplateOverrideAdminForm(forms.ModelForm):
    """Validate a raw override row with the same rules as the Bot workspace."""

    class Meta:
        model = PartnerTemplateOverride
        fields = ["partner", "key", "language", "body", "is_active"]

    def clean(self):
        cleaned_data = super().clean()
        key = cleaned_data.get("key") or getattr(self.instance, "key", "")
        language = cleaned_data.get("language") or getattr(self.instance, "language", "")
        body = cleaned_data.get("body", "")
        if not key or not language:
            return cleaned_data
        try:
            cleaned_key, cleaned_language, cleaned_body = validate_partner_template_override(
                key=key,
                language=language,
                body=body or "",
            )
        except DjangoValidationError as exc:
            if hasattr(exc, "message_dict"):
                for field_name, messages in exc.message_dict.items():
                    target = field_name if field_name in self.fields else None
                    for message in messages:
                        self.add_error(target, message)
            else:
                self.add_error("body", exc)
            return cleaned_data
        cleaned_data.update(key=cleaned_key, language=cleaned_language, body=cleaned_body)
        return cleaned_data


class BotInstanceAdminForm(forms.ModelForm):
    """Admin adapter form that accepts a token without ever rendering it back."""

    new_token = forms.CharField(
        label=_("New bot token"),
        required=False,
        strip=True,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"autocomplete": "new-password"},
        ),
        help_text=_(
            "Enter a token from BotFather. The saved token is encrypted and cannot be shown "
            "again. Leave blank to keep the current token."
        ),
    )

    class Meta:
        model = BotInstance
        fields = ("partner",)

    def clean_new_token(self) -> str:
        raw_token = self.cleaned_data.get("new_token", "")
        if not raw_token:
            if not self.instance.pk or not self.instance.has_token:
                raise forms.ValidationError(_("A Telegram bot token is required."))
            return ""

        partner = self.cleaned_data.get("partner")
        if partner is None and self.instance.pk:
            partner = self.instance.partner
        if partner is None:
            return raw_token

        try:
            return validate_bot_token_for_partner(partner=partner, raw_token=raw_token)
        except DjangoValidationError as exc:
            raise forms.ValidationError(exc.messages) from exc


class BotTokenWorkspaceForm(forms.Form):
    """Accept a replacement token without ever rendering the stored value."""

    new_token = forms.CharField(
        label=_("New bot token"),
        strip=True,
        widget=forms.PasswordInput(
            render_value=False,
            attrs={"autocomplete": "new-password"},
        ),
        help_text=_("The saved token remains encrypted and is never shown again."),
    )

    def __init__(self, *args, partner, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.partner = partner

    def clean_new_token(self) -> str:
        raw_token = self.cleaned_data["new_token"]
        try:
            return validate_bot_token_for_partner(
                partner=self.partner,
                raw_token=raw_token,
            )
        except DjangoValidationError as exc:
            raise forms.ValidationError(exc.messages) from exc


class BotWorkspaceActionForm(forms.Form):
    """Constrain operational workspace actions to a small explicit allowlist."""

    action = forms.ChoiceField(
        widget=forms.HiddenInput,
        choices=(
            (BOT_WORKSPACE_ACTION_CHECK_CONNECTION, _("Check connection")),
            (BOT_WORKSPACE_ACTION_LAUNCH, _("Launch bot")),
            (BOT_WORKSPACE_ACTION_PAUSE, _("Pause bot")),
            (BOT_WORKSPACE_ACTION_CREATE_MASTER_LINK, _("Connect master Telegram")),
        ),
    )


class BotPartnerSettingsWorkspaceForm(forms.Form):
    """Validate partner-controlled language and timezone defaults."""

    default_language = forms.ChoiceField(
        label=_("Default bot language"),
        choices=PARTNER_LANGUAGE_CHOICES,
    )
    timezone = forms.ChoiceField(
        label=_("Timezone"),
        choices=PARTNER_TIMEZONE_CHOICES,
    )


class BotMiniAppWorkspaceForm(forms.Form):
    """Switch the Telegram Mini App on or off for clients and for the master."""

    client_app_enabled = forms.BooleanField(
        label=_("Mini App for clients"),
        required=False,
        help_text=_(
            "Clients get an \"Open the app\" button in the bot menu and after booking; the app "
            "offers booking, their bookings, and profile."
        ),
    )
    master_app_enabled = forms.BooleanField(
        label=_("Mini App for the master"),
        required=False,
        help_text=_(
            "The master gets an \"Open in the app\" button in the workspace and on new requests; "
            "the app offers the calendar, appointment cards, and the schedule."
        ),
    )
    button_after_booking = forms.BooleanField(
        label=_("App button after a booking"),
        required=False,
        help_text=_("Under the booking confirmation; opens the new booking."),
    )
    button_on_client_notifications = forms.BooleanField(
        label=_("App button on client notifications"),
        required=False,
        help_text=_("On confirmations, changes, proposals, and reminders; opens that booking."),
    )
    button_on_master_requests = forms.BooleanField(
        label=_("App button on request notifications"),
        required=False,
        help_text=_("On new and waiting booking requests to the master; opens that request."),
    )
    chat_menu_button = forms.BooleanField(
        label=_("Chat menu button opens the app"),
        required=False,
        help_text=_(
            "The button next to the message field opens the app in every chat with the bot, "
            "so it works only while the Mini App for clients is on. Its label is the content "
            "key profile.menu_button."
        ),
    )


class BotMiniAppLookWorkspaceForm(forms.Form):
    """The partner's own colors in the Mini App, over the user's Telegram theme."""

    use_accent_color = forms.BooleanField(
        label=_("Use our own main color"),
        required=False,
        help_text=_(
            "Buttons, the chosen date and time, the active tab, and links take this color "
            "instead of the accent of the client's Telegram theme. The app adjusts its shade "
            "where needed so text stays readable in light and dark themes."
        ),
    )
    accent_color = forms.CharField(
        label=_("Main color"),
        required=False,
        initial="#2481cc",
        widget=forms.TextInput(attrs={"type": "color"}),
    )
    tint_background = forms.BooleanField(
        label=_("Tint the background"),
        required=False,
        help_text=_("A light tint of the main color on the page; cards keep the theme's color."),
    )

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("use_accent_color"):
            cleaned["accent_color"] = ""
            cleaned["tint_background"] = False
        return cleaned


class BotMiniAppTextsWorkspaceForm(forms.Form):
    """The partner's wording for one group of Mini App texts in one language."""

    def __init__(self, *args, keys, defaults: dict, overrides: dict, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        for key in keys:
            default = defaults[key]
            self.fields[key] = forms.CharField(
                label=key,
                required=False,
                max_length=mini_app_text_limit(key),
                initial=overrides.get(key, ""),
                help_text=default,
                widget=(
                    forms.Textarea(attrs={"rows": 2, "placeholder": default})
                    if len(default) > 60
                    else forms.TextInput(attrs={"placeholder": default})
                ),
            )


class BotMenusWorkspaceForm(forms.Form):
    """Which buttons the client and master menus show, in what order and rows."""

    def __init__(self, *args, menus: dict, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.menu_rows = {}
        for menu, codes in MENU_ITEMS.items():
            current = {entry["item"]: (index, entry) for index, entry in enumerate(menus[menu])}
            rows = []
            for code in codes:
                position, entry = current.get(code, (None, None))
                show = forms.BooleanField(required=False, initial=entry is not None)
                order = forms.IntegerField(
                    min_value=1,
                    max_value=99,
                    initial=(position + 1) if position is not None else len(codes),
                )
                inline = forms.BooleanField(
                    required=False,
                    initial=bool(entry and entry.get("inline")),
                )
                self.fields[f"{menu}__{code}__show"] = show
                self.fields[f"{menu}__{code}__order"] = order
                self.fields[f"{menu}__{code}__inline"] = inline
                rows.append(code)
            self.menu_rows[menu] = rows

    def clean(self):
        cleaned = super().clean()
        for menu in MENU_ITEMS:
            # An empty saved menu would quietly mean "the built-in menu" (reset does that),
            # and the app button alone disappears whenever the app is off.
            shown = [code for code in MENU_ITEMS[menu] if cleaned.get(f"{menu}__{code}__show")]
            if not [code for code in shown if code != "open_app"]:
                raise forms.ValidationError(
                    _(
                        "Keep at least one button besides the app button in each menu, or restore "
                        "the built-in menus."
                    )
                )
        return cleaned

    def menu_items(self, menu: str) -> list[dict]:
        """The shown buttons of ``menu`` sorted by their order, in the stored form."""

        shown = [
            (self.cleaned_data[f"{menu}__{code}__order"], index, code)
            for index, code in enumerate(MENU_ITEMS[menu])
            if self.cleaned_data.get(f"{menu}__{code}__show")
        ]
        return [
            {"item": code, "inline": bool(self.cleaned_data.get(f"{menu}__{code}__inline"))}
            for _order, _index, code in sorted(shown)
        ]

    def bound_rows(self, menu: str) -> list[tuple]:
        return [
            (
                code,
                self[f"{menu}__{code}__show"],
                self[f"{menu}__{code}__order"],
                self[f"{menu}__{code}__inline"],
            )
            for code in self.menu_rows[menu]
        ]


class BotContentWorkspaceActionForm(forms.Form):
    """Constrain content editor commands to its explicit workspace actions."""

    action = forms.ChoiceField(
        widget=forms.HiddenInput,
        choices=(
            (BOT_WORKSPACE_ACTION_SAVE_CONTENT, _("Save content")),
            (BOT_WORKSPACE_ACTION_PREVIEW_CONTENT, _("Preview content")),
            (BOT_WORKSPACE_ACTION_RESET_CONTENT, _("Reset content")),
        ),
    )


class BotContentWorkspaceForm(forms.Form):
    """Validate one localized partner override without trusting submitted metadata."""

    body = forms.CharField(
        label=_("Custom text"),
        required=False,
        strip=True,
        widget=forms.Textarea(
            attrs={
                "rows": 10,
                "spellcheck": "true",
                "placeholder": _("Leave empty to use the system default."),
            }
        ),
        help_text=_("Leave empty and save to restore the system default for this language."),
    )

    def __init__(self, *args, definition: TemplateDefinition, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.definition = definition
        if definition.content_type == "button":
            self.fields["body"].widget.attrs["maxlength"] = 64

    def clean_body(self) -> str:
        body = self.cleaned_data["body"].strip()
        if not body:
            return ""
        try:
            validate_template_body(
                body=body,
                allowed_placeholders=self.definition.placeholders,
                sample_context=self.definition.sample_context,
                content_type=self.definition.content_type,
            )
        except DjangoValidationError as exc:
            raise forms.ValidationError(exc.messages) from exc
        return body


class BotNotificationSettingsWorkspaceForm(forms.Form):
    """Validate partner-controlled notification timing settings."""

    quiet_hours_enabled = forms.BooleanField(
        label=_("Quiet hours enabled"),
        required=False,
    )
    quiet_hours_start_local = forms.TimeField(
        label=_("Quiet hours start"),
        input_formats=("%H:%M",),
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    quiet_hours_end_local = forms.TimeField(
        label=_("Quiet hours end"),
        input_formats=("%H:%M",),
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    morning_digest_enabled = forms.BooleanField(
        label=_("Morning digest enabled"),
        required=False,
    )
    morning_digest_time_local = forms.TimeField(
        label=_("Morning digest time"),
        input_formats=("%H:%M",),
        widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}),
    )
    stale_requested_base_interval_minutes = forms.IntegerField(
        label=_("First pending-request reminder after"),
        min_value=MIN_STALE_REQUESTED_INTERVAL_MINUTES,
        max_value=MAX_STALE_REQUESTED_INTERVAL_MINUTES,
        widget=forms.NumberInput(
            attrs={
                "min": MIN_STALE_REQUESTED_INTERVAL_MINUTES,
                "max": MAX_STALE_REQUESTED_INTERVAL_MINUTES,
                "step": 5,
            }
        ),
        help_text=_("Minutes"),
    )


class BotReminderRulesWorkspaceForm(forms.Form):
    """Collect up to five client reminder offsets and one optional master rule."""

    master_enabled = forms.BooleanField(
        label=_("Master reminder enabled"),
        required=False,
    )
    master_value = forms.IntegerField(
        label=_("Master reminder"),
        min_value=1,
        required=False,
        widget=forms.NumberInput(attrs={"min": 1, "aria-label": _("Master reminder amount")}),
    )
    master_unit = forms.ChoiceField(
        label=_("Master reminder unit"),
        choices=DURATION_UNIT_CHOICES,
        initial="minutes",
        widget=forms.Select(attrs={"aria-label": _("Master reminder unit")}),
    )

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        for index in range(1, MAX_CLIENT_REMINDER_RULES + 1):
            self.fields[f"client_{index}_value"] = forms.IntegerField(
                label=_("Client reminder %(number)s") % {"number": index},
                min_value=1,
                required=False,
                widget=forms.NumberInput(
                    attrs={
                        "min": 1,
                        "aria-label": _("Client reminder %(number)s amount") % {"number": index},
                    }
                ),
            )
            self.fields[f"client_{index}_unit"] = forms.ChoiceField(
                label=_("Client reminder %(number)s unit") % {"number": index},
                choices=DURATION_UNIT_CHOICES,
                initial="minutes",
                widget=forms.Select(
                    attrs={"aria-label": _("Client reminder %(number)s unit") % {"number": index}}
                ),
            )

    @property
    def client_rows(self) -> tuple[tuple[int, forms.BoundField, forms.BoundField], ...]:
        return tuple(
            (
                index,
                self[f"client_{index}_value"],
                self[f"client_{index}_unit"],
            )
            for index in range(1, MAX_CLIENT_REMINDER_RULES + 1)
        )

    def clean(self) -> dict:
        cleaned_data = super().clean()
        client_offsets: list[int] = []
        for index in range(1, MAX_CLIENT_REMINDER_RULES + 1):
            value = cleaned_data.get(f"client_{index}_value")
            if value is None:
                continue
            unit = cleaned_data.get(f"client_{index}_unit")
            if unit is None:
                continue
            offset = value * DURATION_UNIT_MULTIPLIERS[unit]
            if (
                not MIN_CLIENT_REMINDER_OFFSET_MINUTES
                <= offset
                <= (MAX_CLIENT_REMINDER_OFFSET_MINUTES)
            ):
                self.add_error(
                    f"client_{index}_value",
                    _("Client reminders must be between 15 minutes and 30 days."),
                )
                continue
            client_offsets.append(offset)

        if len(set(client_offsets)) != len(client_offsets):
            raise forms.ValidationError(_("Client reminder times must be unique."))

        master_offset = None
        if cleaned_data.get("master_enabled"):
            master_value = cleaned_data.get("master_value")
            master_unit = cleaned_data.get("master_unit")
            if master_value is None:
                self.add_error("master_value", _("Enter a master reminder time."))
            elif master_unit is not None:
                master_offset = master_value * DURATION_UNIT_MULTIPLIERS[master_unit]
                if (
                    not MIN_MASTER_REMINDER_OFFSET_MINUTES
                    <= master_offset
                    <= (MAX_MASTER_REMINDER_OFFSET_MINUTES)
                ):
                    self.add_error(
                        "master_value",
                        _("Master reminder must be between 5 minutes and 7 days."),
                    )

        cleaned_data["client_offsets_minutes"] = tuple(sorted(client_offsets, reverse=True))
        cleaned_data["master_offset_minutes"] = master_offset
        return cleaned_data


class BotBookingSettingsWorkspaceForm(forms.Form):
    """Validate one complete partner booking-rules update."""

    confirmation_mode = forms.ChoiceField(
        label=_("Booking confirmation"),
        choices=(
            ("", _("Select confirmation mode")),
            (PartnerScheduleSettings.ConfirmationMode.AUTO, _("Auto-confirm")),
            (PartnerScheduleSettings.ConfirmationMode.MANUAL, _("Manual confirmation")),
        ),
    )
    slot_step_minutes = forms.TypedChoiceField(
        label=_("Slot step"),
        choices=tuple((value, f"{value} minutes") for value in ALLOWED_SLOT_STEPS),
        coerce=int,
    )
    booking_horizon_days = forms.IntegerField(
        label=_("Booking horizon"),
        min_value=1,
        max_value=MAX_BOOKING_HORIZON_DAYS,
        widget=forms.NumberInput(attrs={"min": 1, "max": MAX_BOOKING_HORIZON_DAYS}),
        help_text=_("Days"),
    )
    near_fit_tolerance_minutes = forms.IntegerField(
        label=_("Near-fit tolerance"),
        min_value=0,
        max_value=MAX_NEAR_FIT_TOLERANCE_MINUTES,
        widget=forms.NumberInput(attrs={"min": 0, "max": MAX_NEAR_FIT_TOLERANCE_MINUTES}),
        help_text=_("Minutes"),
    )
    cancellation_deadline_hours = forms.IntegerField(
        label=_("Cancellation deadline"),
        min_value=0,
        max_value=MAX_CANCELLATION_DEADLINE_HOURS,
        widget=forms.NumberInput(attrs={"min": 0, "max": MAX_CANCELLATION_DEADLINE_HOURS}),
        help_text=_("Hours before appointment"),
    )
    require_phone_for_booking = forms.BooleanField(
        label=_("Require phone for booking"),
        required=False,
    )
    booking_flow = forms.TypedChoiceField(
        label=_("Booking order in a salon"),
        choices=PartnerScheduleSettings.BookingFlow.choices,
        required=False,
        empty_value=None,
        help_text=_("Used once the salon has more than one working master (Masters page)."),
    )
    offer_any_master = forms.BooleanField(
        label=_("Offer any free master"),
        required=False,
        help_text=_(
            "Clients can skip choosing and see every free time; the first free master in the "
            "salon's order gets the booking."
        ),
    )

    def clean(self) -> dict:
        cleaned_data = super().clean()
        field_names = (
            "confirmation_mode",
            "slot_step_minutes",
            "booking_horizon_days",
            "near_fit_tolerance_minutes",
            "cancellation_deadline_hours",
            "require_phone_for_booking",
        )
        if any(cleaned_data.get(field_name) is None for field_name in field_names):
            return cleaned_data
        try:
            validate_schedule_settings_input(
                confirmation_mode=cleaned_data["confirmation_mode"],
                slot_step_minutes=cleaned_data["slot_step_minutes"],
                booking_horizon_days=cleaned_data["booking_horizon_days"],
                near_fit_tolerance_minutes=cleaned_data["near_fit_tolerance_minutes"],
                cancellation_deadline_hours=cleaned_data["cancellation_deadline_hours"],
                require_phone_for_booking=cleaned_data["require_phone_for_booking"],
            )
        except DjangoValidationError as exc:
            _add_domain_errors(self, exc)
        return cleaned_data


class BotPenaltySettingsWorkspaceForm(forms.Form):
    """Validate one complete partner penalty-rules update."""

    penalties_enabled = forms.BooleanField(
        label=_("Enable penalties"),
        required=False,
    )
    late_cancel_penalty = forms.DecimalField(
        label=_("Late-cancellation penalty"),
        min_value=Decimal("0"),
        max_value=MAX_MAJOR_AMOUNT,
        max_digits=10,
        decimal_places=2,
        help_text="UAH",
    )
    no_show_penalty = forms.DecimalField(
        label=_("No-show penalty"),
        min_value=Decimal("0"),
        max_value=MAX_MAJOR_AMOUNT,
        max_digits=10,
        decimal_places=2,
        help_text="UAH",
    )
    late_arrival_threshold_minutes = forms.IntegerField(
        label=_("Late-arrival threshold"),
        min_value=1,
        widget=forms.NumberInput(attrs={"min": 1}),
        help_text=_("Minutes"),
    )
    late_arrival_penalty = forms.DecimalField(
        label=_("Late-arrival penalty"),
        min_value=Decimal("0"),
        max_value=MAX_MAJOR_AMOUNT,
        max_digits=10,
        decimal_places=2,
        help_text="UAH",
    )

    def clean(self) -> dict:
        cleaned_data = super().clean()
        money_fields = {
            "late_cancel_penalty": "late_cancel_penalty_amount",
            "no_show_penalty": "no_show_penalty_amount",
            "late_arrival_penalty": "late_arrival_penalty_amount",
        }
        for form_field, service_field in money_fields.items():
            value = cleaned_data.get(form_field)
            if value is not None:
                cleaned_data[service_field] = Money.from_major(value).amount
        return cleaned_data


def _add_domain_errors(form: forms.Form, exc: DjangoValidationError) -> None:
    if hasattr(exc, "message_dict"):
        for field_name, errors in exc.message_dict.items():
            target = field_name if field_name in form.fields else None
            for error in errors:
                form.add_error(target, error)
        return
    for error in exc.messages:
        form.add_error(None, error)
