"""Guard the timezone helpers the all-day tests depend on.

The host's timezone cannot be rebound from inside a Windows process, so the
all-day tests stay host-independent by *construction*: they pick LOCAL_TIMEZONE
relative to the host at run time. That makes the offset arithmetic in
``support.py`` load-bearing -- in particular the inverted POSIX sign, where
``Etc/GMT+8`` means UTC-08:00. These tests check it directly.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from .support import (
    _fixed_offset_zone,
    host_utcoffset,
    zone_differing_from_host,
    zone_matching_host,
)

SAMPLE = datetime(2026, 2, 17)


@pytest.mark.parametrize("hours", range(-12, 15))
def test_fixed_offset_zone_round_trips_every_whole_hour_offset(hours):
    name = _fixed_offset_zone(timedelta(hours=hours))

    assert name is not None
    assert SAMPLE.replace(tzinfo=ZoneInfo(name)).utcoffset() == timedelta(hours=hours)


def test_fixed_offset_zone_declines_sub_hour_offsets():
    """India is UTC+05:30; there is no Etc/* zone for it, so the caller must scan."""
    assert _fixed_offset_zone(timedelta(hours=5, minutes=30)) is None


def test_zone_matching_host_matches():
    zone = zone_matching_host(SAMPLE)

    assert SAMPLE.replace(tzinfo=ZoneInfo(zone)).utcoffset() == host_utcoffset(SAMPLE)


def test_zone_differing_from_host_differs():
    zone = zone_differing_from_host(SAMPLE)

    assert SAMPLE.replace(tzinfo=ZoneInfo(zone)).utcoffset() != host_utcoffset(SAMPLE)
