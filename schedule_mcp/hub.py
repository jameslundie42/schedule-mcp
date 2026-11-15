"""The hub: every provider behind one surface (D2), merged on read, routed on write.

Tools talk to this and nothing else. It owns three rules no provider can:

* **The merge** (D10): events from every account, copies of one event dropped
  by iCalUID, the writable copy kept.
* **Routing**: a write goes back to the account a record's id names. New
  events go to ``EVENT_WRITE_CALENDAR`` -- Nextcloud since the 2026-11-13 flip
  of the D3 correction -- unless a project or the caller says otherwise.
* **The project dimension** (D6): which of an item's tags are projects, and
  refusing a write that names a project the registry does not know.

Failures degrade: one unreachable backend becomes a warning beside the others'
results, never an error in place of all of them.
"""

from __future__ import annotations

import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Optional

from .config import env, env_list, local_tz
from .domain import Calendar, Event, Note, Project, Task, split_ref
from .domain.logic import day_bounds, free_slots, merge_events
from .projects import Registry, RegistryError, load_registry
from .providers.base import (
    CalendarProvider, EventChanges, EventDraft, ProviderError, TaskChanges, TaskDraft,
)

CACHE_SECONDS = 300


class HubError(ValueError):
    """A request the hub cannot route or validate. User-facing."""


@dataclass
class Result:
    items: list = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Hub:
    def __init__(self, calendars: Iterable[CalendarProvider] = (),
                 tasks=None, notes=None, registry: Optional[Registry] = None,
                 event_write_calendar: Optional[str] = None,
                 task_default_list: Optional[str] = None,
                 setup_warnings: Iterable[str] = ()) -> None:
        self.providers: dict[str, CalendarProvider] = {p.account: p for p in calendars}
        self.task_provider = tasks
        self.notes = notes
        self.registry = registry or Registry()
        self.event_write_calendar = event_write_calendar
        self.task_default_list = task_default_list
        self.setup_warnings = list(setup_warnings)
        self._fresh_at = _time.monotonic()

    # -- housekeeping ------------------------------------------------------

    def refresh_if_stale(self) -> None:
        """Drop cached calendar lists and note metadata every few minutes.

        A hosted server runs for weeks; a calendar added in the Nextcloud UI
        should appear without a restart.
        """
        if _time.monotonic() - self._fresh_at < CACHE_SECONDS:
            return
        for p in list(self.providers.values()) + [self.task_provider, self.notes]:
            if p is None:
                continue
            for attr in ("_calendars", "_collections", "_organizer"):
                if hasattr(p, attr):
                    setattr(p, attr, None)
            if hasattr(p, "forget_credentials"):
                p.forget_credentials()  # picks up a re-signed-in Google token
            if hasattr(p, "forget_cache"):
                p.forget_cache()  # the notes index
        self._fresh_at = _time.monotonic()

    @property
    def write_account(self) -> Optional[str]:
        return self.event_write_calendar.split("/", 1)[0] if self.event_write_calendar else None

    def status(self) -> dict:
        return {
            "calendar_accounts": {a: p.source for a, p in self.providers.items()},
            "tasks": self.task_provider.account if self.task_provider else None,
            "notes": f"nextcloud-notes ({self.notes.root})" if self.notes else None,
            "event_write_calendar": self.event_write_calendar,
            "task_default_list": self.task_default_list,
            "projects": len(self.registry.projects),
        }

    # -- calendars ---------------------------------------------------------

    def calendars(self, source: Optional[str] = None) -> Result:
        out = Result(warnings=list(self.setup_warnings))
        for provider in self.providers.values():
            if source and provider.source != source:
                continue
            try:
                out.items.extend(provider.calendars())
            except ProviderError as e:
                out.warnings.append(f"{provider.account}: {e}")
        return out

    def _provider(self, account: str) -> CalendarProvider:
        provider = self.providers.get(account)
        if provider is None:
            known = ", ".join(sorted(self.providers)) or "none configured"
            raise HubError(f"No calendar account {account!r} (accounts: {known}).")
        return provider

    def resolve_calendar(self, ref: str) -> tuple[CalendarProvider, Calendar]:
        """A calendar from ``account/calendar-id``, or from a unique name or id."""
        ref = (ref or "").strip()
        if "/" in ref:
            account, cid = ref.split("/", 1)
            if account in self.providers:
                provider = self.providers[account]
                for cal in provider.calendars():
                    if cal.id == cid or (cid == "primary" and cal.primary):
                        return provider, cal
                raise HubError(f"Account {account!r} has no calendar {cid!r}.")
        matches = []
        for provider in self.providers.values():
            try:
                cals = provider.calendars()
            except ProviderError:
                continue
            for cal in cals:
                if ref in (cal.id, cal.name) or ref.lower() == cal.name.lower():
                    matches.append((provider, cal))
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise HubError(f"No calendar called {ref!r}. calendars_list shows their ids.")
        options = ", ".join(c.ref for _, c in matches)
        raise HubError(f"{ref!r} matches several calendars ({options}); pass one of those ids.")

    # -- events ------------------------------------------------------------

    def events(self, start: datetime, end: datetime,
               calendars: Optional[list[str]] = None,
               project: Optional[str] = None,
               source: Optional[str] = None,
               query: Optional[str] = None) -> Result:
        out = Result(warnings=list(self.setup_warnings))
        proj = self.registry.require(project) if project else None
        targets: dict[str, Optional[list[str]]] = {}
        if calendars:
            for ref in calendars:
                provider, cal = self.resolve_calendar(ref)
                targets.setdefault(provider.account, [])
                targets[provider.account].append(cal.id)  # type: ignore[union-attr]
        else:
            targets = {a: None for a in self.providers}
            if proj:
                # A project's read calendars count even when hidden in the UI.
                for ref in proj.read_calendars + ((proj.write_calendar,) if proj.write_calendar else ()):
                    try:
                        provider, cal = self.resolve_calendar(ref)
                    except (HubError, ProviderError) as e:
                        out.warnings.append(f"project {proj.slug}: {e}")
                        continue
                    if not cal.selected:
                        extra = targets.get(provider.account)
                        if extra is None:
                            sel = [c.id for c in provider.calendars() if c.selected]
                            targets[provider.account] = sel + [cal.id]
                        else:
                            extra.append(cal.id)
        gathered: list[Event] = []
        for account, cal_ids in targets.items():
            provider = self.providers[account]
            if source and provider.source != source:
                continue
            fetch = provider.events(start, end, cal_ids, query=query)
            out.warnings.extend(f"{account}: {w}" for w in fetch.warnings)
            gathered.extend(fetch.items)
        for event in gathered:
            event.projects = self.registry.projects_in(event.tags) or event.projects
        merged = merge_events(gathered, prefer_account=self.write_account)
        if proj:
            reads = set()
            for ref in proj.read_calendars:
                try:
                    reads.add(self.resolve_calendar(ref)[1].ref)
                except (HubError, ProviderError):
                    pass
            merged = [e for e in merged
                      if proj.slug in e.projects or f"{e.account}/{e.calendar_id}" in reads]
        out.items = merged
        return out

    def events_on(self, start_date: date, end_date: date, **kwargs) -> Result:
        start, end = day_bounds(start_date, end_date, local_tz())
        return self.events(start, end, **kwargs)

    def get_event(self, ref: str) -> Event:
        account, cal_id, native = split_ref(ref)
        event = self._provider(account).get_event(cal_id, native)
        event.projects = self.registry.projects_in(event.tags) or event.projects
        return event

    def create_event(self, draft: EventDraft, calendar: Optional[str] = None,
                     notify: bool = True) -> Event:
        self._check_projects(draft.projects)
        target = calendar
        if target is None and draft.projects:
            target = self.registry.require(draft.projects[0]).write_calendar
        target = target or self.event_write_calendar
        if not target:
            raise HubError("No calendar given and EVENT_WRITE_CALENDAR is not set.")
        provider, cal = self.resolve_calendar(target)
        draft.projects = tuple(self.registry.tag_for(p) for p in draft.projects)
        event = provider.create_event(cal.id, draft, notify)
        event.projects = self.registry.projects_in(event.tags) or event.projects
        return event

    def update_event(self, ref: str, changes: EventChanges, notify: bool = True) -> Event:
        account, cal_id, native = split_ref(ref)
        provider = self._provider(account)
        if changes.projects is not None:
            self._check_projects(changes.projects)
            current = provider.get_event(cal_id, native)
            project_tags = set(self.registry.tags())
            keep = [t for t in current.tags if t not in project_tags]
            changes.projects = tuple(keep + [self.registry.tag_for(p) for p in changes.projects])
        event = provider.update_event(cal_id, native, changes, notify)
        event.projects = self.registry.projects_in(event.tags) or event.projects
        return event

    def delete_event(self, ref: str, notify: bool = True) -> Event:
        account, cal_id, native = split_ref(ref)
        provider = self._provider(account)
        event = provider.get_event(cal_id, native)
        if not event.writable:
            raise HubError(f"{event.title!r} is read-only here; it cannot be deleted.")
        provider.delete_event(cal_id, native, notify)
        return event

    def free_slots(self, day: date, duration: int, earliest: int, latest: int,
                   calendars: Optional[list[str]] = None) -> Result:
        fetched = self.events_on(day, day, calendars=calendars)
        return Result(
            items=free_slots(fetched.items, day, duration, local_tz(), earliest, latest),
            warnings=fetched.warnings,
        )

    # -- tasks -------------------------------------------------------------

    def _tasks_or_raise(self):
        if self.task_provider is None:
            raise HubError("No task backend is configured (NEXTCLOUD_URL and friends).")
        return self.task_provider

    def task_lists(self) -> Result:
        out = Result()
        if self.task_provider is None:
            out.warnings.append("No task backend configured.")
            return out
        try:
            out.items = self.task_provider.task_lists()
        except ProviderError as e:
            out.warnings.append(str(e))
        return out

    def tasks(self, project: Optional[str] = None, lists: Optional[list[str]] = None,
              status: str = "open", due_before: Optional[date] = None,
              query: Optional[str] = None, tag: Optional[str] = None) -> Result:
        out = Result()
        if self.task_provider is None:
            out.warnings.append("No task backend is configured, so tasks are unavailable.")
            return out
        list_ids = [self._list_id(l) for l in lists] if lists else None
        fetch = self.task_provider.tasks(list_ids)
        out.warnings.extend(fetch.warnings)
        proj = self.registry.require(project) if project else None
        needle = (query or "").lower()
        for task in fetch.items:
            task.projects = self.registry.projects_in(task.tags)
            if status == "open" and not task.open:
                continue
            if status in ("completed", "cancelled", "in-process", "needs-action") and task.status != status:
                continue
            if proj and proj.slug not in task.projects:
                continue
            if tag and tag not in task.tags:
                continue
            if due_before and (task.due is None or task.due.date() >= due_before):
                continue
            if needle and needle not in f"{task.name} {task.description or ''}".lower():
                continue
            out.items.append(task)
        far = datetime.max.replace(tzinfo=local_tz())
        out.items.sort(key=lambda t: (t.due or far, t.priority or 10, t.name.lower()))
        return out

    def _list_id(self, ref: str) -> str:
        ref = (ref or "").strip()
        provider = self._tasks_or_raise()
        if "/" in ref:
            account, slug = ref.split("/", 1)
            if account != provider.account:
                raise HubError(f"Tasks live in {provider.account!r}, not {account!r}.")
            return slug
        for cal in provider.task_lists():
            if ref in (cal.id, cal.name) or ref.lower() == cal.name.lower():
                return cal.id
        return ref

    def get_task(self, ref: str) -> Task:
        provider = self._tasks_or_raise()
        account, list_id, native = split_ref(ref)
        if account != provider.account:
            raise HubError(f"{ref!r} is not a task id.")
        task = provider.get_task(list_id, native)
        task.projects = self.registry.projects_in(task.tags)
        return task

    def find_task_by_uid(self, uid: str) -> Optional[Task]:
        fetch = self._tasks_or_raise().tasks(None)
        for task in fetch.items:
            if task.uid == uid:
                return task
        return None

    def create_task(self, draft: TaskDraft, project: Optional[str] = None,
                    list_ref: Optional[str] = None) -> Task:
        provider = self._tasks_or_raise()
        proj = self.registry.require(project) if project else None
        if proj and proj.tag not in draft.tags:
            draft.tags = (proj.tag,) + tuple(draft.tags)
        target = list_ref or (proj.task_list if proj else None) or self.task_default_list
        if not target:
            raise HubError("No task list given and TASK_DEFAULT_LIST is not set.")
        task = provider.create_task(self._list_id(target), draft)
        task.projects = self.registry.projects_in(task.tags)
        return task

    def update_task(self, ref: str, changes: TaskChanges, project: Optional[str] = None) -> Task:
        provider = self._tasks_or_raise()
        account, list_id, native = split_ref(ref)
        if account != provider.account:
            raise HubError(f"{ref!r} is not a task id.")
        if project:
            changes.add_tags = (self.registry.tag_for(project),) + tuple(changes.add_tags)
        task = provider.update_task(list_id, native, changes)
        task.projects = self.registry.projects_in(task.tags)
        return task

    # -- notes -------------------------------------------------------------

    def _notes_or_raise(self):
        if self.notes is None:
            raise HubError("Nextcloud Notes is not configured (NEXTCLOUD_NOTES_ROOT, "
                           "alongside the Nextcloud settings).")
        return self.notes

    def note(self, note_id: str, max_chars: int) -> Note:
        return self._notes_or_raise().get_note(note_id, max_chars)

    def project_notes(self, project: str, budget: int) -> list[Note]:
        """A project's notes, newest first, the newest with text up to ``budget`` chars."""
        proj = self.registry.require(project)
        return self._notes_or_raise().notes_with_content(proj.notes_folder, budget)

    def search_notes(self, query: str, project: Optional[str], limit: int) -> list[Note]:
        notes = self._notes_or_raise()
        folder = self.registry.require(project).notes_folder if project else ""
        return notes.search(query, folder=folder, limit=limit)

    def _note_folder(self, project: Optional[str], category: Optional[str]) -> Optional[str]:
        """Where a write goes, below the notes root: the project's folder, then ``category``.

        None when neither is given (an update that does not move the note).
        """
        if project is None and category is None:
            return None
        base = self.registry.require(project).notes_folder if project else ""
        return "/".join(p for p in (base, (category or "").strip("/")) if p)

    def create_note(self, title: str, content: str, project: Optional[str],
                    category: Optional[str], favorite: bool = False) -> Note:
        folder = self._note_folder(project, category) or ""
        return self._notes_or_raise().create_note(title, content, folder, favorite)

    def update_note(self, note_id: str, *, title: Optional[str] = None,
                    content: Optional[str] = None, append: Optional[str] = None,
                    project: Optional[str] = None, category: Optional[str] = None,
                    favorite: Optional[bool] = None) -> Note:
        return self._notes_or_raise().update_note(
            note_id, title=title, content=content, append=append,
            folder=self._note_folder(project, category), favorite=favorite)

    def delete_note(self, note_id: str) -> Note:
        return self._notes_or_raise().delete_note(note_id)

    # -- validation --------------------------------------------------------

    def _check_projects(self, slugs: Iterable[str]) -> None:
        for slug in slugs:
            try:
                self.registry.require(slug)
            except RegistryError as e:
                raise HubError(str(e)) from e


# ---------------------------------------------------------------------------
# Construction from the environment
# ---------------------------------------------------------------------------

_HUB: Optional[Hub] = None


def get_hub() -> Hub:
    global _HUB
    if _HUB is None:
        _HUB = build_hub()
    _HUB.refresh_if_stale()
    return _HUB


def set_hub(hub: Optional[Hub]) -> None:
    """Install a hub (tests), or clear it so the next call rebuilds from env."""
    global _HUB
    _HUB = hub


def build_hub() -> Hub:
    from .providers.google import GoogleProvider

    warnings: list[str] = []
    providers: list[CalendarProvider] = []

    for label in env_list("GOOGLE_ACCOUNTS", "google"):
        providers.append(GoogleProvider(account=label, label=label))

    tasks = None
    nc_url, nc_user, nc_pass = env("NEXTCLOUD_URL"), env("NEXTCLOUD_USER"), env("NEXTCLOUD_APP_PASSWORD")
    if nc_url and nc_user and nc_pass:
        from .clients.caldav import CalDAVClient
        from .providers.nextcloud import NextcloudProvider

        nc = NextcloudProvider(
            account=env("NEXTCLOUD_ACCOUNT", "nextcloud"),
            client=CalDAVClient(nc_url, nc_user, nc_pass),
            task_lists=env_list("NEXTCLOUD_TASK_LISTS") or None,
        )
        providers.append(nc)
        tasks = nc
    elif nc_url or nc_user or nc_pass:
        warnings.append("Nextcloud is half-configured: NEXTCLOUD_URL, NEXTCLOUD_USER and "
                        "NEXTCLOUD_APP_PASSWORD are all needed.")

    notes = None
    notes_root = env("NEXTCLOUD_NOTES_ROOT")
    if notes_root and nc_url and nc_user and nc_pass:
        from .providers.nextcloud_notes import NextcloudNotesProvider

        try:
            notes = NextcloudNotesProvider(nc_url, nc_user, nc_pass, notes_root)
        except ProviderError as e:
            warnings.append(str(e))
    elif notes_root:
        warnings.append("NEXTCLOUD_NOTES_ROOT is set but Nextcloud is not configured, so "
                        "notes are off.")

    try:
        registry = load_registry()
    except RegistryError as e:
        warnings.append(str(e))
        registry = Registry()

    return Hub(
        calendars=providers,
        tasks=tasks,
        notes=notes,
        registry=registry,
        event_write_calendar=env("EVENT_WRITE_CALENDAR"),
        task_default_list=env("TASK_DEFAULT_LIST"),
        setup_warnings=warnings,
    )
