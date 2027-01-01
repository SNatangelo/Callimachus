#!/usr/bin/env python3
# core/resolve/evidence_profile.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference evidence profile and declared-coordinate proof helpers."""

import importlib

try:
    from .decision import _build_resolution_decision
    from .reference_status import (
        _checks_completed,
        _has_author,
        _has_venue,
        _minimum_checks_completed,
        _reference_status_tag,
        _synthetic_reference_risk,
    )
    from .doi_values import _normalize_doi_value
    from .identifier_trace import _resolved_identifier_from_strong_trace
    from . import result_metadata as _result_metadata
    from .bibliographic_adjudication import (
        adjudicate_bibliographic_evidence,
        has_unresolved_identity_attempt,
    )
except ImportError:  # direct execution
    from resolve.decision import _build_resolution_decision
    from resolve.reference_status import (
        _checks_completed,
        _has_author,
        _has_venue,
        _minimum_checks_completed,
        _reference_status_tag,
        _synthetic_reference_risk,
    )
    from resolve.doi_values import _normalize_doi_value
    from resolve.identifier_trace import _resolved_identifier_from_strong_trace
    from resolve import result_metadata as _result_metadata
    from resolve.bibliographic_adjudication import (
        adjudicate_bibliographic_evidence,
        has_unresolved_identity_attempt,
    )


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _reference_evidence_profile(ref: dict, result: dict, status: str,
                                attempts: list[dict], overlap, prov: dict,
                                coverage_article_lookups: list[dict] | None = None,
                                coverage_payloads: list[dict] | None = None,
                                *, reused_from_library: bool = False) -> dict:
    _svc = _resolve_module()
    _has_searchable_title = _svc._has_searchable_title
    assess_local_journal = _svc.assess_local_journal
    title_overlap = _svc.title_overlap
    def profile_metadata_match(value):
        if not isinstance(value, dict):
            return value
        return {
            key: item for key, item in value.items()
            if key not in (
                "_publisher_native_uri_proof",
                "_crossref_generic_article_locator_certificate",
            )
        }

    checks = _checks_completed(attempts)
    checks_incomplete = has_unresolved_identity_attempt(attempts)
    best = None
    for a in attempts:
        if a.get("matched_title") or a.get("matched_authors"):
            best = {
                "source": a.get("via"),
                "title": a.get("matched_title"),
                "title_overlap": title_overlap(a.get("matched_title"), ref.get("raw_entry")),
                "metadata_match": profile_metadata_match(a.get("metadata_match")),
                "authors": a.get("matched_authors"),
                "status": a.get("status"),
                "reason": a.get("reason"),
            }
            break
    evidence = {
        "has_identifier": bool(ref.get("doi") or ref.get("pmid") or ref.get("isbn") or ref.get("url")),
        "has_searchable_title": _has_searchable_title(ref),
        "has_author": _has_author(ref),
        "has_year": bool(ref.get("year")),
        "has_venue": _has_venue(ref),
        "source_kind": ref.get("source_kind") or ref.get("source_type") or "unknown",
        "source_type_confidence": ref.get("source_type_confidence") or "unknown",
        "source_type_evidence": ref.get("source_type_evidence") or [],
        "indexability": ref.get("indexability") or "low",
        "checks_completed": checks,
        "minimum_checks_completed": (
            not reused_from_library
            and _minimum_checks_completed(ref, checks, status, attempts)
            and not checks_incomplete
        ),
        "best_candidate": best,
        "resolution_basis": prov.get("resolution_basis"),
        "existence_confidence": prov.get("existence_confidence"),
        "title_overlap": overlap,
        "metadata_match": profile_metadata_match(result.get("metadata_match")),
        "identifier_fallback": result.get("identifier_fallback"),
    }
    if result.get("issue_attestations") is not None:
        evidence["issue_attestations"] = result["issue_attestations"]
    journal_authority = assess_local_journal(ref)
    if journal_authority is not None:
        evidence["journal_authority"] = journal_authority
    from .journal_authority import assess_local_journal_alias
    journal_alias_assessment = assess_local_journal_alias(ref)
    resolved_identifier = result.get("resolved_identifier") if isinstance(result, dict) else None
    if (
        journal_alias_assessment is None
        and isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:ambiguous_title_journal_boundary_certificate"
    ):
        from .providers import crossref_metadata

        journal_alias_assessment = (
            crossref_metadata._crossref_ambiguous_boundary_journal_alias_assessment(
                ref, result, attempts,
            )
        )
    if journal_alias_assessment is not None:
        evidence["journal_alias_assessment"] = journal_alias_assessment
    evidence["bibliographic_adjudication"] = adjudicate_bibliographic_evidence(
        ref, status=status, evidence=evidence, result=result, attempts=attempts,
    )
    if result.get("coordinate_identity_proof") is not None:
        evidence["coordinate_identity_proof"] = result["coordinate_identity_proof"]
    # The recognized journal authority and the article lookups made at its
    # coordinates are recorded for review; they never substitute for identity.
    if status == "unverified" and evidence["bibliographic_adjudication"].get("identity_status") not in {"identified", "identified_with_errors"}:
        from . import resolver_coverage
        try:
            authority = resolver_coverage.coverage_authority(ref)
        except Exception as exc:
            # Resolution already recorded the unreadable authority as an
            # unresolved attempt; the evidence ledger notes it here too.
            authority = None
            evidence["checks_completed"].append(f"coverage_authority_unavailable:{type(exc).__name__}")
        if authority is not None:
            evidence["resolver_coverage"] = {
                "authority": {
                    **authority, "issns": list(authority["issns"]),
                    "authority_hash": resolver_coverage.authority_hash(authority),
                },
                "article_lookups": list(coverage_article_lookups or []),
                "payloads": list(coverage_payloads or []),
            }
    from .resolver_coverage import bibliographic_suspicion
    suspicion = bibliographic_suspicion(
        status=status, attempts=attempts,
        compatible_identity=(
            evidence["bibliographic_adjudication"].get("identity_status")
            in {"identified", "identified_with_errors"}
        ),
        adjudication=evidence["bibliographic_adjudication"],
    )
    if suspicion["suspicion_level"] != "none":
        evidence["bibliographic_suspicion"] = suspicion
    evidence["synthetic_reference_risk"] = _synthetic_reference_risk(
        ref, status, evidence, result)
    return evidence


def _bound_declared_coordinate_candidate(
    ref: dict, result: dict, attempts: list[dict],
) -> dict | None:
    """Return one source-valid direct Crossref proof bound to its real attempt."""
    if (
        not isinstance(result, dict)
        or result.get("status") != "resolved"
        or result.get("via") != "crossref"
        or not _normalize_doi_value(ref.get("doi"))
    ):
        return None
    from .evidence.coordinate_identity import (
        normalize_coordinate_identity_proof,
        validate_declared_doi_coordinate_proof,
    )

    candidates = []
    for attempt in attempts:
        if (
            not isinstance(attempt, dict)
            or attempt.get("status") != "resolved"
            or attempt.get("via") != "crossref"
        ):
            continue
        raw_proof = attempt.get("coordinate_identity_proof")
        if raw_proof is None:
            continue
        try:
            proof = normalize_coordinate_identity_proof(raw_proof)
        except (TypeError, ValueError):
            continue
        if (
            attempt.get("_crossref_native_work_proof") != proof["native_receipt"]
            or _normalize_doi_value(
                proof["native_receipt"].get("requested_doi"),
            ) != _normalize_doi_value(ref.get("doi"))
            or not validate_declared_doi_coordinate_proof(
                proof, ref,
                selected_identifier=proof["selected_identifier"],
            )
        ):
            continue
        candidates.append(proof)
    if len(candidates) != 1:
        return None
    selected = result.get("resolved_identifier")
    if isinstance(selected, dict) and (
        str(selected.get("type") or selected.get("scheme") or "").casefold() != "doi"
        or _normalize_doi_value(selected.get("value"))
        != _normalize_doi_value(ref.get("doi"))
    ):
        return None
    raw_result_proof = result.get("coordinate_identity_proof")
    if raw_result_proof is not None:
        try:
            normalized_result_proof = normalize_coordinate_identity_proof(
                raw_result_proof,
            )
        except (TypeError, ValueError):
            return None
        if normalized_result_proof != candidates[0]:
            return None
    return candidates[0]


def _selected_declared_coordinate_proof(
    ref: dict, result: dict, attempts: list[dict], *,
    native_candidate: dict | None,
    overlap: float | None, flag: str | None,
    coverage_article_lookups: list[dict] | None,
    coverage_payloads: list[dict] | None,
) -> dict | None:
    """Select a bound source proof only for a clean strong identity with title discordance."""
    if (
        flag != "mismatch"
        or result.get("status") != "resolved"
        or result.get("via") != "crossref"
        or result.get("retracted") is True
        or result.get("work_type") != "journal-article"
        or result.get("identifier_error_recovered") is True
        or result.get("metadata_conflict") is True
        or result.get("ordinal_conflict") is True
    ):
        return None
    metadata_match = result.get("metadata_match")
    if isinstance(metadata_match, dict) and (
        metadata_match.get("metadata_conflict") is True
        or metadata_match.get("ordinal_conflict") is True
    ):
        return None
    candidate = native_candidate
    if candidate is None:
        return None
    # Matching coordinates do not explain a title discordance when both titles
    # are positively detected in the same language: a same-language title the
    # record does not carry is a different title, not a translation. An
    # undetermined language refuses nothing and claims no translation.
    # A detector failure decides nothing, so it grants no rescue either.
    from .evidence.title_language import title_discordance_is_same_language
    try:
        same_language = title_discordance_is_same_language(ref, result)
    except RuntimeError:
        return None
    if same_language:
        return None

    provenance = _result_metadata._resolution_provenance(ref, result)
    evidence = _reference_evidence_profile(
        ref, result, "resolved", attempts, overlap, provenance,
        coverage_article_lookups, coverage_payloads,
    )
    adjudication = evidence.get("bibliographic_adjudication") or {}
    if adjudication.get("identity_status") != "identified":
        return None
    tag, risk, _tag_reason = _reference_status_tag(
        ref, "resolved", evidence, result,
    )
    decision = _build_resolution_decision(
        ref, result, attempts,
        status="resolved",
        via=result.get("via"),
        reference_status_tag=tag,
        fabrication_risk=risk,
        resolution_basis=provenance.get("resolution_basis"),
        meta=_result_metadata._meta_subset(result),
        bibliographic_identity_status="identified",
        evidence_via=result.get("content_via") or result.get("via"),
    )
    selected_identifier = _resolved_identifier_from_strong_trace(
        decision,
        status="resolved",
        resolution_basis=provenance.get("resolution_basis"),
    )
    if (
        not isinstance(selected_identifier, dict)
        or str(selected_identifier.get("type") or "").casefold() != "doi"
        or _normalize_doi_value(selected_identifier.get("value"))
        != _normalize_doi_value(candidate["native_receipt"]["requested_doi"])
    ):
        return None
    from .evidence.coordinate_identity import (
        build_declared_doi_coordinate_proof,
        validate_declared_doi_coordinate_proof,
    )

    proof = build_declared_doi_coordinate_proof(
        ref,
        selected_identifier=selected_identifier,
        native_receipt=candidate["native_receipt"],
    )
    if proof is None or not validate_declared_doi_coordinate_proof(
        proof, ref, selected_identifier=selected_identifier,
    ):
        return None
    return proof
