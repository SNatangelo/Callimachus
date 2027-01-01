# core/resolve/bibliographic_adjudication.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic adjudication of bibliographic identity evidence.

This module classifies what the stored resolver evidence proves.  It never
infers author intent and never turns a failed or incomplete lookup into proof
that a cited work does not exist.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

try:
    from .matching.coordinate_occupant import SHARED_COORDINATE_FINDINGS, cited_work_held
    from .matching.authors import _anchored_metadata_author_conflict
    from .matching.authors import (
        _author_names_equivalent,
        _closed_bibtex_first_author_anchor,
        _first_author_key,
        _fold_author,
    )
    from .evidence.publisher_uri import (
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
        _publisher_literal_article_uri,
    )
    from .matching.profiles import (
        _article_coordinate_eligible,
        _crossref_terminal_numeric_title_range_result_supported,
        _metadata_candidate_has_source_spanned_definite_locator_conflict,
        _pubmed_titleless_coordinate_profile_supported,
        _pubmed_titled_coordinate_profile_supported,
        is_unique_same_work_correction_candidate,
    )
except ImportError:  # direct execution
    from resolve.matching.coordinate_occupant import SHARED_COORDINATE_FINDINGS, cited_work_held
    from resolve.matching.authors import _anchored_metadata_author_conflict
    from resolve.matching.authors import (
        _author_names_equivalent,
        _closed_bibtex_first_author_anchor,
        _first_author_key,
        _fold_author,
    )
    from resolve.evidence.publisher_uri import (
        _PUBLISHER_NATIVE_URI_QUERY_CONTRACT,
        _PUBLISHER_NATIVE_URI_VALIDATED_VIA,
        _publisher_literal_article_uri,
    )
    from resolve.matching.profiles import (
        _article_coordinate_eligible,
        _crossref_terminal_numeric_title_range_result_supported,
        _metadata_candidate_has_source_spanned_definite_locator_conflict,
        _pubmed_titleless_coordinate_profile_supported,
        _pubmed_titled_coordinate_profile_supported,
        is_unique_same_work_correction_candidate,
    )

from .adjudication_declared_identifier import (
    OTHER_WORK_VERDICTS, cited_page_other_work, declared_record_author_refutation,
)
from .adjudication_declared_record import untitled_entry_doi_other_work
from .adjudication_doi import (  # noqa: F401
    _source_doi_consistent,
    _has_bound_declared_doi_coordinate_proof,
    _arxiv_and_crossref_may_be_same_work,
    _declared_doi_other_work,
    _normalized_doi,
    _doi_within_one_edit,
    _selected_result_doi,
    _doi_recovery_bibliography_matches,
    _independent_biomedical_identifier_corroboration,
    _is_crossref_same_work_correction,
)
from .adjudication_coordinate_refutations import (  # noqa: F401
    has_unresolved_identity_attempt,
    _declared_identifier,
    _coordinate_refutations,
    _is_repository_citation_label,
    _citation_claims_publication_unit,
    _source_bound_arxiv_v1_is_cited,
    _selected_datacite_record_is_preprint,
    _year_refutation,
    _anchored_issue_author_conflict,
    occupancy_accusation_supported,
)
from .adjudication_author_refutations import (  # noqa: F401
    _crossref_attempt_doi_urls,
    _selected_crossref_author_profile,
    _selected_datacite_author_profile,
    _anonymous_source_author,
    _openreview_link_note_id,
    _selected_openreview_author_evidence,
    _author_refutation,
    _parse_attested_crossref_author_refutation,
    registered_with_names_swapped,
    _bound_validation_author_refutation,
)
from .adjudication_identity_lock import (  # noqa: F401
    _resolved_identity_is_locked,
)


RULE_VERSION = "bibliographic-adjudication/v12"


def _issue_author_conflict(ref: dict[str, Any], attestation: dict[str, Any], match: Any) -> bool:
    """A whole author list decides; the first author alone needs the author-year anchor."""
    from .found_work_agreement import issue_member_author_conflict

    conflict = issue_member_author_conflict(ref, attestation, match)
    return _anchored_issue_author_conflict(match, ref.get("ay_surname")) if conflict is None else conflict


def adjudicate_bibliographic_evidence(
    ref: dict[str, Any],
    *,
    status: str,
    evidence: dict[str, Any],
    result: dict[str, Any],
    attempts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a versioned verdict derived only from explicit stored evidence."""
    fallback = result.get("identifier_fallback") or evidence.get("identifier_fallback")
    fallback = fallback if isinstance(fallback, dict) else {}
    recovered = result.get("identifier_error_recovered") is True
    source_doi_consistency = _source_doi_consistent(ref)
    source_doi_conflict = source_doi_consistency is False
    doi_target = (
        _declared_doi_other_work(ref, result, attempts)
        if status in {"not_found", "identifier_mismatch"}
        or source_doi_consistency is True else None
    )
    stored_other_work = result.get("declared_doi_other_work")
    if (
        not doi_target and recovered and source_doi_consistency is True
        and isinstance(stored_other_work, dict)
        and isinstance(stored_other_work.get("title"), str)
    ):
        # Projection of a one-typo recovery strips the attempt-private title
        # contexts, so the contradiction found before projection is carried.
        doi_target = {
            "title": stored_other_work["title"],
            "via": stored_other_work.get("via"),
            "source_grounded": True,
        }
    other_work = doi_target if doi_target and doi_target["source_grounded"] else None
    identifier_field, identifier_value = _declared_identifier(ref)
    # A PMID/ISBN whose record the citation contradicts is the identifier of
    # another work, as a DOI is: only a one-typo recovery, or a search that
    # re-found the declared record itself, is not. An uncorroborated record is
    # silence and falls through to the ladder.
    identifier_targets_other_work = bool(
        status == "identifier_mismatch" and identifier_field in {"pmid", "isbn"}
        and result.get("declared_identifier_verdict") in OTHER_WORK_VERDICTS
        and result.get("declared_record_is_correction") is not True
    )
    if other_work is None and identifier_targets_other_work:
        other_work = {
            "title": result.get("identifier_target_title") or result.get("matched_title"),
            "via": result.get("identifier_target_via") or result.get("via"),
            "source_grounded": True,
        }
    # A cited publisher page is the identifier of a reference that prints no
    # DOI, PMID or ISBN; the page of a completely different work refutes it.
    # A failed search ("unresolved") may hide the cited work: no accusation.
    page_other_work = (
        cited_page_other_work(ref, attempts)
        if identifier_field is None and status == "unverified" else None
    )
    if page_other_work is not None:
        other_work = page_other_work
        identifier_field, identifier_value = "url", str(ref.get("url") or "")
    fallback_match = fallback.get("metadata_match")
    fallback_match = fallback_match if isinstance(fallback_match, dict) else {}
    issue_attestations = result.get("issue_attestations") or evidence.get("issue_attestations") or []
    issue_attestations = [item for item in issue_attestations if isinstance(item, dict)]
    present_attestation = next((
        item for item in issue_attestations
        if item.get("status") in {"complete", "enumerated"}
        and item.get("target_status") == "present"
    ), {})
    absent_attestation = next((
        item for item in issue_attestations
        if item.get("status") == "complete"
        and item.get("target_status") == "absent"
    ), {})
    issue_target_present = bool(present_attestation)
    issue_target_absent = bool(absent_attestation)
    recovery_bibliography_supported = not source_doi_conflict and (
        not ref.get("doi") or _doi_recovery_bibliography_matches(ref, result)
    )
    recovered_identifier = result.get("resolved_identifier")
    recovered_doi = (
        recovered_identifier.get("value")
        if isinstance(recovered_identifier, dict)
        and str(recovered_identifier.get("type") or "").lower() == "doi"
        else None
    ) or _selected_result_doi(result)
    typo_recovery = bool(
        other_work and recovered and recovery_bibliography_supported
        and (identifier_field == "pmid" or _doi_within_one_edit(ref.get("doi"), recovered_doi))
    )
    recovered_identity_locked = (not doi_target or typo_recovery) and ((issue_target_present and status != "resolved") or (
        recovered and not (
            fallback.get("ordinal_conflict")
            or fallback.get("metadata_conflict")
            or fallback_match.get("ordinal_conflict")
            or fallback_match.get("metadata_conflict")
        )
    )) and recovery_bibliography_supported
    resolved_identity_locked = not other_work and status == "resolved" and (
        issue_target_present
        or _resolved_identity_is_locked(ref, evidence, result, attempts)
    )
    refutations: list[dict[str, Any]] = []

    # Imported here: provider modules import this package's matching layer.
    from .providers.clinical_trials import (
        NAME as trial_registry, cited_article_not_found, nonexistent_trial_number,
    )
    trial_number = (
        nonexistent_trial_number(ref, attempts) if _declared_identifier(ref)[0] is None else None
    )
    if trial_number is not None:
        refutations.append({
            "kind": "identifier_not_found",
            "field": "trial",
            "cited_value": trial_number,
            "observed_value": None,
            "source": trial_registry,
            "basis": "the trial registry answered that the cited number does not exist",
        })
    if status == "not_found" and identifier_field is not None and not source_doi_conflict:
        refutations.append({
            "kind": "identifier_not_found",
            "field": identifier_field,
            "cited_value": identifier_value,
            "observed_value": None,
            "source": str(result.get("via") or "identifier resolver"),
            "basis": str(result.get("reason") or "authoritative identifier lookup returned not found"),
        })
    elif (other_work and identifier_field in {"doi", "url"}) or identifier_targets_other_work:
        refutations.append({
            "kind": "identifier_targets_other_work",
            "field": identifier_field,
            "cited_value": identifier_value,
            "observed_value": (
                other_work["title"] if other_work else
                result.get("identifier_target_title") or result.get("matched_title")
            ),
            "source": str(
                (other_work["via"] if other_work else
                 result.get("identifier_target_via") or result.get("via"))
                or "identifier resolver"
            ),
            "basis": (
                "the cited publisher page publishes a different work"
                if page_other_work
                else "native metadata for the exact cited DOI contradicts the cited title"
                if other_work and result.get("via") != other_work["via"]
                else str(result.get("reason") or "identifier metadata contradicts the cited work")
            ),
        })

    if issue_target_absent:
        target_order = absent_attestation.get("target_member_order")
        members = absent_attestation.get("members") or []
        observed_title = None
        if (isinstance(target_order, int) and not isinstance(target_order, bool)
                and 0 <= target_order < len(members)
                and isinstance(members[target_order], dict)):
            observed_title = members[target_order].get("title")
        cited_scope = ", ".join(
            value for value in (
                str(absent_attestation.get("cited_container") or "").strip(),
                f"volume {absent_attestation.get('cited_volume')}"
                if absent_attestation.get("cited_volume") else "",
                f"issue {absent_attestation.get('cited_issue')}"
                if absent_attestation.get("cited_issue") else "",
            ) if value
        )
        refutations.append({
            "kind": "absent_from_complete_issue",
            "field": "issue_inventory",
            "cited_value": cited_scope,
            "observed_value": observed_title,
            "source": str(absent_attestation.get("provider") or "complete issue archive"),
            "basis": str(
                absent_attestation.get("completeness_basis")
                or "complete issue inventory does not contain the cited work"
            ),
        })

    # Coordinate contradictions are admissible only after identity is locked by
    # a successful resolution or by a separately corroborated correction.
    locked_match = None
    locked_source = str(result.get("via") or "resolver")
    if resolved_identity_locked:
        locked_match = result.get("metadata_match") or evidence.get("metadata_match")
    elif recovered_identity_locked:
        locked_match = result.get("metadata_match") or evidence.get("metadata_match")
        locked_source = str(
            result.get("content_via") or result.get("via") or "correction search"
        )
    refutation_match = locked_match
    resolved_identifier = result.get("resolved_identifier")
    registered_titled_coordinate_lock = bool(
        resolved_identity_locked
        and result.get("via") == "crossref_metadata"
        and result.get("resolution_basis") == "metadata_search"
        and isinstance(resolved_identifier, dict)
        and resolved_identifier.get("validated_via")
        == "crossref:registered_coordinate_certificate"
    )
    if registered_titled_coordinate_lock and isinstance(locked_match, dict):
        # The NLM/ISSN certificate explains only the exact cited-container to
        # primary-Crossref-container mismatch. Preserve that source evidence,
        # while excluding it from bibliographic refutation.
        refutation_match = dict(locked_match)
        refutation_match["coordinate_comparisons"] = [
            row for row in locked_match.get("coordinate_comparisons") or ()
            if not (
                isinstance(row, dict)
                and row.get("kind") == "container"
                and row.get("status") == "mismatch"
            )
        ]
    refutations.extend(_coordinate_refutations(refutation_match, source=locked_source))
    year_refutation = _year_refutation(
        ref,
        locked_match,
        source=locked_source,
        result=result,
        attempts=attempts,
    )
    if year_refutation is not None:
        refutations.append(year_refutation)
    # Cited pages inside another registered record (decision 3), or in a
    # record registered without the cited volume or issue, show that the
    # coordinates are shared; so does an occupant that one provider holds for
    # the cited work, with its title or a title variant, and so does a
    # provider that found several works there ("ambiguous").  No occupant,
    # from any provider, may then be accused of being the only work there: a
    # missed fabrication is acceptable, a false accusation is not.
    try:
        from . import providers as resolver_modules
    except ImportError:  # pragma: no cover - direct execution fallback
        from resolve import providers as resolver_modules

    def is_occupancy(attempt: object) -> bool:
        via = str(attempt.get("via") or "") if isinstance(attempt, dict) else ""
        return via == "pubmed_coordinate_occupancy" or resolver_modules.coordinate_occupancy_via(via)

    pages_shared = cited_work_held(attempts) or any(
        isinstance(attempt, dict)
        and (
            attempt.get("coordinate_finding") in SHARED_COORDINATE_FINDINGS
            or (is_occupancy(attempt) and attempt.get("status") == "ambiguous")
        )
        for attempt in attempts or ()
    )
    for attempt in () if pages_shared else attempts or ():
        if not is_occupancy(attempt):
            continue
        via = str(attempt.get("via") or "")
        if attempt.get("status") != "resolved" or not occupancy_accusation_supported(ref, via):
            continue
        match = attempt.get("metadata_match") or {}
        cited_coordinates = ", ".join(
            str(item.get("cited_value")) for item in match.get("coordinate_comparisons") or ()
            if item.get("kind") in {"container", "volume", "article_page_range", "elocator", "article_number", "article_locator"}
        )
        if not cited_coordinates or not attempt.get("matched_title"):
            continue
        refutations.append({
            "kind": "coordinate_occupied_by_other_work",
            "field": "coordinates",
            "cited_value": cited_coordinates,
            "observed_value": attempt["matched_title"],
            "source": via,
            "basis": str(attempt.get("reason") or "provider metadata confirms another work at the cited coordinates"),
        })
    if _is_crossref_same_work_correction(result) and _anchored_issue_author_conflict(
        result.get("metadata_match") or evidence.get("metadata_match"),
        ref.get("ay_surname"),
    ):
        match = result.get("metadata_match") or evidence.get("metadata_match")
        refutations.append({
            "kind": "author_mismatch",
            "field": "author",
            "cited_value": match.get("cited_first_author"),
            "observed_value": match.get("matched_first_author"),
            "source": str(result.get("via") or "crossref_metadata"),
            "basis": (
                "same-work correction contains the cited author set, but the "
                "declared first author differs from the indexed first author"
            ),
        })
    elif issue_target_present and _issue_author_conflict(
        ref, present_attestation, result.get("metadata_match") or evidence.get("metadata_match"),
    ):
        match = result.get("metadata_match") or evidence.get("metadata_match")
        refutations.append({
            "kind": "author_mismatch",
            "field": "author",
            "cited_value": match.get("cited_first_author"),
            "observed_value": match.get("matched_first_author"),
            "source": str(present_attestation.get("provider") or "complete issue archive"),
            "basis": "identity-locked issue member contradicts the cited first author",
        })

    if resolved_identity_locked and not any(
        item["kind"] == "author_mismatch" for item in refutations
    ):
        author_refutation = (
            _bound_validation_author_refutation(ref, result, attempts)
            or declared_record_author_refutation(ref, result)
        )
        if author_refutation is not None and not registered_with_names_swapped(
            ref, result, author_refutation, attempts,
        ):
            refutations.append(author_refutation)

    fallback_status = fallback.get("status")
    if resolved_identity_locked:
        correction_status = "not_needed"
    elif recovered_identity_locked:
        correction_status = "identified"
    elif issue_target_absent:
        correction_status = "not_found"
    elif fallback_status == "ambiguous":
        correction_status = "ambiguous"
    elif fallback_status in {"resolved", "not_found", "unverified"}:
        correction_status = "not_found"
    else:
        correction_status = "not_attempted"

    checks_complete = bool(evidence.get("minimum_checks_completed"))
    if has_unresolved_identity_attempt(attempts):
        checks_complete = False
    if status in {"not_found", "identifier_mismatch"}:
        checks_complete = checks_complete and correction_status in {
            "identified", "ambiguous", "not_found",
        }
    if status == "unresolved":
        checks_complete = False
    if doi_target and not other_work:
        checks_complete = False
    if source_doi_conflict:
        checks_complete = False
    if issue_target_absent and cited_work_held(attempts):
        # A provider holds the cited work at the cited coordinates: the
        # absence cannot complete the checks; it stays recorded as evidence.
        checks_complete = False
    elif issue_target_absent and not has_unresolved_identity_attempt(attempts):
        # An absence tied only to an acronym-designated venue edition cannot
        # complete the checks; the refutation stays recorded as evidence.
        checks_complete = not any(
            isinstance(obs, dict) and obs.get("key") == "venue_scope"
            and obs.get("text_value") == "acronym"
            for obs in absent_attestation.get("observations") or ()
        )

    if (
        status == "identifier_mismatch" and doi_target is None and checks_complete
        and correction_status == "not_found" and fallback_status != "resolved"
        and any(isinstance(row, dict) and row.get("via") == "openalex_place"
                and row.get("status") == "not_found" for row in attempts or ())
    ):
        untitled = untitled_entry_doi_other_work(ref, [result, *(attempts or ())])
        if untitled is not None:
            refutations.append({
                "kind": "identifier_targets_other_work",
                "field": "doi",
                "cited_value": identifier_value,
                "observed_value": untitled["title"],
                "source": untitled["via"],
                "basis": (
                    "the exact cited DOI is registered to an article with other authors, another "
                    "volume and other pages, and no archive has the cited article"
                ),
            })

    if other_work and not (typo_recovery and recovered_identity_locked):
        identity_status = "not_identified"
        outcome = "refuted"
    elif resolved_identity_locked:
        identity_status = "identified_with_errors" if refutations else "identified"
        outcome = identity_status
    elif recovered_identity_locked or (
        status in {"not_found", "identifier_mismatch"}
        and correction_status == "identified"
    ):
        identity_status = "identified_with_errors"
        outcome = "identified_with_errors"
    elif any(item["kind"] == "coordinate_occupied_by_other_work" for item in refutations):
        # Occupancy is closed-world evidence: a failed or truncated search
        # (Crossref 429/503, timeout) may hide the cited work itself.
        identity_status = "not_identified"
        outcome = "refuted" if checks_complete else "checks_incomplete"
    elif status in {"not_found", "identifier_mismatch"}:
        identity_status = "ambiguous" if correction_status == "ambiguous" else "not_identified"
        outcome = "refuted" if checks_complete and refutations else "checks_incomplete"
    elif issue_target_absent:
        identity_status = "not_identified"
        outcome = "refuted" if checks_complete else "checks_incomplete"
    elif (
        trial_number is not None and status == "unverified" and checks_complete
        and (evidence.get("source_kind") == "article_like" or _article_coordinate_eligible(ref))
        and evidence.get("has_searchable_title") and cited_article_not_found(ref, attempts)
    ):
        # The article search ran to its end on a complete citation: as for a
        # nonexistent DOI, nothing was found under the title either.
        identity_status = "not_identified"
        outcome = "refuted"
    else:
        identity_status = "not_identified"
        outcome = "not_corroborated" if checks_complete else "checks_incomplete"

    return {
        "rule_version": RULE_VERSION,
        "outcome": outcome,
        "identity_status": identity_status,
        "check_status": "complete" if checks_complete else "incomplete",
        "correction_status": correction_status,
        "refutations": refutations,
    }
