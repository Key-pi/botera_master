"""Master schedule endpoints of the App API use the schedule services the admin calendar uses."""

from datetime import date, datetime, time, timedelta

import pytest

from apps.appointments.services import AppointmentServiceItemInput, create_manual_appointment
from apps.clients.services import (
    resolve_client_profile_for_telegram_identity,
    upsert_telegram_identity,
)
from apps.schedule.models import AvailabilityWindow, BlockedTime, ScheduleConflictAcknowledgement
from apps.schedule.services import (
    create_availability_template,
    create_availability_template_window,
)
from tests.app_api_support import _partner, login_master, token_keys  # noqa: F401


@pytest.fixture
def ctx():
    context = _partner("Schedule Api A", bot_id=720001)
    identity = upsert_telegram_identity(telegram_user_id=780001, first_name="Oksana")
    context["client"] = resolve_client_profile_for_telegram_identity(
        partner=context["partner"],
        telegram_identity=identity,
    )
    return context


@pytest.fixture
def master(client, ctx):
    return login_master(client, ctx, user_id=781001)


def _day(ctx, offset: int) -> str:
    return (ctx["tomorrow"] + timedelta(days=offset)).isoformat()


def _window_on(ctx, offset: int) -> AvailabilityWindow:
    day = ctx["tomorrow"] + timedelta(days=offset)
    start = datetime.combine(day, time(10, 0), tzinfo=ctx["zone"])
    return AvailabilityWindow.objects.get(partner=ctx["partner"], start_at=start)


@pytest.mark.django_db
def test_master_adds_windows_and_blocked_time_in_local_time(master, ctx):
    body = {"date": _day(ctx, 8), "start_time": "09:00", "end_time": "13:00"}
    created = master.post("/master/schedule/windows", body, key="window-key-0001")
    assert created.status_code == 201, created.content
    again = master.post("/master/schedule/windows", body, key="window-key-0001")
    assert again.json() == created.json()
    window = AvailabilityWindow.objects.get(id=created.json()["id"])
    expected = datetime.combine(ctx["tomorrow"] + timedelta(days=8), time(9, 0), tzinfo=ctx["zone"])
    assert window.start_at == expected

    past = master.post(
        "/master/schedule/windows",
        {"date": "2020-01-01", "start_time": "09:00", "end_time": "10:00"},
        key="window-key-0002",
    )
    assert past.status_code == 400
    backwards = master.post(
        "/master/schedule/windows",
        {"date": _day(ctx, 8), "start_time": "15:00", "end_time": "14:00"},
        key="window-key-0003",
    )
    assert backwards.status_code == 400

    blocked = master.post(
        "/master/schedule/blocked",
        {"date": _day(ctx, 8), "start_time": "11:00", "end_time": "12:00", "reason": "Lunch"},
        key="blocked-key-0001",
    )
    assert blocked.status_code == 201, blocked.content
    day = master.get("/master/calendar", view="day", date=_day(ctx, 8)).json()
    assert [entry["kind"] for entry in day["days"][0]["entries"]] == ["availability", "blocked"]
    assert day["days"][0]["entries"][1]["reason"] == "Lunch"

    removed = master.delete(f"/master/schedule/blocked/{blocked.json()['id']}")
    assert removed.status_code == 204
    assert not BlockedTime.objects.filter(id=blocked.json()["id"]).exists()


@pytest.mark.django_db
def test_window_changes_that_uncover_bookings_need_confirmation(master, ctx):
    window = _window_on(ctx, 1)
    booking = create_manual_appointment(
        actor=ctx["owner"],
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=ctx["client"],
        start_at=datetime.combine(
            window.start_at.astimezone(ctx["zone"]).date(), time(12, 0), tzinfo=ctx["zone"]
        ),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    shorter = {"date": _day(ctx, 1), "start_time": "10:00", "end_time": "11:00"}

    preview = master.get(f"/master/schedule/windows/{window.id}/conflicts", **shorter).json()
    assert [item["id"] for item in preview] == [str(booking.id)]
    refused = master.patch(f"/master/schedule/windows/{window.id}", shorter)
    assert (refused.status_code, refused.json()["code"]) == (409, "confirm_conflicts")
    saved = master.patch(
        f"/master/schedule/windows/{window.id}",
        {**shorter, "confirm_conflicts": True},
    )
    assert saved.status_code == 200, saved.content
    booking.refresh_from_db()
    assert booking.status == "confirmed"

    active = master.get("/master/schedule/conflicts").json()
    assert [item["appointment"]["id"] for item in active] == [str(booking.id)]
    assert active[0]["reasons"] == ["outside_availability"]
    assert master.get("/master/summary").json()["conflict_count"] == 1
    week = master.get("/master/calendar", date=_day(ctx, 1)).json()
    flagged = [
        entry for day in week["days"] for entry in day["entries"] if entry["kind"] == "appointment"
    ]
    assert flagged[0]["has_conflict"] is True

    kept = master.post("/master/schedule/conflicts/keep", {"appointment_ids": [str(booking.id)]})
    assert kept.json()["count"] == 1
    assert master.get("/master/schedule/conflicts").json() == []
    assert [
        item["kept"] for item in master.get("/master/schedule/conflicts", show="kept").json()
    ] == [True]
    reopened = master.post(
        "/master/schedule/conflicts/reopen",
        {"appointment_ids": [str(booking.id)]},
    )
    assert reopened.json()["count"] == 1
    assert not ScheduleConflictAcknowledgement.objects.filter(appointment=booking).exists()
    asked = master.post(
        "/master/schedule/conflicts/request-reschedule",
        {"appointment_ids": [str(booking.id)]},
    )
    assert asked.status_code == 200, asked.content
    assert asked.json() == {"count": 1, "skipped_without_telegram_count": 0}


@pytest.mark.django_db
def test_deleting_a_window_under_a_booking_needs_confirmation(master, ctx):
    window = _window_on(ctx, 2)
    create_manual_appointment(
        actor=ctx["owner"],
        partner=ctx["partner"],
        booking_resource=ctx["resource"],
        client_profile=ctx["client"],
        start_at=window.start_at + timedelta(hours=1),
        service_items=[AppointmentServiceItemInput(service=ctx["service"])],
    )
    refused = master.delete(f"/master/schedule/windows/{window.id}")
    assert refused.status_code == 409
    assert AvailabilityWindow.objects.filter(id=window.id).exists()
    deleted = master.client.delete(
        f"/api/app/v1/master/schedule/windows/{window.id}?confirm_conflicts=true",
        **master.headers,
    )
    assert deleted.status_code == 204
    assert not AvailabilityWindow.objects.filter(id=window.id).exists()
    other = _window_on(ctx, 3)
    assert master.delete(f"/master/schedule/windows/{other.id}").status_code == 204


@pytest.mark.django_db
def test_templates_and_copies_skip_what_already_exists(master, ctx):
    template = create_availability_template(
        actor=ctx["owner"], partner=ctx["partner"], name="Weekdays"
    )
    for weekday in range(5):
        create_availability_template_window(
            actor=ctx["owner"],
            template=template,
            weekday=weekday,
            start_time=time(15, 0),
            end_time=time(18, 0),
        )
    listed = master.get("/master/schedule/templates").json()
    assert listed[0]["name"] == "Weekdays"
    assert len(listed[0]["windows"]) == 5

    week = {"start_date": _day(ctx, 14), "end_date": _day(ctx, 20)}
    applied = master.post(f"/master/schedule/templates/{template.id}/apply", week)
    assert applied.json() == {"created_count": 5}
    assert master.post(f"/master/schedule/templates/{template.id}/apply", week).json() == {
        "created_count": 0
    }

    copy = {"scope": "day", "source_date": _day(ctx, 0), "target_date": _day(ctx, 30)}
    copied = master.post("/master/schedule/copy", copy)
    assert copied.json() == {"availability_created": 1, "blocked_created": 0, "skipped_existing": 0}
    assert master.post("/master/schedule/copy", copy).json()["skipped_existing"] == 1
    same = master.post("/master/schedule/copy", {**copy, "target_date": _day(ctx, 0)})
    assert same.status_code == 400


@pytest.mark.django_db
def test_other_partners_schedule_is_not_found(master, ctx):
    other = _partner("Schedule Api B", bot_id=720002)
    theirs = AvailabilityWindow.objects.filter(partner=other["partner"]).first()
    assert (
        master.patch(
            f"/master/schedule/windows/{theirs.id}",
            {"date": _day(ctx, 1), "start_time": "10:00", "end_time": "11:00"},
        ).status_code
        == 404
    )
    assert master.delete(f"/master/schedule/windows/{theirs.id}").status_code == 404
    assert master.get(f"/master/schedule/windows/{theirs.id}/conflicts").status_code == 404


@pytest.mark.django_db
def test_other_partners_templates_and_conflicts_are_refused(master, ctx):
    other = _partner("Schedule Api C", bot_id=720003)
    template = create_availability_template(
        actor=other["owner"], partner=other["partner"], name="Theirs"
    )
    applied = master.post(
        f"/master/schedule/templates/{template.id}/apply",
        {"start_date": _day(ctx, 14), "end_date": _day(ctx, 20)},
    )
    assert applied.status_code == 404
    stranger = create_manual_appointment(
        actor=other["owner"],
        partner=other["partner"],
        booking_resource=other["resource"],
        client_profile=resolve_client_profile_for_telegram_identity(
            partner=other["partner"],
            telegram_identity=upsert_telegram_identity(telegram_user_id=780099, first_name="T"),
        ),
        start_at=datetime.combine(other["tomorrow"], time(20, 0), tzinfo=other["zone"]),
        service_items=[AppointmentServiceItemInput(service=other["service"])],
    )
    body = {"appointment_ids": [str(stranger.id)]}
    for action in ("keep", "reopen", "request-reschedule"):
        response = master.post(f"/master/schedule/conflicts/{action}", body)
        assert response.status_code == 400, action
    assert not ScheduleConflictAcknowledgement.objects.filter(appointment=stranger).exists()


@pytest.mark.django_db
def test_local_times_follow_the_partner_zone_across_daylight_saving(master, ctx):
    # The last Sunday of March: Kyiv moves from UTC+2 to UTC+3 at 03:00.
    year = ctx["tomorrow"].year + 1
    day = max(
        date(year, 3, 31) - timedelta(days=offset)
        for offset in range(7)
        if (date(year, 3, 31) - timedelta(days=offset)).weekday() == 6
    )
    created = master.post(
        "/master/schedule/windows",
        {"date": day.isoformat(), "start_time": "01:00", "end_time": "06:00"},
        key="dst-window-0001",
    )
    assert created.status_code == 201, created.content
    window = AvailabilityWindow.objects.get(id=created.json()["id"])
    assert window.end_at - window.start_at == timedelta(hours=4)
    expected = datetime.combine(day, time(1, 0), tzinfo=ctx["zone"])
    assert window.start_at == expected
