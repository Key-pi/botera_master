from __future__ import annotations

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseRedirect
from django.urls import path, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from apps.notifications.models import (
    DeliveryAttempt,
    PartnerNotificationSettings,
    ReminderRule,
    ScheduledNotification,
)
from apps.notifications.services import resend_failed_notification
from core.admin import PartnerScopedAdminMixin


@admin.register(PartnerNotificationSettings)
class PartnerNotificationSettingsAdmin(PartnerScopedAdminMixin, admin.ModelAdmin):
    list_display = [
        "partner",
        "quiet_hours_enabled",
        "quiet_hours_start_local",
        "quiet_hours_end_local",
        "morning_digest_enabled",
        "morning_digest_time_local",
        "stale_requested_base_interval_minutes",
    ]
    search_fields = ["partner__name"]
    autocomplete_fields = ["partner"]

    # Settings change only through the Bot workspace (Notifications tab), which uses
    # update_partner_notification_settings, so every channel validates the same way.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReminderRule)
class ReminderRuleAdmin(PartnerScopedAdminMixin, admin.ModelAdmin):
    list_display = ["partner", "target", "offset_minutes", "is_active"]
    list_filter = ["target", "is_active", "partner"]
    search_fields = ["partner__name"]
    autocomplete_fields = ["partner"]

    # Reminder rules change only through replace_partner_reminder_rules (Bot workspace).
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ScheduledNotification)
class ScheduledNotificationAdmin(PartnerScopedAdminMixin, admin.ModelAdmin):
    list_display = [
        "partner",
        "type",
        "status",
        "due_at",
        "attempt_count",
        "failed_visible_to_partner",
    ]
    list_filter = ["type", "status", "failed_visible_to_partner", "partner"]
    search_fields = ["idempotency_key", "partner__name", "last_failure_code"]
    autocomplete_fields = [
        "partner",
        "appointment",
        "appointment_proposal",
        "client_profile",
        "penalty",
        "reminder_rule",
    ]
    readonly_fields = [
        "idempotency_key",
        "source_notification",
        "attempt_count",
        "last_failure_code",
        "last_failure_message_masked",
        "sent_at",
        "created_at",
        "updated_at",
    ]
    actions = ["resend_selected"]

    def get_urls(self):
        return [
            path(
                "<path:object_id>/resend/",
                self.admin_site.admin_view(self.resend_view),
                name="notifications_schedulednotification_resend",
            ),
            *super().get_urls(),
        ]

    def resend_view(self, request, object_id):
        """Queue one failed notification again (POST only, tenant-scoped)."""

        if request.method != "POST":
            raise PermissionDenied
        notification = self.get_object(request, object_id)
        if notification is None:
            raise Http404(_("Notification not found."))
        if not self.has_view_permission(request, notification):
            raise PermissionDenied
        try:
            resend_failed_notification(actor=request.user, notification=notification)
        except ValidationError:
            self.message_user(
                request,
                _("This notification is not waiting for a resend."),
                level=messages.WARNING,
            )
        else:
            self.message_user(request, _("The notification is queued for sending again."))
        next_url = request.POST.get("next", "")
        if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            next_url = reverse(
                "admin:notifications_schedulednotification_change",
                args=[notification.id],
            )
        return HttpResponseRedirect(next_url)

    @admin.action(description=_("Resend selected failed notifications"))
    def resend_selected(self, request, queryset):
        queued = 0
        for notification in queryset.filter(failed_visible_to_partner=True):
            try:
                resend_failed_notification(actor=request.user, notification=notification)
            except ValidationError:
                continue
            queued += 1
        self.message_user(
            request,
            ngettext(
                "%(count)s notification queued for sending again.",
                "%(count)s notifications queued for sending again.",
                queued,
            )
            % {"count": queued},
        )


@admin.register(DeliveryAttempt)
class DeliveryAttemptAdmin(PartnerScopedAdminMixin, admin.ModelAdmin):
    list_display = [
        "partner",
        "notification",
        "broadcast_recipient",
        "conversation_message",
        "channel",
        "status",
        "attempted_at",
    ]
    list_filter = ["channel", "status", "partner"]
    search_fields = [
        "notification__idempotency_key",
        "broadcast_recipient__campaign__text",
        "conversation_message__text",
        "failure_code",
    ]
    autocomplete_fields = [
        "partner",
        "notification",
        "broadcast_recipient",
        "conversation_message",
    ]
    readonly_fields = [
        "failure_code",
        "failure_message_masked",
        "message_preview_masked",
        "attempted_at",
        "created_at",
        "updated_at",
    ]
