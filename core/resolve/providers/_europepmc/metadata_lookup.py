# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Europe PMC metadata lookup and discovered-DOI candidate search."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import urllib.error
import urllib.parse
from core.resolve.evidence.title_records import normalize_title_aliases
from core.resolve.retraction_signals import europepmc_retraction_basis
from core.shared.http_body_limits import HTTPBodyLimitError

from . import facade as _facade
from .constants import NAME, SEARCH_URL
from .records import (
    _epmc_fulltext_meta, _fulltext_metadata_shape_error, _normalize_pmcid,
    _prefer_richest_epmc_record, _publication_year,
)


def _transport_errors(resolve_mod) -> tuple[type[BaseException], ...]:
    """Failures of the request itself: Europe PMC could not be consulted.

    Anything else, a programming error included, is not provider
    unavailability and propagates.
    """
    return (
        urllib.error.URLError, http.client.HTTPException, OSError, HTTPBodyLimitError,
        resolve_mod._http._host_limiter.HostCooldownExceeded,
        resolve_mod._http._ProviderRecoveryProbeSpent,
    )


def _unavailable_reason(exc: BaseException) -> str:
    """Name a transport failure; an oversized body is not a network outage."""
    if isinstance(exc, HTTPBodyLimitError):
        return f"response exceeded the body limit: {type(exc).__name__}"
    return f"network: {type(exc).__name__}"


def _europepmc(
    pmid: str | None,
    doi: str | None,
    title: str | None,
    year: int | str | None = None,
) -> dict:
    """Resolve via Europe PMC using PMID, DOI, or title."""
    resolve_mod = _facade()._resolve_module()
    if pmid:
        query, strong = f"EXT_ID:{pmid} AND SRC:MED", True
    elif doi:
        query, strong = f'DOI:"{doi}"', True
    elif title:
        query, strong = f'TITLE:"{title}"', False
    else:
        return {"status": "unverified", "via": "europepmc", "reason": "no identifier for lookup"}
    # A title search needs a few results so the richest same-work record (not just
    # the first federated hit) can be chosen; a strong id resolves to one record.
    page_size = 1 if strong else 6
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={urllib.parse.quote(query)}&format=json&resultType=core&pageSize={page_size}"
    )
    try:
        status, body = resolve_mod._get(url)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            return {
                "status": "unresolved",
                "via": "europepmc",
                "reason": "rate_limited (HTTP 429) - NOT fabrication",
            }
        return {"status": "unresolved", "via": "europepmc", "reason": f"HTTP {exc.code}"}
    except _transport_errors(resolve_mod) as exc:
        return {"status": "unresolved", "via": "europepmc", "reason": _unavailable_reason(exc)}
    if status != 200:
        return {"status": "unresolved", "via": "europepmc", "reason": f"HTTP {status}"}
    try:
        payload = json.loads(body)
    except (ValueError, RecursionError) as exc:  # undecodable, or nested too deep
        return {
            "status": "unresolved", "via": "europepmc",
            "reason": f"Europe PMC response is malformed: {type(exc).__name__}",
        }
    result_list = payload.get("resultList") if isinstance(payload, dict) else None
    results = result_list.get("result") if isinstance(result_list, dict) else None
    records_valid = isinstance(results, list) and all(
        isinstance(record, dict)
        and bool(record)
        and (
            strong
            or (
                isinstance(record.get("title"), str)
                and bool(record["title"].strip())
            )
        )
        for record in results
    )
    if not isinstance(result_list, dict) or not records_valid:
        return {
            "status": "unresolved", "via": "europepmc",
            "reason": "Europe PMC response is malformed: unexpected result shape",
        }
    if not results:
        if strong:
            return {
                "status": "_empty_strong",
                "via": "europepmc",
                "reason": "no match on Europe PMC (strong ID)",
            }
        return {
            "status": "unverified",
            "via": "europepmc",
            "reason": "no title match on Europe PMC (indirect verification recommended)",
            "identity_search": {"resolver": "europepmc", "query_contract": "Europe PMC bounded title search", "completion": "complete", "outcome": "no_compatible_identity"},
        }
    title_score = None
    if strong:
        rec = results[0]
    else:
        rec = _prefer_richest_epmc_record(results, title, resolve_mod, year=year)
        if rec is not None:
            title_score = getattr(resolve_mod, "_title_match_score", lambda _a, _b: None)(
                title, rec.get("title"),
            )
        if title_score is None or title_score < 0.90:
            return {
                "status": "unverified", "via": "europepmc",
                "reason": "Europe PMC title result is not a strong same-work match",
                "identity_search": {"resolver": "europepmc", "query_contract": "Europe PMC bounded title search", "completion": "complete", "outcome": "candidate_incompatible"},
            }
    shape_error = _fulltext_metadata_shape_error(rec)
    if shape_error is not None:
        return {
            "status": "unresolved", "via": "europepmc",
            "reason": f"Europe PMC response is malformed: unexpected {shape_error}",
        }
    matched_title = rec.get("title")
    matched_year = _publication_year(rec.get("pubYear"))
    rec_pmid = str(rec.get("pmid") or "").strip()
    rec_doi = str(rec.get("doi") or "").strip()
    rec_id = str(rec.get("id") or "").strip()
    normalize_doi = getattr(resolve_mod, "_normalize_doi_value", lambda value: str(value or "").strip())
    if pmid and rec_pmid != str(pmid).strip():
        return {
            "status": "unverified", "via": "europepmc",
            "reason": "Europe PMC record did not confirm the requested PMID",
        }
    if doi and str(normalize_doi(rec_doi) or "").casefold() != str(
            normalize_doi(doi) or "").casefold():
        return {
            "status": "unverified", "via": "europepmc",
            "reason": "Europe PMC record did not confirm the requested DOI",
        }
    retraction_basis = europepmc_retraction_basis(
        rec, title=matched_title, dois=(rec.get("doi") or doi,), rw_lookup=resolve_mod._rw.is_retracted,
        notice_lookup=resolve_mod._rw.is_retraction_notice,
    )
    out = {
        "status": "resolved",
        "via": "europepmc",
        "matched_title": matched_title,
        "retracted": retraction_basis is not None,
        "retraction_basis": retraction_basis,
        "abstract": rec.get("abstractText"),
        "reason": None,
        "matched_year": matched_year,
    }
    if title_score is not None:
        out.update({
            "resolution_basis": "metadata_search",
            "existence_confidence": "medium",
            "metadata_match": {
                "title_overlap": float(title_score),
                "matched_year": matched_year,
            },
        })
    identifiers = {
        key: value
        for key, value in {
            "doi": rec.get("doi"),
            "pmid": rec.get("pmid"),
            "pmcid": _normalize_pmcid(rec.get("pmcid")),
        }.items()
        if value not in (None, "")
    }
    if identifiers:
        # Retain the record's identifiers on the resolve result.  Fetch can
        # then use an EPMC-confirmed PMCID without revisiting a publisher.
        out["identifiers"] = identifiers
        out.update(identifiers)
    alias_identifier = None
    if doi and str(normalize_doi(rec_doi) or "").casefold() == str(
        normalize_doi(doi) or "",
    ).casefold():
        alias_identifier = {"scheme": "doi", "value": str(normalize_doi(doi))}
    elif pmid and rec_pmid == str(pmid).strip():
        alias_identifier = {"scheme": "pmid", "value": rec_pmid}
    native_ids = {value for value in (rec_pmid, _normalize_pmcid(rec.get("pmcid"))) if value}
    comparison_title_key = resolve_mod._title_key(title)
    if (
        isinstance(matched_title, str) and matched_title.strip()
        and rec_id and rec_id in native_ids and alias_identifier is not None
        and comparison_title_key
        and resolve_mod._title_key(matched_title)
        != comparison_title_key
    ):
        out["matched_title_aliases"] = normalize_title_aliases([{
            "title": matched_title,
            "provider": "europepmc",
            "provider_record_id": rec_id,
            "identifier": alias_identifier,
            "source_field": "title",
        }])
    out.update(_epmc_fulltext_meta(rec))
    return out


def _discovered_doi_metadata_candidate(ref: dict, doi: str) -> dict:
    """Build a metadata-search candidate from one exact Europe PMC DOI record.

    The DOI is only a retrieval lead here. Identity admission still requires the
    native record's full title/author/year/unit profile and a later direct
    Crossref validation in the discovered-identifier promotion path.
    """
    resolve_mod = _facade()._resolve_module()
    try:
        from ... import matching as matching_mod
    except ImportError:  # direct execution fallback
        from resolve import matching as matching_mod

    normalize_doi = getattr(
        resolve_mod, "_normalize_doi_value", lambda value: str(value or "").strip(),
    )
    requested_doi = normalize_doi(doi)
    query_contract = "Europe PMC exact DOI core-record candidate lookup"
    request_url: str | None = None
    decoded_response_sha256: str | None = None

    def failed(
        reason: str,
        *,
        status: str = "unverified",
        completion: str = "complete",
        outcome: str = "candidate_incompatible",
        matched_title: str | None = None,
        metadata_match: dict | None = None,
    ) -> dict:
        provenance = ""
        if request_url:
            provenance += f"; query_url={request_url}"
        if decoded_response_sha256:
            provenance += f"; decoded_response_sha256={decoded_response_sha256}"
        result = {
            "status": status,
            "via": NAME,
            "reason": f"{reason}{provenance}",
            "candidate_identifiers": {"doi": requested_doi} if requested_doi else {},
            "identity_search": {
                "resolver": NAME,
                "query_contract": query_contract,
                "completion": completion,
                "outcome": outcome,
            },
        }
        if matched_title:
            result["matched_title"] = matched_title
        if metadata_match is not None:
            result["metadata_match"] = metadata_match
        return result

    if ref.get("doi"):
        return failed(
            "discovered-DOI corroboration is only for citations without a declared DOI",
            completion="not_run",
            outcome="inconclusive",
        )
    if not isinstance(requested_doi, str) or not requested_doi.strip():
        return failed("Crossref candidate has no usable DOI", completion="not_run", outcome="inconclusive")

    query = f'DOI:"{requested_doi}"'
    params = urllib.parse.urlencode({
        "query": query,
        "format": "json",
        "resultType": "core",
        "pageSize": "1",
    })
    url = f"{SEARCH_URL}?{params}"
    request_url = url
    try:
        status, body = resolve_mod._get(url)
    except urllib.error.HTTPError as exc:
        return failed(
            f"Europe PMC candidate lookup HTTP {exc.code}",
            status="unresolved",
            completion="incomplete",
            outcome="inconclusive",
        )
    except _transport_errors(resolve_mod) as exc:
        return failed(
            f"Europe PMC candidate lookup {_unavailable_reason(exc)}",
            status="unresolved",
            completion="incomplete",
            outcome="inconclusive",
        )
    if isinstance(body, bytes):
        try:
            decoded_body = body.decode("utf-8")
        except UnicodeDecodeError:
            return failed(
                "Europe PMC candidate lookup body was not valid UTF-8",
                status="unresolved",
                completion="incomplete",
                outcome="inconclusive",
            )
    elif isinstance(body, str):
        decoded_body = body
    else:
        return failed(
            "Europe PMC candidate lookup returned no decodable response body",
            status="unresolved",
            completion="incomplete",
            outcome="inconclusive",
        )
    decoded_response_sha256 = hashlib.sha256(decoded_body.encode("utf-8")).hexdigest()
    if status != 200:
        return failed(
            f"Europe PMC candidate lookup HTTP {status}",
            status="unresolved",
            completion="incomplete",
            outcome="inconclusive",
        )
    try:
        payload = json.loads(decoded_body)
    except (TypeError, ValueError, RecursionError):
        return failed(
            "Europe PMC candidate lookup returned malformed JSON",
            status="unresolved",
            completion="incomplete",
            outcome="inconclusive",
        )
    result_list = payload.get("resultList") if isinstance(payload, dict) else None
    records = result_list.get("result") if isinstance(result_list, dict) else None
    hit_count = payload.get("hitCount") if isinstance(payload, dict) else None
    if not isinstance(result_list, dict) or not isinstance(records, list):
        return failed(
            "Europe PMC candidate lookup response is malformed",
            status="unresolved",
            completion="incomplete",
            outcome="inconclusive",
        )
    if hit_count == 0 and not records:
        return failed(
            "Europe PMC found no record for the Crossref DOI candidate",
            outcome="no_compatible_identity",
        )
    if type(hit_count) is not int or hit_count != 1 or len(records) != 1 or not isinstance(records[0], dict):
        return failed(
            "Europe PMC DOI candidate lookup was not a complete unique-record result",
            status="unresolved",
            completion="incomplete",
            outcome="inconclusive",
        )

    rec = records[0]
    rec_doi = normalize_doi(rec.get("doi"))
    if not rec_doi or rec_doi.casefold() != requested_doi.casefold():
        return failed("Europe PMC record did not confirm the candidate DOI")

    matched_title = rec.get("title")
    if not isinstance(matched_title, str) or not matched_title.strip():
        return failed("Europe PMC record has no native title")
    matched_title = matched_title.strip()

    author_list = rec.get("authorList")
    raw_authors = author_list.get("author") if isinstance(author_list, dict) else None
    if not isinstance(raw_authors, list) or not raw_authors:
        return failed("Europe PMC record has no structured author list", matched_title=matched_title)
    author_rows: list[dict] = []
    matched_authors: list[str] = []
    for author in raw_authors:
        if not isinstance(author, dict):
            return failed("Europe PMC record has an incomplete author list", matched_title=matched_title)
        family = str(author.get("lastName") or author.get("collectiveName") or "").strip()
        given = str(author.get("firstName") or author.get("initials") or "").strip()
        if not family:
            return failed("Europe PMC record has an incomplete author list", matched_title=matched_title)
        author_rows.append({"family": family, "given": given})
        full_name = str(author.get("fullName") or "").strip()
        matched_authors.append(full_name or " ".join(part for part in (given, family) if part))

    matched_year = _publication_year(rec.get("pubYear"))
    if matched_year is None or not 1800 <= matched_year <= 2099:
        return failed("Europe PMC record has no usable publication year", matched_title=matched_title)

    journal_info = rec.get("journalInfo")
    journal = journal_info.get("journal") if isinstance(journal_info, dict) else None
    venue = journal.get("title") if isinstance(journal, dict) else None
    volume = journal_info.get("volume") if isinstance(journal_info, dict) else None
    issue = journal_info.get("issue") if isinstance(journal_info, dict) else None
    page = rec.get("pageInfo")
    issns = []
    if isinstance(journal, dict):
        issns = [
            str(journal.get(key) or "").strip()
            for key in ("issn", "essn")
            if str(journal.get(key) or "").strip()
        ]
    if not isinstance(venue, str) or not venue.strip():
        return failed("Europe PMC record has no native journal title", matched_title=matched_title)
    if not isinstance(volume, (str, int)) or not str(volume).strip():
        return failed("Europe PMC record has no native journal volume", matched_title=matched_title)
    if not isinstance(page, str) or not page.strip():
        return failed("Europe PMC record has no native article locator", matched_title=matched_title)
    if not issns:
        return failed("Europe PMC record has no native journal ISSN", matched_title=matched_title)

    pub_type_list = rec.get("pubTypeList")
    pub_types = pub_type_list.get("pubType") if isinstance(pub_type_list, dict) else None
    if not isinstance(pub_types, list) or not pub_types:
        return failed("Europe PMC record has no native publication type", matched_title=matched_title)
    if any(not isinstance(pub_type, str) for pub_type in pub_types):
        return failed("Europe PMC record has malformed publication types", matched_title=matched_title)
    normalized_types = [
        re.sub(r"[\s_]+", "-", pub_type.strip().casefold()) for pub_type in pub_types
    ]
    work_type = "journal-article" if "journal-article" in normalized_types else normalized_types[0]
    if work_type != "journal-article":
        return failed(
            "Europe PMC record is not identified as a journal article",
            matched_title=matched_title,
        )

    crossref_shaped = {
        "title": [matched_title],
        "author": author_rows,
        "published-print": {"date-parts": [[matched_year]]},
        "container-title": [venue.strip()],
        "volume": str(volume).strip(),
        "issue": str(issue).strip() if issue not in (None, "") else None,
        "page": page.strip(),
        "type": work_type,
    }
    profile = resolve_mod._metadata_match_profile(ref, crossref_shaped, matched_title)
    if (
        profile.get("title_overlap") is None
        or profile.get("title_overlap") < 0.90
        or profile.get("author_match") is not True
        or profile.get("year_match") is not True
        or profile.get("ordinal_conflict") is True
        or profile.get("metadata_conflict") is True
    ):
        return failed(
            "Europe PMC native metadata does not meet the unchanged title, author, and year gates",
            matched_title=matched_title,
            metadata_match=profile,
        )
    rejection_reason = matching_mod.profiles._metadata_candidate_rejection_reason(
        ref, matched_title, profile, candidate_type=work_type,
    )
    if rejection_reason:
        return failed(
            rejection_reason,
            matched_title=matched_title,
            metadata_match=profile,
        )
    fulltext_block = rec.get("fullTextUrlList", {})
    if fulltext_block is None:
        fulltext_block = {}
    fulltext_rows = fulltext_block.get("fullTextUrl") if isinstance(fulltext_block, dict) else None
    if (
        not isinstance(fulltext_block, dict)
        or (fulltext_rows is not None and (
            not isinstance(fulltext_rows, list)
            or any(not isinstance(item, dict) for item in fulltext_rows)
        ))
    ):
        return failed("Europe PMC record has malformed full-text metadata", matched_title=matched_title)
    fulltext_record = dict(rec)
    fulltext_record["fullTextUrlList"] = fulltext_block
    try:
        fulltext = _epmc_fulltext_meta(fulltext_record)
    except (AttributeError, TypeError, ValueError):
        return failed("Europe PMC record has malformed full-text metadata", matched_title=matched_title)
    retraction_basis = europepmc_retraction_basis(
        rec, title=matched_title, dois=(rec_doi,), rw_lookup=resolve_mod._rw.is_retracted,
        notice_lookup=resolve_mod._rw.is_retraction_notice,
    )
    result = {
        "status": "resolved",
        "via": NAME,
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "doi": rec_doi,
        "matched_title": matched_title,
        "matched_authors": matched_authors,
        "matched_year": matched_year,
        "metadata_match": profile,
        "abstract": rec.get("abstractText"),
        "retracted": retraction_basis is not None,
        "retraction_basis": retraction_basis,
        "reason": (
            "Europe PMC native DOI metadata candidate; Crossref validation required"
            f"; query_url={request_url}"
            f"; decoded_response_sha256={decoded_response_sha256}"
        ),
        "identity_search": {
            "resolver": NAME,
            "query_contract": query_contract,
            "completion": "complete",
            "outcome": "compatible_identity",
        },
        **fulltext,
    }
    return result
