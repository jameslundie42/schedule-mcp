# schedule-mcp

Personal schedule management MCP server. Connects Google Calendar so Claude can help you plan your week, detect conflicts, and schedule task work blocks.

## Architecture

```
Google Calendar  ←→  Claude (synthesis layer)
```

**Key design decisions:**
- Google Calendar is the source of truth for *time*
- Work blocks link out to a task by URL in the event description — a pointer, not a sync
- Free/Busy is honored. An event marked Free — iCalendar `TRANSP:TRANSPARENT`, which
  Google reports as `"transparency": "transparent"` — does not consume time, so it is
  skipped when finding free slots and when reporting conflicts. An all-day birthday
  leaves the day open; an all-day vacation still blocks it

## Tools

| Tool | Source | What it does |
|------|--------|--------------|
| `gcal_list_calendars` | GCal | List all your calendars |
| `gcal_get_events` | GCal | Fetch events in a date range |
| `gcal_create_event` | GCal | Create a calendar event |
| `gcal_update_event` | GCal | Update an existing event |
| `gcal_delete_event` | GCal | Delete an event |
| `gcal_find_free_slots` | GCal | Find available time blocks |
| `schedule_week_overview` | GCal | Week view of calendar events |
| `schedule_task_block` | GCal | Schedule a work block for a task |
| `schedule_find_conflicts` | GCal | Detect overlaps and tight transitions |

## Setup

### 1. Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) (recommended) or pip
- A Google Cloud project with the Calendar API enabled

### 2. Google Calendar API

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a project (or use an existing one)
3. Enable the **Google Calendar API**
4. Go to **APIs & Services → Credentials → Create Credentials → OAuth 2.0 Client ID**
5. Application type: **Desktop app**
6. Download the JSON file → save as `~/.schedule_mcp/google_credentials.json` (Windows: `%USERPROFILE%\.schedule_mcp\google_credentials.json`)

### 3. Configure Environment

```bash
# Linux/macOS
cp .env.example .env

# Windows (PowerShell)
Copy-Item .env.example .env
```
Then edit `.env` with your credentials.

### 4. Install and Sign In

```bash
# Using uv (recommended)
uv sync
uv run schedule-mcp auth

# Or with pip
pip install -e .
schedule-mcp auth
```

`schedule-mcp auth` opens a browser window for Google OAuth consent and saves the
token. It is a **separate command on purpose**: the server speaks MCP over stdio,
so a browser window opened from inside a tool call is a prompt nobody is watching.

It reports the account it signed in as, and says when it replaced an existing
token. There is one token file, so signing in as a second Google account
**replaces** the first rather than joining it — the alternative to being told is
noticing later, from a week overview belonging to the wrong person.

Run it once before first use, and again whenever the saved token stops
refreshing — Google invalidates a refresh token that has gone unused for six
months. When that happens the tools say so and name this command, rather than
returning a bare `invalid_grant: Bad Request`.

### 5. Run

```bash
uv run schedule-mcp
```

### 6. Add to Claude MCP Config

Add this to `%APPDATA%\Claude\claude_desktop_config.json` (Windows) or `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS), merged into the top-level JSON object alongside any existing keys:

```json
{
  "mcpServers": {
    "schedule": {
      "command": "uv",
      "args": ["run", "--project", "C:/Users/YOU/source/repos/schedule_mcp", "schedule-mcp"],
      "env": {
        "GOOGLE_TOKEN_FILE": "C:/Users/YOU/.schedule_mcp/google_token.json",
        "GOOGLE_CREDENTIALS_FILE": "C:/Users/YOU/.schedule_mcp/google_credentials.json",
        "LOCAL_TIMEZONE": "America/Los_Angeles"
      }
    }
  }
}
```

Replace `YOU` with your Windows username. On macOS, use `~` paths instead.

## Example Claude Prompts

```
What does my week look like?

Do I have any conflicts or back-to-backs this week?

Find me 90 minutes of free time tomorrow morning for the civic-data project work.

Schedule 2 hours for "Add transit data support to the civic-data project"
on Thursday afternoon.

I have a dentist appointment Tuesday at 2pm — add it to my calendar.
```

## Development

```bash
# Verify syntax
python -m py_compile schedule_mcp/server.py

# Run the test suite
uv run pytest

# Run with MCP Inspector for interactive testing
npx @modelcontextprotocol/inspector uv run schedule-mcp
```

### Tests

The suite pins the behavior of the free-slot walker and the conflict scanner —
the synthesis logic that has no equivalent elsewhere — using hand-authored
Google Calendar payloads. Nothing touches the network and no credentials are
needed.

Tests covering a defect from `docs/v2-architecture.md` §6 say so in their
docstring — `FIXES DEFECT #1` and so on — so a regression names what it brought
back. Through Phase 1 those lived apart, as strict `xfail`s asserting behavior
v1 did not have yet; they moved in beside the rest once the fixes landed.

## History

v1 (through August 2026) integrated Google Calendar and **Notion** — Notion Appointments
for appointment context, Notion Tasks for the task list. That backend was retired when the
Notion account was closed; v2 uses Nextcloud (CalDAV) and TriliumNext instead.

The complete Notion implementation is preserved at the `v1.0-notion` tag —
`git checkout v1.0-notion` to read it. See `docs/v2-architecture.md` for why it was
retired rather than ported to the provider interface.

## Project Structure

```
schedule_mcp/
├── pyproject.toml
├── uv.lock
├── .env.example
├── README.md
├── docs/                      # Architecture, status, and the cold-start primer
├── tests/                     # Behavior-pinning suite; hand-authored fixtures
└── schedule_mcp/
    ├── __init__.py
    ├── server.py              # MCP server entry point and the `auth` subcommand
    ├── auth/
    │   ├── __init__.py
    │   └── google_auth.py     # Google OAuth2: token refresh, and the consent flow
    ├── clients/
    │   ├── __init__.py
    │   └── gcal.py            # Google Calendar API client
    └── tools/
        ├── __init__.py        # Exports register_* functions
        ├── calendar.py        # gcal_* MCP tools
        └── schedule.py        # schedule_* synthesis tools
```
