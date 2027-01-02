#!/usr/bin/env python3
# core/infra/db/resolve_attempt_metadata_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Metadata-match and registered-coordinate validation for Resolve attempts."""

from __future__ import annotations

import copy
import hashlib
import re
from typing import Any
from .resolve_attempt_fields import (
    GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD,
    JsonDict,
    METADATA_CONFLICT_FIELDS,
    METADATA_COORDINATE_COMPARISONS_FIELD,
    METADATA_COORDINATE_KINDS,
    METADATA_COORDINATE_STATUSES,
    METADATA_MINIMAL_FIELDS,
    METADATA_MINIMAL_OPTIONAL_FIELDS,
    METADATA_ORDINAL_FIELDS,
    METADATA_ORDINARY_FIELDS,
    PUBLISHER_NATIVE_URI_PROOF_FIELD,
    PUBLISHER_NATIVE_URI_PROOF_FIELDS,
    REGISTERED_COORDINATE_CERTIFICATE_FIELD,
    REGISTERED_COORDINATE_CERTIFICATE_RULE_VERSION,
    TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD,
)
from .resolve_attempt_values import (
    _fraction,
    _text,
)
from .resolve_attempt_locator_validation import (
    _generic_locator_certificate_error,
    _validate_generic_article_locator_certificate,
    _validate_generic_locator_venue_companion,
)


def _is_minimal_metadata_match(keys: set[str]) -> bool:
    return METADATA_MINIMAL_FIELDS <= keys <= METADATA_MINIMAL_FIELDS | METADATA_MINIMAL_OPTIONAL_FIELDS


def _validate_metadata_match(value: Any) -> JsonDict:
    if type(value) is not dict:
        raise ValueError("resolve attempt metadata_match must be an object")
    keys = set(value)
    if _is_minimal_metadata_match(keys):
        _fraction(value["title_overlap"], "metadata_match.title_overlap")
        if value["matched_year"] is not None and type(value["matched_year"]) is not int:
            raise ValueError("resolve attempt metadata_match.matched_year must be integer or null")
        if "year_match" in value and (
            type(value["year_match"]) is not bool
            or value["matched_year"] is None or value["matched_year"] <= 0
        ):
            raise ValueError("resolve attempt metadata_match.year_match requires a positive matched_year and a boolean")
        if "year_mismatch_plausible" in value and (
            value["year_mismatch_plausible"] is not True or value.get("year_match") is not False
        ):
            raise ValueError("resolve attempt metadata_match.year_mismatch_plausible requires a year mismatch")
        return dict(value)

    allowed = (
        METADATA_ORDINARY_FIELDS
        | METADATA_ORDINAL_FIELDS
        | METADATA_CONFLICT_FIELDS
        | {
            "year_mismatch_plausible",
            METADATA_COORDINATE_COMPARISONS_FIELD,
            PUBLISHER_NATIVE_URI_PROOF_FIELD,
            REGISTERED_COORDINATE_CERTIFICATE_FIELD,
            GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD,
            TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD,
        }
    )
    if not METADATA_ORDINARY_FIELDS <= keys or keys - allowed:
        raise ValueError("resolve attempt metadata_match has an invalid field set")
    _fraction(value["score"], "metadata_match.score", nullable=False)
    _fraction(value["title_overlap"], "metadata_match.title_overlap")
    _fraction(value["venue_overlap"], "metadata_match.venue_overlap")
    if type(value["author_match"]) is not bool:
        raise ValueError("resolve attempt metadata_match.author_match must be boolean")
    # None records a year that could not be compared (no source or cited year),
    # which must never be persisted as a mismatch.
    if value["year_match"] is not None and type(value["year_match"]) is not bool:
        raise ValueError("resolve attempt metadata_match.year_match must be boolean or null")
    for key in ("cited_first_author", "matched_first_author", "matched_venue"):
        _text(value[key], f"metadata_match.{key}", nullable=True)
    if value["matched_year"] is not None and type(value["matched_year"]) is not int:
        raise ValueError("resolve attempt metadata_match.matched_year must be integer or null")
    if PUBLISHER_NATIVE_URI_PROOF_FIELD in value:
        _validate_publisher_native_uri_proof(value[PUBLISHER_NATIVE_URI_PROOF_FIELD])
    if REGISTERED_COORDINATE_CERTIFICATE_FIELD in value:
        _validate_registered_coordinate_certificate(
            value[REGISTERED_COORDINATE_CERTIFICATE_FIELD],
        )
    generic_certificate = None
    if GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD in value:
        generic_certificate = _validate_generic_article_locator_certificate(
            value[GENERIC_ARTICLE_LOCATOR_CERTIFICATE_FIELD],
        )
    if TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD in value:
        if generic_certificate is None:
            raise _generic_locator_certificate_error(
                "native venue companion has no generic article locator certificate",
            )
        _validate_generic_locator_venue_companion(
            value[TITLELESS_NATIVE_VENUE_COMPOSITION_FIELD], generic_certificate,
        )
    elif (
        generic_certificate is not None
        and generic_certificate["native_venue"].get("mode") == "ordered_primary_short"
    ):
        raise _generic_locator_certificate_error("native venue companion is required")

    ordinal_keys = keys & METADATA_ORDINAL_FIELDS
    if ordinal_keys:
        if ordinal_keys != METADATA_ORDINAL_FIELDS or value["ordinal_conflict"] is not True:
            raise ValueError("resolve attempt metadata_match ordinal bundle is invalid")
        for key in ("cited_ordinals", "matched_ordinals"):
            items = value[key]
            if (
                type(items) is not list
                or not items
                or any(type(item) is not int for item in items)
                or items != sorted(set(items))
            ):
                raise ValueError(f"resolve attempt metadata_match.{key} is invalid")
    if "year_mismatch_plausible" in value and value["year_mismatch_plausible"] is not True:
        raise ValueError("resolve attempt metadata_match year mismatch flag is invalid")

    comparisons = value.get(METADATA_COORDINATE_COMPARISONS_FIELD)
    if comparisons is not None:
        if type(comparisons) is not list or not comparisons:
            raise ValueError("resolve attempt metadata coordinate comparisons are invalid")
        seen_kinds: set[str] = set()
        for comparison in comparisons:
            if type(comparison) is not dict or set(comparison) != {
                "kind", "cited_value", "matched_value", "status",
            }:
                raise ValueError("resolve attempt metadata coordinate comparison has an invalid field set")
            kind = comparison["kind"]
            if kind not in METADATA_COORDINATE_KINDS or kind in seen_kinds:
                raise ValueError("resolve attempt metadata coordinate comparison kind is invalid")
            seen_kinds.add(kind)
            _text(comparison["cited_value"], "metadata coordinate cited value", nonempty=True)
            matched_value = comparison["matched_value"]
            _text(matched_value, "metadata coordinate matched value", nullable=True)
            status = comparison["status"]
            if status not in METADATA_COORDINATE_STATUSES:
                raise ValueError("resolve attempt metadata coordinate comparison status is invalid")
            if status in {"match", "mismatch"} and matched_value is None:
                raise ValueError("resolve attempt metadata coordinate comparison values are inconsistent")

    conflict_keys = keys & METADATA_CONFLICT_FIELDS
    if conflict_keys:
        if conflict_keys != METADATA_CONFLICT_FIELDS or value["metadata_conflict"] is not True:
            raise ValueError("resolve attempt metadata_match conflict bundle is invalid")
        conflicts = value["hard_conflicts"]
        if (
            type(conflicts) is not list
            or not conflicts
            or any(item not in {"author", "year", "venue"} for item in conflicts)
            or len(conflicts) != len(set(conflicts))
        ):
            raise ValueError("resolve attempt metadata_match hard conflicts are invalid")
        for key, label in (
            ("author_conflict", "author"),
            ("year_conflict", "year"),
            ("venue_conflict", "venue"),
        ):
            if type(value[key]) is not bool or value[key] != (label in conflicts):
                raise ValueError("resolve attempt metadata_match conflicts are inconsistent")
    return copy.deepcopy(value)


def _validate_publisher_native_uri_proof(value: Any) -> JsonDict:
    if type(value) is not dict or set(value) != PUBLISHER_NATIVE_URI_PROOF_FIELDS:
        raise ValueError("resolve attempt publisher native URI proof has an invalid field set")
    if type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("resolve attempt publisher native URI proof version is invalid")
    for key in (
        "selected_doi", "source_uri", "source_pii", "crossref_request_url",
        "publisher_request_url", "publisher_final_url",
    ):
        _text(value[key], f"publisher native URI proof {key}", nonempty=True)
    source_digest = value["source_entry_sha256"]
    if type(source_digest) is not str or re.fullmatch(r"[0-9a-f]{64}", source_digest) is None:
        raise ValueError("resolve attempt publisher native URI proof source_entry_sha256 is invalid")
    for key in ("crossref_http_status", "publisher_http_status"):
        if type(value[key]) is not int:
            raise ValueError(f"resolve attempt publisher native URI proof {key} must be integer")
    for body_key, digest_key in (
        ("crossref_response_body", "crossref_response_sha256"),
        ("publisher_response_body", "publisher_response_sha256"),
    ):
        body = _text(value[body_key], f"publisher native URI proof {body_key}", nonempty=True)
        digest = value[digest_key]
        if type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            raise ValueError(f"resolve attempt publisher native URI proof {digest_key} is invalid")
        if hashlib.sha256(body.encode("utf-8")).hexdigest() != digest:
            raise ValueError(f"resolve attempt publisher native URI proof {digest_key} does not match its body")
    return copy.deepcopy(value)


def _registered_coordinate_certificate_error(detail: str) -> ValueError:
    return ValueError(f"resolve attempt registered coordinate certificate {detail} is invalid")


def _validate_registered_coordinate_certificate(value: Any) -> JsonDict:
    required = {
        "rule_version", "registry", "registry_version", "record_id",
        "snapshot_sha256", "candidate_issns",
    }
    if type(value) is not dict or set(value) != required:
        raise _registered_coordinate_certificate_error("field set")
    if (
        _text(value["rule_version"], "registered coordinate certificate rule_version", nonempty=True)
        != REGISTERED_COORDINATE_CERTIFICATE_RULE_VERSION
        or _text(value["registry"], "registered coordinate certificate registry", nonempty=True)
        != "nlm-pubmed"
    ):
        raise _registered_coordinate_certificate_error("rule or registry")
    _text(value["registry_version"], "registered coordinate certificate registry_version", nonempty=True)
    _text(value["record_id"], "registered coordinate certificate record_id", nonempty=True)
    snapshot_sha256 = _text(
        value["snapshot_sha256"],
        "registered coordinate certificate snapshot_sha256",
        nonempty=True,
    )
    if re.fullmatch(r"[0-9a-f]{64}", snapshot_sha256) is None:
        raise _registered_coordinate_certificate_error("snapshot_sha256")

    candidate_issns = value["candidate_issns"]
    if type(candidate_issns) is not list or not candidate_issns:
        raise _registered_coordinate_certificate_error("candidate_issns")
    for issn in candidate_issns:
        _text(issn, "registered coordinate certificate ISSN", nonempty=True)
        if re.fullmatch(r"[0-9]{4}-[0-9]{3}[0-9X]", issn) is None:
            raise _registered_coordinate_certificate_error("ISSN format")
        compact = issn.replace("-", "")
        weighted_sum = sum(
            int(char) * weight
            for char, weight in zip(compact[:7], range(8, 1, -1))
        )
        remainder = (11 - weighted_sum % 11) % 11
        expected_check_digit = "X" if remainder == 10 else str(remainder)
        if compact[7] != expected_check_digit:
            raise _registered_coordinate_certificate_error("ISSN check digit")
    if candidate_issns != sorted(set(candidate_issns)):
        raise _registered_coordinate_certificate_error("ISSN ordering or duplicates")
    return copy.deepcopy(value)
