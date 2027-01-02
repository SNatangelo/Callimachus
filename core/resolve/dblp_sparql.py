# core/resolve/dblp_sparql.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Thin, fail-closed access to the official DBLP SPARQL endpoint.

Every query is built from contract IRIs and ``[a-z0-9]`` words only.  A
response is accepted only when it is HTTP 2xx, valid JSON and shaped as
SPARQL results; anything else raises so the issue-attestation registry
records incomplete evidence instead of a negative.  ``body_sha256`` is the
SHA-256 of the UTF-8 encoding of the response text returned by the audited
resolver transport (which decodes the wire bytes before returning them).
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import re
import threading
from urllib.parse import urlencode

ENDPOINT = "https://sparql.dblp.org/sparql"
TEXT_SEARCH_LIMIT = 200
_ACCEPT = "application/sparql-results+json"
_PREFIX = "PREFIX dblp: <https://dblp.org/rdf/schema#>\n"
_GYEAR = "http://www.w3.org/2001/XMLSchema#gYear"
_IRI = re.compile(r"https://dblp\.org/[A-Za-z0-9/_.\-]+")
_WORD = re.compile(r"[a-z0-9]+")
_SIGNATURE = (
    "OPTIONAL { ?p dblp:hasSignature ?s . "
    "?s dblp:signatureOrdinal ?ord ; dblp:signatureDblpName ?name }"
)
# The proceedings volume record itself is listed on its own TOC page; it is the
# container, not a member, so every member query excludes it.
_NOT_EDITORSHIP = "FILTER NOT EXISTS { ?p a dblp:Editorship } "
# Most recently used responses, bounded so a long GUI session does not keep every
# per-reference text search; an evicted edition is simply downloaded again.
_MEMO_LIMIT = 256
_MEMO: OrderedDict[str, "SparqlResult"] = OrderedDict()
# One lock per URL in flight: concurrent resolve threads asking for the same
# edition wait for the first download instead of each fetching it again.
_URL_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()


@dataclass(frozen=True)
class SparqlResult:
    url: str
    body_sha256: str
    rows: tuple[dict[str, str], ...]


@dataclass(frozen=True)
class DblpWork:
    """One DBLP record with its ordered author names (empty if not queried)."""

    record_id: str
    title: str
    authors: tuple[str, ...]
    doc_url: str | None
    tocs: tuple[str, ...]
    year: int | None
    streams: tuple[str, ...] = ()


def reset_memo() -> None:
    with _GUARD:
        _MEMO.clear()


def _iri(value: str) -> str:
    if not isinstance(value, str) or _IRI.fullmatch(value) is None:
        raise ValueError("DBLP SPARQL IRI is not a canonical dblp.org IRI")
    return f"<{value}>"


def stream_year_titles_query(stream: str, year: int) -> str:
    if type(year) is not int or not 1900 <= year <= 2100:
        raise ValueError("DBLP SPARQL year is invalid")
    return (
        f'{_PREFIX}SELECT ?p ?t ?toc ?ord ?name ?doc WHERE {{ '
        f'?p dblp:publishedInStream {_iri(stream)} ; '
        f'dblp:yearOfEvent "{year}"^^<{_GYEAR}> ; '
        f"dblp:listedOnTocPage ?toc ; dblp:title ?t . "
        f"OPTIONAL {{ ?p dblp:primaryDocumentPage ?doc }} {_SIGNATURE} {_NOT_EDITORSHIP}}}"
    )


def stream_titles_query(stream: str) -> str:
    return (
        f"{_PREFIX}SELECT ?p ?t ?year WHERE {{ "
        f"?p dblp:publishedInStream {_iri(stream)} ; "
        f"dblp:yearOfEvent ?year ; dblp:title ?t . {_NOT_EDITORSHIP}}}"
    )


def title_text_search_query(words: list[str]) -> str:
    if not words or any(not isinstance(w, str) or _WORD.fullmatch(w) is None for w in words):
        raise ValueError("DBLP text-search words must be non-empty [a-z0-9] tokens")
    return (
        f"{_PREFIX}PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>\n"
        "SELECT ?p ?t ?toc WHERE { ?p dblp:title ?t . "
        "?text ql:contains-entity ?t . "
        f'?text ql:contains-word "{" ".join(words)}" . '
        f"OPTIONAL {{ ?p dblp:listedOnTocPage ?toc }} }} LIMIT {TEXT_SEARCH_LIMIT}"
    )


def title_records_query(words: list[str]) -> str:
    """Records whose title contains all words, with TOC page, stream, event year and authors."""
    if not words or any(not isinstance(w, str) or _WORD.fullmatch(w) is None for w in words):
        raise ValueError("DBLP text-search words must be non-empty [a-z0-9] tokens")
    return (
        f"{_PREFIX}PREFIX ql: <http://qlever.cs.uni-freiburg.de/builtin-functions/>\n"
        "SELECT ?p ?t ?toc ?stream ?year ?ord ?name WHERE { ?p dblp:title ?t . "
        "?text ql:contains-entity ?t . "
        f'?text ql:contains-word "{" ".join(words)}" . '
        "OPTIONAL { ?p dblp:listedOnTocPage ?toc } "
        "OPTIONAL { ?p dblp:publishedInStream ?stream } "
        "OPTIONAL { ?p dblp:yearOfEvent ?year } "
        f"{_SIGNATURE} {_NOT_EDITORSHIP}}} LIMIT {TEXT_SEARCH_LIMIT}"
    )


def _rows(document: object, *, limited: bool) -> tuple[dict[str, str], ...]:
    if not isinstance(document, dict):
        raise ValueError("DBLP SPARQL response is not a JSON object")
    head, results = document.get("head"), document.get("results")
    variables = head.get("vars") if isinstance(head, dict) else None
    bindings = results.get("bindings") if isinstance(results, dict) else None
    if (not isinstance(variables, list) or not all(isinstance(v, str) for v in variables)
            or not isinstance(bindings, list)):
        raise ValueError("DBLP SPARQL response lacks head.vars or results.bindings")
    rows = []
    for binding in bindings:
        if not isinstance(binding, dict):
            raise ValueError("DBLP SPARQL binding is not an object")
        row = {}
        for name, cell in binding.items():
            if name not in variables or not isinstance(cell, dict) or not isinstance(cell.get("value"), str):
                raise ValueError("DBLP SPARQL binding cell is malformed")
            row[name] = cell["value"]
        rows.append(row)
    meta = document.get("meta")
    total = meta.get("result-size-total") if isinstance(meta, dict) else None
    if not limited and type(total) is int and total != len(rows):
        raise ValueError("DBLP SPARQL response is truncated")
    return tuple(rows)


def run_query(query: str, *, limited: bool = False) -> SparqlResult:
    url = f"{ENDPOINT}?{urlencode({'query': query})}"
    with _GUARD:
        lock = _URL_LOCKS.setdefault(url, threading.Lock())
    try:
        with lock:
            return _fetch_once(url, limited=limited)
    finally:
        with _GUARD:
            if _URL_LOCKS.get(url) is lock:
                del _URL_LOCKS[url]


def _fetch_once(url: str, *, limited: bool) -> SparqlResult:
    from core.resolve import service as resolve_mod

    with _GUARD:
        cached = _MEMO.get(url)
        if cached is not None:
            _MEMO.move_to_end(url)
            return cached
    status, body = resolve_mod._get(url, accept=_ACCEPT)
    if type(status) is not int or not 200 <= status < 300:
        raise RuntimeError(f"DBLP SPARQL returned HTTP {status}")
    if not isinstance(body, str):
        raise ValueError("DBLP SPARQL response body is not text")
    result = SparqlResult(
        url=url,
        body_sha256=hashlib.sha256(body.encode("utf-8")).hexdigest(),
        rows=_rows(json.loads(body), limited=limited),
    )
    with _GUARD:
        _MEMO[url] = result
        while len(_MEMO) > _MEMO_LIMIT:
            _MEMO.popitem(last=False)
    return result


def stream_year_titles(stream: str, year: int) -> SparqlResult:
    return run_query(stream_year_titles_query(stream, year))


def edition_works(stream: str, year: int, toc_pages: tuple[str, ...]):
    """One query per venue-year: every track, with the main-TOC members split out.

    Returns ``(result, all_works, main_works)``; both lists are sorted by record
    IRI.  The main TOC is the subset listed on one of the contract's TOC pages.
    """
    result = stream_year_titles(stream, year)
    works = group_works(result.rows)
    pages = set(toc_pages)
    return result, works, [w for w in works if pages & set(w.tocs)]


def stream_titles(stream: str) -> SparqlResult:
    return run_query(stream_titles_query(stream))


def title_text_search(words: list[str]) -> SparqlResult:
    return run_query(title_text_search_query(words), limited=True)


def title_records_search(words: list[str]) -> SparqlResult:
    return run_query(title_records_query(words), limited=True)


def group_works(rows: tuple[dict[str, str], ...]) -> list[DblpWork]:
    """Group flat rows by record, ordering authors by signature ordinal.

    The result is sorted by record IRI so that member order is deterministic
    regardless of the order in which the endpoint streams rows.
    """
    grouped: dict[str, dict] = {}
    for row in rows:
        record, title = row.get("p"), row.get("t")
        if not record or not title:
            raise ValueError("DBLP SPARQL row lacks a record or title")
        entry = grouped.setdefault(record, {
            "titles": set(), "authors": set(), "docs": set(), "tocs": set(), "years": set(),
            "streams": set(),
        })
        entry["titles"].add(title)
        if row.get("doc"):
            entry["docs"].add(row["doc"])
        if row.get("toc"):
            entry["tocs"].add(row["toc"])
        if row.get("stream"):
            entry["streams"].add(row["stream"])
        if row.get("year"):
            entry["years"].add(row["year"])
        if row.get("name"):
            try:
                ordinal = int(row["ord"])
            except (KeyError, ValueError) as exc:
                raise ValueError("DBLP SPARQL signature ordinal is invalid") from exc
            entry["authors"].add((ordinal, row["name"]))
    works = []
    for record in sorted(grouped):
        entry = grouped[record]
        years = {int(y) for y in entry["years"] if y.isdigit()}
        works.append(DblpWork(
            record_id=record,
            title=min(entry["titles"]),
            authors=tuple(name for _, name in sorted(entry["authors"])),
            doc_url=min(entry["docs"]) if entry["docs"] else None,
            tocs=tuple(sorted(entry["tocs"])),
            year=min(years) if years else None,
            streams=tuple(sorted(entry["streams"])),
        ))
    return works
