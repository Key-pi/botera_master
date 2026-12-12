"""Salons, phase 1: several masters under one partner (docs/spec/SALONS_PLAN.md)."""

from datetime import datetime, time, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from apps.appointments.services import AppointmentServiceItemInput, create_manual_appointment
from apps.audit.models import AuditEvent
from apps.catalog.services import create_service
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.schedule.models import BookingResource, MasterService
from apps.schedule.selectors import master_service_terms, masters_for_services
from apps.schedule.services import (
    MasterServiceTermsInput,
    create_master,
    set_master_service_terms,
    update_master,
)
from tests.app_api_support import _partner, token_keys  # noqa: F401


@pytest.fixture
def salon():
    context = _partner("Salon Partner", bot_id=760001)
    context["second_service"] = create_service(
        actor=context["owner"],
        partner=context["partner"],
        category=context["service"].category,
        name="Colour",
        price_amount=90_000,
        duration_minutes=90,
    )
    return context


@pytest.mark.django_db
def test_a_new_master_has_an_own_calendar_and_performs_every_service(salon):
    first = salon["resource"]
    anna = create_master(
        actor=salon["owner"], partner=salon["partner"], name="  Anna ", description="Colourist"
    )
    assert (anna.name, anna.description, anna.is_default) == ("Anna", "Colourist", False)
    assert anna.sort_order > first.sort_order
    assert anna.advisory_lock_key != first.advisory_lock_key
    assert AuditEvent.objects.filter(
        partner=salon["partner"], event_type="schedule.master_created"
    ).exists()

    services = (salon["service"], salon["second_service"])
    terms = master_service_terms(partner=salon["partner"], master=anna, services=services)
    assert [(term.price_amount, term.duration_minutes) for term in terms] == [
        (40_000, 60),
        (90_000, 90),
    ]
    assert [
        master
        for master, _terms in masters_for_services(partner=salon["partner"], services=services)
    ] == [first, anna]


@pytest.mark.django_db
def test_master_terms_override_the_catalog_or_leave_a_service_out(salon):
    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    cut, colour = salon["service"], salon["second_service"]
    set_master_service_terms(
        actor=salon["owner"],
        master=anna,
        terms=[
            MasterServiceTermsInput(service_id=cut.id, is_offered=False),
            MasterServiceTermsInput(service_id=colour.id, is_offered=True, price_amount=120_000),
        ],
    )
    assert master_service_terms(partner=salon["partner"], master=anna, services=[cut]) is None
    (term,) = master_service_terms(partner=salon["partner"], master=anna, services=[colour])
    assert (term.price_amount, term.duration_minutes, term.is_own_price) == (120_000, 90, True)
    # Only the first master still performs the cut.
    assert [m for m, _t in masters_for_services(partner=salon["partner"], services=[cut])] == [
        salon["resource"]
    ]

    # Back to the catalog terms: no row is kept.
    set_master_service_terms(
        actor=salon["owner"],
        master=anna,
        terms=[
            MasterServiceTermsInput(service_id=cut.id, is_offered=True),
            MasterServiceTermsInput(service_id=colour.id, is_offered=True),
        ],
    )
    assert not MasterService.objects.filter(booking_resource=anna).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "item",
    [
        {"is_offered": True, "duration_minutes": 0},
        {"is_offered": True, "duration_minutes": 24 * 60 + 1},
        {"is_offered": True, "price_amount": -1},
    ],
)
def test_master_terms_are_checked(salon, item):
    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    with pytest.raises(ValidationError):
        set_master_service_terms(
            actor=salon["owner"],
            master=anna,
            terms=[MasterServiceTermsInput(service_id=salon["service"].id, **item)],
        )


@pytest.mark.django_db
def test_another_partners_service_or_owner_is_refused(salon):
    other = _partner("Other Salon", bot_id=760002)
    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    with pytest.raises(ValidationError):
        set_master_service_terms(
            actor=salon["owner"],
            master=anna,
            terms=[MasterServiceTermsInput(service_id=other["service"].id, is_offered=False)],
        )
    with pytest.raises(PermissionDenied):
        create_master(actor=other["owner"], partner=salon["partner"], name="Intruder")
    with pytest.raises(PermissionDenied):
        update_master(
            actor=other["owner"],
            master=anna,
            name="Renamed",
            description="",
            sort_order=1,
            is_active=False,
        )
    with pytest.raises(PermissionDenied):
        set_master_service_terms(actor=other["owner"], master=anna, terms=[])
    assert (
        master_service_terms(partner=other["partner"], master=anna, services=[other["service"]])
        is None
    )


@pytest.mark.django_db
def test_a_master_with_bookings_ahead_or_the_first_master_stays_on(salon):
    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    with pytest.raises(ValidationError):
        update_master(
            actor=salon["owner"],
            master=salon["resource"],
            name=salon["resource"].name,
            description="",
            sort_order=0,
            is_active=False,
        )

    identity = upsert_telegram_identity(telegram_user_id=860001, first_name="Iryna")
    client = resolve_client_profile_for_telegram_identity(
        partner=salon["partner"], telegram_identity=identity
    )
    from apps.schedule.services import create_availability_window

    create_availability_window(
        actor=salon["owner"],
        partner=salon["partner"],
        booking_resource=anna,
        start_at=datetime.combine(salon["tomorrow"], time(9, 0), tzinfo=salon["zone"]),
        end_at=datetime.combine(salon["tomorrow"], time(18, 0), tzinfo=salon["zone"]),
    )
    appointment = create_manual_appointment(
        actor=salon["owner"],
        partner=salon["partner"],
        booking_resource=anna,
        client_profile=client,
        start_at=datetime.combine(salon["tomorrow"], time(10, 0), tzinfo=salon["zone"]),
        service_items=[AppointmentServiceItemInput(service=salon["service"])],
    )
    assert appointment.booking_resource_id == anna.id
    with pytest.raises(ValidationError):
        update_master(
            actor=salon["owner"],
            master=anna,
            name="Anna",
            description="",
            sort_order=anna.sort_order,
            is_active=False,
        )

    bohdan = create_master(actor=salon["owner"], partner=salon["partner"], name="Bohdan")
    saved = update_master(
        actor=salon["owner"],
        master=bohdan,
        name="Bohdan K.",
        description="Barber",
        sort_order=5,
        is_active=False,
    )
    assert (saved.name, saved.is_active) == ("Bohdan K.", False)
    assert bohdan not in [
        master
        for master, _terms in masters_for_services(
            partner=salon["partner"], services=[salon["service"]]
        )
    ]
    assert BookingResource.objects.filter(partner=salon["partner"]).count() == 3


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["", "   ", "x" * 256])
def test_a_master_needs_a_name(salon, name):
    with pytest.raises(ValidationError):
        create_master(actor=salon["owner"], partner=salon["partner"], name=name)


@pytest.mark.django_db
def test_owner_adds_a_master_and_sets_services_in_admin(client, salon):
    from django.urls import reverse

    client.force_login(salon["owner"])
    page = client.get(f"{reverse('schedule:masters')}?partner={salon['partner'].id}")
    assert page.status_code == 200
    assert salon["resource"].name in page.content.decode()

    added = client.post(
        f"{reverse('schedule:masters')}?partner={salon['partner'].id}",
        {"name": "Anna", "description": "Colourist", "sort_order": "3"},
    )
    anna = BookingResource.objects.get(partner=salon["partner"], name="Anna")
    assert added.status_code == 302
    assert added["Location"] == reverse("schedule:master_detail", args=[anna.id])

    detail_url = reverse("schedule:master_detail", args=[anna.id])
    assert "Colour" in client.get(detail_url).content.decode()
    cut, colour = salon["service"], salon["second_service"]
    saved = client.post(
        detail_url,
        {
            "action": "save_services",
            f"{colour.id}__offered": "on",
            f"{colour.id}__price": "1250.50",
            f"{colour.id}__duration": "100",
        },
    )
    assert saved.status_code == 302
    assert master_service_terms(partner=salon["partner"], master=anna, services=[cut]) is None
    (term,) = master_service_terms(partner=salon["partner"], master=anna, services=[colour])
    assert (term.price_amount, term.duration_minutes) == (125_050, 100)

    # The first master cannot be switched off: the form shows the error, nothing changes.
    first_url = reverse("schedule:master_detail", args=[salon["resource"].id])
    refused = client.post(
        first_url,
        {"action": "save_master", "name": "Main", "description": "", "sort_order": "0"},
    )
    assert refused.status_code == 200
    salon["resource"].refresh_from_db()
    assert (salon["resource"].name, salon["resource"].is_active) != ("Main", False)


@pytest.mark.django_db
def test_another_partners_owner_cannot_open_or_change_a_master(client, salon):
    from django.urls import reverse

    other = _partner("Third Salon", bot_id=760003)
    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    client.force_login(other["owner"])
    detail_url = reverse("schedule:master_detail", args=[anna.id])
    assert client.get(detail_url).status_code == 404
    assert (
        client.post(
            detail_url,
            {"action": "save_master", "name": "Hijacked", "description": "", "sort_order": "1"},
        ).status_code
        == 404
    )
    assert (
        client.get(f"{reverse('schedule:masters')}?partner={salon['partner'].id}").status_code
        == 404
    )
    anna.refresh_from_db()
    assert anna.name == "Anna"


def _hours(salon, master, start, end, day=None):
    from apps.schedule.services import create_availability_window

    day = day or salon["tomorrow"]
    create_availability_window(
        actor=salon["owner"],
        partner=salon["partner"],
        booking_resource=master,
        start_at=datetime.combine(day, time(*start), tzinfo=salon["zone"]),
        end_at=datetime.combine(day, time(*end), tzinfo=salon["zone"]),
    )


def _client(salon, telegram_id=861001):
    identity = upsert_telegram_identity(telegram_user_id=telegram_id, first_name="Olena")
    return resolve_client_profile_for_telegram_identity(
        partner=salon["partner"], telegram_identity=identity
    )


@pytest.mark.django_db
def test_booking_with_a_master_uses_their_terms_without_marking_a_change(salon):
    from apps.appointments.client_booking import (
        available_booking_slots,
        build_booking_summary,
        confirm_client_booking,
    )

    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    cut = salon["service"]
    set_master_service_terms(
        actor=salon["owner"],
        master=anna,
        terms=[
            MasterServiceTermsInput(
                service_id=cut.id, is_offered=True, price_amount=55_000, duration_minutes=45
            )
        ],
    )
    _hours(salon, anna, (15, 0), (18, 0))
    summary = build_booking_summary(
        partner=salon["partner"], selected_service_ids=[cut.id], booking_resource=anna
    )
    assert (summary.service_total_amount, summary.duration_minutes) == (55_000, 45)
    slots = available_booking_slots(
        partner=salon["partner"],
        selected_service_ids=[cut.id],
        local_date=salon["tomorrow"],
        booking_resource=anna,
        per_page=None,
    ).items
    assert slots[0].start_at.astimezone(salon["zone"]).time() == time(15, 0)
    assert slots[0].end_at - slots[0].start_at == timedelta(minutes=45)
    assert all(slot.booking_resource == anna for slot in slots)

    result = confirm_client_booking(
        partner=salon["partner"],
        client_profile=_client(salon),
        selected_service_ids=[cut.id],
        start_at=slots[0].start_at,
        booking_resource=anna,
    )
    appointment = result.appointment
    (line,) = appointment.service_items.all()
    assert appointment.booking_resource_id == anna.id
    assert (appointment.total_amount, line.price_amount, line.duration_minutes) == (
        55_000,
        55_000,
        45,
    )
    assert line.is_overridden is False


@pytest.mark.django_db
def test_any_master_offers_each_free_time_once_with_the_first_free_master(salon):
    from apps.appointments.client_booking import (
        available_booking_dates,
        available_booking_slots,
        booking_masters_for_services,
    )

    first = salon["resource"]  # 10:00-14:00 from the helper
    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    bohdan = create_master(actor=salon["owner"], partner=salon["partner"], name="Bohdan")
    set_master_service_terms(
        actor=salon["owner"],
        master=bohdan,
        terms=[MasterServiceTermsInput(service_id=salon["service"].id, is_offered=False)],
    )
    _hours(salon, anna, (12, 0), (16, 0))
    _hours(salon, bohdan, (16, 0), (20, 0))
    assert [
        option.booking_resource
        for option in booking_masters_for_services(
            partner=salon["partner"], selected_service_ids=[salon["service"].id]
        )
    ] == [first, anna]

    slots = available_booking_slots(
        partner=salon["partner"],
        selected_service_ids=[salon["service"].id],
        local_date=salon["tomorrow"],
        any_master=True,
        per_page=None,
    ).items
    by_time = {
        slot.start_at.astimezone(salon["zone"]).time(): slot.booking_resource for slot in slots
    }
    assert by_time[time(10, 0)] == first
    assert by_time[time(12, 0)] == first  # both free: the earlier master in order
    assert by_time[time(14, 0)] == anna  # only Anna works then
    assert time(16, 0) not in by_time  # Bohdan does not perform the cut
    assert len(by_time) == len(slots)

    dates = available_booking_dates(
        partner=salon["partner"],
        selected_service_ids=[salon["service"].id],
        start_date=salon["tomorrow"],
        days=1,
        any_master=True,
        per_page=None,
    ).items
    assert dates[0].slot_count == len(slots)


@pytest.mark.django_db
def test_a_client_cannot_name_another_salons_or_a_switched_off_master(salon):
    from apps.appointments.client_booking import resolve_booking_master

    other = _partner("Fourth Salon", bot_id=760004)
    off = create_master(actor=salon["owner"], partner=salon["partner"], name="Off")
    update_master(
        actor=salon["owner"], master=off, name="Off", description="", sort_order=9, is_active=False
    )
    for master_id in (other["resource"].id, off.id, "not-a-uuid"):
        with pytest.raises(ValidationError):
            resolve_booking_master(partner=salon["partner"], booking_resource_id=master_id)
    assert (
        resolve_booking_master(partner=salon["partner"], booking_resource_id=None)
        == salon["resource"]
    )


@pytest.mark.django_db
def test_the_app_api_books_a_chosen_or_any_master(client, salon):
    from tests.app_api_support import Api, _login

    first = salon["resource"]
    anna = create_master(
        actor=salon["owner"], partner=salon["partner"], name="Anna", description="Colourist"
    )
    set_master_service_terms(
        actor=salon["owner"],
        master=anna,
        terms=[
            MasterServiceTermsInput(
                service_id=salon["service"].id, is_offered=True, price_amount=55_000
            ),
            MasterServiceTermsInput(service_id=salon["second_service"].id, is_offered=False),
        ],
    )
    _hours(salon, anna, (14, 0), (18, 0))
    api = Api(client, _login(client, salon, user_id=861101))
    assert api.get("/me").json()["partner"]["has_several_masters"] is True

    catalog = api.get("/client/catalog").json()
    assert [m["name"] for m in catalog["masters"]] == [first.name, "Anna"]
    assert (catalog["booking_flow"], catalog["offer_any_master"]) == ("service_first", True)
    anna_catalog = api.get("/client/catalog", master=str(anna.id)).json()
    assert [s["price_amount"] for c in anna_catalog["categories"] for s in c["services"]] == [
        55_000
    ]

    cut = str(salon["service"].id)
    masters = api.get("/client/booking/masters", services=cut).json()
    assert [(m["name"], m["service_total_amount"]) for m in masters["masters"]] == [
        (first.name, 40_000),
        ("Anna", 55_000),
    ]
    summary = api.post("/client/booking/summary", {"service_ids": [cut], "master_id": str(anna.id)})
    assert summary.json()["service_total_amount"] == 55_000

    day = salon["tomorrow"].isoformat()
    any_slots = api.get("/client/booking/slots", services=cut, date=day, master="any").json()[
        "slots"
    ]
    late = next(
        slot
        for slot in any_slots
        if "T15:00" in slot["start_at"] or "T15:00:00" in slot["start_at"]
    )
    assert (late["master_id"], late["master_name"]) == (str(anna.id), "Anna")
    booked = api.post(
        "/client/bookings",
        {"service_ids": [cut], "start_at": late["start_at"], "master_id": late["master_id"]},
        key="salon-booking-1",
    )
    assert booked.status_code == 201, booked.content
    appointment = booked.json()["appointment"]
    assert (appointment["master_name"], appointment["total_amount"]) == ("Anna", 55_000)

    other = _partner("Fifth Salon", bot_id=760005)
    refused = api.get(
        "/client/booking/slots", services=cut, date=day, master=str(other["resource"].id)
    )
    assert refused.status_code in (400, 422)


class _BotFlow:
    """Taps bot booking buttons the way the router does, keeping the FSM values."""

    def __init__(self, salon, client):
        from apps.bot.routers import BookingStateValues

        self.partner = salon["partner"]
        self.client = client
        self.state = BookingStateValues()
        self.reply = None

    def tap(self, data):
        from apps.bot.routers import BookingStateValues, _booking_reply_from_callback_data

        result = _booking_reply_from_callback_data(
            partner=self.partner,
            client_profile=self.client,
            data=data,
            selected_service_ids=self.state.selected_service_ids,
            summary_signature=self.state.summary_signature,
            client_comment=self.state.client_comment,
            master_token=self.state.master_token,
        )
        self._keep(result, BookingStateValues)
        return result

    def type_comment(self, text):
        from apps.bot.routers import BookingStateValues, _booking_reply_from_comment_input

        result = _booking_reply_from_comment_input(
            partner=self.partner,
            client_profile=self.client,
            booking_state=self.state,
            text=text,
        )
        self._keep(result, BookingStateValues)
        return result

    def _keep(self, result, state_class):
        previous = self.state
        self.state = state_class(
            selected_service_ids=result.selected_service_ids,
            summary_signature=result.summary_signature,
            client_comment=(
                previous.client_comment if result.client_comment is None else result.client_comment
            ),
            pending_start_at=result.pending_start_at,
            date_source=result.date_source,
            master_token=(
                previous.master_token if result.master_token is None else result.master_token
            ),
            pending_master_token=result.pending_master_token,
        )
        self.reply = result.reply

    def buttons(self):
        markup = self.reply.reply_markup
        return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]

    def callbacks(self, prefix):
        return [data for _text, data in self.buttons() if data.startswith(prefix)]


def _flow_settings(salon, **values):
    from apps.schedule.services import update_schedule_settings

    update_schedule_settings(actor=salon["owner"], partner=salon["partner"], **values)


def _anna_cuts_for_550(salon):
    anna = create_master(actor=salon["owner"], partner=salon["partner"], name="Anna")
    set_master_service_terms(
        actor=salon["owner"],
        master=anna,
        terms=[
            MasterServiceTermsInput(
                service_id=salon["service"].id, is_offered=True, price_amount=55_000
            ),
            MasterServiceTermsInput(service_id=salon["second_service"].id, is_offered=False),
        ],
    )
    _hours(salon, anna, (15, 0), (18, 0))
    return anna


@pytest.mark.django_db
def test_bot_service_first_salon_asks_for_the_master_before_the_calendar(salon):
    from apps.appointments.models import Appointment
    from apps.bot.booking import master_token

    anna = _anna_cuts_for_550(salon)
    flow = _BotFlow(salon, _client(salon))
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap("bk:sum:1")
    flow.tap("bk:dates:1")
    # Both masters cut hair; each shows their own total, and "any" comes first.
    assert flow.callbacks("bk:master:") == [
        "bk:master:any",
        f"bk:master:{master_token(salon['resource'])}",
        f"bk:master:{master_token(anna)}",
    ]
    assert any("Anna" in text and "550" in text for text, _ in flow.buttons())

    flow.tap(f"bk:master:{master_token(anna)}")
    assert flow.state.master_token == master_token(anna)
    assert "Anna" in flow.reply.text
    assert "bk:masters:1" in flow.callbacks("bk:masters")
    (first_date, *_rest) = flow.callbacks("bk:slots:")
    flow.tap(first_date)
    finals = flow.callbacks("bk:final:")
    assert finals and all(data.endswith(f":{master_token(anna)}") for data in finals)
    flow.tap(finals[0])
    assert "Anna" in flow.reply.text and "550" in flow.reply.text

    (create,) = flow.callbacks("bk:create:")
    result = flow.tap(create)
    assert result.complete is True
    appointment = Appointment.objects.get(client_profile=flow.client)
    assert appointment.booking_resource_id == anna.id
    assert appointment.total_amount == 55_000
    assert "Anna" in result.reply.text


@pytest.mark.django_db
def test_bot_changing_services_in_service_first_order_drops_the_master(salon):
    from apps.bot.booking import master_token

    anna = _anna_cuts_for_550(salon)
    flow = _BotFlow(salon, _client(salon))
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap("bk:sum:1")
    flow.tap(f"bk:master:{master_token(anna)}")
    assert flow.state.master_token == master_token(anna)
    # Anna does not colour: adding it means choosing the master again.
    flow.tap(f"bk:toggle:{salon['second_service'].id.hex}:1")
    assert flow.state.master_token == ""
    flow.tap("bk:sum:1")
    flow.tap("bk:dates:1")
    assert flow.callbacks("bk:master:") == [f"bk:master:{master_token(salon['resource'])}"]
    # A stale button for Anna is answered with the list again, not her calendar.
    flow.tap(f"bk:master:{master_token(anna)}")
    assert flow.state.master_token == ""
    assert flow.callbacks("bk:master:") == [f"bk:master:{master_token(salon['resource'])}"]


@pytest.mark.django_db
def test_bot_any_master_books_the_master_shown_on_the_slot(salon):
    from apps.appointments.models import Appointment
    from apps.bot.booking import master_token

    anna = _anna_cuts_for_550(salon)
    flow = _BotFlow(salon, _client(salon))
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap("bk:sum:1")
    flow.tap("bk:master:any")
    date = salon["tomorrow"].strftime("%Y%m%d")
    flow.tap(f"bk:slots:{date}:1:n")
    by_label = dict(flow.buttons())
    while not any(text.startswith("15:00") for text in by_label):
        (next_page,) = [data for text, data in flow.buttons() if text == ">"]
        flow.tap(next_page)  # the slot list pages through the day
        by_label |= dict(flow.buttons())
    # 15:00 and later only Anna works; her slot says so and carries her token.
    anna_slot = next(text for text in by_label if text.startswith("15:00"))
    assert anna_slot.endswith("Anna")
    assert by_label[anna_slot].endswith(f":{master_token(anna)}")
    morning = next(text for text in by_label if text.startswith("10:00"))
    assert by_label[morning].endswith(f":{master_token(salon['resource'])}")

    flow.tap(by_label[anna_slot])
    (comment,) = flow.callbacks("bk:comment:")
    flow.tap(comment)
    assert flow.state.pending_master_token == master_token(anna)
    flow.type_comment("Short, please")
    assert "Anna" in flow.reply.text and "Short, please" in flow.reply.text
    (create,) = flow.callbacks("bk:create:")
    flow.tap(create)
    appointment = Appointment.objects.get(client_profile=flow.client)
    assert appointment.booking_resource_id == anna.id
    assert appointment.client_comment == "Short, please"


@pytest.mark.django_db
def test_bot_master_first_salon_starts_with_masters_and_their_own_services(salon):
    from apps.bot.booking import build_booking_start_reply, master_token

    anna = _anna_cuts_for_550(salon)
    _flow_settings(salon, booking_flow="master_first", offer_any_master=False)
    flow = _BotFlow(salon, _client(salon))
    flow.reply = build_booking_start_reply(partner=salon["partner"], language="en")
    assert flow.callbacks("bk:master:") == [
        f"bk:master:{master_token(salon['resource'])}",
        f"bk:master:{master_token(anna)}",
    ]
    # The menu's "Book" opens the masters until one is chosen.
    flow.tap("bk:cat:1")
    assert flow.callbacks("bk:master:")

    flow.tap(f"bk:master:{master_token(anna)}")
    (category,) = flow.callbacks("bk:svc:")
    flow.tap(category)
    assert flow.callbacks("bk:toggle:") == [f"bk:toggle:{salon['service'].id.hex}:1"]
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    assert flow.state.master_token == master_token(anna)
    flow.tap("bk:sum:1")
    assert "Anna" in flow.reply.text and "550" in flow.reply.text
    flow.tap("bk:dates:1")
    assert flow.callbacks("bk:slots:")
    assert not flow.callbacks("bk:master:")

    # Starting over forgets the master and shows the list again.
    flow.tap("bk:restart:1")
    assert flow.state.master_token == ""
    assert flow.state.selected_service_ids == ()
    assert flow.callbacks("bk:master:")
    with pytest.raises(ValidationError):
        flow.tap("bk:master:any")  # not offered by this salon


@pytest.mark.django_db
def test_bot_master_first_keeps_services_the_new_master_also_does(salon):
    from apps.bot.booking import master_token

    anna = _anna_cuts_for_550(salon)
    _flow_settings(salon, booking_flow="master_first")
    flow = _BotFlow(salon, _client(salon))
    flow.tap(f"bk:master:{master_token(salon['resource'])}")
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap("bk:masters:1")
    assert ("←" in flow.buttons()[-1][0]) or flow.buttons()[-1][1] == "bk:sum:1"
    flow.tap(f"bk:master:{master_token(anna)}")
    assert flow.state.selected_service_ids == (salon["service"].id,)
    assert "550" in flow.reply.text
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap(f"bk:master:{master_token(salon['resource'])}")
    flow.tap(f"bk:svc:{salon['second_service'].category_id.hex}:1")
    flow.tap(f"bk:toggle:{salon['second_service'].id.hex}:1")
    # Anna does not colour, so choosing her starts the services again.
    flow.tap(f"bk:master:{master_token(anna)}")
    assert flow.state.selected_service_ids == ()


@pytest.mark.django_db
def test_bot_solo_master_sees_no_master_step(salon):
    from apps.bot.booking import build_booking_start_reply

    flow = _BotFlow(salon, _client(salon))
    flow.reply = build_booking_start_reply(partner=salon["partner"], language="en")
    assert flow.callbacks("bk:svc:")
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap("bk:sum:1")
    flow.tap("bk:dates:1")
    assert flow.callbacks("bk:slots:")
    assert not flow.callbacks("bk:master")
    date = salon["tomorrow"].strftime("%Y%m%d")
    flow.tap(f"bk:slots:{date}:1:n")
    assert all(data.count(":") == 3 for data in flow.callbacks("bk:final:"))
    # The next page of times opens (it used to be read as an invalid callback).
    (next_page,) = [data for text, data in flow.buttons() if text == ">"]
    assert next_page == f"bk:slots:{date}:2:n"
    flow.tap(next_page)
    assert flow.callbacks("bk:final:")
    for data in ("bk:masters:1", "bk:master:any"):
        with pytest.raises(ValidationError):
            flow.tap(data)


@pytest.mark.django_db
def test_bot_refuses_unknown_switched_off_or_other_salons_masters(salon):
    from apps.bot.booking import master_token

    other = _partner("Fifth Salon", bot_id=760005)
    anna = _anna_cuts_for_550(salon)
    off = create_master(actor=salon["owner"], partner=salon["partner"], name="Off")
    update_master(
        actor=salon["owner"], master=off, name="Off", description="", sort_order=9, is_active=False
    )
    flow = _BotFlow(salon, _client(salon))
    flow.tap(f"bk:toggle:{salon['service'].id.hex}:1")
    flow.tap("bk:sum:1")
    for token in (master_token(other["resource"]), master_token(off), "zz", "0" * 12):
        with pytest.raises(ValidationError):
            flow.tap(f"bk:master:{token}")
    flow.tap(f"bk:master:{master_token(anna)}")
    date = salon["tomorrow"].strftime("%Y%m%d")
    flow.tap(f"bk:slots:{date}:1:n")
    final = flow.callbacks("bk:final:")[0]
    with pytest.raises(ValidationError):
        flow.tap(final.rsplit(":", 1)[0] + ":any")


def _bind_master_contact(salon, user_id=870001):
    from apps.bot.services import bind_master_contact_from_start_payload, create_master_contact_link

    identity = upsert_telegram_identity(telegram_user_id=user_id, first_name="Owner")
    link = create_master_contact_link(actor=salon["owner"], partner=salon["partner"])
    bind_master_contact_from_start_payload(
        partner=salon["partner"], start_payload=link.start_payload, telegram_identity=identity
    )


def _book(salon, master, client, hour=15):
    from apps.appointments.client_booking import confirm_client_booking

    return confirm_client_booking(
        partner=salon["partner"],
        client_profile=client,
        selected_service_ids=[salon["service"].id],
        start_at=datetime.combine(salon["tomorrow"], time(hour, 0), tzinfo=salon["zone"]),
        booking_resource=master,
    ).appointment


def _delivered_text(monkeypatch, notification):
    from apps.bot import delivery
    from apps.notifications.services import DeliveryResult

    sent = []
    monkeypatch.setattr(
        delivery,
        "_send_payload",
        lambda payload: sent.append(payload) or DeliveryResult(success=True),
    )
    assert delivery.deliver_scheduled_notification(notification).success
    (payload,) = sent
    return payload.text


def _notification(salon, appointment, kind, client=None):
    from django.utils import timezone

    from apps.notifications.models import ScheduledNotification

    return ScheduledNotification.objects.create(
        partner=salon["partner"],
        client_profile=client,
        appointment=appointment,
        type=kind,
        due_at=timezone.now(),
        idempotency_key=f"salon-test-{kind}-{appointment.id}",
    )


@pytest.mark.django_db
def test_salon_notifications_name_the_master_for_client_and_owner(salon, monkeypatch):
    from apps.bot.services import set_partner_template_override
    from apps.notifications.models import ScheduledNotification

    anna = _anna_cuts_for_550(salon)
    _bind_master_contact(salon)
    client = _client(salon)
    appointment = _book(salon, anna, client)
    Type = ScheduledNotification.Type

    for kind, recipient in (
        (Type.CLIENT_APPOINTMENT_CREATED, client),
        (Type.CLIENT_APPOINTMENT_REMINDER, client),
        (Type.MASTER_CLIENT_BOOKED_APPOINTMENT, client),
    ):
        text = _delivered_text(monkeypatch, _notification(salon, appointment, kind, recipient))
        assert text.endswith("\n\nМайстер: Anna"), (kind, text)

    # A barbershop renames the line in Content; every message follows.
    set_partner_template_override(
        actor=salon["owner"],
        partner=salon["partner"],
        key="appointment.master_line",
        language="uk",
        body="Ваш барбер: {master_name}",
    )
    appointment.refresh_from_db()
    text = _delivered_text(
        monkeypatch,
        _notification(salon, appointment, Type.CLIENT_BOOKING_REQUEST_CONFIRMED, client),
    )
    assert text.endswith("\n\nВаш барбер: Anna")


@pytest.mark.django_db
def test_solo_master_notifications_and_digest_stay_unchanged(salon, monkeypatch):
    from apps.notifications.models import ScheduledNotification

    _bind_master_contact(salon)
    client = _client(salon)
    appointment = _book(salon, salon["resource"], client, hour=10)
    text = _delivered_text(
        monkeypatch,
        _notification(
            salon, appointment, ScheduledNotification.Type.CLIENT_APPOINTMENT_CREATED, client
        ),
    )
    assert "Майстер" not in text
    from apps.bot.delivery import _digest_line

    assert _digest_line(appointment).endswith("Cut")


@pytest.mark.django_db
def test_salon_morning_digest_and_bot_appointments_show_the_master(salon, monkeypatch):
    from django.utils import timezone

    from apps.bot.profile import build_appointment_details_reply, build_future_appointments_reply
    from apps.notifications.models import ScheduledNotification

    anna = _anna_cuts_for_550(salon)
    _bind_master_contact(salon)
    client = _client(salon)
    appointment = _book(salon, anna, client)

    digest = ScheduledNotification.objects.create(
        partner=salon["partner"],
        type=ScheduledNotification.Type.MASTER_MORNING_DIGEST,
        due_at=datetime.combine(salon["tomorrow"], time(8, 0), tzinfo=salon["zone"]),
        idempotency_key="salon-test-digest",
    )
    assert digest.due_at > timezone.now()
    text = _delivered_text(monkeypatch, digest)
    assert "15:00 - Olena: Cut · Anna" in text

    listing = build_future_appointments_reply(partner=salon["partner"], client_profile=client)
    assert "Cut · Anna ·" in listing.text
    details = build_appointment_details_reply(
        partner=salon["partner"],
        client_profile=client,
        appointment_id=appointment.id,
        return_action="future",
    )
    assert "Майстер: Anna" in details.text
