"""Pin the Nextcloud Notes scoping boundary (D4 correction, architecture section 5, Phase 4).

One configured category and everything below it is readable; everything else
is an error, not an empty result. Hand-authored Notes API v1 payloads behind a
MockTransport.
"""

import base64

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
    def __init__(self, status=None):
        self.status = status
        self.requests = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Authorization"] == AUTH
        if self.status:
            return httpx.Response(self.status)
        path = request.url.path.removeprefix("/index.php/apps/notes/api/v1/")
        drop = set(filter(None, request.url.params.get("exclude", "").split(",")))
        shape = lambda n: {k: v for k, v in n.items() if k not in drop}  # noqa: E731
        if path == "notes":
            return httpx.Response(200, json=[shape(n) for n in NOTES])
        nid = int(path.split("/")[1])
        for n in NOTES:
            if n["id"] == nid:
                return httpx.Response(200, json=shape(n))
        return httpx.Response(404, json={"message": "Note not found"})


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
