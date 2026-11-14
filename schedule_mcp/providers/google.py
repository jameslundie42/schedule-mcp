"""Google Calendar, one instance per signed-in account (D10).

Reads every *selected* calendar the account can see and merges them, which is
the fix for defect #10 (every tool used to read one calendar of nine). Writes
route back to the calendar the event came from.

Google has no ``CATEGORIES``, so an event's projects ride in a private extended
property, ``projects`` (comma-separated slugs). Events made elsewhere simply
carry none.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Callable, Optional

from google.auth.exceptions import RefreshError

from ..auth.google_auth import GoogleAuthError, auth_command
from ..clients.gcal import GoogleTransport, HttpError, describe_http_error
from ..config import local_tz
from ..domain import Attendee, Calendar, Event
from .base import EventChanges, EventDraft, Fetch, ProviderError, ReadOnlyError

WRITABLE_ROLES = ("owner", "writer")

_RESPONSE = {
    "needsAction": "needs-action",
    "accepted": "accepted",
    "declined": "declined",
    "tentative": "tentative",
}


class GoogleProvider:
    source = "google"

    def __init__(self, account: str = "google",
                 transport: Optional[GoogleTransport] = None,
                 label: Optional[str] = None) -> None:
        self.account = account
        self.transport = transport or GoogleTransport(label)
        self._calendars: Optional[dict[str, Calendar]] = None

    # -- calendars ---------------------------------------------------------

    def calendars(self) -> list[Calendar]:
        return list(self._calendar_map().values())

    def _calendar_map(self) -> dict[str, Calendar]:
        if self._calendars is None:
            raw = self._call(self.transport.calendar_list)
            cals: dict[str, Calendar] = {}
            for item in raw:
                role = item.get("accessRole", "")
                cals[item["id"]] = Calendar(
                    account=self.account,
                    source=self.source,
                    id=item["id"],
                    name=item.get("summaryOverride") or item.get("summary") or item["id"],
                    writable=role in WRITABLE_ROLES,
                    selected=bool(item.get("selected", False)) or bool(item.get("primary")),
                    has_events=True,
                    has_tasks=False,
                    primary=bool(item.get("primary", False)),
                    access=role or None,
                )
            self._calendars = cals
        return self._calendars

    def _calendar(self, calendar_id: str) -> Calendar:
        if calendar_id == "primary":
            for cal in self._calendar_map().values():
                if cal.primary:
                    return cal
        cal = self._calendar_map().get(calendar_id)
        if cal is None:
            raise ProviderError(
                f"No calendar {calendar_id!r} on Google account {self.account!r}. "
                "calendars_list shows the ones it can see."
            )
        return cal

    # -- reads -------------------------------------------------------------

    def events(self, start: datetime, end: datetime,
               calendar_ids: Optional[list[str]] = None,
               query: Optional[str] = None) -> Fetch:
        out = Fetch()
        try:
            cmap = self._calendar_map()
        except ProviderError as e:
            out.warnings.append(str(e))
            return out
        if calendar_ids is None:
            targets = [c for c in cmap.values() if c.selected]
        else:
            targets = []
            for cid in calendar_ids:
                try:
                    targets.append(self._calendar(cid))
                except ProviderError as e:
                    out.warnings.append(str(e))
        for cal in targets:
            try:
                raw = self._call(lambda: self.transport.events(cal.id, start, end, query=query))
            except ProviderError as e:
                out.warnings.append(f"{cal.name}: {e}")
                continue
            for item in raw:
                event = self.normalize(item, cal)
                if event is not None:
                    out.items.append(event)
        return out

    def get_event(self, calendar_id: str, native_id: str) -> Event:
        cal = self._calendar(calendar_id)
        raw = self._call(lambda: self.transport.get(cal.id, native_id))
        event = self.normalize(raw, cal)
        if event is None:
            raise ProviderError("That event has no usable start or end.")
        return event

    # -- writes ------------------------------------------------------------

    def create_event(self, calendar_id: str, draft: EventDraft, notify: bool) -> Event:
        cal = self._writable(calendar_id)
        body = {
            "summary": draft.title,
            **_span_body(draft.start, draft.end, draft.all_day),
        }
        if draft.description:
            body["description"] = draft.description
        if draft.location:
            body["location"] = draft.location
        if not draft.busy:
            body["transparency"] = "transparent"
        if draft.projects:
            body["extendedProperties"] = {"private": {"projects": ",".join(draft.projects)}}
        if draft.attendees:
            body["attendees"] = [_attendee_body(a) for a in draft.attendees]
        raw = self._call(lambda: self.transport.insert(cal.id, body, _send(notify)))
        return self.normalize(raw, cal)  # type: ignore[return-value]

    def update_event(self, calendar_id: str, native_id: str, changes: EventChanges,
                     notify: bool) -> Event:
        cal = self._writable(calendar_id)
        current = self.get_event(cal.id, native_id)
        if not current.writable:
            raise ReadOnlyError(
                f"{current.title!r} was organized by someone else, so Google will not "
                "accept changes to it from this account."
            )
        body: dict = {}
        if changes.title is not None:
            body["summary"] = changes.title
        if changes.description is not None:
            body["description"] = changes.description
        if changes.location is not None:
            body["location"] = changes.location
        if changes.busy is not None:
            body["transparency"] = "opaque" if changes.busy else "transparent"
        if changes.touches_time():
            all_day = current.all_day if changes.all_day is None else changes.all_day
            start = changes.start or current.start
            end = changes.end or _keep_length(current, start)
            body.update(_span_body(start, end, all_day))
        if changes.projects is not None:
            body["extendedProperties"] = {"private": {"projects": ",".join(changes.projects)}}
        if changes.add_attendees or changes.remove_attendees:
            drop = {e.lower() for e in changes.remove_attendees}
            keep = [a for a in current.attendees if a.email.lower() not in drop]
            have = {a.email.lower() for a in keep}
            keep += [a for a in changes.add_attendees if a.email.lower() not in have]
            body["attendees"] = [_attendee_body(a) for a in keep]
        if not body:
            return current
        raw = self._call(lambda: self.transport.patch(cal.id, native_id, body, _send(notify)))
        return self.normalize(raw, cal)  # type: ignore[return-value]

    def delete_event(self, calendar_id: str, native_id: str, notify: bool) -> None:
        cal = self._writable(calendar_id)
        self._call(lambda: self.transport.delete(cal.id, native_id, _send(notify)))

    def _writable(self, calendar_id: str) -> Calendar:
        cal = self._calendar(calendar_id)
        if not cal.writable:
            raise ReadOnlyError(
                f"Calendar {cal.name!r} is {cal.access or 'read-only'} to Google account "
                f"{self.account!r}; it cannot be written to."
            )
        return cal

    # -- plumbing ----------------------------------------------------------

    def _call(self, fn: Callable):
        try:
            return fn()
        except GoogleAuthError as e:
            self.forget_credentials()
            raise ProviderError(str(e)) from e
        except RefreshError as e:
            # The cached credentials expired mid-session and Google refused the
            # refresh. Drop them, so a token file replaced since (the weekly
            # re-sign-in) is read on the next call without a restart.
            self.forget_credentials()
            raise ProviderError(
                f"Google refused to refresh the saved token ({e}). Run "
                f"`{auth_command(getattr(self.transport, "label", None))}` to sign in again; the server "
                "picks the new token up on its next Google call.") from e
        except HttpError as e:
            raise ProviderError(describe_http_error(e)) from e

    def forget_credentials(self) -> None:
        """Rebuild the API client, re-reading the token file, on the next call."""
        self.transport._service = None

    def normalize(self, item: dict, cal: Calendar) -> Optional[Event]:
        """One Google ``events`` resource as a domain Event.

        Returns None for an event whose start or end will not parse; Google does
        not send those, but the walkers have always skipped them rather than
        failing a whole week over one record.
        """
        tz = local_tz()
        span = _parse_span(item, tz)
        if span is None:
            return None
        start, end, all_day = span
        organizer = item.get("organizer") or {}
        own = organizer.get("self", True) or item.get("guestsCanModify", False)
        private = (item.get("extendedProperties") or {}).get("private") or {}
        projects = tuple(p for p in (private.get("projects") or "").split(",") if p)
        attendees = tuple(
            Attendee(
                email=a.get("email", ""),
                name=a.get("displayName"),
                response=_RESPONSE.get(a.get("responseStatus", "")),
                optional=bool(a.get("optional", False)),
            )
            for a in item.get("attendees", [])
            if a.get("email") and not a.get("resource")
        )
        return Event(
            account=self.account,
            source=self.source,
            calendar_id=cal.id,
            calendar_name=cal.name,
            native_id=item.get("id", ""),
            title=item.get("summary") or "(no title)",
            start=start,
            end=end,
            all_day=all_day,
            busy=item.get("transparency", "opaque") != "transparent",
            writable=cal.writable and bool(own),
            status=item.get("status", "confirmed"),
            location=item.get("location"),
            description=item.get("description"),
            url=item.get("htmlLink"),
            uid=item.get("iCalUID"),
            recurring=bool(item.get("recurringEventId")),
            tags=projects,
            projects=projects,
            attendees=attendees,
            organizer=organizer.get("email"),
        )


def _parse_span(item: dict, tz) -> Optional[tuple[datetime, datetime, bool]]:
    """Google reports timed events with an offset and all-day events as a bare date.

    A bare date is attached to LOCAL_TIMEZONE before anything compares it --
    handing a naive datetime to ``.astimezone()`` resolves it against the host's
    zone instead, which was defect #3.
    """
    s = item.get("start") or {}
    e = item.get("end") or {}
    try:
        if s.get("dateTime") and e.get("dateTime"):
            return (datetime.fromisoformat(s["dateTime"]).astimezone(tz),
                    datetime.fromisoformat(e["dateTime"]).astimezone(tz), False)
        if s.get("date") and e.get("date"):
            return (datetime.combine(date.fromisoformat(s["date"]), time(0), tzinfo=tz),
                    datetime.combine(date.fromisoformat(e["date"]), time(0), tzinfo=tz),
                    True)
    except (ValueError, TypeError):
        return None
    return None


def _span_body(start: datetime, end: datetime, all_day: bool) -> dict:
    if all_day:
        return {"start": {"date": start.date().isoformat()},
                "end": {"date": end.date().isoformat()}}
    tzname = str(local_tz())
    return {"start": {"dateTime": start.isoformat(), "timeZone": tzname},
            "end": {"dateTime": end.isoformat(), "timeZone": tzname}}


def _keep_length(current: Event, new_start: datetime) -> datetime:
    if current.start and current.end:
        return new_start + (current.end - current.start)
    return new_start + timedelta(hours=1)


def _attendee_body(a: Attendee) -> dict:
    body: dict = {"email": a.email}
    if a.name:
        body["displayName"] = a.name
    if a.optional:
        body["optional"] = True
    return body


def _send(notify: bool) -> str:
    return "all" if notify else "none"
