# core/report/next_steps_run.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The steps of a whole run, shared by the Markdown and HTML reports.

Only the records the assessment reads are taken, not the whole report projection.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Mapping

from core.app.source_corrections.contracts import report_citations, report_unresolved_corrections
from core.report.claim_badge_inputs import set_supported_claims
from core.report.human.projection_overview import _overview_assessment, source_text_was_looked_for
from core.report.next_steps import next_steps
from core.report.verification_projection import select_verification_pair_rows
from core.resolve.resolver_coverage import bibliographic_review_labels

# The report is written in phase "report", before the run is marked done.
REPORT_PHASES = frozenset({"report", "done"})


def run_next_steps(run_projection: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the step rows of a run; none when they cannot be computed."""
    try:
        return _run_next_steps(run_projection)
    except Exception:  # Advice is optional: it never makes a report fail.
        logging.getLogger(__name__).warning("next steps unavailable", exc_info=True)
        return []


def _run_next_steps(run: Mapping[str, Any]) -> list[dict[str, Any]]:
    parse = run["parse_effective"]
    resolve_map = run.get("resolve_map") or {}
    claims = {claim["id"]: claim for claim in parse["claims"]}
    refs = {ref["id"]: ref for ref in parse["references"]}
    citations: dict[str, list] = defaultdict(list)
    for citation in report_citations(parse, report_unresolved_corrections(parse)):
        if citation.get("claim_id") is not None:
            citations[citation["claim_id"]].append(citation)
    rows = {(row["claim_id"], row["ref_id"]): row for row in
            select_verification_pair_rows(run.get("verification_projection") or [])}
    entries: dict[str, list] = defaultdict(list)
    for entry in (run.get("manifest") or {}).get("entries") or []:
        entries[entry.get("ref_id")].append(entry)
    labels = {}
    for ref_id, reference in refs.items():
        resolve = resolve_map.get(ref_id) or {}
        profile = resolve.get("evidence_profile") or {}
        labels[ref_id] = bibliographic_review_labels(
            reference=reference, status=resolve.get("status"),
            attempts=resolve.get("attempts") or [],
            adjudication=profile.get("bibliographic_adjudication") or {},
            coverage=profile.get("resolver_coverage") or {},
        )
    findings: list[dict[str, Any]] = []
    _overview_assessment(
        claims_by_id=claims, refs_by_id=refs, citations_by_claim=citations,
        rows_by_pair=rows, resolve_map=resolve_map,
        parse_coverage=parse.get("coverage") or {}, review_labels_by_ref=labels,
        text_availability_by_ref=run.get("current_text_availability_by_ref") or {},
        source_entries_by_ref=entries, accuracy=run.get("accuracy"), findings=findings,
        set_supported=set_supported_claims(run),
    )
    # A source nobody looked for is not one the reader has to supply.
    if not source_text_was_looked_for(run.get("run_phase"), run.get("references_only")):
        for unit in findings:
            unit["codes"] = unit["codes"] - {"technical.claim.source_unavailable"}
    causes = {
        (state.get("claim_id"), state.get("ref_id"), state.get("scope")):
            state.get("terminal_cause")
        for state in run.get("verification_pair_states") or []
    }
    cited = {(claim_id, citation.get("ref_id"))
             for claim_id, entries_ in citations.items() for citation in entries_}
    pairs = [
        {"claim_id": key[0], "ref_id": key[1], "verification": row,
         "pair_state": {"scope": row.get("scope"),
                        "terminal_cause": causes.get((*key, row.get("scope")))}}
        for key, row in rows.items() if key in cited
    ]
    return next_steps(findings, pairs, resolve_map,
                      completed=run.get("run_phase") in REPORT_PHASES)
