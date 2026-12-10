from __future__ import annotations

from django.contrib.auth.backends import ModelBackend

from apps.accounts.selectors import user_has_only_read_only_partners

READ_ONLY_BLOCKED_ACTIONS = ("add", "change", "delete")


class PartnerOwnerModelBackend(ModelBackend):
    """Model permissions that become view-only while an owner's partner is suspended.

    Django admin asks the auth backend for add/change/delete permissions before it
    shows forms and actions. Owners of a platform-suspended partner keep `view`
    permissions so they can still read their data; owner services refuse writes
    independently through `ensure_partner_access`.
    """

    def has_perm(self, user_obj, perm, obj=None):
        if _is_write_permission(perm) and user_has_only_read_only_partners(user_obj):
            return False
        return super().has_perm(user_obj, perm, obj=obj)


def _is_write_permission(perm: str) -> bool:
    codename = perm.split(".", 1)[-1]
    return codename.split("_", 1)[0] in READ_ONLY_BLOCKED_ACTIONS
