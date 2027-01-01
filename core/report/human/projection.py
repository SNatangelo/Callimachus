# core/report/human/projection.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Presentation-neutral projection for the human HTML companion report.

The projection is deliberately built from the run projection, never from the
Markdown report.  It retains canonical codes and raw audit facts; translating
or choosing display labels is a renderer responsibility.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Mapping

from core.app.source_corrections.contracts import report_citations, report_unresolved_corrections
from core.infra.fulltext_absence import abstract_is_ceiling
from core.report.claim_badge_inputs import build_claim_badge_inputs, claim_badge_statuses
from core.report.claim_badge_inputs import set_supported_claims, with_missing_entry_citations
from core.report.private_data import remove_private_data
from core.report.library_reuse import resolution_reuse_date, saved_answers_date, text_reuse_date, texts_unchanged
from core.report.retraction_registry import (
    count_registry_unavailable,
    registry_reinstatement_noted,
)
from core.report.rollup import (
    cited_work_retracted,
    foreign_record_retracted,
    latest_terminal_states,
    retraction_check_expected,
    retraction_check_missing,
    retraction_unverifiable,
)
from core.report.user_source_confirmation import CONFIRMED_TAG
from core.report.verification_projection import pair_totals, select_verification_pair_rows
from core.report.markdown.existence_labels import evidence_confirms_identity, identity_confirmation_withdrawn, shown_verdict
from core.resolve.resolver_coverage import bibliographic_concern, bibliographic_review_labels
from .privacy import sanitize_local_paths
from .projection_credentials import _credential_projection, _label_safe_query_contracts
from .projection_display import _claim_focus, _display_source, _display_title
from .projection_overview import (
    _overview_assessment,
    mark_pairs_without_verdict,
    needs_attention,
    pair_attention,
    pair_low_reliability_basis,
    pair_support_assessability,
)
from .projection_records import (
    JsonValue,
    _attempt_order,
    _candidate_order,
    _event_order,
    _identifier,
    _json_value,
    _records,
    _request_order,
    _required_mapping,
    _sorted_records,
    _without_issue_rosters,
)
from .projection_aggregate import claim_aggregate_blocks
from .projection_secondhand import not_performed_records, secondhand_records
from .projection_remediation import _manual_parse_diagnostics, _remediation_projection
from core.report.markdown.tier_progression import texts_read, with_version_note
from core.report.supplier import with_supplier_name
from .projection_verdicts import (
    _candidate_decision,
    _rejected_jury1_attempts,
    _rejected_jury2_attempts,
    _verdict_provenance,
)

from .projection_credentials import (  # noqa: F401  (names exposed through this module)
    _CREDENTIAL_CHANNELS,
    _CREDENTIAL_COUNT_FIELDS,
    _CREDENTIAL_ROW_FIELDS,
    _CREDENTIAL_TOTAL_FIELDS,
    _CREDENTIAL_WARNING,
    _SAFE_QUERY_CONTRACT_LABELS,
    _empty_credential_projection,
)
from .projection_display import (  # noqa: F401  (names exposed through this module)
    _AFFILIATION_LINE,
    _NAME_LINE,
)
from .projection_records import (  # noqa: F401  (names exposed through this module)
    _STAGE_ORDER,
)
from .projection_verdicts import (  # noqa: F401  (names exposed through this module)
    _model_attribution,
    _protocol_valid_dispatch,
)


@dataclass(frozen=True)
class HumanReportProjection:
    """Immutable wrapper around JSON-serializable human-report facts."""

    value: dict[str, JsonValue]

    def as_dict(self) -> dict[str, JsonValue]:
        """Return a detached JSON-compatible value for rendering or sealing."""
        return _json_value(self.value)


def build_human_report_projection(run_projection: Mapping[str, Any]) -> HumanReportProjection:
    """Build one stable, UI-neutral projection from an authoritative run view."""
    source = _required_mapping(run_projection, "run projection")
    execution = _required_mapping(source.get("execution", {}), "execution")
    debug_mode = execution.get("debug_mode", False)
    debug_labels = execution.get("debug_labels", [])
    if type(debug_mode) is not bool:
        raise ValueError("human report projection debug_mode must be boolean")
    if (
        not isinstance(debug_labels, (list, tuple))
        or any(not isinstance(label, str) or not label for label in debug_labels)
    ):
        raise ValueError("human report projection debug_labels must be nonempty text")
    parse = _required_mapping(source.get("parse_effective"), "parse_effective")
    manuscript = _required_mapping(parse.get("manuscript"), "manuscript")
    claims = _records(parse.get("claims"), "claims")
    references = _records(parse.get("references"), "references")
    correction_unresolved = report_unresolved_corrections(parse)
    citations = with_missing_entry_citations(
        claims, report_citations(parse, correction_unresolved), references)
    table_only_citations = _records(
        parse.get("table_only_citations", []), "table_only_citations"
    )
    resolve_map = _required_mapping(source.get("resolve_map", {}), "resolve_map")
    manifest = _required_mapping(source.get("manifest", {}), "manifest")
    manifest_entries = _records(manifest.get("entries", []), "manifest.entries")
    raw = _required_mapping(source.get("verification_raw", {}), "verification_raw")
    candidates = _records(raw.get("candidates", []), "verification_raw.candidates")
    candidate_events = _records(raw.get("candidate_events", []), "verification_raw.candidate_events")
    requests = _records(raw.get("logical_requests", []), "verification_raw.logical_requests")
    jury1_rejections = _records(raw.get("jury1_rejections", []), "verification_raw.jury1_rejections")
    attempts = _records(raw.get("dispatch_attempts", []), "verification_raw.dispatch_attempts")
    dispatch_events = _records(raw.get("dispatch_events", []), "verification_raw.dispatch_events")
    pair_states = _records(source.get("verification_pair_states", []), "verification_pair_states")
    active_pair_rows = _records(
        source.get("active_verification_pairs", []), "active_verification_pairs"
    )
    verification_rows = _records(
        source.get("verification_projection", []), "verification_projection"
    )
    # Keep the selector's fail-closed scope validation, but retain every scope
    # for the claim-centric report rather than collapsing a claim/source pair.
    selected_pair_rows = select_verification_pair_rows(verification_rows)

    text_availability_by_ref = source.get("current_text_availability_by_ref") or {}
    source_entries_by_ref: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for entry in manifest_entries:
        if isinstance(entry.get("ref_id"), str):
            source_entries_by_ref[entry["ref_id"]].append(entry)
    claims_by_id = {_identifier(record, "id", "claim"): record for record in claims}
    refs_by_id = {_identifier(record, "id", "reference"): record for record in references}
    if len(claims_by_id) != len(claims) or len(refs_by_id) != len(references):
        raise ValueError("human report projection has duplicate claim or reference identifiers")
    claim_display_by_id = {
        claim_id: f"C{claim.get('claim_order') or index}"
        for index, (claim_id, claim) in enumerate(claims_by_id.items(), start=1)
    }
    source_display_by_id = {
        ref_id: _display_source(reference, index)
        for index, (ref_id, reference) in enumerate(refs_by_id.items(), start=1)
    }

    citations_by_claim: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    citations_by_ref: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for citation in citations:
        claim_id = citation.get("claim_id")
        # Link-silent resolved markers deliberately have no claim.  Preserve
        # them in the Parse payload as coverage/provenance, but do not turn
        # them into claim-to-source report edges.
        if claim_id is None and citation.get("provenance") == "link_silent_resolved":
            continue
        claim_id = _identifier(citation, "claim_id", "citation")
        if claim_id not in claims_by_id:
            raise ValueError("human report projection citation references unknown claim")
        ref_id = citation.get("ref_id")
        if ref_id is not None:
            if not isinstance(ref_id, str) or ref_id not in refs_by_id:
                raise ValueError("human report projection citation references unknown source")
            citations_by_ref[ref_id].append(citation)
        citations_by_claim[claim_id].append(citation)

    rows_by_pair: dict[tuple[str, str], Mapping[str, Any]] = {}
    rows_by_pair_scope: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    for row in verification_rows:
        claim_id = _identifier(row, "claim_id", "verification row")
        ref_id = _identifier(row, "ref_id", "verification row")
        if claim_id not in claims_by_id or ref_id not in refs_by_id:
            raise ValueError("human report projection verification row has unknown entity")
        scope = row.get("scope")
        if not isinstance(scope, str) or not scope:
            raise ValueError("human report projection verification scope is invalid")
        key = (claim_id, ref_id, scope)
        if key in rows_by_pair_scope:
            raise ValueError("human report projection has duplicate pair scope rows")
        rows_by_pair_scope[key] = row
    for row in selected_pair_rows:
        rows_by_pair[(row["claim_id"], row["ref_id"])] = row

    claim_order = {claim_id: index for index, claim_id in enumerate(claims_by_id)}
    ref_order = {ref_id: index for index, ref_id in enumerate(refs_by_id)}
    citation_pair_keys = {
        (claim_id, str(citation["ref_id"]))
        for claim_id, entries in citations_by_claim.items()
        for citation in entries if citation.get("ref_id") is not None
    }
    pair_scopes: dict[tuple[str, str], set[str]] = defaultdict(set)
    for state in pair_states:
        claim_id = state.get("claim_id")
        ref_id = state.get("ref_id")
        scope = state.get("scope")
        if (claim_id, ref_id) in citation_pair_keys and isinstance(scope, str) and scope:
            pair_scopes[(claim_id, ref_id)].add(scope)
    for candidate in candidates:
        key = (candidate.get("claim_id"), candidate.get("ref_id"))
        scope = candidate.get("scope")
        if key in citation_pair_keys and isinstance(scope, str) and scope:
            pair_scopes[key].add(scope)
    for request in requests:
        key = (request.get("claim_id"), request.get("ref_id"))
        scope = request.get("scope")
        if key in citation_pair_keys and isinstance(scope, str) and scope:
            pair_scopes[key].add(scope)
    for claim_id, ref_id, scope in rows_by_pair_scope:
        pair_scopes[(claim_id, ref_id)].add(scope)
    pair_keys = sorted(
        (
            (claim_id, ref_id, scope)
            for claim_id, ref_id in citation_pair_keys
            for scope in (sorted(pair_scopes[(claim_id, ref_id)]) or [None])
        ),
        key=lambda item: (
            claim_order[item[0]], ref_order[item[1]], str(item[2] or ""),
        ),
    )
    pair_scope_key_set = set(pair_keys)
    pair_key_set = citation_pair_keys
    active_pair_scope_keys = set()
    for record in active_pair_rows:
        key = (
            _identifier(record, "claim_id", "active pair"),
            _identifier(record, "ref_id", "active pair"),
            _identifier(record, "scope", "active pair"),
        )
        if key not in pair_scope_key_set:
            raise ValueError("human report projection has an unknown active pair scope")
        active_pair_scope_keys.add(key)
    candidate_by_id = {}
    for candidate in candidates:
        candidate_id = _identifier(candidate, "candidate_id", "candidate")
        claim_id = _identifier(candidate, "claim_id", "candidate")
        ref_id = _identifier(candidate, "ref_id", "candidate")
        if claim_id not in claims_by_id or ref_id not in refs_by_id:
            raise ValueError("human report projection candidate has unknown entity")
        if (claim_id, ref_id) not in pair_key_set:
            raise ValueError("human report projection candidate has no citation pair")
        candidate_by_id[candidate_id] = candidate
    if len(candidate_by_id) != len(candidates):
        raise ValueError("human report projection has duplicate candidate identifiers")
    candidates_by_pair: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for candidate in candidates:
        key = (
            _identifier(candidate, "claim_id", "candidate"),
            _identifier(candidate, "ref_id", "candidate"),
            candidate.get("scope") or "",
        )
        if key not in pair_scope_key_set:
            raise ValueError("human report projection candidate has an unknown pair scope")
        candidates_by_pair[key].append(candidate)
    events_by_candidate: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for event in candidate_events:
        candidate_id = _identifier(event, "candidate_id", "candidate event")
        if candidate_id not in candidate_by_id:
            raise ValueError("human report projection candidate event has unknown candidate")
        events_by_candidate[candidate_id].append(event)
    requests_by_id = {}
    requests_by_pair: dict[tuple[str, str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for request in requests:
        request_id = _identifier(request, "logical_request_id", "logical request")
        claim_id = _identifier(request, "claim_id", "logical request")
        ref_id = _identifier(request, "ref_id", "logical request")
        if claim_id not in claims_by_id or ref_id not in refs_by_id:
            raise ValueError("human report projection logical request has unknown entity")
        if (claim_id, ref_id) not in pair_key_set:
            raise ValueError("human report projection logical request has no citation pair")
        scope = request.get("scope") or ""
        if (claim_id, ref_id, scope) not in pair_scope_key_set:
            raise ValueError("human report projection logical request has an unknown pair scope")
        requests_by_id[request_id] = request
        requests_by_pair[(claim_id, ref_id, scope)].append(request)
    if len(requests_by_id) != len(requests):
        raise ValueError("human report projection has duplicate logical request identifiers")
    for candidate in candidates:
        request_id = _identifier(candidate, "origin_logical_request_id", "candidate")
        request = requests_by_id.get(request_id)
        if request is None:
            raise ValueError("human report projection candidate has unknown logical request")
        if (request["claim_id"], request["ref_id"], request.get("scope") or "") != (
            candidate["claim_id"], candidate["ref_id"], candidate.get("scope") or ""
        ):
            raise ValueError("human report projection candidate request has a different pair scope")
    rejections_by_request: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for rejection in jury1_rejections:
        request_id = _identifier(rejection, "logical_request_id", "Jury1 rejection")
        if request_id not in requests_by_id:
            raise ValueError("human report projection Jury1 rejection has unknown logical request")
        rejections_by_request[request_id].append(rejection)
    attempts_by_request: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    attempt_by_id = {}
    for attempt in attempts:
        request_id = _identifier(attempt, "logical_request_id", "dispatch attempt")
        attempt_id = _identifier(attempt, "dispatch_attempt_id", "dispatch attempt")
        if request_id not in requests_by_id:
            raise ValueError("human report projection dispatch attempt has unknown logical request")
        if attempt_id in attempt_by_id:
            raise ValueError("human report projection has duplicate dispatch attempt identifiers")
        attempt_by_id[attempt_id] = attempt
        attempts_by_request[request_id].append(attempt)
    events_by_request: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    events_by_attempt: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for event in dispatch_events:
        request_id = _identifier(event, "logical_request_id", "dispatch event")
        if request_id not in requests_by_id:
            raise ValueError("human report projection dispatch event has unknown logical request")
        attempt_id = event.get("dispatch_attempt_id")
        if attempt_id is not None and (
            not isinstance(attempt_id, str) or attempt_id not in attempt_by_id
        ):
            raise ValueError("human report projection dispatch event has unknown dispatch attempt")
        if attempt_id is not None and attempt_by_id[attempt_id]["logical_request_id"] != request_id:
            raise ValueError("human report projection dispatch event has a mismatched request")
        events_by_request[request_id].append(event)
        if attempt_id is not None:
            events_by_attempt[attempt_id].append(event)

    pair_state_by_pair = latest_terminal_states(pair_states)
    pair_state_by_pair_scope: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    for state in pair_states:
        key = (
            state.get("claim_id"), state.get("ref_id"), state.get("scope") or "",
        )
        if key in pair_state_by_pair_scope:
            raise ValueError("human report projection has duplicate current pair scopes")
        pair_state_by_pair_scope[key] = state

    pairs = []
    for claim_id, ref_id, scope in pair_keys:
        pair_key = (claim_id, ref_id, scope or "")
        pair_candidates = sorted(candidates_by_pair[pair_key], key=_candidate_order)
        for candidate in pair_candidates:
            for event in events_by_candidate[_identifier(candidate, "candidate_id", "candidate")]:
                request_id = (event.get("payload") or {}).get("logical_request_id")
                if isinstance(request_id, str) and request_id not in requests_by_id:
                    raise ValueError("human report projection candidate event has unknown logical request")
        pair_requests = sorted(requests_by_pair[pair_key], key=_request_order)
        request_ids = {request["logical_request_id"] for request in pair_requests}
        pair_rejections = sorted(
            [rejection for request_id in request_ids
             for rejection in rejections_by_request[request_id]],
            key=_event_order,
        )
        pair_attempts = [attempt for request in pair_requests
                         for attempt in sorted(attempts_by_request[request["logical_request_id"]], key=_attempt_order)]
        pair_state = pair_state_by_pair_scope.get(pair_key)
        verification = rows_by_pair_scope.get(pair_key)
        decision = _candidate_decision(
            pair_state, candidate_by_id, requests_by_id=requests_by_id,
            partly_read=[claim_id, ref_id, scope] in (source.get("partly_read_pairs") or []))
        if pair_state is None:
            operational_status = "not_started"
        elif pair_state.get("status") == "open":
            operational_status = (
                "in_progress" if pair_key in active_pair_scope_keys else "waiting"
            )
        else:
            operational_status = pair_state.get("status")
        pairs.append(_json_value({
            "claim_id": claim_id,
            "claim_display_id": claim_display_by_id[claim_id],
            "ref_id": ref_id,
            "scope": scope,
            "source_display_id": source_display_by_id[ref_id]["display_id"],
            "source_display_citation": source_display_by_id[ref_id]["display_citation"],
            "current_text_availability": text_availability_by_ref.get(ref_id),
            "support_assessability": pair_support_assessability(
                verification, text_availability_by_ref.get(ref_id),
            ),
            "low_reliability_basis": pair_low_reliability_basis(
                verification, source_entries_by_ref.get(ref_id),
            ),
            "verification_basis": (
                decision.get("verification_basis") if decision is not None else None
            ),
            "judged_on_opening": verification is not None and [claim_id, ref_id, scope] in (
                source.get("opening_judged_pairs") or []),
            "operational_status": operational_status,
            "verification": verification,
            "pair_state": pair_state,
            "decision": decision,
            "verdict_provenance": _verdict_provenance(
                pair_state,
                candidate_by_id=candidate_by_id,
                events_by_candidate=events_by_candidate,
                requests_by_id=requests_by_id,
                attempts_by_request=attempts_by_request,
                events_by_attempt=events_by_attempt, pair_requests=pair_requests,
            ),
            "rejected_jury2_attempts": _rejected_jury2_attempts(
                pair_candidates,
                events_by_candidate=events_by_candidate,
                requests_by_id=requests_by_id,
                attempts_by_request=attempts_by_request,
                events_by_attempt=events_by_attempt, pair_requests=pair_requests,
            ),
            "rejected_jury1_attempts": _rejected_jury1_attempts(
                pair_rejections,
                requests_by_id=requests_by_id,
            ),
            "candidates": pair_candidates,
            "candidate_events": [event for candidate in pair_candidates
                                 for event in sorted(events_by_candidate[candidate["candidate_id"]], key=_event_order)],
            "logical_requests": pair_requests,
            "jury1_rejections": pair_rejections,
            "dispatch_attempts": pair_attempts,
            "dispatch_events": sorted(
                [event for request_id in request_ids for event in events_by_request[request_id]],
                key=_event_order,
            ),
        }))

    pair_rows = list(rows_by_pair_scope.values())
    silent_pairs = mark_pairs_without_verdict(pairs, source)
    counted_rows = [*pair_rows, *({} for _pair in silent_pairs)]
    outcome_counts, result_counts = pair_totals(counted_rows)
    set_supported = set_supported_claims(source)
    attention = [pair_attention(pair) for pair in pairs if needs_attention(pair, set_supported)]
    for claim_id, entries in citations_by_claim.items():
        for citation in entries:
            if citation.get("ref_id") is None:
                attention.append({
                    "entity": "citation",
                    "claim_id": claim_id,
                    "claim_display_id": claim_display_by_id[claim_id],
                    "reason": "ambiguous" if citation.get("candidate_ref_ids") else "orphan",
                    "citation": citation,
                })
    for occurrence in correction_unresolved:
        if occurrence.get("claim_id") is None:
            attention.append({"entity": "source_correction", "reason": "ambiguous",
                              "occurrence": occurrence})
    concerns_by_ref = {
        ref_id: bibliographic_concern(resolve_map.get(ref_id))
        for ref_id, reference in refs_by_id.items()
    }
    review_labels_by_ref = {
        ref_id: bibliographic_review_labels(
            reference=reference,
            status=(resolve_map.get(ref_id) or {}).get("status"),
            attempts=(resolve_map.get(ref_id) or {}).get("attempts") or [],
            adjudication=(((resolve_map.get(ref_id) or {}).get("evidence_profile") or {}).get(
                "bibliographic_adjudication"
            ) or {}),
            coverage=(((resolve_map.get(ref_id) or {}).get("evidence_profile") or {}).get(
                "resolver_coverage"
            ) or {}),
        )
        for ref_id, reference in refs_by_id.items()
    }
    unidentified_refs = set()
    for ref_id, reference in refs_by_id.items():
        status = (resolve_map.get(ref_id) or {}).get("status")
        concern = concerns_by_ref[ref_id]
        review_labels = review_labels_by_ref[ref_id]
        # A source the user supplied confirms its identity; that clears only the
        # unconfirmed-identity flag, never a concern, review label or retraction.
        identity_unconfirmed = status not in {None, "resolved"} and (
            (resolve_map.get(ref_id) or {}).get("reference_status_tag") != CONFIRMED_TAG
        )
        if identity_unconfirmed or concern is not None or review_labels or (
            resolve_map.get(ref_id) or {}
        ).get("retracted") is True or retraction_check_expected(
            reference, resolve_map.get(ref_id) or {}
        ) or retraction_unverifiable(resolve_map.get(ref_id)):
            display = source_display_by_id[ref_id]
            item = {
                "entity": "source",
                "ref_id": ref_id,
                "source_display_id": display["display_id"],
                "source_display_citation": display["display_citation"],
                "identity_status": status,
            }
            if concern is not None:
                item["bibliographic_concern"] = concern
            if review_labels:
                item["bibliographic_review_labels"] = review_labels
            attention.append(item)
        if identity_unconfirmed:
            unidentified_refs.add(ref_id)
    # The entry of an unidentified source already explains why it has no text.
    attention.extend(
        pair_attention(pair) for pair in silent_pairs if pair["ref_id"] not in unidentified_refs)

    # Keep the source records independently addressable and cross-linked.
    read = texts_read(selected_pair_rows, candidates, requests)
    sources = []
    for ref_id, reference in sorted(
        refs_by_id.items(), key=lambda item: (int(item[1].get("ref_number") or 0), item[0])
    ):
        source_resolution = resolve_map.get(ref_id)
        published_edition_data_contrast = False
        if isinstance(source_resolution, Mapping) and source_resolution.get("published_edition_observation") is not None:
            from core.resolve.evidence.published_edition import (
                edition_data_differ,
                observation_matches_context,
            )

            observation = source_resolution["published_edition_observation"]
            if not observation_matches_context(reference, source_resolution, observation):
                source_resolution = {key: value for key, value in source_resolution.items() if key != "published_edition_observation"}
            else:
                published_edition_data_contrast = edition_data_differ(observation)
        sources.append(_json_value({
            **source_display_by_id[ref_id],
            "reference": reference,
            "resolve": _without_issue_rosters(source_resolution),
            # A usable full text (one the user supplied, say) overrides the record.
            "no_full_text_exists": text_availability_by_ref.get(ref_id) != "fulltext"
            and abstract_is_ceiling(source_resolution or {}, stored_abstract=any(
                row.get("tier") == "abstract" for row in source_entries_by_ref.get(ref_id) or ())),
            "published_edition_data_contrast": published_edition_data_contrast,
            "cited_work_retracted": cited_work_retracted(resolve_map.get(ref_id) or {}),
            "foreign_record_retracted": foreign_record_retracted(resolve_map.get(ref_id) or {}),
            "retraction_check_missing": retraction_check_missing(resolve_map.get(ref_id) or {}),
            "retraction_check_expected": retraction_check_expected(reference, resolve_map.get(ref_id) or {}),
            "retraction_unverifiable": retraction_unverifiable(resolve_map.get(ref_id)),
            "retraction_registry_reinstated": registry_reinstatement_noted(resolve_map.get(ref_id) or {}),
            "saved_answers_date": saved_answers_date(source_resolution),
            "library_reuse": {
                "resolution_checked": resolution_reuse_date(source_resolution),
                "texts_checked": {
                    entry["source_text_id"]: checked
                    for entry in manifest_entries
                    if entry.get("ref_id") == ref_id
                    and (checked := text_reuse_date(entry))
                },
            },
            # Only where the site confirmed a stored page: other runs keep their saved AI summary.
            **texts_unchanged(source_entries_by_ref.get(ref_id), (source.get("fetch_attempts_by_ref") or {}).get(ref_id)),
            "bibliographic_concern": concerns_by_ref[ref_id],
            "bibliographic_review_labels": review_labels_by_ref[ref_id],
            # Only where it differs: an unaffected run keeps its saved AI summary.
            **({"identity_confirmed_automatically": False}
               if identity_confirmation_withdrawn(resolve_map.get(ref_id) or {}, reference) else {}),
            "bibliographic_verdict": shown_verdict(
                resolve_map.get(ref_id), reference=reference, concern=concerns_by_ref[ref_id],
                review_labels=review_labels_by_ref[ref_id],
            ),
            "manifest_entries": _sorted_records(
                [with_supplier_name(with_version_note(e, read)) for e in manifest_entries if e.get("ref_id") == ref_id],
                "source_text_id", "tier",
            ),
            "current_text_availability": (
                (source.get("current_text_availability_by_ref") or {}).get(ref_id)
                or "unknown"
            ),
            "dropped_source_text": (source.get("dropped_source_texts") or {}).get(ref_id),
            "fetch_request_unanswered": ref_id in (source.get("unanswered_fetch_refs") or ()),
            "fetch_attempts": _sorted_records(
                _records((source.get("fetch_attempts_by_ref") or {}).get(ref_id, []), "fetch attempts"),
                "attempt_order", "attempt_id",
            ),
            "claim_ids": sorted({citation["claim_id"] for citation in citations_by_ref.get(ref_id, [])}),
            "claim_display_ids": sorted(
                {claim_display_by_id[citation["claim_id"]] for citation in citations_by_ref.get(ref_id, [])},
                key=lambda display_id: int(display_id[1:]),
            ),
        }))
    claim_aggregates = _records(source.get("claim_aggregates") or [], "claim_aggregates")
    aggregate_by_claim = {}
    if claim_aggregates:
        # The set decision matches only the payload Verify and the Markdown report
        # rebuild: from the same resolve map and manifest, invalidated abstracts
        # removed; effects and claim badge statuses are the Markdown report's.
        badge_inputs = build_claim_badge_inputs(source)
        aggregate_by_claim = claim_aggregate_blocks(
            claim_aggregates, claims, badge_inputs.verified_citations, verification_rows, badge_inputs.resolve_map,
            badge_inputs.entries_by_ref, source.get("accuracy"), pairs, source_display_by_id,
            effects=badge_inputs.aggregate_effect_by_claim,
            claim_statuses=claim_badge_statuses(badge_inputs, claims),
        )
    claims_output = []
    for claim_id, claim in claims_by_id.items():
        claim_pairs = [pair for pair in pairs if pair["claim_id"] == claim_id]
        claims_output.append(_json_value({
            "display_id": claim_display_by_id[claim_id],
            "focus_text": _claim_focus(claim),
            "claim": claim,
            "citations": _sorted_records(citations_by_claim[claim_id], "ref_id", "ref_number"),
            "ref_ids": sorted({str(citation["ref_id"]) for citation in citations_by_claim[claim_id]
                               if citation.get("ref_id") is not None}),
            "aggregate": aggregate_by_claim.get(claim_id),
            "source_display_ids": list(dict.fromkeys(
                pair["source_display_id"] for pair in claim_pairs
            )),
            "pair_ids": [
                {
                    "claim_id": pair["claim_id"],
                    "claim_display_id": pair["claim_display_id"],
                    "ref_id": pair["ref_id"],
                    "scope": pair.get("scope"),
                    "source_display_id": pair["source_display_id"],
                }
                for pair in claim_pairs
            ],
        }))

    table_only_output = []
    for entry in table_only_citations:
        ref_id = entry.get("ref_id")
        display = source_display_by_id.get(str(ref_id), {})
        table_only_output.append(_json_value({
            **entry,
            "source_display_id": display.get("display_id"),
            "source_display_citation": display.get("display_citation"),
        }))

    diagnostics = {
        "manual_parse_adjudication": _manual_parse_diagnostics(
            source.get("manual_parse_adjudication", [])
        ),
        "unreadable": source.get("unreadable", {}),
        "parse_coverage": parse.get("coverage", {}),
    }
    if source.get("legacy") is not None:
        diagnostics["legacy"] = source["legacy"]

    manuscript_output = {
        key: item for key, item in manuscript.items() if key != "input_path"
    }
    manuscript_output["display_title"] = _display_title(
        manuscript,
        source.get("manuscript_text"),
        allow_legacy_inference=source.get("legacy") is not None,
    )
    identity_counts = Counter(
        str((resolve_map.get(ref_id) or {}).get("status") or "unknown")
        for ref_id in refs_by_id
    )
    sources_identity_confirmed = sum(
        evidence_confirms_identity(resolve_map.get(ref_id) or {}) for ref_id in refs_by_id
    ) - sum("identity_confirmed_automatically" in source for source in sources)
    suspected_fabricated = sum(
        (concerns_by_ref[ref_id] or {}).get("level")
        in {"reference_refuted", "high_fabrication_suspicion"}
        for ref_id in refs_by_id
    )
    elevated_bibliographic_suspicion = sum(
        (concerns_by_ref[ref_id] or {}).get("level")
        == "elevated_bibliographic_suspicion"
        for ref_id in refs_by_id
    )
    completed_search_review_labels = sum(
        any(label.get("code") == "not_found_after_completed_searches"
            for label in review_labels_by_ref[ref_id])
        for ref_id in refs_by_id
    )
    coordinate_review_labels = sum(
        any(label.get("code") == "no_compatible_article_at_cited_coordinates"
            for label in review_labels_by_ref[ref_id])
        for ref_id in refs_by_id
    )
    incomplete_bibliographic_source_labels = sum(
        any(label.get("code") == "incomplete_bibliographic_source"
            for label in review_labels_by_ref[ref_id])
        for ref_id in refs_by_id
    )
    hard_identifier_error_labels = sum(
        any(label.get("code") == "hard_identifier_error"
            for label in review_labels_by_ref[ref_id])
        for ref_id in refs_by_id
    )
    sources_retracted = sum(
        cited_work_retracted(resolve_map.get(ref_id) or {}) for ref_id in refs_by_id
    )
    sources_retraction_unchecked = sum(
        retraction_check_missing(resolve_map.get(ref_id) or {}) for ref_id in refs_by_id
    )
    sources_retraction_registry_unavailable = count_registry_unavailable(
        refs_by_id, resolve_map
    )
    manuscript_extract = (parse.get("_debug") or {}).get("extract") or {}
    possible_citations = manuscript_extract.get("possible_citations")
    raised_not_read = manuscript_extract.get("raised_not_read")
    list_notices = manuscript_extract.get("reference_list_notices")
    assessment = _overview_assessment(
        claims_by_id=claims_by_id,
        refs_by_id=refs_by_id,
        citations_by_claim=citations_by_claim,
        rows_by_pair=rows_by_pair,
        resolve_map=resolve_map,
        parse_coverage=parse.get("coverage", {}),
        review_labels_by_ref=review_labels_by_ref,
        text_availability_by_ref=text_availability_by_ref,
        source_entries_by_ref=source_entries_by_ref,
        accuracy=run_projection.get("accuracy"), set_supported=set_supported,
    )
    unbound_corrections = sum(row.get("claim_id") is None for row in correction_unresolved)
    if unbound_corrections:
        assessment["technical_findings"] += unbound_corrections
        if assessment["state"] == "green":
            assessment["state"] = "yellow"

    value = _json_value({
        "schema_version": 2,
        "manuscript": manuscript_output,
        "execution": {
            "debug_mode": debug_mode,
            "debug_labels": list(debug_labels),
        },
        "overview": {
            "claims_total": len(claims),
            "references_total": len(references),
            "references_cited": len(citations_by_ref),
            "citations_total": len(citations),
            "orphan_citations": sum(
                citation.get("ref_id") is None and not citation.get("candidate_ref_ids") for citation in citations
            ),
            "source_correction_unresolved": len(correction_unresolved),
            "pairs_total": len(pair_keys),
            "pairs_completed": sum(bool(row.get("operational_complete")) for row in pair_rows),
            "pairs_by_semantic_outcome": dict(sorted(outcome_counts.items())),
            "pairs_by_result_class": dict(sorted(result_counts.items())),
            "claims_with_crediting_support": sum(
                claim_id in set_supported or any((pair["verification"] or {}).get("crediting") for pair in pairs if pair["claim_id"] == claim_id)
                for claim_id in claims_by_id
            ),
            "source_identity_counts": dict(sorted(identity_counts.items())),
            "sources_identity_confirmed": sources_identity_confirmed,
            "sources_identity_not_automatically_confirmed": (
                len(references) - sources_identity_confirmed
            ),
            "sources_suspected_fabricated": suspected_fabricated,
            "sources_elevated_bibliographic_suspicion": (
                elevated_bibliographic_suspicion
            ),
            "sources_completed_search_review": completed_search_review_labels,
            "sources_coordinate_lookup_review": coordinate_review_labels,
            "sources_incomplete_bibliographic_source": incomplete_bibliographic_source_labels,
            "sources_hard_identifier_error": hard_identifier_error_labels,
            "sources_retracted": sources_retracted,
            "sources_retraction_unchecked": sources_retraction_unchecked,
            **({"possible_citations": possible_citations} if possible_citations else {}),
            **({"raised_not_read": raised_not_read} if raised_not_read else {}),
            **({"reference_list_notices": list_notices} if list_notices else {}),
            "sources_retraction_registry_unavailable": (
                sources_retraction_registry_unavailable
            ),
            "table_only_citations": len(table_only_output),
            "assessment": assessment,
        },
        "remediation": _remediation_projection(assessment, pairs, source),
        "attention": sorted(attention, key=lambda item: (item["entity"], str(item.get("claim_id") or ""), str(item.get("ref_id") or ""))),
        "configuration": {
            "verify_runtime": source.get("verify_runtime", {}),
            "verify_policy": source.get("verify_policy", {}),
            "credentials": _credential_projection(source.get("credential_metrics")),
        },
        "models": source.get("llm_metrics", {"by_provider_model_role": [], "totals": {}}),
        "table_only_citations": table_only_output,
        "source_correction_unresolved": correction_unresolved,
        "sources": sources,
        "claims": claims_output,
        "pairs": pairs,
        "diagnostics": diagnostics,
    })
    if source.get("secondhand_findings"):
        value["secondhand"] = secondhand_records(
            source["secondhand_findings"], claim_display_by_id, source_display_by_id,
        )
    if source.get("secondhand_not_performed"):
        value["secondhand_not_performed"] = not_performed_records(
            source["secondhand_not_performed"], source_display_by_id,
        )
    return HumanReportProjection(
        remove_private_data(
            _json_value(sanitize_local_paths(_label_safe_query_contracts(value))),
            source.get("contact_email"),
        )
    )
