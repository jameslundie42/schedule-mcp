"""Pin ``schedule_week_overview``: the week boundaries and the response shape.

Phase 1 reduced it to calendar events. Phase 3 brought tasks back, on
Nextcloud, alongside the merged events from every account; the task keys
appear only when a task backend exists, which these Google-only tests do not
configure (``test_hub.py`` covers the merged case).
"""

from .gcal_fixtures import DAY, stamp, timed_event

# DAY is a Tuesday, so its week runs Monday the 16th to Sunday the 22nd.
MONDAY = "2026-02-16"
SUNDAY = "2026-02-22"


def test_the_week_runs_monday_to_sunday_around_the_given_date(week_overview):
    result, calls = week_overview([], date=DAY)

    assert result["week_range"] == {"start": MONDAY, "end": SUNDAY}
    assert calls == [{
        "calendar_id": "owner@example.com",
        "time_min": stamp(MONDAY, "00:00"),
        "time_max": stamp("2026-02-23", "00:00"),
    }]


def test_a_monday_anchors_its_own_week(week_overview):
    result, _ = week_overview([], date=MONDAY)

    assert result["week_range"] == {"start": MONDAY, "end": SUNDAY}


def test_a_sunday_belongs_to_the_week_that_precedes_it(week_overview):
    result, _ = week_overview([], date=SUNDAY)

    assert result["week_range"] == {"start": MONDAY, "end": SUNDAY}


def test_events_come_back_normalized_and_counted(week_overview):
    result, _ = week_overview(
        [timed_event("Standup", "09:00", "10:00", location="Room 2")], date=DAY
    )

    assert result["calendar_events"] == [
        {
            "id": "google/owner@example.com/standup",
            "title": "Standup",
            "start": stamp(DAY, "09:00"),
            "end": stamp(DAY, "10:00"),
            "location": "Room 2",
            "calendar": "Personal",
            "source": "google",
        }
    ]
    assert result["summary"] == {"event_count": 1}


def test_without_a_task_backend_the_response_carries_no_task_keys(week_overview):
    """An empty ``overdue_tasks`` would read as 'nothing overdue' rather than
    'no task backend', so the keys are absent, not empty."""
    result, _ = week_overview([], date=DAY)

    assert set(result) == {"week_range", "calendar_events", "overlaps", "summary"}


def test_an_api_failure_returns_an_error_string_rather_than_raising(week_overview):
    result, _ = week_overview(RuntimeError("boom"))

    assert result == "Error building week overview: RuntimeError: boom"
