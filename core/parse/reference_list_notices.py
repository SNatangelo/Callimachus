#!/usr/bin/env python3
# core/parse/reference_list_notices.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What the reader is told when a numbered reference list was not read, or not matched.

A document can hold one numbered list per chapter or appendix, each starting from 1.
Parse reads the last list, or the lists headed "References for Chapter 1"; every other
list stays in the body, and its [1] can then point to another list's work.  Nothing here
changes the text, the references or the links: each notice only says what happened.  Two
cases stop the document instead: see _refuse_a_lone_reference and _list_below.

A list is looked for under a references heading and right below the list that was read; for a
notice only, also directly under "Included studies", "Further reading" and the like: see
_other_lists, which says nothing when in doubt.  Lists without numbers are not looked for.

Six kinds, all plain JSON (they are stored as such):
  not_read      a list left in the body: {heading, opening, after}
  read_together a list read as the continuation of the one before it: a TeX file whose lists
                are typed by hand is read from its references heading to its end.  The same fields
  not_linked    citations that could not be linked to any of the lists that were read, and
                how many: {count, lists}.  The cause is not known: a chapter or appendix
                heading can be missing, named otherwise, or joined with the text below it
  text_in_list  text with citations read as part of a list's last entry: {list, opening}
  by_order      works that a TeX file cites by a key, above a list typed by hand: nothing says
                which entry a key names, so the first one cited was linked to entry 1, and so on.
                How many, and the first of them with its entry: {count, cite, opening}
  joined        numbered lines read as part of the entry above them, though they look like entries:
                how many, and the first of them with the number of that entry: {count, number, opening}
"""

from __future__ import annotations

import heapq
import itertools
import os
import re

try:
    from core.parse import reference_coverage
    from core.parse.biblio.list_heading import (has_section_number, is_list_heading,
                                                is_one_reference_heading, is_other_list_heading,
                                                is_plain_heading)
    from core.parse.biblio.numbering import _REF_ENTRY_NUM_RE, _entry_num
    from core.parse.biblio.scoped import _explicit_scope_heading
    from core.parse.manuscript_input import CitationMarkersLost, CitationsWithoutList
    from core.parse.biblio.two_lists import first_words, two_lists_from_one
    from core.parse.manuscript_claims import _display
except ImportError:  # direct file execution
    import reference_coverage
    from biblio.list_heading import (has_section_number, is_list_heading,
                                     is_one_reference_heading, is_other_list_heading,
                                     is_plain_heading)
    from biblio.numbering import _REF_ENTRY_NUM_RE, _entry_num
    from biblio.scoped import _explicit_scope_heading
    from manuscript_input import CitationMarkersLost, CitationsWithoutList
    from biblio.two_lists import first_words, two_lists_from_one
    from manuscript_claims import _display
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list

KEY = "reference_list_notices"
_FIELDS = {
    "not_read": {"heading": str, "opening": str, "after": str},
    "read_together": {"heading": str, "opening": str, "after": str},
    "not_linked": {"count": int, "lists": str},
    "text_in_list": {"list": str, "opening": str},
    "by_order": {"count": int, "cite": str, "opening": str},
    "joined": {"count": int, "number": int, "opening": str},
}
_MAY_BE_EMPTY = {"after"}

# None of the expressions may look back over a run of the characters it reads: a document can
# hold one line of any length (see _LINE too).
_SUP_RE = re.compile(r"⟦SUP:([^⟦⟧]*)⟧")
_SENTINEL_RE = re.compile("\ue000([^\ue000\ue001]*)\ue001")  # provenance/markers.py
_RAISED = str.maketrans("0123456789-–", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁻")


_LABEL_RE = re.compile(
    r"\s*(?:⟦SUP:(\d{1,3})⟧|\[(\d{1,3})\]\.?|\((\d{1,3})\)|(\d{1,3})(?:[.):]|(?=\s|$|[A-Z]\.)))\s*(.*)")
_YEAR_RE = re.compile(r"(?<!\d)(?:1[5-9]|20)\d\d(?!\d)")
# An entry opens with who wrote it: "Alfaro JM", "Alfaro, J.", "J. M. Alfaro", or a name of
# several capital words ("World Health Organization.", "Maria Rossi,").
_UP = "A-ZÀ-ÖØ-ÞĀ-ɏΑ-ΩА-Я"
_NAME = rf"[{_UP}][\w'’¨´`ˆ˜¸-]{{1,40}}"
_INITIALS = rf"[{_UP}]\.?(?:[ -]?[{_UP}]\.?){{0,3}}(?![\w'’])"
_OF = rf"(?:(?:{any_of(word_list('name_particles', 'list_notices'))})\s){{0,3}}"
_PERSON = (
    rf"(?:{_OF}{_NAME}(?:\s{_NAME}){{0,2}},?\s{_INITIALS}"
    rf"|[{_UP}]\.(?:[ -]?[{_UP}]\.){{0,3}}\s?{_OF}{_NAME})")
_FULL_NAME = rf"{_NAME}(?:\s(?:{_NAME}|[{_UP}]\.?)){{1,4}}"
_AUTHOR_RE = re.compile(
    rf"\W{{0,4}}(?:{_PERSON}"
    rf"|{_NAME}(?:\s(?:{_NAME}|[{_UP}]\.?|of|for|and|the|on|in|di|del|della|e|de|des|la|für|der|und|et|y|&)){{1,9}}\s?[.,:(])")
_AUTHORS_RE = re.compile(
    rf"\W{{0,4}}(?:{_PERSON}|{_FULL_NAME})\s?(?:[,;]\s?(?:(?:and|&|et|und|y|e)\s)?|(?:and|&|et|und|y|e)\s)"
    rf"(?:{_PERSON}|{_FULL_NAME}|al\b)")
_IDENTIFIER_RE = re.compile(r"\b10\.\d{4,9}/\S|https?://|\barXiv:|\bPMID\b|\bISBN\b", re.I)
# Where the work stands in its source: volume and pages, publisher, proceedings.  A year with
# "5 (12%)" or "12(3) records" is not one.
_PLACE_IN_SOURCE_RE = re.compile(
    r"\d\s?\([^()]{1,20}\)\s?[:,;]\s?(?:pp?\.\s?)?[A-Za-z]{0,2}\d"
    r"|;\s?[A-Za-z]?\d{1,4}\s?(?:\([^()]{1,20}\)\s?|[Ss]uppl[^:;]{0,8})?:\s?[A-Za-z]{0,3}\d"
    r"|\d[,:]\s?(?:pp?\.\s?)?[A-Za-z]{0,2}\d{1,6}\s?[-–]\s?[A-Za-z]{0,2}\d"
    r"|\d,\s?[A-Za-z]?\d{1,6}\s?\((?:19|20)\d\d\)"
    r"|\b(?:pp?|[Vv]ol|S)\.\s?\d"
    r"|[^\W\d_]:\s?[A-Z][^;:\d]{2,60}[;,]\s?(?:19|20)\d\d"
    r"|\b(?:Press|Publish\w{1,9}|Verlag|Editor[ei]|Elsevier|Springer|Wiley|Proceedings|Proc\.|Conference|[Tt]hesis)")
_CITATION_RE = re.compile(
    r"\[\s*\d{1,3}(?:\s*[,–-]\s*\d{1,3})*\s*\](?=[\s.,;:)]|$)"
    r"|(?:(?<=[^\W\d_]{3})|(?<=[.,;)]))⟦SUP:\d[\d,–-]*⟧")
_WAIT_LINES = 3     # what may stand between a heading and its first entry
_ENTRY_LINES = 10   # the longest wrapped entry, and the longest gap between two entries
_LINE_IS_PARAGRAPH = {"docx", "html"}  # formats whose text holds one paragraph per line
_LINE = 2000        # as much of a line as is looked at: headings and entries are shorter


def _raised(line: str) -> str:
    return _SUP_RE.sub(lambda m: m.group(1).translate(_RAISED), line)


def _quoted(line: str, limit: int = 60) -> str:
    return first_words(_raised(line), limit)


def _is_reference(entry: str) -> bool:
    """Who wrote it, and where it can be found: a year alone, or a percentage, is neither."""
    return bool(_AUTHOR_RE.match(entry) and (
        _IDENTIFIER_RE.search(entry)
        or (_YEAR_RE.search(entry)
            and (_PLACE_IN_SOURCE_RE.search(entry) or _AUTHORS_RE.match(entry)))))


def _is_surely_a_reference(entry: str) -> bool:
    """Enough to stop a document: two names and a year, which a sentence can hold too, are not."""
    return bool(_AUTHOR_RE.match(entry) and _YEAR_RE.search(entry)
                and (_PLACE_IN_SOURCE_RE.search(entry) or _IDENTIFIER_RE.search(entry)))


# The shape of a reference is read in small steps: one expression over a whole entry can take
# hours on a long author list.
_SHAPE = 1000       # as much of an entry as is looked at
_PERSON_RE = re.compile(rf"\W{{0,4}}(?!(?:Figure|Table|Appendix|Box|File|Annex)\b){_PERSON}")
_PIECE_RE = re.compile(rf"(?:(?:and|&)\s)?(?:{_PERSON}|{_OF}{_NAME}(?:\s{_NAME}){{0,2}}|{_INITIALS}|et\sal)\.?")
_PIECE_BREAK_RE = re.compile(r"[,;]|\s(?=(?:and|&)\s)")
_AUTHORS_END_YEAR_RE = re.compile(r"(?:\((?:1[5-9]|20)\d\d[a-z]?\)[.,:]?|(?<=,)\s(?:1[5-9]|20)\d\d[a-z]?\.)")
_AUTHORS_END_RE = re.compile(r"[.:](?=\s)")
_LEADING_INITIAL_RE = re.compile(rf"(?:^|[,;&.]|\sand)\s?[{_UP}]$")  # "B. Benson": the stop is not the end
# A title can open in lower case ("mRNA") and hold an abbreviation ("E. coli").
_TITLE_RE = re.compile(rf"\s*[\"'“‘«]?(?=[{_UP}0-9]|[a-z]{{0,3}}[{_UP}0-9])")
_TITLE_END_RE = re.compile(rf"(?<!\b[{_UP}])[.?!](?=\s|$)|[\"'”’»](?=[,.])")
# What follows the title begins with the name of the source, without digits, and right after it
# stands: a year, a semicolon and the volume; or a volume with a range of pages, or with an issue
# and an article number, which END the entry.  A year is not a volume, two years are not pages,
# and "2:1" or "2, p. 4" is neither.
_SOURCE_NAME_RE = re.compile(rf"[\s\"'”’»,.]{{0,6}}(?:In:?\s)?(?P<name>[a-z]?[{_UP}][^\d%=<>|]{{0,100}})")
_NOT_SOURCE_RE = re.compile(r"\b(?:Table|Figure|Box|Appendix|Page)s?\W{0,3}(?:pp?\.\s?)?$")
_YEAR_VOLUME_RE = re.compile(
    r"(?:19|20)\d\d(?:\s[A-Z][a-z]{2,8}\.?(?:\s\d{1,2})?)?\s?;\s?[A-Za-z]?\d{1,4}\s?"
    r"(?:\([^()%]{1,20}\)|(?:[Ss]uppl[^:;\d]{0,8}\d{0,3})?:\s?[A-Za-z]{0,3}\d)")
_VOLUME_PAGES_RE = re.compile(
    r"(?:(?:19|20)\d\d,\s?(?=\d{1,4}\s?:))?"  # "2011, 30:377-399"
    r"(?!(?:19|20)\d\d(?!\d))[A-Za-z]?\d{1,4}(?:\s?(?P<issue>\([^()%]{1,20}\)|,\s?no\.\s?\d{1,4})\s?[:,;]|\s?[:,])"
    r"\s?(?:pp?\.\s?)?(?:(?!(?:19|20)\d\d\s?[-–]\s?(?:19|20)\d\d)"
    r"[A-Za-z]{0,2}\d{1,6}\s?[-–]\s?[A-Za-z]{0,2}\d{1,6}|(?(issue)[A-Za-z]{0,2}\d{3,9}|(?!)))"
    r"(?=[^\w%]*(?:(?:19|20)\d\d[a-z]?[^\w%]*)?$)")
_PUBLISHER_RE = re.compile(
    rf"\b(?:{any_of(word_list('reference_words', 'publishers_and_venues_in_list_notices'))})\b")


def _are_authors(block: str) -> bool:
    pieces = (piece.strip() for piece in _PIECE_BREAK_RE.split(block))
    return all(len(piece) <= 80 and _PIECE_RE.fullmatch(piece) for piece in pieces if piece)


def _title_and_rest(entry: str) -> tuple[str, str] | None:
    """The title and what follows it, when authors with initials stand before the title."""
    entry = entry[:_SHAPE]
    first = _PERSON_RE.match(entry)
    if not first:
        return None
    year = _AUTHORS_END_YEAR_RE.search(entry, first.end())
    end = year if year and _are_authors(entry[:year.start()].rstrip(" ,")) else None
    if end is None:
        end = next((stop for stop in _AUTHORS_END_RE.finditer(entry)
                    if not _LEADING_INITIAL_RE.search(entry, max(stop.start() - 6, 0), stop.start())), None)
        if end is None or not _are_authors(entry[:end.start()]):
            return None
    opening = _TITLE_RE.match(entry, end.end())
    closing = _TITLE_END_RE.search(entry, opening.end()) if opening else None
    if not closing or not 3 <= closing.start() - opening.end() <= 300:
        return None
    return entry[opening.end():closing.start()], entry[closing.end():]


def _full_reference(entry: str) -> bool:
    """The whole shape of a reference: who, what, and after the title where it appeared."""
    found = _title_and_rest(entry)
    if not found or not _YEAR_RE.search(entry):
        return False
    if _IDENTIFIER_RE.search(found[1]):
        return True
    source = _SOURCE_NAME_RE.match(found[1])
    return bool(source and not _NOT_SOURCE_RE.search(source["name"]) and (
        _PUBLISHER_RE.search(source["name"])
                            or _YEAR_VOLUME_RE.match(found[1], source.end())
                            or _VOLUME_PAGES_RE.match(found[1], source.end())))


_ORGANISATION_RE = re.compile(rf"\W{{0,4}}{_NAME}\s?[.,:(]")


def _is_nearly_a_reference(entry: str) -> bool:
    """Also one word for its author, "Eurostat.", which opens many notes too."""
    return _is_surely_a_reference(entry) or bool(
        _ORGANISATION_RE.match(entry) and _YEAR_RE.search(entry)
        and (_PLACE_IN_SOURCE_RE.search(entry) or _IDENTIFIER_RE.search(entry)))


# "NICE. ..." or "London: Heart Press; ...", not the "Preparation: ..." of a step.
_NAMED_SOURCE_RE = re.compile(rf"\W{{0,4}}{_NAME}\s?(?:[.,(]|:[^.]*;)")


def has_year_or_address(entry: str) -> bool:
    return bool(_YEAR_RE.search(entry) or _IDENTIFIER_RE.search(entry))


def looks_like_a_source(entry: str) -> bool:
    """Weak evidence, enough to tell the reader: a name before the title, a year or an address."""
    name = _AUTHOR_RE.match(entry) or _NAMED_SOURCE_RE.match(entry)
    return bool(name and entry[name.end():].strip()) or has_year_or_address(entry)


def _numbers(entry: str) -> frozenset[str]:
    return frozenset(re.findall(r"\d{2,}", entry))


def _same_work(one: frozenset[str], other: frozenset[str]) -> bool:
    """A translated entry keeps its year, volume and pages."""
    common = len(one & other)
    return bool(common) and (
        one == other or (common >= 2 and common * 10 >= 6 * min(len(one), len(other))))


def _may_be_same_work(one: str, other: str) -> bool:
    """Also when the two entries are written in different styles, one with fewer numbers."""
    if _same_work(_numbers(one), _numbers(other)):
        return True
    words = [set(re.findall(r"[^\W\d_]{4,}", entry.casefold())) for entry in (one, other)]
    return len(words[0] & words[1]) * 2 >= min(map(len, words))


def _without_label(entry: str) -> str:
    label = _LABEL_RE.match(entry)
    return label.group(5) if label else entry


def _squash(text: str) -> str:
    return re.sub(r"\W+", "", text)


def _is_broken(lines: list[str], following: str, width: int) -> bool:
    """Whether a paragraph goes on after these lines, the last one broken where the next word
    did not fit.

    The word must be too long for the longest line around it; after a full stop for *width*
    too, that of the whole text.  A full stop below the year is taken as the end."""
    line = lines[-1]
    reach = len(line) + len("1. ") + 1 + len(following.partition(" ")[0])
    around = max(map(len, [*lines, following]))
    closed = re.search(r"[.!?][\"'”’»)\]]*$", line)
    if closed and any(map(_YEAR_RE.search, lines)):
        return False
    return reach > max(around, width if closed else 0)


class _List:
    def __init__(self, heading: str, after: str, line: int, fmt: str, width: int):
        self.heading, self.after, self.line = heading, after, line
        self.fmt, self.width = fmt, width
        self.entries: list[tuple[int, list[str]]] = []
        self.waiting = _WAIT_LINES
        self.entry_open = False
        self.gap = 0

    def take(self, line: str, number: int | None, text: str) -> bool:
        """Read one more line; False when it cannot belong to this list."""
        if not self.entries:
            if number == 1:
                self.entries, self.entry_open = [(1, [text])], True
                return True
            self.waiting -= 1
            return self.waiting > 0
        last, words = self.entries[-1]
        if number is not None and last < number <= last + 3:
            self.entries.append((number, [text]))
            self.entry_open, self.gap = True, 0
        elif self.entry_open and len(words) < _ENTRY_LINES:
            words.append(line)
        else:
            self.gap += 1
            return self.gap <= _ENTRY_LINES
        return True

    def paragraph(self, index: int) -> str:
        """The entry without the text below it, which ``take`` can hold too.

        Word and HTML have one paragraph per line.  Elsewhere an entry ends where the next one
        opens or at an empty line; a PDF, or a text without empty lines, shows neither below the
        last one, so it takes one more line only while it is not a clear reference and its line
        looks broken.  Cut too early it gives weaker evidence: told, but the run goes on."""
        lines = self.entries[index][1]
        if self.fmt in _LINE_IS_PARAGRAPH:
            return lines[0]
        end = len(lines) if index + 1 < len(self.entries) else 1
        while (end < len(lines) and not _is_surely_a_reference(" ".join(lines[:end]))
               and _is_broken(lines[:end], lines[end], self.width)):
            end += 1
        return " ".join(lines[:end])

    def notice(self, read: dict[int, frozenset[str]], kind: str, clear: bool = False,
               cited: bool = False) -> dict | None:
        """Told only when it opens with 1, 2, 3, each a reference; a shorter list needs all it has.

        ``clear`` when the caller has found the first ones clear enough; ``cited`` when the text
        cites a number that only this list has, and it is told whatever it holds."""
        entries = [(number, " ".join(words)) for number, words in self.entries]
        real = [_is_reference(text) for _number, text in entries]
        first = [number for number, _text in entries[:3]]
        if not cited and (first not in ([1], [1, 2], [1, 2, 3]) or not (
                clear or (all(real[:3]) and sum(real) * 2 >= len(real)))):
            return None
        same = sum(_same_work(_numbers(self.paragraph(index)), read.get(number, frozenset()))
                   for index, (number, _text) in enumerate(entries))
        if same * 2 > len(entries) and not cited:
            return None  # the list that was read, printed again or in another language
        return {"kind": kind, "heading": _quoted(self.heading, 100),
                "opening": _quoted(entries[0][1]), "after": _quoted(self.after)}


def _find_lists(text: str, word_numbers, fmt: str, *, one_reference: bool = False,
                other: bool = False) -> list[_List]:
    """What follows each references heading; the lists may be empty.

    With ``one_reference`` also what follows "Reference".  With ``other``, what follows the
    titles of other lists of works instead, where any other title before entry 1 closes it."""
    word_numbers = {_squash(text): number for text, number in (word_numbers or {}).items()}
    found: list[_List] = []
    current, previous = None, ""
    lines = text.split("\n")
    width = heapq.nlargest(2, map(len, lines))[-1]  # an entry can be the longest line
    for index, whole in enumerate(lines):
        if any("table" in name for name in _SENTINEL_RE.findall(whole)):
            continue
        whole = _SENTINEL_RE.sub("", whole).strip()
        line = whole[:_LINE]
        if not line:
            if current is not None:
                current.entry_open = False
            continue
        if line.isdigit():
            continue  # a page number
        if (is_other_list_heading(line) if other
                else is_list_heading(line) or (one_reference and is_one_reference_heading(line))):
            current = _List(line, previous, index, fmt, width)
            found.append(current)
        elif current is not None:
            label = _LABEL_RE.match(line)
            number = next((int(g) for g in label.groups()[:4] if g), None) if label else None
            entry = label.group(5) if label else line
            if number is None and word_numbers:
                number = word_numbers.get(_squash(whole))
            closed = other and (is_list_heading(line)  # where lists_not_read looks
                                or (not current.entries and number is None and is_plain_heading(line)))
            if closed or _explicit_scope_heading(line) or not current.take(line, number, entry):
                current = None
        previous = line
    return found


def lists_not_read(text: str, read: dict[int, str], word_numbers=None, kind="not_read",
                   *, fmt: str = "") -> list[dict]:
    """The numbered lists that restart from 1 under a references heading of their own.

    ``read`` holds the entries that were read, by the number the text cites;
    ``word_numbers`` the numbers Word prints before paragraphs that do not hold them;
    ``fmt`` the format, which tells whether a line is a paragraph."""
    by_number = {number: _numbers(entry) for number, entry in read.items()}
    return [notice for notice in (
        item.notice(by_number, kind) for item in _find_lists(text, word_numbers, fmt)) if notice]


def _first_word(entry: str) -> str:
    """The surname, in the styles that open with it or with initials."""
    found = re.search(r"[^\W\d_]{2,}", entry)
    return found.group().casefold() if found else ""


def _were_read(entries: list[str], read: dict[int, str]) -> bool:
    """Whether every entry is a work that was read: annotated or in another style, it has the
    same first author, year and whole title."""
    works: dict[tuple[str, str], list[str]] = {}  # by surname and year
    for entry in map(_without_label, read.values()):
        for year in set(_YEAR_RE.findall(entry)):
            works.setdefault((_first_word(entry), year), []).append(entry)
    for entry in entries:
        name, found = _first_word(entry), _title_and_rest(entry)
        same = [work for year in set(_YEAR_RE.findall(entry)) for work in works.get((name, year), [])]
        if len(same) > 50:  # too many to compare: in doubt, say nothing
            continue
        if found:  # between stops or quotes, so that a part of a longer title is not it
            words = r"\W+".join(re.findall(r"\w+", found[0]))
            title = re.compile(rf"(?:[.)?!\"'“‘«]:?|\d{{4}}[a-z]?[.,:])\s*{words}(?=\s*(?:[.?!\"'”’»]|,\s|$))", re.I)
            if not any(map(title.search, same)):
                return False
        elif not any(_squash(entry).casefold() in _squash(work).casefold() for work in same):
            return False
    return True


def _other_lists(body: str, read: dict[int, str], word_numbers, fmt: str) -> list[dict]:
    """The numbered lists from 1 directly under a title as "Included studies".

    Findings, steps and tables stand there too: at least two of the first three entries, or
    the only one, need the whole shape of a reference.  A list of works that were all read
    is not told."""
    by_number = {number: _numbers(entry) for number, entry in read.items()}
    found = []
    for item in _find_lists(body, word_numbers, fmt, other=True):
        entries = [item.paragraph(index) for index in range(len(item.entries))]
        fits = list(map(_full_reference, entries[:3]))
        if (all(fits) or sum(fits) >= 2) and not _were_read(entries, read):
            notice = item.notice(by_number, "not_read", clear=True)
            found += [notice] if notice else []
    return found


def _first_places(claims: list, text: str) -> tuple[int, int]:
    """Where *text*, without spaces, first cites 1, and where it first cites another number.

    Lines without a full stop are one sentence, which can start above a heading and end below
    it: 1 is placed at its end, and another number where its digits are first printed (at the
    start if they are written in another way), so that in doubt nothing is stopped.
    A sentence that is not found there, or is too short to be looked for, counts only for the
    other numbers, from the last sentence found before it."""
    one = other = len(text) + 1
    last = 0
    for claim in sorted(claims, key=lambda claim: claim["parser_sentence_index"]):
        shown = _display(claim["sentence"])
        sentence = _squash(shown)
        start = -1
        if len(sentence) >= 12:  # a bare "[1]" is found anywhere
            start = text.find(sentence, last)
            if start >= 0:
                last = start
            else:
                start = text.find(sentence)
        if start >= 0 and 1 in claim["marker_numbers"]:
            one = min(one, start + len(sentence))
        others = [str(number) for number in claim["marker_numbers"] if number != 1]
        if others and start >= 0:
            printed = re.search(rf"(?<!\d)(?:{'|'.join(others)})(?!\d)", shown)
            start += len(_squash(shown[:printed.start()])) if printed else 0
        if others:
            other = min(other, start if start >= 0 else last)
    return one, other


def _refuse_a_lone_reference(body: list[str], cut: int, read: dict[int, str], claims: list,
                             word_numbers, fmt: str) -> None:
    """Stop a text that cites 1 above a list of one reference, when a longer list was read.

    That [1] was linked to entry 1 of the longer list, and the sentence would get a verdict
    on a work it does not cite.  Not when the text above also cites another number: one
    reference cannot serve it, so those citations are more likely to mean the longer list.
    *cut* is the line of *body* where that list was read.  With weaker evidence the notice is
    enough.  The heading can be "Reference" too, but then nothing is told without a stop."""
    if 1 not in read or len(read) < 2 or not any(1 in claim["marker_numbers"] for claim in claims):
        return
    first = _without_label(read[1])
    ends = None  # where each line ends in the text without spaces, once it is needed
    for item in _find_lists("\n".join(body[:cut]), word_numbers, fmt, one_reference=True):
        if len(item.entries) != 1 or has_section_number(item.heading):
            continue
        entry = item.paragraph(0)
        if not _is_surely_a_reference(entry) or _may_be_same_work(entry, first):
            continue
        if ends is None:
            tight = [_squash(_display(line)) for line in body]
            ends = [0, *itertools.accumulate(map(len, tight))]
            one, other = _first_places(claims, "".join(tight))
        if one <= ends[item.line] <= other:
            raise two_lists_from_one(_raised(entry), _raised(first))


def _list_below(tail: list[str], read: dict[int, str], heading: str, word_numbers, fmt: str) -> list[dict]:
    """A second list, without a heading of its own, right below the list that was read.

    ``tail`` is the text below the last entry that was read.  It opens with entry 1, or with
    one sentence and then entry 1; below a heading of another kind nothing is said here (see
    _other_lists).  Two or more references from 1 with nothing before them, the
    first three all clear, stop the document, as they do below a list of four entries or fewer,
    whose end is not looked for; with weaker evidence the list is told as not read, and two
    clear references are enough whatever follows them."""
    lines = [line for line in (_SENTINEL_RE.sub("", line).strip() for line in tail)
             if line and not line.isdigit()][:2]
    if not lines or not read:
        return []
    between = ""
    if not _opens_with_one(lines[0], word_numbers):
        between = lines[0]
        if not (between.endswith(".") and len(between.split()) >= 4
                and _opens_with_one(lines[-1], word_numbers)):
            return []
    below = _find_lists("\n".join(["References", *tail]), word_numbers, fmt)[0]
    below.heading, below.after = heading, between or read[max(read)]
    entries = [below.paragraph(index) for index in range(len(below.entries[:3]))]
    sure = list(map(_is_surely_a_reference, entries))
    clear = len(entries) > 1 and sure[0] and _is_nearly_a_reference(entries[1])
    notice = below.notice(
        {number: _numbers(entry) for number, entry in read.items()}, "not_read", clear=clear)
    if notice is None or (len(entries) == 1 and not sure[0]):
        return []
    if not between and 1 in read and min(len(entries), len(read)) > 1 and all(sure):
        raise two_lists_from_one(_raised(_without_label(read[1])), _raised(entries[0]))
    return [notice]


def _opens_with_one(line: str, word_numbers) -> bool:
    label = _LABEL_RE.match(line[:_LINE])
    return ("1" in label.groups()[:4]) if label else (word_numbers or {}).get(line) == 1


def _lists_read_together(biblio: str, references: list, fmt: str) -> list[dict]:
    """The lists after the first in the text that was read as one bibliography."""
    first: dict[int, str] = {}
    twice = False
    for reference in references:
        twice |= reference["ref_number"] == 1 and 1 in first
        first.setdefault(reference["ref_number"], reference.get("raw_entry") or "")
    return lists_not_read(biblio, first, kind="read_together", fmt=fmt) if twice else []


def _typed_lists_below(tail: list[str], missing: set[int], read: dict[int, str], heading: str,
                       fmt: str) -> list[dict]:
    """The lists of a TeX or Markdown file that start again from 1 below its references.

    Its format handler puts them back in the body.  Books and web pages without a year are
    told too, under any heading: nothing else says that they are not references.  In a Markdown
    file a list without a heading, and no longer than the one that was read, is judged by
    ``_list_below``, as the same text in a .txt file.  A list with a number of ``missing`` is
    always told: the text cites it, and no reference has it."""
    lists: list[_List] = []
    current, above = None, heading
    width = heapq.nlargest(2, map(len, tail))[-1]
    for index, line in enumerate(tail):
        line = _SENTINEL_RE.sub("", line).strip()[:_LINE]
        if not line:
            if current is not None:
                current.entry_open = False
            continue
        label = _LABEL_RE.match(line)
        number = next((int(g) for g in label.groups()[:4] if g), None) if label else None
        if number == 1:
            current = _List(above, read[max(read)], index, fmt, width)
            lists.append(current)
        elif label is None and not (current and current.entry_open) and _quoted(line):
            above = line
        if current is not None and not current.take(line, number, label.group(5) if label else line):
            current = None
    by_number = {number: _numbers(entry) for number, entry in read.items()}
    found = []
    for item in lists:
        entries = [item.paragraph(index) for index in range(len(item.entries))]
        cited = any(number in missing for number, _words in item.entries)
        longer = item.entries[-1][0] > max(read)
        # One work among notes is enough: it is not checked, and nothing else says so.
        if cited or ((fmt == "latex" or item.heading != heading or longer) and (
                sum(map(looks_like_a_source, entries)) * 2 > len(entries)
                or any(map(_is_reference, entries)))):
            notice = item.notice(by_number, "not_read", clear=True, cited=cited)
            found += [notice] if notice and notice["opening"] else []
    return found


def _list_name(block: dict) -> str:
    if block["scope"] is None:  # the list of the whole document, after the others
        return _quoted(_SENTINEL_RE.sub("", block["heading"]).strip(" #*_:"))
    return f"{block['kind'].capitalize()} {block['label']}"


def text_in_lists(blocks: list[dict]) -> list[dict]:
    """The lists whose last entry goes on into text that cites: the end was not seen."""
    found = []
    for block in blocks:
        if block["scope"] is None:
            continue
        lines = _SENTINEL_RE.sub("", block["text"]).split("\n")
        last = start = None
        for index, line in enumerate(lines):
            label = _REF_ENTRY_NUM_RE.match(line)
            if label and (last is None or last < _entry_num(label) <= last + 3):
                last, start = _entry_num(label), index
        if start is None:
            continue
        rest = "\n".join(lines[start + 1:])
        citations = [
            m for m in _CITATION_RE.finditer(rest)
            # "2016;352 [1]: 20-29" prints an issue number in brackets.
            if not (rest[m.end():m.end() + 1] == ":"
                    and rest[max(0, m.start() - 9):m.start()].rstrip()[-1:].isdigit())
            and len(re.findall(r"\b[a-zà-ÿ]{2,}\b", rest[max(0, m.start() - 120):m.start()])) >= 4]
        if citations:
            first = citations[0].start()
            line = rest[rest.rfind("\n", 0, first) + 1:].split("\n", 1)[0]
            found.append({"kind": "text_in_list", "list": _list_name(block), "opening": _quoted(line[:_LINE])})
    return found


def _linked_by_order(extract_meta: dict, read: dict[int, str]) -> list[dict]:
    r"""The \cite keys that only their order links to an entry (see extractors/tex_typed_keys.py)."""
    if set((extract_meta.get("bib_source") or "bib NOT found").split(",")) != {"bib NOT found"}:
        return []  # \bibitem and .bib say which entry a key names
    by_order = sorted((number, key) for key, number in (extract_meta.get("unknown_cite_keys") or {}).items()
                      if number in read)
    if not by_order:
        return []
    number, key = by_order[0]
    return [{"kind": "by_order", "count": len(by_order), "cite": _quoted(f"\\cite{{{key}}}"),
             "opening": _quoted(read[number].strip().split("\n", 1)[0])}]


def keep_notices(extract_meta, body: str, biblio: str, references: list, blocks, without_scope,
                 claims: list, cut_debug: dict, *, numeric: bool, fmt: str) -> None:
    """Put the notices of this manuscript in *extract_meta*; leave no key when none.

    Only where the text cites by number: elsewhere a second list cannot be confused.
    ``without_scope`` is what the numeric scheme left without an entry; ``cut_debug`` tells
    where the heading of the list that was read stood in *body*."""
    heading = cut_debug.pop("heading", "").strip()
    cut = cut_debug.get("cut_line_index")
    word_numbers = extract_meta.pop("word_list_numbers", None)
    missing = extract_meta.pop("_typed_lists_below", None)
    joined = extract_meta.pop("_joined_entries", None)
    if not numeric or not references:
        return
    read = {} if blocks else {r["ref_number"]: r.get("raw_entry") or "" for r in references}
    numbers_given_here = (extract_meta.get("unknown_cite_keys") or {}).values()  # TeX: \cite{key}
    if cut is not None and 1 not in numbers_given_here:
        _refuse_a_lone_reference(body.split("\n"), cut, read, claims, word_numbers, fmt)
    notices = lists_not_read(body, read, word_numbers, fmt=fmt)
    if heading and not blocks:
        notices += _list_below(body.split("\n")[cut:], read, heading, word_numbers, fmt)
        if missing is not None:
            told = {notice["opening"] for notice in notices}
            notices += [notice for notice in _typed_lists_below(
                body.split("\n")[cut:], missing, read, heading, fmt) if notice["opening"] not in told]
    if not blocks:
        notices += _lists_read_together(biblio, references, fmt)
    else:
        if without_scope:
            names = [_list_name(block) for block in blocks]
            notices.append({"kind": "not_linked", "count": without_scope["count"],
                            "lists": ", ".join(names[:6]) + (", …" if len(names) > 6 else "")})
        notices += text_in_lists(blocks)
    # Last: a refusal quotes the first three, and these must not push the others out.
    told = {notice.get("opening") for notice in notices}
    notices += [notice for notice in _other_lists(body, read, word_numbers, fmt)
                if notice["opening"] not in told]
    if fmt == "latex":
        notices += _linked_by_order(extract_meta, read)
    if joined and not blocks and _quoted(joined["opening"][:_LINE]):
        notices.append({"kind": "joined", **joined, "opening": _quoted(joined["opening"][:_LINE])})
    if notices:
        extract_meta[KEY] = notices


def checked(notices) -> list[dict]:
    """The notices when every one is well formed; ValueError otherwise."""
    if type(notices) is not list:
        raise ValueError("reference list notices must be a list")
    for notice in notices:
        kind = notice.get("kind") if type(notice) is dict else None
        fields = _FIELDS.get(kind) if type(kind) is str else None
        if fields is None or set(notice) != {"kind", *fields} or any(
            type(notice[name]) is not expected
            or (expected is int and notice[name] < 1)
            or (expected is str and ("\x00" in notice[name] or len(notice[name].splitlines()) > 1
                                 or not (notice[name].strip() or name in _MAY_BE_EMPTY)))
            for name, expected in fields.items()
        ):
            raise ValueError("reference list notice is not well formed")
    return notices


def sentence(notice: dict) -> str:
    """One notice in plain English."""
    kind = notice["kind"]
    if kind == "not_read":
        after = f', after "{notice["after"]}"' if notice["after"] else ""
        return (f'a further reference list was not read: under "{notice["heading"]}"{after}, it opens '
                f'with "{notice["opening"]}". Its numbering starts again from 1, so the citations of that '
                "part of the document may be linked to the wrong work, or have no entry")
    if kind == "read_together":
        after = f', after "{notice["after"]}"' if notice["after"] else ""
        return (f'two reference lists were read as one: under "{notice["heading"]}"{after}, a list that '
                f'opens with "{notice["opening"]}" starts again from 1, so citations may be linked to the '
                "wrong work, and any citation between the two lists was not checked")
    if kind == "not_linked":
        return (f'{notice["count"]} citation(s) in the text could not be linked to any of the lists that '
                f'were read ({notice["lists"]})')
    if kind == "by_order":
        return (f'{notice["count"]} cited work(s) were linked to the reference list by the order in which the '
                "text first cites them, because the list does not say which \\cite key each entry has: "
                f'{notice["cite"]} was linked to "{notice["opening"]}". Check that each citation has the right '
                "work, or write the references with \\bibitem or in a .bib file")
    if kind == "joined":
        return (f'{notice["count"]} numbered line(s) that may be references were read as part of the entry '
                f'above: "{notice["opening"]}" was read as part of entry {notice["number"]}. If they are, '
                "they were not checked, and their citations have no entry")
    return (f'text with citations was read as part of the last entry of the list for {notice["list"]}, '
            f'near "{notice["opening"]}": those citations were not checked')


def warning_text(notices: list[dict], shown: int | None = 3) -> str:
    """One line for all of them; the desktop reads its opening (gui/analysis/activity_text.py)."""
    more = len(notices) - len(notices[:shown])
    return (f"reference lists to check: {len(notices)}. "
            + "; ".join(sentence(notice) for notice in notices[:shown])
            + (f"; and {more} more (all of them in parse_debug.md)" if more else ""))


def lists_explain(coverage: dict, without_scope) -> bool:
    """Whether the citations left without an entry are enough to explain the refusal."""
    reachable = coverage["cited"] + (without_scope or {}).get("reach", 0)
    return bool(without_scope) and (
        100.0 * reachable >= reference_coverage._MIN_COVERAGE_PCT * coverage["total"])


def refuse_lost_markers(coverage: dict, notices, without_scope) -> None:
    """Stop a document whose coverage is fatal, unless the user asked to parse it anyway."""
    if coverage["fatal"] and os.environ.get(
            "CITATION_VERIFIER_ALLOW_LOST_MARKERS", "").strip().lower() \
            not in ("1", "true", "yes", "on"):
        raise refusal(coverage, notices, without_scope)


def refusal(coverage: dict, notices, without_scope) -> CitationMarkersLost:
    """The refusal of a document whose references are mostly uncited, with the reason the
    lists give.  Which documents are refused does not change."""
    usual = (
        f"{coverage['warning']}: {coverage['remedy']}."
        if coverage.get("remedy") else
        f"{coverage['warning']}. Supply a copy that kept its superscripts: a PDF or DOCX "
        f"always does, and a Markdown export does when the converter writes them out "
        f"(<sup>1</sup>, ^1^, ¹). This file shows none. "
        f"(To parse it anyway, knowing most citations are missing: "
        f"CITATION_VERIFIER_ALLOW_LOST_MARKERS=1.)")
    if not notices:
        return CitationMarkersLost(usual)
    reasons = "; ".join(sentence(notice) for notice in notices[:3])
    if not lists_explain(coverage, without_scope):
        return CitationMarkersLost(f"{usual} Also: {reasons}.")
    return CitationsWithoutList(
        f"only {coverage['cited']} of {coverage['total']} references are ever cited "
        f"({coverage['pct']:.0f}%): {reasons}. Make sure that the name each list gives (for "
        'example "Chapter 1" for "References for Chapter 1") stands on a line of its own above the text '
        "that cites that list, with an empty line before and after it, then run again. "
        "(To parse it anyway, with these citations unchecked: "
        "CITATION_VERIFIER_ALLOW_LOST_MARKERS=1.)")
