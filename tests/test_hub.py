"""The hub over Google and Nextcloud together: the merge, routing, tasks, projects.

This is the Phase 3 gate in fixture form. The live half of the gate -- the
same checks against the real doubled calendars -- is recorded in
docs/STATUS.md when it is run.
"""

import json
from datetime import date, datetime, timedelta

import icalendar
import pytest

from schedule_mcp.clients.caldav import CalDAVClient
from schedule_mcp.hub import Hub, HubError, set_hub
from schedule_mcp.projects import parse_registry
from schedule_mcp.providers.base import EventChanges, EventDraft, ReadOnlyError, TaskChanges, TaskDraft
from schedule_mcp.providers.google import GoogleProvider
from schedule_mcp.providers.nextcloud import NextcloudProvider

from .fake_caldav import BASE, USER, FakeCalDAV, vevent, vtodo
from .gcal_fixtures import DAY, stamp, timed_event
from .support import PRIMARY, FakeGoogleTransport, ToolRecorder, calendar_entry, call_tool

TZ_DAY = date.fromisoformat(DAY)
REGISTRY = parse_registry({"projects": {
    "example-project": {"display_name": "Example Project", "task_list": "nextcloud/work"},
    "community-hub": {"write_calendar": "nextcloud/hub-events"},
    "side-project": {},
}})


@pytest.fixture
def dav():
    server = FakeCalDAV()
    server.add("personal", "Personal", components=("VEVENT",))
    server.add("hub-events", "Hub events", components=("VEVENT",))
    server.add("work", "Work", components=("VEVENT", "VTODO"))
    server.add("inbox", "Inbox", components=("VEVENT", "VTODO"))
    server.add("google-family", "Family (Google)", components=("VEVENT",), subscription=True)
    server.add("old", "Old", components=("VEVENT",), enabled=False)
    return server


def make_hub(dav, google_events=None, google_calendars=None, registry=REGISTRY):
    nc = NextcloudProvider(
        account="nextcloud",
        client=CalDAVClient(BASE, USER, "app-password", transport=dav.transport()),
    )
    google = GoogleProvider(account="google",
                            transport=FakeGoogleTransport(google_events or {}, google_calendars))
    hub = Hub(calendars=[google, nc], tasks=nc, registry=registry,
              event_write_calendar="nextcloud/personal", task_default_list="nextcloud/inbox")
    set_hub(hub)
    return hub


def day_events(hub):
    return hub.events_on(TZ_DAY, TZ_DAY)


# ---------------------------------------------------------------------------
# Calendars
# ---------------------------------------------------------------------------

def test_nextcloud_calendars_carry_their_access_mode(dav):
    hub = make_hub(dav)
    cals = {c.ref: c for c in hub.calendars().items}

    assert cals["nextcloud/personal"].writable is True
    assert cals["nextcloud/google-family"].writable is False
    assert cals["nextcloud/google-family"].subscription is True
    assert cals["nextcloud/google-family"].has_tasks is False
    assert cals["nextcloud/old"].selected is False
    assert cals["nextcloud/inbox"].has_tasks is True
    assert cals[f"google/{PRIMARY}"].primary is True


def test_a_cached_subscription_offering_vtodo_is_not_a_task_list(dav):
    """Live Nextcloud (2026-11-16) serves cached webcal subscriptions as plain
    calendars, with no cs:source and no owner, advertising VEVENT and VTODO.
    They were counted as writable-less task lists and queried on every task read."""
    dav.add("ml-hub", "ML Hub", components=("VTODO", "VEVENT"), subscription=True)
    hub = make_hub(dav)

    cal = {c.ref: c for c in hub.calendars().items}["nextcloud/ml-hub"]
    lists = {c.ref for c in hub.task_lists().items}

    assert (cal.subscription, cal.writable, cal.has_tasks) == (True, False, False)
    assert lists == {"nextcloud/work", "nextcloud/inbox"}


# ---------------------------------------------------------------------------
# The D10 merge
# ---------------------------------------------------------------------------

def test_events_from_both_backends_merge_in_time_order(dav):
    dav.put_object("personal", "a.ics", vevent("a", "20260217T180000Z", "20260217T190000Z", "Dentist"))
    hub = make_hub(dav, {PRIMARY: [timed_event("Standup", "09:00", "10:00")]})

    titles = [(e.title, e.source) for e in day_events(hub).items]

    assert titles == [("Standup", "google"), ("Dentist", "nextcloud")]


def test_a_utc_caldav_time_comes_back_in_local_time(dav):
    dav.put_object("personal", "a.ics", vevent("a", "20260217T180000Z", "20260217T190000Z", "Dentist"))
    hub = make_hub(dav)

    event = day_events(hub).items[0]

    assert event.to_dict()["start"] == stamp(DAY, "10:00")


def test_a_doubled_calendar_is_listed_once_keeping_the_writable_copy(dav):
    """GATE, first half: an owned Google calendar Nextcloud also subscribes to.

    The Google copy is writable and the subscription is not, so Google's must
    survive -- a later edit routes to whichever copy is kept."""
    g = timed_event("Piano lesson", "15:00", "16:00", event_id="piano")
    dav.put_object("google-family", "piano.ics",
                   vevent(g["iCalUID"], "20260217T230000Z", "20260218T000000Z", "Piano lesson"))
    hub = make_hub(dav, {PRIMARY: [g]})

    events = day_events(hub).items

    assert len(events) == 1
    assert events[0].source == "google" and events[0].writable is True
    assert events[0].also_in == ("Family (Google)",)


def test_a_doubled_calendar_nobody_here_owns_comes_back_read_only(dav):
    """GATE, second half: reader on Google, subscribed in Nextcloud. Neither
    copy is writable, so the survivor must say so rather than look editable."""
    g = timed_event("Board meeting", "18:00", "19:00", event_id="board")
    dav.put_object("google-family", "board.ics",
                   vevent(g["iCalUID"], "20260218T020000Z", "20260218T030000Z", "Board meeting"))
    hub = make_hub(dav, {"org@example.org": [g]}, google_calendars=[
        calendar_entry(PRIMARY, primary=True),
        calendar_entry("org@example.org", "Org", role="reader"),
    ])

    events = day_events(hub).items

    assert len(events) == 1
    assert events[0].writable is False
    assert events[0].to_dict()["writable"] is False


def test_recurring_instances_sharing_a_uid_are_not_merged_together(dav):
    dav.put_object("personal", "w.ics",
                   vevent("weekly", "20260217T170000Z", "20260217T180000Z", "Weekly"))
    dav.put_object("personal", "w2.ics",
                   vevent("weekly", "20260217T200000Z", "20260217T210000Z", "Weekly"))
    hub = make_hub(dav)

    assert len(day_events(hub).items) == 2


def test_a_disabled_calendar_is_left_out_unless_named(dav):
    dav.put_object("old", "x.ics", vevent("x", "20260217T170000Z", "20260217T180000Z", "Archived"))
    hub = make_hub(dav)

    assert day_events(hub).items == []
    named = hub.events_on(TZ_DAY, TZ_DAY, calendars=["nextcloud/old"]).items
    assert [e.title for e in named] == ["Archived"]


def test_one_unreachable_backend_is_a_warning_not_a_failure(dav):
    hub = make_hub(dav, {PRIMARY: [timed_event("Standup", "09:00", "10:00")]})
    dav.fail_with = 401

    res = day_events(hub)

    assert [e.title for e in res.items] == ["Standup"]
    assert any("401" in w for w in res.warnings)


def test_a_free_caldav_event_does_not_block_a_slot(dav):
    dav.put_object("personal", "f.ics", vevent("f", "20260217", "20260218", "Birthday",
                                                transp="TRANSPARENT", date_only=True))
    hub = make_hub(dav)

    slots = hub.free_slots(TZ_DAY, 60, 8, 20).items

    assert len(slots) == 12


def test_a_project_filter_uses_categories(dav):
    dav.put_object("personal", "a.ics", vevent("a", "20260217T180000Z", "20260217T190000Z",
                                                "Deploy", categories=["example-project", "manual"]))
    dav.put_object("personal", "b.ics", vevent("b", "20260217T200000Z", "20260217T210000Z", "Lunch"))
    hub = make_hub(dav)

    events = hub.events_on(TZ_DAY, TZ_DAY, project="example-project").items

    assert [e.title for e in events] == ["Deploy"]
    assert events[0].projects == ("example-project",)


# ---------------------------------------------------------------------------
# Routing writes
# ---------------------------------------------------------------------------

def _draft(title="Planning", projects=(), attendees=()):
    from schedule_mcp.config import local_tz
    start = datetime(2026, 2, 17, 14, tzinfo=local_tz())
    return EventDraft(title=title, start=start, end=start + timedelta(hours=1),
                      projects=tuple(projects), attendees=tuple(attendees))


def test_new_events_go_to_the_write_calendar_on_nextcloud(dav):
    """The D3 correction flipped 2026-11-13: Nextcloud is the event write target."""
    hub = make_hub(dav)

    event = hub.create_event(_draft())

    assert event.id.startswith("nextcloud/personal/")
    put = [r for r in dav.requests if r.method == "PUT"][0]
    assert put.headers["If-None-Match"] == "*"
    assert "SUMMARY:Planning" in put.content.decode()


def test_a_projects_write_calendar_wins_over_the_default(dav):
    hub = make_hub(dav)

    event = hub.create_event(_draft(projects=["community-hub"]))

    assert event.calendar_id == "hub-events"
    assert event.projects == ("community-hub",)


def test_an_unregistered_project_is_refused_before_anything_is_written(dav):
    hub = make_hub(dav)

    with pytest.raises(HubError, match="not a registered project"):
        hub.create_event(_draft(projects=["websit"]))
    assert not [r for r in dav.requests if r.method == "PUT"]


def test_a_subscription_cannot_be_written_to(dav):
    hub = make_hub(dav)

    with pytest.raises(ReadOnlyError, match="subscription"):
        hub.create_event(_draft(), calendar="nextcloud/google-family")


def test_invitations_set_the_organizer_from_the_account(dav):
    from schedule_mcp.domain import Attendee
    hub = make_hub(dav)

    event = hub.create_event(_draft(attendees=[Attendee("guest@example.com", "Guest")]))

    assert event.organizer == "owner@example.org"
    assert [a.email for a in event.attendees] == ["guest@example.com"]
    data = dav.collections["personal"].objects[event.native_id]
    assert "ORGANIZER:mailto:owner@example.org" in data
    assert "RSVP=TRUE" in data


def test_an_update_goes_back_to_the_account_it_came_from_with_an_etag(dav):
    dav.put_object("personal", "a.ics", vevent("a", "20260217T180000Z", "20260217T190000Z", "Dentist"))
    hub = make_hub(dav, {PRIMARY: [timed_event("Standup", "09:00", "10:00")]})

    event = hub.update_event("nextcloud/personal/a.ics", EventChanges(title="Dentist (moved)"))

    assert event.title == "Dentist (moved)"
    put = [r for r in dav.requests if r.method == "PUT"][0]
    assert put.headers["If-Match"].startswith('"')
    assert hub.providers["google"].transport.writes == []


def test_moving_a_recurring_series_is_refused(dav):
    dav.put_object("personal", "r.ics", vevent("r", "20260217T180000Z", "20260217T190000Z",
                                                "Weekly", rrule="FREQ=WEEKLY"))
    hub = make_hub(dav)
    from schedule_mcp.config import local_tz

    with pytest.raises(ReadOnlyError, match="recurring"):
        hub.update_event("nextcloud/personal/r.ics",
                         EventChanges(start=datetime(2026, 2, 18, 9, tzinfo=local_tz())))


def test_someone_elses_invitation_is_read_only(dav):
    dav.put_object("personal", "i.ics", vevent("i", "20260217T180000Z", "20260217T190000Z",
                                                "Their meeting", organizer="boss@example.com"))
    hub = make_hub(dav)

    event = day_events(hub).items[0]

    assert event.writable is False
    with pytest.raises(ReadOnlyError, match="organized by"):
        hub.update_event(event.id, EventChanges(title="Mine now"))


def test_replacing_projects_keeps_the_other_tags(dav):
    dav.put_object("personal", "a.ics", vevent("a", "20260217T180000Z", "20260217T190000Z",
                                                "Deploy", categories=["example-project", "manual"]))
    hub = make_hub(dav)

    event = hub.update_event("nextcloud/personal/a.ics", EventChanges(projects=("side-project",)))

    assert set(event.tags) == {"manual", "side-project"}
    assert event.projects == ("side-project",)


def test_a_malformed_id_says_what_an_id_looks_like(dav):
    hub = make_hub(dav)

    with pytest.raises(ValueError, match="account/calendar/item"):
        hub.update_event("a.ics", EventChanges(title="x"))


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

@pytest.fixture
def tasks(dav):
    dav.put_object("work", "t1.ics", vtodo("t1", "Ship v2", due="20260216",
                                                   categories=["example-project", "claude"], priority=1))
    dav.put_object("work", "t2.ics", vtodo("t2", "Write docs", due="20260219",
                                                   categories=["example-project"]))
    dav.put_object("inbox", "t3.ics", vtodo("t3", "Groceries", categories=["chores"]))
    dav.put_object("inbox", "t4.ics", vtodo("t4", "Old thing", status="COMPLETED"))
    return dav


def test_open_tasks_are_listed_due_first_with_projects_split_from_tags(tasks):
    hub = make_hub(tasks)

    res = hub.tasks()

    assert [t.name for t in res.items] == ["Ship v2", "Write docs", "Groceries"]
    first = res.items[0].to_dict()
    assert first["projects"] == ["example-project"] and first["tags"] == ["claude"]
    assert first["priority"] == "high" and first["due"] == "2026-02-16"


def test_tasks_filter_by_project_and_due_date(tasks):
    hub = make_hub(tasks)

    assert [t.name for t in hub.tasks(project="example-project").items] == ["Ship v2", "Write docs"]
    assert [t.name for t in hub.tasks(due_before=date(2026, 2, 17)).items] == ["Ship v2"]
    assert [t.name for t in hub.tasks(status="completed").items] == ["Old thing"]


def test_a_new_task_lands_in_its_projects_list_with_the_tag(tasks):
    hub = make_hub(tasks)

    task = hub.create_task(TaskDraft(name="Fix footer"), project="example-project")

    assert task.list_id == "work"
    assert task.projects == ("example-project",)


def test_a_new_task_without_a_project_goes_to_the_default_list(tasks):
    hub = make_hub(tasks)

    assert hub.create_task(TaskDraft(name="Call plumber")).list_id == "inbox"


def test_completing_a_task_stamps_it(tasks):
    hub = make_hub(tasks)

    task = hub.update_task("nextcloud/work/t1.ics", TaskChanges(status="completed"))

    assert task.status == "completed" and task.completed_at is not None
    data = tasks.collections["work"].objects["t1.ics"]
    assert "PERCENT-COMPLETE:100" in data


def test_an_edit_reads_uncompressed_so_its_etag_matches(tasks):
    # The live server suffixes a gzipped GET's etag with "-gzip"; sent back as
    # If-Match, that 412'd every task and event edit (2026-11-18).
    hub = make_hub(tasks)

    hub.update_task("nextcloud/work/t1.ics", TaskChanges(name="Renamed"))

    get = [r for r in tasks.requests if r.method == "GET"][-1]
    put = [r for r in tasks.requests if r.method == "PUT"][-1]
    assert get.headers["Accept-Encoding"] == "identity"
    assert not put.headers["If-Match"].endswith('-gzip"')


def test_a_stale_write_is_refused_not_overwritten(tasks):
    hub = make_hub(tasks)
    original = tasks.collections["work"].objects["t1.ics"]
    real = tasks.handle

    def edit_between_read_and_write(request):
        if request.method == "PUT":
            tasks.collections["work"].objects["t1.ics"] = original + " "
        return real(request)

    hub.task_provider.client._http._transport = __import__("httpx").MockTransport(edit_between_read_and_write)

    with pytest.raises(Exception, match="412"):
        hub.update_task("nextcloud/work/t1.ics", TaskChanges(name="Renamed"))


# ---------------------------------------------------------------------------
# Through the tools
# ---------------------------------------------------------------------------

def tool(tool_name, **kwargs):
    from schedule_mcp.tools import register_all
    rec = ToolRecorder()
    register_all(rec)
    raw = call_tool(rec, tool_name, **kwargs)
    return raw if raw.startswith("Error") else json.loads(raw)


def test_the_week_overview_carries_tasks_once_a_task_backend_exists(tasks, monkeypatch):
    make_hub(tasks, {PRIMARY: [timed_event("Standup", "09:00", "10:00")]})

    out = tool("schedule_week_overview", date=DAY)

    assert [e["title"] for e in out["calendar_events"]] == ["Standup"]
    # Overdue is measured from the real today, which is after these due dates.
    assert [t["name"] for t in out["overdue_tasks"]] == ["Ship v2", "Write docs"]
    assert {"overdue_tasks", "tasks_due", "tasks_in_progress"} <= set(out)


def test_the_day_brief_gathers_today_and_what_is_coming(tasks):
    dav = tasks
    dav.put_object("personal", "a.ics", vevent("a", "20260218T180000Z", "20260218T190000Z", "Dentist"))
    make_hub(dav, {PRIMARY: [timed_event("Standup", "09:00", "10:00")]})

    out = tool("schedule_day_brief", date=DAY)

    assert out["weekday"] == "Tuesday"
    assert [e["title"] for e in out["today"]] == ["Standup"]
    assert [e["title"] for e in out["coming_up"]] == ["Dentist"]
    assert out["scheduled_hours_8_to_20"] == 1.0
    assert {t["name"] for t in out["tasks_due_soon"]} | {t["name"] for t in out["overdue_tasks"]} \
        >= {"Write docs"}


def test_the_day_brief_counts_overlaps_once_and_cancelled_events_not_at_all(tasks):
    # Seen live 2026-11-16: a cancelled 18:00-22:30 movie added 2.0 hours.
    dav = tasks
    dav.put_object("personal", "m.ics", vevent("m", "20260218T020000Z", "20260218T063000Z", "Movie",
                                               status="CANCELLED"))
    dav.put_object("personal", "s.ics", vevent("s", "20260217T173000Z", "20260217T183000Z", "Sync"))
    make_hub(dav, {PRIMARY: [timed_event("Standup", "09:00", "10:00")]})

    out = tool("schedule_day_brief", date=DAY)

    assert out["scheduled_hours_8_to_20"] == 1.5  # 09:00-10:30, the overlap counted once
    movie = next(e for e in out["today"] if e["title"] == "Movie")
    assert movie["status"] == "cancelled"  # still listed, and marked
    assert out["conflicts"]["long_events"] == []


def test_a_tool_error_names_the_fix(dav):
    make_hub(dav)

    out = tool("tasks_create", name="x", project="nope")

    assert out.startswith("Error creating the task:") and "projects.toml" in out


def test_events_create_reads_an_all_day_end_as_inclusive(dav):
    make_hub(dav)

    out = tool("events_create", title="Trip", start="2026-02-17", end="2026-02-19", all_day=True)

    created = out["created"]
    assert (created["start"], created["end"]) == ("2026-02-17", "2026-02-19")
    data = dav.collections["personal"].objects[created["id"].rsplit("/", 1)[1]]
    vcal = icalendar.Calendar.from_ical(data)
    ev = next(iter(vcal.walk("VEVENT")))
    assert ev["DTEND"].dt == date(2026, 2, 20)  # stored exclusive
