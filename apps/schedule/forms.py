from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

from django import forms
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.partners.models import Partner
from apps.schedule.models import (
    AvailabilityTemplate,
    AvailabilityTemplateWindow,
    AvailabilityWindow,
    BlockedTime,
    BookingResource,
    PartnerScheduleSettings,
)
from apps.schedule.selectors import availability_window_change_conflicts
from apps.schedule.services import (
    MasterServiceTermsInput,
    validate_availability_template_application,
    validate_availability_template_input,
    validate_availability_template_window_input,
    validate_availability_window_input,
    validate_blocked_time_input,
    validate_schedule_settings_input,
)
from core.money import Money
from core.timezones import get_zone, to_partner_time


class CalendarQuickCreateForm(forms.Form):
    """Collect one trusted-resource calendar action in partner-local time."""

    AVAILABILITY = "availability"
    BLOCKED = "blocked"
    APPOINTMENT = "appointment"

    item_type = forms.ChoiceField(
        label=_("Type"),
        choices=(
            (AVAILABILITY, _("Availability")),
            (BLOCKED, _("Blocked time")),
            (APPOINTMENT, _("Appointment")),
        ),
        widget=forms.RadioSelect,
    )
    day = forms.DateField(
        label=_("Date"),
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    start_time = forms.TimeField(
        label=_("Start time"),
        widget=forms.TimeInput(attrs={"type": "time"}),
    )
    end_time = forms.TimeField(
        label=_("End time"),
        required=False,
        widget=forms.TimeInput(attrs={"type": "time"}),
        help_text=_("Required for availability and blocked time."),
    )
    reason = forms.CharField(
        label=_("Reason"),
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=_("Optional; used only for blocked time."),
    )

    def __init__(self, *args, partner: Partner, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.partner = partner

    def clean(self):
        cleaned_data = super().clean()
        item_type = cleaned_data.get("item_type")
        day = cleaned_data.get("day")
        start_time = cleaned_data.get("start_time")
        if not item_type or day is None or start_time is None:
            return cleaned_data

        partner_zone = get_zone(self.partner.timezone)
        start_at = datetime.combine(day, start_time, tzinfo=partner_zone)
        if start_at < timezone.now():
            self.add_error("start_time", _("New calendar items cannot start in the past."))
            return cleaned_data
        cleaned_data["start_at"] = start_at

        if item_type == self.APPOINTMENT:
            return cleaned_data

        end_time = cleaned_data.get("end_time")
        if end_time is None:
            self.add_error("end_time", _("End time is required for this type."))
            return cleaned_data
        end_at = datetime.combine(day, end_time, tzinfo=partner_zone)
        if end_at <= start_at:
            self.add_error("end_time", _("End time must be after start time."))
            return cleaned_data
        cleaned_data["end_at"] = end_at
        return cleaned_data


class CalendarCopyScheduleForm(forms.Form):
    """Collect a destination for copying one resource's concrete schedule."""

    DAY = "day"
    WEEK = "week"
    SCOPES = (DAY, WEEK)

    target_date = forms.DateField(
        label=_("Target date"),
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )

    def __init__(self, *args, scope: str, source_date: date, **kwargs) -> None:
        if scope not in self.SCOPES:
            raise ValueError("Unknown calendar copy scope.")
        super().__init__(*args, **kwargs)
        self.scope = scope
        self.source_date = self._normalize(source_date)
        self.fields["target_date"].label = (
            _("Target day") if scope == self.DAY else _("Date in target week")
        )
        self.initial.setdefault(
            "target_date",
            self.source_date + timedelta(days=1 if scope == self.DAY else 7),
        )

    def clean_target_date(self) -> date:
        target_date = self._normalize(self.cleaned_data["target_date"])
        if target_date == self.source_date:
            raise forms.ValidationError(_("Choose a different target period."))
        return target_date

    def _normalize(self, value: date) -> date:
        if self.scope == self.WEEK:
            return value - timedelta(days=value.weekday())
        return value


class ScheduleConflictActionForm(forms.Form):
    """Validate tenant-scoped selections from the schedule conflict screen."""

    KEEP_AS_IS = "keep_as_is"
    REQUEST_RESCHEDULE = "request_reschedule"
    REOPEN = "reopen"

    action = forms.ChoiceField(
        choices=(
            (KEEP_AS_IS, _("Keep as is")),
            (REQUEST_RESCHEDULE, _("Request reschedule")),
            (REOPEN, _("Reopen")),
        ),
        widget=forms.HiddenInput,
    )
    appointments = forms.MultipleChoiceField(
        choices=(),
        error_messages={"required": _("Select at least one schedule conflict.")},
    )

    def __init__(self, *args, conflicts, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields["appointments"].choices = tuple(
            (str(conflict.appointment.id), conflict.appointment.client_profile.display_name)
            for conflict in conflicts
        )

    @property
    def appointment_ids(self) -> tuple[UUID, ...]:
        return tuple(UUID(value) for value in self.cleaned_data["appointments"])


class AvailabilityWindowAdminForm(forms.ModelForm):
    """Validate admin-created and edited windows with the schedule domain rules.

    An edit that would leave confirmed appointments outside availability is
    shown back with the affected appointments and saved only after explicit
    confirmation; the appointments themselves are never changed.
    """

    confirm_conflicts = forms.BooleanField(
        label=_("Save anyway; the listed appointments will appear in schedule conflicts"),
        required=False,
    )

    class Meta:
        model = AvailabilityWindow
        fields = ("partner", "booking_resource", "start_at", "end_at", "source_template")

    conflicting_appointments: tuple = ()

    def clean(self):
        cleaned_data = super().clean()
        partner = cleaned_data.get("partner")
        booking_resource = cleaned_data.get("booking_resource")
        source_template = cleaned_data.get("source_template")
        if self.instance_before_edit is not None:
            # Partner, resource, and template are read-only once a window exists.
            partner = partner or self.instance_before_edit.partner
            booking_resource = booking_resource or self.instance_before_edit.booking_resource
            source_template = self.instance_before_edit.source_template
        required_values = (
            partner,
            booking_resource,
            cleaned_data.get("start_at"),
            cleaned_data.get("end_at"),
        )
        if not all(required_values):
            return cleaned_data
        try:
            validate_availability_window_input(
                partner=partner,
                booking_resource=booking_resource,
                start_at=cleaned_data["start_at"],
                end_at=cleaned_data["end_at"],
                source_template=source_template,
            )
        except DjangoValidationError as exc:
            _add_domain_errors(self, exc)
            return cleaned_data
        if self.instance_before_edit is not None:
            self.conflicting_appointments = availability_window_change_conflicts(
                window=self.instance_before_edit,
                start_at=cleaned_data["start_at"],
                end_at=cleaned_data["end_at"],
            )
            if self.conflicting_appointments and not cleaned_data.get("confirm_conflicts"):
                self.add_error(
                    "confirm_conflicts",
                    _(
                        "This change leaves %(count)s confirmed appointment(s) outside "
                        "availability: %(appointments)s. Confirm to save; the appointments "
                        "stay as they are and appear in schedule conflicts."
                    )
                    % {
                        "count": len(self.conflicting_appointments),
                        "appointments": "; ".join(
                            _conflict_label(appointment)
                            for appointment in self.conflicting_appointments
                        ),
                    },
                )
        return cleaned_data

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # Keep the stored interval: ModelForm cleaning writes new values onto the instance.
        # UUID primary keys are set before the first save, so check the adding state.
        editing = not self.instance._state.adding
        self.instance_before_edit = (
            AvailabilityWindow.objects.get(pk=self.instance.pk) if editing else None
        )
        if not editing:
            self.fields.pop("confirm_conflicts")


def _conflict_label(appointment) -> str:
    local_start = to_partner_time(appointment.start_at, appointment.partner.timezone)
    return f"{local_start:%d.%m.%Y %H:%M} {appointment.client_profile.display_name}"


class PartnerScheduleSettingsAdminForm(forms.ModelForm):
    """Validate all partner-controlled booking settings before service writes."""

    class Meta:
        model = PartnerScheduleSettings
        fields = (
            "partner",
            "confirmation_mode",
            "slot_step_minutes",
            "booking_horizon_days",
            "near_fit_tolerance_minutes",
            "cancellation_deadline_hours",
            "require_phone_for_booking",
        )

    def clean(self):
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


class BlockedTimeAdminForm(forms.ModelForm):
    """Validate admin-created blocks with the schedule domain rules."""

    class Meta:
        model = BlockedTime
        fields = ("partner", "booking_resource", "start_at", "end_at", "reason")

    def clean(self):
        cleaned_data = super().clean()
        partner = cleaned_data.get("partner")
        if partner is None and self.instance.pk:
            partner = self.instance.partner
        required_values = (
            partner,
            cleaned_data.get("booking_resource"),
            cleaned_data.get("start_at"),
            cleaned_data.get("end_at"),
        )
        if not all(required_values):
            return cleaned_data
        try:
            validate_blocked_time_input(
                partner=partner,
                booking_resource=cleaned_data["booking_resource"],
                start_at=cleaned_data["start_at"],
                end_at=cleaned_data["end_at"],
            )
        except DjangoValidationError as exc:
            _add_domain_errors(self, exc)
        return cleaned_data


class AvailabilityTemplateAdminForm(forms.ModelForm):
    """Validate reusable schedule template metadata before service writes."""

    class Meta:
        model = AvailabilityTemplate
        fields = ("partner", "name", "is_active", "sort_order")

    def clean(self):
        cleaned_data = super().clean()
        name = cleaned_data.get("name")
        sort_order = cleaned_data.get("sort_order")
        if name is None or sort_order is None:
            return cleaned_data
        try:
            cleaned_data["name"] = validate_availability_template_input(
                name=name,
                sort_order=sort_order,
            )
        except DjangoValidationError as exc:
            _add_domain_errors(self, exc)
        return cleaned_data


class AvailabilityTemplateWindowAdminForm(forms.ModelForm):
    """Validate a weekly template rule before service writes."""

    class Meta:
        model = AvailabilityTemplateWindow
        fields = ("template", "weekday", "start_time", "end_time")

    def clean(self):
        cleaned_data = super().clean()
        template = cleaned_data.get("template")
        if self.instance.pk and template is not None:
            original_partner_id = (
                AvailabilityTemplateWindow.objects.filter(id=self.instance.id)
                .values_list("template__partner_id", flat=True)
                .get()
            )
            if template.partner_id != original_partner_id:
                self.add_error("template", _("Template must belong to the same partner."))
        required_values = (
            cleaned_data.get("weekday"),
            cleaned_data.get("start_time"),
            cleaned_data.get("end_time"),
        )
        if any(value is None for value in required_values):
            return cleaned_data
        try:
            validate_availability_template_window_input(
                weekday=cleaned_data["weekday"],
                start_time=cleaned_data["start_time"],
                end_time=cleaned_data["end_time"],
            )
        except DjangoValidationError as exc:
            _add_domain_errors(self, exc)
        return cleaned_data


class ApplyAvailabilityTemplateAdminForm(forms.Form):
    """Collect a booking resource and future date range for template application."""

    booking_resource = forms.ModelChoiceField(queryset=BookingResource.objects.none())
    start_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    end_date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(
        self,
        *args,
        partner: Partner,
        template: AvailabilityTemplate,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.partner = partner
        self.template = template
        self.fields["booking_resource"].queryset = BookingResource.objects.filter(
            partner=partner,
            is_active=True,
        ).order_by("sort_order", "name")

    def clean(self):
        cleaned_data = super().clean()
        required_values = (
            cleaned_data.get("booking_resource"),
            cleaned_data.get("start_date"),
            cleaned_data.get("end_date"),
        )
        if not all(required_values):
            return cleaned_data
        try:
            validate_availability_template_application(
                partner=self.partner,
                template=self.template,
                booking_resource=cleaned_data["booking_resource"],
                start_date=cleaned_data["start_date"],
                end_date=cleaned_data["end_date"],
            )
        except DjangoValidationError as exc:
            _add_domain_errors(self, exc)
        return cleaned_data


def add_domain_errors_to_calendar_quick_create_form(
    form: CalendarQuickCreateForm,
    exc: DjangoValidationError,
) -> None:
    """Expose schedule-service validation on the calendar adapter form."""

    _add_domain_errors(form, exc)


def add_domain_errors_to_calendar_copy_form(
    form: CalendarCopyScheduleForm,
    exc: DjangoValidationError,
) -> None:
    """Expose copy-service validation on the calendar adapter form."""

    _add_domain_errors(form, exc)


def _add_domain_errors(form: forms.Form, exc: DjangoValidationError) -> None:
    """Map service validation errors back to form fields when possible."""

    if hasattr(exc, "message_dict"):
        for field_name, messages in exc.message_dict.items():
            target = field_name if field_name in form.fields else None
            for message in messages:
                form.add_error(target, message)
        return
    for message in exc.messages:
        form.add_error(None, message)


class MasterForm(forms.Form):
    """A salon master's name, short description for clients, order, and whether they work."""

    name = forms.CharField(label=_("Name"), max_length=255)
    description = forms.CharField(
        label=_("Description for clients"),
        max_length=500,
        required=False,
        widget=forms.Textarea(attrs={"rows": 2}),
        help_text=_("A short line clients see next to the name, for example a specialty."),
    )
    sort_order = forms.IntegerField(
        label=_("Order"),
        min_value=0,
        max_value=9999,
        initial=0,
        help_text=_(
            "Masters are listed by this number; with any free master the first free one gets "
            "the booking."
        ),
    )
    is_active = forms.BooleanField(label=_("Works in the salon"), required=False, initial=True)


def _major_amount(amount_minor: int) -> str:
    """Kopecks as the hryvnias a partner types: "450" or "450.50"."""

    whole, rest = divmod(amount_minor, 100)
    return f"{whole}.{rest:02d}" if rest else str(whole)


class MasterServicesForm(forms.Form):
    """Which services a master performs, with an optional own price (UAH) and duration."""

    def __init__(self, *args, rows, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.rows = []
        for service, terms in rows:
            key = str(service.id)
            offered = terms is None or terms.is_offered
            price = terms.price_amount if terms is not None else None
            self.fields[f"{key}__offered"] = forms.BooleanField(required=False, initial=offered)
            self.fields[f"{key}__price"] = forms.DecimalField(
                required=False,
                min_value=0,
                max_digits=10,
                decimal_places=2,
                initial=_major_amount(price) if price is not None else None,
                widget=forms.NumberInput(
                    attrs={"step": "0.01", "placeholder": _major_amount(service.price_amount)}
                ),
            )
            self.fields[f"{key}__duration"] = forms.IntegerField(
                required=False,
                min_value=1,
                max_value=24 * 60,
                initial=terms.duration_minutes if terms is not None else None,
                widget=forms.NumberInput(attrs={"placeholder": service.duration_minutes}),
            )
            self.rows.append(service)

    def bound_rows(self):
        return [
            (
                service,
                self[f"{service.id}__offered"],
                self[f"{service.id}__price"],
                self[f"{service.id}__duration"],
            )
            for service in self.rows
        ]

    def terms(self) -> list[MasterServiceTermsInput]:
        result = []
        for service in self.rows:
            key = str(service.id)
            price = self.cleaned_data.get(f"{key}__price")
            result.append(
                MasterServiceTermsInput(
                    service_id=service.id,
                    is_offered=bool(self.cleaned_data.get(f"{key}__offered")),
                    price_amount=Money.from_major(price).amount if price is not None else None,
                    duration_minutes=self.cleaned_data.get(f"{key}__duration"),
                )
            )
        return result
