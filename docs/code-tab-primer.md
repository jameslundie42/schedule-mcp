# schedule-mcp v2 — Primer for the Claude Code tab

**v1.2 · 2026-11-13 · baseline commit `e5a14e0`**

> Re-orientation document. **Starting cold? Read this file, then `docs/STATUS.md`, then `docs/v2-architecture.md`.** That is enough to begin without re-crawling the repo. Everything below is settled unless it says otherwise.
>
> **Three docs, three jobs.** This file = how to start and what not to do; it is stable and changes only when a *decision* changes. `docs/STATUS.md` = what is done and what is next; volatile, and **you update it in the same commit as the work**. `docs/v2-architecture.md` = the full plan and the reasoning. Never track progress in this file — it would go stale the moment you finished a phase.

---

## At a glance

| Field | Value |
| --- | --- |
| **Repo** | `C:\Users\Owner\source\repos\schedule_mcp` · github.com/jameslundie42/schedule-mcp (**public**) |
| **What it is** | Personal MCP server for schedule management. FastMCP, Python ≥3.11, `uv`. |
| **v1** | Google Calendar + Notion. 17 tools, ~1,900 first-party LOC, zero tests. |
| **v2** | Same repo, next version. Nextcloud (calendars, tasks, Notes) replaces Notion; Google stays, demoted. `project` becomes first-class so this can grow into a hub across side projects. |
| **Running?** | **Built, not yet live.** Phases 2–5 and the hosted mode (D11) landed 2026-11-13; the live check against real Nextcloud is the next step. Trilium was dropped as a source on 2026-11-15 for Nextcloud Notes (D4 correction). Google was re-authed 2026-09-01. |
| **Owner** | The operator (they/them). Wants a detail-and-pragmatism counterweight — push back when something won't work. |

---

## Who owns what

- **[CODE] — you.** Git-tracked work in this repo: code, config, tests, refactors, commits.
- **[ME] — the operator.** Credentials, installs, licensing, account setup, anything needing personal judgment.
- **[COWORK] — the Cowork tab.** Big-picture planning and research. It wrote `docs/v2-architecture.md` and this file.

**All three docs are now Code's to edit.** Settled 2026-09-01: the operator works faster in Code, so Code updates `docs/STATUS.md`, `docs/v2-architecture.md` and this primer in the same commit as the work that changed them, rather than leaving a doc knowingly stale until a Cowork turn. Cowork keeps the big-picture planning. The rule that survives unchanged is *when*: a doc that disagrees with the code is worse than no doc, so the edit ships with the change, never after it.

**Do not attempt [ME] items.** If you're blocked on one, say so and stop rather than working around it.

---

## Start here

**Phases 0–5 are built**, plus the hosted mode (D11). All of it is on branch `v2`, which is unmerged and unpushed; `main` tracks `origin/main`. `uv run pytest` should be green before you change anything — `docs/STATUS.md` carries the count.

**What remains is live verification and deployment**, both gated on [ME] steps listed in `docs/STATUS.md`. `uv run schedule-mcp check` is the first thing to run against real backends; its output is what to record.

**Read `docs/STATUS.md` §"Local state that is not in git" before touching anything.** Three backup branches hold the pre-anonymization docs with real names in them; they must never be pushed.

Work the phases in `docs/v2-architecture.md` §5 on `v2` — but check `docs/STATUS.md` first, since it, not this file, says what has actually been finished.

---

## Decisions already made — do not relitigate

Full rationale in `docs/v2-architecture.md` §2. Compressed:

| | Decision |
| --- | --- |
| D1 | Modify v1 in place. Not a rewrite. |
| D2 | One server, multiple providers. **Never** a second MCP server — two servers both exposing "get my events" means the model picks one silently and returns a half-empty week. |
| D3 | Nextcloud CalDAV is system of record for the operator's time *and* tasks (VEVENT + VTODO). Corrected 2026-09-02 to write events to Google in the interim; **flipped back 2026-11-13** once its trigger fired — new events go to `EVENT_WRITE_CALENDAR` on Nextcloud. Google's own events still route back to Google. |
| D4 | Notes hold context only, never records. Since 2026-11-15 they come from one Nextcloud Notes category, not Trilium, and are writable inside it. |
| D5 | The v1 appointment/event split **collapses**. CalDAV holds typed metadata natively, so the whole `GCal Event ID` dedup apparatus is deleted, not ported. |
| D6 | `project` is first-class from day one. Tasks: one list + `CATEGORIES`. Events: a dedicated collection when the project has an audience — CalDAV sharing is collection-level, so a tag can never become a share. |
| D7 | Tool surface stays fixed and provider-neutral. `project` is a **parameter, not a namespace** — tool count must not grow when a project is added. Renames happen once, in Phase 5. |
| D8 | Federated, not centralized. The hub owns time and dated commitments; each project's own artifacts stay authoritative for their own domain. |
| D9 | Org-owned calendars stay with their owner. An org-owned calendar is **not** bridged into Nextcloud — a read-only subscription, or the platform's own sharing, handles it. |
| D10 | Google is **merged in-server**, read-write and multi-account — not subscribed into Nextcloud. **Routing, not mirroring**: one surface, and a write goes back to the system the record came from. No event exists twice by the server's doing, so D5 and D8 stand. |
| D11 | A **hosted mode** (streamable HTTP) for clients that cannot start a local process. The server is its own **single-owner OAuth** server — password + TOTP, redirect allow-list, hashed persisted tokens — because claude.ai connectors take OAuth only. Stdio stays the default. |

### Things that will look wrong but are not

- **The Notion code is gone, and should stay gone.** Deleted in Phase 1 and archived at the `v1.0-notion` tag; `git checkout v1.0-notion` reads it. Don't resurrect it, and don't preserve it as a dormant connector — that was considered and rejected, because the account is deleted so nothing can authenticate, and eight dead tools in the surface means the model calls one and burns a turn on an auth error. The tag is the archive. **The tag is local-only and unpushed on purpose** — see `docs/STATUS.md`.
- **Don't name a project, organization or person in a tracked doc.** The public docs are deliberately agnostic so someone else can use this code; the real names live in gitignored `*.private.md` copies and in `projects.toml`. Reading those is fine. Copying a name back into a tracked file undoes a deliberate decision.
- **Don't fork the repo.** Also considered and rejected — a fork is the greenfield option in disguise, and `schedule_mcp` is already a backend-neutral name.
- **`schedule_week_overview` has no task keys when no task backend is configured.** It drops them rather than returning them empty, because an empty `overdue_tasks` reads as "nothing overdue" instead of "not available". Don't add them back as stubs.
- **All-day `end` in tool output is the last day, inclusive.** The domain object stores the exclusive end both specs use; output and `events_create` input convert. Not an off-by-one — see architecture §4.
- **A note outside the configured Notes category is an error, not an empty result.** Deliberate: a scoping mistake should be loud. Don't soften it into returning nothing.
- **A backend failure comes back as `warnings`, not as an error.** The morning brief must degrade rather than vanish when one backend is down. Don't turn warnings into exceptions.
- **An all-day event can still consume the whole day.** That is not defect #2 coming back. Phase 1 fixed #2 by honoring Free/Busy — iCalendar `TRANSP`, which Google renders as `transparency` — so a Free birthday leaves the day open and a Busy vacation still blocks it. Absent means Busy in both specs, so the predicate tests for `transparent` rather than for `opaque`. Don't "simplify" it into skipping all-day events: that fixes the birthday by breaking the vacation. Architecture §4, under `busy`.
- **Don't rename tools before Phase 5.** Renames break saved prompts and muscle memory; they happen once, together with the provider work.
- **Don't add per-project tools.** No `<project>_*` tools. See D7.
- **Don't model the org relationship between the §9 case study's project and its partner org.** It's a comms fact, deliberately kept out of the scheduler.
- **Don't build a Nextcloud↔Google sync** for an org-owned calendar. See D9. And don't build one for the operator's own calendars either — D10 chose *routing*, where a record is read from and written back to its own backend, over *mirroring*, where a copy lives in both. If you find yourself needing a field to hold the other system's ID for the same event, stop: that is the `GCal Event ID` apparatus D5 deleted, being rebuilt.
- **New events go to Nextcloud, but an edit to a Google event goes to Google.** That is routing (D10), not inconsistency: the write target only decides where a *new* event lands. Don't "fix" it by moving Google events into Nextcloud.
- **The same calendar can legitimately be reachable twice.** Nextcloud keeps subscribing Google calendars so its own web UI shows everything; the server also reads Google directly. That is D10, not a misconfiguration — the merge is what dedups, by `iCalUID`. Don't fix it by removing the subscription.

---

## Landmines

| | |
| --- | --- |
| **The suite is the spec** | The free-slot and conflict logic is the whole reason v1 was kept rather than rewritten, and the suite is all that protects it. Tests covering a numbered defect from architecture §6 say `FIXES DEFECT #n` in the docstring. If a change makes one fail, the question is which behavior is right — not how to make the test pass. |
| **Fixtures, never recordings** | **Hand-author fixtures instead of recording live ones** — deterministic, no personal data, committable. `tests/fake_caldav.py` is an in-memory CalDAV server for the same reason. If a token stops refreshing, re-auth is an [ME] item: `uv run schedule-mcp auth [account]`. |
| **Notion no longer exists** | The account is deleted. No fixtures, no migration, no fallback. Anything Notion-shaped is dead code. |
| **`.env` holds real secrets** | Correctly gitignored and untracked — keep it that way. Never print its contents, never commit it. |
| **The repo is public** | Real Notion database IDs are in the committed history. They are identifiers, not credentials, and Notion is gone — stop shipping them, but do **not** rewrite history over them. |
| **`uv`, not pip** | `uv sync`, `uv run schedule-mcp`. `uv.lock` is committed. |
| **Windows host** | Paths, line endings, and the fact that the pdf/xlsx skills' `recalc.py` can't run here (Unix sockets). Drive `soffice --headless` directly if you ever need it. |

---

## Phase gates

Do not advance past a red gate.

| Phase | Gate |
| --- | --- |
| 0 — Safety net | Tests green against unmodified v1, pinning the bugs as they are |
| 1 — Archive + delete Notion, fix the rest | `v1.0-notion` tagged and pushed **before** the deletion commit; README History section added; ~830 lines gone; defects #1, #2, #3, #6, #7, #8 fixed with visible diffs against Phase 0 tests |
| 2 — Domain model | Phase 0 tests still green, now against domain objects. Behavior unchanged. Wire formats no longer appear in `tools/`. |
| 3 — Providers + Nextcloud | Week overview merges Google + Nextcloud events, plus Nextcloud tasks, **with nothing listed twice** — verified against a calendar reachable through both |
| 4 — Notes | Project notes readable through the fenced provider; task/event → note links work (`project_context`) |
| 5 — Project dimension | `project` threaded through every tool and domain object; tools renamed; README and MCP config updated in the same commit |
| 6 — Cutover | [ME] only |

---

## When you finish a phase

**Update `docs/STATUS.md` in the same commit as the work** — flip the phase row, date it, append one line to the log. A status file updated separately from the work drifts within a week; one updated atomically cannot.

Then say plainly what changed, what the gate showed, and anything you found that contradicts a decision above. A decision that turns out to be wrong is worth surfacing immediately — two have already been corrected this way, and both were caught by someone checking a claim rather than accepting it.

If something in this primer conflicts with `docs/v2-architecture.md`, the architecture doc wins; tell the operator so Cowork can fix the primer.
