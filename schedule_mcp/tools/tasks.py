"""Task tools: Nextcloud VTODOs, tagged by project (D3, D6)."""


from datetime import datetime, time, timedelta
from typing import Literal, Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

from ..config import local_tz
from ..domain import PRIORITY_VALUES
from ..domain.logic import parse_date, parse_datetime
from ..providers.base import TaskChanges, TaskDraft
from ._common import run, with_warnings

Priority = Literal["high", "medium", "low", "none"]
Status = Literal["needs-action", "in-process", "completed", "cancelled"]


def _due(value: str) -> tuple[datetime, bool]:
    """A due date ('2026-02-20') or datetime ('2026-02-20T17:00'), and whether it is a date."""
    tz = local_tz()
    value = value.strip()
    if len(value) <= 10:
        return datetime.combine(parse_date(value), time(0), tzinfo=tz), True
    return parse_datetime(value, tz), False


def _priority(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    return 0 if value == "none" else PRIORITY_VALUES[value]


def register_task_tools(mcp: FastMCP) -> None:

    # ------------------------------------------------------------------
    class ListTasksInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        project: Optional[str] = Field(default=None, description="Registered project slug.")
        lists: Optional[list[str]] = Field(default=None, description="Task list slugs or names; omit for all.")
        status: Literal["open", "completed", "cancelled", "in-process", "needs-action", "all"] = Field(
            default="open", description="'open' = needs-action or in-process.")
        overdue: bool = Field(default=False, description="Only open tasks due before today.")
        due_within_days: Optional[int] = Field(default=None, ge=0, le=365, description=(
            "Only tasks due before the end of this many days from today (0 = due today or earlier)."))
        tag: Optional[str] = Field(default=None, description="Any tag, e.g. 'manual', 'claude', 'waiting'.")
        query: Optional[str] = Field(default=None, description="Text to match in name or description.")
        detail: bool = Field(default=False, description="Include descriptions, UIDs and URLs.")
        limit: int = Field(default=200, ge=1, le=1000)

    @mcp.tool(name="tasks_list", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def tasks_list(params: ListTasksInput) -> str:
        """
        Tasks from Nextcloud, sorted by due date, then priority.

        Filter by project, list, status, tag or text; 'overdue' and
        'due_within_days' narrow by due date. Tags other than the project are
        shown separately -- in this setup 'manual' means the user runs it,
        'claude' means Claude drafts it, 'waiting' means blocked on something
        named in the description.
        """
        def go(hub):
            today = datetime.now(local_tz()).date()
            due_before = None
            status = params.status
            if params.overdue:
                due_before, status = today, "open"
            elif params.due_within_days is not None:
                due_before = today + timedelta(days=params.due_within_days + 1)
            res = hub.tasks(project=params.project, lists=params.lists, status=status,
                            due_before=due_before, query=params.query, tag=params.tag)
            items = res.items[: params.limit]
            out = {"count": len(items), "tasks": [t.to_dict(detail=params.detail) for t in items]}
            if len(res.items) > len(items):
                out["truncated"] = True
            return with_warnings(out, res.warnings)
        return await run(go, "listing tasks")

    # ------------------------------------------------------------------
    class CreateTaskInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        name: str = Field(..., min_length=1, max_length=500)
        project: Optional[str] = Field(default=None, description=(
            "Registered project slug; tags the task and picks the project's task list."))
        task_list: Optional[str] = Field(default=None, description="Task list slug; overrides the project's.")
        due: Optional[str] = Field(default=None, description="ISO date, or datetime for a due time.")
        priority: Optional[Priority] = None
        description: Optional[str] = None
        url: Optional[str] = Field(default=None, description="A link, e.g. to the project's note.")
        tags: Optional[list[str]] = Field(default=None, description="Extra tags: 'manual', 'claude', 'waiting'...")
        parent_id: Optional[str] = Field(default=None, description="Task id of a parent, to make a subtask.")

    @mcp.tool(name="tasks_create",
              annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False})
    async def tasks_create(params: CreateTaskInput) -> str:
        """Create a task in Nextcloud Tasks. Projects must be registered (projects_list)."""
        def go(hub):
            due, due_all_day = _due(params.due) if params.due else (None, True)
            parent_uid = hub.get_task(params.parent_id).uid if params.parent_id else None
            draft = TaskDraft(
                name=params.name, due=due, due_all_day=due_all_day,
                priority=_priority(params.priority) or None,
                description=params.description, url=params.url,
                tags=tuple(t.strip() for t in params.tags or () if t.strip()),
                parent_uid=parent_uid,
            )
            task = hub.create_task(draft, project=params.project, list_ref=params.task_list)
            return {"created": task.to_dict(detail=True)}
        return await run(go, "creating the task")

    # ------------------------------------------------------------------
    class UpdateTaskInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        task_id: str = Field(..., description="Task id from tasks_list.")
        name: Optional[str] = None
        status: Optional[Status] = Field(default=None, description="'completed' ticks it off.")
        due: Optional[str] = Field(default=None, description="ISO date or datetime.")
        clear_due: bool = False
        priority: Optional[Priority] = None
        description: Optional[str] = Field(default=None, description="Replaces it; empty string clears.")
        url: Optional[str] = None
        percent_complete: Optional[int] = Field(default=None, ge=0, le=100)
        project: Optional[str] = Field(default=None, description="Add this project's tag.")
        add_tags: Optional[list[str]] = None
        remove_tags: Optional[list[str]] = None

    @mcp.tool(name="tasks_update",
              annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True})
    async def tasks_update(params: UpdateTaskInput) -> str:
        """
        Change a task: rename, complete, reschedule, re-prioritise, retag.
        The write is refused if the task changed since it was read, rather than
        overwriting a newer edit.
        """
        def go(hub):
            changes = TaskChanges(
                name=params.name, status=params.status, clear_due=params.clear_due,
                priority=_priority(params.priority), description=params.description,
                url=params.url, percent=params.percent_complete,
                add_tags=tuple(params.add_tags or ()), remove_tags=tuple(params.remove_tags or ()),
            )
            if params.due:
                changes.due, changes.due_all_day = _due(params.due)
            task = hub.update_task(params.task_id, changes, project=params.project)
            return {"updated": task.to_dict(detail=True)}
        return await run(go, "updating the task")
