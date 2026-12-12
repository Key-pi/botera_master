"""Salon team: roles with rights, members, and Telegram invitations (SALONS_PLAN.md, phase 3)."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.bot.services import handle_start_command
from apps.partners.models import Partner
from apps.schedule.services import create_master
from apps.team.access import ensure_team_permission, team_access_for_user
from apps.team.models import Role, TeamMember
from apps.team.permissions import normalize_grants
from apps.team.services import (
    accept_team_invite,
    add_team_member,
    create_role,
    create_team_invite,
    delete_role,
    disconnect_team_member_telegram,
    ensure_preset_roles,
    update_role,
    update_team_member,
)
from tests.app_api_support import _partner, token_keys  # noqa: F401


@pytest.fixture
def salon():
    context = _partner("Team Salon", bot_id=780001)
    context["administrator"], context["master_role"] = ensure_preset_roles(
        partner=context["partner"]
    )
    context["anna_calendar"] = create_master(
        actor=context["owner"], partner=context["partner"], name="Anna"
    )
    return context


def _member(salon, name="Anna", role=None, calendar="anna"):
    booking_resource = salon["anna_calendar"] if calendar == "anna" else calendar
    return add_team_member(
        actor=salon["owner"],
        partner=salon["partner"],
        name=name,
        role=role or salon["master_role"],
        booking_resource=booking_resource,
    )


def _join(salon, member, telegram_user_id=880001, now=None):
    invite = create_team_invite(actor=salon["owner"], member=member, now=now)
    return handle_start_command(
        partner=salon["partner"],
        telegram_user_id=telegram_user_id,
        first_name="Anna",
        start_payload=invite.start_payload,
    )


@pytest.mark.django_db
def test_every_salon_starts_with_an_administrator_and_a_master_role(salon):
    administrator, master = salon["administrator"], salon["master_role"]
    assert (administrator.name, master.name) == ("Адміністратор", "Майстер")
    assert administrator.permissions["bookings.manage"] == "all"
    assert "salon.settings" not in administrator.permissions
    assert master.permissions == {
        "bookings.view": "own",
        "bookings.requests": "own",
        "bookings.manage": "own",
        "bookings.message": "own",
        "schedule.hours": "own",
        "clients.view": "own",
    }
    assert ensure_preset_roles(partner=salon["partner"]) == (administrator, master)
    assert Role.objects.filter(partner=salon["partner"]).count() == 2


def test_grants_add_what_an_action_needs_and_refuse_unknown_rights():
    assert normalize_grants({"bookings.manage": "own", "salon.services": "own"}) == {
        "bookings.view": "own",
        "bookings.manage": "own",
        "salon.services": "all",  # not scoped: a salon right is all or nothing
    }
    assert normalize_grants({"bookings.view": "own", "bookings.requests": "all"}) == {
        "bookings.view": "all",
        "bookings.requests": "all",
    }
    assert normalize_grants({"bookings.view": ""}) == {}
    for bad in ({"bookings.delete": "all"}, {"bookings.view": "some"}):
        with pytest.raises(ValueError):
            normalize_grants(bad)


@pytest.mark.django_db
def test_a_master_acts_on_their_own_calendar_and_an_administrator_on_all(salon):
    anna = _member(salon)
    front = _member(salon, name="Desk", role=salon["administrator"], calendar=None)
    first = salon["resource"]
    calendar = salon["anna_calendar"]

    owner = team_access_for_user(salon["owner"], salon["partner"])
    assert owner.is_owner and owner.can("salon.settings")
    assert owner.resource_ids("bookings.view") is None

    access = team_access_for_user(anna.user, salon["partner"])
    assert access.can("bookings.manage", booking_resource=calendar)
    assert not access.can("bookings.manage", booking_resource=first)
    assert access.resource_ids("bookings.view") == frozenset({calendar.id})
    assert not access.can("finance.reports")
    assert access.resource_ids("finance.reports") == frozenset()
    with pytest.raises(PermissionDenied):
        ensure_team_permission(
            anna.user, salon["partner"], "schedule.hours", booking_resource=first
        )

    desk = team_access_for_user(front.user, salon["partner"])
    assert desk.can("bookings.requests", booking_resource=first)
    assert desk.resource_ids("bookings.view") is None
    assert not desk.can("salon.services")

    # Without an own calendar, "own" rights give nothing.
    loose = _member(salon, name="Loose", calendar=None)
    assert team_access_for_user(loose.user, salon["partner"]).scope("bookings.view") is None

    # Another salon's people have no access here.
    other = _partner("Other Team Salon", bot_id=780002)
    assert team_access_for_user(anna.user, other["partner"]) is None


@pytest.mark.django_db
def test_changing_a_role_or_switching_a_member_off_applies_at_once(salon):
    anna = _member(salon)
    update_role(
        actor=salon["owner"],
        role=salon["master_role"],
        name="Майстер",
        permissions={"bookings.view": "own"},
    )
    access = team_access_for_user(anna.user, salon["partner"])
    assert access.can("bookings.view") and not access.can("bookings.manage")

    update_team_member(
        actor=salon["owner"],
        member=anna,
        name="Anna",
        role=salon["master_role"],
        booking_resource=salon["anna_calendar"],
        is_active=False,
    )
    assert team_access_for_user(anna.user, salon["partner"]) is None
    assert AuditEvent.objects.filter(
        partner=salon["partner"], event_type="team.role_updated"
    ).exists()


@pytest.mark.django_db
def test_a_suspended_salon_lets_members_look_but_not_change(salon):
    anna = _member(salon)
    Partner.objects.filter(pk=salon["partner"].pk).update(status=Partner.Status.SUSPENDED)
    salon["partner"].refresh_from_db()
    access = team_access_for_user(anna.user, salon["partner"])
    assert access.can("bookings.view")
    with pytest.raises(PermissionDenied):
        ensure_team_permission(
            anna.user, salon["partner"], "bookings.manage", booking_resource=salon["anna_calendar"]
        )


@pytest.mark.django_db
def test_a_member_is_a_platform_user_without_admin_access(client, salon):
    anna = _member(salon)
    user = anna.user
    assert (user.is_staff, user.is_superuser, user.has_usable_password()) == (False, False, False)
    client.force_login(user)
    assert client.get(reverse("team:team")).status_code == 302  # to the admin login
    assert client.get(reverse("schedule:masters")).status_code == 302


@pytest.mark.django_db
def test_team_rules_for_calendars_roles_and_partners(salon):
    _member(salon)
    with pytest.raises(ValidationError):
        _member(salon, name="Second Anna")  # one person per calendar
    other = _partner("Third Team Salon", bot_id=780003)
    (other_admin, _other_master) = ensure_preset_roles(partner=other["partner"])
    with pytest.raises(ValidationError):
        _member(salon, name="Wrong role", role=other_admin, calendar=None)
    with pytest.raises(ValidationError):
        _member(salon, name="Wrong calendar", calendar=other["resource"])
    with pytest.raises(PermissionDenied):
        add_team_member(
            actor=other["owner"],
            partner=salon["partner"],
            name="Intruder",
            role=salon["master_role"],
        )
    for name in ("", "   ", "x" * 121):
        with pytest.raises(ValidationError):
            _member(salon, name=name, calendar=None)

    # Roles: unique names; presets stay; a role in use cannot go.
    with pytest.raises(ValidationError):
        create_role(actor=salon["owner"], partner=salon["partner"], name="майстер", permissions={})
    senior = create_role(
        actor=salon["owner"],
        partner=salon["partner"],
        name="Senior master",
        permissions={"bookings.manage": "all", "salon.services": "all"},
    )
    assert senior.permissions["bookings.view"] == "all"
    with pytest.raises(ValidationError):
        delete_role(actor=salon["owner"], role=salon["master_role"])
    _member(salon, name="Senior", role=senior, calendar=None)
    with pytest.raises(ValidationError):
        delete_role(actor=salon["owner"], role=senior)


@pytest.mark.django_db
def test_an_invitation_links_telegram_once(salon):
    anna = _member(salon)
    result = _join(salon, anna)
    anna.refresh_from_db()
    assert result.team_member_id == str(anna.id)
    assert "Майстер" in result.text and "Team Salon" in result.text
    assert anna.telegram_identity.telegram_user_id == 880001
    assert anna.linked_at is not None and anna.invite_nonce_fingerprint == ""
    assert not result.client_profile_id  # a member is not made a client by the invitation

    # The same link a second time is refused, with a clear message and no client created.
    invite = create_team_invite(actor=salon["owner"], member=anna)
    first = handle_start_command(
        partner=salon["partner"], telegram_user_id=880001, start_payload=invite.start_payload
    )
    assert first.team_member_id
    again = handle_start_command(
        partner=salon["partner"], telegram_user_id=880002, start_payload=invite.start_payload
    )
    assert again.team_invite_failed and "недійсне" in again.text

    disconnect_team_member_telegram(actor=salon["owner"], member=anna)
    anna.refresh_from_db()
    assert anna.telegram_identity is None


@pytest.mark.django_db
def test_invitations_expire_are_replaced_and_end_with_the_member(salon):
    anna = _member(salon)
    now = timezone.now()
    old = create_team_invite(actor=salon["owner"], member=anna, now=now - timedelta(days=8))
    result = handle_start_command(
        partner=salon["partner"], telegram_user_id=880003, start_payload=old.start_payload
    )
    assert result.team_invite_failed  # expired after 7 days

    replaced = create_team_invite(actor=salon["owner"], member=anna)
    create_team_invite(actor=salon["owner"], member=anna)
    assert handle_start_command(
        partner=salon["partner"], telegram_user_id=880003, start_payload=replaced.start_payload
    ).team_invite_failed

    current = create_team_invite(actor=salon["owner"], member=anna)
    update_team_member(
        actor=salon["owner"],
        member=anna,
        name="Anna",
        role=salon["master_role"],
        booking_resource=None,
        is_active=False,
    )
    assert handle_start_command(
        partner=salon["partner"], telegram_user_id=880003, start_payload=current.start_payload
    ).team_invite_failed
    with pytest.raises(ValidationError):
        create_team_invite(actor=salon["owner"], member=anna)

    for payload in ("team_x", "team_abc_0000000000000000", "team_"):
        with pytest.raises(ValidationError):
            accept_team_invite(
                partner=salon["partner"], start_payload=payload, telegram_identity=None
            )


@pytest.mark.django_db
def test_the_owner_cannot_join_as_a_member_and_one_telegram_is_one_member(salon):
    from apps.bot.services import bind_master_contact_from_start_payload, create_master_contact_link
    from apps.clients.services import upsert_telegram_identity

    identity = upsert_telegram_identity(telegram_user_id=880010, first_name="Owner")
    link = create_master_contact_link(actor=salon["owner"], partner=salon["partner"])
    bind_master_contact_from_start_payload(
        partner=salon["partner"], start_payload=link.start_payload, telegram_identity=identity
    )
    anna = _member(salon)
    assert _join(salon, anna, telegram_user_id=880010).team_invite_failed

    _join(salon, anna, telegram_user_id=880011)
    desk = _member(salon, name="Desk", role=salon["administrator"], calendar=None)
    assert _join(salon, desk, telegram_user_id=880011).team_invite_failed


@pytest.mark.django_db
def test_owner_builds_the_team_in_admin(client, salon):
    client.force_login(salon["owner"])
    team_url = f"{reverse('team:team')}?partner={salon['partner'].id}"
    page = client.get(team_url)
    assert page.status_code == 200
    assert "Адміністратор" in page.content.decode()

    added = client.post(
        team_url,
        {
            "name": "Anna",
            "role": str(salon["master_role"].id),
            "booking_resource": str(salon["anna_calendar"].id),
        },
    )
    anna = TeamMember.objects.get(partner=salon["partner"], name="Anna")
    assert added["Location"] == reverse("team:member_detail", args=[anna.id])
    detail = client.post(added["Location"], {"action": "invite"})
    assert detail.status_code == 200
    assert "https://t.me/bot780001?start=team_" in detail.content.decode()

    new_role = client.post(
        f"{reverse('team:role_new')}?partner={salon['partner'].id}",
        {"name": "Senior", "perm_bookings_manage": "all", "perm_salon_services": "on"},
    )
    senior = Role.objects.get(partner=salon["partner"], name="Senior")
    assert new_role["Location"] == reverse("team:role_detail", args=[senior.id])
    assert senior.permissions == {
        "bookings.view": "all",
        "bookings.manage": "all",
        "salon.services": "all",
    }
    role_page = client.get(new_role["Location"]).content.decode()
    assert "Senior" in role_page

    # The master page shows who works on that calendar.
    master_page = client.get(reverse("schedule:master_detail", args=[salon["anna_calendar"].id]))
    assert "Anna" in master_page.content.decode() and "Майстер" in master_page.content.decode()


@pytest.mark.django_db
def test_another_partners_owner_cannot_see_or_change_the_team(client, salon):
    anna = _member(salon)
    other = _partner("Fourth Team Salon", bot_id=780004)
    client.force_login(other["owner"])
    assert client.get(reverse("team:member_detail", args=[anna.id])).status_code == 404
    assert client.post(
        reverse("team:role_detail", args=[salon["master_role"].id]),
        {"name": "Hacked", "perm_salon_settings": "on"},
    ).status_code == 404
    salon["master_role"].refresh_from_db()
    assert salon["master_role"].name == "Майстер"
