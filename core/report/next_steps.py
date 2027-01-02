# core/report/next_steps.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The one thing the reader can do about a finding, from the remediation policy.

A policy without a step the reader can take in this program says nothing.
Guard refusals are left to their own notices, which already say what to do.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from core.report.guard_notices import GUARD_NOTICES
from core.report.remediation import (
    UNSUPPORTED_REMEDIATION,
    remediation_for_assessment_reason,
    remediation_for_terminal_cause,
    remediation_for_terminal_resolution,
)
from core.report.verification_projection import accepted_despite_refusal

# Mirrored as "next_step.<key>" in the HTML and desktop locales.
SENTENCES = {
    "provide_text": "add the full text of the source to the Library (Import papers), "
                    "then analyse the manuscript again.",
    "find_or_correct": "correct the reference in the manuscript or, if the work exists, "
                       "add its text to the Library (Import papers); then analyse again.",
    "correct_reference": "check the reference against the work you meant to cite, correct "
                         "it, then analyse the manuscript again.",
    "correct_details": "correct the title and other details of the reference, then analyse "
                       "the manuscript again.",
    "check_reference": "check the reference against the work you meant to cite.",
    "revise": "compare the claim with the source, then revise it or cite a different source.",
    "rerun": "analyse the manuscript again.",
    "resume": "resume the analysis.",
    "compare_passages": "read the passages shown and check that they are about this claim.",
    "replace_retracted": "cite a source that has not been retracted.",
    "check_retraction": "check on the publisher's page whether the cited work has been "
                        "retracted.",
    "fix_citation": "correct the citation or add the missing entry to the bibliography.",
    "disambiguate": "make the citation point to a single bibliography entry.",
    "latex_inputs": "add the missing LaTeX files next to the manuscript, or use the PDF, "
                    "then analyse again.",
}

_STEP_BY_ACTION = {
    "provide_source_text": "provide_text",
    "correct_identity": "correct_details",
    "inspect_identity_context": "check_reference",
    "revise_claim_or_source": "revise",
    "retry_verification": "rerun",
    "complete_pending_work": "rerun",
    "compare_passages_with_claim": "compare_passages",
    "replace_retracted_source": "replace_retracted",
    "manual_citation_attribution": "fix_citation",
    "manual_citation_disambiguation": "disambiguate",
    "supply_missing_latex_inputs": "latex_inputs",
}
# Nothing is left for the reader: the text is already theirs, or a check is pending.
_SILENT_REASONS = frozenset({
    "review.source.retraction_not_checked",
    "review.source.user_supplied_not_found_by_program",
})
# The step is about one cited source, so it is said there and once.
SOURCE_BOUND_REASONS = frozenset({
    "technical.claim.source_unavailable",
    "review.claim.low_reliability_evidence",
    "review.claim.abstract_basis_inconclusive",
})
_WEAK_BASIS_CODES = ("review.claim.low_reliability_evidence",
                     "review.claim.abstract_basis_inconclusive")
_NOT_SUPPORTED = frozenset({"partial", "contradicts", "off_topic", "related", "non_decidable"})
# Guard notices that already ask for the same thing as a step.
_SAID_BY_GUARD = {"retracted_source": "replace_retracted",
                  "fulltext_required_by_regime": "provide_text"}


def step_for_reason(code: str) -> str | None:
    if code in _SILENT_REASONS:
        return None
    # Only an abstract was read: the missing thing is the full text.
    if code == "review.claim.abstract_basis_inconclusive":
        return "provide_text"
    # The reference may well be right: only the retraction status is unknown.
    if code == "review.source.retraction_unverifiable":
        return "check_retraction"
    policy = remediation_for_assessment_reason(code)
    if policy.action_id == "correct_identity_or_source":
        return ("find_or_correct" if "manual_fetch" in policy.child_run_task_routes
                else "correct_reference")
    return _STEP_BY_ACTION.get(policy.action_id)


def _pair_step(pair: Mapping[str, Any]) -> tuple[str, str] | None:
    """Return (cause, step) for a pair that ended without a settled verdict."""
    verification = pair.get("verification") or {}
    outcome = verification.get("semantic_outcome")
    # A support accepted although Jury 2 refused its passages asks for nothing.
    if outcome == "supports" and accepted_despite_refusal(outcome, verification.get("assurance")):
        return None
    cause = ((pair.get("pair_state") or {}).get("terminal_cause")
             or verification.get("resolution"))
    policy = remediation_for_terminal_cause(cause)
    # A stored cause may carry the name of a resolution.
    if policy is UNSUPPORTED_REMEDIATION:
        policy = remediation_for_terminal_resolution(
            cause, verification.get("semantic_outcome"),
        )
    step = _STEP_BY_ACTION.get(policy.action_id)
    if step is None or cause in GUARD_NOTICES:
        return None
    return str(cause), step


def next_steps(
    findings: Sequence[Mapping[str, Any]], pairs: Sequence[Mapping[str, Any]],
    resolve_map: Mapping[str, Any], *, completed: bool, guard_notices_shown: bool = True,
) -> list[dict[str, Any]]:
    """Attach each step to its claim or source, never twice for the same one.

    ``findings`` are the assessment's units: ``claim_id`` or ``ref_id``, their
    reason ``codes`` and, for source-bound claim codes, the ``refs`` concerned.
    A step keeps the reason code it answers so a grouped view can show it there.
    """
    rows: list[dict[str, Any]] = []
    source_steps: dict[str, set[str]] = {}

    claim_codes = {unit["claim_id"]: unit["codes"] for unit in findings if unit.get("claim_id")}
    weak = {(unit["claim_id"], ref_id) for unit in findings if unit.get("claim_id") is not None
            for code in _WEAK_BASIS_CODES for ref_id in (unit.get("refs") or {}).get(code, ())}
    weak_claims = {claim_id for claim_id, _ref_id in weak}
    # Claims with something to revise that was judged on an adequate text.
    revisable = {
        pair.get("claim_id") for pair in pairs
        if (pair.get("claim_id"), pair.get("ref_id")) not in weak
        and (pair.get("verification") or {}).get("semantic_outcome") in _NOT_SUPPORTED
    }
    said = set()
    if guard_notices_shown:
        for pair in pairs:
            cause = ((pair.get("pair_state") or {}).get("terminal_cause")
                     or (pair.get("verification") or {}).get("resolution"))
            if cause in _SAID_BY_GUARD:
                said.add((pair.get("ref_id"), _SAID_BY_GUARD[cause]))

    def add(step, reason, claim_id=None, ref_id=None, scope=None):
        if (ref_id, step) in said:
            return
        if step == "rerun" and not completed:
            step = "resume"
        if step is not None:
            rows.append({"reason": reason, "step": step, "claim_id": claim_id,
                         "ref_id": ref_id, "scope": scope})

    # Sources first: what they already ask for is not asked again by a claim.
    def add_text(reason, ref_id):
        resolve = resolve_map.get(ref_id) or {}
        if not (source_steps.get(ref_id, set())
                & {"find_or_correct", "correct_reference", "replace_retracted"}
                or resolve.get("fulltext_exists") is False):
            add("provide_text", reason, ref_id=ref_id)

    for unit in sorted(findings, key=lambda item: item.get("ref_id") is None):
        ref_id, claim_id = unit.get("ref_id"), unit.get("claim_id")
        if ref_id is not None:
            steps = {code: step_for_reason(code) for code in unit["codes"]}
            found = set(steps.values())
            for code, step in sorted(steps.items()):
                # The stronger correction covers the weaker checks.
                if step == "check_reference" and found & {
                        "find_or_correct", "correct_reference", "correct_details"}:
                    continue
                if step == "correct_details" and found & {
                        "find_or_correct", "correct_reference"}:
                    continue
                if step == "correct_reference" and "find_or_correct" in found:
                    continue
                add(step, code, ref_id=ref_id)
            source_steps[ref_id] = {step for step in found if step}
            continue
        for code in sorted(unit["codes"]):
            step = step_for_reason(code)
            if code not in SOURCE_BOUND_REASONS:
                if step == "revise" and claim_id in weak_claims and claim_id not in revisable:
                    continue
                add(step, code, claim_id=claim_id)
                continue
            for bound in sorted((unit.get("refs") or {}).get(code, ())):
                if step == "provide_text":
                    add_text(code, bound)
                else:
                    add(step, code, ref_id=bound)
    for pair in pairs:
        found_step = _pair_step(pair)
        if found_step is None:
            continue
        cause, step = found_step
        claim_id, ref_id = pair.get("claim_id"), pair.get("ref_id")
        codes = claim_codes.get(claim_id)
        # A claim with nothing to report gets no advice, and a related source
        # matters only when no other source of the claim supports it.
        if codes is not None and (not codes or (
                (pair.get("verification") or {}).get("semantic_outcome") == "related"
                and "review.claim.related_only" not in codes)):
            continue
        if step in {"revise", "compare_passages"} and (claim_id, ref_id) in weak:
            add_text(cause, ref_id)
            continue
        add(step, cause, claim_id=claim_id, ref_id=ref_id,
            scope=(pair.get("pair_state") or {}).get("scope"))
    unique = {tuple(str(row[key]) for key in ("reason", "step", "claim_id", "ref_id", "scope")): row
              for row in rows}
    return [unique[key] for key in sorted(unique)]
