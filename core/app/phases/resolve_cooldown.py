#!/usr/bin/env python3
# core/app/phases/resolve_cooldown.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider-cooldown wait, progress and queue helpers for the resolve phase."""

from __future__ import annotations

import math
import time
from importlib import import_module

from core.infra import perf as _perf


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


_COOLDOWN_PROVIDER_DETAILS = {
    "openalex": ("OpenAlex", "api.openalex.org"),
    "semantic_scholar": ("Semantic Scholar", "api.semanticscholar.org"),
    "crossref_metadata": ("Crossref", "api.crossref.org"),
}


def _phase_resolve_progress(total: int, completed: int, tick: int) -> None:
    if total <= 0:
        return
    if completed == 1 or completed == total or completed % tick == 0:
        _phase()._progress(f"resolving reference {completed}/{total}")


class ResolveProgress:
    """How many of the references this phase owes the bibliography are finished."""

    def __init__(self, total: int, done: int):
        self.total = total
        self.done = done
        self._tick = max(1, total // 10) if total else 1

    def advance(self) -> None:
        self.done += 1
        _phase_resolve_progress(self.total, self.done, self._tick)


def _progress_deferred_wait(
    wait: float, ref: dict, *, pending: int, stage: str, provider_name: str,
) -> None:
    """Make an intentional provider cooldown visible instead of looking hung."""
    seconds = max(1, math.ceil(wait))
    label = ref.get("ref_number") or ref.get("id") or "unknown"
    _phase()._progress(
        f"{provider_name} cooldown: reference {label} deferred during {stage}; "
        f"retrying in {seconds}s ({pending} deferred)"
    )


def _wait_for_deferred_provider(
    wait: float, ref: dict, *, pending: int, stage: str, provider: str,
) -> None:
    provider_name, perf_key = _COOLDOWN_PROVIDER_DETAILS.get(
        provider.removesuffix("_search"), (provider, provider),
    )
    _progress_deferred_wait(
        wait, ref, pending=pending, stage=stage, provider_name=provider_name,
    )
    with _perf.span("resolve_wait", perf_key):
        time.sleep(wait)
