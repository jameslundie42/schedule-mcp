"""Test helpers: host-relative timezone selection, and a stand-in for FastMCP."""

import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------------------
# Timezone selection
# ---------------------------------------------------------------------------
#
# Phase 0 needed two of these. v1 parsed an all-day event with
# datetime.fromisoformat("2026-02-17"), which yields a *naive* datetime, and
# handed that to .astimezone(tz) -- which resolves a naive datetime against the
# host timezone rather than against LOCAL_TIMEZONE. That was defect #3, and it
# meant every all-day code path behaved differently depending on which machine
# ran the suite, so the tests had to pick LOCAL_TIMEZONE relative to the host:
# a matching zone to zero the skew out, or a differing one to observe it.
#
# Phase 1 fixed the parse, so all-day expectations are now literal on every
# machine and the matching-zone helper has no callers left. The differing-zone
# helper stays, because proving the fix means asserting that a zone the host is
# *not* in still produces midnight -- an assertion that would pass by accident
# against a host-relative parse if the zones happened to agree.


def host_utcoffset(naive: datetime) -> timedelta:
    """The offset Python applies when ``.astimezone()`` is handed a naive datetime."""
    return naive.astimezone().utcoffset()


def zone_differing_from_host(naive: datetime) -> str:
    """A LOCAL_TIMEZONE value whose offset differs from the host at ``naive``."""
    offset = host_utcoffset(naive)
    for candidate in ("UTC", "Etc/GMT-9", "Etc/GMT+5"):
        if naive.replace(tzinfo=ZoneInfo(candidate)).utcoffset() != offset:
            return candidate
    raise AssertionError("unreachable: those candidates span three distinct offsets")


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
