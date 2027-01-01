# core/parse/extractors/pdf_biblio_cleanup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Page debris inside a PDF bibliography: running heads, footers, notes, line numbers.

The body path strips page furniture with :mod:`core.parse.boilerplate`; a
bibliography reaches the reference splitter as raw lines, and a running head that
falls between two lines of an entry (or a footer after the last one) becomes part of
that entry's ``raw_entry``.  This module finds the debris while the page markers
still stand — only then is it known where a page begins and ends.
"""

from __future__ import annotations

import re

from core.parse.boilerplate import running_head_lines

_EDGE_LINES = 2           # a head is one of a page's first lines, a footer one of its last
_MIN_FURNITURE_LEN = 8
_ENTRY_LABEL_RE = re.compile(r"^\s*(?:\[\s*\d+\s*\]|\(?\d+[.)])\s")
_PAGE_NOTE_RE = re.compile(r"^(\d{1,2}) +(?=[A-Z])")
_PAGE_NOTE_TAIL_LINES = 8
_LINE_NUMBER_RUN = 5
# Volume, issue and pages of a reference: "#;#:#", "#(#):#".  A bare "(#) #-#" is a journal's own running head.
_COORDINATES_RE = re.compile(
    r"#\s*(?:[;:]\s*#|\(\s*#\s*\)\s*[:,]?)|#\s*,\s*#|#\s*[-–—]\s*#")
_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_LOCATOR_RE = re.compile(
    r"https?://|www\.|\bdoi\b|\b10\.\d{4,9}/|\bPMID\b|\bPMCID\b|\barXiv\b|\bISBN\b|\bvol\.",
    re.IGNORECASE)
_MIN_REPEATS = 2
_MIN_COUNTER_PAGES = 3
_BIBLIOGRAPHY_HEADING_RE = re.compile(
    r"^(?:references?|bibliography|literature cited|works cited|riferimenti|bibliografia|literatur)\s*:?$",
    re.IGNORECASE)
# A stepping number in this span may be a reference's year rather than a page number.
_YEAR_VALUES = range(1500, 2100)
_MONTH_END_RE = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)$", re.IGNORECASE)
_PAGE_COUNTER_RE = re.compile(
    r"^(?:(?:page|p\.|pag\.?|seite)\s*)?\d{1,4}(?:\s*(?:of|/|von|di)\s*\d{1,4})?$", re.IGNORECASE)


def _shape(line: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", line.strip()))


def _set_as_page_number(text: str, position: int) -> bool:
    """Whether a counter that could also be a year is printed the way a page number is.

    A reference introduces or closes its year with punctuation ("Press; 2018.",
    "(2019)"), where a running head's page number is a bare word.  A bare word alone
    proves little ("Press 2018"), so the line must also carry other head text: a
    second number, a "|" rule, or a title that the number opens.  Every doubt answers
    no, and the line stays."""
    number = list(re.finditer(r"\d+", text))[position]
    head, tail = text[:number.start()], text[number.end():]
    if head[-1:] not in ("", " ", "\t", "|") or tail[:1] not in ("", " ", "\t", "|", "/"):
        return False
    head = head.rstrip()
    if head.endswith((",", ";", ":", ".", "(", "[")) or _MONTH_END_RE.search(head):
        return False
    if not head:
        title = re.match(r"[\s|]*([^\W\d_]+)", tail)
        return bool(title) and not _MONTH_END_RE.match(title.group(1))
    return "|" in text or len(re.findall(r"\b\d+\b", text)) > 1


def _counts_pages(group: list[tuple[int, str]]) -> bool:
    """Whether the lines of one digit-folded shape (page index, text) carry a page counter.

    They do when they cover at least three pages, exactly one number position takes
    the value *page index + a constant* on every line, and every other number
    position is identical on all of them.  A counter whose values could all be years
    must also be set as a page number (see :func:`_set_as_page_number`)."""
    if len({page for page, _ in group}) < _MIN_COUNTER_PAGES:
        return False
    numbers = [(page, [int(n) for n in re.findall(r"\d+", text)]) for page, text in group]
    if len({len(page_numbers) for _, page_numbers in numbers}) != 1:
        return False  # a literal "#" shares the folded shape: no common positions
    counters: list[int] = []
    for position in range(len(numbers[0][1])):
        values = {page_numbers[position] for _, page_numbers in numbers}
        if len(values) == 1:
            continue
        if len({page_numbers[position] - page for page, page_numbers in numbers}) != 1:
            return False
        counters.append(position)
    if len(counters) != 1:
        return False
    if all(page_numbers[counters[0]] in _YEAR_VALUES for _, page_numbers in numbers):
        return _set_as_page_number(group[0][1], counters[0])
    return True


def _is_furniture(stripped: str, shapes: set[str]) -> bool:
    """A running-head shape, or the exact line seen at a page edge on two pages."""
    return _shape(stripped) in shapes or stripped in shapes


def page_debris_line(line: str, shapes: set[str], note_lines: set[str]) -> bool:
    """Whether one line is page furniture: a page counter, a repeated head or footer,
    or a line of a page-bottom note (as found by :func:`page_debris`)."""
    stripped = line.strip()
    return bool(stripped) and bool(
        _PAGE_COUNTER_RE.match(stripped) or _is_furniture(stripped, shapes)
        or stripped in note_lines)


def _page_lines(page: str) -> list[str]:
    return [ln for ln in page.split("\n") if ln.strip()]


def _bibliography_page_count(pages: list[list[str]]) -> int:
    """Pages from the one holding the bibliography heading to the end (all pages when none)."""
    for index, lines in enumerate(pages):
        if any(_BIBLIOGRAPHY_HEADING_RE.match(ln.strip()) for ln in lines):
            return len(pages) - index
    return len(pages)


def _repeated_edge_lines(pages: list[list[str]]) -> set[str]:
    """The lines that are page furniture because they sit at the same page edge again and again.

    A digit-folded shape counts only when it sits at the same edge of at least a third
    of the bibliography pages (two at least).  A line that carries a year, citation
    coordinates, a DOI or a URL reads as a reference: it goes when its identical text
    repeats at the same edge of two pages, or when the lines of its digit-folded shape at
    one edge carry a page counter (see :func:`_counts_pages`).  Only the exact lines seen are furniture, so a line
    elsewhere that merely shares the shape is kept."""
    shape_pages: dict[tuple[str, str], set[int]] = {}
    shape_lines: dict[tuple[str, str], set[str]] = {}
    exact_pages: dict[tuple[str, str], set[int]] = {}
    reading_groups: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for index, lines in enumerate(pages):
        for edge, edge_lines in (("top", lines[:_EDGE_LINES]), ("bottom", lines[-_EDGE_LINES:])):
            for line in edge_lines:
                shape = _shape(line)
                if not (
                    len(shape) >= _MIN_FURNITURE_LEN and re.search(r"[A-Za-z]{3}", shape)
                    and not _ENTRY_LABEL_RE.match(line)
                ):
                    continue
                text = line.strip()
                if _LOCATOR_RE.search(text) or _YEAR_RE.search(text) or _COORDINATES_RE.search(shape):
                    exact_pages.setdefault((edge, text), set()).add(index)
                    reading_groups.setdefault((edge, shape), []).append((index, text))
                else:
                    shape_pages.setdefault((edge, shape), set()).add(index)
                    shape_lines.setdefault((edge, shape), set()).add(text)
    wanted = max(_MIN_REPEATS, -(-_bibliography_page_count(pages) // 3))
    furniture = {
        text for key, where in shape_pages.items() if len(where) >= wanted for text in shape_lines[key]}
    furniture |= {text for (_, text), where in exact_pages.items() if len(where) >= _MIN_REPEATS}
    furniture |= {
        text for group in reading_groups.values() if _counts_pages(group) for _, text in group}
    return furniture


def _page_note_lines(pages: list[list[str]], label_style_notes: bool) -> set[str]:
    """Lines of a page-bottom footnote block: ``1 Funding …`` closing a page.

    A note block is the page's last lines from a line that opens with the next note
    number (1, 2, 3 …) to the page end.  Bibliographies that label their own
    entries ``1 Author`` cannot be told from it, and keep every line.
    """
    if label_style_notes:
        return set()
    notes: set[str] = set()
    for lines in pages:
        tail = lines[-_PAGE_NOTE_TAIL_LINES:]
        starts = [
            i for i, ln in enumerate(tail)
            if (m := _PAGE_NOTE_RE.match(ln)) and int(m.group(1)) <= len(tail)
        ]
        if not starts:
            continue
        first = starts[0]
        wanted = int(_PAGE_NOTE_RE.match(tail[first]).group(1))
        if wanted != 1:
            continue
        notes.update(tail[first:])
    return notes


def page_debris(text_with_page_breaks: str) -> tuple[set[str], set[str]]:
    """(furniture shapes, exact page-note lines) of a document that still has ``\\f``."""
    pages = [_page_lines(p) for p in text_with_page_breaks.split("\f")]
    notes = _page_note_lines(pages, label_style_notes=False)
    if len(pages) < 2:
        return set(), notes
    shapes = _repeated_edge_lines(pages)
    shapes |= {_shape(ln) for ln in running_head_lines(text_with_page_breaks)}
    return shapes, notes


def strip_page_debris(
    biblio_lines: list[str], shapes: set[str], note_lines: set[str],
) -> list[str]:
    """*biblio_lines* without page furniture, page notes and margin line numbers."""
    labelled = sum(
        1 for ln in biblio_lines if _PAGE_NOTE_RE.match(ln) and ln not in note_lines)
    # A list whose own entries read "1 Author …" is indistinguishable from notes:
    # when the notes would take most of it, they are its entries.
    in_list = sum(1 for ln in biblio_lines if ln in note_lines)
    if labelled >= 3 or in_list * 2 >= len([ln for ln in biblio_lines if ln.strip()]):
        note_lines = set()
    kept = [
        ln for ln in biblio_lines
        if not (ln.strip() and (_is_furniture(ln.strip(), shapes) or ln in note_lines))
    ]
    return _drop_line_number_runs(kept)


def _drop_line_number_runs(lines: list[str]) -> list[str]:
    """Remove a manuscript's margin line numbers: bare integers that keep counting.

    Margin numbers come in groups of consecutive lines (``44`` ``45`` ``46``) between
    entry lines, and the next group goes on where the last one stopped.  A label that
    stands alone on its line (``1`` / ``Author …``) is a single, so a list of such
    labels is not a margin.
    """
    chain: list[int] = []
    expected: int | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not (stripped.isdigit() and len(stripped) <= 4):
            continue
        number = int(stripped)
        if expected is None or number == expected:
            chain.append(index)
            expected = number + 1
    grouped = sum(
        1 for i in chain
        if (i + 1 in chain and i + 1 < len(lines)) or (i - 1 in chain)
    )
    if len(chain) < _LINE_NUMBER_RUN or grouped * 2 < len(chain):
        return [_strip_inline_run(ln) for ln in lines]
    drop = set(chain)
    return [_strip_inline_run(ln) for i, ln in enumerate(lines) if i not in drop]


def _strip_inline_run(line: str) -> str:
    """Margin numbers a text layer glued into one line (``44 45 46 47 48``)."""
    tokens = line.split()
    n = len(tokens)
    i = 0
    keep: list[str] = []
    while i < n:
        if tokens[i].isdigit():
            j = i
            while j + 1 < n and tokens[j + 1].isdigit() and int(tokens[j + 1]) == int(tokens[j]) + 1:
                j += 1
            if j - i + 1 >= _LINE_NUMBER_RUN:
                i = j + 1
                continue
        keep.append(tokens[i])
        i += 1
    return " ".join(keep) if len(keep) != n else line
