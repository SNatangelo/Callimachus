#!/usr/bin/env python3
# core/resolve/datacite_candidates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DataCite validation and publisher-linked PDF candidate builders."""

import hashlib
import re

import importlib

from core.selected_metadata_receipt import build_selected_metadata_receipt

try:
    from .provider_attempts import _append_provider_attempt
    from . import http as _http
    from .doi_values import _normalize_doi_value
    from .evidence import publisher_native as _publisher_native
except ImportError:  # direct execution
    from resolve.provider_attempts import _append_provider_attempt
    from resolve.doi_values import _normalize_doi_value
    from resolve.evidence import publisher_native as _publisher_native
    _http = importlib.import_module("resolve.http")


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _datacite_validation_candidate(
    ref: dict, doi: str, validation: dict, attempts: list[dict],
) -> dict | None:
    """Turn exact DataCite proof into the existing strict metadata candidate."""
    _svc = _resolve_module()
    _promote_validated_identifier = _svc._promote_validated_identifier
    try:
        from .decision import (
            _DATACITE_NATIVE_DOI_VALIDATED_VIA,
            _datacite_native_doi_evidence,
        )
        from .providers import datacite as datacite_provider
    except ImportError:  # pragma: no cover - direct execution fallback
        from decision import (
            _DATACITE_NATIVE_DOI_VALIDATED_VIA,
            _datacite_native_doi_evidence,
        )
        from providers import datacite as datacite_provider

    attempt = {
        **validation,
        "via": "identifier_validation:datacite",
        "identifier_type": "doi",
        "identifier_value": doi,
    }
    if validation.get("status") != "resolved":
        _append_provider_attempt(attempts, attempt)
        return None
    profile, native_title, resource_type, issue = _datacite_native_doi_evidence(
        ref, doi, validation.get(datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD),
    )
    if native_title:
        attempt["matched_title"] = native_title
    if isinstance(resource_type, str):
        attempt["work_type"] = resource_type
    if isinstance(profile, dict):
        attempt["metadata_match"] = profile
    if issue:
        attempt["reason"] = issue
    _append_provider_attempt(attempts, attempt)
    if issue == "DataCite DOI title is incompatible with the cited work" and profile is not None and native_title:
        alternate = _datacite_publisher_linked_pdf_candidate(
            ref, doi, validation, attempts, profile, native_title, resource_type,
        )
        if alternate is not None:
            return _promote_validated_identifier(ref, alternate, attempts)
    if issue or profile is None or native_title is None:
        return None
    work_type = (
        re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", resource_type).casefold()
        if isinstance(resource_type, str) else None
    )
    candidate = {
        "status": "resolved",
        "via": "datacite",
        "resolution_basis": "metadata_search",
        "existence_confidence": "high",
        "doi": doi,
        "matched_title": native_title,
        "metadata_match": profile,
        "resolved_identifier": {
            "type": "doi",
            "value": doi,
            "validated_via": _DATACITE_NATIVE_DOI_VALIDATED_VIA,
        },
    }
    if work_type:
        candidate["work_type"] = work_type
    _attach_native_creators(
        candidate, doi, native_title,
        validation.get(datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD),
        datacite_provider,
    )
    return _promote_validated_identifier(ref, candidate, attempts)


def _attach_native_creators(
    candidate: dict, doi: str, native_title: str, proof: object, datacite_provider,
) -> None:
    """Project the validated DOI record's personal creators as its byline.

    Only the native record bound to this same DOI is read; an invalid proof, a
    byline with any non-personal creator, or a record that is not a text
    publication (software and dataset creators are often maintainers or
    uploaders, not the cited authors) leaves the authors unobserved.
    """
    try:
        from .biblio_bylines import _DATACITE_TEXT_TYPES, _datacite_personal_creators
    except ImportError:  # pragma: no cover - direct execution fallback
        from biblio_bylines import _DATACITE_TEXT_TYPES, _datacite_personal_creators

    if candidate.get("work_type") not in _DATACITE_TEXT_TYPES:
        return
    try:
        record = datacite_provider._native_doi_record_from_proof(proof, expected_doi=doi)
    except (TypeError, ValueError):
        return
    attributes = record.get("attributes")
    creators = attributes.get("creators") if isinstance(attributes, dict) else None
    records = _datacite_personal_creators(creators)
    if records is None:
        return
    identity = {"scheme": "doi", "value": doi}
    candidate["matched_author_records"] = records
    candidate["selected_metadata_receipt"] = build_selected_metadata_receipt(
        provider="datacite",
        record_identity=identity,
        selected_title=native_title,
        selected_identifiers=[identity],
        author_source_field="creators",
        author_source_array_present=True,
        author_source_item_count=len(creators),
        retained_source_indexes=list(range(len(records))),
        matched_author_records=records,
        venue_variants=[],
    )


def _datacite_publisher_linked_pdf_candidate(
    ref: dict,
    doi: str,
    validation: dict,
    attempts: list[dict],
    profile: dict,
    native_title: str,
    resource_type: str | None,
) -> dict | None:
    """Use a citation-driven NeurIPS PDF chain only for a title-only mismatch."""
    _svc = _resolve_module()
    _get_bytes_with_final_url = _svc._get_bytes_with_final_url
    if resource_type != "Preprint":
        return None
    try:
        from .decision import (
            _datacite_native_doi_evidence,
            _datacite_native_doi_decision_issue,
        )
        from .evidence import published_edition as edition
        from .providers import datacite as datacite_provider
        from .providers import neurips as neurips_provider

        cited = edition._citation(ref)
        if (str(cited.get("doi") or "").casefold() != str(doi).casefold()
                or not edition._ARXIV.fullmatch(str(doi).casefold())
                or not edition.doi_venue._shares_series(
                    edition._cited_neurips_series(cited.get("venue")),
                    {edition._NEURIPS_VENUE},
                )):
            return None
        proof_field = datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD
        verified_profile, verified_title, verified_type, title_issue = (
            _datacite_native_doi_evidence(
                ref, doi, validation.get(proof_field),
            )
        )
        if (title_issue != "DataCite DOI title is incompatible with the cited work"
                or verified_profile != profile or verified_title != native_title
                or verified_type != resource_type):
            return None
        ordinary_result = {
            "status": "resolved", "via": "datacite",
            "resolution_basis": "metadata_search", "doi": doi,
            "matched_title": native_title, "metadata_match": profile,
            "work_type": "preprint",
        }
        issue, relation = _datacite_native_doi_decision_issue(
            ref, ordinary_result, doi, profile, native_title, resource_type,
        )
        if issue is not None or relation is not None:
            return None

        proof = datacite_provider._validate_native_doi_proof(
            validation.get(proof_field), expected_doi=doi,
        )
        registration_body = proof["response_body"].encode("utf-8", "strict")
        registration_capture = {
            "request_url": proof["request_url"], "final_url": None,
            "http_status": proof["http_status"], "complete": True,
            "body": registration_body, "body_sha256": proof["response_sha256"],
        }
        index_url = f"https://proceedings.neurips.cc/paper/{cited['year']}"
        try:
            index_status, index_html = neurips_provider._get_index(
                _svc, ref, index_url,
            )
        except _http.ProviderCooldownDeferred:
            raise
        except Exception:
            return None
        catalog_capture = {
            "request_url": index_url,
            "http_status": index_status,
            "body": index_html,
        }
        selected_record = edition._exact_neurips_catalog_record(
            catalog_capture, cited["title"], cited["authors"], cited["year"],
        )
        if selected_record is None:
            return None
        landing_url, catalog_entry = selected_record
        try:
            page_status, page_body, page_final_url = _get_bytes_with_final_url(
                landing_url, accept=edition.venue._HTML_ACCEPT,
            )
        except _http.ProviderCooldownDeferred:
            raise
        except Exception:
            return None
        if (type(page_status) is not int or page_status != 200
                or type(page_body) is not bytes or not page_body
                or page_final_url != landing_url):
            return None
        publisher_capture = {
            "request_url": landing_url, "final_url": page_final_url,
            "http_status": page_status, "complete": True,
            "body": page_body, "body_sha256": hashlib.sha256(page_body).hexdigest(),
        }
        try:
            publication, _visible_authors, _abstract = edition._neurips_publication(
                publisher_capture,
            )
            pdf_url = neurips_provider._paper_url(landing_url)
            pdf_status, pdf_body, pdf_final_url = _get_bytes_with_final_url(
                pdf_url, accept="application/pdf",
            )
        except _http.ProviderCooldownDeferred:
            raise
        except Exception:
            return None
        if (type(pdf_status) is not int or pdf_status != 200
                or type(pdf_body) is not bytes or not pdf_body
                or pdf_final_url != pdf_url):
            return None
        pdf_capture = {
            "request_url": pdf_url, "final_url": pdf_final_url,
            "http_status": pdf_status, "complete": True,
            "body": pdf_body, "body_sha256": hashlib.sha256(pdf_body).hexdigest(),
        }
        discovery_attempt = {
            "status": "resolved",
            "via": edition._ALTERNATE_TITLE_DISCOVERY_VIA,
            "record_id": landing_url,
            "http_status": index_status,
            "matched_title": catalog_entry["title"],
            "matched_year": cited["year"],
            "matched_authors": [
                name.strip() for name in catalog_entry["authors"].split(",")
            ],
            "reason": f"unique exact-year NeurIPS catalog entry; catalog={index_url}",
        }
        attempts.append(discovery_attempt)
        candidate = {
            "status": "resolved", "via": "datacite",
            "resolution_basis": "metadata_search",
            "existence_confidence": "high", "doi": doi,
            "matched_title": native_title, "metadata_match": profile,
            "resolved_identifier": {
                "type": "doi", "value": doi,
                "validated_via": edition._ALTERNATE_TITLE_VALIDATED_VIA,
            },
            "attempts": attempts,
        }
        observation = edition.qualify_publisher_linked_pdf_relation(
            ref, candidate, registration_capture, publisher_capture, pdf_capture,
        )
        if observation is None:
            attempts.pop()
            return None
        payload_by_hash = {
            registration_capture["body_sha256"]: registration_body,
            publisher_capture["body_sha256"]: page_body,
            pdf_capture["body_sha256"]: pdf_body,
        }
        candidate["published_edition_observation"] = observation
        candidate["published_edition_payloads"] = payload_by_hash
        return candidate
    except (_http.ProviderCooldownDeferred,):
        raise
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError):
        return None


def _publisher_native_uri_proof_is_valid(
    ref: dict,
    result: dict,
    attempt: dict,
    selected_doi: str,
    selected_metadata_match: dict | None,
) -> bool:
    """Bridge real adjudication callers to the neutral publisher proof owner."""
    _svc = _resolve_module()
    _crossref_resolver_module = _svc._crossref_resolver_module
    return _publisher_native._publisher_native_uri_proof_is_valid(
        ref,
        result,
        attempt,
        selected_doi,
        selected_metadata_match,
        get_crossref=_crossref_resolver_module,
        normalize_doi=_normalize_doi_value,
    )
