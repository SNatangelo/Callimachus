#!/usr/bin/env python3
# core/resolve/biblio_companion.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PMLR companion and publisher edition fields for bibliographic reconciliation."""

from __future__ import annotations

from .matching.coordinates import (_coordinate_comparison_value)
from .matching.titles import (_titles_exactly_match)
from core.selected_metadata_receipt import (pmlr_companion_metadata_receipt_matches)
from typing import (Any)
from .biblio_authors_status import (_authors_status)
from .biblio_bylines import (_closed_bibtex_byline, _complete_selected_arxiv_byline, _declares_identifier_or_version, _rendered_bibtex_proceedings)
from .biblio_compare import _year_number
from .biblio_context import _field
from .sources_arxiv import (_arxiv_citation_identifier_scope)
from .biblio_omission import (_pmlr_internal_author_omission, _pmlr_publishers_match)
from .biblio_values import (_PMLR_COMPANION_AUTHOR_OMISSION, _author_values, _cited_values, _display, _string_value)


def _published_edition_title_field(
    reference: dict, resolution: dict, title: dict[str, Any],
) -> dict[str, Any] | None:
    """The title row of a preprint DOI cited under its proceedings title.

    The declared DOI's record carries the preprint title. The stored proof
    shows that the proceedings of the cited year print the cited title, link a
    PDF headed by the preprint title, and list the same complete authors.
    Without that proof for this exact citation, admitted by the resolution that
    produced it, the title conflict stands.
    """
    if title["reason"] not in {"bound_doi_title_conflict", "title_mismatch"}:
        return None
    from .evidence import published_edition

    observation = resolution.get("published_edition_observation")
    if (
        not isinstance(observation, dict)
        or observation.get("binding_basis") != published_edition._ALTERNATE_TITLE_BASIS
        or not published_edition.observation_matches_context(reference, resolution, observation)
        or not published_edition._alternate_relation_context_is_valid(reference, resolution, observation)
    ):
        return None
    cited, publication = observation["cited"], observation["publication"]
    if (
        not published_edition._same_cited_title(cited["title"], publication["title"])
        or cited["year"] != publication["year"]
        or not published_edition._same_cited_author_lists(cited["authors"], publication["authors"])
    ):
        return None
    return {
        **title, "status": "version_difference",
        "reason": "title_registered_for_published_edition",
    }


def _attested_author_order_field(
    reference: dict[str, Any], resolution: dict[str, Any], authors: dict[str, Any],
) -> dict[str, Any] | None:
    """The authors row of a citation whose order another found record prints.

    A preprint and its published edition may list the same authors in a
    different order. The selected record can be either one, so its order is not
    an error of the citation when a second archive registers the same title, in
    the cited year, with every author exactly where the citation puts them. A
    citation that gives a DOI or an arXiv number points to that exact record.
    """
    if (
        (authors["status"], authors["reason"]) != ("mismatch", "authors_order_mismatch")
        or reference.get("doi") or any(_arxiv_citation_identifier_scope(reference))
    ):
        return None
    title, year = reference.get("title"), _year_number(reference.get("year"))
    if not title or year is None or not _titles_exactly_match(title, resolution.get("matched_title")):
        return None
    for attempt in resolution.get("attempts") or ():
        if (not isinstance(attempt, dict) or attempt.get("status") != "resolved"
                or not _string_value(attempt.get("via"))):
            continue
        match, names = attempt.get("metadata_match"), attempt.get("matched_authors")
        if (
            not isinstance(match, dict) or _year_number(match.get("matched_year")) != year
            or not _titles_exactly_match(title, attempt.get("matched_title"))
            or _authors_status(reference.get("authors"), names)[0] != "match"
        ):
            continue
        url = next((link["url"] for link in attempt.get("fulltext_links") or ()
                    if isinstance(link, dict) and _string_value(link.get("url"))), None)
        return {
            **authors, "observed": _display(names, "authors"),
            "status": "match", "reason": "authors_order_attested_by_other_record",
            "provenance": {
                "provider": attempt.get("via"), "record_scheme": "url" if url else None,
                "record_value": url, "metadata_field": "matched_authors",
            },
        }
    return None


def _pmlr_companion_author_field(
    reference: dict, resolution: dict, candidate: dict, cited: str,
) -> dict | None:
    from .providers import pmlr

    receipt = pmlr_companion_metadata_receipt_matches(candidate)
    if receipt is None:
        return None
    match = candidate.get("metadata_match")
    authors = [item["name"] for item in receipt["author_projection"]["records"]]
    selected_venues = [
        value for key in ("matched_venue", "matched_booktitle")
        if (value := _string_value(resolution.get(key)))
    ]
    selected_editions = pmlr._icml_editions(*selected_venues)
    publisher_editions = pmlr._icml_editions(candidate.get("matched_booktitle"))
    selected_year = resolution.get("matched_year")
    if (
        not isinstance(match, dict)
        or match.get("author_match") is not True
        or match.get("year_match") is not True
        or candidate.get("matched_authors") != authors
        or pmlr.edition_title_key(resolution.get("matched_title"))
        != pmlr.edition_title_key(reference.get("title"))
        or (selected_year is not None and _year_number(selected_year) != str(reference.get("year")))
        or any(not pmlr._main_icml_venue(venue) for venue in selected_venues)
        or not _pmlr_publishers_match(resolution.get("matched_publisher"))
        or (selected_editions and selected_editions != publisher_editions)
        or any(
            resolution.get(key) is not None
            and pmlr._normalize_page_range(resolution[key]) != pmlr._normalize_page_range(candidate.get(key))
            for key in ("matched_page", "matched_page_start", "matched_page_end")
        )
        or (
            resolution.get("matched_volume") is not None
            and str(resolution["matched_volume"]) != str(candidate.get("matched_volume"))
        )
        or not _pmlr_internal_author_omission(
            reference, {**candidate, "matched_year": match.get("matched_year")}, receipt,
            check_cited_publisher=True,
        )
    ):
        return None
    url = receipt["record_identity"]["value"]
    attempts = [
        attempt for attempt in resolution.get("attempts") or ()
        if isinstance(attempt, dict) and attempt.get("via") == "pmlr_search"
        and attempt.get("status") == "resolved"
    ]
    if len(attempts) != 1:
        return None
    attempt = attempts[0]
    if not (
        attempt.get("record_id") == candidate.get("record_id")
        and attempt.get("matched_title") == candidate.get("matched_title")
        and attempt.get("matched_authors") == authors
        and attempt.get("metadata_match") == match
        and any(
            isinstance(link, dict) and link.get("url") == url
            and link.get("content_type") == "html" and link.get("content_version") == "published"
            for link in attempt.get("fulltext_links") or ()
        )
    ):
        return None
    return _field(
        cited, _display(authors, "authors"), "mismatch", _PMLR_COMPANION_AUTHOR_OMISSION,
        candidate, "matched_author_records", receipt,
    )


def _bound_iclr_note_edition(
    attempt: object, selected_title: str, selected_authors: list[str],
) -> tuple[str, int] | None:
    from .bibliographic_adjudication import _openreview_link_note_id

    if (
        not isinstance(attempt, dict)
        or attempt.get("status") != "resolved"
        or attempt.get("via") != "openreview_search"
        or not _titles_exactly_match(attempt.get("matched_title"), selected_title)
    ):
        return None
    profile = attempt.get("metadata_match")
    year = profile.get("matched_year") if isinstance(profile, dict) else None
    if (
        type(year) is not int or _year_number(year) is None
        or profile.get("matched_venue") != f"ICLR {year} Poster"
    ):
        return None
    note_ids = set()
    for link in attempt.get("fulltext_links") or ():
        if not isinstance(link, dict):
            continue
        note_id = _openreview_link_note_id(link.get("url"))
        if note_id is None:
            continue
        context = link.get("identity_context")
        # All canonical siblings must attest the same note and edition.
        if (
            not isinstance(context, dict)
            or context.get("provider") != "openreview_search"
            or context.get("canonical_host") is not True
            or context.get("official_document_relation") != "official_accepted_conference_edition"
            or context.get("canonical_url") != link.get("url")
            or context.get("identifiers") != {"openreview_id": note_id}
            or type(context.get("year")) is not int
            or context["year"] != year
            or context.get("title") != attempt.get("matched_title")
            or _author_values(context.get("authors")) != selected_authors
        ):
            return None
        note_ids.add(note_id)
    if len(note_ids) != 1:
        return None
    return next(iter(note_ids)), year


def _iclr_edition_year_field(
    reference: dict[str, Any], resolution: dict[str, Any], receipt: dict[str, Any],
) -> dict[str, Any] | None:
    """Use an accepted main-conference note only when it corroborates this preprint."""
    source = _closed_bibtex_byline(reference)
    rendered = _rendered_bibtex_proceedings(reference) if source is None else None
    selected = _complete_selected_arxiv_byline(resolution, receipt)
    if (source is None and rendered is None) or selected is None:
        return None
    year = _year_number(reference.get("year"))
    venue_keys = {"iclr", "international conference on learning representations"}
    if source is not None:
        cited_authors, _doi, fields = source
        booktitle, year_field = fields.get("booktitle"), fields.get("year")
        if (
            _declares_identifier_or_version(reference, fields)
            or "journal" in fields
            or booktitle is None or len(booktitle.parts) != 1
            or year_field is None or len(year_field.parts) != 1
        ):
            return None
        cited_venue, cited_year = booktitle.parts[0], year_field.parts[0]
    else:
        cited_authors, cited_venue, cited_year = rendered
    selected_authors = _author_values(selected)
    if (
        _coordinate_comparison_value("container", cited_venue) not in venue_keys
        or _coordinate_comparison_value("container", _cited_values(reference)["venue"]) not in venue_keys
        or not year
        or year != _year_number(cited_year)
        or selected_authors is None
        or [" ".join(name.casefold().split()) for name in cited_authors]
        != [" ".join(name.casefold().split()) for name in selected_authors]
    ):
        return None
    notes = {
        edition
        for attempt in resolution.get("attempts") or ()
        if (edition := _bound_iclr_note_edition(attempt, resolution["matched_title"], selected_authors))
        is not None
    }
    if len(notes) != 1:
        return None
    note_id, accepted_year = next(iter(notes))
    matches = str(accepted_year) == year
    return {
        "cited": str(year), "observed": str(accepted_year),
        "status": "match" if matches else "mismatch",
        "reason": "year_match" if matches else "qualified_year_mismatch",
        "provenance": {
            "provider": "openreview_search", "record_scheme": "openreview_id",
            "record_value": note_id, "metadata_field": "official_accepted_conference_edition",
        },
    }
