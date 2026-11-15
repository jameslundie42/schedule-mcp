# schedule-mcp

Personal schedule hub as one MCP server. It merges **Nextcloud** (CalDAV events and
tasks, plus project notes from the Notes app, read and write) and **Google Calendar** (any
number of accounts), so Claude can brief you on the day, plan a project from its notes
and tasks, find time, and put things on the calendar.

## Architecture

```text
tools/       20 provider-neutral MCP tools          (D7)
  |
hub.py       merge on read, route on write, project rules   (D2, D10, D6)
  |
domain/      Event, Task, Calendar, Project, Note; free slots, conflicts, the merge
  |
providers/   GoogleProvider (per account) · NextcloudProvider · NextcloudNotesProvider
  |
clients/     Google API · CalDAV (httpx) · Notes REST API (httpx, in the provider)
```

**Key rules** (reasoning in `docs/v2-architecture.md`):

- **One server, many providers.** Reads merge every account. A calendar reachable
  twice (Nextcloud subscribing to a Google calendar so its own UI shows everything)
  is listed **once**, keeping the editable copy; an event nobody here can edit is
  marked `writable: false` rather than presented as editable.
- **Routing, not mirroring.** A record's id is `account/calendar/item`; an update goes
  back to the account it came from. New events go to `EVENT_WRITE_CALENDAR`, new
  tasks to `TASK_DEFAULT_LIST`, unless a project names its own.
- **`project` is a parameter, not a namespace.** Projects are `CATEGORIES` tags on
  events and tasks, from a closed registry (`projects.toml`). A write naming an
  unregistered project is refused, so a typo cannot mint a project.
- **Free/Busy is honored.** An event marked Free (`TRANSP:TRANSPARENT`) does not
  consume time: a birthday leaves the day open, a vacation still blocks it.
- **Notes are fenced.** Only one configured Notes category (`NEXTCLOUD_NOTES_ROOT`)
  and its sub-categories can be read, created, edited, moved or deleted, and a move
  can only land inside it. A note outside it is an error, not an empty result. An
  edit is refused if the note changed since it was read. The fence is in code: the
  app password itself can reach every note.
- **Failures degrade.** An unreachable backend becomes a `warnings` entry beside the
  other backends' results, never an error in place of all of them.

## Tools

| Tool | What it does |
| --- | --- |
| `schedule_day_brief` | Everything for a morning summary: today's events and conflicts, free hours, the next few days, overdue / due-today / due-soon / in-progress tasks |
| `schedule_week_overview` | Monday–Sunday: merged events, tasks due and overdue, overlaps |
| `project_context` | One project: registry entry, its notes (newest with text), open tasks, upcoming events |
| `projects_list` | The registered project slugs, and which backends are configured |
| `calendars_list` | Every calendar and task list, with id, writable, selected |
| `events_list` | Events in a date range; filter by calendar, project, source, text |
| `events_create` / `events_update` / `events_delete` | Write events, with attendees and invitations |
| `slots_find` | Free slots of a given length on one day, across every selected calendar |
| `schedule_find_conflicts` | Overlaps, tight transitions, events over four hours |
| `schedule_task_block` | Block calendar time for a task, linking to it |
| `tasks_list` | Tasks by project, list, status, tag, due date (`overdue: true`) |
| `tasks_create` / `tasks_update` | Create, complete, reschedule, retag tasks |
| `notes_search` / `notes_get` | Search and read notes inside the configured category |
| `notes_create` / `notes_update` / `notes_delete` | Write notes there: create, retitle, replace or append, move between folders, delete |

## Setup

Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env                 # Windows: Copy-Item .env.example .env
cp projects.example.toml projects.toml
```

Fill in `.env` (every key is described in `.env.example`) and `projects.toml`.

### Google

1. In Google Cloud Console, enable the **Google Calendar API** and create an
   **OAuth 2.0 Client ID** of type **Desktop app**.
2. Save the JSON as `~/.schedule_mcp/google_credentials.json`.
3. `uv run schedule-mcp auth` signs the first account in (opens a browser once).
   Add a second account by listing it in `GOOGLE_ACCOUNTS=google,work` and running
   `uv run schedule-mcp auth work`; each account has its own token file.

Sign-in is a separate command on purpose: the server speaks MCP over stdio or HTTP,
where a browser window opened from inside a tool call is a prompt nobody sees.
Google invalidates a refresh token unused for six months; the tools then say so
and name the command.

### Nextcloud

Create an app password for this server (Settings → Security), and set
`NEXTCLOUD_URL`, `NEXTCLOUD_USER`, `NEXTCLOUD_APP_PASSWORD`. Calendars are addressed
by **slug** (the URL path), never by display name, which need not be unique.

### Notes

Install the **Notes** app in Nextcloud. Pick one category (a folder in the Notes app)
for project notes and set `NEXTCLOUD_NOTES_ROOT` to it; it uses the Nextcloud
credentials above. Each project reads the sub-category named after its slug, or the
one `notes_category` names in `projects.toml`. A category exists once a note is in
it. Notes outside the root are never returned or changed, so anything private stays outside it.

### Check

```bash
uv run schedule-mcp check
```

prints one `OK` / `FAIL` / `SKIP` line per backend and exits non-zero if anything
failed. Run it after every configuration change. `--calendars` also lists every
calendar's id (`account/slug`), name and flags, for `EVENT_WRITE_CALENDAR` and the registry.

## Running

**Local (stdio)**: for Claude Desktop or Claude Code on the same machine.

```json
{
  "mcpServers": {
    "schedule": {
      "command": "uv",
      "args": ["run", "--project", "C:/path/to/schedule_mcp", "schedule-mcp"]
    }
  }
}
```

or `claude mcp add schedule -- uv run --project /path/to/schedule_mcp schedule-mcp`.
`.env` is read from the repository root, wherever the client starts the process.

**Hosted (streamable HTTP + OAuth)**: for clients that cannot start a local process,
such as a scheduled claude.ai routine. claude.ai custom connectors authenticate with
OAuth only, so the server is its own single-owner OAuth authorization server:

1. `uv run schedule-mcp oauth-setup` prints `OAUTH_OWNER_PASSWORD_HASH` and
   `OAUTH_TOTP_SECRET` for the server's env file, and an `otpauth://` URI for an
   authenticator app.
2. Set `PUBLIC_URL` to the `https://` address the server is reached at, behind a TLS
   reverse proxy. The MCP endpoint is `PUBLIC_URL/mcp`.
3. Run `schedule-mcp serve-http` (the `Dockerfile` does this), and add
   `PUBLIC_URL/mcp` as a custom connector in claude.ai. Connecting opens the
   server's sign-in page, which needs the password **and** an authenticator code.

Dynamic client registration accepts only claude.ai's callback URL by default
(`OAUTH_ALLOWED_REDIRECTS` widens it). Tokens persist, hashed, in
`OAUTH_STATE_FILE`; five failed sign-ins lock the page for 15 minutes; and
`schedule-mcp oauth-revoke` (run with the server stopped) signs every client out.

## Example prompts

```text
Give me my morning brief.
What does my week look like? Anything overdue?
Let's plan <project>: what's in its notes, what's open, what's scheduled?
Find 90 minutes tomorrow morning and block it for the top task on <project>.
Add a dentist appointment Tuesday at 2pm.
Mark "write the release notes" done.
```

## Development

```bash
uv run pytest                     # no network, no credentials, hand-authored fixtures
npx @modelcontextprotocol/inspector uv run schedule-mcp
```

The suite pins the synthesis logic (free slots, conflicts, the merge), Google
normalization, the CalDAV provider against an in-memory server, the notes
category boundary, the project registry's guards and the OAuth server's refusals. Tests
covering a defect from `docs/v2-architecture.md` §6 say so in their docstring
(`FIXES DEFECT #n`).

## History

v1 (through August 2026) integrated Google Calendar and **Notion**: Notion Appointments
for appointment context, Notion Tasks for the task list. That backend was retired when the
Notion account was closed; v2 uses Nextcloud (CalDAV) instead. v2 first read project
notes from TriliumNext over ETAPI; on 2026-11-15 that became Nextcloud Notes, so the
private notes app is no longer reachable from this server at all (architecture D4).

The complete Notion implementation is preserved at the `v1.0-notion` tag:
`git checkout v1.0-notion` to read it. See `docs/v2-architecture.md` for why it was
retired rather than ported to the provider interface.
