"""Nextcloud Notes over its REST API (v1): read-only project context (D4, Phase 4).

Replaced the Trilium provider on 2026-11-15 (D4 correction). The operator's
private notes app is no longer a source at all; whatever should reach this
server is put into Nextcloud Notes, by hand or by a sync the operator runs.

**Scoping boundary.** Notes live in folders the Notes app calls *categories*,
with ``/`` between sub-categories. The provider reads one configured category
and everything below it, and nothing else. It is enforced here, on every read,
as a hard check -- the API has no server-side scope to lean on -- and a request
outside it is an error rather than an empty result, so a scoping mistake is
loud. ``Projects`` is in scope for root ``Projects``; ``Projects-old`` is not.

The credential is the same Nextcloud app password the CalDAV provider uses,
so this adds no new secret. That password can read every note, which is why
the fence lives in code.

Writes do not exist. The hub queries notes; it never becomes a note store.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Optional

import httpx

from ..domain import Note
from .base import ProviderError

NOTE_ID = re.compile(r"^[0-9]{1,19}$")
MAX_CONTENT_FETCHES = 10


class ScopeError(ProviderError):
    """A note outside the configured notes category."""


def clean_category(value: str) -> str:
    """``a/b`` from `` /a//b/ ``; refuses ``..`` so a path cannot climb out."""
    parts = [p.strip() for p in (value or "").replace("\\", "/").split("/")]
    parts = [p for p in parts if p]
    if any(p in (".", "..") for p in parts):
        raise ProviderError(f"{value!r} is not a notes category.")
    return "/".join(parts)


class NextcloudNotesProvider:
    source = "nextcloud-notes"

    def __init__(self, base_url: str, user: str, app_password: str, root_category: str,
                 transport: Optional[httpx.BaseTransport] = None,
                 timeout: float = 20.0) -> None:
        self.root = clean_category(root_category)
        if not self.root:
            raise ProviderError(
                "NEXTCLOUD_NOTES_ROOT must name a notes category (a folder in the Notes "
                "app). An empty root would expose every note, so it is refused.")
        self.base = base_url.rstrip("/")
        self._http = httpx.Client(
            base_url=self.base + "/index.php/apps/notes/api/v1/",
            auth=(user, app_password),
            headers={"User-Agent": "schedule-mcp", "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )
        self._index: Optional[list[dict]] = None

    def forget_cache(self) -> None:
        self._index = None

    # -- transport ---------------------------------------------------------

    def _get(self, path: str, params: Optional[dict] = None, *, missing: str) -> httpx.Response:
        try:
            resp = self._http.get(path, params=params)
        except httpx.HTTPError as e:
            raise ProviderError(f"Nextcloud Notes unreachable at {self.base}: {e}.") from e
        if resp.is_redirect:
            raise ProviderError(
                "Nextcloud Notes redirected the request. NEXTCLOUD_URL must be the "
                "server's current https:// address.")
        if resp.status_code == 401:
            raise ProviderError(
                "Nextcloud refused the app password for Notes (401). Check NEXTCLOUD_USER "
                "and NEXTCLOUD_APP_PASSWORD.")
        if resp.status_code == 404:
            raise ProviderError(missing)
        if resp.status_code == 423:
            raise ProviderError("Nextcloud Notes: the note's file is locked; try again shortly.")
        if resp.status_code >= 400:
            raise ProviderError(f"Nextcloud Notes API error {resp.status_code}.")
        return resp

    def _list(self, *, content: bool) -> list[dict]:
        params = None if content else {"exclude": "content"}
        resp = self._get("notes", params, missing=(
            "Nextcloud Notes API not found (404). Is the Notes app installed and "
            "enabled for this user?"))
        data = resp.json()
        if not isinstance(data, list):
            raise ProviderError("Nextcloud Notes returned something other than a note list.")
        return data

    def _metadata(self) -> list[dict]:
        if self._index is None:
            self._index = self._list(content=False)
        return self._index

    # -- scope -------------------------------------------------------------

    def relative(self, category: str) -> Optional[str]:
        """The category below the root (``""`` for the root itself), or None if outside."""
        cat = "/".join(p for p in (category or "").split("/") if p)
        if cat == self.root:
            return ""
        if cat.startswith(self.root + "/"):
            return cat[len(self.root) + 1:]
        return None

    @staticmethod
    def _within(rel: str, folder: str) -> bool:
        return not folder or rel == folder or rel.startswith(folder + "/")

    # -- reads -------------------------------------------------------------

    def notes_under(self, folder: str = "") -> list[Note]:
        """Notes in ``folder`` (relative to the root) and below, newest first. No content."""
        folder = clean_category(folder)
        out = []
        for meta in self._metadata():
            rel = self.relative(meta.get("category", ""))
            if rel is None or not self._within(rel, folder):
                continue
            out.append(self._to_note(meta, rel))
        return sorted(out, key=lambda n: n.modified or "", reverse=True)

    def get_note(self, note_id: str, max_chars: int = 20000) -> Note:
        note_id = str(note_id).strip()
        if not NOTE_ID.match(note_id):
            raise ProviderError(f"{note_id!r} is not a Nextcloud Notes id (a number).")
        meta = self._get(f"notes/{note_id}", missing="Nextcloud Notes: no such note.").json()
        rel = self.relative(meta.get("category", ""))
        if rel is None:
            # Deliberately says nothing about the note beyond that it is out of reach.
            raise ScopeError(
                f"Note {note_id} is outside the notes category this server may read. That "
                "boundary is deliberate (NEXTCLOUD_NOTES_ROOT); move the note into it if it "
                "should be reachable.")
        note = self._to_note(meta, rel)
        text = meta.get("content") or ""
        if len(text) > max_chars:
            note.content, note.truncated = text[:max_chars], True
        else:
            note.content = text
        return note

    def notes_with_content(self, folder: str, budget: int) -> list[Note]:
        """Newest notes in ``folder`` with their text, ``budget`` characters in all.

        Fetched one by one (at most ``MAX_CONTENT_FETCHES``), so only in-scope
        note text crosses the wire. Notes past the budget come back as titles.
        """
        out = []
        fetched = 0
        for note in self.notes_under(folder):
            if budget > 0 and fetched < MAX_CONTENT_FETCHES:
                full = self.get_note(note.id, max_chars=budget)
                budget -= len(full.content or "")
                fetched += 1
                out.append(full)
            else:
                out.append(note)
        return out

    def search(self, query: str, folder: str = "", limit: int = 20) -> list[Note]:
        """Notes in scope whose title, category or text contain every word of ``query``.

        The Notes API has no search, so this lists notes with content and
        filters here; out-of-scope notes are dropped before they are looked at.
        """
        folder = clean_category(folder)
        words = [w for w in query.lower().split() if w]
        if not words:
            return []
        hits = []
        for meta in self._list(content=True):
            rel = self.relative(meta.get("category", ""))
            if rel is None or not self._within(rel, folder):
                continue
            haystack = " ".join((meta.get("title") or "", rel, meta.get("content") or "")).lower()
            if all(w in haystack for w in words):
                hits.append(self._to_note(meta, rel))
        hits.sort(key=lambda n: n.modified or "", reverse=True)
        return hits[: max(1, min(limit, 100))]

    # -- shaping -----------------------------------------------------------

    def _to_note(self, meta: dict, rel: str) -> Note:
        nid = str(meta.get("id", ""))
        modified = meta.get("modified")
        iso = (datetime.fromtimestamp(modified, timezone.utc).isoformat()
               if isinstance(modified, (int, float)) else None)
        return Note(
            id=nid,
            title=meta.get("title") or "(untitled)",
            category=rel,
            modified=iso,
            favorite=bool(meta.get("favorite")),
            url=f"{self.base}/index.php/apps/notes/note/{nid}",
        )
