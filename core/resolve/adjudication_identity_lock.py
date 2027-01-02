#!/usr/bin/env python3
# core/resolve/adjudication_identity_lock.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolved-identity lock rule for bibliographic adjudication."""

from __future__ import annotations

from .evidence.publisher_uri import (_PUBLISHER_NATIVE_URI_QUERY_CONTRACT, _PUBLISHER_NATIVE_URI_VALIDATED_VIA)
from .matching.profiles import (_crossref_terminal_numeric_title_range_result_supported, _metadata_candidate_has_source_spanned_definite_locator_conflict, _pubmed_titled_coordinate_profile_supported, _pubmed_titleless_coordinate_profile_supported, is_unique_same_work_correction_candidate)
from typing import (Any)
from .adjudication_doi import (_has_bound_declared_doi_coordinate_proof, _independent_biomedical_identifier_corroboration, _is_crossref_same_work_correction, _normalized_doi)


def _resolved_identity_is_locked(
    ref: dict[str, Any],
    evidence: dict[str, Any],
    result: dict[str, Any],
    attempts: list[dict[str, Any]] | None = None,
) -> bool:
    """Require identity evidence beyond a provider's transport-level status."""
    metadata_match = result.get("metadata_match") or evidence.get("metadata_match")
    metadata_match = metadata_match if isinstance(metadata_match, dict) else {}
    if (
        result.get("ordinal_conflict")
        or result.get("metadata_conflict")
        or metadata_match.get("ordinal_conflict")
        or metadata_match.get("metadata_conflict")
    ):
        return False

    basis = evidence.get("resolution_basis") or result.get("resolution_basis")
    resolved_identifier = result.get("resolved_identifier")
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "datacite:publisher_linked_pdf_relation"
    ):
        from .evidence.published_edition import (
            publisher_linked_pdf_relation_admission_is_valid,
        )

        return publisher_linked_pdf_relation_admission_is_valid(
            ref, result, attempts,
        )
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:arxiv_published_journal_unit_certificate"
    ):
        from .providers import arxiv as arxiv_provider

        return arxiv_provider._published_relation_proof_is_valid(
            ref, result, attempts,
        )
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:generic_article_locator_role_certificate"
    ):
        from .providers import crossref_metadata

        return crossref_metadata._crossref_generic_article_locator_relock(
            ref, evidence, result, attempts,
        )
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:ambiguous_title_journal_boundary_certificate"
    ):
        from .providers import crossref_metadata

        return crossref_metadata._crossref_ambiguous_boundary_relock(
            ref, result, attempts,
        )
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:registered_coordinate_certificate"
    ):
        if (
            result.get("status") != "resolved"
            or result.get("via") != "crossref_metadata"
            or basis != "metadata_search"
            or resolved_identifier.get("type") != "doi"
            or not _normalized_doi(result.get("doi"))
            or _normalized_doi(result.get("doi"))
            != _normalized_doi(resolved_identifier.get("value"))
        ):
            return False
        proof = metadata_match.get("registered_coordinate_certificate")
        if not isinstance(proof, dict):
            return False
        from .providers.crossref_metadata import (
            _crossref_metadata_match_profile,
            _crossref_registered_titled_coordinate_certificate,
        )

        candidate_msg = {
            "DOI": result.get("doi"),
            "type": result.get("work_type"),
            "title": [result.get("matched_title")],
            "author": [{"family": name} for name in result.get("matched_authors") or ()],
            "published": {"date-parts": [[metadata_match.get("matched_year")]]},
            "container-title": [metadata_match.get("matched_venue")],
            "ISSN": proof.get("candidate_issns"),
        }
        fields = {
            "container": "container-title", "volume": "volume", "issue": "issue",
            "article_page_range": "page", "article_locator": "page",
            "elocator": "article-number", "article_number": "article-number",
        }
        for comparison in metadata_match.get("coordinate_comparisons") or ():
            if not isinstance(comparison, dict):
                continue
            field = fields.get(comparison.get("kind"))
            if field:
                value = comparison.get("matched_value")
                candidate_msg[field] = [value] if field == "container-title" else value
        recomputed_profile = _crossref_metadata_match_profile(ref, candidate_msg)
        profile_fields = (
            "title_overlap", "score", "author_match", "year_match",
            "year_mismatch_plausible", "matched_first_author", "cited_first_author",
            "matched_year", "matched_venue", "venue_overlap",
            "coordinate_comparisons", "ordinal_conflict", "metadata_conflict",
        )
        if any(
            recomputed_profile.get(field) != metadata_match.get(field)
            for field in profile_fields
        ):
            return False
        return _crossref_registered_titled_coordinate_certificate(
            ref,
            candidate_msg,
            recomputed_profile,
            stored_proof=proof,
        ) is not None
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == _PUBLISHER_NATIVE_URI_VALIDATED_VIA
    ):
        # This reserved marker is justified only by its own retained proof;
        # a failed revalidation must not fall through to a generic DOI lock.
        if not (
            result.get("status") == "resolved"
            and result.get("via") == "publisher_native_uri_metadata"
            and basis == "metadata_search"
            and not ref.get("doi")
            and resolved_identifier.get("type") == "doi"
            and _normalized_doi(resolved_identifier.get("value"))
            and (
                not result.get("doi")
                or _normalized_doi(result.get("doi"))
                == _normalized_doi(resolved_identifier.get("value"))
            )
        ):
            return False
        selected_doi = _normalized_doi(resolved_identifier.get("value"))
        try:
            from . import service as resolve_service
        except ImportError:  # direct execution
            import service as resolve_service

        native_uri_attested = any(
            isinstance(attempt, dict)
            and attempt.get("via") == "publisher_native_uri_metadata"
            and attempt.get("status") == "resolved"
            and _normalized_doi(attempt.get("doi")) == selected_doi
            and isinstance(attempt.get("identity_search"), dict)
            and attempt["identity_search"].get("query_contract")
            == _PUBLISHER_NATIVE_URI_QUERY_CONTRACT
            and attempt["identity_search"].get("completion") == "complete"
            and attempt["identity_search"].get("outcome") == "compatible_identity"
            and resolve_service._publisher_native_uri_proof_is_valid(
                ref, result, attempt, selected_doi,
                metadata_match if metadata_match else None,
            )
            for attempt in attempts or ()
        )
        direct_crossref_validated = any(
            isinstance(attempt, dict)
            and attempt.get("via") == "identifier_validation:crossref"
            and attempt.get("status") == "resolved"
            and attempt.get("identifier_type") == "doi"
            and _normalized_doi(attempt.get("identifier_value")) == selected_doi
            for attempt in attempts or ()
        )
        return native_uri_attested and direct_crossref_validated
    if basis != "metadata_search":
        if basis == "doi" and not metadata_match and (
            evidence.get("has_searchable_title") or ref.get("title")
        ) and not _has_bound_declared_doi_coordinate_proof(ref, result, attempts):
            return False
        return True

    # A registry-validated identifier discovered from an admitted metadata
    # candidate locks that candidate's identity, but does not erase cited-field
    # discrepancies (notably a wrong publication year).
    if _is_crossref_same_work_correction(result):
        candidate_msg = {
            "author": [{"family": author} for author in result.get("matched_authors") or ()],
            "published": {"date-parts": [[metadata_match.get("matched_year")]]},
            "container-title": [metadata_match.get("matched_venue")],
        }
        for comparison in metadata_match.get("coordinate_comparisons") or ():
            if comparison.get("kind") == "volume":
                candidate_msg["volume"] = comparison.get("matched_value")
            elif comparison.get("kind") == "container":
                candidate_msg["container-title"] = [comparison.get("matched_value")]
        if is_unique_same_work_correction_candidate(
            ref, candidate_msg, result.get("matched_title"), metadata_match,
        ):
            return True
    identifiers = result.get("identifiers")
    if (
        result.get("status") == "resolved"
        and result.get("via") == "crossref_metadata"
        and isinstance(resolved_identifier, dict)
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("validated_via")
        == "crossref:complete_coordinate_certificate"
        and _normalized_doi(result.get("doi"))
        and _normalized_doi(result.get("doi"))
        == _normalized_doi(resolved_identifier.get("value"))
    ):
        from .providers.crossref_metadata import (
            _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY,
            _TITLELESS_NATIVE_VENUE_COMPOSITION_KEY,
            _crossref_titleless_coordinate_certificate,
        )

        selected_scope_proof = metadata_match.get(
            _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY,
        )
        retained_scope_proofs = []
        for attempt in attempts or ():
            attempt_identifier = (
                attempt.get("resolved_identifier")
                if isinstance(attempt, dict) else None
            )
            attempt_profile = (
                attempt.get("metadata_match")
                if isinstance(attempt, dict) else None
            )
            if (
                not isinstance(attempt, dict)
                or attempt.get("status") != "resolved"
                or attempt.get("via") != "crossref_metadata"
                or not isinstance(attempt_identifier, dict)
                or attempt_identifier.get("validated_via")
                != "crossref:complete_coordinate_certificate"
                or _normalized_doi(attempt.get("doi"))
                != _normalized_doi(result.get("doi"))
                or not isinstance(attempt_profile, dict)
                or _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY not in attempt_profile
            ):
                continue
            attempt_scope_proof = attempt_profile[
                _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY
            ]
            if not isinstance(attempt_scope_proof, dict):
                return False
            retained_scope_proofs.append(attempt_scope_proof)
        if retained_scope_proofs and selected_scope_proof not in retained_scope_proofs:
            return False

        # Recheck the direct record's full tuple against source spans. A
        # composed-venue witness reconstructs only its native short title;
        # matched_venue remains the primary container and the comparison row
        # retains the provider's original container result.
        candidate_msg = {
            "DOI": result.get("doi"), "type": result.get("work_type"),
            "title": [result.get("matched_title")],
            "author": [{"family": name} for name in result.get("matched_authors") or ()],
            "published": {"date-parts": [[metadata_match.get("matched_year")]]},
        }
        venue_composition = metadata_match.get(
            _TITLELESS_NATIVE_VENUE_COMPOSITION_KEY,
        )
        if isinstance(venue_composition, dict):
            candidate_msg["short-container-title"] = [
                venue_composition.get("native_short"),
            ]
        elif isinstance(selected_scope_proof, dict) and isinstance(
            selected_scope_proof.get("direct_native_record_snapshot"), dict,
        ):
            # An NLM-scoped certificate keeps the registered short title in its
            # direct record snapshot, which the first check below revalidates.
            short_titles = selected_scope_proof["direct_native_record_snapshot"].get(
                "short-container-title",
            )
            if isinstance(short_titles, list):
                candidate_msg["short-container-title"] = short_titles
        fields = {
            "container": "container-title", "volume": "volume", "issue": "issue",
            "article_page_range": "page", "article_locator": "page",
            "elocator": "article-number", "article_number": "article-number",
        }
        for comparison in metadata_match.get("coordinate_comparisons") or ():
            if not isinstance(comparison, dict):
                continue
            field = fields.get(comparison.get("kind"))
            if field:
                value = comparison.get("matched_value")
                candidate_msg[field] = [value] if field == "container-title" else value
        if (
            _crossref_titleless_coordinate_certificate(ref, candidate_msg, metadata_match)
            and _crossref_titleless_coordinate_certificate(ref, candidate_msg)
        ):
            return True
    if (
        result.get("status") == "resolved"
        and result.get("via") == "pubmed_citation_match"
        and (
            _pubmed_titleless_coordinate_profile_supported(ref, metadata_match)
            or _pubmed_titled_coordinate_profile_supported(ref, metadata_match)
        )
        and isinstance(resolved_identifier, dict)
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("validated_via") == "pubmed_citation_match"
        and isinstance(identifiers, dict)
        and _normalized_doi(resolved_identifier.get("value"))
        and _normalized_doi(resolved_identifier.get("value"))
        == _normalized_doi(identifiers.get("doi"))
        and str(result.get("pmid") or "").strip().isdigit()
        and str(identifiers.get("pmid") or "").strip()
        == str(result.get("pmid") or "").strip()
    ):
        return True
    selected_doi = (
        _normalized_doi(resolved_identifier.get("value"))
        if isinstance(resolved_identifier, dict)
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("validated_via") == "crossref"
        else ""
    )
    if (
        result.get("status") == "resolved"
        and result.get("resolution_basis") == "metadata_search"
        and not any(ref.get(field) for field in ("doi", "pmid", "isbn"))
        and selected_doi
    ):
        for attempt in attempts or ():
            if (
                isinstance(attempt, dict)
                and attempt.get("via") == "identifier_validation:crossref"
                and attempt.get("status") == "resolved"
                and attempt.get("identifier_type") == "doi"
                and _normalized_doi(attempt.get("identifier_value")) == selected_doi
                and _metadata_candidate_has_source_spanned_definite_locator_conflict(
                    ref,
                    attempt.get("metadata_match"),
                    work_type=attempt.get("work_type"),
                    matched_title=attempt.get("matched_title"),
                )
            ):
                return False
    if (
        isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        and (metadata_match.get("title_overlap") or 0) >= 0.85
        and not (
            metadata_match.get("author_match") is not True
            and (
                (
                    metadata_match.get("year_match") is False
                    and metadata_match.get("matched_year") is not None
                )
                or any(
                    comparison.get("status") == "mismatch"
                    for comparison in metadata_match.get("coordinate_comparisons") or ()
                )
            )
        )
        and (
            metadata_match.get("author_match") is not False
            or not metadata_match.get("matched_first_author")
        )
    ):
        return True
    if _independent_biomedical_identifier_corroboration(result, attempts):
        return True

    if (
        result.get("via") == "arxiv_search"
        and (metadata_match.get("title_overlap") or 0) >= 0.90
        and any(
            isinstance(link, dict)
            and isinstance(link.get("identity_context"), dict)
            and link["identity_context"].get("canonical_host") is True
            and bool((link["identity_context"].get("identifiers") or {}).get("arxiv_id"))
            for link in result.get("fulltext_links") or ()
        )
    ):
        return True
    if (
        result.get("via") == "acl_search"
        and (
            (metadata_match.get("title_overlap") or 0) >= 0.90
            or result.get("identity_basis") == "authoritative_acl_short_title_prefix"
        )
        and any(
            isinstance(link, dict)
            and str(link.get("url") or "").startswith("https://aclanthology.org/")
            for link in result.get("fulltext_links") or ()
        )
    ):
        return True
    if (
        result.get("via") in {
            "jmlr_search", "neurips_search", "tmlr_search", "pmlr_landing",
        }
        and (metadata_match.get("title_overlap") or 0) >= 0.90
        and metadata_match.get("author_match") is True
        and any(
            isinstance(link, dict)
            and isinstance(link.get("identity_context"), dict)
            and link["identity_context"].get("canonical_host") is True
            and link["identity_context"].get("provider") == result.get("via")
            for link in result.get("fulltext_links") or ()
        )
    ):
        # These adapters read publisher-maintained records: the JMLR and NeurIPS
        # catalogues, the cited TMLR OpenReview forum and the cited PMLR page.
        # An exact title/author record plus its canonical document link locks the
        # work even when the citation's year is wrong (JMLR/NeurIPS; tmlr_search
        # and pmlr_landing already require the cited year); the mismatch is
        # retained below as a refutation.
        return True

    # An authoritative catalogue can lock an exact local record without the
    # generic metadata scorer.  Ordinary title-search candidates must pass the
    # same deterministic identity dimensions that selected them.
    confidence = evidence.get("existence_confidence") or result.get("existence_confidence")
    if not metadata_match:
        return confidence == "high"
    overlap = metadata_match.get("title_overlap")
    terminal_range_title_supported = (
        basis == "metadata_search"
        and _crossref_terminal_numeric_title_range_result_supported(ref, result)
    )
    if (
        (not isinstance(overlap, (int, float)) or overlap < 0.85)
        and not terminal_range_title_supported
    ):
        return False
    if evidence.get("has_author") and metadata_match.get("author_match") is not True:
        return False
    if evidence.get("has_year") and metadata_match.get("year_match") is not True:
        return False
    return True
