"""Synthesis tools that work across a date range and across backends."""


from datetime import datetime, timedelta
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

from ..config import local_tz
from ..domain.logic import find_conflicts, parse_date, parse_datetime, week_bounds
from ..providers.base import EventDraft
from ._common import run, with_warnings


def _tasks_snapshot(hub, start, end, today) -> tuple[dict, list[str]]:
    """Open tasks: overdue, due in [start, end], and in progress.

    Returned only when a task backend exists. Without one the keys are absent
    rather than empty, because an empty ``overdue`` reads as "nothing overdue"
    instead of "not available" (the Phase 1 rule, kept).
    """
    if hub.task_provider is None:
        return {}, ["No task backend configured; tasks are not included."]
    res = hub.tasks(status="open")
    overdue, due, doing = [], [], []
    for t in res.items:
        d = t.due_date()
        if d is not None and d < today:
            overdue.append(t)
        elif d is not None and start <= d <= end:
            due.append(t)
        elif t.status == "in-process":
            doing.append(t)
    return {
        "overdue_tasks": [t.to_dict() for t in overdue],
        "tasks_due": [t.to_dict() for t in due],
        "tasks_in_progress": [t.to_dict() for t in doing],
    }, res.warnings


def register_schedule_tools(mcp: FastMCP) -> None:

    # ------------------------------------------------------------------
    class WeekOverviewInput(BaseModel):
        model_config = ConfigDict(extra="forbid")
        date: Optional[str] = Field(default=None, description=(
            "Any date in the week (ISO). Defaults to the current week."))
        project: Optional[str] = Field(default=None, description="Only this project's events and tasks.")

    @mcp.tool(name="schedule_week_overview", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def schedule_week_overview(params: WeekOverviewInput) -> str:
        """
        The 'how does my week look?' view, Monday to Sunday.

        Events from every selected calendar on every account, merged with
        duplicates removed; open tasks due this week, overdue tasks, and tasks in
        progress; and any overlapping events. Warnings name any backend that
        could not be read, so a gap is visible rather than silent.
        """
        def go(hub):
            tz = local_tz()
            anchor = parse_date(params.date) if params.date else datetime.now(tz).date()
            monday, sunday = week_bounds(anchor)
            res = hub.events_on(monday, sunday, project=params.project)
            out = {
                "week_range": {"start": monday.isoformat(), "end": sunday.isoformat()},
                "calendar_events": [e.to_dict() for e in res.items],
            }
            warnings = list(res.warnings)
            if hub.task_provider is not None:
                snap, w = _tasks_snapshot(hub, monday, sunday, datetime.now(tz).date())
                if params.project:
                    snap = {k: [t for t in v if params.project in t.get("projects", [])]
                            for k, v in snap.items()}
                out.update(snap)
                warnings += w
            conflicts = find_conflicts(res.items)
            out["overlaps"] = conflicts["overlaps"]
            out["summary"] = {
                "event_count": len(res.items),
                **({"overdue_count": len(out["overdue_tasks"]),
                    "due_this_week_count": len(out["tasks_due"])} if "overdue_tasks" in out else {}),
            }
            return with_warnings(out, warnings)
        return await run(go, "building week overview")

    # ------------------------------------------------------------------
    class DayBriefInput(BaseModel):
        model_config = ConfigDict(extra="forbid")
        date: Optional[str] = Field(default=None, description="ISO date; defaults to today.")
        lookahead_days: int = Field(default=3, ge=0, le=14, description=(
            "Also list tasks due and events within this many days after the date."))

    @mcp.tool(name="schedule_day_brief", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def schedule_day_brief(params: DayBriefInput) -> str:
        """
        Everything for a morning summary in one call.

        Today's events in order, with conflicts and tight transitions; the free
        time left between 08:00 and 20:00; the next few days' events; open tasks
        that are overdue, due today, due soon, or in progress. Warnings name any
        backend that could not be read.
        """
        def go(hub):
            tz = local_tz()
            now = datetime.now(tz)
            day = parse_date(params.date) if params.date else now.date()
            horizon = day + timedelta(days=params.lookahead_days)
            res = hub.events_on(day, horizon)
            today = [e for e in res.items if e.start and e.start.date() <= day <= (e.end - timedelta(microseconds=1)).date()]
            later = [e for e in res.items if e.start and e.start.date() > day]
            conflicts = find_conflicts(today)
            busy = sum(
                ((min(e.end, _at(day, 20, tz)) - max(e.start, _at(day, 8, tz))).total_seconds()
                 for e in today if e.busy and not e.all_day and e.end > _at(day, 8, tz)
                 and e.start < _at(day, 20, tz)), 0.0)
            out = {
                "date": day.isoformat(),
                "weekday": day.strftime("%A"),
                "today": [e.to_dict() for e in today],
                "conflicts": {k: conflicts[k] for k in ("overlaps", "tight_transitions", "long_events")},
                "scheduled_hours_8_to_20": round(busy / 3600, 1),
                "coming_up": [e.to_dict() for e in later],
            }
            warnings = list(res.warnings)
            if hub.task_provider is not None:
                # Overdue relative to the brief's own day, so a brief is reproducible.
                snap, w = _tasks_snapshot(hub, day, horizon, day)
                due_today = [t for t in snap["tasks_due"] if t.get("due", "")[:10] == day.isoformat()]
                due_soon = [t for t in snap["tasks_due"] if t not in due_today]
                out.update({
                    "overdue_tasks": snap["overdue_tasks"],
                    "tasks_due_today": due_today,
                    "tasks_due_soon": due_soon,
                    "tasks_in_progress": snap["tasks_in_progress"],
                })
                warnings += w
            return with_warnings(out, warnings)
        return await run(go, "building the day brief")

    # ------------------------------------------------------------------
    class ScheduleTaskBlockInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        start: str = Field(..., description="ISO datetime the block starts.")
        end: str = Field(..., description="ISO datetime the block ends.")
        task_id: Optional[str] = Field(default=None, description=(
            "A task id from tasks_list; its name, link and projects are used."))
        task_name: Optional[str] = Field(default=None, description="Title, when there is no task_id.")
        task_url: Optional[str] = Field(default=None, description="Link to put in the description.")
        calendar: Optional[str] = Field(default=None, description="Defaults to EVENT_WRITE_CALENDAR.")

    @mcp.tool(name="schedule_task_block",
              annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False})
    async def schedule_task_block(params: ScheduleTaskBlockInput) -> str:
        """
        Block calendar time to work on a task: an event titled with the task,
        linking to it, tagged with its projects. The task itself is not changed.
        Typical flow: slots_find, then this.
        """
        def go(hub):
            tz = local_tz()
            name, url, projects = params.task_name, params.task_url, ()
            if params.task_id:
                task = hub.get_task(params.task_id)
                name, url, projects = name or task.name, url or task.url, task.projects
            if not name:
                raise ValueError("Give a task_id or a task_name.")
            start, end = parse_datetime(params.start, tz), parse_datetime(params.end, tz)
            if end <= start:
                raise ValueError("end must be after start.")
            draft = EventDraft(
                title=f"\U0001F528 {name}", start=start, end=end,
                description=f"Work block for task:\n{url}" if url else "Work block for task.",
                url=url, projects=tuple(projects),
            )
            event = hub.create_event(draft, calendar=params.calendar, notify=False)
            return {"message": "Work block created.", "event": event.to_dict(detail=True),
                    "task_url": url}
        return await run(go, "scheduling task block")

    # ------------------------------------------------------------------
    class FindConflictsInput(BaseModel):
        model_config = ConfigDict(extra="forbid")
        start_date: str = Field(..., description="First day (ISO date).")
        end_date: str = Field(..., description="Last day, inclusive (ISO date).")
        calendars: Optional[list[str]] = Field(default=None, description="Calendar ids; omit for all selected.")

    @mcp.tool(name="schedule_find_conflicts", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def schedule_find_conflicts(params: FindConflictsInput) -> str:
        """
        Overlapping events, tight transitions (under 10 minutes) and events over
        4 hours, across every selected calendar. Events marked Free are ignored:
        a day-long birthday conflicts with nothing.
        """
        def go(hub):
            res = hub.events_on(parse_date(params.start_date), parse_date(params.end_date),
                                calendars=params.calendars)
            return with_warnings({
                "date_range": {"start": params.start_date, "end": params.end_date},
                **find_conflicts(res.items),
            }, res.warnings)
        return await run(go, "checking for conflicts")


def _at(day, hour, tz):
    from datetime import time as _t
    return datetime.combine(day, _t(0), tzinfo=tz) + timedelta(hours=hour)
