# core/report/claim_badge_inputs.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Claim-badge inputs derived from the report-facing run projection alone.

The Markdown report and the human report both need the claim badge status;
both derive it here, from the same ``load_run_projection`` dict, so the two
can never disagree. Only the inputs that do not depend on the physical state
of the run directory (usable text on disk, OCR queue, extraction flags of the
selected variant) are held: those two inputs change the badge text, never its
status (see ``claim_badge_statuses``).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Mapping

from core.app.source_corrections.contracts import (
    report_citations,
    report_unresolved_corrections,
)
from core.report.abstract_invalidation import without_invalidated_abstracts
from core.report.aggregate_effect import AggregateEffect, aggregate_effects
from core.report.rollup import (
    claim_badge,
    isolated_uncertain_pairs,
    latest_terminal_causes,
    terminal_pair_counts,
)
from core.report.verification_projection import (
    low_reliability_basis,
    select_verification_pair_rows,
    verification_reliability,
)
from core.verify.aggregate.badge_effect import PROMOTE


@dataclass(frozen=True)
class ClaimBadgeInputs:
    """The projection-derivable arguments of ``claim_badge``."""

    cites_by_claim: Mapping[str, list[Mapping[str, Any]]]
    semantic_by_pair: Mapping[tuple[str, str], Mapping[str, Any]]
    resolve_map: Mapping[str, Mapping[str, Any]]
    entries_by_ref: Mapping[str, list[Mapping[str, Any]]]
    style_map: Mapping[str, Mapping[str, Any]]
    attempted_pairs: frozenset[tuple[str, str]]
    isolated_uncertain: frozenset[tuple[str, str]]
    terminal_causes_by_pair: Mapping[tuple[str, str], str]
    accuracy: str | None
    aggregate_effect_by_claim: Mapping[str, AggregateEffect]
    # The citation rows Verify read: without those added for a missing entry.
    verified_citations: list[dict[str, Any]]


def with_missing_entry_citations(
    claims: list[Mapping[str, Any]], citations: list[dict[str, Any]],
    references: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Add a row for each cited number that has no entry in the reference list.

    Parse keeps no row for such a number. A claim left with no row at all is an
    orphan citation for ``claim_badge`` and report.md; in "[1, 9]" only the 9 is.
    """
    listed = {ref.get("ref_number") for ref in references}
    rows_by_claim: dict[Any, list[dict[str, Any]]] = {}
    for row in citations:
        rows_by_claim.setdefault(row.get("claim_id"), []).append(row)
    added = []
    for claim in claims:
        rows = rows_by_claim.get(claim.get("id"), [])
        printed = list(dict.fromkeys(claim.get("marker_numbers") or ()))
        # A row without one of the printed numbers was read or corrected another way.
        if not all(row.get("ref_number") in printed for row in rows):
            continue
        # With a list per chapter a cited number can stay unmatched although its entry exists.
        numbers = [number for number in printed if number not in listed]
        added += [
            {"claim_id": claim.get("id"), "ref_id": None, "ref_number": number,
             "marker_raw": claim.get("marker_raw") if number is None else f"[{number}]",
             "candidate_ref_ids": []}
            for number in numbers or ([] if rows or printed else [None])
        ]
    return citations + added


def build_claim_badge_inputs(run_projection: Mapping[str, Any]) -> ClaimBadgeInputs:
    """Derive the claim-badge inputs from one ``load_run_projection`` dict."""
    parse = run_projection.get("parse_effective")
    if not isinstance(parse, Mapping):
        raise ValueError("run projection has no effective parse payload")
    style = run_projection.get("style")
    if not isinstance(style, Mapping):
        raise ValueError("run projection has no style projection for the claim badges")
    claims = parse["claims"]
    verified_citations = report_citations(parse, report_unresolved_corrections(parse))
    citations = with_missing_entry_citations(claims, verified_citations, parse["references"])
    _invalidated, resolve_map, manifest = without_invalidated_abstracts(
        parse["references"], run_projection["resolve_map"], run_projection["manifest"],
        run_projection.get("fetch_attempts_by_ref", {}),
    )
    # The reliability basis of a judged pair is a property of the stored
    # source, usable now or not: check it against every manifest entry.
    entries_by_ref = defaultdict(list)
    for entry in manifest.get("entries", []):
        if isinstance(entry, dict):
            entries_by_ref[entry.get("ref_id")].append(entry)
    cites_by_claim = defaultdict(list)
    for citation in citations:
        cites_by_claim[citation["claim_id"]].append(citation)
    all_pairs = {(c["id"], ci["ref_id"]) for c in claims
                 for ci in cites_by_claim.get(c["id"], []) if ci.get("ref_id")}
    pair_states = run_projection.get("verification_pair_states") or []
    verification_rows = select_verification_pair_rows(
        run_projection.get("verification_projection") or []
    )
    attempted_pairs = frozenset(
        (row["claim_id"], row["ref_id"]) for row in verification_rows
        if row["operational_terminal"]
    ) & all_pairs
    # The uncertain and exhausted buckets depend only on the lifecycle states,
    # not on the usable-text or OCR arguments left at their defaults here.
    latest_causes = latest_terminal_causes(pair_states)
    pair_terminal = terminal_pair_counts(all_pairs, pair_states, latest_causes)
    terminal_causes_by_pair = dict(latest_causes)
    for pair in pair_terminal["uncertain"]:
        terminal_causes_by_pair.setdefault(pair, "unknown")
    for pair in pair_terminal["exhausted"]:
        terminal_causes_by_pair.setdefault(pair, "jury_exhausted")
    semantic_by_pair = {
        (row["claim_id"], row["ref_id"]): {
            "outcome": row["semantic_outcome"],
            "scope": row.get("scope") or "claim_evidence",
            "reliability": verification_reliability(row, entries_by_ref[row["ref_id"]]),
            "low_reliability_basis": low_reliability_basis(
                row, entries_by_ref[row["ref_id"]],
            ),
            "assurance": row.get("assurance"),
            "crediting": bool(row.get("crediting")),
            "passage_verified": (
                not row.get("evidence_bearing") or bool(row.get("evidence"))
            ),
            "evidence": row.get("evidence") or [],
        }
        for row in verification_rows if row.get("semantic_outcome") is not None
    }
    # Set decisions of citation groups, matched to the recomputed payloads.
    # A set is matched on the rows Verify judged it on; claim_badge still fails a missing entry.
    effects = aggregate_effects(
        run_projection.get("claim_aggregates") or [], claims, verified_citations,
        run_projection.get("verification_projection") or [], resolve_map,
        entries_by_ref, run_projection.get("accuracy"),
    )
    return ClaimBadgeInputs(
        cites_by_claim=cites_by_claim,
        semantic_by_pair=semantic_by_pair,
        resolve_map=resolve_map,
        entries_by_ref=entries_by_ref,
        style_map={check["ref_id"]: check for check in style.get("checks", [])},
        attempted_pairs=attempted_pairs,
        isolated_uncertain=frozenset(isolated_uncertain_pairs(pair_states)),
        terminal_causes_by_pair=terminal_causes_by_pair,
        accuracy=run_projection.get("accuracy"),
        aggregate_effect_by_claim=effects,
        verified_citations=verified_citations,
    )


def set_supported_claims(run_projection: Mapping[str, Any]) -> dict[str, str]:
    """Claim id -> stored set reason, for each claim green only through the set decision."""
    aggregates = run_projection.get("claim_aggregates") or []
    if not aggregates:
        return {}
    inputs = build_claim_badge_inputs(run_projection)
    statuses = claim_badge_statuses(inputs, run_projection["parse_effective"]["claims"])
    reasons = {row["request_id"]: (row.get("decision") or {}).get("reason") for row in aggregates}
    return {
        claim_id: reasons.get(effect.request_id) or ""
        for claim_id, effect in inputs.aggregate_effect_by_claim.items()
        if effect.effect == PROMOTE and statuses.get(claim_id) == "ok"
    }


def claim_badge_statuses(inputs: ClaimBadgeInputs, claims) -> dict[str, str]:
    """Claim badge status per claim id, as the Markdown report computes it.

    ``unreadable_ref_ids`` and ``extraction_suspect_refs`` stay at their
    defaults: they only choose between unread notes and add a note next to
    one that already keeps the claim warn, so the status never depends on
    them (pinned by ``test_badge_status_ignores_physical_inputs`` in
    tests/report/test_claim_badge_inputs.py).
    """
    return {
        claim["id"]: claim_badge(
            claim, inputs.cites_by_claim.get(claim["id"], []), inputs.semantic_by_pair,
            inputs.resolve_map, inputs.style_map, inputs.attempted_pairs,
            isolated_uncertain=inputs.isolated_uncertain,
            terminal_causes_by_pair=inputs.terminal_causes_by_pair,
            accuracy=inputs.accuracy,
            aggregate_effect_by_claim=inputs.aggregate_effect_by_claim,
        )[0]
        for claim in claims
    }
