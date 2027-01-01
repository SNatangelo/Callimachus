#!/usr/bin/env python3
# core/resolve/providers/openreview.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Official OpenReview forum resolver for ICLR-style references."""

from __future__ import annotations

import json
import re
import urllib.parse

try:
    from core.parse.bibtex_fields import _read_closed_bibtex_fields
except ImportError:  # direct execution
    from parse.bibtex_fields import _read_closed_bibtex_fields

NAME = "openreview_search"
MANIFEST = {}
OPTIONAL_STAGE = True
RECOVER_NON_RECORD = True

_VENUE_MARKERS = (
    "iclr",
    "international conference on learning representations",
    "openreview",
)


def _field_value(value):
    if isinstance(value, dict) and "value" in value:
        return value.get("value")
    return value


def _source_year(value) -> tuple[bool, int | None]:
    value = _field_value(value)
    if value is None or value == "":
        return False, None
    if isinstance(value, bool):
        return True, None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, str):
        text = value.strip()
    else:
        return True, None
    if not text:
        return False, None
    if not re.fullmatch(r"\d{4}", text):
        return True, None
    return True, int(text)


def _bibtex_year(value) -> tuple[bool, int | None]:
    if value is None or value == "":
        return False, None
    if not isinstance(value, str):
        return True, None
    fields = _read_closed_bibtex_fields(value)
    if fields is None:
        return True, None
    year_field = fields.get("year")
    if year_field is None:
        return False, None
    if len(year_field.parts) != 1:
        return True, None
    _present, year = _source_year(year_field.parts[0])
    return True, year


def _note_year(content: dict) -> int | None:
    observations = (
        _source_year(content.get("year")),
        _bibtex_year(_field_value(content.get("_bibtex"))),
    )
    years = []
    for present, year in observations:
        if present:
            if year is None:
                return None
            years.append(year)
    return years[0] if years and len(set(years)) == 1 else None


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())).strip()


def _likely_openreview(ref: dict) -> bool:
    raw = " ".join(
        str(ref.get(key) or "")
        for key in ("title", "raw_entry", "url", "doi")
    ).lower()
    return any(marker in raw for marker in _VENUE_MARKERS)


def supports(ref: dict) -> bool:
    from core.resolve import service as resolve_mod

    return (
        not ref.get("url")
        and resolve_mod._article_like_resolution_candidate(ref)
        and _likely_openreview(ref)
    )


def _official_note(note: dict) -> bool:
    content = note.get("content") or {}
    invitation = str(note.get("invitation") or "")
    venueid = str(_field_value(content.get("venueid")) or "")
    venue = str(_field_value(content.get("venue")) or "")
    if invitation.startswith("ICLR.cc/") or venueid.startswith("ICLR.cc/"):
        return True
    return "openreview" in venue.lower() and "iclr" in venue.lower()


def _official_note_identity_context(
    note: dict,
    content: dict,
    matched_title: object,
    url: str,
    *,
    report_qualified: bool = False,
) -> dict | None:
    note_id = note.get("id")
    if not isinstance(note_id, str) or re.fullmatch(r"[A-Za-z0-9_-]+", note_id) is None:
        return None
    forum = note.get("forum")
    if forum is not None and forum != note_id:
        return None
    if not _official_note(note):
        return None

    authors = _field_value(content.get("authors"))
    if (
        not isinstance(authors, list)
        or not authors
        or any(not isinstance(author, str) or not author.strip() for author in authors)
    ):
        return None
    if not isinstance(matched_title, str) or not matched_title.strip():
        return None

    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "openreview.net"
        or parsed.path not in {"/forum", "/pdf"}
        or parsed.fragment
    ):
        return None
    try:
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        return None
    if set(query) != {"id"} or query["id"] != [note_id]:
        return None

    source_title = _field_value(content.get("title"))
    source_year = _note_year(content)
    context = {
        "provider": NAME,
        "canonical_host": True,
        "identifiers": {"openreview_id": note_id},
        "title": matched_title,
        "authors": authors,
        "year": source_year,
    }
    byline_is_complete = all(
        not _norm(author).startswith("anonymous")
        and re.search(
            r"\bet\s+al\.?|\band\s+others|\.\.\.|…",
            author,
            re.IGNORECASE,
        ) is None
        for author in authors
    )
    if (
        note.get("forum") == note_id
        and url == f"https://openreview.net{parsed.path}?id={note_id}"
        and isinstance(source_title, str)
        and source_title.strip()
        and matched_title == source_title
        and byline_is_complete
        and type(source_year) is int
        and _field_value(content.get("venueid"))
        == f"ICLR.cc/{source_year}/Conference"
        and _field_value(content.get("venue")) == f"ICLR {source_year} Poster"
    ):
        context["official_document_relation"] = "official_accepted_conference_edition"
        context["canonical_url"] = url

    if (
        report_qualified
        and isinstance(source_title, str)
        and source_title.strip()
        and matched_title == source_title
        and _has_public_accepted_conference_byline(note, content, source_year)
    ):
        context["official"] = True
        if context.get("official_document_relation") != "official_accepted_conference_edition":
            context["official_document_relation"] = "official_public_conference_byline"
            context["canonical_url"] = url
    return context


def _has_public_accepted_conference_root(
    note: dict, content: dict, source_year: int | None,
    *, accepted_presentations: tuple[str, ...] = ("Poster",),
) -> bool:
    """Recognize an active, public, signed main-conference accepted root."""
    if type(source_year) is not int:
        return False

    venueid = f"ICLR.cc/{source_year}/Conference"
    invitation = note.get("invitation")
    if (
        note.get("forum") != note.get("id")
        or note.get("replyto") not in (None, "")
        or not isinstance(invitation, str)
        or invitation not in (
            f"{venueid}/-/Submission",
            f"{venueid}/-/Blind_Submission",
        )
    ):
        return False

    pdate = note.get("pdate")
    ddate = note.get("ddate")
    if (
        type(pdate) is not int or pdate <= 0
        or (ddate is not None and (type(ddate) is not int or ddate != 0))
    ):
        return False

    readers = note.get("readers")
    signatures = note.get("signatures")
    if (
        not isinstance(readers, list)
        or not any(
            isinstance(reader, str) and reader.strip().casefold() == "everyone"
            for reader in readers
        )
        or not isinstance(signatures, list)
        or not any(
            isinstance(signature, str)
            and signature in {venueid, f"{venueid}/Program_Chairs"}
            for signature in signatures
        )
    ):
        return False

    venue = _field_value(content.get("venue"))
    accepted_venues = {f"iclr {source_year} {presentation.casefold()}"
                       for presentation in accepted_presentations}
    if (
        _field_value(content.get("venueid")) != venueid
        or not isinstance(venue, str)
        or " ".join(venue.strip().casefold().split()) not in accepted_venues
    ):
        return False

    return True


def _has_public_accepted_conference_byline(
    note: dict, content: dict, source_year: int | None,
) -> bool:
    """Require complete, unique author names and ids on an accepted note."""
    if not _has_public_accepted_conference_root(note, content, source_year):
        return False

    authors = _field_value(content.get("authors"))
    authorids = _field_value(content.get("authorids"))
    if (
        not isinstance(authors, list)
        or not authors
        or not isinstance(authorids, list)
        or len(authors) != len(authorids)
        or any(not isinstance(author, str) or not author.strip() for author in authors)
        or any(not isinstance(authorid, str) or not authorid.strip() for authorid in authorids)
    ):
        return False

    author_keys = [" ".join(author.casefold().split()) for author in authors]
    authorid_keys = [authorid.strip() for authorid in authorids]
    incomplete = re.compile(
        r"\bet\s+al\.?|\band\s+others\b|\.\.\.|…|\banonymous\b", re.I,
    )
    return (
        len(set(author_keys)) == len(author_keys)
        and len(set(authorid_keys)) == len(authorid_keys)
        and not any(incomplete.search(author) for author in authors)
        and not any(incomplete.search(authorid) for authorid in authorids)
    )


def _report_byline_is_unambiguous(
    note: dict, notes: object, cited_year: int | None,
) -> bool:
    from core.resolve.providers.pmlr import edition_title_key

    if not isinstance(notes, list) or type(cited_year) is not int:
        return False
    content = note.get("content") if isinstance(note.get("content"), dict) else {}
    title_key = edition_title_key(_field_value(content.get("title")))
    source_year = _note_year(content)
    if (
        title_key is None
        or source_year != cited_year
        or not _has_public_accepted_conference_byline(note, content, source_year)
    ):
        return False

    note_id = note.get("id")
    for candidate in notes:
        if not isinstance(candidate, dict) or candidate == note:
            continue
        if candidate.get("id") == note_id:
            return False
        candidate_content = candidate.get("content")
        candidate_content = candidate_content if isinstance(candidate_content, dict) else {}
        if (
            edition_title_key(_field_value(candidate_content.get("title"))) == title_key
            and _note_year(candidate_content) == source_year
            and _has_public_accepted_conference_root(
                candidate, candidate_content, source_year,
                accepted_presentations=("Poster", "Oral", "Spotlight"),
            )
        ):
            return False
    return True


def _score_note(ref: dict, note: dict) -> tuple[float, dict]:
    from core.resolve import service as resolve_mod

    content = note.get("content") or {}
    title = _field_value(content.get("title"))
    authors = _field_value(content.get("authors")) or []
    venue = _field_value(content.get("venue")) or "ICLR"
    year = _note_year(content)
    msg = {
        "title": [title] if title else None,
        "author": [{"family": str(author).split()[-1]} for author in authors if author],
        "published-print": {"date-parts": [[year]]} if year else {},
        "container-title": [venue],
    }
    profile = resolve_mod._metadata_match_profile(ref, msg, title)
    if year is None or not ref.get("year"):
        profile["year_match"] = None
    return float(profile.get("score") or 0.0), profile


def discover(ref: dict) -> dict | None:
    from core.resolve import service as resolve_mod

    title = resolve_mod._article_title_candidate(ref)
    if not title:
        return {
            "status": "unverified",
            "via": NAME,
            "reason": "no usable title for OpenReview search",
        }

    params = {
        "term": title[:250],
        "type": "terms",
        "content": "all",
        "group": "all",
        "source": "forum",
        "offset": "0",
        "limit": "10",
    }
    url = "https://api.openreview.net/notes/search?" + urllib.parse.urlencode(params)
    try:
        response_status, body = resolve_mod._get(url, accept="application/json")
        notes = (json.loads(body).get("notes") or [])
    except Exception as exc:
        return {
            "status": "unresolved",
            "via": NAME,
            "reason": f"network: {type(exc).__name__}",
        }

    best_note = None
    best_profile = None
    best_score = -1.0
    for note in notes:
        if not isinstance(note, dict) or not _official_note(note):
            continue
        score, profile = _score_note(ref, note)
        if score > best_score:
            best_note = note
            best_profile = profile
            best_score = score

    if best_note is None:
        return {
            "status": "unverified",
            "via": NAME,
            "reason": "no official OpenReview forum match",
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
        }

    content = best_note.get("content") or {}
    matched_title = _field_value(content.get("title"))
    cited_year_present, cited_year = _source_year(ref.get("year"))
    report_qualified = (
        response_status == 200
        and cited_year_present
        and _report_byline_is_unambiguous(best_note, notes, cited_year)
    )
    overlap = (best_profile or {}).get("title_overlap")
    if overlap is not None and overlap < resolve_mod.TITLE_MISMATCH_MAX:
        return {
            "status": "unverified",
            "via": NAME,
            "matched_title": matched_title,
            "reason": (
                f"title too dissimilar (overlap {overlap:.3f} < {resolve_mod.TITLE_MISMATCH_MAX}); "
                "author/year match is not enough to identify the cited work"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": best_profile,
        }
    if best_score < 0.30:
        return {
            "status": "unverified",
            "via": NAME,
            "matched_title": matched_title,
            "reason": (
                f"best match below confidence threshold "
                f"(score {best_score:.3f}, overlap {overlap})"
            ),
            "resolution_basis": "metadata_search",
            "existence_confidence": "low",
            "metadata_match": best_profile,
        }

    note_id = best_note.get("forum") or best_note.get("id")
    pdf_links = []
    if note_id:
        for path, content_type in (("/pdf", "pdf"), ("/forum", "html")):
            link_url = f"https://openreview.net{path}?id={note_id}"
            link = {"url": link_url, "content_type": content_type}
            identity_context = _official_note_identity_context(
                best_note, content, matched_title, link_url,
                report_qualified=report_qualified,
            )
            if identity_context is not None:
                link["identity_context"] = identity_context
            pdf_links.append(link)
    raw_pdf = _field_value(content.get("pdf"))
    if raw_pdf:
        pdf_links.append(
            {
                "url": urllib.parse.urljoin("https://openreview.net/", str(raw_pdf).lstrip("/")),
                "content_type": "pdf",
            }
        )
    seen = set()
    links = []
    for item in pdf_links:
        url_text = item.get("url")
        if not url_text or url_text in seen:
            continue
        seen.add(url_text)
        links.append(item)
    return {
        "status": "resolved",
        "via": NAME,
        "matched_title": matched_title,
        "abstract": _field_value(content.get("abstract")),
        "reason": "OpenReview forum title search match",
        "resolution_basis": "metadata_search",
        "existence_confidence": "medium",
        "metadata_match": best_profile,
        "retracted": False,
        "fulltext_exists": True,
        "oa_status": "open",
        "work_type": "conference paper",
        "fulltext_links": links,
    }
