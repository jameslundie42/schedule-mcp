"""The provider interface: what each backend instance offers the hub.

**Multiple instances of one type** (D10). A provider is constructed per
*account*, and the account label -- not the type -- is what a record's id
routes on. Two Google accounts are two ``GoogleProvider`` objects; nothing in
the hub keys on ``source`` to find a provider.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Protocol, runtime_checkable

from ..domain import Attendee, Calendar, Event, Task


class ProviderError(RuntimeError):
    """A backend refused or could not be reached. The message is user-facing."""


class ReadOnlyError(ProviderError):
    """A write aimed at something that cannot be written to."""


@dataclass
class EventDraft:
    """The fields of a new event, already validated and in LOCAL_TIMEZONE."""

    title: str
    start: datetime
    end: datetime  # exclusive, also for all-day events
    all_day: bool = False
    description: Optional[str] = None
    location: Optional[str] = None
    busy: bool = True
    projects: tuple[str, ...] = ()
    attendees: tuple[Attendee, ...] = ()
    url: Optional[str] = None


@dataclass
class EventChanges:
    """A partial update. ``None`` means leave it alone."""

    title: Optional[str] = None
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    all_day: Optional[bool] = None
    description: Optional[str] = None
    location: Optional[str] = None
    busy: Optional[bool] = None
    projects: Optional[tuple[str, ...]] = None
    add_attendees: tuple[Attendee, ...] = ()
    remove_attendees: tuple[str, ...] = ()

    def touches_time(self) -> bool:
        return self.start is not None or self.end is not None or self.all_day is not None


@dataclass
class TaskDraft:
    name: str
    due: Optional[datetime] = None
    due_all_day: bool = True
    priority: Optional[int] = None
    description: Optional[str] = None
    url: Optional[str] = None
    tags: tuple[str, ...] = ()
    parent_uid: Optional[str] = None
    status: str = "needs-action"


@dataclass
class TaskChanges:
    name: Optional[str] = None
    status: Optional[str] = None
    due: Optional[datetime] = None
    due_all_day: Optional[bool] = None
    clear_due: bool = False
    priority: Optional[int] = None
    description: Optional[str] = None
    url: Optional[str] = None
    percent: Optional[int] = None
    add_tags: tuple[str, ...] = ()
    remove_tags: tuple[str, ...] = ()
    parent_uid: Optional[str] = None


@dataclass
class Fetch:
    """Records from one call, plus anything that failed along the way.

    A merged view degrades rather than fails: one unreachable calendar becomes
    a warning beside the other calendars' events, not an error in place of
    all of them. The warnings travel to the tool response so a gap is visible.
    """

    items: list = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@runtime_checkable
class CalendarProvider(Protocol):
    account: str
    source: str

    def calendars(self) -> list[Calendar]: ...

    def events(self, start: datetime, end: datetime,
               calendar_ids: Optional[list[str]] = None,
               query: Optional[str] = None) -> Fetch: ...

    def get_event(self, calendar_id: str, native_id: str) -> Event: ...

    def create_event(self, calendar_id: str, draft: EventDraft, notify: bool) -> Event: ...

    def update_event(self, calendar_id: str, native_id: str, changes: EventChanges,
                     notify: bool) -> Event: ...

    def delete_event(self, calendar_id: str, native_id: str, notify: bool) -> None: ...


@runtime_checkable
class TaskProvider(Protocol):
    account: str

    def task_lists(self) -> list[Calendar]: ...

    def tasks(self, list_ids: Optional[list[str]] = None) -> Fetch: ...

    def get_task(self, list_id: str, native_id: str) -> Task: ...

    def create_task(self, list_id: str, draft: TaskDraft) -> Task: ...

    def update_task(self, list_id: str, native_id: str, changes: TaskChanges) -> Task: ...
