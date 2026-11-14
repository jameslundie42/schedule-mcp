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


def call_tool(recorder: ToolRecorder, tool_name: str, /, **kwargs) -> str:
    """Invoke a recorded async tool, validating kwargs through its real input model."""
    fn = recorder.tools[tool_name]
    model = fn.__annotations__.get("params")
    if model is None:  # a tool with no input model
        return asyncio.run(fn())
    return asyncio.run(fn(model(**kwargs)))


# ---------------------------------------------------------------------------
# A Google transport serving hand-authored payloads
# ---------------------------------------------------------------------------

PRIMARY = "owner@example.com"


def calendar_entry(cal_id, summary=None, *, role="owner", primary=False, selected=True):
    """One ``calendarList`` item, as Google returns it."""
    entry = {
        "kind": "calendar#calendarListEntry",
        "id": cal_id,
        "summary": summary or cal_id,
        "accessRole": role,
        "selected": selected,
    }
    if primary:
        entry["primary"] = True
    return entry


class FakeGoogleTransport:
    """Stands in for ``clients.gcal.GoogleTransport``, recording every call."""

    def __init__(self, events, calendars=None):
        self._events = events
        self.calendars = calendars or [calendar_entry(PRIMARY, "Personal", primary=True)]
        self.calls: list[dict] = []
        self.writes: list[tuple] = []

    def calendar_list(self):
        return list(self.calendars)

    def events(self, calendar_id, time_min, time_max, max_results=2500, query=None):
        self.calls.append({"calendar_id": calendar_id, "time_min": time_min.isoformat(),
                           "time_max": time_max.isoformat()})
        if isinstance(self._events, Exception):
            raise self._events
        if isinstance(self._events, dict):
            return list(self._events.get(calendar_id, []))
        return list(self._events)

    def get(self, calendar_id, event_id):
        pool = self._events.get(calendar_id, []) if isinstance(self._events, dict) else self._events
        for ev in pool:
            if ev.get("id") == event_id:
                return ev
        raise KeyError(event_id)

    def insert(self, calendar_id, body, send_updates):
        self.writes.append(("insert", calendar_id, body, send_updates))
        return {"id": "new-event", "iCalUID": "new@google.com", "status": "confirmed",
                "organizer": {"self": True}, **body}

    def patch(self, calendar_id, event_id, body, send_updates):
        self.writes.append(("patch", calendar_id, event_id, body, send_updates))
        return {**self.get(calendar_id, event_id), **body}

    def delete(self, calendar_id, event_id, send_updates):
        self.writes.append(("delete", calendar_id, event_id, send_updates))


def find_free_slots(date, duration_minutes, earliest_hour=8, latest_hour=20, calendars=None):
    """The hub's free-slot walk, as the tests call it."""
    from schedule_mcp.domain.logic import parse_date
    from schedule_mcp.hub import get_hub

    return get_hub().free_slots(parse_date(date), duration_minutes, earliest_hour,
                                latest_hour, calendars).items
