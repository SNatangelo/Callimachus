#!/usr/bin/env python3
# core/parse/raised_style.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""When the readings that turn a raised number into a citation apply.

A document has one citation style.  "600 mg³" read as citation 3 is a fallback for a
document that cites by raised numbers and has no links tying them to its list, so a
document is read once as printed; only if its own citations show that style is it
read a second time with the fallback.  Unsure means the first reading."""

from __future__ import annotations

from contextvars import ContextVar
import functools

# "" not raised numbers, or not known yet; "linked" raised numbers whose links decide;
# "new" raised numbers with no links: the fallback readings apply.
STATE: ContextVar[str] = ContextVar("raised_style", default="")
# Set by a reading that cites a bracketed list right after a printed interval.
_CITED_INTERVAL: ContextVar[bool] = ContextVar("cited_interval", default=False)


# So many "[4]", or sentences with "(Rossi, 2001)", show that the document cites that way.
_OTHER_STYLE_BRACKETS, _OTHER_STYLE_SENTENCES = 2, 3


def reads_new() -> bool:
    return STATE.get() == "new"


def note_cited_interval() -> None:
    _CITED_INTERVAL.set(True)


def _places_by_author_year(sentences: list[str]) -> int:
    try:  # here: the author-year parser is large and only this asks for it
        from core.parse import authoryear
    except ImportError:
        import authoryear
    return sum(1 for sentence in sentences if authoryear.find_intext(sentence))


def state_of(per_sentence: list[list], listed, sentences: list[str],
             linked_raised=None, link_layer=None) -> str:
    """The state the markers of a first reading show.

    Raised markers must repeat and outnumber the bracketed or parenthesised ones
    whose numbers are all in the reference list.  Two "[4]" or three sentences citing by
    author and year show another style: the raised numbers may be footnotes.  The document is linked when most of its raised
    markers have a link."""
    found = [[mk.kind for mk in markers if mk.nums and all(n in listed for n in mk.nums)]
             for markers in per_sentence]
    kinds = [kind for sentence in found for kind in sentence]
    raised = kinds.count("sup")
    if raised < 2 or raised <= len(kinds) - raised:
        return ""
    # "[4, 5]" may be an interval printed in a raised-number paper; "[4]" is a citation.
    if sum(mk.kind == "brk" and len(mk.nums) == 1 and mk.nums[0] in listed
           for markers in per_sentence for mk in markers) >= _OTHER_STYLE_BRACKETS:
        return ""
    if _places_by_author_year(sentences) >= min(
            _OTHER_STYLE_SENTENCES, sum("sup" in sentence for sentence in found)):
        return ""
    links = len(linked_raised or ()) + len(getattr(link_layer, "citations", None) or ())
    return "linked" if 2 * links >= raised else "new"


def reads_by_style(parse):
    """Read a document again when its first reading shows the raised-number style and
    the second one can differ: with links, only over a bracketed list after an interval."""
    @functools.wraps(parse)
    def wrapper(path, window, citations_mode="auto", **options):
        _CITED_INTERVAL.set(False)
        result, debug_md = parse(path, window, citations_mode, **options)
        state = result["_debug"].pop("raised_reading", "")
        if not state:
            return result, debug_md
        result["_debug"]["raised_reading"] = state
        if result["manuscript"]["ocr"] or (state == "linked" and not _CITED_INTERVAL.get()):
            return result, debug_md  # OCR reads no raised numbers
        if options.get("interactive"):  # the mode was asked once: do not ask again
            citations_mode = result["manuscript"]["citation_mode"]
            options["interactive"] = False
        token = STATE.set(state)
        try:
            result, debug_md = parse(path, window, citations_mode, **options)
        finally:
            STATE.reset(token)
        result["_debug"]["raised_reading"] = state
        return result, debug_md
    return wrapper
