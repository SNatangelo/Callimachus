# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref generic-locator and titleless-coordinate native-work certificates."""
from __future__ import annotations

from ... import matching as _matching
from ...matching.coordinate_occupant import cited_title_names_slot_record
from .constants import (
    _GENERIC_ARTICLE_LOCATOR_RULE,
    _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY,
    _REGISTERED_SOURCE_SCOPE_SEARCH_RULE,
    _TITLELESS_NATIVE_VENUE_COMPOSITION_KEY,
)
from .host import crossref_metadata_module
from .coordinates import (
    _coordinate_venue_key,
    _ordered_native_venue_composition_witness,
    _titleless_coordinate_details,
    _titleless_coordinate_venue_alias,
    _titleless_native_venue_composition_witness,
)
from .locators import (
    _generic_article_locator_source_details,
    _generic_json_sha256,
    _generic_native_locator_role,
    _generic_native_record_snapshot,
    _registered_scope_native_identity_matches,
    _registered_scope_native_record_snapshot,
    _registered_titleless_scope_query,
)
from .proofs import (
    _crossref_doi_key,
)
from .query import (
    _registered_titleless_scope_query_url,
)
from .title import (
    _crossref_complete_title,
    _crossref_has_conflicting_cited_subtitle,
    _crossref_primary_title,
)


def _generic_article_locator_profile(ref: dict, msg: dict, details: dict) -> dict:
    profile = crossref_metadata_module()._crossref_metadata_match_profile(ref, msg)
    if details.get("source_titleless"):
        profile["title_overlap"] = None
    source_span = tuple(details["spans"]["container"])
    if _titleless_coordinate_venue_alias(ref, msg) is None:
        witness = _ordered_native_venue_composition_witness(ref, msg, source_span)
        if witness is not None:
            profile[_TITLELESS_NATIVE_VENUE_COMPOSITION_KEY] = witness
    return profile


def _crossref_generic_article_locator_certificate(
    ref: dict,
    msg: dict,
    profile: dict | None = None,
    *,
    search_evidence: dict | None = None,
    stored_proof: dict | None = None,
) -> dict | None:
    """Prove one generic numeric source locator's native journal role."""
    details = _generic_article_locator_source_details(ref)
    if details is None or not isinstance(msg, dict):
        return None
    primary_values = msg.get("container-title")
    primary = primary_values[0] if isinstance(primary_values, list) and len(primary_values) == 1 else None
    if (
        msg.get("type") != "journal-article"
        or not _crossref_primary_title(msg)
        or not _crossref_doi_key(msg.get("DOI"))
        or not isinstance(primary, str)
        or not primary.strip()
        or _matching.authors._fold_author(details["author"])
        != _matching.authors._fold_author(_matching.profiles._crossref_first_author(msg))
        or _matching.profiles._crossref_year(msg) != details["year"]
    ):
        return None
    if profile is None or not isinstance(profile, dict):
        profile = _generic_article_locator_profile(ref, msg, details)
    if details["source_titleless"]:
        profile = dict(profile)
        profile["title_overlap"] = None
    if (
        profile.get("author_match") is not True
        or profile.get("year_match") is not True
        or profile.get("ordinal_conflict") is True
        or profile.get("metadata_conflict") is True
        or _matching.profiles._metadata_candidate_rejection_reason(
            ref, _crossref_complete_title(msg), profile,
            candidate_type=msg.get("type"),
        )
        or _matching.profiles._metadata_candidate_is_dataset_for_journal_article(
            ref, _crossref_primary_title(msg), candidate_type=msg.get("type"),
        )
        or _crossref_has_conflicting_cited_subtitle(ref, msg)
        # A titled citation must name the record by its title as well: author
        # and coordinates alone identify the slot, not the cited work.
        or (
            not details["source_titleless"]
            and not cited_title_names_slot_record(ref.get("title"), _crossref_complete_title(msg))
        )
    ):
        return None
    rows_by_kind: dict[str, list[dict]] = {}
    for row in profile.get("coordinate_comparisons") or ():
        if isinstance(row, dict) and isinstance(row.get("kind"), str):
            rows_by_kind.setdefault(row["kind"], []).append(row)
    if (
        len(rows_by_kind.get("container", ())) != 1
        or len(rows_by_kind.get("volume", ())) != 1
        or len(rows_by_kind.get("article_locator", ())) != 1
        or (details["issue"] is not None and len(rows_by_kind.get("issue", ())) != 1)
        or rows_by_kind["volume"][0].get("status") != "match"
        or rows_by_kind["article_locator"][0].get("status") not in {"mismatch", "inconclusive"}
        or (details["issue"] is not None and rows_by_kind["issue"][0].get("status") != "match")
        or rows_by_kind["container"][0].get("cited_value") != details["container"]
        or profile.get("matched_venue") != primary.strip()
        or rows_by_kind["container"][0].get("matched_value") != primary.strip()
        or rows_by_kind["volume"][0].get("cited_value") != details["volume"]
        or rows_by_kind["volume"][0].get("matched_value") != msg.get("volume")
        or rows_by_kind["article_locator"][0].get("cited_value") != details["locator"]
        or rows_by_kind["article_locator"][0].get("matched_value")
        != (msg.get("page") if isinstance(msg.get("page"), str) and msg.get("page").strip() else None)
        or (
            details["issue"] is not None
            and (
                rows_by_kind["issue"][0].get("cited_value") != details["issue"]
                or rows_by_kind["issue"][0].get("matched_value") != msg.get("issue")
            )
        )
    ):
        return None
    native_volume = msg.get("volume")
    if (
        not isinstance(native_volume, str)
        or _matching.coordinates._coordinate_comparison_value("volume", details["volume"])
        != _matching.coordinates._coordinate_comparison_value("volume", native_volume)
    ):
        return None
    native_issue = msg.get("issue")
    if details["issue"] is not None and (
        not isinstance(native_issue, str)
        or _matching.coordinates._coordinate_comparison_value("issue", details["issue"])
        != _matching.coordinates._coordinate_comparison_value("issue", native_issue)
    ):
        return None
    role = _generic_native_locator_role(msg, details["locator"])
    if role is None:
        return None
    alias = _titleless_coordinate_venue_alias(ref, msg)
    venue_witness: dict
    if alias is not None:
        if alias:
            short_titles = msg.get("short-container-title")
            exact_aliases = [
                value for value in short_titles or ()
                if isinstance(value, str)
                and _coordinate_venue_key(value) == _coordinate_venue_key(alias)
            ]
            if (
                not isinstance(short_titles, list)
                or len(short_titles) != 1
                or len(exact_aliases) != 1
                or rows_by_kind["container"][0].get("status") == "mismatch"
            ):
                return None
        venue_witness = {"mode": "literal", "alias": alias}
    else:
        composition = _ordered_native_venue_composition_witness(
            ref, msg, tuple(details["spans"]["container"]),
        )
        container_row = rows_by_kind["container"][0]
        if (
            composition is None
            or profile.get(_TITLELESS_NATIVE_VENUE_COMPOSITION_KEY) != composition
        ):
            return None
        venue_witness = {"mode": "ordered_primary_short", **composition}
    snapshot = _generic_native_record_snapshot(msg)
    snapshot_digest = _generic_json_sha256(snapshot)
    if snapshot is None or snapshot_digest is None:
        return None
    proof = {
        "rule_version": _GENERIC_ARTICLE_LOCATOR_RULE,
        "raw_entry_sha256": details["raw_entry_sha256"],
        "source": {
            "author": details["author"],
            "year": details["year"],
            "container": details["container"],
            "volume": details["volume"],
            "issue": details["issue"],
            "locator": details["locator"],
            "spans": details["spans"],
            "title_span": details["title_span"],
            "source_titleless": details["source_titleless"],
        },
        "native_locator_field": role[0],
        "native_locator_value": role[1],
        "native_venue": {
            "primary": primary.strip(),
            "short": (
                msg["short-container-title"][0].strip()
                if isinstance(msg.get("short-container-title"), list)
                and len(msg["short-container-title"]) == 1
                and isinstance(msg["short-container-title"][0], str)
                else None
            ),
            **venue_witness,
        },
        "native_record_sha256": snapshot_digest,
        "native_record_snapshot": snapshot,
    }
    if search_evidence is not None:
        proof["search_evidence"] = search_evidence
    if stored_proof is not None and proof != stored_proof:
        return None
    return proof


def _revalidate_registered_titleless_scope_collection(
    ref: dict, evidence: dict, *, certificate_kind: str,
) -> tuple[list[dict], dict] | None:
    """Recheck a serialized all-ISSN source-scope collection and direct record."""
    required_keys = {
        "rule_version", "source_scope", "query", "scopes", "selected_doi",
        "selected_native_record_snapshot", "selected_native_record_sha256",
        "direct_native_record_snapshot", "direct_native_record_sha256",
    }
    if (
        not isinstance(evidence, dict)
        or set(evidence) != required_keys
        or evidence.get("rule_version") != _REGISTERED_SOURCE_SCOPE_SEARCH_RULE
        or certificate_kind not in {"coordinates", "generic"}
    ):
        return None
    query = _registered_titleless_scope_query(ref, certificate_kind)
    if query is None or evidence.get("query") != query:
        return None
    try:
        from core.resolve.journal_authority import _source_scoped_local_journal

        current_scope = _source_scoped_local_journal(ref)
    except Exception:
        return None
    if current_scope is None or evidence.get("source_scope") != current_scope:
        return None
    registered_issns = current_scope.get("issns")
    scopes = evidence.get("scopes")
    if (
        not isinstance(registered_issns, list)
        or not registered_issns
        or not isinstance(scopes, list)
        or len(scopes) != len(registered_issns)
    ):
        return None

    collection: list[tuple[str, dict]] = []
    certified_by_doi: dict[str, dict] = {}
    for expected_issn, scope in zip(registered_issns, scopes):
        if (
            not isinstance(scope, dict)
            or set(scope) != {
                "issn", "request_url", "complete", "result_total", "records",
                "records_sha256",
            }
            or scope.get("issn") != expected_issn
            or scope.get("request_url")
            != _registered_titleless_scope_query_url(expected_issn, query)
            or scope.get("complete") is not True
        ):
            return None
        records = scope.get("records")
        total = scope.get("result_total")
        if (
            not isinstance(records, list)
            or type(total) is not int
            or total != len(records)
            or total > 1000
            or _generic_json_sha256(records) != scope.get("records_sha256")
        ):
            return None
        for snapshot in records:
            if (
                not isinstance(snapshot, dict)
                or _registered_scope_native_record_snapshot(snapshot) != snapshot
                or not _registered_scope_native_identity_matches(
                    snapshot, current_scope, expected_issn,
                )
            ):
                return None
            doi_key = _crossref_doi_key(snapshot.get("DOI"))
            if not doi_key:
                return None
            collection.append((expected_issn, snapshot))
            if certificate_kind == "coordinates":
                profile = crossref_metadata_module()._crossref_metadata_match_profile(ref, snapshot)
                compatible = _crossref_titleless_coordinate_certificate(
                    ref, snapshot, profile,
                )
            else:
                details = _generic_article_locator_source_details(ref)
                if details is None:
                    return None
                profile = _generic_article_locator_profile(ref, snapshot, details)
                compatible = _crossref_generic_article_locator_certificate(
                    ref, snapshot, profile,
                ) is not None
            if compatible:
                previous = certified_by_doi.get(doi_key)
                if previous is not None and previous != snapshot:
                    return None
                certified_by_doi[doi_key] = snapshot

    if len(certified_by_doi) != 1:
        return None
    selected_doi, selected_snapshot = next(iter(certified_by_doi.items()))
    selected_record = evidence.get("selected_native_record_snapshot")
    selected_digest = evidence.get("selected_native_record_sha256")
    direct_record = evidence.get("direct_native_record_snapshot")
    direct_digest = evidence.get("direct_native_record_sha256")
    if (
        evidence.get("selected_doi") != selected_doi
        or selected_record != selected_snapshot
        or selected_digest != _generic_json_sha256(selected_record)
        or direct_record != selected_snapshot
        or direct_digest != _generic_json_sha256(direct_record)
        or not _registered_scope_native_identity_matches(direct_record, current_scope)
        or _crossref_doi_key(direct_record.get("DOI")) != selected_doi
    ):
        return None
    return [snapshot for _, snapshot in collection], current_scope


def _crossref_titleless_coordinate_certificate(
    ref: dict, msg: dict, profile: dict | None = None,
) -> bool:
    """Whether Crossref metadata proves a titleless cited article's full tuple."""
    from core.resolve import service as resolve_mod

    details = _titleless_coordinate_details(ref)
    if details is None or not isinstance(msg, dict):
        return False
    comparisons = profile
    if isinstance(comparisons, dict):
        if _REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY in comparisons:
            scope_proof = comparisons[_REGISTERED_SOURCE_SCOPE_CERTIFICATE_KEY]
            if not isinstance(scope_proof, dict):
                return False
            revalidated = _revalidate_registered_titleless_scope_collection(
                ref, scope_proof, certificate_kind="coordinates",
            )
            direct_snapshot = scope_proof.get("direct_native_record_snapshot")
            if (
                revalidated is None
                or not isinstance(direct_snapshot, dict)
                or _crossref_doi_key(msg.get("DOI"))
                != _crossref_doi_key(direct_snapshot.get("DOI"))
                or msg.get("type") != direct_snapshot.get("type")
                or _crossref_complete_title(msg)
                != _crossref_complete_title(direct_snapshot)
            ):
                return False
            direct_profile = crossref_metadata_module()._crossref_metadata_match_profile(ref, direct_snapshot)
            profile_fields = (
                "title_overlap", "score", "author_match", "year_match",
                "year_mismatch_plausible", "matched_first_author", "cited_first_author",
                "matched_year", "matched_venue", "venue_overlap",
                "coordinate_comparisons", "ordinal_conflict", "metadata_conflict",
                _TITLELESS_NATIVE_VENUE_COMPOSITION_KEY,
            )
            if any(
                direct_profile.get(field) != comparisons.get(field)
                for field in profile_fields
            ):
                return False
            msg = direct_snapshot
            comparisons = direct_profile
    author, year, cited_volume, cited_locator, locator_kind = details
    if (
        msg.get("type") != "journal-article"
        or not _crossref_primary_title(msg)
        or not _crossref_doi_key(msg.get("DOI"))
    ):
        return False
    authors = msg.get("author")
    first_author = authors[0] if isinstance(authors, list) and authors else None
    family = first_author.get("family") if isinstance(first_author, dict) else None
    if not isinstance(family, str) or _matching.authors._fold_author(author) != _matching.authors._fold_author(family):
        return False
    matched_year = _matching.profiles._crossref_year(msg)
    if matched_year != year:
        return False
    venue_alias = _titleless_coordinate_venue_alias(ref, msg)
    composition_witness = None
    if venue_alias is None:
        composition_witness = _titleless_native_venue_composition_witness(ref, msg)
        if composition_witness is None:
            return False

    if not isinstance(comparisons, dict):
        comparisons = crossref_metadata_module()._crossref_metadata_match_profile(ref, msg)
    if composition_witness is not None:
        container_rows = [
            row for row in comparisons.get("coordinate_comparisons") or ()
            if isinstance(row, dict) and row.get("kind") == "container"
        ]
        if (
            comparisons.get(_TITLELESS_NATIVE_VENUE_COMPOSITION_KEY)
            != composition_witness
            or comparisons.get("matched_venue") != composition_witness["native_primary"]
            or len(container_rows) != 1
            or container_rows[0].get("matched_value") != composition_witness["native_primary"]
            or container_rows[0].get("status") != "inconclusive"
        ):
            return False

    if venue_alias is None and composition_witness is None:
        return False
    if (
        comparisons.get("title_overlap") is not None
        or comparisons.get("author_match") is not True
        or comparisons.get("year_match") is not True
        or comparisons.get("ordinal_conflict") is True
        or comparisons.get("metadata_conflict") is True
    ):
        return False
    coordinate_rows = comparisons.get("coordinate_comparisons") or ()
    rows_by_kind: dict[str, list[dict]] = {}
    for row in coordinate_rows:
        if isinstance(row, dict) and isinstance(row.get("kind"), str):
            rows_by_kind.setdefault(row["kind"], []).append(row)
    if any(
        row.get("status") == "mismatch"
        for kind, rows in rows_by_kind.items() if kind != "container"
        for row in rows
    ):
        return False
    if (
        len(rows_by_kind.get("container", ())) != 1
        or len(rows_by_kind.get("volume", ())) != 1
        or len(rows_by_kind.get(locator_kind, ())) != 1
    ):
        return False
    if rows_by_kind["volume"][0].get("status") != "match":
        return False
    if rows_by_kind[locator_kind][0].get("status") != "match":
        return False

    metadata_volume = msg.get("volume")
    if not isinstance(metadata_volume, str) or _matching.coordinates._coordinate_comparison_value(
        "volume", cited_volume,
    ) != _matching.coordinates._coordinate_comparison_value("volume", metadata_volume):
        return False
    if locator_kind == "article_page_range":
        metadata_locator = msg.get("page")
    elif locator_kind == "elocator":
        metadata_locator = msg.get("article-number") or msg.get("page")
    else:
        metadata_locator = msg.get("article-number") or msg.get("page")
    if not isinstance(metadata_locator, str) or _matching.coordinates._coordinate_comparison_value(
        locator_kind, cited_locator,
    ) != _matching.coordinates._coordinate_comparison_value(locator_kind, metadata_locator):
        return False
    return True
