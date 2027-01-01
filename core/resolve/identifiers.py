#!/usr/bin/env python3
# core/resolve/identifiers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identifier-driven resolver helpers."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import threading
from concurrent.futures import Future
from copy import deepcopy
from contextvars import ContextVar
from contextlib import contextmanager

from . import transport_telemetry as _transport_telemetry

try:
    from .providers.europepmc import (
        _epmc_fulltext_meta,
        _europepmc,
        _pmc_links_from_ids,
        _pubmed_enrich,
        _pubmed_citation_match,
        _pubmed_fetch_metadata,
        _pubmed_search_pmid,
        _xml_text,
        pubmed_exists,
    )
except ImportError:
    from resolve.providers.europepmc import (
        _epmc_fulltext_meta,
        _europepmc,
        _pmc_links_from_ids,
        _pubmed_enrich,
        _pubmed_citation_match,
        _pubmed_fetch_metadata,
        _pubmed_search_pmid,
        _xml_text,
        pubmed_exists,
    )

_CONFERENCE_TYPES = ("proceedings", "conference")


def _resolve_module():
    try:
        from core.resolve import service as resolve_mod
    except ImportError:
        import service as resolve_mod
    return resolve_mod


def _is_conference_type(work_type) -> bool:
    wt = (work_type or "").lower()
    return any(key in wt for key in _CONFERENCE_TYPES)


def _doi_handle_uncached(doi: str) -> dict:
    """Check the DOI Foundation handle resolver."""
    resolve_mod = _resolve_module()
    url = f"https://doi.org/api/handles/{urllib.parse.quote(doi)}"
    status_code = None

    def observed(result, status=None):
        result["request_url"] = url
        if type(status) is int:
            result["http_status"] = status
        return result

    try:
        status_code, body = resolve_mod._get(url)
        data = json.loads(body)
        if not isinstance(data, dict):
            return observed({"status": "unresolved", "via": "doi.org", "reason": "malformed Handle response"}, status_code)
        echoed = data.get("handle")
        if echoed is not None and _canonical_doi(echoed) != _canonical_doi(doi):
            return observed({"status": "unresolved", "via": "doi.org", "reason": "Handle response DOI mismatch - NOT fabrication"}, status_code)
        response_code = data.get("responseCode")
        if response_code in {1, 200}:
            return observed({
                "status": "resolved",
                "via": "doi.org",
                "matched_title": None,
                "abstract": None,
                "retracted": False,
                "fulltext_exists": "unknown",
                "oa_status": "unknown",
                "work_type": "doi",
                "reason": (
                    None if response_code == 1
                    else "DOI handle exists; requested Handle values were not present"
                ),
            }, status_code)
        if response_code == 100:
            return observed({
                "status": "not_found",
                "via": "doi.org",
                "reason": "DOI not found by DOI resolver (Handle responseCode 100)",
            }, status_code)
        return observed({
            "status": "unresolved",
            "via": "doi.org",
            "reason": f"inconclusive Handle responseCode {response_code!r} - NOT fabrication",
        }, status_code)
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            return observed({
                "status": "not_found",
                "via": "doi.org",
                "reason": "HTTP 400 operational mapping to not_found (not Handle responseCode 100 evidence)",
            }, exc.code)
        if exc.code == 404:
            return observed({
                "status": "not_found",
                "via": "doi.org",
                "reason": "DOI not found by DOI resolver (HTTP 404)",
            }, exc.code)
        if exc.code == 429:
            return observed({
                "status": "unresolved",
                "via": "doi.org",
                "reason": "rate_limited (HTTP 429) - NOT fabrication",
            }, exc.code)
        return observed({"status": "unresolved", "via": "doi.org", "reason": f"HTTP {exc.code}"}, exc.code)
    except Exception as exc:
        return observed({"status": "unresolved", "via": "doi.org", "reason": f"network: {type(exc).__name__}"}, status_code)


def _canonical_doi(value):
    if not isinstance(value, str):
        return None
    normalized = _resolve_module()._normalize_doi_value(value)
    return normalized.lower() if normalized is not None else None


def _doi_handle_url(doi):
    return f"https://doi.org/api/handles/{urllib.parse.quote(doi)}"


def _doi_registration_agency_url(doi):
    return f"https://doi.org/doiRA/{urllib.parse.quote(doi)}"


def _authority_from_registration_agency(doi, agency, handle=None):
    observation = deepcopy(agency)
    if agency.get("status") in {"resolved", "not_found"}:
        result = {
            "status": agency["status"],
            "via": "doi.org",
            "requested_doi": doi,
            "authority_method": "doiRA",
            "request_url": agency.get("request_url") or _doi_registration_agency_url(doi),
            "reason": agency.get("reason"),
        }
        if type(agency.get("http_status")) is int:
            result["http_status"] = agency["http_status"]
        if agency.get("status") == "resolved":
            result.update(
                matched_title=None,
                abstract=None,
                retracted=False,
                fulltext_exists="unknown",
                oa_status="unknown",
                work_type="doi",
                registration_agency=agency.get("registration_agency"),
            )
        result["_registration_agency_observation"] = observation
        return result

    proof = deepcopy(handle) if isinstance(handle, dict) else {
        "status": "unresolved", "via": "doi.org",
        "reason": "DOI.org Handle fallback was not attempted",
    }
    proof["requested_doi"] = doi
    proof["authority_method"] = "handle"
    proof["request_url"] = proof.get("request_url") or _doi_handle_url(doi)
    proof["_registration_agency_observation"] = observation
    return proof


class DoiAuthoritySession:
    """Per-resolution-session cache for DOI.org authority checks."""

    def __init__(self):
        self._guard = threading.Lock()
        self._handles = {}
        self._agencies = {}
        self._inflight = {}
        self._routing_authorities = {}
        # Registry records read for a reference (clinical_trials).
        self.registry_records = {}

    def _cached(self, cache, doi, loader, *, ref_id=None):
        key = (id(cache), doi)
        cached = False
        with self._guard:
            if doi in cache:
                result, operation_id = cache[doi]
                cached = True
                future = None
                leader = False
            else:
                future = self._inflight.get(key)
                leader = future is None
                if leader:
                    future = Future()
                    self._inflight[key] = future
        if cached:
            _transport_telemetry.append_ref_mapping(operation_id, ref_id)
            return deepcopy(result)
        if not leader:
            result, operation_id = future.result()
            _transport_telemetry.append_ref_mapping(operation_id, ref_id)
            return deepcopy(result)
        operation_id = None
        try:
            if ref_id:
                with _transport_telemetry.operation(
                    provider="resolve_http",
                    operation="request",
                    mode="scalar",
                    ref_ids=[ref_id],
                ) as operation_id:
                    result = loader(doi)
            else:
                result = loader(doi)
        except BaseException as exc:
            with self._guard:
                self._inflight.pop(key, None)
            future.set_exception(exc)
            raise
        with self._guard:
            if result.get("status") != "unresolved":
                cache[doi] = (deepcopy(result), operation_id)
            self._inflight.pop(key, None)
        future.set_result((deepcopy(result), operation_id))
        return deepcopy(result)

    def handle(self, doi, *, ref_id=None):
        canonical = _canonical_doi(doi)
        if canonical is None:
            return {"status": "unresolved", "via": "doi.org", "reason": "invalid DOI"}
        proof = self._cached(
            self._handles, canonical, _doi_handle_uncached, ref_id=ref_id,
        )
        proof["requested_doi"] = canonical
        return proof

    def registration_agency(self, doi, *, ref_id=None):
        canonical = _canonical_doi(doi)
        if canonical is None:
            return {"status": "unresolved", "via": "doi.org", "requested_doi": None, "registration_agency": None, "reason": "invalid DOI"}
        return self._cached(
            self._agencies, canonical, _doi_registration_agency_uncached,
            ref_id=ref_id,
        )

    def authority(self, doi, *, ref_id=None):
        """Resolve registration through WhichRA, falling back to raw Handle."""
        canonical = _canonical_doi(doi)
        if canonical is None:
            return {
                "status": "unresolved", "via": "doi.org",
                "requested_doi": None, "authority_method": "doiRA",
                "registration_agency": None, "reason": "invalid DOI",
                "_registration_agency_observation": {
                    "status": "unresolved", "via": "doi.org",
                    "requested_doi": None, "registration_agency": None,
                    "reason": "invalid DOI",
                },
            }
        agency = self.registration_agency(canonical, ref_id=ref_id)
        if agency.get("request_url") is None:
            agency["request_url"] = _doi_registration_agency_url(canonical)
        handle = None
        if agency.get("status") not in {"resolved", "not_found"}:
            handle = self.handle(canonical, ref_id=ref_id)
            handle.setdefault("request_url", _doi_handle_url(canonical))
        result = _authority_from_registration_agency(canonical, agency, handle)
        with self._guard:
            self._routing_authorities[canonical] = deepcopy(result)
        return result

    def routing_authority(self, doi):
        """Return the most recent authority observation for metadata routing."""
        canonical = _canonical_doi(doi)
        if canonical is None:
            return None
        with self._guard:
            result = self._routing_authorities.get(canonical)
            return deepcopy(result) if result is not None else None


_doi_authority_session = ContextVar("doi_authority_session", default=None)


@contextmanager
def bind_doi_authority_session(session):
    token = _doi_authority_session.set(session)
    try:
        yield session
    finally:
        _doi_authority_session.reset(token)


def _doi_handle(doi: str, *, ref_id=None) -> dict:
    canonical = _canonical_doi(doi)
    if canonical is None:
        return {"status": "unresolved", "via": "doi.org", "reason": "invalid DOI"}
    session = _doi_authority_session.get()
    if session is not None:
        return session.handle(canonical, ref_id=ref_id)
    if ref_id:
        return DoiAuthoritySession().handle(canonical, ref_id=ref_id)
    result = _doi_handle_uncached(canonical)
    result["requested_doi"] = canonical
    return result


def _doi_registration_agency_uncached(doi):
    resolve_mod = _resolve_module()
    url = _doi_registration_agency_url(doi)
    base = {"status": "unresolved", "via": "doi.org", "requested_doi": doi,
            "registration_agency": None, "request_url": url,
            "reason": "inconclusive DOI registration-agency response"}
    try:
        status_code, body = resolve_mod._get(url)
        if type(status_code) is int:
            base["http_status"] = status_code
        if not isinstance(status_code, int) or not 200 <= status_code < 300:
            base["reason"] = f"HTTP {status_code}"
            return base
        data = json.loads(body)
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            base["reason"] = "malformed DOI registration-agency response"
            return base
        record = data[0]
        echoed = record.get("DOI")
        if _canonical_doi(echoed) != doi:
            base["reason"] = (
                "DOI registration-agency response omitted the DOI"
                if echoed is None else "DOI registration-agency response mismatch"
            )
            return base
        agency = record.get("RA")
        status = record.get("status")
        error = record.get("error")
        if error is not None and (not isinstance(error, str) or error.strip()):
            base["reason"] = "DOI registration-agency response included an error"
            return base
        if status == "DOI does not exist":
            if agency not in (None, "") and (
                not isinstance(agency, str) or agency.strip()
            ):
                base["reason"] = "contradictory DOI registration-agency status and RA"
                return base
            base.update(
                status="not_found",
                reason="DOI does not exist",
            )
            return base
        if status not in (None, ""):
            base["reason"] = "inconclusive DOI registration-agency status"
            return base
        if echoed is None:
            base["reason"] = "DOI registration-agency response omitted the DOI"
            return base
        if not isinstance(agency, str) or not agency.strip():
            base["reason"] = "DOI registration agency unavailable"
            return base
        normalized_agency = agency.strip().casefold()
        if normalized_agency in {"unknown", "invalid doi", "doi does not exist"}:
            base["reason"] = "inconclusive DOI registration-agency value"
            return base
        base.update(status="resolved", registration_agency=normalized_agency, reason=None)
        return base
    except urllib.error.HTTPError as exc:
        base["http_status"] = exc.code
        base["reason"] = f"HTTP {exc.code}"
        return base
    except Exception as exc:
        base["reason"] = f"network: {type(exc).__name__}"
        return base


def _doi_registration_agency(doi, *, ref_id=None):
    session = _doi_authority_session.get()
    if session is not None:
        return session.registration_agency(doi, ref_id=ref_id)
    canonical = _canonical_doi(doi)
    if canonical and ref_id:
        return DoiAuthoritySession().registration_agency(canonical, ref_id=ref_id)
    return _doi_registration_agency_uncached(canonical) if canonical else {
        "status": "unresolved", "via": "doi.org", "requested_doi": None,
        "registration_agency": None, "reason": "invalid DOI"}


def _doi_authority(doi, *, ref_id=None):
    """Verify DOI registration with WhichRA first and Handle as fallback."""
    session = _doi_authority_session.get()
    if session is None:
        session = DoiAuthoritySession()
    return session.authority(doi, ref_id=ref_id)
