"""Team management: roles, members, and Telegram invitations (owner only, web admin)."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from apps.accounts.models import User
from apps.accounts.services import ensure_partner_access
from apps.audit.services import record_audit_event
from apps.bot.models import BotInstance, PartnerTelegramContact
from apps.clients.models import TelegramIdentity
from apps.partners.models import Partner
from apps.schedule.models import BookingResource

from .models import Role, TeamMember
from .permissions import (
    PRESET_ORDER,
    PRESET_ROLE_NAMES,
    PRESET_ROLE_PERMISSIONS,
    normalize_grants,
)

TEAM_INVITE_PREFIX = "team"
TEAM_INVITE_TTL = timedelta(days=7)
TEAM_INVITE_SIGNATURE_LENGTH = 16
MAX_ROLE_NAME_LENGTH = 64
MAX_MEMBER_NAME_LENGTH = 120


@dataclass(frozen=True, slots=True)
class TeamInvite:
    url: str
    start_payload: str
    expires_at: datetime


# Roles


def ensure_preset_roles(*, partner: Partner) -> tuple[Role, ...]:
    """Create the Administrator and Master roles a partner starts with (idempotent)."""

    language = partner.default_language or "uk"
    roles = []
    for order, preset in enumerate(PRESET_ORDER, start=1):
        role = Role.objects.filter(partner=partner, preset=preset).first()
        if role is None:
            names = PRESET_ROLE_NAMES[preset]
            name = names.get(language) or names["uk"]
            if Role.objects.filter(partner=partner, name=name).exists():
                name = f"{name} ({preset})"
            try:
                with transaction.atomic():
                    role = Role.objects.create(
                        partner=partner,
                        name=name,
                        preset=preset,
                        permissions=PRESET_ROLE_PERMISSIONS[preset],
                        sort_order=order,
                    )
            except IntegrityError:
                role = Role.objects.get(partner=partner, preset=preset)
        roles.append(role)
    return tuple(roles)


def create_role(*, actor: User, partner: Partner, name: str, permissions: dict) -> Role:
    ensure_partner_access(actor, partner)
    cleaned_name = _clean_role_name(partner=partner, name=name)
    grants = _clean_grants(permissions)
    with transaction.atomic():
        role = Role.objects.create(
            partner=partner,
            name=cleaned_name,
            permissions=grants,
            sort_order=Role.objects.filter(partner=partner).count() + 1,
        )
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="team.role_created",
            target=role,
            message="Team role created.",
            payload={"name": role.name, "permissions": grants},
        )
    return role


def update_role(*, actor: User, role: Role, name: str, permissions: dict) -> Role:
    ensure_partner_access(actor, role.partner)
    cleaned_name = _clean_role_name(partner=role.partner, name=name, exclude=role)
    grants = _clean_grants(permissions)
    with transaction.atomic():
        role = Role.objects.select_for_update().get(pk=role.pk)
        previous = {"name": role.name, "permissions": role.permissions}
        role.name = cleaned_name
        role.permissions = grants
        role.save(update_fields=["name", "permissions", "updated_at"])
        record_audit_event(
            partner=role.partner,
            actor=actor,
            event_type="team.role_updated",
            target=role,
            message="Team role updated.",
            payload={"before": previous, "after": {"name": role.name, "permissions": grants}},
        )
    return role


def delete_role(*, actor: User, role: Role) -> None:
    ensure_partner_access(actor, role.partner)
    if role.preset:
        raise ValidationError({"role": "The roles every salon starts with cannot be deleted."})
    if TeamMember.objects.filter(role=role).exists():
        raise ValidationError({"role": "Give its members another role first."})
    with transaction.atomic():
        record_audit_event(
            partner=role.partner,
            actor=actor,
            event_type="team.role_deleted",
            target=role,
            message="Team role deleted.",
            payload={"name": role.name},
        )
        role.delete()


def _clean_role_name(*, partner: Partner, name: str, exclude: Role | None = None) -> str:
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > MAX_ROLE_NAME_LENGTH:
        raise ValidationError({"name": "A role needs a name of up to 64 characters."})
    # Compared in Python: SQLite's case-insensitive match is ASCII-only, and names are Cyrillic.
    others = Role.objects.filter(partner=partner)
    if exclude is not None:
        others = others.exclude(pk=exclude.pk)
    if any(name.casefold() == cleaned.casefold() for name in others.values_list("name", flat=True)):
        raise ValidationError({"name": "Another role already has this name."})
    return cleaned


def _clean_grants(permissions: dict) -> dict[str, str]:
    try:
        return normalize_grants(permissions or {})
    except ValueError as exc:
        raise ValidationError({"permissions": str(exc)}) from exc


# Members


def add_team_member(
    *,
    actor: User,
    partner: Partner,
    name: str,
    role: Role,
    booking_resource: BookingResource | None = None,
) -> TeamMember:
    """Add a person to the team; they join in Telegram through an invitation link."""

    ensure_partner_access(actor, partner)
    cleaned_name = _clean_member_name(name)
    _check_role(partner=partner, role=role)
    _check_calendar(partner=partner, booking_resource=booking_resource)
    with transaction.atomic():
        user = User(
            username=f"team-{uuid4().hex[:20]}",
            first_name=cleaned_name[:150],
            is_staff=False,
            is_active=True,
        )
        user.set_unusable_password()
        user.save()
        member = TeamMember.objects.create(
            partner=partner,
            name=cleaned_name,
            role=role,
            booking_resource=booking_resource,
            user=user,
        )
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="team.member_added",
            target=member,
            message="Team member added.",
            payload=_member_payload(member),
        )
    return member


def update_team_member(
    *,
    actor: User,
    member: TeamMember,
    name: str,
    role: Role,
    booking_resource: BookingResource | None,
    is_active: bool,
) -> TeamMember:
    """Rename, give another role or calendar, or switch a member off (takes effect at once)."""

    partner = member.partner
    ensure_partner_access(actor, partner)
    cleaned_name = _clean_member_name(name)
    _check_role(partner=partner, role=role)
    _check_calendar(partner=partner, booking_resource=booking_resource, exclude=member)
    with transaction.atomic():
        member = TeamMember.objects.select_for_update().get(pk=member.pk)
        before = _member_payload(member)
        member.name = cleaned_name
        member.role = role
        member.booking_resource = booking_resource
        member.is_active = is_active
        fields = ["name", "role", "booking_resource", "is_active", "updated_at"]
        if not is_active:
            # A switched-off member cannot rejoin with an old invitation.
            member.invite_nonce_fingerprint = ""
            member.invite_expires_at = None
            fields += ["invite_nonce_fingerprint", "invite_expires_at"]
        member.save(update_fields=fields)
        if member.user.first_name != cleaned_name[:150]:
            member.user.first_name = cleaned_name[:150]
            member.user.save(update_fields=["first_name"])
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="team.member_updated",
            target=member,
            message="Team member updated.",
            payload={"before": before, "after": _member_payload(member)},
        )
    return member


def disconnect_team_member_telegram(*, actor: User, member: TeamMember) -> TeamMember:
    """Unlink the member's Telegram account (a lost phone); a new invitation links it again."""

    ensure_partner_access(actor, member.partner)
    with transaction.atomic():
        member = TeamMember.objects.select_for_update().get(pk=member.pk)
        member.telegram_identity = None
        member.linked_at = None
        member.save(update_fields=["telegram_identity", "linked_at", "updated_at"])
        record_audit_event(
            partner=member.partner,
            actor=actor,
            event_type="team.member_telegram_disconnected",
            target=member,
            message="Team member's Telegram disconnected.",
        )
    return member


def _clean_member_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > MAX_MEMBER_NAME_LENGTH:
        raise ValidationError({"name": "A team member needs a name of up to 120 characters."})
    return cleaned


def _check_role(*, partner: Partner, role: Role) -> None:
    if role is None or role.partner_id != partner.id:
        raise ValidationError({"role": "Choose one of this salon's roles."})


def _check_calendar(
    *,
    partner: Partner,
    booking_resource: BookingResource | None,
    exclude: TeamMember | None = None,
) -> None:
    if booking_resource is None:
        return
    if booking_resource.partner_id != partner.id:
        raise ValidationError({"booking_resource": "Choose one of this salon's masters."})
    taken = TeamMember.objects.filter(booking_resource=booking_resource, is_active=True)
    if exclude is not None:
        taken = taken.exclude(pk=exclude.pk)
    if taken.exists():
        raise ValidationError(
            {"booking_resource": "This master's calendar already belongs to a team member."}
        )


def _member_payload(member: TeamMember) -> dict:
    return {
        "name": member.name,
        "role": member.role.name,
        "booking_resource_id": str(member.booking_resource_id or ""),
        "is_active": member.is_active,
    }


# Invitations


def create_team_invite(*, actor: User, member: TeamMember, now=None) -> TeamInvite:
    """A signed bot link; opening it links the member's Telegram. A new link replaces the old."""

    partner = member.partner
    ensure_partner_access(actor, partner)
    member = TeamMember.objects.get(pk=member.pk)
    if not member.is_active:
        raise ValidationError({"member": "Switch the member on before inviting them."})
    bot_instance = BotInstance.objects.filter(partner=partner).first()
    if bot_instance is None or not bot_instance.telegram_username:
        raise ValidationError({"bot": "Connect and check the bot before inviting the team."})
    current_time = now or timezone.now()
    nonce = secrets.token_urlsafe(16)
    start_payload = f"{TEAM_INVITE_PREFIX}_{nonce}_{_invite_signature(nonce)}"
    expires_at = current_time + TEAM_INVITE_TTL
    with transaction.atomic():
        TeamMember.objects.filter(pk=member.pk).update(
            invite_nonce_fingerprint=_invite_fingerprint(nonce),
            invite_expires_at=expires_at,
            updated_at=current_time,
        )
        record_audit_event(
            partner=partner,
            actor=actor,
            event_type="team.invite_created",
            target=member,
            message="Team invitation link created.",
            payload={"expires_at": expires_at.isoformat()},
        )
    username = bot_instance.telegram_username.lstrip("@")
    return TeamInvite(
        url=f"https://t.me/{username}?start={start_payload}",
        start_payload=start_payload,
        expires_at=expires_at,
    )


def accept_team_invite(
    *,
    partner: Partner,
    start_payload: str,
    telegram_identity: TelegramIdentity,
    now=None,
) -> TeamMember:
    """Link the Telegram account that opened the invitation; the link works once."""

    current_time = now or timezone.now()
    nonce = _nonce_from_invite_payload(start_payload)
    with transaction.atomic():
        member = (
            TeamMember.objects.select_for_update()
            .select_related("role", "partner")
            .filter(
                partner=partner,
                invite_nonce_fingerprint=_invite_fingerprint(nonce),
                is_active=True,
            )
            .first()
        )
        if member is None:
            raise ValidationError({"start_payload": "Team invitation was not found."})
        if member.invite_expires_at is None or member.invite_expires_at <= current_time:
            raise ValidationError({"start_payload": "This team invitation has expired."})
        if PartnerTelegramContact.objects.filter(
            partner=partner, telegram_identity=telegram_identity, is_active=True
        ).exists():
            raise ValidationError(
                {"start_payload": "This Telegram account already runs the salon as its owner."}
            )
        other = (
            TeamMember.objects.filter(partner=partner, telegram_identity=telegram_identity)
            .exclude(pk=member.pk)
            .first()
        )
        if other is not None:
            if other.is_active:
                raise ValidationError(
                    {"start_payload": "This Telegram account already belongs to the team."}
                )
            other.telegram_identity = None
            other.linked_at = None
            other.save(update_fields=["telegram_identity", "linked_at", "updated_at"])
        member.telegram_identity = telegram_identity
        member.linked_at = current_time
        member.invite_nonce_fingerprint = ""
        member.invite_expires_at = None
        member.save(
            update_fields=[
                "telegram_identity",
                "linked_at",
                "invite_nonce_fingerprint",
                "invite_expires_at",
                "updated_at",
            ]
        )
        record_audit_event(
            partner=partner,
            actor=member.user,
            event_type="team.member_joined",
            target=member,
            message="Team member linked their Telegram.",
        )
    return member


def _nonce_from_invite_payload(start_payload: str) -> str:
    prefix = f"{TEAM_INVITE_PREFIX}_"
    if not start_payload.startswith(prefix):
        raise ValidationError({"start_payload": "Unsupported Telegram start payload."})
    try:
        nonce, signature = start_payload[len(prefix) :].rsplit("_", 1)
    except ValueError as exc:
        raise ValidationError({"start_payload": "Malformed team invitation."}) from exc
    if not nonce or not constant_time_compare(signature, _invite_signature(nonce)):
        raise ValidationError({"start_payload": "Invalid team invitation signature."})
    return nonce


def _invite_signature(nonce: str) -> str:
    return salted_hmac("team.invite.signature", nonce).hexdigest()[:TEAM_INVITE_SIGNATURE_LENGTH]


def _invite_fingerprint(nonce: str) -> str:
    return salted_hmac("team.invite.fingerprint", nonce).hexdigest()
