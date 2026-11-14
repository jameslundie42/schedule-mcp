"""TriliumNext over ETAPI: read-only project context (D4, Phase 4).

**Scoping boundary.** The provider reads one configured root note and its
descendants, and nothing else. It is enforced here, on every read, as a hard
check -- not as a search filter a caller could widen -- and a request outside
the subtree is an error rather than an empty result, so a scoping mistake is
loud (architecture section 5, Phase 4).

Membership is decided by walking ``parentNoteIds`` upward. A note cloned into
the subtree is in scope through that clone, which matches what the Trilium UI
shows under the root. Protected notes are never decrypted: ETAPI cannot, and
they are reported as protected rather than as empty.

Writes do not exist. Trilium holds context, the hub only queries it (D4).
"""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from typing import Optional

import httpx

from ..domain import Note
from .base import ProviderError

MAX_ANCESTRY_DEPTH = 40
NOTE_ID = re.compile(r"^[A-Za-z0-9_]{1,64}$")


class ScopeError(ProviderError):
    """A note outside the configured Trilium subtree."""


class TriliumProvider:
    source = "trilium"

    def __init__(self, base_url: str, token: str, root_note_id: str,
                 public_url: Optional[str] = None,
                 transport: Optional[httpx.BaseTransport] = None,
                 timeout: float = 20.0) -> None:
        if not NOTE_ID.match(root_note_id or ""):
            raise ProviderError("TRILIUM_ROOT_NOTE_ID is not a Trilium note id.")
        self.base = base_url.rstrip("/")
        self.public = (public_url or base_url).rstrip("/")
        self.root = root_note_id
        self._http = httpx.Client(
            base_url=self.base + "/etapi/",
            headers={"Authorization": token, "User-Agent": "schedule-mcp"},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )
        self._meta: dict[str, dict] = {}
        self._in_scope: dict[str, bool] = {root_note_id: True}

    # -- transport ---------------------------------------------------------

    def _get(self, path: str, params: Optional[dict] = None) -> httpx.Response:
        try:
            resp = self._http.get(path, params=params)
        except httpx.HTTPError as e:
            raise ProviderError(
                f"Trilium unreachable at {self.base}: {e}. It is private; the server "
                "must be on a network that reaches it.") from e
        if resp.status_code == 401:
            raise ProviderError("Trilium refused the ETAPI token (401). Check TRILIUM_ETAPI_TOKEN.")
        if resp.status_code == 404:
            raise ProviderError("Trilium: no such note.")
        if resp.status_code >= 400:
            raise ProviderError(f"Trilium ETAPI error {resp.status_code}.")
        return resp

    def _note_meta(self, note_id: str) -> dict:
        if note_id not in self._meta:
            if not NOTE_ID.match(note_id):
                raise ProviderError(f"{note_id!r} is not a Trilium note id.")
            self._meta[note_id] = self._get(f"notes/{note_id}").json()
        return self._meta[note_id]

    # -- scope -------------------------------------------------------------

    def in_scope(self, note_id: str) -> bool:
        """Whether ``note_id`` is the root or has the root among its ancestors."""
        if not NOTE_ID.match(note_id or ""):
            raise ProviderError(f"{note_id!r} is not a Trilium note id.")
        if note_id in self._in_scope:
            return self._in_scope[note_id]
        seen: set[str] = set()
        frontier = [note_id]
        depth = 0
        found = False
        while frontier and depth < MAX_ANCESTRY_DEPTH and not found:
            nxt: list[str] = []
            for nid in frontier:
                if nid in seen:
                    continue
                seen.add(nid)
                if self._in_scope.get(nid):
                    found = True
                    break
                if nid == "root" or nid == "none":
                    continue
                try:
                    parents = self._note_meta(nid).get("parentNoteIds") or []
                except ProviderError:
                    parents = []
                nxt.extend(parents)
            frontier = nxt
            depth += 1
        # Cache only the answer for the note asked about; caching every
        # ancestor as out-of-scope would be wrong for ones reachable another way.
        self._in_scope[note_id] = found
        return found

    def require_scope(self, note_id: str) -> None:
        if not self.in_scope(note_id):
            raise ScopeError(
                f"Note {note_id} is outside the Trilium subtree this server may read. "
                "That boundary is deliberate (TRILIUM_ROOT_NOTE_ID); move or clone the "
                "note under it if it should be reachable.")

    # -- reads -------------------------------------------------------------

    def get_note(self, note_id: str, max_chars: int = 20000) -> Note:
        self.require_scope(note_id)
        meta = self._note_meta(note_id)
        note = self._to_note(meta)
        if meta.get("isProtected"):
            note.content = "(protected note: content is encrypted and not readable through ETAPI)"
            return note
        if meta.get("type") in ("text", "code", "mermaid", "book", "relationMap", "canvas", None):
            raw = self._get(f"notes/{note_id}/content").text
            text = html_to_text(raw) if meta.get("type", "text") == "text" else raw
            if len(text) > max_chars:
                note.content, note.truncated = text[:max_chars], True
            else:
                note.content = text
        else:
            note.content = f"({meta.get('type')} note: no text content)"
        return note

    def children(self, note_id: str) -> list[Note]:
        self.require_scope(note_id)
        out = []
        for cid in self._note_meta(note_id).get("childNoteIds") or []:
            try:
                meta = self._note_meta(cid)
            except ProviderError:
                continue
            self._in_scope[cid] = True  # a child of an in-scope note is in scope
            out.append(self._to_note(meta))
        return out

    def search(self, query: str, within: Optional[str] = None, limit: int = 20) -> list[Note]:
        """Full-text search, bounded to the root subtree (or a note inside it)."""
        ancestor = within or self.root
        self.require_scope(ancestor)
        resp = self._get("notes", params={
            "search": query,
            "ancestorNoteId": ancestor,
            "limit": max(1, min(limit, 100)),
            "orderBy": "dateModified",
            "orderDirection": "desc",
        })
        out = []
        for meta in resp.json().get("results", []):
            nid = meta.get("noteId")
            if not nid:
                continue
            self._meta.setdefault(nid, meta)
            # Trust, but verify: ancestorNoteId is a server-side filter, and the
            # boundary is ours to hold.
            if not self.in_scope(nid):
                continue
            out.append(self._to_note(meta))
        return out

    # -- shaping -----------------------------------------------------------

    def _to_note(self, meta: dict) -> Note:
        nid = meta.get("noteId", "")
        labels = {
            a.get("name"): a.get("value") or True
            for a in meta.get("attributes") or []
            if a.get("type") == "label" and not str(a.get("name", "")).startswith("_")
        }
        return Note(
            id=nid,
            title=meta.get("title") or "(untitled)",
            type=meta.get("type") or "text",
            mime=meta.get("mime"),
            modified=meta.get("utcDateModified") or meta.get("dateModified"),
            parent_ids=tuple(meta.get("parentNoteIds") or ()),
            child_ids=tuple(meta.get("childNoteIds") or ()),
            labels=labels,
            path=self._path(nid),
            url=f"{self.public}/#root/{nid}",
        )

    def _path(self, note_id: str) -> tuple[str, ...]:
        """Titles from just under the root down to ``note_id``, via cached metadata only."""
        titles: list[str] = []
        current = note_id
        for _ in range(MAX_ANCESTRY_DEPTH):
            if current == self.root:
                return tuple(reversed(titles))
            meta = self._meta.get(current)
            if meta is None:
                return ()
            titles.append(meta.get("title") or "")
            parents = [p for p in meta.get("parentNoteIds") or [] if self._in_scope.get(p) or p == self.root]
            if not parents:
                parents = meta.get("parentNoteIds") or []
            if not parents:
                return ()
            current = parents[0]
        return ()


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
             "blockquote", "pre", "table", "ul", "ol", "hr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "input" and dict(attrs).get("type") == "checkbox":
            self.parts.append("[x] " if "checked" in dict(attrs) else "[ ] ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("p", "div", "table", "ul", "ol", "pre", "blockquote"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    """Trilium text notes are HTML; a model reads them better as plain text."""
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
        text = "".join(parser.parts)
    except Exception:  # malformed HTML should degrade, not fail the read
        text = re.sub(r"<[^>]+>", " ", unescape(html))
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
