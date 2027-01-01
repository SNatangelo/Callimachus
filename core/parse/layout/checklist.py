#!/usr/bin/env python3
# core/parse/layout/checklist.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Structural checklist recognition: checklist labels, headers and table regions."""

import re

from .labels import (
    _contains_complete_physical_sentence, _contains_complete_prose, _is_float_label,
)


# A checklist item label is deliberately structural: ``1``, ``1a`` and ``12b``
# are emitted in the narrow label column of checklists across disciplines.  A
# cluster (or an explicit checklist header) is still required, so a single
# numbered prose line or figure panel cannot create table context.  The suffix
# is intentionally case-sensitive: checklist sub-items are lower-case by
# construction, whereas ``16S``, ``2D`` and similar upper-case tokens are
# routinely scientific identifiers in ordinary prose.
_CHECKLIST_ITEM_LINE_RE = re.compile(
    r"^\s*(?P<number>\d{1,2})(?P<suffix>[a-z]?)(?:\s+|$)")
_CHECKLIST_ALPHA_LABEL_RE = re.compile(
    r"^\s*(?P<number>\d{1,2})(?P<suffix>[a-z])(?:\s+|$)")
_CHECKLIST_TERMINATORS = ".?!。！？"
_PAGE_NUMBER_CELL_RE = re.compile(r"^\s*\d{1,3}\s*$")


def _checklist_label(line: str) -> tuple[int, str] | None:
    """Return a structural checklist label, retaining its ordered components."""
    match = _CHECKLIST_ITEM_LINE_RE.match(line.strip())
    if not match:
        return None
    return int(match.group("number")), match.group("suffix")


def _coherent_checklist_label_sequence(
    indexes: list[int], lines: list[str],
) -> bool:
    """Whether a label cluster follows a checklist-like local progression.

    Repetition alone is not enough: flattened text can contain unrelated values
    such as ``16S``, ``2D`` and ``3D``.  Numeric rows must increase one by one;
    sub-items may advance within a number (``1a``, ``1b``) or reset to ``a`` at
    the next number (``1b``, ``2a``).  Standalone items (``5``) may appear among
    sub-items; gaps and invalid sub-item jumps fail open as prose.
    """
    values = [_checklist_label(lines[index]) for index in indexes]
    if len(values) < 2 or any(value is None for value in values):
        return False
    labels = [value for value in values if value is not None]
    for (number, suffix), (next_number, next_suffix) in zip(labels, labels[1:]):
        if next_number == number:
            # Only sub-items can share a number and they must advance locally.
            if not suffix or not next_suffix or ord(next_suffix) != ord(suffix) + 1:
                return False
        elif next_number != number + 1:
            return False
        # A checklist can mix a standalone item (``5``) with sub-items
        # (``4a``, ``4b``, ``6a``).  Crossing to the next item may therefore
        # either reset to ``a`` or remain unsuffixed, but never jump to ``b``.
        elif next_suffix not in ("", "a"):
            return False
    return True


def _is_structural_checklist_header(line: str) -> bool:
    """Recognize short, marker-free header furniture by layout only."""
    stripped = line.strip()
    return bool(
        stripped
        and len(stripped.split()) <= 4
        and not stripped.endswith(tuple(_CHECKLIST_TERMINATORS))
        and not re.search(r"\[[^\]]+\]|\b(?:19|20)\d{2}[a-z]?\b", stripped)
    )


def _structural_checklist_regions(
    lines: list[str],
) -> tuple[
    list[tuple[int, int]],
    list[tuple[int, int]],
    list[tuple[int, int]],
]:
    """Return certain-table, visible-ambiguous and suppressed-ambiguous ranges.

    PDF text layers often emit a checklist as alternating short label and
    description lines.  The words are domain-specific, but the repeated label
    spine (``1a``, ``1b``, ``2a`` ...) is not.

    A blank-delimited PDF block is *not* a safe table boundary: two-column
    extraction can interleave the end of a table with ordinary prose without
    inserting a blank line. Each region therefore remains locally anchored to
    a label cluster. Only a bare label followed by exactly one physical row and
    then another label proves row ownership. A complete prose-shaped island is
    retained as an ambiguous claim candidate. An unpunctuated ambiguous range
    stays outside the default pair universe but receives a distinct sentinel,
    making the uncertainty visible and opt-in verifiable instead of silent.
    """
    blocks: list[tuple[int, int]] = []
    ambiguous_visible: list[tuple[int, int]] = []
    ambiguous_suppressed: list[tuple[int, int]] = []
    physical_start = 0
    while physical_start < len(lines):
        while physical_start < len(lines) and not lines[physical_start].strip():
            physical_start += 1
        physical_end = physical_start
        while physical_end < len(lines) and lines[physical_end].strip():
            physical_end += 1
        if physical_start == physical_end:
            physical_start += 1
            continue
        labels = [
            index for index in range(physical_start, physical_end)
            if _CHECKLIST_ITEM_LINE_RE.match(lines[index].strip())
        ]
        run_start = 0
        last_certified_label: tuple[int, str] | None = None
        while run_start < len(labels):
            run_end = run_start + 1
            while (
                run_end < len(labels)
                and labels[run_end] - labels[run_end - 1] <= 6
            ):
                run_end += 1
            cluster = labels[run_start:run_end]
            first_label = cluster[0]
            last_label = cluster[-1]
            header_floor = max(physical_start, first_label - 12)
            alpha_label_indexes = [
                index for index in cluster
                if _CHECKLIST_ALPHA_LABEL_RE.match(lines[index])
            ]
            header_indexes = [
                index for index in range(header_floor, first_label)
                if _is_structural_checklist_header(lines[index])
            ]
            # Preserve legitimate standalone checklist items (``5``, ``9``)
            # when the complete spine is coherent.  Fall back to the suffixed
            # subsequence only when interposed page-number cells invalidate the
            # complete sequence; bare numbers cannot authorize a table alone.
            coherent = _coherent_checklist_label_sequence(cluster, lines)
            if not coherent:
                coherent = _coherent_checklist_label_sequence(
                    alpha_label_indexes, lines
                )
            enough_labels = len(alpha_label_indexes) >= 3 and coherent
            # A visible header can lower the count, never the progression
            # requirement.  Otherwise arbitrary numeric-looking prose becomes
            # a structural table merely because it happens to be nearby.
            continuation = (
                len(alpha_label_indexes) >= 2
                and bool(header_indexes)
                and coherent
            )
            first_value = _checklist_label(lines[first_label])
            continued_bare_cluster = bool(
                not alpha_label_indexes
                and coherent
                and header_indexes
                and last_certified_label is not None
                and first_value is not None
                and first_value[0] == last_certified_label[0] + 1
                and first_value[1] in ("", "a")
            )
            if enough_labels or continuation or continued_bare_cluster:
                header_owned_end = None
                if header_indexes:
                    header_group = [header_indexes[-1]]
                    for index in reversed(header_indexes[:-1]):
                        if header_group[0] - index != 1:
                            break
                        header_group.insert(0, index)
                    region_start = header_group[0]
                    header_owned_end = header_group[-1] + 1
                    caption_floor = max(physical_start, region_start - 3)
                    for index in range(
                        region_start - 1, caption_floor - 1, -1
                    ):
                        if _is_float_label(lines[index].strip()):
                            region_start = index
                            break
                else:
                    region_start = first_label

                # Preserve the historical region exactly unless an interior
                # gap forms complete prose. Split around the whole gap:
                # labels remain table rows, while every citation encoding in
                # the prose remains observable.
                cursor = region_start
                if header_owned_end is not None:
                    prefix = lines[header_owned_end:first_label]
                    prefix_is_prose = (
                        _contains_complete_prose(
                            prefix
                        )
                        or _contains_complete_physical_sentence(
                            prefix
                        )
                    )
                    if prefix:
                        if cursor < header_owned_end:
                            blocks.append((cursor, header_owned_end))
                        target = (
                            ambiguous_visible
                            if prefix_is_prose else ambiguous_suppressed
                        )
                        target.append((header_owned_end, first_label))
                        cursor = first_label
                for left, right in zip(cluster, cluster[1:]):
                    label_match = _CHECKLIST_ITEM_LINE_RE.match(
                        lines[left].strip()
                    )
                    label_has_inline_text = bool(
                        label_match
                        and lines[left].strip()[
                            label_match.end():
                        ].strip()
                    )
                    gap = lines[left + 1:right]
                    page_cell_indexes = {
                        index for index in range(left + 1, right)
                        if _PAGE_NUMBER_CELL_RE.fullmatch(lines[index])
                    }
                    row_gap = [
                        line for index, line in enumerate(gap, start=left + 1)
                        if index not in page_cell_indexes
                    ]
                    # A bare label followed by exactly one physical line and
                    # then the next label is the only unambiguous ownership
                    # shape available in flattened text. Longer gaps fail open:
                    # they may be interleaved prose from another PDF column,
                    # and suppressing them would be a silent citation miss.
                    bare_single_line_row = (
                        not label_has_inline_text and len(row_gap) == 1
                    )
                    if row_gap and not bare_single_line_row:
                        if cursor < left + 1:
                            blocks.append((cursor, left + 1))
                        target = (
                            ambiguous_visible
                            if _contains_complete_prose(row_gap)
                            else ambiguous_suppressed
                        )
                        target.append((left + 1, right))
                        cursor = right
                last_label_match = _CHECKLIST_ITEM_LINE_RE.match(
                    lines[last_label].strip()
                )
                last_label_has_inline_text = bool(
                    last_label_match
                    and lines[last_label].strip()[
                        last_label_match.end():
                    ].strip()
                )
                region_end = min(physical_end, last_label + 1)
                if (
                    not last_label_has_inline_text
                    and last_label + 1 < physical_end
                ):
                    # With no successor label, no following line has proven
                    # row ownership.  Keep at most the immediate physical row
                    # ambiguous; extending across wrapped-looking text here
                    # silently eats adjacent prose and its citations.
                    tail_end = min(last_label + 2, physical_end)
                    target = (
                        ambiguous_visible
                        if _contains_complete_prose(
                            lines[last_label + 1:tail_end]
                        )
                        else ambiguous_suppressed
                    )
                    target.append((last_label + 1, tail_end))
                if cursor < region_end:
                    blocks.append((cursor, region_end))
                last_certified_label = _checklist_label(lines[last_label])
            run_start = run_end
        physical_start = physical_end + 1

    # Nearby header/label discoveries can overlap.  Coalesce only overlapping
    # ranges; a prose interval between two table continuations must remain prose.
    merged: list[tuple[int, int]] = []
    for start, end in sorted(blocks):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    def merge_ranges(
        ranges: list[tuple[int, int]],
    ) -> list[tuple[int, int]]:
        result: list[tuple[int, int]] = []
        for start, end in sorted(ranges):
            if start >= end:
                continue
            if result and start <= result[-1][1]:
                result[-1] = (
                    result[-1][0],
                    max(result[-1][1], end),
                )
            else:
                result.append((start, end))
        return result

    return (
        merged,
        merge_ranges(ambiguous_visible),
        merge_ranges(ambiguous_suppressed),
    )
