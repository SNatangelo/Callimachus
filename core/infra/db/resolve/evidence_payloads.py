#!/usr/bin/env python3
# core/infra/db/resolve/evidence_payloads.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared constants, primitives and sub-payload validators for resolve evidence profiles."""

from __future__ import annotations

import math
import re
from typing import Any

from ..coordinate_identity_proof_storage import (
    COORDINATE_IDENTITY_PROOF_FIELD,
)
from ..resolve_attempt_storage import _is_minimal_metadata_match


_EVIDENCE_BASE_KEYS = {
    "has_identifier", "has_searchable_title", "has_author", "has_year",
    "has_venue", "source_kind", "source_type_confidence",
    "source_type_evidence", "indexability", "checks_completed",
    "minimum_checks_completed", "best_candidate", "resolution_basis",
    "existence_confidence", "title_overlap", "metadata_match",
    "identifier_fallback", "synthetic_reference_risk",
}
_EVIDENCE_OPTIONAL_KEYS = {
    "fulltext_availability", "repair_exception", "repair_failed", "fetch_repair",
    COORDINATE_IDENTITY_PROOF_FIELD,
    "journal_authority", "issue_attestations",
    "bibliographic_adjudication",
    "resolver_coverage",
    "journal_alias_assessment", "bibliographic_suspicion",
}
_EVIDENCE_EXCEPTION_KEYS = {
    "resolution_basis", "exception", "has_identifier",
    "repair_exception", "repair_failed", "fetch_repair",
}
_METADATA_ORDINARY_KEYS = {
    "score", "title_overlap", "author_match", "cited_first_author",
    "matched_first_author", "year_match", "matched_year", "venue_overlap",
    "matched_venue",
}
_METADATA_ORDINAL_KEYS = {"ordinal_conflict", "cited_ordinals", "matched_ordinals"}
_METADATA_HARD_CONFLICT_KEYS = {
    "author_conflict", "year_conflict", "venue_conflict",
    "metadata_conflict", "hard_conflicts",
}
_METADATA_COORDINATE_COMPARISONS_KEY = "coordinate_comparisons"
_METADATA_COORDINATE_KINDS = {
    "container", "volume", "issue", "article_page_range", "chapter_page_range",
    "elocator", "article_number", "article_locator",
}
_METADATA_COORDINATE_STATUSES = {"match", "mismatch", "inconclusive"}
_METADATA_JOURNAL_AUTHORITY_KEYS = {
    "status", "registry", "registry_version", "record_id", "cited_venue",
    "canonical_title", "matched_alias", "match_basis", "snapshot_sha256",
}
_BIBLIOGRAPHIC_ADJUDICATION_KEYS = {
    "rule_version", "outcome", "identity_status", "check_status",
    "correction_status", "refutations",
}
_BIBLIOGRAPHIC_REFUTATION_KEYS = {
    "kind", "field", "cited_value", "observed_value", "source", "basis",
}
_FALLBACK_COMMON_KEYS = {"status", "via", "reason"}
_PROFILE_SOURCE_KINDS = {
    "article_like", "book_like", "chapter_like", "report_like",
    "webpage_like", "legal_instrument", "unknown", "article", "book", "webpage",
}
_PROFILE_RESOLUTION_BASES = {
    "doi", "pmid", "isbn", "identifier", "metadata_search",
    "book_title_search", "canonical_source", "institutional_web", "url", "none",
    "jstor_stable_identifier", "un_doc_symbol", "us_reporter_citation",
    "acl_id", "identifier_conflict",
}
_RISK_SIGNALS = {
    "strong_identifier_corroborated", "hard_identifier_error",
    "high_index_article_like", "complete_core_bibliography",
    "venue_or_journal_shape", "expected_checks_completed",
    "plausible_candidate_bibliographically_incoherent",
    "best_candidate_below_borderline", "metadata_corroborated",
    "identifier_fallback_corroborated", "low_indexability",
    "pre_index_era",
}
_REPAIR_TRIGGERS = {"status=unresolved", "via=crossref_metadata"}
_CORROBORATE_SIGNALS = {"doi", "pmid", "title", "tokens", "url"}
_FETCH_REPAIR_CORROBORATE_SIGNALS = _CORROBORATE_SIGNALS | {
    "arxiv_id", "acl_id", "author_copy", "official_curated_document",
    "cited_landing_pdf",
}


def _exact_object(
    value: Any,
    *,
    required: set[str],
    optional: set[str] | None = None,
    name: str,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"evidence_profile.{name} must be an object")
    optional = optional or set()
    keys = set(value)
    if not required <= keys or keys - required - optional:
        raise ValueError(f"evidence_profile.{name} has an invalid field set")
    return value


def _optional_text(value: Any, name: str, *, nonempty: bool = False) -> None:
    if value is None:
        return
    if type(value) is not str or (nonempty and not value.strip()):
        raise ValueError(f"evidence_profile.{name} must be text or null")


def _fraction(value: Any, name: str, *, nullable: bool = True) -> None:
    if value is None and nullable:
        return
    if type(value) is not float or not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"evidence_profile.{name} must be a finite float in [0,1]")


def _ordered_texts(
    value: Any,
    name: str,
    *,
    unique: bool,
) -> None:
    if not isinstance(value, list) or any(type(item) is not str or not item.strip() for item in value):
        raise ValueError(f"evidence_profile.{name} must be a list of non-empty strings")
    if unique and len(value) != len(set(value)):
        raise ValueError(f"evidence_profile.{name} must not contain duplicates")


def _validate_metadata_match(value: Any, name: str) -> None:
    if not isinstance(value, dict):
        raise ValueError(f"evidence_profile.{name} must be an object or null")
    keys = set(value)
    if _is_minimal_metadata_match(keys):
        _fraction(value["title_overlap"], f"{name}.title_overlap")
        if value["matched_year"] is not None and type(value["matched_year"]) is not int:
            raise ValueError(f"evidence_profile.{name}.matched_year must be an integer or null")
        if "year_match" in value and (
            type(value["year_match"]) is not bool
            or value["matched_year"] is None or value["matched_year"] <= 0
        ):
            raise ValueError(f"evidence_profile.{name}.year_match requires a positive matched_year and a boolean")
        if "year_mismatch_plausible" in value and (
            value["year_mismatch_plausible"] is not True or value.get("year_match") is not False
        ):
            raise ValueError(f"evidence_profile.{name}.year_mismatch_plausible requires a year mismatch")
        return
    allowed = (
        _METADATA_ORDINARY_KEYS
        | _METADATA_ORDINAL_KEYS
        | _METADATA_HARD_CONFLICT_KEYS
        | {"year_mismatch_plausible", _METADATA_COORDINATE_COMPARISONS_KEY}
    )
    if not _METADATA_ORDINARY_KEYS <= keys or keys - allowed:
        raise ValueError(f"evidence_profile.{name} is not a supported metadata variant")
    _fraction(value["score"], f"{name}.score", nullable=False)
    _fraction(value["title_overlap"], f"{name}.title_overlap")
    _fraction(value["venue_overlap"], f"{name}.venue_overlap")
    if type(value["author_match"]) is not bool:
        raise ValueError(f"evidence_profile.{name}.author_match must be boolean")
    # None records a year that could not be compared (no source or cited year),
    # which must never be persisted as a mismatch.
    if value["year_match"] is not None and type(value["year_match"]) is not bool:
        raise ValueError(f"evidence_profile.{name}.year_match must be boolean or null")
    for key in ("cited_first_author", "matched_first_author", "matched_venue"):
        _optional_text(value[key], f"{name}.{key}")
    if value["matched_year"] is not None and type(value["matched_year"]) is not int:
        raise ValueError(f"evidence_profile.{name}.matched_year must be an integer or null")

    ordinal_keys = keys & _METADATA_ORDINAL_KEYS
    if ordinal_keys:
        if ordinal_keys != _METADATA_ORDINAL_KEYS or value["ordinal_conflict"] is not True:
            raise ValueError(f"evidence_profile.{name} has an incomplete ordinal-conflict bundle")
        for key in ("cited_ordinals", "matched_ordinals"):
            items = value[key]
            if (
                not isinstance(items, list)
                or not items
                or any(type(item) is not int for item in items)
                or items != sorted(set(items))
            ):
                raise ValueError(f"evidence_profile.{name}.{key} must be sorted unique integers")
    if "year_mismatch_plausible" in value and value["year_mismatch_plausible"] is not True:
        raise ValueError(f"evidence_profile.{name}.year_mismatch_plausible must be true")

    comparisons = value.get(_METADATA_COORDINATE_COMPARISONS_KEY)
    if comparisons is not None:
        if not isinstance(comparisons, list) or not comparisons:
            raise ValueError(f"evidence_profile.{name}.coordinate_comparisons is invalid")
        seen_kinds: set[str] = set()
        for comparison in comparisons:
            if not isinstance(comparison, dict) or set(comparison) != {
                "kind", "cited_value", "matched_value", "status",
            }:
                raise ValueError(f"evidence_profile.{name}.coordinate_comparisons has an invalid field set")
            kind = comparison["kind"]
            if kind not in _METADATA_COORDINATE_KINDS or kind in seen_kinds:
                raise ValueError(f"evidence_profile.{name}.coordinate_comparisons kind is invalid")
            seen_kinds.add(kind)
            _optional_text(comparison["cited_value"], f"{name}.coordinate_comparisons.cited_value", nonempty=True)
            matched_value = comparison["matched_value"]
            _optional_text(matched_value, f"{name}.coordinate_comparisons.matched_value", nonempty=True)
            status = comparison["status"]
            if status not in _METADATA_COORDINATE_STATUSES:
                raise ValueError(f"evidence_profile.{name}.coordinate_comparisons status is invalid")
            if status in {"match", "mismatch"} and matched_value is None:
                raise ValueError(f"evidence_profile.{name}.coordinate_comparisons values are inconsistent")

    conflict_keys = keys & _METADATA_HARD_CONFLICT_KEYS
    if conflict_keys:
        if conflict_keys != _METADATA_HARD_CONFLICT_KEYS or value["metadata_conflict"] is not True:
            raise ValueError(f"evidence_profile.{name} has an incomplete hard-conflict bundle")
        conflicts = value["hard_conflicts"]
        if (
            not isinstance(conflicts, list)
            or not conflicts
            or any(item not in {"author", "year", "venue"} for item in conflicts)
            or len(conflicts) != len(set(conflicts))
        ):
            raise ValueError(f"evidence_profile.{name}.hard_conflicts is invalid")
        for key, label in (
            ("author_conflict", "author"),
            ("year_conflict", "year"),
            ("venue_conflict", "venue"),
        ):
            if type(value[key]) is not bool or value[key] != (label in conflicts):
                raise ValueError(f"evidence_profile.{name}.{key} contradicts hard_conflicts")


def _validate_journal_authority(value: Any, name: str) -> None:
    if not isinstance(value, dict) or set(value) != _METADATA_JOURNAL_AUTHORITY_KEYS:
        raise ValueError(f"evidence_profile.{name} has an invalid field set")
    for key in (
        "status", "registry", "registry_version", "record_id", "cited_venue",
        "canonical_title",
    ):
        if value[key] is None:
            raise ValueError(f"evidence_profile.{name}.{key} is required")
        _optional_text(value[key], f"{name}.{key}", nonempty=True)
    status = value["status"]
    if status not in {"recognized", "unrecognized"}:
        raise ValueError(f"evidence_profile.{name}.status is invalid")
    for key in ("matched_alias", "match_basis"):
        _optional_text(value[key], f"{name}.{key}", nonempty=True)
    snapshot_sha256 = value["snapshot_sha256"]
    if (
        type(snapshot_sha256) is not str
        or re.fullmatch(r"[0-9a-f]{64}", snapshot_sha256) is None
    ):
        raise ValueError(f"evidence_profile.{name} snapshot hash is invalid")
    recognized = status == "recognized"
    if recognized != (value["matched_alias"] is not None):
        raise ValueError(f"evidence_profile.{name} alias is inconsistent")
    if recognized != (
        value["match_basis"] in {
            "canonical_title", "registered_alias",
        }
    ):
        raise ValueError(f"evidence_profile.{name} basis is inconsistent")


def _validate_bibliographic_adjudication(value: Any) -> None:
    if not isinstance(value, dict) or set(value) != _BIBLIOGRAPHIC_ADJUDICATION_KEYS:
        raise ValueError("evidence_profile.bibliographic_adjudication has an invalid field set")
    _optional_text(value["rule_version"], "bibliographic_adjudication.rule_version", nonempty=True)
    if value["outcome"] not in {
        "identified", "identified_with_errors", "refuted", "not_corroborated",
        "checks_incomplete",
    }:
        raise ValueError("evidence_profile.bibliographic_adjudication outcome is invalid")
    if value["identity_status"] not in {
        "identified", "identified_with_errors", "not_identified", "ambiguous",
    }:
        raise ValueError("evidence_profile.bibliographic_adjudication identity status is invalid")
    if value["check_status"] not in {"complete", "incomplete"}:
        raise ValueError("evidence_profile.bibliographic_adjudication check status is invalid")
    if value["correction_status"] not in {
        "not_needed", "identified", "ambiguous", "not_found", "not_attempted",
    }:
        raise ValueError("evidence_profile.bibliographic_adjudication correction status is invalid")
    refutations = value["refutations"]
    if not isinstance(refutations, list):
        raise ValueError("evidence_profile.bibliographic_adjudication refutations must be a list")
    for item in refutations:
        if not isinstance(item, dict) or set(item) != _BIBLIOGRAPHIC_REFUTATION_KEYS:
            raise ValueError("evidence_profile.bibliographic_adjudication refutation has an invalid field set")
        if item["kind"] not in {
            "identifier_not_found", "identifier_targets_other_work",
            "coordinate_mismatch", "coordinate_occupied_by_other_work", "year_mismatch",
            "author_mismatch", "absent_from_complete_issue",
        }:
            raise ValueError("evidence_profile.bibliographic_adjudication refutation kind is invalid")
        for key in ("field", "cited_value", "source", "basis"):
            _optional_text(item[key], f"bibliographic_adjudication.refutations[].{key}", nonempty=True)
        _optional_text(
            item["observed_value"],
            "bibliographic_adjudication.refutations[].observed_value",
            nonempty=True,
        )


def _validate_issue_attestations(value: Any) -> None:
    if not isinstance(value, list) or not value:
        raise ValueError("evidence_profile.issue_attestations must be a non-empty list")
    providers: set[str] = set()
    required = {"provider", "rule_version", "status", "reason", "scope", "target_status",
                "target_member_order", "cited_container", "cited_volume", "cited_issue",
                "journal_title", "completeness_basis", "members", "sources", "observations"}
    for item in value:
        if not isinstance(item, dict) or set(item) != required:
            raise ValueError("evidence_profile.issue_attestations has an invalid field set")
        provider = item["provider"]
        if type(provider) is not str or not provider.strip() or provider in providers:
            raise ValueError("evidence_profile.issue_attestations provider is invalid")
        providers.add(provider)
        _optional_text(item["rule_version"], "issue_attestations.rule_version", nonempty=True)
        _optional_text(item["reason"], "issue_attestations.reason", nonempty=True)
        if item["status"] not in {"complete", "enumerated", "incomplete", "not_applicable"}:
            raise ValueError("evidence_profile.issue_attestations status is invalid")
        if item["target_status"] not in {"present", "absent", "inconclusive"}:
            raise ValueError("evidence_profile.issue_attestations target status is invalid")
        order = item["target_member_order"]
        if order is not None and (type(order) is not int or order < 0):
            raise ValueError("evidence_profile.issue_attestations target member order is invalid")
        for key in ("scope", "cited_container", "cited_volume", "cited_issue", "journal_title", "completeness_basis"):
            _optional_text(item[key], f"issue_attestations.{key}")
        members = item["members"]
        if not isinstance(members, list) or len({str(m.get("record_id")) for m in members if isinstance(m, dict)}) != len(members):
            raise ValueError("evidence_profile.issue_attestations members are invalid")
        for member in members:
            if not isinstance(member, dict) or set(member) != {"record_id", "title", "first_author", "year", "journal", "volume", "issue", "locator", "pmid", "pmcid", "doi", "url"}:
                raise ValueError("evidence_profile.issue_attestations member shape is invalid")
            _optional_text(member["record_id"], "issue_attestations.members.record_id", nonempty=True)
            _optional_text(member["title"], "issue_attestations.members.title", nonempty=True)
            for key in ("first_author", "journal", "volume", "issue", "locator", "pmid", "pmcid", "doi", "url"):
                _optional_text(member[key], f"issue_attestations.members.{key}")
            if member["year"] is not None and type(member["year"]) is not int:
                raise ValueError("evidence_profile.issue_attestations member year is invalid")
        for source in item["sources"]:
            if not isinstance(source, dict) or set(source) != {"role", "url", "response_sha256"}:
                raise ValueError("evidence_profile.issue_attestations source shape is invalid")
            _optional_text(source["role"], "issue_attestations.sources.role", nonempty=True)
            _optional_text(source["url"], "issue_attestations.sources.url")
            if source["response_sha256"] is not None and (type(source["response_sha256"]) is not str or re.fullmatch(r"[0-9a-f]{64}", source["response_sha256"]) is None):
                raise ValueError("evidence_profile.issue_attestations source hash is invalid")
        for observation in item["observations"]:
            if not isinstance(observation, dict) or set(observation) != {"key", "value_type", "text_value", "integer_value"}:
                raise ValueError("evidence_profile.issue_attestations observation shape is invalid")
            _optional_text(observation["key"], "issue_attestations.observations.key", nonempty=True)
            if observation["value_type"] == "text" and isinstance(observation["text_value"], str) and observation["integer_value"] is None:
                continue
            if observation["value_type"] == "integer" and type(observation["integer_value"]) is int and observation["text_value"] is None:
                continue
            raise ValueError("evidence_profile.issue_attestations observation value is invalid")
        materialized = item["status"] in {"complete", "enumerated"}
        if materialized and (
            item["scope"] != "issue"
            or not item["completeness_basis"]
            or not members
            or not item["sources"]
            or any(not source["url"] or source["response_sha256"] is None for source in item["sources"])
        ):
            raise ValueError("evidence_profile.issue_attestations materialized state is incomplete")
        if item["status"] in {"incomplete", "not_applicable"} and (item["target_status"] != "inconclusive" or order is not None or members):
            raise ValueError("evidence_profile.issue_attestations incomplete state asserts evidence")
        if item["status"] == "enumerated" and item["target_status"] == "absent":
            raise ValueError("evidence_profile.issue_attestations enumeration cannot prove absence")
        if item["target_status"] == "present" and (order is None or order >= len(members)):
            raise ValueError("evidence_profile.issue_attestations present target is invalid")
        if item["target_status"] != "present" and order is not None:
            raise ValueError("evidence_profile.issue_attestations non-present target is invalid")


def _validate_identifier_fallback(value: Any) -> None:
    item = _exact_object(
        value,
        required=_FALLBACK_COMMON_KEYS,
        optional={
            "matched_title", "matched_authors", "abstract", "retracted",
            "fulltext_exists", "oa_status", "work_type", "resolution_basis",
            "existence_confidence", "metadata_match", "oa_declared_status",
            "oa_license_urls", "fulltext_links", "book_availability",
            "availability_note", "existence_corroboration",
        },
        name="identifier_fallback",
    )
    status = item["status"]
    via = item["via"]
    if type(status) is not str or type(via) is not str:
        raise ValueError("evidence_profile.identifier_fallback status/via must be text")
    _optional_text(item["reason"], "identifier_fallback.reason")

    if via == "openalex_search":
        if status in {"unverified", "unresolved", "not_found"} and set(item) == _FALLBACK_COMMON_KEYS:
            _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
            return
        weak_keys = _FALLBACK_COMMON_KEYS | {
            "matched_title", "resolution_basis", "existence_confidence", "metadata_match",
        }
        if status == "unverified" and set(item) == weak_keys:
            _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
            _optional_text(item["matched_title"], "identifier_fallback.matched_title")
            if item["resolution_basis"] != "metadata_search" or item["existence_confidence"] != "low":
                raise ValueError("evidence_profile.identifier_fallback weak OpenAlex policy is invalid")
            _validate_metadata_match(item["metadata_match"], "identifier_fallback.metadata_match")
            if _is_minimal_metadata_match(set(item["metadata_match"])):
                raise ValueError("evidence_profile.identifier_fallback OpenAlex metadata must be ordinary")
            return
        required = _FALLBACK_COMMON_KEYS | {
            "matched_title", "abstract", "retracted", "resolution_basis",
            "existence_confidence", "metadata_match", "fulltext_exists",
            "oa_status", "work_type", "fulltext_links",
        }
        optional = {"matched_authors"}
        if status != "resolved" or not required <= set(item) or set(item) - required - optional:
            raise ValueError("evidence_profile.identifier_fallback OpenAlex variant is invalid")
        _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
        _optional_text(item["matched_title"], "identifier_fallback.matched_title")
        if "matched_authors" in item:
            _ordered_texts(item["matched_authors"], "identifier_fallback.matched_authors", unique=False)
        _optional_text(item["abstract"], "identifier_fallback.abstract")
        _optional_text(item["work_type"], "identifier_fallback.work_type")
        _optional_text(item["oa_status"], "identifier_fallback.oa_status", nonempty=True)
        if (
            type(item["retracted"]) is not bool
            or item["resolution_basis"] != "metadata_search"
            or item["existence_confidence"] != "medium"
            or item["fulltext_exists"] not in (True, "unknown")
        ):
            raise ValueError("evidence_profile.identifier_fallback OpenAlex facts are invalid")
        _validate_metadata_match(item["metadata_match"], "identifier_fallback.metadata_match")
        if _is_minimal_metadata_match(set(item["metadata_match"])):
            raise ValueError("evidence_profile.identifier_fallback OpenAlex metadata must be ordinary")
        links = item["fulltext_links"]
        if not isinstance(links, list):
            raise ValueError("evidence_profile.identifier_fallback.fulltext_links must be a list")
        for link in links:
            _exact_object(
                link,
                required={"url"},
                optional={"content_type", "intended_application"},
                name="identifier_fallback.fulltext_links[]",
            )
            _optional_text(link["url"], "identifier_fallback.fulltext_links[].url", nonempty=True)
            for key in ("content_type", "intended_application"):
                if key in link:
                    _optional_text(link[key], f"identifier_fallback.fulltext_links[].{key}")
        return

    if via == "crossref_metadata":
        if status in {"unverified", "unresolved", "not_found"} and set(item) == _FALLBACK_COMMON_KEYS:
            _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
            return
        weak_keys = _FALLBACK_COMMON_KEYS | {
            "matched_title", "resolution_basis", "existence_confidence", "metadata_match",
        }
        # "unresolved": a weak candidate, while another Crossref search got no answer.
        if status in {"unverified", "unresolved"} and set(item) == weak_keys:
            _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
            _optional_text(item["matched_title"], "identifier_fallback.matched_title")
            if item["resolution_basis"] != "metadata_search" or item["existence_confidence"] != "low":
                raise ValueError("evidence_profile.identifier_fallback weak Crossref policy is invalid")
            _validate_metadata_match(item["metadata_match"], "identifier_fallback.metadata_match")
            if _is_minimal_metadata_match(set(item["metadata_match"])):
                raise ValueError("evidence_profile.identifier_fallback weak Crossref metadata must be ordinary")
            return
        required = _FALLBACK_COMMON_KEYS | {
            "matched_title", "abstract", "retracted", "resolution_basis",
            "existence_confidence", "metadata_match", "fulltext_exists",
            "oa_status", "work_type", "fulltext_links",
        }
        optional = {"matched_authors", "oa_declared_status", "oa_license_urls"}
        if status != "resolved" or not required <= set(item) or set(item) - required - optional:
            raise ValueError("evidence_profile.identifier_fallback Crossref variant is invalid")
        _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
        _optional_text(item["matched_title"], "identifier_fallback.matched_title")
        if "matched_authors" in item:
            _ordered_texts(item["matched_authors"], "identifier_fallback.matched_authors", unique=False)
        _optional_text(item["abstract"], "identifier_fallback.abstract")
        _optional_text(item["work_type"], "identifier_fallback.work_type")
        if type(item["retracted"]) is not bool:
            raise ValueError("evidence_profile.identifier_fallback Crossref retracted must be boolean")
        if item["resolution_basis"] != "metadata_search" or item["existence_confidence"] != "medium":
            raise ValueError("evidence_profile.identifier_fallback resolved Crossref policy is invalid")
        if item["fulltext_exists"] not in (True, "unknown") or item["oa_status"] != "unknown":
            raise ValueError("evidence_profile.identifier_fallback Crossref availability is invalid")
        _validate_metadata_match(item["metadata_match"], "identifier_fallback.metadata_match")
        if _is_minimal_metadata_match(set(item["metadata_match"])):
            raise ValueError("evidence_profile.identifier_fallback Crossref metadata must be ordinary")
        if "oa_declared_status" in item and item["oa_declared_status"] not in {"open", "licensed"}:
            raise ValueError("evidence_profile.identifier_fallback.oa_declared_status is invalid")
        if "oa_license_urls" in item:
            _ordered_texts(item["oa_license_urls"], "identifier_fallback.oa_license_urls", unique=False)
        links = item["fulltext_links"]
        if not isinstance(links, list):
            raise ValueError("evidence_profile.identifier_fallback.fulltext_links must be a list")
        for link in links:
            _exact_object(
                link,
                required={"url"},
                optional={"content_type", "intended_application"},
                name="identifier_fallback.fulltext_links[]",
            )
            _optional_text(link["url"], "identifier_fallback.fulltext_links[].url", nonempty=True)
            for key in ("content_type", "intended_application"):
                if key in link:
                    _optional_text(link[key], f"identifier_fallback.fulltext_links[].{key}")
        return

    if via == "pubmed_citation_match":
        if status in {"unresolved", "not_found", "ambiguous"} and set(item) == _FALLBACK_COMMON_KEYS:
            _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
            return
        required = _FALLBACK_COMMON_KEYS | {
            "matched_title", "matched_authors", "abstract", "retracted",
            "fulltext_exists", "oa_status", "work_type", "resolution_basis",
            "existence_confidence", "metadata_match", "fulltext_links",
        }
        if status not in {"resolved", "unverified"} or set(item) != required:
            raise ValueError("evidence_profile.identifier_fallback PubMed citation-match variant is invalid")
        _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
        _optional_text(item["matched_title"], "identifier_fallback.matched_title")
        _ordered_texts(item["matched_authors"], "identifier_fallback.matched_authors", unique=False)
        _optional_text(item["abstract"], "identifier_fallback.abstract")
        if (
            item["retracted"] is not False
            or item["fulltext_exists"] != "unknown"
            or item["oa_status"] != "unknown"
            or item["work_type"] != "article"
            or item["resolution_basis"] != "metadata_search"
            or item["existence_confidence"] != ("medium" if status == "resolved" else "low")
            or item["fulltext_links"] != []
        ):
            raise ValueError("evidence_profile.identifier_fallback PubMed citation-match facts are invalid")
        _validate_metadata_match(item["metadata_match"], "identifier_fallback.metadata_match")
        return

    book_vias = {"openlibrary", "googlebooks", "openlibrary/googlebooks", "openlibrary+googlebooks"}
    if via not in book_vias:
        raise ValueError("evidence_profile.identifier_fallback via is unsupported")
    if status == "resolved":
        required = _FALLBACK_COMMON_KEYS | {
            "matched_title", "matched_authors", "abstract", "retracted",
            "fulltext_exists", "oa_status", "work_type", "book_availability",
            "availability_note", "existence_corroboration",
        }
        # Only a book found by title carries the comparison; one found by ISBN does not.
        if set(item) - {"metadata_match"} != required or via not in {"openlibrary", "googlebooks"}:
            raise ValueError("evidence_profile.identifier_fallback resolved-book variant is invalid")
        if "metadata_match" in item:
            _validate_metadata_match(item["metadata_match"], "identifier_fallback.metadata_match")
            if _is_minimal_metadata_match(set(item["metadata_match"])):
                raise ValueError("evidence_profile.identifier_fallback book metadata must be ordinary")
        _optional_text(item["matched_title"], "identifier_fallback.matched_title")
        _ordered_texts(item["matched_authors"], "identifier_fallback.matched_authors", unique=False)
        _optional_text(item["abstract"], "identifier_fallback.abstract")
        _optional_text(item["availability_note"], "identifier_fallback.availability_note")
        if (
            item["retracted"] is not False
            or item["fulltext_exists"] != "unknown"
            or item["oa_status"] != "unknown"
            or item["work_type"] != "book"
            or item["book_availability"] not in {"full", "partial", "none", "unknown"}
            or item["existence_corroboration"] != "corroborated"
        ):
            raise ValueError("evidence_profile.identifier_fallback resolved-book facts are invalid")
        return
    if status not in {"unresolved", "not_found", "unverified"}:
        raise ValueError("evidence_profile.identifier_fallback book status is invalid")
    _optional_text(item["reason"], "identifier_fallback.reason", nonempty=True)
    if set(item) - (_FALLBACK_COMMON_KEYS | {"existence_corroboration"}):
        raise ValueError("evidence_profile.identifier_fallback book failure has extra fields")
    if "existence_corroboration" in item and item["existence_corroboration"] not in {"searched_not_found", "none"}:
        raise ValueError("evidence_profile.identifier_fallback existence corroboration is invalid")
