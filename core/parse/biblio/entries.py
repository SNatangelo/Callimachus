#!/usr/bin/env python3
# core/parse/biblio/entries.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bibliography entry spine, interposed body spans and numbered-entry shape checks."""

import re

try:
    from core.parse.layout.labels import (
        _looks_like_layout_label,
    )
except ImportError:  # direct execution fallback
    from layout.labels import (
        _looks_like_layout_label,
    )

from .lines import (
    _AY_YEAR, _clean_biblio_line, _looks_authoryear_ref_start, _has_biblio_signal,
    _line_has_ref_marker,
)
from .numbering import (
    _REF_ENTRY_NUM_RE, _LONE_NUM_RE, _entry_start_num,
)


def _entry_spine(lines: list[str]) -> list[tuple[int, int]]:
    """Every line that continues the reference list's numbering, as (index, number).

    The spine is the list's skeleton.  Everything else on those pages either hangs
    off it — a wrapped title, a venue line — or does not belong to the list at all,
    and the spine is the only thing that can tell the two apart.
    """
    spine: list[tuple[int, int]] = []
    for i, line in enumerate(lines):
        n = _entry_start_num(line.strip())
        if n is None or not (1 <= n <= 999):
            continue
        if not spine:
            if n <= 3:
                spine.append((i, n))
        elif n in (spine[-1][1] + 1, spine[-1][1] + 2):
            spine.append((i, n))
    return spine


def _wraps_previous_line(lines: list[str], i: int) -> bool:
    """True when line *i* completes a word the line above broke with a hyphen.

    Typesetting, not guesswork: "Castillo-" / "Ramírez, S. …" is one word split
    across two lines, so the second line belongs to whatever the first belongs to
    and can never be the first line of something else.
    """
    for j in range(i - 1, -1, -1):
        prev = lines[j].strip()
        if prev:
            return prev.endswith(("-", "‐", "‑"))
    return False


def _interposed_body_spans(lines: list[str]) -> list[tuple[int, int]]:
    """Body text that the PDF's reading order dropped INSIDE the reference list.

    A two-column back matter can interleave its columns: in Nature's, the tail of
    the Methods section lands between reference [22]'s first lines and its last
    two.  Eight references are then cited only from prose that sits inside the
    bibliography — prose the parser never reads as prose.  Those citations are
    lost in silence (worse than an orphan: nothing reports them) and the eight
    references come out as "never cited".

    Returns the spans to hand back to the body, as inclusive (first, last) line
    indices.  The rule is the numbering: a run of lines is foreign when the
    numbering *resumes below it* — a run past the last entry is the list ending,
    which is _find_biblio_end_index's job — and when it is far longer than this
    list's own entries, a length the list itself supplies.  Cutting a reference
    list is the dangerous direction, so every doubt leaves the lines where they are.
    """
    spine = _entry_spine(lines)
    if len(spine) < 5:
        return []
    # How long is an entry here?  The list says so: the gaps between its own
    # consecutive entries.  The median ignores the interposed block itself, which
    # is exactly the outlier we are looking for.
    gaps = sorted(spine[k + 1][0] - spine[k][0] for k in range(len(spine) - 1))
    typical = gaps[len(gaps) // 2]
    floor = max(6, 3 * typical)

    spans: list[tuple[int, int]] = []
    for k in range(len(spine) - 1):
        lo, hi = spine[k][0] + 1, spine[k + 1][0]
        if hi - lo < floor:
            continue  # an ordinary entry, however it wraps
        # The entry above owns the lines right below its number — that is what
        # *typical* measures — so a foreign run may not open in them.  An author
        # line reads like prose (no year, no DOI, no pages: those come further
        # down the entry), and taking it would cut a reference in half.  Erring
        # here costs a line or two of body text; erring the other way costs a
        # reference.
        spans.extend(_foreign_run(lines, lo, hi, floor, spine[k][0] + typical))
    return spans


def _headerless_interposed_body_spans(
    lines: list[str],
) -> list[tuple[int, int]]:
    """Include a standalone layout heading with a detected interposed body run.

    The existing interposed-run detector intentionally ignores short fragments.
    On a headerless start, a standalone section label immediately before one of
    those runs is part of the body block too. Keep this extension local to
    headerless inference so explicit-heading splits retain their existing shape.
    """
    spans = _interposed_body_spans(lines)
    if not spans:
        return []

    spine = _entry_spine(lines)
    expanded = []
    for first, last in spans:
        previous_entry = max(
            (index for index, _number in spine if index < first),
            default=-1,
        )
        labels = [
            index
            for index in range(previous_entry + 1, first)
            if (index < len(lines)
                and _looks_like_layout_label(lines[index])
                and not _entry_start_num(lines[index].strip())
                and not _has_biblio_signal(lines[index]))
        ]
        expanded.append((labels[-1] if labels else first, last))

    merged: list[tuple[int, int]] = []
    for first, last in sorted(expanded):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def _foreign_run(
    lines: list[str], lo: int, hi: int, floor: int, open_from: int
) -> list[tuple[int, int]]:
    """The runs of non-bibliographic lines in ``lines[lo:hi]``, at least *floor* long.

    A run may not open before *open_from* (those lines are the previous entry's)
    nor on a line that completes a hyphenated word (same reason, one line at a
    time).  What ends a run is what says the reference list is back: a line that
    opens a reference — its number, or the authors an entry starts with — or two
    lines carrying bibliographic signal with nothing but fragments between them.
    A single such line does not: a URL sits in Methods prose as readily as in an
    entry, and a page footer carries the year of the journal.  Short lines (a page
    number, a subheading broken in two) neither extend a run nor break it.
    """
    runs: list[tuple[int, int]] = []
    start = last = None
    signalled = False

    def close():
        nonlocal start, last, signalled
        if start is not None and last is not None and last - start + 1 >= floor:
            runs.append((start, last))
        start = last = None
        signalled = False

    for i in range(lo, hi):
        line = lines[i].strip()
        if len(line) < 25:
            continue  # a fragment, a page number, half a heading: neither way
        if _line_has_ref_marker(line):
            close()  # an entry's number, or the authors it opens with
            continue
        if _has_biblio_signal(line):
            if signalled:
                close()  # two signals running: this is the list again
            else:
                signalled = True  # tolerated inside the run, never opens one
            continue
        signalled = False
        if start is None:
            if i < open_from or _wraps_previous_line(lines, i):
                continue  # still the entry above
            start = i
        last = i
    close()
    return runs


def _numbered_entry_content(lines: list[str], index: int, end: int) -> list[str]:
    """Return the printed content of one raw numbered reference entry.

    A trailing separator is not enough to make a line such as ``2014. `` an
    entry marker.  Detached numbers are accepted only when the raw line is an
    exact marker and a non-marker body line follows it.
    """
    line = lines[index]
    match = _REF_ENTRY_NUM_RE.match(line)
    if match and line[match.end():].strip():
        content = [line[match.end():].strip()]
        scan_from = index + 1
    elif _LONE_NUM_RE.fullmatch(line):
        body_index = index + 1
        while body_index < end and not lines[body_index].strip():
            body_index += 1
        if (body_index >= end
                or _entry_start_num(lines[body_index].strip()) is not None):
            return []
        content = [lines[body_index].strip()]
        scan_from = body_index + 1
    else:
        return []

    for next_index in range(scan_from, end):
        candidate = lines[next_index]
        candidate_match = _REF_ENTRY_NUM_RE.match(candidate)
        if ((candidate_match and candidate[candidate_match.end():].strip())
                or _LONE_NUM_RE.fullmatch(candidate)):
            break
        content.append(candidate.strip())
    return content


def _numbered_entry_has_bibliographic_shape(
    lines: list[str], index: int, end: int,
) -> bool:
    content = _numbered_entry_content(lines, index, end)
    if not content:
        return False
    first = _clean_biblio_line(content[0])
    next_line = next(
        (_clean_biblio_line(line) for line in content[1:] if line.strip()),
        "",
    )
    if (_looks_authoryear_ref_start(first, next_line)
            and re.search(rf"\b{_AY_YEAR}\b", " ".join(content))):
        return True
    # A year by itself is common in dated prose.  Mask it before consulting the
    # shared signal grammar so only non-year citation structure can certify the
    # numbered region (DOI, venue tuple, publisher, pages, or URL).
    without_year = re.sub(rf"\b{_AY_YEAR}\b", " ", " ".join(content))
    return _has_biblio_signal(without_year)


def _numbered_bibliography_entries(lines: list[str]) -> list[tuple[int, int]]:
    spine = _entry_spine(lines)
    return [
        (index, number)
        for index, number in spine
        if _numbered_entry_has_bibliographic_shape(lines, index, len(lines))
    ]


def _numbered_bibliography_continues(
    lines: list[str], start: int, max_ref_seen: int,
) -> bool:
    if max_ref_seen <= 0:
        return False
    tail = lines[start:]
    for index, line in enumerate(tail):
        number = _entry_start_num(line.strip())
        if (
            number is not None
            and max_ref_seen < number <= max_ref_seen + 3
            and _numbered_entry_has_bibliographic_shape(tail, index, len(tail))
        ):
            return True
    return False
