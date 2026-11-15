"""The project registry: the controlled vocabulary for the ``project`` dimension (D6).

Loaded from ``projects.toml`` (gitignored; ``projects.example.toml`` is the
committed schema). Two guards, neither a substitute for the other:

1. **The vocabulary is closed.** A write naming a project that is not listed
   is refused, so a typo fails loudly instead of quietly minting a project.
2. **The slug rule** ``^[a-z0-9]+(-[a-z0-9]+)*$`` is checked at load, which
   catches a malformed new slug but not a misspelling of an existing one.

Reads are lenient on purpose: a task carrying a tag that is not a project is
still a task, and the tag still shows -- it just is not counted as a project.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

from .config import env, resolve_path
from .domain import Project

SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
KNOWN_KEYS = {"display_name", "notes_category", "task_tag", "task_list",
              "write_calendar", "read_calendars"}
NOTES_CATEGORY = re.compile(r"^[^/\\]+(/[^/\\]+)*$")


class RegistryError(ValueError):
    pass


@dataclass
class Registry:
    projects: dict[str, Project] = field(default_factory=dict)
    source: Optional[Path] = None

    def get(self, slug: str) -> Optional[Project]:
        return self.projects.get(slug)

    def require(self, slug: str) -> Project:
        project = self.projects.get(slug)
        if project is None:
            known = ", ".join(sorted(self.projects)) or "(none registered)"
            raise RegistryError(
                f"{slug!r} is not a registered project. Known projects: {known}. "
                "Add it to projects.toml to make it one; the list is closed so a "
                "typo cannot create a project by accident.")
        return project

    def tags(self) -> dict[str, str]:
        """``tag -> slug`` for every project."""
        return {p.tag: p.slug for p in self.projects.values()}

    def projects_in(self, tags: Iterable[str]) -> tuple[str, ...]:
        by_tag = self.tags()
        return tuple(dict.fromkeys(by_tag[t] for t in tags if t in by_tag))

    def tag_for(self, slug: str) -> str:
        return self.require(slug).tag


def registry_path() -> Path:
    configured = env("PROJECTS_FILE")
    if configured:
        return resolve_path(configured)
    return Path(__file__).resolve().parent.parent / "projects.toml"


def load_registry(path: Optional[Path] = None) -> Registry:
    path = path or registry_path()
    if not path.exists():
        return Registry(source=None)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise RegistryError(f"{path} is not valid TOML: {e}") from e
    return parse_registry(data, path)


def parse_registry(data: dict, path: Optional[Path] = None) -> Registry:
    section = data.get("projects", {})
    if not isinstance(section, dict):
        raise RegistryError("projects.toml: [projects] must be a table of tables.")
    projects: dict[str, Project] = {}
    tags_seen: dict[str, str] = {}
    for slug, body in section.items():
        if not SLUG.match(slug):
            raise RegistryError(
                f"projects.toml: {slug!r} breaks the slug rule ^[a-z0-9]+(-[a-z0-9]+)*$ "
                "(lowercase, digits, hyphens between words).")
        body = body or {}
        if "trilium_note_id" in body:
            raise RegistryError(
                f"projects.toml: [{slug}] has trilium_note_id, which is no longer read: "
                "Trilium stopped being a source on 2026-11-15. Delete the line. Project "
                "notes now come from the Nextcloud Notes category named after the slug, or "
                "the one notes_category names.")
        unknown = set(body) - KNOWN_KEYS
        if unknown:
            raise RegistryError(
                f"projects.toml: [{slug}] has unknown keys {sorted(unknown)}. "
                f"Allowed: {sorted(KNOWN_KEYS)}.")
        reads = body.get("read_calendars") or []
        if not isinstance(reads, list):
            raise RegistryError(f"projects.toml: [{slug}] read_calendars must be a list.")
        category = body.get("notes_category") or None
        if category is not None and (
                not isinstance(category, str) or not NOTES_CATEGORY.match(category)
                or any(part.strip() in ("", ".", "..") for part in category.split("/"))):
            raise RegistryError(
                f"projects.toml: [{slug}] notes_category must be a folder path below "
                "NEXTCLOUD_NOTES_ROOT, like 'Website' or 'Clients/Acme', with no leading "
                "or trailing '/'.")
        project = Project(
            slug=slug,
            display_name=body.get("display_name"),
            notes_category=category,
            task_tag=body.get("task_tag") or None,
            task_list=body.get("task_list") or None,
            write_calendar=body.get("write_calendar") or None,
            read_calendars=tuple(reads),
        )
        if project.tag in tags_seen:
            raise RegistryError(
                f"projects.toml: [{slug}] and [{tags_seen[project.tag]}] share the tag "
                f"{project.tag!r}; a tag must name one project.")
        tags_seen[project.tag] = slug
        projects[slug] = project
    return Registry(projects=projects, source=path)
