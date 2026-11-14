"""Pin ``Event.to_dict``, the output shape that replaced ``_slim_event``.

``_slim_event`` sat in the logic layer and passed Google's wire format straight
through, including the fact that a start was sometimes a datetime string and
sometimes a bare date with an exclusive end. Phase 2 deleted it; these record
what replaced it.
"""

from schedule_mcp.providers.google import GoogleProvider

from .gcal_fixtures import DAY, all_day_event, stamp, timed_event
from .support import FakeGoogleTransport, calendar_entry


def normalized(item):
    provider = GoogleProvider(transport=FakeGoogleTransport([]))
    cal = provider.calendars()[0]
    return provider.normalize(item, cal)


def test_a_timed_event_reports_its_id_title_span_and_place():
    event = normalized(timed_event("Clinic", "09:00", "10:00", event_id="evt-1",
                                   location="123 Example St"))

    assert event.to_dict() == {
        "id": "google/owner@example.com/evt-1",
        "title": "Clinic",
        "start": stamp(DAY, "09:00"),
        "end": stamp(DAY, "10:00"),
        "location": "123 Example St",
        "calendar": "Personal",
        "source": "google",
    }


def test_an_all_day_event_says_so_and_reports_an_inclusive_end():
    """The leak the old pin recorded is gone: no sniffing the string shape, and
    no exclusive end that reads as one day too many."""
    out = normalized(all_day_event("Birthday", event_id="evt-2")).to_dict()

    assert out["all_day"] is True
    assert out["start"] == "2026-02-17"
    assert out["end"] == "2026-02-17"


def test_a_three_day_event_ends_on_its_last_day():
    out = normalized(all_day_event("Conference", "2026-02-15", days=3)).to_dict()

    assert (out["start"], out["end"]) == ("2026-02-15", "2026-02-17")


def test_a_missing_title_falls_back():
    item = timed_event("Clinic", "09:00", "10:00")
    del item["summary"]

    assert normalized(item).title == "(no title)"


def test_an_unparseable_event_normalizes_to_none():
    assert normalized({"id": "x", "start": {}, "end": {}}) is None


def test_a_free_event_says_so():
    out = normalized(timed_event("Hold", "09:00", "10:00", transparency="transparent")).to_dict()

    assert out["busy"] is False


def test_a_reader_calendar_yields_read_only_events():
    provider = GoogleProvider(transport=FakeGoogleTransport(
        [], [calendar_entry("shared@example.com", "Shared", role="reader")]))
    cal = provider.calendars()[0]

    event = provider.normalize(timed_event("Board", "09:00", "10:00"), cal)

    assert event.writable is False
    assert event.to_dict()["writable"] is False


def test_an_expired_token_is_a_warning_naming_the_fix_and_is_re_read_next_time():
    """The weekly re-sign-in must not need a server restart.

    Google's library raises its own RefreshError from inside a call when the
    cached credentials can no longer refresh. That must surface as text naming
    the command, and drop the cached client so the replaced token file is read
    on the next call.
    """
    from datetime import datetime, timedelta, timezone

    from google.auth.exceptions import RefreshError

    class Expired(FakeGoogleTransport):
        def events(self, *args, **kwargs):
            raise RefreshError("invalid_grant: Token has been expired or revoked.")

    transport = Expired([])
    transport._service = object()  # a cached client, as GoogleTransport holds
    provider = GoogleProvider(transport=transport)
    now = datetime.now(timezone.utc)

    fetch = provider.events(now, now + timedelta(days=1))

    assert fetch.items == []
    assert "schedule-mcp auth" in fetch.warnings[0]
    assert transport._service is None
