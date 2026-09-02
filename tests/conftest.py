"""Shared fixtures for the suite that pins v1 behaviour.

Nothing here touches the network. ``schedule_mcp.server`` is deliberately never
imported: it calls ``load_dotenv()`` at import time, which would pull the real
``.env`` -- including LOCAL_TIMEZONE and live credentials -- into the tests.
"""

import json

import pytest

from schedule_mcp.clients import gcal
from schedule_mcp.tools import schedule as schedule_tools

from .gcal_fixtures import LOCAL_TZ_NAME
from .support import ToolRecorder


@pytest.fixture(autouse=True)
def local_timezone(monkeypatch):
    """Pin LOCAL_TIMEZONE for every test so the host's own setting cannot leak in.

    Tests that need a host-relative zone call ``monkeypatch.setenv`` again.
    """
    monkeypatch.setenv("LOCAL_TIMEZONE", LOCAL_TZ_NAME)


@pytest.fixture
def gcal_events(monkeypatch):
    """Install a canned payload behind ``gcal.get_events``.

    Returns the list the fake records calls into, so a test can assert what
    ``find_free_slots`` asked Google for.
    """

    def _install(events):
        calls = []

        def fake_get_events(start_date, end_date, calendar_id=gcal.DEFAULT_CALENDAR_ID,
                            max_results=50):
            calls.append(
                {
                    "start_date": start_date,
                    "end_date": end_date,
                    "calendar_id": calendar_id,
                    "max_results": max_results,
                }
            )
            return list(events)

        monkeypatch.setattr(gcal, "get_events", fake_get_events)
        return calls

    return _install


@pytest.fixture
def week_overview(monkeypatch):
    """Run ``schedule_week_overview`` over a canned payload, returning parsed JSON.

    Returns the list the fake records calls into, alongside the result, so a
    test can assert which week the tool asked Google for.
    """
    from .support import call_tool

    def _run(events, date=None):
        calls = []

        if isinstance(events, Exception):
            def fake_get_events(*args, **kwargs):
                raise events
        else:
            def fake_get_events(start_date, end_date, *args, **kwargs):
                calls.append({"start_date": start_date, "end_date": end_date})
                return list(events)

        monkeypatch.setattr(schedule_tools, "get_events", fake_get_events)

        recorder = ToolRecorder()
        schedule_tools.register_schedule_tools(recorder)
        kwargs = {"date": date} if date is not None else {}
        raw = call_tool(recorder, "schedule_week_overview", **kwargs)
        result = raw if raw.startswith("Error") else json.loads(raw)
        return result, calls

    return _run


@pytest.fixture
def conflicts(monkeypatch):
    """Run ``schedule_find_conflicts`` over a canned payload, returning parsed JSON.

    ``tools/schedule.py`` binds ``get_events`` at import, so the patch has to
    land on that module rather than on ``clients.gcal``.
    """
    from .support import call_tool

    def _run(events, start_date="2026-02-17", end_date="2026-02-17",
             calendar_id="primary"):
        if isinstance(events, Exception):
            def fake_get_events(*args, **kwargs):
                raise events
        else:
            def fake_get_events(*args, **kwargs):
                return list(events)

        monkeypatch.setattr(schedule_tools, "get_events", fake_get_events)

        recorder = ToolRecorder()
        schedule_tools.register_schedule_tools(recorder)
        raw = call_tool(
            recorder,
            "schedule_find_conflicts",
            start_date=start_date,
            end_date=end_date,
            calendar_id=calendar_id,
        )
        return raw if raw.startswith("Error") else json.loads(raw)

    return _run
