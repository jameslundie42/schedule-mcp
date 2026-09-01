"""Pin the current behaviour of the ``schedule_find_conflicts`` tool.

Like the free-slot suite, this records what v1 does today rather than what it
should do. Boundary conditions are pinned explicitly because the thresholds are
bare comparisons (``< 600``, ``> 4 * 3600``) that a refactor could flip without
anything noticing.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from .gcal_fixtures import DAY, all_day_event, malformed_event, stamp, timed_event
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


def test_only_adjacent_pairs_are_compared(conflicts):
    """PINS A DEFECT NOT IN THE ARCHITECTURE DOC'S LIST.

    The scanner walks the sorted list comparing each event to the *next one
    only*, so an event nested inside a long one hides every later collision with
    it. Offsite runs 09:00-17:00 and genuinely overlaps both Standup and Clinic,
    but only the Standup overlap is reported.
    """
    result = conflicts(
        [
            timed_event("Offsite", "09:00", "17:00"),
            timed_event("Standup", "10:00", "10:30"),
            timed_event("Clinic", "16:00", "16:30"),
        ]
    )

    assert [(o["event_1"], o["event_2"]) for o in result["overlaps"]] == [
        ("Offsite", "Standup")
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

    assert result == "Error checking for conflicts: boom"


# ---------------------------------------------------------------------------
# Defect #3 -- naive all-day parses resolve against the host, not LOCAL_TIMEZONE
# ---------------------------------------------------------------------------

def test_all_day_events_skew_to_the_host_timezone(conflicts, monkeypatch):
    """PINS DEFECT #3.

    ``datetime.fromisoformat("2026-02-17")`` is naive, so ``.astimezone(tz)``
    resolves it against the *host's* zone before converting. With LOCAL_TIMEZONE
    deliberately set to a different offset, the reported start is no longer
    midnight -- silently, and with no way for a caller to tell.
    """
    zone = zone_differing_from_host(datetime.fromisoformat(DAY))
    monkeypatch.setenv("LOCAL_TIMEZONE", zone)

    result = conflicts([all_day_event("Birthday")])

    reported_start = result["long_events"][0]["start"]
    midnight = datetime(2026, 2, 17, tzinfo=ZoneInfo(zone)).isoformat()

    assert reported_start != midnight
    # The span survives the skew intact -- both ends shift by the same amount.
    assert result["long_events"][0]["duration_hours"] == 24.0
