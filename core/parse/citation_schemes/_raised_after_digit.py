#!/usr/bin/env python3
# core/parse/citation_schemes/_raised_after_digit.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A number raised right after a digit: citation or exponent?

"a grid of 5\u00b2", "1.5\u00b3 times", "week 12\u00b3" look exactly like a citation glued to a
number.  A link that Word or the PDF keeps to the source settles it: the number is a
citation.  A missing link proves nothing: then only the rest of the document can
tell, when it cites with brackets.  Losing a citation is worse than keeping an
exponent, so even then only one number, a plausible power after a bare number, to
a reference that is cited elsewhere too, is read as an exponent.  Markers raised
after a word, a name or punctuation are never touched."""

from __future__ import annotations

import re

try:
    from core.parse.extractors.superscript import link_key
    from core.parse.sentence_segmentation import _PAR_STRUCTURE_RE
    from core.parse.superscript_exponent import is_plausible_power
except ImportError:
    from extractors.superscript import link_key  # type: ignore[no-redef]
    from sentence_segmentation import _PAR_STRUCTURE_RE  # type: ignore[no-redef]
    from superscript_exponent import is_plausible_power  # type: ignore[no-redef]

_TO_RAISED = str.maketrans("0123456789-−‐‑", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁻⁻⁻")
# "5", "1,5", "1,024" on their own: not the end of "HER2", "PD-L1" or "COVID-19".
_BARE_NUMBER_RE = re.compile(r"(?<![\w.,])(?<![^\W\d_][-‐‑–])\d+(?:[.,]\d+)*$")
_YEAR_RE = re.compile(r"(?:19|20)\d\d")
# How far back a link's text is looked for; a whole line would be quadratic.
_NEAR = 200


def _bare_number(left: str) -> str:
    """The number on its own that *left* ends with, a year aside; else ""."""
    number = _BARE_NUMBER_RE.search(left[-_NEAR:])
    if not number or _YEAR_RE.fullmatch(number.group()):
        return ""
    return number.group()


def link_anchors(linked_raised, link_layer) -> list[str]:
    """The text up to the end of every linked number: Word fields or PDF links."""
    anchors = [link_key(before + str(number)) for before, number in linked_raised or []]
    for cite in getattr(link_layer, "citations", None) or []:
        # A generous PDF rectangle also covers the digits before the raised ones:
        # the line up to the end of the link ends the same way either way.
        if getattr(cite, "through", ""):
            anchors.append(link_key(cite.through))
    return anchors


def linked_test(anchors):
    """``(sentence, span) -> bool``: whether a link ties a number there to its source."""
    by_end: dict[str, list[str]] = {}
    for key in anchors:
        by_end.setdefault(key[-1:], []).append(key)

    def linked(sentence: str, span: tuple[int, int]) -> bool:
        start, end = span
        head, raw = sentence[max(0, start - _NEAR):start], sentence[start:end]
        short = len(link_key(head))
        for number in re.finditer(r"\d+", raw):
            target = link_key(head + raw[:number.end()])
            if short > 1 and any(
                    len(key) > len(number.group()) + 1
                    and (target.endswith(key) or key.endswith(target))
                    for key in by_end.get(target[-1:], ())):
                return True
        return False
    return linked


def exponents(sentences: list[str], per_sentence: list[list], scopes,
              by_scope, anchors: list[str] = (),
              listed=None) -> dict[int, list[tuple[object, str]]]:
    """``{sentence index: [(marker, reason)]}`` for the raised numbers that are exponents.

    *scopes* and *by_scope* are the chapter or appendix lists; both are None for a
    document with one reference list, whose numbers are *listed*.
    """
    linked = linked_test(anchors)

    def scope_of(index):
        if by_scope is None:
            return ""
        return scopes[index] if scopes and index < len(scopes) else None

    def resolves(index, marker) -> bool:
        """A bracket that cites the list, unlike "equation [1]" or "[2011]"."""
        rows = listed if by_scope is None else by_scope.get(scope_of(index))
        return (rows is None or set(marker.nums) <= set(rows)) and not (
            _PAR_STRUCTURE_RE.search(sentences[index][:marker.span[0]][-_NEAR:].rstrip()))

    def after_digit(index, marker) -> bool:
        """A raised number right after a digit that no link vouches for."""
        start = marker.span[0]
        return (marker.kind == "sup" and start > 0
                and sentences[index][start - 1].isdecimal()
                and not linked(sentences[index], marker.span))

    flat = [(i, mk, after_digit(i, mk))
            for i, markers in enumerate(per_sentence) for mk in markers]
    if not any(ambiguous for _, _, ambiguous in flat):
        return {}
    # "(n)" counts only where nothing else outnumbers it (numeric.build drops it).
    n_par = sum(mk.kind == "par" for _, mk, _ in flat)
    with_par = len(flat) - n_par < 5 or len(flat) - n_par < 3 * n_par
    sure: dict[object, list[tuple[int, object]]] = {}
    for i, mk, ambiguous in flat:
        if not ambiguous and (with_par or mk.kind != "par"):
            sure.setdefault(scope_of(i), []).append((i, mk))
    elsewhere = {scope: {n for _, mk in rows for n in mk.nums}
                 for scope, rows in sure.items()}

    def may_be_exponent(index, marker) -> bool:
        """One number, a plausible power of a bare number, to a reference cited
        elsewhere too."""
        sentence, (start, end) = sentences[index], marker.span
        base = _bare_number(sentence[:start])
        return (bool(base) and len(marker.nums) == 1
                and marker.nums[0] in elsewhere.get(scope_of(index), ())
                and is_plausible_power(sentence[max(0, start - _NEAR):start - len(base)],
                                       base, marker.nums[0], sentence[end:end + _NEAR]))

    others = [(i, mk) for i, mk, ambiguous in flat if mk.kind == "sup" and not ambiguous]
    n_brackets = sum(mk.kind == "brk" and resolves(i, mk) for i, mk, _ in flat)
    found: dict[int, list[tuple[object, str]]] = {}
    if n_brackets >= 5 and n_brackets >= 3 * len(others):
        for i, mk, ambiguous in flat:
            if ambiguous and may_be_exponent(i, mk):
                found.setdefault(i, []).append((mk, "exponent_bracket_style"))
    return found


def printed(marker_raw: str) -> str:
    """A ``⟦SUP:n⟧`` marker back as the raised characters it stood for."""
    return marker_raw.removeprefix("⟦SUP:").removesuffix("⟧").translate(_TO_RAISED)


def as_printed(sentence: str, markers: list) -> str:
    """*sentence* with each of these markers back as raised characters."""
    for marker in sorted(markers, key=lambda mk: mk.span[0], reverse=True):
        start, end = marker.span
        sentence = sentence[:start] + printed(sentence[start:end]) + sentence[end:]
    return sentence
