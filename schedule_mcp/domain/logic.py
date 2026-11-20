"""The synthesis logic: free slots, conflicts, the D10 merge, week boundaries.

Pure functions over domain objects. Nothing here knows which backend an event
came from, which is the point of Phase 2 -- the suite in tests/ pins this
module, and it pinned the same behaviour when it still read Google dicts.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from .models import Event

# ---------------------------------------------------------------------------
# Parsing a caller's date or datetime
# ---------------------------------------------------------------------------


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value.strip()[:10])
    except (ValueError, AttributeError) as e:
        raise ValueError(f"{value!r} is not an ISO date like 2026-02-17.") from e


def parse_datetime(value: str, tz: ZoneInfo) -> datetime:
    """An ISO datetime from a caller, made aware in ``tz`` if it came naive."""
    try:
        parsed = datetime.fromisoformat(value.strip())
    except (ValueError, AttributeError) as e:
        raise ValueError(
            f"{value!r} is not an ISO datetime like 2026-02-17T14:00:00."
        ) from e
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def day_bounds(start_date: date, end_date: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Local midnight on ``start_date`` to local midnight after ``end_date``."""
    return (
        datetime.combine(start_date, time(0), tzinfo=tz),
        datetime.combine(end_date + timedelta(days=1), time(0), tzinfo=tz),
    )


def week_bounds(anchor: date) -> tuple[date, date]:
    """The Monday and Sunday of the week containing ``anchor``."""
    monday = anchor - timedelta(days=anchor.weekday())
    return monday, monday + timedelta(days=6)


# ---------------------------------------------------------------------------
# Busy time
# ---------------------------------------------------------------------------


def consumes_time(event: Event) -> bool:
    """Whether an event blocks time.

    Free/Busy decides (iCalendar ``TRANSP``, which Google renders as
    ``transparency``): a Free all-day birthday leaves the day open, a Busy
    vacation consumes it. A cancelled event blocks nothing. See architecture
    section 4 under ``busy`` for why shape alone must not decide.
    """
    return event.busy and event.status != "cancelled" and event.window is not None


def busy_windows(events: Iterable[Event]) -> list[tuple[datetime, datetime]]:
    """The time-consuming windows in ``events``, sorted."""
    return sorted(e.window for e in events if consumes_time(e))  # type: ignore[misc]


def scheduled_seconds(events: Iterable[Event], window_start: datetime, window_end: datetime) -> float:
    """Seconds of [window_start, window_end) taken by timed events that consume time.

    The same rule as free slots and conflicts (``consumes_time``): a cancelled or
    Free event takes nothing. Overlapping events count once -- two meetings in
    one hour are one hour scheduled, not two. All-day events stay out, as they
    always have here, so a Busy vacation does not read as a full day of meetings.
    """
    total = 0.0
    cursor = window_start
    for start, end in busy_windows(e for e in events if not e.all_day):
        start, end = max(start, cursor), min(end, window_end)
        if end > start:
            total += (end - start).total_seconds()
            cursor = end
    return total


# ---------------------------------------------------------------------------
# Free slots
# ---------------------------------------------------------------------------


def free_slots(
    events: Iterable[Event],
    day: date,
    duration_minutes: int,
    tz: ZoneInfo,
    earliest_hour: int = 8,
    latest_hour: int = 20,
) -> list[dict]:
    """Every free slot of ``duration_minutes`` on ``day`` between the two hours.

    Every gap is offered as a run of back-to-back slots rather than a single
    candidate anchored at the gap's start (defect #1). Slots do not overlap: a
    five-hour gap at 60 minutes offers five slots, not one per quarter hour.
    Events marked Free do not consume time (defect #2).
    """
    if duration_minutes <= 0:
        raise ValueError("duration_minutes must be positive.")
    day_start = datetime.combine(day, time(earliest_hour), tzinfo=tz)
    day_end = datetime.combine(day, time(0), tzinfo=tz) + timedelta(hours=latest_hour)
    delta = timedelta(minutes=duration_minutes)

    slots: list[dict] = []
    cursor = day_start
    for busy_start, busy_end in busy_windows(events):
        slots.extend(_slots_between(cursor, min(busy_start, day_end), delta))
        if busy_end > cursor:
            cursor = busy_end
    slots.extend(_slots_between(cursor, day_end, delta))
    return slots


def _slots_between(gap_start: datetime, gap_end: datetime, delta: timedelta) -> list[dict]:
    slots = []
    cursor = gap_start
    while cursor + delta <= gap_end:
        slots.append({"start": cursor.isoformat(), "end": (cursor + delta).isoformat()})
        cursor += delta
    return slots


# ---------------------------------------------------------------------------
# Conflicts
# ---------------------------------------------------------------------------

TIGHT_TRANSITION_SECONDS = 600
LONG_EVENT_SECONDS = 4 * 3600


def find_conflicts(events: Iterable[Event]) -> dict:
    """Overlaps, tight transitions (< 10 minutes) and long events (> 4 hours).

    Events marked Free are ignored entirely: a day-long birthday is not a
    conflict with every meeting that day, nor a marathon session. Each event is
    compared with every later event that starts before it ends, not only the
    next one, so a short event nested inside a long one no longer hides later
    collisions with the long one (defect #9).

    Instances of one series never conflict with each other, as an overlap or
    as a tight transition: a daily series whose instances each run two days
    overlaps itself, and reporting it against itself is noise (seen live
    2026-11-16).
    """
    parsed = sorted(
        (e for e in events if consumes_time(e)),
        key=lambda e: (e.start, e.end, e.title, e.id),
    )

    overlaps: list[dict] = []
    tight: list[dict] = []
    long_events: list[dict] = []
    seen: set = set()

    for i, ev in enumerate(parsed):
        s1, e1, title1 = ev.start, ev.end, ev.title
        if (e1 - s1).total_seconds() > LONG_EVENT_SECONDS:
            long_events.append({
                "event": title1,
                "start": s1.isoformat(),
                "end": e1.isoformat(),
                "duration_hours": round((e1 - s1).total_seconds() / 3600, 1),
            })

        others = [o for o in parsed[i + 1:] if not _same_series(ev, o)]
        for other in others:
            if other.start >= e1:
                break
            # A meeting inside two overlapping instances of one series would
            # otherwise be listed once per instance, identically.
            key = (_series_key(ev), _series_key(other), other.start, min(e1, other.end))
            if key in seen:
                continue
            seen.add(key)
            overlaps.append({
                "event_1": title1,
                "event_2": other.title,
                "overlap_start": other.start.isoformat(),
                "overlap_end": min(e1, other.end).isoformat(),
            })

        if others:
            nxt = others[0]
            if nxt.start >= e1 and (nxt.start - e1).total_seconds() < TIGHT_TRANSITION_SECONDS:
                tight.append({
                    "event_1": title1,
                    "event_1_end": e1.isoformat(),
                    "event_2": nxt.title,
                    "event_2_start": nxt.start.isoformat(),
                    "gap_minutes": round((nxt.start - e1).total_seconds() / 60, 1),
                })

    return {
        "overlaps": overlaps,
        "tight_transitions": tight,
        "long_events": long_events,
        "all_clear": not overlaps and not tight,
    }


def _same_series(a: Event, b: Event) -> bool:
    # After the D10 merge, two events sharing a UID are two instances of one
    # series (a copy of the same instance would have been merged away).
    return a.uid is not None and a.uid == b.uid


def _series_key(event: Event) -> str:
    return event.uid or event.id


# ---------------------------------------------------------------------------
# The D10 merge
# ---------------------------------------------------------------------------


def _dedup_key(event: Event) -> Optional[tuple[str, Optional[str]]]:
    if not event.uid:
        return None
    # Recurring instances share one UID; the instance is told apart by when it
    # starts, compared as an instant so the two backends' offsets cannot differ.
    instant = event.start.astimezone(ZoneInfo("UTC")).isoformat() if event.start else None
    return event.uid, instant


def merge_events(
    events: Iterable[Event], prefer_account: Optional[str] = None
) -> list[Event]:
    """Merge events from every backend, dropping copies of one event.

    A calendar can legitimately be reachable twice -- Nextcloud subscribes to a
    Google calendar so its own UI shows everything, and the server reads Google
    directly too (D10). Copies share an iCalUID, so that is the key.

    **The writable copy survives**, because a later write routes to whichever
    copy is kept: keeping a read-only mirror over the editable original yields
    a record that looks editable and fails on save. When neither copy is
    writable the survivor stays marked read-only. Ties go to
    ``prefer_account`` (the event write target), then to first seen.

    Output is sorted by start; events with no parseable start go last.
    """
    kept: dict = {}
    order: list = []
    for event in events:
        key = _dedup_key(event)
        if key is None:
            key = ("__nouid__", id(event))
        current = kept.get(key)
        if current is None:
            kept[key] = event
            order.append(key)
            continue
        winner, loser = _pick(current, event, prefer_account)
        winner.also_in = tuple(dict.fromkeys(
            winner.also_in + (loser.calendar_name or loser.calendar_id,) + loser.also_in
        ))
        kept[key] = winner

    merged = [kept[k] for k in order]
    far = datetime.max.replace(tzinfo=ZoneInfo("UTC"))
    merged.sort(key=lambda e: (e.start or far, e.title))
    return merged


def _pick(a: Event, b: Event, prefer_account: Optional[str]) -> tuple[Event, Event]:
    if a.writable != b.writable:
        return (a, b) if a.writable else (b, a)
    if prefer_account and (a.account == prefer_account) != (b.account == prefer_account):
        return (a, b) if a.account == prefer_account else (b, a)
    return a, b
