#!/usr/bin/env python3
# core/resolve/providers/neurips.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Official NeurIPS proceedings resolver."""

from __future__ import annotations

import contextlib
import html
import re
import threading
import urllib.parse
from html.parser import HTMLParser

NAME = "neurips_search"
MANIFEST = {
    "canonical_hosts": ["proceedings.neurips.cc", "papers.nips.cc"],
}
OPTIONAL_STAGE = True
RECOVER_NON_RECORD = True

_VENUE_MARKERS = (
    "neurips",
    "nips",
    "advances in neural information processing systems",
)
_OFFICIAL_HOST = "proceedings.neurips.cc"
_LANDING_ROUTE = re.compile(
    r"^/(?:paper|paper_files/paper)/(?P<year>\d{4})/hash/"
    # Since 2022 the official routes carry a track suffix (-Conference,
    # -Datasets_and_Benchmarks); the PDF route repeats the landing page's suffix.
    r"(?P<paper_hash>[0-9a-f]{32})-Abstract(?P<track>-Conference|-Datasets_and_Benchmarks)?\.html$",
    re.IGNORECASE,
)
_PDF_ROUTE = re.compile(
    r"^/(?:paper|paper_files/paper)/(?P<year>\d{4})/file/"
    r"(?P<paper_hash>[0-9a-f]{32})-Paper(?P<track>-Conference|-Datasets_and_Benchmarks)?\.pdf$",
    re.IGNORECASE,
)

_INDEX_SESSION_LOCAL = threading.local()


class _IndexFetch:
    def __init__(self):
        self.ready = threading.Event()
        self.status = None
        self.body = None
        self.operation_id = None
        self.error = None
        self.mapped_ref_ids: set[str] = set()


class NeurIPSIndexSession:
    """Reuse successful official annual indexes within one Resolve phase."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cache: dict[str, _IndexFetch] = {}
        self._pending: dict[str, _IndexFetch] = {}
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._cache.clear()

    def _map_ref_once(
        self, entry: _IndexFetch, operation_id: str | None, ref_id: str | None,
    ) -> None:
        from core.resolve import transport_telemetry

        transport_telemetry.append_ref_mapping_once(
            self._lock, entry.mapped_ref_ids, operation_id, ref_id,
        )

    def get(
        self, url: str, *, get_fn, ref_id: str | None,
    ) -> tuple[int, str]:
        ref_id = ref_id if isinstance(ref_id, str) and ref_id else None
        with self._lock:
            closed = self._closed
            if closed:
                cached = None
                flight = None
                leader = False
            else:
                cached = self._cache.get(url)
                if cached is not None:
                    flight = cached
                    leader = False
                else:
                    flight = self._pending.get(url)
                    leader = flight is None
                    if leader:
                        flight = _IndexFetch()
                        self._pending[url] = flight

        if cached is not None:
            self._map_ref_once(cached, cached.operation_id, ref_id)
            return cached.status, cached.body
        if closed:
            return get_fn(url, accept="text/html,application/xhtml+xml")
        if not leader:
            flight.ready.wait()
            self._map_ref_once(flight, flight.operation_id, ref_id)
            if flight.error is not None:
                raise flight.error
            return flight.status, flight.body

        operation_id = None
        try:
            if ref_id:
                from core.resolve import transport_telemetry

                with transport_telemetry.operation(
                    provider="resolve_http",
                    operation="request",
                    mode="scalar",
                    ref_ids=[ref_id],
                ) as operation_id:
                    status, body = get_fn(
                        url, accept="text/html,application/xhtml+xml",
                    )
            else:
                status, body = get_fn(
                    url, accept="text/html,application/xhtml+xml",
                )
            cacheable = (
                status == 200
                and isinstance(body, str)
                and bool(_extract_entries(body))
            )
        except BaseException as exc:
            with self._lock:
                flight.operation_id = operation_id
                flight.error = exc
                if ref_id:
                    flight.mapped_ref_ids.add(ref_id)
                if self._pending.get(url) is flight:
                    del self._pending[url]
                flight.ready.set()
            raise

        with self._lock:
            flight.status, flight.body = status, body
            flight.operation_id = operation_id
            if ref_id:
                flight.mapped_ref_ids.add(ref_id)
            if cacheable and not self._closed:
                self._cache[url] = flight
            if self._pending.get(url) is flight:
                del self._pending[url]
            flight.ready.set()
        return status, body

    def snapshot_cached_catalogs(self) -> list[dict]:
        """Return copies of successful indexes already fetched in this phase."""
        with self._lock:
            cached = sorted(self._cache.items())
            return [
                {
                    "request_url": url,
                    "http_status": entry.status,
                    "body": entry.body,
                    "operation_id": entry.operation_id,
                    "ref_mappings": sorted(entry.mapped_ref_ids),
                }
                for url, entry in cached
                if entry.status == 200
                and isinstance(entry.body, str)
                and bool(_extract_entries(entry.body))
            ]


def new_index_session() -> NeurIPSIndexSession:
    return NeurIPSIndexSession()


@contextlib.contextmanager
def bind_index_session(session):
    previous = getattr(_INDEX_SESSION_LOCAL, "session", None)
    _INDEX_SESSION_LOCAL.session = session
    try:
        yield session
    finally:
        _INDEX_SESSION_LOCAL.session = previous


def _get_index(resolve_mod, ref: dict, url: str) -> tuple[int, str]:
    session = getattr(_INDEX_SESSION_LOCAL, "session", None)
    if session is None:
        return resolve_mod._get(
            url, accept="text/html,application/xhtml+xml",
        )
    return session.get(
        url,
        get_fn=resolve_mod._get,
        ref_id=ref.get("id"),
    )


def _norm(text: str | None) -> str:
    if not text:
        return ""
    cleaned = html.unescape(str(text))
    cleaned = re.sub(r"[\u2010-\u2015]", "-", cleaned)
    cleaned = re.sub(r"(\w)-\s+(\w)", r"\1\2", cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", " ", cleaned.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _year(ref: dict) -> int | None:
    try:
        year = int(ref.get("year") or 0)
    except (TypeError, ValueError):
        return None
    return year or None


def _likely_neurips(ref: dict) -> bool:
    raw = " ".join(
        str(ref.get(key) or "")
        for key in ("title", "raw_entry", "url", "doi")
    ).lower()
    return any(marker in raw for marker in _VENUE_MARKERS)


def _official_route_identity(url: object, *, pdf: bool = False) -> tuple[int, str] | None:
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except (TypeError, ValueError):
        return None
    if (
        parsed.scheme.lower() != "https"
        or parsed.hostname != _OFFICIAL_HOST
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or parsed.query
        or parsed.fragment
        or "?" in url
        or "#" in url
    ):
        return None
    match = (_PDF_ROUTE if pdf else _LANDING_ROUTE).fullmatch(parsed.path)
    if match is None:
        return None
    try:
        year = int(match.group("year"))
    except ValueError:
        return None
    return year, match.group("paper_hash").lower()


class _AnchorHrefParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        if isinstance(href, str) and href.strip():
            self.hrefs.append(href.strip())


def supports(ref: dict) -> bool:
    from core.resolve import service as resolve_mod

    if ref.get("url"):
        route = _official_route_identity(ref.get("url"))
        article_ref = dict(ref)
        article_ref["url"] = None
        return bool(
            route is not None
            and route[0] == _year(ref)
            and not any(str(ref.get(key) or "").strip() for key in ("doi", "pmid", "isbn"))
            and resolve_mod._article_like_resolution_candidate(article_ref)
            and _likely_neurips(ref)
        )
    return (
        not ref.get("url")
        and resolve_mod._article_like_resolution_candidate(ref)
        and _year(ref) is not None
        and _likely_neurips(ref)
    )


def _entry_matches(
    ref: dict, title: str, authors: str, *, record_year: int | None = None,
) -> bool:
    from core.resolve import service as resolve_mod

    cited_title = resolve_mod._article_title_candidate(ref)
    if not cited_title:
        return False
    profile = resolve_mod._metadata_match_profile(
        ref,
        {
            "title": [title],
            "author": ([{"family": _first_author_surname(authors)}]
                       if _first_author_surname(authors) else []),
            "published-print": {"date-parts": [[record_year or _year(ref)]]}
            if (record_year or _year(ref)) else {},
            "container-title": ["Neural Information Processing Systems"],
        },
        title,
    )
    if _norm(title) == _norm(cited_title):
        return True
    # Some parsed bibliography entries append the proceedings container and
    # page range.  This narrow exception retains the entire official title as
    # an exact prefix and requires independent author, year, and venue checks.
    if _exact_title_prefix_with_proceedings_tail(cited_title, title):
        return bool(
            _first_author_matches_citation(ref, authors)
            and profile.get("year_match") is True
            and (profile.get("venue_overlap") or 0.0) >= 0.50
        )
    return False


def _exact_title_prefix_with_proceedings_tail(
    cited_title: str, official_title: str,
) -> bool:
    """Allow only an exact official title followed by a NeurIPS tail."""
    official = _norm(official_title).split()
    cited = _norm(cited_title).split()
    if cited[:len(official)] != official:
        return False
    tail = cited[len(official):]
    proceedings = ["in", "advances", "in", "neural", "information", "processing", "systems"]
    if tail[:len(proceedings)] != proceedings:
        return False
    return all(token == "pages" or token.isdigit() for token in tail[len(proceedings):])


def _first_author_matches_citation(ref: dict, authors: str) -> bool:
    """Compare the official surname with the citation's author segment."""
    surname = _first_author_surname(authors)
    if not surname:
        return False
    raw = str(ref.get("raw_entry") or "")
    title = str(ref.get("title") or "")
    if title:
        match = re.search(re.escape(title), raw, flags=re.IGNORECASE)
        if match:
            raw = raw[:match.start()]
    return surname in _norm(raw).split()


def _first_author_surname(authors: str) -> str | None:
    first_author = str(authors or "").split(",", 1)[0]
    tokens = re.findall(r"[A-Za-z][A-Za-z'’-]*", first_author)
    return _norm(tokens[-1]) if tokens else None


def _parse_index_entries(index_html: str) -> list[dict]:
    pattern = re.compile(
        r'<a[^>]+title="paper title"[^>]+href="([^"]+Abstract(?:-Conference|-Datasets_and_Benchmarks)?\.html)"[^>]*>([^<]+)</a>\s*'
        r'<span[^>]+class="paper-authors"[^>]*>([^<]*)</span>',
        flags=re.IGNORECASE,
    )
    out = []
    for href, title, authors in pattern.findall(index_html):
        clean_href = html.unescape(href).strip()
        clean_title = html.unescape(title).strip()
        clean_authors = html.unescape(authors).strip()
        if not clean_href or not clean_title:
            continue
        out.append({"href": clean_href, "title": clean_title, "authors": clean_authors})
    return out


def _unique_index_entries(entries: list[dict]) -> list[dict]:
    out = []
    seen = set()
    for entry in entries:
        href = entry.get("href")
        if not href or href in seen:
            continue
        seen.add(href)
        out.append(entry)
    return out


def _extract_entries(index_html: str) -> list[dict]:
    return _unique_index_entries(_parse_index_entries(index_html))


def _choose_entry(
    ref: dict, entries: list[dict], *, record_year: int | None = None,
) -> dict | None:
    exact = [
        entry for entry in entries
        if _entry_matches(
            ref, entry.get("title") or "", entry.get("authors") or "",
            record_year=record_year,
        )
    ]
    return exact[0] if exact else None


def _complete_report_byline(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    return re.search(
        r"\bet\s+al\.?|\band\s+others\b|\.\.\.|…|\banonymous\b",
        value,
        re.IGNORECASE,
    ) is None


def _reportable_index_entry(
    *, index_status: int, index_entries: object, index_url: str, entry: dict,
    detail_url: str, cited_year: int,
) -> bool:
    """Qualify exact annual-index evidence for a Source-card advisory only."""
    from core.resolve.providers.pmlr import edition_title_key

    if index_status != 200 or not isinstance(index_entries, list):
        return False
    try:
        index_year = int(index_url.rsplit("/", 1)[-1])
    except (TypeError, ValueError):
        return False
    route = _official_route_identity(detail_url)
    title_key = edition_title_key(entry.get("title"))
    if (
        index_year != cited_year
        or route is None or route[0] != cited_year
        or title_key is None
        or not _complete_report_byline(entry.get("authors"))
    ):
        return False

    paper_hash = route[1]
    matching_entries = []
    for candidate in index_entries:
        candidate_href = str(candidate.get("href") or "").casefold()
        if (
            edition_title_key(candidate.get("title")) == title_key
            or paper_hash in candidate_href
        ):
            matching_entries.append(candidate)
    return (
        len(matching_entries) == 1
        and matching_entries[0] == entry
    )


def _profile(
    ref: dict, title: str, authors: str, *, record_year: int | None = None,
) -> dict:
    from core.resolve import service as resolve_mod

    msg = {
        "title": [title],
        "author": ([{"family": _first_author_surname(authors)}]
                   if _first_author_surname(authors) else []),
        "published-print": {"date-parts": [[record_year or _year(ref)]]}
        if (record_year or _year(ref)) else {},
        "container-title": ["Neural Information Processing Systems"],
    }
    return resolve_mod._metadata_match_profile(ref, msg, title)


def _declared_route_discovery(ref: dict, route: tuple[int, str]) -> dict:
    from core.resolve import service as resolve_mod

    year, paper_hash = route
    title = resolve_mod._article_title_candidate(ref)
    if year != _year(ref) or not title:
        return {
            "status": "unverified", "via": NAME,
            "reason": "declared NeurIPS route does not match the cited year and title",
        }

    index_url = f"https://{_OFFICIAL_HOST}/paper/{year}"
    try:
        status, index_html = _get_index(resolve_mod, ref, index_url)
    except Exception as exc:
        return {
            "status": "unresolved", "via": NAME,
            "reason": f"network: {type(exc).__name__}",
        }
    if status != 200 or not isinstance(index_html, str):
        return {
            "status": "unverified", "via": NAME,
            "reason": "official NeurIPS index unavailable for declared route",
        }

    matching_entries = []
    for entry in _extract_entries(index_html):
        detail_url = urllib.parse.urljoin(index_url, entry["href"])
        if _official_route_identity(detail_url) == route:
            matching_entries.append((entry, detail_url))
    if len(matching_entries) != 1:
        return {
            "status": "unverified", "via": NAME,
            "reason": "no unique official NeurIPS index entry matches the declared paper route",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
        }

    entry, detail_url = matching_entries[0]
    profile = _profile(
        ref, entry["title"], entry.get("authors") or "", record_year=year,
    )
    if (
        not _entry_matches(
            ref, entry["title"], entry.get("authors") or "", record_year=year,
        )
        or profile.get("author_match") is not True
        or profile.get("year_match") is not True
    ):
        return {
            "status": "unverified", "via": NAME,
            "reason": "official NeurIPS record does not match the cited title, first author, and year",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": profile,
        }

    try:
        status, landing_html = resolve_mod._get(
            detail_url,
            accept="text/html,application/xhtml+xml",
        )
    except Exception as exc:
        return {
            "status": "unresolved", "via": NAME,
            "reason": f"network: {type(exc).__name__}",
        }
    if status != 200 or not isinstance(landing_html, str):
        return {
            "status": "unverified", "via": NAME,
            "reason": "official NeurIPS landing page unavailable for declared route",
        }

    parser = _AnchorHrefParser()
    parser.feed(landing_html)
    pdf_urls = {
        urllib.parse.urljoin(detail_url, href)
        for href in parser.hrefs
        if _official_route_identity(
            urllib.parse.urljoin(detail_url, href), pdf=True,
        ) == route
    }
    if len(pdf_urls) != 1:
        return {
            "status": "unverified", "via": NAME,
            "reason": "official NeurIPS landing page does not anchor the exact declared paper PDF",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": profile,
        }

    pdf_url = next(iter(pdf_urls))
    first_author = _first_author_surname(entry.get("authors") or "")
    identity_context = {
        "provider": NAME,
        "official": True,
        "official_document_relation": "official_landing_page_links_exact_document",
        "canonical_host": True,
        "landing_page_url": detail_url,
        "canonical_url": pdf_url,
        "title": entry["title"],
        "expected_document_title": entry["title"],
        "first_author": first_author.title() if first_author else None,
        "year": year,
    }
    return {
        "status": "resolved",
        "via": NAME,
        "matched_title": entry["title"],
        "matched_authors": [entry.get("authors") or ""],
        "reason": "declared official NeurIPS route matched the official index and PDF anchor",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "metadata_match": profile,
        "retracted": False,
        "fulltext_exists": True,
        "oa_status": "open",
        "work_type": "conference paper",
        "fulltext_links": [
            {"url": pdf_url, "content_type": "pdf", "identity_context": identity_context},
            {"url": detail_url, "content_type": "html"},
        ],
    }


def _paper_url(detail_url: str) -> str:
    return re.sub(
        r"-Abstract((?:-Conference|-Datasets_and_Benchmarks)?)\.html$", r"-Paper\1.pdf",
        detail_url.replace("/hash/", "/file/"),
    )


def discover(ref: dict) -> dict | None:
    from core.resolve import service as resolve_mod

    if ref.get("url"):
        route = _official_route_identity(ref.get("url"))
        if route is None:
            return None
        return _declared_route_discovery(ref, route)

    year = _year(ref)
    title = resolve_mod._article_title_candidate(ref)
    if year is None or not title:
        return {
            "status": "unverified",
            "via": NAME,
            "reason": "missing year or usable title for NeurIPS search",
        }

    # Older NIPS volumes are occasionally cited with their publication year,
    # while the official index is filed under the preceding conference year.
    # Identity remains strict: adjacent indices can only win on title/author.
    entry = None
    index_url = None
    index_status = None
    index_entries = None
    network_errors = []
    for candidate_year in (year, year - 1, year + 1):
        candidate_url = f"https://proceedings.neurips.cc/paper/{candidate_year}"
        try:
            status, body = _get_index(resolve_mod, ref, candidate_url)
        except Exception as exc:
            network_errors.append(type(exc).__name__)
            continue
        raw_entries = _parse_index_entries(body)
        entries = _unique_index_entries(raw_entries)
        candidate = _choose_entry(
            ref, entries, record_year=candidate_year,
        )
        if candidate is not None:
            entry = candidate
            index_url = candidate_url
            index_status = status
            index_entries = raw_entries
            break
    if entry is None:
        if len(network_errors) == 3:
            return {
                "status": "unresolved",
                "via": NAME,
                "reason": f"network: {network_errors[-1]}",
            }
        return {
            "status": "unverified",
            "via": NAME,
            "reason": "no official NeurIPS proceedings match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
        }

    detail_url = urllib.parse.urljoin(index_url or "", entry["href"])
    pdf_url = _paper_url(detail_url)
    profile = _profile(
        ref, entry["title"], entry.get("authors") or "",
        record_year=int(index_url.rsplit("/", 1)[-1]) if index_url else None,
    )
    result = {
        "status": "resolved",
        "via": NAME,
        "matched_title": entry["title"],
        "matched_authors": [entry.get("authors") or ""],
        "reason": "NeurIPS proceedings title search match",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "metadata_match": profile,
        "retracted": False,
        "fulltext_exists": True,
        "oa_status": "open",
        "work_type": "conference paper",
    }
    html_link = {"url": detail_url, "content_type": "html"}
    if _reportable_index_entry(
        index_status=index_status,
        index_entries=index_entries,
        index_url=index_url or "",
        entry=entry,
        detail_url=detail_url,
        cited_year=year,
    ):
        html_context = resolve_mod._candidate_identity_context(result, NAME, html_link)
        html_context["official_document_relation"] = "official_proceedings_index_entry"
        html_context["canonical_url"] = detail_url
        html_link["identity_context"] = html_context
    result["fulltext_links"] = [
        {"url": pdf_url, "content_type": "pdf", "identity_context": {
            "provider": NAME,
            "official": True,
            "official_document_relation": "official_landing_page_links_exact_document",
            "canonical_host": True,
            "landing_page_url": detail_url,
            "canonical_url": pdf_url,
            "title": entry["title"],
            "expected_document_title": entry["title"],
            "first_author": (entry.get("authors") or "").split(",", 1)[0],
            "year": year,
        }},
        html_link,
    ]
    return result
