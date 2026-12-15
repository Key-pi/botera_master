from __future__ import annotations

from datetime import datetime

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.translation import gettext, ngettext
from django.utils.translation import gettext_lazy as _

from apps.accounts.selectors import partner_ids_for_user
from apps.appointments.actions import appointment_actions, pending_master_proposal
from apps.appointments.direct_changes import (
    appointment_allows_direct_change,
    change_appointment_directly,
)
from apps.appointments.forms import (
    AppointmentChangeAdminForm,
    AppointmentChangeProposalAdminForm,
    AppointmentMoveToMasterAdminForm,
    AppointmentPrivateNoteAdminForm,
    AppointmentProposalAdminForm,
    AppointmentProposalOptionAdminFormSet,
    AppointmentStatusAdminForm,
    ManualAppointmentAdminForm,
    ManualAppointmentServiceItemFormSet,
    add_domain_errors_to_manual_appointment_form,
    appointment_service_line_initial,
    service_queryset_for_actor,
)
from apps.appointments.master_moves import (
    appointment_allows_master_move,
    master_move_options,
    move_appointment_to_master,
)
from apps.appointments.models import (
    Appointment,
    AppointmentProposal,
    AppointmentProposalOption,
    AppointmentProposalOptionItem,
    AppointmentServiceItem,
)
from apps.appointments.proposals import (
    accept_appointment_proposal_option_as_partner,
    appointment_allows_change_proposal,
    appointment_allows_time_proposal,
    cancel_appointment_proposal,
    create_appointment_change_proposal,
    decline_appointment_proposal_as_partner,
    propose_appointment_times,
)
from apps.appointments.selectors import (
    APPOINTMENT_PENALTY_ANY,
    APPOINTMENT_PENALTY_NONE,
    APPOINTMENT_PENALTY_OUTSTANDING,
    APPOINTMENT_PERIOD_NEXT_7_DAYS,
    APPOINTMENT_PERIOD_NEXT_30_DAYS,
    APPOINTMENT_PERIOD_PAST,
    APPOINTMENT_PERIOD_TODAY,
    APPOINTMENT_PERIOD_TOMORROW,
    APPOINTMENT_PERIOD_UPCOMING,
    filter_appointments_by_operational_period,
    filter_appointments_by_penalty_state,
)
from apps.appointments.services import (
    available_appointment_status_targets,
    correct_final_appointment_status,
    create_manual_appointment_with_client,
    transition_appointment_status,
    update_appointment_private_master_note,
)
from apps.audit.presentation import local_activity_rows
from apps.audit.selectors import recent_audit_events_for_targets
from apps.clients.models import ClientProfile
from apps.finance.forms import (
    AppointmentPenaltyAdminForm,
    LateArrivalPenaltyAdminForm,
    NoShowPenaltyAdminForm,
    add_domain_errors_to_form,
)
from apps.finance.models import Penalty
from apps.finance.selectors import (
    penalty_applications_for_appointment,
    penalty_exists_for_appointment_reason,
    penalty_offer_for_appointment,
    penalty_settings_for_partner,
)
from apps.finance.services import (
    apply_penalties_to_appointment,
    create_late_arrival_penalty_for_appointment,
    create_late_cancel_penalty_for_appointment,
    create_no_show_penalty_for_appointment,
    settle_active_penalty_applications_for_appointment,
    waive_penalty_no_longer_matching_status,
)
from apps.schedule.models import BookingResource, PartnerScheduleSettings
from core.admin import PartnerScopedAdminMixin
from core.money import Money
from core.timezones import to_partner_time


class AppointmentServiceItemInline(admin.TabularInline):
    model = AppointmentServiceItem
    extra = 0
    readonly_fields = [
        "service",
        "category_name_snapshot",
        "service_name_snapshot",
        "description_snapshot",
        "price_amount",
        "currency",
        "duration_minutes",
        "is_custom",
        "is_overridden",
        "sort_order",
    ]
    can_delete = False


class AppointmentProposalOptionItemInline(admin.TabularInline):
    model = AppointmentProposalOptionItem
    extra = 0
    readonly_fields = [
        "service",
        "category_name_snapshot",
        "service_name_snapshot",
        "description_snapshot",
        "price_amount",
        "currency",
        "duration_minutes",
        "is_custom",
        "is_overridden",
        "sort_order",
    ]
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class AppointmentProposalOptionInline(admin.TabularInline):
    model = AppointmentProposalOption
    extra = 0
    fields = [
        "start_at_partner_time",
        "end_at_partner_time",
        "total_duration_minutes",
        "service_total_amount",
        "penalties_total_amount",
        "total_amount",
        "currency",
        "is_near_fit",
        "sort_order",
        "selected_at_partner_time",
    ]
    readonly_fields = fields
    can_delete = False

    @admin.display(description=_("Start at (partner time)"))
    def start_at_partner_time(self, obj):
        return _partner_datetime(obj.start_at, obj.proposal.partner.timezone)

    @admin.display(description=_("End at (partner time)"))
    def end_at_partner_time(self, obj):
        return _partner_datetime(obj.end_at, obj.proposal.partner.timezone)

    @admin.display(description=_("Selected at (partner time)"))
    def selected_at_partner_time(self, obj):
        return _partner_datetime(obj.selected_at, obj.proposal.partner.timezone)

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class AppointmentOperationalPeriodFilter(admin.SimpleListFilter):
    """Expose useful date presets using each appointment partner's timezone."""

    title = _("appointment period")
    parameter_name = "period"

    def lookups(self, request, model_admin):
        return (
            (APPOINTMENT_PERIOD_TODAY, _("Today")),
            (APPOINTMENT_PERIOD_TOMORROW, _("Tomorrow")),
            (APPOINTMENT_PERIOD_NEXT_7_DAYS, _("Next 7 days")),
            (APPOINTMENT_PERIOD_NEXT_30_DAYS, _("Next 30 days")),
            (APPOINTMENT_PERIOD_UPCOMING, _("All upcoming")),
            (APPOINTMENT_PERIOD_PAST, _("Past")),
        )

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        return filter_appointments_by_operational_period(
            queryset,
            period=self.value(),
        )


class AppointmentPenaltyStateFilter(admin.SimpleListFilter):
    """Filter appointments by incident or applied penalty state."""

    title = _("penalties")
    parameter_name = "penalty_state"

    def lookups(self, request, model_admin):
        return (
            (APPOINTMENT_PENALTY_ANY, _("Has a penalty")),
            (APPOINTMENT_PENALTY_OUTSTANDING, _("Has an outstanding penalty")),
            (APPOINTMENT_PENALTY_NONE, _("No penalties")),
        )

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        return filter_appointments_by_penalty_state(
            queryset,
            penalty_state=self.value(),
        )


@admin.register(Appointment)
class AppointmentAdmin(PartnerScopedAdminMixin, admin.ModelAdmin):
    change_form_template = "admin/appointments/appointment/change_form.html"
    list_display = [
        "client_profile",
        "services_summary",
        "partner",
        "booking_resource",
        "status",
        "start_at_partner_time",
        "end_at_partner_time",
        "total_display",
    ]
    list_filter = [
        AppointmentOperationalPeriodFilter,
        "status",
        "is_near_fit",
        ("partner", admin.RelatedOnlyFieldListFilter),
        ("booking_resource", admin.RelatedOnlyFieldListFilter),
        "source",
        ("service_items__service__category", admin.RelatedOnlyFieldListFilter),
        ("service_items__service", admin.RelatedOnlyFieldListFilter),
        AppointmentPenaltyStateFilter,
    ]
    search_fields = [
        "client_profile__name",
        "client_profile__phone",
        "client_profile__telegram_identity__username",
        "service_items__service_name_snapshot",
    ]
    autocomplete_fields = ["partner", "booking_resource", "client_profile", "created_by"]
    readonly_fields = [
        "partner",
        "booking_resource",
        "client_profile",
        "start_at",
        "end_at",
        "status",
        "source",
        "confirmation_mode_display",
        "is_near_fit",
        "client_comment",
        "private_master_note",
        "client_visible_reason",
        "service_total_display",
        "penalties_total_display",
        "total_display",
        "created_by",
        "requested_at",
        "confirmed_at",
        "cancelled_at",
        "completed_at",
        "no_show_at",
        "status_changed_at",
        "last_correction_reason",
        "last_correction_at",
        "last_correction_by",
        "created_at",
        "updated_at",
    ]
    # Money is stored in minor units; the card shows it in hryvnias like every
    # partner-facing screen, so the raw amount fields stay out of the form.
    exclude = [
        "service_total_amount",
        "penalties_total_amount",
        "total_amount",
        "currency",
        "confirmation_mode_snapshot",
    ]
    inlines = [AppointmentServiceItemInline]
    actions = ["confirm_requested", "mark_completed", "mark_no_show", "cancel_by_master"]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("service_items")

    @admin.display(description=_("Services"))
    def services_summary(self, obj):
        names = [item.service_name_snapshot for item in obj.service_items.all()]
        return ", ".join(names) if names else "-"

    @admin.display(description=_("Start (partner time)"), ordering="start_at")
    def start_at_partner_time(self, obj):
        return _partner_datetime(obj.start_at, obj.partner.timezone)

    @admin.display(description=_("End (partner time)"), ordering="end_at")
    def end_at_partner_time(self, obj):
        return _partner_datetime(obj.end_at, obj.partner.timezone)

    @admin.display(description=_("Total"), ordering="total_amount")
    def total_display(self, obj):
        amount = Money(amount=obj.total_amount, currency=obj.currency)
        return f"{amount.to_major_decimal()} {amount.currency}"

    @admin.display(description=_("Confirmation mode at booking"))
    def confirmation_mode_display(self, obj):
        labels = dict(PartnerScheduleSettings.ConfirmationMode.choices)
        return labels.get(obj.confirmation_mode_snapshot, obj.confirmation_mode_snapshot or "-")

    @admin.display(description=_("Services total"))
    def service_total_display(self, obj):
        amount = Money(amount=obj.service_total_amount, currency=obj.currency)
        return f"{amount.to_major_decimal()} {amount.currency}"

    @admin.display(description=_("Applied penalties"))
    def penalties_total_display(self, obj):
        amount = Money(amount=obj.penalties_total_amount, currency=obj.currency)
        return f"{amount.to_major_decimal()} {amount.currency}"

    def get_urls(self):
        custom_urls = [
            path(
                "<path:object_id>/status/",
                self.admin_site.admin_view(self.status_view),
                name="appointments_appointment_status",
            ),
            path(
                "<path:object_id>/propose-time/",
                self.admin_site.admin_view(self.propose_time_view),
                name="appointments_appointment_propose_time",
            ),
            path(
                "<path:object_id>/penalties/",
                self.admin_site.admin_view(self.penalty_application_view),
                name="appointments_appointment_penalties",
            ),
            path(
                "<path:object_id>/penalties/no-show/",
                self.admin_site.admin_view(self.no_show_penalty_view),
                name="appointments_appointment_no_show_penalty",
            ),
            path(
                "<path:object_id>/penalties/late-arrival/",
                self.admin_site.admin_view(self.late_arrival_penalty_view),
                name="appointments_appointment_late_arrival_penalty",
            ),
            path(
                "<path:object_id>/propose-change/",
                self.admin_site.admin_view(self.propose_change_view),
                name="appointments_appointment_propose_change",
            ),
            path(
                "<path:object_id>/change-directly/",
                self.admin_site.admin_view(self.direct_change_view),
                name="appointments_appointment_direct_change",
            ),
            path(
                "<path:object_id>/move-master/",
                self.admin_site.admin_view(self.move_master_view),
                name="appointments_appointment_move_master",
            ),
            path(
                "<path:object_id>/cancel-proposal/",
                self.admin_site.admin_view(self.cancel_proposal_view),
                name="appointments_appointment_cancel_proposal",
            ),
            path(
                "<path:object_id>/penalties/settle/",
                self.admin_site.admin_view(self.settle_penalties_view),
                name="appointments_appointment_settle_penalties",
            ),
            path(
                "<path:object_id>/penalties/late-cancel/",
                self.admin_site.admin_view(self.late_cancel_penalty_view),
                name="appointments_appointment_late_cancel_penalty",
            ),
            path(
                "<path:object_id>/private-note/",
                self.admin_site.admin_view(self.private_note_view),
                name="appointments_appointment_private_note",
            ),
            path(
                "<path:object_id>/penalties/<uuid:penalty_id>/waive-outdated/",
                self.admin_site.admin_view(self.waive_outdated_penalty_view),
                name="appointments_appointment_waive_outdated_penalty",
            ),
        ]
        return custom_urls + super().get_urls()

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if not request.user.is_superuser:
            if db_field.name == "booking_resource":
                kwargs["queryset"] = BookingResource.objects.filter(
                    partner_id__in=partner_ids_for_user(request.user)
                )
            elif db_field.name == "client_profile":
                kwargs["queryset"] = ClientProfile.objects.filter(
                    partner_id__in=partner_ids_for_user(request.user)
                )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.action(description=_("Mark completed"))
    def mark_completed(self, request, queryset):
        self._run_status_action(request, queryset, Appointment.Status.COMPLETED)

    @admin.action(description=_("Mark no-show"))
    def mark_no_show(self, request, queryset):
        self._run_status_action(request, queryset, Appointment.Status.NO_SHOW)

    @admin.action(description=_("Cancel by master"))
    def cancel_by_master(self, request, queryset):
        self._run_status_action(request, queryset, Appointment.Status.CANCELLED_BY_MASTER)

    @admin.action(description=_("Confirm requested appointments"))
    def confirm_requested(self, request, queryset):
        self._run_status_action(request, queryset, Appointment.Status.CONFIRMED)

    def has_add_permission(self, request):
        return super().has_add_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False

    def add_view(self, request, form_url="", extra_context=None):
        """Render the service-backed manual appointment workflow."""

        if not self.has_add_permission(request):
            raise PermissionDenied

        form = ManualAppointmentAdminForm(
            request.POST or None,
            actor=request.user,
            initial=_manual_appointment_initial(request) if request.method == "GET" else None,
        )
        service_formset = ManualAppointmentServiceItemFormSet(
            request.POST or None,
            prefix="service_items",
            form_kwargs={
                "service_queryset": service_queryset_for_actor(request.user),
            },
        )
        if request.method == "POST" and form.is_valid() and service_formset.is_valid():
            try:
                service_items = service_formset.build_service_items(
                    partner=form.cleaned_data["partner"],
                )
                appointment = create_manual_appointment_with_client(
                    actor=request.user,
                    partner=form.cleaned_data["partner"],
                    booking_resource=form.cleaned_data["booking_resource"],
                    client_profile=form.cleaned_data.get("client_profile"),
                    new_client_name=form.cleaned_data["new_client_name"],
                    new_client_phone=form.cleaned_data["new_client_phone"],
                    start_at=form.cleaned_data["start_at"],
                    service_items=service_items,
                    client_comment=form.cleaned_data["client_comment"],
                    private_master_note=form.cleaned_data["private_master_note"],
                )
            except ValidationError as exc:
                add_domain_errors_to_manual_appointment_form(form, exc)
            else:
                self.log_addition(request, appointment, gettext("Created manual appointment."))
                return self.response_add(request, appointment)

        context = {
            **self.admin_site.each_context(request),
            "title": _("Create manual appointment"),
            "subtitle": None,
            "opts": self.model._meta,
            "app_label": self.model._meta.app_label,
            "form": form,
            "service_formset": service_formset,
            "media": self.media + form.media + service_formset.media,
            "has_view_permission": self.has_view_permission(request),
            "has_add_permission": self.has_add_permission(request),
            "has_change_permission": self.has_change_permission(request),
            "has_delete_permission": False,
            "save_as": False,
            "save_on_top": False,
            **(extra_context or {}),
        }
        return TemplateResponse(
            request,
            "admin/appointments/manual_appointment_add.html",
            context,
        )

    def change_view(self, request, object_id, form_url="", extra_context=None):
        appointment = self.get_object(request, object_id)
        actions = appointment_actions(appointment) if appointment is not None else None

        def url_if(allowed: bool, name: str) -> str | None:
            return reverse(name, args=[object_id]) if allowed else None

        can_message = bool(
            actions
            and actions.can_message_client
            and request.user.has_perm("messaging.add_conversationmessage")
        )
        extra_context = {
            **(extra_context or {}),
            "appointment_actions": actions,
            "recent_activity": (
                _appointment_recent_activity(appointment) if appointment is not None else ()
            ),
            "activity_log_url": reverse("admin:audit_auditevent_changelist"),
            "status_action_url": reverse(
                "admin:appointments_appointment_status",
                args=[object_id],
            ),
            "proposal_action_url": url_if(
                bool(actions and actions.can_propose_time),
                "admin:appointments_appointment_propose_time",
            ),
            "cancel_proposal_action_url": url_if(
                bool(actions and actions.can_cancel_pending_proposal),
                "admin:appointments_appointment_cancel_proposal",
            ),
            "penalty_action_url": reverse(
                "admin:appointments_appointment_penalties",
                args=[object_id],
            ),
            "settle_penalties_action_url": url_if(
                bool(actions and actions.can_settle_penalties),
                "admin:appointments_appointment_settle_penalties",
            ),
            "no_show_penalty_action_url": url_if(
                bool(actions and actions.no_show_penalty),
                "admin:appointments_appointment_no_show_penalty",
            ),
            "late_arrival_penalty_action_url": url_if(
                bool(actions and actions.late_arrival_penalty),
                "admin:appointments_appointment_late_arrival_penalty",
            ),
            "late_cancel_penalty_action_url": url_if(
                bool(actions and actions.late_cancel_penalty),
                "admin:appointments_appointment_late_cancel_penalty",
            ),
            "private_note_action_url": reverse(
                "admin:appointments_appointment_private_note",
                args=[object_id],
            ),
            "propose_change_action_url": url_if(
                bool(actions and actions.can_propose_changes),
                "admin:appointments_appointment_propose_change",
            ),
            "direct_change_action_url": url_if(
                bool(actions and actions.can_change_directly),
                "admin:appointments_appointment_direct_change",
            ),
            "outdated_penalties": tuple(
                {
                    "reason_label": penalty.get_reason_display(),
                    "amount_label": _money_label(penalty.amount, penalty.currency),
                    "waive_url": reverse(
                        "admin:appointments_appointment_waive_outdated_penalty",
                        args=[object_id, penalty.id],
                    ),
                }
                for penalty in (actions.outdated_penalties if actions else ())
            ),
            "message_client_action_url": (
                reverse(
                    "admin:messaging_conversationmessage_reply",
                    args=[appointment.client_profile_id],
                )
                if can_message
                else None
            ),
        }
        return super().change_view(
            request,
            object_id,
            form_url=form_url,
            extra_context=extra_context,
        )

    def cancel_proposal_view(self, request, object_id):
        """Withdraw the master's pending proposal (POST only)."""

        appointment = self._changeable_appointment(request, object_id)
        change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
        if request.method != "POST":
            return HttpResponseRedirect(change_url)
        proposal = pending_master_proposal(appointment)
        if proposal is None:
            self.message_user(
                request,
                _("There is no pending proposal to cancel."),
                level=messages.WARNING,
            )
            return HttpResponseRedirect(change_url)
        try:
            cancel_appointment_proposal(actor=request.user, proposal=proposal)
        except ValidationError as exc:
            self.message_user(request, "; ".join(exc.messages), level=messages.ERROR)
        else:
            self.message_user(
                request,
                _("The proposal was withdrawn. The client can no longer accept it."),
            )
        return HttpResponseRedirect(change_url)

    def settle_penalties_view(self, request, object_id):
        """Mark every penalty applied to this appointment as paid (POST only)."""

        appointment = self._changeable_appointment(request, object_id)
        change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
        if request.method != "POST":
            return HttpResponseRedirect(change_url)
        try:
            settled = settle_active_penalty_applications_for_appointment(
                actor=request.user,
                appointment=appointment,
            )
        except ValidationError as exc:
            self.message_user(request, "; ".join(exc.messages), level=messages.ERROR)
        else:
            if settled:
                self.message_user(
                    request,
                    ngettext(
                        "%(count)s applied penalty marked as paid.",
                        "%(count)s applied penalties marked as paid.",
                        len(settled),
                    )
                    % {"count": len(settled)},
                )
            else:
                self.message_user(
                    request,
                    _("This appointment has no unpaid applied penalties."),
                    level=messages.WARNING,
                )
        return HttpResponseRedirect(change_url)

    def waive_outdated_penalty_view(self, request, object_id, penalty_id):
        """Waive a penalty the corrected status no longer supports (POST only)."""

        appointment = self._changeable_appointment(request, object_id)
        change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
        if request.method != "POST":
            return HttpResponseRedirect(change_url)
        penalty = next(
            (
                outdated
                for outdated in appointment_actions(appointment).outdated_penalties
                if outdated.id == penalty_id
            ),
            None,
        )
        if penalty is None:
            self.message_user(
                request,
                _("This penalty no longer needs a decision."),
                level=messages.WARNING,
            )
            return HttpResponseRedirect(change_url)
        try:
            waive_penalty_no_longer_matching_status(actor=request.user, penalty=penalty)
        except ValidationError as exc:
            self.message_user(request, "; ".join(exc.messages), level=messages.ERROR)
        else:
            self.message_user(request, _("The penalty was waived."))
        return HttpResponseRedirect(change_url)

    def _changeable_appointment(self, request, object_id) -> Appointment:
        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied
        return appointment

    def propose_change_view(self, request, object_id):
        """Send a client a proposal to change time, services, price, or comment."""

        return self._appointment_change_view(request, object_id, as_proposal=True)

    def direct_change_view(self, request, object_id):
        """Save time/service/price/comment changes for a client the bot cannot reach."""

        return self._appointment_change_view(request, object_id, as_proposal=False)

    def _appointment_change_view(self, request, object_id, *, as_proposal: bool):
        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied
        change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
        if as_proposal and not appointment_allows_change_proposal(appointment):
            self.message_user(
                request,
                _(
                    "Changes can be proposed only for a future confirmed appointment of a "
                    "client the bot can reach."
                ),
                level=messages.WARNING,
            )
            return HttpResponseRedirect(change_url)
        if not as_proposal and not appointment_allows_direct_change(appointment):
            self.message_user(
                request,
                _(
                    "Only a future requested or confirmed appointment of a client without a "
                    "working Telegram connection can be changed directly."
                ),
                level=messages.WARNING,
            )
            return HttpResponseRedirect(change_url)

        service_queryset = service_queryset_for_actor(request.user).filter(
            partner=appointment.partner
        )
        form_class = (
            AppointmentChangeProposalAdminForm if as_proposal else AppointmentChangeAdminForm
        )
        form = form_class(request.POST or None, appointment=appointment)
        service_formset = ManualAppointmentServiceItemFormSet(
            request.POST or None,
            prefix="service_items",
            initial=(
                None
                if request.method == "POST"
                else appointment_service_line_initial(
                    appointment,
                    service_queryset=service_queryset,
                )
            ),
            form_kwargs={"service_queryset": service_queryset},
        )
        if request.method == "POST" and form.is_valid() and service_formset.is_valid():
            try:
                service_items = service_formset.build_service_items(partner=appointment.partner)
                if as_proposal:
                    create_appointment_change_proposal(
                        actor=request.user,
                        appointment=appointment,
                        start_at=form.cleaned_data["start_at"],
                        service_items=service_items,
                        client_comment=form.cleaned_data["client_comment"],
                        message=form.cleaned_data["message"],
                    )
                else:
                    change_appointment_directly(
                        actor=request.user,
                        appointment=appointment,
                        start_at=form.cleaned_data["start_at"],
                        service_items=service_items,
                        client_comment=form.cleaned_data["client_comment"],
                        reason=form.cleaned_data["reason"],
                    )
            except ValidationError as exc:
                _add_validation_error(form, exc)
            else:
                self.message_user(
                    request,
                    _(
                        "Changes sent to the client. The appointment stays as it is until "
                        "the client accepts."
                    )
                    if as_proposal
                    else _("Appointment changed. The client was not notified."),
                )
                return HttpResponseRedirect(change_url)

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "appointment": appointment,
            "form": form,
            "service_formset": service_formset,
            "media": self.media + form.media + service_formset.media,
            "change_url": change_url,
            "client_has_telegram": bool(appointment.client_profile.telegram_identity_id),
            "is_proposal": as_proposal,
            "title": (
                _("Propose appointment changes")
                if as_proposal
                else _("Change appointment directly")
            ),
        }
        return TemplateResponse(
            request,
            "admin/appointments/appointment/direct_change_form.html",
            context,
        )

    def move_master_view(self, request, object_id):
        """Give a booking to another master (salons): time, services and price stay."""

        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied
        change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
        if not appointment_allows_master_move(appointment):
            self.message_user(
                request,
                _("Only a future requested or confirmed booking in a salon can be moved."),
                level=messages.WARNING,
            )
            return HttpResponseRedirect(change_url)
        options = master_move_options(actor=request.user, appointment=appointment)
        masters = options.masters
        form = AppointmentMoveToMasterAdminForm(request.POST or None, masters=masters)
        if request.method == "POST" and form.is_valid():
            try:
                moved = move_appointment_to_master(
                    actor=request.user,
                    appointment=appointment,
                    booking_resource=form.cleaned_data["booking_resource"],
                    reason=form.cleaned_data["reason"],
                )
            except ValidationError as exc:
                _add_validation_error(form, exc)
            else:
                self.message_user(
                    request,
                    _("Moved to %(master)s. The client is told whose booking it is now.")
                    % {"master": moved.booking_resource.name},
                )
                return HttpResponseRedirect(_calendar_card_url(moved) or change_url)

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "appointment": appointment,
            "form": form,
            "masters": masters,
            "blocked_reason": options.blocked_reason,
            "change_url": change_url,
            "title": _("Move to another master"),
        }
        return TemplateResponse(
            request,
            "admin/appointments/appointment/move_master_form.html",
            context,
        )

    def private_note_view(self, request, object_id):
        """Edit the master-only appointment note; it never reaches the client."""

        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied

        form = AppointmentPrivateNoteAdminForm(
            request.POST or None,
            initial={"private_master_note": appointment.private_master_note},
        )
        change_url = reverse("admin:appointments_appointment_change", args=[appointment.id])
        if request.method == "POST" and form.is_valid():
            try:
                update_appointment_private_master_note(
                    actor=request.user,
                    appointment=appointment,
                    private_master_note=form.cleaned_data["private_master_note"],
                )
            except ValidationError as exc:
                _add_validation_error(form, exc)
            else:
                self.message_user(request, _("Private note saved."))
                return HttpResponseRedirect(change_url)

        context = {
            **self.admin_site.each_context(request),
            "opts": self.model._meta,
            "appointment": appointment,
            "form": form,
            "change_url": change_url,
            "title": _("Private note"),
        }
        return TemplateResponse(
            request,
            "admin/appointments/appointment/private_note_form.html",
            context,
        )

    def status_view(self, request, object_id):
        """Run one tenant-scoped appointment status transition or correction."""

        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied

        initial = None
        if request.method == "GET":
            requested_target = request.GET.get("target", "").strip()
            if requested_target in available_appointment_status_targets(appointment=appointment):
                initial = {"new_status": requested_target}
        form = AppointmentStatusAdminForm(
            request.POST or None,
            appointment=appointment,
            initial=initial,
        )
        if request.method == "POST" and form.is_valid():
            try:
                if appointment.is_final:
                    stored = correct_final_appointment_status(
                        actor=request.user,
                        appointment=appointment,
                        new_status=form.cleaned_data["new_status"],
                        reason=form.cleaned_data["reason"],
                        client_visible_reason=form.cleaned_data.get("client_message", ""),
                    )
                else:
                    stored = transition_appointment_status(
                        actor=request.user,
                        appointment=appointment,
                        new_status=form.cleaned_data["new_status"],
                        reason=form.cleaned_data["reason"],
                    )
            except ValidationError as exc:
                _add_validation_error(form, exc)
            else:
                self.log_change(
                    request,
                    stored,
                    gettext("Changed status to %(status)s.")
                    % {"status": stored.get_status_display()},
                )
                self.message_user(
                    request,
                    gettext("Appointment status changed to %(status)s.")
                    % {"status": stored.get_status_display()},
                )
                if penalty_offer_for_appointment(
                    appointment=stored,
                    reason=Penalty.Reason.NO_SHOW,
                ):
                    self.message_user(
                        request,
                        _(
                            "Review the optional no-show penalty before returning to the "
                            "appointment."
                        ),
                    )
                    return HttpResponseRedirect(
                        reverse(
                            "admin:appointments_appointment_no_show_penalty",
                            args=[stored.id],
                        )
                    )
                if stored.status == Appointment.Status.CANCELLED_BY_MASTER and (
                    penalty_offer_for_appointment(
                        appointment=stored,
                        reason=Penalty.Reason.LATE_CANCEL,
                    )
                ):
                    self.message_user(
                        request,
                        _(
                            "The appointment was cancelled after the cancellation deadline. "
                            "Review the optional late-cancellation penalty."
                        ),
                    )
                    return HttpResponseRedirect(
                        reverse(
                            "admin:appointments_appointment_late_cancel_penalty",
                            args=[stored.id],
                        )
                    )
                return HttpResponseRedirect(
                    reverse(
                        "admin:appointments_appointment_change",
                        args=[stored.id],
                    )
                )

        context = {
            **self.admin_site.each_context(request),
            "title": _("Change appointment status"),
            "subtitle": str(appointment),
            "opts": self.model._meta,
            "appointment": appointment,
            "form": form,
            "media": self.media + form.media,
            "change_url": reverse(
                "admin:appointments_appointment_change",
                args=[appointment.id],
            ),
        }
        return TemplateResponse(
            request,
            "admin/appointments/appointment/status_form.html",
            context,
        )

    def propose_time_view(self, request, object_id):
        """Create a typed proposal through the appointment owner service."""

        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied
        if not appointment_allows_time_proposal(appointment):
            self.message_user(
                request,
                _(
                    "New times can be proposed only for a request or a future confirmed "
                    "appointment of a client the bot can reach."
                ),
                level=messages.ERROR,
            )
            return HttpResponseRedirect(
                reverse("admin:appointments_appointment_change", args=[appointment.id])
            )

        form = AppointmentProposalAdminForm(request.POST or None)
        option_formset = AppointmentProposalOptionAdminFormSet(
            request.POST or None,
            prefix="options",
            form_kwargs={"appointment": appointment},
        )
        if request.method == "POST" and form.is_valid() and option_formset.is_valid():
            try:
                proposal = propose_appointment_times(
                    actor=request.user,
                    appointment=appointment,
                    start_ats=[option.start_at for option in option_formset.build_options()],
                    message=form.cleaned_data["message"],
                    reason=form.cleaned_data["reason"],
                )
            except ValidationError as exc:
                _add_validation_error(form, exc)
            else:
                self.log_change(
                    request,
                    appointment,
                    gettext("Created %(type)s proposal.") % {"type": proposal.get_type_display()},
                )
                self.message_user(
                    request,
                    _("Time proposal created and queued for delivery."),
                )
                return HttpResponseRedirect(
                    reverse(
                        "admin:appointments_appointmentproposal_change",
                        args=[proposal.id],
                    )
                )

        context = {
            **self.admin_site.each_context(request),
            "title": _("Propose another time"),
            "subtitle": _appointment_partner_summary(appointment),
            "opts": self.model._meta,
            "appointment": appointment,
            "form": form,
            "option_formset": option_formset,
            "media": self.media + form.media + option_formset.media,
            "change_url": reverse(
                "admin:appointments_appointment_change",
                args=[appointment.id],
            ),
        }
        return TemplateResponse(
            request,
            "admin/appointments/appointment/proposal_form.html",
            context,
        )

    def penalty_application_view(self, request, object_id):
        """Apply selected client debt through the finance owner service."""

        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied

        form = AppointmentPenaltyAdminForm(
            request.POST or None,
            appointment=appointment,
        )
        if request.method == "POST" and form.is_valid():
            try:
                applications = apply_penalties_to_appointment(
                    actor=request.user,
                    appointment=appointment,
                    penalties=tuple(form.cleaned_data["penalties"]),
                )
            except ValidationError as exc:
                add_domain_errors_to_form(form, exc)
            else:
                self.log_change(
                    request,
                    appointment,
                    ngettext(
                        "Applied %(count)s client penalty record.",
                        "Applied %(count)s client penalty records.",
                        len(applications),
                    )
                    % {"count": len(applications)},
                )
                self.message_user(
                    request,
                    ngettext(
                        "Applied %(count)s penalty record to the appointment.",
                        "Applied %(count)s penalty records to the appointment.",
                        len(applications),
                    )
                    % {"count": len(applications)},
                )
                return HttpResponseRedirect(
                    reverse(
                        "admin:appointments_appointment_change",
                        args=[appointment.id],
                    )
                )

        context = {
            **self.admin_site.each_context(request),
            "title": _("Manage appointment penalties"),
            "subtitle": _appointment_partner_summary(appointment),
            "opts": self.model._meta,
            "appointment": appointment,
            "form": form,
            "applications": penalty_applications_for_appointment(
                appointment=appointment,
            ),
            "change_url": reverse(
                "admin:appointments_appointment_change",
                args=[appointment.id],
            ),
        }
        return TemplateResponse(
            request,
            "admin/appointments/appointment/penalty_form.html",
            context,
        )

    def no_show_penalty_view(self, request, object_id):
        """Offer the configured no-show debt after an explicit no-show status."""

        return self._source_penalty_view(
            request,
            object_id,
            reason=Penalty.Reason.NO_SHOW,
        )

    def late_arrival_penalty_view(self, request, object_id):
        """Collect lateness and offer the configured late-arrival debt."""

        return self._source_penalty_view(
            request,
            object_id,
            reason=Penalty.Reason.LATE_ARRIVAL,
        )

    def late_cancel_penalty_view(self, request, object_id):
        return self._source_penalty_view(
            request,
            object_id,
            reason=Penalty.Reason.LATE_CANCEL,
        )

    def _source_penalty_view(self, request, object_id, *, reason: str):
        appointment = self.get_object(request, object_id)
        if appointment is None:
            raise Http404(_("Appointment not found."))
        if not self.has_change_permission(request, appointment):
            raise PermissionDenied

        change_url = reverse(
            "admin:appointments_appointment_change",
            args=[appointment.id],
        )
        settings = penalty_settings_for_partner(partner=appointment.partner)
        if settings is None or not settings.penalties_enabled:
            self.message_user(
                request,
                _("Penalties are disabled for this partner."),
                level=messages.ERROR,
            )
            return HttpResponseRedirect(change_url)
        if penalty_exists_for_appointment_reason(appointment=appointment, reason=reason):
            self.message_user(
                request,
                _("This appointment already has a penalty for that incident."),
                level=messages.WARNING,
            )
            return HttpResponseRedirect(change_url)
        if penalty_offer_for_appointment(appointment=appointment, reason=reason) is None:
            self.message_user(
                request,
                _("The appointment status does not allow this penalty."),
                level=messages.ERROR,
            )
            return HttpResponseRedirect(change_url)

        if reason == Penalty.Reason.NO_SHOW:
            form = NoShowPenaltyAdminForm(request.POST or None)
            title = _("Create no-show penalty")
            penalty_amount = settings.no_show_penalty_amount
            threshold_minutes = None
        elif reason == Penalty.Reason.LATE_CANCEL:
            form = NoShowPenaltyAdminForm(request.POST or None)
            title = _("Create late-cancellation penalty")
            penalty_amount = settings.late_cancel_penalty_amount
            threshold_minutes = None
        else:
            form = LateArrivalPenaltyAdminForm(
                request.POST or None,
                threshold_minutes=settings.late_arrival_threshold_minutes,
            )
            title = _("Record late arrival")
            penalty_amount = settings.late_arrival_penalty_amount
            threshold_minutes = settings.late_arrival_threshold_minutes

        if request.method == "POST" and form.is_valid():
            try:
                if reason == Penalty.Reason.NO_SHOW:
                    penalty = create_no_show_penalty_for_appointment(
                        actor=request.user,
                        appointment=appointment,
                        note=form.cleaned_data["note"],
                    )
                elif reason == Penalty.Reason.LATE_CANCEL:
                    penalty = create_late_cancel_penalty_for_appointment(
                        actor=request.user,
                        appointment=appointment,
                        note=form.cleaned_data["note"],
                    )
                else:
                    penalty = create_late_arrival_penalty_for_appointment(
                        actor=request.user,
                        appointment=appointment,
                        late_by_minutes=form.cleaned_data["late_by_minutes"],
                        note=form.cleaned_data["note"],
                    )
            except ValidationError as exc:
                add_domain_errors_to_form(form, exc)
            else:
                self.log_change(
                    request,
                    appointment,
                    gettext("Created %(reason)s penalty.")
                    % {"reason": penalty.get_reason_display()},
                )
                self.message_user(
                    request,
                    gettext("%(reason)s penalty created for the client.")
                    % {"reason": penalty.get_reason_display()},
                )
                return HttpResponseRedirect(change_url)

        context = {
            **self.admin_site.each_context(request),
            "title": title,
            "subtitle": _appointment_partner_summary(appointment),
            "opts": self.model._meta,
            "appointment": appointment,
            "form": form,
            "media": self.media + form.media,
            "change_url": change_url,
            "penalty_amount": penalty_amount,
            "penalty_currency": settings.currency,
            "threshold_minutes": threshold_minutes,
        }
        return TemplateResponse(
            request,
            "admin/appointments/appointment/create_penalty_form.html",
            context,
        )

    def _run_status_action(self, request, queryset, status: str) -> None:
        changed_count = 0
        failed_count = 0
        for appointment in queryset:
            try:
                transition_appointment_status(
                    actor=request.user,
                    appointment=appointment,
                    new_status=status,
                )
            except ValidationError:
                failed_count += 1
            else:
                changed_count += 1
        if failed_count:
            self.message_user(
                request,
                gettext("Updated %(changed)s appointments; %(failed)s failed validation.")
                % {"changed": changed_count, "failed": failed_count},
                level=messages.WARNING,
            )
            return
        self.message_user(
            request,
            ngettext(
                "Updated %(count)s appointment.",
                "Updated %(count)s appointments.",
                changed_count,
            )
            % {"count": changed_count},
        )


@admin.register(AppointmentProposal)
class AppointmentProposalAdmin(PartnerScopedAdminMixin, admin.ModelAdmin):
    list_display = [
        "appointment",
        "partner",
        "type",
        "status",
        "expires_at_partner_time",
        "responded_at_partner_time",
    ]
    list_filter = ["partner", "type", "status"]
    search_fields = ["appointment__client_profile__name", "message", "reason"]
    fields = [
        "partner",
        "appointment",
        "type",
        "status",
        "created_by",
        "expires_at_partner_time",
        "message",
        "reason",
        "responded_at_partner_time",
        "selected_option",
        "created_at_partner_time",
        "updated_at_partner_time",
    ]
    readonly_fields = fields
    inlines = [AppointmentProposalOptionInline]
    actions = ["accept_client_reschedule", "decline_client_reschedule"]

    @admin.action(description=_("Accept selected client reschedule requests"))
    def accept_client_reschedule(self, request, queryset):
        accepted = 0
        failed = 0
        for proposal in queryset:
            options = tuple(proposal.options.order_by("sort_order", "id")[:2])
            if len(options) != 1:
                failed += 1
                continue
            try:
                accept_appointment_proposal_option_as_partner(
                    actor=request.user,
                    option=options[0],
                )
            except ValidationError:
                failed += 1
            else:
                accepted += 1
        self._proposal_action_message(
            request,
            success_count=accepted,
            failed_count=failed,
            verb=_("accepted"),
        )

    @admin.action(description=_("Decline selected client reschedule requests"))
    def decline_client_reschedule(self, request, queryset):
        declined = 0
        failed = 0
        for proposal in queryset:
            try:
                decline_appointment_proposal_as_partner(
                    actor=request.user,
                    proposal=proposal,
                )
            except ValidationError:
                failed += 1
            else:
                declined += 1
        self._proposal_action_message(
            request,
            success_count=declined,
            failed_count=failed,
            verb=_("declined"),
        )

    def _proposal_action_message(
        self,
        request,
        *,
        success_count: int,
        failed_count: int,
        verb: str,
    ) -> None:
        level = messages.WARNING if failed_count else messages.SUCCESS
        self.message_user(
            request,
            gettext("Client requests %(verb)s: %(success)s; failed validation: %(failed)s.")
            % {
                "verb": verb,
                "success": success_count,
                "failed": failed_count,
            },
            level=level,
        )

    @admin.display(description=_("Expires at (partner time)"), ordering="expires_at")
    def expires_at_partner_time(self, obj):
        return _partner_datetime(obj.expires_at, obj.partner.timezone)

    @admin.display(description=_("Responded at (partner time)"), ordering="responded_at")
    def responded_at_partner_time(self, obj):
        return _partner_datetime(obj.responded_at, obj.partner.timezone)

    @admin.display(description=_("Created at (partner time)"), ordering="created_at")
    def created_at_partner_time(self, obj):
        return _partner_datetime(obj.created_at, obj.partner.timezone)

    @admin.display(description=_("Updated at (partner time)"), ordering="updated_at")
    def updated_at_partner_time(self, obj):
        return _partner_datetime(obj.updated_at, obj.partner.timezone)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AppointmentProposalOption)
class AppointmentProposalOptionAdmin(admin.ModelAdmin):
    list_display = [
        "proposal",
        "start_at_partner_time",
        "end_at_partner_time",
        "total_amount",
        "currency",
        "selected_at_partner_time",
    ]
    list_filter = ["proposal__partner", "proposal__type", "proposal__status"]
    search_fields = ["proposal__appointment__client_profile__name"]
    fields = [
        "proposal",
        "start_at_partner_time",
        "end_at_partner_time",
        "total_duration_minutes",
        "service_total_amount",
        "penalties_total_amount",
        "total_amount",
        "currency",
        "is_near_fit",
        "sort_order",
        "selected_at_partner_time",
    ]
    readonly_fields = fields
    inlines = [AppointmentProposalOptionItemInline]

    @admin.display(description=_("Start at (partner time)"), ordering="start_at")
    def start_at_partner_time(self, obj):
        return _partner_datetime(obj.start_at, obj.proposal.partner.timezone)

    @admin.display(description=_("End at (partner time)"), ordering="end_at")
    def end_at_partner_time(self, obj):
        return _partner_datetime(obj.end_at, obj.proposal.partner.timezone)

    @admin.display(description=_("Selected at (partner time)"), ordering="selected_at")
    def selected_at_partner_time(self, obj):
        return _partner_datetime(obj.selected_at, obj.proposal.partner.timezone)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if request.user.is_superuser:
            return queryset
        return queryset.filter(proposal__partner_id__in=partner_ids_for_user(request.user))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


def _manual_appointment_initial(request) -> dict:
    """Read non-authoritative calendar hints for the tenant-safe admin form."""

    initial = {
        field_name: request.GET[field_name]
        for field_name in ("partner", "booking_resource")
        if request.GET.get(field_name)
    }
    raw_start_at = request.GET.get("start_at", "").strip()
    if raw_start_at:
        try:
            parsed_start_at = datetime.fromisoformat(raw_start_at)
        except ValueError:
            pass
        else:
            initial["start_at"] = parsed_start_at.replace(tzinfo=None)
    return initial


def _add_validation_error(form, exc: ValidationError) -> None:
    """Map owner-service validation failures onto the status form."""

    aliases = {"status": "new_status"}
    if hasattr(exc, "message_dict"):
        for field_name, error_messages in exc.message_dict.items():
            target = aliases.get(field_name, field_name)
            if target not in form.fields:
                target = None
            for error_message in error_messages:
                form.add_error(target, error_message)
        return
    for error_message in exc.messages:
        form.add_error(None, error_message)


def _appointment_recent_activity(appointment: Appointment):
    """Short history for the appointment card: the booking, its proposals, its penalties."""

    return local_activity_rows(
        recent_audit_events_for_targets(
            appointment.partner,
            targets={
                "Appointment": [appointment.id],
                "AppointmentProposal": list(
                    appointment.proposals.values_list("id", flat=True)[:20]
                ),
                "Penalty": list(appointment.source_penalties.values_list("id", flat=True)),
            },
        )
    )


def _appointment_partner_summary(appointment: Appointment) -> str:
    start_at = _partner_datetime(appointment.start_at, appointment.partner.timezone)
    return f"{appointment.client_profile.display_name} — {start_at} ({appointment.status})"


def _partner_datetime(value, timezone_name: str) -> str:
    if value is None:
        return "-"
    return to_partner_time(value, timezone_name).strftime("%Y-%m-%d %H:%M %Z")


def _money_label(amount: int, currency: str) -> str:
    money = Money(amount=amount, currency=currency)
    return f"{money.to_major_decimal()} {money.currency}"


def _calendar_card_url(appointment) -> str | None:
    """The calendar with this booking's card open, on its (new) master's calendar."""

    from urllib.parse import urlencode

    from core.timezones import get_zone

    day = appointment.start_at.astimezone(get_zone(appointment.partner.timezone)).date()
    query = urlencode(
        {
            "partner": appointment.partner_id,
            "resource": appointment.booking_resource_id,
            "view": "day",
            "date": day.isoformat(),
            "appointment": appointment.id,
        }
    )
    return f"{reverse('schedule:calendar')}?{query}#appointment-detail"
