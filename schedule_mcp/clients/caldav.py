"""Thin CalDAV transport for Nextcloud: PROPFIND, REPORT, GET, PUT, DELETE.

Raw XML and iCalendar text in and out; ``providers/nextcloud.py`` interprets
them. httpx with an app password over Basic auth -- Nextcloud app passwords
are made for exactly this, and can be revoked per client in Settings > Security.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote, unquote, urljoin

import httpx

NS = {
    "d": "DAV:",
    "c": "urn:ietf:params:xml:ns:caldav",
    "cs": "http://calendarserver.org/ns/",
    "oc": "http://owncloud.org/ns",
    "nc": "http://nextcloud.com/ns",
    "ic": "http://apple.com/ns/ical/",
}

# Ask Nextcloud to serve webcal subscriptions as cached, queryable calendars
# instead of bare subscription stubs (its WebcalCaching plugin). Without it a
# subscribed Google calendar cannot be read here, and the D10 dedup against it
# has nothing to compare.
WEBCAL_CACHING = {"X-NC-CalDAV-Webcal-Caching": "On"}
_WRITE_PRIVS = {"all", "write", "write-content", "bind"}

_PROPFIND_CALENDARS = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"
            xmlns:cs="http://calendarserver.org/ns/" xmlns:oc="http://owncloud.org/ns">
  <d:prop>
    <d:displayname/>
    <d:resourcetype/>
    <d:current-user-privilege-set/>
    <c:supported-calendar-component-set/>
    <cs:source/>
    <oc:calendar-enabled/>
    <oc:owner-principal/>
  </d:prop>
</d:propfind>"""

_PROPFIND_PRINCIPAL = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><c:calendar-user-address-set/><d:displayname/></d:prop>
</d:propfind>"""


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def event_query(start: datetime, end: datetime) -> str:
    """VEVENTs overlapping [start, end), with recurrences expanded server-side.

    ``expand`` returns each occurrence as its own VEVENT, in UTC, carrying a
    RECURRENCE-ID -- so the provider never has to evaluate an RRULE.
    """
    s, e = _utc(start), _utc(end)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><d:getetag/><c:calendar-data><c:expand start="{s}" end="{e}"/></c:calendar-data></d:prop>
  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">
    <c:time-range start="{s}" end="{e}"/>
  </c:comp-filter></c:comp-filter></c:filter>
</c:calendar-query>"""


TODO_QUERY = """<?xml version="1.0" encoding="utf-8"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop><d:getetag/><c:calendar-data/></d:prop>
  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VTODO"/></c:comp-filter></c:filter>
</c:calendar-query>"""


class CalDAVError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Collection:
    href: str
    slug: str
    name: str
    is_calendar: bool
    subscription: bool
    components: tuple[str, ...]
    privileges: tuple[str, ...]
    enabled: bool
    owner: Optional[str]


@dataclass
class DavObject:
    href: str
    name: str  # the file name, the provider-native id
    etag: Optional[str]
    data: str


class CalDAVClient:
    def __init__(self, base_url: str, user: str, password: str,
                 transport: Optional[httpx.BaseTransport] = None,
                 timeout: float = 20.0) -> None:
        self.base = base_url.rstrip("/")
        self.user = user
        self.home = f"/remote.php/dav/calendars/{quote(user)}/"
        self.principal = f"/remote.php/dav/principals/users/{quote(user)}/"
        self._http = httpx.Client(
            auth=(user, password),
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "schedule-mcp", **WEBCAL_CACHING},
            follow_redirects=False,
        )

    # -- helpers -----------------------------------------------------------

    def url(self, href: str) -> str:
        return urljoin(self.base + "/", href.lstrip("/"))

    def collection_href(self, slug: str) -> str:
        return f"{self.home}{quote(slug)}/"

    def object_href(self, slug: str, name: str) -> str:
        return f"{self.collection_href(slug)}{quote(name)}"

    def _request(self, method: str, href: str, *, body: Optional[str] = None,
                 headers: Optional[dict] = None, ok: tuple[int, ...] = (200, 207)) -> httpx.Response:
        try:
            resp = self._http.request(method, self.url(href), content=body,
                                      headers=headers or {})
        except httpx.HTTPError as e:
            raise CalDAVError(f"Nextcloud unreachable at {self.base}: {e}") from e
        if resp.status_code in ok:
            return resp
        raise CalDAVError(_explain(resp.status_code, method), resp.status_code)

    # -- discovery ---------------------------------------------------------

    def collections(self) -> list[Collection]:
        resp = self._request("PROPFIND", self.home, body=_PROPFIND_CALENDARS,
                             headers={"Depth": "1", "Content-Type": "application/xml"})
        out = []
        for r in _responses(resp.text):
            href = r.findtext("d:href", default="", namespaces=NS)
            if href.rstrip("/") == self.home.rstrip("/"):
                continue
            prop = _ok_prop(r)
            if prop is None:
                continue
            rtype = prop.find("d:resourcetype", NS)
            is_cal = rtype is not None and rtype.find("c:calendar", NS) is not None
            subscribed = rtype is not None and rtype.find("cs:subscribed", NS) is not None
            has_source = prop.find("cs:source", NS) is not None and bool(
                "".join(prop.find("cs:source", NS).itertext()).strip())
            if not (is_cal or subscribed):
                continue  # inbox, outbox, trashbin
            comps = tuple(
                c.get("name", "") for c in prop.findall("c:supported-calendar-component-set/c:comp", NS)
            )
            privs = tuple(
                p[0].tag.split("}", 1)[-1]
                for p in prop.findall("d:current-user-privilege-set/d:privilege", NS)
                if len(p)
            )
            enabled_text = (prop.findtext("oc:calendar-enabled", default="", namespaces=NS) or "").strip()
            owner = prop.findtext("oc:owner-principal", default=None, namespaces=NS)
            slug = unquote(href.rstrip("/").rsplit("/", 1)[-1])
            # Under WEBCAL_CACHING, Nextcloud serves a subscription as a plain
            # calendar: no cs:subscribed, no cs:source. What still marks it is
            # having no owner principal and no write privilege (seen live
            # 2026-11-16). Owned and shared calendars always name an owner.
            cached_subscription = is_cal and not owner and not _WRITE_PRIVS.intersection(privs)
            out.append(Collection(
                href=href,
                slug=slug,
                name=prop.findtext("d:displayname", default="", namespaces=NS) or slug,
                is_calendar=is_cal,
                subscription=subscribed or has_source or cached_subscription,
                components=comps,
                privileges=privs,
                enabled=enabled_text not in ("0", "false"),
                owner=owner,
            ))
        return out

    def organizer_address(self) -> Optional[str]:
        """The account's own mailto: address, which ORGANIZER must match for iMIP."""
        resp = self._request("PROPFIND", self.principal, body=_PROPFIND_PRINCIPAL,
                             headers={"Depth": "0", "Content-Type": "application/xml"})
        for r in _responses(resp.text):
            prop = _ok_prop(r)
            if prop is None:
                continue
            for h in prop.findall("c:calendar-user-address-set/d:href", NS):
                value = (h.text or "").strip()
                if value.lower().startswith("mailto:"):
                    return value[7:]
        return None

    # -- objects -----------------------------------------------------------

    def report(self, slug: str, query: str) -> list[DavObject]:
        resp = self._request("REPORT", self.collection_href(slug), body=query,
                             headers={"Depth": "1", "Content-Type": "application/xml"})
        out = []
        for r in _responses(resp.text):
            href = r.findtext("d:href", default="", namespaces=NS)
            prop = _ok_prop(r)
            if prop is None:
                continue
            data = prop.findtext("c:calendar-data", default="", namespaces=NS)
            if not data:
                continue
            out.append(DavObject(
                href=href,
                name=unquote(href.rsplit("/", 1)[-1]),
                etag=prop.findtext("d:getetag", default=None, namespaces=NS),
                data=data,
            ))
        return out

    def get(self, slug: str, name: str) -> DavObject:
        href = self.object_href(slug, name)
        # Uncompressed on purpose: the etag read here goes back as If-Match. The live
        # server sends a gzipped response's etag as '"<hash>-gzip"', which never
        # matches, so every edit failed with 412 (2026-11-18).
        resp = self._request("GET", href, headers={"Accept-Encoding": "identity"}, ok=(200,))
        return DavObject(href=href, name=name, etag=resp.headers.get("ETag"), data=resp.text)

    def put(self, slug: str, name: str, ics: str, *, etag: Optional[str] = None,
            create: bool = False) -> Optional[str]:
        """Write one object. ``create`` refuses to overwrite; ``etag`` refuses a stale write."""
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        if create:
            headers["If-None-Match"] = "*"
        elif etag:
            headers["If-Match"] = etag
        resp = self._request("PUT", self.object_href(slug, name), body=ics,
                             headers=headers, ok=(200, 201, 204))
        return resp.headers.get("ETag")

    def delete(self, slug: str, name: str, etag: Optional[str] = None) -> None:
        headers = {"If-Match": etag} if etag else {}
        self._request("DELETE", self.object_href(slug, name), headers=headers,
                      ok=(200, 204))


def _responses(text: str) -> list[ET.Element]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise CalDAVError(f"Nextcloud sent a response that is not XML: {e}") from e
    return root.findall("d:response", NS)


def _ok_prop(response: ET.Element) -> Optional[ET.Element]:
    """The <prop> of the 200 propstat, if there is one."""
    for ps in response.findall("d:propstat", NS):
        status = ps.findtext("d:status", default="", namespaces=NS)
        if " 200 " in f" {status} " or status.endswith(" 200 OK"):
            return ps.find("d:prop", NS)
    return None


def _explain(status: int, method: str) -> str:
    if status == 401:
        return ("Nextcloud refused the login (401). Check NEXTCLOUD_USER and "
                "NEXTCLOUD_APP_PASSWORD; an app password revoked in Settings > "
                "Security fails exactly like this.")
    if status in (301, 302, 307, 308):
        return (f"Nextcloud redirected the {method} ({status}). NEXTCLOUD_URL is probably "
                "an old address that now redirects; use the current https:// URL.")
    if status == 403:
        return "Nextcloud: permission denied. That calendar is read-only to this account."
    if status == 404:
        return "Nextcloud: not found. The calendar slug or item id is wrong, or it was deleted."
    if status == 412:
        return ("Nextcloud: the item changed since it was read (412). Read it again and "
                "retry, so a newer edit is not overwritten.")
    if status == 415 or status == 400:
        return f"Nextcloud rejected the calendar data ({status})."
    return f"Nextcloud CalDAV {method} failed with HTTP {status}."
