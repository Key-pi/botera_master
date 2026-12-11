"""Salons, phase 1: several masters under one partner (docs/spec/SALONS_PLAN.md)."""

from datetime import datetime, time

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
