#!/usr/bin/env python3
# core/resolve/providers/tmlr.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Transactions on Machine Learning Research: confirm a cited OpenReview forum.

TMLR publishes on OpenReview.  A reference that cites its exact forum (or PDF)
URL and a parse-attested TMLR venue is confirmed by one OpenReview search for
the cited title; only the note whose id is the cited forum id is considered
(the by-id read endpoint answers with an anti-bot challenge).
Only an active, public, accepted TMLR root note whose exact title, complete
ordered byline and year equal the parse-attested citation resolves; anything
else abstains.  The via is distinct from ``openreview_search``, whose
consumers carry ICLR-specific semantics.
"""

from __future__ import annotations

import datetime
import json
import re
import urllib.parse

from core.resolve.evidence.proceedings_venue import _author_lists_compatible
from core.resolve.providers.jmlr import (
    _attested_author_byline,
    _first_author_matches_attested_byline,
    _parse_attested_booktitle,
    _parse_attested_title_year,
    _short_venue_key,
    _validated_parse_fields,
)
from core.resolve.providers.openreview import _bibtex_year, _field_value, _source_year

NAME = "tmlr_search"
RESOLVE_NAME = NAME
OPTIONAL_STAGE = True
RECOVER_NON_RECORD = True
MANIFEST = {"origin": "tmlr"}

_TMLR_STRUCTURED_VENUES = {
    "tmlr",
    "trans mach learn res",
    "transactions on machine learning research",
}
_CITED_HOSTS = {"openreview.net", "www.openreview.net"}
_NOTE_ID = re.compile(r"[A-Za-z0-9_-]+")
_HARD_IDENTIFIERS = ("doi", "pmid", "pmcid", "isbn", "arxiv_id")
# Observed on accepted TMLR roots (tests/fixtures/openreview_tmlr_note_*.json).
_ACCEPTED_VENUEID = "TMLR"
_ACCEPTED_VENUE = "accepted by tmlr"
_REQUIRED_INVITATIONS = ("TMLR/-/Submission", "TMLR/-/Accepted")
_AUTHOR_SIGNATURE = re.compile(r"TMLR/Paper\d+/Authors")
_INCOMPLETE_AUTHOR = re.compile(
    r"\bet\s+al\.?|\band\s+others\b|\.\.\.|…|\banonymous\b", re.IGNORECASE,
)


def _cited_note_id(ref: dict) -> str | None:
    """Return the note id only for an exact cited OpenReview forum/PDF URL."""
    url = ref.get("url")
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
        query = urllib.parse.parse_qs(
            parsed.query, keep_blank_values=True, strict_parsing=True,
        )
    except (TypeError, ValueError):
        return None
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or parsed.hostname not in _CITED_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or parsed.fragment
        or parsed.path not in {"/forum", "/pdf"}
        or any(char in url for char in "#;")
        or set(query) != {"id"}
        or len(query["id"]) != 1
        or _NOTE_ID.fullmatch(query["id"][0]) is None
    ):
        return None
    return query["id"][0]


def _has_other_hard_identifier(ref: dict) -> bool:
    if any(str(ref.get(field) or "").strip() for field in _HARD_IDENTIFIERS):
        return True
    identifiers = ref.get("identifiers")
    if not isinstance(identifiers, dict):
        return False
    if str(identifiers.get("url") or "").strip() not in {"", ref.get("url")}:
        return True
    return any(str(identifiers.get(field) or "").strip() for field in _HARD_IDENTIFIERS)


def _cited_tmlr_venue(ref: dict, fields: dict) -> bool:
    """Only a parse-attested booktitle names TMLR; never the URL or raw text."""
    booktitle = _parse_attested_booktitle(ref, fields)
    if not booktitle or _short_venue_key(booktitle) not in _TMLR_STRUCTURED_VENUES:
        return False
    return all(
        _short_venue_key(str(ref.get(field))) in _TMLR_STRUCTURED_VENUES
        for field in ("venue", "journal")
        if str(ref.get(field) or "").strip()
    )


def supports(ref: dict) -> bool:
    if _cited_note_id(ref) is None or _has_other_hard_identifier(ref):
        return False
    year = ref.get("year")
    if type(year) is not int or not 1900 <= year <= 2100:
        return False
    record = ref.get("bibliographic_parse")
    fields = _validated_parse_fields(ref)
    if not isinstance(record, dict) or record.get("conflicts") != [] or fields is None:
        return False
    byline = _attested_author_byline(ref, fields)
    return bool(
        _cited_tmlr_venue(ref, fields)
        and _parse_attested_title_year(ref, fields) == (ref.get("title"), year)
        and byline
        and _first_author_matches_attested_byline(ref, byline)
    )


def _unverified(reason: str) -> dict:
    return {"status": "unverified", "via": NAME, "reason": reason}


def _accepted_root_reason(note: dict, note_id: str) -> str | None:
    """Return why ``note`` is not the active public accepted TMLR root."""
    if note.get("id") != note_id or note.get("forum") != note_id:
        return "OpenReview note is not the cited forum root"
    if note.get("replyto") not in (None, ""):
        return "OpenReview note is a reply, not a submission root"
    pdate, ddate = note.get("pdate"), note.get("ddate")
    if type(pdate) is not int or pdate <= 0:
        return "OpenReview note has no publication date"
    if ddate is not None and (type(ddate) is not int or ddate != 0):
        return "OpenReview note is deleted"
    readers, signatures = note.get("readers"), note.get("signatures")
    if not isinstance(readers, list) or "everyone" not in readers:
        return "OpenReview note is not public"
    if not isinstance(signatures, list) or not signatures or not all(
        isinstance(item, str) and _AUTHOR_SIGNATURE.fullmatch(item) for item in signatures
    ):
        return "OpenReview note is not signed by a TMLR paper author group"
    invitations = note.get("invitations")
    if not isinstance(invitations, list) or not all(
        invitation in invitations for invitation in _REQUIRED_INVITATIONS
    ):
        return "OpenReview note lacks TMLR submission and acceptance invitations"
    content = note.get("content") if isinstance(note.get("content"), dict) else {}
    venue = _field_value(content.get("venue"))
    if _field_value(content.get("venueid")) != _ACCEPTED_VENUEID:
        return "OpenReview note venueid is not accepted TMLR"
    if not isinstance(venue, str) or " ".join(venue.casefold().split()) != _ACCEPTED_VENUE:
        return "OpenReview note venue is not accepted TMLR"
    return None


def _note_source_year(note: dict, content: dict) -> int | None:
    """TMLR roots carry no content.year: use pdate; every declared year must agree.

    A declared year (content.year or the _bibtex year) that is present but
    unparseable, or differs from the pdate year, abstains; pdate alone is used
    only when no year is declared.
    """
    try:
        published = datetime.datetime.fromtimestamp(
            note["pdate"] / 1000, tz=datetime.timezone.utc,
        ).year
    except (OverflowError, OSError, ValueError):
        return None
    for present, declared in (
        _source_year(content.get("year")),
        _bibtex_year(_field_value(content.get("_bibtex"))),
    ):
        if present and declared != published:
            return None
    return published


def _complete_byline(authors: object) -> list[str] | None:
    if (
        not isinstance(authors, list)
        or not authors
        or any(not isinstance(author, str) or not author.strip() for author in authors)
        or any(_INCOMPLETE_AUTHOR.search(author) for author in authors)
        or len({" ".join(author.casefold().split()) for author in authors}) != len(authors)
    ):
        return None
    return authors


def _note_links(note_id: str, title: str, authors: list[str], year: int) -> list[dict]:
    links = []
    for path, content_type in (("/pdf", "application/pdf"), ("/forum", "html")):
        links.append({
            "url": f"https://openreview.net{path}?id={note_id}",
            "content_type": content_type,
            "content_version": "published",
            "identity_context": {
                "provider": NAME,
                "canonical_host": True,
                "identifiers": {"openreview_id": note_id},
                "title": title,
                "authors": list(authors),
                "year": year,
            },
        })
    return links


def _note_result(ref: dict, note: dict, note_id: str, resolve_mod) -> dict:
    reason = _accepted_root_reason(note, note_id)
    if reason is not None:
        return _unverified(reason)
    content = note["content"]
    title = _field_value(content.get("title"))
    if not isinstance(title, str) or not resolve_mod._titles_exactly_match(title, ref["title"]):
        return _unverified("OpenReview TMLR title differs from the cited title")
    authors = _complete_byline(_field_value(content.get("authors")))
    cited_byline = _attested_author_byline(ref) or []
    if (
        authors is None
        or len(authors) != len(cited_byline)
        or not _author_lists_compatible(cited_byline, authors)
    ):
        return _unverified("OpenReview TMLR byline differs from the cited byline")
    year = _note_source_year(note, content)
    if year is None or year != ref["year"]:
        return _unverified("OpenReview TMLR publication year differs from the cited year")

    # The complete ordered byline has matched; the generic profile compares
    # first-author family names only.
    profile_ref = dict(ref, first_author=cited_byline[0].split()[-1])
    profile = resolve_mod._metadata_match_profile(
        profile_ref,
        {
            "title": [title],
            "author": [{"family": name.split()[-1]} for name in authors],
            "published": {"date-parts": [[year]]},
            "container-title": ["Transactions on Machine Learning Research"],
        },
        title,
    )
    if not (profile.get("author_match") and profile.get("year_match")):
        return _unverified("OpenReview TMLR metadata profile was not corroborated")
    return {
        "status": "resolved", "via": NAME, "matched_title": title,
        "matched_authors": list(authors), "record_id": note_id,
        "reason": "OpenReview accepted TMLR note is the cited forum",
        "resolution_basis": "metadata_search", "existence_confidence": "high",
        "metadata_match": profile, "retracted": False, "fulltext_exists": True,
        "fulltext_availability": {"status": "available", "scope": "location", "observed_by": NAME},
        "oa_status": "open", "work_type": "journal article",
        "fulltext_links": _note_links(note_id, title, authors, year),
    }


def discover(ref: dict) -> dict | None:
    from core.resolve import service as resolve_mod

    if not supports(ref):
        return _unverified("reference does not cite an attested TMLR OpenReview forum")
    note_id = _cited_note_id(ref)
    url = "https://api2.openreview.net/notes/search?" + urllib.parse.urlencode(
        {"term": ref.get("title"), "limit": 10}
    )
    try:
        status, body = resolve_mod._get(url, accept="application/json")
    except Exception as exc:
        return {"status": "unresolved", "via": NAME, "reason": f"network: {type(exc).__name__}"}
    if status != 200:
        return {"status": "unresolved", "via": NAME, "reason": f"network: HTTP {status}"}
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return {"status": "unresolved", "via": NAME, "reason": "network: malformed JSON"}
    notes = payload.get("notes") if isinstance(payload, dict) else None
    if not isinstance(notes, list):
        return {"status": "unresolved", "via": NAME, "reason": "network: malformed JSON"}
    cited = [note for note in notes if isinstance(note, dict) and note.get("id") == note_id]
    if len(cited) != 1:
        return _unverified("OpenReview search did not return exactly one note for the cited id")
    return _note_result(ref, cited[0], note_id, resolve_mod)
