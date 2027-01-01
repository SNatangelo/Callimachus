#!/usr/bin/env python3
# core/fetch/orchestration/deadlines.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Primary-stage deadline reservation for the version-of-record preprint fallback."""

from __future__ import annotations

from core.resolve import providers as _provider_registry


def _primary_stage_deadline(
    deadline: float | None,
    *,
    started_at: float,
) -> float | None:
    """Reserve a bounded final interval for version-of-record preprint fallback."""
    if deadline is None:
        return None
    available = deadline - started_at
    # Tiny budgets keep their historical all-or-nothing primary attempt.
    if available < 20.0:
        return deadline
    return deadline - min(30.0, available * 0.25)


def _preprint_fallback_eligible(ref: dict, email: str | None) -> bool:
    """Whether an enabled preprint adapter can handle this reference.

    A provider without an explicit ``supports`` predicate remains eligible: it
    owns its admission inside ``candidate_items``.  A failing predicate cannot
    justify shortening the primary fetch stage, so it is treated as ineligible.
    """
    modules = _provider_registry.enabled_modules(
        ref=ref, email=email, preprint_resolvers=True,
    )
    for module in modules:
        supports = getattr(module, "supports", None)
        if not callable(supports):
            return True
        try:
            if supports(ref):
                return True
        except Exception:
            continue
    return False
