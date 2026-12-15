from __future__ import annotations

from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.accounts.selectors import partner_is_read_only_for_user
from apps.appointments.actions import appointment_actions
from apps.appointments.master_moves import appointment_allows_master_move
from apps.appointments.models import Appointment
from apps.appointments.selectors import appointment_for_booking_resource_by_id
from apps.partners.selectors import visible_partners_for_user
from apps.schedule.forms import (
    CalendarCopyScheduleForm,
    CalendarQuickCreateForm,
    MasterForm,
    MasterServicesForm,
    ScheduleConflictActionForm,
    add_domain_errors_to_calendar_copy_form,
    add_domain_errors_to_calendar_quick_create_form,
)
from apps.schedule.models import BookingResource
from apps.schedule.selectors import (
    CALENDAR_VIEW_WEEK,
    CALENDAR_VIEWS,
    active_booking_resources_for_partner,
    booking_resources_for_partner,
    master_in_partners,
    master_service_rows,
    partner_calendar_snapshot,
    salon_day_for_partner,
    upcoming_schedule_conflicts_for_partner,
)
from apps.schedule.services import (
    acknowledge_schedule_conflicts,
    copy_schedule_day,
    copy_schedule_week,
    create_availability_window,
    create_blocked_time,
    create_master,
    reopen_schedule_conflicts,
    request_schedule_conflict_reschedules,
    set_master_service_terms,
    update_master,
)
from apps.team.selectors import team_member_for_calendar
from core.timezones import get_zone

CONFLICT_MODE_ACTIVE = "active"
CONFLICT_MODE_KEPT_AS_IS = "kept_as_is"
CONFLICT_MODES = (CONFLICT_MODE_ACTIVE, CONFLICT_MODE_KEPT_AS_IS)


@staff_member_required
def calendar(request):
    """Render a tenant-safe operational calendar for one booking resource."""

    partners = tuple(visible_partners_for_user(request.user).order_by("name", "id"))
    selected_partner = _selected_partner(request=request, partners=partners)
    resources = (
        tuple(active_booking_resources_for_partner(selected_partner)) if selected_partner else ()
    )
    selected_resource = _selected_resource(request=request, resources=resources)
    selected_view = _selected_calendar_view(request=request)
    selected_date = _selected_calendar_date(request=request, partner=selected_partner)
    snapshot = None
    if selected_partner is not None and selected_resource is not None:
        snapshot = partner_calendar_snapshot(
            partner=selected_partner,
            booking_resource=selected_resource,
            selected_date=selected_date,
            view=selected_view,
        )
    selected_appointment = _selected_calendar_appointment(
        request=request,
        partner=selected_partner,
        booking_resource=selected_resource,
    )
    appointment_actions = (
        _calendar_appointment_actions(
            request=request,
            appointment=selected_appointment,
        )
        if selected_appointment is not None
        else None
    )

    if _refuses_read_only_post(request=request, partner=selected_partner):
        return HttpResponseRedirect(request.get_full_path())
    form_action = request.POST.get("form_action", "") if request.method == "POST" else ""
    quick_create_submission = form_action == "quick_create"
    quick_create_open = quick_create_submission or request.GET.get("create") == "1"
    quick_create_form = None
    if selected_partner is not None and selected_resource is not None and quick_create_open:
        quick_create_form = CalendarQuickCreateForm(
            request.POST if quick_create_submission else None,
            partner=selected_partner,
            initial={
                "item_type": _selected_quick_create_type(request),
                "day": _selected_quick_create_day(request=request, fallback=selected_date),
                **_selected_quick_create_times(request),
            },
        )
        if quick_create_submission and quick_create_form.is_valid():
            try:
                response = _run_quick_create(
                    request=request,
                    form=quick_create_form,
                    partner=selected_partner,
                    booking_resource=selected_resource,
                    calendar_view=selected_view,
                    selected_date=selected_date,
                )
            except ValidationError as exc:
                add_domain_errors_to_calendar_quick_create_form(quick_create_form, exc)
            else:
                return response

    copy_scope = _selected_copy_scope(request=request)
    if form_action == "copy_schedule" and copy_scope is None:
        raise Http404(_("Calendar copy scope not found."))
    copy_source_date = (
        _selected_copy_source_date(
            request=request,
            scope=copy_scope,
            fallback=selected_date,
        )
        if copy_scope is not None
        else None
    )
    copy_schedule_submission = form_action == "copy_schedule"
    copy_schedule_form = None
    if (
        selected_partner is not None
        and selected_resource is not None
        and copy_scope is not None
        and copy_source_date is not None
    ):
        copy_schedule_form = CalendarCopyScheduleForm(
            request.POST if copy_schedule_submission else None,
            scope=copy_scope,
            source_date=copy_source_date,
            initial={
                "target_date": _default_copy_target_date(
                    partner=selected_partner,
                    scope=copy_scope,
                    source_date=copy_source_date,
                )
            },
        )
        if copy_schedule_submission and copy_schedule_form.is_valid():
            try:
                response = _run_schedule_copy(
                    request=request,
                    form=copy_schedule_form,
                    scope=copy_scope,
                    source_date=copy_source_date,
                    partner=selected_partner,
                    booking_resource=selected_resource,
                    calendar_view=selected_view,
                )
            except ValidationError as exc:
                add_domain_errors_to_calendar_copy_form(copy_schedule_form, exc)
            else:
                return response

    context = {
        **admin.site.each_context(request),
        "is_nav_sidebar_enabled": False,
        "title": _("Calendar"),
        "partners": partners,
        "selected_partner": selected_partner,
        "resources": resources,
        "selected_resource": selected_resource,
        "selected_view": selected_view,
        "selected_date": selected_date,
        "snapshot": snapshot,
        "quick_create_open": quick_create_open,
        "quick_create_form": quick_create_form,
        "copy_scope": copy_scope,
        "copy_source_date": copy_source_date,
        "copy_schedule_form": copy_schedule_form,
        "selected_appointment": selected_appointment,
        "appointment_actions": appointment_actions,
        "calendar_url": (
            _calendar_url(
                partner_id=selected_partner.id,
                resource_id=selected_resource.id,
                calendar_view=selected_view,
                selected_date=selected_date,
            )
            if selected_partner is not None and selected_resource is not None
            else None
        ),
    }
    return TemplateResponse(request, "schedule/calendar.html", context)


@staff_member_required
def conflict_list(request):
    """Render computed future schedule conflicts inside trusted partner scope."""

    partners = tuple(visible_partners_for_user(request.user).order_by("name", "id"))
    selected_partner = _selected_partner(request=request, partners=partners)
    resources = tuple(booking_resources_for_partner(selected_partner)) if selected_partner else ()
    selected_resource = _selected_optional_resource(request=request, resources=resources)
    all_conflicts = (
        upcoming_schedule_conflicts_for_partner(
            partner=selected_partner,
            booking_resource=selected_resource,
            include_acknowledged=True,
        )
        if selected_partner is not None
        else ()
    )
    active_conflicts = tuple(conflict for conflict in all_conflicts if not conflict.is_acknowledged)
    kept_conflicts = tuple(conflict for conflict in all_conflicts if conflict.is_acknowledged)
    conflict_mode = _selected_conflict_mode(request=request)
    conflicts = kept_conflicts if conflict_mode == CONFLICT_MODE_KEPT_AS_IS else active_conflicts
    if _refuses_read_only_post(request=request, partner=selected_partner):
        return HttpResponseRedirect(request.get_full_path())
    action_form = ScheduleConflictActionForm(
        request.POST if request.method == "POST" else None,
        conflicts=all_conflicts,
    )
    if request.method == "POST" and selected_partner is not None and action_form.is_valid():
        try:
            if action_form.cleaned_data["action"] == ScheduleConflictActionForm.KEEP_AS_IS:
                changed_count = len(
                    acknowledge_schedule_conflicts(
                        actor=request.user,
                        partner=selected_partner,
                        appointment_ids=action_form.appointment_ids,
                    )
                )
                success_message = ngettext(
                    "Kept %(count)s schedule conflict as is.",
                    "Kept %(count)s schedule conflicts as is.",
                    changed_count,
                ) % {"count": changed_count}
                redirect_mode = CONFLICT_MODE_ACTIVE
            elif action_form.cleaned_data["action"] == ScheduleConflictActionForm.REOPEN:
                changed_count = reopen_schedule_conflicts(
                    actor=request.user,
                    partner=selected_partner,
                    appointment_ids=action_form.appointment_ids,
                )
                success_message = ngettext(
                    "Reopened %(count)s schedule conflict.",
                    "Reopened %(count)s schedule conflicts.",
                    changed_count,
                ) % {"count": changed_count}
                redirect_mode = CONFLICT_MODE_KEPT_AS_IS
            else:
                result = request_schedule_conflict_reschedules(
                    actor=request.user,
                    partner=selected_partner,
                    appointment_ids=action_form.appointment_ids,
                )
                success_message = ngettext(
                    "Queued a reschedule request for %(count)s client.",
                    "Queued reschedule requests for %(count)s clients.",
                    result.requested_count,
                ) % {"count": result.requested_count}
                if result.skipped_without_telegram_count:
                    success_message += " " + ngettext(
                        "Skipped %(count)s client without a Telegram connection.",
                        "Skipped %(count)s clients without a Telegram connection.",
                        result.skipped_without_telegram_count,
                    ) % {"count": result.skipped_without_telegram_count}
                redirect_mode = CONFLICT_MODE_ACTIVE
        except ValidationError as exc:
            for error in exc.messages:
                action_form.add_error(None, error)
        else:
            messages.success(request, success_message)
            return HttpResponseRedirect(
                _conflict_list_url(
                    partner_id=selected_partner.id,
                    resource_id=(selected_resource.id if selected_resource else None),
                    mode=redirect_mode,
                )
            )

    paginator = Paginator(conflicts, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    conflict_rows = tuple(
        {
            "conflict": conflict,
            "actions": _calendar_appointment_actions(
                request=request,
                appointment=conflict.appointment,
            ),
            "calendar_url": _calendar_appointment_url(conflict.appointment),
        }
        for conflict in page_obj.object_list
    )
    filter_query = {"partner": selected_partner.id} if selected_partner is not None else {}
    if selected_resource is not None:
        filter_query["resource"] = selected_resource.id
    if conflict_mode != CONFLICT_MODE_ACTIVE:
        filter_query["show"] = conflict_mode

    context = {
        **admin.site.each_context(request),
        "is_nav_sidebar_enabled": False,
        "title": _("Schedule conflicts"),
        "partners": partners,
        "selected_partner": selected_partner,
        "resources": resources,
        "selected_resource": selected_resource,
        "conflict_mode": conflict_mode,
        "active_conflict_count": len(active_conflicts),
        "kept_conflict_count": len(kept_conflicts),
        "conflict_count": len(conflicts),
        "conflict_rows": conflict_rows,
        "action_form": action_form,
        "conflict_action_url": _conflict_list_url(
            partner_id=selected_partner.id,
            resource_id=(selected_resource.id if selected_resource else None),
            mode=conflict_mode,
        )
        if selected_partner is not None
        else "",
        "page_obj": page_obj,
        "pagination_query": urlencode(filter_query),
    }
    return TemplateResponse(request, "schedule/conflicts.html", context)


def _run_quick_create(
    *,
    request,
    form,
    partner,
    booking_resource,
    calendar_view,
    selected_date,
):
    item_type = form.cleaned_data["item_type"]
    if item_type == CalendarQuickCreateForm.APPOINTMENT:
        query = urlencode(
            {
                "partner": partner.id,
                "booking_resource": booking_resource.id,
                "start_at": form.cleaned_data["start_at"].strftime("%Y-%m-%dT%H:%M"),
            }
        )
        return HttpResponseRedirect(f"{reverse('admin:appointments_appointment_add')}?{query}")

    if item_type == CalendarQuickCreateForm.AVAILABILITY:
        create_availability_window(
            actor=request.user,
            partner=partner,
            booking_resource=booking_resource,
            start_at=form.cleaned_data["start_at"],
            end_at=form.cleaned_data["end_at"],
        )
        success_message = _("Availability window created.")
    else:
        create_blocked_time(
            actor=request.user,
            partner=partner,
            booking_resource=booking_resource,
            start_at=form.cleaned_data["start_at"],
            end_at=form.cleaned_data["end_at"],
            reason=form.cleaned_data["reason"],
        )
        success_message = _("Blocked time created.")

    messages.success(request, success_message)
    return HttpResponseRedirect(
        _calendar_url(
            partner_id=partner.id,
            resource_id=booking_resource.id,
            calendar_view=calendar_view,
            selected_date=selected_date,
        )
    )


def _run_schedule_copy(
    *,
    request,
    form,
    scope,
    source_date,
    partner,
    booking_resource,
    calendar_view,
):
    target_date = form.cleaned_data["target_date"]
    if scope == CalendarCopyScheduleForm.DAY:
        result = copy_schedule_day(
            actor=request.user,
            partner=partner,
            booking_resource=booking_resource,
            source_day=source_date,
            target_day=target_date,
        )
    else:
        result = copy_schedule_week(
            actor=request.user,
            partner=partner,
            booking_resource=booking_resource,
            source_week_start=source_date,
            target_week_start=target_date,
        )

    if result.created_total:
        messages.success(
            request,
            _(
                "Copied %(availability)s availability windows and %(blocked)s blocked "
                "intervals. Skipped %(skipped)s existing items."
            )
            % {
                "availability": result.availability_created,
                "blocked": result.blocked_created,
                "skipped": result.skipped_existing,
            },
        )
    elif result.skipped_existing:
        messages.info(
            request,
            _("All matching schedule items already exist in the target period."),
        )
    else:
        messages.info(
            request,
            _("No availability or blocked time starts in the source period."),
        )

    return HttpResponseRedirect(
        _calendar_url(
            partner_id=partner.id,
            resource_id=booking_resource.id,
            calendar_view=calendar_view,
            selected_date=target_date,
        )
    )


def _selected_partner(*, request, partners):
    raw_partner_id = request.GET.get("partner", "").strip()
    if not raw_partner_id:
        return partners[0] if partners else None

    selected_id = _parse_uuid(raw_partner_id, message=_("Partner not found."))
    for partner in partners:
        if partner.id == selected_id:
            return partner
    raise Http404(_("Partner not found."))


def _selected_resource(*, request, resources):
    raw_resource_id = request.GET.get("resource", "").strip()
    if not raw_resource_id:
        return next(
            (resource for resource in resources if resource.is_default),
            resources[0] if resources else None,
        )

    selected_id = _parse_uuid(raw_resource_id, message=_("Calendar resource not found."))
    for resource in resources:
        if resource.id == selected_id:
            return resource
    raise Http404(_("Calendar resource not found."))


def _selected_optional_resource(*, request, resources):
    raw_resource_id = request.GET.get("resource", "").strip()
    if not raw_resource_id:
        return None

    selected_id = _parse_uuid(raw_resource_id, message=_("Calendar resource not found."))
    for resource in resources:
        if resource.id == selected_id:
            return resource
    raise Http404(_("Calendar resource not found."))


def _selected_conflict_mode(*, request) -> str:
    mode = request.GET.get("show", CONFLICT_MODE_ACTIVE).strip()
    if mode not in CONFLICT_MODES:
        raise Http404(_("Schedule conflict view not found."))
    return mode


def _selected_calendar_appointment(*, request, partner, booking_resource):
    raw_appointment_id = request.GET.get("appointment", "").strip()
    if not raw_appointment_id:
        return None
    if partner is None or booking_resource is None:
        raise Http404(_("Appointment not found."))

    appointment_id = _parse_uuid(raw_appointment_id, message=_("Appointment not found."))
    appointment = appointment_for_booking_resource_by_id(
        partner=partner,
        booking_resource=booking_resource,
        appointment_id=appointment_id,
    )
    if appointment is None:
        raise Http404(_("Appointment not found."))
    return appointment


def _calendar_appointment_actions(*, request, appointment):
    """Map the shared appointment actions to calendar-panel links.

    Which actions exist comes from ``appointment_actions``, the same rules the
    admin card, the master bot, and the Mini App use; this adapter only checks the
    owner's admin permissions and builds URLs.
    """

    can_view_appointment = request.user.has_perm("appointments.view_appointment")
    can_change_appointment = request.user.has_perm("appointments.change_appointment")
    can_view_client = request.user.has_perm("clients.view_clientprofile")
    can_message_client = request.user.has_perm("messaging.add_conversationmessage")
    actions = appointment_actions(appointment)
    status_targets = set(actions.status_targets) if can_change_appointment else set()
    status_url = (
        reverse("admin:appointments_appointment_status", args=[appointment.id])
        if status_targets
        else None
    )

    def status_target_url(target: str) -> str | None:
        if status_url is None or target not in status_targets:
            return None
        return f"{status_url}?{urlencode({'target': target})}"

    def change_url_if(allowed: bool, name: str) -> str | None:
        if not (can_change_appointment and allowed):
            return None
        return reverse(name, args=[appointment.id])

    return {
        "record_url": (
            reverse("admin:appointments_appointment_change", args=[appointment.id])
            if can_view_appointment
            else None
        ),
        "client_url": (
            reverse(
                "admin:clients_clientprofile_change",
                args=[appointment.client_profile_id],
            )
            if can_view_client
            else None
        ),
        "status_url": status_url,
        "private_note_url": change_url_if(
            actions.can_edit_private_note,
            "admin:appointments_appointment_private_note",
        ),
        "propose_change_url": change_url_if(
            actions.can_propose_changes,
            "admin:appointments_appointment_propose_change",
        ),
        "direct_change_url": change_url_if(
            actions.can_change_directly,
            "admin:appointments_appointment_direct_change",
        ),
        "move_master_url": change_url_if(
            appointment_allows_master_move(appointment),
            "admin:appointments_appointment_move_master",
        ),
        "confirm_url": status_target_url(Appointment.Status.CONFIRMED),
        "cancel_url": status_target_url(Appointment.Status.CANCELLED_BY_MASTER),
        "complete_url": status_target_url(Appointment.Status.COMPLETED),
        "no_show_url": status_target_url(Appointment.Status.NO_SHOW),
        "proposal_url": change_url_if(
            actions.can_propose_time,
            "admin:appointments_appointment_propose_time",
        ),
        "message_url": (
            reverse(
                "admin:messaging_conversationmessage_reply",
                args=[appointment.client_profile_id],
            )
            if can_message_client and actions.can_message_client
            else None
        ),
    }


def _selected_calendar_view(*, request) -> str:
    selected_view = request.GET.get("view", CALENDAR_VIEW_WEEK).strip()
    if selected_view not in CALENDAR_VIEWS:
        raise Http404(_("Calendar view not found."))
    return selected_view


def _selected_calendar_date(*, request, partner) -> date:
    if partner is None:
        return timezone.localdate()

    # Keep legacy week links valid while all newly rendered links use date.
    raw_date = request.GET.get("date", "").strip() or request.GET.get("week", "").strip()
    if raw_date:
        try:
            selected_day = date.fromisoformat(raw_date)
        except ValueError as exc:
            raise Http404(_("Calendar date not found.")) from exc
    else:
        selected_day = timezone.localdate(timezone=get_zone(partner.timezone))

    if selected_day < date.min + timedelta(days=31) or selected_day > date.max - timedelta(days=31):
        raise Http404(_("Calendar date not found."))
    return selected_day


def _refuses_read_only_post(*, request, partner) -> bool:
    """Reject writes from owners of a platform-suspended partner with a clear message."""

    if request.method != "POST" or partner is None:
        return False
    if not partner_is_read_only_for_user(request.user, partner):
        return False
    messages.error(
        request,
        _("This partner is suspended. Changes are disabled until the platform restores it."),
    )
    return True


def _selected_quick_create_type(request) -> str:
    """Item type preselected by a calendar range selection (`?type=`)."""

    requested = request.GET.get("type", "").strip()
    allowed = {
        CalendarQuickCreateForm.AVAILABILITY,
        CalendarQuickCreateForm.BLOCKED,
        CalendarQuickCreateForm.APPOINTMENT,
    }
    return requested if requested in allowed else CalendarQuickCreateForm.AVAILABILITY


def _selected_quick_create_times(request) -> dict:
    """Start/end prefilled from a mouse/touch range selection (`?start=HH:MM&end=HH:MM`)."""

    initial = {}
    for field, param in (("start_time", "start"), ("end_time", "end")):
        raw = request.GET.get(param, "").strip()
        try:
            initial[field] = datetime.strptime(raw, "%H:%M").time()
        except ValueError:
            continue
    return initial


def _selected_quick_create_day(*, request, fallback: date) -> date:
    raw_day = request.GET.get("date", "").strip()
    if not raw_day:
        return fallback
    try:
        return date.fromisoformat(raw_day)
    except ValueError as exc:
        raise Http404(_("Calendar date not found.")) from exc


def _selected_copy_scope(*, request) -> str | None:
    raw_scope = request.GET.get("copy", "").strip()
    if not raw_scope:
        return None
    if raw_scope not in CalendarCopyScheduleForm.SCOPES:
        raise Http404(_("Calendar copy scope not found."))
    return raw_scope


def _selected_copy_source_date(*, request, scope: str, fallback: date) -> date:
    raw_source_date = request.GET.get("source", "").strip()
    if raw_source_date:
        try:
            source_date = date.fromisoformat(raw_source_date)
        except ValueError as exc:
            raise Http404(_("Calendar copy source not found.")) from exc
    else:
        source_date = fallback
    if source_date < date.min + timedelta(days=31) or source_date > date.max - timedelta(days=31):
        raise Http404(_("Calendar copy source not found."))
    if scope == CalendarCopyScheduleForm.WEEK:
        return source_date - timedelta(days=source_date.weekday())
    return source_date


def _default_copy_target_date(*, partner, scope: str, source_date: date) -> date:
    local_today = timezone.localdate(timezone=get_zone(partner.timezone))
    if scope == CalendarCopyScheduleForm.DAY:
        return max(source_date + timedelta(days=1), local_today + timedelta(days=1))
    current_week_start = local_today - timedelta(days=local_today.weekday())
    return max(source_date + timedelta(days=7), current_week_start + timedelta(days=7))


@staff_member_required
def masters(request):
    """Salon masters: each has an own calendar, working hours, and services (SALONS_PLAN.md)."""

    partners = tuple(visible_partners_for_user(request.user).order_by("name", "id"))
    selected_partner = _selected_partner(request=request, partners=partners)
    form = MasterForm()
    if request.method == "POST" and selected_partner is not None:
        if not _refuses_read_only_post(request=request, partner=selected_partner):
            form = MasterForm(request.POST)
            if form.is_valid():
                try:
                    master = create_master(
                        actor=request.user,
                        partner=selected_partner,
                        name=form.cleaned_data["name"],
                        description=form.cleaned_data["description"],
                        sort_order=form.cleaned_data["sort_order"],
                    )
                except ValidationError as exc:
                    _add_domain_errors(form, exc)
                else:
                    messages.success(request, _("Master added. Set their services and hours."))
                    return HttpResponseRedirect(_master_url(master))
    context = {
        **admin.site.each_context(request),
        "title": _("Masters"),
        "partners": partners,
        "selected_partner": selected_partner,
        "masters": tuple(booking_resources_for_partner(selected_partner))
        if selected_partner
        else (),
        "form": form,
    }
    return TemplateResponse(request, "schedule/masters.html", context)


@staff_member_required
def master_detail(request, master_id):
    """One master: details, and the services they perform with own price or duration."""

    partners = tuple(visible_partners_for_user(request.user))
    master = master_in_partners(partners=partners, master_id=master_id)
    if master is None:
        raise Http404(_("Master not found."))
    partner = master.partner
    master_form = MasterForm(
        initial={
            "name": master.name,
            "description": master.description,
            "sort_order": master.sort_order,
            "is_active": master.is_active,
        }
    )
    services_form = MasterServicesForm(rows=master_service_rows(partner=partner, master=master))
    if request.method == "POST" and not _refuses_read_only_post(request=request, partner=partner):
        action = request.POST.get("action", "")
        if action == "save_master":
            master_form = MasterForm(request.POST)
            if master_form.is_valid():
                try:
                    update_master(actor=request.user, master=master, **master_form.cleaned_data)
                except ValidationError as exc:
                    _add_domain_errors(master_form, exc)
                else:
                    messages.success(request, _("Master saved."))
                    return HttpResponseRedirect(_master_url(master))
        elif action == "save_services":
            services_form = MasterServicesForm(
                request.POST, rows=master_service_rows(partner=partner, master=master)
            )
            if services_form.is_valid():
                try:
                    set_master_service_terms(
                        actor=request.user, master=master, terms=services_form.terms()
                    )
                except ValidationError as exc:
                    _add_domain_errors(services_form, exc)
                else:
                    messages.success(request, _("Services saved."))
                    return HttpResponseRedirect(_master_url(master))
        else:
            messages.error(request, _("Unknown action."))
    context = {
        **admin.site.each_context(request),
        "title": master.name,
        "selected_partner": partner,
        "master": master,
        "team_member": team_member_for_calendar(master),
        "master_form": master_form,
        "services_form": services_form,
    }
    return TemplateResponse(request, "schedule/master_detail.html", context)


def _master_url(master: BookingResource) -> str:
    return reverse("schedule:master_detail", args=[master.id])


def _add_domain_errors(form, exc: ValidationError) -> None:
    if hasattr(exc, "error_dict"):
        for field, errors in exc.message_dict.items():
            target = field if field in form.fields else None
            for error in errors:
                form.add_error(target, error)
    else:
        for message in exc.messages:
            form.add_error(None, message)


def _calendar_url(*, partner_id, resource_id, calendar_view: str, selected_date: date) -> str:
    query = urlencode(
        {
            "partner": partner_id,
            "resource": resource_id,
            "view": calendar_view,
            "date": selected_date.isoformat(),
        }
    )
    return f"{reverse('schedule:calendar')}?{query}"


def _calendar_appointment_url(appointment: Appointment) -> str | None:
    if not appointment.booking_resource.is_active:
        return None
    selected_date = appointment.start_at.astimezone(get_zone(appointment.partner.timezone)).date()
    return (
        _calendar_url(
            partner_id=appointment.partner_id,
            resource_id=appointment.booking_resource_id,
            calendar_view=CALENDAR_VIEW_WEEK,
            selected_date=selected_date,
        )
        + f"&appointment={appointment.id}#appointment-detail"
    )


def _conflict_list_url(*, partner_id, resource_id=None, mode: str) -> str:
    query = {"partner": partner_id}
    if resource_id is not None:
        query["resource"] = resource_id
    if mode != CONFLICT_MODE_ACTIVE:
        query["show"] = mode
    return f"{reverse('schedule:conflicts')}?{urlencode(query)}"


def _parse_uuid(raw_value: str, *, message: str) -> UUID:
    try:
        return UUID(raw_value)
    except (TypeError, ValueError) as exc:
        raise Http404(message) from exc


@staff_member_required
def team_day(request):
    """One day of the whole salon: a column per master (salons phase 4)."""

    partners = tuple(visible_partners_for_user(request.user).order_by("name", "id"))
    selected_partner = _selected_partner(request=request, partners=partners)
    selected_date = _selected_calendar_date(request=request, partner=selected_partner)
    salon_day = (
        salon_day_for_partner(partner=selected_partner, day=selected_date)
        if selected_partner is not None
        else None
    )
    today = (
        timezone.localdate(timezone=get_zone(selected_partner.timezone))
        if selected_partner is not None
        else None
    )
    context = {
        **admin.site.each_context(request),
        "title": _("Salon day"),
        "partners": partners,
        "selected_partner": selected_partner,
        "selected_date": selected_date,
        "previous_date": selected_date - timedelta(days=1),
        "next_date": selected_date + timedelta(days=1),
        "today": today,
        "salon_day": salon_day,
    }
    return TemplateResponse(request, "schedule/team_day.html", context)
