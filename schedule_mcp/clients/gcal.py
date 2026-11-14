"""Thin Google Calendar transport: one account's API calls, raw dicts in and out.

Normalization into the domain model happens in ``providers/google.py``; nothing
outside that module reads the dicts this returns. Kept separate so tests can
hand the provider a fake transport carrying hand-authored payloads.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from googleapiclient.errors import HttpError

from ..auth.google_auth import get_calendar_service

__all__ = ["GoogleTransport", "HttpError", "describe_http_error"]


def describe_http_error(e: HttpError) -> str:
    code = e.resp.status
    if code == 404:
        return "Google Calendar: not found. Check the event or calendar id."
    if code == 403:
        return ("Google Calendar: permission denied. The calendar may be read-only "
                "to this account, or the Calendar API is disabled.")
    if code == 409:
        return "Google Calendar: conflict; the event may already exist."
    if code == 410:
        return "Google Calendar: the event was already deleted."
    if code == 429:
        return "Google Calendar: rate limit hit. Wait a moment and retry."
    return f"Google Calendar API error {code}: {e}"


class GoogleTransport:
    """Google Calendar API calls for one signed-in account."""

    def __init__(self, label: Optional[str] = None) -> None:
        self.label = label
        self._service = None

    def _svc(self):
        if self._service is None:
            self._service = get_calendar_service(self.label)
        return self._service

    def calendar_list(self) -> list[dict]:
        items: list[dict] = []
        token = None
        while True:
            page = self._svc().calendarList().list(pageToken=token).execute()
            items.extend(page.get("items", []))
            token = page.get("nextPageToken")
            if not token:
                return items

    def events(self, calendar_id: str, time_min: datetime, time_max: datetime,
               max_results: int = 2500, query: Optional[str] = None) -> list[dict]:
        items: list[dict] = []
        token = None
        while True:
            kwargs = dict(
                calendarId=calendar_id,
                timeMin=time_min.isoformat(),
                timeMax=time_max.isoformat(),
                singleEvents=True,
                orderBy="startTime",
                maxResults=min(max_results, 2500),
                pageToken=token,
            )
            if query:
                kwargs["q"] = query
            page = self._svc().events().list(**kwargs).execute()
            items.extend(page.get("items", []))
            token = page.get("nextPageToken")
            if not token or len(items) >= max_results:
                return items[:max_results]

    def get(self, calendar_id: str, event_id: str) -> dict:
        return self._svc().events().get(calendarId=calendar_id, eventId=event_id).execute()

    def insert(self, calendar_id: str, body: dict, send_updates: str) -> dict:
        return (self._svc().events()
                .insert(calendarId=calendar_id, body=body, sendUpdates=send_updates)
                .execute())

    def patch(self, calendar_id: str, event_id: str, body: dict, send_updates: str) -> dict:
        return (self._svc().events()
                .patch(calendarId=calendar_id, eventId=event_id, body=body,
                       sendUpdates=send_updates)
                .execute())

    def delete(self, calendar_id: str, event_id: str, send_updates: str) -> None:
        (self._svc().events()
         .delete(calendarId=calendar_id, eventId=event_id, sendUpdates=send_updates)
         .execute())
