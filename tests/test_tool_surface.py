"""Pin the registered tool surface.

v1 exposed 17 tools; Phase 1 left nine Google-only ones. Phase 5 renamed the
survivors provider-neutral (D7) and added tasks, projects and notes: 17. Note
writes made it 20 (2026-11-15, D4 second correction). It no longer grows with the number of projects or accounts --
``project`` and the calendar ids are parameters, not namespaces. This test
fails if the surface moves for any other reason.

``schedule_mcp.server`` is not imported: it calls ``load_dotenv()`` at import
time. Registering onto a fresh FastMCP exercises the same code without it.
"""

import asyncio

from mcp.server.fastmcp import FastMCP

from schedule_mcp.tools import register_all

TOOLS = [
    "calendars_list",
    "events_create",
    "events_delete",
    "events_list",
    "events_update",
    "notes_create",
    "notes_delete",
    "notes_get",
    "notes_search",
    "notes_update",
    "project_context",
    "projects_list",
    "schedule_day_brief",
    "schedule_find_conflicts",
    "schedule_task_block",
    "schedule_week_overview",
    "slots_find",
    "tasks_create",
    "tasks_list",
    "tasks_update",
]

READERS = {
    "calendars_list", "events_list", "slots_find", "tasks_list", "projects_list",
    "project_context", "notes_search", "notes_get", "schedule_week_overview",
    "schedule_day_brief", "schedule_find_conflicts",
}


def registered():
    mcp = FastMCP("test")
    register_all(mcp)
    return asyncio.run(mcp.list_tools())


def test_the_surface_is_the_twenty_provider_neutral_tools():
    assert sorted(t.name for t in registered()) == TOOLS


def test_no_tool_is_named_for_a_backend():
    """D7: names are verb-first and backend-free."""
    for name in (t.name for t in registered()):
        assert not name.startswith(("gcal_", "notion_", "nextcloud_", "trilium_")), name


def test_read_tools_say_they_are_read_only():
    for tool in registered():
        assert bool(tool.annotations.readOnlyHint) == (tool.name in READERS), tool.name


def test_only_the_deletes_are_marked_destructive():
    destructive = sorted(t.name for t in registered() if t.annotations.destructiveHint)
    assert destructive == ["events_delete", "notes_delete"]
