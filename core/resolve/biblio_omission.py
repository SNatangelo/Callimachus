#!/usr/bin/env python3
# core/resolve/biblio_omission.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Internal author-omission rules for bibliographic reconciliation."""

from __future__ import annotations

from .matching.coordinates import (_coordinate_comparison_value)
from .matching.titles import (_titles_exactly_match)
from .sources import (_arxiv_citation_identifier_scope)
from typing import (Any)
import re
from .biblio_author_names import _author_name_equivalent
from .biblio_bylines import (_closed_bibtex_byline, _declares_identifier_or_version)
from .biblio_compare import _year_number
from .biblio_values import (_CORROBORATED_AUTHOR_OMISSION, _author_values, _cited_values, _display, _string_value)


def _pmlr_publishers_match(*values: object) -> bool:
    from .providers import pmlr

    return all(
        not _string_value(value)
        or pmlr._norm(value) in {"pmlr", "proceedings of machine learning research"}
        for value in values
    )


def _has_internal_author_omission(cited: list[str], published: list) -> bool:
    if not 2 <= len(cited) < len(published):
        return False
    positions = []
    for author in cited:
        matches = [
            (index, match) for index, candidate in enumerate(published)
            if (match := _author_name_equivalent(author, candidate)) is not False
        ]
        if len(matches) != 1 or matches[0][1] is not True:
            return False
        positions.append(matches[0][0])
    return (
        positions == sorted(set(positions))
        and positions[0] == 0 and positions[-1] == len(published) - 1
    )


def _simple_edition_coordinates(reference: dict, fields: dict) -> bool:
    from .providers import pmlr

    year = reference.get("year")
    return (
        type(year) is int and 1000 <= year <= 9999
        and pmlr._bibtex_value(fields, "year") == str(year)
        and fields.keys() <= {"author", "title", "year", "booktitle", "journal", "doi"}
        and not reference.get("cited_coordinates")
        and not any(_string_value(reference.get(key)) for key in (
            "url", "pmid", "pmcid", "isbn", "version", "edition", "publisher",
            "volume", "issue", "number", "pages", "page", "article_number",
            "arxiv_version", "cited_version",
        ))
        and not any(_arxiv_citation_identifier_scope(reference))
    )


def _crossref_internal_author_omission(
    reference: dict, resolution: dict, receipt: dict, selected_doi: str,
) -> bool:
    from .bibliographic_adjudication import _anonymous_source_author, _source_doi_consistent
    from .providers.pmlr import _AUTHOR_PLACEHOLDER, _bibtex_entry_type, _bibtex_value, edition_title_key

    source = _closed_bibtex_byline(reference)
    projection = receipt["author_projection"]
    year = reference.get("year")
    work_type = resolution.get("work_type")
    title = resolution.get("matched_title")
    # The selected deposit's publication date prefers print when available.
    # A matching inferred year alone may instead reflect DOI registration.
    if (
        source is None
        or source[1] != selected_doi or _source_doi_consistent(reference) is not True
        or receipt["record_identity"] != {"scheme": "doi", "value": selected_doi}
        or projection["source_field"] != "author"
        or work_type not in {"journal-article", "proceedings-article"}
        or not _string_value(resolution.get("matched_publisher"))
        or not _simple_edition_coordinates(reference, source[2])
        or resolution.get("matched_year") != year
        or _year_number(resolution.get("publication_date")) != str(year)
        or not _titles_exactly_match(reference.get("title"), title, allow_joined=False)
        or not _titles_exactly_match(
            edition_title_key(_bibtex_value(source[2], "title"), bibtex=True), title, allow_joined=False,
        )
    ):
        return False
    cited, _, fields = source
    entry_type = _bibtex_entry_type(reference.get("raw_entry"))
    primary_containers = [
        item["value"] for item in receipt["venue_variants"]
        if item["source_field"].startswith("container-title[")
    ]
    serial_proceedings = any(
        re.match(r"^proceedings of\b.*\b(?:conference|congress|symposium|workshop)\b", title, re.I)
        for title in primary_containers
    )
    if entry_type == "article" and work_type == "journal-article" and "booktitle" not in fields:
        venue_field = "journal"
    elif (
        entry_type in {"inproceedings", "conference"} and "journal" not in fields
        and (work_type == "proceedings-article" or serial_proceedings)
    ):
        venue_field = "booktitle"
    else:
        return False
    venues = set()
    for variant in receipt["venue_variants"]:
        value = variant["value"]
        venues.add(_coordinate_comparison_value("container", value))
        if (
            resolution["work_type"] == "proceedings-article"
            and variant["source_field"].startswith("container-title[")
            and (alias := re.search(r"\(([A-Z][A-Z0-9/-]+)\)$", value))
        ):
            venues.add(_coordinate_comparison_value("container", alias[1]))
    asserted_venues = [
        _bibtex_value(fields, venue_field),
        _cited_values(reference)["venue"], reference.get("journal"), reference.get("booktitle"),
    ]
    if not all(
        (key := _coordinate_comparison_value("container", value)) is not None and key in venues
        for value in [*asserted_venues[:2], *(v for v in asserted_venues[2:] if v is not None)]
    ):
        return False
    published = projection["records"]
    return (
        all(
            record.get("given") and record.get("family") and not record.get("literal")
            and not _AUTHOR_PLACEHOLDER.search(record["name"])
            and not _anonymous_source_author(record["name"])
            for record in published
        )
        and _has_internal_author_omission(cited, published)
    )


def _official_venue_key(value: object) -> str | None:
    if type(value) is not str:
        return None
    key = " ".join(value.casefold().split())
    return key or None


def _official_conference_author_field(
    reference: dict, resolution: dict, cited_value: str,
) -> dict | None:
    from .bibliographic_adjudication import _openreview_link_note_id
    from .providers.neurips import _official_route_identity
    from .providers.pmlr import _bibtex_entry_type, _bibtex_value, edition_author_key, edition_title_key

    provider = resolution.get("via")
    venues = {
        "openreview_search": {"iclr", "international conference on learning representations"},
        "neurips_search": {"neurips", "nips", "advances in neural information processing systems"},
    }.get(provider)
    if venues is None:
        return None
    source = _closed_bibtex_byline(reference)
    native_citation = None
    if (
        source is None
        and provider == "openreview_search"
        and _bibtex_entry_type(reference.get("raw_entry")) is None
    ):
        from .evidence.proceedings_venue import _terminal_citation_fields

        native_citation = _terminal_citation_fields(reference, lossless_venue=True)
    title, year = resolution.get("matched_title"), reference.get("year")
    title_key = edition_title_key(title)
    source_authors = None
    shape_qualified = False
    if source is not None:
        source_authors = source[0]
        asserted_venues = (
            _bibtex_value(source[2], "booktitle"), _cited_values(reference)["venue"],
            *(reference[key] for key in ("journal", "booktitle") if reference.get(key) is not None),
        )
        venue_qualified = all(
            _coordinate_comparison_value("container", venue) in venues
            for venue in asserted_venues
        )
        if provider == "openreview_search":
            literal_booktitle = _bibtex_value(source[2], "booktitle", decode_html=False)
            venue_qualified = venue_qualified and all(
                _official_venue_key(venue) in venues
                for venue in (literal_booktitle, *asserted_venues[1:])
            )
        shape_qualified = (
            _bibtex_entry_type(reference.get("raw_entry")) in {"inproceedings", "conference"}
            and not _declares_identifier_or_version(reference, source[2])
            and "journal" not in source[2]
            and _simple_edition_coordinates(reference, source[2])
            and title_key is not None
            and edition_title_key(reference.get("title")) == title_key
            and edition_title_key(_bibtex_value(source[2], "title"), bibtex=True) == title_key
            and resolution.get("matched_year") == year
            and venue_qualified
        )
    elif native_citation is not None:
        source_authors = native_citation["authors"]
        shape_qualified = (
            native_citation["doi"] is None
            and not reference.get("journal")
            and native_citation["title"] == reference.get("title")
            and native_citation["year"] == year
            and native_citation["venue_keys"] <= venues
            and title_key is not None
            and edition_title_key(reference.get("title")) == title_key
            and resolution.get("matched_year") == year
        )
    if not shape_qualified:
        return None

    attempts = [
        attempt for attempt in resolution.get("attempts") or ()
        if isinstance(attempt, dict) and attempt.get("status") == "resolved"
        and attempt.get("via") == provider and attempt.get("matched_title") == title
    ]
    if len(attempts) != 1:
        return None
    proof = []
    for link in attempts[0].get("fulltext_links") or ():
        if not isinstance(link, dict) or link.get("content_type") != "html":
            continue
        context = link.get("identity_context")
        url = link.get("url")
        if (
            not isinstance(context, dict) or context.get("provider") != provider
            or context.get("canonical_host") is not True or context.get("canonical_url") != url
            or context.get("title") != title or context.get("year") != year
            or not any(
                isinstance(selected, dict) and selected.get("url") == url
                and selected.get("identity_context") == context
                for selected in resolution.get("fulltext_links") or ()
            )
        ):
            continue
        relation = context.get("official_document_relation")
        authors = _author_values(context.get("authors"))
        if not authors:
            continue
        if provider == "openreview_search":
            note_id = _openreview_link_note_id(url)
            if (
                context.get("official") is not True
                or relation not in {"official_accepted_conference_edition", "official_public_conference_byline"}
                or note_id is None or url != f"https://openreview.net/forum?id={note_id}"
                or context.get("identifiers") != {"openreview_id": note_id}
            ):
                continue
            proof.append((authors, "openreview_id", note_id, "content.authors"))
        else:
            route = _official_route_identity(url)
            if (
                relation != "official_proceedings_index_entry" or route is None or route[0] != year
                or authors != resolution.get("matched_authors")
                or authors != attempts[0].get("matched_authors") or len(authors) != 1
            ):
                continue
            entry_authors = [author.strip() for author in authors[0].split(",")]
            proof.append((entry_authors, "url", url, "paper-authors"))
    if len(proof) != 1:
        return None
    authors, scheme, record, field = proof[0]
    if (
        any(edition_author_key(author) is None for author in authors)
        or not _has_internal_author_omission(source_authors, authors)
    ):
        return None
    return {
        "cited": cited_value, "observed": _display(authors, "authors"),
        "status": "mismatch", "reason": _CORROBORATED_AUTHOR_OMISSION,
        "provenance": {"provider": provider, "record_scheme": scheme,
                       "record_value": record, "metadata_field": field},
    }


def _pmlr_internal_author_omission(
    reference: dict[str, Any], resolution: dict[str, Any], receipt: dict[str, Any],
    *, check_cited_publisher: bool = False,
) -> bool:
    """Use the selected edition's complete byline to prove an internal omission."""
    from .providers import pmlr

    source = _closed_bibtex_byline(reference)
    projection = receipt["author_projection"]
    if (
        source is None
        or pmlr._bibtex_entry_type(reference.get("raw_entry")) not in {"inproceedings", "conference"}
        or projection["source_field"] != "citation_author+bibtex.author"
    ):
        return False
    cited_authors, _doi, fields = source
    if check_cited_publisher:
        publisher = pmlr._bibtex_value(fields, "publisher")
        if ("publisher" in fields and publisher is None) or not _pmlr_publishers_match(
            reference.get("publisher"), publisher,
        ):
            return False
    year = reference.get("year")
    booktitle = resolution.get("matched_booktitle")
    selected_title = pmlr.edition_title_key(resolution.get("matched_title"))
    cited_pages, pages_unambiguous = pmlr._declared_pages(reference, fields)
    observed_pages = pmlr._normalize_page_range(resolution.get("matched_page"))
    start, end = (_string_value(resolution.get(f"matched_page_{edge}")) for edge in ("start", "end"))
    endpoint_pages = pmlr._normalize_page_range(f"{start}-{end}") if start and end else None
    if (
        type(year) is not int or _year_number(resolution.get("matched_year")) != str(year)
        or not pmlr._source_year_matches(year, fields)
        or selected_title is None
        or pmlr.edition_title_key(reference.get("title")) != selected_title
        or pmlr.edition_title_key(pmlr._bibtex_value(fields, "title"), bibtex=True) != selected_title
        or _declares_identifier_or_version(reference, fields)
        or pmlr._has_declared_hard_identifier(reference, fields)
        or pmlr._has_declared_volume(reference, fields)
        or not pmlr._structured_icml_venue(reference, fields)
        or not pmlr._main_icml_venue(booktitle)
        or observed_pages is None or observed_pages != endpoint_pages
        or not pages_unambiguous
        or (cited_pages is not None and cited_pages != observed_pages)
        or "number" in fields
        or any(_string_value(reference.get(key)) for key in (
            "number", "issue", "journal_issue", "article_number", "article_locator", "elocator",
        ))
    ):
        return False
    cited_venues = [
        reference.get("venue"), reference.get("booktitle"), reference.get("journal"),
        pmlr._bibtex_value(fields, "booktitle"), pmlr._bibtex_value(fields, "journal"),
    ]
    for coordinate in reference.get("cited_coordinates") or ():
        if not isinstance(coordinate, dict):
            return False
        values = [value for key in ("raw_value", "normalized_value")
                  if (value := _string_value(coordinate.get(key))) is not None]
        if not values:
            return False
        kind = coordinate.get("kind")
        if kind == "container" and all(pmlr._main_icml_venue(value) for value in values):
            cited_venues.extend(values)
        elif kind not in {"chapter_page_range", "article_page_range"} or not all(
            observed_pages and pmlr._normalize_page_range(value) == observed_pages for value in values
        ):
            return False
    cited_editions = pmlr._icml_editions(*cited_venues)
    if cited_editions and (len(cited_editions) != 1 or cited_editions != pmlr._icml_editions(booktitle)):
        return False

    cited_keys = [pmlr.edition_author_key(name) for name in cited_authors]
    parsed_keys = [pmlr.edition_author_key(name) for name in _author_values(reference.get("authors")) or ()]
    published_keys = [pmlr.edition_author_key(author["name"]) for author in projection["records"]]
    if (
        None in cited_keys or None in published_keys
        or cited_keys != parsed_keys
        or len(set(cited_keys)) != len(cited_keys)
        or len(set(published_keys)) != len(published_keys)
        or len(cited_keys) >= len(published_keys)
    ):
        return False
    positions = {key: index for index, key in enumerate(published_keys)}
    indexes = [positions.get(key, -1) for key in cited_keys]
    return indexes == sorted(indexes) and indexes[0] == 0 and indexes[-1] == len(published_keys) - 1
