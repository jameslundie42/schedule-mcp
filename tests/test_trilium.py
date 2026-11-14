"""Pin the Trilium scoping boundary (architecture section 5, Phase 4).

One configured root and its descendants are readable; everything else is an
error, not an empty result. Hand-authored ETAPI payloads behind a MockTransport.
"""

import httpx
import pytest

from schedule_mcp.providers.trilium import ScopeError, TriliumProvider, html_to_text

# root -- Home -- Projects (the configured root, "proj")
#                   |-- Website ("web")
#                   |     `-- Deploy notes ("dep")
#                   `-- Cloned ("clone", also under "private")
#       `-- Private ("private") -- Diary ("diary")
NOTES = {
    "proj": {"title": "Projects", "parentNoteIds": ["home"], "childNoteIds": ["web", "clone"]},
    "home": {"title": "Home", "parentNoteIds": ["root"], "childNoteIds": ["proj"]},
    "root": {"title": "root", "parentNoteIds": ["none"], "childNoteIds": ["home", "private"]},
    "web": {"title": "Website", "parentNoteIds": ["proj"], "childNoteIds": ["dep"],
            "attributes": [{"type": "label", "name": "status", "value": "active"},
                           {"type": "label", "name": "_hidden", "value": ""}]},
    "dep": {"title": "Deploy notes", "parentNoteIds": ["web"], "childNoteIds": []},
    "private": {"title": "Private", "parentNoteIds": ["root"], "childNoteIds": ["diary", "clone"]},
    "diary": {"title": "Diary", "parentNoteIds": ["private"], "childNoteIds": []},
    "clone": {"title": "Cloned", "parentNoteIds": ["private", "proj"], "childNoteIds": []},
    "locked": {"title": "Locked", "parentNoteIds": ["proj"], "childNoteIds": [], "isProtected": True},
}
CONTENT = {
    "web": "<h2>Plan</h2><p>Ship &amp; test.</p><ul><li>one</li><li>two</li></ul>",
    "dep": "<p>Use the runbook.</p>",
    "diary": "<p>SECRET</p>",
}


class FakeETAPI:
    def __init__(self, search_results=None):
        self.search_results = search_results or []
        self.requests = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Authorization"] == "etapi-token"
        path = request.url.path.removeprefix("/etapi/")
        if path == "notes":
            return httpx.Response(200, json={"results": [
                {"noteId": n, "type": "text", **NOTES[n]} for n in self.search_results]})
        parts = path.split("/")
        nid = parts[1]
        if nid not in NOTES:
            return httpx.Response(404, json={"code": "NOTE_NOT_FOUND"})
        if len(parts) == 3 and parts[2] == "content":
            return httpx.Response(200, text=CONTENT.get(nid, ""))
        return httpx.Response(200, json={"noteId": nid, "type": "text", **NOTES[nid]})


def provider(api=None):
    api = api or FakeETAPI()
    return TriliumProvider("http://trilium.test:8080", "etapi-token", "proj",
                           public_url="http://notes.example.lan:8088",
                           transport=httpx.MockTransport(api.handle)), api


def test_a_note_under_the_root_is_readable_as_text():
    p, _ = provider()

    note = p.get_note("web")

    assert note.content == "## Plan\nShip & test.\n\n- one\n- two"
    assert note.labels == {"status": "active"}
    assert note.url == "http://notes.example.lan:8088/#root/web"


def test_a_grandchild_is_in_scope_and_carries_its_path():
    p, _ = provider()

    note = p.get_note("dep")

    assert note.content == "Use the runbook."
    assert note.path == ("Website", "Deploy notes")


def test_a_note_outside_the_root_is_an_error_not_an_empty_result():
    p, api = provider()

    with pytest.raises(ScopeError, match="outside the Trilium subtree"):
        p.get_note("diary")
    assert not any(r.url.path.endswith("/diary/content") for r in api.requests)


def test_the_parent_of_the_root_is_out_of_scope_too():
    p, _ = provider()

    with pytest.raises(ScopeError):
        p.get_note("home")


def test_a_note_cloned_into_the_subtree_is_reachable_through_the_clone():
    p, _ = provider()

    assert p.in_scope("clone") is True


def test_search_drops_anything_the_server_returns_from_outside_the_root():
    """``ancestorNoteId`` is the server's filter; the boundary is ours to hold."""
    p, api = provider(FakeETAPI(search_results=["web", "diary", "dep"]))

    titles = [n.title for n in p.search("plan")]

    assert titles == ["Website", "Deploy notes"]
    assert api.requests[0].url.params["ancestorNoteId"] == "proj"


def test_search_within_a_note_outside_the_root_is_refused():
    p, _ = provider()

    with pytest.raises(ScopeError):
        p.search("x", within="private")


def test_a_protected_note_is_reported_as_protected_not_read():
    p, api = provider()

    note = p.get_note("locked")

    assert "protected" in note.content
    assert not any(r.url.path.endswith("/locked/content") for r in api.requests)


def test_children_of_an_in_scope_note_are_listed():
    p, _ = provider()

    assert [c.title for c in p.children("proj")] == ["Website", "Cloned"]


def test_a_note_id_that_is_not_an_id_is_refused_without_a_request():
    p, api = provider()

    with pytest.raises(Exception, match="not a Trilium note id"):
        p.get_note("../../etapi/app-info")
    assert api.requests == []


def test_html_to_text_keeps_structure_and_checkboxes():
    html = ('<h1>Title</h1><p>Line&nbsp;one</p><ul class="todo-list"><li><label><input type="checkbox" '
            'checked="checked">done</label></li><li><input type="checkbox">open</li></ul>'
            '<script>alert(1)</script>')

    assert html_to_text(html) == "# Title\nLine one\n\n- [x] done\n- [ ] open"
