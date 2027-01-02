#!/usr/bin/env python3
# core/infra/db/resolve_attempt_validation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Native-proof, provider and fetch-repair validation for Resolve attempts."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import urllib.parse
from typing import Any
from .coordinate_identity_proof_storage import COORDINATE_IDENTITY_PROOF_FIELD, normalize_coordinate_identity_proof
from .resolve_attempt_fields import (
    CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS,
    CROSSREF_NATIVE_WORK_PROOF_FIELD,
    CROSSREF_NATIVE_WORK_PROOF_FIELDS,
    DATACITE_NATIVE_DOI_PROOF_FIELD,
    DATACITE_NATIVE_DOI_PROOF_FIELDS,
    DIRECT_ATTEMPT_FIELDS,
    EXECUTION_ATTEMPT_FIELDS,
    FETCH_REPAIR_FIELDS,
    FULLTEXT_LINK_FIELDS,
    FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS,
    IDENTITY_CONTEXT_FIELDS,
    JsonDict,
    NULLABLE_PROVIDER_TEXT_FIELDS,
    PROVIDER_ATTEMPT_KINDS,
    PROVIDER_BOOLEAN_FIELDS,
    PROVIDER_FIELDS,
    PROVIDER_TEXT_FIELDS,
    RETRACTION_BASIS_VALUES,
)
from .resolve_attempt_values import (
    _finite_number,
    _identifier_map,
    _provider_title_aliases,
    _text,
    _text_list,
)
from .resolve_attempt_metadata_validation import (
    _validate_metadata_match,
)


def _validate_crossref_native_work_proof(value: Any) -> JsonDict:
    if type(value) is dict and value.get("version") == 2:
        return _validate_crossref_native_article_proof(value)
    if type(value) is not dict or set(value) != CROSSREF_NATIVE_WORK_PROOF_FIELDS:
        raise ValueError("resolve attempt Crossref native work proof has an invalid field set")
    if type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("resolve attempt Crossref native work proof version is invalid")
    requested_doi = _text(
        value["requested_doi"], "Crossref native work proof requested_doi", nonempty=True,
    )
    if re.fullmatch(r"10\.\d{4,9}/[^\s]+", requested_doi) is None:
        raise ValueError("resolve attempt Crossref native work proof DOI is invalid")
    expected_url = (
        "https://api.crossref.org/works/" + urllib.parse.quote(requested_doi)
    )
    if value["request_url"] != expected_url:
        raise ValueError("resolve attempt Crossref native work proof request URL is invalid")
    if type(value["http_status"]) is not int or value["http_status"] != 200:
        raise ValueError("resolve attempt Crossref native work proof HTTP status is invalid")
    body = _text(
        value["response_body"], "Crossref native work proof response_body", nonempty=True,
    )
    digest = value["response_sha256"]
    if type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("resolve attempt Crossref native work proof response_sha256 is invalid")
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != digest:
        raise ValueError("resolve attempt Crossref native work proof body digest does not match")
    try:
        payload = json.loads(body)
    except (TypeError, ValueError) as exc:
        raise ValueError("resolve attempt Crossref native work proof body is malformed") from exc
    message = payload.get("message") if isinstance(payload, dict) else None
    returned_doi = message.get("DOI") if isinstance(message, dict) else None
    if (
        not isinstance(returned_doi, str)
        or returned_doi.strip().casefold() != requested_doi.casefold()
        or message.get("type") != "posted-content"
        or message.get("subtype") != "preprint"
    ):
        raise ValueError("resolve attempt Crossref native work proof body is not the requested preprint")
    return copy.deepcopy(value)


def _validate_crossref_native_article_proof(value: Any) -> JsonDict:
    """Validate a source-bound direct journal-article response proof."""
    if type(value) is not dict or set(value) != CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS:
        raise ValueError("resolve attempt Crossref native article proof has an invalid field set")
    if type(value["version"]) is not int or value["version"] != 2:
        raise ValueError("resolve attempt Crossref native article proof version is invalid")
    requested_doi = _text(
        value["requested_doi"], "Crossref native article proof requested_doi", nonempty=True,
    )
    if re.fullmatch(r"10\.\d{4,9}/[^\s]+", requested_doi) is None:
        raise ValueError("resolve attempt Crossref native article proof DOI is invalid")
    expected_url = (
        "https://api.crossref.org/works/" + urllib.parse.quote(requested_doi)
    )
    if value["request_url"] != expected_url:
        raise ValueError("resolve attempt Crossref native article proof request URL is invalid")
    if type(value["http_status"]) is not int or value["http_status"] != 200:
        raise ValueError("resolve attempt Crossref native article proof HTTP status is invalid")
    body = value["response_body"]
    if type(body) is not str or not body.strip() or "\x00" in body:
        raise ValueError("Crossref native article proof response_body is invalid")
    digest = value["response_sha256"]
    if type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("resolve attempt Crossref native article proof response_sha256 is invalid")
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != digest:
        raise ValueError("resolve attempt Crossref native article proof body digest does not match")
    source_digest = value["source_raw_sha256"]
    if type(source_digest) is not str or re.fullmatch(r"[0-9a-f]{64}", source_digest) is None:
        raise ValueError("resolve attempt Crossref native article proof source hash is invalid")
    try:
        payload = json.loads(body)
    except (TypeError, ValueError) as exc:
        raise ValueError("resolve attempt Crossref native article proof body is malformed") from exc
    message = payload.get("message") if isinstance(payload, dict) else None
    returned_doi = message.get("DOI") if isinstance(message, dict) else None
    if (
        not isinstance(returned_doi, str)
        or returned_doi.strip().casefold() != requested_doi.casefold()
        or message.get("type") != "journal-article"
    ):
        raise ValueError(
            "resolve attempt Crossref native article proof body is not the requested journal article"
        )
    return copy.deepcopy(value)


def _validate_datacite_native_doi_proof(value: Any) -> JsonDict:
    if type(value) is not dict or set(value) != DATACITE_NATIVE_DOI_PROOF_FIELDS:
        raise ValueError("DataCite native DOI proof has an invalid field set")
    if type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("DataCite native DOI proof version is invalid")
    requested_doi = _text(
        value["requested_doi"], "DataCite native DOI proof requested DOI", nonempty=True,
    )
    if re.fullmatch(r"10\.\d{4,9}/[^\s]+", requested_doi, flags=re.IGNORECASE) is None:
        raise ValueError("DataCite native DOI proof requested DOI is invalid")
    expected_url = (
        "https://api.datacite.org/dois/" + urllib.parse.quote(requested_doi)
    )
    if value["request_url"] != expected_url:
        raise ValueError("DataCite native DOI proof request URL is invalid")
    if type(value["http_status"]) is not int or value["http_status"] != 200:
        raise ValueError("DataCite native DOI proof HTTP status is invalid")
    body = _text(
        value["response_body"], "DataCite native DOI proof response body", nonempty=True,
    )
    digest = value["response_sha256"]
    if type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("DataCite native DOI proof response digest is invalid")
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != digest:
        raise ValueError("DataCite native DOI proof body digest does not match")
    try:
        payload = json.loads(body)
    except (TypeError, ValueError) as exc:
        raise ValueError("DataCite native DOI proof body is malformed") from exc
    record = payload.get("data") if isinstance(payload, dict) else None
    attributes = record.get("attributes") if isinstance(record, dict) else None
    record_id = record.get("id") if isinstance(record, dict) else None
    record_doi = attributes.get("doi") if isinstance(attributes, dict) else None
    if (
        not isinstance(record, dict)
        or record.get("type") != "dois"
        or not isinstance(record_id, str)
        or record_id.strip().casefold() != requested_doi.casefold()
        or not isinstance(attributes, dict)
        or not isinstance(record_doi, str)
        or record_doi.strip().casefold() != requested_doi.casefold()
    ):
        raise ValueError("DataCite native DOI proof body is not the requested DOI record")
    return copy.deepcopy(value)


def _validate_identity_context(value: Any) -> JsonDict:
    if type(value) is not dict or set(value) - IDENTITY_CONTEXT_FIELDS:
        raise ValueError("resolve attempt fulltext link identity_context is invalid")
    for key in (
        "title",
        "provider",
        "provider_record_id",
        "first_author",
        "canonical_url",
        "landing_page_url",
        "expected_document_title",
        "official_document_relation",
    ):
        if key in value:
            _text(value[key], f"identity_context.{key}", nullable=True)
    if "year" in value:
        year = value["year"]
        if year is not None and (isinstance(year, bool) or not isinstance(year, (int, str))):
            raise ValueError("resolve attempt identity_context.year is invalid")
    if "authors" in value:
        _text_list(value["authors"], "identity_context.authors")
    if "identifiers" in value:
        _identifier_map(value["identifiers"], "identity_context.identifiers")
    if "source_confidence" in value:
        _finite_number(value["source_confidence"], "identity_context.source_confidence", nullable=True)
    if "canonical_host" in value and type(value["canonical_host"]) is not bool:
        raise ValueError("resolve attempt identity_context.canonical_host must be boolean")
    if "official" in value and type(value["official"]) is not bool:
        raise ValueError("resolve attempt identity_context.official must be boolean")
    return copy.deepcopy(value)


def _validate_fulltext_links(value: Any) -> list[JsonDict]:
    if type(value) is not list:
        raise ValueError("resolve attempt fulltext_links must be a list")
    out: list[JsonDict] = []
    for raw in value:
        if type(raw) is not dict or "url" not in raw or set(raw) - FULLTEXT_LINK_FIELDS:
            raise ValueError("resolve attempt fulltext link has an invalid field set")
        _text(raw["url"], "fulltext link URL", nonempty=True)
        for key in FULLTEXT_LINK_OPTIONAL_TEXT_FIELDS:
            if key in raw:
                _text(raw[key], f"fulltext link {key}", nullable=True)
        if "identity_context" in raw:
            _validate_identity_context(raw["identity_context"])
        out.append(copy.deepcopy(raw))
    return out


def _validate_provider_attempt(raw: JsonDict, kind: str) -> JsonDict:
    extras: set[str] = set()
    if kind == "identifier_validation":
        extras = {"identifier_type", "identifier_value"}
    elif kind == "identifier_fallback":
        extras = {"attempt_kind", "provider_via"}
    elif kind == "enrichment":
        extras = {"enrichment_only"}
    unknown = set(raw) - PROVIDER_FIELDS - extras
    if unknown:
        raise ValueError(f"unknown resolve attempt field: {sorted(unknown)[0]}")
    _text(raw.get("status"), "status", nonempty=True)
    _text(raw.get("via"), "via", nonempty=True)
    if "reason" in raw:
        _text(raw["reason"], "reason", nullable=True)
    for key in PROVIDER_TEXT_FIELDS:
        if key in raw:
            _text(raw[key], key, nullable=key in NULLABLE_PROVIDER_TEXT_FIELDS)
    if "coordinate_finding" in raw:
        from core.resolve.matching.coordinate_occupant import coordinate_finding_consistent

        if not coordinate_finding_consistent(raw):
            raise ValueError("resolve attempt coordinate_finding is invalid")
    for key in PROVIDER_BOOLEAN_FIELDS:
        if key in raw and type(raw[key]) is not bool:
            raise ValueError(f"resolve attempt {key} must be boolean")
    basis = raw.get("retraction_basis")
    if basis is not None:
        if basis not in RETRACTION_BASIS_VALUES:
            raise ValueError("resolve attempt retraction_basis is not a known basis")
        if raw.get("retracted") is not True:
            raise ValueError("resolve attempt retraction_basis requires retracted=True")
    if "fulltext_exists" in raw:
        fulltext_exists = raw["fulltext_exists"]
        if type(fulltext_exists) is not bool and fulltext_exists != "unknown":
            raise ValueError("resolve attempt fulltext_exists is invalid")
    if "http_status" in raw and type(raw["http_status"]) is not int:
        raise ValueError("resolve attempt http_status must be an integer")
    if "matched_year" in raw:
        year = raw["matched_year"]
        if year is not None and (isinstance(year, bool) or not isinstance(year, (int, str))):
            raise ValueError("resolve attempt matched_year is invalid")
    for key in ("article_ids", "identifiers"):
        if key in raw:
            _identifier_map(raw[key], key)
    for key in ("matched_authors", "oa_license_urls"):
        if key in raw:
            _text_list(raw[key], key)
    if "matched_title_aliases" in raw:
        _provider_title_aliases(raw["matched_title_aliases"])
    if "fulltext_availability" in raw:
        item = raw["fulltext_availability"]
        if type(item) is not dict or not {"status", "scope", "observed_by"} <= set(item) or set(item) - {"status", "scope", "observed_by", "reason"}:
            raise ValueError("resolve attempt fulltext_availability has an invalid field set")
        for key in ("status", "scope", "observed_by"):
            _text(item[key], f"fulltext_availability.{key}", nonempty=True)
        if "reason" in item:
            _text(item["reason"], "fulltext_availability.reason", nullable=True)
    if "metadata_match" in raw:
        _validate_metadata_match(raw["metadata_match"])
    if "resolved_identifier" in raw:
        item = raw["resolved_identifier"]
        if type(item) is not dict or set(item) != {"type", "value", "validated_via"}:
            raise ValueError("resolve attempt resolved_identifier has an invalid field set")
        for key in ("type", "value", "validated_via"):
            _text(item[key], f"resolved_identifier.{key}", nonempty=True)
    if "trial_registration" in raw:
        item = raw["trial_registration"]
        if type(item) is not dict or set(item) != {"registry", "id", "status", "url"}:
            raise ValueError("resolve attempt trial_registration has an invalid field set")
        _text(item["registry"], "trial_registration.registry", nonempty=True)
        _text(item["id"], "trial_registration.id", nonempty=True)
        _text(item["status"], "trial_registration.status", nullable=True)
        _text(item["url"], "trial_registration.url", nullable=True)
    if "identity_search" in raw:
        item = raw["identity_search"]
        if type(item) is not dict or set(item) != {"resolver", "query_contract", "completion", "outcome"}:
            raise ValueError("resolve attempt identity_search has an invalid field set")
        _text(item["resolver"], "identity_search.resolver", nonempty=True)
        _text(item["query_contract"], "identity_search.query_contract", nonempty=True)
        if item["completion"] not in {"complete", "incomplete"} or item["outcome"] not in {"no_compatible_identity", "candidate_incompatible", "compatible_identity", "inconclusive"}:
            raise ValueError("resolve attempt identity_search outcome is invalid")
        if (item["completion"] == "incomplete") != (item["outcome"] == "inconclusive"):
            raise ValueError("identity search completion contradicts outcome")
    coordinate_proof = None
    if COORDINATE_IDENTITY_PROOF_FIELD in raw:
        try:
            coordinate_proof = normalize_coordinate_identity_proof(
                raw[COORDINATE_IDENTITY_PROOF_FIELD],
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("resolve attempt coordinate identity proof is malformed") from exc
    if CROSSREF_NATIVE_WORK_PROOF_FIELD in raw:
        proof = _validate_crossref_native_work_proof(
            raw[CROSSREF_NATIVE_WORK_PROOF_FIELD],
        )
        if coordinate_proof is not None and proof.get("version") != 2:
            raise ValueError("coordinate identity proof requires a native Crossref journal receipt")
        requested_doi = proof["requested_doi"].casefold()
        if proof["version"] == 1:
            if raw["status"] != "resolved" or raw["via"] not in {
                "crossref", "identifier_validation:crossref",
            }:
                raise ValueError("resolve attempt Crossref native proof is not attached to a direct result")
            if kind == "identifier_validation" and (
                str(raw.get("identifier_value") or "").strip().casefold() != requested_doi
            ):
                raise ValueError("resolve attempt Crossref native proof DOI does not match identifier value")
            if raw.get("doi") is not None and (
                str(raw.get("doi")).strip().casefold() != requested_doi
            ):
                raise ValueError("resolve attempt Crossref native proof DOI does not match provider DOI")
        else:
            if coordinate_proof is not None:
                native_receipt = coordinate_proof["native_receipt"]
                selected = coordinate_proof["selected_identifier"]
                direct_result = (
                    kind == "provider_result"
                    and raw.get("via") == "crossref"
                )
                validation_attempt = (
                    kind == "identifier_validation"
                    and raw.get("via") == "identifier_validation:crossref"
                    and raw.get("identifier_type") == "doi"
                    and str(raw.get("identifier_value") or "").strip().casefold() == requested_doi
                )
                if (
                    native_receipt != proof
                    or kind not in {"provider_result", "identifier_validation"}
                    or raw["status"] != "resolved"
                    or raw.get("via") not in {"crossref", "identifier_validation:crossref"}
                    or raw.get("work_type") != "journal-article"
                    or selected.get("type") != "doi"
                    or str(selected.get("value") or "").strip().casefold() != requested_doi
                    or not (direct_result or validation_attempt)
                    or raw.get("resolution_basis") == "metadata_search"
                    or (
                        raw.get("doi") is not None
                        and str(raw["doi"]).strip().casefold() != requested_doi
                    )
                ):
                    raise ValueError(
                        "resolve attempt Crossref coordinate proof is not attached to a direct declared DOI result"
                    )
            else:
                resolved = raw.get("resolved_identifier")
                identity_search = raw.get("identity_search")
                if (
                    kind != "provider_result"
                    or raw["status"] != "resolved"
                    or raw["via"] != "crossref_metadata"
                    or raw.get("resolution_basis") != "metadata_search"
                    or raw.get("work_type") != "journal-article"
                    or not isinstance(resolved, dict)
                    or resolved.get("type") != "doi"
                    or str(resolved.get("value") or "").strip().casefold() != requested_doi
                    or resolved.get("validated_via")
                    != "crossref:ambiguous_title_journal_boundary_certificate"
                    or not isinstance(identity_search, dict)
                    or identity_search.get("completion") != "complete"
                    or identity_search.get("outcome") != "compatible_identity"
                ):
                    raise ValueError(
                        "resolve attempt Crossref native article proof is not attached to its admitted search result"
                    )
                if raw.get("doi") is None or str(raw.get("doi")).strip().casefold() != requested_doi:
                    raise ValueError("resolve attempt Crossref native article proof DOI does not match provider DOI")
    elif coordinate_proof is not None:
        raise ValueError("resolve attempt coordinate identity proof has no native Crossref receipt")
    if DATACITE_NATIVE_DOI_PROOF_FIELD in raw:
        proof = _validate_datacite_native_doi_proof(
            raw[DATACITE_NATIVE_DOI_PROOF_FIELD],
        )
        if (
            kind != "identifier_validation"
            or raw.get("status") != "resolved"
            or raw.get("via") != "identifier_validation:datacite"
            or raw.get("identifier_type") != "doi"
        ):
            raise ValueError(
                "DataCite native DOI proof is not attached to a direct DOI validation"
            )
        requested_doi = proof["requested_doi"].casefold()
        if str(raw.get("identifier_value") or "").strip().casefold() != requested_doi:
            raise ValueError(
                "DataCite native DOI proof DOI does not match identifier value"
            )
        if raw.get("doi") is not None and (
            str(raw.get("doi")).strip().casefold() != requested_doi
        ):
            raise ValueError("DataCite native DOI proof DOI does not match provider DOI")
    if "fulltext_links" in raw:
        _validate_fulltext_links(raw["fulltext_links"])

    if kind == "identifier_validation":
        if raw["via"] not in {
            "identifier_validation:crossref",
            "identifier_validation:doi.org",
            "identifier_validation:datacite",
        }:
            raise ValueError("resolve attempt identifier-validation via is invalid")
        if raw.get("identifier_type") != "doi":
            raise ValueError("resolve attempt identifier-validation type is invalid")
        _text(raw.get("identifier_value"), "identifier_value", nonempty=True)
    elif kind == "identifier_fallback":
        if raw.get("attempt_kind") != "identifier_fallback" or "provider_via" not in raw:
            raise ValueError("resolve attempt identifier-fallback discriminator is invalid")
        _text(raw["provider_via"], "provider_via", nullable=True)
    elif kind == "enrichment" and raw.get("enrichment_only") is not True:
        raise ValueError("resolve attempt enrichment discriminator is invalid")
    return copy.deepcopy(raw)


def _attempt_kind(raw: JsonDict) -> str:
    if raw.get("attempt_kind") == "identifier_fallback":
        return "identifier_fallback"
    via = raw.get("via")
    if via == "resolver_exception":
        return "resolver_exception"
    if via == "repair_exception":
        return "repair_exception"
    if via == "repair_failed":
        return "repair_failed"
    if isinstance(via, str) and via.startswith("fetch_repair:"):
        return "fetch_repair"
    if raw.get("enrichment_only") is True:
        return "enrichment"
    if "status" not in raw and via == "pubmed":
        return "pubmed_esummary_failure"
    if isinstance(via, str) and via.startswith("identifier_validation:"):
        return "identifier_validation"
    return "provider_result"


def _validate_exception_attempt(raw: JsonDict, kind: str) -> JsonDict:
    if set(raw) != {"status", "via", "reason", "exception"}:
        raise ValueError("resolve attempt exception has an invalid field set")
    expected = "unresolved" if kind == "resolver_exception" else "repair_exception"
    if raw["status"] != expected or raw["via"] != kind:
        raise ValueError("resolve attempt exception discriminator is invalid")
    _text(raw["reason"], "exception reason", nonempty=True)
    detail = raw["exception"]
    if type(detail) is not dict or set(detail) != {"type", "message", "traceback"}:
        raise ValueError("resolve attempt exception detail has an invalid field set")
    for key in ("type", "message", "traceback"):
        _text(detail[key], f"exception.{key}")
    return copy.deepcopy(raw)


def _validate_fetch_repair(raw: JsonDict) -> JsonDict:
    if set(raw) != FETCH_REPAIR_FIELDS:
        raise ValueError("resolve attempt fetch-repair has an invalid field set")
    if raw["status"] != "stored" or not isinstance(raw["via"], str) or not raw["via"].startswith("fetch_repair:"):
        raise ValueError("resolve attempt fetch-repair discriminator is invalid")
    for key in ("method", "reason", "pdf_url", "content_version", "corroborate_signal"):
        _text(raw[key], f"fetch_repair.{key}", nullable=True)
    _finite_number(raw["corroborate_score"], "fetch_repair.corroborate_score", nullable=True)
    if raw["via"] != f"fetch_repair:{raw['method'] or 'unknown'}":
        raise ValueError("resolve attempt fetch-repair method is inconsistent")
    direct = raw["direct_attempts"]
    if type(direct) is not list:
        raise ValueError("resolve attempt fetch-repair direct_attempts must be a list")
    for item in direct:
        if type(item) is not dict or set(item) != DIRECT_ATTEMPT_FIELDS:
            raise ValueError("resolve attempt fetch-repair direct item has an invalid field set")
        _text(item["method"], "fetch_repair.direct.method", nonempty=True)
        _text(item["source_ref"], "fetch_repair.direct.source_ref", nullable=True)
        _text(item["outcome"], "fetch_repair.direct.outcome", nonempty=True)
        _text(item["reason"], "fetch_repair.direct.reason", nullable=True)
    execution = raw["execution_attempts"]
    if type(execution) is not list:
        raise ValueError("resolve attempt fetch-repair execution_attempts must be a list")
    for item in execution:
        if type(item) is not dict or set(item) != EXECUTION_ATTEMPT_FIELDS:
            raise ValueError("resolve attempt fetch-repair execution item has an invalid field set")
        for key in ("method", "url", "final_url", "kind", "outcome", "reason", "content_type"):
            _text(item[key], f"fetch_repair.execution.{key}", nullable=True)
        if item["status"] is not None and type(item["status"]) is not int:
            raise ValueError("resolve attempt fetch-repair execution status must be integer or null")
    return copy.deepcopy(raw)


def validate_resolve_attempts(value: Any) -> list[JsonDict] | None:
    """Validate the complete built-in Resolve attempt union."""
    if value is None:
        return None
    if type(value) is not list:
        raise ValueError("resolve attempts must be a list or null")
    rows: list[JsonDict] = []
    for raw in value:
        if type(raw) is not dict:
            raise ValueError("resolve attempt must be an object")
        kind = _attempt_kind(raw)
        if kind in PROVIDER_ATTEMPT_KINDS:
            item = _validate_provider_attempt(raw, kind)
        elif kind in {"resolver_exception", "repair_exception"}:
            item = _validate_exception_attempt(raw, kind)
        elif kind == "repair_failed":
            if set(raw) != {"status", "via", "reason"} or raw["status"] != "repair_failed" or raw["via"] != "repair_failed":
                raise ValueError("resolve attempt repair-failed shape is invalid")
            _text(raw["reason"], "repair-failed reason", nonempty=True)
            item = copy.deepcopy(raw)
        elif kind == "pubmed_esummary_failure":
            if set(raw) != {"via", "reason"} or raw["via"] != "pubmed":
                raise ValueError("resolve attempt PubMed esummary shape is invalid")
            reason = _text(raw["reason"], "PubMed esummary reason", nonempty=True)
            if not reason.startswith("esummary:"):
                raise ValueError("resolve attempt PubMed esummary reason is invalid")
            item = copy.deepcopy(raw)
        else:
            item = _validate_fetch_repair(raw)
        item["_attempt_kind"] = kind
        rows.append(item)
    return rows
