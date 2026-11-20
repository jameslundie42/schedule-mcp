"""Pin the free-slot walk (``domain.logic.free_slots``, reached through the hub).

This is the logic that justified keeping v1 rather than rewriting it. Phase 0
recorded what it did with defects #1 and #2 in place; Phase 1 fixed those, so
the expectations below now describe a walker that offers every slot a gap can
hold and that ignores events marked Free.

Expectations are literal strings throughout. Before Phase 1 the all-day cases
had to choose LOCAL_TIMEZONE relative to the host, because a bare date parsed
to a naive datetime and resolved against the host's zone (defect #3); with that
fixed, an all-day event lands at midnight in LOCAL_TIMEZONE on every machine.
"""


from .support import PRIMARY, calendar_entry, find_free_slots
from .gcal_fixtures import (
    DAY,
    all_day_event,
    free_all_day_event,
    malformed_event,
    stamp,
    timed_event,
)


def slot(start: str, end: str, day: str = DAY) -> dict:
    return {"start": stamp(day, start), "end": stamp(day, end)}


def hourly(*starts: str) -> list[dict]:
    """The hour-long slots beginning at each of ``starts``."""
    return [slot(s, "%02d:00" % (int(s[:2]) + 1)) for s in starts]


FULL_DAY = hourly(
    "08:00", "09:00", "10:00", "11:00", "12:00", "13:00",
    "14:00", "15:00", "16:00", "17:00", "18:00", "19:00",
)


# ---------------------------------------------------------------------------
# Defect #1 -- every gap is offered as a run of slots, not a single candidate
# ---------------------------------------------------------------------------

def test_an_empty_day_offers_every_hour_in_the_window(gcal_events):
    """FIXES DEFECT #1. 08:00-20:00 holds twelve non-overlapping hour slots.

    v1 returned exactly one, anchored at 08:00, despite a docstring promising
    slots plural.
    """
    gcal_events([])

    assert find_free_slots(DAY, 60) == FULL_DAY


def test_a_long_gap_is_offered_in_full(gcal_events):
    """FIXES DEFECT #1. 08:00-18:00 is free, so all ten hours are on offer."""
    gcal_events([timed_event("Evening rehearsal", "18:00", "21:00")])

    assert find_free_slots(DAY, 60) == hourly(
        "08:00", "09:00", "10:00", "11:00", "12:00",
        "13:00", "14:00", "15:00", "16:00", "17:00",
    )


def test_each_gap_between_events_is_filled(gcal_events):
    """FIXES DEFECT #1. Three gaps, each offered end to end rather than once."""
    gcal_events(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "15:00", "16:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == hourly(
        "08:00",
        "10:00", "11:00", "12:00", "13:00", "14:00",
        "16:00", "17:00", "18:00", "19:00",
    )


def test_slots_do_not_overlap_each_other(gcal_events):
    """Consecutive, not sliding.

    The 10:00-15:00 gap offers two 120-minute slots and drops the hour that
    will not fit, rather than offering a candidate every quarter hour.
    """
    gcal_events(
        [
            timed_event("Standup", "09:00", "10:00"),
            timed_event("Clinic", "15:00", "16:00"),
        ]
    )

    assert find_free_slots(DAY, 120) == [
        slot("10:00", "12:00"),
        slot("12:00", "14:00"),
        slot("16:00", "18:00"),
        slot("18:00", "20:00"),
    ]


def test_a_gap_too_short_for_the_duration_is_skipped(gcal_events):
    """The 08:00-09:00 gap cannot hold 120 minutes, so nothing is emitted for it."""
    gcal_events([timed_event("Standup", "09:00", "10:00")])

    assert find_free_slots(DAY, 120) == [
        slot("10:00", "12:00"),
        slot("12:00", "14:00"),
        slot("14:00", "16:00"),
        slot("16:00", "18:00"),
        slot("18:00", "20:00"),
    ]


def test_no_slots_when_the_duration_exceeds_the_window(gcal_events):
    gcal_events([])

    assert find_free_slots(DAY, 60 * 13) == []


# ---------------------------------------------------------------------------
# Window bounds and cursor behaviour
# ---------------------------------------------------------------------------

def test_earliest_and_latest_hour_bound_the_search(gcal_events):
    gcal_events([])

    assert find_free_slots(DAY, 60, earliest_hour=10, latest_hour=12) == hourly(
        "10:00", "11:00"
    )


def test_trailing_slot_is_not_offered_past_latest_hour(gcal_events):
    """An event ending at 19:30 leaves 30 minutes, which is not enough for 60."""
    gcal_events([timed_event("Workshop", "10:00", "19:30")])

    assert find_free_slots(DAY, 60) == hourly("08:00", "09:00")


def test_a_slot_never_runs_past_latest_hour_to_reach_a_later_event(gcal_events):
    """A gap is clamped to the window even when the next busy event is outside it."""
    gcal_events([timed_event("Late show", "22:00", "23:00")])

    assert find_free_slots(DAY, 60) == FULL_DAY


def test_a_nested_event_does_not_rewind_the_cursor(gcal_events):
    """A short event inside a long one leaves the cursor at the long event's end."""
    gcal_events(
        [
            timed_event("Offsite", "09:00", "12:00"),
            timed_event("Breakout", "10:00", "11:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == hourly(
        "08:00",
        "12:00", "13:00", "14:00", "15:00",
        "16:00", "17:00", "18:00", "19:00",
    )


def test_events_are_sorted_before_the_walk(gcal_events):
    """Google returns these ordered, but the walker sorts rather than trusting it."""
    gcal_events(
        [
            timed_event("Clinic", "15:00", "16:00"),
            timed_event("Standup", "09:00", "10:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == hourly(
        "08:00",
        "10:00", "11:00", "12:00", "13:00", "14:00",
        "16:00", "17:00", "18:00", "19:00",
    )


def test_unparseable_events_are_skipped_not_fatal(gcal_events):
    gcal_events([malformed_event(), timed_event("Standup", "09:00", "10:00")])

    assert find_free_slots(DAY, 60) == hourly(
        "08:00",
        "10:00", "11:00", "12:00", "13:00", "14:00",
        "15:00", "16:00", "17:00", "18:00", "19:00",
    )


def test_free_slots_queries_a_single_day(gcal_events):
    """The walk asks each calendar for one local day, midnight to midnight."""
    calls = gcal_events([], calendars=[
        calendar_entry(PRIMARY, primary=True),
        calendar_entry("work@example.com", "Work"),
    ])

    find_free_slots(DAY, 60, calendars=["google/work@example.com"])

    assert calls == [
        {
            "calendar_id": "work@example.com",
            "time_min": stamp(DAY, "00:00"),
            "time_max": stamp("2026-02-18", "00:00"),
        }
    ]


def test_free_slots_check_every_selected_calendar(gcal_events):
    """FIXES DEFECT #10. Busy time on a second calendar blocks the slot too.

    v1 read only ``primary``, so a meeting on any other calendar was invisible
    to the walker and it would offer the slot the meeting already held.
    """
    gcal_events(
        {
            PRIMARY: [timed_event("Standup", "09:00", "10:00")],
            "work@example.com": [timed_event("Review", "10:00", "11:00")],
            "hidden@example.com": [timed_event("Hidden", "11:00", "12:00")],
        },
        calendars=[
            calendar_entry(PRIMARY, primary=True),
            calendar_entry("work@example.com", "Work"),
            calendar_entry("hidden@example.com", "Hidden", selected=False),
        ],
    )

    assert find_free_slots(DAY, 60)[:2] == hourly("08:00", "11:00")


# ---------------------------------------------------------------------------
# Defect #2 -- Free events do not consume time; Busy ones still do
# ---------------------------------------------------------------------------

def test_a_free_all_day_event_leaves_the_day_open(gcal_events):
    """FIXES DEFECT #2. v1 read one birthday as twenty-four hours of busy."""
    gcal_events([free_all_day_event("Birthday")])

    assert find_free_slots(DAY, 60) == FULL_DAY


def test_a_free_all_day_event_leaves_the_gaps_around_meetings_intact(gcal_events):
    gcal_events(
        [
            free_all_day_event("Holiday"),
            timed_event("Standup", "09:00", "10:00"),
        ]
    )

    assert find_free_slots(DAY, 60) == hourly(
        "08:00",
        "10:00", "11:00", "12:00", "13:00", "14:00",
        "15:00", "16:00", "17:00", "18:00", "19:00",
    )


def test_a_busy_all_day_event_still_consumes_the_day(gcal_events):
    """The other half of #2: a vacation is not a birthday, and should block."""
    gcal_events([all_day_event("Vacation")])

    assert find_free_slots(DAY, 60) == []


def test_a_busy_multi_day_event_consumes_every_day_it_spans(gcal_events):
    """The event runs 2026-02-15 through 2026-02-19 and swallows the 17th."""
    gcal_events([all_day_event("Conference", "2026-02-15", days=5)])

    assert find_free_slots(DAY, 60) == []


def test_a_free_timed_event_does_not_block_either(gcal_events):
    """Transparency is not an all-day concern.

    A timed hold marked Free is a marker too, and the same rule covers it.
    """
    gcal_events(
        [timed_event("Tentative hold", "09:00", "17:00", transparency="transparent")]
    )

    assert find_free_slots(DAY, 60) == FULL_DAY


def test_a_cancelled_event_does_not_block(gcal_events):
    gcal_events([{**timed_event("Movie", "09:00", "17:00"), "status": "cancelled"}])

    assert find_free_slots(DAY, 60) == FULL_DAY
