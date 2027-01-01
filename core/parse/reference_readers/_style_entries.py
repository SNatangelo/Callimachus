# core/parse/reference_readers/_style_entries.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title and year boundaries shared by the readers of the citation styles."""

from __future__ import annotations

import re

from ._bylines import Byline
from ._field_utils import _tail_is_journal_shaped, author_fields, field
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

MAX_ENTRY = 2000  # a longer text is no single citation
YEAR = r"(?:18|19|20|21)\d{2}"

_STOP = re.compile(r"(?P<mark>[.?!])\s+(?=\S)")
# A full stop after these does not end a sentence.
_ABBREVIATED = re.compile(
    rf"(?:^|[\s(\-.])(?:[^\W\d_]|{any_of(word_list('reference_words', 'abbreviations_in_styled_entries'))})$")
_CONTAINER_ANCHOR = re.compile(
    r"(?:[Ii]n:?\s|arXiv\b|CoRR\b|(?:arXiv\s)?[Pp]reprint\b|Proceedings\b|Proc\.|Advances\sin\b"
    r"|https?://|doi\b|abs/|\[)"
)
_CONTAINER_END = re.compile(r"[\d,;:(\[]|https?://|$")
# "Title (2nd ed.)", "Title [Preprint]", "Title (arXiv:2302.13971)" and
# "Title (Publisher, 2016)": labels, not title words.
_LABEL = re.compile(
    r"\s*(?:\[[^\[\]]*\]|\((?:arXiv|[Vv]ol|[Vv]ersion|[Pp]p?\.|[Pp]ublication|[Rr]eport|[Dd]octoral"
    r"|[Mm]aster|[Tt]echnical|[Rr]ev|\d+(?:st|nd|rd|th)\s[Ee]d)[^()]*\)"
    rf"|\([^()]*,\s?{YEAR}\))$"
)
# Digits that are never a publication year.
_NOT_A_DATE = re.compile(
    r"https?://\S+|\b(?:arxiv\.org|doi\.org)\S+|\b10\.\d{4,9}/\S+|(?i:arxiv:\s?|abs/)\S+"
    r"|(?<!\d)\d+\s?[–—−‐‑-]+\s?\d+(?!\d)"
    r"|\b(?i:accessed|retrieved|visited\son|last\svisited)\b.*$"
)
_YEAR_TOKEN = re.compile(rf"(?<![\w.:]){YEAR}(?!\w)")


def sentence_title(entry: str, start: int, end: int | None = None) -> tuple[int, int] | None:
    """The span of the one sentence that opens at ``start``, or ``None``.

    The sentence is the title only when what follows it reads as a container
    (an "In ..." or preprint anchor, or a journal or publisher name). Two
    sentences before the container are two readings, never a guess.
    """
    end = len(entry) if end is None else end
    stops = [stop for stop in _STOP.finditer(entry, start, end)
             if stop.group("mark") != "." or not _ABBREVIATED.search(entry[start:stop.start()])]
    if stops:
        stop = stops[0]
        title_end = stop.start() + (stop.group("mark") != ".")
        after = entry[stop.end():end]
        if not _CONTAINER_ANCHOR.match(after):
            container = after[:_CONTAINER_END.search(after).start()].strip(" .")
            if container and not _tail_is_journal_shaped(container):
                return None
            # "Attention? A survey of methods, 2020": the title goes on.
            if stop.group("mark") != "." and any(
                    word[:1].islower() and len(word) > 3 for word in container.split()):
                return None
    else:
        title_end = end
        while title_end > start and entry[title_end - 1] in ". ":
            title_end -= 1
    label = _LABEL.search(entry, start, title_end)
    if label:
        title_end = label.start()
    title = entry[start:title_end]
    if len(title.split()) < 2 or title != title.strip() or "\n" in title:
        return None
    if _CONTAINER_ANCHOR.match(title) or not (title[0].isalnum() and any(c.isalpha() for c in title)):
        return None
    return start, title_end


# What a book entry prints after its own title and before the place and publisher.
_AFTER_BOOK_TITLE = re.compile(
    r"(?:\.\s(?:(?:Translated|Edited)\sby\s|(?:Vol\.|Volume)\s\d|\d+(?:st|nd|rd|th)\sed\.)"
    r"|,\s(?:edited|translated)\sby\s"
    r"|\.\sIn\s(?=[^\r\n]*(?:,\sedited\sby\s|,\s\d+\s?[–—-]\s?\d+)))")


def book_title_end(entry: str, start: int, end: int) -> int:
    """Where the title of a book or chapter ends inside ``entry[start:end]``."""
    cut = _AFTER_BOOK_TITLE.search(entry, start, end)
    return cut.start() if cut else end


def quoted_title(entry: str) -> tuple[int, tuple[int, int], int] | None:
    """(opening mark, title span, end of the quotation) of the only quoted title."""
    for opening, closing in (("“", "”"), ('"', '"')):
        start = entry.find(opening)
        if start < 0:
            continue
        stop = entry.find(closing, start + 1)
        if stop < 0 or opening in entry[start + 1:stop] or opening in entry[stop + 1:]:
            return None
        title_start, title_end = start + 1, stop
        if entry[title_end - 1] in ".,":
            title_end -= 1
        title = entry[title_start:title_end]
        if not title or title != title.strip() or "\n" in title:
            return None
        return start, (title_start, title_end), stop + 1
    return None


def container_year(entry: str, start: int) -> tuple[int, int] | None:
    """The span of the only year printed after ``start``, or ``None``.

    Identifiers, page ranges and access dates are not years. A year printed
    twice ("ICML 2017 ..., 2017") is one value; two values are no reading.
    """
    text = _NOT_A_DATE.sub(lambda match: "#" * len(match.group(0)), entry[start:])
    years = list(_YEAR_TOKEN.finditer(text))
    if not years or len({year.group(0) for year in years}) != 1:
        return None
    return start + years[-1].start(), start + years[-1].end()


def byline_fields(entry: str, byline: Byline, reader: str) -> dict:
    """The fields an author list gives: a list before "et al." is never a full one."""
    fields = {
        "leading_authors" if byline.truncated else "authors": author_fields(entry, byline.names, reader),
    }
    if byline.surname is not None:
        surname, start, end = byline.surname
        fields["first_author"] = field(surname, entry, start, end, reader + ":first-author-surname")
    return fields


def style_record(entry: str, reader: str, version: str, byline: Byline,
                 title: tuple[int, int], year: tuple[int, int]) -> dict:
    fields = byline_fields(entry, byline, reader)
    fields["title"] = field(entry[slice(*title)], entry, *title, reader)
    fields["year"] = field(int(entry[slice(*year)]), entry, *year, reader)
    return {"reader": reader, "version": version, "status": "parsed", "fields": fields, "conflicts": []}
