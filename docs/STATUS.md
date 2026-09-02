# schedule-mcp v2 — Status

**Last updated: 2026-08-31 · Phase 0 complete**

> The one place that answers "what's done?" Everything here is volatile by design.
> `docs/v2-architecture.md` = the plan. `docs/code-tab-primer.md` = how to start cold. **This file = where we are.**
>
> **This file, in this repo, is the only authoritative copy.** Settled 2026-08-31 after a day of drift: The operator had been ticking `[ME]` boxes in a separate copy while the repo file took six commits of decision changes, and neither side had seen the other. No committed version of this file has ever contained a ticked box. Any copy living outside the repo is a scratch view — read it, never sync from it.
>
> **Who writes here:** the Claude Code tab updates the phase table, the `[ME]` list and the log *in the same commit as the work*, because it is the only one that knows the moment a gate passes. **The operator reports `[ME]` progress in chat and Code makes the edit** — the earlier convention of the operator ticking boxes themselves is retired, since it was what let the two copies diverge. The Cowork tab owns this file's shape and does the periodic review — folding in decisions, catching drift, condensing the log — working on *this* file, not a copy of it.

---

## Phases

| # | Phase | Owner | Status | Gate | Done |
| --- | --- | --- | --- | --- | --- |
| — | Housekeeping: `.gitattributes` + commit `docs/` | CODE | **done** | `git diff --ignore-cr-at-eol --stat` empty | 2026-08-31 |
| 0 | Safety net — hand-authored fixtures, pin behavior | CODE | **done** | Tests green against unmodified v1, bugs pinned as-is | 2026-08-31 |
| 1 | Archive + delete Notion, fix defects | CODE | not started | `v1.0-notion` tagged & pushed; README History added; #1,#2,#3,#6,#7,#8 fixed | |
| 2 | Domain model + normalize Google | CODE | not started | Phase 0 tests green against domain objects; no wire formats in `tools/` | |
| 3 | Provider interface + Nextcloud | ME → CODE | **clear to build** — Nextcloud Calendar + Tasks installed, app password issued 2026-08-31. Only the **gate** waits on the Google re-auth | Week overview merges Google + Nextcloud events, plus Nextcloud tasks | |
| 4 | Trilium context layer | ME → CODE | **unblocked** 2026-08-31 — ETAPI token issued; scope is the configured Trilium root note and subpages, nothing else | Project home notes readable; task/event → note links work | |
| 5 | Project dimension + tool rename | CODE | not started | `project` threaded through; tools renamed; README + MCP config updated same commit | |
| 6 | Cutover | ME | not started | Live data in Nextcloud; Hub write target settled; Google's role settled | |

**Now:** nothing in flight. All work is on branch `v2`, unmerged and unpushed; `main` tracks `origin/main`.
**Next:** Phase 1 — tag `v1.0-notion` and push it *before* the deletion commit, add the README History section, delete Notion, then fix #1, #2, #3, #6, #7, #8. Fully unblocked.

---

## Local state that is not in git

A fresh session cannot see any of this. It is deliberate, not drift.

| What | Where | Why it matters |
| --- | --- | --- |
| **Backup branches** — `v2-pre-anonymize`, `v2-pre-agnostic`, `main-pre-anonymize` | local refs only | **They contain the real project and organization names.** They exist so the anonymization is reversible. **Never push them.** Delete once the public docs are settled. |
| **`projects.toml`** | repo root, gitignored | The live project registry. Eight normalized slugs. `projects.example.toml` is its committed schema. |
| **`docs/*.private.md`** | gitignored | Full-detail copies of the architecture doc and this file — real names, organizations, and the dated decision journal that the public architecture doc no longer carries. |

**The public docs name no operator, project or organization, and no personal infrastructure.** That is a standing constraint, not a one-time cleanup. If you need a concrete example while working, read the `.private.md` copy — do not put the real name back into the tracked doc.

## Open `[ME]` items

The operator's. Nothing below is Code's to work around.

- [ ] **Re-auth Google.** Token expired from disuse (last used 2026-02-17; Google invalidates at six months). Plain re-auth; regular use keeps the clock from running out again. *Blocks any live verification, and **gates Phase 3** — its gate is a week overview merging Google **and** Nextcloud, which cannot render with Google unreachable.*
- [ ] **Refine the Trilium AI-scoping boundary** *(optional, not blocking)*. First pass settled 2026-08-31: the configured Trilium root note and its subpages, nothing else. Revisit once Phase 4 shows what the provider actually needs to read.
- [ ] **Retire the out-of-repo copy of this file.** Cowork (or wherever the ticked-box copy lives) should work on `docs/STATUS.md` directly. Live risk until then: syncing that copy in would restore four items removed on 2026-08-31 and drop the decision changes committed the same day. *Blocks nothing; prevents silent loss.*
- [ ] **Google's final role** — merged in-server, or subscribed into Nextcloud? Less code the second way, but it couples the calendars. *Decide before Phase 3.*

---

## Log

Newest first. One line per event; a phase completing, a gate result, or a surprise worth remembering. Anything that changes a *decision* goes in `docs/v2-architecture.md` instead and gets a pointer from here.

- **2026-08-31** — **Vocabulary normalized, and given a rule.** Slugs are `^[a-z0-9]+(-[a-z0-9]+)*$` — lowercase, hyphens between words a person would say separately, acronyms and brand names as single tokens. One slug changed shape, before any record carried the old form, which is the only cheap moment to do it. Also answered in §4, since it will be asked again: **Trilium note titles do not need to match the slug** — `trilium_note_id` links by ID, so notes can be titled for humans and renamed freely. The exception is anywhere a project appears as a *value* (`CATEGORIES`, a `project` attribute), which is a verbatim string match.
- **2026-08-31** — **Project vocabulary grows to eight.** Four slugs added to the four already in use. All eight inherit the settled rules: a Trilium home note under the configured Trilium root note, tag-only on events, no calendar collection. The values themselves live in the untracked registry, not here — see the log entry on moving them out.
- **2026-08-31** — **Two copies of this file were diverging; the repo copy wins.** The operator had been ticking `[ME]` boxes and reporting the ticks in chat; the repo file meanwhile took six commits of decision changes. Checked every commit that has ever touched `docs/STATUS.md` — **none has ever contained a ticked box**, and the four items removed in `92742f6` were unticked when removed — so the ticks were landing in a copy outside the repo. Settled: this file is authoritative, the operator reports `[ME]` progress in chat, Code makes the edit. Preamble rewritten to say so. Retiring the other copy is now an `[ME]` item, because syncing it in would restore the removed items and drop the corrections.
- **2026-08-31** — **Four `[ME]` items closed; three questions settled.** Trilium ETAPI token issued and the AI-scoping boundary set to the configured Trilium root note and its subpages, nothing else — an allow-list that fails closed, explicitly a first pass. Nextcloud Tasks confirmed installed. And the big one: **no project gets a shared calendar collection**, the audience-bearing one included. Every project is a registry entry and a Trilium home note, not a calendar; its events land on a calendar the operator owns, tagged with its slug. That **overrides D6's 2026-08-30 correction**, which had argued that project must have its own collection from the start — recorded as a second correction rather than an edit, with the two costs named: the project's audience sees nothing until a split happens, and splitting later is a move of events, not a filter, because a tag cannot be shared. Defensible now because there is no data to move. Phase 3 loses its collection-provisioning work entirely; Phase 4 is unblocked. Project vocabulary settled (values in the untracked registry).
- **2026-08-31** — **Nextcloud app password issued.** Phase 3's blocker is nearly clear: the password exists and the Calendar app is evidently installed. The Tasks app is the last unknown, and is likely a viewer rather than a requirement — VTODOs live in CalDAV calendar collections served by the always-present `dav` app — but that is unverified from here and worth installing anyway so tasks are visible in Nextcloud's own UI. Also corrected a gap the phase table had all along: Phase 3's gate is a week overview merging Google **and** Nextcloud, so it needs the Google re-auth too, which the blocker column never named. Changes nothing about what is next — Phases 1 and 2 still come first and neither touches Nextcloud.
- **2026-08-31** — **`[ME]` list reconciled** at the operator's request; the Code tab does not normally touch it. Three entries had gone stale across three turns: the `schedule-mcp.exe` processes (done and verified — `uv sync` and `uv run pytest` both work again), the *Make changes to events* Hub share (superseded, not completed), and the partner-org ICS question (answered: no). Removed the two that are finished or moot and replaced the calendar-share item in place with its real successor — where an audience-bearing project's events should land — so the supersession is visible rather than silent. Folded that answer into the shared-collection item and pointed the audience-bearing project's half at the new entry. Phase 6's gate loses "Hub calendar shared" for "Hub write target settled", and architecture §5 Phase 6 loses the same bullet. Six items remain, all genuinely open. Untouched: "Install Nextcloud Calendar + Tasks" — the Calendar app is evidently installed, since the calendar subscription could not exist otherwise, but Tasks and the app password are unconfirmed and that is the operator's to say.
- **2026-08-31** — **The partner org's event scheduler emits no ICS.** Checked; there is no feed, so it contributes no read-only source and its events are entered by hand on a calendar the operator owns, with its tag. That also settles that project's half of the shared-collection question — no audience, so no collection. Recorded in `docs/v2-architecture.md` §8 and the §9 landscape table. Worth noting the answer is "not *currently*": if a feed ever appears, adding it is a Nextcloud subscription and one more `read_calendars[]` entry — no code, no schema change, which is exactly what D6's read-is-cheap rule buys.
- **2026-08-31** — **Project calendar settled, differently than planned.** The operator subscribed to it in Nextcloud as a read-only ICS/webcal feed and decided it does not need write access, so the *Make changes to events* Google share is off the table. D9's point 3 is superseded — the feed reaches us through the Nextcloud provider, not the Google one — while its points 1 and 2 stand, because a subscription migrates nothing. Corrections landed in `docs/v2-architecture.md`: the D9 correction, §4's writable-feed count, §8's two contradictory RESOLVED entries, and the §9 landscape table. Consequence, left open on purpose: the audience-bearing project now has **no writable shared calendar**, which collides with D6's "a project with an audience gets its own collection." Two `[ME]` items need Cowork's eye — "Share the project's official Google calendar" is now moot, and the Nextcloud Calendar app is evidently installed since a subscription cannot be added without it, so "Install Nextcloud Calendar + Tasks" may be partly done.
- **2026-08-31** — Reconciled with `origin/main`. It carried one v1 commit the plan did not know about: `27dfc9b` "Document GCal Series ID for recurring appointments" (2026-02-18), README-only, one line in the Notion schema table. Housekeeping and Phase 0 rebased on top of it — no conflicts, suite still green. The planning baseline stays `e5a14e0` as reviewed; the last v1 commit is now `27dfc9b`, which is what `v1.0-notion` will sit above in Phase 1.
- **2026-08-31** — **Phase 0 done**, on branch `v2`. 69 tests, no network, hand-authored Google fixtures: 66 pin v1's current behavior and 3 are strict `xfail`s holding the *corrected* behavior for defects #1/#2/#3, so Phase 1 cannot fix one without the suite turning it into a failing XPASS. Surprise: the conflict scanner has a defect not in the original survey — now **#9** in architecture §6 — and two `schedule-mcp.exe` processes are running on this host, so v1 is idle and unauthenticated rather than stopped.
- **2026-08-31** — Housekeeping done, on `main`. `.gitattributes` added and `docs/` committed. Renormalizing changed no tracked content: the CRLF churn the primer describes is being absorbed by this clone's `core.autocrlf=true`, so the fix is about making the behavior repo-owned rather than about a diff that was actually there. Cleared a stale `.git/index.lock` dated 2026-08-29 to commit at all.
- **2026-08-30** — Planning complete. Architecture doc, primer and this file written. Decisions D1–D9 settled; D6 corrected twice (CalDAV sharing is collection-level; then calendar access modes split into write vs read). Notion account deleted mid-planning → Phase 1 became archive-then-delete, Phase 6 lost its data migration. Live `gcal_list_calendars` returned `invalid_grant`, confirming v1 has been dead since 2026-02-17. No code written yet.
