from __future__ import annotations

from apps.accounts.selectors import user_has_only_read_only_partners


def partner_access(request) -> dict[str, bool]:
    """Expose whether the signed-in owner's partner admin is read-only."""

    user = getattr(request, "user", None)
    if user is None:
        return {"partner_read_only": False}
    return {"partner_read_only": user_has_only_read_only_partners(user)}
