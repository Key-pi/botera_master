"""What a team member may do: the permission catalog, scopes, and preset roles.

A role grants permissions; a scoped permission is granted for the member's own calendar
(``own``) or for every master (``all``). The owner of the partner always has everything.
Roles apply in the bot and the Mini App; the web admin stays the owner's (SALONS_PLAN.md).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _

SCOPE_OWN = "own"
SCOPE_ALL = "all"
SCOPES = (SCOPE_OWN, SCOPE_ALL)


@dataclass(frozen=True, slots=True)
class PermissionDefinition:
    code: str
    area: str
    label: object
    scoped: bool = True
    # Granting this permission grants these at the same scope (an action needs to see its target).
    implies: tuple[str, ...] = ()


AREA_LABELS = {
    "bookings": _("Bookings and requests"),
    "schedule": _("Working hours"),
    "clients": _("Clients and finance"),
    "salon": _("Salon"),
}

PERMISSIONS: tuple[PermissionDefinition, ...] = (
    PermissionDefinition("bookings.view", "bookings", _("See bookings and requests")),
    PermissionDefinition(
        "bookings.requests",
        "bookings",
        _("Confirm or decline requests and propose other times"),
        implies=("bookings.view",),
    ),
    PermissionDefinition(
        "bookings.manage",
        "bookings",
        _("Add, move and cancel bookings; mark visits and lateness"),
        implies=("bookings.view",),
    ),
    PermissionDefinition(
        "bookings.message",
        "bookings",
        _("Message clients about their bookings"),
        implies=("bookings.view",),
    ),
    PermissionDefinition("schedule.hours", "schedule", _("Working hours and blocked time")),
    PermissionDefinition("clients.view", "clients", _("Client cards")),
    PermissionDefinition("finance.penalties", "clients", _("Penalties")),
    PermissionDefinition("finance.reports", "clients", _("Income and reports")),
    PermissionDefinition("salon.services", "salon", _("Services and prices"), scoped=False),
    PermissionDefinition(
        "salon.masters", "salon", _("Masters and their services"), scoped=False
    ),
    PermissionDefinition("salon.broadcasts", "salon", _("Broadcasts"), scoped=False),
    PermissionDefinition(
        "salon.settings", "salon", _("Bot, booking and notification settings"), scoped=False
    ),
)

PERMISSION_BY_CODE = {permission.code: permission for permission in PERMISSIONS}

PRESET_ADMINISTRATOR = "administrator"
PRESET_MASTER = "master"

PRESET_ROLE_NAMES = {
    PRESET_ADMINISTRATOR: {"uk": "Адміністратор", "ru": "Администратор", "en": "Administrator"},
    PRESET_MASTER: {"uk": "Майстер", "ru": "Мастер", "en": "Master"},
}

PRESET_ROLE_PERMISSIONS = {
    # A front desk: every master's bookings, hours, clients and penalties; no salon settings.
    PRESET_ADMINISTRATOR: {
        "bookings.view": SCOPE_ALL,
        "bookings.requests": SCOPE_ALL,
        "bookings.manage": SCOPE_ALL,
        "bookings.message": SCOPE_ALL,
        "schedule.hours": SCOPE_ALL,
        "clients.view": SCOPE_ALL,
        "finance.penalties": SCOPE_ALL,
    },
    # A master: their own bookings, requests, hours, and the clients who book them
    # (user, 2026-12-11: "свои записи и заявки", "свои рабочие часы").
    PRESET_MASTER: {
        "bookings.view": SCOPE_OWN,
        "bookings.requests": SCOPE_OWN,
        "bookings.manage": SCOPE_OWN,
        "bookings.message": SCOPE_OWN,
        "schedule.hours": SCOPE_OWN,
        "clients.view": SCOPE_OWN,
    },
}

PRESET_ORDER = (PRESET_ADMINISTRATOR, PRESET_MASTER)


def normalize_grants(grants: dict) -> dict[str, str]:
    """Validate a role's grants and add what each permission implies.

    Unknown codes or scopes raise ``ValueError``; unscoped permissions are stored as ``all``;
    an implied permission keeps the wider of the two scopes.
    """

    cleaned: dict[str, str] = {}
    for code, scope in grants.items():
        definition = PERMISSION_BY_CODE.get(code)
        if definition is None:
            raise ValueError(f"Unknown permission: {code}")
        if not scope:
            continue
        if scope not in SCOPES:
            raise ValueError(f"Unknown scope for {code}: {scope}")
        cleaned[code] = scope if definition.scoped else SCOPE_ALL
    for code, scope in list(cleaned.items()):
        for implied in PERMISSION_BY_CODE[code].implies:
            current = cleaned.get(implied)
            cleaned[implied] = scope if current is None else _wider(current, scope)
    return {
        permission.code: cleaned[permission.code]
        for permission in PERMISSIONS
        if permission.code in cleaned
    }


def _wider(first: str, second: str) -> str:
    return SCOPE_ALL if SCOPE_ALL in (first, second) else SCOPE_OWN
