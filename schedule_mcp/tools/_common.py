"""Shared plumbing for tool bodies: thread offload, JSON output, error text."""

from __future__ import annotations

import json
from typing import Callable

import anyio

from ..hub import Hub, HubError, get_hub
from ..projects import RegistryError
from ..providers.base import ProviderError

KNOWN_ERRORS = (HubError, ProviderError, RegistryError, ValueError)


async def run(fn: Callable[[Hub], object], label: str) -> str:
    """Call ``fn(hub)`` off the event loop and return its result as JSON.

    Backends are synchronous HTTP; under the hosted (streamable HTTP) server a
    blocking call on the loop would stall every other request. A known failure
    becomes ``Error ...: <message>`` text written for whoever reads it.
    """
    def call():
        return fn(get_hub())

    try:
        result = await anyio.to_thread.run_sync(call)
    except KNOWN_ERRORS as e:
        return f"Error {label}: {e}"
    except Exception as e:  # noqa: BLE001 -- the last line of defence for a tool call
        return f"Error {label}: {type(e).__name__}: {e}"
    return json.dumps(result, indent=2, ensure_ascii=False, default=str)


def with_warnings(payload: dict, warnings: list[str]) -> dict:
    if warnings:
        payload["warnings"] = list(dict.fromkeys(warnings))
    return payload
