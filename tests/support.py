"""Test helpers: host-relative timezone selection, and a stand-in for FastMCP."""

import asyncio
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo, available_timezones

import pytest

# ---------------------------------------------------------------------------
# Timezone selection
# ---------------------------------------------------------------------------
#
# v1 parses an all-day event with datetime.fromisoformat("2026-02-17"), which
# yields a *naive* datetime, and then calls .astimezone(tz) on it. Python
# resolves a naive datetime against the **host's** timezone, not against
# LOCAL_TIMEZONE. That is defect #3, and it means every all-day code path
# behaves differently depending on which machine runs the suite.
#
# Rather than let that make the tests flaky, the helpers below choose
# LOCAL_TIMEZONE relative to the host at run time:
#
#   zone_matching_host      -- skew is zero, so a test sees defect #2 alone
#   zone_differing_from_host -- skew is always non-zero, so #3 is observable
#
# Tests that involve only timed events need neither: Google returns those with
# an explicit UTC offset, so they parse to aware datetimes and the host cannot
# influence the result.


def host_utcoffset(naive: datetime) -> timedelta:
    """The offset Python applies when ``.astimezone()`` is handed a naive datetime."""
    return naive.astimezone().utcoffset()


def zone_matching_host(naive: datetime) -> str:
    """A LOCAL_TIMEZONE value whose offset equals the host's at ``naive``."""
    offset = host_utcoffset(naive)
    fixed = _fixed_offset_zone(offset)
    if fixed is not None:
        return fixed
    for candidate in sorted(available_timezones()):
        if naive.replace(tzinfo=ZoneInfo(candidate)).utcoffset() == offset:
            return candidate
    pytest.skip(f"no zone in the tz database matches the host offset {offset}")


def zone_differing_from_host(naive: datetime) -> str:
    """A LOCAL_TIMEZONE value whose offset differs from the host's at ``naive``."""
    offset = host_utcoffset(naive)
    for candidate in ("UTC", "Etc/GMT-9", "Etc/GMT+5"):
        if naive.replace(tzinfo=ZoneInfo(candidate)).utcoffset() != offset:
            return candidate
    raise AssertionError("unreachable: those candidates span three distinct offsets")


def _fixed_offset_zone(offset: timedelta) -> Optional[str]:
    """Name of the DST-free ``Etc/*`` zone for a whole-hour offset, if one exists."""
    seconds = offset.total_seconds()
    if seconds % 3600:
        return None
    hours = int(seconds // 3600)
    if hours == 0:
        return "UTC"
    if not -12 <= hours <= 14:
        return None
    # The POSIX sign convention is inverted: Etc/GMT+7 is UTC-07:00.
    return f"Etc/GMT{-hours:+d}"


# ---------------------------------------------------------------------------
# Calling tools that live inside a register_*_tools closure
# ---------------------------------------------------------------------------

class ToolRecorder:
    """Stand-in for FastMCP that captures whatever ``register_*_tools`` decorates.

    The tool bodies and their pydantic input models are defined inside the
    ``register_*`` closures, so neither can be imported. Recording the decorated
    function keeps these tests off FastMCP's dispatch internals while still
    exercising the real input model -- see ``call_tool``.
    """

    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self, name=None, annotations=None, **kwargs):
        def decorator(fn):
            self.tools[name or fn.__name__] = fn
            return fn

        return decorator


def call_tool(recorder: ToolRecorder, name: str, **kwargs) -> str:
    """Invoke a recorded async tool, validating kwargs through its real input model."""
    fn = recorder.tools[name]
    model = fn.__annotations__["params"]
    return asyncio.run(fn(model(**kwargs)))
