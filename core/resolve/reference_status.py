#!/usr/bin/env python3
# core/resolve/reference_status.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reference check-completion, synthetic-risk and status-tag helpers."""

import re
from collections.abc import Iterable

try:
    from . import providers as resolver_modules
    from .dblp_edition import full_author_list_matches
    from .doi_values import _normalize_doi_value, _reference_work_doi
    from .found_work_agreement import (
        cited_work_contradictions, found_work_contradictions, registered_found_work,
    )
    from .matching.coordinates import _coordinate_value
    from .matching.profiles import _article_coordinate_eligible
    from .matching.titles import TITLE_WARN_MAX
except ImportError:  # direct execution
    from resolve import providers as resolver_modules
    from resolve.dblp_edition import full_author_list_matches
    from resolve.doi_values import _normalize_doi_value, _reference_work_doi
    from resolve.found_work_agreement import (
        cited_work_contradictions, found_work_contradictions, registered_found_work,
    )
    from resolve.matching.coordinates import _coordinate_value
    from resolve.matching.profiles import _article_coordinate_eligible
    from resolve.matching.titles import TITLE_WARN_MAX


METADATA_BORDERLINE_MIN = 0.35  # enough signal to avoid a fabrication tag, not enough to verify

SYNTHETIC_RISK_HIGH_MIN = 5      # plausible scholarly package, no corroboration
SYNTHETIC_RISK_MEDIUM_MIN = 3    # concerning but less complete pattern


def _checks_completed(attempts: list[dict]) -> list[str]:
    checks = []
    for a in attempts:
        via = a.get("via")
        if via and via not in checks:
            checks.append(via)
    return checks


def _has_author(ref: dict) -> bool:
    first_author = ref.get("first_author")
    authors = ref.get("authors")
    if (
        isinstance(first_author, str) and first_author.strip()
        or isinstance(authors, (list, tuple))
        and any(isinstance(author, str) and author.strip() for author in authors)
    ):
        return True
    raw = ref.get("raw_entry") or ""
    return bool(re.match(r"\s*[A-Z][^\W\d_][\w'’.-]+", raw))


def _has_venue(ref: dict) -> bool:
    raw = ref.get("raw_entry") or ""
    return bool(
        _coordinate_value(ref, "container")
        or re.search(r"\bJournal\b|\bJ\.\b|\bPress\b|\bSAGE\b|\bProceedings\b", raw, re.IGNORECASE)
        or re.search(r"\b\d+\s*\(\s*\d+\s*\)\s*[:,]\s*\d", raw)
    )


def _minimum_checks_completed(
    ref: dict, checks: list[str], status: str, attempts: list[dict] | None = None,
) -> bool:
    kind = ref.get("source_kind") or ref.get("source_type") or "unknown"
    authoritative_checks = {
        str(getattr(module, "RESOLVE_NAME", None) or getattr(module, "NAME", ""))
        for module in resolver_modules.authoritative_identifier_capable().values()
        if module.supports(ref)
    }
    if authoritative_checks.intersection(checks):
        return True
    if ref.get("doi"):
        exact_metadata_checks = {
            "crossref",
            "identifier_validation:crossref",
            "identifier_validation:datacite",
        }
        authority_checks = {"doi.org", "identifier_authority:doi.org"}
        if bool(exact_metadata_checks.intersection(checks)) and (
            bool(authority_checks.intersection(checks)) or status != "not_found"
        ):
            return True
        declared_doi = _normalize_doi_value(ref.get("doi"))
        return bool(
            status == "not_found"
            and declared_doi
            and any(
                isinstance(attempt, dict)
                and attempt.get("via") == "doi.org"
                and attempt.get("status") == "not_found"
                and attempt.get("enrichment_only") is not True
                and isinstance(attempt.get("identifiers"), dict)
                and (
                    _normalize_doi_value(attempt["identifiers"].get("doi"))
                    or ""
                ).casefold() == declared_doi.casefold()
                for attempt in attempts or ()
            )
        )
    if ref.get("pmid"):
        return "europepmc" in checks or "pubmed" in checks
    if ref.get("isbn") or kind == "book_like":
        return any(c in checks for c in ("openlibrary", "googlebooks", "openlibrary+googlebooks"))
    if kind == "article_like" or _article_coordinate_eligible(ref):
        return "crossref_metadata" in checks
    if kind in ("report_like", "webpage_like"):
        return bool(ref.get("url"))
    return False


INDEX_ERA_MIN = 2000


def _pre_index_era(ref: dict) -> bool:
    try:
        year = int(str(ref.get("year"))[:4])
    except (TypeError, ValueError):
        return False
    return year < INDEX_ERA_MIN


def _synthetic_reference_risk(ref: dict, status: str, evidence: dict, result: dict) -> dict:
    """Score the LLM-like pattern: plausible scholarly package, no corroboration."""
    if status == "unresolved" or not evidence.get("minimum_checks_completed"):
        return {
            "score": None,
            "band": "not_scored",
            "reason": "checks_incomplete",
            "signals": [],
        }
    if (
        status == "resolved"
        and evidence.get("existence_confidence") == "high"
        and (
            evidence.get("resolution_basis") in ("doi", "pmid", "isbn")
            or resolver_modules.authoritative_identifier_via(result.get("via"))
        )
        and (
            evidence.get("title_overlap") is None
            or evidence.get("title_overlap") >= TITLE_WARN_MAX
        )
    ):
        return {
            "score": 0,
            "band": "none",
            "reason": "strong_identifier_corroborated",
            "signals": ["strong_identifier_corroborated"],
        }
    score = 0
    signals = []

    kind = evidence.get("source_kind")
    indexability = evidence.get("indexability")
    pre_index_era = _pre_index_era(ref)
    mm = evidence.get("metadata_match") or result.get("metadata_match") or {}
    fallback = result.get("identifier_fallback") or evidence.get("identifier_fallback") or {}
    fallback_mm = fallback.get("metadata_match") or {}

    if status in ("not_found", "identifier_mismatch"):
        score += 2
        signals.append("hard_identifier_error")
    if kind == "article_like" and indexability == "high" and not pre_index_era:
        score += 2
        signals.append("high_index_article_like")
    if evidence.get("has_searchable_title") and evidence.get("has_author") and evidence.get("has_year"):
        score += 1
        signals.append("complete_core_bibliography")
    if evidence.get("has_venue"):
        score += 1
        signals.append("venue_or_journal_shape")
    if evidence.get("minimum_checks_completed"):
        score += 1
        signals.append("expected_checks_completed")

    candidate_mm = fallback_mm or mm
    if candidate_mm:
        mismatches = [
            candidate_mm.get("author_match") is False,
            candidate_mm.get("year_match") is False,
            (
                candidate_mm.get("venue_overlap") is not None
                and candidate_mm.get("venue_overlap") < 0.50
            ),
        ]
        if sum(1 for x in mismatches if x) >= 2:
            score += 2
            signals.append("plausible_candidate_bibliographically_incoherent")
        elif candidate_mm.get("score") is not None and candidate_mm.get("score") < METADATA_BORDERLINE_MIN:
            score += 1
            signals.append("best_candidate_below_borderline")
    if result.get("via") == "crossref_metadata" and result.get("status") == "resolved":
        score -= 3
        signals.append("metadata_corroborated")
    if fallback.get("status") == "resolved":
        score -= 3
        signals.append("identifier_fallback_corroborated")
    if indexability == "low" and not _article_coordinate_eligible(ref):
        score -= 3
        signals.append("low_indexability")
    if pre_index_era:
        score -= 3
        signals.append("pre_index_era")
    score = max(0, score)
    if score >= SYNTHETIC_RISK_HIGH_MIN:
        band = "high"
    elif score >= SYNTHETIC_RISK_MEDIUM_MIN:
        band = "medium"
    elif score:
        band = "low"
    else:
        band = "none"
    return {"score": score, "band": band, "signals": signals}


def _reference_status_tag(
    ref: dict, status: str, evidence: dict, result: dict, attempts: Iterable[dict] = (),
) -> tuple[str, str, str]:
    synthetic = evidence.get("synthetic_reference_risk") or {}
    adjudication = evidence.get("bibliographic_adjudication") or {}
    other_work_fields = [
        item.get("field") for item in adjudication.get("refutations") or ()
        if isinstance(item, dict) and item.get("kind") == "identifier_targets_other_work"
        and item.get("field") in {"doi", "pmid", "isbn", "url"}
    ]
    if other_work_fields:
        label = other_work_fields[0].upper()
        if (
            adjudication.get("outcome") == "identified_with_errors"
            and result.get("identifier_error_recovered") is True
        ):
            return "verified_with_identifier_error", "medium", (
                f"the declared {label} is registered to a different work one edit away from "
                f"the corrected {label}; independent metadata corroborates the cited work"
            )
        if other_work_fields[0] == "url":
            return "suspected_fabricated", "high", (
                "the link supplied in the original reference opens a different work"
            )
        return "suspected_fabricated", "high", (
            f"the {label} supplied in the original reference is registered to a different work"
        )
    issue_attestations = evidence.get("issue_attestations") or []
    issue_present = any(item.get("status") in {"complete", "enumerated"}
                        and item.get("target_status") == "present"
                        for item in issue_attestations if isinstance(item, dict))
    issue_absent = any(item.get("status") == "complete"
                       and item.get("target_status") == "absent"
                       for item in issue_attestations if isinstance(item, dict)) and adjudication.get("outcome") == "refuted"
    coordinate_occupied = any(
        item.get("kind") == "coordinate_occupied_by_other_work"
        for item in adjudication.get("refutations") or ()
        if isinstance(item, dict)
    )
    trial_number_error = adjudication.get("outcome") in {"identified_with_errors", "refuted"} and any(
        item.get("kind") == "identifier_not_found" and item.get("field") == "trial"
        for item in adjudication.get("refutations") or ()
        if isinstance(item, dict)
    )
    pre_index_era = _pre_index_era(ref)
    if status in ("not_found", "identifier_mismatch"):
        fallback = result.get("identifier_fallback") or {}
        if (
            (fallback.get("status") == "resolved" or issue_present)
            and adjudication.get("outcome") == "identified_with_errors"
        ):
            return "verified_with_identifier_error", "medium", (
                "strong identifier failed or points elsewhere, but independent metadata "
                "corroborates the source identity"
            )
        if issue_absent:
            return "suspected_fabricated", "high", (
                "the declared identifier is invalid or points elsewhere, no compatible "
                "correction was identified, and the attested complete issue excludes the work"
            )
        mm = fallback.get("metadata_match") or {}
        # A nonexistent DOI is a mere identifier error only when the rest of the
        # citation coincides with the work found.
        nonexistent_doi = status == "not_found" and bool(ref.get("doi"))
        contradicted = cited_work_contradictions(ref, attempts) if nonexistent_doi else []
        found = nonexistent_doi and contradicted == []
        if contradicted is None:
            contradicted = found_work_contradictions(
                ref, registered_found_work(fallback, attempts))
        if found or not contradicted and (mm.get("score") or 0) >= METADATA_BORDERLINE_MIN:
            return "identifier_error_weak_metadata", "medium", (
                "strong identifier failed or points elsewhere; independent metadata is "
                "borderline, so this is not counted as suspected fabrication"
            )
        if _reference_work_doi(ref):
            return "unverified_low_indexability", "low", (
                "identifier is an OUP reference-work DOI with limited resolver coverage"
            )
        search_complete = (
            adjudication.get("check_status") == "complete"
            and adjudication.get("outcome") == "refuted"
            and (contradicted or fallback.get("status") in (None, "unverified", "not_found"))
        )
        # One ladder for every scheme: a declared identifier that does not exist,
        # whose complete search for the cited work found nothing, is a
        # fabrication signal. An incomplete search (provider failure) never is.
        if search_complete and (status == "not_found" or not ref.get("doi")):
            if contradicted and "title" not in contradicted:
                return "suspected_fabricated", "high", (
                    "the declared DOI does not exist and the record found for the cited work "
                    "contradicts the citation: " + ", ".join(contradicted)
                )
            if synthetic.get("band") == "high":
                return "suspected_fabricated", "high", (
                    "hard identifier error plus failed independent corroboration; "
                    "pattern is consistent with a synthetic plausible reference"
                )
            return "suspected_fabricated", "high", (
                "strong identifier failed or points elsewhere, and independent metadata "
                "did not corroborate the source identity"
            )
        if ref.get("doi") and not coordinate_occupied:
            return "identifier_error_unresolved", "unknown", (
                "the declared DOI did not establish the cited work; missing or "
                "incompatible search metadata does not establish fabrication"
            )
        if search_complete:
            return "suspected_fabricated", "high", (
                "strong identifier failed or points elsewhere, and independent metadata "
                "did not corroborate the source identity"
            )
        if adjudication.get("check_status") == "complete":
            return "identifier_error_unresolved", "unknown", (
                "strong identifier failed or could not be tied to the cited work; the "
                "independent search did not single out the cited work"
            )
        return "identifier_error_unresolved", "unknown", (
            "strong identifier failed or points elsewhere; independent corroboration was "
            "not completed"
        )
    if status == "resolved":
        mm = evidence.get("metadata_match") or {}
        if adjudication.get("identity_status") not in {"identified", "identified_with_errors"}:
            return "weak_metadata_match", "low", (
                "a metadata candidate was found, but deterministic identity admission failed"
            )
        # The score floor weighs a title comparison; a titleless citation (score
        # without its title share) admitted by a coordinate certificate has none.
        titleless_certified = not ref.get("title") and str(
            (result.get("resolved_identifier") or {}).get("validated_via") or ""
        ).endswith("_certificate")
        if (result.get("via") == "crossref_metadata"
                and not titleless_certified
                and evidence.get("source_kind") == "article_like"
                and evidence.get("indexability") == "high"
                and mm.get("score") is not None
                and mm.get("score") < 0.55):
            if mm.get("score") >= METADATA_BORDERLINE_MIN:
                return "weak_metadata_match", "low", "metadata candidate is borderline; not counted as suspected fabrication"
            if pre_index_era:
                return "weak_metadata_match", "low", (
                    "title found but citation details uncorroborated before reliable index coverage"
                )
            return "weak_metadata_match", "low", (
                "title candidate found, but its bibliographic identity was not corroborated; "
                "candidate mismatch is not proof that the cited work was fabricated"
            )
        if trial_number_error:
            return "verified_with_identifier_error", "medium", (
                "the cited trial number does not exist in its registry, but independent "
                "metadata corroborates the cited work"
            )
        conf = evidence.get("existence_confidence")
        if conf == "high":
            return "verified", "low", "strong identifier or authoritative resolver confirmed the source"
        return "weakly_verified", "low", "metadata/catalog match found, but identifier-level evidence is absent"
    if status == "unresolved":
        return "unverified", "unknown", "transient resolver/network condition; checks incomplete"
    if status == "unverified":
        if adjudication.get("outcome") == "refuted" and coordinate_occupied:
            return "suspected_fabricated", "high", (
                "no compatible work was reconstructed and recorded bibliographic evidence positively identifies "
                "another work at the cited journal, year, volume, and starting page"
            )
        if issue_absent:
            return "suspected_fabricated", "high", (
                "no compatible work was reconstructed and an attested complete issue "
                "does not contain the cited source"
            )
        if trial_number_error:
            score = (evidence.get("metadata_match") or {}).get("score")
            if score is not None and score >= METADATA_BORDERLINE_MIN:
                return "identifier_error_weak_metadata", "medium", (
                    "the cited trial number does not exist in its registry; independent metadata "
                    "is borderline, so this is not counted as suspected fabrication"
                )
            return "suspected_fabricated", "high", (
                "the cited trial number does not exist in its registry, and independent metadata "
                "did not corroborate the source identity"
            )
        if (evidence.get("source_kind") not in (None, "", "unknown")
                and evidence.get("indexability") in {"low", "medium"}
                and not _article_coordinate_eligible(ref)):
            return "unverified_low_indexability", "low", "source type has weak catalog/index coverage"
        if pre_index_era:
            return "unverified_low_indexability", "low", (
                "published before reliable DOI/index coverage; index absence is not evidence of fabrication"
            )
        if ((evidence.get("source_kind") == "article_like" or _article_coordinate_eligible(ref))
                and evidence.get("minimum_checks_completed")
                and evidence.get("has_searchable_title")
                and evidence.get("has_author")
                and evidence.get("has_year")):
            mm = evidence.get("metadata_match") or {}
            if mm.get("score") is not None and mm.get("score") >= METADATA_BORDERLINE_MIN:
                return "weak_metadata_match", "low", "metadata candidate is borderline; not counted as suspected fabrication"
            return "unverified", "unknown", _elevated_reason(evidence) or (
                "article-like reference remained unverified; recognizing the declared "
                "journal does not prove that its article inventory was exhaustively searched"
            )
        return "unverified", "unknown", _elevated_reason(evidence) or (
            "not enough completed evidence to assign a stronger tag"
        )
    return "unverified", "unknown", "status not classified by evidence tagger"


def _elevated_reason(evidence: dict) -> str | None:
    """The reason of a plain ``unverified`` tag that carries a review-only suspicion.

    An elevated bibliographic suspicion is a yellow review flag: it may explain
    an ``unverified`` tag, but it never selects or changes a tag.
    """
    suspicion = evidence.get("bibliographic_suspicion") or {}
    if suspicion.get("suspicion_level") != "elevated":
        return None
    if suspicion.get("conclusion") == "complete_issue_absence_with_incomplete_identity_checks":
        return (
            "an official complete issue inventory excludes the cited work, "
            "but independent identity checks remain incomplete; this is "
            "an elevated non-diagnostic suspicion, not a fabrication finding"
        )
    if suspicion.get("conclusion") == "complete_year_inventory_absence_with_completed_identity_misses":
        return (
            "the complete Crossref year inventory of the registered journal has no "
            "record at the cited pages and independent identity searches found no "
            "compatible source; this is an elevated non-diagnostic suspicion, not a "
            "fabrication finding"
        )
    return None


def _refine_reference_status_after_admission(
    tag: str, tag_reason: str, *, status: str, identity_state: str,
) -> tuple[str, str]:
    if (
        tag == "weakly_verified"
        and status == "resolved"
        and identity_state in {
            "resolved_strong_declared", "resolved_strong_discovered",
        }
    ):
        return "verified", (
            "an admitted strong identifier confirms the source identity; "
            "it does not confirm every citation detail"
        )
    return tag, tag_reason


_METADATA_SEARCH_VIAS = frozenset({"openreview_search", "openalex_search", "neurips_search"})
DBLP_CORROBORATED_REASON = (
    "DBLP lists this title with the same full author list in the cited edition; "
    "raised from weakly_verified after resolution; no identifier was confirmed"
)


def dblp_corroborated_status(
    result: dict, integrity: object, reference: dict, main_toc_authors,
) -> tuple[str, str] | None:
    """Raise a metadata-search ``weakly_verified`` tag to ``verified`` when the
    unique DBLP main-TOC record of the cited edition lists the same title and
    the same full ordered author list.  Any doubt returns None (tag unchanged)."""
    if not isinstance(result, dict) or not isinstance(integrity, dict) or main_toc_authors is None:
        return None
    if (result.get("reference_status_tag") != "weakly_verified"
            or result.get("status") != "resolved"
            or result.get("via") not in _METADATA_SEARCH_VIAS):
        return None
    evidence = result.get("evidence_profile")
    adjudication = evidence.get("bibliographic_adjudication") if isinstance(evidence, dict) else None
    if not isinstance(adjudication, dict) or adjudication.get("identity_status") != "identified":
        return None
    fields = integrity.get("fields")
    if not isinstance(fields, dict) or any(
        not isinstance(f, dict) or f.get("status") == "mismatch" for f in fields.values()
    ):
        return None
    venue = fields.get("venue") or {}
    provenance = venue.get("provenance") or {}
    if ((venue.get("status"), venue.get("reason")) != ("match", "venue_dblp_confirmed")
            or provenance.get("provider") != "dblp" or not provenance.get("record_value")):
        return None
    if not full_author_list_matches(reference, main_toc_authors):
        return None
    return "verified", DBLP_CORROBORATED_REASON
