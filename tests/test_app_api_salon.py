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


def _client_with_booking(context, chat, calendar, hour=10):
    from datetime import datetime, time

    from apps.appointments.client_booking import confirm_client_booking
    from apps.clients.services import resolve_client_profile_for_telegram_identity

    identity = upsert_telegram_identity(telegram_user_id=chat, first_name=f"Client{chat}")
    client = resolve_client_profile_for_telegram_identity(
        partner=context["partner"], telegram_identity=identity
    )
    booking = confirm_client_booking(
        partner=context["partner"],
        client_profile=client,
        selected_service_ids=[context["service"].id],
        start_at=datetime.combine(context["tomorrow"], time(hour, 0), tzinfo=context["zone"]),
        booking_resource=calendar,
    ).appointment
    return client, booking


@pytest.fixture
def with_clients(salon):
    from datetime import datetime, time

    from apps.schedule.services import create_availability_window

    create_availability_window(
        actor=salon["owner"],
        partner=salon["partner"],
        booking_resource=salon["anna"],
        start_at=datetime.combine(salon["tomorrow"], time(9, 0), tzinfo=salon["zone"]),
        end_at=datetime.combine(salon["tomorrow"], time(18, 0), tzinfo=salon["zone"]),
    )
    main_client, main_booking = _client_with_booking(salon, 896001, salon["resource"], 10)
    anna_client, anna_booking = _client_with_booking(salon, 896002, salon["anna"], 11)
    salon.update(
        main_client=main_client,
        main_booking=main_booking,
        anna_client=anna_client,
        anna_booking=anna_booking,
    )
    return salon


@pytest.mark.django_db
def test_clients_follow_the_client_card_right_and_its_scope(client, with_clients):
    context = with_clients
    owner = _api(client, context, OWNER_TG)
    page = owner.get("/salon/clients").json()
    assert {row["name"] for row in page["items"]} == {"Client896001", "Client896002"}
    assert page["can_add"] is True
    assert owner.get("/salon/clients", q="nobody").json()["items"] == []
    found = owner.get("/salon/clients", q="client896002").json()["items"]
    assert [row["name"] for row in found] == ["Client896002"]

    # The Master preset sees the clients of its own calendar only.
    anna = _api(client, context, MASTER_TG)
    rows = anna.get("/salon/clients").json()
    assert [row["name"] for row in rows["items"]] == ["Client896002"]
    assert rows["can_add"] is False
    assert anna.get(f"/salon/clients/{context['main_client'].id}").status_code == 404
    card = anna.get(f"/salon/clients/{context['anna_client'].id}").json()
    assert [item["master_name"] for item in card["bookings"]] == ["Anna"]
    assert card["can_see_penalties"] is False

    # A role without client cards gets no section.
    assert _api(client, context, RECEPTION_TG).get("/salon/clients").status_code == 403


@pytest.mark.django_db
def test_a_client_card_is_edited_and_added_through_the_admin_services(client, with_clients):
    context = with_clients
    owner = _api(client, context, OWNER_TG)
    path = f"/salon/clients/{context['anna_client'].id}"
    card = owner.get(path).json()
    assert (card["completed_visits"], card["upcoming_count"]) == (0, 1)
    changed = owner.put(
        path,
        {
            "name": "Iryna",
            "phone": "+38 067 000 11 22",
            "language": "ru",
            "private_note": "Allergy",
        },
    ).json()
    assert (changed["name"], changed["phone"], changed["private_note"]) == (
        "Iryna",
        "+380670001122",
        "Allergy",
    )

    # The master edits only their own client's card.
    anna = _api(client, context, MASTER_TG)
    assert anna.put(path, {**changed, "private_note": "VIP"}).status_code == 200
    other = f"/salon/clients/{context['main_client'].id}"
    assert anna.put(other, {"name": "X", "phone": "", "language": "uk"}).status_code == 404

    added = owner.post(
        "/salon/clients", {"name": "Walk-in", "phone": "0501234567"}, key="client-add-1"
    )
    assert added.status_code == 201 and added.json()["has_telegram"] is False
    refused = anna.post("/salon/clients", {"name": "Mine"}, key="client-add-2")
    assert refused.status_code == 403


@pytest.mark.django_db
def test_penalties_are_settled_from_the_client_card(client, with_clients):
    from apps.finance.models import Penalty
    from apps.finance.services import create_penalty

    context = with_clients
    debt = create_penalty(
        actor=context["owner"],
        partner=context["partner"],
        client_profile=context["anna_client"],
        reason=Penalty.Reason.LATE_CANCEL,
        amount=20_000,
    )
    second = create_penalty(
        actor=context["owner"],
        partner=context["partner"],
        client_profile=context["anna_client"],
        reason=Penalty.Reason.LATE_CANCEL,
        amount=10_000,
    )
    owner = _api(client, context, OWNER_TG)
    card = owner.get(f"/salon/clients/{context['anna_client'].id}").json()
    assert card["outstanding"] == [{"amount": 30_000, "currency": "UAH"}]
    assert all(item["can_settle"] for item in card["penalties"])

    paid = owner.post(f"/salon/penalties/{debt.id}/paid").json()
    assert {p["id"]: p["status"] for p in paid["penalties"]}[str(debt.id)] == "paid"
    waived = owner.post(f"/salon/penalties/{second.id}/waive", {"note": "Goodwill"}).json()
    assert {p["id"]: p["status"] for p in waived["penalties"]}[str(second.id)] == "waived"
    assert waived["outstanding"] == []

    # A penalty without a booking needs penalties for every master: the Master preset has none.
    anna = _api(client, context, MASTER_TG)
    assert anna.post(f"/salon/penalties/{debt.id}/paid").status_code == 403


@pytest.mark.django_db
def test_finance_shows_salon_totals_or_the_own_master_only(client, with_clients):
    from apps.team.services import update_role

    context = with_clients
    owner = _api(client, context, OWNER_TG)
    report = owner.get("/salon/finance", period="month", date=context["tomorrow"].isoformat())
    body = report.json()
    assert report.status_code == 200
    assert body["totals"]["expected_service_revenue_amount"] == 80_000  # two bookings of 400
    assert {row["master_name"] for row in body["masters"]} == {context["resource"].name, "Anna"}
    assert body["can_edit_expenses"] is True
    today = owner.get("/salon/finance", period="day").json()  # no date: the salon's today
    assert today["start_date"] == today["end_date"] == today["date"]

    # The Master preset has no reports; with an own grant, only Anna's own row and no totals.
    anna = _api(client, context, MASTER_TG)
    assert anna.get("/salon/finance").status_code == 403
    member = TeamMember.objects.get(name="Anna", booking_resource=context["anna"])
    update_role(
        actor=context["owner"],
        role=member.role,
        name=member.role.name,
        permissions={**member.role.permissions, "finance.reports": "own"},
    )
    own = anna.get("/salon/finance", period="month", date=context["tomorrow"].isoformat()).json()
    assert own["totals"] is None and own["expenses"] == [] and own["can_edit_expenses"] is False
    assert [row["master_name"] for row in own["masters"]] == ["Anna"]


@pytest.mark.django_db
def test_expenses_are_added_changed_and_deleted_through_the_admin_services(client, salon):
    owner = _api(client, salon, OWNER_TG)
    day = salon["tomorrow"].isoformat()
    added = owner.post(
        "/salon/expenses",
        {"date": day, "amount": 120_000, "description": "Rent"},
        key="expense-0001",
    )
    assert added.status_code == 201
    expense = added.json()
    report = owner.get("/salon/finance", period="day", date=day).json()
    assert report["totals"]["expense_amount"] == 120_000
    changed = owner.put(
        f"/salon/expenses/{expense['id']}", {"date": day, "amount": 100_000, "description": "Rent"}
    )
    assert changed.json()["amount"] == 100_000
    assert AuditEvent.objects.filter(event_type="expense.updated").count() == 1
    gone = client.delete(f"/api/app/v1/salon/expenses/{expense['id']}", **owner.headers)
    assert gone.status_code == 204
    assert owner.get("/salon/finance", period="day", date=day).json()["expenses"] == []

    manager = _api(client, salon, ADMIN_TG)  # salon rights, but no reports
    refused = manager.post(
        "/salon/expenses", {"date": day, "amount": 1, "description": "X"}, key="expense-0002"
    )
    assert refused.status_code == 403


@pytest.mark.django_db
def test_settings_are_read_and_changed_through_the_admin_services(client, salon):
    from apps.notifications.models import ReminderRule
    from apps.schedule.models import PartnerScheduleSettings

    owner = _api(client, salon, OWNER_TG)
    current = owner.get("/salon/settings").json()
    assert current["booking"]["confirmation_mode"] == "auto"
    assert current["is_salon"] is True and 15 in current["limits"]["slot_steps"]

    booking = {**current["booking"], "confirmation_mode": "manual", "booking_horizon_days": 45}
    changed = owner.put("/salon/settings/booking", booking).json()
    assert changed["booking"]["confirmation_mode"] == "manual"
    stored = PartnerScheduleSettings.objects.get(partner=salon["partner"])
    assert (stored.confirmation_mode, stored.booking_horizon_days) == ("manual", 45)
    wrong = owner.put("/salon/settings/booking", {**booking, "slot_step_minutes": 7})
    assert wrong.status_code == 400 and "slot_step_minutes" in wrong.json()["fields"]

    notes = {
        **current["notifications"],
        "quiet_hours_start": "22:30",
        "stale_requested_minutes": 60,
    }
    saved = owner.put("/salon/settings/notifications", notes).json()
    assert saved["notifications"]["quiet_hours_start"] == "22:30"
    bad_clock = owner.put("/salon/settings/notifications", {**notes, "quiet_hours_end": "7"})
    assert bad_clock.status_code == 400

    reminders = owner.put(
        "/salon/settings/reminders",
        {"client_offsets_minutes": [1440, 120], "master_offset_minutes": 30},
    ).json()["reminders"]
    assert reminders == {"client_offsets_minutes": [1440, 120], "master_offset_minutes": 30}
    assert ReminderRule.objects.filter(partner=salon["partner"], is_active=True).count() == 3

    penalties = owner.put(
        "/salon/settings/penalties",
        {
            "penalties_enabled": True,
            "late_cancel_penalty_amount": 10_000,
            "no_show_penalty_amount": 20_000,
            "late_arrival_threshold_minutes": 15,
            "late_arrival_penalty_amount": 5_000,
        },
    ).json()["penalties"]
    assert penalties["penalties_enabled"] is True and penalties["no_show_penalty_amount"] == 20_000

    # Salon settings need their own right; the salon-rights role above has none of it.
    manager = _api(client, salon, ADMIN_TG)
    assert manager.get("/salon/settings").status_code == 403
    assert manager.put("/salon/settings/booking", booking).status_code == 403


@pytest.mark.django_db
def test_an_own_scope_card_shows_only_figures_from_the_own_calendar(client, with_clients):
    from apps.appointments.models import Appointment
    from apps.finance.models import Penalty
    from apps.finance.services import create_penalty
    from apps.team.services import update_role

    context = with_clients
    client_profile = context["anna_client"]
    # The same client also visited the main calendar, paid 400 there, and owes a penalty there.
    _, elsewhere = _client_with_booking(context, 896002, context["resource"], 12)
    Appointment.objects.filter(pk=elsewhere.pk).update(status=Appointment.Status.COMPLETED)
    elsewhere.refresh_from_db()
    create_penalty(
        actor=context["owner"],
        partner=context["partner"],
        client_profile=client_profile,
        reason=Penalty.Reason.NO_SHOW,
        amount=15_000,
        source_appointment=elsewhere,
    )
    member = TeamMember.objects.get(name="Anna", booking_resource=context["anna"])
    update_role(
        actor=context["owner"],
        role=member.role,
        name=member.role.name,
        permissions={**member.role.permissions, "finance.penalties": "own"},
    )

    owner_card = _api(client, context, OWNER_TG).get(f"/salon/clients/{client_profile.id}").json()
    assert owner_card["completed_visits"] == 1 and len(owner_card["penalties"]) == 1

    anna_card = _api(client, context, MASTER_TG).get(f"/salon/clients/{client_profile.id}").json()
    assert (anna_card["completed_visits"], anna_card["upcoming_count"]) == (0, 1)
    assert anna_card["total_spent"] == [] and anna_card["outstanding"] == []
    assert anna_card["penalties"] == [] and anna_card["can_see_penalties"] is True
    assert {item["master_name"] for item in anna_card["bookings"]} == {"Anna"}


@pytest.mark.django_db
def test_staff_create_a_booking_with_the_masters_terms_through_the_admin_service(
    client, with_clients
):
    from apps.appointments.models import Appointment

    context = with_clients
    anna_id = str(context["anna"].id)
    MasterService.objects.create(
        partner=context["partner"],
        booking_resource=context["anna"],
        service=context["service"],
        price_amount=55_000,
    )
    owner = _api(client, context, OWNER_TG)
    options = owner.get("/master/booking-options", master=anna_id).json()
    assert {item["name"] for item in options["masters"]} == {context["resource"].name, "Anna"}
    haircut = next(item for item in options["services"] if item["id"] == str(context["service"].id))
    assert haircut["price_amount"] == 55_000 and options["can_pick_client"] is True

    day = context["tomorrow"].isoformat()
    slots = owner.get(
        "/master/booking-slots", master=anna_id, date=day, service_ids=str(context["service"].id)
    ).json()["slots"]
    assert slots and all("start_at" in slot for slot in slots)

    created = owner.post(
        "/master/appointments",
        {
            "master_id": anna_id,
            "date": day,
            "time": "15:00",
            "service_ids": [str(context["service"].id)],
            "new_client_name": "Phone caller",
            "new_client_phone": "0671112233",
        },
        key="staff-booking-0001",
    )
    assert created.status_code == 201
    body = created.json()
    assert (body["status"], body["master_name"]) == ("confirmed", "Anna")
    booking = Appointment.objects.get(id=body["id"])
    assert booking.service_total_amount == 55_000  # Anna's own price, as client bookings use
    assert booking.client_profile.name == "Phone caller"
    again = owner.post(
        "/master/appointments",
        {
            "master_id": anna_id,
            "date": day,
            "time": "15:00",
            "service_ids": [str(context["service"].id)],
            "new_client_name": "Phone caller",
            "new_client_phone": "0671112233",
        },
        key="staff-booking-0001",
    )
    assert again.json()["id"] == body["id"]

    # Overlapping a confirmed booking is refused by the same service.
    clash = owner.post(
        "/master/appointments",
        {
            "master_id": anna_id,
            "date": day,
            "time": "15:00",
            "service_ids": [str(context["service"].id)],
            "client_id": str(context["main_client"].id),
        },
        key="staff-booking-0002",
    )
    assert clash.status_code == 400


@pytest.mark.django_db
def test_a_master_books_on_their_own_calendar_and_adds_a_client_that_way(client, with_clients):
    context = with_clients
    anna = _api(client, context, MASTER_TG)
    options = anna.get("/master/booking-options").json()
    assert [item["name"] for item in options["masters"]] == ["Anna"]
    created = anna.post(
        "/master/appointments",
        {
            "master_id": str(context["anna"].id),
            "date": context["tomorrow"].isoformat(),
            "time": "16:00",
            "service_ids": [str(context["service"].id)],
            "new_client_name": "Walk-in",
        },
        key="staff-booking-0003",
    )
    assert created.status_code == 201
    # The new client now booked with Anna, so her own client cards include them.
    names = [row["name"] for row in anna.get("/salon/clients").json()["items"]]
    assert "Walk-in" in names

    other = anna.get("/master/booking-options", master=str(context["resource"].id))
    assert other.status_code == 404
    assert _api(client, context, RECEPTION_TG).get("/master/booking-options").status_code == 403
    # Another master's client stays out of reach.
    hidden = anna.post(
        "/master/appointments",
        {
            "master_id": str(context["anna"].id),
            "date": context["tomorrow"].isoformat(),
            "time": "17:00",
            "service_ids": [str(context["service"].id)],
            "client_id": str(context["main_client"].id),
        },
        key="staff-booking-0004",
    )
    assert hidden.status_code == 404


def _deliver(monkeypatch, notification):
    from datetime import timedelta

    from apps.bot import delivery
    from apps.notifications.services import DeliveryResult, dispatch_notification

    sent = []
    monkeypatch.setattr(
        delivery,
        "_send_payload",
        lambda payload: sent.append(payload) or DeliveryResult(success=True),
    )
    notification.refresh_from_db()
    dispatch_notification(
        notification=notification,
        deliver=delivery.deliver_scheduled_notification,
        now=notification.due_at + timedelta(minutes=1),
    )
    return sent


@pytest.fixture
def run_on_commit(monkeypatch):
    monkeypatch.setattr("django.db.transaction.on_commit", lambda func, *a, **k: func())


@pytest.mark.django_db
def test_a_client_message_reaches_the_masters_who_may_answer_and_they_reply(
    client, with_clients, monkeypatch, run_on_commit
):
    from apps.messaging.models import ConversationMessage
    from apps.messaging.services import create_client_message_to_master
    from apps.notifications.models import ScheduledNotification
    from apps.team.services import update_role

    context = with_clients
    # A manager role that may write to every client also gets copies.
    manager = TeamMember.objects.get(name="Admin")
    update_role(
        actor=context["owner"],
        role=manager.role,
        name=manager.role.name,
        permissions={**manager.role.permissions, "bookings.message": "all"},
    )
    message = create_client_message_to_master(
        partner=context["partner"], client_profile=context["anna_client"], text="Можна раніше?"
    )
    copies = ScheduledNotification.objects.filter(conversation_message=message)
    assert {copy.team_member.name for copy in copies} == {"Anna", "Admin"}
    anna_copy = copies.get(team_member__name="Anna")
    sent = _deliver(monkeypatch, anna_copy)
    assert sent[0].chat_id == MASTER_TG and "Можна раніше?" in sent[0].text
    assert sent[0].reply_markup is not None  # the bot's reply button works for members

    # The main calendar's client is not Anna's: no copy for her.
    other = create_client_message_to_master(
        partner=context["partner"], client_profile=context["main_client"], text="Hello"
    )
    names = {
        copy.team_member.name
        for copy in ScheduledNotification.objects.filter(conversation_message=other)
    }
    assert names == {"Admin"}

    # In the Mini App Anna sees only her client's conversation and replies through the bot.
    anna = _api(client, context, MASTER_TG)
    inbox = anna.get("/master/conversations").json()["items"]
    assert [row["client_name"] for row in inbox] == ["Client896002"]
    assert anna.get(f"/master/conversations/{context['main_client'].id}").status_code == 404
    thread = anna.post(
        f"/master/conversations/{context['anna_client'].id}",
        {"text": "Так, о 10:00"},
        key="staff-message-0001",
    ).json()
    assert [m["direction"] for m in thread["messages"]] == ["client_to_master", "master_to_client"]
    assert thread["messages"][-1]["author_name"] == "Anna" and thread["can_reply"] is True
    reply = ConversationMessage.objects.get(text="Так, о 10:00")
    assert reply.direction == ConversationMessage.Direction.MASTER_TO_CLIENT


@pytest.mark.django_db
def test_a_copy_is_dropped_when_the_role_no_longer_covers_the_client(
    with_clients, monkeypatch, run_on_commit
):
    from apps.messaging.services import create_client_message_to_master
    from apps.notifications.models import ScheduledNotification
    from apps.team.services import update_role

    context = with_clients
    message = create_client_message_to_master(
        partner=context["partner"], client_profile=context["anna_client"], text="Hi"
    )
    copy = ScheduledNotification.objects.get(conversation_message=message)
    member = copy.team_member
    update_role(
        actor=context["owner"],
        role=member.role,
        name=member.role.name,
        permissions={k: v for k, v in member.role.permissions.items() if k != "bookings.message"},
    )
    assert _deliver(monkeypatch, copy) == []


@pytest.mark.django_db
def test_the_client_writes_to_the_salon_from_the_mini_app(client, with_clients, run_on_commit):
    from apps.notifications.models import ScheduledNotification

    context = with_clients
    me = _api(client, context, 896002)
    sent = me.post("/client/messages", {"text": "Чи є парковка?"}, key="client-message-0001")
    assert sent.status_code == 201
    assert [m["text"] for m in sent.json()["messages"]] == ["Чи є парковка?"]
    assert ScheduledNotification.objects.filter(
        type="master_client_message", team_member__name="Anna"
    ).exists()
    assert me.get("/client/messages").json()["messages"][0]["direction"] == "client_to_master"


@pytest.mark.django_db
def test_the_client_sees_debts_and_turns_broadcasts_off_in_the_mini_app(client, with_clients):
    from apps.clients.models import ClientProfile
    from apps.finance.models import Penalty
    from apps.finance.services import create_penalty, mark_penalty_paid

    context = with_clients
    me = _api(client, context, 896002)
    assert me.get("/client/debts").json() == {"items": [], "totals": []}

    def debt(profile, amount):
        return create_penalty(
            actor=context["owner"],
            partner=context["partner"],
            client_profile=profile,
            reason=Penalty.Reason.LATE_CANCEL,
            amount=amount,
        )

    first, second = debt(context["anna_client"], 20_000), debt(context["anna_client"], 5_000)
    mark_penalty_paid(actor=context["owner"], penalty=debt(context["anna_client"], 10_000))
    debt(context["main_client"], 7_000)
    debts = me.get("/client/debts").json()
    assert {item["id"] for item in debts["items"]} == {str(first.id), str(second.id)}
    assert {item["status"] for item in debts["items"]} == {"unpaid"}
    assert debts["totals"] == [{"amount": 25_000, "currency": "UAH"}]

    # Broadcasts are switched off with the same service the bot uses.
    assert me.get("/me").json()["client"]["marketing_opt_out"] is False
    changed = me.patch("/client/profile", {"marketing_opt_out": True})
    assert changed.status_code == 200
    assert changed.json()["client"]["marketing_opt_out"] is True
    assert ClientProfile.objects.get(id=context["anna_client"].id).marketing_opt_out is True
    assert me.patch("/client/profile", {"marketing_opt_out": False}).status_code == 200
    assert ClientProfile.objects.get(id=context["anna_client"].id).marketing_opt_out is False

    # Staff without a client profile have no client debts.
    assert _api(client, context, RECEPTION_TG).get("/client/debts").status_code == 403


def _failed_reminder(context, booking, key):
    from django.utils import timezone

    from apps.notifications.models import ScheduledNotification

    return ScheduledNotification.objects.create(
        partner=context["partner"],
        appointment=booking,
        client_profile=booking.client_profile,
        type=ScheduledNotification.Type.CLIENT_APPOINTMENT_REMINDER,
        due_at=timezone.now(),
        status=ScheduledNotification.Status.FAILED,
        failed_visible_to_partner=True,
        last_failure_code="bot_blocked",
        idempotency_key=key,
    )


@pytest.mark.django_db
def test_staff_resend_failed_messages_on_the_calendars_they_see(client, with_clients):
    from apps.notifications.models import ScheduledNotification

    context = with_clients
    main = _failed_reminder(context, context["main_booking"], "failed-main-0001")
    mine = _failed_reminder(context, context["anna_booking"], "failed-anna-0001")
    path = "/master/failed-notifications"

    owner_rows = _api(client, context, OWNER_TG).get(path).json()["items"]
    assert {row["id"] for row in owner_rows} == {str(main.id), str(mine.id)}
    assert all(row["reason"] == "blocked" and row["can_resend"] for row in owner_rows)

    # The Master preset sees and resends on its own calendar only.
    anna = _api(client, context, MASTER_TG)
    assert [row["id"] for row in anna.get(path).json()["items"]] == [str(mine.id)]
    assert anna.post(f"{path}/{main.id}/resend").status_code == 404
    card = anna.get(f"/master/appointments/{context['anna_booking'].id}").json()
    assert [row["id"] for row in card["failed_notifications"]] == [str(mine.id)]

    # A role that sees every booking but may not write to clients sees them, without resend.
    desk = _api(client, context, RECEPTION_TG)
    desk_rows = desk.get(path).json()["items"]
    assert len(desk_rows) == 2 and not any(row["can_resend"] for row in desk_rows)
    assert desk.post(f"{path}/{main.id}/resend").status_code == 403

    resent = anna.post(f"{path}/{mine.id}/resend")
    assert resent.status_code == 200 and resent.json()["items"] == []
    mine.refresh_from_db()
    assert mine.status == ScheduledNotification.Status.QUEUED
    member = TeamMember.objects.get(partner=context["partner"], name="Anna")
    assert AuditEvent.objects.filter(
        event_type="notification.resend_requested", target_id=str(mine.id), actor=member.user
    ).count() == 1
    assert anna.post(f"{path}/{mine.id}/resend").status_code == 409


@pytest.mark.django_db
def test_cards_show_the_admin_history_limited_to_the_role(client, with_clients):
    from django.utils import translation

    from apps.audit.presentation import appointment_activity_rows, client_activity_rows

    context = with_clients
    # The same client also has a booking on the main calendar Anna does not see.
    _client_with_booking(context, 896002, context["resource"], 12)
    profile, booking = context["anna_client"], context["anna_booking"]

    def titles(rows):
        with translation.override(context["partner"].default_language):
            return [str(row.title) for row in rows]

    owner = _api(client, context, OWNER_TG)
    card = owner.get(f"/master/appointments/{booking.id}").json()
    assert [row["title"] for row in card["activity"]] == titles(
        appointment_activity_rows(booking)
    )
    assert card["activity"]

    owner_client = owner.get(f"/salon/clients/{profile.id}").json()["activity"]
    anna_client = _api(client, context, MASTER_TG).get(f"/salon/clients/{profile.id}").json()
    assert [row["title"] for row in owner_client] == titles(client_activity_rows(profile))
    assert [row["title"] for row in anna_client["activity"]] == titles(
        client_activity_rows(
            profile,
            booking_resource_ids=[context["anna"].id],
            penalty_resource_ids=[context["anna"].id],
            include_penalties=False,
        )
    )
    assert len(anna_client["activity"]) < len(owner_client)
