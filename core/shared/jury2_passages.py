# core/shared/jury2_passages.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure projection of persisted per-passage Jury2 verdicts for report and GUI."""

from __future__ import annotations

from typing import Any, Mapping


def jury2_passage_verdicts(
    payload: Mapping[str, Any], *, with_reason: bool,
) -> list[dict[str, Any]]:
    """Return the persisted Jury2 passage verdicts in their persisted order.

    A malformed payload is an error: no passage verdict is ever dropped.
    """
    passages = payload.get("passages")
    if not isinstance(passages, list) or not passages:
        raise ValueError("Jury2 event payload has no passage verdicts")
    out: list[dict[str, Any]] = []
    for item in passages:
        if (
            not isinstance(item, Mapping)
            or not isinstance(item.get("id"), str)
            or type(item.get("fits_claim")) is not bool
        ):
            raise ValueError("Jury2 event payload has an invalid passage verdict")
        row: dict[str, Any] = {"id": item["id"], "fits_claim": item["fits_claim"]}
        if with_reason:
            row["reason"] = item.get("reason")
        out.append(row)
    return out


def jury2_reason(passages: list[Mapping[str, Any]]) -> str | None:
    """Derive one reason text: the non-fitting reasons on rejection, else all.

    Each reason is prefixed by its passage id.
    """
    rejected = [item for item in passages if not item["fits_claim"]]
    chosen = rejected or passages
    parts = [f"{item['id']}: {item['reason']}" for item in chosen if item.get("reason")]
    return "; ".join(parts) or None
