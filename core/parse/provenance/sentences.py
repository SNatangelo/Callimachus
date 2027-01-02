# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Sentence lists and character-exact layout contributor provenance."""
from .markers import STRUCTURAL_TABLE_SENTINEL, STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL


class SegmentedSentences(list):
    """A normal sentence list with optional, layout-only per-sentence lineage.

    It intentionally remains a ``list[str]`` for every existing citation
    scheme.  Consumers that do not know about lineage therefore retain their
    exact API and behaviour; claim construction can opt in through the public
    ``lineage`` attribute.
    """

    def __init__(self, values=(), *, lineage=None):
        super().__init__(values)
        self.lineage = list(lineage or [])


def _canonical_with_origins(text: str, trace: list[dict | None]):
    """Whitespace-fold *text* while preserving the physical-line contributor.

    This mirrors the only lossy sentence-segmentation transformation relevant
    to lineage (visual newline -> space).  It does not inspect words, titles,
    citation syntax, or paper-specific vocabulary.
    """
    chars: list[str] = []
    origins: list[dict | None] = []
    pending_space = False
    for line, item_trace in zip(text.split("\n"), trace):
        line = line.replace(STRUCTURAL_TABLE_SENTINEL, "").replace(
            STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL, ""
        )
        interruption_offsets = iter(
            item_trace.get("page_layout_interruption_offsets", ())
        ) if item_trace is not None else iter(())
        repaired_offsets = iter(
            item_trace.get("page_layout_repaired_offsets", ())
        ) if item_trace is not None else iter(())
        next_interruption = next(interruption_offsets, None)
        next_repaired = next(repaired_offsets, None)
        for source_offset, char in enumerate(line):
            if char.isspace():
                pending_space = bool(chars)
                continue
            if pending_space and chars:
                chars.append(" ")
                origins.append(None)
            pending_space = False
            chars.append(char)
            if item_trace is not None and (
                (next_interruption is not None and source_offset >= next_interruption)
                or (next_repaired is not None and source_offset >= next_repaired)
            ):
                origin = dict(item_trace)
                if next_interruption is not None and source_offset >= next_interruption:
                    origin["page_layout_interruption"] = True
                    next_interruption = next(interruption_offsets, None)
                if next_repaired is not None and source_offset >= next_repaired:
                    origin["page_layout_repaired"] = True
                    next_repaired = next(repaired_offsets, None)
                origins.append(origin)
            else:
                origins.append(item_trace)
        pending_space = True
    return "".join(chars).strip(), origins


def _lineage_for_sentences(sentences: list[str], isolated: str,
                           trace: list[dict | None]) -> list[dict]:
    """Attach observable layout contributors to each emitted sentence.

    The matching is ordered and character-exact after whitespace folding.  A
    failure is represented as ``unavailable`` rather than guessed from text.
    """
    flat, origins = _canonical_with_origins(isolated, trace)
    cursor = 0
    lineage: list[dict] = []
    incompatible = frozenset({
        "heading", "float", "table", "layout", "ambiguous_layout",
        "ambiguous_table",
    })
    kind_by_line = {
        item["line_start"]: item["kind"]
        for item in trace
        if isinstance(item, dict) and item.get("line_start") is not None
    }
    for sentence in sentences:
        canonical = " ".join(
            sentence.replace(STRUCTURAL_TABLE_SENTINEL, "").replace(
                STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL, ""
            ).split()
        )
        start = flat.find(canonical, cursor) if canonical else -1
        if start < 0:
            lineage.append({
                "version": 1,
                "status": "unavailable",
                "segment_kinds": [],
                "boundary_kinds": [],
                "crosses_incompatible_segments": False,
                "recovered": False,
            })
            continue
        end = start + len(canonical)
        cursor = end
        contributors: list[dict] = []
        contributor_ids: set[int] = set()
        for item_trace in origins[start:end]:
            item_trace_id = id(item_trace)
            if item_trace is not None and item_trace_id not in contributor_ids:
                contributors.append(item_trace)
                contributor_ids.add(item_trace_id)
        kinds = [item["kind"] for item in contributors]
        unique_kinds = list(dict.fromkeys(kinds))
        line_numbers = [item["line_start"] for item in contributors]
        first_line = min(line_numbers) if line_numbers else None
        after_layout_lowercase = bool(
            canonical
            and canonical[0].islower()
            and first_line is not None
            and kind_by_line.get(first_line - 1) in incompatible
        )
        explicitly_ambiguous = bool({
            "ambiguous_layout", "ambiguous_table",
        }.intersection(unique_kinds))
        crosses_incompatible = explicitly_ambiguous or (
            "prose" in unique_kinds
            and any(kind in incompatible for kind in unique_kinds)
        ) or after_layout_lowercase
        page_layout_repaired = any(
            item.get("page_layout_repaired") for item in contributors
        )
        recovered = (
            (len(set(line_numbers)) > 1 or page_layout_repaired)
            and not crosses_incompatible
        )
        status = "ambiguous" if crosses_incompatible else (
            "recovered" if recovered else "clean")
        lineage.append({
            "version": 1,
            "status": status,
            "segment_kinds": unique_kinds,
            "boundary_kinds": (
                (["line_fold"] if len(set(line_numbers)) > 1 else [])
                + (
                    ["lowercase_continuation_after_layout"]
                    if after_layout_lowercase else []
                )
                + (
                    ["checklist_boundary_ambiguous"]
                    if explicitly_ambiguous else []
                )
                + (
                    ["page_layout_interruption"]
                    if any(item.get("page_layout_interruption") for item in contributors)
                    else []
                )
                + (["page_layout_repaired"] if page_layout_repaired else [])
            ),
            "crosses_incompatible_segments": crosses_incompatible,
            "recovered": recovered,
            "line_start": first_line,
            "line_end": max(line_numbers) if line_numbers else None,
            "raw_start": min((item["raw_start"] for item in contributors), default=None),
            "raw_end": max((item["raw_end"] for item in contributors), default=None),
        })
    return lineage
