"""Master endpoints of the App API run the same services and rules as the master bot."""

import json
from datetime import datetime, time, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.appointments.actions import appointment_actions
from apps.appointments.client_booking import reschedule_client_appointment
from apps.appointments.models import Appointment, AppointmentProposal
from apps.appointments.services import (
    AppointmentServiceItemInput,
    create_manual_appointment,
    create_requested_appointment,
)
from apps.clients.services import (
    create_manual_client_profile,
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.finance.models import Penalty
from apps.finance.selectors import penalties_fingerprint
from apps.finance.services import create_penalty, update_penalty_settings
from apps.schedule.services import update_schedule_settings
from tests.app_api_support import Api, _login, _partner, login_master, token_keys  # noqa: F401


@pytest.fixture
def ctx():
    context = _partner("Master Api A", bot_id=710001)
    identity = upsert_telegram_identity(telegram_user_id=770001, first_name="Iryna")
    context["client"] = resolve_client_profile_for_telegram_identity(
        partner=context["partner"],
        telegram_identity=identity,
    )
    return context


@pytest.fixture
def master(client, ctx):
    return login_master(client, ctx, user_id=771001)


def _at(ctx, *, days: int, hour: int) -> datetime:
    return datetime.combine(
        ctx["tomorrow"] + timedelta(days=days), time(hour, 0), tzinfo=ctx["zone"]
    )


def _booking(ctx, *, start_at, client=None) -> Appointment:
    return create_manual_appointment(
        actor=ctx["owner"],
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=client or ctx["client"],
        start_at=start_at,
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )


def _request(ctx, *, start_at) -> Appointment:
    return create_requested_appointment(
        actor=None,
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=ctx["client"],
        start_at=start_at,
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )


@pytest.mark.django_db
def test_master_sees_summary_calendar_and_lists(master, ctx):
    request = _request(ctx, start_at=_at(ctx, days=0, hour=11))
    booking = _booking(ctx, start_at=_at(ctx, days=1, hour=10))

    summary = master.get("/master/summary").json()
    assert summary["request_count"] == 1
    assert summary["tomorrow_count"] == 1

    week = master.get("/master/calendar", view="week", date=ctx["tomorrow"].isoformat())
    assert week.status_code == 200, week.content
    entries = [entry for day in week.json()["days"] for entry in day["entries"]]
    kinds = {entry["kind"] for entry in entries}
    assert {"availability", "appointment"} <= kinds
    shown = {entry["id"]: entry for entry in entries if entry["kind"] == "appointment"}
    assert shown[str(booking.id)]["client_name"] == "Iryna"
    assert shown[str(booking.id)]["service_names"] == ["Cut"]
    assert shown[str(request.id)]["status"] == "requested"
    assert all(entry["editable"] for entry in entries if entry["kind"] == "availability")

    day = master.get("/master/calendar", view="day", date=ctx["tomorrow"].isoformat()).json()
    assert day["period_start"] == day["period_end"] == ctx["tomorrow"].isoformat()
    assert master.get("/master/calendar", view="year").status_code == 400

    requests = master.get("/master/appointments", period="requests").json()
    assert [item["id"] for item in requests["items"]] == [str(request.id)]
    upcoming = master.get("/master/appointments", period="upcoming").json()
    assert {item["id"] for item in upcoming["items"]} == {str(request.id), str(booking.id)}


@pytest.mark.django_db
def test_client_and_other_partners_cannot_use_master_endpoints(client, master, ctx):
    client_api = Api(client, _login(client, ctx, user_id=770001))
    assert client_api.get("/master/summary").json()["code"] == "not_a_master"

    other = _partner("Master Api B", bot_id=710002)
    other_client = create_manual_client_profile(
        actor=other["owner"],
        partner=other["partner"],
        name="Stranger",
    )
    theirs = _booking(other, start_at=_at(other, days=1, hour=10), client=other_client)
    assert master.get(f"/master/appointments/{theirs.id}").status_code == 404
    response = master.post(
        f"/master/appointments/{theirs.id}/status", {"target": "cancelled_by_master"}
    )
    assert response.status_code == 404
    theirs.refresh_from_db()
    assert theirs.status == Appointment.Status.CONFIRMED


@pytest.mark.django_db
def test_master_confirms_and_declines_requests_with_the_bot_rules(master, ctx):
    first = _request(ctx, start_at=_at(ctx, days=0, hour=10))
    second = _request(ctx, start_at=_at(ctx, days=1, hour=12))

    detail = master.get(f"/master/appointments/{first.id}").json()
    assert detail["actions"]["status_targets"] == list(appointment_actions(first).status_targets)
    assert detail["actions"]["can_propose_time"] is True

    confirmed = master.post(f"/master/appointments/{first.id}/status", {"target": "confirmed"})
    assert confirmed.status_code == 200, confirmed.content
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["actions"]["status_targets"] == ["cancelled_by_master"]

    declined = master.post(
        f"/master/appointments/{second.id}/status",
        {"target": "cancelled_by_master", "reason": "Fully booked that day"},
    )
    assert declined.json()["client_visible_reason"] == "Fully booked that day"
    # Completing a future booking is not offered, so it is refused.
    refused = master.post(f"/master/appointments/{first.id}/status", {"target": "completed"})
    assert refused.status_code == 400
    assert refused.json()["code"] == "validation_error"


@pytest.mark.django_db
def test_master_proposes_times_and_withdraws_the_proposal(master, ctx):
    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))

    dates = master.get(f"/master/appointments/{booking.id}/times/dates").json()
    slots = master.get(
        f"/master/appointments/{booking.id}/times/slots",
        date=dates["dates"][-1]["date"],
    ).json()["slots"]
    body = {"start_ats": [slots[0]["start_at"], slots[1]["start_at"]]}
    created = master.post(f"/master/appointments/{booking.id}/times", body, key="times-key-0001")
    assert created.status_code == 201, created.content
    again = master.post(f"/master/appointments/{booking.id}/times", body, key="times-key-0001")
    assert again.status_code == 201
    assert AppointmentProposal.objects.filter(appointment=booking).count() == 1
    proposal = created.json()["master_proposal"]
    assert [option["start_at"] for option in proposal["options"]] == body["start_ats"]
    too_many = master.post(
        f"/master/appointments/{booking.id}/times",
        {"start_ats": [slot["start_at"] for slot in slots[:6]]},
        key="times-key-0002",
    )
    assert too_many.status_code == 400

    withdrawn = master.post(f"/master/proposals/{proposal['id']}/withdraw")
    assert withdrawn.status_code == 200
    assert withdrawn.json()["master_proposal"] is None
    stale = master.post(f"/master/proposals/{proposal['id']}/withdraw")
    assert (stale.status_code, stale.json()["code"]) == (409, "proposal_outdated")


@pytest.mark.django_db
def test_master_answers_the_clients_reschedule_request(master, ctx):
    update_schedule_settings(actor=ctx["owner"], partner=ctx["partner"], confirmation_mode="manual")
    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))
    new_start = _at(ctx, days=2, hour=12)
    reschedule_client_appointment(
        partner=ctx["partner"],
        client_profile=ctx["client"],
        appointment=booking,
        start_at=new_start,
    )
    request = master.get(f"/master/appointments/{booking.id}").json()["client_request"]
    assert request is not None

    accepted = master.post(f"/master/proposals/{request['id']}/accept")
    assert accepted.status_code == 200, accepted.content
    assert datetime.fromisoformat(accepted.json()["start_at"]) == new_start
    assert accepted.json()["client_request"] is None
    stale = master.post(f"/master/proposals/{request['id']}/decline")
    assert (stale.status_code, stale.json()["code"]) == (409, "request_outdated")


@pytest.mark.django_db
def test_penalties_corrections_and_waivers_follow_the_shared_rules(master, ctx):
    update_penalty_settings(actor=ctx["owner"], partner=ctx["partner"], penalties_enabled=True)
    visit = _booking(
        ctx, start_at=(timezone.now() - timedelta(hours=3)).replace(second=0, microsecond=0)
    )

    no_show = master.post(f"/master/appointments/{visit.id}/status", {"target": "no_show"})
    assert no_show.status_code == 200, no_show.content
    offers = {offer["reason"] for offer in no_show.json()["actions"]["penalty_offers"]}
    assert offers == {"no_show"}
    charged = master.post(f"/master/appointments/{visit.id}/penalties", {"reason": "no_show"})
    assert charged.status_code == 200, charged.content
    assert charged.json()["actions"]["penalty_offers"] == []
    twice = master.post(f"/master/appointments/{visit.id}/penalties", {"reason": "no_show"})
    assert twice.status_code == 400

    corrected = master.post(
        f"/master/appointments/{visit.id}/correct-status",
        {"target": "completed", "reason": "She came late, not absent"},
    )
    assert corrected.status_code == 200, corrected.content
    outdated = corrected.json()["actions"]["outdated_penalties"]
    assert [item["reason"] for item in outdated] == ["no_show"]
    waived = master.post(f"/master/penalties/{outdated[0]['id']}/waive-outdated")
    assert waived.status_code == 200, waived.content
    assert waived.json()["actions"]["outdated_penalties"] == []
    assert Penalty.objects.get(id=outdated[0]["id"]).status == Penalty.Status.WAIVED
    missing_reason = master.post(
        f"/master/appointments/{visit.id}/correct-status",
        {"target": "no_show", "reason": ""},
    )
    assert missing_reason.status_code == 400


@pytest.mark.django_db
def test_debts_are_added_only_as_shown_and_then_marked_paid(master, ctx):
    update_penalty_settings(actor=ctx["owner"], partner=ctx["partner"], penalties_enabled=True)
    debt = create_penalty(
        actor=ctx["owner"],
        partner=ctx["partner"],
        client_profile=ctx["client"],
        reason=Penalty.Reason.NO_SHOW,
        amount=5_000,
    )
    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))
    actions = master.get(f"/master/appointments/{booking.id}").json()["actions"]
    assert [item["id"] for item in actions["applicable_debts"]] == [str(debt.id)]
    assert actions["debts_fingerprint"] == penalties_fingerprint([debt])

    stale = master.post(f"/master/appointments/{booking.id}/debts", {"fingerprint": "00000000"})
    assert (stale.status_code, stale.json()["code"]) == (409, "debts_changed")
    applied = master.post(
        f"/master/appointments/{booking.id}/debts",
        {"fingerprint": actions["debts_fingerprint"]},
    )
    assert applied.status_code == 200, applied.content
    assert applied.json()["penalties_total_amount"] == 5_000
    assert applied.json()["actions"]["applied_penalty_amount"] == 5_000

    paid = master.post(f"/master/appointments/{booking.id}/penalties/settle")
    assert paid.status_code == 200
    debt.refresh_from_db()
    assert debt.status == Penalty.Status.PAID


@pytest.mark.django_db
def test_changes_are_proposed_to_reachable_clients_and_saved_for_others(master, ctx):
    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))
    lines = master.get(f"/master/appointments/{booking.id}").json()["lines"]
    changed = [{**lines[0], "price_amount": 45_000}]
    proposed = master.post(
        f"/master/appointments/{booking.id}/changes",
        {"lines": changed, "comment": "", "message": "New price list"},
        key="change-key-0001",
    )
    assert proposed.status_code == 201, proposed.content
    assert proposed.json()["proposed"] is True
    assert proposed.json()["appointment"]["service_total_amount"] == 40_000
    option = proposed.json()["appointment"]["master_proposal"]["options"][0]
    assert option["service_total_amount"] == 45_000

    manual_client = create_manual_client_profile(
        actor=ctx["owner"],
        partner=ctx["partner"],
        name="Walk-in",
    )
    walk_in = _booking(ctx, start_at=_at(ctx, days=1, hour=10), client=manual_client)
    services = master.get("/master/services").json()
    saved = master.post(
        f"/master/appointments/{walk_in.id}/changes",
        {
            "lines": [
                {**services[0], "service_id": services[0]["id"], "price_amount": 30_000},
                {
                    "service_id": None,
                    "name": "Styling",
                    "price_amount": 10_000,
                    "duration_minutes": 30,
                },
            ],
            "comment": "Two services",
        },
        key="change-key-0002",
    )
    assert saved.status_code == 201, saved.content
    assert saved.json()["proposed"] is False
    assert saved.json()["appointment"]["service_total_amount"] == 40_000
    assert [line["name"] for line in saved.json()["appointment"]["lines"]] == ["Cut", "Styling"]


@pytest.mark.django_db
def test_private_note_is_saved_for_the_master_only(master, ctx):
    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))
    saved = master.put(f"/master/appointments/{booking.id}/note", {"note": "Prefers short"})
    assert saved.status_code == 200
    assert saved.json()["private_note"] == "Prefers short"
    booking.refresh_from_db()
    assert booking.private_master_note == "Prefers short"


def _example(schema: dict, components: dict):
    """A minimal valid value for a JSON schema from the exported OpenAPI document."""

    if "$ref" in schema:
        return _example(components[schema["$ref"].rsplit("/", 1)[-1]], components)
    if "anyOf" in schema:
        return _example(schema["anyOf"][0], components)
    kind = schema.get("type")
    if kind == "object":
        return {
            name: _example(schema["properties"][name], components)
            for name in schema.get("required", [])
        }
    if kind == "array":
        return [_example(schema["items"], components)]
    if kind == "integer":
        return max(1, schema.get("minimum", 1))
    if kind == "boolean":
        return False
    return "x"


@pytest.mark.django_db
def test_every_master_endpoint_refuses_a_client(client, ctx):
    from apps.app_api.api import openapi_schema

    schema = openapi_schema()
    components = schema["components"]["schemas"]
    client_api = Api(client, _login(client, ctx, user_id=770001))
    checked = 0
    for path, operations in schema["paths"].items():
        if not path.startswith("/api/app/v1/master/"):
            continue
        url = path.replace("/api/app/v1", "")
        for name in ("appointment_id", "proposal_id", "penalty_id", "window_id"):
            url = url.replace(f"{{{name}}}", "00000000-0000-0000-0000-000000000001")
        url = url.replace("{blocked_time_id}", "00000000-0000-0000-0000-000000000001")
        url = url.replace("{template_id}", "00000000-0000-0000-0000-000000000001")
        for method, operation in operations.items():
            query = "&".join(
                f"{parameter['name']}=x"
                for parameter in operation.get("parameters", [])
                if parameter["in"] == "query" and parameter.get("required")
            )
            target = f"/api/app/v1{url}" + (f"?{query}" if query else "")
            body = None
            content = operation.get("requestBody", {}).get("content", {})
            if "application/json" in content:
                body = _example(content["application/json"]["schema"], components)
            if method in ("get", "delete"):
                response = getattr(client_api.client, method)(target, **client_api.headers)
            else:
                response = getattr(client_api.client, method)(
                    target,
                    data=json.dumps(body or {}),
                    content_type="application/json",
                    HTTP_IDEMPOTENCY_KEY="role-check-key-01",
                    **client_api.headers,
                )
            assert (response.status_code, response.json()["code"]) == (403, "not_a_master"), (
                method,
                url,
                response.content,
            )
            checked += 1
    assert checked >= 25


@pytest.mark.django_db
def test_other_partners_proposals_penalties_and_blocked_time_are_not_found(master, ctx):
    other = _partner("Master Api C", bot_id=710003)
    stranger = create_manual_client_profile(
        actor=other["owner"],
        partner=other["partner"],
        name="Stranger",
    )
    update_penalty_settings(actor=other["owner"], partner=other["partner"], penalties_enabled=True)
    penalty = create_penalty(
        actor=other["owner"],
        partner=other["partner"],
        client_profile=stranger,
        reason=Penalty.Reason.NO_SHOW,
        amount=1_000,
    )
    identity = upsert_telegram_identity(telegram_user_id=770099, first_name="Taras")
    reachable = resolve_client_profile_for_telegram_identity(
        partner=other["partner"],
        telegram_identity=identity,
    )
    theirs = _booking(other, start_at=_at(other, days=1, hour=10), client=reachable)
    from apps.appointments.proposals import propose_appointment_times

    proposal = propose_appointment_times(
        actor=other["owner"],
        appointment=theirs,
        start_ats=[_at(other, days=2, hour=11)],
    )
    from apps.schedule.services import create_blocked_time

    blocked = create_blocked_time(
        actor=other["owner"],
        partner=other["partner"],
        booking_resource=other["resource"],
        start_at=_at(other, days=3, hour=10),
        end_at=_at(other, days=3, hour=11),
    )

    assert master.post(f"/master/proposals/{proposal.id}/withdraw").status_code == 404
    assert master.post(f"/master/proposals/{proposal.id}/accept").status_code == 404
    assert master.post(f"/master/penalties/{penalty.id}/waive-outdated").status_code == 404
    assert master.delete(f"/master/schedule/blocked/{blocked.id}").status_code == 404
    proposal.refresh_from_db()
    assert proposal.status == AppointmentProposal.Status.PENDING


@pytest.mark.django_db
def test_master_who_lost_access_cannot_read_either(client, master, ctx):
    from apps.accounts.models import PartnerMembership, User

    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))
    master_user = ctx["owner"]
    User.objects.filter(id=master_user.id).update(is_active=False)
    for path in ("/master/summary", "/master/calendar", f"/master/appointments/{booking.id}"):
        response = master.get(path)
        assert (response.status_code, response.json()["code"]) == (403, "not_a_master"), path

    User.objects.filter(id=master_user.id).update(is_active=True)
    PartnerMembership.objects.filter(user=master_user, partner=ctx["partner"]).update(
        is_active=False
    )
    assert master.get(f"/master/appointments/{booking.id}").status_code == 403
    relogin = Api(client, _login(client, ctx, user_id=771001))
    assert "master" not in relogin.get("/me").json()["roles"]


@pytest.mark.django_db
def test_change_lines_use_the_active_catalog_of_this_partner(master, ctx):
    from apps.catalog.models import Service
    from apps.catalog.services import create_service

    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))
    retired = create_service(
        actor=ctx["owner"],
        partner=ctx["partner"],
        category=ctx["service"].category,
        name="Old perm",
        price_amount=90_000,
        duration_minutes=120,
    )
    Service.objects.filter(id=retired.id).update(is_active=False)
    other = _partner("Master Api D", bot_id=710004)
    line = {"price_amount": 10_000, "duration_minutes": 30}

    def change(service_id, key):
        return master.post(
            f"/master/appointments/{booking.id}/changes",
            {"lines": [{**line, "service_id": service_id}], "comment": ""},
            key=key,
        )

    for service_id, key in (
        (str(retired.id), "line-key-0001"),
        (str(other["service"].id), "line-key-0002"),
        ("not-a-uuid", "line-key-0003"),
    ):
        refused = change(service_id, key)
        assert (refused.status_code, refused.json()["code"]) == (400, "validation_error"), (
            service_id
        )

    # A service hidden after booking may stay on the line it already fills.
    Service.objects.filter(id=ctx["service"].id).update(is_active=False)
    kept = change(str(ctx["service"].id), "line-key-0004")
    assert kept.status_code == 201, kept.content


@pytest.mark.django_db
def test_far_dates_and_reused_keys_are_refused_cleanly(master, ctx):
    booking = _booking(ctx, start_at=_at(ctx, days=0, hour=10))
    for path, params in (
        (f"/master/appointments/{booking.id}/times/slots", {"date": "9999-12-31"}),
        (f"/master/appointments/{booking.id}/times/slots", {"date": "0001-01-01"}),
        ("/master/calendar", {"date": "9999-12-31"}),
    ):
        response = master.get(path, **params)
        assert (response.status_code, response.json()["code"]) == (400, "validation_error")
    far = master.post(
        "/master/schedule/windows",
        {"date": "9999-12-31", "start_time": "10:00", "end_time": "11:00"},
        key="far-window-0001",
    )
    assert far.status_code == 400
    copy = master.post(
        "/master/schedule/copy",
        {"scope": "day", "source_date": "0001-01-01", "target_date": "2027-01-01"},
    )
    assert copy.status_code == 400

    slots = master.get(
        f"/master/appointments/{booking.id}/times/slots",
        date=(ctx["tomorrow"] + timedelta(days=1)).isoformat(),
    ).json()["slots"]
    first = master.post(
        f"/master/appointments/{booking.id}/times",
        {"start_ats": [slots[0]["start_at"]]},
        key="reused-key-0001",
    )
    assert first.status_code == 201
    reused = master.post(
        f"/master/appointments/{booking.id}/times",
        {"start_ats": [slots[1]["start_at"]]},
        key="reused-key-0001",
    )
    assert (reused.status_code, reused.json()["code"]) == (422, "idempotency_key_reused")


@pytest.mark.django_db
def test_outdated_penalty_is_offered_for_waiving_not_as_a_debt_of_its_appointment(master, ctx):
    from apps.appointments.services import transition_appointment_status
    from apps.finance.selectors import debts_applicable_to_appointment
    from apps.finance.services import (
        apply_penalties_to_appointment,
        create_no_show_penalty_for_appointment,
    )

    update_penalty_settings(actor=ctx["owner"], partner=ctx["partner"], penalties_enabled=True)
    started = (timezone.now() - timedelta(hours=3)).replace(second=0, microsecond=0)
    visit = _booking(ctx, start_at=started)
    visit = transition_appointment_status(
        actor=ctx["owner"],
        appointment=visit,
        new_status="no_show",
    )
    penalty = create_no_show_penalty_for_appointment(actor=ctx["owner"], appointment=visit)
    corrected = master.post(
        f"/master/appointments/{visit.id}/correct-status",
        {"target": "completed", "reason": "Came after all"},
    ).json()
    assert [item["id"] for item in corrected["actions"]["outdated_penalties"]] == [str(penalty.id)]
    assert corrected["actions"]["applicable_debts"] == []
    visit.refresh_from_db()
    assert penalty not in debts_applicable_to_appointment(appointment=visit)
    with pytest.raises(ValidationError):
        apply_penalties_to_appointment(actor=ctx["owner"], appointment=visit, penalties=[penalty])

    # Kept, it is still an ordinary debt the client can pay with the next visit.
    later = _booking(ctx, start_at=_at(ctx, days=1, hour=10))
    later_actions = master.get(f"/master/appointments/{later.id}").json()["actions"]
    assert [item["id"] for item in later_actions["applicable_debts"]] == [str(penalty.id)]
