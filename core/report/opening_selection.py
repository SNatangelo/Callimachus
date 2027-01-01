# core/report/opening_selection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pairs whose jury read the opening of the source because no word matched (pure)."""


def opening_judged_pairs(tasks) -> list[list[str]]:
    """``[claim_id, ref_id, scope]`` of the Verify tasks that froze such a context."""
    pairs = set()
    for task in tasks:
        payload = task.task_payload or {}
        context = payload.get("effective_context") or {}
        config = context.get("retrieval_config") or {}
        if task.status != "cancelled" and config.get("selection") == "opening_no_word_in_common":
            pairs.add((payload.get("claim_id"), payload.get("ref_id"), payload.get("scope")))
    return [list(pair) for pair in sorted(pairs)]
