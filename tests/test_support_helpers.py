"""Guard the timezone helper the all-day tests depend on.

The host timezone cannot be rebound from inside a Windows process, so
``test_an_all_day_event_starts_at_midnight_in_the_configured_timezone`` stays
meaningful by construction: it picks a LOCAL_TIMEZONE that differs from the
host at run time. If that pick ever returned the host offset the test would
still pass, but it would have stopped proving anything -- so the pick is
checked directly.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from .support import host_utcoffset, zone_differing_from_host

SAMPLE = datetime(2026, 2, 17)


def test_zone_differing_from_host_differs():
    zone = zone_differing_from_host(SAMPLE)

    assert SAMPLE.replace(tzinfo=ZoneInfo(zone)).utcoffset() != host_utcoffset(SAMPLE)
