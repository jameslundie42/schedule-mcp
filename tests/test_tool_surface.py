"""Pin the registered tool surface.

v1 exposed 17 tools. Phase 1 removed the eight ``notion_*`` entries along with
the backend behind them, leaving nine; Phase 5 renames the survivors to be
provider-neutral, so this test is expected to be edited by that phase --
deliberately, which is the point. It fails if the surface moves for any other
reason.

``schedule_mcp.server`` is not imported: it calls ``load_dotenv()`` at import
time. Registering onto a fresh FastMCP exercises the same code without it.
"""

import asyncio

from mcp.server.fastmcp import FastMCP

from schedule_mcp.tools import (
    register_calendar_tools,
    register_schedule_tools,
)

TOOLS = [
    "gcal_create_event",
    "gcal_delete_event",
    "gcal_find_free_slots",
    "gcal_get_events",
    "gcal_list_calendars",
    "gcal_update_event",
    "schedule_find_conflicts",
    "schedule_task_block",
    "schedule_week_overview",
]


def registered_tool_names() -> list[str]:
    mcp = FastMCP("test")
    register_calendar_tools(mcp)
    register_schedule_tools(mcp)
    return sorted(tool.name for tool in asyncio.run(mcp.list_tools()))


def test_the_surface_is_the_nine_surviving_tools():
    assert registered_tool_names() == TOOLS


def test_no_notion_tools_remain():
    """The eight ``notion_*`` tools went with the backend; see README History."""
    assert [n for n in registered_tool_names() if n.startswith("notion_")] == []


def test_schedule_task_block_no_longer_demands_a_notion_id():
    """``task_notion_id`` was required and never read. It went with the backend.

    A task reference returns with ``external_ref`` on the domain model
    (docs/v2-architecture.md section 4), not as a provider-named parameter here.
    """
    mcp = FastMCP("test")
    register_schedule_tools(mcp)
    tool = next(
        t for t in asyncio.run(mcp.list_tools()) if t.name == "schedule_task_block"
    )

    assert "notion" not in str(tool.inputSchema).lower()
