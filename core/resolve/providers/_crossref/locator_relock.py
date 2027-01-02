# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref generic article-locator certificate re-lock."""
from __future__ import annotations

from .constants import (
    NAME,
    _GENERIC_ARTICLE_LOCATOR_CERTIFICATE_KEY,
    _GENERIC_ARTICLE_LOCATOR_RULE,
    _GENERIC_ARTICLE_LOCATOR_SEARCH_RULE,
    _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA,
    _REGISTERED_SOURCE_SCOPE_SEARCH_RULE,
    _TITLELESS_NATIVE_VENUE_COMPOSITION_KEY,
)
from .locator_certificates import (
    _crossref_generic_article_locator_certificate,
    _generic_article_locator_profile,
    _revalidate_registered_titleless_scope_collection,
)
from .locators import (
    _generic_article_locator_source_details,
    _generic_json_sha256,
    _generic_native_record_snapshot,
)
from .proofs import (
    _crossref_doi_key,
)
from .query import (
    _generic_article_locator_query,
    _generic_article_locator_query_url,
)
from .responses import (
    _matched_authors,
)
from .title import (
    _crossref_complete_title,
)


def _crossref_generic_article_locator_relock(
    ref: dict,
    evidence: dict,
    result: dict,
    attempts: list[dict] | None,
) -> bool:
    """Recompute the source/native generic-locator certificate after serialization."""
    resolved = result.get("resolved_identifier")
    result_profile = result.get("metadata_match")
    if (
        result.get("status") != "resolved"
        or result.get("via") != NAME
        or (evidence.get("resolution_basis") or result.get("resolution_basis")) != "metadata_search"
        or any(ref.get(key) for key in ("doi", "pmid", "isbn", "url"))
        or not isinstance(resolved, dict)
        or resolved.get("type") != "doi"
        or resolved.get("validated_via") != _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA
        or not isinstance(result_profile, dict)
    ):
        return False
    proof = result_profile.get(_GENERIC_ARTICLE_LOCATOR_CERTIFICATE_KEY)
    if not isinstance(proof, dict) or proof.get("rule_version") != _GENERIC_ARTICLE_LOCATOR_RULE:
        return False
    doi = _crossref_doi_key(result.get("doi"))
    if not doi or doi != _crossref_doi_key(resolved.get("value")):
        return False
    # The selected direct-validation attempt must retain the exact same proof.
    if not any(
        isinstance(attempt, dict)
        and attempt.get("status") == "resolved"
        and attempt.get("via") == NAME
        and attempt.get("resolution_basis") == "metadata_search"
        and _crossref_doi_key(attempt.get("doi")) == doi
        and isinstance(attempt.get("resolved_identifier"), dict)
        and attempt["resolved_identifier"].get("validated_via")
        == _GENERIC_ARTICLE_LOCATOR_VALIDATED_VIA
        and isinstance(attempt.get("metadata_match"), dict)
        and attempt["metadata_match"].get(_GENERIC_ARTICLE_LOCATOR_CERTIFICATE_KEY) == proof
        for attempt in attempts or ()
    ):
        return False
    details = _generic_article_locator_source_details(ref)
    search = proof.get("search_evidence")
    if details is None or not isinstance(search, dict):
        return False
    registered_scope_search = search.get("registered_source_scope")
    scoped_route = search.get("route")
    if registered_scope_search is not None or scoped_route is not None:
        if (
            set(search) != {"rule_version", "route", "registered_source_scope"}
            or search.get("rule_version") != _GENERIC_ARTICLE_LOCATOR_SEARCH_RULE
            or scoped_route != _REGISTERED_SOURCE_SCOPE_SEARCH_RULE
        ):
            return False
        revalidated = _revalidate_registered_titleless_scope_collection(
            ref, registered_scope_search, certificate_kind="generic",
        )
        if revalidated is None:
            return False
        records, _current_scope = revalidated
        selected_scope_record = registered_scope_search.get(
            "selected_native_record_snapshot",
        )
        if not isinstance(selected_scope_record, dict):
            return False
        projected_selected = _generic_native_record_snapshot(selected_scope_record)
        if projected_selected is None:
            return False
        selected_profile = _generic_article_locator_profile(
            ref, selected_scope_record, details,
        )
        selected_proof = _crossref_generic_article_locator_certificate(
            ref, selected_scope_record, selected_profile,
        )
        if (
            selected_proof is None
            or _crossref_doi_key(selected_scope_record.get("DOI")) != doi
        ):
            return False
        certified = [(projected_selected, selected_proof)]
    else:
        query = _generic_article_locator_query(details)
        records = search.get("records")
        if (
            search.get("rule_version") != _GENERIC_ARTICLE_LOCATOR_SEARCH_RULE
            or search.get("query") != query
            or search.get("request_url") != _generic_article_locator_query_url(query)
            or search.get("complete") is not True
            or not isinstance(records, list)
            or type(search.get("result_total")) is not int
            or search["result_total"] != len(records)
            or not 1 <= len(records) <= 1000
            or _generic_json_sha256(records) != search.get("records_sha256")
            or any(not isinstance(item, dict) for item in records)
        ):
            return False
        certified: list[tuple[dict, dict]] = []
        for snapshot in records:
            profile = _generic_article_locator_profile(ref, snapshot, details)
            candidate_proof = _crossref_generic_article_locator_certificate(
                ref, snapshot, profile,
            )
            if candidate_proof is not None:
                certified.append((snapshot, candidate_proof))
        if len(certified) != 1:
            return False
    if len(certified) != 1:
        return False
    direct_snapshot = proof.get("native_record_snapshot")
    direct_digest = proof.get("native_record_sha256")
    if (
        not isinstance(direct_snapshot, dict)
        or direct_snapshot != certified[0][0]
        or direct_digest != certified[0][1].get("native_record_sha256")
        or _generic_json_sha256(direct_snapshot) != direct_digest
        or _crossref_doi_key(direct_snapshot.get("DOI")) != doi
    ):
        return False
    profile = _generic_article_locator_profile(ref, direct_snapshot, details)
    profile_fields = (
        "title_overlap", "score", "author_match", "year_match",
        "year_mismatch_plausible", "matched_first_author", "cited_first_author",
        "matched_year", "matched_venue", "venue_overlap",
        "coordinate_comparisons", "ordinal_conflict", "metadata_conflict",
        _TITLELESS_NATIVE_VENUE_COMPOSITION_KEY,
    )
    if any(profile.get(field) != result_profile.get(field) for field in profile_fields):
        return False
    if (
        result.get("work_type") != direct_snapshot.get("type")
        or result.get("matched_title") != _crossref_complete_title(direct_snapshot)
        or result.get("matched_authors") != _matched_authors(direct_snapshot)
        or result.get("matched_venue") != profile.get("matched_venue")
    ):
        return False
    recomputed = _crossref_generic_article_locator_certificate(
        ref, direct_snapshot, profile,
        search_evidence=search,
        stored_proof=proof,
    )
    return recomputed is not None
