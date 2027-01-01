# core/report/guard_notices.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Why a guard refused a source text, and what the reader can do about it."""

from __future__ import annotations

# (reason, action). The HTML catalog repeats these words under guard.reason.* and
# guard.action.*, so that both reports say the same thing.
GUARD_NOTICES = {
    "retracted_source": (
        "a retraction is recorded for this work",
        "Replace the retracted source.",
    ),
    "identity_conflict_blocked": (
        "the recorded evidence conflicts with the cited work's identity",
        "Correct the reference identity or supply the source.",
    ),
    "bibliographic_identity_not_corroborated": (
        "the text could not be confirmed to be the cited work",
        "Check that it is the cited work and confirm its identity.",
    ),
    "structural_claim_contamination": (
        "the claim text is mixed with document structure left by parsing",
        "Correct the manuscript input.",
    ),
    "source_integrity_unavailable": (
        "the stored text could not be read back intact",
        "Supply the source text again.",
    ),
    "source_identity_target_unavailable": (
        "the data needed to check that the text is the cited work was not available",
        "Check the reference identity, or supply the source text again.",
    ),
    "source_identity_check_unavailable": (
        "the check that the text is the cited work could not be run",
        "Run the verification again.",
    ),
    "fulltext_required_by_regime": (
        "the accuracy regime requires the full text and only an abstract was available",
        "Supply the full text.",
    ),
}


def refusal_sentence(cause: str, *, with_reason: bool = True) -> str:
    """Markdown wording for one refused pair; empty for an unknown cause."""
    if cause not in GUARD_NOTICES:
        return ""
    reason, action = GUARD_NOTICES[cause]
    stated = f" Reason: {reason}." if with_reason else ""
    return f"{stated} What you can do: {action}"
