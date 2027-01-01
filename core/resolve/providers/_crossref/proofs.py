# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Crossref DOI keys and native-work proof validation."""
from __future__ import annotations

import hashlib
import json
import re
import urllib.parse


_CROSSREF_NATIVE_WORK_PROOF_FIELDS = {
    "version", "requested_doi", "request_url", "http_status",
    "response_body", "response_sha256",
}


_CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS = _CROSSREF_NATIVE_WORK_PROOF_FIELDS | {
    "source_raw_sha256",
}


def _crossref_doi_key(value: object) -> str | None:
    from core.resolve.service import _normalize_doi_value

    normalized = _normalize_doi_value(value if isinstance(value, str) else None)
    return normalized if normalized and re.fullmatch(r"10\.\d{4,9}/[^\s]+", normalized) else None


def _crossref_native_work_proof_is_valid(
    proof: object,
    *,
    expected_doi: object,
) -> bool:
    """Revalidate a retained native Crossref preprint response for one DOI."""
    if type(proof) is not dict or set(proof) != _CROSSREF_NATIVE_WORK_PROOF_FIELDS:
        return False
    if type(proof.get("version")) is not int or proof["version"] != 1:
        return False
    requested = _crossref_doi_key(proof.get("requested_doi"))
    expected = _crossref_doi_key(expected_doi)
    if not requested or not expected or requested.casefold() != expected.casefold():
        return False
    expected_url = f"https://api.crossref.org/works/{urllib.parse.quote(requested)}"
    if proof.get("request_url") != expected_url:
        return False
    if type(proof.get("http_status")) is not int or proof["http_status"] != 200:
        return False
    body = proof.get("response_body")
    digest = proof.get("response_sha256")
    if type(body) is not str or not body or type(digest) is not str:
        return False
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        return False
    if hashlib.sha256(body.encode("utf-8")).hexdigest() != digest:
        return False
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return False
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, dict):
        return False
    returned = message.get("DOI")
    return bool(
        isinstance(returned, str)
        and returned.strip().casefold() == requested.casefold()
        and message.get("type") == "posted-content"
        and message.get("subtype") == "preprint"
    )


def _mint_crossref_native_work_proof(
    *,
    doi: object,
    request_url: str,
    http_status: int,
    response_body: object,
) -> dict | None:
    """Retain only an exact successful direct response asserting preprint subtype."""
    requested = _crossref_doi_key(doi)
    if not requested or type(http_status) is not int or http_status != 200:
        return None
    proof = {
        "version": 1,
        "requested_doi": requested,
        "request_url": request_url,
        "http_status": http_status,
        "response_body": response_body,
        "response_sha256": (
            hashlib.sha256(response_body.encode("utf-8")).hexdigest()
            if type(response_body) is str else ""
        ),
    }
    return proof if _crossref_native_work_proof_is_valid(
        proof, expected_doi=requested,
    ) else None


def _crossref_ambiguous_boundary_work_proof_is_valid(
    proof: object, *, expected_doi: object, raw_entry: object,
) -> bool:
    if type(proof) is not dict or set(proof) != _CROSSREF_NATIVE_ARTICLE_PROOF_FIELDS:
        return False
    if type(proof.get("version")) is not int or proof["version"] != 2:
        return False
    requested = _crossref_doi_key(proof.get("requested_doi"))
    expected = _crossref_doi_key(expected_doi)
    if not requested or not expected or requested.casefold() != expected.casefold():
        return False
    if not isinstance(raw_entry, str) or not raw_entry:
        return False
    if proof.get("source_raw_sha256") != hashlib.sha256(raw_entry.encode("utf-8")).hexdigest():
        return False
    if proof.get("request_url") != (
        "https://api.crossref.org/works/" + urllib.parse.quote(requested)
    ):
        return False
    if type(proof.get("http_status")) is not int or proof["http_status"] != 200:
        return False
    body = proof.get("response_body")
    digest = proof.get("response_sha256")
    if (
        type(body) is not str or not body or type(digest) is not str
        or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        or hashlib.sha256(body.encode("utf-8")).hexdigest() != digest
    ):
        return False
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return False
    message = payload.get("message") if isinstance(payload, dict) else None
    return bool(
        isinstance(message, dict)
        and _crossref_doi_key(message.get("DOI")) == requested
        and message.get("type") == "journal-article"
    )


def _crossref_ambiguous_boundary_work_proof(
    *, doi: object, request_url: str, http_status: int,
    response_body: object, raw_entry: object,
) -> dict | None:
    requested = _crossref_doi_key(doi)
    if not requested or type(http_status) is not int or http_status != 200:
        return None
    proof = {
        "version": 2,
        "requested_doi": requested,
        "request_url": request_url,
        "http_status": http_status,
        "response_body": response_body,
        "response_sha256": (
            hashlib.sha256(response_body.encode("utf-8")).hexdigest()
            if type(response_body) is str else ""
        ),
        "source_raw_sha256": (
            hashlib.sha256(raw_entry.encode("utf-8")).hexdigest()
            if isinstance(raw_entry, str) else ""
        ),
    }
    return proof if _crossref_ambiguous_boundary_work_proof_is_valid(
        proof, expected_doi=requested, raw_entry=raw_entry,
    ) else None
