# core/parse/reference_readers/_cut_journal.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Give back to the journal the words a structural reader took for a title.

"Smith, J.; Jones, K. J. Am. Chem. Soc. 2019, 141, 1234-1240" prints no title: "Am" is
part of the journal, and the "J." before it may be too.
"""

from __future__ import annotations

import re

try:
    from core.parse.journal_abbreviations import opens_a_journal_name
except ImportError:
    from journal_abbreviations import opens_a_journal_name

from ._field_utils import field

_FIRST_STOP_RE = re.compile(r"\.\s")
RULE = "titleless:shortened-journal-name"
_LAST_J_RE = re.compile(r"\.\s*J\.$")


def without_cut_journal_name(entry: str, record: dict) -> dict:
    """*record* without a title that is the start of its shortened journal name."""
    fields = record.get("fields") or {}
    title, journal = fields.get("title"), fields.get("journal")
    if record.get("status") != "parsed" or title is None or len(title["spans"]) != 1:
        return record
    start, end = title["spans"][0]["start"], title["spans"][0]["end"]
    if not opens_a_journal_name(entry[start:end], entry[end:]):
        return record
    kept = {name: item for name, item in fields.items() if name not in ("title", "journal")}
    authors = _without_last_j(entry, fields.get("authors"), start)
    if authors is not None:
        # "Jones, K. J. Am. Chem. Soc.": the "J." is the author's or the journal's, so the
        # author keeps the sure initial and the journal is left out.
        return {**record, "fields": {**kept, "authors": authors}, "conflicts": [
            *record.get("conflicts", []),
            {"field": "journal", "reason": "ambiguous_author_journal_boundary"}]}
    if journal is not None and len(journal["spans"]) == 1 and journal["spans"][0]["start"] >= end:
        journal_end = journal["spans"][0]["end"]
        kept["journal"] = field(entry[start:journal_end], entry, start, journal_end, RULE)
    return {**record, "fields": kept}


def journal_follows(entry: str, names_end: int, start: int) -> bool:
    """Whether a shortened journal name opens at *start*, right after the author list."""
    stop = _FIRST_STOP_RE.search(entry, start)
    return (stop is not None and _LAST_J_RE.search(entry[:names_end]) is None
            and opens_a_journal_name(entry[start:stop.start()], entry[stop.start():]))


def _without_last_j(entry: str, authors: dict | None, title_start: int) -> dict | None:
    """The authors without the "J." that ends the last of them right before the journal."""
    if authors is None:
        return None
    last = authors["spans"][-1]
    name = entry[last["start"]:last["end"]]
    cut = _LAST_J_RE.search(name)
    if cut is None or entry[last["end"]:title_start].strip():
        return None
    end = last["start"] + cut.start() + 1
    shorter = entry[last["start"]:end]
    return {**authors, "value": [*authors["value"][:-1], shorter],
            "spans": [*authors["spans"][:-1], {"start": last["start"], "end": end, "raw_value": shorter}]}
