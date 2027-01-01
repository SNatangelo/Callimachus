# core/gui/cli_presence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a local CLI is installed, as one fact every model list reads.

Only a definite not-installed answer counts. The fact stays on the window in
``_local_cli_status``; configured values in the settings are never touched.
"""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Any


def _route(backend: Any) -> str:
    return import_module("core.gui.desktop")._local_cli_route(backend)


def cli_missing(window: Any, backend: Any) -> bool:
    """True when ``backend`` is a local CLI last reported as not installed."""
    route = _route(backend)
    statuses = getattr(window, "_local_cli_status", None) or {}
    return bool(route) and (statuses.get(route) or {}).get("installed") is False


def reports_missing(result: Mapping[str, Any]) -> bool:
    """An error or timeout without an ``installed`` answer is not "missing"."""
    state = result.get("state")
    return state == "missing" or (
        # "unsupported" refuses an action; it does not look for the program.
        result.get("installed") is False
        and state not in {"unsupported", "network_error", "cancelled"}
    )


def _forget_remembered(window: Any, provider: str, *, missing: bool) -> None:
    # A later redraw of the chooser must not replay an older, contrary answer.
    chooser = getattr(window, "_atlante_jury_chooser", None)
    queue = getattr(chooser, "_cli_status_queue", None)
    if queue is not None:
        queue.forget_contrary(provider, missing=missing)


def _refresh_views(window: Any, provider: str) -> None:
    for name in ("_refresh_provider_model_editors", "_update_provider_check_controls"):
        refresh = getattr(window, name, None)
        if callable(refresh):
            refresh(provider)


def _provider_states(window: Any) -> dict:
    states = getattr(window, "_provider_check_state", None)
    if not isinstance(states, dict):
        states = window._provider_check_state = {}
    return states


def note_cli_missing(window: Any, backend: Any, text: Mapping[str, str]) -> bool:
    """Drop the missing CLI's inventory; return whether anything changed.

    Ticked models and configured values are left alone. A CLI without an
    inspection keeps its inventory, hidden: nothing would load it again.
    """
    from .jury.catalog import _CLI_PROVIDERS

    route = _route(backend)
    if not route:
        return False
    provider = "antigravity" if route == "antigravity_cli" else route
    inspected = provider in _CLI_PROVIDERS
    statuses = getattr(window, "_local_cli_status", None)
    if not isinstance(statuses, dict):
        statuses = window._local_cli_status = {}
    _forget_remembered(window, provider, missing=True)
    previous = statuses.get(route) or {}
    changed = previous.get("installed") is not False
    statuses[route] = {
        **previous, "installed": False,
        "deselected": previous.get("deselected") is True,
    }
    catalogs = getattr(window, "_llm_catalogs", None) or {}
    for key in [key for key in catalogs if inspected and _route(key) == route]:
        catalogs.pop(key)
        changed = True
    states = _provider_states(window)
    state = states.get(provider) or {}
    if state.get("status") == "error" and state.get("installed") is False:
        # Newer than a startup check still running: that check may not undo it.
        state.pop("before_preflight", None)
    elif state.get("status") != "checking":
        states[provider] = {
            "status": "error", "source": "cli_inspect", "installed": False,
            "message": text[
                "cli_setup_missing" if inspected else "llm_discovery_not_installed"
            ],
            "hidden": None if inspected or state.get("status") != "success" else state,
        }
        changed = True
    if changed:
        _refresh_views(window, provider)
    return changed


def note_cli_found(window: Any, backend: Any) -> bool:
    """Lift an earlier "missing" answer; return whether there was one."""
    if not cli_missing(window, backend):
        return False
    route = _route(backend)
    provider = "antigravity" if route == "antigravity_cli" else route
    _forget_remembered(window, provider, missing=False)
    window._local_cli_status[route] = {"installed": True, "deselected": False}
    states = _provider_states(window)
    if (states.get(provider) or {}).get("installed") is False:
        hidden = states.pop(provider).get("hidden")
        if hidden:
            states[provider] = hidden
    _refresh_views(window, provider)
    return True
