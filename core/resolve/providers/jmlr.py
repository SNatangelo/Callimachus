#!/usr/bin/env python3
# core/resolve/providers/jmlr.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Canonical Journal of Machine Learning Research companion resolver."""

from __future__ import annotations

import html
from html.parser import HTMLParser
import re
import urllib.parse

from core.resolve.evidence.proceedings_venue import _author_lists_compatible
from core.resolve.matching.authors import _fold_author

NAME = "jmlr_search"
RESOLVE_NAME = NAME
OPTIONAL_STAGE = True
CANONICAL_COMPANION = True
RECOVER_NON_RECORD = True
MANIFEST = {"origin": "jmlr", "canonical_hosts": ["jmlr.org", "jmlr.csail.mit.edu"]}

_INDEX_CACHE: dict[str, str] = {}
_JMLR_MARKERS = ("journal of machine learning research", "jmlr")
_JMLR_STRUCTURED_VENUES = {
    "j mach learn res",
    "jmlr",
    "journal of machine learning research",
}
# Parse readers whose single-span literal fields may attest the year route.
_ATTESTING_RULES = {
    "authors": {"bibtex-literal-authors", "closed-byline"},
    "booktitle": {"bibtex-literal-booktitle", "closed-byline"},
    "title": {"bibtex-literal-title", "closed-byline"},
}
_CITED_LANDING_HOSTS = {"jmlr.org", "www.jmlr.org"}
_CITED_LANDING_ROUTE = re.compile(r"/papers/v([1-9]\d{0,2})/([^/;]+)\.html")
_NON_URL_HARD_IDENTIFIERS = ("doi", "pmid", "pmcid", "isbn", "arxiv_id")


def supports(ref: dict) -> bool:
    from core.resolve import service as resolve_mod

    # A cited canonical JMLR landing keeps the reference a webpage, so the
    # article-like gate refuses it; only the strict year route may admit it.
    if _cited_canonical_landing(ref) is not None:
        return _year_route_candidate(ref, _volume(ref))
    return bool(
        resolve_mod._article_like_resolution_candidate(ref)
        and (_has_jmlr_marker(ref) or _year_route_candidate(ref, _volume(ref)))
    )


def _volume(ref: dict) -> int | None:
    for value in (ref.get("volume"), ref.get("journal_volume")):
        try:
            if value:
                return int(value)
        except (TypeError, ValueError):
            pass
    raw = re.sub(r"\s+", " ", str(ref.get("raw_entry") or ""))
    patterns = (
        r"(?:JMLR|Journal of Machine Learning Research)\s*,?\s*(\d{1,3})\b",
        r"\bvolume\s+(\d{1,3})\b",
        r"\b(\d{1,3})\s*\(\s*\d+\s*\)\s*[:,]",
    )
    for pattern in patterns:
        match = re.search(pattern, raw, re.I)
        if match:
            return int(match.group(1))
    return None


def _clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def _observed_year(value: str | None) -> int | None:
    match = re.search(r"\b(19|20)\d{2}\b", str(value or ""))
    return int(match.group(0)) if match else None


def _validated_parse_fields(ref: dict) -> dict | None:
    record = ref.get("bibliographic_parse")
    if not isinstance(record, dict):
        return None
    from core.parse.reference_readers import validate_parse

    if not validate_parse(record, ref.get("raw_entry") or ""):
        return None
    fields = record.get("fields")
    return fields if isinstance(fields, dict) else None


def _parse_attested_booktitle(ref: dict, fields: dict | None = None) -> str | None:
    fields = _validated_parse_fields(ref) if fields is None else fields
    item = fields.get("booktitle") if fields is not None else None
    if not isinstance(item, dict):
        return None
    value = item.get("value")
    spans = item.get("spans")
    if (
        item.get("rule") not in _ATTESTING_RULES["booktitle"]
        or not isinstance(value, str)
        or value != ref.get("booktitle")
        or not isinstance(spans, list)
        or len(spans) != 1
        or spans[0].get("raw_value") != value
    ):
        return None
    return value


def _parse_attested_title_year(
    ref: dict, fields: dict | None = None,
) -> tuple[str, int] | None:
    record = ref.get("bibliographic_parse")
    fields = _validated_parse_fields(ref) if fields is None else fields
    if not isinstance(record, dict) or record.get("conflicts") != [] or fields is None:
        return None
    title_item, year_item = fields.get("title"), fields.get("year")
    if not isinstance(title_item, dict) or not isinstance(year_item, dict):
        return None
    title, year = title_item.get("value"), year_item.get("value")
    title_spans, year_spans = title_item.get("spans"), year_item.get("spans")
    if (
        title_item.get("rule") not in _ATTESTING_RULES["title"]
        or not isinstance(title, str) or not title.strip() or title != ref.get("title")
        or not isinstance(title_spans, list) or len(title_spans) != 1
        or title_spans[0].get("raw_value") != title
        or type(year) is not int or year != ref.get("year")
        or not isinstance(year_spans, list) or len(year_spans) != 1
        or year_spans[0].get("raw_value") != str(year)
    ):
        return None
    return title, year


def _attested_author_byline(
    ref: dict, parsed_fields: dict | None = None,
) -> list[str] | None:
    record = ref.get("bibliographic_parse")
    fields = (
        record.get("fields") if parsed_fields is None and isinstance(record, dict)
        else parsed_fields
    )
    if not isinstance(fields, dict) or "authors" not in fields:
        return None
    parsed_fields = _validated_parse_fields(ref) if parsed_fields is None else parsed_fields
    item = parsed_fields.get("authors") if parsed_fields is not None else None
    if not isinstance(item, dict):
        return []
    value = item.get("value")
    spans = item.get("spans")
    if (
        item.get("rule") not in _ATTESTING_RULES["authors"]
        or not isinstance(value, list)
        or not value
        or not all(isinstance(author, str) and author.strip() for author in value)
        or value != ref.get("authors")
        or not isinstance(spans, list)
        or [span.get("raw_value") for span in spans if isinstance(span, dict)] != value
    ):
        return []
    return value


def _short_venue_key(value: str) -> str:
    return re.sub(r"[.\s]+", " ", value.lower()).strip()


def _has_jmlr_marker(ref: dict) -> bool:
    text = re.sub(
        r"\s+",
        " ",
        " ".join(str(ref.get(key) or "") for key in ("venue", "journal", "raw_entry", "url")),
    ).lower()
    return any(marker in text for marker in _JMLR_MARKERS)


def _booktitle_jmlr_venue(ref: dict, fields: dict | None = None) -> bool:
    booktitle = _parse_attested_booktitle(ref, fields)
    if not booktitle or _short_venue_key(booktitle) not in _JMLR_STRUCTURED_VENUES:
        return False
    values = []
    for field in ("venue", "journal"):
        raw = str(ref.get(field) or "").strip()
        if raw:
            values.append(_short_venue_key(raw))
    return all(value in _JMLR_STRUCTURED_VENUES for value in values)


def _cited_canonical_landing(ref: dict) -> tuple[int, str] | None:
    """Return (volume, slug) only for a cited official JMLR abstract landing."""
    url = ref.get("url")
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except (TypeError, ValueError):
        return None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or parsed.hostname not in _CITED_LANDING_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or parsed.query
        or parsed.fragment
        or any(char in url for char in "?#;")
    ):
        return None
    match = _CITED_LANDING_ROUTE.fullmatch(parsed.path)
    if match is None:
        return None
    return int(match.group(1)), match.group(2)


def _has_declared_hard_identifier(ref: dict, *, exempt_cited_landing: bool = False) -> bool:
    fields = _NON_URL_HARD_IDENTIFIERS
    if not exempt_cited_landing or _cited_canonical_landing(ref) is None:
        fields = (*fields, "url")
    if any(str(ref.get(field) or "").strip() for field in fields):
        return True
    identifiers = ref.get("identifiers")
    if (
        isinstance(identifiers, dict) and "url" not in fields
        and str(identifiers.get("url") or "").strip() not in {"", ref.get("url")}
    ):
        return True
    return isinstance(identifiers, dict) and any(
        str(identifiers.get(field) or "").strip() for field in fields
    )


def _year_route_candidate(ref: dict, volume: int | None) -> bool:
    if volume is not None or _has_declared_hard_identifier(ref, exempt_cited_landing=True):
        return False
    if any(str(ref.get(field) or "").strip() for field in ("volume", "journal_volume")):
        return False
    year = ref.get("year")
    if type(year) is not int or not 1900 <= year <= 2100:
        return False
    fields = _validated_parse_fields(ref)
    record = ref.get("bibliographic_parse")
    if not isinstance(record, dict) or record.get("conflicts") != [] or fields is None:
        return False
    attested_title_year = _parse_attested_title_year(ref, fields)
    byline = _attested_author_byline(ref, fields)
    return bool(
        _booktitle_jmlr_venue(ref, fields)
        and attested_title_year == (ref.get("title"), year)
        and byline
        and _first_author_matches_attested_byline(ref, byline)
    )


def _catalog_volume_for_year(body: str, cited_year: int) -> int | None:
    """Return one unambiguous closed official catalogue volume for a cited year."""
    volumes: set[int] = set()
    pattern = re.compile(
        r'<a\b[^>]*href=["\']v(\d{1,3})/?["\'][^>]*>\s*'
        r'<font\b[^>]*class=["\']volume["\'][^>]*>\s*Volume\s+(\d{1,3})\s*'
        r"</font>\s*</a>(.*?)(?=<p\b|</body|$)", re.I | re.S,
    )
    for match in pattern.finditer(body or ""):
        href_volume, label_volume, span = match.groups()
        if href_volume != label_volume or re.search(r"\bPresent\b", span, re.I):
            continue
        date_match = re.search(
            r"\(\s*[A-Za-z]+\s+((?:19|20)\d{2})\s*-\s*"
            r"[A-Za-z]+\s+((?:19|20)\d{2})\s*\)", span,
        )
        if not date_match:
            continue
        start, end = (int(year) for year in date_match.groups())
        if start <= cited_year <= end:
            volumes.add(int(href_volume))
    return next(iter(volumes)) if len(volumes) == 1 else None


def _read_official_page(resolve_mod, url: str) -> str | None:
    status, body, final_url = resolve_mod._get_with_final_url(
        url, accept="text/html,application/xhtml+xml"
    )
    return body if status == 200 and final_url == url else None


def _first_author_matches_attested_byline(ref: dict, byline: list[str]) -> bool:
    first_author = str(ref.get("first_author") or "").strip()
    if not first_author:
        return True
    first_key = _fold_author(first_author)
    if len(first_key.split()) == 1:
        return bool(first_key and first_key == _fold_author(byline[0].split()[-1]))
    return _author_lists_compatible([first_author], [byline[0]])


def _author_byline_matches(ref: dict, authors: list[str]) -> bool:
    cited_byline = _attested_author_byline(ref)
    return bool(
        cited_byline
        and isinstance(authors, list)
        and _first_author_matches_attested_byline(ref, cited_byline)
        and _author_lists_compatible(cited_byline, authors)
    )


def _canonical_year_landing_url(volume: int, candidate: dict) -> bool:
    parsed = urllib.parse.urlsplit(candidate.get("url") or "")
    return bool(
        parsed.scheme == "https" and parsed.netloc == "www.jmlr.org"
        and not parsed.query and not parsed.fragment
        and re.fullmatch(rf"/papers/v{volume}/[^/;]+\.html", parsed.path)
    )


def _canonical_year_route(volume: int, candidate: dict, metadata: dict) -> tuple[str, str] | None:
    parsed = urllib.parse.urlsplit(candidate.get("url") or "")
    match = re.fullmatch(rf"/papers/v{volume}/([^/;]+)\.html", parsed.path)
    if (
        parsed.scheme != "https" or parsed.netloc != "www.jmlr.org"
        or parsed.query or parsed.fragment or not match
    ):
        return None
    slug = match.group(1)
    expected_pdf = f"/papers/volume{volume}/{slug}/{slug}.pdf"
    index_pdf = urllib.parse.urlsplit(candidate.get("pdf_url") or "")
    landing_pdf = urllib.parse.urlsplit(metadata.get("pdf_url") or "")
    if not (
        index_pdf.scheme == "https" and index_pdf.netloc == "www.jmlr.org"
        and not index_pdf.query and not index_pdf.fragment
        and index_pdf.path == expected_pdf
        and landing_pdf.netloc in {"jmlr.org", "www.jmlr.org"}
        and landing_pdf.scheme in {"http", "https"}
        and not landing_pdf.query and not landing_pdf.fragment
        and landing_pdf.path == expected_pdf
    ):
        return None
    return parsed.geturl(), f"https://www.jmlr.org{expected_pdf}"


def _index_entries(body: str, base_url: str, *, coordinate_year: bool = False) -> list[dict]:
    """Parse JMLR volume entries, whose title lives in <dt> beside abs/pdf links."""
    out = []
    seen = set()
    for block in re.findall(r"<dl\b[^>]*>(.*?)</dl>", body or "", re.I | re.S):
        title_match = re.search(r"<dt\b[^>]*>(.*?)</dt>", block, re.I | re.S)
        landing_match = re.search(
            r'<a\b[^>]*href=["\']([^"\']+\.html)["\'][^>]*>\s*abs\s*</a>',
            block,
            re.I | re.S,
        )
        if not title_match or not landing_match:
            continue
        title = _clean_text(title_match.group(1))
        landing_href = html.unescape(landing_match.group(1))
        pdf_match = re.search(
            r'<a\b[^>]*href=["\']([^"\']+\.pdf)["\']', block, re.I | re.S
        )
        pdf_href = html.unescape(pdf_match.group(1)) if pdf_match else None
        if coordinate_year and (
            ";" in urllib.parse.urlsplit(landing_href).path
            or (pdf_href and ";" in urllib.parse.urlsplit(pdf_href).path)
        ):
            continue
        url = urllib.parse.urljoin(base_url, landing_href)
        authors_match = re.search(r"<dd\b[^>]*>.*?<i\b[^>]*>(.*?)</i>", block, re.I | re.S)
        if coordinate_year:
            tail = block[authors_match.end():] if authors_match else ""
            coordinates, *_ = re.split(r"<(?:br|a)\b|</dd\b", tail, maxsplit=1, flags=re.I)
            year_match = re.search(r",\s*((?:19|20)\d{2})\.?\s*$", _clean_text(coordinates))
        else:
            year_match = re.search(r"\b((?:19|20)\d{2})\b", _clean_text(block))
        if title and url not in seen:
            seen.add(url)
            out.append({
                "title": title,
                "url": url,
                "pdf_url": urllib.parse.urljoin(base_url, pdf_href) if pdf_href else None,
                "authors": [
                    part.strip()
                    for part in _clean_text(authors_match.group(1) if authors_match else "").split(",")
                    if part.strip()
                ],
                "year": int(year_match.group(1)) if year_match else None,
            })
    return out


class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta: dict[str, list[str]] = {}

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "meta":
            return
        row = {str(k).lower(): v for k, v in attrs}
        key = str(row.get("name") or row.get("property") or "").lower()
        value = row.get("content")
        if key and value:
            self.meta.setdefault(key, []).append(html.unescape(value).strip())


def _landing_metadata(body: str, landing_url: str) -> dict:
    parser = _MetaParser()
    parser.feed(body)
    meta = parser.meta
    pdf_meta = (meta.get("citation_pdf_url") or [None])[0]
    return {
        "title": (meta.get("citation_title") or meta.get("dc.title") or [None])[0],
        "authors": meta.get("citation_author") or meta.get("dc.creator") or [],
        "year": _observed_year((meta.get("citation_publication_date") or meta.get("dc.date") or [None])[0]),
        # An empty relative ref would urljoin back to the landing page itself and
        # make the HTML masquerade as a PDF; keep it None when there is no meta.
        "pdf_url": urllib.parse.urljoin(landing_url, pdf_meta) if pdf_meta else None,
    }


def _year_route_result(ref: dict, cited_year: int, title: str, resolve_mod) -> dict:
    cited_byline = _attested_author_byline(ref) or []
    catalogue_url = "https://www.jmlr.org/papers/"
    catalogue = _read_official_page(resolve_mod, catalogue_url)
    volume = _catalog_volume_for_year(catalogue, cited_year) if catalogue is not None else None
    if volume is None:
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR official catalogue has no unambiguous cited-year volume"}
    cited_landing = _cited_canonical_landing(ref)
    if cited_landing is not None and cited_landing[0] != volume:
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR cited landing volume differs from the cited-year catalogue volume"}
    index_url = f"https://www.jmlr.org/papers/v{volume}/"
    body = _read_official_page(resolve_mod, index_url)
    if body is None:
        return {"status": "unverified", "via": NAME, "reason": "JMLR volume index unavailable"}
    candidates = [
        candidate for candidate in _index_entries(body, index_url, coordinate_year=True)
        if resolve_mod._titles_exactly_match(candidate["title"], title)
        and candidate.get("year") == cited_year
        and _author_byline_matches(ref, candidate.get("authors") or [])
    ]
    if len(candidates) != 1:
        return {"status": "unverified", "via": NAME,
                "reason": "no unique faithful JMLR cited-year index match"}
    best = candidates[0]
    if not _canonical_year_landing_url(volume, best):
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR index did not bind canonical cited-edition landing"}
    if cited_landing is not None and urllib.parse.urlsplit(best["url"]).path != (
        f"/papers/v{cited_landing[0]}/{cited_landing[1]}.html"
    ):
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR index match is not the cited landing"}
    landing = _read_official_page(resolve_mod, best["url"])
    if landing is None:
        return {"status": "unverified", "via": NAME, "reason": "JMLR landing unavailable"}
    raw_pdf_parser = _MetaParser()
    raw_pdf_parser.feed(landing)
    raw_pdf_url = (raw_pdf_parser.meta.get("citation_pdf_url") or [None])[0]
    if raw_pdf_url and ";" in urllib.parse.urlsplit(raw_pdf_url).path:
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR landing exposed a parameterized PDF path"}
    metadata = _landing_metadata(landing, best["url"])
    metadata_authors = metadata.get("authors") or []
    if not (
        resolve_mod._titles_exactly_match(metadata.get("title") or "", title)
        and metadata.get("year") == cited_year
        and _author_byline_matches(ref, metadata_authors)
        and _author_lists_compatible(best.get("authors") or [], metadata_authors)
    ):
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR landing metadata did not corroborate cited edition"}
    route = _canonical_year_route(volume, best, metadata)
    if route is None:
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR landing did not bind canonical cited-edition URLs"}
    landing_url, pdf_url = route

    # The generic profile compares first-author family names. The complete
    # ordered Parse byline has already matched the index and landing above.
    profile_ref = dict(ref)
    profile_ref["first_author"] = cited_byline[0].split()[-1]
    profile = resolve_mod._metadata_match_profile(
        profile_ref,
        {
            "title": [metadata["title"]],
            "author": [{"family": name.split()[-1]} for name in metadata_authors],
            "published": {"date-parts": [[metadata["year"]]]},
            "container-title": ["Journal of Machine Learning Research"],
        },
        metadata["title"],
    )
    if not (profile.get("author_match") and profile.get("year_match")):
        return {"status": "unverified", "via": NAME,
                "reason": "JMLR cited-edition metadata profile was not corroborated"}
    slug = urllib.parse.urlparse(landing_url).path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return {
        "status": "resolved", "via": NAME, "matched_title": metadata["title"],
        "matched_authors": metadata_authors, "record_id": slug,
        "reason": "JMLR official catalogue cited-year and landing metadata match",
        "resolution_basis": "metadata_search", "existence_confidence": "high",
        "metadata_match": profile, "retracted": False, "fulltext_exists": True,
        "fulltext_availability": {"status": "available", "scope": "location", "observed_by": NAME},
        "oa_status": "open", "work_type": "journal article",
        "fulltext_links": [
            {"url": pdf_url, "content_type": "application/pdf", "content_version": "published"},
            {"url": landing_url, "content_type": "html", "content_version": "published"},
        ],
    }


def discover(ref: dict) -> dict | None:
    from core.resolve import service as resolve_mod

    volume = _volume(ref)
    cited_year = ref.get("year")
    year_derived = _year_route_candidate(ref, volume)
    title = ref.get("title") if year_derived else resolve_mod._article_title_candidate(ref)
    if (
        volume is not None
        and _booktitle_jmlr_venue(ref)
        and not _has_jmlr_marker(ref)
    ):
        return {"status": "unverified", "via": NAME,
                "reason": "Parse booktitle does not enable the explicit-volume route"}
    if not isinstance(title, str) or not title.strip() or (volume is None and not year_derived):
        return {"status": "unverified", "via": NAME, "reason": "JMLR title or volume unavailable"}
    if year_derived:
        try:
            return _year_route_result(ref, cited_year, title, resolve_mod)
        except Exception as exc:
            return {"status": "unresolved", "via": NAME, "reason": f"network: {type(exc).__name__}"}
    index_url = f"https://www.jmlr.org/papers/v{volume}/"
    try:
        body = _INDEX_CACHE.get(index_url)
        if body is None:
            _status, body = resolve_mod._get(index_url, accept="text/html,application/xhtml+xml")
            _INDEX_CACHE[index_url] = body
        candidates = _index_entries(body, index_url)
        best = None
        best_profile = None
        for candidate in candidates:
            profile = resolve_mod._metadata_match_profile(
                ref,
                {
                    "title": [candidate["title"]],
                    "author": [{"family": name.split()[-1]} for name in candidate.get("authors") or []],
                    "published": {"date-parts": [[candidate.get("year")]]},
                    "container-title": ["Journal of Machine Learning Research"],
                },
                candidate["title"],
            )
            if resolve_mod._title_key(candidate["title"]) == resolve_mod._title_key(title):
                profile = dict(profile, title_overlap=1.0, score=max(0.80, profile.get("score", 0)))
            if best_profile is None or profile.get("score", 0) > best_profile.get("score", 0):
                best, best_profile = candidate, profile
        if best is None or (best_profile or {}).get("title_overlap", 0) < 0.80:
            return {"status": "unverified", "via": NAME, "reason": "no faithful JMLR index match"}
        _status, landing = resolve_mod._get(best["url"], accept="text/html,application/xhtml+xml")
        metadata = _landing_metadata(landing, best["url"])
        matched_title = metadata.get("title") or best["title"]
        pdf_url = metadata.get("pdf_url") or best.get("pdf_url")
        if not pdf_url:
            return {"status": "unverified", "via": NAME, "reason": "JMLR landing exposed no PDF URL"}
        profile = resolve_mod._metadata_match_profile(
            ref,
            {
                "title": [matched_title],
                "author": [{"family": name.split()[-1]} for name in metadata.get("authors") or []],
                "published": {"date-parts": [[metadata["year"]]]} if metadata.get("year") else {},
                "container-title": ["Journal of Machine Learning Research"],
            },
            matched_title,
        )
        if resolve_mod._title_key(matched_title) == resolve_mod._title_key(title):
            profile = dict(profile, title_overlap=1.0, score=max(0.90, profile.get("score", 0)))
        slug = urllib.parse.urlparse(best["url"]).path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return {
            "status": "resolved", "via": NAME, "matched_title": matched_title,
            "matched_authors": metadata.get("authors") or [], "record_id": slug,
            "reason": "JMLR canonical index and landing metadata match",
            "resolution_basis": "metadata_search", "existence_confidence": "high",
            "metadata_match": profile, "retracted": False, "fulltext_exists": True,
            "fulltext_availability": {"status": "available", "scope": "location", "observed_by": NAME},
            "oa_status": "open", "work_type": "journal article",
            "fulltext_links": [
                {"url": pdf_url, "content_type": "application/pdf", "content_version": "published"},
                {"url": best["url"], "content_type": "html", "content_version": "published"},
            ],
        }
    except Exception as exc:
        return {"status": "unresolved", "via": NAME, "reason": f"network: {type(exc).__name__}"}
