#!/usr/bin/env python3
# core/resolve/biblio_bylines.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed and disjoint byline checks for bibliographic reconciliation."""

from __future__ import annotations

from .matching.titles import (_titles_exactly_match)
from .sources import (_arxiv_citation_identifier_scope, _arxiv_identifier_from_doi, _arxiv_identifier_from_url)
from core.parse.reference_readers import (literal_bibtex_cited_authors, validate_parse)
from itertools import (combinations)
from typing import (Any)
import re
from .biblio_author_names import _author_name_equivalent
from .biblio_authors_status import _has_explicit_et_al_marker
from .biblio_context import (_author_scope_reason, _field, _selected_identity_status)
from .biblio_values import (_author_comparison_items, _author_values, _cited_full_authors, _display, _normalize_identifier, _normalized_author_text, _string_value)
from .word_lists import word_list

# DataCite resourceTypeGeneral values (kebab-cased by the DataCite candidate)
# whose creators are a publication's byline.
_DATACITE_TEXT_TYPES = frozenset({
    "preprint", "journal-article", "conference-paper", "conference-proceeding",
    "text", "report", "dissertation", "book", "book-chapter",
})


def _closed_bibtex_byline(
    reference: dict[str, Any],
) -> tuple[list[str], str | None, dict[str, Any]] | None:
    """Read a complete BibTeX author list and require agreement with Parse."""
    from core.parse.bibtex_fields import _read_closed_bibtex_fields

    raw = reference.get("raw_entry")
    parsed_authors = _author_comparison_items(_cited_full_authors(reference))
    if not isinstance(raw, str) or not parsed_authors or len(parsed_authors) < 2:
        return None
    fields = _read_closed_bibtex_fields(raw)
    allowed_fields = {
        "author", "title", "year", "month", "booktitle", "journal", "doi",
        "volume", "number", "pages", "publisher", "editor", "address",
        "organization",
    }
    if (
        fields is None
        or fields.keys() - allowed_fields
        or not {"author", "title"} <= fields.keys()
    ):
        return None
    author_field, title_field = fields["author"], fields["title"]
    if len(author_field.parts) != 1 or len(title_field.parts) != 1:
        return None
    raw_authors = author_field.parts[0]
    if (
        any(char in raw_authors for char in "{}")
        or re.search(r"[…⋯‥]|(?:\.\s*){3}|\bet\s+al\.?(?:\s|$)", raw_authors, re.I)
    ):
        return None
    source_authors = [name.strip() for name in re.split(r"\s+and\s+", raw_authors, flags=re.I)]
    source_title = _string_value(title_field.parts[0])
    if (
        len(source_authors) < 2
        or any(not name for name in source_authors)
        or _has_explicit_et_al_marker(source_authors)
        or len(source_authors) != len(parsed_authors)
        or any(
            _author_name_equivalent(source, parsed, allow_omitted_middle_initial=False) is not True
            for source, parsed in zip(source_authors, parsed_authors)
        )
        or not source_title
        or not _titles_exactly_match(reference.get("title"), source_title)
    ):
        return None
    source_doi = None
    doi_field = fields.get("doi")
    if doi_field is not None:
        if len(doi_field.parts) != 1:
            return None
        source_doi = _normalize_identifier("doi", doi_field.parts[0])
        if source_doi is None:
            return None
    return source_authors, source_doi, fields


def _rendered_bibtex_proceedings(
    reference: dict[str, Any],
) -> tuple[list[str], str, str] | None:
    """Recover the byline and edition from an exactly attested BibTeX rendering."""
    from .bibliographic_adjudication import _anonymous_source_author

    raw = reference.get("raw_entry")
    proof = reference.get("bibliographic_parse")
    if (
        not isinstance(raw, str) or not isinstance(proof, dict)
        or proof.get("status") != "parsed" or proof.get("conflicts") != []
        or not validate_parse(proof, raw)
    ):
        return None
    fields = proof["fields"]
    if fields.keys() != {"authors", "title", "booktitle", "year"}:
        return None
    authors, title, venue, year = (
        fields[name]["value"] for name in ("authors", "title", "booktitle", "year")
    )
    if (
        fields["authors"]["rule"] != "bibtex-literal-authors"
        or fields["booktitle"]["rule"] != "bibtex-literal-booktitle"
        or len(authors) < 2
        or any(
            _anonymous_source_author(name)
            or re.search(r"[…⋯‥]|(?:\.\s*){3}|\bet\s+al\b|^others$", name, re.I)
            for name in authors
        )
        or (authors, title, venue, year) != tuple(
            reference.get(name) for name in ("authors", "title", "booktitle", "year")
        )
        or raw != f"{' and '.join(authors)}. {title}. {venue}. {year}."
        or _declares_identifier_or_version(reference, fields)
        or reference.get("journal")
    ):
        return None
    offset = 0
    for field, values, separator in (
        ("authors", authors, " and "), ("title", [title], ". "),
        ("booktitle", [venue], ". "), ("year", [str(year)], ". "),
    ):
        spans = fields[field]["spans"]
        if len(spans) != len(values):
            return None
        for span, value in zip(spans, values):
            if span != {"start": offset, "end": offset + len(value), "raw_value": value}:
                return None
            offset += len(value) + len(separator)
        if field == "authors":
            offset += len(". ") - len(separator)
    return authors, venue, str(year)


def _datacite_arxiv_byline(
    resolution: dict[str, Any], doi: str,
) -> list[dict[str, str]] | None:
    """Read a validated DataCite arXiv byline already bound to the selected DOI."""
    from .providers.datacite import _native_doi_record_from_proof

    arxiv_id = _arxiv_identifier_from_doi(doi)
    if arxiv_id is None or arxiv_id[1] is not None:
        return None
    attempts = [
        attempt for attempt in resolution.get("attempts") or ()
        if isinstance(attempt, dict)
        and attempt.get("via") == "identifier_validation:datacite"
        and attempt.get("status") == "resolved"
        and attempt.get("identifier_type") == "doi"
        and _normalize_identifier("doi", attempt.get("identifier_value")) == doi
    ]
    if len(attempts) != 1:
        return None
    try:
        record = _native_doi_record_from_proof(
            attempts[0].get("_datacite_native_doi_proof"), expected_doi=doi,
        )
    except (TypeError, ValueError):
        return None
    attributes = record.get("attributes")
    titles = attributes.get("titles") if isinstance(attributes, dict) else None
    creators = attributes.get("creators") if isinstance(attributes, dict) else None
    url = _string_value(attributes.get("url")) if isinstance(attributes, dict) else None
    types = attributes.get("types") if isinstance(attributes, dict) else None
    if (
        not isinstance(attributes, dict)
        or attributes.get("publisher") != "arXiv"
        or not isinstance(types, dict)
        or types.get("resourceTypeGeneral") != "Preprint"
        or not url
        or not re.fullmatch(r"https://(?:www\.)?arxiv\.org/abs/[\w./-]+", url)
        or _arxiv_identifier_from_url(url) != arxiv_id
        or not isinstance(titles, list)
        or len(titles) != 1
        or not isinstance(titles[0], dict)
        or titles[0].get("titleType") is not None
        or not _titles_exactly_match(titles[0].get("title"), resolution.get("matched_title"))
        or not isinstance(creators, list)
        or len(creators) < 2
    ):
        return None
    return _datacite_personal_creators(creators)


def _datacite_personal_creators(creators: object) -> list[dict[str, str]] | None:
    """Return a DataCite creators array as personal-name records, or None.

    Every creator must be a personal name whose given and family parts render
    its display name; one organisational or incomplete creator makes the whole
    byline unavailable rather than partially comparable.
    """
    if not isinstance(creators, list) or not creators:
        return None
    names = []
    for creator in creators:
        if not isinstance(creator, dict) or creator.get("nameType") != "Personal":
            return None
        given = _string_value(creator.get("givenName"))
        family = _string_value(creator.get("familyName"))
        name = _string_value(creator.get("name"))
        record = {"name": name, "given": given, "family": family}
        if (
            not given or not family or not name
            or _author_name_equivalent(name, record, allow_omitted_middle_initial=False) is not True
        ):
            return None
        names.append(record)
    return names


def _possible_author_keys(
    value: object, *, allow_dotted_middle_initials: bool = False,
) -> set[tuple[str, str]] | None:
    names = _author_values([value])
    if not names:
        return None
    normalized = _normalized_author_text(names[0])
    tokens = normalized.split() if normalized else []
    suffix_tokens = set(word_list("author_words", "byline_name_suffixes"))
    explicit_suffix = (
        _string_value(value.get("suffix"))
        if isinstance(value, dict) else None
    )
    suffix = _normalized_author_text(explicit_suffix) if explicit_suffix else None
    # A dotted initial inside an unpunctuated name order can be a given
    # name initial even when its letter also serves as a Roman suffix.
    dotted_initials = (
        set(re.findall(r"(?<=\s)([a-z])\.(?=\s+\w)", names[0].casefold()))
        if allow_dotted_middle_initials and "," not in names[0] else set()
    )
    if (
        len(tokens) < 2
        or len(tokens[0]) == 1
        or any(
            token in suffix_tokens
            and (index == len(tokens) - 1 or token not in dotted_initials)
            for index, token in enumerate(tokens[1:], 1)
        )
        or (suffix is not None and any(token in suffix_tokens for token in suffix.split()))
    ):
        return None
    # Treat any contiguous leading or trailing family name as possible.
    # Spacing inside a family name is insufficient to rule out an author.
    surname_first = {(tokens[0], tokens[-1][0])}
    return surname_first | {
        (family, initial)
        for boundary in range(1, len(tokens))
        for family, initial in (
            ("".join(tokens[boundary:]), tokens[0][0]),
            ("".join(tokens[:boundary]), tokens[boundary][0]),
        )
    }


def _bylines_are_clearly_disjoint(
    cited: object, selected: object, *, allow_dotted_middle_initials: bool = False,
    reject_shared_possible_family: bool = False,
    require_extra_evidence_for_shared_families: bool = False,
) -> bool:
    cited_items = _author_comparison_items(cited)
    selected_items = _author_comparison_items(selected)
    if not cited_items or not selected_items:
        return False
    cited_options = [
        _possible_author_keys(item, allow_dotted_middle_initials=allow_dotted_middle_initials)
        for item in cited_items
    ]
    selected_options = [
        _possible_author_keys(item, allow_dotted_middle_initials=allow_dotted_middle_initials)
        for item in selected_items
    ]
    if any(item is None for item in cited_options + selected_options):
        return False
    cited_pairs = set.union(*(item for item in cited_options if item is not None))
    selected_pairs = set.union(*(item for item in selected_options if item is not None))
    if not cited_pairs.isdisjoint(selected_pairs):
        return False
    cited_families = {family for family, _ in cited_pairs}
    selected_families = {family for family, _ in selected_pairs}
    shared_families = not cited_families.isdisjoint(selected_families)
    if reject_shared_possible_family and shared_families:
        return False
    needs_two = require_extra_evidence_for_shared_families and shared_families
    if needs_two and len(cited_items) == len(selected_items):
        return False
    for options, other_families in (
        (cited_options, selected_families), (selected_options, cited_families),
    ):
        outside = [
            families for option in options if option is not None
            if (families := {family for family, _ in option}).isdisjoint(other_families)
        ]
        if not outside or (needs_two and not any(
            left.isdisjoint(right) for left, right in combinations(outside, 2)
        )):
            return False
    return not any(
        _author_name_equivalent(cited_author, selected_author) is not False
        for cited_author in cited_items for selected_author in selected_items
    )


def _closed_text_byline(
    reference: dict[str, Any],
) -> tuple[list[str], str | None, dict[str, Any]] | None:
    """Read a complete plain-text byline proved by the closed-byline reader.

    The reader emits ``authors`` only when the byline is untruncated, so the
    list is as closed as a BibTeX ``author`` field; Parse must still agree.
    """
    from .adjudication_author_refutations import _anonymous_source_author
    from .adjudication_doi import _source_doi_consistent

    proof, raw = reference.get("bibliographic_parse"), reference.get("raw_entry")
    if (
        not isinstance(proof, dict) or proof.get("reader") != "closed-byline"
        or proof.get("status") != "parsed" or proof.get("conflicts")
        or not isinstance(raw, str) or not validate_parse(proof, raw)
    ):
        return None
    fields = proof.get("fields") or {}
    authors_field, title_field = fields.get("authors"), fields.get("title")
    names = authors_field.get("value") if isinstance(authors_field, dict) else None
    title = title_field.get("value") if isinstance(title_field, dict) else None
    parsed_authors = _author_comparison_items(_cited_full_authors(reference))
    if (
        not isinstance(names, list) or len(names) < 2 or not parsed_authors
        or _has_explicit_et_al_marker(names)
        or any(_anonymous_source_author(name) for name in names)
        or len(names) != len(parsed_authors)
        or any(
            _author_name_equivalent(name, parsed, allow_omitted_middle_initial=False) is not True
            for name, parsed in zip(names, parsed_authors)
        )
        or not isinstance(title, str)
        or not _titles_exactly_match(reference.get("title"), title)
    ):
        return None
    source_doi = (
        _normalize_identifier("doi", reference.get("doi"))
        if _source_doi_consistent(reference) is True else None
    )
    return list(names), source_doi, fields


def _confirmed_disjoint_author_byline(
    reference: dict[str, Any], resolution: dict[str, Any],
    receipt: dict[str, Any], doi: str,
) -> bool:
    source = _closed_bibtex_byline(reference)
    from_text = source is None
    if from_text:
        source = _closed_text_byline(reference)
    if source is None or _selected_identity_status(resolution) != "identified":
        return False
    cited_authors, source_doi, fields = source
    projection = receipt["author_projection"]
    record_identity = receipt["record_identity"]
    selected_authors = projection["records"]
    if from_text and not all(
        # A plain-text byline has no braces to mark a collective author, so the
        # record must list individual people (a "name"-only entry may be a group).
        isinstance(item, dict) and item.get("given") and item.get("family")
        for item in selected_authors
    ):
        return False
    if (
        record_identity["scheme"] != "doi"
        or _normalize_identifier("doi", record_identity["value"]) != doi
    ):
        return False
    # A cited DOI that the selected Crossref record, or the DataCite record of
    # that DOI (native creators), carries: the byline is the DOI's own.
    doi_field = {("crossref", "crossref"): "author", ("datacite", "datacite"): "creators"}.get(
        (receipt["provider"], resolution.get("via")))
    if doi_field is not None:
        from .bibliographic_adjudication import _source_doi_consistent

        if (
            projection["source_field"] != doi_field
            or source_doi != doi
            or _normalize_identifier("doi", reference.get("doi")) != doi
            or _source_doi_consistent(reference) is not True
            # DataCite software and dataset records list uploaders or
            # contributors as creators, not a publication's byline.
            or (doi_field == "creators" and resolution.get("work_type") not in _DATACITE_TEXT_TYPES)
        ):
            return False
    elif receipt["provider"] == "openalex" and resolution.get("via") == "openalex_search":
        if (
            projection["source_field"] != "authorships"
            or source_doi is not None
            or any(_string_value(reference.get(key)) for key in (
                "doi", "pmid", "arxiv", "arxiv_id", "isbn", "url",
                "version", "arxiv_version", "cited_version", "edition",
            ))
            or any(key in fields for key in ("doi", "isbn"))
        ):
            return False
        datacite_authors = _datacite_arxiv_byline(resolution, doi)
        if (
            datacite_authors is None
            or len(datacite_authors) != len(selected_authors)
            or any(
                _author_name_equivalent(data, selected, allow_omitted_middle_initial=False) is not True
                for data, selected in zip(datacite_authors, selected_authors)
            )
        ):
            return False
    else:
        return False
    return _bylines_are_clearly_disjoint(cited_authors, selected_authors)


def _only_cited_first_author_refuted(adjudication: dict, cited_authors: list[str]) -> bool:
    """Accept a clean identity, or one whose sole errors are this list's first author.

    A byline disjoint from the DOI record necessarily has a different first
    author, so the locked identity may already carry that first-author
    refutation. Any other refutation (or another person's) keeps the rule shut.
    """
    from .matching.authors import _name_family

    status, refutations = adjudication.get("identity_status"), adjudication.get("refutations")
    if status == adjudication.get("outcome") == "identified":
        return refutations == []
    if (
        status != "identified_with_errors"
        or adjudication.get("outcome") != "identified_with_errors"
        or adjudication.get("correction_status") != "not_needed"
        or not isinstance(refutations, list) or not refutations
    ):
        return False
    first_family = _name_family(cited_authors[0])
    return bool(first_family) and all(
        isinstance(item, dict)
        and item.get("kind") == "author_mismatch"
        and item.get("field") == "author"
        and _name_family(item.get("cited_value")) == first_family
        for item in refutations
    )


def _declared_doi_byline_discrepancy(
    reference: dict, resolution: dict, receipt: dict, adjudication: dict,
    selected_doi: str,
) -> dict | None:
    if (
        resolution.get("status") != "resolved"
        or resolution.get("via") != "crossref"
        or receipt["provider"] != "crossref"
        or adjudication.get("check_status") != "complete"
        or receipt["record_identity"]["scheme"] != "doi"
        or _normalize_identifier("doi", receipt["record_identity"]["value"]) != selected_doi
        or _normalize_identifier("doi", reference.get("doi")) != selected_doi
    ):
        return None
    proof = reference.get("bibliographic_parse")
    raw = reference.get("raw_entry")
    cited_authors = literal_bibtex_cited_authors(proof, raw)
    title = _string_value(reference.get("title"))
    if not cited_authors or not title or not raw[proof["cited_byline"]["end"] + 2:].startswith(title + "."):
        return None

    from .bibliographic_adjudication import _anonymous_source_author, _source_doi_consistent

    projection = receipt["author_projection"]
    observed = projection["records"]
    if (
        not _only_cited_first_author_refuted(adjudication, cited_authors)
        or _source_doi_consistent(reference) is not True
        or projection["source_field"] != "author"
        or _author_scope_reason(resolution, "matched_author_records", receipt) is not None
        or projection["source_item_count"] != len(observed)
        or not all(item.get("given") and item.get("family") for item in observed)
        or any(_anonymous_source_author(name) for name in cited_authors)
        or any(_anonymous_source_author(item["name"]) for item in observed)
        or _has_explicit_et_al_marker(observed)
    ):
        return None
    # Require distinct unrelated people on both sides when a surname is shared.
    if not _bylines_are_clearly_disjoint(
        cited_authors, observed, require_extra_evidence_for_shared_families=True,
    ):
        return None
    return _field(
        _display(cited_authors, "authors"), _display(observed, "authors"),
        "mismatch", "authors_disjoint_on_declared_doi", resolution, "matched_author_records", receipt,
    )


def _complete_selected_arxiv_byline(
    resolution: dict[str, Any], receipt: dict[str, Any],
) -> list[dict[str, str]] | None:
    from .bibliographic_adjudication import _anonymous_source_author

    identity = resolution.get("identity")
    projection = receipt["author_projection"]
    if (
        receipt["provider"] != "arxiv"
        or resolution.get("via") != "arxiv_search"
        or not isinstance(identity, dict)
        or identity.get("scheme") != "arxiv_id"
        or identity.get("is_strong") is not True
        or receipt["record_identity"] != {"scheme": "arxiv_id", "value": identity.get("value")}
        or projection["source_field"] != "atom:author"
        or _selected_identity_status(resolution) != "identified"
        or _author_scope_reason(resolution, "matched_author_records", receipt) is not None
        or len(projection["records"]) < 2
        or any(
            _anonymous_source_author(record["name"])
            or re.search(r"\bet\s+al\.?\b|\band\s+others\b|\.{3}|…", record["name"], re.I)
            for record in projection["records"]
        )
    ):
        return None
    return projection["records"]


def _declares_identifier_or_version(reference: dict[str, Any], fields: dict[str, Any]) -> bool:
    structured_arxiv, textual_arxiv = _arxiv_citation_identifier_scope(reference)
    return any(_string_value(reference.get(key)) for key in (
        "doi", "pmid", "pmcid", "arxiv", "arxiv_id", "isbn", "url",
        "version", "arxiv_version", "cited_version", "edition",
    )) or "doi" in fields or bool(structured_arxiv or textual_arxiv)
