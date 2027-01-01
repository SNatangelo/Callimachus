#!/usr/bin/env python3
# core/resolve/adjudication_declared_record.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Provider-neutral identity tests of a citation against its declared record.

Each test takes the record explicitly (titles, authors, year, containers,
volume, issue, page, work type). The caller proves the record is the exact
record of the declared identifier and applies any provider-specific shield
(a chapter cited with its book's DOI, an entry the record closes).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .adjudication_declared_title import (
    _SUBTITLED_WORK_TYPES, _byline_names_only_record_authors, _cited_short_title_variant,
    _registered_title_opens_subtitled, _registered_title_quoted_in_entry,
)
from .adjudication_doi import (
    _GROUP_NAME, _normalized_doi, _parsed_author_names, _registered_title_printed_in_entry,
)
from .word_lists import word_list

_CONTRADICTING_COORDINATE_KINDS = frozenset({
    "volume", "issue", "article_page_range", "elocator", "article_number", "article_locator",
})
# "Smith J, ...", "Smith, J., ...", "J. Smith, ..." or "Smith et al." opening an
# entry that goes on with words: "Phys Rev A. 2014" opens with a journal.
_SURNAME = r"[^\W\d_][\w'’-]+(?: [^\W\d_][\w'’-]+){0,2}"
_OPENING_BYLINE_RE = re.compile(
    rf"(?:{_SURNAME},? (?:[^\W\d_a-z]\.?[ -]?){{1,3}}(?<! )(?:[,;]|(?<=\.) | &| and\b)"
    rf"|(?:[^\W\d_a-z]\.[ -]?){{1,3}}{_SURNAME}(?:[,;]| &| and\b)"
    rf"|{_SURNAME},? et al\b)[^\d]*?[^\W\d_]{{2}}")
_VOLUME_AND_PAGE_RE = re.compile(
    r"(?<![\d-])(?<!\d[./])(?!(?:1[89]|20)\d\d\b)(\d+)\s*(?:\([^)]*\))?\s*[:,]\s*(?:pp?\.?\s*)?"
    r"(?!(?:1[89]|20)\d\d\b)([A-Za-z]{0,2}\d+)\b")
# A number after one of these, or after another number of the same run, is an
# issue or a day: "vol. 50, no. 4, pp. 987", "137, 4, 1572", "2015 Mar 14, 261",
# "t. 45, n° 3, p. 123".
_NOT_BEFORE_A_VOLUME = (
    frozenset(word_list("venue_words", "not_a_venue") + word_list("venue_words", "words_before_an_issue"))
    - {"vol", "volume"})
_YEAR = r"(?:1[89]|20)\d\d\b"
_NUMBER_BEFORE_RE = re.compile(rf"(?:^|[^\w.-])(?!{_YEAR})[A-Za-z]{{0,2}}\d[\d–-]*\s*(?:\([^)]*\))?\s*"
                               r"(?:[:,]|[:,;]?\s*[^\W\d_]{1,12}[.°º]?)\s*$")
_NUMBER_AFTER_RE = re.compile(rf"\s*(?:[:,]\s*(?:pp?\.?\s*)?(?!{_YEAR})[A-Za-z]{{0,2}}\d|\.\d)")


def record_authors_contradict(ref: dict, record_authors: Sequence[object]) -> bool:
    """Whether none of the parsed authors is among the record's authors.

    A consortium is registered under "name"; its full name stays comparable,
    but a record listing no personal author cannot exclude the cited persons
    (a trial registered only under its collaborative group). A cited group
    byline ("Planck Collaboration") reduces to a generic family that a
    persons-only record never lists: it refutes nothing on its own.
    """
    from .biblio_author_names import _author_name_equivalent
    from .matching.authors import _fold_author, _name_may_be_registered
    rows = [row for row in record_authors or () if isinstance(row, dict)]
    record_families = [
        _fold_author(row.get("family") or row.get("name"))
        for row in rows if _fold_author(row.get("family") or row.get("name"))
    ]
    cited_names = [name for name in _parsed_author_names(ref) if not _GROUP_NAME.search(name)]
    return bool(
        any(_fold_author(row.get("family")) for row in rows) and cited_names
        and not any(
            _name_may_be_registered(name, record_families)
            or any(_author_name_equivalent(name, row) is True for row in rows)  # Mueller, Müller
            for name in cited_names
        )
    )


def record_contradicts_citation(
    ref: dict,
    *,
    record_titles: Sequence[object],
    record_authors: Sequence[object],
    record_year: object,
    containers: Sequence[object],
    volume: object,
    issue: object,
    page: object,
) -> bool:
    """Whether the declared record is demonstrably another work than the citation.

    Only a cited title that is not the record's own can be contradicted, and
    only by parse-owned evidence: none of the parsed authors among the record's
    authors, or at least two structured coordinates (container, volume, issue,
    locator, a year two or more apart) that differ from the record's. One slip,
    such as a volume typo or a year off by one, never suffices. Nor do the
    authors alone while the cited title may be a variant of the record's own,
    or while the entry prints no title at all.
    """
    from .matching.coordinate_occupant import may_be_same_title
    from .matching.entry_closure import entry_prints_no_title
    from .matching.coordinates import _cited_coordinate_comparisons
    from .matching.titles import _titles_exactly_match, title_overlap
    cited_title = ref.get("title")
    # An exact title shields the record unless the parsed authors AND at least
    # two coordinates both contradict it: a title shared with another work
    # (a book, an unrelated article) is not that record's identity.
    exact_title = isinstance(cited_title, str) and any(
        isinstance(title, str) and _titles_exactly_match(cited_title, title)
        for title in record_titles
    )
    authors_contradict = record_authors_contradict(ref, record_authors)
    if authors_contradict and not (
        exact_title
        or entry_prints_no_title(ref.get("raw_entry"), _parsed_author_names(ref), containers,
                                 (record_year, volume, issue, page))
        or any(may_be_same_title(cited_title, title, title_overlap) for title in record_titles)
    ):
        return True
    if exact_title and not authors_contradict:
        return False

    message = {"volume": volume, "issue": issue, "page": page}
    comparisons = _cited_coordinate_comparisons(ref, message)
    contradictions = sum(
        1 for row in comparisons
        if row.get("kind") in _CONTRADICTING_COORDINATE_KINDS and row.get("status") == "mismatch"
    )
    container_names = [name for name in containers if isinstance(name, str) and name.strip()]
    container_rows = [
        _cited_coordinate_comparisons(
            {"cited_coordinates": [row for row in ref.get("cited_coordinates") or ()
                                   if isinstance(row, dict) and row.get("kind") == "container"]},
            {"container-title": [name]},
        )
        for name in container_names
    ]
    if container_rows and all(
        rows and all(row.get("status") == "mismatch" for row in rows) for rows in container_rows
    ):
        contradictions += 1
    cited_year, year = str(ref.get("year") or ""), str(record_year or "")
    if cited_year.isdigit() and year.isdigit() and abs(int(cited_year) - int(year)) >= 2:
        contradictions += 1
    return contradictions >= 2


def short_title_uncorroborated(
    ref: dict,
    *,
    record_titles: Sequence[object],
    record_authors: object,
    work_type: object,
    own_byline: bool | None = None,
) -> bool:
    """Whether a short record title leaves the cited title unconfirmed.

    Token overlap is undefined for a record title under TITLE_MIN_TOKENS, so it
    can neither confirm nor refute the cited title. For the exact declared
    record that silence must not read as agreement: the cited title has to be
    the record's own title. The caller still owes the shield for a record that
    closes the whole entry or is the book of a cited part. ``own_byline`` is
    the caller's own byline verdict when the record's author rows need a
    stricter comparison than the family-name one.
    """
    cited_title = ref.get("title")
    if not isinstance(cited_title, str) or not cited_title.strip():
        return False
    from .matching.titles import TITLE_MIN_TOKENS, _title_pair_tokens, _titles_exactly_match
    titles = [title for title in record_titles if isinstance(title, str) and title.strip()]
    if not titles or any(
        len(_title_pair_tokens(title, title)[0]) >= TITLE_MIN_TOKENS for title in titles
    ):
        return False
    if own_byline is None:
        own_byline = _byline_names_only_record_authors(
            ref, ref.get("raw_entry") or "", record_authors)
    if any(
        _titles_exactly_match(cited_title, title)
        or _cited_short_title_variant(cited_title, title, typo_tolerated=own_byline)
        for title in titles
    ):
        return False
    # A book or chapter is cited with its subtitle and edition: its registered
    # title then opens the cited one, closed by a subtitle delimiter
    # ("Introduction: ...", "Deep learning, 2nd edn", "... (2nd ed.)"), never
    # by more title words ("Introduction to ..."). An article title carries no
    # such extension, and a chapter's generic title ("Introduction") is its own
    # only under its own authors' byline.
    work_type = work_type.strip().casefold() if isinstance(work_type, str) else ""
    if (
        work_type in _SUBTITLED_WORK_TYPES
        and any(_registered_title_opens_subtitled(cited_title, title, own_byline)
                for title in titles)
        and (work_type != "book-chapter" or own_byline)
    ):
        return False
    return not _registered_title_quoted_in_entry(ref, titles, record_authors)


def europepmc_doi_other_work(ref: dict, attempts: Sequence[object] | None) -> dict | None:
    """The declared DOI's Europe PMC record, when it is clearly another work.

    It stands in for the registration agency's record only while that one was
    never read. Europe PMC returns the DOI from its own record, so the lookup
    is exact, but it shows neither chapters nor every title form: the title has
    to differ outright, and the authors or two coordinates have to differ too.
    """
    from .evidence.title_language import written_in_another_script
    from .matching.entry_closure import _LINKS
    from .matching.titles import title_flag, title_overlap

    doi, raw, cited_title = _normalized_doi(ref.get("doi")), ref.get("raw_entry"), ref.get("title")
    rows = [row for row in attempts or () if isinstance(row, dict) and row.get("status") in {
        "resolved", "identifier_mismatch"}]
    if any(
        isinstance(row.get(key), dict) for row in rows
        for key in ("_selected_crossref_title_context", "_declared_crossref_title_context",
                    "_datacite_native_doi_proof")
    ):
        return None
    for row in rows:
        if (
            row.get("via") != "europepmc" or row.get("resolution_basis") == "metadata_search"
            or not doi or _normalized_doi(row.get("doi")) != doi
        ):
            continue
        titles = [row.get("matched_title"), *(
            alias.get("title") for alias in row.get("matched_title_aliases") or ()
            if isinstance(alias, dict))]
        titles = [title for title in titles if isinstance(title, str) and title.strip()]
        if written_in_another_script(_LINKS.sub(" ", str(raw or "")), titles, ref.get("year"), row.get("matched_year")):
            continue
        if not titles or any(
            title_flag(title_overlap(title, cited_title)) != "mismatch" for title in titles
        ) or _registered_title_printed_in_entry(raw, titles, row.get("work_type")):
            continue
        authors = [
            {"name": name, "family": name.partition(",")[0]}
            for name in row.get("matched_authors") or () if isinstance(name, str)
        ]
        if record_contradicts_citation(
            ref, record_titles=titles, record_authors=authors,
            record_year=row.get("matched_year"),
            containers=(), volume=None, issue=None, page=None,
        ):
            return {"title": titles[0], "via": "europepmc"}
    return None


def printed_place(entry: str) -> tuple[str, str] | None:
    """The one volume and first page printed together in an entry: "371(4), 77-81".

    None when an issue or a date may have been read as one of the two.
    """
    places = set()
    for match in _VOLUME_AND_PAGE_RE.finditer(entry):
        before = entry[:match.start()]
        word = re.search(r"([^\W\d_]+)\.?\s*$", before)
        after = re.sub(r"^\s*[-–]\s*\w+", "", entry[match.end(2):])
        if (
            (word and word[1].lower() in _NOT_BEFORE_A_VOLUME)
            or _NUMBER_BEFORE_RE.search(before) or _NUMBER_AFTER_RE.match(after)
        ):
            return None
        places.add(match.group(1, 2))
    return places.pop() if len(places) == 1 else None


def untitled_entry_doi_other_work(ref: dict, attempts: Sequence[object] | None) -> dict | None:
    """The declared DOI's Crossref record, when an entry without a title shares nothing with it.

    With no title to compare, the entry has to print authors, a volume and pages
    of its own, and none of the record's: no author, neither its volume nor its
    first page. The words are read in the entry itself, because its fields are
    often parsed one into the other. The caller still owes a complete search
    that did not find the cited article.
    """
    from .adjudication_doi import _exact_crossref_native_titles, _source_doi_consistent
    from .evidence.title_language import written_in_another_script
    from .matching.entry_closure import _LINKS, _tokens

    doi, raw = _normalized_doi(ref.get("doi")), ref.get("raw_entry")
    if (
        not doi or not isinstance(raw, str) or str(ref.get("title") or "").strip()
        or _source_doi_consistent(ref) is not True
    ):
        return None
    entry = _LINKS.sub(" ", raw).strip()
    place = printed_place(entry)
    if place is None or not (
        _parsed_author_names(ref) or _OPENING_BYLINE_RE.match(entry)
    ):
        return None
    printed = set(_tokens(entry))
    numbers = {number.lstrip("0") for number in re.findall(r"\d+", entry)}
    for row in attempts or ():
        context = row.get("_selected_crossref_title_context") if isinstance(row, dict) else None
        message = context.get("scoring_message") if isinstance(context, dict) else None
        if (
            not isinstance(message, dict) or context.get("provider") != "crossref"
            or _normalized_doi(context.get("record_id")) != doi
            or row.get("work_type") != "journal-article"
        ):
            continue
        titles = _exact_crossref_native_titles(row, doi)
        families = [
            {token for token in _tokens(author.get("family")) if len(token) > 1}
            for author in message.get("author") or () if isinstance(author, dict)
        ]
        volume = re.fullmatch(r"0*(\d+)", str(row.get("matched_volume") or "").strip())
        page = re.match(r"[A-Za-z]{0,2}0*(\d+)", str(row.get("matched_page") or "").strip())
        if (
            titles and any(families) and volume and page
            and not any(family & printed for family in families)
            and numbers.isdisjoint({volume[1], page[1]})
            and not _registered_title_printed_in_entry(raw, titles, row.get("work_type"))
            and not written_in_another_script(entry, titles, ref.get("year"), row.get("matched_year"))
        ):
            return {"title": titles[0], "via": str(row.get("via") or "crossref"), "place": place}
    return None
