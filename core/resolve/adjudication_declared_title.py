#!/usr/bin/env python3
# core/resolve/adjudication_declared_title.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title checks for the exact record of a declared DOI that token overlap cannot make."""

from __future__ import annotations

import re

from .adjudication_doi import (
    _BOOK_WORK_TYPES, _GROUP_NAME,
    _declared_book_doi_of_cited_part, _declared_doi_record_closes_entry,
    _entry_head_names_only_record_authors, _normalized_doi, _parsed_author_families,
    _parsed_author_names, _source_doi_consistent,
)
from .word_lists import any_of, word_list


def _exact_declared_crossref_record(ref: dict, target: object) -> dict | None:
    """The scoring context of the Crossref record bound to the declared DOI, if any."""
    doi = _normalized_doi(ref.get("doi"))
    if not doi or not isinstance(target, dict) or target.get("status") != "resolved":
        return None
    context = target.get("_selected_crossref_title_context")
    if (
        target.get("via") not in {"crossref", "crossref+doi.org"}
        or not isinstance(context, dict) or context.get("provider") != "crossref"
        or _normalized_doi(context.get("record_id")) != doi
        or not isinstance(context.get("scoring_message"), dict)
        or _source_doi_consistent(ref) is not True
    ):
        return None
    return context


# The quotation-mark pairs of the citation styles that quote an article title:
# straight and curly English, German, guillemets, single curly and TeX quotes.
_QUOTED_SEGMENT = re.compile(
    r"\"([^\"\u201c\u201d]{3,200})[\"\u201d]"
    r"|\u201c([^\"\u201c\u201d]{3,200})[\"\u201d]"
    r"|\u201e([^\"\u201c\u201d\u201e]{3,200})[\"\u201c\u201d]"
    r"|\u00ab\s*([^\u00ab\u00bb]{3,200}?)\s*\u00bb"
    r"|\u2018([^\u2018\u2019]{3,200})\u2019"
    r"|``([^`']{3,200})''"
)


# ASCII and curly single quotes open a title too (Harvard: "(2009) 'Title', In: ..."), but
# only at a word boundary, and close it only before one: "O'Brien" and "author's" are
# neither. A possessive ("authors'") looks like a closing quote, so every closing place
# after an opening gives one reading of the quoted title.
_SINGLE_OPEN = re.compile(r"(?:^|(?<=[\s(\[]))(['\u2018])(?=\S)")
_SINGLE_CLOSE = {
    "'": re.compile(r"(?<=\S)'(?=[\s.,;:)\]]|$)"),
    "\u2018": re.compile(r"(?<=\S)\u2019(?=[\s.,;:)\]]|$)"),
}


def _single_quoted_readings(raw: str) -> list[list[str]]:
    """For each opening single quote, the quoted text up to each closing place on its line."""
    readings = []
    for opening in _SINGLE_OPEN.finditer(raw):
        window = raw[opening.end():opening.end() + 201].split("\n", 1)[0]
        candidates = [window[:m.start()] for m in _SINGLE_CLOSE[opening.group(1)].finditer(window)]
        if candidates:
            readings.append(candidates)
    return readings


def declared_doi_quoted_title_unexplained(ref: dict, target: object) -> bool:
    """Whether a titleless entry prints a quoted title that is not the declared record's own.

    When Parse reads no title, the declared DOI's record would verify the entry
    on its other fields alone. A quoted segment of three or more words is the
    entry's title: unless it is the record's title (or a part of it, with or
    without the subtitle, or the record's title with a subtitle the record does
    not register), the entry is unverified, never accused. A single-quoted
    segment with several closing places is the record's when one of its
    readings is. An entry with no quoted title is unchanged.
    """
    title, raw = ref.get("title"), ref.get("raw_entry")
    if (
        (isinstance(title, str) and title.strip()) or not isinstance(raw, str)
        or not _normalized_doi(ref.get("doi")) or not isinstance(target, dict)
    ):
        return False
    from .matching.titles import _title_key
    readings = [[next(group for group in m.groups() if group is not None)] for m in _QUOTED_SEGMENT.finditer(raw)]
    readings += _single_quoted_readings(raw)
    readings = [[segment for segment in reading if len(segment.split()) >= 3] for reading in readings]
    readings = [reading for reading in readings if any(_title_key(segment) for segment in reading)]
    if not readings:
        return False
    context = target.get("_selected_crossref_title_context")
    context = context if isinstance(context, dict) else {}
    message = context.get("scoring_message") if isinstance(context.get("scoring_message"), dict) else {}
    titles = [target.get("matched_title"), context.get("primary_title"), *(
        row.get("title") for row in target.get("matched_title_aliases") or () if isinstance(row, dict)
    )]
    titles = [title for title in titles if isinstance(title, str)]
    titles += [f"{title} {subtitle}" for title in titles for subtitle in message.get("subtitle") or ()
               if isinstance(subtitle, str)]
    record_keys = {_title_key(title) for title in titles} - {""}

    def records_title(segment: str) -> bool:
        key = _title_key(segment)
        return bool(key) and (any(f" {key} " in f" {record} " for record in record_keys)
                              or _title_key(segment.partition(":")[0]) in record_keys)

    return any(not any(records_title(segment) for segment in reading) for reading in readings)


def _registered_title_quoted_in_entry(
    ref: dict, record_titles: list[str], record_authors: object,
) -> bool:
    """Whether the entry sets a registered title in quotation marks as its title.

    MLA, Chicago and IEEE quote the article title right after the byline, so a
    parse that swallowed the byline or container into the title still carries
    the record's own title as the entry's first quoted segment. A quotation
    later in the entry (a special issue, a reply to a work) is not the title,
    and the text before it must name only the record's authors: a fabricated
    title printed ahead of the quotation is not a byline, whatever was parsed.
    """
    raw = ref.get("raw_entry")
    if not isinstance(raw, str):
        return False
    match = _QUOTED_SEGMENT.search(raw)
    if match is None or not re.fullmatch(r"(?:.*[.,])?\s*", raw[:match.start()], re.DOTALL):
        return False
    from .matching.titles import _title_key
    keys = {_title_key(title) for title in record_titles} - {""}
    segment = next(group for group in match.groups() if group is not None)
    if _title_key(segment) not in keys:
        return False
    return _entry_head_names_only_record_authors(
        raw, match.group(0), record_authors if isinstance(record_authors, list) else (),
    )


def _byline_names_only_record_authors(ref: dict, raw: str, record_authors: object) -> bool:
    """Whether the entry's byline names only the record's registered authors.

    The parsed authors are compared with the record's family names; with none
    parsed, every name printed before the cited title must be a record author.
    """
    from .matching.authors import _author_names_equivalent, _fold_author
    rows = record_authors if isinstance(record_authors, list) else []
    cited_families = _parsed_author_families(ref)
    if cited_families:
        record_families = [
            _fold_author(row.get("family") or row.get("name")) for row in rows
            if isinstance(row, dict) and _fold_author(row.get("family") or row.get("name"))
        ]
        return bool(record_families) and all(
            any(_author_names_equivalent(cited, registered) for registered in record_families)
            for cited in cited_families
        )
    cited_title = ref.get("title")
    return isinstance(cited_title, str) and bool(cited_title.strip()) and (
        _entry_head_names_only_record_authors(raw, cited_title, rows)
    )


def _byline_contradicts_record_authors(ref: dict, raw: str, record_authors: object) -> bool:
    """Whether the entry's byline positively names a person the record does not register.

    Silence is not disagreement: a record registering no personal family name
    (no author, only a consortium ``name``) cannot exclude a cited person, and a
    cited group byline ("Planck Collaboration") reduces to a generic family that
    a persons-only record never lists, so it refutes nothing on its own.
    """
    from .matching.authors import _author_names_may_match, _fold_author, _name_family
    rows = [row for row in record_authors if isinstance(row, dict)] if isinstance(
        record_authors, list) else []
    if not any(_fold_author(row.get("family")) for row in rows):
        return False
    cited_names = _parsed_author_names(ref)
    if cited_names:
        cited_families = [
            family for family in (_name_family(name) for name in cited_names
                                  if not _GROUP_NAME.search(name)) if len(family) >= 2
        ]
        record_families = [_fold_author(row.get("family") or row.get("name")) for row in rows]
        return any(
            not any(_author_names_may_match(cited, registered)
                    for registered in record_families if registered)
            for cited in cited_families
        )
    cited_title = ref.get("title")
    if not isinstance(cited_title, str) or not cited_title.strip():
        return False
    head = raw.split(cited_title, 1)[0] if cited_title in raw else raw
    return _GROUP_NAME.search(head) is None and not _byline_names_only_record_authors(
        ref, raw, rows,
    )


_LEADING_ARTICLE = re.compile(r"^(?:the|a|an) ")
# The bracketed notes a database or style appends to a title: the kind of
# item and the language of an original. Any other bracketed text is wording.
_LANGUAGES = any_of(word_list("title_words", "languages_in_notes"))
_TRAILING_ANNOTATION = re.compile(
    rf"\s*\[\s*(?:{any_of(word_list('title_words', 'kinds_in_notes'))}"
    rf"|(?:in\s+)?(?:{_LANGUAGES}))\s*\.?\s*\]\s*$",
    re.IGNORECASE,
)
_ROMAN_NUMERAL = re.compile(r"[ivxlcdm]+")


def _adjacent_letters_swapped(cited: str, registered: str) -> bool:
    """Whether two words differ only by one transposition of adjacent letters."""
    diff = [i for i, (a, b) in enumerate(zip(cited, registered)) if a != b]
    return len(cited) == len(registered) and len(diff) == 2 and diff[1] == diff[0] + 1 and (
        cited[diff[0]] == registered[diff[1]] and cited[diff[1]] == registered[diff[0]]
    )


def _cited_short_title_variant(cited_title: str, record_title: str, typo_tolerated: bool) -> bool:
    """Whether the cited title is the short registered title up to a citation slip.

    Tolerated: a dropped or added leading article, a trailing bracketed
    annotation such as ``[Review]``, and, when ``typo_tolerated``, one typo (a
    single edit or swapped adjacent letters) inside one alphabetic word of five
    or more letters. One edit also turns a word into another real one
    (Marital/Martial, Mental/Dental), so the caller grants the typo only under
    the record's own byline. A different word order or wording, or another
    number, letter or numeral (Hepatitis B/C, Type 1/2, Part I/II, a
    statistics year) is another work, not a slip.
    """
    from .journal_authority import _edit_distance_at_most_one
    from .matching.titles import _title_key
    cited = _LEADING_ARTICLE.sub("", _title_key(_TRAILING_ANNOTATION.sub("", cited_title)))
    registered = _LEADING_ARTICLE.sub("", _title_key(record_title))
    if not cited or not registered:
        return False
    if cited == registered:
        return True
    if not typo_tolerated:
        return False
    cited_words, registered_words = cited.split(), registered.split()
    if len(cited_words) != len(registered_words):
        return False
    changed = [(a, b) for a, b in zip(cited_words, registered_words) if a != b]
    return len(changed) == 1 and all(
        word.isalpha() and len(word) >= 5 and not _ROMAN_NUMERAL.fullmatch(word)
        for word in changed[0]
    ) and (_edit_distance_at_most_one(*changed[0]) == 1 or _adjacent_letters_swapped(*changed[0]))


# Registered works whose short title a citation extends with a subtitle.
_SUBTITLED_WORK_TYPES = _BOOK_WORK_TYPES | {"book-chapter"}


def _registered_title_opens_subtitled(cited_title: str, record_title: str,
                                     comma_delimits: bool) -> bool:
    """Whether the cited title is the registered one followed by a subtitle delimiter.

    A comma delimits a subtitle or edition only under the record's own byline:
    otherwise it may open a list of title words ("Stress, appraisal, and coping").
    """
    words = re.findall(r"\w+", record_title)
    if not words:
        return False
    opening = r"\W+".join(map(re.escape, words))
    delimiters = r"[:.,(\u2013\u2014]" if comma_delimits else r"[:.(\u2013\u2014]"
    return re.match(rf"\W*{opening}\s*(?:{delimiters}|\s-\s)", cited_title,
                    re.IGNORECASE) is not None


def declared_short_title_uncorroborated(ref: dict, target: object) -> bool:
    """Whether a short registered title leaves the cited title unconfirmed.

    For an exact declared-DOI record the silence of token overlap must not read
    as agreement: the cited title has to be the record's own title, or the
    record has to close the whole entry.
    """
    context = _exact_declared_crossref_record(ref, target)
    if context is None:
        return False
    from .adjudication_declared_record import short_title_uncorroborated
    record_titles = [context.get("primary_title"), target.get("matched_title")]
    record_titles.extend(row.get("title") for row in target.get("matched_title_aliases") or ()
                         if isinstance(row, dict))
    return short_title_uncorroborated(
        ref,
        record_titles=record_titles,
        record_authors=context["scoring_message"].get("author"),
        work_type=target.get("work_type"),
    ) and (
        _declared_book_doi_of_cited_part(ref, target) is None
        and not _declared_doi_record_closes_entry(ref, target)
    )


_IDENTIFIER_SPAN = re.compile(
    r"https?://\S+|\b(?:dx\.)?doi\.org\S*|\bdoi\s*:\s*\S+|10\.\d{4,9}/\S+", re.IGNORECASE,
)


def _without_identifiers(raw: str, declared_doi: object) -> str:
    """The entry text with DOIs and URLs removed, for a journal-name search only.

    A DOI suffix such as ``j.cell.2011`` or ``science.185`` splits into words
    that spell a journal name without the entry naming that journal.
    """
    if isinstance(declared_doi, str) and declared_doi.strip():
        raw = re.sub(re.escape(declared_doi.strip()), " ", raw, flags=re.IGNORECASE)
    return _IDENTIFIER_SPAN.sub(" ", raw)


def declared_article_doi_cited_as_book(ref: dict, target: object) -> bool:
    """Whether a citation in book form declares the DOI of a journal article.

    An entry that prints a publisher and cites no journal, volume, issue or
    pages is a book; the exact record of its declared DOI being a journal
    article whose journal the entry never names is another work's identifier,
    however closely the titles agree. A publisher keyword alone (a surname, a
    title word) proves no book form: the entry must also disagree with the
    record on its own, by a byline that positively names a person the record's
    registered authors do not, or a cited year two or more apart from the
    registered one.
    """
    context = _exact_declared_crossref_record(ref, target)
    work_type = target.get("work_type") if context is not None else None
    raw = ref.get("raw_entry")
    if (
        not isinstance(work_type, str) or work_type.strip().casefold() != "journal-article"
        or not isinstance(raw, str)
    ):
        return False
    evidence = ref.get("source_type_evidence") or ()
    if "publisher_name" not in evidence or "journal_volume_issue_pages" in evidence:
        return False
    if any(ref.get(field) for field in ("journal", "volume", "issue", "pages", "cited_coordinates")):
        return False
    from .matching.titles import _title_key
    haystack = f" {_title_key(_without_identifiers(raw, ref.get('doi')))} "
    containers = [target.get("matched_venue"), target.get("matched_journal_abbrev")]
    if any(
        _title_key(container) and f" {_title_key(container)} " in haystack
        for container in containers if isinstance(container, str)
    ):
        return False
    # A year one apart is a slip (online-first, print), as for a contradiction.
    cited_year = str(ref.get("year") or "").strip()[:4]
    matched_year = str(target.get("matched_year") or "").strip()
    year_disagrees = cited_year.isdigit() and matched_year.isdigit() and (
        abs(int(cited_year) - int(matched_year)) >= 2
    )
    return year_disagrees or _byline_contradicts_record_authors(
        ref, raw, context["scoring_message"].get("author"),
    )
