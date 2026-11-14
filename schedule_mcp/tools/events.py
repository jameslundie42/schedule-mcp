"""Calendar and event tools, across every account (D7: provider-neutral names)."""


from datetime import datetime, time, timedelta
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

from ..config import local_tz
from ..domain import Attendee
from ..domain.logic import parse_date, parse_datetime
from ..providers.base import EventChanges, EventDraft
from ._common import run, with_warnings

CALENDARS_FIELD = Field(
    default=None,
    description=("Calendar ids from calendars_list (e.g. 'nextcloud/personal'). "
                 "Omit to use every selected calendar on every account."),
)


def _attendees(emails: Optional[list[str]]) -> tuple[Attendee, ...]:
    out = []
    for raw in emails or []:
        raw = raw.strip()
        if not raw:
            continue
        name = None
        if "<" in raw and raw.endswith(">"):
            name, raw = raw[: raw.index("<")].strip() or None, raw[raw.index("<") + 1:-1].strip()
        if "@" not in raw:
            raise ValueError(f"{raw!r} is not an email address.")
        out.append(Attendee(email=raw, name=name))
    return tuple(out)


def _span(start: str, end: Optional[str], all_day: bool) -> tuple[datetime, datetime]:
    """Caller input as (start, exclusive end). All-day ends are inclusive dates."""
    tz = local_tz()
    if all_day:
        first = parse_date(start)
        last = parse_date(end) if end else first
        if last < first:
            raise ValueError("end is before start.")
        return (datetime.combine(first, time(0), tzinfo=tz),
                datetime.combine(last + timedelta(days=1), time(0), tzinfo=tz))
    s = parse_datetime(start, tz)
    e = parse_datetime(end, tz) if end else s + timedelta(hours=1)
    if e <= s:
        raise ValueError("end must be after start.")
    return s, e


def register_event_tools(mcp: FastMCP) -> None:

    # ------------------------------------------------------------------
    class ListCalendarsInput(BaseModel):
        model_config = ConfigDict(extra="forbid")
        source: Optional[str] = Field(default=None, description="'google' or 'nextcloud' to filter.")

    @mcp.tool(name="calendars_list", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def calendars_list(params: ListCalendarsInput) -> str:
        """
        List every calendar and task list across all accounts.

        Each has an id ('account/calendar') to pass to other tools, whether it
        is writable, and whether it is 'selected' -- selected calendars are the
        ones merged into overviews by default. Subscriptions are never writable.
        Also reports which calendar new events go to and the default task list.
        """
        def go(hub):
            res = hub.calendars(params.source)
            return with_warnings({
                "event_write_calendar": hub.event_write_calendar,
                "task_default_list": hub.task_default_list,
                "calendars": [c.to_dict() for c in res.items],
            }, res.warnings)
        return await run(go, "listing calendars")

    # ------------------------------------------------------------------
    class ListEventsInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        start_date: str = Field(..., description="First day, ISO date (e.g. '2026-02-17').")
        end_date: str = Field(..., description="Last day, inclusive, ISO date.")
        calendars: Optional[list[str]] = CALENDARS_FIELD
        project: Optional[str] = Field(default=None, description="Only events tagged with this project slug.")
        source: Optional[str] = Field(default=None, description="'google' or 'nextcloud'.")
        query: Optional[str] = Field(default=None, description="Text to match in title, description or location.")
        detail: bool = Field(default=False, description="Include descriptions, URLs, tags and UIDs.")
        max_results: int = Field(default=250, ge=1, le=1000)

    @mcp.tool(name="events_list", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def events_list(params: ListEventsInput) -> str:
        """
        Events in a date range, merged across Google and Nextcloud.

        Copies of one event reachable through two calendars (for example a Google
        calendar Nextcloud subscribes to) are listed once, keeping the editable
        copy; 'also_in' names where the other copy lives. All-day events report
        'all_day': true with an inclusive 'end' date. 'busy': false marks an event
        set to Free, which does not consume time.
        """
        def go(hub):
            res = hub.events_on(parse_date(params.start_date), parse_date(params.end_date),
                                calendars=params.calendars, project=params.project,
                                source=params.source, query=params.query)
            items = res.items[: params.max_results]
            out = {
                "date_range": {"start": params.start_date, "end": params.end_date},
                "count": len(items),
                "events": [e.to_dict(detail=params.detail) for e in items],
            }
            if len(res.items) > len(items):
                out["truncated"] = True
            return with_warnings(out, res.warnings)
        return await run(go, "listing events")

    # ------------------------------------------------------------------
    class CreateEventInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        title: str = Field(..., min_length=1, max_length=500)
        start: str = Field(..., description="ISO datetime ('2026-02-17T14:00'), or a date when all_day.")
        end: Optional[str] = Field(default=None, description=(
            "ISO datetime; defaults to one hour after start. For all_day, the LAST day (inclusive)."))
        all_day: bool = False
        calendar: Optional[str] = Field(default=None, description=(
            "Calendar id. Defaults to the project's write calendar, then EVENT_WRITE_CALENDAR."))
        description: Optional[str] = None
        location: Optional[str] = None
        projects: Optional[list[str]] = Field(default=None, description="Registered project slugs.")
        attendees: Optional[list[str]] = Field(default=None, description=(
            "Emails to invite, optionally 'Name <email>'."))
        send_invites: bool = Field(default=True, description="Email the attendees an invitation.")
        busy: bool = Field(default=True, description="False marks the event Free.")

    @mcp.tool(name="events_create",
              annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False})
    async def events_create(params: CreateEventInput) -> str:
        """
        Create an event, by default on the configured write calendar (Nextcloud).

        With attendees and send_invites, the backend emails invitations: Nextcloud
        sends them from its own mail account, Google from the Gmail account.
        Confirm with the user before inviting anyone.
        """
        def go(hub):
            start, end = _span(params.start, params.end, params.all_day)
            draft = EventDraft(
                title=params.title, start=start, end=end, all_day=params.all_day,
                description=params.description, location=params.location, busy=params.busy,
                projects=tuple(params.projects or ()), attendees=_attendees(params.attendees),
            )
            event = hub.create_event(draft, calendar=params.calendar, notify=params.send_invites)
            return {"created": event.to_dict(detail=True)}
        return await run(go, "creating the event")

    # ------------------------------------------------------------------
    class UpdateEventInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        event_id: str = Field(..., description="Event id from a listing tool.")
        title: Optional[str] = None
        start: Optional[str] = Field(default=None, description="New start; keeps the length if end is omitted.")
        end: Optional[str] = None
        all_day: Optional[bool] = None
        description: Optional[str] = Field(default=None, description="Empty string clears it.")
        location: Optional[str] = Field(default=None, description="Empty string clears it.")
        busy: Optional[bool] = None
        projects: Optional[list[str]] = Field(default=None, description="Replaces the event's projects.")
        add_attendees: Optional[list[str]] = None
        remove_attendees: Optional[list[str]] = None
        send_updates: bool = Field(default=True, description="Email attendees about the change.")

    @mcp.tool(name="events_update",
              annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True})
    async def events_update(params: UpdateEventInput) -> str:
        """
        Change an event. Only the fields given change; the write goes back to the
        account the event came from. Read-only events (subscriptions, other
        people's invitations) are refused with the reason.
        """
        def go(hub):
            tz = local_tz()
            changes = EventChanges(
                title=params.title, description=params.description, location=params.location,
                busy=params.busy, all_day=params.all_day,
                projects=tuple(params.projects) if params.projects is not None else None,
                add_attendees=_attendees(params.add_attendees),
                remove_attendees=tuple(a.strip() for a in params.remove_attendees or ()),
            )
            if params.all_day:
                # Dates; the end is the last day, inclusive, stored exclusive.
                if params.start:
                    changes.start = _span(params.start, None, True)[0]
                if params.end:
                    changes.end = _span(params.end, None, True)[1]
            else:
                if params.start:
                    changes.start = parse_datetime(params.start, tz)
                if params.end:
                    changes.end = parse_datetime(params.end, tz)
            event = hub.update_event(params.event_id, changes, notify=params.send_updates)
            return {"updated": event.to_dict(detail=True)}
        return await run(go, "updating the event")

    # ------------------------------------------------------------------
    class DeleteEventInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        event_id: str = Field(..., description="Event id from a listing tool.")
        send_updates: bool = Field(default=True, description="Email attendees a cancellation.")

    @mcp.tool(name="events_delete",
              annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True})
    async def events_delete(params: DeleteEventInput) -> str:
        """Delete an event (a whole series, for a recurring one). Confirm with the user first."""
        def go(hub):
            event = hub.delete_event(params.event_id, notify=params.send_updates)
            return {"deleted": {"id": event.id, "title": event.title}}
        return await run(go, "deleting the event")

    # ------------------------------------------------------------------
    class FindSlotsInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        date: str = Field(..., description="ISO date to search.")
        duration_minutes: int = Field(..., ge=5, le=720)
        earliest_hour: int = Field(default=8, ge=0, le=23)
        latest_hour: int = Field(default=20, ge=1, le=24)
        calendars: Optional[list[str]] = CALENDARS_FIELD

    @mcp.tool(name="slots_find", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def slots_find(params: FindSlotsInput) -> str:
        """
        Free slots of a given length on one day, checked against every selected
        calendar on every account. Each gap is offered as a run of back-to-back
        slots. Events marked Free do not block time.
        """
        def go(hub):
            if params.latest_hour <= params.earliest_hour:
                raise ValueError("latest_hour must be after earliest_hour.")
            res = hub.free_slots(parse_date(params.date), params.duration_minutes,
                                 params.earliest_hour, params.latest_hour, params.calendars)
            return with_warnings({"date": params.date, "free_slots": res.items}, res.warnings)
        return await run(go, "finding free slots")
