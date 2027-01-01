# core/report/human/projection_secondhand.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Third-party pages about the cited works, as the human report shows them."""
from __future__ import annotations

from typing import Any, Mapping, Sequence


def secondhand_records(
    findings: Sequence[Mapping[str, Any]], claim_display_by_id: Mapping[str, str],
    source_display_by_id: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """One record per finding; a refused page has no claim and says why.

    Its passage is left out: nothing shows it, and it may repeat the manuscript.
    """
    return [
        {
            "claim_id": row["claim_id"],
            "claim_display_id": claim_display_by_id.get(row["claim_id"]),
            "ref_id": row["ref_id"],
            "source_display_id": source_display_by_id[row["ref_id"]]["display_id"],
            "url": row["url"],
            "agent_stance": row["agent_stance"],
            **({"quote": row["quote"]} if row["claim_id"] else {}),
            "check": row["guard_result"],
            "checked_at": row["checked_at"],
        }
        for row in findings
    ]


def not_performed_records(
    rows: Sequence[Mapping[str, str]], source_display_by_id: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """One record per work whose web search was not performed, with the reason."""
    return [
        {**row, "source_display_id": source_display_by_id[row["ref_id"]]["display_id"]}
        for row in rows
    ]
