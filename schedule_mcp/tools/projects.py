"""Project and Trilium context tools (D4, D6, D8).

The hub points at project state; it does not absorb it (D8). These read the
registry and the project's Trilium home note so planning starts from context,
and leave each project's own artifacts authoritative.
"""


from datetime import datetime, timedelta
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field

from ..config import local_tz
from ..providers.base import ProviderError
from ._common import run, with_warnings


def register_project_tools(mcp: FastMCP) -> None:

    # ------------------------------------------------------------------
    @mcp.tool(name="projects_list", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def projects_list() -> str:
        """
        The registered projects: slug, name, tag, Trilium home note, default
        task list and calendars. The slugs are the only values 'project'
        parameters accept.
        """
        def go(hub):
            return with_warnings({
                "projects": [p.to_dict() for p in sorted(hub.registry.projects.values(),
                                                         key=lambda p: p.slug)],
                "backends": hub.status(),
            }, hub.setup_warnings)
        return await run(go, "listing projects")

    # ------------------------------------------------------------------
    class ProjectContextInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        project: str = Field(..., description="Registered project slug.")
        days: int = Field(default=14, ge=0, le=90, description="How far ahead to list events.")
        note_chars: int = Field(default=12000, ge=0, le=100000, description=(
            "Characters of the home note to include; 0 for titles only."))

    @mcp.tool(name="project_context", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def project_context(params: ProjectContextInput) -> str:
        """
        Everything for planning one project, in one call: its registry entry,
        its Trilium home note (text) and the titles of the notes under it, its
        open tasks, and its events in the next few days.
        """
        def go(hub):
            proj = hub.registry.require(params.project)
            warnings: list[str] = []
            out: dict = {"project": proj.to_dict()}
            if proj.trilium_note_id and hub.notes is not None:
                try:
                    note = hub.note(proj.trilium_note_id, params.note_chars or 1)
                    out["home_note"] = note.to_dict(content=params.note_chars > 0)
                    out["child_notes"] = [c.to_dict() for c in hub.note_children(proj.trilium_note_id)]
                except ProviderError as e:
                    warnings.append(f"trilium: {e}")
            elif proj.trilium_note_id:
                warnings.append("Trilium is not configured, so the home note is not included.")
            else:
                warnings.append("No trilium_note_id in projects.toml for this project.")
            tasks = hub.tasks(project=proj.slug, status="open")
            out["open_tasks"] = [t.to_dict() for t in tasks.items]
            warnings += tasks.warnings
            today = datetime.now(local_tz()).date()
            events = hub.events_on(today, today + timedelta(days=params.days), project=proj.slug)
            out["upcoming_events"] = [e.to_dict() for e in events.items]
            warnings += events.warnings
            return with_warnings(out, warnings)
        return await run(go, "building project context")

    # ------------------------------------------------------------------
    class NotesSearchInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        query: str = Field(..., min_length=1, description="Trilium search: words, or '#label' syntax.")
        project: Optional[str] = Field(default=None, description="Search under this project's home note only.")
        limit: int = Field(default=20, ge=1, le=100)

    @mcp.tool(name="notes_search", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def notes_search(params: NotesSearchInput) -> str:
        """
        Search Trilium notes, most recently modified first. Only notes under the
        configured project subtree are reachable; nothing outside it is returned.
        """
        def go(hub):
            notes = hub.search_notes(params.query, params.project, params.limit)
            return {"count": len(notes), "notes": [n.to_dict() for n in notes]}
        return await run(go, "searching notes")

    # ------------------------------------------------------------------
    class NotesGetInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        note_id: str = Field(..., description="Note id from notes_search or project_context.")
        max_chars: int = Field(default=20000, ge=100, le=200000)
        include_children: bool = Field(default=True, description="List the notes directly under it.")

    @mcp.tool(name="notes_get", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def notes_get(params: NotesGetInput) -> str:
        """
        Read one Trilium note as text. A note outside the project subtree is
        refused with an error -- the boundary is deliberate.
        """
        def go(hub):
            note = hub.note(params.note_id, params.max_chars)
            out = note.to_dict(content=True)
            if params.include_children:
                out["children"] = [c.to_dict() for c in hub.note_children(params.note_id)]
            return out
        return await run(go, "reading the note")
