# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Report labels for authenticated external identity evidence."""
from __future__ import annotations


_EXTERNAL_IDENTITY_LABELS = {
    "exact_acl_id_confirmed": "externally corroborated via exact ACL source",
}


def _external_identity_label(entries: list[dict]) -> str | None:
    """Return a deterministic report label for an authenticated external source."""
    labels = sorted(
        {
            _EXTERNAL_IDENTITY_LABELS[status]
            for entry in entries
            if isinstance(entry, dict)
            and isinstance((status := entry.get("identity_status")), str)
            and status in _EXTERNAL_IDENTITY_LABELS
        }
    )
    return "; ".join(labels) or None


def _existence_check_reason(
    *, status: str | None, reason: str | None, external_label: str | None
) -> str | None:
    if status == "unverified" and external_label:
        return external_label
    return reason


def _claim_issue_with_external_identity(
    issue: str,
    cites: list[dict],
    resolve_map: dict,
    external_labels_by_ref: dict[str, str],
) -> str:
    """Replace only a stale unresolved-identity note backed by exact source identity."""
    unresolved = {
        cite.get("ref_id")
        for cite in cites
        if cite.get("ref_id")
        and resolve_map.get(cite["ref_id"], {}).get("status")
        in (None, "unresolved", "unverified", "skipped")
    }
    if not unresolved or not unresolved.issubset(external_labels_by_ref):
        return issue
    label = "; ".join(sorted({external_labels_by_ref[ref_id] for ref_id in unresolved}))
    return issue.replace("bibliographic identity not automatically confirmed", label)
