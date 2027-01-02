# core/app/source_next_steps.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What the source page takes from the report: its steps and the texts judged."""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any, Mapping

from core.app.desktop_verification_records import projected_verification_rows
from core.report.markdown.tier_progression import texts_read
from core.report.human.projection_overview import (
    _overview_assessment,
    _read_only_on_abstract,
    pair_low_reliability_basis,
    source_reason_codes,
    source_text_was_looked_for,
)
from core.report.next_steps import next_steps
from core.report.next_steps_run import REPORT_PHASES
from core.report.verification_projection import select_verification_pair_rows

_UNSUPPORTED = frozenset({"contradicts", "off_topic", "non_decidable", "partial"})


def source_texts_read(ref_id: str, payloads: Mapping[str, Any] | None) -> list[str]:
    """Return the hashes of this source's texts on which a verdict was read."""
    if payloads is None:
        return []
    try:
        read = texts_read(projected_verification_rows(payloads), payloads.get("candidates"),
                          payloads.get("logical_requests"))
    except Exception:  # Only the wording depends on it.
        logging.getLogger(__name__).warning("read texts unavailable", exc_info=True)
        return []
    return sorted(digest for owner, digest in read if owner == ref_id)


def _related_only_claims(repo, claim_ids: set[str], accuracy: str | None) -> set[str]:
    """Return the claims the report's assessment finds backed by related sources only.

    Whether a related source matters depends on the claim's other sources, so
    their records are read here, for these claims only.
    """
    citations: dict[str, list] = {claim_id: [] for claim_id in claim_ids}
    for citation in repo.list_citations():
        if citation.claim_id in citations:
            citations[citation.claim_id].append({"ref_id": citation.ref_id})
    ref_ids = sorted({row["ref_id"] for cited in citations.values() for row in cited})
    rows = select_verification_pair_rows(projected_verification_rows(
        repo.verification_pair_projection_payloads(ref_ids=ref_ids)))
    resolves = {
        ref_id: asdict(result) for ref_id in ref_ids
        if (result := repo.get_resolve_result(ref_id)) is not None
    }
    findings: list[dict[str, Any]] = []
    # Only the claim units are wanted: no source, coverage or text finding.
    _overview_assessment(
        claims_by_id=dict.fromkeys(claim_ids, {}), refs_by_id={}, citations_by_claim=citations,
        rows_by_pair={(row["claim_id"], row["ref_id"]): row for row in rows},
        resolve_map=resolves, parse_coverage={}, review_labels_by_ref={},
        text_availability_by_ref={}, source_entries_by_ref={}, accuracy=accuracy,
        findings=findings,
    )
    return {unit["claim_id"] for unit in findings
            if "review.claim.related_only" in unit["codes"]}


def source_next_steps(
    repo: Any, reference: Mapping[str, Any], pairs: list[Mapping[str, Any]],
    payloads: Mapping[str, Any] | None,
) -> list[str]:
    """Return the step keys of a finished run for one source, each once.

    Only this source's records are read, with those of the sources cited beside
    it when it is a related one: a source page never loads the whole ledger. A running or stopped run has no report to take the steps from.
    """
    try:
        return _source_next_steps(repo, reference, pairs, payloads)
    except Exception:  # Advice is optional: it never makes the page fail.
        logging.getLogger(__name__).warning("next steps unavailable", exc_info=True)
        return []


def _source_next_steps(repo, reference, pairs, payloads) -> list[str]:
    run = repo.get_run()
    if run.phase not in REPORT_PHASES:
        return []
    ref_id = reference["ref_id"]
    resolve = reference.get("resolve") or {}
    fetch = reference.get("fetch") or {}
    hard, review = source_reason_codes(
        reference.get("parsed") or {}, resolve,
        reference.get("bibliographic_review_labels") or [],
    )
    findings = [{"ref_id": ref_id, "codes": hard | review}]

    def bound(code, claim_id):
        return {"claim_id": claim_id, "codes": {code}, "refs": {code: {ref_id}}}

    selected = select_verification_pair_rows(
        projected_verification_rows(payloads) if payloads is not None else [])
    rows = {(row["claim_id"], row["ref_id"]): row for row in selected}
    related = {claim_id for (claim_id, _ref_id), row in rows.items()
               if row.get("semantic_outcome") == "related"}
    related_only = _related_only_claims(repo, related, run.accuracy) if related else set()
    for row in rows.values():
        outcome = row.get("semantic_outcome")
        if _read_only_on_abstract(row, {ref_id: resolve}, run.accuracy):
            findings.append(bound("review.claim.abstract_basis_inconclusive", row["claim_id"]))
        elif pair_low_reliability_basis(row, fetch.get("sources")) is not None:
            findings.append(bound("review.claim.low_reliability_evidence", row["claim_id"]))
        elif outcome in _UNSUPPORTED:
            findings.append({"claim_id": row["claim_id"],
                             "codes": {"review.claim.off_topic"}})
        if outcome == "related" and row["claim_id"] in related_only:
            findings.append({"claim_id": row["claim_id"],
                             "codes": {"review.claim.related_only"}})
    cited = any(citation.ref_id == ref_id for citation in repo.list_citations())
    references_only = repo.get_run_setting("references_only", False)
    if (cited and fetch.get("current_text_availability") == "absent"
            and source_text_was_looked_for(run.phase, references_only)):
        findings.append(bound("technical.claim.source_unavailable", ""))
    views = [
        {"claim_id": claim_id, "ref_id": ref_id, "verification": row,
         "pair_state": {"terminal_cause": pair.get("terminal_cause"), "scope": row.get("scope")}}
        for (claim_id, _ref_id), row in rows.items()
        for pair in pairs
        if pair["claim_id"] == claim_id and pair.get("scope") == row.get("scope")
        # A related source is silent while another source supports the claim.
        and (row.get("semantic_outcome") != "related" or claim_id in related_only)
    ]
    return list(dict.fromkeys(row["step"] for row in next_steps(
        findings, views, {ref_id: resolve}, completed=True, guard_notices_shown=False,
    )))
