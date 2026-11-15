"""Project and notes context tools (D4, D6, D8).

The hub points at project state; it does not absorb it (D8). These read the
registry and the project's Nextcloud Notes category so planning starts from
context, and leave each project's own artifacts authoritative.
"""


from datetime import datetime, timedelta
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..config import local_tz
from ..providers.base import ProviderError
from ._common import run, with_warnings


def register_project_tools(mcp: FastMCP) -> None:

    # ------------------------------------------------------------------
    @mcp.tool(name="projects_list", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def projects_list() -> str:
        """
        The registered projects: slug, name, tag, notes category, default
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
            "Characters of note text to include across the newest notes; 0 for titles only."))

    @mcp.tool(name="project_context", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def project_context(params: ProjectContextInput) -> str:
        """
        Everything for planning one project, in one call: its registry entry,
        the notes in its Nextcloud Notes category (newest first, the newest
        with their text), its open tasks, and its events in the next few days.
        """
        def go(hub):
            proj = hub.registry.require(params.project)
            warnings: list[str] = []
            out: dict = {"project": proj.to_dict()}
            if hub.notes is not None:
                try:
                    notes = hub.project_notes(proj.slug, params.note_chars)
                    out["notes"] = [n.to_dict(content=n.content is not None) for n in notes]
                    if not notes:
                        warnings.append(
                            f"No notes in category {hub.notes.root}/{proj.notes_folder}.")
                except ProviderError as e:
                    warnings.append(f"notes: {e}")
            else:
                warnings.append("Nextcloud Notes is not configured, so notes are not included.")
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
        query: str = Field(..., min_length=1, description=(
            "Words. A note matches when every word appears in its title, category or "
            "text (case-insensitive)."))
        project: Optional[str] = Field(default=None, description="Search this project's category only.")
        limit: int = Field(default=20, ge=1, le=100)

    @mcp.tool(name="notes_search", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def notes_search(params: NotesSearchInput) -> str:
        """
        Search notes, most recently modified first. Only notes in the configured
        Nextcloud Notes category are reachable; nothing outside it is returned.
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

    @mcp.tool(name="notes_get", annotations={"readOnlyHint": True, "destructiveHint": False})
    async def notes_get(params: NotesGetInput) -> str:
        """
        Read one note (Markdown). A note outside the configured category is
        refused with an error -- the boundary is deliberate.
        """
        def go(hub):
            return hub.note(params.note_id, params.max_chars).to_dict(content=True)
        return await run(go, "reading the note")

    # ------------------------------------------------------------------
    class NotesCreateInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        title: str = Field(..., min_length=1, max_length=200)
        content: str = Field(default="", description="Markdown.")
        project: Optional[str] = Field(default=None, description="Registered project slug.")
        category: Optional[str] = Field(default=None, description="Sub-folder, e.g. 'Meetings'.")
        favorite: bool = False

    @mcp.tool(name="notes_create",
              annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False})
    async def notes_create(params: NotesCreateInput) -> str:
        """
        Create a note (Markdown) in the notes category, for plans, meeting
        notes, decisions. Folders are made as needed. Nothing can be created
        outside the configured category. Where it goes: 'project' picks that
        project's folder, 'category' a sub-folder (of the project's folder if
        both are given, else of the root); neither puts it in the root itself.
        """
        def go(hub):
            note = hub.create_note(params.title, params.content, params.project,
                                   params.category, params.favorite)
            return {"created": note.to_dict()}
        return await run(go, "creating the note")

    # ------------------------------------------------------------------
    class NotesUpdateInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        note_id: str = Field(..., description="Note id from notes_search, notes_get or project_context.")
        title: Optional[str] = Field(default=None, min_length=1, max_length=200)
        content: Optional[str] = Field(default=None, description="Replace the whole text (Markdown).")
        append: Optional[str] = Field(default=None, description=(
            "Add this to the end instead, on a new line. Safer than content for logs and running notes."))
        project: Optional[str] = Field(default=None, description="Move into this project's folder.")
        category: Optional[str] = Field(default=None, description="Move into this sub-folder.")
        favorite: Optional[bool] = None

        @model_validator(mode="after")
        def _one_text_change(self):
            if self.content is not None and self.append is not None:
                raise ValueError("Give content (replace) or append, not both.")
            if all(v is None for v in (self.title, self.content, self.append, self.project,
                                       self.category, self.favorite)):
                raise ValueError("Nothing to change.")
            return self

    @mcp.tool(name="notes_update",
              annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False})
    async def notes_update(params: NotesUpdateInput) -> str:
        """
        Change a note: retitle, replace or append to its text, move it to
        another folder, (un)favorite it. Only notes inside the configured
        category, and only to places inside it. Refused if the note changed
        since it was read; read it again and redo the change.
        """
        def go(hub):
            note = hub.update_note(params.note_id, title=params.title, content=params.content,
                                   append=params.append, project=params.project,
                                   category=params.category, favorite=params.favorite)
            return {"updated": note.to_dict()}
        return await run(go, "updating the note")

    # ------------------------------------------------------------------
    class NotesDeleteInput(BaseModel):
        model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
        note_id: str = Field(..., description="Note id.")

    @mcp.tool(name="notes_delete",
              annotations={"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True})
    async def notes_delete(params: NotesDeleteInput) -> str:
        """
        Delete a note inside the configured category. Ask the user first.
        Nextcloud normally keeps it in the Files trash bin, where it can be restored.
        """
        def go(hub):
            return {"deleted": hub.delete_note(params.note_id).to_dict()}
        return await run(go, "deleting the note")
