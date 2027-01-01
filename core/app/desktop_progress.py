#!/usr/bin/env python3
# core/app/desktop_progress.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Conservative, durable progress projections for the desktop interface."""

from __future__ import annotations

from typing import Any

from core.infra.db import RunRepository
from core.report.markdown.existence_labels import record_not_accepted
from core.report.verification_projection import select_verification_pair_rows


def source_counts(references: list[dict[str, Any]]) -> dict[str, int]:
    """Count sources by the report's existence bucket, then matched text tiers.

    A match is a ``resolved`` record the report accepts, as in its References line;
    text tiers are counted among matched sources, so none is counted twice.
    """
    counts = {"resolved": 0, "fulltext": 0, "abstract": 0, "none": 0, "unresolved": 0}
    for reference in references:
        resolve = reference.get("resolve") or {}
        if (resolve.get("status") != "resolved"
                or record_not_accepted(resolve, reference.get("parsed"))):
            counts["unresolved"] += 1
            continue
        counts["resolved"] += 1
        tier = (reference.get("fetch") or {}).get("tier")
        counts[tier if tier in {"fulltext", "abstract"} else "none"] += 1
    return counts


def report_verification_counts(
    run_dir: str, projected_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Count History verdicts over the report's pairs.

    ``projected_rows`` are the run's verification projection rows, as the
    snapshot already projected them: the ledger is read and projected once.
    """
    repo = RunRepository.open_readonly(run_dir)
    try:
        return pair_verdict_counts(repo.effective_parse_payload(), projected_rows)
    finally:
        repo.close()


def pair_verdict_counts(
    parse: dict[str, Any], projected_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Count every cited (claim, source) pair as the report does.

    A pair without a terminal projection row is open (not checked). A Supports
    that does not credit the claim (Jury 2 contested it) counts as uncertain, and
    so does any verdict Jury 2 failed to check.
    """
    claim_ids = {claim.get("id") for claim in parse.get("claims") or ()}
    pairs = {
        (citation.get("claim_id"), citation.get("ref_id"))
        for citation in parse.get("citations") or ()
        if citation.get("claim_id") in claim_ids and citation.get("ref_id")
    }
    rows = {
        (row["claim_id"], row["ref_id"]): row
        for row in select_verification_pair_rows(projected_rows)
    }
    outcomes: dict[str, int] = {}
    open_count = 0
    for pair in pairs:
        row = rows.get(pair)
        if row is None or not row.get("operational_terminal"):
            open_count += 1
            continue
        outcome = str(row.get("semantic_outcome") or "unavailable")
        if row.get("assurance") in ("pertinence_unchecked", "pertinence_uncertain") or (
            outcome == "supports" and row.get("crediting") is not True
        ):
            outcome = "uncertain"
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
    return {"total": len(pairs), "open": open_count, "outcomes": outcomes}


def progress_counts(
    repo: RunRepository,
    references: list[dict[str, Any]],
    pairs: list[dict[str, Any]],
) -> dict[str, int]:
    """Return progress denominators and durable completed units for one run."""
    reference_ids = {
        row.get("ref_id")
        for row in references
        if isinstance(row.get("ref_id"), str) and row["ref_id"]
    }
    citation_pairs = {
        (citation.get("claim_id"), citation.get("ref_id"))
        for citation in repo.effective_parse_payload().get("citations", ())
        if isinstance(citation.get("claim_id"), str) and citation.get("claim_id")
        and isinstance(citation.get("ref_id"), str) and citation.get("ref_id")
    }
    return {
        "sources_total": len(references),
        "resolve_completed": sum(
            1 for row in references if row.get("resolve") is not None
        ),
        "fetch_completed": len(completed_fetch_reference_ids(
            repo.list_integrity_unit_completions("fetch_auto"), reference_ids,
        )),
        "citation_pairs_total": len(citation_pairs),
        "verify_total": len(pairs),
        "verify_completed": sum(
            1 for pair in pairs if pair.get("status") != "open"
        ),
    }


def completed_fetch_reference_ids(
    rows: list[dict[str, Any]], reference_ids: set[str],
) -> set[str]:
    """Project identity-valid automatic Fetch conclusions without double counts.

    The ledger permits a subsequent cycle for a reference using ``ref_id#N``.
    Every terminal conclusion counts, including a documented no-source result;
    only its durable identity, not a best available source, establishes progress.
    """
    completed: set[str] = set()
    completion_counts: dict[str, int] = {}
    for row in rows:
        payload = row.get("payload")
        ref_id = payload.get("ref_id") if isinstance(payload, dict) else None
        unit_id = row.get("unit_id")
        if not isinstance(ref_id, str) or not ref_id or not isinstance(unit_id, str):
            continue
        prior_count = completion_counts.get(ref_id, 0)
        expected_unit_id = ref_id if prior_count == 0 else f"{ref_id}#{prior_count + 1}"
        if unit_id != expected_unit_id:
            continue
        completion_counts[ref_id] = prior_count + 1
        if ref_id in reference_ids:
            completed.add(ref_id)
    return completed


def phase_progress(snapshot: dict[str, Any]) -> int:
    """Project conservative, durable phase progress (never an ETA)."""
    if snapshot.get("run_status") == "completed" and snapshot.get("phase") == "done":
        return 100
    phase = str(snapshot.get("phase") or "").casefold()
    counts = snapshot_progress_counts(snapshot)
    if phase == "parse":
        return 0
    if phase == "resolve":
        return phase_fraction(8, 22, counts["resolve_completed"], counts["sources_total"])
    if phase == "fetch":
        return phase_fraction(30, 45, counts["fetch_completed"], counts["sources_total"])
    if phase in {"gaps", "style", "verify", "web_research"}:
        return phase_fraction(75, 21, counts["verify_completed"], counts["verify_total"])
    if phase == "report":
        return 96
    return 0


def snapshot_progress_counts(snapshot: dict[str, Any]) -> dict[str, int]:
    """Use snapshot counts, with a safe legacy fallback for direct callers."""
    raw = snapshot.get("progress_counts")
    if isinstance(raw, dict):
        return {
            key: nonnegative_int(raw.get(key))
            for key in (
                "sources_total", "resolve_completed", "fetch_completed",
                "citation_pairs_total", "verify_total", "verify_completed",
            )
        }
    references = snapshot.get("source_inventory") or []
    pairs = snapshot.get("verification_pairs") or []
    return {
        "sources_total": len(references),
        "resolve_completed": sum(1 for row in references if row.get("resolve") is not None),
        "fetch_completed": 0,
        "citation_pairs_total": 0,
        "verify_total": len(pairs),
        "verify_completed": sum(1 for pair in pairs if pair.get("status") != "open"),
    }


def nonnegative_int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def phase_fraction(floor: int, span: int, completed: int, total: int) -> int:
    if total <= 0:
        return floor
    bounded_completed = min(max(completed, 0), total)
    return min(floor + span, floor + round(span * bounded_completed / total))
