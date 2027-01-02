#!/usr/bin/env python3
# core/resolve/doi_values.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DOI value normalisation, declared-DOI and DOI-authority attempt helpers."""

import re

from core.parse.biblio.doi_wraps import decode_doi_escapes

try:
    from . import provider_config
    from . import providers as resolver_modules
    from .identifiers import (
        _doi_handle_url,
        _doi_registration_agency_url,
        DoiAuthoritySession,
        bind_doi_authority_session as _bind_doi_authority_session,
    )
    from .matching.coordinates import _coordinate_value
    from .matching.titles import _title_key
except ImportError:  # direct execution
    from resolve import provider_config
    from resolve import providers as resolver_modules
    from resolve.identifiers import (
        _doi_handle_url,
        _doi_registration_agency_url,
        DoiAuthoritySession,
        bind_doi_authority_session as _bind_doi_authority_session,
    )
    from resolve.matching.coordinates import _coordinate_value
    from resolve.matching.titles import _title_key


def _official_oa_doi_prefixes() -> tuple[str, ...]:
    return provider_config.official_oa_doi_prefixes()


_REFERENCE_WORK_DOI_RE = re.compile(r"10\.1093/(?:acref|law:epil|ref:)", re.IGNORECASE)


def _reference_work_doi(ref: dict) -> bool:
    return bool(_REFERENCE_WORK_DOI_RE.search(str(ref.get("doi") or "")))


def _declared_doi_points_to_journal_container(ref: dict, result: dict | None) -> bool:
    """Recognize a declared DOI resolving only to its cited journal container."""
    if (
        not isinstance(result, dict)
        or result.get("status") != "resolved"
        or result.get("via") != "crossref"
        or str(result.get("work_type") or "").strip().casefold() != "journal"
        or not _normalize_doi_value(ref.get("doi"))
        or ref.get("source_type") != "article"
        or ref.get("source_kind") != "article_like"
        or ref.get("source_type_confidence") != "high"
        or "journal_volume_issue_pages" not in (ref.get("source_type_evidence") or ())
    ):
        return False

    cited_title = _title_key(ref.get("title"))
    container_title = _title_key(_coordinate_value(ref, "container"))
    matched_title = _title_key(result.get("matched_title"))
    if not cited_title or not container_title or not matched_title:
        return False
    if matched_title != container_title or matched_title == cited_title:
        return False

    citation_coordinates = {
        item.get("kind") for item in ref.get("cited_coordinates") or ()
        if isinstance(item, dict)
    }
    locator_kinds = {"article_page_range", "elocator", "article_number", "article_locator"}
    cited_locators = citation_coordinates & locator_kinds
    if "volume" not in citation_coordinates or not cited_locators:
        return False

    profile = result.get("metadata_match")
    comparisons = (profile or {}).get("coordinate_comparisons")
    if not isinstance(comparisons, (list, tuple)):
        return False
    compared = {
        item.get("kind"): item for item in comparisons if isinstance(item, dict)
    }
    # The candidate must be missing every cited locator.  A journal-typed
    # Crossref record with article-level pages or an e-locator is not this case.
    for kind in cited_locators:
        item = compared.get(kind)
        if item is None or str(item.get("matched_value") or "").strip():
            return False
    return True


def _identifier_repair_candidate_doi(candidate: dict) -> tuple[str | None, bool]:
    """Read only selected-record DOI fields; never infer one from a link URL."""
    values = []
    raw_doi = _normalize_doi_value(candidate.get("doi"))
    if raw_doi:
        values.append(raw_doi)
    resolved_identifier = candidate.get("resolved_identifier")
    if isinstance(resolved_identifier, dict) and str(
        resolved_identifier.get("type") or resolved_identifier.get("scheme") or ""
    ).strip().casefold() == "doi":
        resolved_doi = _normalize_doi_value(resolved_identifier.get("value"))
        if resolved_doi:
            values.append(resolved_doi)
    identifiers = candidate.get("identifiers")
    if isinstance(identifiers, dict):
        listed_doi = _normalize_doi_value(identifiers.get("doi"))
        if listed_doi:
            values.append(listed_doi)
    distinct = {value.casefold(): value for value in values}
    if len(distinct) > 1:
        return None, True
    return (next(iter(distinct.values())) if distinct else None), False


# Characters a DOI cannot end on, so a trailing run of them is punctuation or
# markup the entry carried in - "10.3366/gels.2020.0029>" was reported as a
# non-existent DOI, a hard identifier error, on the strength of one stray angle
# bracket.  Only the tail is touched: a Wiley SICI DOI uses "<", ">", ":" and ";"
# internally (10.1002/(sici)1097-4571(199210)43:9<628::aid-asi5>3.0.co;2-0) and
# must survive untouched.  ")" is deliberately not in the set: it ends real DOIs.
_DOI_TRAILING_NOISE_RE = re.compile(r"[.,;:'\"<>\]}]+$")


def _normalize_doi_value(value: str | None) -> str | None:
    doi = str(value or "").strip()
    if not doi:
        return None
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    doi = decode_doi_escapes(_DOI_TRAILING_NOISE_RE.sub("", doi.strip()))
    return doi.strip() or None


def _normalized_declared_doi(ref: dict) -> str | None:
    doi = _normalize_doi_value(ref.get("doi"))
    if doi:
        doi = re.sub(r"(10\.48550/arXiv\.\d{4}\.\d{4,5})v\d+", r"\1", doi, flags=re.IGNORECASE)
    return doi


def _doi_is_superseded_by_authority(ref: dict) -> bool:
    """Recognize local identifier schemes that supersede DOI-shaped text."""
    if not _normalized_declared_doi(ref):
        return False
    for module in resolver_modules.authoritative_identifier_capable().values():
        supports = getattr(module, "supports", None)
        try:
            if callable(supports) and supports(ref):
                if "doi" in resolver_modules.superseded_identifier_schemes(module, ref):
                    return True
        except Exception:
            continue
    return False


def new_doi_authority_session():
    return DoiAuthoritySession()


def bind_doi_authority_session(session):
    return _bind_doi_authority_session(session)


def _doi_authority_attempt_method(attempt: dict, doi: str) -> str | None:
    """Classify persisted DOI.org evidence without extending its storage DTO."""
    canonical = _normalize_doi_value(doi)
    canonical = canonical.lower() if canonical else None
    record_id = attempt.get("record_id")
    if canonical is not None and record_id == _doi_registration_agency_url(canonical):
        return "doiRA"
    if canonical is not None and record_id == _doi_handle_url(canonical):
        return "handle"
    provider_via = attempt.get("provider_via")
    if provider_via == "doiRA":
        return "doiRA"
    if provider_via == "doi.org":
        return "handle"
    if attempt.get("via") in {"doi.org", "identifier_authority:doi.org"}:
        return "handle"
    return None


def _doi_authority_observation_from_attempt(attempt: dict, doi: str) -> dict:
    method = _doi_authority_attempt_method(attempt, doi)
    return {
        "status": attempt.get("status"),
        "via": "doi.org",
        "requested_doi": doi,
        "registration_agency": None,
        "request_url": attempt.get("record_id"),
        "http_status": attempt.get("http_status"),
        "reason": attempt.get("reason"),
    }
