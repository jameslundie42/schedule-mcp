"""
Schedule MCP Server
===================

A personal schedule management MCP server for Google Calendar — letting Claude
help you plan, organize, and stay on top of your schedule.

Setup:
    1. Copy .env.example to .env and fill in your credentials
    2. Run: uv run schedule-mcp auth (opens the Google OAuth browser flow)
    3. Run: uv run schedule-mcp
    4. Add to your Claude MCP config (see README.md)

Usage with Claude:
    - "What does my week look like?"
    - "Find me 90 minutes tomorrow for project work"
    - "Do I have any conflicts this week?"
"""

import sys
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from .tools import (
    register_calendar_tools,
    register_schedule_tools,
)

# Load .env from the project root
load_dotenv()

# Initialize the MCP server
mcp = FastMCP(
    "schedule_mcp",
    instructions=(
        "This server manages schedule data on Google Calendar. "
        "Use gcal_* tools for individual events, and schedule_* tools for "
        "synthesized views like week overviews, conflict detection, and work "
        "blocks. Events marked Free rather than Busy do not consume time: they "
        "are ignored when finding free slots and when reporting conflicts."
    ),
)

# Register all tool groups
register_calendar_tools(mcp)
register_schedule_tools(mcp)


def main() -> None:
    """Entry point for the schedule-mcp command."""
    if len(sys.argv) > 1:
        if sys.argv[1] == "auth":
            from .auth import run_auth_command

            raise SystemExit(run_auth_command())
        print(
            f"schedule-mcp: unknown argument {sys.argv[1]!r}. Run with no "
            f"arguments to serve, or `schedule-mcp auth` to sign in to Google.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    print("schedule-mcp: starting up...", file=sys.stderr)
    try:
        mcp.run()
    except KeyboardInterrupt:
        pass
    finally:
        print("schedule-mcp: shutting down.", file=sys.stderr)


if __name__ == "__main__":
    main()
