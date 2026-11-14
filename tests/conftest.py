"""Shared fixtures. Nothing here touches the network.

Since Phase 2 the hand-authored Google payloads in ``gcal_fixtures`` reach the
logic the way live data does: through ``GoogleProvider.normalize`` into domain
objects, then through the hub's merge. So the expectations that pinned v1's
walkers now also pin the normalization in front of them.

``schedule_mcp.server`` is deliberately never imported: it calls
``load_dotenv()`` at import time, which would pull the real ``.env`` --
including LOCAL_TIMEZONE and live credentials -- into the tests.
"""

import json

import pytest

from schedule_mcp.hub import Hub, set_hub
from schedule_mcp.providers.google import GoogleProvider

from .gcal_fixtures import LOCAL_TZ_NAME
from .support import FakeGoogleTransport, ToolRecorder, call_tool


@pytest.fixture(autouse=True)
def local_timezone(monkeypatch):
    """Pin LOCAL_TIMEZONE for every test so the host's own setting cannot leak in."""
    monkeypatch.setenv("LOCAL_TIMEZONE", LOCAL_TZ_NAME)


@pytest.fixture(autouse=True)
def no_hub_leaks():
    yield
    set_hub(None)


def install_google(events, calendars=None, **hub_kwargs):
    """A hub over one Google account whose transport serves ``events``.

    ``events`` is a list (served from every calendar the test reads), a dict of
    calendar id -> list, or an exception to raise from every events call.
    """
    transport = FakeGoogleTransport(events, calendars)
    hub = Hub(calendars=[GoogleProvider(account="google", transport=transport)], **hub_kwargs)
    set_hub(hub)
    return hub, transport


def run_tool(register, name, **kwargs):
    recorder = ToolRecorder()
    register(recorder)
    raw = call_tool(recorder, name, **kwargs)
    return raw if raw.startswith("Error") else json.loads(raw)


@pytest.fixture
def gcal_events():
    """Install a canned Google payload; returns the transport's call log."""
    def _install(events, calendars=None):
        _, transport = install_google(events, calendars)
        return transport.calls
    return _install


@pytest.fixture
def week_overview():
    """Run ``schedule_week_overview`` over a canned payload, returning parsed JSON."""
    from schedule_mcp.tools.schedule import register_schedule_tools

    def _run(events, date=None):
        _, transport = install_google(events)
        kwargs = {"date": date} if date is not None else {}
        return run_tool(register_schedule_tools, "schedule_week_overview", **kwargs), transport.calls

    return _run


@pytest.fixture
def conflicts():
    """Run ``schedule_find_conflicts`` over a canned payload, returning parsed JSON."""
    from schedule_mcp.tools.schedule import register_schedule_tools

    def _run(events, start_date="2026-02-17", end_date="2026-02-17"):
        install_google(events)
        return run_tool(register_schedule_tools, "schedule_find_conflicts",
                        start_date=start_date, end_date=end_date)

    return _run
