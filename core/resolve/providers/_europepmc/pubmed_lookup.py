# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PubMed lookups: ecitmatch, esearch, efetch and PMC id conversion."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
from xml.etree import ElementTree as ET
from core.resolve.matching.coordinates import _coordinate_value
from core.resolve.matching.profiles import _article_coordinate_eligible

from . import facade as _facade
from .constants import ARTICLE_LOOKUP, _NCBI_AUDIT_QUERY_KEYS, _PMC_IDCONV_URL, _PUBMED_ECITMATCH_URL, _PUBMED_ESEARCH_URL
from .pubmed_xml import _pubmed_metadata_from_article
from .records import _normalize_pmcid

UNKNOWN_JOURNAL = "NCBI ECitMatch does not recognize the cited journal - NOT fabrication"


def _ncbi_audit_url(value: object) -> str:
    """Retain the bibliographic query while excluding credentials and contact data."""
    parsed = urllib.parse.urlsplit(str(value or ""))
    query = [
        (key, item) for key, item in urllib.parse.parse_qsl(
            parsed.query, keep_blank_values=True,
        )
        if key.casefold() in _NCBI_AUDIT_QUERY_KEYS
    ]
    host = parsed.hostname or ""
    if parsed.port:
        host += f":{parsed.port}"
    return urllib.parse.urlunsplit((
        parsed.scheme, host, parsed.path, urllib.parse.urlencode(query), "",
    ))


def supports_article_lookup(ref: dict, authority: dict) -> bool:
    if not isinstance(ref, dict) or not isinstance(authority, dict) or not authority.get("canonical_title"):
        return False
    return _article_coordinate_eligible(ref)


def lookup_article(ref: dict, authority: dict) -> dict:
    """One canonical-title authorless ECitMatch lookup; never a ranked search."""
    journal = authority.get("canonical_title") if isinstance(authority, dict) else None
    volume = _coordinate_value(ref, "volume")
    locator = next((_coordinate_value(ref, kind) for kind in ("article_page_range", "elocator", "article_number", "article_locator") if _coordinate_value(ref, kind)), None)
    first = re.split(r"[-–—]", str(locator or ""), maxsplit=1)[0].strip()
    year = str(ref.get("year") or "").strip()
    base = {"resolver": "pubmed", "rule_version": ARTICLE_LOOKUP["rule_version"], "query_contract": "ECitMatch authorless canonical-journal coordinates", "scope": "canonical journal/year/volume/first locator", "source_url": None, "http_status": None, "media_type": None, "body": None, "candidate": None}
    if not all((journal, volume, first, year)):
        return {**base, "completion": "incomplete", "match_status": "incomplete", "reason": "canonical coordinate tuple is incomplete"}
    result = _facade()._pubmed_citation_match(journal=journal, year=year, volume=str(volume), first_page=first, author="")
    body, url, status = result.pop("ecitmatch_body", None), result.pop("ecitmatch_url", None), result.pop("ecitmatch_http_status", None)
    complete = result.get("status") == "not_found" and status == 200 and isinstance(body, str)
    return {**base, "source_url": url, "http_status": status, "media_type": "text/plain" if isinstance(body, str) else None, "body": body, "completion": "complete" if complete else "incomplete", "match_status": "no_compatible_article" if complete else ("ambiguous" if result.get("status") == "ambiguous" else "incomplete"), "reason": result.get("reason") or "ECitMatch incomplete", "candidate": result if result.get("status") == "resolved" else None}


def pubmed_exists(pmid: str) -> str:
    """Return ``exists``, ``absent``, or ``unknown`` for a PubMed identifier."""
    resolve_mod = _facade()._resolve_module()
    url = resolve_mod._ncbi_url(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?",
        {"db": "pubmed", "retmode": "json", "id": str(pmid)},
    )
    try:
        _status, body = resolve_mod._get(url)
        res = json.loads(body).get("result", {})
        uids = res.get("uids") or []
        if str(pmid) in uids:
            rec = res.get(str(pmid), {})
            return "absent" if rec.get("error") else "exists"
        # A 200 body that does not list the uid (rate-limit JSON, empty result)
        # does not attest absence; only a uid listed with an error does.
        return "unknown"
    except urllib.error.HTTPError:
        return "unknown"
    except Exception:
        return "unknown"


def _pubmed_search_pmid(doi: str | None) -> str | None:
    pmid, _status = _facade()._pubmed_search_pmid_with_status(doi)
    return pmid


def _pubmed_search_pmid_with_status(doi: str | None) -> tuple[str | None, str]:
    """Return the PMID and the deterministic outcome of a DOI lookup."""
    resolve_mod = _facade()._resolve_module()
    doi = (doi or "").strip()
    if not doi:
        return None, "not_looked_up"
    url = resolve_mod._ncbi_url(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?",
        {"db": "pubmed", "retmode": "json", "term": f"{doi}[aid]", "retmax": "1"},
    )
    try:
        _status, body = resolve_mod._get(url)
        ids = (json.loads(body).get("esearchresult") or {}).get("idlist") or []
        pmid = str(ids[0]).strip() if ids else None
        return pmid, "resolved" if pmid else "not_found"
    except Exception:
        return None, "unresolved"


def _pubmed_citation_match(
    *, journal: str, year: str, volume: str, first_page: str, author: str,
) -> dict:
    """Resolve PubMed coordinates through NCBI ECitMatch without accepting identity."""
    resolve_mod = _facade()._resolve_module()
    bdata = "|".join((journal, year, volume, first_page, author, "callimachus", ""))
    url = resolve_mod._ncbi_url(
        _PUBMED_ECITMATCH_URL,
        {"db": "pubmed", "retmode": "ref", "bdata": bdata},
    )
    try:
        status, body = resolve_mod._get(url, accept="text/plain,*/*;q=0.8")
        audit = {"ecitmatch_url": _ncbi_audit_url(url), "ecitmatch_http_status": int(status), "ecitmatch_body": str(body)}
        if not 200 <= int(status) < 300:
            return {"status": "unresolved", "via": "pubmed_citation_match", "reason": f"HTTP {status}", **audit}
        lines = [line.strip() for line in str(body).splitlines() if line.strip()]
        if len(lines) != 1:
            return {
                "status": "unresolved", "via": "pubmed_citation_match",
                "reason": "unexpected ECitMatch response cardinality", **audit,
            }
        fields = lines[0].split("|")
        expected = (journal, year, volume, first_page, author, "callimachus")
        echoed = tuple(" ".join(item.split()).casefold() for item in fields[:6])
        wanted = tuple(" ".join(item.split()).casefold() for item in expected)
        # NCBI blanks the author it could not match and answers for the other
        # coordinates; any other difference is an answer to another question.
        if len(fields) != 7 or echoed not in (wanted, (*wanted[:4], "", wanted[5])):
            return {
                "status": "unresolved", "via": "pubmed_citation_match",
                "reason": (
                    "ECitMatch response does not echo the submitted citation tuple "
                    "- NOT fabrication"
                ),
                **audit,
            }
        outcome = fields[-1].strip()
        if outcome.isdigit():
            metadata = _facade()._pubmed_fetch_metadata(outcome, include_citation_fields=True)
            if metadata is None:
                return {
                    "status": "unresolved", "via": "pubmed_citation_match",
                    "reason": "ECitMatch returned a PMID whose metadata could not be fetched", **audit,
                }
            return {**metadata, "via": "pubmed_citation_match", "pmid": outcome, **audit}
        if outcome == "NOT_FOUND":
            return {
                "status": "not_found", "via": "pubmed_citation_match",
                "reason": "NCBI ECitMatch found no candidate for the supplied coordinates", **audit,
            }
        if outcome == "NOT_FOUND;INVALID_JOURNAL":
            return {
                "status": "unresolved", "via": "pubmed_citation_match",
                "reason": UNKNOWN_JOURNAL, **audit,
            }
        if outcome == "AMBIGUOUS":
            return {
                "status": "ambiguous", "via": "pubmed_citation_match",
                "reason": "NCBI ECitMatch returned ambiguous candidates", **audit,
            }
        return {
            "status": "unresolved", "via": "pubmed_citation_match",
            "reason": "unrecognized ECitMatch response - NOT fabrication", **audit,
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            return {
                "status": "unresolved", "via": "pubmed_citation_match",
                "reason": "rate_limited (HTTP 429) - NOT fabrication",
            }
        return {"status": "unresolved", "via": "pubmed_citation_match", "reason": f"HTTP {exc.code}"}
    except Exception as exc:
        return {
            "status": "unresolved", "via": "pubmed_citation_match",
            "reason": f"network: {type(exc).__name__}",
        }


def _pubmed_fetch_metadata(
    pmid: str, *, include_citation_fields: bool = False,
) -> dict | None:
    resolve_mod = _facade()._resolve_module()
    url = resolve_mod._ncbi_url(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?",
        {"db": "pubmed", "retmode": "xml", "id": str(pmid)},
    )
    try:
        _status, body = resolve_mod._get(url, accept="application/xml,text/xml;q=0.9,*/*;q=0.8")
        root = ET.fromstring(body)
    except Exception:
        return None
    article = root.find(".//PubmedArticle")
    if article is None:
        if root.find(".//PubmedBookArticle") is not None:
            return {
                "status": "unresolved",
                "via": "pubmed",
                "reason": "PubMed PubmedBookArticle records are not supported",
            }
        return None
    return _pubmed_metadata_from_article(
        article, pmid, include_citation_fields=include_citation_fields,
    )


def _pmc_links_from_ids(*, pmid: str | None = None) -> list[dict]:
    resolve_mod = _facade()._resolve_module()
    pmid = str(pmid or "").strip()
    if not pmid.isdigit():
        return []
    url = resolve_mod._ncbi_url(
        _PMC_IDCONV_URL,
        {"ids": pmid, "format": "json", "idtype": "pmid"},
    )
    try:
        _status, body = resolve_mod._get(url)
        records = json.loads(body).get("records") or []
    except Exception:
        return []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        if str(rec.get("pmid") or "").strip() != pmid:
            continue
        pmcid = _normalize_pmcid(rec.get("pmcid"))
        if not pmcid:
            continue
        landing = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/"
        pdf = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/"
        return [
            {"url": landing, "content_type": "text/html", "site": "pmc"},
            {"url": pdf, "content_type": "application/pdf", "site": "pmc"},
        ]
    return []
