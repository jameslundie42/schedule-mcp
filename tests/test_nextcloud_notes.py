"""Pin the Nextcloud Notes scoping boundary (D4 correction, architecture section 5, Phase 4).

One configured category and everything below it is readable and writable;
everything else is an error, not an empty result. Hand-authored Notes API v1
payloads behind a MockTransport.
"""

import base64
import copy
import json
import re

import httpx
import pytest

from schedule_mcp.providers.base import ProviderError
from schedule_mcp.providers.nextcloud_notes import NextcloudNotesProvider, ScopeError

# Notes/                    (the Notes app's folder)
#   Projects/               <- the configured root
#     Overview              id 1
#     Website/Plan          id 2
#     Website/Deploy/Steps  id 3
#   Projects-old/Stale      id 4   (shares a prefix, out of scope)
#   Private/Diary           id 5   (out of scope)
#   Loose note              id 6   (no category, out of scope)
NOTES = [
    {"id": 1, "title": "Overview", "category": "Projects", "modified": 1_700_000_100,
     "content": "All projects at a glance.", "favorite": True},
    {"id": 2, "title": "Plan", "category": "Projects/Website", "modified": 1_700_000_300,
     "content": "# Plan\nShip the deploy script, then test."},
    {"id": 3, "title": "Steps", "category": "Projects/Website/Deploy", "modified": 1_700_000_200,
     "content": "Use the runbook. " * 50},
    {"id": 4, "title": "Stale", "category": "Projects-old", "modified": 1_700_000_400,
     "content": "deploy plan from last year"},
    {"id": 5, "title": "Diary", "category": "Private", "modified": 1_700_000_500,
     "content": "SECRET deploy plan"},
    {"id": 6, "title": "Loose note", "category": "", "modified": 1_700_000_600,
     "content": "deploy plan"},
]
AUTH = "Basic " + base64.b64encode(b"owner:app-pass").decode()


class FakeNotesAPI:
    """The Notes API over an in-memory copy of NOTES, writes included.

    ``sanitize`` rewrites categories on write the way a server stripping
    characters might, to exercise the landed-outside-the-root check.
    """

    def __init__(self, status=None, sanitize=None):
        self.status = status
        self.sanitize = sanitize
        self.requests = []
        self.notes = {n["id"]: {**copy.deepcopy(n), "etag": f"e{n['id']}-0", "readonly": False}
                      for n in NOTES}
        self.notes[1]["readonly"] = True  # shared with the owner without edit rights
        self.next_id = 100

    def _bump(self, note):
        n, v = note["etag"].rsplit("-", 1)
        note["etag"] = f"{n}-{int(v) + 1}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Authorization"] == AUTH
        if self.status:
            return httpx.Response(self.status)
        path = request.url.path.removeprefix("/index.php/apps/notes/api/v1/")
        drop = set(filter(None, request.url.params.get("exclude", "").split(",")))
        shape = lambda n: {k: v for k, v in n.items() if k not in drop}  # noqa: E731
        if path == "notes":
            if request.method == "POST":
                body = json.loads(request.content)
                note = {"id": self.next_id, "etag": f"e{self.next_id}-0", "readonly": False,
                        "modified": 1_700_001_000, "favorite": False, "content": "", **body}
                if self.sanitize:
                    note["category"] = self.sanitize(note["category"])
                self.notes[self.next_id] = note
                self.next_id += 1
                return httpx.Response(200, json=note)
            return httpx.Response(200, json=[shape(n) for n in self.notes.values()])
        nid = int(path.split("/")[1])
        note = self.notes.get(nid)
        if note is None:
            return httpx.Response(404, json={"message": "Note not found"})
        if request.method == "GET":
            return httpx.Response(200, json=shape(note))
        if note["readonly"]:
            return httpx.Response(403)
        if request.method == "DELETE":
            del self.notes[nid]
            return httpx.Response(200)
        if request.method == "PUT":
            # As the Notes app does (Helper::getNoteWithETagCheck): If-Match is a list
            # of entity tags, compared with the note's bare etag wrapped in quotes.
            if_match = request.headers.get("If-Match")
            if if_match is not None and f'"{note["etag"]}"' not in re.split(r",\s*", if_match):
                return httpx.Response(412, json=note)
            note.update(json.loads(request.content))
            if self.sanitize:
                note["category"] = self.sanitize(note["category"])
            self._bump(note)
            return httpx.Response(200, json=note)
        return httpx.Response(405)


def provider(api=None, root="Projects"):
    api = api or FakeNotesAPI()
    return NextcloudNotesProvider("https://cloud.test", "owner", "app-pass", root,
                                  transport=httpx.MockTransport(api.handle)), api


def test_only_the_root_category_and_below_are_listed_newest_first():
    p, _ = provider()

    notes = p.notes_under("")

    assert [n.id for n in notes] == ["2", "3", "1"]
    assert [n.category for n in notes] == ["Website", "Website/Deploy", ""]


def test_a_sibling_category_sharing_the_prefix_is_out_of_scope():
    p, _ = provider()

    assert p.relative("Projects-old") is None
    assert p.relative("Projects/Website") == "Website"
    with pytest.raises(ScopeError, match="outside the notes category"):
        p.get_note("4")


@pytest.mark.parametrize("note_id", ["5", "6"])
def test_reading_outside_the_root_is_an_error_not_an_empty_result(note_id):
    p, _ = provider()

    with pytest.raises(ScopeError):
        p.get_note(note_id)


def test_a_project_folder_reads_itself_and_below_only():
    p, _ = provider()

    assert [n.id for n in p.notes_under("Website")] == ["2", "3"]
    assert [n.id for n in p.notes_under("Website/Deploy")] == ["3"]
    assert p.notes_under("Web") == []  # a prefix of a folder is not that folder


def test_listing_does_not_fetch_note_text():
    p, api = provider()

    p.notes_under("")

    assert api.requests[0].url.params["exclude"] == "content"


def test_get_note_returns_markdown_and_truncates():
    p, _ = provider()

    note = p.get_note("3", max_chars=100)

    assert note.truncated and len(note.content) == 100
    assert note.to_dict(content=True)["url"] == "https://cloud.test/index.php/apps/notes/note/3"
    assert note.modified.startswith("2023-11-14T")


def test_project_text_spends_one_budget_across_the_newest_notes():
    p, api = provider()

    notes = p.notes_with_content("Website", budget=50)

    assert [n.id for n in notes] == ["2", "3"]
    assert notes[0].content.startswith("# Plan") and notes[0].truncated is False
    assert len(notes[1].content) == 50 - len(notes[0].content) and notes[1].truncated
    fetched = [r.url.path for r in api.requests if r.url.path.endswith(("/2", "/3"))]
    assert len(fetched) == 2


def test_titles_only_when_the_budget_is_zero():
    p, api = provider()

    notes = p.notes_with_content("", budget=0)

    assert all(n.content is None for n in notes)
    assert len(api.requests) == 1  # the index only


def test_search_needs_every_word_and_never_returns_out_of_scope_notes():
    p, _ = provider()

    hits = p.search("deploy PLAN")

    # 4, 5 and 6 all say "deploy plan" and are out of scope. 2 has both words.
    # 3 has "deploy" (in its category) but not "plan", so one word is not enough.
    assert [n.id for n in hits] == ["2"]


def test_search_within_a_project_folder():
    p, _ = provider()

    assert [n.id for n in p.search("runbook", folder="Website")] == ["3"]
    assert p.search("glance", folder="Website") == []


def test_an_empty_root_is_refused_because_it_would_expose_every_note():
    with pytest.raises(ProviderError, match="every note"):
        provider(root=" / ")


def test_a_root_that_climbs_is_refused():
    with pytest.raises(ProviderError, match="not a notes category"):
        provider(root="Projects/../Private")


def test_a_non_numeric_id_is_refused_before_any_request():
    p, api = provider()

    with pytest.raises(ProviderError, match="not a Nextcloud Notes id"):
        p.get_note("../../files")
    assert api.requests == []


@pytest.mark.parametrize("status, message", [
    (401, "refused the app password"),
    (404, "Is the Notes app installed"),
    (302, "redirected"),
    (423, "locked"),
])
def test_errors_name_their_cause(status, message):
    p, _ = provider(FakeNotesAPI(status=status))

    with pytest.raises(ProviderError, match=message):
        p.notes_under("")


def test_the_index_is_cached_until_forgotten():
    p, api = provider()

    p.notes_under("")
    p.notes_under("Website")
    assert len(api.requests) == 1
    p.forget_cache()
    p.notes_under("")
    assert len(api.requests) == 2


# ---------------------------------------------------------------------------
# Through the hub and the tools: the registry decides each project's folder
# ---------------------------------------------------------------------------

def notes_hub():
    import json

    from schedule_mcp.hub import Hub, set_hub
    from schedule_mcp.projects import parse_registry
    from schedule_mcp.tools import register_all

    from .support import ToolRecorder, call_tool

    p, _ = provider()
    hub = Hub(notes=p, registry=parse_registry({"projects": {
        "website": {"notes_category": "Website"},
        "diary": {},
    }}))
    set_hub(hub)
    rec = ToolRecorder()
    register_all(rec)

    def tool(name, **kwargs):
        raw = call_tool(rec, name, **kwargs)
        return raw if raw.startswith("Error") else json.loads(raw)
    return hub, tool


def test_project_context_lists_the_project_folder_with_text():
    from schedule_mcp.hub import set_hub
    _, tool = notes_hub()
    try:
        out = tool("project_context", project="website", note_chars=1000)
    finally:
        set_hub(None)

    assert [n["id"] for n in out["notes"]] == ["2", "3"]
    assert out["notes"][0]["content"].startswith("# Plan")
    assert out["project"]["notes_category"] == "Website"


def test_a_project_without_a_folder_warns_instead_of_reaching_elsewhere():
    from schedule_mcp.hub import set_hub
    _, tool = notes_hub()
    try:
        out = tool("project_context", project="diary", note_chars=1000)
    finally:
        set_hub(None)

    assert out["notes"] == []
    assert any("No notes in category Projects/diary" in w for w in out["warnings"])


def test_notes_get_refuses_an_out_of_scope_id_through_the_tool():
    from schedule_mcp.hub import set_hub
    _, tool = notes_hub()
    try:
        out = tool("notes_get", note_id="5")
    finally:
        set_hub(None)

    assert isinstance(out, str) and "outside the notes category" in out and "SECRET" not in out


# ---------------------------------------------------------------------------
# Writes: the same fence, plus If-Match and a check on where a write landed
# ---------------------------------------------------------------------------

def methods(api):
    return [r.method for r in api.requests]


def test_create_lands_in_the_folder_below_the_root():
    p, api = provider()

    note = p.create_note("Standup", "- shipped", folder="Website/Meetings")

    assert note.category == "Website/Meetings"
    assert api.notes[note_id := int(note.id)]["category"] == "Projects/Website/Meetings"
    assert note_id in {int(n.id) for n in p.notes_under("Website")}  # the index was refreshed


def test_create_with_no_folder_goes_in_the_root_not_outside_it():
    p, api = provider()

    note = p.create_note("Loose", "x")

    assert api.notes[int(note.id)]["category"] == "Projects"


@pytest.mark.parametrize("folder", ["../Private", "Website/../../Private", ".."])
def test_create_cannot_climb_out_of_the_root(folder):
    p, api = provider()

    with pytest.raises(ProviderError, match="not a notes category"):
        p.create_note("Escape", "x", folder=folder)
    assert "POST" not in methods(api)


def test_a_write_the_server_rewrote_out_of_the_root_is_reported():
    p, _ = provider(FakeNotesAPI(sanitize=lambda c: c.replace("Projects/", "Projects-")))

    with pytest.raises(ProviderError, match="landed in category 'Projects-Website'"):
        p.create_note("Odd", "x", folder="Website")


def test_append_adds_a_line_and_sends_the_etag_it_read():
    p, api = provider()

    note = p.update_note("2", append="- tested")

    assert api.notes[2]["content"] == "# Plan\nShip the deploy script, then test.\n- tested"
    put = [r for r in api.requests if r.method == "PUT"][0]
    assert put.headers["If-Match"] == '"e2-0"'  # quoted: a bare etag 412s on the live app (2026-11-16)
    assert note.content.endswith("- tested")


def test_an_edit_that_raced_another_change_is_refused_not_applied():
    api = FakeNotesAPI()
    original = api.handle

    def racing(request):
        response = original(request)
        if request.method == "GET" and request.url.path.endswith("/2"):
            api._bump(api.notes[2])  # someone saves the note right after we read it
        return response

    p = NextcloudNotesProvider("https://cloud.test", "owner", "app-pass", "Projects",
                               transport=httpx.MockTransport(racing))

    with pytest.raises(ProviderError, match="changed since it was read"):
        p.update_note("2", content="overwrite")
    assert api.notes[2]["content"].startswith("# Plan")


def test_a_move_stays_inside_the_root():
    p, api = provider()

    note = p.update_note("3", folder="Archive")

    assert api.notes[3]["category"] == "Projects/Archive" and note.category == "Archive"
    with pytest.raises(ProviderError, match="not a notes category"):
        p.update_note("3", folder="../Private")


@pytest.mark.parametrize("call", [
    lambda p: p.update_note("5", content="pwned"),
    lambda p: p.update_note("6", title="pwned"),
    lambda p: p.delete_note("5"),
    lambda p: p.delete_note("4"),
])
def test_out_of_scope_notes_cannot_be_changed_or_deleted(call):
    p, api = provider()

    with pytest.raises(ScopeError):
        call(p)
    assert set(methods(api)) == {"GET"}
    assert api.notes[5]["content"] == "SECRET deploy plan" and 4 in api.notes


@pytest.mark.parametrize("call", [lambda p: p.update_note("1", content="x"), lambda p: p.delete_note("1")])
def test_a_read_only_shared_note_is_refused_before_writing(call):
    p, api = provider()

    with pytest.raises(ProviderError, match="read-only"):
        call(p)
    assert set(methods(api)) == {"GET"}


def test_delete_removes_an_in_scope_note_and_says_what_it_was():
    p, api = provider()

    gone = p.delete_note("3")

    assert gone.title == "Steps" and gone.category == "Website/Deploy"
    assert 3 not in api.notes
    assert "3" not in {n.id for n in p.notes_under("")}


def test_content_and_append_together_are_refused():
    p, _ = provider()

    with pytest.raises(ProviderError, match="not both"):
        p.update_note("2", content="a", append="b")


def test_notes_create_through_the_tool_uses_the_project_folder():
    from schedule_mcp.hub import set_hub
    hub, tool = notes_hub()
    try:
        out = tool("notes_create", title="Kickoff", content="Agenda", project="website",
                   category="Meetings")
    finally:
        set_hub(None)

    assert out["created"]["category"] == "Website/Meetings"
    assert hub.notes.notes_under("Website/Meetings")[0].title == "Kickoff"


def test_notes_update_through_the_tool_rejects_conflicting_text_changes():
    from schedule_mcp.hub import set_hub
    _, tool = notes_hub()
    try:
        with pytest.raises(ValueError, match="not both"):
            tool("notes_update", note_id="2", content="a", append="b")
        with pytest.raises(ValueError, match="Nothing to change"):
            tool("notes_update", note_id="2")
    finally:
        set_hub(None)


def test_notes_delete_through_the_tool_refuses_out_of_scope():
    from schedule_mcp.hub import set_hub
    _, tool = notes_hub()
    try:
        out = tool("notes_delete", note_id="5")
    finally:
        set_hub(None)

    assert isinstance(out, str) and "outside the notes category" in out
