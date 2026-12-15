from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from django import forms
from django.contrib.admin.widgets import AdminSplitDateTime
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import QuerySet
from django.forms import BaseFormSet, formset_factory
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.selectors import partner_ids_for_user
from apps.appointments.models import Appointment
from apps.appointments.proposals import AppointmentProposalOptionInput
from apps.appointments.services import (
    MAX_APPOINTMENT_PRIVATE_NOTE_LENGTH,
    MAX_CLIENT_VISIBLE_TEXT_LENGTH,
    AppointmentServiceItemInput,
    available_appointment_status_targets,
)
from apps.catalog.models import DEFAULT_CURRENCY, MAX_SERVICE_DURATION_MINUTES, Service
from apps.clients.models import ClientProfile
from apps.partners.models import Partner
from apps.schedule.models import BookingResource
from core.money import MAX_MAJOR_AMOUNT
from core.timezones import get_zone


class ManualAppointmentAdminForm(forms.Form):
    """Collect tenant-safe appointment and client data for the admin use case."""

    partner = forms.ModelChoiceField(queryset=Partner.objects.none())
    booking_resource = forms.ModelChoiceField(
        queryset=BookingResource.objects.none(),
        label=_("Calendar resource"),
    )
    start_at = forms.SplitDateTimeField(
        label=_("Start time"),
        widget=AdminSplitDateTime,
    )
    client_profile = forms.ModelChoiceField(
        queryset=ClientProfile.objects.none(),
        required=False,
        label=_("Existing client"),
        help_text=_("Choose an existing client, or create a manual client below."),
    )
    new_client_name = forms.CharField(
        max_length=255,
        required=False,
        label=_("New client name"),
    )
    new_client_phone = forms.CharField(
        max_length=32,
        required=False,
        label=_("New client phone"),
        help_text=_("A new manual client needs at least a name or phone."),
    )
    client_comment = forms.CharField(
        max_length=MAX_CLIENT_VISIBLE_TEXT_LENGTH,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    private_master_note = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, actor, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        visible_partner_ids = partner_ids_for_user(actor)
        if actor.is_superuser:
            partners = Partner.objects.all()
        else:
            partners = Partner.objects.filter(id__in=visible_partner_ids)
        partners = partners.order_by("name")
        self.fields["partner"].queryset = partners

        selected_partner_id = self._selected_partner_id(partners=partners)
        if selected_partner_id is not None:
            selected_partner = partners.get(id=selected_partner_id)
            resources = BookingResource.objects.filter(
                partner_id=selected_partner_id,
                is_active=True,
            )
            clients = ClientProfile.objects.filter(partner_id=selected_partner_id)
            self.fields["start_at"].help_text = _("Enter local time in %(timezone)s.") % {
                "timezone": selected_partner.timezone,
            }
        elif actor.is_superuser:
            resources = BookingResource.objects.filter(is_active=True)
            clients = ClientProfile.objects.all()
            self.fields["start_at"].help_text = _(
                "The entered time uses the selected partner's timezone."
            )
        else:
            resources = BookingResource.objects.filter(
                partner_id__in=visible_partner_ids,
                is_active=True,
            )
            clients = ClientProfile.objects.filter(partner_id__in=visible_partner_ids)

        self.fields["booking_resource"].queryset = resources.order_by("sort_order", "name")
        self.fields["client_profile"].queryset = clients.select_related(
            "telegram_identity"
        ).order_by("name", "created_at")

    def clean(self):
        cleaned_data = super().clean()
        partner = cleaned_data.get("partner")
        resource = cleaned_data.get("booking_resource")
        client_profile = cleaned_data.get("client_profile")
        new_client_name = (cleaned_data.get("new_client_name") or "").strip()
        new_client_phone = (cleaned_data.get("new_client_phone") or "").strip()
        start_at = cleaned_data.get("start_at")

        if partner is not None and start_at is not None:
            wall_clock = start_at
            if timezone.is_aware(wall_clock):
                wall_clock = timezone.make_naive(
                    wall_clock,
                    timezone.get_current_timezone(),
                )
            cleaned_data["start_at"] = timezone.make_aware(
                wall_clock,
                get_zone(partner.timezone),
            )

        if partner is not None and resource is not None and resource.partner_id != partner.id:
            self.add_error(
                "booking_resource",
                _("Calendar resource must belong to the selected partner."),
            )
        if (
            partner is not None
            and client_profile is not None
            and client_profile.partner_id != partner.id
        ):
            self.add_error(
                "client_profile",
                _("Client must belong to the selected partner."),
            )

        has_new_client = bool(new_client_name or new_client_phone)
        if client_profile is not None and has_new_client:
            self.add_error(
                "client_profile",
                _("Choose an existing client or enter a new client, not both."),
            )
        elif client_profile is None and not has_new_client:
            self.add_error(
                "client_profile",
                _("Choose an existing client or enter a new client name or phone."),
            )

        cleaned_data["new_client_name"] = new_client_name
        cleaned_data["new_client_phone"] = new_client_phone
        return cleaned_data

    def _selected_partner_id(self, *, partners):
        raw_partner_id = self.data.get("partner") if self.is_bound else self.initial.get("partner")
        if raw_partner_id:
            try:
                parsed_partner_id = UUID(str(raw_partner_id))
            except (TypeError, ValueError):
                return None
            if partners.filter(id=parsed_partner_id).exists():
                return parsed_partner_id
        if partners.count() == 1:
            partner_id = partners.values_list("id", flat=True).get()
            self.initial.setdefault("partner", partner_id)
            return partner_id
        return None


class AppointmentStatusAdminForm(forms.Form):
    """Collect one allowed status transition or final-status correction."""

    new_status = forms.ChoiceField(label=_("New status"))
    reason = forms.CharField(
        max_length=MAX_CLIENT_VISIBLE_TEXT_LENGTH,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_(
            "Shown to the client for cancellations. Required for final-status corrections."
        ),
    )

    def __init__(self, *args, appointment: Appointment, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.appointment = appointment
        targets = available_appointment_status_targets(appointment=appointment)
        self.fields["new_status"].choices = [("", _("Select status"))] + [
            (status, Appointment.Status(status).label) for status in targets
        ]
        if appointment.is_final:
            self.fields["reason"].required = True
            self.fields["reason"].help_text = _(
                "Required audit reason for correcting a final appointment status."
            )
            self.fields["client_message"] = forms.CharField(
                label=_("Message to client"),
                required=False,
                max_length=1000,
                widget=forms.Textarea(attrs={"rows": 3}),
                help_text=_(
                    "Optional. Shown to the client with the correction notice when the "
                    "client has a Telegram connection."
                ),
            )

    def clean_reason(self) -> str:
        reason = self.cleaned_data.get("reason", "").strip()
        if self.appointment.is_final and not reason:
            raise forms.ValidationError(_("Correction reason is required."))
        return reason


class AppointmentMoveToMasterAdminForm(forms.Form):
    """Give a booking to another master of the salon (time, services and price stay)."""

    booking_resource = forms.ModelChoiceField(
        label=_("New master"),
        queryset=BookingResource.objects.none(),
        empty_label=None,
        help_text=_(
            "Only masters who do every service of this booking and are free then are listed."
        ),
    )
    reason = forms.CharField(
        label=_("Reason"),
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("For the activity log only; the client is not shown it."),
    )

    def __init__(self, *args, masters=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["booking_resource"].queryset = BookingResource.objects.filter(
            id__in=[master.id for master in masters]
        ).order_by("sort_order", "name")


class AppointmentPrivateNoteAdminForm(forms.Form):
    """Edit the master-only note of one appointment."""

    private_master_note = forms.CharField(
        label=_("Private note"),
        required=False,
        max_length=MAX_APPOINTMENT_PRIVATE_NOTE_LENGTH,
        widget=forms.Textarea(attrs={"rows": 5}),
        help_text=_(
            "Only you see this note. The client is not notified, and the text is not "
            "written to the activity log. Leave empty to remove the note."
        ),
    )


class AppointmentChangeAdminForm(forms.Form):
    """Collect a client-visible appointment change (time and comment).

    Service lines come from ``ManualAppointmentServiceItemFormSet`` next to it.
    """

    start_at = forms.SplitDateTimeField(
        label=_("Start time"),
        widget=AdminSplitDateTime,
    )
    client_comment = forms.CharField(
        label=_("Comment visible to the client"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    reason = forms.CharField(
        label=_("Reason"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Optional. Saved in the activity log."),
    )

    def __init__(self, *args, appointment: Appointment, **kwargs) -> None:
        self.appointment = appointment
        kwargs.setdefault("initial", appointment_change_initial(appointment))
        super().__init__(*args, **kwargs)
        self.fields["start_at"].help_text = _("Enter local time in %(timezone)s.") % {
            "timezone": appointment.partner.timezone,
        }

    def clean_start_at(self):
        localized = _partner_local_datetime(
            self.cleaned_data["start_at"],
            self.appointment.partner.timezone,
        )
        if localized <= timezone.now():
            raise forms.ValidationError(_("Choose a time in the future."))
        return localized

    def clean_client_comment(self) -> str:
        return self.cleaned_data.get("client_comment", "").strip()

    def clean_reason(self) -> str:
        return self.cleaned_data.get("reason", "").strip()


class AppointmentChangeProposalAdminForm(AppointmentChangeAdminForm):
    """Collect client-visible changes that the client must accept first."""

    reason = None
    message = forms.CharField(
        max_length=MAX_CLIENT_VISIBLE_TEXT_LENGTH,
        label=_("Message to the client"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Optional. Shown to the client with the proposed changes."),
    )

    def clean_message(self) -> str:
        return self.cleaned_data.get("message", "").strip()


def appointment_change_initial(appointment: Appointment) -> dict:
    local_start = timezone.localtime(
        appointment.start_at,
        get_zone(appointment.partner.timezone),
    ).replace(tzinfo=None)
    return {"start_at": local_start, "client_comment": appointment.client_comment}


def appointment_service_line_initial(
    appointment: Appointment,
    *,
    service_queryset: QuerySet[Service],
) -> list[dict]:
    """Prefill one service row per booked line with its booked price and duration.

    A line whose catalog service is no longer selectable is offered as a custom
    line with the booked name, so saving the form unchanged keeps it as it was.
    """

    selectable_ids = set(service_queryset.values_list("id", flat=True))
    rows: list[dict] = []
    for item in appointment.service_items.select_related("service").order_by("sort_order"):
        row = {
            "description": item.description_snapshot,
            "price": Decimal(item.price_amount) / 100,
            "duration_minutes": item.duration_minutes,
        }
        if item.service_id is not None and item.service_id in selectable_ids:
            row["service"] = item.service_id
        else:
            row["custom_name"] = item.service_name_snapshot
        if item.service is not None and item.description_snapshot == item.service.description:
            row["description"] = ""
        rows.append(row)
    return rows


def _partner_local_datetime(value, timezone_name: str):
    wall_clock = value
    if timezone.is_aware(wall_clock):
        wall_clock = timezone.make_naive(wall_clock, timezone.get_current_timezone())
    return timezone.make_aware(wall_clock, get_zone(timezone_name))


class AppointmentProposalAdminForm(forms.Form):
    """Collect client-visible metadata for a master-created time proposal."""

    message = forms.CharField(
        max_length=MAX_CLIENT_VISIBLE_TEXT_LENGTH,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Optional message shown to the client with the proposed times."),
    )
    reason = forms.CharField(
        max_length=MAX_CLIENT_VISIBLE_TEXT_LENGTH,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_(
            "Optional client-visible reason. For a requested appointment, this is also "
            "used if the unanswered proposal expires and the request is cancelled."
        ),
    )

    def clean_message(self) -> str:
        return self.cleaned_data.get("message", "").strip()

    def clean_reason(self) -> str:
        return self.cleaned_data.get("reason", "").strip()


class AppointmentProposalOptionAdminForm(forms.Form):
    """Collect one alternative start time in the appointment partner's timezone."""

    start_at = forms.SplitDateTimeField(
        label=_("Proposed start time"),
        widget=AdminSplitDateTime,
    )

    def __init__(self, *args, appointment: Appointment, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.appointment = appointment
        self.fields["start_at"].help_text = _("Enter local time in %(timezone)s.") % {
            "timezone": appointment.partner.timezone,
        }

    def clean_start_at(self):
        start_at = self.cleaned_data["start_at"]
        wall_clock = start_at
        if timezone.is_aware(wall_clock):
            wall_clock = timezone.make_naive(
                wall_clock,
                timezone.get_current_timezone(),
            )
        localized = timezone.make_aware(
            wall_clock,
            get_zone(self.appointment.partner.timezone),
        )
        if localized <= timezone.now():
            raise forms.ValidationError(_("Proposed time must be in the future."))
        if localized == self.appointment.start_at:
            raise forms.ValidationError(_("Choose a time different from the current booking."))
        return localized


class BaseAppointmentProposalOptionFormSet(BaseFormSet):
    """Validate a non-empty, duplicate-free list of proposal options."""

    def clean(self) -> None:
        super().clean()
        if any(self.errors):
            return

        seen: set = set()
        active_forms = 0
        for form in self.forms:
            if self._should_delete_form(form) or not form.cleaned_data:
                continue
            start_at = form.cleaned_data.get("start_at")
            if start_at is None:
                continue
            active_forms += 1
            if start_at in seen:
                form.add_error("start_at", _("Each proposed time must be unique."))
            seen.add(start_at)
        if active_forms == 0:
            raise DjangoValidationError(_("Add at least one proposed time."))

    def build_options(self) -> tuple[AppointmentProposalOptionInput, ...]:
        if not self.is_valid():
            raise RuntimeError("Proposal option formset must be valid before building inputs.")

        return tuple(
            AppointmentProposalOptionInput(
                start_at=form.cleaned_data["start_at"],
                sort_order=index,
            )
            for index, form in enumerate(self.forms)
            if not self._should_delete_form(form)
            and form.cleaned_data
            and form.cleaned_data.get("start_at") is not None
        )


AppointmentProposalOptionAdminFormSet = formset_factory(
    AppointmentProposalOptionAdminForm,
    formset=BaseAppointmentProposalOptionFormSet,
    extra=2,
    can_delete=True,
)


class ManualAppointmentServiceItemForm(forms.Form):
    """One catalog-backed or custom service line for a manual appointment."""

    service = forms.ModelChoiceField(
        queryset=Service.objects.none(),
        required=False,
        label=_("Catalog service"),
    )
    custom_name = forms.CharField(
        max_length=255,
        required=False,
        label=_("Custom service name"),
    )
    description = forms.CharField(
        required=False,
        label=_("Description override / custom description"),
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    price = forms.DecimalField(
        required=False,
        min_value=Decimal("0"),
        max_value=MAX_MAJOR_AMOUNT,
        max_digits=12,
        decimal_places=2,
        label=_("Price / override, UAH"),
        help_text=_("Leave blank to use the catalog price."),
    )
    duration_minutes = forms.IntegerField(
        required=False,
        min_value=1,
        max_value=MAX_SERVICE_DURATION_MINUTES,
        label=_("Duration / override, minutes"),
        help_text=_("Leave blank to use the catalog duration."),
    )

    def __init__(self, *args, service_queryset, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.fields["service"].queryset = service_queryset

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("DELETE"):
            return cleaned_data
        if not self.has_service_line_data(cleaned_data):
            return cleaned_data

        service = cleaned_data.get("service")
        custom_name = (cleaned_data.get("custom_name") or "").strip()
        cleaned_data["custom_name"] = custom_name
        if service is not None:
            if custom_name:
                self.add_error(
                    "custom_name",
                    _("Leave custom name blank when a catalog service is selected."),
                )
            return cleaned_data

        if not custom_name:
            self.add_error("custom_name", _("Custom service name is required."))
        if cleaned_data.get("price") is None:
            self.add_error("price", _("Custom service price is required."))
        if cleaned_data.get("duration_minutes") is None:
            self.add_error(
                "duration_minutes",
                _("Custom service duration is required."),
            )
        return cleaned_data

    @staticmethod
    def has_service_line_data(cleaned_data: dict) -> bool:
        return any(
            (
                cleaned_data.get("service") is not None,
                bool((cleaned_data.get("custom_name") or "").strip()),
                bool((cleaned_data.get("description") or "").strip()),
                cleaned_data.get("price") is not None,
                cleaned_data.get("duration_minutes") is not None,
            )
        )


class BaseManualAppointmentServiceItemFormSet(BaseFormSet):
    """Validate and translate dynamic admin service rows into domain inputs."""

    def clean(self) -> None:
        super().clean()
        if any(self.errors):
            return
        if not any(
            form.has_service_line_data(form.cleaned_data)
            for form in self.forms
            if not self._should_delete_form(form)
        ):
            raise DjangoValidationError(_("Add at least one service line."))

    def build_service_items(
        self,
        *,
        partner: Partner,
    ) -> tuple[AppointmentServiceItemInput, ...]:
        if not self.is_valid():
            raise RuntimeError("Service item formset must be valid before building inputs.")

        items: list[AppointmentServiceItemInput] = []
        for form in self.forms:
            if self._should_delete_form(form):
                continue
            data = form.cleaned_data
            if not form.has_service_line_data(data):
                continue
            service = data.get("service")
            if service is not None and service.partner_id != partner.id:
                raise DjangoValidationError(
                    {"service_items": _("Every service must belong to the selected partner.")}
                )
            price = data.get("price")
            items.append(
                AppointmentServiceItemInput(
                    service=service,
                    service_name=data.get("custom_name", ""),
                    description=(data.get("description") or "").strip(),
                    price_amount=_minor_units(price) if price is not None else None,
                    currency=service.currency if service is not None else DEFAULT_CURRENCY,
                    duration_minutes=data.get("duration_minutes"),
                    sort_order=len(items),
                )
            )
        return tuple(items)


ManualAppointmentServiceItemFormSet = formset_factory(
    ManualAppointmentServiceItemForm,
    formset=BaseManualAppointmentServiceItemFormSet,
    extra=1,
    can_delete=True,
)


def service_queryset_for_actor(actor) -> QuerySet[Service]:
    """Return active service choices within the actor's trusted tenant scope."""

    queryset = Service.objects.filter(is_active=True, category__is_active=True).select_related(
        "partner",
        "category",
    )
    if not actor.is_superuser:
        queryset = queryset.filter(partner_id__in=partner_ids_for_user(actor))
    return queryset.order_by("partner__name", "category__sort_order", "sort_order", "name")


def add_domain_errors_to_manual_appointment_form(
    form: ManualAppointmentAdminForm,
    exc: DjangoValidationError,
) -> None:
    """Map owner-service validation errors back to useful admin form fields."""

    field_aliases = {
        "client": "client_profile",
        "service_items": None,
        "service": None,
        "service_name": None,
        "price_amount": None,
        "duration_minutes": None,
        "currency": None,
    }
    if hasattr(exc, "message_dict"):
        for field_name, messages in exc.message_dict.items():
            target = field_aliases.get(field_name, field_name)
            if target not in form.fields:
                target = None
            for message in messages:
                form.add_error(target, message)
        return
    for message in exc.messages:
        form.add_error(None, message)


def _minor_units(value: Decimal) -> int:
    return int(value * 100)
