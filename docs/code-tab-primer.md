# schedule-mcp v2 — Primer for the Claude Code tab

**v1.0 · 2026-08-30 · baseline commit `e5a14e0`**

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
| **v2** | Same repo, next version. Nextcloud + Trilium replace Notion; Google stays, demoted. `project` becomes first-class so this can grow into a hub across side projects. |
| **Running?** | **No.** Dead since 2026-02-17. Google token expired from disuse; the Notion account has since been deleted. |
| **Owner** | The operator (they/them). Wants a detail-and-pragmatism counterweight — push back when something won't work. |

---

## Who owns what

- **[CODE] — you.** Git-tracked work in this repo: code, config, tests, refactors, commits.
- **[ME] — the operator.** Credentials, installs, licensing, account setup, anything needing personal judgment.
- **[COWORK] — the Cowork tab.** Planning, tracking, research, documentation, recurring reviews. It wrote `docs/v2-architecture.md` and this file.

**Do not attempt [ME] items.** If you're blocked on one, say so and stop rather than working around it.

---

## Start here

**Housekeeping and Phase 0 are done.** Both landed on branch `v2`, which is unmerged and unpushed; `main` tracks `origin/main`. `.gitattributes` is in place and the test suite exists — `uv run pytest` should show 66 passed, 3 xfailed before you change anything.

**Phases 1 and 2 are fully unblocked.** Every outstanding [ME] item gates Phase 3 or later.

**Read `docs/STATUS.md` §"Local state that is not in git" before touching anything.** Three backup branches hold the pre-anonymization docs with real names in them; they must never be pushed.

Work the phases in `docs/v2-architecture.md` §5 on `v2` — but check `docs/STATUS.md` first, since it, not this file, says what has actually been finished.

---

## Decisions already made — do not relitigate

Full rationale in `docs/v2-architecture.md` §2. Compressed:

| | Decision |
| --- | --- |
| D1 | Modify v1 in place. Not a rewrite. |
| D2 | One server, multiple providers. **Never** a second MCP server — two servers both exposing "get my events" means the model picks one silently and returns a half-empty week. |
| D3 | Nextcloud CalDAV is system of record for the operator's time *and* tasks (VEVENT + VTODO). |
| D4 | Trilium holds context and notes only. It never becomes a second record store. |
| D5 | The v1 appointment/event split **collapses**. CalDAV holds typed metadata natively, so the whole `GCal Event ID` dedup apparatus is deleted, not ported. |
| D6 | `project` is first-class from day one. Tasks: one list + `CATEGORIES`. Events: a dedicated collection when the project has an audience — CalDAV sharing is collection-level, so a tag can never become a share. |
| D7 | Tool surface stays fixed and provider-neutral. `project` is a **parameter, not a namespace** — tool count must not grow when a project is added. Renames happen once, in Phase 5. |
| D8 | Federated, not centralized. The hub owns time and dated commitments; each project's own artifacts stay authoritative for their own domain. |
| D9 | Org-owned calendars stay with their owner. An org-owned calendar is **not** bridged into Nextcloud — a read-only subscription, or the platform's own sharing, handles it. |

### Things that will look wrong but are not

- **The Notion code is being deleted, not fixed.** Don't repair `data_sources.query` or extract the hardcoded database IDs into config. The file goes. **But tag `v1.0-notion` first and add the README History section** — see architecture §5 Phase 1 for the exact commands and text. Archiving is a required step; the point is that nothing is erased, only moved out of `HEAD`.
- **Don't preserve Notion as a dormant connector.** It was considered and rejected: the account is deleted, so nothing can authenticate, and eight dead tools in the surface means the model calls one and burns a turn on an auth error. The tag is the archive.
- **Don't name a project, organization or person in a tracked doc.** The public docs are deliberately agnostic so someone else can use this code; the real names live in gitignored `*.private.md` copies and in `projects.toml`. Reading those is fine. Copying a name back into a tracked file undoes a deliberate decision.
- **Don't fork the repo.** Also considered and rejected — a fork is the greenfield option in disguise, and `schedule_mcp` is already a backend-neutral name.
- **`schedule_week_overview` gets worse before it gets better.** After Phase 1 it returns calendar events only. Tasks come back in Phase 3, on Nextcloud. This is intended.
- **Don't rename tools before Phase 5.** Renames break saved prompts and muscle memory; they happen once, together with the provider work.
- **Don't add per-project tools.** No `<project>_*` tools. See D7.
- **Don't model the org relationship between the §9 case study's project and its partner org.** It's a comms fact, deliberately kept out of the scheduler.
- **Don't build a Nextcloud↔Google sync** for an org-owned calendar. See D9.

---

## Landmines

| | |
| --- | --- |
| **No tests exist** | Phase 0 is not optional. The free-slot and conflict logic is the whole reason v1 is being kept rather than rewritten, and nothing currently protects it. |
| **Google is unreachable** | Refresh token expired (unused since 2026-02-17; Google invalidates at six months). Re-auth is an [ME] item. **Hand-author fixtures instead of recording live ones** — deterministic, no personal data, committable. |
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
| 3 — Providers + Nextcloud | Week overview merges Google + Nextcloud events, plus Nextcloud tasks |
| 4 — Trilium | **Blocked on an [ME] design decision** about which notes stay out of AI reach. Do not start the provider before that boundary is settled. |
| 5 — Project dimension | `project` threaded through every tool and domain object; tools renamed; README and MCP config updated in the same commit |
| 6 — Cutover | [ME] only |

---

## When you finish a phase

**Update `docs/STATUS.md` in the same commit as the work** — flip the phase row, date it, append one line to the log. A status file updated separately from the work drifts within a week; one updated atomically cannot.

Then say plainly what changed, what the gate showed, and anything you found that contradicts a decision above. A decision that turns out to be wrong is worth surfacing immediately — two have already been corrected this way, and both were caught by someone checking a claim rather than accepting it.

If something in this primer conflicts with `docs/v2-architecture.md`, the architecture doc wins; tell the operator so Cowork can fix the primer.
