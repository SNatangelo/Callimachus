#!/usr/bin/env python3
# core/parse/extractors/tex_typed_keys.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
r"""What ``\cite{3}`` means above a reference list typed by hand ("3. Castro L, ...").

No \bibitem defines the keys of such a document, so they were numbered in the order in
which the text cites them, and ``\cite{3}`` cited first was checked against reference 1.
A key that is a plain number is the number printed in the list.
"""

from __future__ import annotations

import re
from collections import Counter

try:
    from core.parse.format_handlers.latex import parse_references, split_body_bibliography
    from core.parse.manuscript_input import CitationsWithoutList
    from core.parse.parsing_common import _structured_numbered_labels
except ImportError:  # pragma: no cover - standalone execution
    from format_handlers.latex import parse_references, split_body_bibliography
    from manuscript_input import CitationsWithoutList
    from parsing_common import _structured_numbered_labels

# "1. Smith", "[1] Smith" and "(1) Smith" keep no label in their entry: the parser reads it as
# the entry's number.  Of the other labels it reads only the entry, numbered by its place, and so
# with a short list from "[21]" or "(21)" on.  "[21]" reaches it as "⟦21⟧".
_LABEL_IN_ENTRY_RE = re.compile(
    r"\s*(?:⟦\s*(\d{1,3})\s*⟧|\((\d{1,3})\)|\$\s*\^\s*(\d{1,3})\s*\$|(\d{1,3})\s)")
_BARE_FORM = 4
_OPENING_NUMBER_RE = re.compile(r"(?m)^\W*(\d{1,3})\b")
_MARKER_RE = re.compile(r"\[\d+(?:,\d+)*\]")  # as the extractor writes \cite
_TYPED_BRACKET_RE = re.compile(r"[\[(⟦][^\[\]()⟦⟧]*[\])⟧]")
_NUMBER_OR_RANGE_RE = re.compile(r"\b(\d{1,3})(?:\s*[-–—]{1,3}\s*(\d{1,3}))?\b")


def _printed_numbers(biblio: str, references: list[dict]) -> list[tuple[int, int]]:
    """(printed number, number given by the parser) of each entry that prints one."""
    if _structured_numbered_labels(biblio.strip()):
        return [(ref["ref_number"], ref["ref_number"]) for ref in references]
    labels = [_LABEL_IN_ENTRY_RE.match(ref["raw_entry"]) for ref in references]
    if not labels or labels[0] is None:
        return []
    # Like the first one: "12 Suppl 1" that opens a wrapped line is no label below "$^1$".
    form = labels[0].lastindex
    printed = [(int(label[form]), ref["ref_number"]) for label, ref in zip(labels, references)
               if label is not None and label.lastindex == form]
    if form == _BARE_FORM:
        # "5 Rights Foundation. ..." opens with a name: bare numbers are labels when every
        # entry has one, and they go up from 1.
        numbers = [number for number, _ref_number in printed]
        if len(numbers) < len(references) or numbers[0] != 1 or numbers != sorted(set(numbers)):
            return []
    return printed


def _numbers_in_brackets(body: str) -> set[int]:
    """The numbers that the text itself prints as "(4)", "[4]" or "(3-5)"."""
    found: set[int] = set()
    for group in _TYPED_BRACKET_RE.findall(_MARKER_RE.sub(" ", body)):
        for first, last in _NUMBER_OR_RANGE_RE.findall(group):
            found.update(range(int(first), int(last or first) + 1))
    return found


def _some(keys: list[str]) -> str:
    return ", ".join(f"\\cite{{{key}}}" for key in keys[:5]) + (", ..." if len(keys) > 5 else "")


def _beyond_999(keys: list[str], last: int, what="The reference list typed by hand goes",
                remedy="Write the references with \\bibitem or in a .bib file, no more than 999 of them,",
                ) -> CitationsWithoutList:
    return CitationsWithoutList(
        f"{what} up to number {last}. Citations can be followed only up to number 999, which leaves "
        f"no number for {_some(keys)}. {remedy} and run the verification again.")


def _too_many_keys(cited: int, without: list[str]) -> CitationsWithoutList:
    """The references stay within 999, and the cited keys that have no entry go beyond."""
    return CitationsWithoutList(
        f"The text cites {cited} different \\cite keys, and {len(without)} of them "
        f"{'has' if len(without) == 1 else 'have'} no entry in the reference list: {_some(without)}. "
        "Citations can be followed only up to number 999, and with these keys the numbers go beyond it. "
        "Add the missing entries or correct the keys, keep no more than 999 works, and run the "
        "verification again.")


def typed_references(text: str, bib_source: str | None = None) -> set[int]:
    """The numbers of the references typed by hand in ``text``."""
    return {ref["ref_number"] for ref in parse_references(
        split_body_bibliography(text, meta={"bib_source": bib_source})[1])}


def refuse_numbers_beyond_999(numbers: dict[str, int], references) -> None:
    r"""Stop when the number of a cited key is one that no marker can hold: the citation would
    vanish, and its sentence would pass as uncited.  ``references`` holds the numbers of the
    references; without any, the parser stops the document itself."""
    beyond = [key for key, number in numbers.items() if number > 999]
    if not beyond or not references:
        return
    if max(references) > 999:
        raise _beyond_999(beyond, max(references), "The references of this document go",
                          "Keep no more than 999 of them, or verify the document in parts,")
    raise _too_many_keys(len(numbers), [key for key, number in numbers.items() if number not in references])


def typed_key_numbers(render, by_order: dict[str, int]) -> tuple[dict, dict]:
    r"""The number to print for each \cite key, and those among them that name no reference.

    ``render(number_of)`` gives the document with ``number_of(key)`` for each key; ``by_order``
    numbers them in order.  The list is read as the parser will read it.  Nothing changes without
    a plain number among the keys, or without printed numbers in the list.  A plain number that no
    entry prints, or that two entries print, gets a number that no entry has: the citation is then
    reported as one without a reference.  So does a name beside plain numbers that do name entries:
    the text numbers its citations as the list does, and nothing says which entry the name means.
    Otherwise names keep their order.  A key whose entry is numbered 1000 or more, or that no number
    is left for, stops the document: no marker can hold it, and its sentence would pass as uncited.
    """
    plain = {key: int(key) if len(key) < 10 else 0
             for key in by_order if re.fullmatch(r"[0-9]+", key)}
    if not plain:
        return by_order, by_order
    # With their own numbers: which entries below the list belong to it depends on what is cited.
    text = render({**by_order, **plain}.__getitem__)
    body, biblio, _debug, _end = split_body_bibliography(text, meta={"bib_source": None})
    references = parse_references(biblio)
    printed = _printed_numbers(biblio, references)
    if not printed:
        return by_order, by_order
    times = Counter(number for number, _ref_number in printed)
    entry = {number: ref_number for number, ref_number in printed if times[number] == 1}
    ref_numbers = {ref["ref_number"] for ref in references}
    numbers = {key: entry[number] for key, number in plain.items() if number in entry}
    # The markers are read up to 999, and none that holds a 0.
    beyond = [key for key, number in numbers.items() if number > 999]
    if beyond:
        raise _beyond_999(beyond, max(ref_numbers))
    unlinked = [key for key in by_order if key not in numbers]
    if not numbers:
        numbers.update((key, by_order[key]) for key in unlinked
                       if key not in plain and by_order[key] < 1000)
    used = ref_numbers | set(numbers.values())
    numbers.update((key, plain[key]) for key in unlinked
                   if key in plain and 0 < plain[key] < 1000 and plain[key] not in used)

    used |= set(numbers.values())
    in_text = _numbers_in_brackets(body) | {
        int(number) for number in _OPENING_NUMBER_RE.findall(text)}
    last = max(number for number in ref_numbers | {0} if number < 1000)
    unused = [number for number in (*range(last + 1, 1000), *range(1, last)) if number not in used]
    unused.sort(key=in_text.__contains__)  # those that the text prints come last
    without = [key for key in unlinked if key not in numbers]
    if len(without) > len(unused):
        if max(ref_numbers) > 999:
            raise _beyond_999(without[len(unused):], max(ref_numbers))
        raise _too_many_keys(len(by_order), [key for key in by_order if numbers.get(key) not in ref_numbers])
    numbers.update(zip(without, unused))
    return numbers, {key: numbers[key] for key in unlinked}
