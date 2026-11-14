"""Nextcloud over CalDAV: events (VEVENT) and tasks (VTODO), one instance per account.

Since the 2026-11-13 flip of the D3 correction, Nextcloud is the event write
target as well as the task store. Subscriptions (webcal feeds, including
Google calendars Nextcloud subscribes to so its own UI shows everything) are
read as cached calendars and are never writable -- D6's third access mode.

Project tags are ``CATEGORIES`` on both VEVENT and VTODO (D6). Which of an
item's categories are *projects* is the registry's call, made in the hub.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Optional
from urllib.parse import quote

import icalendar

from ..clients.caldav import CalDAVClient, CalDAVError, Collection, DavObject, TODO_QUERY, event_query
from ..config import local_tz
from ..domain import Attendee, Calendar, Event, Task
from .base import (
    EventChanges, EventDraft, Fetch, ProviderError, ReadOnlyError, TaskChanges, TaskDraft,
)

PRODID = "-//schedule-mcp//v2//EN"

_PARTSTAT = {
    "ACCEPTED": "accepted",
    "DECLINED": "declined",
    "TENTATIVE": "tentative",
    "NEEDS-ACTION": "needs-action",
    "DELEGATED": "delegated",
}


class NextcloudProvider:
    source = "nextcloud"

    def __init__(self, account: str, client: CalDAVClient,
                 task_lists: Optional[list[str]] = None,
                 web_url: Optional[str] = None) -> None:
        self.account = account
        self.client = client
        self.task_list_filter = task_lists or None
        self.web_url = (web_url or client.base).rstrip("/")
        self._collections: Optional[dict[str, Collection]] = None
        self._organizer: Optional[str] = None

    # -- collections -------------------------------------------------------

    def _map(self) -> dict[str, Collection]:
        if self._collections is None:
            self._collections = {c.slug: c for c in self._call(self.client.collections)}
        return self._collections

    def _calendar_of(self, col: Collection) -> Calendar:
        writable = not col.subscription and any(
            p in col.privileges for p in ("write", "write-content", "all"))
        if not col.privileges and not col.subscription:
            writable = True  # a server that omits the privilege set: assume own
        comps = col.components or ("VEVENT", "VTODO")
        return Calendar(
            account=self.account,
            source=self.source,
            id=col.slug,
            name=col.name,
            writable=writable,
            selected=col.enabled,
            has_events="VEVENT" in comps,
            has_tasks="VTODO" in comps and not col.subscription,
            subscription=col.subscription,
            access="subscribed" if col.subscription else ("owner" if writable else "read-only"),
        )

    def calendars(self) -> list[Calendar]:
        return [self._calendar_of(c) for c in self._map().values()]

    def _calendar(self, slug: str) -> Calendar:
        col = self._map().get(slug)
        if col is None:
            raise ProviderError(
                f"No calendar or task list {slug!r} in Nextcloud account {self.account!r}. "
                "Use the slug (the URL path), not the display name -- calendars_list shows both."
            )
        return self._calendar_of(col)

    def task_lists(self) -> list[Calendar]:
        lists = [c for c in self.calendars() if c.has_tasks]
        if self.task_list_filter:
            lists = [c for c in lists if c.id in self.task_list_filter]
        return lists

    # -- events ------------------------------------------------------------

    def events(self, start: datetime, end: datetime,
               calendar_ids: Optional[list[str]] = None,
               query: Optional[str] = None) -> Fetch:
        out = Fetch()
        try:
            cals = self.calendars()
        except ProviderError as e:
            out.warnings.append(str(e))
            return out
        if calendar_ids is None:
            targets = [c for c in cals if c.has_events and c.selected]
        else:
            by_id = {c.id: c for c in cals}
            targets = []
            for cid in calendar_ids:
                if cid in by_id:
                    targets.append(by_id[cid])
                else:
                    out.warnings.append(f"Nextcloud has no calendar {cid!r}.")
        body = event_query(start, end)
        needle = (query or "").lower()
        for cal in targets:
            try:
                objects = self._call(lambda: self.client.report(cal.id, body))
            except ProviderError as e:
                out.warnings.append(f"{cal.name}: {e}")
                continue
            for obj in objects:
                for event in self._parse_events(obj, cal):
                    if event.window and not (event.end > start and event.start < end):
                        continue
                    if needle and needle not in _searchable(event):
                        continue
                    out.items.append(event)
        return out

    def _parse_events(self, obj: DavObject, cal: Calendar) -> list[Event]:
        try:
            vcal = icalendar.Calendar.from_ical(obj.data)
        except ValueError:
            return []
        tz = local_tz()
        events = []
        for comp in vcal.walk("VEVENT"):
            span = _span(comp, tz)
            if span is None:
                continue
            start, end, all_day = span
            tags = _categories(comp)
            organizer = _address(comp.get("ORGANIZER"))
            own = organizer is None or self._is_me(organizer)
            events.append(Event(
                account=self.account,
                source=self.source,
                calendar_id=cal.id,
                calendar_name=cal.name,
                native_id=obj.name,
                title=str(comp.get("SUMMARY") or "(no title)"),
                start=start,
                end=end,
                all_day=all_day,
                busy=str(comp.get("TRANSP", "OPAQUE")).upper() != "TRANSPARENT",
                writable=cal.writable and own,
                status=str(comp.get("STATUS", "CONFIRMED")).lower(),
                location=_text(comp.get("LOCATION")),
                description=_text(comp.get("DESCRIPTION")),
                url=_text(comp.get("URL")),
                uid=_text(comp.get("UID")),
                recurring=comp.get("RECURRENCE-ID") is not None or comp.get("RRULE") is not None,
                recurrence=comp.get("RRULE").to_ical().decode() if comp.get("RRULE") else None,
                tags=tags,
                attendees=_attendees(comp),
                organizer=organizer,
            ))
        return events

    def get_event(self, calendar_id: str, native_id: str) -> Event:
        cal = self._calendar(calendar_id)
        obj = self._call(lambda: self.client.get(cal.id, native_id))
        events = self._parse_events(obj, cal)
        if not events:
            raise ProviderError("That calendar item holds no readable event.")
        # The master (no RECURRENCE-ID) describes the series.
        return events[0]

    def create_event(self, calendar_id: str, draft: EventDraft, notify: bool) -> Event:
        cal = self._writable(calendar_id)
        uid = str(uuid.uuid4())
        comp = icalendar.Event()
        comp.add("uid", uid)
        comp.add("dtstamp", datetime.now(timezone.utc))
        comp.add("summary", draft.title)
        _set_span(comp, draft.start, draft.end, draft.all_day)
        if draft.description:
            comp.add("description", draft.description)
        if draft.location:
            comp.add("location", draft.location)
        if draft.url:
            comp.add("url", draft.url)
        if not draft.busy:
            comp.add("transp", "TRANSPARENT")
        if draft.projects:
            comp.add("categories", list(draft.projects))
        if draft.attendees:
            self._set_attendees(comp, draft.attendees, notify)
        name = f"{uid}.ics"
        self._call(lambda: self.client.put(cal.id, name, _wrap(comp), create=True))
        return self.get_event(cal.id, name)

    def update_event(self, calendar_id: str, native_id: str, changes: EventChanges,
                     notify: bool) -> Event:
        cal = self._writable(calendar_id)
        obj = self._call(lambda: self.client.get(cal.id, native_id))
        vcal = icalendar.Calendar.from_ical(obj.data)
        masters = [c for c in vcal.walk("VEVENT") if c.get("RECURRENCE-ID") is None]
        if not masters:
            raise ProviderError("That calendar item holds no event to update.")
        comp = masters[0]
        organizer = _address(comp.get("ORGANIZER"))
        if organizer and not self._is_me(organizer):
            raise ReadOnlyError(
                f"This event was organized by {organizer}; only they can change it.")
        if comp.get("RRULE") is not None and changes.touches_time():
            raise ReadOnlyError(
                "This is a recurring series. Moving it here would move every occurrence; "
                "change a single occurrence's time in the Nextcloud Calendar UI instead.")
        tz = local_tz()
        if changes.title is not None:
            _replace(comp, "summary", changes.title)
        if changes.description is not None:
            _replace(comp, "description", changes.description or None)
        if changes.location is not None:
            _replace(comp, "location", changes.location or None)
        if changes.busy is not None:
            _replace(comp, "transp", None if changes.busy else "TRANSPARENT")
        if changes.projects is not None:
            # The hub passes the complete CATEGORIES list here, with the
            # event's non-project tags already folded back in.
            _replace(comp, "categories", list(changes.projects) or None)
        if changes.touches_time():
            span = _span(comp, tz)
            cur_start, cur_end, cur_all_day = span if span else (None, None, False)
            all_day = cur_all_day if changes.all_day is None else changes.all_day
            start = changes.start or cur_start
            if start is None:
                raise ProviderError("The event has no start to keep; pass a start.")
            end = changes.end or (start + (cur_end - cur_start) if cur_start and cur_end
                                  else start + timedelta(hours=1))
            for key in ("dtstart", "dtend", "duration"):
                comp.pop(key.upper(), None)
            _set_span(comp, start, end, all_day)
        if changes.add_attendees or changes.remove_attendees:
            drop = {e.lower() for e in changes.remove_attendees}
            current = [a for a in _attendees(comp) if a.email.lower() not in drop]
            have = {a.email.lower() for a in current}
            current += [a for a in changes.add_attendees if a.email.lower() not in have]
            comp.pop("ATTENDEE", None)
            if current:
                self._set_attendees(comp, tuple(current), notify)
        seq = int(comp.get("SEQUENCE", 0)) + 1
        _replace(comp, "sequence", seq)
        _replace(comp, "dtstamp", datetime.now(timezone.utc))
        _replace(comp, "last-modified", datetime.now(timezone.utc))
        self._call(lambda: self.client.put(cal.id, native_id, _wrap_existing(vcal),
                                           etag=obj.etag))
        return self.get_event(cal.id, native_id)

    def delete_event(self, calendar_id: str, native_id: str, notify: bool) -> None:
        cal = self._writable(calendar_id)
        self._call(lambda: self.client.delete(cal.id, native_id))

    def _set_attendees(self, comp, attendees: tuple[Attendee, ...], notify: bool) -> None:
        me = self.organizer()
        if me is None:
            raise ProviderError(
                "Nextcloud reports no email address for this account, so it cannot "
                "send invitations. Set one in Nextcloud Settings > Personal info.")
        comp.pop("ORGANIZER", None)
        comp.add("organizer", icalendar.vCalAddress(f"mailto:{me}"))
        for a in attendees:
            params = {
                "PARTSTAT": (a.response or "needs-action").upper(),
                "ROLE": "OPT-PARTICIPANT" if a.optional else "REQ-PARTICIPANT",
                "RSVP": "TRUE" if notify else "FALSE",
                # Nextcloud's iMIP plugin skips attendees marked this way, which
                # is how "do not email them" is said in CalDAV (RFC 6638 7.1).
                **({} if notify else {"SCHEDULE-AGENT": "CLIENT"}),
            }
            if a.name:
                params["CN"] = a.name
            comp.add("attendee", icalendar.vCalAddress(f"mailto:{a.email}"), parameters=params)

    def organizer(self) -> Optional[str]:
        if self._organizer is None:
            self._organizer = self._call(self.client.organizer_address) or ""
        return self._organizer or None

    def _is_me(self, address: str) -> bool:
        me = self.organizer()
        return me is None or address.lower() == me.lower()

    def _writable(self, slug: str) -> Calendar:
        cal = self._calendar(slug)
        if not cal.writable:
            kind = "a subscription" if cal.subscription else "read-only to this account"
            raise ReadOnlyError(f"{cal.name!r} is {kind}; nothing can be written to it.")
        return cal

    # -- tasks -------------------------------------------------------------

    def tasks(self, list_ids: Optional[list[str]] = None) -> Fetch:
        out = Fetch()
        try:
            lists = self.task_lists() if list_ids is None else [self._calendar(i) for i in list_ids]
        except ProviderError as e:
            out.warnings.append(str(e))
            return out
        for cal in lists:
            try:
                objects = self._call(lambda: self.client.report(cal.id, TODO_QUERY))
            except ProviderError as e:
                out.warnings.append(f"{cal.name}: {e}")
                continue
            for obj in objects:
                task = self._parse_task(obj, cal)
                if task is not None:
                    out.items.append(task)
        return out

    def _parse_task(self, obj: DavObject, cal: Calendar) -> Optional[Task]:
        try:
            vcal = icalendar.Calendar.from_ical(obj.data)
        except ValueError:
            return None
        todos = list(vcal.walk("VTODO"))
        if not todos:
            return None
        comp = todos[0]
        tz = local_tz()
        due, due_all_day = _when(comp.get("DUE"), tz)
        start, _ = _when(comp.get("DTSTART"), tz)
        completed, _ = _when(comp.get("COMPLETED"), tz)
        status = str(comp.get("STATUS", "NEEDS-ACTION")).lower()
        if completed and status == "needs-action":
            status = "completed"
        priority = comp.get("PRIORITY")
        percent = comp.get("PERCENT-COMPLETE")
        return Task(
            account=self.account,
            list_id=cal.id,
            list_name=cal.name,
            native_id=obj.name,
            uid=_text(comp.get("UID")) or obj.name,
            name=str(comp.get("SUMMARY") or "(no title)"),
            status=status if status in ("needs-action", "in-process", "completed", "cancelled")
            else "needs-action",
            due=due,
            due_all_day=due_all_day,
            start=start,
            completed_at=completed,
            priority=(int(priority) or None) if priority is not None else None,
            percent=int(percent) if percent is not None else None,
            description=_text(comp.get("DESCRIPTION")),
            url=_text(comp.get("URL")) or self.task_web_url(cal.id, obj.name),
            tags=_categories(comp),
            parent_uid=_parent(comp),
            etag=obj.etag,
        )

    def task_web_url(self, slug: str, name: str) -> str:
        return f"{self.web_url}/apps/tasks/#/calendars/{quote(slug)}/tasks/{quote(name)}"

    def get_task(self, list_id: str, native_id: str) -> Task:
        cal = self._calendar(list_id)
        obj = self._call(lambda: self.client.get(cal.id, native_id))
        task = self._parse_task(obj, cal)
        if task is None:
            raise ProviderError("That item holds no readable task.")
        return task

    def create_task(self, list_id: str, draft: TaskDraft) -> Task:
        cal = self._writable(list_id)
        if not cal.has_tasks:
            raise ProviderError(f"{cal.name!r} does not hold tasks.")
        uid = str(uuid.uuid4())
        comp = icalendar.Todo()
        now = datetime.now(timezone.utc)
        comp.add("uid", uid)
        comp.add("dtstamp", now)
        comp.add("created", now)
        comp.add("last-modified", now)
        comp.add("summary", draft.name)
        comp.add("status", draft.status.upper())
        if draft.due:
            comp.add("due", draft.due.date() if draft.due_all_day else draft.due)
        if draft.priority:
            comp.add("priority", draft.priority)
        if draft.description:
            comp.add("description", draft.description)
        if draft.url:
            comp.add("url", draft.url)
        if draft.tags:
            comp.add("categories", list(draft.tags))
        if draft.parent_uid:
            comp.add("related-to", draft.parent_uid)
        name = f"{uid}.ics"
        self._call(lambda: self.client.put(cal.id, name, _wrap(comp), create=True))
        return self.get_task(cal.id, name)

    def update_task(self, list_id: str, native_id: str, changes: TaskChanges) -> Task:
        cal = self._writable(list_id)
        obj = self._call(lambda: self.client.get(cal.id, native_id))
        vcal = icalendar.Calendar.from_ical(obj.data)
        todos = list(vcal.walk("VTODO"))
        if not todos:
            raise ProviderError("That item holds no task to update.")
        comp = todos[0]
        now = datetime.now(timezone.utc)
        if changes.name is not None:
            _replace(comp, "summary", changes.name)
        if changes.description is not None:
            _replace(comp, "description", changes.description or None)
        if changes.url is not None:
            _replace(comp, "url", changes.url or None)
        if changes.priority is not None:
            _replace(comp, "priority", changes.priority or None)
        if changes.percent is not None:
            _replace(comp, "percent-complete", changes.percent)
        if changes.clear_due:
            _replace(comp, "due", None)
        elif changes.due is not None:
            all_day = True if changes.due_all_day is None else changes.due_all_day
            _replace(comp, "due", changes.due.date() if all_day else changes.due)
        if changes.parent_uid is not None:
            _replace(comp, "related-to", changes.parent_uid or None)
        if changes.add_tags or changes.remove_tags:
            drop = set(changes.remove_tags)
            tags = [t for t in _categories(comp) if t not in drop]
            tags += [t for t in changes.add_tags if t not in tags]
            _replace(comp, "categories", tags or None)
        if changes.status is not None:
            _replace(comp, "status", changes.status.upper())
            if changes.status == "completed":
                _replace(comp, "completed", now)
                _replace(comp, "percent-complete", 100)
            else:
                _replace(comp, "completed", None)
                if changes.percent is None and comp.get("PERCENT-COMPLETE") == 100:
                    _replace(comp, "percent-complete", None)
        _replace(comp, "last-modified", now)
        _replace(comp, "dtstamp", now)
        self._call(lambda: self.client.put(cal.id, native_id, _wrap_existing(vcal),
                                           etag=obj.etag))
        return self.get_task(cal.id, native_id)

    # -- plumbing ----------------------------------------------------------

    def _call(self, fn: Callable):
        try:
            return fn()
        except CalDAVError as e:
            raise ProviderError(str(e)) from e


# ---------------------------------------------------------------------------
# iCalendar helpers
# ---------------------------------------------------------------------------


def _text(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _categories(comp) -> tuple[str, ...]:
    raw = comp.get("CATEGORIES")
    if raw is None:
        return ()
    items = raw if isinstance(raw, list) else [raw]
    out: list[str] = []
    for item in items:
        cats = getattr(item, "cats", None)
        values = cats if cats is not None else str(item).split(",")
        for v in values:
            v = str(v).strip()
            if v and v not in out:
                out.append(v)
    return tuple(out)


def _address(value) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower().startswith("mailto:"):
        text = text[7:]
    return text or None


def _attendees(comp) -> tuple[Attendee, ...]:
    raw = comp.get("ATTENDEE")
    if raw is None:
        return ()
    items = raw if isinstance(raw, list) else [raw]
    out = []
    for item in items:
        email = _address(item)
        if not email:
            continue
        params = getattr(item, "params", {}) or {}
        if str(params.get("CUTYPE", "INDIVIDUAL")).upper() in ("ROOM", "RESOURCE"):
            continue
        out.append(Attendee(
            email=email,
            name=params.get("CN"),
            response=_PARTSTAT.get(str(params.get("PARTSTAT", "NEEDS-ACTION")).upper()),
            optional=str(params.get("ROLE", "")).upper() == "OPT-PARTICIPANT",
        ))
    return tuple(out)


def _parent(comp) -> Optional[str]:
    raw = comp.get("RELATED-TO")
    if raw is None:
        return None
    items = raw if isinstance(raw, list) else [raw]
    for item in items:
        reltype = str(getattr(item, "params", {}).get("RELTYPE", "PARENT")).upper()
        if reltype == "PARENT":
            return _text(item)
    return None


def _when(prop, tz) -> tuple[Optional[datetime], bool]:
    """A DUE/DTSTART/COMPLETED value as an aware datetime, and whether it was a date."""
    if prop is None:
        return None, False
    value = getattr(prop, "dt", prop)
    if isinstance(value, datetime):
        if value.tzinfo is None:  # floating time: the user's own clock
            return value.replace(tzinfo=tz), False
        return value.astimezone(tz), False
    if isinstance(value, date):
        return datetime.combine(value, time(0), tzinfo=tz), True
    return None, False


def _span(comp, tz) -> Optional[tuple[datetime, datetime, bool]]:
    start, start_is_date = _when(comp.get("DTSTART"), tz)
    if start is None:
        return None
    end, _ = _when(comp.get("DTEND"), tz)
    if end is None:
        duration = comp.get("DURATION")
        if duration is not None and isinstance(getattr(duration, "dt", None), timedelta):
            end = start + duration.dt
        elif start_is_date:
            end = start + timedelta(days=1)  # RFC 5545: a date DTSTART alone is one day
        else:
            end = start
    return start, end, start_is_date


def _set_span(comp, start: datetime, end: datetime, all_day: bool) -> None:
    if all_day:
        comp.add("dtstart", start.date())
        comp.add("dtend", end.date())
    else:
        comp.add("dtstart", start)
        comp.add("dtend", end)


def _replace(comp, key: str, value) -> None:
    comp.pop(key.upper(), None)
    if value is not None:
        comp.add(key, value)


def _wrap(comp) -> str:
    cal = icalendar.Calendar()
    cal.add("prodid", PRODID)
    cal.add("version", "2.0")
    cal.add_component(comp)
    cal.add_missing_timezones()
    return cal.to_ical().decode("utf-8")


def _wrap_existing(vcal) -> str:
    vcal.add_missing_timezones()
    return vcal.to_ical().decode("utf-8")


def _searchable(event: Event) -> str:
    return " ".join(filter(None, [event.title, event.description, event.location])).lower()
