# core/resolve/resolver_coverage.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Review-only bibliographic signals from recorded resolver evidence.

The recognized journal authority, the article lookups at the cited
coordinates, completed identity searches and complete inventories feed review
labels and a review-only suspicion.  None of them is identity evidence, and
none changes a reference tag.
"""
from __future__ import annotations

import hashlib
import json
from typing import Mapping

# The only conclusions that may raise the review-only elevated flag: both rest
# on a genuinely complete search (decision 4).  Storage enforces the same set.
ISSUE_ABSENCE_CONCLUSION = "complete_issue_absence_with_incomplete_identity_checks"
YEAR_INVENTORY_ABSENCE_CONCLUSION = (
    "complete_year_inventory_absence_with_completed_identity_misses"
)
ELEVATED_CONCLUSIONS = frozenset({
    ISSUE_ABSENCE_CONCLUSION, YEAR_INVENTORY_ABSENCE_CONCLUSION,
})


def coverage_authority(ref: dict) -> dict | None:
    """Build a coverage identity only from the immutable recognized authority."""
    from .journal_authority import assess_local_journal, issns_for_record
    recognized = assess_local_journal(ref)
    if not recognized:
        return None
    issns = issns_for_record(recognized)
    if not issns:
        return None
    return {
        "record_id": recognized["record_id"], "snapshot_sha256": recognized["snapshot_sha256"],
        "canonical_title": recognized["canonical_title"], "issns": tuple(sorted(issns)),
    }


def authority_hash(authority: dict) -> str:
    """Return the content hash the evidence ledger checks for an authority."""
    required = {"record_id", "snapshot_sha256", "canonical_title", "issns"}
    if set(authority) != required or not isinstance(authority["issns"], tuple) or not authority["issns"]:
        raise ValueError("coverage authority shape is invalid")
    if any(not isinstance(value, str) or not value.strip() for value in authority.values() if value is not authority["issns"]):
        raise ValueError("coverage authority identity is invalid")
    value = {**authority, "issns": list(authority["issns"])}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def bibliographic_suspicion(
    *, status: str, attempts: list[dict], compatible_identity: bool,
    adjudication: dict | None = None,
) -> dict:
    """Return a review-only suspicion from genuinely complete absence evidence.

    Only two searches are complete enough to raise it: an official complete
    issue inventory that excludes the cited work, and complete ISSN-scoped
    Crossref year inventories with no record over the cited pages.  Each also
    needs two completed independent identity misses.  The suspicion is a
    yellow review flag: it never changes the reference tag.  Operational
    failures (429, timeouts as ``unresolved``) are never misses.
    """
    none = {"suspicion_level": "none", "conclusion": "insufficient_completed_bibliographic_evidence", "providers": []}
    from .matching.coordinate_occupant import cited_work_held
    if status != "unverified" or compatible_identity or cited_work_held(attempts):
        # A provider holding the cited work at the coordinates contradicts
        # every absence the suspicion would rest on.
        return none
    adjudication = adjudication or {}
    if (
        adjudication.get("outcome") in {"refuted", "identified", "identified_with_errors"}
        or adjudication.get("identity_status") != "not_identified"
        or adjudication.get("correction_status") in {"identified", "ambiguous", "not_needed"}
    ):
        return none
    providers = sorted({
        str(search.get("resolver") or "").strip()
        for attempt in attempts if isinstance(attempt, dict)
        for search in [attempt.get("identity_search")]
        if isinstance(search, dict)
        and search.get("completion") == "complete"
        and search.get("outcome") in {"no_compatible_identity", "candidate_incompatible"}
        and str(search.get("resolver") or "").strip()
    })
    if len(providers) < 2:
        return none
    issue_absence = next((
        item for item in adjudication.get("refutations") or ()
        if isinstance(item, dict)
        and item.get("kind") == "absent_from_complete_issue"
        and isinstance(item.get("source"), str) and item["source"].strip()
        and isinstance(item.get("basis"), str) and item["basis"].strip()
    ), None)
    if (
        adjudication.get("outcome") == "checks_incomplete"
        and adjudication.get("check_status") == "incomplete"
        and adjudication.get("correction_status") == "not_found"
        and issue_absence is not None
    ):
        return {
            "suspicion_level": "elevated",
            "conclusion": ISSUE_ABSENCE_CONCLUSION,
            "providers": providers,
        }
    from .matching.coordinate_occupant import ABSENT_FROM_YEAR_INVENTORY_FINDING
    from .providers import coordinate_occupancy_via
    year_inventory_absence = any(
        isinstance(attempt, dict)
        and coordinate_occupancy_via(attempt.get("via"))
        and attempt.get("status") == "unverified"
        and attempt.get("coordinate_finding") == ABSENT_FROM_YEAR_INVENTORY_FINDING
        for attempt in attempts
    )
    if year_inventory_absence:
        return {
            "suspicion_level": "elevated",
            "conclusion": YEAR_INVENTORY_ABSENCE_CONCLUSION,
            "providers": providers,
        }
    return none


def bibliographic_review_labels(
    *, reference: object, status: object, attempts: object, adjudication: object,
    coverage: object,
) -> list[dict]:
    """Return informational review labels from persisted typed resolver evidence.

    These labels intentionally do not participate in adjudication, suspicion,
    fabrication risk, or any status decision. They identify persisted hard
    identifier refutations and completed search evidence for operator review.
    """
    if not isinstance(adjudication, dict) or not isinstance(reference, dict):
        return []
    labels = []
    hard_identifier_refutations = [
        refutation for refutation in adjudication.get("refutations") or ()
        if isinstance(refutation, dict)
        and refutation.get("kind") in {
            "identifier_not_found", "identifier_targets_other_work",
        }
        and isinstance(refutation.get("field"), str)
        and refutation.get("field") in {"doi", "pmid", "isbn"}
        and reference.get(refutation.get("field")) not in (None, "")
        and refutation.get("cited_value") not in (None, "")
        and bool(str(reference[refutation["field"]]).strip())
        and bool(str(refutation["cited_value"]).strip())
        and str(reference[refutation["field"]]).strip().casefold()
        == str(refutation["cited_value"]).strip().casefold()
    ]
    if hard_identifier_refutations:
        labels.append({
            "code": "hard_identifier_error",
            "identifier_findings": [
                {
                    key: refutation[key]
                    for key in (
                        "kind", "field", "cited_value", "observed_value",
                        "source", "basis",
                    )
                    if key in refutation
                }
                for refutation in hard_identifier_refutations
            ],
        })
    if (
        status == "resolved"
        and adjudication.get("outcome") in {"identified", "identified_with_errors"}
        and adjudication.get("identity_status") in {"identified", "identified_with_errors"}
        and isinstance(attempts, list)
    ):
        try:
            from core.resolve import matching as _matching
        except ImportError:  # pragma: no cover - direct execution fallback
            from resolve import matching as _matching  # type: ignore[no-redef]
        cited_authors = _matching.authors._explicit_preyear_surnames(reference)
        crossref_attempt = next((
            attempt for attempt in attempts
            if isinstance(attempt, dict)
            and attempt.get("status") == "resolved"
            and attempt.get("via") == "crossref"
            and attempt.get("enrichment_only") is not True
            and isinstance(attempt.get("matched_authors"), list)
        ), None)
        returned_authors = (
            crossref_attempt.get("matched_authors")
            if isinstance(crossref_attempt, dict) else []
        )
        returned_authors = [
            _matching.authors._fold_author(author)
            for author in returned_authors
            if isinstance(author, str) and _matching.authors._fold_author(author)
        ]
        if (
            len(cited_authors) >= 2
            and len(returned_authors) >= 2
            and any(_matching.authors._author_names_equivalent(
                cited_authors[0], author
            ) for author in returned_authors)
        ):
            missing = [
                cited for cited in cited_authors
                if not any(_matching.authors._author_names_may_match(cited, returned)
                           for returned in returned_authors)
            ]
            if missing:
                labels.append({
                    "code": "author_list_discrepancy",
                    "provider": "crossref",
                    "missing_cited_authors": missing,
                    "evidence_scope": "returned_author_list_not_completeness_assertion",
                })
    if status != "unverified":
        return labels
    from .matching.coordinate_occupant import PAGES_INSIDE_OTHER_WORK_FINDING
    from .providers import coordinate_occupancy_via
    inside_other_work = sorted({
        str(attempt["via"]).removesuffix("_coordinate_occupancy")
        for attempt in attempts
        if isinstance(attempt, dict)
        and coordinate_occupancy_via(attempt.get("via"))
        and attempt.get("coordinate_finding") == PAGES_INSIDE_OTHER_WORK_FINDING
    }) if isinstance(attempts, list) else []
    if inside_other_work:
        # Review note only (decision 3): the cited pages lie inside another
        # registered record, which never accuses and never changes the tag.
        labels.append({
            "code": "cited_pages_inside_other_work",
            "providers": inside_other_work,
        })
    if (
        adjudication.get("outcome") != "checks_incomplete"
        or adjudication.get("identity_status") != "not_identified"
        or adjudication.get("check_status") != "incomplete"
        or adjudication.get("correction_status") not in {
            "not_attempted", "not_found",
        }
    ):
        return labels
    authority = coverage.get("authority") if isinstance(coverage, dict) else None
    authority_valid = isinstance(authority, dict) and all(
        isinstance(authority.get(key), str) and authority[key].strip()
        for key in ("record_id", "snapshot_sha256", "canonical_title")
    )
    coordinates = reference.get("cited_coordinates") or []

    def has_coordinate(kind: str) -> bool:
        return any(
            isinstance(item, dict)
            and item.get("kind") == kind
            and isinstance(item.get("normalized_value") or item.get("raw_value"), str)
            and (item.get("normalized_value") or item.get("raw_value")).strip()
            for item in coordinates
        )

    if (
        authority_valid
        and has_coordinate("container")
        and has_coordinate("volume")
        and not any(has_coordinate(kind) for kind in (
            "article_page_range", "elocator", "article_number", "article_locator",
        ))
    ):
        labels.append({
            "code": "incomplete_bibliographic_source",
            "missing_fields": ["article_locator"],
        })

    providers = sorted({
        str(search.get("resolver") or "").strip()
        for attempt in attempts if isinstance(attempt, dict)
        for search in [attempt.get("identity_search")]
        if isinstance(search, dict)
        and search.get("completion") == "complete"
        and search.get("outcome") in {
            "no_compatible_identity", "candidate_incompatible",
        }
        and str(search.get("resolver") or "").strip()
    }) if isinstance(attempts, list) else []
    if len(providers) < 2:
        return labels
    labels.append({
        "code": "not_found_after_completed_searches",
        "providers": providers,
    })
    if not authority_valid:
        return labels
    lookup = next((
        item for item in coverage.get("article_lookups", [])
        if isinstance(item, dict)
        and item.get("scope") == "canonical journal/year/volume/first locator"
        and item.get("completion") == "complete"
        and item.get("match_status") == "no_compatible_article"
        and item.get("http_status") == 200
        and all(
            isinstance(item.get(key), str) and item[key].strip()
            for key in ("resolver", "query_contract", "source_url", "response_sha256", "reason")
        )
    ), None)
    if lookup is not None:
        labels.append({
            "code": "no_compatible_article_at_cited_coordinates",
            "providers": providers,
            "lookup": {
                "resolver": lookup["resolver"],
                "query_contract": lookup["query_contract"],
                "scope": lookup["scope"],
            },
        })
    return labels


def bibliographic_concern(resolve: object) -> dict[str, object] | None:
    """Project the strongest persisted bibliographic concern for one source."""
    if not isinstance(resolve, Mapping):
        return None
    profile = resolve.get("evidence_profile")
    if not isinstance(profile, Mapping):
        profile = {}
    adjudication = profile.get("bibliographic_adjudication")
    if not isinstance(adjudication, Mapping):
        adjudication = {}
    coverage = profile.get("resolver_coverage")
    if not isinstance(coverage, Mapping):
        coverage = {}
    suspicion = profile.get("bibliographic_suspicion")
    if not isinstance(suspicion, Mapping):
        suspicion = {}

    refutations = [
        item for item in adjudication.get("refutations", [])
        if isinstance(item, Mapping)
    ]
    positive_refutation = next((
        item for item in refutations
        if item.get("kind") == "coordinate_occupied_by_other_work"
    ), None)
    tagged = (
        resolve.get("status") == "suspected_fabricated"
        or resolve.get("reference_status_tag") == "suspected_fabricated"
    )
    if adjudication.get("outcome") == "refuted" and refutations:
        refutation = positive_refutation or refutations[0]
        refutation_kind = refutation.get("kind")
        return {
            "level": "reference_refuted",
            "basis": (
                "positive_refutation"
                if refutation_kind == "coordinate_occupied_by_other_work"
                and refutation.get("observed_value")
                else "documented_refutation"
            ),
            "conclusion": adjudication.get("outcome"),
            "resolver": refutation.get("source"),
            "cited_coordinates": refutation.get("cited_value"),
            "observed_work": refutation.get("observed_value"),
            "refutation_kind": refutation_kind,
            "refutation_basis": refutation.get("basis"),
            "journal": None,
            "issns": [],
            "scope": None,
            "providers": [],
        }

    if tagged:
        return {
            "level": "high_fabrication_suspicion",
            "basis": "deterministic_fabrication_tag",
            "conclusion": resolve.get("tag_reason"),
            "resolver": None,
            "cited_coordinates": None,
            "observed_work": None,
            "journal": None,
            "issns": [],
            "scope": None,
            "providers": [],
        }

    if suspicion.get("suspicion_level") != "elevated":
        return None
    elevated_signal = suspicion
    conclusion = elevated_signal.get("conclusion")
    if conclusion not in ELEVATED_CONCLUSIONS:
        # Only a genuinely complete search may raise the review flag; a
        # retired or unknown conclusion projects nothing.
        return None
    authority = coverage.get("authority")
    if not isinstance(authority, Mapping):
        authority = profile.get("journal_authority")
    if not isinstance(authority, Mapping):
        authority = {}
    issue_absence = next((
        item for item in refutations
        if item.get("kind") == "absent_from_complete_issue"
    ), None)
    issue_absence_with_incomplete_checks = conclusion == ISSUE_ABSENCE_CONCLUSION
    if issue_absence_with_incomplete_checks and issue_absence is None:
        return None
    year_inventory_absence = conclusion == YEAR_INVENTORY_ABSENCE_CONCLUSION
    return {
        "level": "elevated_bibliographic_suspicion",
        "basis": (
            ISSUE_ABSENCE_CONCLUSION
            if issue_absence_with_incomplete_checks
            else "complete_year_inventory_absence"
        ),
        "conclusion": conclusion,
        "resolver": (
            issue_absence.get("source")
            if issue_absence_with_incomplete_checks
            else "crossref" if year_inventory_absence else None
        ),
        "cited_coordinates": (
            issue_absence.get("cited_value")
            if issue_absence_with_incomplete_checks else None
        ),
        "observed_work": None,
        "refutation_kind": (
            issue_absence.get("kind")
            if issue_absence_with_incomplete_checks else None
        ),
        "refutation_basis": (
            issue_absence.get("basis")
            if issue_absence_with_incomplete_checks else None
        ),
        "journal": authority.get("canonical_title"),
        "issns": list(authority.get("issns") or []),
        "scope": None,
        "providers": list(elevated_signal.get("providers") or []),
    }
