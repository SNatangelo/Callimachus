# core/report/verification_projection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pure, fail-closed public projection of claim-evidence terminals."""

from __future__ import annotations

from collections import Counter, defaultdict

_OUTCOMES = frozenset({"supports", "partial", "contradicts", "related", "off_topic", "non_decidable"})
_TERMINAL = frozenset({"accepted", "uncertain", "exhausted", "deadline_exceeded", "cancelled", "infrastructure_error"})
_RESOLUTIONS = frozenset({"jury2_accepted", "jury2_off", "jury2_not_eligible", "jury2_rejected_nonbinding", "majority_fallback", "jury1_guard", "jury1_technical", "jury2_technical", "jury2_rejected", "no_consensus", "jury2_provider_uncertain", "cancelled", "bibliographic_identity_not_corroborated", "structural_claim_contamination", "source_integrity_unavailable", "source_identity_target_unavailable", "source_identity_check_unavailable", "retracted_source", "identity_conflict_blocked", "fulltext_required_by_regime"})
_RESULT_CLASSES = {
    "supports": "positive",
    "partial": "incomplete",
    "contradicts": "negative",
    "related": "negative",
    "off_topic": "negative",
    "non_decidable": "unresolved",
}
_KNOWN_SCOPES = frozenset({
    "fulltext_complete",
    "abstract_only",
    "abstract_fallback",
    "preview_snippet",
    "web_secondhand",
})
_ABSTRACT_SCOPES = frozenset({"abstract_only", "abstract_fallback"})
# Assurances of a recorded verdict Jury2 did not confirm: refused by Jury2,
# never checked by it because it failed technically, or left open by an answer
# below its confidence floor. Each with the note of its claim's badge.
UNCONFIRMED_NOTES = {
    "contested": "semantic outcome contested by Jury2",
    "pertinence_unchecked": "pertinence not checked (Jury2 technical failure)",
    "pertinence_uncertain": "pertinence uncertain (Jury2 not sure enough)",
}
UNDOCUMENTED_ASSURANCES = frozenset(UNCONFIRMED_NOTES)
# Low and Medium keep Jury1's verdict although Jury2 refused its passages: a
# support or a partial support then counts as accepted, with this note. A
# contradiction does not: a refused passage never accuses a source.
REFUSAL_OVERRULED_NOTE = "outcome accepted although Jury2 refused its passages"
_OUTCOMES_KEPT_ON_REFUSAL = frozenset({"supports", "partial"})


def accepted_despite_refusal(outcome, assurance):
    """Whether the severity in force accepts a verdict whose passages Jury2 refused."""
    return assurance == "contested" and outcome in _OUTCOMES_KEPT_ON_REFUSAL


def is_unconfirmed(outcome, assurance):
    """Whether a recorded verdict is only a proposal, which counts for nothing."""
    return assurance in UNDOCUMENTED_ASSURANCES and not accepted_despite_refusal(outcome, assurance)


def unconfirmed_notes(verdicts):
    """The notes due to the verdicts that are only proposals, as (outcome, assurance) pairs."""
    names = {assurance for outcome, assurance in verdicts if is_unconfirmed(outcome, assurance)}
    return [note for name, note in UNCONFIRMED_NOTES.items() if name in names]


def overruled_notes(verdicts):
    """The note due when any of these (outcome, assurance) pairs stands despite Jury2's refusal."""
    stands = any(accepted_despite_refusal(outcome, assurance) for outcome, assurance in verdicts)
    return [REFUSAL_OVERRULED_NOTE] if stands else []


def overruled_refusal_pairs(rows):
    """The (claim, source) pairs whose verdict stands although Jury2 refused its passages."""
    return {
        (row["claim_id"], row["ref_id"]) for row in rows
        if accepted_despite_refusal(row["semantic_outcome"], row["assurance"])
    }


def states_as_reported(states, overruled):
    """The latest state of each pair, with the lifecycle's ``uncertain`` read as accepted when its verdict stands."""
    return {
        pair: {**state, "status": "accepted"}
        if pair in overruled and state.get("status") == "uncertain" else state
        for pair, state in states.items()
    }


_INCONCLUSIVE_OUTCOMES = frozenset({"partial", "related", "off_topic", "non_decidable"})
_NONSEMANTIC_UNCERTAIN_RESOLUTIONS = frozenset({
    "bibliographic_identity_not_corroborated",
    "structural_claim_contamination",
    "source_integrity_unavailable",
    "source_identity_target_unavailable",
    "source_identity_check_unavailable",
    "retracted_source",
    "identity_conflict_blocked",
    "fulltext_required_by_regime",
})


# Text tier of the stored source a verification scope was judged on.
TEXT_TIER_BY_SCOPE = {
    "fulltext_complete": "fulltext",
    "abstract_only": "abstract",
    "abstract_fallback": "abstract",
    "preview_snippet": "web",
}


_BASIS_BY_SCOPE = {
    "fulltext_complete": "full_text",
    "abstract_only": "abstract_only",
    "abstract_fallback": "abstract_only",
    "preview_snippet": "preview_snippet",
}


def verification_basis(scope, request_payload, *, partly_read=False):
    """Name the text a pair was judged on, or ``None`` when no request records it.

    ``cited_source_mode`` of the request says how the text was selected, not
    which text it was: the scope does.
    """
    if not isinstance(request_payload, dict) or not isinstance(
        request_payload.get("cited_source_mode"), str
    ):
        return None
    basis = _BASIS_BY_SCOPE.get(scope)
    if partly_read and basis in ("full_text", "abstract_only"):
        return f"{basis}_read_in_part"
    return basis


def low_reliability_basis(row, source_entries=()):
    """Name the weak text basis of a judged pair, or ``None``.

    A preview snippet, or a text whose identity rests only on external
    corroboration, can never yield a conclusive verdict in either direction.
    Fail closed: any externally corroborated entry of the judged tier counts.
    """
    if row.get("scope") == "preview_snippet":
        return "preview snippet"
    tier = TEXT_TIER_BY_SCOPE.get(row.get("scope"))
    if tier is None:
        return "unclassified text basis"
    if any(
        entry.get("tier") == tier
        and entry.get("identity_status") == "externally_corroborated_text"
        for entry in source_entries or ()
    ):
        return "externally corroborated text"
    return None


def verification_reliability(row, source_entries=()):
    """Return the deterministic report reliability for one selected terminal."""
    if low_reliability_basis(row, source_entries) is not None:
        return "low"
    return "high" if row.get("assurance") == "jury2_passed" else "medium"


def pair_totals(rows):
    """Count the pairs by outcome and by result class; a support nobody confirmed is no support."""
    outcomes, classes = Counter(), Counter()
    for row in rows:
        outcome = row.get("semantic_outcome") or "no_outcome"
        result_class = row.get("result_class") or "unresolved"
        if outcome == "supports" and is_unconfirmed(outcome, row.get("assurance")):
            outcome, result_class = "supports_unconfirmed", "positive_unconfirmed"
        outcomes[outcome] += 1
        classes[result_class] += 1
    return outcomes, classes


def _is_inconclusive_for_preview(row):
    outcome = row.get("semantic_outcome", row.get("terminal_outcome"))
    return (
        outcome in _INCONCLUSIVE_OUTCOMES
        or row.get("result_class") == "unresolved"
        or is_unconfirmed(outcome, row.get("assurance"))
        or row.get("status") in {"uncertain", "exhausted", "deadline_exceeded", "cancelled", "infrastructure_error"}
    )


def select_verification_pair_rows(rows):
    """Select one admissible verification row per (claim, ref) pair.

    The raw verification projection remains one row per pair and evidence
    scope for sealing and audit. Pair-level consumers must use this selector
    so source quality, rather than insertion order, determines the terminal.

    Known limit: an inconclusive abstract row yields to a ``preview_snippet``
    row of the same pair.  The pipeline produces one scope per pair, so this
    is not reached today; a preview verdict is in any case never conclusive
    (see ``low_reliability_basis``).
    """
    by_pair = defaultdict(dict)
    for row in rows or ():
        scope = row.get("scope")
        if scope not in _KNOWN_SCOPES:
            raise ValueError("verification scope is missing or invalid")
        pair = (row.get("claim_id"), row.get("ref_id"))
        if scope in by_pair[pair]:
            raise ValueError("verification pair has duplicate scope rows")
        by_pair[pair][scope] = row

    selected = []
    for pair in sorted(by_pair, key=lambda value: (str(value[0]), str(value[1]))):
        scoped = by_pair[pair]
        abstracts = _ABSTRACT_SCOPES & scoped.keys()
        if len(abstracts) > 1:
            raise ValueError("verification pair has incompatible abstract scopes")
        fulltext = scoped.get("fulltext_complete")
        if fulltext is not None:
            selected.append(fulltext)
            continue
        preview = scoped.get("preview_snippet")
        if preview is not None:
            abstract = next((scoped[scope] for scope in _ABSTRACT_SCOPES if scope in scoped), None)
            if abstract is not None and not _is_inconclusive_for_preview(abstract):
                selected.append(abstract)
            else:
                selected.append(preview)
            continue
        if abstracts:
            selected.append(scoped[next(iter(abstracts))])
    return selected


def project_verification_pairs(pair_states, candidates=(), candidate_events=()):
    """Return deterministic, public pair rows from immutable verify facts.

    Current lifecycle states are authoritative; non-terminal pairs produce no
    public projection rows.
    """
    by_pair = defaultdict(list)
    for candidate in candidates or ():
        by_pair[(candidate.get("claim_id"), candidate.get("ref_id"), candidate.get("scope") or "", candidate.get("input_generation") or "")].append(candidate)
    events = defaultdict(list)
    for event in candidate_events or ():
        events[event.get("candidate_id")].append(event)
    rows = []
    for state in sorted(pair_states or (), key=lambda r: (str(r.get("claim_id")), str(r.get("ref_id")), str(r.get("scope") or ""))):
        status = state.get("status")
        if status not in _TERMINAL:
            continue
        key = (state.get("claim_id"), state.get("ref_id"), state.get("scope") or "", state.get("input_generation") or "")
        resolution = str(state.get("terminal_cause") or "")
        if resolution not in _RESOLUTIONS:
            raise ValueError("verification terminal resolution is missing or invalid")
        allowed_statuses = {
            "jury2_accepted": {"accepted"},
            "jury2_off": {"accepted"},
            "jury2_not_eligible": {"accepted"},
            "jury2_rejected_nonbinding": {"uncertain"},
            "majority_fallback": {"uncertain"},
            "jury1_guard": {"exhausted"},
            "jury1_technical": {"exhausted"},
            "jury2_technical": {"uncertain"},
            "jury2_rejected": {"exhausted"},
            "no_consensus": {"exhausted"},
            "jury2_provider_uncertain": {"uncertain"},
            "cancelled": {"cancelled"},
            "bibliographic_identity_not_corroborated": {"uncertain"},
            "structural_claim_contamination": {"uncertain"},
            "source_integrity_unavailable": {"uncertain"},
            "source_identity_target_unavailable": {"uncertain"},
            "source_identity_check_unavailable": {"uncertain"},
            "retracted_source": {"uncertain"},
            "identity_conflict_blocked": {"uncertain"},
            "fulltext_required_by_regime": {"uncertain"},
        }
        if status not in allowed_statuses[resolution]:
            raise ValueError("terminal status contradicts its resolution")
        terminal_candidates = []
        for candidate in by_pair[key]:
            for event in events.get(candidate.get("candidate_id"), ()):
                if event.get("event_type") == "terminal":
                    payload = event.get("payload") or {}
                    if payload.get("resolution") != resolution:
                        raise ValueError("terminal event resolution contradicts pair state")
                    terminal_candidates.append((candidate, payload))
        if len(terminal_candidates) > 1:
            raise ValueError("verification pair has conflicting terminal candidates")
        candidate, terminal = terminal_candidates[0] if terminal_candidates else (None, {})
        outcome = state.get("terminal_outcome")
        if resolution in _NONSEMANTIC_UNCERTAIN_RESOLUTIONS:
            if (
                outcome is not None
                or state.get("winner_call_id") is not None
                or by_pair[key]
                or terminal_candidates
            ):
                raise ValueError("nonsemantic uncertain terminal must not expose LLM candidates or outcomes")
            assurance = "non_crediting"
            jury2 = None
            result_class = "unresolved"
            crediting = False
        elif status in {"exhausted", "deadline_exceeded", "cancelled", "infrastructure_error"}:
            if outcome is not None or state.get("winner_call_id") is not None:
                raise ValueError("terminal without a semantic outcome cannot expose an outcome")
            assurance = "non_crediting"
            jury2 = False if resolution in {"jury2_rejected", "no_consensus"} else None
            result_class = "unresolved"
            crediting = False
        else:
            if outcome not in _OUTCOMES:
                raise ValueError("terminal semantic outcome is invalid")
            if not state.get("winner_call_id") or candidate is None:
                raise ValueError("semantic terminal lacks its winner candidate")
            if candidate.get("candidate_id") != state.get("winner_call_id"):
                raise ValueError("terminal winner does not match pair state")
            if candidate.get("outcome") != outcome:
                raise ValueError("terminal winner outcome contradicts pair state")
            if outcome == "related" and resolution == "jury2_accepted":
                raise ValueError("related cannot be represented as Jury2 accepted")
            if resolution == "jury2_off":
                assurance, jury2 = "not_evaluated", None
            elif outcome in {"related", "off_topic", "non_decidable"} and resolution == "jury2_not_eligible":
                assurance, jury2 = "not_evaluated", None
            elif resolution == "jury2_accepted":
                if outcome not in {"supports", "partial", "contradicts"}:
                    raise ValueError("Jury2 accepted a non-evidence outcome")
                assurance, jury2 = "jury2_passed", True
            elif resolution in {"jury2_rejected_nonbinding", "majority_fallback"}:
                if outcome not in {"supports", "partial", "contradicts"}:
                    raise ValueError("contested terminal has a non-evidence outcome")
                assurance, jury2 = "contested", False
            elif resolution == "jury2_technical":
                if outcome not in {"supports", "partial", "contradicts"}:
                    raise ValueError("unchecked terminal has a non-evidence outcome")
                assurance, jury2 = "pertinence_unchecked", None
            elif resolution == "jury2_provider_uncertain":
                if outcome not in {"supports", "partial", "contradicts"}:
                    raise ValueError("uncertain Jury2 terminal has a non-evidence outcome")
                assurance, jury2 = "pertinence_uncertain", None
            else:
                raise ValueError("semantic terminal resolution is inconsistent")
            result_class = _RESULT_CLASSES[outcome]
        crediting = result_class == "positive" and not is_unconfirmed(outcome, assurance)
        raw_assurance = terminal.get("assurance")
        expected_raw = {"jury2_passed": "passed", "not_evaluated": "not_evaluated", "contested": "contested", "pertinence_unchecked": "pertinence_unchecked", "pertinence_uncertain": "pertinence_uncertain", "non_crediting": "non_crediting"}[assurance]
        if raw_assurance is not None and raw_assurance != expected_raw:
            raise ValueError("terminal assurance contradicts pair state")
        evidence = (
            list(candidate.get("grounded") or [])
            if outcome in {"supports", "partial", "contradicts"}
            and candidate is not None
            else []
        )
        if outcome in {"supports", "partial", "contradicts"} and not evidence:
            raise ValueError("evidence outcome lacks representative evidence")
        rows.append({"claim_id": key[0], "ref_id": key[1], "scope": key[2], "semantic_outcome": outcome,
                     "assurance": assurance, "resolution": resolution, "jury2_passed": jury2,
                     "operational_terminal": True, "operational_complete": True,
                     "result_class": result_class, "crediting": crediting,
                     "representative_candidate_id": (
                         candidate.get("candidate_id") if outcome is not None and candidate else None
                     ),
                     "evidence": evidence, "evidence_bearing": outcome in {"supports", "partial", "contradicts"}})
    return rows


verification_projection = project_verification_pairs
