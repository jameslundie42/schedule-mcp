# schedule-mcp v2 — Architecture & Migration Plan

**Status:** built through Phase 5 (2026-11-13); Phase 3's live gate and Phase 6 cutover outstanding — see `docs/STATUS.md`
**Baseline:** commit `e5a14e0`, v1 (Google Calendar + Notion)

**Owner key**

- **[ME]** the operator, hands-on. Credentials, installs, licensing, and any call needing personal judgment.
- **[CODE]** Claude Code tab. Git-tracked work: config, code changes, testing.
- **[COWORK]** Claude Cowork tab. Planning, tracking, research, documentation, recurring reviews.

---

## 1. What v2 is

v2 is the same server, next version — built in this repo, not a new one.

Two things change:

1. **Backends.** Nextcloud (calendars, tasks, and since 2026-11-15 notes) replaces Notion. Google Calendar stays, demoted to a read-mostly secondary source. TriliumNext was the notes backend until 2026-11-15 (D4 correction).
2. **Scope.** v1 was a personal scheduler. v2 is meant to grow into the hub across side projects — civic work, community organizing, software side projects, creative work, and whatever comes next. The project list itself lives in an untracked registry, not in this repo (D6). v2 builds the *schema* for that; the hub *views* come later.

Non-goals for v2: cross-project rollup dashboards, per-project scheduling policy, integration with the operator's other MCP servers. All deferred by design.

---

## 2. Decisions

### D1 — Modify v1 in place; do not rewrite.

The `clients/` ↔ `tools/` seam a provider abstraction needs already exists, `server.py` is a clean composition root, and the whole first-party codebase is ~1,900 lines. The durable asset is the synthesis logic in `tools/schedule.py` — week overview, conflict detection, task blocks. That logic is provider-independent in intent and expensive to re-derive.

### D2 — One server, multiple providers. Never two servers.

Google Calendar is being kept, not dropped. A separate Nextcloud-only server would mean two MCP servers both exposing "get my events" — the model picks one, silently, and a week overview comes back half-empty. One server merges both.

### D3 — Nextcloud (CalDAV) is the system of record for time *and* tasks.

Events as VEVENT, tasks as VTODO, in the same CalDAV service. One auth, one sync, and the two interoperate natively for free/busy math.

Rejected alternative: tasks in Trilium. Trilium's ETAPI gives notes with attributes; a typed task store built on it means expressing every property as an attribute and every query as attribute search. That is rebuilding Notion's database engine on a note tree.

**Correction, 2026-09-02 — the time half is deferred; the task half is not.** D3 stands as the *destination* and is not reversed. But until the operator's partner has a Nextcloud calendar account on the server, Nextcloud runs as a **read-only aggregator for events** and **Google's primary account is the calendar of record**. Writes for events go to Google.

The split is exact, and worth stating as a rule rather than a mood:

| | Read from | Written to |
| --- | --- | --- |
| **Events** | Nextcloud + Google, merged | **Google** (primary account) |
| **Tasks** | Nextcloud | **Nextcloud** — unchanged |

**Tasks are untouched by this.** They have no other home: Google Tasks was never in scope, has no `CATEGORIES` equivalent to carry `project` under D6, and Notion is deleted. So VTODOs still write to Nextcloud, and Phase 3 still returns tasks to the server as planned. "Read-only aggregator" describes what Nextcloud is for *calendars*, not what it is.

**The trigger is a person, not a date.** The flip back to D3 in full happens when the partner's Nextcloud calendar account exists — tracked as an `[ME]` item in `docs/STATUS.md`. It is written down because the failure mode here is not disagreement, it is drift: an interim arrangement that nobody revisits becomes the architecture by default, and this particular one inverts the data-sovereignty argument that motivates v2 at all. Staying on Google past the trigger should be a decision someone makes, not one that happens.

**Second correction, 2026-11-13 — the flip happened; events write to Nextcloud again.** The trigger named above was met: the partner has a Nextcloud account on the server, with a calendar in use. The operator chose the flip rather than staying on Google, so D3 holds in full again and the interim table above is history:

| | Read from | Written to |
| --- | --- | --- |
| **Events** | Nextcloud + Google, merged | **Nextcloud** (`EVENT_WRITE_CALENDAR`) — or a project's own `write_calendar` |
| **Tasks** | Nextcloud | **Nextcloud** |

Google stays merged and read-write for **its own** events (D10): an update or delete routes back to the account the event came from, so a Gmail-organized event is still edited in Gmail. What changes is only where a *new* event lands, and that is configuration (`EVENT_WRITE_CALENDAR`), not code — so this decision is reversible by editing one line, which is the property the first correction asked for. Invitations from a Nextcloud event go out through Nextcloud's own mail (iMIP); the server sets `ORGANIZER` to the account's own address, since Nextcloud only sends for an organizer that matches it.

**What this does not change.** D10 still holds — Google is merged in-server, read-write, multi-account, routed not mirrored — and it is what makes this interim possible at all. Had Google been subscribed into Nextcloud instead, "write events to Google" would have had nowhere to land. D10's dedup rule also simplifies while this holds: *keep the writable copy* resolves to *keep Google* for every doubled calendar the operator owns, because the Nextcloud side is read-only by policy and not merely by subscription.


### D4 — Notes hold context, not records.

Per-project home notes, meeting notes, research, creative drafts. Linked from tasks and events by URL or attribute. The MCP server *queries* notes; it never becomes a second note store.

**Correction (2026-11-15): the notes backend is Nextcloud Notes, not Trilium.** The operator's Trilium holds private material well beyond project context, and is due to be opened up for remote access — a reason to keep it unwired from a server with a public door (D11), not to fence it harder. So Trilium stops being a source. Project context lives in a category of the Nextcloud **Notes** app instead, and whatever should cross from Trilium gets there through a two-way sync the operator builds and runs outside this repo, which decides what is shared. What this buys and what it costs:

1. **One credential fewer, no new one.** The Notes API takes the same Nextcloud app password as CalDAV. A compromised server no longer holds a full-scope token for the private notes app; it already held the Nextcloud password, so its blast radius shrinks rather than grows.
2. **The fence keeps its shape.** One configured category (`NEXTCLOUD_NOTES_ROOT`) and everything below it, enforced on every read, out-of-scope an error. The Notes API has no scoped token and no server-side search, so the fence and the search are both in the provider.
3. **Projects link by folder, not by id.** A project reads the sub-category named after its slug, or the one `notes_category` names. Notes ids are file ids, which a sync that rewrites files can change; folders are what a sync produces and what a person sees. The cost is the one §4 warned of for titles: renaming the folder breaks the link. `check` lists projects whose folder has no notes, so it breaks loudly.
4. **Notes are Markdown files.** No HTML to strip, and no tree of child notes: `notes_get` lost its `include_children` flag, and `project_context` returns the folder's notes, newest first, the newest with their text.

The tool surface did not change (D7): `notes_search`, `notes_get` and `project_context` keep their names.

**Second correction (2026-11-15, the same day): notes are writable inside the category.** The first correction kept writes out because a two-way sync could carry a note written here into the private app. The operator decided that is the point: the Notes category is a sandbox whose contents are, by construction, the ones meant to be shared, and the sync on the other side decides what crosses. So the server gains `notes_create`, `notes_update` and `notes_delete` (20 tools), fenced exactly like the reads:

1. **Nothing is created, changed or deleted outside the root**, and a move can only land inside it — the destination is always the root plus a relative folder, and `..` is refused.
2. **Edits are compare-and-swap.** An update sends the etag it just read as `If-Match`, so a note the sync (or a person) changed in between is refused, not overwritten. `append` exists so running notes and logs never need a whole-text replace.
3. **The server's own rewriting is checked.** Notes sanitizes titles and categories; a write whose result lands outside the root anyway is an error naming where it went.
4. **Delete is the one destructive note tool**, and the instructions say to ask first. Nextcloud normally keeps the file in its trash bin. Whether a deletion here also deletes in the private app is the sync's decision, and the obvious place to be conservative.

No new credential and no wider blast radius: the app password could already write every note. D4's title still holds — notes carry context, not records; tasks and events stay where D3 puts them.

### D5 — The appointment/event split collapses.

v1 needed two records per appointment because Google Calendar could not hold typed metadata and Notion could not hold time. It bridged them with a `GCal Event ID` field and a dedup lookup — the messiest part of v1.

CalDAV holds both natively:

| v1 Notion field | v2 VEVENT |
|---|---|
| Type (select) | `CATEGORIES` |
| Canceled (select) | `STATUS:CANCELLED` |
| Recurring (select) | `RRULE` |
| Notes (rich text) | `DESCRIPTION` |
| Start / End | `DTSTART` / `DTEND` |
| GCal Event ID | *not needed for native records* |

Four tools and the whole duplicate-sync problem disappear. Google-sourced events still need joining on read, but that is "read and merge," not "keep two writable records in sync."

### D6 — `project` is a first-class field from day one.

Every task, event and note carries one, even while the hub views don't exist yet. Schema is cheap before data exists and expensive after: adding this later means hand-backfilling every record or writing a classifier to guess from titles.

**Project is a tag, not a collection.** Both tasks and events encode it as `CATEGORIES`, on lists and calendars the operator owns. A unified cross-project week view is the entire point of the hub and should be one round trip, not N.

**Know what that costs, because it is not free.** CalDAV sharing is **collection-level** — you share a whole calendar with a person, or publish it by link. There is no mechanism to share "the events tagged `example-project`" out of a personal calendar. So for any project with a real audience — a co-lead, volunteers, a partner organization — tagging buys the operator a unified view and buys that audience nothing at all. Two consequences, worth stating plainly rather than discovering later:

- **The audience sees nothing until a collection is split out.** That cost is paid from day one, not deferred.
- **Splitting later is a move, not a filter.** Events have to be relocated into a new collection; no query turns a tag into a share. It stays mechanical rather than expensive because `project` rides on every record from the start — that is what this decision buys — but it is a migration, and its cost grows with the event count.

Tag-only is the right default while a project's calendar is empty or its audience is not yet reading it. Revisit per project when that changes.

A project's calendars come in three access modes, and the provider must distinguish them:

| Mode | Example | Writable? |
| --- | --- | --- |
| Owned | a calendar on the operator's own Nextcloud | yes |
| Shared with write | a calendar shared from another account with edit rights | yes |
| Subscribed (ICS/webcal) | an external feed added under Nextcloud *Subscriptions* | **no** |

A subscription is read-only by design — no amount of CalDAV coaxing writes to it. So a project whose calendar is a subscription still needs a write target elsewhere: new events land on a calendar the operator owns, carrying the project tag, and the subscribed feed is merged in for viewing only.

**Read is cheap, write is expensive.** Subscribing to an ICS feed costs nothing — no auth, no integration, no permission negotiation with another organization — and buys full visibility in the week overview. Write access requires ownership or a granted share. The default for any calendar the operator does not own should be read-only subscription, with write reserved for calendars they actually control.

The tool surface is unaffected: `project` is still a parameter, and the provider maps a project to `(write_calendar, read_calendars, tag)`. Merging across collections is the provider's job, not the caller's.

Projects are **multi-tagged, not nested.** `CATEGORIES` is multi-valued, so an item touching two projects carries both slugs. No `parent/child` path syntax — folder nesting on disk is not a task hierarchy.

Project slugs live in a versioned config file in this repo — a controlled vocabulary, so the tag never drifts into `example-project` / `Example-Project` / `city-example-project`. **The normalization rule.** A slug is lowercase ASCII, digits allowed, with `-` as the only word separator:

```
^[a-z0-9]+(-[a-z0-9]+)*$
```

Acronyms and brand names are single tokens — `abcd`, not `a-b-c-d`. Hyphens separate *words a person would say separately*, which is why `example-project` splits and `fieldwork` would not.

**The values live outside this repo.** The slug list is a personal project inventory — it says what its owner works on, which is theirs to disclose and not something a public repo should carry. So the registry file is **untracked and gitignored**, and `projects.example.toml` is committed in its place: same schema, placeholder values, the rule written down.

This revises the original D6 wording, which had the registry as a *versioned* config file in this repo. That bought an audit trail of when a slug was added or renamed, and untracking it gives that up — a real loss, accepted knowingly. The drift protection D6 actually cares about does not depend on version control: it comes from the vocabulary being closed and validated at load, which works the same whether the file is tracked or not.

**Two guards for whoever writes the registry.** The vocabulary is **closed**: validation rejects any `project` value not in the list, so a typo fails loudly instead of quietly minting a ninth project. The regex above is the second guard, applied when a slug is *added* — it cannot catch a misspelling of an existing slug, only a malformed new one. Both matter, and neither substitutes for the other. Moving that registry into a note is a later option if editing without a deploy becomes worth it.

### D7 — The tool surface stays fixed and provider-neutral.

`project` is a **parameter, not a namespace.** Tool count must not grow when a project is added — the surface stays ~12-15 tools whether there are two projects or ten. Names become verb-first and backend-free (`events_list`, not `gcal_get_events`).

Renames break saved prompts and muscle memory, so they happen **once**, in the same cut as the provider work.

### D8 — Federated. The hub points at project state; it does not absorb it.

Settled by reading the §9 case study, which is the hardest case in the set.

That project's state does not live in tasks and events. It lives in a **Control Doc** — a deliverables register of 16 versioned artifacts with lifecycle status, a dated decisions log with rationale, and an open-questions list. The doc states its own design property outright: *"share this file plus the Scope Log — that's enough to restore context without re-crawling."*

If schedule-mcp became the system of record for those items, that property breaks. The Control Doc stops being self-contained, and a project that currently rehydrates from two files would instead need a running MCP server and a reachable self-hosted box. That is a straight downgrade.

So the hub federates: Nextcloud owns time and dated commitments, notes hold context and links, and each project's own artifacts stay authoritative for their own domain. A project can leave the hub without a migration.

### D9 — Org-owned calendars stay with their owner. Google is not only legacy.

D3 demotes Google to read-mostly. That is right for the operator's *own* calendars and wrong as a blanket rule, because some calendars are not theirs to move.

A project run by an outside organization typically has its own calendar, on whatever platform that organization already uses. The instinct is to bridge it into Nextcloud so everything lives in one place. Don't:

1. **It isn't your data.** Migrating another organization's calendar onto your hardware is their decision, not yours.
2. **It can invert the other organization's own goals.** If a group is trying to reduce its dependence on any single volunteer, moving its calendar onto that volunteer's self-hosted box reproduces the failure mode with a new hostname.
3. **Reading it costs nothing anyway.** Either the organization shares the calendar natively — Google Calendar sharing is granular, and a shared calendar appears in the existing `calendarList()`, readable through the OAuth token this server already holds — or its feed is subscribed read-only under Nextcloud *Subscriptions*. Neither is a sync, a bridge, or a new provider.

**Prefer the subscription unless write access is actually needed.** A subscription copies nothing and owns nothing: the calendar stays with its owner, who still administers it, and it depends on none of your hardware. Nextcloud renders a view of a feed it cannot write to. A native share is worth asking for only when the operator genuinely needs to *create* events on that calendar — and often they do not, in which case new events land on a calendar they own carrying the project tag, and the external feed is merged for viewing.

Note the interaction with D6: if a project's own calendar is a read-only subscription and the project gets no dedicated collection, then it has **no writable shared calendar at all**. Its audience sees nothing the operator creates. That is a legitimate configuration — it is what tag-only means — but it should be a choice, not a surprise.

So: **Nextcloud is the system of record for the operator's own time and tasks. Calendars owned by other people or organizations stay where their owner keeps them**, merged in for reading and written to only where a share genuinely exists. Data sovereignty is about your data; someone else's shared calendar is a different thing, and moving it would be the wrong kind of ownership.


### D10 — Google is merged in-server: read-write, multi-account, routed not mirrored.

Settled 2026-09-01, resolving §8's oldest open question. The server merges Google in through its own provider. Google calendars are **not** subscribed into Nextcloud as the primary path.

§8 framed the merge option as *read-mostly*. This goes further, deliberately. **A Nextcloud subscription is read-only by construction**, so the subscribe branch would have permanently foreclosed two things the operator wants: writing to a Gmail calendar at all, and adding a second or third Google account as an *addition* rather than a swap. Merging costs more code and a second auth path — the doc's own argument for subscribing — and that cost is accepted for those two capabilities.

**Routing, not mirroring.** "Two-way" here means both directions work through one tool surface: a merged read across every backend, and a write that goes back to the system the record came from. It does **not** mean an event created in Nextcloud is copied into Google and kept in step. No event exists twice by the server's doing, so there is nothing to reconcile and nothing to drift — **D5 and D8 stand, and the `GCal Event ID` apparatus stays deleted.** That apparatus existed in v1 precisely because two systems each held a copy of one appointment; rebuilding it was considered here and rejected.

Three consequences, each cheap now and expensive after records exist:

1. **`account` joins the domain model beside `source`** (§4). `source` stays the backend *type*, so "which kind of thing is this" stays answerable without parsing a string; `account` names the instance. With two Google accounts, `source` alone cannot route a write.
2. **Defect #10 moves onto Phase 3's critical path.** Merged means the Google provider reads N calendars across M accounts and merges them — that *is* the multi-calendar read #10 asks for. It stops being an unassigned finding.
3. **The merge must dedup.** Nextcloud subscriptions to Google calendars **stay**, because they are what makes Nextcloud's own web UI show everything in one place — a merged view inside Claude does nothing for a calendar read anywhere else. The cost is that a calendar reachable through both providers would otherwise be listed twice, so the merge drops duplicates by **`iCalUID`**, which survives the copy into a subscription. Subscribing-only would have made this impossible; merging makes it a rule Phase 3 has to hold.

    **Which copy survives is not arbitrary — keep the writable one.** Under routing, the surviving record is what a later write routes back to, so dropping the writable copy and keeping a read-only mirror produces a record that looks editable and fails on save: at runtime, in a tool call, in front of the user. That is the same failure §4 already argues about for `write_calendar` versus `read_calendars[]`, arriving by a different road. And when *neither* copy is writable — the confirmed case as of 2026-09-01 is exactly this, a doubled calendar that is `reader` on the Google side because its owner is someone else — the merged record must be **marked read-only rather than silently presented as editable**. A read-only event is a fine thing to show; one that lies about it is not.

The provider interface therefore has to support **multiple instances of one provider type**, not one instance per type. That is a shape decision, and it is the reason this is a decision rather than a preference: retrofitting it after `NextcloudProvider` and `GoogleProvider` exist as singletons is a rewrite of the interface, not an addition to it.

### D11 — A hosted mode, for clients that cannot start a local process.

Settled 2026-11-13. The operator's morning summary runs as a **cloud-scheduled routine**, which cannot spawn a stdio server on the operator's machine, and the notes backend was then reachable only on the operator's private network (since the D4 correction it is Nextcloud, already public). So the same server gains a second transport: **streamable HTTP**, run beside the backends and published through the operator's existing TLS reverse proxy. Stdio stays the default and is unchanged.

**Authentication is OAuth, and the server is its own authorization server.** claude.ai custom connectors authenticate to a remote MCP server with OAuth only — there is no static-token option — so the choice was between delegating to an external identity provider and embedding a minimal one. Embedding won: the MCP SDK supplies every protocol endpoint (metadata, dynamic client registration, authorize, token, revoke, PKCE), leaving storage and consent, and an external provider would have added an interop dependency the operator cannot debug from the client side. The consequences, each deliberate:

1. **One owner, two factors.** Consent is a sign-in page wanting a password (scrypt hash in the env file) *and* a TOTP code. Five failures lock it for 15 minutes; a TOTP code works once.
2. **Registration is fenced.** Dynamic registration only accepts redirect URIs on an allow-list — claude.ai's callback by default — so a stranger cannot register a client that sends authorization codes elsewhere.
3. **Tokens persist, hashed.** A restart must not silently break a routine that runs while nobody watches, so clients and tokens live in one state file (mode 600), as SHA-256 hashes. Refresh tokens rotate; revoking one drops its whole family. A rotated token stays good for 60 seconds, and only to return the same new pair again, so a refresh whose response is lost, or two refreshes racing, does not strand the routine (added 2026-11-16). The pair is held in memory, never on disk, and the replay ends as soon as that pair's refresh token is used or revoked.
4. **This publishes a door to the notes, not the notes.** What becomes reachable is this server's tool surface, whose notes half is fenced to one category (Phase 4) — read-only when D11 was written, read-write inside that category since D4's second correction. That is a real widening of exposure, and it is accepted for the morning routine — recorded here so it is not mistaken for an accident. Since the D4 correction (2026-11-15) the door no longer leads to the private notes app at all: the server holds no credential for it.

---

## 3. Target architecture

```
tools/          MCP tool definitions. Provider-agnostic.
                Speaks only the domain model.
     |
domain/         Event, Task, Project, FreeSlot. Normalized shapes.
     |          <-- v1's missing layer
providers/      NextcloudProvider, GoogleProvider, NextcloudNotesProvider
                Each maps its wire format to the domain model.
     |
clients/        Thin transport: CalDAV, Google API. (Notes REST in its provider.)
```

**The specific flaw this fixes.** `clients/notion.py` already normalizes, via `_simplify_appointment` / `_simplify_task`. `clients/gcal.py` does not — it returns raw Google dicts. So `tools/schedule.py` parses Google's wire format directly (`ev["start"].get("dateTime") or ev["start"].get("date")`), and `_slim_event()` sits in the logic layer. Normalizing the Google side to match the Notion side is the bulk of the refactor, and it's roughly 200 lines.

---

## 4. Domain model

```python
Task:   id, source, project, name, status, due, url, tags[],
        external_ref
Event:  id, source, account, project, title, start, end, all_day,
        busy, writable, status, location, description, url,
        recurrence, external_ref
Project: slug, display_name, notes_category, task_tag,
         write_calendar, read_calendars[]
```

**`write_calendar` and `read_calendars[]` are deliberately separate.** A project's calendars are not all writable and not all owned. The case study in §9 has four relevant feeds and, since that project's own calendar is a read-only subscription, **none of its own feeds accepts a write** — the only write target is a calendar the operator owns. Collapsing them into a single `calendar` field would make the server try to POST into a read-only subscription and fail at runtime, in a tool call, in front of the user.

**`external_ref` is not optional decoration.** The §9 case study's own reboot plan already carries authoritative task IDs — `P0.1`, `P1.2`, `P1.5`, `P2.2`, `P4.3` — living in a versioned markdown file outside this repo. A VTODO created for one of them must carry that ID back, or two systems end up both claiming to own the task's status and they drift. Same class of fix as `project`: cheap to add now, expensive once records exist.

*Superseded 2026-11-15 by the D4 correction: projects now link to a Notes folder by path, `notes_category`, defaulting to the slug. The paragraph is kept because its argument is why `check` reports a folder with no notes.* **`trilium_note_id` meant Trilium note titles did not have to match anything.** The link from a project to its home note is an ID, so the note can be titled whatever reads best to a human — a full organization name for a terse slug — and can be renamed in the Trilium UI without breaking the provider. `display_name` exists for the human-facing name precisely so the slug never has to carry that job. Matching by title would be the fragile design: a rename in the UI would silently break the link, which is what stable IDs exist to prevent.

The freedom stops at titles. Anywhere a project is named as a *value* — `CATEGORIES` on a VEVENT or VTODO, or a folder name in Notes — it is a string match and must be the slug verbatim, case included.

`source` (`nextcloud` | `google` | `nextcloud-notes`) is carried on every record so merged views stay debuggable and writes route back to the right provider.

**`writable` says whether a write can go back.** Not every merged event is editable: a calendar shared to the operator as a reader, or reached through a subscription, produces records that can be read and not changed. This is the same argument the paragraph above makes for `write_calendar` and `read_calendars[]`, applied one level down to the individual record — it is carried on the event rather than worked out at write time, because working it out at write time means discovering it *during* the write, which is the failure that argument exists to prevent. It also decides which copy survives the D10 dedup: the writable one.

**`account` names *which instance* of that source** — see D10. `source` alone stopped being enough the moment a second Google account became possible: both records say `google`, and a write has to land on exactly one of them. Keeping the two fields separate rather than folding them into one `google:work` string means "which backend is this" stays answerable without parsing, at the cost of every write path reading both.

It is on `Event` and not on `Task` because tasks have one source today — Nextcloud, per D3 — and inventing a field with one legal value is not future-proofing, it is clutter. Add it to `Task` when a second task-bearing backend appears, which is a schema change worth making then rather than guessing at now.

`all_day` is explicit rather than inferred from whether a datetime parsed — see defect #2.

**All-day ends are inclusive at the edge, exclusive inside.** Both specs store an all-day event's end as the *exclusive* midnight after its last day, and the domain object keeps it that way so the walkers need no special case. Tool output and `events_create` input use the *last day, inclusive*, because an exclusive end reads as one day too many to a person or a model — a one-day birthday ending "tomorrow" is how double-booked mornings start. The conversion lives in exactly two places: `format_span` on the way out and `_span` in `tools/events.py` on the way in.

**`busy` is the Free/Busy toggle, and it is not a Google concept.** It is iCalendar's `TRANSP` (RFC 5545 §3.8.2.7), which Google renders as `transparency` and which a CalDAV VEVENT carries directly. Both specs default to `OPAQUE`, and both omit the property when the event is busy — so an absent value means busy, the predicate tests for `transparent` rather than for `opaque`, and it reads identically on both backends. Phase 1 wrote it against Google; Phase 3 should be able to lift it onto Nextcloud unchanged, and CalDAV's `free-busy-query` REPORT honors the same property server-side.

The alternative, considered and rejected in Phase 1, was to have `find_free_slots` skip all-day events outright. That fixes the birthday but breaks the vacation: an all-day event *should* consume the days it spans when the operator marked it Busy. Free/Busy is the distinction the user already made in the calendar UI, so the server reads it rather than guessing from the event's shape. One consequence worth naming: an event whose Free/Busy toggle is wrong now produces a wrong answer, where before the shape alone decided. That is the better failure mode — it is visible and fixable in the calendar, by the person who owns the event. Reconfirmed 2026-11-19 for conflicts, after a live brief raised it: a meeting booked inside a Busy all-day event is reported as an overlap, once per meeting, because that is the double-booking the check exists to catch. An all-day event that should not conflict is marked Free.

---

## 5. Phases

Sequenced so the server stays usable throughout. No phase leaves it broken.

> **v1 is not running, and has not been since 2026-02-17.** The Google token expired from disuse and the Notion account has been deleted. There is no live service to protect and no user to keep working. The usual "never leave it broken" constraint does not apply — the sequence below is free to demolish before it builds.

### Phase 0 — Safety net  `[CODE]`

There are currently **zero tests**. Nothing would catch a regression in the free-slot or conflict logic, which is exactly the logic that justifies keeping v1.

- **Hand-author fixtures**, do not record live ones. Google is unreachable until re-auth and Notion no longer exists. Write fixtures matching the documented Google Calendar `events.list` shape — including the all-day (`start.date`) case, which is where defects #2 and #3 live.
- Pin current behavior of `find_free_slots` and `schedule_find_conflicts` — pure logic over event dicts, no network needed
- Pin the bugs *as they are*, so Phase 1 diffs are visible
- Skip `schedule_week_overview` for now; it calls Notion and is about to lose half its inputs

Hand-authored fixtures turn out to be the better choice anyway: deterministic, no personal data in the repo, and committable.

**Gate:** tests green against v1 before anything else moves.

### Phase 1 — Archive Notion, then delete it, then fix what remains  `[CODE]`

**Archive first — this is a required step, not a nicety.** Removing working code from `HEAD` should never mean losing it, and git already solves this properly. Before the deletion commit:

```
git tag -a v1.0-notion -m "Last commit with the Google Calendar + Notion backend intact. Notion retired when the account was closed; see docs/v2-architecture.md."
git push origin v1.0-notion
```

(Single line deliberately — a backslash continuation would break under PowerShell on this Windows host.)

Tag the commit *immediately before* the deletion. That makes `git diff v1.0-notion..HEAD` mean exactly "what v2 changed" — tagging the older `e5a14e0` instead would fold line-ending normalization and doc additions into every future comparison as noise.

Two things to be clear-eyed about:

- **The Phase 0 tests at that tag do not cover Notion.** They cannot — the account is gone, so no fixtures exist, and Phase 0 deliberately skips `schedule_week_overview`. Those tests protect the code that *survives*. The Notion implementation is archived as readable source, not as anything runnable or verifiable, and it will never be testable again. That is the correct expectation for an archive.
- **Forgetting the tag is recoverable.** The commit stays in history regardless, so `git tag -a v1.0-notion <sha>` works retroactively at any point. The gate exists to make it deliberate, not because the window closes.

Then add a **History** section to `README.md`, landing in the same commit as the deletion:

```markdown
## History

v1 (through August 2026) integrated Google Calendar and **Notion** — Notion Appointments
for appointment context, Notion Tasks for the task list. That backend was retired when the
Notion account was closed; v2 uses Nextcloud (CalDAV) and TriliumNext instead.

The complete Notion implementation is preserved at the `v1.0-notion` tag —
`git checkout v1.0-notion` to read it. See `docs/v2-architecture.md` for why it was
retired rather than ported to the provider interface.
```

*The README's History has since gained a line for the D4 correction: project notes moved from TriliumNext to Nextcloud Notes on 2026-11-15.*

With that in place the code is archived rather than erased, and `HEAD` stays clean. Now delete rather than port:

- `clients/notion.py` (412 lines), `tools/appointments.py` (240), `tools/tasks.py` (177)
- The eight `notion_*` tool registrations; `notion-client` from `pyproject.toml`
- `schedule_week_overview` reduces to calendar events only until Nextcloud lands

**Why not keep Notion as a dormant, unmaintained connector?** Because the account is deleted, so nothing can authenticate against it. Once `providers/` exists, Notion would either need porting to the interface — real work, unverifiable — or sit outside it as code that no longer compiles against the abstraction, which is deletion with extra steps. And the eight `notion_*` tools would stay in the surface, where the model cannot tell a dead tool from a live one: it calls `notion_get_tasks`, gets an auth error, and burns a turn. The extensibility worth preserving lives in the provider interface, not in the dead implementation.

That is ~830 of ~1,900 lines removed, and it moots defects #4 and #5 — the data-source ID mismatch and the hardcoded database IDs both vanish with the file. The repo is public, so those IDs are already disclosed; stop shipping them, but do not rewrite history over identifiers that are not credentials.

Then fix the defects that survive: **#1, #2, #3** (free-slot and timezone bugs), **#6** (cruft), **#7, #8** (OAuth error handling and moving re-auth out of the credential path into a `schedule-mcp auth` command). See §6.

**Note this does not flip the build-vs-rewrite call**, though it makes it closer. What remains after the deletion — the Google client, the synthesis logic in `tools/schedule.py`, the OAuth flow, the FastMCP scaffolding and the pydantic input models — is precisely the part worth keeping.

### Phase 2 — Domain model + normalize Google  `[CODE]`

- Add `domain/` with Event, Task, Project
- `clients/gcal.py` returns domain objects, matching what the Notion client already does
- `tools/schedule.py` stops touching wire formats; delete `_slim_event()` from the logic layer
- Delete the unused `SyncGCalToNotionInput` stub

**Gate:** Phase 0 tests still green, now against domain objects. Behavior unchanged.

### Phase 3 — Provider interface + Nextcloud  `[ME]` then `[CODE]`

- **[ME]** Nextcloud Calendar + Tasks apps installed and reachable; app password issued
- **[CODE]** `providers/` interface, **supporting multiple instances of one provider type** (D10) — not one instance per type
- **[CODE]** extract Google behind it, reading **many calendars across many accounts** (defect #10), deduped by `iCalUID` against what Nextcloud subscribes
- **[CODE]** `NextcloudProvider` — CalDAV VEVENT + VTODO
- **[CODE]** `account` on `Event`, and a registry mapping an account label to its token file. **One account configured, the registry able to take more** — D10 requires the multi-instance shape, and a second account is then config plus one `schedule-mcp auth` run rather than code
- **[CODE]** `schedule-mcp auth` takes an account label. It currently writes one token file and silently replaces whatever was there; that is fine for one account and wrong for two
- **[CODE]** **attendee support** — `attendees` on event create/update, and Google's `sendUpdates`. The server cannot invite anyone today, and inviting people is the reason the Gmail calendar is the write target under the D3 correction. It belongs here because it is a Google-API detail that lives inside the provider being written
- **[CODE]** events write to Google, tasks write to Nextcloud, per the D3 correction
- Tasks return to the server here, on Nextcloud, for the first time since Phase 1

**Gate:** a week overview renders events from Google and Nextcloud merged, plus tasks from Nextcloud — **with nothing listed twice**, verified against **two** calendars reachable through both: one the operator owns in Google (the writable copy must win and come back editable) and one they only read (neither copy writable, so the record must come back marked read-only).

### Phase 4 — Notes context layer  `[ME]` then `[CODE]`

- **[ME]** Notes app installed, root category and project folders made
- **[CODE]** `NextcloudNotesProvider`: read and write project notes inside the category, link tasks/events to notes

Built first against Trilium (2026-11-13), rebuilt against Nextcloud Notes (2026-11-15, D4 correction). The boundary below carried over unchanged, with *category* for *root note*.

**Scoping boundary.** The provider reads and writes **one configured category and everything below it, and nothing else.** Everything outside that subtree is out of AI reach. Treat the first choice of root as provisional, refinable once the provider exists and the shape of what it actually needs is visible.

An allow-list rooted at one subtree is the right shape for this: it fails closed, so a note added anywhere else in the tree is out of reach by default rather than needing to be remembered and excluded. Enforce it in the provider as a hard boundary on every read and every write — not as a search filter a later caller can widen — and make a request outside the subtree an error rather than an empty result, so a scoping mistake is loud.

### Phase 5 — Project dimension + tool rename  `[CODE]`

- Project registry config file + validation
- `project` threaded through every tool and domain object
- Tools renamed provider-neutral (D7) — one cut, all at once
- README and MCP config updated in the same commit

### Phase 6 — Cutover  `[ME]`

Much reduced: with Notion deleted there is no data migration and no provider to retire.

- **[ME]** enter live tasks and events into Nextcloud, tagging `project` on the way in. (Events went to Google under the D3 correction; since its second correction, 2026-11-13, they write to Nextcloud.)
- **[ME]** settle where events for an audience-bearing project land — a calendar the operator owns carrying that project's tag, or a collection they own and share (§8). A read-only subscription is not an answer, since it cannot be written to
- ~~Confirm Google's final role~~ — settled by D10: merged in-server, read-write, multi-account
- ~~**[ME]** the flip: once the partner's Nextcloud calendar account exists, move the event write target from Google back to Nextcloud~~ — done 2026-11-13, the D3 second correction

---

## 6. Known defects in v1

Found by source reading. All live at `e5a14e0`. None are in the README or any issue tracker.

| # | File | Defect |
|---|---|---|
| 1 | `clients/gcal.py` | `find_free_slots` emits only **one slot per gap**, anchored at the gap start. An empty day returns a single candidate, not a set of options, despite the plural docstring. |
| 2 | `clients/gcal.py` | `find_free_slots` treats **all-day events as busy windows spanning the day**. One birthday returns *zero* free slots for that day. High likelihood this has already bitten. **Fixed in Phase 1 by honoring Free/Busy** (`TRANSP` / `transparency`) rather than by skipping all-day events: a birthday is Free and leaves the day open, a vacation is Busy and still consumes it — see §4 on `busy`. The rule covers timed events too, and extends to `schedule_find_conflicts`, where a Free event now produces no overlap, no tight transition and no long-event entry. |
| 3 | `clients/gcal.py`, `tools/schedule.py` | All-day events parse to **naive** datetimes; `.astimezone(tz)` then assumes *system* local time rather than `LOCAL_TIMEZONE`. Silent skew. |
| 4 | `clients/notion.py` | `notion.data_sources.query(APPOINTMENTS_DB_ID, ...)` passes a **database** ID where the 2025-09-03 API expects a **data source** ID. Works via compat today; latent break. |
| 5 | `clients/notion.py` | Real Notion database IDs **hardcoded as fallback defaults** and pushed to a public repo. Not credentials, but identifying metadata. |
| 6 | several | Cruft: unused `SyncGCalToNotionInput`; `_date_prop(is_datetime=...)` accepted and ignored; `pytz` declared but unused (code uses `zoneinfo`); README says Tasks field `Due` while code queries `Due Date`. |
| 7 | `auth/google_auth.py` | A dead refresh token surfaces as a raw `invalid_grant: Bad Request` inside a tool response. The one error a personal server is *guaranteed* to hit eventually gets the least useful message. Catch `RefreshError` and return actionable text naming the re-auth command. |
| 8 | `auth/google_auth.py` | Re-auth happens via `flow.run_local_server(port=0)` **inside the credential path**, so a token expiry mid-session tries to open a browser from a stdio MCP server. Re-auth belongs in a separate CLI entry point (`schedule-mcp auth`), never inside a tool call. |
| 9 | `tools/schedule.py` | `schedule_find_conflicts` compares each event only to the **next one** in sorted order, so an event nested inside a longer one hides every later collision with it. Offsite 09:00–17:00, Standup 10:00–10:30, Clinic 16:00–16:30 reports one overlap where there are two. Found while writing the Phase 0 pin; **taken into Phase 1**, because the same loop was being rewritten for #2 and #3 anyway. |

| 10 | `clients/gcal.py`, `tools/schedule.py` | **Every tool reads one calendar**, defaulting to `primary`. `schedule_week_overview` cannot be pointed at another one at all; `gcal_get_events`, `gcal_find_free_slots` and `schedule_find_conflicts` take a single `calendar_id` and merge nothing. Found 2026-09-01, on the first live call after the re-auth: the account has **9 calendars, 8 of them selected in the UI**, so the week overview shows one ninth of the week and free-slot finding books over anything on the other eight. **Assigned to Phase 3** by D10: merging Google in-server *is* the multi-calendar read, so the fix arrives with the provider rather than before it. |

`.env` is correctly gitignored and untracked. No credential exposure found.

Defects 1–3 die naturally in Phase 3 if the Nextcloud free/busy path replaces the hand-rolled slot walker — but they should still be fixed in Phase 1, because Google stays as a merged source and the same code path survives.

**Nine of the ten are closed.** Phase 1 fixed 1, 2, 3, 6, 7, 8 and 9; 4 and 5 were mooted by the deletion, which took the file they lived in. #10 was found afterwards and is open, now scheduled into Phase 3. The table stays as written, because it is the record of what v1 was and the numbers are cited from commit messages and test docstrings.

---

## 7. Tool surface: before → after

v1 had 17 tools. v2 had 17 too, doing much more, and has 20 since note writes (D4 second correction), and — the property D7 cares about — the count **does not grow** with the number of projects or accounts: `project` and calendar ids are parameters.

| v1 | v2 (built 2026-11-13) |
|---|---|
| `gcal_list_calendars` | `calendars_list` — every account, with task lists |
| `gcal_get_events` | `events_list` — merged, deduped; `detail` replaces a separate get |
| `gcal_create_event` | `events_create` — attendees and invitations |
| `gcal_update_event` | `events_update` — routed back to the source account |
| `gcal_delete_event` | `events_delete` |
| `gcal_find_free_slots` | `slots_find` — every selected calendar |
| `notion_get_appointments` / `create` / `update` | *folded into* `events_*` (D5) |
| `notion_get_appointment_by_gcal_id` | *gone — D5* |
| `notion_get_tasks` | `tasks_list` |
| `notion_get_overdue_tasks` | *folded into* `tasks_list` as `overdue: true` |
| `notion_create_task` / `update_task` | `tasks_create` / `tasks_update` |
| `schedule_week_overview` | `schedule_week_overview` — tasks are back |
| `schedule_task_block` | `schedule_task_block` — takes a `task_id` |
| `schedule_find_conflicts` | `schedule_find_conflicts` |
| — | `schedule_day_brief` — one call for a morning summary |
| — | `projects_list` |
| — | `project_context` — registry, the project's notes, open tasks, upcoming events |
| — | `notes_search`, `notes_get` — Nextcloud Notes, fenced (Phase 4) |
| — | `notes_create`, `notes_update`, `notes_delete` — the same fence; edits are compare-and-swap (D4 second correction) |

`tasks_overdue` became a filter rather than a tool, and `events_get` was never added (`events_list` with `detail` covers it): both would have been tools that exist to save one parameter.

---

## 8. Open questions

- ~~**Google's role once Nextcloud is live.**~~ **RESOLVED 2026-09-01 — merged in-server, read-write, multi-account. See D10.** The subscribe branch was rejected because a subscription is read-only, which would have foreclosed writing to a Gmail calendar and made a second Google account a swap rather than an addition. Subscriptions stay for Nextcloud's own UI, so the merge dedups by `iCalUID`.
- **Where a shared project's events should live.** Tag-only leaves a project's audience unable to see anything the operator creates (D6), and splitting a dedicated collection out later is a move rather than a filter. The trigger is per project: revisit when that project's audience actually needs to read the calendar.
- ~~**Vocabulary drift between the registry and live tags.**~~ **RESOLVED 2026-11-13.** By the time the registry was built, tasks already carried project tags from a separate inventory's ids, and two of them named the same project as a registry slug did, differently. The registry became the **union**, and where the two disagreed **the tag on live records won**, so nothing had to be retagged — the cheap direction, since registry entries have no records hanging off them.
- **Project registry location.** A gitignored config file to start. Whether it moves into a note depends on how often the project list actually changes. Revisit after Phase 5.
- **Notes scope refinement.** The provider reads one configured category and nothing else. Whether that boundary needs to be finer — per-note exclusions inside the subtree, say — is not answerable until the provider exists and the shape of what it needs is visible.

---

## 9. Case study — the hardest project in the set

Read from a project folder of ~2,000 files. Used as the stress test for the v2 schema, because it is the least schedule-shaped project in the set. Referred to below as **the civic project** — a volunteer-run community effort with a real outside audience — and **the partner org**, a neighbouring organization it has a long and deliberately unresolved relationship with. Both are real; they are anonymized here because project identities live in the untracked registry, not in this repo (D6).

**What it actually is.** Two layers in one folder:

1. An inherited **citywide archive** from the wider movement the project belongs to — material going back to 2010, handbooks, radio and emergency-comms material, training decks, per-chapter folders. Mostly `.pdf` / `.docx` / `.pptx`. Read-only reference. Not the project's own concern.
2. The **local chapter's reboot**, in a planning-docs subfolder — ~1,500 lines of markdown, actively maintained (Control Doc v1.15, last updated 2026-08-15).

**Its state model, and why it doesn't fit tasks.** The Control Doc carries a deliverables register (16 artifacts, each versioned, each with a lifecycle status like *Released* / *Draft for review* / *Content-complete*), a decisions log of dated entries with rationale, and an open-questions list using three states — `[ ]`, `[X]`, `[~]` for partially done. None of that is a task list. It is closer to a set of ADRs plus a release register.

**The slice that does fit.** Dated commitments, and there are real ones: a mid-July tabling event, a national community night in early August, the post-social volunteer push, the partner org's board and committee meetings, an outdoor film series, the annual citywide drill each May/June, and the phase targets in the reboot plan (Phase 1 July–Aug 2026 through Phase 4 from Jan 2027). These are ordinary tasks and events and the v2 schema handles them as-is.

**What it changed in the design:**

| Finding | Change |
|---|---|
| Project state lives in a self-contained Control Doc that must stay self-contained | D8 — federated, not centralized |
| The reboot plan owns authoritative task IDs (`P1.2`, `P4.3`, …) | `external_ref` added to the domain model |
| The civic project has a co-lead, volunteers and a standing relationship with the partner org — a real audience | D6 corrected: shared projects get their own CalDAV collection, because CalDAV sharing is collection-level and a tag cannot be shared |
| The partner org appears as a *counterparty* in the civic project's own checklist, despite being the parent folder on disk | Projects are multi-tagged, not nested |

**Not in scope for schedule-mcp**, and worth stating so it doesn't creep in: the deliverables register, the decisions log, document version tracking, and the ~1,900-file archive. Those stay as files, or in the private notes app this server no longer reads (D4 correction). The hub links to them; it does not model them.

### The civic project — the actual calendar landscape

Four feeds touch this one project. This is the concrete case the `write_calendar` / `read_calendars[]` split exists for.

| Feed | Owner | Access | Role in v2 |
| --- | --- | --- | --- |
| The project's official calendar | The project | **Google Calendar,** subscribed into Nextcloud as a read-only ICS/webcal feed. Write access deliberately not requested | `read_calendars[]` entry, surfaced by the Nextcloud provider. **Not writable** — see the D9 correction |
| The operator's Nextcloud calendar | The operator | owned | **The** `write_calendar` for this project; its events carry the project's tag. No dedicated collection — see the D6 second correction |
| The partner org's event scheduler | The partner org | external | **No ICS feed.** Not a source. Its events are entered by hand on a calendar the operator owns, with the partner org's tag |
| Google Calendar | The operator | owned | Read-mostly merge, per D3 |

The project's official calendar is currently **empty and unused** — which is convenient rather than a problem. No migration, no existing convention to honor, and the operator gets to define how it is used. It is also a small mirror of the reboot's own framing: the calendar is asleep, not dead.

### The two orgs — do not model the relationship

They are separate organizations and describe themselves as siblings, but the partner org has historically sponsored the civic project and lists it as a committee on its own website. So the relationship is genuinely ambiguous, and it is stated differently depending on audience.

**schedule-mcp should not try to represent that.** It is an org and comms fact, not a scheduling fact, and it belongs in the project's notes, where the nuance can be written in prose. Modeling org hierarchy in the scheduler would buy nothing and would force a single answer to a question that honestly has two.

The only query need — "show me everything touching both" — is already served by multi-tagging: an item touching both carries both slugs. That is the whole requirement.
