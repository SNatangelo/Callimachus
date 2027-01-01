# core/verify/source_references.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Entries of a cited source's own reference list, as raw offsets.

The title of another work is not something the source says.  Preparation drops
most reference lists, but keeps one it cannot remove safely (a letter whose
list is longer than its text).  Hiding real evidence is worse than showing a
reference, so an entry is reported only when it stands under a references
heading, opens and closes like an entry, reports no result, and at least two
others follow or precede it; anything else is left alone.  An entry whose
title reports a result stays offered, and the list goes on after it.
"""

from __future__ import annotations

import re

from core.parse.parser_text import bibliography_heading_re


_HEADING_RE = bibliography_heading_re()
_MAX_HEADING_CHARS = 80
_MAX_ENTRY_CHARS = 1_200
_MAX_ENTRY_LINES = 9
# Text without an entry after which the list is over: longer than a page
# header or a note between two entries, shorter than a paragraph.
_LIST_GAP_CHARS = 240
# A row of a table ("Smith J, 2019; 12: 3-5") has no title.
_MIN_ENTRY_WORDS = 5
# After a full title a capital starts the journal or publisher: a short line, or
# a long capitalised name that ends with its pages. Any other long line is text.
_MAX_IMPRINT_WORDS = 8
# Sentences have these; the capitalised name of a journal does not.
_COMMON_WORD_RE = re.compile(r"(?<![\w.'’-])[^\W\d_A-ZÀ-Þ][^\W\d_]{3,}")
# "Smith J" or "and van den Berg K": one of the names on a line of authors only.
_AUTHOR_NAME_RE = re.compile(r"(?:[\[(]?\d+[\])]?\.?\s+)?(?:[^\W\d_][\w'’-]*\s+){1,5}[A-ZÀ-Þ]{1,3}")
# One or two lines that look like entries may be a byline, a reply or a note.
_MIN_RUN_ENTRIES = 3
# Entries that detection skips between two numbered ones of the same list.
_MAX_NUMBER_STEP = 5

_BLANKS = " \t\n\r\f\v\x00\xa0"
_YEAR = r"(?:1[6-9]|20)\d{2}[a-z]?"
_UPPER = "A-ZÀ-ÖØ-ÞĀĆČĐĞŁŃŚŞŠŹŻŽ"
_INITIALS = rf"[{_UPPER}]\.?(?:[\s-]?[{_UPPER}]\.?){{0,3}}"
_SURNAME = rf"(?:(?:van|von|de|der|den|del|della|di|da|la|le|dos|du|ten|ter)\s+){{0,2}}[{_UPPER}][\w'’-]+"
_NUMBER_RE = re.compile(r"(?:\[\d{1,4}\]|\(\d{1,3}\)|\d{1,3}\\?[.)])(?:\s+|$)")
_BARE_NUMBER_RE = re.compile(r"\d{1,4}\s+")
_BULLET_RE = re.compile(r"^[-*•–]\s+")
# "Smith J,", "Smith, J. A. &", "García López M." or "A. Vaswani,"
_AUTHOR_RE = re.compile(
    rf"(?:{_SURNAME}(?:\s+[{_UPPER}][\w'’-]+)?,?\s+{_INITIALS}(?:[,.;&(]|\s+(?:and|et|e|y|und|&)\s|\s*\()"
    rf"|(?:[{_UPPER}]\.[\s-]?){{1,3}}{_SURNAME}(?:,|\s+(?:and|et|e|&)\s))"
)
# "Rossi, M. (2019) argues that": a work spoken of, not listed.
_NARRATIVE_RE = re.compile(rf"^[^()]{{0,120}}\({_YEAR}[a-z]?\),?\s+[a-z]{{2}}")
# "Jacob Devlin, Ming-Wei Chang": a full name counts only after a "[2]".
_FULL_NAME_RE = re.compile(
    rf"[{_UPPER}][\w'’-]+(?:\s+[{_UPPER}][\w'’.-]*){{1,3}}(?:,|\s+(?:and|et|e|&)\s)"
)
_YEAR_RE = re.compile(rf"\b{_YEAR}\b")
# The year where only an entry puts it: "(2019).", "; 2019.", "2019;393:1".
_ENTRY_YEAR_RE = re.compile(
    rf"\({_YEAR}\)\s*[.,:]|;\s*{_YEAR}(?:[.;,]|\s*$)|\b{_YEAR}(?:\s+[A-Z][a-z]{{2,8}}\.?(?:\s+\d{{1,2}})?)?\s*[;:]\s*\d"
)
_CLOSING_NUMBER_RE = re.compile(
    r"(?:\d\s*(?:\([^()]{1,20}\))?\s*[:,]\s*(?:pp?\.\s*)?|\bpp?\.\s*)"
    r"[A-Za-z]{0,3}\d+(?:\s*[-–—]\s*[A-Za-z]{0,3}\d+)?$"
    rf"|[;:]\s*{_YEAR}$|\d\s*\({_YEAR}\)$"
)
_CLOSING_YEAR_RE = re.compile(rf"[,.]\s*{_YEAR}$")
_CLOSING_ADDRESS_RE = re.compile(r"(?:\b10\.\d{4,9}/|https?://|\bwww\.)\S+$", re.IGNORECASE)
# What a list prints after the entry itself.
_NOTE_RE = re.compile(
    r"\s*(?:[\[(](?:accessed|cited|retrieved|consultato|ultimo accesso)\b[^\[\]()]{0,60}[\])]"
    r"|\baccessed\s+[\w ,]{4,30}|\bPMC?(?:ID)?:?\s*(?:PMC)?\d{4,}|\[(?:pubmed|crossref|google scholar)\])$",
    re.IGNORECASE,
)
# How a line that still belongs to an already closed entry begins.
_NOTE_TAIL = (
    r"[\[(]|(?:DOI|doi)\b|10\.\d{4}|https?://|www\.|PM(?:C|ID)|Epub\b|URL\b"
    r"|[Aa]vailable (?:at|from)\b|[Aa]ccessed\b|PubMed\b|CrossRef\b"
)
_NOTE_TAIL_RE = re.compile(_NOTE_TAIL)
# After a bare year the volume and pages, or the rest of a title, may follow.
_TAIL_RE = re.compile(rf"[a-z\d]|{_NOTE_TAIL}")
# A heading or caption after which the lines are no longer the list.
_AFTER_LIST_RE = re.compile(
    r"(?:[*#_\s]*)(?:table|figure|fig\.|box|appendix|supplement(?:ary|al)?|correction|corrigendum"
    r"|erratum|(?:authors?['’]?\s+)?(?:reply|response)|in reply|tabella|figura|appendice|errata"
    r"|risposta|materiale supplementare)\b",
    re.IGNORECASE,
)
# What a source found, not the title of another work.
_RESULT_RE = re.compile(
    r"\d\s?%|\b[pPnN]\s?[=<>≤≥]|(?<![\d./])0[.,]\d|\d\s?(?:mg|mcg|[µμ]g|ml|mL|kg|mmol)\b"
)
_WORD_RE = re.compile(r"[^\W\d_]{3,}")


def reference_entry_ranges(text: str) -> tuple[tuple[int, int], ...]:
    """Raw ranges, in source order, of the runs of entries in the reference list.

    A heading directly above its first entry is part of that run.
    """
    lines = _lines(text)
    ranges: list[tuple[int, int]] = []
    # The run being read: its ranges, its entries and its last printed number.
    run: list[tuple[int, int]] = []
    entries = 0
    last_number: int | None = None
    # Where the list got to: the last entry of the run, or one offered after it.
    list_end = 0
    in_list = False
    # Nothing but entries since the heading.
    unbroken = False
    heading_start: int | None = None
    gap = index = 0

    def end_run() -> None:
        nonlocal entries, last_number
        if entries >= _MIN_RUN_ENTRIES:
            ranges.extend(run)
        run.clear()
        entries, last_number = 0, None

    def goes_on(first: int, number: int | None) -> bool:
        """True when a list line at ``first`` belongs to the run being read."""
        return not text[list_end:first].strip(_BLANKS) or _numbered_after(last_number, number)

    while index < len(lines):
        start, _, line = lines[index]
        if not line:
            pass
        elif _is_heading(line):
            end_run()
            in_list, unbroken, heading_start, gap = True, True, start, 0
        elif in_list:
            last = _last_line_of_entry(lines, index)
            if last is not None:
                first = start if heading_start is None else heading_start
                number = _printed_number(line)
                adjacent = bool(run) and not text[run[-1][1]:first].strip(_BLANKS)
                if run and not goes_on(first, number):
                    end_run()
                if adjacent:
                    # Consecutive entries are one range with their separators.
                    first = run.pop()[0]
                list_end = lines[last][1]
                run.append((first, list_end))
                entries, last_number = entries + 1, number
                heading_start, gap, index = None, 0, last
            elif (
                (unbroken or _numbered_after(last_number, _printed_number(line)))
                and (kept := _last_line_of_entry(lines, index, results_end_it=False)) is not None
            ):
                # Offered for the result in its title, yet an entry all the
                # same: not the text after which the list is over.  Rows of a
                # table read alike, so other text before it makes it text too,
                # unless it carries on the numbering.
                number = _printed_number(line)
                if _numbered_after(last_number, number):
                    last_number = number
                list_end = lines[kept][1]
                heading_start, gap, index = None, 0, kept
            else:
                unbroken, heading_start = False, None
                gap += len(line)
                in_list = gap <= _LIST_GAP_CHARS and not _AFTER_LIST_RE.match(line)
        index += 1
    end_run()
    return tuple(ranges)


def _numbered_after(last: int | None, number: int | None) -> bool:
    return last is not None and number is not None and last < number <= last + _MAX_NUMBER_STEP


def _printed_number(line: str) -> int | None:
    number = _NUMBER_RE.match(line) or _BARE_NUMBER_RE.match(line)
    return int(re.sub(r"\D", "", number.group())) if number else None


def _lines(text: str) -> list[tuple[int, int, str]]:
    """Nonblank lines as (start, end, stripped text); a blank one is ``""``."""
    lines = []
    cursor = 0
    for raw in text.split("\n"):
        line = raw.strip(_BLANKS)
        start = cursor + raw.find(line) if line else cursor
        lines.append((start, start + len(line), line))
        cursor += len(raw) + 1
    return lines


def _is_heading(line: str) -> bool:
    return 0 < len(line) <= _MAX_HEADING_CHARS and bool(
        _HEADING_RE.fullmatch(line.strip("*#_ "))
    )


def _opening(entry: str) -> tuple[str, bool] | None:
    """The entry after its number and whether it opens by author, or None."""
    body = _BULLET_RE.sub("", entry, count=1)
    number = _NUMBER_RE.match(body)
    if number:
        rest = body[number.end():]
        return rest, bool(
            _AUTHOR_RE.match(rest) or (body[0] == "[" and _FULL_NAME_RE.match(rest))
        )
    bare = _BARE_NUMBER_RE.match(body)
    if bare and _AUTHOR_RE.match(body, bare.end()):
        return body[bare.end():], True
    return (body, True) if _AUTHOR_RE.match(body) else None


def _last_line_of_entry(
    lines: list[tuple[int, int, str]], index: int, *, results_end_it: bool = True
) -> int | None:
    """Index of the last line of the entry that opens at ``index``, else None.

    ``results_end_it`` false reads an entry whose title reports a result.
    """
    entry = ""
    closed: int | None = None
    complete = titled = False
    for at in range(index, min(len(lines), index + _MAX_ENTRY_LINES)):
        line = lines[at][2]
        if not line or len(entry) + len(line) > _MAX_ENTRY_CHARS:
            break
        # One blank for each run, so no pattern below can crawl along it.
        line = " ".join(line.split())
        if at == index:
            if _opening(line) is None:
                break
        elif _starts_another(entry, line, closed is not None, complete):
            break
        elif (
            titled and line[0].isupper() and len(_WORD_RE.findall(line)) > _MAX_IMPRINT_WORDS
            and (_COMMON_WORD_RE.search(line) or not _CLOSING_NUMBER_RE.search(line.rstrip(" .;,")))
        ):
            break
        entry = f"{entry} {line}".strip()
        if results_end_it and _RESULT_RE.search(line):
            break
        closing = _closing(entry)
        if closing:
            closed, complete = at, complete or closing == "locator"
        titled = titled or (
            entry.endswith(".") and len(_WORD_RE.findall(entry)) > _MIN_ENTRY_WORDS
            and not all(_AUTHOR_NAME_RE.fullmatch(name.strip()) for name in entry[:-1].split(","))
        )
    return closed


def _starts_another(entry: str, line: str, closed: bool, complete: bool) -> bool:
    """True when ``line`` does not continue ``entry``, the lines read so far.

    ``complete`` entries already gave pages or an address: only a note follows.
    """
    if closed and not (_NOTE_TAIL_RE if complete else _TAIL_RE).match(line):
        return True
    if entry.endswith("-"):
        # A word broken by the line, even before a number ("SARS-CoV-" "2.").
        return False
    if _is_heading(line) or _AFTER_LIST_RE.match(line) or _NUMBER_RE.match(line):
        return True
    # An author list runs on after a comma, or after a number on its own line.
    runs_on = entry.endswith((",", "&")) or _NUMBER_RE.fullmatch(entry)
    return not runs_on and _opening(line) is not None


def _closing(entry: str) -> str | None:
    """How a whole entry ends: "locator" (pages or address), "year", or None."""
    opening = _opening(entry)
    if opening is None:
        return None
    body, by_author = opening
    if len(_WORD_RE.findall(body)) < _MIN_ENTRY_WORDS or _NARRATIVE_RE.match(body):
        return None
    if not (_YEAR_RE if by_author else _ENTRY_YEAR_RE).search(body):
        return None
    closing = body.rstrip(" .;,")
    for _ in range(3):
        closing = _NOTE_RE.sub("", closing).rstrip(" .;,")
    if _CLOSING_NUMBER_RE.search(closing) or _CLOSING_ADDRESS_RE.search(closing):
        return "locator"
    return "year" if by_author and _CLOSING_YEAR_RE.search(closing) else None
