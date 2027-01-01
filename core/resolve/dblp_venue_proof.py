# core/resolve/dblp_venue_proof.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""DBLP venue proof for the bibliographic-integrity ``venue`` field.

For a citation that designates a catalogued DBLP edition, DBLP either lists the
cited work in that edition (confirmed), lists the same work (equal title and
compatible authors) somewhere else (other edition, other venue, sibling track,
CoRR only), or lists nothing.  Every doubt abstains by returning ``None``.
Network failures propagate: the caller owns the fail-closed handling.
"""

from __future__ import annotations

import re
from typing import Any

from core.resolve import dblp_sparql
from core.resolve.biblio_authors_status import _authors_status
from core.resolve.biblio_values import _replace_integrity_field
from core.resolve.dblp_edition import (
    cited_surnames, cited_venue_scope, cited_venue_text, cited_year, edition_is_closed,
    full_author_list_matches, lists_all_cited_authors, search_words, shares_cited_authors, squashed, title_is_substantive,
    title_matches, title_read_reliably, titles_near,
)
from core.resolve.providers._issue_common import text_key
from core.resolve.sources_arxiv import _arxiv_citation_identifier_scope
from core.shared.dblp_venue_contract import DBLP_EDITIONS, DBLP_VENUES

REPLACEABLE_VENUE_REASONS = frozenset({
    "venue_alias_unverified", "venue_alias_unattested", "venue_variant_receipt_stale",
    "venue_registered_series_differs",
    # The series is right, but only DBLP can tell the cited edition is not.
    "venue_registered_series_match",
})
_PROVIDER = "dblp"
_REC = "https://dblp.org/rec/"
_DB = "https://dblp.org/db/"
_CORR = _DB + "journals/corr/"
_JOURNALS = _DB + "journals/"
_CONFERENCES = _DB + "conf/"
_CONFIRMED = "venue_dblp_confirmed"
_OTHER_EDITION = "venue_dblp_other_edition"
_OTHER_VENUE = "venue_dblp_other_venue"
_SIBLING = "venue_dblp_sibling_track"
_CORR_ONLY = "venue_dblp_corr_only"
_ABSENT = "venue_dblp_absent_from_complete_index"
_SERIES_DIFFERS = "venue_registered_series_differs"
_TOC_OWNER = {page: key for key, ed in DBLP_EDITIONS.items() for page in ed.toc_pages}


def _record_key(record_id: str) -> str:
    return record_id[len(_REC):] if record_id.startswith(_REC) else record_id


def _name_key(name: str) -> str:
    parts = text_key(name).split()
    if len(parts) > 1 and parts[-1].isdigit() and len(parts[-1]) == 4:
        parts = parts[:-1]
    return " ".join(parts)


def _field(cited: str, observed: str | None, status: str, reason: str,
           record_id: str | None) -> dict[str, Any]:
    return {
        "cited": cited, "observed": observed, "status": status, "reason": reason,
        "provenance": {
            "provider": _PROVIDER,
            "record_scheme": "dblp_key" if record_id else None,
            "record_value": _record_key(record_id) if record_id else None,
            "metadata_field": "booktitle",
        },
    }


def _toc_class(toc: str, edition, work) -> tuple[str, str | None]:
    """Classify one TOC page a matching record is listed on, with a display label."""
    if toc in edition.toc_pages:
        return "main", None
    owner = _TOC_OWNER.get(toc)
    if owner is not None:
        other = DBLP_EDITIONS[owner]
        label = f"{DBLP_VENUES[other.venue].name} {other.year}"
        return ("other_edition" if other.venue == edition.venue else "other_venue"), label
    if toc.startswith(_CORR):
        return "corr", "CoRR"
    if toc.startswith(_JOURNALS):
        return "other", None
    stream = DBLP_VENUES[edition.venue].stream
    if stream in work.streams and work.year == edition.year and toc.startswith(_DB):
        return "sibling", "dblp:" + toc[len(_DB):]
    # Conference TOCs outside the contract: an earlier or later year of the cited
    # venue, or another conference.  Journals (often an extended version of a
    # conference paper) and every other TOC keep abstaining.
    if toc.startswith(_CONFERENCES) and work.year is not None:
        if stream in work.streams:
            if work.year != edition.year:
                return "other_edition", "dblp:" + toc[len(_DB):]
        elif work.streams:
            return "other_venue", "dblp:" + toc[len(_DB):]
    return "other", None


def _classify_records(records, edition) -> tuple[str, str | None, str] | None:
    """Return (class, label, record id) for the matching records, or None on doubt."""
    seen: dict[tuple[str, str | None], str] = {}
    for work in records:
        if not work.tocs:
            return None
        for toc in work.tocs:
            key = _toc_class(toc, edition, work)
            if key not in seen or work.record_id < seen[key]:
                seen[key] = work.record_id
    mains = [record for (kind, _), record in seen.items() if kind == "main"]
    if mains:
        return "main", None, min(mains)
    if any(kind == "other" for kind, _ in seen):
        return None
    if len({kind for kind, _ in seen}) > 1:
        seen = {k: v for k, v in seen.items() if k[0] != "corr"}
    if len(seen) != 1:
        return None
    (kind, label), record = next(iter(seen.items()))
    return kind, label, record


def _disjoint_homonyms(records) -> bool:
    sets = [{_name_key(a) for a in w.authors} for w in records]
    return any(not (a & b) for i, a in enumerate(sets) for b in sets[i + 1:])


def dblp_venue_field(reference: dict, resolution: dict) -> dict[str, Any] | None:
    """Return a venue DTO field proven by DBLP, or None to abstain."""
    if not isinstance(reference, dict):
        return None
    venue_text, year, title = cited_venue_text(reference), cited_year(reference), reference.get("title")
    if not venue_text or year is None or not isinstance(title, str) or not title_is_substantive(title):
        return None
    found = cited_venue_scope(venue_text, year)
    surnames = cited_surnames(reference)
    if found is None or len(set(surnames)) < 2:
        return None
    edition, venue_scope = found
    venue = DBLP_VENUES[edition.venue]
    _, _, ordered = dblp_sparql.edition_works(venue.stream, edition.year, edition.toc_pages)
    if not ordered:
        raise ValueError("DBLP edition table of contents is empty")
    closed = edition_is_closed(edition, ordered)
    label = f"{venue.name} {year}"
    matches = title_matches(title, ordered)
    if len(matches) == 1 and shares_cited_authors(surnames, ordered[matches[0]].authors):
        return _field(venue_text, label, "match", _CONFIRMED, ordered[matches[0]].record_id)
    flat = squashed(title)
    if any(squashed(v) == flat for v in edition.publisher_variant_titles):
        return None
    words = search_words(title)
    if not words:
        return None
    search = dblp_sparql.title_records_search(words)
    if len(search.rows) >= dblp_sparql.TEXT_SEARCH_LIMIT:
        return None
    records = [
        w for w in dblp_sparql.group_works(search.rows)
        if squashed(w.title) == flat and shares_cited_authors(surnames, w.authors)
    ]
    strict = venue_scope == "formal_volume" and closed
    # A near title on the main TOC, or a main-TOC paper by the cited authors, may be
    # the cited work under its camera-ready title: no claim beyond "confirmed".
    near_title = (
        bool(matches) or any(titles_near(title, m.title) for m in ordered)
        or any(titles_near(title, v) for v in edition.publisher_variant_titles)
    )
    author_pair = any(shares_cited_authors(surnames, m.authors) for m in ordered)
    if not records:
        if not strict or near_title or author_pair or not title_read_reliably(reference):
            return None
        return _field(venue_text, None, "unverified", _ABSENT, None)
    if _disjoint_homonyms(records):
        return None
    proof = _classify_records(records, edition)
    if proof is None:
        return None
    kind, where, record = proof
    if kind == "main":
        return _field(venue_text, label, "match", _CONFIRMED, record)
    # Outside strict scope the result stays "unverified": there a co-author pair alone
    # (common surnames) is not doubt, only a paper listing every cited author is.
    if near_title or (author_pair if strict else any(
            lists_all_cited_authors(surnames, m.authors) for m in ordered)):
        return None
    status = ("version_difference" if kind == "sibling" else "mismatch") if strict else "unverified"
    reason = {
        "other_edition": _OTHER_EDITION, "other_venue": _OTHER_VENUE,
        "sibling": _SIBLING, "corr": _CORR_ONLY,
    }[kind]
    return _field(venue_text, where, status, reason, record)


def main_toc_confirmed_authors(reference: dict, field: object) -> tuple[str, ...] | None:
    """Ordered DBLP authors of the record behind a confirmed venue field, only
    when that record is the unique exact-title main-TOC match (never the search
    path).  Re-reads the memoized edition query the proof just ran."""
    provenance = field.get("provenance") if isinstance(field, dict) else None
    if (not isinstance(reference, dict) or not isinstance(provenance, dict)
            or (field.get("status"), field.get("reason")) != ("match", _CONFIRMED)
            or provenance.get("provider") != _PROVIDER or provenance.get("record_scheme") != "dblp_key"
            or not provenance.get("record_value")):
        return None
    venue_text, year, title = cited_venue_text(reference), cited_year(reference), reference.get("title")
    if not venue_text or year is None or not isinstance(title, str) or not title_is_substantive(title):
        return None
    found = cited_venue_scope(venue_text, year)
    if found is None:
        return None
    edition = found[0]
    _, _, ordered = dblp_sparql.edition_works(DBLP_VENUES[edition.venue].stream, edition.year, edition.toc_pages)
    matches = title_matches(title, ordered)
    if len(matches) != 1:
        return None
    work = ordered[matches[0]]
    if (_record_key(work.record_id) != provenance["record_value"]
            or not shares_cited_authors(cited_surnames(reference), work.authors)):
        return None
    return work.authors


def dblp_settled_authors(
    reference: dict, venue: dict, authors: tuple[str, ...] | None, integrity: dict,
) -> dict:
    """Withdraw an author difference when DBLP lists exactly the cited authors.

    ``authors`` is the byline of the unique main-TOC record behind ``venue``, so
    the cited edition itself prints the cited list and the other archive's
    record is the one that differs. Surnames and initials are not enough here:
    a fabricated byline can keep them, so the names it spells must agree too. A
    citation that gives a DOI or an arXiv number points to that exact record,
    and its difference stays.
    """
    current = (integrity.get("fields") or {}).get("authors")
    if (authors is None or not isinstance(current, dict)
            or (current.get("status") != "mismatch"
                and current.get("reason") != "authors_order_unconfirmed")
            or reference.get("doi") or any(_arxiv_citation_identifier_scope(reference))
            or not full_author_list_matches(reference, authors)):
        return integrity
    # DBLP numbers its homonyms: "Scott Gray 0001".
    names = [re.sub(r"\s+\d{4}$", "", name) for name in authors]
    if _authors_status(reference["authors"], names, allow_omitted_middle_initial=False)[0] != "match":
        return integrity
    field = _field("; ".join(reference["authors"]), "; ".join(names), "match",
                   "authors_dblp_full_list_match", _REC + venue["provenance"]["record_value"])
    field["provenance"]["metadata_field"] = "author"
    return _replace_integrity_field(integrity, "authors", field)


def dblp_corroborated_fields(
    reference: dict, venue: dict, authors: tuple[str, ...], integrity: dict,
) -> dict:
    """Record, on the integrity DTO, the author list and year that the unique
    main-TOC record behind ``venue`` has just corroborated.  Only fields still
    unverified (or absent) are replaced; a settled comparison is kept."""
    record = venue["provenance"]["record_value"]
    proven = {
        "authors": ("; ".join(reference["authors"]), "; ".join(authors),
                    "authors_dblp_full_list_match", "author"),
        "year": (str(cited_year(reference)), str(cited_year(reference)),
                 "year_dblp_edition_match", "year"),
    }
    for name, (cited, observed, reason, metadata_field) in proven.items():
        current = (integrity.get("fields") or {}).get(name)
        if isinstance(current, dict) and current.get("status") != "unverified":
            continue
        field = _field(cited, observed, "match", reason, _REC + record)
        field["provenance"]["metadata_field"] = metadata_field
        integrity = _replace_integrity_field(integrity, name, field)
    return integrity


def apply_dblp_venue_proof(reference: dict, resolution: dict, integrity: Any) -> Any:
    """Replace the venue field only where the ordinary result is not a settled comparison."""
    fields = integrity.get("fields") if isinstance(integrity, dict) else None
    venue = fields.get("venue") if isinstance(fields, dict) else None
    if not isinstance(venue, dict) or not isinstance(reference, dict) or not isinstance(resolution, dict):
        return integrity
    matched = resolution.get("matched_title")
    title = reference.get("title")
    eligible = venue.get("reason") in REPLACEABLE_VENUE_REASONS or (
        (venue.get("status") == "not_assessed"
         or venue.get("reason") == "selected_metadata_field_missing")
        and resolution.get("status") == "resolved"
        and isinstance(title, str) and isinstance(matched, str)
        and bool(text_key(title)) and text_key(title) == text_key(matched)
    )
    if not eligible:
        return integrity
    proven = dblp_venue_field(reference, resolution)
    if proven is None or (
        # A registered series difference yields only to a settled DBLP result.
        venue.get("reason") == _SERIES_DIFFERS and proven.get("status") == "unverified"
    ):
        return integrity
    return _replace_integrity_field(integrity, "venue", proven)
