"""Pin the behaviour of the ``schedule_find_conflicts`` tool.

Boundary conditions are pinned explicitly because the thresholds are bare
comparisons (``< 600``, ``> 4 * 3600``) that a refactor could flip without
anything noticing.

Phase 1 changed two things here: the scanner compares every overlapping pair
rather than only consecutive ones (defect #9), and events marked Free drop out
of the scan entirely.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from .gcal_fixtures import (
    DAY,
    all_day_event,
    free_all_day_event,
    malformed_event,
    stamp,
    timed_event,
)
from .support import zone_differing_from_host


# ---------------------------------------------------------------------------
# The empty and happy cases
# ---------------------------------------------------------------------------

def test_no_events_is_all_clear(conflicts):
    result = conflicts([])

    assert result == {
        "date_range": {"start": DAY, "end": DAY},
        "overlaps": [],
        "tight_transitions": [],
        "long_events": [],
        "all_clear": True,
    }


def test_comfortably_spaced_events_are_all_clear(conflicts):
    result = conflicts(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "14:00", "15:00"),
        ]
    )

    assert result["all_clear"] is True
    assert result["overlaps"] == []
    assert result["tight_transitions"] == []


# ---------------------------------------------------------------------------
# Overlaps
# ---------------------------------------------------------------------------

def test_overlapping_events_are_reported_with_the_overlapping_span(conflicts):
    result = conflicts(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "09:30", "10:30"),
        ]
    )

    assert result["overlaps"] == [
        {
            "event_1": "Standup",
            "event_2": "Clinic",
            "overlap_start": stamp(DAY, "09:30"),
            "overlap_end": stamp(DAY, "10:00"),
        }
    ]
    assert result["all_clear"] is False


def test_a_nested_event_does_not_hide_later_collisions(conflicts):
    """FIXES DEFECT #9.

    v1 compared each event to the *next one only*, so an event nested inside a
    long one hid every later collision with it. Offsite runs 09:00-17:00 and
    genuinely overlaps both Standup and Clinic; only the Standup overlap was
    reported.
    """
    result = conflicts(
        [
            timed_event("Offsite", "09:00", "17:00"),
            timed_event("Standup", "10:00", "10:30"),
            timed_event("Clinic", "16:00", "16:30"),
        ]
    )

    assert [(o["event_1"], o["event_2"]) for o in result["overlaps"]] == [
        ("Offsite", "Standup"),
        ("Offsite", "Clinic"),
    ]


def test_the_scan_stops_at_the_first_event_that_starts_too_late(conflicts):
    """The list is sorted by start, so once an event begins after this one ends,
    every later event does too. Three disjoint events report nothing."""
    result = conflicts(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Review", "11:00", "12:00"),
            timed_event("Clinic", "14:00", "15:00"),
        ]
    )

    assert result["overlaps"] == []
    assert result["all_clear"] is True


def test_three_way_overlaps_report_every_pair(conflicts):
    result = conflicts(
        [
            timed_event("Offsite", "09:00", "12:00"),
            timed_event("Standup", "10:00", "13:00"),
            timed_event("Clinic", "11:00", "14:00"),
        ]
    )

    assert [(o["event_1"], o["event_2"]) for o in result["overlaps"]] == [
        ("Offsite", "Standup"),
        ("Offsite", "Clinic"),
        ("Standup", "Clinic"),
    ]


# ---------------------------------------------------------------------------
# Tight transitions -- the threshold is `< 600` seconds
# ---------------------------------------------------------------------------

def test_a_five_minute_gap_is_a_tight_transition(conflicts):
    result = conflicts(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "10:05", "11:00"),
        ]
    )

    assert result["tight_transitions"] == [
        {
            "event_1": "Standup",
            "event_1_end": stamp(DAY, "10:00"),
            "event_2": "Clinic",
            "event_2_start": stamp(DAY, "10:05"),
            "gap_minutes": 5.0,
        }
    ]


def test_back_to_back_events_are_tight_not_overlapping(conflicts):
    """A zero-minute gap is not an overlap, because the test is ``s2 < e1``."""
    result = conflicts(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "10:00", "11:00"),
        ]
    )

    assert result["overlaps"] == []
    assert [t["gap_minutes"] for t in result["tight_transitions"]] == [0.0]


def test_exactly_ten_minutes_is_not_tight(conflicts):
    """Boundary. The threshold is ``< 600``, so 600 seconds clears it."""
    result = conflicts(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "10:10", "11:00"),
        ]
    )

    assert result["tight_transitions"] == []
    assert result["all_clear"] is True


# ---------------------------------------------------------------------------
# Long events -- the threshold is `> 4 * 3600` seconds
# ---------------------------------------------------------------------------

def test_an_event_over_four_hours_is_flagged(conflicts):
    result = conflicts([timed_event("Offsite", "09:00", "14:00")])

    assert result["long_events"] == [
        {
            "event": "Offsite",
            "start": stamp(DAY, "09:00"),
            "end": stamp(DAY, "14:00"),
            "duration_hours": 5.0,
        }
    ]


def test_exactly_four_hours_is_not_flagged(conflicts):
    """Boundary. The threshold is ``> 4 * 3600``, so 4 hours exactly clears it."""
    result = conflicts([timed_event("Offsite", "09:00", "13:00")])

    assert result["long_events"] == []


def test_long_events_do_not_affect_all_clear(conflicts):
    """``all_clear`` is computed from overlaps and tight transitions only."""
    result = conflicts([timed_event("Offsite", "09:00", "14:00")])

    assert result["long_events"] != []
    assert result["all_clear"] is True


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def test_events_are_sorted_before_scanning(conflicts):
    result = conflicts(
        [
            timed_event("Clinic", "09:30", "10:30"),
            timed_event("Standup", "09:00", "10:00"),
        ]
    )

    assert [(o["event_1"], o["event_2"]) for o in result["overlaps"]] == [
        ("Standup", "Clinic")
    ]


def test_untitled_events_report_as_no_title(conflicts):
    untitled = timed_event("Standup", "09:00", "14:00")
    del untitled["summary"]

    result = conflicts([untitled])

    assert result["long_events"][0]["event"] == "(no title)"


def test_unparseable_events_are_skipped_not_fatal(conflicts):
    result = conflicts([malformed_event(), timed_event("Offsite", "09:00", "14:00")])

    assert [e["event"] for e in result["long_events"]] == ["Offsite"]


def test_an_api_failure_returns_an_error_string_rather_than_raising(conflicts):
    """Every tool body swallows exceptions into a message; pin that contract."""
    result = conflicts(RuntimeError("boom"))

    assert result == "Error checking for conflicts: RuntimeError: boom"


# ---------------------------------------------------------------------------
# Defect #3 -- all-day events resolve against LOCAL_TIMEZONE, not the host
# ---------------------------------------------------------------------------

def test_an_all_day_event_starts_at_midnight_in_the_configured_timezone(
    conflicts, monkeypatch
):
    """FIXES DEFECT #3.

    ``datetime.fromisoformat("2026-02-17")`` is naive, and v1 handed that
    straight to ``.astimezone(tz)``, which resolves a naive datetime against the
    *host* zone before converting. The reported start was therefore skewed by
    the difference between the host and LOCAL_TIMEZONE -- silently, by a
    different amount on every machine, and with no way for a caller to tell.

    LOCAL_TIMEZONE is deliberately set to a zone the host is not in, so a
    regression cannot pass by coincidence.
    """
    zone = zone_differing_from_host(datetime.fromisoformat(DAY))
    monkeypatch.setenv("LOCAL_TIMEZONE", zone)

    result = conflicts([all_day_event("Vacation")])

    assert result["long_events"][0]["start"] == datetime(
        2026, 2, 17, tzinfo=ZoneInfo(zone)
    ).isoformat()
    assert result["long_events"][0]["duration_hours"] == 24.0


# ---------------------------------------------------------------------------
# Defect #2 -- Free events are not conflicts
# ---------------------------------------------------------------------------

def test_a_free_all_day_event_conflicts_with_nothing(conflicts):
    """A birthday is not an overlap with every meeting on that day, and not a
    marathon session either, so it leaves no trace in any of the three lists."""
    result = conflicts(
        [
            free_all_day_event("Birthday"),
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "14:00", "15:00"),
        ]
    )

    assert result["overlaps"] == []
    assert result["tight_transitions"] == []
    assert result["long_events"] == []
    assert result["all_clear"] is True


def test_a_busy_all_day_event_still_conflicts(conflicts):
    """The other half: a vacation overlaps the meetings booked inside it."""
    result = conflicts(
        [
            all_day_event("Vacation"),
            timed_event("Standup", "09:00", "10:00"),
        ]
    )

    assert [(o["event_1"], o["event_2"]) for o in result["overlaps"]] == [
        ("Vacation", "Standup")
    ]
    assert [e["event"] for e in result["long_events"]] == ["Vacation"]


def test_a_free_timed_event_is_not_a_tight_transition(conflicts):
    """A Free hold butting up against a real meeting is not a transition to
    rush between."""
    result = conflicts(
        [
            timed_event(
                "Tentative hold", "09:00", "10:00", transparency="transparent"
            ),
            timed_event("Clinic", "10:05", "11:00"),
        ]
    )

    assert result["tight_transitions"] == []
    assert result["all_clear"] is True


# ---------------------------------------------------------------------------
# Cancelled events, and series that overlap themselves (both seen live 2026-11-16)
# ---------------------------------------------------------------------------

def test_a_cancelled_event_conflicts_with_nothing(conflicts):
    result = conflicts(
        [
            {**timed_event("Movie", "18:00", "22:30"), "status": "cancelled"},
            timed_event("Net", "20:00", "20:15"),
        ]
    )

    assert result["overlaps"] == []
    assert result["long_events"] == []
    assert result["all_clear"] is True


def _instance(summary, start, end, n):
    # Instances of one recurring series: their own ids, one shared iCalUID.
    return {**timed_event(summary, start, end, event_id=f"room_{n}"), "iCalUID": "room@google.com"}


def test_instances_of_one_series_do_not_overlap_each_other(conflicts):
    result = conflicts([_instance("Room", "09:00", "11:00", 1), _instance("Room", "10:00", "12:00", 2)])

    assert result["overlaps"] == []
    assert result["all_clear"] is True


def test_instances_of_one_series_are_not_a_tight_transition(conflicts):
    result = conflicts([_instance("Room", "09:00", "10:00", 1), _instance("Room", "10:05", "11:00", 2)])

    assert result["tight_transitions"] == []


def test_a_series_still_conflicts_with_other_events(conflicts):
    result = conflicts(
        [
            _instance("Room", "09:00", "11:00", 1),
            _instance("Room", "10:00", "12:00", 2),
            timed_event("Standup", "11:30", "11:45"),
        ]
    )

    assert [(o["event_1"], o["event_2"]) for o in result["overlaps"]] == [("Room", "Standup")]


def test_a_meeting_inside_two_instances_of_a_series_is_listed_once(conflicts):
    result = conflicts(
        [
            _instance("Room", "09:00", "11:00", 1),
            _instance("Room", "10:00", "12:00", 2),
            timed_event("Standup", "10:15", "10:30"),
        ]
    )

    assert [(o["event_1"], o["event_2"]) for o in result["overlaps"]] == [("Room", "Standup")]
