# core/resolve/matching/entry_closure.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a citation's whole text is explained by one registered record.

A titleless citation ("P. W. Higgs, Phys. Rev. Lett. 13, 508 (1964).
doi:...") names its work only through authors, year, container and
coordinates. When every word of the entry, outside its identifier links, is
one of the declared record's own author names or initials, its year, container
names, volume, issue or page numbers, there is no room left in the entry for an
invented title or author: the citation denotes that record. Any unexplained
word, such as a title the parser missed, fails the closure. Dates of issue and
of online publication, a study group named after the authors and a PubMed
number say nothing of a title and are set aside first.
"""

import re
import unicodedata
from collections.abc import Sequence

try:
    from core.parse.authoryear_lexicon import _announced_month_alt

    from .. import sources as _sources
except ImportError:  # direct execution
    from parse.authoryear_lexicon import _announced_month_alt
    from resolve import sources as _sources
from ..word_lists import any_of, word_list


_LINKS = re.compile(
    r"https?://\S+|\bdoi\s*:?\s*10\.\d{4,9}/\S+|\b10\.\d{4,9}/\S+",
    re.IGNORECASE,
)
_PUBMED_ID = re.compile(r"\bpm(?:id|cid)\s*:?\s*(?:pmc)?\d+", re.IGNORECASE)
_CONNECTIVES = frozenset(word_list("title_words", "words_between_fields"))

# A month (or season) is set aside only where it stands against a year.
_MONTH = rf"\b(?:{_announced_month_alt()})\b\.?"
_PERIOD = rf"{_MONTH}(?:\s*[-/\u2013]\s*{_MONTH})?"
_YEAR = r"\b(?:19|20)\d{2}\b"
_DAY = r"\b\d{1,2}(?:st|nd|rd|th)?\b(?![\d:(]|\s*[-:(\u2013])"
_DAY_BEFORE = r"\b\d{1,2}(?:st|nd|rd|th|\.)?\s+"
_ONLINE_DATE = re.compile(
    rf"\b(?:{any_of(word_list('venue_words', 'labels_of_an_online_date'))})\b[\s:,]*"
    rf"(?:{_YEAR}[\s,]+{_PERIOD}(?:\s+{_DAY})?"
    rf"|(?:{_DAY_BEFORE})?{_PERIOD}(?:\s+{_DAY})?[\s,]+{_YEAR}"
    r"|\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{4}\b)",
    re.IGNORECASE,
)
_ONLINE_NOTE = re.compile(
    rf"\b(?:{any_of(word_list('venue_words', 'online_notes_without_a_date'))})\b", re.IGNORECASE,
)
# The month and day of an issue; the year stays, as the record must explain it.
_ISSUE_MONTH = re.compile(
    rf"(?<=\b(?:19|20)\d{{2}})[\s,]+{_PERIOD}(?:\s+{_DAY})?"
    rf"|(?:{_DAY_BEFORE})?{_PERIOD}(?:\s+{_DAY})?[\s,]+(?={_YEAR})",
    re.IGNORECASE,
)
# "; NEOGLU Study Group": capitalised words of two letters or more, so that no
# author with initials is taken for a part of the group's name.
_STUDY_GROUP = re.compile(
    rf"(?:[;,]|\band\b|&)\s*(?:(?:{any_of(word_list('venue_words', 'words_before_a_study_group'))})\s+)?"
    r"(?:(?-i:[A-Z])[\w'\u2019-]+\s+){1,6}?"
    rf"(?:{any_of(word_list('venue_words', 'last_words_of_a_study_group'))})"
    r"(?=\s*(?:[.;,:(\[]|$))",
    re.IGNORECASE,
)


def _without_asides(text: str) -> str:
    """``text`` without online-publication notes, issue months and study groups."""
    for aside in (_ONLINE_DATE, _ONLINE_NOTE, _ISSUE_MONTH, _STUDY_GROUP):
        text = aside.sub(" ", text)
    return text


def _without_pubmed_ids(text: str, record: dict) -> str:
    """``text`` without its PMID and PMCID, unless ``record`` holds another one."""
    def aside(match: re.Match) -> str:
        kind = "pmcid" if match[0].casefold().startswith("pmc") else "pmid"
        known = re.sub(r"\D", "", str(record.get(kind) or ""))
        return " " if not known or known == re.sub(r"\D", "", match[0]) else match[0]
    return _PUBMED_ID.sub(aside, text)


def _tokens(text: object) -> list[str]:
    folded = unicodedata.normalize("NFKD", _sources._norm(str(text or "")))
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    return re.findall(r"[a-z0-9]+", folded)


def _initials(given: object) -> str:
    return "".join(token[0] for token in _tokens(given))


def entry_prints_no_title(
    raw_entry: object, author_names: Sequence[str], containers: Sequence[object],
    numbers: Sequence[object],
) -> bool:
    """Whether an entry prints only its authors and one record's container and numbers.

    A titleless entry's container and coordinates can be parsed as its title,
    leaving nothing to compare them with. ``numbers`` are the record's year,
    volume, issue and page; one printed number may differ (a slip or a page
    range the record lacks). Any other word, such as an invented title the
    parser missed, fails the test.
    """
    if not isinstance(raw_entry, str):
        return False
    container = {token for name in containers for token in _tokens(name)}
    allowed = _CONNECTIVES | {"issue", "pages"} | container
    allowed |= {token for name in author_names for token in _tokens(name)}
    allowed |= {token for number in numbers for token in _tokens(number)}
    tokens = _tokens(_PUBMED_ID.sub(" ", _without_asides(_LINKS.sub(" ", raw_entry))))
    unexplained = [token for token in tokens
                   if token not in allowed and not (len(token) == 1 and token.isalpha())]
    return bool(container.intersection(tokens)) and (
        len(unexplained) <= 1 and all(token.isdigit() for token in unexplained)
    )


def entry_closed_by_record(raw_entry: object, record: dict) -> bool:
    """Whether ``raw_entry`` consists only of ``record``'s own metadata.

    ``record`` holds ``authors`` (dicts with ``family``/``given``), ``year``,
    ``containers`` (full and abbreviated titles), ``volume``, ``issue``,
    ``page`` (a first page, a range, or an article number) and, when known,
    ``pmid`` and ``pmcid``.
    """
    if not isinstance(raw_entry, str) or not isinstance(record, dict):
        return False
    authors = [row for row in record.get("authors") or () if isinstance(row, dict)]
    first_family = _tokens(authors[0].get("family")) if authors else []
    year = str(record.get("year") or "")
    volume = _tokens(record.get("volume"))
    page = _tokens(record.get("page"))
    container_tokens = {
        token for name in record.get("containers") or () for token in _tokens(name)
    }
    if not (first_family and year.isdigit() and len(volume) == 1 and page
            and container_tokens):
        return False

    allowed = set(_CONNECTIVES) | container_tokens | {year} | set(volume)
    allowed.update(_tokens(record.get("issue")))
    allowed.update(page)
    initials = set()
    for row in authors:
        allowed.update(_tokens(row.get("family")))
        allowed.update(_tokens(row.get("given")))
        if _initials(row.get("given")):
            initials.add(_initials(row.get("given")))
    page_end = page[-1] if len(page) > 1 and page[-1].isdigit() else None

    text = _without_pubmed_ids(_without_asides(_LINKS.sub(" ", raw_entry)), record)
    tokens = _tokens(text)
    if not tokens:
        return False

    def explained(token: str) -> bool:
        if token in allowed or token in initials:
            return True
        if len(token) == 1 and token.isalpha():
            return True
        # A printed range may abbreviate its last page: 1823-33 for 1823-1833.
        return bool(page_end and token.isdigit() and len(token) < len(page_end)
                    and page_end.endswith(token))

    if not all(explained(token) for token in tokens):
        return False
    # The entry must open with the record's first author, not another name.
    lead = next((token for token in tokens
                 if not (len(token) == 1 or token in initials)), None)
    if lead not in first_family:
        # "Luca Bianchi": the given names, then at once the surname, no comma between.
        given = set(_tokens(authors[0].get("given")))
        head = [token for token in _tokens(re.split(r"[,;]", text, maxsplit=1)[0]) if len(token) > 1]
        start = next((index for index, token in enumerate(head) if token not in given), len(head))
        if lead not in given or head[start:start + len(first_family)] != first_family:
            return False
    present = set(tokens)
    return (
        year in present and volume[0] in present and page[0] in present
        and bool(present & container_tokens)
    )
