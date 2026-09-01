"""Pin the current behaviour of ``clients.gcal.find_free_slots``.

This is the logic that justifies keeping v1 rather than rewriting it, and until
now nothing protected it. The tests below record what the function does *today*,
bugs included -- see ``test_known_defects.py`` for the behaviour Phase 1 is
meant to replace them with.

Timed-event expectations are literal strings, because Google returns timed
events with an explicit offset and the host cannot influence the parse. The
all-day tests choose LOCAL_TIMEZONE relative to the host instead; see
``support.py`` for why.
"""

from datetime import datetime

import pytest

from schedule_mcp.clients.gcal import find_free_slots

from .gcal_fixtures import DAY, all_day_event, malformed_event, stamp, timed_event
from .support import zone_matching_host


def slot(start: str, end: str, day: str = DAY) -> dict:
    return {"start": stamp(day, start), "end": stamp(day, end)}


# ---------------------------------------------------------------------------
# Defect #1 -- one slot per gap, anchored at the gap start
# ---------------------------------------------------------------------------

def test_empty_day_returns_a_single_slot_not_a_set_of_options(gcal_events):
    """PINS DEFECT #1. A wide-open 12-hour day offers exactly one 08:00 slot."""
    gcal_events([])

    assert find_free_slots(DAY, 60) == [slot("08:00", "09:00")]


def test_a_nine_hour_gap_still_yields_one_slot(gcal_events):
    """PINS DEFECT #1. 09:00-18:00 is free; only the 08:00 slot before it is offered."""
    gcal_events([timed_event("Evening rehearsal", "18:00", "21:00")])

    assert find_free_slots(DAY, 60) == [slot("08:00", "09:00")]


def test_one_slot_emitted_per_gap_anchored_at_the_gap_start(gcal_events):
    """PINS DEFECT #1. Three gaps -> three slots, each pinned to its gap's start."""
    gcal_events(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "15:00", "16:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == [
        slot("08:00", "09:00"),
        slot("10:00", "11:00"),  # the 10:00-15:00 gap fits five options; one is offered
        slot("16:00", "17:00"),
    ]


def test_a_gap_too_short_for_the_duration_is_skipped(gcal_events):
    """The 08:00-09:00 gap cannot hold 120 minutes, so no slot is emitted for it."""
    gcal_events(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "15:00", "16:00"),
        ]
    )

    assert find_free_slots(DAY, 120) == [
        slot("10:00", "12:00"),
        slot("16:00", "18:00"),
    ]


def test_no_slots_when_the_duration_exceeds_the_window(gcal_events):
    gcal_events([])

    assert find_free_slots(DAY, 60 * 13) == []


# ---------------------------------------------------------------------------
# Window bounds and cursor behaviour
# ---------------------------------------------------------------------------

def test_earliest_and_latest_hour_bound_the_search(gcal_events):
    gcal_events([])

    assert find_free_slots(DAY, 60, earliest_hour=10, latest_hour=12) == [
        slot("10:00", "11:00")
    ]


def test_trailing_slot_is_not_offered_past_latest_hour(gcal_events):
    """An event ending at 19:30 leaves 30 minutes, which is not enough for 60."""
    gcal_events([timed_event("Workshop", "10:00", "19:30")])

    assert find_free_slots(DAY, 60) == [slot("08:00", "09:00")]


def test_a_nested_event_does_not_rewind_the_cursor(gcal_events):
    """A short event inside a long one leaves the cursor at the long event's end."""
    gcal_events(
        [
            timed_event("Offsite", "09:00", "12:00"),
            timed_event("Breakout", "10:00", "11:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == [
        slot("08:00", "09:00"),
        slot("12:00", "13:00"),
    ]


def test_events_are_sorted_before_the_walk(gcal_events):
    """Google returns these ordered, but the walker sorts rather than trusting it."""
    gcal_events(
        [
            timed_event("Clinic", "15:00", "16:00"),
            timed_event("Standup", "09:00", "10:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == [
        slot("08:00", "09:00"),
        slot("10:00", "11:00"),
        slot("16:00", "17:00"),
    ]


def test_unparseable_events_are_skipped_not_fatal(gcal_events):
    gcal_events([malformed_event(), timed_event("Standup", "09:00", "10:00")])

    assert find_free_slots(DAY, 60) == [
        slot("08:00", "09:00"),
        slot("10:00", "11:00"),
    ]


def test_free_slots_queries_a_single_day(gcal_events):
    """``find_free_slots`` asks for one day, passing the date as both bounds."""
    calls = gcal_events([])

    find_free_slots(DAY, 60, calendar_id="work@example.com")

    assert calls == [
        {
            "start_date": DAY,
            "end_date": DAY,
            "calendar_id": "work@example.com",
            "max_results": 50,
        }
    ]


# ---------------------------------------------------------------------------
# Defect #2 -- all-day events treated as busy windows spanning the day
# ---------------------------------------------------------------------------

def test_a_single_all_day_event_leaves_zero_free_slots(gcal_events, monkeypatch):
    """PINS DEFECT #2. One birthday and the whole day reads as booked.

    LOCAL_TIMEZONE is matched to the host so the naive-parse skew of defect #3
    is exactly zero here and only defect #2 is under test.
    """
    monkeypatch.setenv(
        "LOCAL_TIMEZONE", zone_matching_host(datetime.fromisoformat(DAY))
    )
    gcal_events([all_day_event("Birthday")])

    assert find_free_slots(DAY, 60) == []


def test_a_multi_day_all_day_event_leaves_zero_free_slots(gcal_events):
    """PINS DEFECT #2, without depending on the host's timezone at all.

    The event spans 2026-02-15 through 2026-02-19. Host offsets range from
    UTC-12 to UTC+14, so however far the naive parse skews the window it still
    covers 2026-02-17 end to end.
    """
    gcal_events([all_day_event("Conference", "2026-02-15", days=5)])

    assert find_free_slots(DAY, 60) == []


def test_an_all_day_event_beats_the_timed_events_around_it(gcal_events, monkeypatch):
    """PINS DEFECT #2. The gaps between real meetings disappear behind the holiday."""
    monkeypatch.setenv(
        "LOCAL_TIMEZONE", zone_matching_host(datetime.fromisoformat(DAY))
    )
    gcal_events(
        [
            all_day_event("Holiday"),
            timed_event("Standup", "09:00", "10:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == []
