"""The owner's Salon tab in the Mini App: masters, their services, the catalog."""

import pytest

from apps.audit.models import AuditEvent
from apps.bot.services import (
    bind_master_contact_from_start_payload,
    create_master_contact_link,
    handle_start_command,
)
from apps.catalog.models import Service
from apps.catalog.services import create_service
from apps.clients.services import upsert_telegram_identity
from apps.schedule.models import MasterService
from apps.schedule.services import create_master
from apps.team.models import TeamMember
from apps.team.services import (
    add_team_member,
    create_role,
    create_team_invite,
    ensure_preset_roles,
)
from tests.app_api_support import Api, _login, _partner, token_keys  # noqa: F401

OWNER_TG, ADMIN_TG, MASTER_TG, RECEPTION_TG = 895000, 895001, 895002, 895003


def _join(context, *, name, role, telegram_id, booking_resource=None):
    member = add_team_member(
        actor=context["owner"],
        partner=context["partner"],
        name=name,
        role=role,
        booking_resource=booking_resource,
    )
    invite = create_team_invite(actor=context["owner"], member=member)
    handle_start_command(
        partner=context["partner"], telegram_user_id=telegram_id, start_payload=invite.start_payload
    )
    return member


@pytest.fixture
def salon(token_keys):  # noqa: F811
    context = _partner("Salon Tab", bot_id=795001)
    owner, partner = context["owner"], context["partner"]
    identity = upsert_telegram_identity(telegram_user_id=OWNER_TG, first_name="Owner")
    link = create_master_contact_link(actor=owner, partner=partner)
    bind_master_contact_from_start_payload(
        partner=partner, start_payload=link.start_payload, telegram_identity=identity
    )
    _administrator, master_role = ensure_preset_roles(partner=partner)
    manager = create_role(
        actor=owner,
        partner=partner,
        name="Manager",
        permissions={"salon.masters": "all", "salon.services": "all"},
    )
    anna = create_master(actor=owner, partner=partner, name="Anna")
    _join(context, name="Admin", role=manager, telegram_id=ADMIN_TG)
    _join(context, name="Anna", role=master_role, telegram_id=MASTER_TG, booking_resource=anna)
    reception = create_role(
        actor=owner, partner=partner, name="Reception", permissions={"bookings.view": "all"}
    )
    _join(context, name="Desk", role=reception, telegram_id=RECEPTION_TG)
    second_service = create_service(
        actor=owner,
        partner=partner,
        category=context["service"].category,
        name="Color",
        price_amount=90_000,
        duration_minutes=90,
    )
    context.update(anna=anna, second_service=second_service)
    return context


def _api(client, context, telegram_id):
    return Api(client, _login(client, context, user_id=telegram_id))


@pytest.mark.django_db
def test_masters_are_listed_added_and_changed_through_the_admin_services(client, salon):
    owner = _api(client, salon, OWNER_TG)
    rows = owner.get("/salon/masters").json()
    assert [row["name"] for row in rows] == [salon["resource"].name, "Anna"]
    anna = rows[1]
    assert (anna["member"]["name"], anna["member"]["joined"]) == ("Anna", True)
    assert rows[0]["is_default"] is True

    added = owner.post(
        "/salon/masters", {"name": "  Olena ", "description": "Colorist"}, key="add-olena-1"
    )
    assert added.status_code == 201
    olena = added.json()
    assert (olena["name"], olena["description"], olena["member"]) == ("Olena", "Colorist", None)
    again = owner.post(
        "/salon/masters", {"name": "  Olena ", "description": "Colorist"}, key="add-olena-1"
    )
    assert again.json()["id"] == olena["id"]  # a repeated request adds nobody
    assert AuditEvent.objects.filter(event_type="schedule.master_created").count() == 2

    changed = owner.put(
        f"/salon/masters/{olena['id']}",
        {"name": "Olena K.", "description": "", "sort_order": 0, "is_active": False},
    )
    assert changed.status_code == 200 and changed.json()["is_active"] is False

    # The first calendar stays on: the admin's rule, from the same service.
    first = owner.put(
        f"/salon/masters/{rows[0]['id']}",
        {"name": rows[0]["name"], "description": "", "sort_order": 0, "is_active": False},
    )
    assert first.status_code == 400 and "is_active" in first.json()["fields"]


@pytest.mark.django_db
def test_master_services_keep_catalog_terms_unless_set(client, salon):
    owner = _api(client, salon, OWNER_TG)
    anna_id = str(salon["anna"].id)
    terms = owner.get(f"/salon/masters/{anna_id}/services").json()
    haircut = next(row for row in terms if row["service_id"] == str(salon["service"].id))
    assert haircut["is_offered"] is True and haircut["price_amount"] is None

    saved = owner.put(
        f"/salon/masters/{anna_id}/services",
        {
            "terms": [
                {"service_id": str(salon["service"].id), "is_offered": True, "price_amount": 65000},
                {"service_id": str(salon["second_service"].id), "is_offered": False},
            ]
        },
    ).json()
    by_id = {row["service_id"]: row for row in saved}
    assert by_id[str(salon["service"].id)]["price_amount"] == 65000
    assert by_id[str(salon["second_service"].id)]["is_offered"] is False
    assert MasterService.objects.filter(booking_resource=salon["anna"]).count() == 2

    # Back to the catalog terms: the row goes away.
    owner.put(
        f"/salon/masters/{anna_id}/services",
        {"terms": [{"service_id": str(salon["service"].id), "is_offered": True}]},
    )
    assert MasterService.objects.filter(booking_resource=salon["anna"]).count() == 1


@pytest.mark.django_db
def test_the_catalog_is_edited_through_the_admin_services(client, salon):
    owner = _api(client, salon, OWNER_TG)
    catalog = owner.get("/salon/services").json()
    assert {item["id"] for item in catalog["services"]} >= {str(salon["service"].id)}
    category = owner.post("/salon/categories", {"name": "Nails"}, key="cat-nails-1").json()
    created = owner.post(
        "/salon/services",
        {
            "category_id": category["id"],
            "name": "Manicure",
            "price_amount": 50000,
            "duration_minutes": 60,
        },
        key="svc-mani-1",
    )
    assert created.status_code == 201
    service = created.json()
    assert (service["category_name"], service["price_amount"]) == ("Nails", 50000)

    renamed = owner.put(
        f"/salon/services/{service['id']}",
        {
            "category_id": category["id"],
            "name": "Manicure classic",
            "price_amount": 55000,
            "duration_minutes": 75,
            "is_active": False,
        },
    ).json()
    assert (renamed["name"], renamed["is_active"]) == ("Manicure classic", False)
    assert Service.objects.get(id=service["id"]).duration_minutes == 75

    hidden = owner.put(f"/salon/categories/{category['id']}", {"name": "Nails", "is_active": False})
    assert hidden.json()["is_active"] is False


@pytest.mark.django_db
def test_salon_rights_decide_who_may_use_the_tab(client, salon):
    admin = _api(client, salon, ADMIN_TG)  # a custom role with the two salon rights
    assert admin.get("/salon/masters").status_code == 200
    assert (
        admin.post("/salon/masters", {"name": "Iryna"}, key="admin-add-1").status_code == 201
    )
    assert admin.get("/salon/services").status_code == 200

    for telegram_id in (MASTER_TG, RECEPTION_TG):
        member = _api(client, salon, telegram_id)
        assert member.get("/salon/masters").status_code == 403
        assert member.get("/salon/services").status_code == 403
        assert member.post("/salon/masters", {"name": "X"}, key="no-add-1").status_code == 403

    # The team stays the owner's: an administrator cannot invite.
    anna_id = str(salon["anna"].id)
    assert admin.post(f"/salon/masters/{anna_id}/invite").status_code == 403


@pytest.mark.django_db
def test_the_owner_invites_a_master_to_join_in_telegram(client, salon):
    owner = _api(client, salon, OWNER_TG)
    olena = owner.post("/salon/masters", {"name": "Olena"}, key="add-olena-2").json()
    invite = owner.post(f"/salon/masters/{olena['id']}/invite")
    assert invite.status_code == 200
    body = invite.json()
    assert body["url"].startswith("https://t.me/bot795001?start=team_")
    member = TeamMember.objects.get(booking_resource_id=olena["id"])
    assert (member.name, member.role.preset) == ("Olena", "master")

    # Asking again makes a fresh link for the same member, never a second member.
    owner.post(f"/salon/masters/{olena['id']}/invite")
    assert TeamMember.objects.filter(booking_resource_id=olena["id"]).count() == 1


@pytest.mark.django_db
def test_other_partners_masters_and_services_are_not_found(client, salon):
    other = _partner("Elsewhere", bot_id=795099)
    owner = _api(client, salon, OWNER_TG)
    assert owner.get(f"/salon/masters/{other['resource'].id}/services").status_code == 404
    assert (
        owner.put(
            f"/salon/services/{other['service'].id}",
            {
                "category_id": str(other["service"].category_id),
                "name": "Hijack",
                "price_amount": 1,
                "duration_minutes": 10,
            },
        ).status_code
        == 404
    )
