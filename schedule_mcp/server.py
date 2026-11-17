"""
Schedule MCP Server
===================

One MCP server over Nextcloud (CalDAV events and tasks, Notes for project
notes) and Google Calendar: a merged week, routed writes, project context.

Commands:
    schedule-mcp                 serve over stdio (Claude Desktop / Claude Code)
    schedule-mcp serve-http      serve over streamable HTTP with OAuth (hosted)
    schedule-mcp check [--calendars]  report which backends answer (and list calendars)
    schedule-mcp auth [account]  sign a Google account in (opens a browser)
    schedule-mcp oauth-setup     make the owner password hash and TOTP secret
    schedule-mcp oauth-revoke    sign every client out of the hosted server
"""

from __future__ import annotations

import sys
from pathlib import Path

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from .tools import register_all

INSTRUCTIONS = (
    "Schedule hub over Nextcloud (calendars, tasks and project notes) and Google "
    "Calendar. Reads merge every account and drop duplicate copies of one event; "
    "writes go back to the account a record came from, and new events go to the "
    "configured write calendar. Use schedule_day_brief for a morning summary, "
    "schedule_week_overview for the week, project_context to plan one project, and "
    "events_* / tasks_* / slots_find for detail. notes_* read and write project notes, "
    "only inside one Notes category. 'project' parameters take registered "
    "slugs from projects_list. Events marked Free do not consume time. Ask before "
    "inviting attendees or deleting anything. Results may carry 'warnings' naming a "
    "backend that could not be read: say so rather than treating the gap as empty."
)

# Load .env from the repository root regardless of the working directory: a
# lookup relative to the caller is what made a 2026-09-01 diagnostic read every
# key as missing (docs/STATUS.md log).
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def create_server(http: bool = False) -> FastMCP:
    if not http:
        mcp = FastMCP("schedule_mcp", instructions=INSTRUCTIONS)
        register_all(mcp)
        return mcp

    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
    from mcp.server.transport_security import TransportSecuritySettings

    from .config import env, env_list, resolve_path
    from .oauth import DEFAULT_REDIRECTS, SCOPE, OwnerOAuthProvider, register_login_routes

    public = env("PUBLIC_URL")
    if not public or not public.startswith("https://"):
        raise SystemExit("serve-http: PUBLIC_URL must be the https:// address clients use.")
    public = public.rstrip("/")
    provider = OwnerOAuthProvider(
        issuer=public,
        state_file=resolve_path(env("OAUTH_STATE_FILE", "~/.schedule_mcp/oauth_state.json")),
        password_hash=env("OAUTH_OWNER_PASSWORD_HASH", "") or "",
        totp_secret=env("OAUTH_TOTP_SECRET", "") or "",
        allowed_redirects=tuple(env_list("OAUTH_ALLOWED_REDIRECTS")) or DEFAULT_REDIRECTS,
    )
    host_header = public.split("://", 1)[1]
    mcp = FastMCP(
        "schedule_mcp",
        instructions=INSTRUCTIONS,
        host=env("BIND_HOST", "0.0.0.0"),
        port=int(env("BIND_PORT", "8765")),
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=public,
            resource_server_url=f"{public}/mcp",
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=[SCOPE],
        ),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host_header] + env_list("EXTRA_ALLOWED_HOSTS"),
            allowed_origins=["https://claude.ai", "https://claude.com", public],
        ),
    )
    register_login_routes(mcp, provider)
    register_all(mcp)
    return mcp


def _check(list_calendars: bool = False) -> int:
    """Print one line per backend: what answered, and what did not."""
    from datetime import datetime, timedelta

    from .config import local_tz
    from .hub import build_hub
    from .providers.base import ProviderError

    hub = build_hub()
    failed = False
    for w in hub.setup_warnings:
        print(f"WARN  setup: {w}")
        failed = True
    for account, provider in hub.providers.items():
        try:
            cals = provider.calendars()
            sel = sum(1 for c in cals if c.selected)
            wr = sum(1 for c in cals if c.writable)
            print(f"OK    {account} ({provider.source}): {len(cals)} calendars, "
                  f"{sel} selected, {wr} writable")
            if list_calendars:
                for c in sorted(cals, key=lambda c: c.ref):
                    flags = ",".join(f for f, on in (
                        ("writable", c.writable), ("selected", c.selected), ("tasks", c.has_tasks),
                        ("subscription", c.subscription), ("primary", c.primary)) if on)
                    print(f"        {c.ref}  ({c.name})  [{flags}]")
        except ProviderError as e:
            print(f"FAIL  {account} ({provider.source}): {e}")
            failed = True
    if hub.task_provider is not None:
        res = hub.tasks(status="open")
        if res.warnings:
            for w in res.warnings:
                print(f"FAIL  tasks: {w}")
            failed = True
        else:
            print(f"OK    tasks: {len(res.items)} open in {len(hub.task_lists().items)} lists")
    else:
        print("SKIP  tasks: Nextcloud not configured")
    # Every place a write can land: a calendar that cannot take the write only
    # fails at the first create, long after setup, so check them all here.
    targets = [("event write calendar", hub.event_write_calendar, False),
               ("task default list", hub.task_default_list, True)]
    for p in hub.registry.projects.values():
        targets += [(f"project {p.slug} write_calendar", p.write_calendar, False),
                    (f"project {p.slug} task_list", p.task_list, True)]
    for label, ref, for_tasks in targets:
        if not ref:
            continue
        try:
            _, cal = hub.resolve_calendar(ref)
            problems = [m for m, bad in (("NOT WRITABLE", not cal.writable),
                                         ("HOLDS NO TASKS", for_tasks and not cal.has_tasks)) if bad]
            print(f"{'FAIL' if problems else 'OK  '}  {label} {ref}: {cal.name}, "
                  f"{', '.join(problems) or ('writable, holds tasks' if for_tasks else 'writable')}")
            failed |= bool(problems)
        except Exception as e:  # noqa: BLE001
            print(f"FAIL  {label} {ref}: {e}")
            failed = True
    in_scope = None
    if hub.notes is not None:
        try:
            in_scope = hub.notes.notes_under("")
            if in_scope:
                print(f"OK    notes: category {hub.notes.root!r}, {len(in_scope)} notes in it and below")
            else:
                print(f"FAIL  notes: no notes in category {hub.notes.root!r}. Create one there in "
                      "the Notes app (a category exists only once a note is in it), or fix "
                      "NEXTCLOUD_NOTES_ROOT.")
                failed = True
        except ProviderError as e:
            print(f"FAIL  notes: {e}")
            failed = True
    else:
        print("SKIP  notes: not configured (NEXTCLOUD_NOTES_ROOT)")
    print(f"INFO  projects registered: {len(hub.registry.projects)}"
          + (f" (from {hub.registry.source})" if hub.registry.source else " (no projects.toml)"))
    if in_scope:
        cats = {n.category for n in in_scope}
        missing = [p.slug for p in hub.registry.projects.values()
                   if not any(c == p.notes_folder or c.startswith(p.notes_folder + "/") for c in cats)]
        if missing:
            print(f"INFO  projects with no notes yet: {', '.join(sorted(missing))}")
    now = datetime.now(local_tz())
    ev = hub.events(now, now + timedelta(days=7))
    print(f"INFO  events in the next 7 days: {len(ev.items)}")
    for w in ev.warnings:
        print(f"WARN  events: {w}")
    return 1 if failed else 0


def _oauth_setup() -> int:
    import getpass

    from .oauth import hash_password, new_totp_secret

    pw = getpass.getpass("Owner password for the hosted sign-in page: ")
    if len(pw) < 12:
        print("Use at least 12 characters.", file=sys.stderr)
        return 1
    if getpass.getpass("Again: ") != pw:
        print("They did not match.", file=sys.stderr)
        return 1
    secret = new_totp_secret()
    print("\nAdd these two lines to the server's env file (never to the repo):\n")
    print(f"OAUTH_OWNER_PASSWORD_HASH={hash_password(pw)}")
    print(f"OAUTH_TOTP_SECRET={secret}")
    print("\nThen add the secret to your authenticator app, either by typing it in or "
          "from this otpauth URI:\n")
    print(f"otpauth://totp/schedule-mcp:owner?secret={secret}&issuer=schedule-mcp")
    return 0


def _oauth_revoke() -> int:
    """Run with the server stopped: a running server holds tokens in memory and
    would write them back on its next save."""
    import json

    from .config import env, resolve_path

    path = resolve_path(env("OAUTH_STATE_FILE", "~/.schedule_mcp/oauth_state.json"))
    if not path.exists():
        print(f"No OAuth state at {path}; nothing to revoke.")
        return 0
    data = json.loads(path.read_text(encoding="utf-8"))
    n = len(data.get("refresh", {}))
    data["access"], data["refresh"] = {}, {}
    path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    print(f"Revoked {n} refresh token(s). Start the server again, then reconnect the client.")
    return 0


def main() -> None:
    args = sys.argv[1:]
    cmd = args[0] if args else "serve"

    if cmd == "auth":
        from .auth import run_auth_command

        raise SystemExit(run_auth_command(args[1] if len(args) > 1 else None))
    if cmd == "check":
        raise SystemExit(_check(list_calendars="--calendars" in args))
    if cmd == "oauth-setup":
        raise SystemExit(_oauth_setup())
    if cmd == "oauth-revoke":
        raise SystemExit(_oauth_revoke())
    if cmd not in ("serve", "serve-http"):
        print(f"schedule-mcp: unknown command {cmd!r}. See `schedule-mcp --help`."
              if cmd not in ("-h", "--help") else __doc__, file=sys.stderr)
        raise SystemExit(0 if cmd in ("-h", "--help") else 2)

    http = cmd == "serve-http"
    print(f"schedule-mcp: starting ({'streamable HTTP' if http else 'stdio'})...", file=sys.stderr)
    mcp = create_server(http=http)
    try:
        mcp.run(transport="streamable-http" if http else "stdio")
    except KeyboardInterrupt:
        pass
    finally:
        print("schedule-mcp: shutting down.", file=sys.stderr)


if __name__ == "__main__":
    main()
