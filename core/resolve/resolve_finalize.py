#!/usr/bin/env python3
# core/resolve/resolve_finalize.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolution finalization and the post-identifier-repair finish."""

import importlib
import hashlib

try:
    from . import result_metadata as _result_metadata, providers as resolver_modules
    from .bibliographic_adjudication import _source_doi_consistent
    from .adjudication_doi import _declared_doi_record_closes_entry, _declared_doi_record_contradicts_citation
    from .adjudication_declared_title import (
        declared_article_doi_cited_as_book, declared_doi_quoted_title_unexplained,
        declared_short_title_uncorroborated,
    )
    from .adjudication_book_membership import membership_status_tag
    from .book_catalog_confirmation import catalogs_were_asked, confirm_book as _confirm_book
    from .adjudication_declared_record import europepmc_doi_other_work
    from .book_chapter_discovery import RecordedSearch, declared_book_part
    from .adjudication_declared_identifier import (
        ARXIV_RELATION_OTHER_WORK, LEGACY_MISMATCH, declared_doi_title_translated,
        declared_identifier_verdict,
    )
    from .providers.arxiv import declared_doi_is_cited_preprint
    from .decision import _metadata_identity_not_admitted, _build_resolution_decision
    from .providers._pubmed import coordinates as _pubmed_coordinates
    from .identifier_fallback import run_identifier_fallback as _run_identifier_fallback
    from .matching.generic_title_terms import shared_terms_are_generic
    from .matching import coordinate_occupant as _occupant
    from .provider_attempts import _append_provider_attempt, _provider_attempt_view
    from .identifier_trace import (
        _resolved_identifier_from_strong_trace, _resolved_identifier_summary,
    )
    from .doi_values import _declared_doi_points_to_journal_container
    from .identifier_repair import _strict_identifier_repair_eligible
    from .reference_status import _refine_reference_status_after_admission, _reference_status_tag
    from .identifier_repair_execution import (
        _continue_identifier_repair, _new_identifier_repair_state,
    )
    from .recovered_content import _issue_member_result, _project_recovered_content
    from .metadata_enrichment import _apply_registry_retraction, _withhold_unadmitted_retraction
    from .title_equivalence import (
        _metadata_result_title_equivalent, _project_bound_title_aliases,
        _final_title_overlap,
    )
    from .evidence_profile import (
        _reference_evidence_profile, _bound_declared_coordinate_candidate,
        _selected_declared_coordinate_proof,
    )
    from .occupancy_variant import title_variant_occupant
    from . import resolver_coverage as _resolver_coverage
except ImportError:  # direct execution
    from resolve import result_metadata as _result_metadata, providers as resolver_modules
    from resolve.bibliographic_adjudication import _source_doi_consistent
    from resolve.adjudication_doi import _declared_doi_record_closes_entry, _declared_doi_record_contradicts_citation
    from resolve.adjudication_declared_title import (
        declared_article_doi_cited_as_book, declared_doi_quoted_title_unexplained,
        declared_short_title_uncorroborated,
    )
    from resolve.adjudication_book_membership import membership_status_tag
    from resolve.book_catalog_confirmation import catalogs_were_asked, confirm_book as _confirm_book
    from resolve.adjudication_declared_record import europepmc_doi_other_work
    from resolve.book_chapter_discovery import RecordedSearch, declared_book_part
    from resolve.adjudication_declared_identifier import (
        ARXIV_RELATION_OTHER_WORK, LEGACY_MISMATCH, declared_doi_title_translated,
        declared_identifier_verdict,
    )
    from resolve.providers.arxiv import declared_doi_is_cited_preprint
    from resolve.decision import _metadata_identity_not_admitted, _build_resolution_decision
    from resolve.providers._pubmed import coordinates as _pubmed_coordinates
    from resolve.identifier_fallback import run_identifier_fallback as _run_identifier_fallback
    from resolve.matching.generic_title_terms import shared_terms_are_generic
    from resolve.matching import coordinate_occupant as _occupant
    from resolve.provider_attempts import _append_provider_attempt, _provider_attempt_view
    from resolve.identifier_trace import (
        _resolved_identifier_from_strong_trace, _resolved_identifier_summary,
    )
    from resolve.doi_values import _declared_doi_points_to_journal_container
    from resolve.identifier_repair import (
        _strict_identifier_repair_eligible,
    )
    from resolve.reference_status import (
        _refine_reference_status_after_admission, _reference_status_tag,
    )
    from resolve.identifier_repair_execution import (
        _continue_identifier_repair, _new_identifier_repair_state,
    )
    from resolve.recovered_content import _issue_member_result, _project_recovered_content
    from resolve.metadata_enrichment import _apply_registry_retraction, _withhold_unadmitted_retraction
    from resolve.title_equivalence import (
        _metadata_result_title_equivalent, _project_bound_title_aliases,
        _final_title_overlap,
    )
    from resolve.evidence_profile import (
        _reference_evidence_profile, _bound_declared_coordinate_candidate,
        _selected_declared_coordinate_proof,
    )
    from resolve.occupancy_variant import title_variant_occupant
    from resolve import resolver_coverage as _resolver_coverage


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")

def _finalize_resolution(
    ref: dict, result: dict, attempts: list[dict], *, enrichment_continuation: dict | None = None,
) -> dict:
    """Apply enrichment and admission to a completed discovery state."""
    if _resolve_module()._is_published_preprint_candidate(ref, result, attempts):
        result = _resolve_module()._promote_validated_identifier(ref, result, attempts)
    coordinate_result_proof_present = (
        isinstance(result, dict) and "coordinate_identity_proof" in result
    )
    coordinate_native_candidate = _bound_declared_coordinate_candidate(
        ref, result, attempts,
    )
    if coordinate_result_proof_present:
        result = dict(result)
        result.pop("coordinate_identity_proof", None)
    doi = _resolve_module()._normalize_doi_value(ref.get("doi"))
    pmid = ref.get("pmid")
    isbn = ref.get("isbn")
    raw_entry = ref.get("raw_entry")
    declared_journal_container_mismatch = _declared_doi_points_to_journal_container(
        ref, result,
    )
    if declared_journal_container_mismatch:
        # Keep the original Crossref response in attempts.  The selected result
        # carries only the declared-identifier error, so enrichment cannot use a
        # journal record's abstract or full-text links as article evidence.
        rejected = result
        result = {
            "status": "identifier_mismatch",
            "via": rejected.get("via"),
            "matched_title": rejected.get("matched_title"),
            "reason": "declared DOI resolves to the journal container, not the cited article",
            "resolution_basis": "doi",
            "existence_confidence": "high",
            "metadata_match": rejected.get("metadata_match"),
        }
    result = _resolve_module()._attest_repository_record(ref, result, attempts)
    result = _resolve_module()._enrich_resolved_metadata(
        ref, result, attempts, continuation=enrichment_continuation,
    )
    if _resolve_module()._is_published_preprint_candidate(ref, result, attempts):
        promoted = _resolve_module()._promote_validated_identifier(ref, result, attempts)
        # A DOI promoted after enrichment is the work's own: check it too.
        result = _apply_registry_retraction(ref, promoted, promoted)
    result = _resolve_module()._annotate_primary_fulltext_links(result)
    # Native candidate proofs stay on the actual provider attempt. Only a
    # proof rebound to the selected strong trace may enter Resolve projections.
    if "coordinate_identity_proof" in result:
        result = dict(result)
        result.pop("coordinate_identity_proof", None)

    status = result["status"]
    resolved_identifier = _resolved_identifier_summary(result) or {}
    candidate_doi = _resolve_module()._normalize_doi_value(result.get("doi"))
    titleless_crossref_certificate = bool(
        status == "resolved"
        and result.get("via") == "crossref_metadata"
        and result.get("resolution_basis") == "metadata_search"
        and resolved_identifier.get("type") == "doi"
        and (
            resolved_identifier.get("validated_via")
            == "crossref:complete_coordinate_certificate"
            or (
                resolved_identifier.get("validated_via")
                == "crossref:generic_article_locator_role_certificate"
                and isinstance(result.get("metadata_match"), dict)
                and isinstance(result["metadata_match"].get(
                    "_crossref_generic_article_locator_certificate"), dict)
                and isinstance(result["metadata_match"][
                    "_crossref_generic_article_locator_certificate"].get("source"), dict)
                and result["metadata_match"][
                    "_crossref_generic_article_locator_certificate"]["source"].get(
                        "source_titleless") is True
            )
        )
        and candidate_doi
        and candidate_doi == _resolve_module()._normalize_doi_value(resolved_identifier.get("value"))
        and _resolve_module()._resolved_identity_is_locked(ref, {}, result, attempts)
    )
    ambiguous_title_journal_crossref_certificate = bool(
        status == "resolved"
        and result.get("via") == "crossref_metadata"
        and result.get("resolution_basis") == "metadata_search"
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("validated_via")
        == "crossref:ambiguous_title_journal_boundary_certificate"
        and candidate_doi
        and candidate_doi == _resolve_module()._normalize_doi_value(resolved_identifier.get("value"))
        and _resolve_module()._resolved_identity_is_locked(ref, {}, result, attempts)
    )
    registered_titled_crossref_certificate = bool(
        status == "resolved"
        and result.get("via") == "crossref_metadata"
        and result.get("resolution_basis") == "metadata_search"
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("validated_via")
        == "crossref:registered_coordinate_certificate"
        and candidate_doi
        and candidate_doi == _resolve_module()._normalize_doi_value(resolved_identifier.get("value"))
        and _resolve_module()._resolved_identity_is_locked(ref, {}, result, attempts)
    )
    arxiv_published_relation_certificate = bool(
        status == "resolved"
        and result.get("via") == "crossref_metadata"
        and result.get("resolution_basis") == "metadata_search"
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("validated_via")
        == "crossref:arxiv_published_journal_unit_certificate"
        and candidate_doi
        and candidate_doi == _resolve_module()._normalize_doi_value(resolved_identifier.get("value"))
        and _resolve_module()._resolved_identity_is_locked(ref, {}, result, attempts)
    )
    publisher_linked_pdf_relation_certificate = bool(
        status == "resolved"
        and result.get("via") == "datacite"
        and result.get("resolution_basis") == "metadata_search"
        and resolved_identifier.get("type") == "doi"
        and resolved_identifier.get("validated_via")
        == "datacite:publisher_linked_pdf_relation"
        and candidate_doi
        and candidate_doi == _resolve_module()._normalize_doi_value(resolved_identifier.get("value"))
        and _resolve_module()._resolved_identity_is_locked(ref, {}, result, attempts)
    )
    # A source-proved titleless certificate compares the complete author/year/
    # venue/volume/locator tuple instead. Its Crossref title remains candidate
    # metadata, not a title found in the citation, so title overlap is inapplicable.
    title_comparison_result = result
    result = _project_bound_title_aliases(ref, result, status=status)
    overlap = (
        None if titleless_crossref_certificate
        else _final_title_overlap(
            ref,
            # A record-bound candidate alias can prevent a false title mismatch
            # without becoming an operative alias or an admitted identifier.
            title_comparison_result
            if status == "resolved" and _metadata_result_title_equivalent(ref, title_comparison_result)
            else result,
            raw_entry,
        )
    )
    flag = None if titleless_crossref_certificate else _resolve_module().title_flag(overlap)
    # A partial overlap resting on words every paper of the field shares ("placebo",
    # "lung", "cancer") does not confirm a declared DOI: the cited title is another work.
    if flag == "warn" and doi and status == "resolved" and shared_terms_are_generic(
            title_comparison_result.get("matched_title"), raw_entry, ref.get("title")):
        overlap, flag = 0.0, "mismatch"
    # A titleless citation has no title to mismatch: when the exact declared-
    # DOI record explains every word of the entry, the entry denotes it.
    declared_record_closes_entry = bool(
        status == "resolved" and flag == "mismatch" and doi
        and _declared_doi_record_closes_entry(ref, title_comparison_result)
    )
    # The exact declared PMID/ISBN record is judged like a declared DOI record:
    # the legacy title flag stands unless the record agrees, contradicts or
    # leaves the cited title uncorroborated (None keeps the legacy rule).
    identifier_record_verdict = (
        declared_identifier_verdict(ref, title_comparison_result, overlap)
        if status == "resolved" and not doi and (pmid or isbn) else None
    )
    title_translated = bool(status == "resolved" and doi
                            and declared_doi_title_translated(ref, title_comparison_result))
    if title_translated and flag is None and overlap is None:
        # Titles in two scripts, or of a few words, have no words to compare: the
        # language evidence below is what says why they differ.
        flag = "mismatch"
    declared_record_closes_entry = (
        declared_record_closes_entry or identifier_record_verdict == "agrees"
        or title_translated
    )
    coordinate_identity_proof = (
        _selected_declared_coordinate_proof(
            ref, result, attempts,
            native_candidate=coordinate_native_candidate,
            overlap=overlap, flag=flag,
            coverage_article_lookups=None,
            coverage_payloads=None,
        )
        if status == "resolved" and not declared_journal_container_mismatch
        else None
    )
    if coordinate_identity_proof is not None:
        result["coordinate_identity_proof"] = coordinate_identity_proof
    # Shared title words are not identity: the declared-DOI record is another
    # work when the parsed authors or two cited coordinates contradict it, or
    # when a citation in book form declares a journal article's DOI.
    # A chapter cited with its own book's DOI is not another work; it is the book's
    # content only when discovery finds its own record in the book (search reused below).
    chapter_search = RecordedSearch(_resolve_module()._identifier_fallback_search)
    declared_book_of_cited_part, book_membership = declared_book_part(
        ref, title_comparison_result, attempts, search=chapter_search,
    ) if status == "resolved" and doi and coordinate_identity_proof is None else (None, None)
    declared_record_contradicted = bool(
        status == "resolved" and doi and flag != "mismatch"
        and coordinate_identity_proof is None and declared_book_of_cited_part is None
        and (
            _declared_doi_record_contradicts_citation(ref, title_comparison_result)
            or declared_short_title_uncorroborated(ref, title_comparison_result)
            or declared_article_doi_cited_as_book(ref, title_comparison_result)
            or europepmc_doi_other_work(ref, attempts) is not None
        )
    ) or identifier_record_verdict in {"contradicted", "uncorroborated"}
    # A title-search or arXiv-relation match whose author and coordinates are the
    # cited ones but whose title the graded rule reads as another work corroborates
    # nothing (TeX-damaged titles keep their raw-entry overlap and stay the cited work).
    graded_other_work = bool(
        status == "resolved" and not (doi or pmid or isbn)
        and coordinate_identity_proof is None and not result.get("validated_via")
        and _occupant.search_match_names_other_work(
            ref, result.get("metadata_match"), result.get("matched_title"),
            _resolve_module().title_overlap,
        )
    )
    # The arXiv relation certificate proves the DOI of the arXiv record's journal
    # unit, not that the cited title names that work: a cited title the graded
    # rule reads as another work keeps no shield, whether or not the parser read
    # the first author.  Nor is a declared
    # arXiv DOI of the arXiv ID the entry prints, which names that same work.
    relation_title_names_other_work = bool(
        arxiv_published_relation_certificate
        and (not (doi or pmid or isbn) or declared_doi_is_cited_preprint(ref))
        and _occupant.record_relation(ref, result.get("metadata_match") or {},
                                      result.get("matched_title"), _resolve_module().title_overlap)
        == "other_work"
    )
    # Title vs cited entry comparison: applicable only when the service resolved and
    # returned a title. A clear mismatch downgrades 'resolved' to 'identifier_mismatch'
    # a partial mismatch stays 'resolved' + yellow warning.
    # A trial resolved by its registration id is identified by that strong id, not
    # by title: citations often give only the id, so a title mismatch against the
    # citation text is meaningless and must not downgrade the resolution.
    if (
        status == "resolved"
        and declared_book_of_cited_part != "corroborated"
        and not result.get("trial_registration")
        and (
            # Parse read no title, and the entry quotes one that is not the record's: no
            # coordinate proof or certificate vouches for a title the entry does not print.
            declared_doi_quoted_title_unexplained(ref, title_comparison_result)
            or ((flag == "mismatch" or declared_record_contradicted or graded_other_work
                 or declared_book_of_cited_part == "uncorroborated"
                 or bool(relation_title_names_other_work and doi))
                and coordinate_identity_proof is None
                and not registered_titled_crossref_certificate
                and not ambiguous_title_journal_crossref_certificate
                and (not arxiv_published_relation_certificate
                     or graded_other_work or relation_title_names_other_work)
                and not publisher_linked_pdf_relation_certificate
                and not declared_record_closes_entry)
        )
    ):
        if doi or pmid or isbn:
            status = "identifier_mismatch"
            if not doi:
                # Carry why a PMID/ISBN record was downgraded: only a
                # contradicted record (or the legacy title flag) is another
                # work; an uncorroborated one falls through to the ladder.
                result = dict(result, declared_identifier_verdict=(
                    identifier_record_verdict or LEGACY_MISMATCH))
            elif relation_title_names_other_work:
                result = dict(result, declared_identifier_verdict=ARXIV_RELATION_OTHER_WORK)
        else:
            # There is no identifier here for a title mismatch to contradict.  The
            # citation declared none, so this resolution came from searching on the
            # title — and a title search that lands on the wrong work is an
            # unverified reference, not a hard identifier error.  Calling it one
            # spends a fabrication warning, and the fallback search behind it, on a
            # reference that never claimed an identifier in the first place: seven
            # of the nine such verdicts in the corpus are book title searches.
            #
            # Rebuilt rather than merely restatused, following the sibling guard
            # above: the matched work is not the cited one, so its abstract and
            # links must not travel on as if they described the citation.
            status = "unverified"
            result = {
                "status": "unverified",
                "via": result.get("via"),
                "matched_title": result.get("matched_title"),
                "reason": ("title search matched a different work, and the citation "
                           "declares no identifier for it to contradict"),
                "resolution_basis": result.get("resolution_basis"),
                "existence_confidence": "low",
                "metadata_match": result.get("metadata_match"),
            }
    if status in {"not_found", "identifier_mismatch"} and _source_doi_consistent(ref) is False:
        # The attempted parsed DOI is not the DOI carried by the source text.
        # Keep that lookup in attempts; its failure says nothing about the
        # original reference's DOI, which has not been checked.
        status = "unresolved"
        result = dict(result, status=status, reason=(
            "parsed DOI differs from the source DOI; original identifier remains unchecked"
        ))
    identifier_check = None
    coverage_article_lookups: list[dict] = []
    coverage_payloads: list[dict] = []
    # A match that, but for the first author the parser missed, names the
    # cited work or a title variant holds the cited coordinates: none is accused.
    if status == "unverified" and not (graded_other_work and _occupant.search_match_held_without_author(
        ref, result.get("metadata_match"), result.get("matched_title"), _resolve_module().title_overlap,
    )):
        correction = _pubmed_coordinates.pubmed_coordinate_correction_search(
            ref,
            citation_match=_resolve_module()._pubmed_citation_match,
            normalize_doi=_resolve_module()._normalize_doi_value,
        )
        if correction is not None:
            if correction.get("status") == "resolved":
                # A work selected after the registry checks gets its own, before
                # its attempt row is written, so the row records the checked work.
                correction = _apply_registry_retraction(ref, dict(correction), correction)
            _append_provider_attempt(
                attempts, _resolve_module()._without_ecitmatch_audit(correction),
            )
            if correction.get("status") == "resolved":
                result = correction
                status = "resolved"
                overlap = _resolve_module().title_overlap(result.get("matched_title"), raw_entry)
        if status == "unverified":
            try:
                authority = _resolver_coverage.coverage_authority(ref)
            except Exception as exc:
                # A configured journal authority that cannot be read leaves the
                # closed-world checks unfinished: record it, never accuse.
                authority = None
                _append_provider_attempt(attempts, {
                    "status": "unresolved",
                    "via": "journal_authority",
                    "reason": f"journal authority lookup failed: {type(exc).__name__}: {exc}",
                })
            lookup_candidate = None
            if authority is not None:
                for lookup in resolver_modules.article_lookups(ref, authority):
                    body, media_type = lookup.pop("body"), lookup.pop("media_type")
                    lookup_candidate = lookup.pop("candidate", None) or lookup_candidate
                    lookup.pop("rule_version", None)
                    response_sha = hashlib.sha256(body.encode()).hexdigest() if isinstance(body, str) else None
                    coverage_article_lookups.append({**lookup, "response_sha256": response_sha})
                    if response_sha is not None:
                        coverage_payloads.append({"sha256": response_sha, "media_type": media_type, "body": body})
            occupancy = _pubmed_coordinates.pubmed_coordinate_occupancy_search(
                ref,
                lookup_candidate or correction,
                citation_match=_resolve_module()._pubmed_citation_match,
                normalize_doi=_resolve_module()._normalize_doi_value,
                allow_authorless=not bool(coverage_article_lookups),
            )
            if occupancy is not None:
                _append_provider_attempt(
                    attempts, _resolve_module()._without_ecitmatch_audit(occupancy),
                )
            # Registry-owned positive occupancy adapters are independent of
            # PubMed.  Their negative and operational outcomes remain attempts;
            # a complete-inventory absence is only a review-only finding.
            for occupancy in resolver_modules.occupy_coordinates(ref):
                _append_provider_attempt(attempts, occupancy)
            variant = title_variant_occupant(attempts)
            if variant is not None:
                # The occupant is the cited work named with a title error: it
                # exists (yellow title warning), it is not another work.
                # Identity stays unadmitted, so its identifiers are not used.
                result = variant
                status = "resolved"
                overlap = _resolve_module().title_overlap(result.get("matched_title"), raw_entry)
                flag = "warn"
    if status in ("not_found", "identifier_mismatch"):
        identifier_check = {"status": status, "reason": result.get("reason"), "fallback_attempted": False}
    # A chapter cited with its book's DOI that discovery refused stays unverified.
    if status in ("not_found", "identifier_mismatch") and declared_book_of_cited_part != "uncorroborated":
        if _strict_identifier_repair_eligible(ref):
            state = _new_identifier_repair_state(
                ref, result, attempts, status=status, raw_entry=raw_entry,
                titleless_crossref_certificate=titleless_crossref_certificate,
                coverage_article_lookups=coverage_article_lookups,
                coverage_payloads=coverage_payloads,
                declared_journal_container_mismatch=declared_journal_container_mismatch,
                overlap=overlap, flag=flag, identifier_check=identifier_check,
                first_search=chapter_search.recorded(ref),
            )
            return _continue_identifier_repair(state)

        return _run_identifier_fallback(
            ref, result, attempts, search=chapter_search,
            context={
                "status": status, "raw_entry": raw_entry,
                "titleless_crossref_certificate": titleless_crossref_certificate,
                "coverage_article_lookups": coverage_article_lookups,
                "coverage_payloads": coverage_payloads,
                "declared_journal_container_mismatch": declared_journal_container_mismatch,
                "overlap": overlap, "flag": flag, "identifier_check": identifier_check,
                "book_membership": book_membership,
            },
        )

    return _finish_resolution_after_identifier_repair(
        ref, result, attempts, status=status, raw_entry=raw_entry,
        titleless_crossref_certificate=titleless_crossref_certificate,
        coverage_article_lookups=coverage_article_lookups,
        coverage_payloads=coverage_payloads,
        declared_journal_container_mismatch=declared_journal_container_mismatch,
        overlap=overlap, flag=flag, identifier_check=identifier_check,
        book_membership=book_membership,
    )


def _finish_resolution_after_identifier_repair(
    ref: dict, result: dict, attempts: list[dict], *, status: str,
    raw_entry: str | None, titleless_crossref_certificate: bool,
    coverage_article_lookups: list[dict], coverage_payloads: list[dict],
    declared_journal_container_mismatch: bool, overlap: float | None,
    flag: str | None, identifier_check: dict | None, book_membership: dict | None = None,
) -> dict:
    """Finish Resolve after the once-only enrichment and repair prefix."""
    issue_attestations = ([] if result.get("identifier_error_recovered")
                          else _resolve_module()._issue_attestation_checks(ref, status))
    if issue_attestations:
        result["issue_attestations"] = issue_attestations
        for attestation in issue_attestations:
            if attestation.get("status") == "incomplete":
                attempts.append({"status": "unresolved", "via": attestation["provider"],
                                 "reason": attestation.get("reason")})
            if (attestation.get("status") in {"complete", "enumerated"}
                    and attestation.get("target_status") == "present"):
                issue_candidate = _issue_member_result(ref, attestation)
                if issue_candidate is None:
                    continue
                # A member selected or recovered here gets its own registry
                # check, before its attempt row is written.
                member = _apply_registry_retraction(ref, dict(issue_candidate), issue_candidate)
                _append_provider_attempt(attempts, dict(member))
                if status == "unverified":
                    result = dict(member)
                    result["issue_attestations"] = issue_attestations
                    status = "resolved"
                    overlap = _resolve_module().title_overlap(result.get("matched_title"), raw_entry)
                    flag = _resolve_module().title_flag(overlap)
                else:
                    result = _project_recovered_content(result, member, ref, attempts)
                    result["issue_attestations"] = issue_attestations
                    if result.get("identifier_error_recovered") is True:
                        result["identifiers"] = dict(issue_candidate.get("identifiers") or {})
                        result["metadata_match"] = issue_candidate.get("metadata_match")
                break

    result = _project_bound_title_aliases(ref, result, status=status)
    if result.get("matched_title_aliases") and not titleless_crossref_certificate:
        overlap = _final_title_overlap(ref, result, raw_entry)
        flag = _resolve_module().title_flag(overlap)
    prov = _result_metadata._resolution_provenance(ref, result)
    meta = _result_metadata._meta_subset(result)
    if (status in ("not_found", "identifier_mismatch", "unresolved")
            and not result.get("identifier_error_recovered")):
        # Keep raw provider output in attempts for audit, but never expose it
        # as corroborated application evidence after a failed/weak resolution.
        # The one exception is a coherent same-work title match recovered above
        # after a hard identifier error: its content is kept (the reference stays
        # flagged verified_with_identifier_error, not clean-resolved).
        meta["abstract"] = None
        meta.pop("abstract_via", None)
    evidence = _reference_evidence_profile(ref, result, status, attempts, overlap, prov,
                                            coverage_article_lookups, coverage_payloads)
    if titleless_crossref_certificate:
        best_candidate = evidence.get("best_candidate")
        if isinstance(best_candidate, dict):
            best_candidate["title_overlap"] = None
    adjudication = evidence.get("bibliographic_adjudication") or {}
    admitted = adjudication.get("identity_status") in {"identified", "identified_with_errors"}
    if not admitted and status in {"resolved", "unverified"} and not catalogs_were_asked(attempts):
        # Discovery asks the catalogs only when no search finds a candidate: a
        # candidate refused here must not hide a book that they hold.
        book = _confirm_book(ref)
        if book is not None:
            _append_provider_attempt(attempts, book)
            if book["status"] == "resolved":
                return _finalize_resolution(ref, book, attempts)
            evidence = _reference_evidence_profile(
                ref, result, status, attempts, overlap, prov,
                coverage_article_lookups, coverage_payloads)
            adjudication = evidence.get("bibliographic_adjudication") or {}
    withhold_retraction = not admitted and _withhold_unadmitted_retraction(
        ref, result, attempts, status=status, basis=prov["resolution_basis"])
    if not admitted:
        _result_metadata._withhold_unadmitted_content(meta, withhold_retraction=withhold_retraction)
    if meta.get("fulltext_availability") is not None:
        evidence = dict(evidence)
        evidence["fulltext_availability"] = meta["fulltext_availability"]
    tag, risk, tag_reason = _reference_status_tag(ref, status, evidence, result, attempts)
    tag, risk, tag_reason = membership_status_tag(book_membership, status, tag, risk, tag_reason)
    recovered_identifier = _resolved_identifier_summary(result) or {}
    recovered_doi = (
        _resolve_module()._normalize_doi_value(recovered_identifier.get("value"))
        if (result.get("identifier_error_recovered") is True
            and str(recovered_identifier.get("type") or "").strip().lower() == "doi"
            and recovered_identifier.get("validated_via"))
        else ""
    )
    declared_doi = _resolve_module()._normalize_doi_value(ref.get("doi"))
    recovered_article_doi = bool(recovered_doi and declared_doi and recovered_doi.casefold() != declared_doi.casefold())
    decision = _build_resolution_decision(
        ref, result, attempts, status=status, via=result.get("via"),
        reference_status_tag=tag, fabrication_risk=risk,
        resolution_basis=prov["resolution_basis"], meta=meta,
        bibliographic_identity_status=adjudication.get("identity_status"),
        evidence_via=result.get("content_via") or result.get("via"),
        withhold_identity=declared_journal_container_mismatch and not recovered_article_doi,
        withhold_retraction=withhold_retraction,
    )
    tag, tag_reason = _refine_reference_status_after_admission(
        tag, tag_reason, status=status,
        identity_state=decision.identity_state,
    )
    # The refine can upgrade to green: the chapter is lowered again.
    tag, risk, tag_reason = membership_status_tag(book_membership, status, tag, risk, tag_reason)
    out = {
        "ref_id": ref["id"],
        "ref_number": ref.get("ref_number"),
        "status": status,
        "via": result.get("via"),
        "matched_title": meta["matched_title"],
        "abstract": meta["abstract"],
        "retracted": meta["retracted"],
        "fulltext_exists": meta["fulltext_exists"],
        "oa_status": meta["oa_status"],
        "work_type": meta["work_type"],
        "fulltext_links": meta["fulltext_links"],
        "title_overlap": overlap,
        "title_flag": flag,
        "resolution_basis": prov["resolution_basis"],
        "existence_confidence": prov["existence_confidence"],
        "reason": result.get("reason"),
        "reference_status_tag": tag,
        "fabrication_risk": risk,
        "tag_reason": tag_reason,
        "evidence_profile": evidence,
        "identifier_check": identifier_check,
        "attempts": attempts,
        "checked_at": _resolve_module().now(),
    }
    if result.get("coordinate_identity_proof") is not None:
        out["coordinate_identity_proof"] = result["coordinate_identity_proof"]
    metadata_identity_not_admitted = _metadata_identity_not_admitted(
        prov["resolution_basis"], adjudication.get("identity_status"),
    )
    if not metadata_identity_not_admitted:
        if result.get("resolved_identifier") is not None:
            out["resolved_identifier"] = result.get("resolved_identifier")
        elif (
            meta.get("matched_title_aliases")
            or meta.get("coordinate_identity_proof") is not None
        ):
            resolved_identifier = _resolved_identifier_from_strong_trace(
                decision,
                status=status,
                resolution_basis=prov["resolution_basis"],
            )
            if resolved_identifier is not None:
                out["resolved_identifier"] = resolved_identifier
        if result.get("identifiers"):
            out["identifiers"] = dict(result["identifiers"])
    if result.get("identifier_error_recovered") is True:
        out["identifier_error_recovered"] = True
    if meta.get("matched_title_aliases"):
        # Same check as the store: an alias whose identifier or record the
        # result does not carry (withheld by admission) belongs to nothing.
        from .evidence.title_records import selected_title_aliases

        aliased = {**out, "matched_title_aliases": meta["matched_title_aliases"]}
        try:
            selected_title_aliases({}, aliased)
        except ValueError:
            pass
        else:
            out = aliased
    if meta.get("selected_metadata_receipt") is not None:
        out["selected_metadata_receipt"] = meta["selected_metadata_receipt"]
    if result.get("title_guard") is not None:
        out["title_guard"] = result.get("title_guard")
    for key in ("matched_authors", "matched_author_records"):
        if meta.get(key) is not None:
            out[key] = meta[key]
    for key in (
        "matched_year", "matched_venue", "matched_volume", "matched_issue",
        "matched_page", "matched_publisher", "matched_url", "matched_journal_abbrev",
        "matched_booktitle", "matched_page_start", "matched_page_end",
        "matched_article_number", "matched_website", "matched_site_name",
        "matched_access_date", "matched_language", "matched_note", "matched_edition",
        "matched_series", "matched_chapter", "matched_publisher_place", "matched_issn",
        "publication_date",
    ):
        if meta.get(key) is not None:
            out[key] = meta[key]
    if meta.get("abstract_via") is not None:
        out["abstract_via"] = meta["abstract_via"]
    if result.get("existence_corroboration") is not None:
        out["existence_corroboration"] = result["existence_corroboration"]
    # Optional advisory metadata: emitted only when present.
    for k in (
        "book_availability",
        "availability_note",
        "fulltext_exists_refined_by",
        "fulltext_availability",
        "auxiliary_fulltext_links",
    ):
        if meta.get(k) is not None:
            out[k] = meta[k]
    if meta.get("oa_declared_status") not in (None, "unknown"):
        out["oa_declared_status"] = meta["oa_declared_status"]
    if meta.get("oa_license_urls"):
        out["oa_license_urls"] = meta["oa_license_urls"]
    out["identity"] = decision.identity.to_dict()
    out["identity_state"] = decision.identity_state
    if (
        status == "resolved"
        and decision.identity.is_strong is True
        and decision.identity_state in {
            "resolved_strong_declared", "resolved_strong_discovered",
        }
        and flag in ("warn", "mismatch")
        and (
            "bibliographic_adjudication" not in evidence
            or adjudication.get("identity_status") in {
                "identified", "identified_with_errors",
            }
        )
    ):
        from .evidence.title_language import build_title_discrepancy

        title_discrepancy = build_title_discrepancy(ref, out)
        if title_discrepancy is not None:
            out["title_discrepancy"] = title_discrepancy
    out["evidence_payload"] = decision.evidence_payload
    if "matched_title_aliases" not in out:
        out["evidence_payload"].pop("matched_title_aliases", None)
    out["retraction"] = decision.retraction
    out["trace"] = decision.trace
    # Identifier-promotion checks append direct validation rows inside
    # core.resolve.decision. Project every attempt again at the returned
    # boundary so those paths share the typed audit DTO used by provider calls.
    out["attempts"] = [
        _provider_attempt_view(attempt) if isinstance(attempt, dict) else attempt
        for attempt in attempts
    ]
    if result.get("published_edition_observation") is not None:
        out["published_edition_observation"] = result["published_edition_observation"]
        out["published_edition_payloads"] = result.get("published_edition_payloads")
    crossref_context = result.get("_registered_doi_venue_context")
    if crossref_context is not None:
        from .evidence.doi_venue_observation import attach_registered_venue_observation

        attach_registered_venue_observation(ref, out, crossref_context)
    if isinstance(companion := result.get("_pmlr_companion_metadata"), dict):
        from .bibliographic_reconciliation import reconcile_bibliographic_metadata

        report = reconcile_bibliographic_metadata(ref, out, pmlr_companion=companion)
        if report["fields"].get("authors", {}).get("reason") == "authors_internal_omission_pmlr_companion":
            out["bibliographic_integrity"] = report
    title_context = result.get("_same_edition_title_context") or crossref_context
    if title_context is not None:
        from .evidence.same_edition_title import attach_same_edition_title_observation

        attach_same_edition_title_observation(ref, out, title_context)
    return out
