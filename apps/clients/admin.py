from __future__ import annotations

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.translation import gettext_lazy as _

from apps.appointments.selectors import (
    appointment_history_for_client,
    future_appointments_for_client,
)
from apps.audit.presentation import local_activity_rows
from apps.audit.selectors import recent_audit_events_for_targets
from apps.clients.forms import ClientProfileAdminForm, ManualClientAdminForm
from apps.clients.models import ClientProfile, TelegramIdentity
from apps.clients.selectors import (
    client_merge_suggestions,
    client_operational_summary,
    with_client_operational_annotations,
)
from apps.clients.services import (
    create_manual_client_profile,
    merge_manual_client_into_telegram_client,
    update_client_profile,
)
from apps.finance.forms import ClientPenaltyActionAdminForm, add_domain_errors_to_form
from apps.finance.selectors import outstanding_penalties_for_client
from apps.finance.services import mark_penalty_paid, waive_penalty
from apps.partners.selectors import visible_partners_for_user
from core.admin import PartnerScopedAdminMixin
from core.security.masking import mask_phone
from core.timezones import to_partner_time

CLIENT_CARD_PAGE_SIZE = 5
CLIENT_TELEGRAM_LINKED = "linked"
CLIENT_TELEGRAM_UNREACHABLE = "unreachable"
CLIENT_TELEGRAM_UNLINKED = "unlinked"
CLIENT_OPERATIONAL_HAS = "has"
CLIENT_OPERATIONAL_NONE = "none"


@admin.register(TelegramIdentity)
class TelegramIdentityAdmin(admin.ModelAdmin):
    list_display = [
        "telegram_user_id",
        "username",
        "first_name",
        "last_name",
        "is_premium",
        "language_code",
        "last_seen_at",
    ]
    search_fields = ["=telegram_user_id", "username", "first_name", "last_name"]
    readonly_fields = ["created_at", "updated_at"]


class ClientTelegramStateFilter(admin.SimpleListFilter):
    """Group partner-scoped clients by usable Telegram connection state."""

    title = _("Telegram connection")
    parameter_name = "telegram_state"

    def lookups(self, request, model_admin):
        return (
            (CLIENT_TELEGRAM_LINKED, _("Connected")),
            (CLIENT_TELEGRAM_UNREACHABLE, _("Unavailable")),
            (CLIENT_TELEGRAM_UNLINKED, _("No Telegram connection")),
        )

    def queryset(self, request, queryset):
        if self.value() == CLIENT_TELEGRAM_LINKED:
            return queryset.filter(
                telegram_identity__isnull=False,
                bot_unreachable=False,
            )
        if self.value() == CLIENT_TELEGRAM_UNREACHABLE:
            return queryset.filter(
                telegram_identity__isnull=False,
                bot_unreachable=True,
            )
        if self.value() == CLIENT_TELEGRAM_UNLINKED:
            return queryset.filter(telegram_identity__isnull=True)
        return queryset


class ClientUpcomingAppointmentFilter(admin.SimpleListFilter):
    """Filter the annotated client list by active future appointments."""

    title = _("upcoming appointments")
    parameter_name = "upcoming_state"

    def lookups(self, request, model_admin):
        return (
            (CLIENT_OPERATIONAL_HAS, _("Has an upcoming appointment")),
            (CLIENT_OPERATIONAL_NONE, _("No upcoming appointments")),
        )

    def queryset(self, request, queryset):
        if self.value() == CLIENT_OPERATIONAL_HAS:
            return queryset.filter(ops_future_appointment_count__gt=0)
        if self.value() == CLIENT_OPERATIONAL_NONE:
            return queryset.filter(ops_future_appointment_count=0)
        return queryset


class ClientOutstandingPenaltyFilter(admin.SimpleListFilter):
    """Filter the annotated client list by current unpaid debt."""

    title = _("outstanding penalties")
    parameter_name = "penalty_state"

    def lookups(self, request, model_admin):
        return (
            (CLIENT_OPERATIONAL_HAS, _("Has an outstanding penalty")),
            (CLIENT_OPERATIONAL_NONE, _("No outstanding penalties")),
        )

    def queryset(self, request, queryset):
        if self.value() == CLIENT_OPERATIONAL_HAS:
            return queryset.filter(ops_outstanding_penalty_count__gt=0)
        if self.value() == CLIENT_OPERATIONAL_NONE:
            return queryset.filter(ops_outstanding_penalty_count=0)
        return queryset


@admin.register(ClientProfile)
class ClientProfileAdmin(PartnerScopedAdminMixin, admin.ModelAdmin):
    form = ClientProfileAdminForm
    change_form_template = "admin/clients/clientprofile/change_form.html"
    list_display = [
        "display_name",
        "masked_phone",
        "telegram_connection",
        "next_appointment",
        "completed_visits",
        "outstanding_penalties",
    ]
    list_filter = [
        ("partner", admin.RelatedOnlyFieldListFilter),
        "language",
        ClientTelegramStateFilter,
        ClientUpcomingAppointmentFilter,
        ClientOutstandingPenaltyFilter,
        "marketing_opt_out",
    ]
    search_fields = [
        "name",
        "phone",
        "telegram_identity__username",
        "telegram_identity__first_name",
        "telegram_identity__last_name",
        "=telegram_identity__telegram_user_id",
    ]
    list_select_related = ["partner", "telegram_identity"]
    fieldsets = (
        (
            _("Client data"),
            {"fields": ("partner", "telegram_identity", "name", "phone", "language")},
        ),
        (
            _("Partner notes"),
            {"fields": ("private_master_note", "extra_client_text")},
        ),
        (
            _("Communication state"),
            {
                "classes": ("collapse",),
                "fields": (
                    "marketing_opt_out",
                    "bot_unreachable",
                    "last_delivery_failure_code",
                    "last_delivery_failure_at",
                ),
            },
        ),
        (
            _("System"),
            {
                "classes": ("collapse",),
                "fields": ("created_at", "updated_at"),
            },
        ),
    )
    readonly_fields = [
        "partner",
        "telegram_identity",
        "marketing_opt_out",
        "bot_unreachable",
        "last_delivery_failure_code",
        "last_delivery_failure_at",
        "created_at",
        "updated_at",
    ]

    def get_urls(self):
        custom_urls = [
            path(
                "<path:object_id>/penalties/<uuid:penalty_id>/action/",
                self.admin_site.admin_view(self.penalty_action_view),
                name="clients_clientprofile_penalty_action",
            ),
            path(
                "<path:object_id>/merge/<uuid:other_id>/",
                self.admin_site.admin_view(self.merge_view),
                name="clients_clientprofile_merge",
            ),
        ]
        return custom_urls + super().get_urls()

    def get_list_display(self, request):
        columns = list(super().get_list_display(request))
        if request.user.is_superuser:
            columns.insert(1, "partner")
        return columns

    def get_queryset(self, request):
        return with_client_operational_annotations(super().get_queryset(request))

    @admin.display(description=_("Phone"))
    def masked_phone(self, obj: ClientProfile) -> str:
        return mask_phone(obj.phone) if obj.phone else ""

    @admin.display(description=_("Telegram"), ordering="telegram_identity")
    def telegram_connection(self, obj: ClientProfile) -> str:
        if obj.telegram_identity_id is None:
            return _("No connection")
        if obj.bot_unreachable:
            return _("Unavailable")
        if obj.telegram_identity.username:
            return f"@{obj.telegram_identity.username}"
        return _("Connected")

    @admin.display(description=_("Next appointment"), ordering="ops_next_appointment_at")
    def next_appointment(self, obj: ClientProfile) -> str:
        if obj.ops_next_appointment_at is None:
            return "-"
        local_start = to_partner_time(obj.ops_next_appointment_at, obj.partner.timezone)
        return local_start.strftime("%Y-%m-%d %H:%M %Z")

    @admin.display(description=_("Visits"), ordering="ops_completed_visit_count")
    def completed_visits(self, obj: ClientProfile) -> int:
        return obj.ops_completed_visit_count

    @admin.display(
        description=_("Unpaid penalties"),
        ordering="ops_outstanding_penalty_count",
    )
    def outstanding_penalties(self, obj: ClientProfile) -> int:
        return obj.ops_outstanding_penalty_count

    def save_model(self, request, obj, form, change):
        if not change:
            raise PermissionDenied("Client profiles must be created through an owner service.")
        stored = update_client_profile(
            actor=request.user,
            client_profile=obj,
            name=form.cleaned_data["name"],
            phone=form.cleaned_data["phone"],
            language=form.cleaned_data["language"],
            private_master_note=form.cleaned_data["private_master_note"],
            extra_client_text=form.cleaned_data["extra_client_text"],
        )
        _copy_model_state(target=obj, source=stored)

    def has_delete_permission(self, request, obj=None):
        return False

    def add_view(self, request, form_url="", extra_context=None):
        """Create a client without Telegram through the client owner service."""

        if not self.has_add_permission(request):
            raise PermissionDenied
        form = ManualClientAdminForm(
            request.POST or None,
            partner_queryset=visible_partners_for_user(request.user).order_by("name"),
            initial={"language": "uk"},
        )
        if request.method == "POST" and form.is_valid():
            try:
                profile = create_manual_client_profile(
                    actor=request.user,
                    partner=form.cleaned_data["partner"],
                    name=form.cleaned_data["name"],
                    phone=form.cleaned_data["phone"],
                    language=form.cleaned_data["language"],
                    private_master_note=form.cleaned_data["private_master_note"],
                )
            except ValidationError as exc:
                for error_message in exc.messages:
                    form.add_error(None, error_message)
            else:
                self.log_addition(request, profile, _("Created client without Telegram."))
                self.message_user(request, _("Client created."))
                return HttpResponseRedirect(
                    reverse("admin:clients_clientprofile_change", args=[profile.id])
                )
        context = {
            **self.admin_site.each_context(request),
            "title": _("Add client without Telegram"),
            "opts": self.model._meta,
            "form": form,
            "changelist_url": reverse("admin:clients_clientprofile_changelist"),
            **(extra_context or {}),
        }
        return TemplateResponse(
            request,
            "admin/clients/clientprofile/manual_client_add.html",
            context,
        )

    def change_view(self, request, object_id, form_url="", extra_context=None):
        """Add tenant-scoped operational data to the normal client detail view."""

        client_profile = self.get_object(request, object_id)
        if client_profile is not None:
            future_page = Paginator(
                future_appointments_for_client(client_profile=client_profile),
                CLIENT_CARD_PAGE_SIZE,
            ).get_page(request.GET.get("future_page"))
            history_page = Paginator(
                appointment_history_for_client(client_profile=client_profile),
                CLIENT_CARD_PAGE_SIZE,
            ).get_page(request.GET.get("history_page"))
            penalty_page = Paginator(
                outstanding_penalties_for_client(client_profile),
                CLIENT_CARD_PAGE_SIZE,
            ).get_page(request.GET.get("penalty_page"))
            extra_context = {
                **(extra_context or {}),
                "client_summary": client_operational_summary(
                    client_profile=client_profile,
                ),
                "message_client_url": (
                    reverse(
                        "admin:messaging_conversationmessage_reply",
                        args=[client_profile.id],
                    )
                    if client_profile.telegram_identity_id
                    and request.user.has_perm("messaging.add_conversationmessage")
                    else None
                ),
                "future_appointments_page": future_page,
                "appointment_history_page": history_page,
                "outstanding_penalties_page": penalty_page,
                "recent_activity": local_activity_rows(
                    recent_audit_events_for_targets(
                        client_profile.partner,
                        targets={
                            "ClientProfile": [client_profile.id],
                            "Appointment": list(
                                client_profile.appointments.order_by("-start_at").values_list(
                                    "id",
                                    flat=True,
                                )[:50]
                            ),
                            "Penalty": list(
                                client_profile.penalties.values_list("id", flat=True)[:50]
                            ),
                        },
                    )
                ),
                "activity_log_url": reverse("admin:audit_auditevent_changelist"),
                "merge_suggestions": (
                    [
                        {
                            "profile": candidate,
                            "url": reverse(
                                "admin:clients_clientprofile_merge",
                                args=[client_profile.id, candidate.id],
                            ),
                        }
                        for candidate in client_merge_suggestions(client_profile)
                    ]
                    if self.has_change_permission(request, client_profile)
                    else []
                ),
            }
        return super().change_view(
            request,
            object_id,
            form_url=form_url,
            extra_context=extra_context,
        )

    def merge_view(self, request, object_id, other_id):
        """Confirm and run a phone-matched manual-into-Telegram client merge."""

        client_profile = self.get_object(request, object_id)
        if client_profile is None:
            raise Http404(_("Client not found."))
        if not self.has_change_permission(request, client_profile):
            raise PermissionDenied
        other = next(
            (
                candidate
                for candidate in client_merge_suggestions(client_profile)
                if candidate.id == other_id
            ),
            None,
        )
        if other is None:
            raise Http404(_("No matching client to merge."))
        if client_profile.telegram_identity_id is not None:
            telegram_profile, manual_profile = client_profile, other
        else:
            telegram_profile, manual_profile = other, client_profile
        telegram_url = reverse("admin:clients_clientprofile_change", args=[telegram_profile.id])

        if request.method == "POST":
            try:
                result = merge_manual_client_into_telegram_client(
                    actor=request.user,
                    manual_profile=manual_profile,
                    telegram_profile=telegram_profile,
                )
            except ValidationError as exc:
                for error_message in exc.messages:
                    self.message_user(request, error_message, level=messages.ERROR)
            else:
                self.message_user(
                    request,
                    _(
                        "Clients merged. Moved %(appointments)s appointment(s) and "
                        "%(penalties)s penalty(ies) to the Telegram client."
                    )
                    % {
                        "appointments": result.appointment_count,
                        "penalties": result.penalty_count,
                    },
                )
                return HttpResponseRedirect(telegram_url)

        manual_summary = client_operational_summary(client_profile=manual_profile)
        context = {
            **self.admin_site.each_context(request),
            "title": _("Merge clients"),
            "opts": self.model._meta,
            "client_profile": client_profile,
            "manual_profile": manual_profile,
            "telegram_profile": telegram_profile,
            "manual_summary": manual_summary,
            "change_url": reverse(
                "admin:clients_clientprofile_change",
                args=[client_profile.id],
            ),
        }
        return TemplateResponse(
            request,
            "admin/clients/clientprofile/merge_form.html",
            context,
        )

    def penalty_action_view(self, request, object_id, penalty_id):
        """Run one explicit debt action through the finance owner service."""

        client_profile = self.get_object(request, object_id)
        if client_profile is None:
            raise Http404(_("Client not found."))
        if not self.has_change_permission(request, client_profile):
            raise PermissionDenied

        penalty = outstanding_penalties_for_client(client_profile).filter(id=penalty_id).first()
        if penalty is None:
            raise Http404(_("Outstanding penalty not found."))

        form = ClientPenaltyActionAdminForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            action = form.cleaned_data["action"]
            try:
                if action == ClientPenaltyActionAdminForm.Action.MARK_PAID:
                    stored = mark_penalty_paid(actor=request.user, penalty=penalty)
                    action_label = _("marked as paid")
                else:
                    stored = waive_penalty(
                        actor=request.user,
                        penalty=penalty,
                        note=form.cleaned_data["note"],
                    )
                    action_label = _("waived")
            except ValidationError as exc:
                add_domain_errors_to_form(form, exc)
            else:
                self.log_change(
                    request,
                    client_profile,
                    _("Penalty %(id)s %(action)s.") % {"id": stored.id, "action": action_label},
                )
                self.message_user(
                    request,
                    _("Penalty %(action)s.") % {"action": action_label},
                )
                return HttpResponseRedirect(
                    f"{reverse('admin:clients_clientprofile_change', args=[client_profile.id])}"
                    "#outstanding-penalties"
                )

        context = {
            **self.admin_site.each_context(request),
            "title": _("Manage penalty"),
            "subtitle": str(client_profile),
            "opts": self.model._meta,
            "client_profile": client_profile,
            "penalty": penalty,
            "form": form,
            "change_url": reverse(
                "admin:clients_clientprofile_change",
                args=[client_profile.id],
            ),
        }
        return TemplateResponse(
            request,
            "admin/clients/clientprofile/penalty_action_form.html",
            context,
        )


def _copy_model_state(*, target: ClientProfile, source: ClientProfile) -> None:
    """Keep the admin form instance aligned with the service-updated row."""

    for field in source._meta.concrete_fields:
        setattr(target, field.attname, getattr(source, field.attname))
    target._state.adding = False
    target._state.db = source._state.db
