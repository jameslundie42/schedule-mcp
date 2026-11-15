"""Pin the project registry's two guards (D6): a closed vocabulary, and the slug rule."""

import pytest

from schedule_mcp.projects import RegistryError, load_registry, parse_registry


def test_slugs_load_with_their_fields():
    reg = parse_registry({"projects": {
        "example-project": {"display_name": "Example Project", "notes_category": "Clients/Example",
                    "task_list": "nextcloud/work"},
        "community-hub": {},
    }})

    assert sorted(reg.projects) == ["community-hub", "example-project"]
    assert reg.get("example-project").notes_folder == "Clients/Example"
    assert reg.get("community-hub").notes_folder == "community-hub"  # defaults to the slug
    assert reg.tag_for("community-hub") == "community-hub"


def test_a_leftover_trilium_note_id_says_what_replaced_it():
    with pytest.raises(RegistryError, match="no longer read.*notes_category"):
        parse_registry({"projects": {"example-project": {"trilium_note_id": "abc123"}}})


@pytest.mark.parametrize("category", ["/Website", "Website/", "a//b", "a/../b", "..", 7])
def test_a_notes_category_that_could_escape_or_mislead_is_refused(category):
    with pytest.raises(RegistryError, match="notes_category"):
        parse_registry({"projects": {"example-project": {"notes_category": category}}})


@pytest.mark.parametrize("slug", ["Website", "web_site", "web--site", "-web", "web-", "wéb"])
def test_a_malformed_slug_is_refused_at_load(slug):
    with pytest.raises(RegistryError, match="slug rule"):
        parse_registry({"projects": {slug: {}}})


def test_an_unknown_key_is_refused_rather_than_ignored():
    with pytest.raises(RegistryError, match="unknown keys"):
        parse_registry({"projects": {"example-project": {"write_calender": "x"}}})


def test_two_projects_cannot_share_a_tag():
    with pytest.raises(RegistryError, match="share the tag"):
        parse_registry({"projects": {"a": {"task_tag": "x"}, "b": {"task_tag": "x"}}})


def test_the_vocabulary_is_closed():
    reg = parse_registry({"projects": {"example-project": {}}})

    with pytest.raises(RegistryError, match="not a registered project"):
        reg.require("example-projct")


def test_tags_that_are_not_projects_stay_tags():
    reg = parse_registry({"projects": {"example-project": {}, "hub": {"task_tag": "community-hub"}}})

    assert reg.projects_in(["manual", "example-project", "community-hub"]) == ("example-project", "hub")


def test_a_missing_file_is_an_empty_registry(tmp_path):
    assert load_registry(tmp_path / "projects.toml").projects == {}


def test_the_committed_example_loads():
    from pathlib import Path

    example = Path(__file__).resolve().parent.parent / "projects.example.toml"
    reg = load_registry(example)

    assert "example-project" in reg.projects
