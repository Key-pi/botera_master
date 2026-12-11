"""Admin pages for the salon team: people, their roles, and Telegram invitations."""

from __future__ import annotations

from uuid import UUID

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.accounts.selectors import partner_is_read_only_for_user
from apps.partners.selectors import visible_partners_for_user

from .forms import RoleForm, TeamMemberForm
from .models import Role, TeamMember
from .selectors import (
    role_in_partners,
    roles_for_partner,
    team_member_in_partners,
    team_members_for_partner,
)
from .services import (
    add_team_member,
    create_role,
    create_team_invite,
    delete_role,
    disconnect_team_member_telegram,
    ensure_preset_roles,
    update_role,
    update_team_member,
)


@staff_member_required
def team(request):
    """The team: people with their role and calendar, and the salon's roles."""

    partners = tuple(visible_partners_for_user(request.user).order_by("name", "id"))
    partner = _selected_partner(request=request, partners=partners)
    form = None
    if partner is not None:
        ensure_preset_roles(partner=partner)
        form = TeamMemberForm(partner=partner)
        if request.method == "POST" and not _refuses_read_only_post(request, partner):
            form = TeamMemberForm(request.POST, partner=partner)
            if form.is_valid():
                try:
                    member = add_team_member(
                        actor=request.user,
                        partner=partner,
                        name=form.cleaned_data["name"],
                        role=form.cleaned_data["role"],
                        booking_resource=form.cleaned_data["booking_resource"],
                    )
                except ValidationError as exc:
                    _add_domain_errors(form, exc)
                else:
                    messages.success(request, _("Added. Send them the invitation link."))
                    return HttpResponseRedirect(_member_url(member))
    context = {
        **admin.site.each_context(request),
        "title": _("Team"),
        "partners": partners,
        "selected_partner": partner,
        "members": tuple(team_members_for_partner(partner)) if partner else (),
        "roles": tuple(roles_for_partner(partner)) if partner else (),
        "form": form,
    }
    return TemplateResponse(request, "team/team.html", context)


@staff_member_required
def member_detail(request, member_id: UUID):
    partners = tuple(visible_partners_for_user(request.user))
    member = team_member_in_partners(partners=partners, member_id=member_id)
    if member is None:
        raise Http404(_("Team member not found."))
    partner = member.partner
    form = TeamMemberForm(
        partner=partner,
        editing=True,
        initial={
            "name": member.name,
            "role": member.role,
            "booking_resource": member.booking_resource,
            "is_active": member.is_active,
        },
    )
    invite = None
    if request.method == "POST" and not _refuses_read_only_post(request, partner):
        action = request.POST.get("action", "")
        try:
            if action == "save":
                form = TeamMemberForm(request.POST, partner=partner, editing=True)
                if form.is_valid():
                    update_team_member(actor=request.user, member=member, **form.cleaned_data)
                    messages.success(request, _("Saved. The new rights apply at once."))
                    return HttpResponseRedirect(_member_url(member))
            elif action == "invite":
                invite = create_team_invite(actor=request.user, member=member)
                messages.success(
                    request,
                    _("Invitation link created. It works once, for 7 days."),
                )
            elif action == "disconnect":
                disconnect_team_member_telegram(actor=request.user, member=member)
                messages.success(request, _("Telegram disconnected."))
                return HttpResponseRedirect(_member_url(member))
            else:
                messages.error(request, _("Unknown action."))
        except ValidationError as exc:
            if action == "save":
                _add_domain_errors(form, exc)
            else:
                for error in _error_messages(exc):
                    messages.error(request, error)
        member.refresh_from_db()
    context = {
        **admin.site.each_context(request),
        "title": member.name,
        "selected_partner": partner,
        "member": member,
        "form": form,
        "invite": invite,
    }
    return TemplateResponse(request, "team/member.html", context)


@staff_member_required
def role_detail(request, role_id: UUID | None = None):
    partners = tuple(visible_partners_for_user(request.user).order_by("name", "id"))
    if role_id is None:
        role = None
        partner = _selected_partner(request=request, partners=partners)
        if partner is None:
            raise Http404(_("Partner not found."))
        form = RoleForm(grants={})
    else:
        role = role_in_partners(partners=partners, role_id=role_id)
        if role is None:
            raise Http404(_("Role not found."))
        partner = role.partner
        form = RoleForm(initial={"name": role.name}, grants=role.permissions)
    if request.method == "POST" and not _refuses_read_only_post(request, partner):
        action = request.POST.get("action", "save")
        try:
            if action == "delete" and role is not None:
                delete_role(actor=request.user, role=role)
                messages.success(request, _("Role deleted."))
                return HttpResponseRedirect(_team_url(partner))
            form = RoleForm(request.POST, grants={})
            if form.is_valid():
                if role is None:
                    role = create_role(
                        actor=request.user,
                        partner=partner,
                        name=form.cleaned_data["name"],
                        permissions=form.grants(),
                    )
                else:
                    role = update_role(
                        actor=request.user,
                        role=role,
                        name=form.cleaned_data["name"],
                        permissions=form.grants(),
                    )
                messages.success(request, _("Role saved. Its members' rights apply at once."))
                return HttpResponseRedirect(_role_url(role))
        except ValidationError as exc:
            _add_domain_errors(form, exc)
    context = {
        **admin.site.each_context(request),
        "title": role.name if role else _("New role"),
        "selected_partner": partner,
        "role": role,
        "form": form,
        "member_count": TeamMember.objects.filter(role=role).count() if role else 0,
    }
    return TemplateResponse(request, "team/role.html", context)


def _team_url(partner) -> str:
    return f"{reverse('team:team')}?partner={partner.pk}"


def _member_url(member: TeamMember) -> str:
    return reverse("team:member_detail", args=[member.id])


def _role_url(role: Role) -> str:
    return reverse("team:role_detail", args=[role.id])


def _selected_partner(*, request, partners):
    raw = request.GET.get("partner", "").strip()
    if not raw:
        return partners[0] if partners else None
    for partner in partners:
        if str(partner.pk) == raw:
            return partner
    raise Http404(_("Partner not found."))


def _refuses_read_only_post(request, partner) -> bool:
    if request.method != "POST" or not partner_is_read_only_for_user(request.user, partner):
        return False
    messages.error(
        request,
        _("This partner is suspended. Changes are disabled until the platform restores it."),
    )
    return True


def _error_messages(exc: ValidationError) -> list[str]:
    if hasattr(exc, "message_dict"):
        return [message for messages_ in exc.message_dict.values() for message in messages_]
    return list(exc.messages)


def _add_domain_errors(form, exc: ValidationError) -> None:
    if not hasattr(exc, "message_dict"):
        form.add_error(None, exc)
        return
    for field, errors in exc.message_dict.items():
        target = field if field in form.fields else None
        for error in errors:
            form.add_error(target, error)
