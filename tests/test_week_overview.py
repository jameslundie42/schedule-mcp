"""Pin ``schedule_week_overview`` now that it is a single-source tool.

Phase 0 skipped this tool deliberately: it called Notion and was about to lose
half its inputs. Phase 1 removed those inputs, so the reason to skip it is gone
and the week-boundary arithmetic -- the only logic it has left -- is worth
holding still.
"""

from .gcal_fixtures import DAY, stamp, timed_event

# DAY is a Tuesday, so its week runs Monday the 16th to Sunday the 22nd.
MONDAY = "2026-02-16"
SUNDAY = "2026-02-22"


def test_the_week_runs_monday_to_sunday_around_the_given_date(week_overview):
    result, calls = week_overview([], date=DAY)

    assert result["week_range"] == {"start": MONDAY, "end": SUNDAY}
    assert calls == [{"start_date": MONDAY, "end_date": SUNDAY}]


def test_a_monday_anchors_its_own_week(week_overview):
    result, _ = week_overview([], date=MONDAY)

    assert result["week_range"] == {"start": MONDAY, "end": SUNDAY}


def test_a_sunday_belongs_to_the_week_that_precedes_it(week_overview):
    result, _ = week_overview([], date=SUNDAY)

    assert result["week_range"] == {"start": MONDAY, "end": SUNDAY}


def test_events_come_back_slimmed_and_counted(week_overview):
    result, _ = week_overview(
        [timed_event("Standup", "09:00", "10:00", location="Room 2")], date=DAY
    )

    assert result["calendar_events"] == [
        {
            "id": "standup",
            "title": "Standup",
            "start": stamp(DAY, "09:00"),
            "end": stamp(DAY, "10:00"),
            "location": "Room 2",
        }
    ]
    assert result["summary"] == {"event_count": 1}


def test_the_response_carries_no_task_keys(week_overview):
    """Tasks return in a later phase, on a different backend. Until then the
    shape must not promise them -- an empty ``overdue_tasks`` would read as
    'nothing overdue' rather than 'not implemented'."""
    result, _ = week_overview([], date=DAY)

    assert set(result) == {"week_range", "calendar_events", "summary"}


def test_an_api_failure_returns_an_error_string_rather_than_raising(week_overview):
    result, _ = week_overview(RuntimeError("boom"))

    assert result == "Error building week overview: boom"
