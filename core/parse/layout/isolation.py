#!/usr/bin/env python3
# core/parse/layout/isolation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Layout-line isolation: interleaved page continuations and structural line isolation."""

import re

try:
    from core.parse.provenance.markers import (
        STRUCTURAL_TABLE_SENTINEL, STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        PAGE_LAYOUT_INTERRUPTION_SENTINEL, PAGE_LAYOUT_REPAIRED_SENTINEL,
    )
except ImportError:  # direct execution fallback
    from provenance.markers import (
        STRUCTURAL_TABLE_SENTINEL, STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        PAGE_LAYOUT_INTERRUPTION_SENTINEL, PAGE_LAYOUT_REPAIRED_SENTINEL,
    )

from .checklist import _structural_checklist_regions
from .labels import (
    _NUMBERED_HEADING_RE, _SHORT_UNPUNCT_RE, _HEADING_NUMBER_ONLY_RE, _is_float_label,
    _continues_wrapped_sentence,
    _is_heading_after_postfix_marker, _is_post_table_heading, _looks_like_layout_label,
    _split_numbered_heading, _is_section_heading_at, _is_numbered_list_item,
    _list_item_end,
)


def _interleaved_page_continuation_starts(lines: list[str]) -> set[int]:
    """Locate a delayed left-column continuation after right-column content.

    Some PDF text layers end one page with an unfinished left-column line, then
    emit the next page's right-column section (several numbered headings and
    complete prose lines) before returning to the lower-case continuation of
    that unfinished sentence.  Inserting one boundary before the continuation
    prevents the two columns from becoming one claim.  The detector deliberately
    requires every part of that shape; ordinary page-wrap continuations begin
    immediately and are untouched.
    """
    starts: set[int] = set()
    for page_start, raw in enumerate(lines):
        if "\f" not in raw:
            continue
        prev_index = page_start - 1
        while prev_index >= 0 and not lines[prev_index].strip():
            prev_index -= 1
        if prev_index < 0:
            continue
        previous = lines[prev_index].strip()
        if previous.endswith((".", "!", "?", ":", ";")):
            continue
        if len(re.findall(r"[A-Za-zÀ-ÿ]+", previous)) < 4:
            continue

        numbered_headings = 0
        complete_prefix_lines = 0
        for index in range(page_start, min(len(lines), page_start + 24)):
            line = lines[index].replace("\f", "").strip()
            if not line:
                continue
            if _HEADING_NUMBER_ONLY_RE.fullmatch(line):
                numbered_headings += 1
            words = re.findall(r"[A-Za-zÀ-ÿ]+", line)
            if (
                line[:1].islower()
                and len(words) >= 5
                and index - page_start >= 6
                and numbered_headings >= 2
                and complete_prefix_lines >= 2
            ):
                starts.add(index)
                break
            if len(words) >= 5 and line.endswith((".", "!", "?", ":")):
                complete_prefix_lines += 1
    return starts


def isolate_interleaved_page_continuations(text: str) -> str:
    """Insert paragraph boundaries at certified cross-column page seams."""
    lines = text.split("\n")
    starts = _interleaved_page_continuation_starts(lines)
    if not starts:
        return text
    out: list[str] = []
    for index, line in enumerate(lines):
        if index in starts:
            out.append("")
        out.append(line)
    return "\n".join(out)


def _isolate_layout_lines(text: str, *, with_trace: bool = False):
    """Isolate headings and figure-label runs before visual lines are folded.

    Text is retained verbatim apart from surrounding blank boundaries.  The
    parser therefore stops layout furniture from contaminating adjacent prose
    without trying to reconstruct or delete document content.
    """
    # Keep physical source positions alongside the layout-only rewrite.  This
    # is deliberately not a classifier of prose meaning: a record says only
    # which *observed layout transformation* contributed a line to a segment.
    # The public default remains the historical string return; provenance is an
    # opt-in internal companion for sentence lineage.
    raw_lines = text.split("\n")
    page_layout_interruptions: dict[int, list[int]] = {}
    page_layout_repairs: dict[int, list[int]] = {}
    for raw_index, line in enumerate(raw_lines):
        cleaned: list[str] = []
        cursor = 0
        while cursor < len(line):
            if line.startswith(PAGE_LAYOUT_INTERRUPTION_SENTINEL, cursor):
                page_layout_interruptions.setdefault(raw_index, []).append(len(cleaned))
                cursor += len(PAGE_LAYOUT_INTERRUPTION_SENTINEL)
            elif line.startswith(PAGE_LAYOUT_REPAIRED_SENTINEL, cursor):
                page_layout_repairs.setdefault(raw_index, []).append(len(cleaned))
                cursor += len(PAGE_LAYOUT_REPAIRED_SENTINEL)
            else:
                cleaned.append(line[cursor])
                cursor += 1
        raw_lines[raw_index] = "".join(cleaned)
    interleaved_starts = _interleaved_page_continuation_starts(raw_lines)
    lines: list[str] = []
    line_numbers: list[int | None] = []
    for raw_index, line in enumerate(raw_lines):
        if raw_index in interleaved_starts:
            lines.append("")
            line_numbers.append(None)
        lines.append(line)
        line_numbers.append(raw_index)
    raw_offsets: list[int] = []
    cursor = 0
    for line in raw_lines:
        raw_offsets.append(cursor)
        cursor += len(line) + 1

    def trace_for(index: int, kind: str) -> dict | None:
        raw_index = line_numbers[index]
        if raw_index is None:
            return None
        return {
            "line_start": raw_index + 1,
            "line_end": raw_index + 1,
            "raw_start": raw_offsets[raw_index],
            "raw_end": raw_offsets[raw_index] + len(raw_lines[raw_index]),
            "kind": kind,
            "page_layout_interruption_offsets": page_layout_interruptions.get(raw_index, ()),
            "page_layout_repaired_offsets": page_layout_repairs.get(raw_index, ()),
        }

    (
        checklist_blocks,
        checklist_ambiguous,
        checklist_ambiguous_suppressed,
    ) = _structural_checklist_regions(lines)
    checklist_end_by_start = {start: end for start, end in checklist_blocks}
    ambiguous_end_by_start = {
        start: end for start, end in checklist_ambiguous
    }
    ambiguous_suppressed_end_by_start = {
        start: end for start, end in checklist_ambiguous_suppressed
    }
    out: list[str] = []
    trace: list[dict | None] = []

    def emit(value: str, item_trace: dict | None = None) -> None:
        out.append(value)
        trace.append(item_trace)

    i = 0
    while i < len(lines):
        checklist_end = checklist_end_by_start.get(i)
        if checklist_end is not None:
            # Keep the table's physical block separate from surrounding prose
            # before newline folding, and tag only its own lines.
            emit("")
            for index in range(i, checklist_end):
                emit(STRUCTURAL_TABLE_SENTINEL + lines[index],
                     trace_for(index, "table"))
            emit("")
            i = checklist_end
            continue
        ambiguous_end = ambiguous_end_by_start.get(i)
        if ambiguous_end is not None:
            # This text lies next to a checklist spine but has no structurally
            # proven row owner. Keep it visible, isolate it from both table and
            # prose, and carry the uncertainty into any emitted claim.
            emit("")
            for index in range(i, ambiguous_end):
                emit(lines[index], trace_for(index, "ambiguous_layout"))
            emit("")
            i = ambiguous_end
            continue
        ambiguous_suppressed_end = ambiguous_suppressed_end_by_start.get(i)
        if ambiguous_suppressed_end is not None:
            # Preserve the certified default pair universe, but distinguish an
            # uncertain checklist boundary from a proven table row. The
            # explicit table-verification mode can still promote these lines.
            emit("")
            for index in range(i, ambiguous_suppressed_end):
                emit(
                    STRUCTURAL_TABLE_SENTINEL
                    + STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL
                    + lines[index],
                    trace_for(index, "ambiguous_table"),
                )
            emit("")
            i = ambiguous_suppressed_end
            continue
        stripped = lines[i].strip()
        split_heading_end = _split_numbered_heading(lines, i)
        if split_heading_end > i:
            emit("")
            for index in range(i, split_heading_end):
                emit(lines[index].strip(), trace_for(index, "heading"))
            emit("")
            i = split_heading_end
            continue
        if _is_section_heading_at(lines, i):
            # A known section title on its own line ("Methods") is a heading even
            # without a blank line around it.
            emit("")
            emit(stripped, trace_for(i, "heading"))
            emit("")
            i += 1
            continue
        if _is_post_table_heading(lines, i):
            emit("")
            emit(stripped, trace_for(i, "heading"))
            emit("")
            i += 1
            continue
        if (_is_heading_after_postfix_marker(lines, i)
                or (((_NUMBERED_HEADING_RE.match(stripped)
                      and not _is_numbered_list_item(lines, i))
                     or _is_float_label(stripped))
                    and not _continues_wrapped_sentence(lines, i))):
            emit("")
            emit(stripped, trace_for(i, "float" if _is_float_label(stripped)
                 else "heading"))
            emit("")
            i += 1
            continue
        item_end = _list_item_end(lines, i)
        if item_end > i:
            # Each list item is its own segment: one block would hand every
            # reference of the list all of its items.
            emit("")
            for index in range(i, item_end):
                emit(lines[index], trace_for(index, "prose"))
            emit("")
            i = item_end
            continue
        j = i
        while (
            j < len(lines)
            and _SHORT_UNPUNCT_RE.match(lines[j] or " ")
            and not re.search(r"[()&\d]", lines[j])
            and not re.search(r"\b(?:19|20)\d{2}[a-z]?\b", lines[j])
            and not re.search(r"\[[^\]]+\]", lines[j])
            and not lines[j].rstrip().endswith((".", "!", "?", ":", ";"))
        ):
            j += 1
        if j - i >= 3:
            # A real label run may end with one wider title-like label
            # ("Unlabeled Sentence A and B Pair").  Extend only an already
            # established compact run; starting from every title-cased line
            # split numeric benchmark tables into false prose claims.
            while j < len(lines) and _looks_like_layout_label(lines[j]):
                j += 1
            emit("")
            for index in range(i, j):
                emit(lines[index], trace_for(index, "layout"))
            emit("")
            i = j
            continue
        # Even a short run below the isolation threshold remains observable as
        # layout-like furniture.  We do not split or discard it here; carrying
        # the kind lets a later claim record that it was fused with prose.
        emit(lines[i], trace_for(
            i, "layout" if _looks_like_layout_label(lines[i]) else "prose"))
        i += 1
    isolated = "\n".join(out)
    return (isolated, trace) if with_trace else isolated
