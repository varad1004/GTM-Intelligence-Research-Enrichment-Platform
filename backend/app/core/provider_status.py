"""Process-local, secret-free provider initialization and connectivity status."""

from __future__ import annotations

from threading import Lock
from typing import TypedDict


class ProviderState(TypedDict):
    configured: bool
    initialized: bool
    tested: bool
    last_test_succeeded: bool | None
    last_error_category: str | None


_lock = Lock()
_states: dict[str, ProviderState] = {
    "gemini": {
        "configured": False,
        "initialized": False,
        "tested": False,
        "last_test_succeeded": None,
        "last_error_category": None,
    },
    "tavily": {
        "configured": False,
        "initialized": False,
        "tested": False,
        "last_test_succeeded": None,
        "last_error_category": None,
    },
}


def mark_initialized(provider: str, *, configured: bool) -> None:
    """Record construction/initialization without claiming network connectivity."""
    with _lock:
        state = _states[provider]
        state["configured"] = configured
        state["initialized"] = configured
        if not configured:
            state["tested"] = False
            state["last_test_succeeded"] = None
            state["last_error_category"] = None


def mark_test_result(provider: str, *, succeeded: bool, error_category: str | None = None) -> None:
    """Record a provider request outcome without storing response bodies or credentials."""
    with _lock:
        state = _states[provider]
        state["tested"] = True
        state["last_test_succeeded"] = succeeded
        state["last_error_category"] = None if succeeded else error_category


def get_provider_state(provider: str) -> ProviderState:
    """Return a defensive copy of the current process-local provider state."""
    with _lock:
        return dict(_states[provider])
