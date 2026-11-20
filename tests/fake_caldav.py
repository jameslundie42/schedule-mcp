"""An in-memory Nextcloud CalDAV server, behind ``httpx.MockTransport``.

Hand-authored, like the Google fixtures: no live data, no network. It speaks
just enough WebDAV for the provider -- PROPFIND on the calendar home and the
principal, calendar-query REPORT, GET, PUT with If-Match / If-None-Match, and
DELETE -- and returns the multistatus shapes Nextcloud (sabre/dav) returns.
It does not expand recurrences; the provider relies on the server for that.
"""

from __future__ import annotations

import gzip
import hashlib
from dataclasses import dataclass, field
from typing import Optional
from xml.sax.saxutils import escape

import httpx

USER = "owner"
HOME = f"/remote.php/dav/calendars/{USER}/"
PRINCIPAL = f"/remote.php/dav/principals/users/{USER}/"
BASE = "https://cloud.example.org"


@dataclass
class FakeCollection:
    slug: str
    name: str
    components: tuple[str, ...] = ("VEVENT", "VTODO")
    writable: bool = True
    subscription: bool = False
    enabled: bool = True
    objects: dict[str, str] = field(default_factory=dict)


class FakeCalDAV:
    def __init__(self, organizer: Optional[str] = "owner@example.org") -> None:
        self.collections: dict[str, FakeCollection] = {}
        self.organizer = organizer
        self.requests: list[httpx.Request] = []
        self.fail_with: Optional[int] = None

    # -- setup -------------------------------------------------------------

    def add(self, slug, name=None, **kw) -> FakeCollection:
        col = FakeCollection(slug=slug, name=name or slug, **kw)
        self.collections[slug] = col
        return col

    def put_object(self, slug: str, name: str, ics: str) -> None:
        self.collections[slug].objects[name] = ics.replace("\n", "\r\n") if "\r\n" not in ics else ics

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    @staticmethod
    def etag(data: str) -> str:
        return '"' + hashlib.md5(data.encode()).hexdigest() + '"'

    # -- dispatch ----------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_with:
            return httpx.Response(self.fail_with)
        path = request.url.path
        method = request.method
        if method == "PROPFIND" and path == PRINCIPAL:
            return self._principal()
        if method == "PROPFIND" and path == HOME:
            return self._home()
        rest = path[len(HOME):] if path.startswith(HOME) else None
        if rest is None:
            return httpx.Response(404)
        parts = [p for p in rest.split("/") if p]
        col = self.collections.get(parts[0]) if parts else None
        if col is None:
            return httpx.Response(404)
        if method == "REPORT" and len(parts) == 1:
            return self._report(col, request.content.decode())
        if len(parts) != 2:
            return httpx.Response(405)
        name = parts[1]
        if method == "GET":
            if name not in col.objects:
                return httpx.Response(404)
            data = col.objects[name]
            if "gzip" in request.headers.get("Accept-Encoding", ""):
                # As the live server does (seen 2026-11-18): a gzipped GET carries
                # the ETag with "-gzip" inside the quotes, which never matches the
                # plain ETag that If-Match is compared against.
                return httpx.Response(200, content=gzip.compress(data.encode()), headers={
                    "Content-Encoding": "gzip",
                    "ETag": self.etag(data)[:-1] + '-gzip"',
                })
            return httpx.Response(200, text=data, headers={"ETag": self.etag(data)})
        if method == "PUT":
            if not col.writable or col.subscription:
                return httpx.Response(403)
            if request.headers.get("If-None-Match") == "*" and name in col.objects:
                return httpx.Response(412)
            match = request.headers.get("If-Match")
            if match and (name not in col.objects or self.etag(col.objects[name]) != match):
                return httpx.Response(412)
            created = name not in col.objects
            data = request.content.decode()
            col.objects[name] = data
            return httpx.Response(201 if created else 204, headers={"ETag": self.etag(data)})
        if method == "DELETE":
            if not col.writable or col.subscription:
                return httpx.Response(403)
            if name not in col.objects:
                return httpx.Response(404)
            del col.objects[name]
            return httpx.Response(204)
        return httpx.Response(405)

    # -- responses ---------------------------------------------------------

    def _principal(self) -> httpx.Response:
        addr = (f"<d:href>mailto:{self.organizer}</d:href>" if self.organizer else "")
        body = f"""<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:cal="urn:ietf:params:xml:ns:caldav">
 <d:response><d:href>{PRINCIPAL}</d:href>
  <d:propstat><d:prop><cal:calendar-user-address-set>{addr}<d:href>{PRINCIPAL}</d:href></cal:calendar-user-address-set></d:prop>
  <d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>"""
        return httpx.Response(207, text=body)

    def _home(self) -> httpx.Response:
        parts = [f"""<d:response><d:href>{HOME}</d:href><d:propstat><d:prop>
 <d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"""]
        for col in self.collections.values():
            rtype = "<d:collection/>" + ("<cs:subscribed/>" if col.subscription else "<cal:calendar/>")
            if col.subscription:
                rtype = "<d:collection/><cal:calendar/>"  # cached subscription, as WebcalCaching serves it
            privs = ("<d:privilege><d:read/></d:privilege>"
                     + ("<d:privilege><d:write/></d:privilege><d:privilege><d:write-content/></d:privilege>"
                        if col.writable and not col.subscription else ""))
            comps = "".join(f'<cal:comp name="{c}"/>' for c in col.components)
            # As live Nextcloud answers under WebcalCaching (2026-11-16): a cached
            # subscription has no cs:source and no owner; owned calendars name one.
            source = ("" if col.subscription
                      else f"<oc:owner-principal>principals/users/{USER}</oc:owner-principal>")
            parts.append(f"""<d:response><d:href>{HOME}{col.slug}/</d:href><d:propstat><d:prop>
 <d:displayname>{escape(col.name)}</d:displayname>
 <d:resourcetype>{rtype}</d:resourcetype>
 <d:current-user-privilege-set>{privs}</d:current-user-privilege-set>
 <cal:supported-calendar-component-set>{comps}</cal:supported-calendar-component-set>
 {source}
 <oc:calendar-enabled>{'1' if col.enabled else '0'}</oc:calendar-enabled>
</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>""")
        body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:cal="urn:ietf:params:xml:ns:caldav" '
                'xmlns:cs="http://calendarserver.org/ns/" xmlns:oc="http://owncloud.org/ns">'
                + "".join(parts) + "</d:multistatus>")
        return httpx.Response(207, text=body)

    def _report(self, col: FakeCollection, query: str) -> httpx.Response:
        want = "VTODO" if 'name="VTODO"' in query else "VEVENT"
        parts = []
        for name, data in col.objects.items():
            if f"BEGIN:{want}" not in data:
                continue
            parts.append(f"""<d:response><d:href>{HOME}{col.slug}/{name}</d:href><d:propstat><d:prop>
 <d:getetag>{escape(self.etag(data))}</d:getetag><cal:calendar-data>{escape(data)}</cal:calendar-data>
</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>""")
        body = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:cal="urn:ietf:params:xml:ns:caldav">'
                + "".join(parts) + "</d:multistatus>")
        return httpx.Response(207, text=body)


def vevent(uid, start, end, summary, *, categories=None, transp=None, organizer=None,
           attendees=(), rrule=None, date_only=False, status=None) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", "BEGIN:VEVENT",
             f"UID:{uid}", "DTSTAMP:20260101T000000Z"]
    if date_only:
        lines += [f"DTSTART;VALUE=DATE:{start}", f"DTEND;VALUE=DATE:{end}"]
    else:
        lines += [f"DTSTART:{start}", f"DTEND:{end}"]
    lines.append(f"SUMMARY:{summary}")
    if categories:
        lines.append("CATEGORIES:" + ",".join(categories))
    if transp:
        lines.append(f"TRANSP:{transp}")
    if status:
        lines.append(f"STATUS:{status}")
    if organizer:
        lines.append(f"ORGANIZER:mailto:{organizer}")
    for a in attendees:
        lines.append(f"ATTENDEE;PARTSTAT=ACCEPTED:mailto:{a}")
    if rrule:
        lines.append(f"RRULE:{rrule}")
    lines += ["END:VEVENT", "END:VCALENDAR", ""]
    return "\r\n".join(lines)


def vtodo(uid, summary, *, due=None, status="NEEDS-ACTION", categories=None, priority=None,
          description=None, parent=None) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", "BEGIN:VTODO",
             f"UID:{uid}", "DTSTAMP:20260101T000000Z", f"SUMMARY:{summary}", f"STATUS:{status}"]
    if due:
        lines.append(f"DUE;VALUE=DATE:{due}" if len(due) == 8 else f"DUE:{due}")
    if categories:
        lines.append("CATEGORIES:" + ",".join(categories))
    if priority:
        lines.append(f"PRIORITY:{priority}")
    if description:
        lines.append(f"DESCRIPTION:{description}")
    if parent:
        lines.append(f"RELATED-TO:{parent}")
    lines += ["END:VTODO", "END:VCALENDAR", ""]
    return "\r\n".join(lines)
