#!/usr/bin/env python3
# core/report/rollup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed verification rollup for claim badges and terminal health."""

from __future__ import annotations

from collections import Counter, defaultdict

try:
    from core.report.verification_projection import (
        is_unconfirmed, overruled_notes, select_verification_pair_rows, unconfirmed_notes,
    )
    from core.resolve.retraction_signals import retraction_unverifiable  # noqa: F401  (report entry point)
except ImportError:  # direct execution
    from verification_projection import is_unconfirmed, overruled_notes, select_verification_pair_rows, unconfirmed_notes
    from resolve.retraction_signals import retraction_unverifiable  # noqa: F401


# "mixed": supported as a set by the sources read, another cited source unread.
BADGE = {"ok": "✅", "mixed": "✅*", "warn": "⚠️", "fail": "❌", "unstable": "⚪", "na": "·"}

_TERMINAL_PAIR_STATUSES = frozenset({
    "accepted", "uncertain", "exhausted", "deadline_exceeded",
    "cancelled", "infrastructure_error",
})
_EXHAUSTED_PAIR_STATUSES = frozenset({
    "exhausted", "deadline_exceeded", "cancelled", "infrastructure_error",
})
_MECHANICAL_TERMINAL_CAUSES = frozenset({
    "ambiguous_quote_match",
    "evidence_audit_protocol_invalid",
    "evidence_cardinality_invalid",
    "grounding_invalid",
    "invalid_outcome",
    "malformed_json",
    "missing_note",
    "no_passages",
    "numeric_near_miss",
    "passage_not_found",
    "passages_not_found",
    "passages_on_off_topic",
    "protocol_invalid",
    "provenance_invalid",
    "quote_missing",
    "schema_invalid",
    "source_span_invalid",
})
_SEMANTIC_TERMINAL_CAUSES = frozenset({
    "attribution_contested",
    "citation_attribution_contested",
    "citation_no_proposition",
    "contested_negative",
    "cross_judge_outcome_conflict",
    "evidence_audit_contested",
    "identity_corroborated_off_topic",
    "isolated_breaker",
    "isolated_uncertain",
    "jury2_provider_uncertain",
    "majority_fallback",
    "negative_on_malformed_focus_not_evaluable",
    "soft_outcome_disagreement",
    "verdict_on_unevaluable_focus",
})
_INFRASTRUCTURE_TERMINAL_CAUSES = frozenset({
    "active_claim_budget_exceeded",
    "backend_error",
    "cancelled",
    "context_window_exceeded",
    "credential_invalid",
    "deadline_exceeded",
    "infrastructure_error",
    "jury_attempt_timeout",
    "lane_unavailable",
    "not_started",
    "provider_failure",
    "rate_limited",
    "timeout",
    "transport",
})
_DETERMINISTIC_GUARD_TERMINAL_CAUSES = frozenset({
    "bibliographic_identity_not_corroborated",
    "structural_claim_contamination",
    "source_integrity_unavailable",
    "source_identity_target_unavailable",
    "source_identity_check_unavailable",
    "retracted_source",
    "identity_conflict_blocked",
    "fulltext_required_by_regime",
})
DETERMINISTIC_GUARD_TERMINAL_CAUSES = _DETERMINISTIC_GUARD_TERMINAL_CAUSES
# The only guard refusal that just means "not read": the run's regime wants a
# full text the pipeline does not have. Every other guard doubts the source.
UNREAD_GUARD_TERMINAL_CAUSES = frozenset({"fulltext_required_by_regime"})

def foreign_record_retracted(resolution) -> bool:
    """True when the retraction flag belongs to the work a wrong identifier leads to.

    On ``identifier_mismatch`` the resolved record is the other work, unless
    Resolve recovered the cited work after the identifier error: recovered
    content (retraction included) is the cited work's own, and Resolve tags it
    ``verified_with_identifier_error``.
    """
    return (
        bool(resolution.get("retracted"))
        and resolution.get("status") == "identifier_mismatch"
        and resolution.get("reference_status_tag") != "verified_with_identifier_error"
    )


def cited_work_retracted(resolution) -> bool:
    """True when the retraction flag belongs to the cited work itself."""
    return bool(resolution.get("retracted")) and not foreign_record_retracted(resolution)


def retraction_check_missing(ex: dict) -> bool:
    """A resolved, unflagged work whose recorded retraction check did not run."""
    if ex.get("status") != "resolved" or ex.get("retracted"):
        return False
    checks = ex.get("retraction_checks")
    if not isinstance(checks, list) or not checks or not isinstance(checks[-1], dict):
        return False
    return checks[-1].get("outcome") == "unknown"


def retraction_check_expected(ref: dict | None, ex: dict) -> bool:
    """The check was missed on a reference a registry could have checked.

    A cited DOI or PMID (or a DOI/PMID resolution) is checkable; arXiv preprints,
    arXiv's own DOI included, books and URL-only sources are only counted in the summary.
    An unverifiable retraction (``retraction_unverifiable``) is reported as such.
    """
    if not retraction_check_missing(ex) or retraction_unverifiable(ex):
        return False
    ref, basis = ref or {}, ex.get("resolution_basis")
    doi = str(ref.get("doi") or "").casefold()
    return bool(ref.get("pmid") or basis == "pmid" or (
        not doi.startswith("10.48550/arxiv.") and (doi or basis == "doi")
    ))


HARD_RED_FABRICATION_STATUSES = frozenset({"not_found", "identifier_mismatch"})

IDENTITY_UNCONFIRMED_NOTE = "bibliographic identity not automatically confirmed"
TITLE_MISMATCH_NOTE = "source title does not fully match the DOI (check manually)"
_SET_CAVEAT_NOTES = frozenset({IDENTITY_UNCONFIRMED_NOTE, TITLE_MISMATCH_NOTE})


def set_caveat_ref_ids(ref_ids, resolve_map) -> dict[str, list[str]]:
    """Identity caveats, by kind, that leave a set-supported claim mixed, not green."""
    identity = [rid for rid in ref_ids if resolve_map.get(rid, {}).get("status")
                in (None, "unresolved", "unverified", "skipped")]
    title = [rid for rid in ref_ids if resolve_map.get(rid, {}).get("title_flag") == "warn"]
    return {kind: refs for kind, refs in (("identity_unconfirmed", identity),
                                          ("title_mismatch", title)) if refs}


def reference_hard_reds(resolution) -> frozenset[str]:
    """Deterministic hard-red findings of one cited reference; no jury involved.

    ``not_found``/``identifier_mismatch``: a unique identifier that is absent or
    points to another work (fabrication-grade); ``retracted``: the cited work
    itself is retracted. Each one makes the claim badge ``fail``.
    """
    reds = set()
    status = resolution.get("status")
    if status in HARD_RED_FABRICATION_STATUSES:
        reds.add(status)
    if cited_work_retracted(resolution):
        reds.add("retracted")
    return frozenset(reds)


def abstract_read_inconclusive(outcome, scope, fulltext_exists, accuracy=None) -> bool:
    """True when an outcome read only on an abstract is not conclusive.

    A negative/partial outcome seen only on the abstract is not conclusive when
    the full text may exist (not known absent); under ``maximum_fallback`` the
    abstract is a provisional basis for every outcome except an explicit
    contradiction and ``non_decidable``.
    """
    return (
        scope in ("abstract_only", "abstract_fallback")
        and fulltext_exists is not False
        and (
            outcome in ("off_topic", "related", "partial")
            or (accuracy == "maximum_fallback"
                and outcome not in ("contradicts", "non_decidable"))
        )
    )


def is_orphan_citation(cite) -> bool:
    """A marker that resolves to NO bibliography entry: hard manuscript defect."""
    return not cite.get("ref_id") and not cite.get("candidate_ref_ids")


_ATTEMPT_INHERITING_TERMINAL_CAUSES = frozenset({
    "jury1_technical",
    "jury2_technical",
    "jury_exhausted",
})


def effective_multisource_claim_ids(citations):
    """Return claims with effective multi-source evidence in the persisted data.

    ``is_multisource`` is a parser convenience field and is not a reporting
    contract. The durable evidence is two distinct resolved citation references.
    """
    refs_by_claim = defaultdict(set)
    for citation in citations or ():
        claim_id = citation.get("claim_id")
        ref_id = citation.get("ref_id")
        if claim_id and ref_id:
            refs_by_claim[claim_id].add(ref_id)
    return {claim_id for claim_id, refs in refs_by_claim.items() if len(refs) > 1}


def abstract_availability(ref_id, prov_by_ref, resolve_map):
    prov = prov_by_ref.get(ref_id, [])
    abstract_entry = next((e for e in prov if e.get("tier") == "abstract"), None)
    if abstract_entry:
        origin = abstract_entry.get("origin")
        return "available", (f"{origin} stored abstract" if origin else "stored abstract")
    ex = resolve_map.get(ref_id, {}) or {}
    if ex.get("abstract"):
        via = ex.get("via") or "metadata"
        suffix = "catalog" if via in ("openlibrary", "googlebooks") else "metadata"
        return "available", f"{via} {suffix}"
    return "absent", None


def _terminal_state_order(state, ordinal=0):
    terminal_cause = str(state.get("terminal_cause") or "")
    return (
        str(state.get("terminal_at") or ""),
        str(state.get("scope") or ""),
        1 if terminal_cause else 0,
        terminal_cause,
        str(state.get("status") or ""),
        str(state.get("terminal_outcome") or ""),
        str(state.get("winner_call_id") or ""),
        ordinal,
    )


def latest_terminal_causes(pair_states):
    """Return the latest persisted terminal cause for each non-accepted pair.

    The mapping is deliberately open-ended: future causes remain visible to the
    report instead of being collapsed into isolated-judge or retry labels.
    """
    return latest_terminal_causes_from_states(latest_terminal_states(pair_states))


def latest_terminal_causes_from_states(states):
    """Project causes from an already selected authoritative state per pair."""
    result = {}
    for pair, state in states.items():
        if state.get("status") in {"open", "accepted"}:
            continue
        cause = state.get("terminal_cause")
        if cause:
            result[pair] = str(cause)

    return result


def _latest_terminal_states_by_scope(pair_states):
    """Resolve append-only history before selecting across evidence scopes."""
    latest = {}
    for ordinal, state in enumerate(pair_states or ()):
        if state.get("status") not in _TERMINAL_PAIR_STATUSES:
            continue
        key = (state.get("claim_id"), state.get("ref_id"), state.get("scope"))
        order = _terminal_state_order(state, ordinal)
        previous = latest.get(key)
        if previous is None or order >= previous[0]:
            latest[key] = (order, state)
    return [value[1] for value in latest.values()]


def latest_terminal_states(pair_states):
    """Return the authoritative terminal lifecycle row for each (claim, ref).

    Historical rows in a scope are reduced deterministically first. The shared
    evidence-scope selector then chooses the pair-level terminal.
    """
    return {
        (state.get("claim_id"), state.get("ref_id")): state
        for state in select_verification_pair_rows(
            _latest_terminal_states_by_scope(pair_states)
        )
    }


def terminal_pair_counts(
    all_pairs,
    pair_states=(),
    terminal_causes_by_pair=None,
    usable_text_refs=frozenset(),
    unreadable_ref_ids=frozenset(),
):
    """Classify each citation pair from its terminal lifecycle state.

    The returned sets are disjoint and cover the known pair universe. A pair
    with usable text but without a typed terminal state remains ``unaccounted``
    and therefore fails completion checks.
    """
    states = latest_terminal_states(pair_states)
    return terminal_pair_counts_from_states(
        all_pairs, states, terminal_causes_by_pair, usable_text_refs,
        unreadable_ref_ids,
    )


def terminal_pair_counts_from_states(
    all_pairs, states, terminal_causes_by_pair=None,
    usable_text_refs=frozenset(), unreadable_ref_ids=frozenset(),
):
    """Classify expected pairs from the already selected lifecycle states."""
    universe = set(all_pairs)
    accepted = set()
    causes = terminal_causes_by_pair or {}
    uncertain = set()
    exhausted = set()

    for pair, state in states.items():
        if pair not in universe:
            continue
        status = state.get("status")
        if status == "uncertain":
            uncertain.add(pair)
        elif status in _EXHAUSTED_PAIR_STATUSES:
            exhausted.add(pair)
        elif status == "accepted":
            accepted.add(pair)

    no_usable_text = {
        pair for pair in universe - accepted - uncertain - exhausted
        if pair[1] not in usable_text_refs or pair[1] in unreadable_ref_ids
    }
    unaccounted = universe - accepted - uncertain - exhausted - no_usable_text
    uncertain_by_cause = Counter(
        str(causes.get(pair) or "unknown") for pair in uncertain
    )
    contested_negative = {
        pair for pair in uncertain
        if causes.get(pair) == "contested_negative"
    }
    return {
        "accepted": accepted,
        "uncertain": uncertain,
        "uncertain_by_cause": dict(sorted(uncertain_by_cause.items())),
        "contested_negative": contested_negative,
        "exhausted": exhausted,
        "no_usable_text": no_usable_text,
        "unaccounted": unaccounted,
        "terminal": accepted | uncertain | exhausted | no_usable_text,
    }


def isolated_uncertain_pairs(pair_states):
    """Return only pairs whose latest terminal cause is isolated uncertain.

    A generic ``outcome=uncertain`` is not evidence that the isolated judge
    produced the terminal result.
    """
    return {
        pair for pair, cause in latest_terminal_causes(pair_states).items()
        if cause == "isolated_uncertain"
    }


def terminal_failure_dimension(cause, attempt_causes=()):
    """Classify one non-accepted terminal without conflating semantics.

    ``jury_exhausted`` is only a lifecycle label.  It inherits a dimension
    when every useful persisted attempt cause agrees; otherwise it remains
    explicitly unclassified.
    """
    normalized = str(cause or "").strip()
    if normalized in _MECHANICAL_TERMINAL_CAUSES:
        return "mechanical"
    if normalized in _SEMANTIC_TERMINAL_CAUSES:
        return "semantic"
    if normalized in _INFRASTRUCTURE_TERMINAL_CAUSES:
        return "infrastructure"
    if normalized in _DETERMINISTIC_GUARD_TERMINAL_CAUSES:
        return "deterministic_guard"
    if normalized.startswith("source_span_") or normalized.endswith(
        "_protocol_invalid"
    ):
        return "mechanical"
    if normalized.endswith("_contested") or normalized.endswith("_uncertain"):
        return "semantic"

    if not normalized or normalized in _ATTEMPT_INHERITING_TERMINAL_CAUSES:
        inherited = {
            terminal_failure_dimension(item)
            for item in attempt_causes
            if str(item or "").strip() not in {
                "", "jury_exhausted",
            }
        }
        if len(inherited) == 1 and "unclassified" not in inherited:
            return inherited.pop()
    return "unclassified"


def terminal_attempt_causes_by_pair(raw_verification):
    """Project physical dispatch failure causes onto their claim/source pair.

    Only immutable failed/abandoned events from a logical request that never
    completed contribute. A recovered retry is not a terminal failure cause,
    and candidate diagnostics do not alter the pair-level denominator.
    """
    raw_verification = raw_verification or {}
    request_pairs = {}
    for request in raw_verification.get("logical_requests") or ():
        request_id = request.get("logical_request_id")
        claim_id = request.get("claim_id")
        ref_id = request.get("ref_id")
        if not request_id or not claim_id or not ref_id:
            raise ValueError("logical request is missing its claim/source identity")
        pair = (claim_id, ref_id)
        previous = request_pairs.get(request_id)
        if previous is not None and previous != pair:
            raise ValueError("logical request has divergent claim/source identity")
        request_pairs[request_id] = pair

    completed_requests = set()
    failed_events = []
    for event in raw_verification.get("dispatch_events") or ():
        event_type = event.get("event_type")
        if event_type == "completed":
            completed_requests.add(event.get("logical_request_id"))
            continue
        if event_type not in {"failed", "abandoned"}:
            continue
        failed_events.append(event)

    causes_by_attempt = {}
    for event in failed_events:
        if event.get("logical_request_id") in completed_requests:
            continue
        pair = request_pairs.get(event.get("logical_request_id"))
        if pair is None:
            raise ValueError("terminal dispatch event has no logical request identity")
        attempt_id = event.get("dispatch_attempt_id")
        cause = str((event.get("payload") or {}).get("technical_result") or "").strip()
        if not attempt_id or not cause:
            raise ValueError("terminal dispatch failure is missing its technical cause")
        key = (pair, attempt_id)
        previous = causes_by_attempt.get(key)
        if previous is not None and previous != cause:
            raise ValueError("dispatch attempt has divergent technical causes")
        causes_by_attempt[key] = cause

    projected = defaultdict(list)
    for (pair, attempt_id), cause in sorted(
        causes_by_attempt.items(), key=lambda item: (item[0][0], item[0][1])
    ):
        projected[pair].append(cause)
    return {pair: tuple(causes) for pair, causes in projected.items()}


def terminal_health_dimensions(
    pair_terminal,
    terminal_causes_by_pair,
    terminal_pairs,
    attempt_causes_by_pair=None,
):
    """Return pair-level protocol, semantic, and infrastructure cohorts.

    Candidate/retry diagnostics cannot change the pair-level denominator.
    """
    lifecycle_pairs = (
        set(pair_terminal.get("accepted", ()))
        | set(pair_terminal.get("uncertain", ()))
        | set(pair_terminal.get("exhausted", ()))
        | set(pair_terminal.get("unaccounted", ()))
    )
    eligible_pairs = set(terminal_pairs) & lifecycle_pairs

    dimensions = {
        "mechanical": set(),
        "semantic": set(),
        "infrastructure": set(),
        "deterministic_guard": set(),
        "unclassified": set(),
    }
    accepted_pairs = set(pair_terminal.get("accepted", ()))
    attempt_causes_by_pair = attempt_causes_by_pair or {}
    for pair in eligible_pairs - accepted_pairs:
        dimension = terminal_failure_dimension(
            terminal_causes_by_pair.get(pair),
            attempt_causes_by_pair.get(pair, ()),
        )
        dimensions[dimension].add(pair)

    return {
        "eligible_pairs": eligible_pairs,
        "accepted_pairs": accepted_pairs & eligible_pairs,
        "mechanical_pairs": dimensions["mechanical"],
        "semantic_pairs": dimensions["semantic"],
        "infrastructure_pairs": dimensions["infrastructure"],
        "deterministic_guard_pairs": dimensions["deterministic_guard"],
        "unclassified_pairs": dimensions["unclassified"],
    }



def crediting_result(results_by_pair, claim_id, ref_id):
    """Return the typed semantic projection for one claim/reference pair."""
    return results_by_pair.get((claim_id, ref_id))
def guard_cause_phrase(cause):
    """Reader-facing reason a deterministic guard left support unassessed."""
    if cause == "fulltext_required_by_regime":
        return ("full text required by the accuracy regime (only an abstract "
                "was available)")
    return f"source rejected ({cause})"


def claim_badge(claim, cites, crediting_by_pair, resolve_map, style_map, attempted_pairs,
                unreadable_ref_ids=frozenset(), isolated_uncertain=frozenset(),
                extraction_suspect_refs=frozenset(), terminal_causes_by_pair=None,
                accuracy=None, aggregate_effect_by_claim=None):
    """DETERMINISTIC raw rollup. Does NOT know about fine coverage (Interpreter
    orphans): that is shown separately, never merged here.

    *accuracy* is the run's regime: under ``maximum_fallback`` an abstract is a
    provisional basis, so no outcome read only on it is conclusive except an
    explicit contradiction (and ``non_decidable``, which is already unsettled).

    *aggregate_effect_by_claim* maps claim ids to ``AggregateEffect``; it is
    consulted only where the badge would be warn from partial support alone
    (see ``_aggregate_badge``)."""
    ref_ids = [c["ref_id"] for c in cites if c.get("ref_id")]
    ambiguous = [c for c in cites if not c.get("ref_id") and c.get("candidate_ref_ids")]
    orphan = [c for c in cites if is_orphan_citation(c)]
    if orphan:
        # Marker that resolves to NO bibliography entry: hard manuscript defect.
        which = ", ".join(c.get("marker_raw") or f"[{c.get('ref_number')}]" for c in orphan)
        return "fail", f"citation not in bibliography: {which}"
    if ambiguous and not ref_ids:
        which = ", ".join(c.get("marker_raw", "?") for c in ambiguous)
        return "warn", f"ambiguous citation, confirm source: {which}"
    if not ref_ids:
        return "fail", "citation not linked to any reference"
    notes = []
    if ambiguous:
        notes.append("one citation of this claim is ambiguous (needs confirmation)")
    outcomes = []
    # Fabrication (red) ONLY with a unique identifier that is absent or points elsewhere.
    reds = [reference_hard_reds(resolve_map.get(rid, {})) for rid in ref_ids]
    any_fab = any(r & HARD_RED_FABRICATION_STATUSES for r in reds)
    any_mismatch = any("identifier_mismatch" in r for r in reds)
    any_retracted = any("retracted" in r for r in reds)
    # 'unverified' = existence unconfirmed, NEVER fabrication: note, not fail.
    set_caveats = set_caveat_ref_ids(ref_ids, resolve_map)
    any_unresolved = "identity_unconfirmed" in set_caveats
    any_title_warn = "title_mismatch" in set_caveats
    # Book existence searched in BOTH catalogs (OpenLibrary + Google Books) and not
    # found: NOT fabrication (catalogs are not exhaustive), but a LOUD orange warning,
    # distinct from a plain "couldn't check".
    any_searched_not_found = any(
        resolve_map.get(rid, {}).get("existence_corroboration") == "searched_not_found"
        for rid in ref_ids)
    # Style axis: only a missing/malformed required element (METADATA) reaches
    # the badge; a pure formatting deviation stays on the style axis.
    from core.style.common import degrades_badge
    style_missing = sorted({d["code"] for rid in ref_ids
                            for d in style_map.get(rid, {}).get("deviations", [])
                            if degrades_badge(d)})
    missing_text = False    # never attempted (no text)
    missing_ref_ids = set()
    rejected_ref_ids = set()       # unread: refused by a deterministic guard
    unread_notes = set()           # notes that only say a cited source was not read
    unstable_pair = False   # terminal without a semantic outcome
    bad_passage = False
    inconclusive_abstract = False  # negative/partial seen only on the abstract
    support_relis = []             # a source whose full text exists (paywall not read)
    isolated_uncertain_seen = False  # unstable pair caused by second-stage judge (giudice 2)
    unstable_terminal_causes = set()
    rejected_causes = set()        # source text rejected by a deterministic guard
    low_reliability_negatives = set()  # negative verdict on a weak text basis
    low_support_bases = set()
    judged_ref_ids = set()         # sources with a conclusive semantic verdict
    verdicts = set()               # (outcome, assurance) of every recorded verdict
    abstract_contradiction = False  # a contradiction read on an abstract
    fulltext_contradiction = False
    terminal_causes_by_pair = terminal_causes_by_pair or {}
    for rid in ref_ids:
        v = crediting_result(crediting_by_pair, claim["id"], rid)
        if v is None:
            pair = (claim["id"], rid)
            cause = terminal_causes_by_pair.get(pair)
            if cause in _DETERMINISTIC_GUARD_TERMINAL_CAUSES:
                # Support was never assessed: the source text was refused before
                # any jury, which is NOT ASSESSABLE, not a semantic uncertainty.
                rejected_causes.add(str(cause))
                rejected_ref_ids.add(rid)
            elif pair in attempted_pairs or cause:
                unstable_pair = True
                if cause:
                    unstable_terminal_causes.add(str(cause))
                if pair in isolated_uncertain or cause == "isolated_uncertain":
                    isolated_uncertain_seen = True
            else:
                missing_text = True
                missing_ref_ids.add(rid)
            continue
        out = v.get("outcome")
        # Deterministic reinterpretation (no model prompt): a negative/partial outcome
        # seen ONLY on the abstract is NOT conclusive if the full text exists (e.g.
        # paywalled, not read) — the data may be in the unread text. If instead the
        # full text does NOT exist (conference abstract), the abstract IS the source
        # and the outcome remains conclusive.  Under ``maximum_fallback`` the abstract
        # is only a provisional basis: support read on it is not conclusive either.
        ft_exists = resolve_map.get(rid, {}).get("fulltext_exists")
        on_abstract = v.get("scope") in ("abstract_only", "abstract_fallback")
        verdict = (out, v.get("assurance"))
        if abstract_read_inconclusive(out, v.get("scope"), ft_exists, accuracy):
            inconclusive_abstract = True
            verdicts |= {verdict} if is_unconfirmed(*verdict) else set()  # for its note only
            continue  # does not count as a hard negative or as support
        verdicts.add(verdict)
        low_basis = v.get("low_reliability_basis")
        if low_basis and out in ("off_topic", "contradicts"):
            # A preview snippet or an externally corroborated text cannot
            # establish that the cited work does not support the claim.
            low_reliability_negatives.add(str(low_basis))
            continue
        if low_basis and out in ("supports", "partial"):
            low_support_bases.add(str(low_basis))
        judged_ref_ids.add(rid)
        if out == "contradicts" and not is_unconfirmed(out, v.get("assurance")):
            if on_abstract:
                abstract_contradiction = True
            else:
                fulltext_contradiction = True
        outcomes.append(out)
        if out == "non_decidable":
            notes.append("semantic outcome unresolved (non_decidable)")
        if out in ("supports", "partial"):
            support_relis.append(v.get("reliability", "medium"))
        if out in ("supports", "partial", "related", "contradicts") and not v.get("passage_verified"):
            bad_passage = True

    unconfirmed = unconfirmed_notes(verdicts)
    notes += unconfirmed
    # Every hard reason is reported, not only the first one found.
    hard_notes = []
    if any_fab:
        hard_notes.append("DOI/PMID resolves to a different work (possibly wrong DOI)"
                          if any_mismatch else "source unresolved (possible fabrication)")
    if any_retracted:
        hard_notes.append("RETRACTED source")
    # Any documented contradiction is hard, whatever another source's
    # unconfirmed contradiction says (as in the HTML overview).
    if abstract_contradiction or fulltext_contradiction:
        hard_notes.append(
            "a source contradicts the claim (judged on its abstract only)"
            if abstract_contradiction and not fulltext_contradiction
            else "a source contradicts the claim"
        )
    # Hard fail only when EVERY cited source was judged and is genuinely extraneous
    # (off-topic). A claim whose sources are on-topic but individually unsupportive
    # ("related") is a softer warning, not a fabrication-grade failure; so is one
    # with a cited source that was never conclusively judged.
    # A source read only on its abstract may still address the claim: it is
    # never judged on adequate text, so it also blocks the hard finding.
    all_off_topic = bool(outcomes) and all(o == "off_topic" for o in outcomes)
    unjudged_count = len(set(ref_ids) - judged_ref_ids)
    if all_off_topic and not unjudged_count and not inconclusive_abstract:
        hard_notes.append("no source addresses the claim (sources are off-topic)")
    if hard_notes:
        return "fail", "; ".join(hard_notes)
    if "contradicts" in outcomes:
        return "warn", "; ".join(["a source may contradict the claim", *unconfirmed])
    if unstable_pair:
        if unstable_terminal_causes:
            for cause in sorted(unstable_terminal_causes):
                if cause == "isolated_uncertain":
                    notes.append("uncertain verification (isolated_uncertain: isolated "
                                 "evidence insufficient)")
                else:
                    notes.append(f"uncertain verification (terminal cause: {cause})")
        elif isolated_uncertain_seen:
            notes.append("uncertain verification (isolated_uncertain: isolated evidence "
                         "insufficient)")
        else:
            notes.append("terminal verification without a semantic outcome")
    if all_off_topic and unjudged_count:
        notes.append(f"judged sources off-topic; {unjudged_count} not assessable")
    for cause in sorted(rejected_causes):
        notes.append(f"support NOT ASSESSABLE — {guard_cause_phrase(cause)}")
        if cause in UNREAD_GUARD_TERMINAL_CAUSES:
            unread_notes.add(notes[-1])
    for basis in sorted(low_reliability_negatives):
        notes.append(f"inconclusive ({basis}, low reliability)")
    pending_ocr_refs = missing_ref_ids.intersection(unreadable_ref_ids)
    any_extraction_suspect = any(rid in extraction_suspect_refs for rid in ref_ids)
    if pending_ocr_refs:
        notes.append("full text FOUND but UNREADABLE (scanned/no OCR): source NOT checked — OCR pending")
        unread_notes.add(notes[-1])
    if missing_ref_ids - pending_ocr_refs:
        notes.append("support NOT ASSESSABLE (source text unavailable)")
        unread_notes.add(notes[-1])
    if any_unresolved:
        notes.append(IDENTITY_UNCONFIRMED_NOTE)
    if inconclusive_abstract:
        notes.append("inconclusive: only the abstract was read (the full text was not retrieved)")
    if any_title_warn:
        notes.append(TITLE_MISMATCH_NOTE)
    if any_searched_not_found:
        notes.append("⚠️ book not found in OpenLibrary or Google Books "
                     "(existence not corroborated — possible fabrication, verify manually)")
    # On-topic but none substantiates the claim: surface it as guidance (not a hard fail).
    if any(o == "related" for o in outcomes) and not any(
            o in ("supports", "partial") for o in outcomes):
        notes.append("sources are on-topic but none substantiate the claim")
    if bad_passage:
        notes.append("quoted passage not verified")
    if any_extraction_suspect and (unstable_pair or bad_passage):
        notes.append("quote failures may be extraction artifacts, not manuscript problems")
    if style_missing:
        notes.append("reference lacks a required element (" + ", ".join(style_missing) + ")")
    # Support only from an attributed preview snippet cannot be green.
    only_indirect = support_relis and all(r == "low" for r in support_relis)
    if only_indirect and low_support_bases - {"preview snippet"}:
        notes.insert(0, "support only from low-reliability text ("
                     + ", ".join(sorted(low_support_bases)) + ")")
    elif only_indirect:
        notes.insert(0, "indirect/preview support only (low reliability)")
    if unstable_pair and not outcomes and not inconclusive_abstract:
        return "unstable", "; ".join(notes)
    if outcomes and all(o == "non_decidable" for o in outcomes):
        return "unstable", "; ".join(notes) or "semantic outcome unresolved (non_decidable)"
    # The note of an accepted verdict accompanies a badge, it never decides one.
    overruled = overruled_notes(verdicts)
    if overruled and ("partial" in outcomes or notes):
        notes = (notes or ["partial support"]) + overruled
    if "partial" in outcomes or notes:
        aggregated = _aggregate_badge(
            (aggregate_effect_by_claim or {}).get(claim["id"]), "partial" in outcomes,
            notes, unread_notes, missing_ref_ids | rejected_ref_ids, cites, set_caveats,
        )
        if aggregated is not None:
            return aggregated
        return "warn", "; ".join(notes) or "partial support"
    if outcomes and any(o == "supports" for o in outcomes):
        return "ok", "; ".join(["supported", *overruled])
    return "unstable", "no semantic verification outcome"


def _aggregate_badge(effect, partial, notes, unread_notes, unread_ref_ids, cites, caveats):
    """Badge once the citation-group set decision applies, or None to keep warn.

    Applies only to a warn from partial support whose notes, if any, only say
    that a cited source was not read or that a source's identity is not
    confirmed. A set judged as supporting is green only without such notes;
    with them it is mixed and the asterisk names each one. ``mixed_unread``
    needs the unread sources seen here to be exactly those of the set
    decision. A request without a valid matching decision adds its "not
    verified as a set" note to the warn.
    """
    if effect is None or not partial or any(
            note not in unread_notes and note not in _SET_CAVEAT_NOTES for note in notes):
        return None

    def labels(refs):
        return ", ".join(dict.fromkeys(
            c.get("marker_raw") if c.get("ref_number") is None else f"[{c['ref_number']}]"
            for c in cites if c.get("ref_id") in refs))

    set_supported = (effect.effect == "promote" and not unread_ref_ids) or (
        effect.effect == "mixed_unread" and unread_ref_ids
        and set(effect.unread_ref_ids) == set(unread_ref_ids))
    if set_supported:
        stars = []
        if unread_ref_ids:
            word = "source" if len(unread_ref_ids) == 1 else "sources"
            stars.append(f"{word} {labels(unread_ref_ids)} not read")
        if "identity_unconfirmed" in caveats:
            stars.append(f"identity of {labels(caveats['identity_unconfirmed'])} "
                         "not automatically confirmed")
        if "title_mismatch" in caveats:
            stars.append(f"title of {labels(caveats['title_mismatch'])} "
                         "does not fully match the DOI")
        if not stars:
            return "ok", "supported as a set (set decision across the cited sources)"
        read = " by the sources read" if unread_ref_ids else ""
        return "mixed", f"supported as a set{read} (set decision); * " + "; ".join(stars)
    if effect.note:
        return "warn", "; ".join([*notes, effect.note]) if notes else f"partial support; {effect.note}"
    return None
