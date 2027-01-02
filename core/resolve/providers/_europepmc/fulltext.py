# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Europe PMC full-text search and candidate/direct text items."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
from xml.etree import ElementTree as ET
try:
    from core.fetch.extraction import fetch_html as _fetch_html
except ImportError:
    import fetch_html as _fetch_html

from core.fetch.extraction.html_access_gate import structured_record_without_body

from . import facade as _facade
from .constants import FULLTEXT_XML_URL, NAME, OPEN_AVAILABILITIES, SEARCH_URL, XML_STYLE_MARKERS
from .pubmed_xml import _xml_text
from .records import _normalize_pmcid


def _queries(ref: dict, normalize_doi) -> list[str]:
    out = []
    pmcid = _normalize_pmcid(ref.get("pmcid"))
    if pmcid:
        out.append(f"PMCID:{pmcid}")
    pmid = str(ref.get("pmid") or "").strip()
    if pmid:
        out.append(f"EXT_ID:{pmid} AND SRC:MED")
    doi = normalize_doi(ref.get("doi"))
    if doi:
        out.append(f'DOI:"{doi}"')
    return out


def _query_json(query: str, *, get_fn) -> dict | None:
    params = {
        "query": query,
        "format": "json",
        "resultType": "core",
        "pageSize": "3",
    }
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    try:
        _status, body = get_fn(url, accept="application/json", profile="api")
        return json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return None


def _results(ref: dict, *, get_fn, normalize_doi) -> list[dict]:
    for query in _queries(ref, normalize_doi):
        data = _query_json(query, get_fn=get_fn)
        if not isinstance(data, dict):
            continue
        results = [
            item for item in (data.get("resultList", {}).get("result") or [])
            if isinstance(item, dict)
        ]
        if results:
            return results
    return []


def _best_hit(ref: dict, results: list[dict], normalize_doi):
    pmcid = _normalize_pmcid(ref.get("pmcid"))
    pmid = str(ref.get("pmid") or "").strip()
    doi = normalize_doi(ref.get("doi"))
    if pmcid:
        for hit in results:
            if _normalize_pmcid(hit.get("pmcid")) == pmcid:
                return hit
        return None
    if pmid:
        for hit in results:
            if str(hit.get("pmid") or "").strip() == pmid:
                return hit
        return None
    if doi:
        for hit in results:
            if normalize_doi(hit.get("doi")) == doi:
                return hit
        return None
    return results[0] if results else None


def work(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    **kwargs,
) -> dict | None:
    if ref.get("pmcid") and not _normalize_pmcid(ref.get("pmcid")):
        return None
    results = _results(ref, get_fn=get_fn, normalize_doi=normalize_doi)
    if not results:
        return None
    return _best_hit(ref, results, normalize_doi)


def _fulltext_items(hit: dict) -> list[dict]:
    return [
        item for item in (hit.get("fullTextUrlList", {}).get("fullTextUrl") or [])
        if isinstance(item, dict) and item.get("url")
    ]


def _is_open_hit(hit: dict) -> bool:
    if hit.get("isOpenAccess") == "Y" or hit.get("inEPMC") == "Y" or hit.get("inPMC") == "Y":
        return True
    availabilities = {
        str(item.get("availability") or "").strip().lower()
        for item in _fulltext_items(hit)
    }
    return bool(availabilities & OPEN_AVAILABILITIES)


def _xml_url(hit: dict) -> str | None:
    pmcid = _normalize_pmcid(hit.get("pmcid"))
    if pmcid:
        return FULLTEXT_XML_URL.format(pmcid=urllib.parse.quote(pmcid, safe=""))
    for item in _fulltext_items(hit):
        style = str(item.get("documentStyle") or "").strip().lower()
        if any(marker in style for marker in XML_STYLE_MARKERS):
            return item.get("url")
    return None


def _style_kind(item: dict, kind_from_url) -> str:
    style = str(item.get("documentStyle") or "").strip().lower()
    if style:
        return "pdf" if "pdf" in style else "landing"
    # Europe PMC links can end in .pdf while returning an HTML redirect.
    # Without an explicit provider content type, keep them as landing pages.
    return "landing"


def _identity_context(hit: dict, pmcid: str, *, xml_root=None) -> dict:
    identifiers = {"pmcid": pmcid}
    doi = hit.get("doi")
    pmid = hit.get("pmid")
    title = hit.get("title")
    if xml_root is not None:
        for node in xml_root.findall(".//article-id"):
            id_type = (node.attrib.get("pub-id-type") or "").lower()
            if id_type == "doi" and node.text:
                doi = node.text.strip()
            if id_type in {"pmid", "pubmed"} and node.text:
                pmid = node.text.strip()
            if id_type in {"pmc", "pmcid"} and node.text:
                xml_pmcid = _normalize_pmcid(node.text)
                if xml_pmcid:
                    identifiers["pmcid"] = xml_pmcid
        title_node = xml_root.find(".//article-title")
        xml_title = _xml_text(title_node)
        if xml_title:
            title = xml_title
    if doi:
        identifiers["doi"] = str(doi).strip()
    if pmid:
        identifiers["pmid"] = str(pmid).strip()
    context = {"provider": NAME, "identifiers": identifiers, "canonical_host": True}
    if title:
        context["title"] = str(title).strip()
    return context


def direct_text_items(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    **kwargs,
) -> list[dict]:
    hit = _facade().work(ref, get_fn=get_fn, normalize_doi=normalize_doi)
    if not hit or not _is_open_hit(hit):
        return []
    xml_url = _xml_url(hit)
    if not xml_url:
        return []
    pmcid = _normalize_pmcid(hit.get("pmcid"))
    if not pmcid:
        return []
    try:
        _status, body = get_fn(
            xml_url,
            accept="application/xml,text/xml;q=0.9,*/*;q=0.8",
            profile="api",
        )
    except Exception:
        return []
    try:
        if not 200 <= int(_status) < 300:
            return []
    except (TypeError, ValueError):
        return []
    raw_xml = body.decode("utf-8", errors="replace")
    try:
        xml_root = ET.fromstring(body)
    except ET.ParseError:
        return []
    for node in xml_root.findall(".//article-id"):
        if (node.attrib.get("pub-id-type") or "").lower() in {"pmc", "pmcid"} and node.text:
            if _normalize_pmcid(node.text) != pmcid:
                return []
    if structured_record_without_body(raw_xml):  # front matter or scanned copy: not the full text
        return []
    text = _fetch_html.strip_tags(raw_xml)
    if not text:
        return []
    return [
        {
            "method": NAME,
            "text": text,
            "source_ref": xml_url,
            "extract_method": "api_xml",
            "identity_context": _identity_context(hit, pmcid, xml_root=xml_root),
        }
    ]


def candidate_items(
    ref: dict,
    *,
    get_fn,
    normalize_doi,
    kind_from_url,
    **kwargs,
) -> list[dict]:
    hit = _facade().work(ref, get_fn=get_fn, normalize_doi=normalize_doi)
    if not hit or not _is_open_hit(hit):
        return []
    pmcid = _normalize_pmcid(hit.get("pmcid"))
    if not pmcid:
        return []
    out = []
    seen = set()
    identity_context = _identity_context(hit, pmcid)
    items = [
        {"url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/", "documentStyle": "pdf"},
        {"url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/", "documentStyle": "html"},
        *_fulltext_items(hit),
    ]
    for item in items:
        url = item.get("url")
        if not url or url in seen:
            continue
        style = str(item.get("documentStyle") or "").lower()
        if "xml" in style or "jats" in style or "nxml" in style:
            continue
        seen.add(url)
        out.append(
            {
                "method": NAME,
                "url": url,
                "kind": _style_kind(item, kind_from_url),
                "content_type": item.get("documentStyle"),
                "identity_context": identity_context,
            }
        )
    return out
