"""The behaviour Phase 1 is supposed to produce, recorded as strict xfails.

Every test here asserts the *correct* answer and is expected to fail against v1.
``strict=True`` means that when Phase 1 fixes the defect the test starts passing
and pytest reports XPASS as a failure -- so the fix cannot land without someone
coming back here, dropping the marker, and making the intended behaviour a
plain assertion. That turns the Phase 1 gate into something the suite enforces
rather than something a human has to remember.

Defect numbers refer to docs/v2-architecture.md section 6.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from schedule_mcp.clients.gcal import find_free_slots

from .gcal_fixtures import DAY, all_day_event
from .support import zone_differing_from_host, zone_matching_host


@pytest.mark.xfail(
    strict=True,
    reason="defect #1: find_free_slots emits one slot per gap, anchored at the gap start",
)
def test_a_free_day_offers_more_than_one_slot(gcal_events):
    gcal_events([])

    # 08:00-20:00 with nothing booked holds eleven non-overlapping hour slots.
    assert len(find_free_slots(DAY, 60)) > 1


@pytest.mark.xfail(
    strict=True,
    reason="defect #2: all-day events are treated as busy windows spanning the day",
)
def test_an_all_day_event_does_not_consume_the_day(gcal_events, monkeypatch):
    monkeypatch.setenv(
        "LOCAL_TIMEZONE", zone_matching_host(datetime.fromisoformat(DAY))
    )
    gcal_events([all_day_event("Birthday")])

    assert find_free_slots(DAY, 60) != []


@pytest.mark.xfail(
    strict=True,
    reason="defect #3: naive all-day parses resolve against the host, not LOCAL_TIMEZONE",
)
def test_an_all_day_event_starts_at_midnight_in_the_configured_timezone(
    conflicts, monkeypatch
):
    zone = zone_differing_from_host(datetime.fromisoformat(DAY))
    monkeypatch.setenv("LOCAL_TIMEZONE", zone)

    result = conflicts([all_day_event("Birthday")])

    assert result["long_events"][0]["start"] == datetime(
        2026, 2, 17, tzinfo=ZoneInfo(zone)
    ).isoformat()
