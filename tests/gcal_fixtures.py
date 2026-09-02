"""Hand-authored Google Calendar ``events.list`` payloads.

These are written by hand, not recorded. Google has been unreachable since the
refresh token expired on 2026-02-17, and a recorded fixture would carry real
personal data into a public repo. The shapes below follow the documented
``events.list`` resource, including the two mutually exclusive start/end forms:

    timed    {"dateTime": "2026-02-17T09:00:00-08:00", "timeZone": "..."}
    all-day  {"date": "2026-02-17"}                     # end date is EXCLUSIVE

``transparency`` follows the API contract rather than the Calendar UI: Google
omits the property entirely for a busy event and sends "transparent" only when
the event is marked Free, so the builders below omit it unless a test asks for
it. Real all-day events usually *do* carry it, because the UI defaults all-day
events to Free -- which is why the birthday fixtures pass it explicitly.

All fixture dates sit in February 2026, which is PST (``-08:00``) --
US daylight saving in 2026 does not begin until March 8. That keeps every
expected value in the timed-event tests a plain literal.
"""

from datetime import date, timedelta

# The LOCAL_TIMEZONE every test defaults to, and its February offset.
LOCAL_TZ_NAME = "America/Los_Angeles"
PST = "-08:00"

# The day the timed-event fixtures describe.
DAY = "2026-02-17"


def timed_event(
    summary: str,
    start: str,
    end: str,
    *,
    event_id: str | None = None,
    location: str | None = None,
    description: str | None = None,
    transparency: str | None = None,
    day: str = DAY,
) -> dict:
    """A confirmed, single-instance timed event.

    ``start`` and ``end`` are wall-clock times on ``day`` ("09:00" or
    "09:00:00"); the PST offset is attached here so callers stay readable.
    Pass ``transparency="transparent"`` for an event marked Free.
    """
    ident = event_id or summary.lower().replace(" ", "-")
    return {
        "kind": "calendar#event",
        "etag": f'"{abs(hash(ident)) % 10**16}"',
        "id": ident,
        "status": "confirmed",
        "htmlLink": f"https://www.google.com/calendar/event?eid={ident}",
        "created": "2026-02-01T10:00:00.000Z",
        "updated": "2026-02-01T10:00:00.000Z",
        "summary": summary,
        **({"location": location} if location else {}),
        **({"description": description} if description else {}),
        **({"transparency": transparency} if transparency else {}),
        "creator": {"email": "owner@example.com", "self": True},
        "organizer": {"email": "owner@example.com", "self": True},
        "start": {"dateTime": stamp(day, start), "timeZone": LOCAL_TZ_NAME},
        "end": {"dateTime": stamp(day, end), "timeZone": LOCAL_TZ_NAME},
        "iCalUID": f"{ident}@google.com",
        "sequence": 0,
        "eventType": "default",
    }


def all_day_event(
    summary: str,
    start_date: str = DAY,
    *,
    days: int = 1,
    event_id: str | None = None,
    transparency: str | None = None,
) -> dict:
    """An all-day event.

    Google reports all-day events with a bare ``date`` and an **exclusive** end,
    so a one-day event on the 17th ends on the 18th. ``days`` is the inclusive
    span the user would describe; the exclusive end is derived from it.

    Pass ``transparency="transparent"`` for the Free case -- a birthday or a
    holiday. Left off, the event is Busy and consumes the days it spans, which
    is the vacation case.
    """
    ident = event_id or summary.lower().replace(" ", "-")
    end_date = (date.fromisoformat(start_date) + timedelta(days=days)).isoformat()
    return {
        "kind": "calendar#event",
        "etag": f'"{abs(hash(ident)) % 10**16}"',
        "id": ident,
        "status": "confirmed",
        "htmlLink": f"https://www.google.com/calendar/event?eid={ident}",
        "created": "2026-01-04T18:22:11.000Z",
        "updated": "2026-01-04T18:22:11.000Z",
        "summary": summary,
        "creator": {"email": "owner@example.com", "self": True},
        "organizer": {"email": "owner@example.com", "self": True},
        **({"transparency": transparency} if transparency else {}),
        "start": {"date": start_date},
        "end": {"date": end_date},
        "iCalUID": f"{ident}@google.com",
        "sequence": 0,
        "eventType": "default",
    }


def free_all_day_event(summary: str, start_date: str = DAY, *, days: int = 1) -> dict:
    """An all-day event marked Free: a birthday, a holiday, an anniversary."""
    return all_day_event(summary, start_date, days=days, transparency="transparent")


def malformed_event(summary: str = "Corrupt", value: str = "not-a-date") -> dict:
    """An event whose start/end do not parse.

    Google would not return this, but v1 has an explicit ``except ValueError:
    continue`` for it in both the slot walker and the conflict scanner, and that
    branch is behaviour worth pinning.
    """
    return {
        "kind": "calendar#event",
        "id": "malformed",
        "status": "confirmed",
        "summary": summary,
        "start": {"dateTime": value},
        "end": {"dateTime": value},
    }


def stamp(day: str, clock: str) -> str:
    parts = clock.split(":")
    while len(parts) < 3:
        parts.append("00")
    return f"{day}T{':'.join(p.zfill(2) for p in parts)}{PST}"
