#!/usr/bin/env python3
# core/resolve/recovered_content.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Issue-member recovery and recovered-content projection helpers."""

import importlib

try:
    from .metadata_alias_merge import ENRICHMENT_COPIED_IDENTIFIERS
    from .retraction_basis import flagged_basis
    from .retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH
    from .evidence.fulltext_links import _candidate_identity_context
    from .matching.coordinates import _coordinate_value
    from .bibliographic_adjudication import (
        _declared_doi_other_work,
        _doi_recovery_bibliography_matches,
        _doi_within_one_edit,
        _source_doi_consistent,
    )
    from .doi_values import _identifier_repair_candidate_doi, _normalize_doi_value
    from .adjudication_declared_identifier import ARXIV_RELATION_OTHER_WORK
    from .matching.profiles import _journal_issue_eligible
    from .provider_attempts import _append_provider_attempt
    from . import providers as resolver_modules
except ImportError:  # direct execution
    from resolve.metadata_alias_merge import ENRICHMENT_COPIED_IDENTIFIERS
    from resolve.retraction_basis import flagged_basis
    from resolve.retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH
    from resolve.evidence.fulltext_links import _candidate_identity_context
    from resolve.matching.coordinates import _coordinate_value
    from resolve.bibliographic_adjudication import (
        _declared_doi_other_work,
        _doi_recovery_bibliography_matches,
        _doi_within_one_edit,
        _source_doi_consistent,
    )
    from resolve.doi_values import _identifier_repair_candidate_doi, _normalize_doi_value
    from resolve.adjudication_declared_identifier import ARXIV_RELATION_OTHER_WORK
    from resolve.matching.profiles import _journal_issue_eligible
    from resolve.provider_attempts import _append_provider_attempt
    from resolve import providers as resolver_modules


_PMID_REGISTRY_VIAS = frozenset({"europepmc", "pubmed"})


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _issue_member_result(ref: dict, attestation: dict) -> dict | None:
    """Project a registry-attested issue member as an identity candidate."""
    _svc = _resolve_module()
    _metadata_match_profile = _svc._metadata_match_profile
    order = attestation.get("target_member_order")
    members = attestation.get("members") or []
    if not isinstance(order, int) or isinstance(order, bool) or not 0 <= order < len(members):
        return None
    member = members[order]
    if not isinstance(member, dict):
        return None
    identifiers = {
        key: member.get(key)
        for key in ("doi", "pmid", "pmcid")
        if member.get(key)
    }
    msg = {
        "title": [member.get("title")],
        "author": ([{"family": member.get("first_author")}]
                   if member.get("first_author") else []),
        "published": ({"date-parts": [[member.get("year")]]}
                      if member.get("year") else {}),
        "container-title": [member.get("journal")] if member.get("journal") else [],
        "volume": member.get("volume"),
        "issue": member.get("issue"),
        "page": member.get("locator"),
    }
    metadata_match = _metadata_match_profile(ref, msg, member.get("title"))
    provider = attestation.get("provider")
    url = member.get("url")
    if not url and member.get("pmcid"):
        url = f"https://pmc.ncbi.nlm.nih.gov/articles/{member['pmcid']}/"
    fulltext_links = []
    if url:
        fulltext_links.append({
            "url": url, "content_type": "pdf" if str(url).lower().split("?", 1)[0].endswith(".pdf") else "html",
            "identity_context": {"provider": provider, "provider_record_id": member.get("record_id"),
                                 "canonical_host": True, "canonical_url": url,
                                 "title": member.get("title"), "first_author": member.get("first_author"),
                                 "year": member.get("year"), "identifiers": identifiers},
        })
    return {
        "status": "resolved",
        "via": provider,
        "record_id": member.get("record_id"),
        "matched_title": member.get("title"),
        "matched_authors": ([member.get("first_author")]
                            if member.get("first_author") else []),
        "matched_year": member.get("year"),
        "reason": "work identified in an enumerated issue attestation",
        "resolution_basis": "metadata_search",
        "existence_confidence": "high",
        "metadata_match": metadata_match,
        "identifiers": identifiers,
        "abstract": None,
        "retracted": False,
        "fulltext_exists": True if fulltext_links else "unknown",
        "oa_status": "open" if fulltext_links else "unknown",
        "work_type": "article",
        "fulltext_links": fulltext_links,
    }


def _proceedings_edition_eligible(ref: dict) -> bool:
    """Venue text, year and title suffice to ask an edition-level adapter."""
    return bool(
        isinstance(ref, dict)
        and any(isinstance(ref.get(key), str) and ref[key].strip() for key in ("booktitle", "journal"))
        and str(ref.get("year") or "").strip()
        and isinstance(ref.get("title"), str) and ref["title"].strip()
    )


def _issue_attestation_checks(ref: dict, status: str) -> list[dict]:
    """Invoke every applicable registry adapter through one deterministic boundary."""
    if status not in {"unverified", "not_found", "identifier_mismatch"}:
        return []
    journal_issue = bool(
        _journal_issue_eligible(ref)
        and _coordinate_value(ref, "container") and _coordinate_value(ref, "volume")
    )
    if not (journal_issue or _proceedings_edition_eligible(ref)):
        return []
    return [item for item in resolver_modules.attest_issues(ref)
            if item.get("status") != "not_applicable"]


def _corrected_pmid(correction: dict, attempts: list[dict]) -> str | None:
    """The found work's own PMID: on the correction, or on a PMID-registry record of its DOI."""
    own = correction.get("pmid") or (correction.get("identifiers") or {}).get("pmid")
    if own:
        return str(own)
    doi = str((correction.get("identifiers") or {}).get("doi") or "").casefold()
    pmids = {
        str((item.get("identifiers") or {}).get("pmid") or item.get("pmid") or "")
        for item in attempts or ()
        if isinstance(item, dict) and item.get("status") == "resolved" and doi
        and item.get("via") in _PMID_REGISTRY_VIAS
        and str((item.get("identifiers") or {}).get("doi") or "").casefold() == doi
    } - {""}
    return next(iter(pmids)) if len(pmids) == 1 else None


def _registry_pmid_of_corrected_doi(correction: dict, attempts: list[dict]) -> str | None:
    """The found work's PMID, asking Europe PMC once for its DOI when none is on record.

    A Crossref-found correction carries a DOI and no PMID, so the one-typo test
    of a declared PMID has nothing to compare. Europe PMC's exact-DOI lookup
    (already the provider of the DOI-to-PMID mapping) supplies it; a failed or
    unconfirmed lookup yields None, and the declared PMID is then not corrected.
    """
    own = _corrected_pmid(correction, attempts)
    if own:
        return own
    doi, conflict = _identifier_repair_candidate_doi(correction)
    if conflict or not doi:
        return None
    lookup = _resolve_module()._europepmc(None, doi, None)
    if isinstance(lookup, dict):
        # The lookup decides a status, so it is part of the audit trail either way;
        # it is enrichment of the correction, never a candidate for the citation.
        _append_provider_attempt(attempts, dict(lookup, enrichment_only=True))
    if not isinstance(lookup, dict) or lookup.get("status") != "resolved":
        return None
    identifiers = lookup.get("identifiers") or {}
    found_doi = _normalize_doi_value(identifiers.get("doi"))
    if not found_doi or found_doi.casefold() != doi.casefold():
        return None
    return str(identifiers.get("pmid") or "").strip() or None


def _correction_is_declared_record(ref: dict, result: dict, correction: dict) -> bool:
    """Whether the search re-found the declared PMID record itself (same PMID or DOI).

    Such a correction is the declared record, not another work: a correct
    identifier cited with a translated title is not an identifier of another work.
    """
    declared_pmid = str(ref.get("pmid") or "").strip()
    own_pmid = str(correction.get("pmid") or (correction.get("identifiers") or {}).get("pmid") or "").strip()
    if declared_pmid and own_pmid == declared_pmid:
        return True
    corrected_doi, corrected_conflict = _identifier_repair_candidate_doi(correction)
    declared_doi, declared_conflict = _identifier_repair_candidate_doi(result)
    return bool(
        corrected_doi and declared_doi and not corrected_conflict and not declared_conflict
        and corrected_doi.casefold() == declared_doi.casefold()
    )


def _project_recovered_content(result: dict, correction: dict, ref: dict, attempts: list[dict]) -> dict:
    """Replace wrong-identifier content with the admitted correction's content."""
    _svc = _resolve_module()
    _annotate_primary_fulltext_links = _svc._annotate_primary_fulltext_links
    if _source_doi_consistent(ref) is False:
        return result
    declared_other_work = _declared_doi_other_work(ref, result, attempts)
    # The declared arXiv DOI of another work, like any DOI of another
    # work, is corrected only by a DOI one edit away.
    if declared_other_work or (
        result.get("declared_identifier_verdict") == ARXIV_RELATION_OTHER_WORK
    ):
        corrected_doi, corrected_conflict = _identifier_repair_candidate_doi(correction)
        if corrected_conflict or not _doi_within_one_edit(ref.get("doi"), corrected_doi):
            return result
    declared_record_is_correction = False
    if not ref.get("doi") and result.get("status") == "resolved" and (ref.get("pmid") or ref.get("isbn")):
        from .adjudication_declared_identifier import (
            UNCORROBORATED, declared_pmid_within_one_edit,
        )
        declared_record_is_correction = _correction_is_declared_record(ref, result, correction)
        # The declared PMID/ISBN exists and a contradicted record is another
        # work. Only a PMID one typo from the found work's own PMID is a
        # correction; a valid ISBN cannot be one slip from another (its check
        # digit would fail). An uncorroborated record is not another work, and
        # a search that re-found the declared record itself corrects nothing.
        if not declared_record_is_correction and result.get("declared_identifier_verdict") != UNCORROBORATED:
            if not ref.get("pmid") or ref.get("isbn"):
                return result
            corrected_pmid = _registry_pmid_of_corrected_doi(correction, attempts)
            if not declared_pmid_within_one_edit(ref.get("pmid"), corrected_pmid):
                return result
    assurance = correction
    if ref.get("doi"):
        if not _doi_recovery_bibliography_matches(ref, correction, require_complete=False):
            return result
        if not _doi_recovery_bibliography_matches(ref, correction):
            selected_doi, conflict = _identifier_repair_candidate_doi(correction)
            assurance = next((item for item in attempts
                if not conflict and selected_doi and item.get("status") == "resolved"
                and item.get("via") in {"identifier_validation:crossref", "identifier_validation:datacite"}
                and _normalize_doi_value(item.get("identifier_value")) == selected_doi
                and _doi_recovery_bibliography_matches(ref, item)), None)
            if assurance is None:
                return result
    out = dict(result)
    out["identifier_error_recovered"] = True
    if declared_record_is_correction:
        out["declared_record_is_correction"] = True
    if declared_other_work:
        # Attempt-private title contexts are stripped before adjudication; keep
        # the exact-DOI contradiction so the refutation stays in the audit trail.
        out["declared_doi_other_work"] = dict(declared_other_work)
    out.pop("_selected_crossref_title_context", None)
    # The original result identifies the cited (wrong) identifier.  Its
    # selected-work identifiers must never leak into the recovered fetch path.
    out.pop("resolved_identifier", None)
    out.pop("identifiers", None)
    out.pop(ENRICHMENT_COPIED_IDENTIFIERS, None)  # it described the identifiers above
    projected = _annotate_primary_fulltext_links(dict(correction)) or {}
    correction_identifier = correction.get("resolved_identifier")
    correction_doi = None
    if isinstance(correction_identifier, dict):
        identifier_type = str(correction_identifier.get("type") or "").lower()
        candidate_doi = _normalize_doi_value(correction_identifier.get("value"))
        if (identifier_type == "doi" and candidate_doi
                and correction_identifier.get("validated_via")):
            correction_doi = candidate_doi
    correction_identifiers = correction.get("identifiers")
    if isinstance(correction_identifiers, dict) and correction_identifiers.get("doi"):
        listed_doi = _normalize_doi_value(correction_identifiers.get("doi"))
        if (not correction_doi or not listed_doi
                or listed_doi.casefold() != correction_doi.casefold()):
            correction_doi = None
    out.setdefault("identifier_target_title", result.get("matched_title"))
    out.setdefault("identifier_target_via", result.get("via"))
    out["matched_title"] = projected.get("matched_title")
    if projected.get("matched_title_aliases"):
        out["matched_title_aliases"] = projected["matched_title_aliases"]
    else:
        out.pop("matched_title_aliases", None)
    out["matched_authors"] = projected.get("matched_authors")
    out["content_via"] = projected.get("via")
    out["resolution_basis"] = projected.get("resolution_basis", "metadata_search")
    out["existence_confidence"] = projected.get("existence_confidence", "medium")
    out["metadata_match"] = projected.get("metadata_match")
    if ref.get("doi"):
        out["metadata_match"] = assurance.get("metadata_match")
        author_records = assurance.get("matched_author_records")
        if not author_records:
            author_records = ((assurance.get("_selected_crossref_title_context") or {})
                              .get("scoring_message") or {}).get("author")
        if author_records:
            out["matched_author_records"] = author_records
    out["abstract"] = projected.get("abstract")
    if out["abstract"]:
        out["abstract_via"] = projected.get("abstract_via") or projected.get("via")
    else:
        out.pop("abstract_via", None)
    out["retracted"] = bool(projected.get("retracted", False))
    retraction_basis = flagged_basis(projected)
    # The recovered work's validated DOI gets the same positive-only registry
    # check as a directly resolved work; it never clears a provider's flag.
    if not out["retracted"] and correction_doi:
        out["retracted"] = _resolve_module()._rw.is_retracted(correction_doi) is True
        if out["retracted"]:
            retraction_basis = RETRACTION_BASIS_RETRACTION_WATCH
    if retraction_basis is not None:
        out["retraction_basis"] = retraction_basis
    out["fulltext_links"] = list(projected.get("fulltext_links") or [])
    out["auxiliary_fulltext_links"] = list(
        projected.get("auxiliary_fulltext_links") or []
    )
    out["fulltext_exists"] = projected.get("fulltext_exists", "unknown")
    out["oa_status"] = projected.get("oa_status", "unknown")
    out["work_type"] = projected.get("work_type")
    # A correction can replace fetch identity only when its DOI itself was
    # explicitly validated.  Keep the cited identifier on the parsed reference
    # and in the mismatch evidence; this is solely the selected-work identity.
    if correction_doi:
        out["resolved_identifier"] = {
            "type": "doi",
            "value": correction_doi,
            "validated_via": correction_identifier["validated_via"],
        }
        corrected_title_context = projected.get(
            "_selected_crossref_title_context",
        )
        if (
            isinstance(corrected_title_context, dict)
            and corrected_title_context.get("provider") == "crossref"
            and _normalize_doi_value(corrected_title_context.get("record_id"))
            == correction_doi
        ):
            out["_selected_crossref_title_context"] = corrected_title_context
        if isinstance(correction_identifiers, dict):
            identifiers = {
                key: value for key, value in correction_identifiers.items()
                if key in {"pmid", "pmcid"} and str(value or "").strip()
            }
            listed_doi = _normalize_doi_value(correction_identifiers.get("doi"))
            if listed_doi and listed_doi.casefold() == correction_doi.casefold():
                identifiers["doi"] = correction_doi
            if identifiers:
                out["identifiers"] = identifiers
    for key in (
        "fulltext_availability", "oa_declared_status", "oa_license_urls",
        "book_availability", "availability_note", "fulltext_exists_refined_by",
    ):
        if key in projected:
            out[key] = projected[key]
        else:
            out.pop(key, None)
    return out


def _annotate_primary_fulltext_links(result: dict | None) -> dict | None:
    if not isinstance(result, dict):
        return result
    via = str(result.get("via") or "resolver")
    enriched = dict(result)
    links = []
    for item in result.get("fulltext_links") or []:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row.setdefault("discovered_via", via)
        context = row.get("identity_context")
        if (
            isinstance(context, dict)
            and (
                (context.get("provider") == "crossref_metadata" and context.get("canonical_url"))
                or (context.get("provider") == "openalex" and context.get("provider_record_id"))
            )
        ):
            # Record-specific links also need the independently resolved identity.
            row["identity_context"] = _candidate_identity_context(result, via, row)
        else:
            row.setdefault("identity_context", _candidate_identity_context(result, via, row))
        links.append(row)
    enriched["fulltext_links"] = links
    return enriched
