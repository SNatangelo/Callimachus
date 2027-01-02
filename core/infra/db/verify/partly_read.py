#!/usr/bin/env python3
# core/infra/db/verify/partly_read.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which citations were judged on a part of their source text only (read-only)."""

from __future__ import annotations

# The selection leaves out the blank space around the sentences it keeps:
# a remainder this short is not text the model missed.
_BLANK_REMAINDER = 20


def partly_read_pairs(repo) -> list[list[str]]:
    """``[claim_id, ref_id, scope]`` of the Verify tasks that froze a part of the source."""
    return [list(row) for row in repo._conn.execute(
        "SELECT DISTINCT task.claim_id, task.ref_id, task.scope "
        "FROM task_claim_evidence_details detail "
        "JOIN tasks task USING (task_id) "
        "JOIN source_texts source USING (source_text_id) "
        "WHERE task.status != 'cancelled' AND detail.context_mode = 'extractive_rag' "
        "AND source.char_count - (SELECT SUM(raw_end - raw_start) "
        "FROM task_claim_evidence_ranges part WHERE part.task_id = task.task_id) > ? "
        "ORDER BY task.claim_id, task.ref_id, task.scope",
        (_BLANK_REMAINDER,),
    )]
