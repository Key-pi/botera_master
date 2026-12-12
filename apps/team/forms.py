from __future__ import annotations

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.schedule.models import BookingResource

from .models import Role
from .permissions import PERMISSIONS, SCOPE_ALL, SCOPE_OWN

SCOPE_CHOICES = (
    ("", _("No access")),
    (SCOPE_OWN, _("Own calendar")),
    (SCOPE_ALL, _("Every master")),
)


class RoleForm(forms.Form):
    """A role's name and one field per permission (scoped: no/own/all; else a checkbox)."""

    name = forms.CharField(label=_("Name"), max_length=64)

    def __init__(self, *args, grants: dict | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        grants = grants or {}
        for permission in PERMISSIONS:
            field_name = _field_name(permission.code)
            if permission.scoped:
                self.fields[field_name] = forms.ChoiceField(
                    label=permission.label,
                    choices=SCOPE_CHOICES,
                    required=False,
                    initial=grants.get(permission.code, ""),
                    widget=forms.RadioSelect,
                )
            else:
                self.fields[field_name] = forms.BooleanField(
                    label=permission.label,
                    required=False,
                    initial=bool(grants.get(permission.code)),
                )

    def grants(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for permission in PERMISSIONS:
            value = self.cleaned_data.get(_field_name(permission.code))
            if permission.scoped and value:
                result[permission.code] = value
            elif not permission.scoped and value:
                result[permission.code] = SCOPE_ALL
        return result

    def permission_rows(self):
        """(area, [bound fields]) for the template, in catalog order."""

        from .permissions import AREA_LABELS

        rows: dict[str, list] = {}
        for permission in PERMISSIONS:
            rows.setdefault(permission.area, []).append(
                (permission, self[_field_name(permission.code)])
            )
        return [(AREA_LABELS[area], fields) for area, fields in rows.items()]


class TeamMemberForm(forms.Form):
    name = forms.CharField(label=_("Name"), max_length=120)
    role = forms.ModelChoiceField(label=_("Role"), queryset=Role.objects.none())
    booking_resource = forms.ModelChoiceField(
        label=_("Own calendar"),
        queryset=BookingResource.objects.none(),
        required=False,
        empty_label=_("No own calendar (for example, a front desk)"),
        help_text=_("A master's calendar: their bookings, requests and hours."),
    )
    is_active = forms.BooleanField(label=_("Works in the team"), required=False, initial=True)

    def __init__(self, *args, partner, editing: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].queryset = Role.objects.filter(partner=partner).order_by(
            "sort_order", "name"
        )
        self.fields["booking_resource"].queryset = BookingResource.objects.filter(
            partner=partner, is_active=True
        ).order_by("sort_order", "name")
        if not editing:
            del self.fields["is_active"]


def _field_name(code: str) -> str:
    return "perm_" + code.replace(".", "_")
