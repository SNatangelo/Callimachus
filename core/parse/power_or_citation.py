#!/usr/bin/env python3
# core/parse/power_or_citation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Raised numbers read as powers that may be citations, for a warning only.

A square and a note in one raised group after a unit per length, "W/m²,²⁴", is told
where the paper cites by raised numbers.  "10²" is read as a power (superscript_exponent.is_exponent), never as "10" followed by
citation 2.  Where nothing around it says power, the reader is told what was left out.
Nothing here changes the text or the markers.  Only the manuscript is searched: the
extractors do it when they are called with ``manuscript_ocr``, which no source is.
"""

from __future__ import annotations

import re

try:
    from core.parse.raised_style import reads_new
    from core.parse.superscript_exponent import UNIT_TOKENS, split_unit_power
    from core.parse.word_lists import any_of, word_list
except ImportError:  # standalone use, as the extractors allow
    from raised_style import reads_new
    from superscript_exponent import UNIT_TOKENS, split_unit_power
    from word_lists import any_of, word_list

_RAISED = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_TO_RAISED = str.maketrans("0123456789", _RAISED)
_TO_PLAIN = str.maketrans(_RAISED, "0123456789")
_RAISED_AFTER_TEN_RE = re.compile(
    rf"(?<!\S)10 ?(?:([{_RAISED}]{{1,3}})(?![{_RAISED}⁻])|<sup>\s*(\d{{1,3}})\s*</sup>|\^(\d{{1,3}})\^)",
    re.I)
# "100 W/m²,²⁴": a power and a note in one group after a unit per length that is not split.
_NOTE_AFTER_PER_LENGTH_RE = re.compile(
    r"(?<![\w.,])(?P<base>\d+(?:[.,]\d+)? ?[A-Za-zµμ]{0,4}(?:/min)?/(?:mm|cm|m))"
    r"(?:[²³],(?P<typed>[⁰¹²³⁴-⁹]+)|<sup>\s*[23]\s*,\s*(?P<tag>\d{1,3})\s*</sup>"
    r"|\^[23],(?P<caret>\d{1,3})\^|⟦SUP:[23],(?P<mark>\d{1,3})⟧)")
_FLAT_AFTER_TEN_RE = re.compile(r"(?<!\S)10(\d{1,3})(?![\d.,]*\d)")
_MARKER_RE = re.compile(r"⟦SUP:([^⟧]*)⟧")
_RAISED_TAG_RE = re.compile(r"<sup>\s*([\d\s,\-–]+?)\s*</sup>", re.I)
_BREAK_RE = re.compile(r"<(?:br|/?p|/?div)\b[^<>]*>", re.I)
# One that the slice cuts at its start too: "up>25</sup>".
_TAG_RE = re.compile(r"</?[a-z][^<>]*>|^/?s?u?[pb]>", re.I)
_PARAGRAPH_RE = re.compile(r"\n\s*\n")
_BRACKET_RE = re.compile(r"\[\s*\d{1,3}(?:\s*[,\-–]\s*\d{1,3})*\s*\]")

# Another power of ten beside this one: "10³ to 10⁵", "10⁶ and 10⁷".
_TEN = rf"10\s?(?:[{_RAISED}]|<sup>|\^|[1-9]\d?\b)"
_JOIN = r"\s*(?:,|and|or|to|through|versus|vs\.?|[-−–~])\s*"
_POWER_BEFORE_RE = re.compile(
    r"(?:[\d×·*/^=<>≤≥≈~±+−–-]|(?:^|\s)x"
    rf"|\b(?:{any_of(word_list('number_words', 'nouns_before_a_power_of_ten'))})\b[^.;:]{{0,20}}"
    rf"|{_TEN}\S{{0,8}}{_JOIN})\s*$", re.I)
_POWER_AFTER_RE = re.compile(rf"\s*(?:[/×·*^=+]|[-−–~]\s*\w|x\s|{_JOIN}{_TEN})", re.I)
# What may follow a citation that closes a phrase.  Any other word reads as the thing
# counted ("10⁶ cells"), so the number is a power.
_PHRASE_WORDS = frozenset(word_list("number_words", "words_after_a_closed_phrase"))
_LABEL_BEFORE_RE = re.compile(rf"\b(?!(?:{any_of(word_list('number_words', 'capitalised_words_not_labels'))})\b)"
                              r"[A-Z][\w-]*\s+$")
_NEXT_WORD_RE = re.compile(r"\s*([^\W\d_]+)")


def _reads_as_power(before: str, after: str) -> bool:
    if _POWER_BEFORE_RE.search(before) or _POWER_AFTER_RE.match(after):
        return True
    word = _NEXT_WORD_RE.match(after)
    if word is None:
        return False  # punctuation, or the end of the line or paragraph
    word = word.group(1)
    if word in UNIT_TOKENS:
        return True
    return not (word.lower() in _PHRASE_WORDS
                or (_LABEL_BEFORE_RE.search(before) and word.endswith("ed")))


def _own_paragraph(before: str, after: str, fmt: str) -> str:
    """``after`` up to the end of its paragraph, where one newline can be that end.

    HTML keeps the wraps of its source and a table has a cell per line, so only below a
    sentence, and where the next line opens as one: not "CFU/ml", "Pa of pressure" or "cells".
    A title such as "Dilute the culture to 10⁴" names an amount."""
    line = before.rsplit("\n", 1)[-1]
    if fmt not in ("docx", "html") or len(line.split()) < 4 or line.split()[-1].lower() == "to":
        return after
    for newline in re.finditer("\n", after):
        word = _NEXT_WORD_RE.match(after, newline.end())
        if word and word[1].istitle() and word[1] not in (*UNIT_TOKENS, "Pa", "Cells"):
            return after[:newline.start()]
    return after


def _candidate(text: str, start: int, end: int, number: str, fmt: str = "") -> dict | None:
    """The place at ``text[start:end]`` ("10" and its raised number), None for a power."""
    after = text[end:end + 40]
    for newline in re.finditer("\n", after):
        if _PARAGRAPH_RE.match(text, end + newline.start()):  # its blank line may end further on
            after = after[:newline.start()]
            break
    before = _PARAGRAPH_RE.split(text[max(0, start - 60):start])[-1]
    own = re.sub(r"\s+", " ", _own_paragraph(before, after, fmt))
    after, before = re.sub(r"\s+", " ", after), re.sub(r"\s+", " ", before)
    if int(number) < 1 or _reads_as_power(before, own):
        return None
    raised = _RAISED_TAG_RE.sub(
        lambda m: m.group(1).translate(_TO_RAISED), f"{before}10{number.translate(_TO_RAISED)}{after}")
    raised = _MARKER_RE.sub(lambda m: m.group(1).translate(_TO_RAISED), raised)
    raised = _TAG_RE.sub("", _BREAK_RE.sub(" ", raised))
    words = raised.split(" ")
    # Whole words only: the slices may open and close inside one.
    if start > 60 and len(words) > 3:
        words = words[1:]
    if len(after) == 40:
        words = words[:-1]
    return {"number": int(number), "before": before, "context": " ".join(words).strip()}


def count_bracket_citations(text: str) -> int:
    """How many times the prose cites as "[1]" or "[2, 3]": citations, not numbers.

    One that opens its line is not counted: that is how a reference list labels its
    entries, and the text read here may still hold the list."""
    return sum(
        bool(text[max(0, m.start() - 80):m.start()].rsplit("\n", 1)[-1].strip())
        and all(int(n) for n in re.findall(r"\d+", m.group()))
        for m in _BRACKET_RE.finditer(text))


def _after_per_length(text: str) -> list[dict]:
    """The notes lost in one raised group with a square or a cube, "5 N/m²,³"."""
    found = []
    for m in _NOTE_AFTER_PER_LENGTH_RE.finditer(text):
        if split_unit_power(m["base"], "2,1"):
            continue  # read as a power and a citation
        number = (m["typed"] or m["tag"] or m["caret"] or m["mark"]).translate(_TO_PLAIN)
        found.append({"number": int(number), "base": m["base"], "before": "",
                      "context": _MARKER_RE.sub(
                          lambda mark: mark[1].translate(_TO_RAISED), _TAG_RE.sub("", m.group()))})
    return found


def raised_after_ten(text: str, fmt: str = "") -> list[dict]:
    """The possible citations in a text that still shows which digits are raised."""
    found = []
    for m in _RAISED_AFTER_TEN_RE.finditer(text):
        number = next(g for g in m.groups() if g).translate(_TO_PLAIN)
        found.append(_candidate(text, m.start(), m.end(), number, fmt))
    return [item for item in found if item] + (_after_per_length(text) if reads_new() else [])


def flat_after_ten(text: str, is_raised) -> list[dict]:
    """The same for PDF text ("102"), where only ``is_raised(line, start, digits)`` knows."""
    found = []
    line_start = 0
    for line in text.split("\n"):
        for m in _FLAT_AFTER_TEN_RE.finditer(line):
            if is_raised(line, m.start(1), m.group(1)):
                found.append(_candidate(
                    text, line_start + m.start(), line_start + m.end(), m.group(1)))
        line_start += len(line) + 1
    return [item for item in found if item]


def keep_possible_citations(extract_meta, body: str, references: list, numeric: bool) -> None:
    """Reduce the extractor's candidates to the snippets worth a warning.

    Only where the document cites by raised numbers, the list has an entry with that
    number, and the place is in the prose rather than in a reference."""
    candidates = extract_meta.pop("raised_after_ten", None)
    if not candidates or not numeric:
        return
    if len(_MARKER_RE.findall(body)) <= len(_BRACKET_RE.findall(body)):
        return
    numbers = {reference.get("ref_number") for reference in references}
    # A candidate may have been seen before its document's typed characters were marked.
    def plain(text: str) -> str:
        return re.sub(r"\W+", "", _MARKER_RE.sub(lambda m: m.group(1).translate(_TO_RAISED), text))

    # In HTML a raised number just above it can still be a tag there ("ml<sup>25</sup>"), and a
    # plain number in the prose.
    def bare(text: str) -> str:
        return plain(_TAG_RE.sub(" ", text)).translate(_TO_PLAIN)

    prose, bare_prose = plain(body), bare(body)
    contexts = [
        item["context"] for item in candidates
        if item["number"] in numbers and (
            plain(item["before"])[-20:] + plain(item.get("base", "10")) in prose
            or bare(item["before"])[-20:] + bare(item.get("base", "10")) in bare_prose)]
    if contexts:
        extract_meta["possible_citations"] = contexts


def warning_text(contexts: list[str], shown: int | None = 3) -> str:
    """One line for all the places; it quotes the first *shown*, or all with None."""
    quoted = "; ".join(f'"{context}"' for context in contexts[:shown])
    more = len(contexts) - len(contexts[:shown])
    why = ('A bracketed number that may be something else is not read as a citation'
           if all(context.startswith("typed [") for context in contexts) else
           'A raised number after a bare "10" or a unit is read as a power, not as a citation')
    return (f'possible citations left out: {len(contexts)}. {why}: {quoted}'
            f"" + (f"; and {more} more (all of them in parse_debug.md)" if more else ""))
