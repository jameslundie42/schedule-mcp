"""Pin the registered tool surface.

v1 exposes 17 tools. Phase 1 removes the eight ``notion_*`` entries and Phase 5
renames the rest to be provider-neutral, so this test is expected to be edited
by those phases -- deliberately, which is the point. It fails if the surface
moves for any other reason.

``schedule_mcp.server`` is not imported: it calls ``load_dotenv()`` at import
time. Registering onto a fresh FastMCP exercises the same code without it.
"""

import asyncio

from mcp.server.fastmcp import FastMCP

from schedule_mcp.tools import (
    register_appointment_tools,
    register_calendar_tools,
    register_schedule_tools,
    register_task_tools,
)

V1_TOOLS = [
    "gcal_create_event",
    "gcal_delete_event",
    "gcal_find_free_slots",
    "gcal_get_events",
    "gcal_list_calendars",
    "gcal_update_event",
    "notion_create_appointment",
    "notion_create_task",
    "notion_get_appointment_by_gcal_id",
    "notion_get_appointments",
    "notion_get_overdue_tasks",
    "notion_get_tasks",
    "notion_update_appointment",
    "notion_update_task",
    "schedule_find_conflicts",
    "schedule_task_block",
    "schedule_week_overview",
]


def registered_tool_names() -> list[str]:
    mcp = FastMCP("test")
    register_calendar_tools(mcp)
    register_appointment_tools(mcp)
    register_task_tools(mcp)
    register_schedule_tools(mcp)
    return sorted(tool.name for tool in asyncio.run(mcp.list_tools()))


def test_the_surface_is_the_seventeen_v1_tools():
    assert registered_tool_names() == V1_TOOLS


def test_eight_of_them_are_notion_tools_phase_1_deletes():
    assert len([n for n in registered_tool_names() if n.startswith("notion_")]) == 8
