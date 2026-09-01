"""Pin ``tools.schedule._slim_event``.

This helper is the reason Phase 2 exists: it sits in the logic layer and hands
Google's raw wire format straight through to callers, including the fact that a
start is sometimes a datetime string and sometimes a bare date. The tests below
record that so the normalization work has something to diff against.
"""

from schedule_mcp.tools.schedule import _slim_event

from .gcal_fixtures import DAY, all_day_event, stamp, timed_event


def test_a_timed_event_is_reduced_to_five_fields():
    event = timed_event(
        "Clinic", "09:00", "10:00", event_id="evt-1", location="123 Example St"
    )

    assert _slim_event(event) == {
        "id": "evt-1",
        "title": "Clinic",
        "start": stamp(DAY, "09:00"),
        "end": stamp(DAY, "10:00"),
        "location": "123 Example St",
    }


def test_an_all_day_event_leaks_a_bare_date_where_a_datetime_would_be():
    """No ``all_day`` flag exists, so the caller has to sniff the string shape."""
    slim = _slim_event(all_day_event("Birthday", event_id="evt-2"))

    assert slim["start"] == "2026-02-17"
    assert slim["end"] == "2026-02-18"  # Google's exclusive end, passed through as-is


def test_a_missing_title_falls_back():
    event = timed_event("Clinic", "09:00", "10:00")
    del event["summary"]

    assert _slim_event(event)["title"] == "(no title)"


def test_a_missing_location_is_none():
    assert _slim_event(timed_event("Clinic", "09:00", "10:00"))["location"] is None


def test_an_empty_event_does_not_raise():
    assert _slim_event({}) == {
        "id": None,
        "title": "(no title)",
        "start": None,
        "end": None,
        "location": None,
    }
