"""The normalized shapes every provider maps into, and every tool speaks.

No wire format reaches past this module: a Google dict, a VEVENT and a Trilium
note all become one of these before ``tools/`` sees them. See
docs/v2-architecture.md section 4 for why each field exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

# ---------------------------------------------------------------------------
# References
#
# A record is addressed by one opaque-looking string, ``<account>/<calendar>/<id>``,
# so a write can be routed back to the backend the record came from (D10:
# routing, not mirroring) without the caller tracking three fields. The account
# label never contains "/", and neither does a provider-native id (a Google
# event id, or a CalDAV object's file name), so the middle part may.
# ---------------------------------------------------------------------------


def make_ref(account: str, container: str, native_id: str) -> str:
    return f"{account}/{container}/{native_id}"


def split_ref(ref: str) -> tuple[str, str, str]:
    """``(account, container, native_id)``, or ValueError for a malformed ref."""
    ref = (ref or "").strip()
    first = ref.find("/")
    last = ref.rfind("/")
    if first <= 0 or last == first or last == len(ref) - 1:
        raise ValueError(
            f"{ref!r} is not a record id. Ids look like 'account/calendar/item' "
            "and come from a listing tool; pass one back unchanged."
        )
    return ref[:first], ref[first + 1:last], ref[last + 1:]


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Attendee:
    email: str
    name: Optional[str] = None
    # accepted | declined | tentative | needs-action | delegated
    response: Optional[str] = None
    optional: bool = False

    def to_dict(self) -> dict:
        out = {"email": self.email}
        if self.name:
            out["name"] = self.name
        if self.response:
            out["response"] = self.response
        if self.optional:
            out["optional"] = True
        return out


@dataclass
class Calendar:
    """A calendar or task list, on any backend."""

    account: str
    source: str  # google | nextcloud
    id: str  # provider-native: a Google calendar id, or a CalDAV collection slug
    name: str
    writable: bool
    # Whether it counts toward the merged views by default. Google's own
    # "selected" flag, or Nextcloud's calendar-enabled; a hidden calendar is
    # still reachable by naming it.
    selected: bool = True
    has_events: bool = True
    has_tasks: bool = False
    primary: bool = False
    subscription: bool = False
    access: Optional[str] = None  # Google accessRole, or owner/shared/subscribed

    @property
    def ref(self) -> str:
        return f"{self.account}/{self.id}"

    def to_dict(self) -> dict:
        out = {
            "id": self.ref,
            "name": self.name,
            "source": self.source,
            "writable": self.writable,
            "selected": self.selected,
        }
        kinds = [k for k, on in (("events", self.has_events), ("tasks", self.has_tasks)) if on]
        out["holds"] = kinds
        if self.primary:
            out["primary"] = True
        if self.subscription:
            out["subscription"] = True
        if self.access:
            out["access"] = self.access
        return out


@dataclass
class Event:
    account: str
    source: str
    calendar_id: str
    native_id: str
    title: str
    # Both aware, in LOCAL_TIMEZONE. For an all-day event ``end`` is the
    # EXCLUSIVE midnight after the last day, as both specs store it.
    start: Optional[datetime]
    end: Optional[datetime]
    all_day: bool = False
    busy: bool = True
    writable: bool = False
    status: str = "confirmed"  # confirmed | tentative | cancelled
    calendar_name: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    url: Optional[str] = None
    uid: Optional[str] = None  # iCalUID: the D10 dedup key
    recurring: bool = False
    recurrence: Optional[str] = None
    tags: tuple[str, ...] = ()
    projects: tuple[str, ...] = ()
    attendees: tuple[Attendee, ...] = ()
    organizer: Optional[str] = None
    external_ref: Optional[str] = None
    also_in: tuple[str, ...] = ()  # calendars that carried a dropped duplicate

    @property
    def id(self) -> str:
        return make_ref(self.account, self.calendar_id, self.native_id)

    @property
    def window(self) -> Optional[tuple[datetime, datetime]]:
        if self.start is None or self.end is None:
            return None
        return self.start, self.end

    def to_dict(self, *, detail: bool = False) -> dict:
        out: dict = {"id": self.id, "title": self.title}
        out.update(format_span(self.start, self.end, self.all_day))
        if self.location:
            out["location"] = self.location
        out["calendar"] = self.calendar_name or self.calendar_id
        out["source"] = self.source
        if not self.busy:
            out["busy"] = False
        if not self.writable:
            out["writable"] = False
        if self.status and self.status != "confirmed":
            out["status"] = self.status
        if self.recurring:
            out["recurring"] = True
        if self.projects:
            out["projects"] = list(self.projects)
        if self.attendees:
            out["attendees"] = [a.to_dict() for a in self.attendees]
        if self.also_in:
            out["also_in"] = list(self.also_in)
        if detail:
            if self.description:
                out["description"] = self.description
            if self.url:
                out["url"] = self.url
            if self.tags:
                out["tags"] = list(self.tags)
            if self.organizer:
                out["organizer"] = self.organizer
            if self.recurrence:
                out["recurrence"] = self.recurrence
            if self.uid:
                out["uid"] = self.uid
            if self.external_ref:
                out["external_ref"] = self.external_ref
        return out


TASK_STATUSES = ("needs-action", "in-process", "completed", "cancelled")


@dataclass
class Task:
    account: str
    list_id: str
    native_id: str  # the CalDAV object's file name
    uid: str
    name: str
    status: str = "needs-action"
    list_name: Optional[str] = None
    due: Optional[datetime] = None  # aware, LOCAL_TIMEZONE
    due_all_day: bool = False
    start: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    priority: Optional[int] = None  # 1 (high) .. 9 (low); None = unset
    percent: Optional[int] = None
    description: Optional[str] = None
    url: Optional[str] = None
    tags: tuple[str, ...] = ()
    projects: tuple[str, ...] = ()
    parent_uid: Optional[str] = None
    external_ref: Optional[str] = None
    etag: Optional[str] = None
    source: str = "nextcloud"

    @property
    def id(self) -> str:
        return make_ref(self.account, self.list_id, self.native_id)

    @property
    def open(self) -> bool:
        return self.status in ("needs-action", "in-process")

    def due_date(self) -> Optional[date]:
        return self.due.date() if self.due else None

    def to_dict(self, *, detail: bool = False) -> dict:
        out: dict = {"id": self.id, "name": self.name, "status": self.status}
        out["list"] = self.list_name or self.list_id
        if self.due:
            out["due"] = (
                self.due.date().isoformat() if self.due_all_day else self.due.isoformat()
            )
        if self.priority:
            out["priority"] = priority_label(self.priority)
        if self.projects:
            out["projects"] = list(self.projects)
        other = [t for t in self.tags if t not in self.projects]
        if other:
            out["tags"] = other
        if self.percent:
            out["percent_complete"] = self.percent
        if self.parent_uid:
            out["parent_uid"] = self.parent_uid
        if detail:
            out["uid"] = self.uid
            if self.description:
                out["description"] = self.description
            if self.url:
                out["url"] = self.url
            if self.start:
                out["start"] = self.start.isoformat()
            if self.completed_at:
                out["completed_at"] = self.completed_at.isoformat()
            if self.external_ref:
                out["external_ref"] = self.external_ref
        elif self.description:
            out["has_description"] = True
        return out


@dataclass
class Project:
    slug: str
    display_name: Optional[str] = None
    trilium_note_id: Optional[str] = None
    task_tag: Optional[str] = None  # defaults to the slug
    task_list: Optional[str] = None  # default list for new tasks, a calendar ref
    write_calendar: Optional[str] = None  # a calendar ref
    read_calendars: tuple[str, ...] = ()

    @property
    def tag(self) -> str:
        return self.task_tag or self.slug

    def to_dict(self) -> dict:
        out: dict = {"slug": self.slug}
        if self.display_name:
            out["name"] = self.display_name
        if self.task_tag and self.task_tag != self.slug:
            out["tag"] = self.task_tag
        if self.trilium_note_id:
            out["trilium_note_id"] = self.trilium_note_id
        if self.task_list:
            out["task_list"] = self.task_list
        if self.write_calendar:
            out["write_calendar"] = self.write_calendar
        if self.read_calendars:
            out["read_calendars"] = list(self.read_calendars)
        return out


@dataclass
class Note:
    """A Trilium note, already checked against the configured subtree."""

    id: str
    title: str
    type: str = "text"
    mime: Optional[str] = None
    modified: Optional[str] = None
    parent_ids: tuple[str, ...] = ()
    child_ids: tuple[str, ...] = ()
    labels: dict = field(default_factory=dict)
    path: tuple[str, ...] = ()  # titles from just under the root down to this note
    url: Optional[str] = None
    content: Optional[str] = None
    truncated: bool = False

    def to_dict(self, *, content: bool = False) -> dict:
        out: dict = {"id": self.id, "title": self.title}
        if self.path:
            out["path"] = " / ".join(self.path)
        if self.modified:
            out["modified"] = self.modified
        if self.type != "text":
            out["type"] = self.type
        if self.labels:
            out["labels"] = self.labels
        if self.url:
            out["url"] = self.url
        if content:
            out["content"] = self.content or ""
            if self.truncated:
                out["truncated"] = True
        return out


# ---------------------------------------------------------------------------
# Formatting helpers shared by the records above
# ---------------------------------------------------------------------------


def format_span(start: Optional[datetime], end: Optional[datetime], all_day: bool) -> dict:
    """``start``/``end`` for output.

    All-day events report dates with an INCLUSIVE end -- the last day the event
    covers -- because an exclusive end reads as one day too many to a person or
    a model. ``events_create`` takes the same convention. Internally the end
    stays exclusive, as both specs store it.
    """
    if start is None or end is None:
        return {"start": None, "end": None}
    if all_day:
        last = end - timedelta(days=1) if end > start else start
        return {"all_day": True, "start": start.date().isoformat(), "end": last.date().isoformat()}
    return {"start": start.isoformat(), "end": end.isoformat()}


_PRIORITY_LABELS = {1: "high", 2: "high", 3: "high", 4: "high", 5: "medium",
                    6: "low", 7: "low", 8: "low", 9: "low"}


def priority_label(value: int) -> str:
    return _PRIORITY_LABELS.get(value, str(value))


PRIORITY_VALUES = {"high": 1, "medium": 5, "low": 9}
