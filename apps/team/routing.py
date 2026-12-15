"""Who in the salon team gets a master notification (salons phase 3, part 4).

The owner keeps every master notification, as before. A team member gets a copy when their
role covers the booking for the right below (own calendar or every master), they joined in
Telegram, and they are active. Reminders before a booking go to the booking's own master only;
the owner gets them for calendars without a joined master. Copies are checked again at
delivery, so a role changed in between is respected. A client's message goes to the owner (the
message itself) and to every member who may write to that client (a copy).
"""

from __future__ import annotations

from apps.notifications.models import ScheduledNotification

from .models import TeamMember
from .permissions import SCOPE_ALL, SCOPE_OWN

Type = ScheduledNotification.Type

TEAM_COPY_RIGHTS = {
    Type.MASTER_BOOKING_REQUEST: "bookings.requests",
    Type.STALE_REQUESTED: "bookings.requests",
    Type.MASTER_CLIENT_BOOKED_APPOINTMENT: "bookings.view",
    Type.MASTER_CLIENT_CANCELLED_APPOINTMENT: "bookings.view",
    Type.MASTER_CLIENT_REQUESTED_RESCHEDULE: "bookings.manage",
    Type.MASTER_CLIENT_ACCEPTED_PROPOSAL: "bookings.view",
    Type.MASTER_CLIENT_DECLINED_PROPOSAL: "bookings.view",
    Type.MASTER_APPOINTMENT_PROPOSAL_EXPIRED: "bookings.view",
    Type.FAILED_DELIVERY_TO_MASTER: "bookings.message",
    Type.MASTER_PENALTY_CREATED: "finance.penalties",
    Type.MASTER_PENALTY_PAID: "finance.penalties",
    Type.MASTER_PENALTY_WAIVED: "finance.penalties",
    Type.MASTER_MORNING_DIGEST: "bookings.view",
    Type.MASTER_APPOINTMENT_REMINDER: "bookings.view",
    Type.MASTER_APPOINTMENT_ASSIGNED: "bookings.view",
    Type.MASTER_CLIENT_MESSAGE: "bookings.message",
}

# Only the booking's own master gets these; the owner gets reminders for calendars without one
# and never a handover (whoever moved the booking already knows).
OWN_MASTER_ONLY = frozenset({Type.MASTER_APPOINTMENT_REMINDER, Type.MASTER_APPOINTMENT_ASSIGNED})


def member_can(member: TeamMember, code: str, booking_resource_id=None) -> bool:
    """A member's grant for ``code``; ``own`` covers their calendar (any, without a target)."""

    if not member.is_active:
        return False
    scope = (member.role.permissions or {}).get(code)
    if scope == SCOPE_ALL:
        return True
    if scope != SCOPE_OWN or member.booking_resource_id is None:
        return False
    return booking_resource_id is None or booking_resource_id == member.booking_resource_id


def _grant(member: TeamMember, code: str):
    return (member.role.permissions or {}).get(code)


def joined_members(partner):
    return (
        TeamMember.objects.select_related("role", "telegram_identity", "user")
        .filter(
            partner=partner,
            is_active=True,
            user__is_active=True,
            telegram_identity__isnull=False,
        )
        .order_by("name")
    )


def booking_resource_id_for(notification_type: str, *, appointment=None, penalty=None):
    if appointment is not None:
        return appointment.booking_resource_id
    if penalty is not None and getattr(penalty, "source_appointment_id", None):
        return penalty.source_appointment.booking_resource_id
    return None


def team_recipients(*, partner, notification_type: str, appointment=None, penalty=None):
    """Members who get a copy of this notification (never the owner; see the module text)."""

    code = TEAM_COPY_RIGHTS.get(notification_type)
    if code is None:
        return []
    resource_id = booking_resource_id_for(
        notification_type, appointment=appointment, penalty=penalty
    )
    members = list(joined_members(partner))
    if notification_type in OWN_MASTER_ONLY:
        return [
            member
            for member in members
            if resource_id is not None
            and member.booking_resource_id == resource_id
            and member_can(member, code, resource_id)
        ]
    if notification_type == Type.MASTER_MORNING_DIGEST:
        return [member for member in members if member_can(member, code)]
    if resource_id is None:
        # Not about one booking: only people whose role covers every master.
        return [member for member in members if _grant(member, code) == SCOPE_ALL]
    return [member for member in members if member_can(member, code, resource_id)]


def member_covers_client(member: TeamMember, code: str, client_profile) -> bool:
    """``all``, or ``own`` and the client has a booking on the member's calendar."""

    from apps.appointments.models import Appointment

    if not member.is_active:
        return False
    scope = _grant(member, code)
    if scope == SCOPE_ALL:
        return True
    if scope != SCOPE_OWN or member.booking_resource_id is None:
        return False
    return Appointment.objects.filter(
        client_profile=client_profile, booking_resource_id=member.booking_resource_id
    ).exists()


def message_recipients(*, partner, client_profile) -> list[TeamMember]:
    """Members who get a client's message: those who may write to this client."""

    code = TEAM_COPY_RIGHTS[Type.MASTER_CLIENT_MESSAGE]
    return [
        member
        for member in joined_members(partner)
        if member_covers_client(member, code, client_profile)
    ]


def owner_gets(*, partner, notification_type: str, appointment=None) -> bool:
    """The owner gets every master notification except reminders of a joined master's bookings."""

    if notification_type == Type.MASTER_APPOINTMENT_ASSIGNED:
        return False
    if notification_type != Type.MASTER_APPOINTMENT_REMINDER or appointment is None:
        return True
    return not team_recipients(
        partner=partner, notification_type=notification_type, appointment=appointment
    )


def member_still_receives(notification: ScheduledNotification) -> bool:
    """Re-check a team copy at delivery: the member and their role may have changed."""

    member = notification.team_member
    if member is None:
        return False
    if not member.is_active or member.telegram_identity_id is None or not member.user.is_active:
        return False
    code = TEAM_COPY_RIGHTS.get(notification.type)
    if code is None:
        return False
    if notification.type == Type.MASTER_CLIENT_MESSAGE:
        return notification.client_profile is not None and member_covers_client(
            member, code, notification.client_profile
        )
    resource_id = booking_resource_id_for(
        notification.type, appointment=notification.appointment, penalty=notification.penalty
    )
    if notification.type == Type.MASTER_MORNING_DIGEST:
        return member_can(member, code)
    if notification.type in OWN_MASTER_ONLY:
        return resource_id is not None and member.booking_resource_id == resource_id
    if resource_id is None:
        return _grant(member, code) == SCOPE_ALL
    return member_can(member, code, resource_id)
