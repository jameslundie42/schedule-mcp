"""Environment-driven settings, read at call time so tests can monkeypatch them.

Nothing here caches. ``LOCAL_TIMEZONE`` in particular is read on every call,
because the suite pins it per test and a cached zone would leak between tests.
"""

import os
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "America/Los_Angeles"


def local_tz() -> ZoneInfo:
    return ZoneInfo(os.environ.get("LOCAL_TIMEZONE", DEFAULT_TIMEZONE))


def env(name: str, default: Optional[str] = None) -> Optional[str]:
    """An environment value with surrounding whitespace removed; empty means unset."""
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def env_list(name: str, default: str = "") -> list[str]:
    raw = env(name, default) or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


def resolve_path(path_str: str) -> Path:
    return Path(path_str).expanduser().resolve()


def env_suffix(label: str) -> str:
    """The suffix an account label contributes to a per-account variable name.

    ``work`` -> ``WORK``; ``side-gig`` -> ``SIDE_GIG``.
    """
    return "".join(ch if ch.isalnum() else "_" for ch in label).upper()
