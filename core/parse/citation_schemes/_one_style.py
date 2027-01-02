#!/usr/bin/env python3
# core/parse/citation_schemes/_one_style.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A document has one citation style: the raised numbers of a bracket paper.

Where a paper cites almost always with "[1]" or "(1)", a raised number is usually a
footnote, and reading it as a citation puts a sentence on a source its author never
cited there.  Such a number is left as printed and reported, only when everything
says so: in doubt it stays a citation, and so does the only citation of a source."""

from __future__ import annotations

import difflib
import re
import unicodedata

try:
    from core.parse import raised_style
    from core.parse.citation_schemes import _raised_after_digit
    from core.parse.sentence_segmentation import _PAR_STRUCTURE_RE
except ImportError:
    import raised_style  # type: ignore[no-redef]
    from citation_schemes import _raised_after_digit  # type: ignore[no-redef]
    from sentence_segmentation import _PAR_STRUCTURE_RE  # type: ignore[no-redef]

REASON = "raised_in_bracket_style"
# extract_meta key of the quotes the reader is shown.
KEY = "raised_not_read"

_BRACKET = r"\[\d{1,3}(?:\s*[,;\-\u2013\u2014]\s*\d{1,3})*\]"
_BEFORE_STOP_RE = re.compile(rf"\w[^\S\n]*{_BRACKET}\)?[^\S\n]*[.!?](?:\s|$)")
_ALONE_RE = re.compile(rf"\s*{_BRACKET}\s*$")
_OPENS_RE = re.compile(rf"\s*\[(?P<numbers>[^\]]+)\]\s+(?P<word>[^\W\d_][\w'\u2019-]*)")


def on_one_line(previous, current) -> bool:
    """Whether two sentences, by their lineage, are printed on the same source line."""
    return bool(
        isinstance(previous, dict) and isinstance(current, dict)
        and previous.get("line_end") is not None
        and previous.get("line_end") == current.get("line_start")
        and not previous.get("crosses_incompatible_segments")
        and not current.get("crosses_incompatible_segments")
    )


def _words(text: str) -> list[str]:
    bare = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.findall(r"[^\W\d_]{2,}", bare.casefold())


def _is_by(word: str, entry: dict) -> bool:
    """Whether *word*, give or take a misprint, is one of the names this entry is by."""
    names = _words(" ".join(map(str, entry.get("authors") or ())) or str(entry.get("raw_entry") or ""))
    return any(difflib.get_close_matches(part, names, 1, 0.8) for part in _words(word))


def closing_brackets(sentences, lineage, references, opens_with_verb) -> set[int]:
    """Which pieces "[1] Patients reported ..." open with the citation of the sentence before.

    "[1] Patients reported" and "[1] Smith reported" look alike. What tells them apart is a
    paragraph with as many brackets as sentences, that opens without one and ends with one:
    "S. [1] S. [2] S. [3]". It counts only in a paper that nowhere cites another way: no
    bracket before a full stop, none opening a line or followed by its verb ("[2] showed"),
    and none followed by an author of its own entry. In doubt nothing is moved."""
    entries = {entry.get("ref_number"): entry for entry in references}
    proven: set[int] = set()
    run = None  # the pieces that open with a bracket, in a paragraph that may be one of those
    for index, sentence in enumerate(sentences):
        joined = index > 0 and on_one_line(lineage[index - 1], lineage[index])
        if _BEFORE_STOP_RE.search(sentence):
            return set()
        if _ALONE_RE.match(sentence):
            ends = index + 1 == len(sentences) or not on_one_line(lineage[index], lineage[index + 1])
            if run and joined and ends and len(run) >= 2:
                proven.update(run)
            run = None
            continue
        opening = _OPENS_RE.match(sentence)
        if not opening:
            run = None if joined else []
            continue
        numbers = map(int, re.findall(r"\d+", opening["numbers"]))
        if not joined or opens_with_verb(sentence[opening.start("word"):]) or any(
                _is_by(opening["word"], entries[number]) for number in numbers if number in entries):
            return set()
        if run is not None:
            # "[3] WHO recommends": an institution may be the author, under its full name.
            run = None if len(opening["word"]) > 1 and opening["word"].isupper() else [*run, index]
    return proven


def _cites_the_list(dominant, rows, scope_of) -> bool:
    """Whether these numbers cite their list, and do not count or label things.

    A paper cites nearly all its references, or most of them in the order of the
    list; "Rome (10), Milan (6)" or "[1] screening [2] analysis" does neither.  On a
    list of a few entries such numbers do both, so fewer than ten say nothing."""
    seen: dict = {}
    listed: set = set()
    for index, marker in dominant:
        scope = scope_of(index)
        listed.update((scope, n) for n in rows(index))
        for number in marker.nums:
            seen.setdefault((scope, number))
    if any(sum(scope == s for s, _ in seen) < 10 for scope in {s for s, _ in seen} or {""}):
        return False
    if 10 * len(seen) >= 9 * len(listed):
        return True
    steps = [b[1] > a[1] for a, b in zip(seen, list(seen)[1:]) if a[0] == b[0]]
    return 3 * len(seen) >= 2 * len(listed) and 5 * sum(steps) >= 4 * len(steps)


def _not_citations(sentences, per_sentence, scopes, by_scope, listed, anchors,
                   table_row) -> dict[int, list]:
    """``{sentence index: [marker]}`` for the raised numbers that are not citations."""
    def scope_of(index):
        if by_scope is None:
            return ""
        scope = scopes[index] if scopes and index < len(scopes) else None
        return scope if isinstance(scope, str) else None

    def rows(index):
        """The list the numbers of this sentence point into; None where unclear."""
        return listed if by_scope is None else by_scope.get(scope_of(index))

    def resolves(index, marker) -> bool:
        numbers = rows(index)
        return numbers is not None and all(n in numbers for n in marker.nums) and not (
            _PAR_STRUCTURE_RE.search(sentences[index][:marker.span[0]][-200:].rstrip()))

    n_raised = sum(mk.kind == "sup" for markers in per_sentence for mk in markers)
    # A paper that cites by raised numbers is read as one (raised_style): never both.
    if not n_raised or raised_style.STATE.get():
        return {}
    flat = [(i, mk) for i, markers in enumerate(per_sentence)
            if markers and not table_row(i) for mk in markers]
    dominant: list = []
    for kind in ("brk", "par"):
        cites = [(i, mk) for i, mk in flat if mk.kind == kind and resolves(i, mk)]
        # All the rest counts against it: raised numbers, the other brackets, and those
        # of its own that miss the list and so number something else (equations).
        if len(cites) >= 3 * (len(flat) - len(cites)) and _cites_the_list(
                cites, rows, scope_of):
            dominant = cites
    covered = {(scope_of(i), n) for i, mk in dominant for n in mk.nums}
    raised = [(i, mk) for i, mk in flat if mk.kind == "sup"]
    raised_cover = {(scope_of(i), n) for i, mk in raised for n in mk.nums
                    if n in (rows(i) or ())}
    # A raised-style paper with few references and many "(n)" covers them as widely.
    if not dominant or 2 * len(raised_cover) > len(covered):
        return {}
    linked = _raised_after_digit.linked_test(anchors)
    found: dict[int, list] = {}
    for i, marker in raised:
        numbers = rows(i)
        start = marker.span[0]
        # Right after a digit it is for _raised_after_digit to judge, and a footnote
        # is one number: a range or a list of them is a citation.
        if (sentences[i][max(0, start - 1):start].isdecimal() or len(marker.nums) != 1
                or numbers is None or linked(sentences[i], marker.span)):
            continue
        if all(n not in numbers or (scope_of(i), n) in covered for n in marker.nums):
            found.setdefault(i, []).append(marker)
    return found


def unread(sentences, per_sentence, scopes, by_scope, listed, anchors, *,
           table_row, rescan, display) -> list[dict]:
    """Put those raised numbers back as printed and return their suppression records.

    *sentences* and *per_sentence* are rewritten in place.  A sentence whose other
    markers would then be read differently is left as it was."""
    records = []
    found = _not_citations(
        sentences, per_sentence, scopes, by_scope, listed, anchors, table_row)
    for index, dropped in sorted(found.items()):
        sentence, before = sentences[index], per_sentence[index]
        sentences[index] = _raised_after_digit.as_printed(sentence, dropped)
        after = rescan(index)
        if [(mk.kind, mk.nums) for mk in after] != [
                (mk.kind, mk.nums) for mk in before if mk not in dropped]:
            sentences[index] = sentence
            continue
        per_sentence[index] = after
        for marker in dropped:
            start, end = marker.span
            number = _raised_after_digit.printed(sentence[start:end])
            tail = _raised_after_digit.as_printed(sentence, [
                mk for mk in dropped if mk.span[0] >= end])[end:]
            left = _raised_after_digit.as_printed(
                sentence[:start], [mk for mk in dropped if mk.span[1] <= start])
            lead = display(left)
            if len(lead) > 40:  # from the first whole word
                lead = "".join(re.split(r"(\s)", lead[-40:], maxsplit=1)[1:])
            records.append({
                "marker_raw": number, "sentence_index": index + 1, "reason": REASON,
                "context": " ".join((lead + number + display(tail)[:20]).split())})
    return records


def warning_text(contexts: list[str], shown: int | None = 3) -> str:
    """One line for all the places; it quotes the first *shown*, or all with None."""
    quoted = "; ".join(f'"{context}"' for context in contexts[:shown])
    more = len(contexts) - len(contexts[:shown])
    return (f"raised numbers not read as citations: {len(contexts)}. The document cites with "
            f"numbers in brackets, so these are taken as footnotes or notes: {quoted}"
            + (f"; and {more} more (all of them in parse_debug.md)" if more else ""))
