#!/usr/bin/env python3
# core/parse/biblio/headings.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bibliography start detection: headerless evidence lines, heading selection and the last-heading cut."""

import difflib
import re
import unicodedata

try:
    import core.parse.parser_text as parser_text
except ImportError:  # direct execution fallback
    import parser_text

from .numbering import (
    _loose_numbered_matches, with_plain_raised_labels, _OPAQUE_KEY_LABEL_ONLY_RE, _reads_as_whole_entry, _opaque_key_entry_match_at, _opaque_keyed_spine_status,
    _entry_start_num,
)
from .entries import (
    _headerless_interposed_body_spans, _numbered_bibliography_entries,
    _numbered_bibliography_continues, _numbered_entry_content, _entry_spine,
)
from .authoryear_keys import (
    _authoryear_entry_lines, _authoryear_surname_keys, _authoryear_list_continues,
)
from .boundary import (
    _strong_authoryear_spine, _find_biblio_end_index, _closes_the_sentence_above,
)
from .two_lists import MERGE_OR_REMOVE, TwoNumberedLists, first_words
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list


def _headerless_bibliography_evidence_lines(lines: list[str]) -> list[str]:
    """Hide known body bleed before checking entry-local coordinate evidence."""
    evidence = list(lines)
    end = _find_biblio_end_index(evidence)
    if end is not None:
        evidence[end:] = [""] * (len(evidence) - end)
    for first, last in _headerless_interposed_body_spans(evidence):
        evidence[first:last + 1] = [""] * (last - first + 1)
    return evidence


def _authoryear_entry_count(lines: list[str]) -> int:
    return len(_authoryear_entry_lines(lines))


def _opaque_bibliography_entry_count(lines: list[str]) -> int:
    count = 0
    for index in range(len(lines)):
        if (_opaque_key_entry_match_at(lines, index)
                or _OPAQUE_KEY_LABEL_ONLY_RE.fullmatch(lines[index])):
            # Keep malformed/orphaned printed keys in the candidate region so
            # the opaque parser can fail closed on the complete raw label run.
            count += 1
    return count


def _region_has_sustained_bibliography_spine(lines: list[str]) -> bool:
    opaque_state = _opaque_keyed_spine_status("\n".join(lines))
    if opaque_state == "ambiguous":
        return False
    if opaque_state == "valid":
        return True
    if len(_numbered_bibliography_entries(lines)) >= 2:
        return True
    return _strong_authoryear_spine(lines, len(lines))


def _region_has_bibliography_entry(lines: list[str]) -> bool:
    opaque_state = _opaque_keyed_spine_status("\n".join(lines))
    if opaque_state is not None:
        return True  # Preserve malformed/mixed keyed regions for fail-closed parsing.
    if _numbered_bibliography_entries(lines):
        return True
    if _opaque_bibliography_entry_count(lines):
        return True
    return _authoryear_entry_count(lines) > 0


def _numbering_resumes(prior: list[str], following: list[str]) -> bool:
    """Whether the first number under a repeated heading is the next of the list
    above.  That is a running head, even before entries that print no year or
    coordinates, which alone would not show the list going on."""
    spine = _entry_spine(prior)
    for index, line in enumerate(following):
        number = _entry_start_num(line.strip())
        if number is not None and 1 <= number <= 999:
            return (bool(spine) and number == spine[-1][1] + 1
                    and not _authoryear_entry_lines(following[:index]))
    return False


# A line left open here makes a lone "References" under it the rest of a title.
_OPEN_PHRASE_RE = re.compile(
    rf"(?:[:&\-‐‑]|\b(?:{any_of(word_list('manuscript_words', 'line_continues_after'))}))$", re.IGNORECASE)


def _repeated_heading_lines(lines: list[str], heading: int) -> list[int]:
    """Lines below *heading* that print the same heading again, inside its list.

    Such a line is a running head.  Left in place it is read as part of the entry
    above.  A lower-case line is the entry's own, and so is one inside a phrase:
    after a line left open, or between an unfinished line and one that opens on a word."""
    title = lines[heading].strip().casefold()
    found = []
    for index in range(heading + 1, len(lines)):
        line = lines[index].strip()
        if line.casefold() != title or line[:1].islower():
            continue
        before = next((ln.strip() for ln in reversed(lines[:index]) if ln.strip()), "")
        after = next((ln.strip() for ln in lines[index + 1:] if ln.strip()), "")
        unfinished = before[-1:] not in ".?!)]" and not before[-1:].isdigit()
        if not (_OPEN_PHRASE_RE.search(before) or (unfinished and after[:1].isalpha())):
            found.append(index)
    return found


def _effective_biblio_headings(lines: list[str]) -> list[int]:
    """Bibliography heading lines, less those that only continue the list before."""
    candidates = []
    heading_re = parser_text.bibliography_heading_re()
    for index, line in enumerate(lines):
        stripped = re.sub(
            r"^[\s■▪●•◆□▶*·]+", "", line
        ).strip().lower().rstrip(":.")
        if heading_re.fullmatch(stripped) and not _closes_the_sentence_above(lines, index):
            candidates.append(index)
    if not candidates:
        return []

    effective = [candidates[0]]
    for offset, candidate in enumerate(candidates[1:], start=1):
        prior_start = effective[-1] + 1
        prior_region = lines[prior_start:candidate]
        next_candidate = (
            candidates[offset + 1]
            if offset + 1 < len(candidates) else len(lines)
        )
        following_region = lines[candidate + 1:next_candidate]
        continuing = False
        if _region_has_sustained_bibliography_spine(prior_region):
            numbered = _numbered_bibliography_entries(prior_region)
            if numbered:
                max_ref = numbered[-1][1]
                # A list that reopens at 1 is a second list, whatever it reaches later.
                reopens = (_numbered_bibliography_entries(following_region)[:1]
                           or [(0, 0)])[0][1] == 1
                continuing = not reopens and (
                    _numbered_bibliography_continues(following_region, 0, max_ref)
                    or (candidate in _repeated_heading_lines(lines, effective[-1])
                        and _numbering_resumes(prior_region, following_region))
                )
        if not continuing:
            # An author-year list that goes on alphabetically under a repeated heading.
            continuing = _authoryear_list_continues(prior_region, following_region)
        if not continuing:
            effective.append(candidate)
    return effective


def _bare_label_entries(region: list[str]) -> list[tuple[int, int]]:
    """(line index, number) of a complete bare-label run ("1 Siegel", "2 Herbst", ...)
    that the "n." / "[n]" reading does not see, each reading as a whole entry; empty when
    there is none, or when it cannot be split, which the reference parser itself reports."""
    text = "\n".join(region)
    try:
        series = _loose_numbered_matches(text, strict_reading_ok=True) or []
    except ValueError:
        return []
    ends = [m.start() for m in series[1:]] + [len(text)]
    if not all(_reads_as_whole_entry(text[m.end():end]) for m, end in zip(series, ends)):
        return []  # "1 Introduction 3": contents lines, not entries
    return [(text.count("\n", 0, m.start()), int(m.group(1))) for m in series]


def _numbered_list_under(lines: list[str], heading: int, end: int, minimum: int = 3):
    """The numbered entries under *heading*, as (number, normalised start) pairs,
    and the line after the last entry's paragraph.  None unless at least *minimum*
    (three by default) look bibliographic (a table of contents "1 Introduction 3" is numbered, but
    not a bibliography) and the first opens right under the heading (a stray
    "References" line far above a numbered run is not that run's heading)."""
    region = with_plain_raised_labels("\n".join(lines[heading + 1:end])).split("\n")
    stop = _find_biblio_end_index(region)
    region = region[:stop] if stop is not None else region
    numbered = _numbered_bibliography_entries(region) or _bare_label_entries(region)
    if len(numbered) < minimum or sum(1 for line in region[:numbered[0][0]] if line.strip()) > 2:
        return None
    last = numbered[-1][0]
    region = region[:next((i for i in range(last + 1, len(region)) if not region[i].strip()),
                          len(region))]
    entries = []
    for k, (index, number) in enumerate(numbered):
        nxt = numbered[k + 1][0] if k + 1 < len(numbered) else len(region)
        # A label without a dot is not taken off, or two lists of such entries would look the same.
        content = _numbered_entry_content(region, index, nxt) or region[index:nxt]
        text = unicodedata.normalize("NFKC", " ".join(content))
        entries.append((number, re.sub(r"[\W_]+", "", text.lower())[:120],
                        _reads_as_whole_entry(text)))
    return entries, heading + 1 + len(region)


def _same_list(first, second) -> bool:
    """Same numbers, and each entry the same up to extraction noise (a page
    number or running head between entries, a ligature, one misread letter)."""
    return len(first) == len(second) and all(
        n1 == n2 and (a == b or difflib.SequenceMatcher(None, a, b).ratio() >= 0.85)
        for (n1, a, _), (n2, b, _) in zip(first, second))


_APPENDIX_HEADING_RE = re.compile(r"appendix|supplement", re.IGNORECASE)
def _authoryear_region_keys(lines: list[str], heading: int, end: int) -> list[str]:
    """Surname keys of the author-year entries under *heading*, up to the list's end."""
    region = lines[heading + 1:end]
    stop = _find_biblio_end_index(region)
    return _authoryear_surname_keys(region[:stop] if stop is not None else region)


def _two_numbered_lists_error(lines, h1, e1, h2, e2) -> TwoNumberedLists:
    def opening(heading):
        label = next((i for i in range(heading + 1, len(lines))
                      if re.match(r"\W*\d", lines[i])), heading)
        return first_words(re.sub(r"^\W*\d+\W+", "", " ".join(lines[label:label + 4])))

    return TwoNumberedLists(
        f"two different numbered reference lists restart their numbering "
        f"(line {h1 + 1}: {lines[h1].strip()!r}, {e1[0][0]}-{e1[-1][0]}; "
        f"line {h2 + 1}: {lines[h2].strip()!r}, {e2[0][0]}-{e2[-1][0]}); they "
        f"open with \"{opening(h1)}\" and \"{opening(h2)}\", so a "
        f"numeric citation in the text cannot be matched to either.  {MERGE_OR_REMOVE}")


def _real_list_size(entries: list) -> int:
    """len(entries) for a list that is a real one: three entries, or two that each
    read as a whole source (a contents list "1 Introduction 3" does not).  Else 0."""
    return len(entries) if len(entries) >= 3 or sum(whole for _, _, whole in entries) >= 2 else 0


def _check_authoryear_lists(lines: list[str], effective: list[int]) -> None:
    """Refuse a second list that an author-year list cannot be told apart from.

    Author-year lists are alphabetical, so a repeated heading whose first surname
    sorts before the last surname above it opens a second list (a running head,
    whose entries go on alphabetically, does not).  An author-year list under a
    heading after a numbered one, or the reverse, is a second list too.  A citation
    in the text could then belong to either list."""
    spans = []
    for k, heading in enumerate(effective):
        end = effective[k + 1] if k + 1 < len(effective) else len(lines)
        numbered = _numbered_list_under(lines, heading, end, 1)
        spans.append((heading, len(numbered[0]) if numbered else 0,
                      _real_list_size(numbered[0]) if numbered else 0,
                      [] if numbered else _authoryear_region_keys(lines, heading, end),
                      _opaque_bibliography_entry_count(lines[heading + 1:end])))
    for (h1, _n1, count1, keys1, _o1), (h2, count2, _r2, keys2, opaque2) in zip(spans, spans[1:]):
        where = (f"line {h1 + 1}: {lines[h1].strip()!r}; line {h2 + 1}: {lines[h2].strip()!r}")
        advice = ("so a citation in the text cannot be matched to either.  Merge the two "
                  "lists into one, or remove the one that is not the bibliography, then run again.")
        if len(keys1) >= 3 and keys2 and keys2[0] < keys1[-1]:
            raise ValueError(
                f"two different author-year reference lists restart the alphabet "
                f"({where}; {keys1[0]} to {keys1[-1]}, then from {keys2[0]}), {advice}")
        if (count1 and (keys2 or opaque2)) or (len(keys1) >= 3 and count2):
            raise ValueError(
                f"a numbered and an author-year (or keyed) reference list follow one another "
                f"({where}), {advice}")


def _duplicate_bibliography_spans(lines: list[str], effective: list[int]) -> list[tuple[int, int]]:
    """Line spans of earlier copies of a list that a later heading repeats.

    Two plain headings whose numbered lists restart (the later one opens at or
    below the earlier one's last number) are either one list printed twice, a
    PDF extraction artefact, or two lists, such as a main and an appendix list.
    The first are returned so the body does not carry the copy.  The second
    refuse the document: which list a "[3]" in the body means cannot be known.
    The earlier list must be a real one (three entries, or under an appendix
    heading); the later one counts at any size, so a one-entry appendix list
    cannot replace the main list.  Author-year lists are checked the same way.
    """
    lists = []
    for k, heading in enumerate(effective):
        end = effective[k + 1] if k + 1 < len(effective) else len(lines)
        found = _numbered_list_under(lines, heading, end, 1)
        if found:
            lists.append((heading, *found))
    spans = []
    for (h1, e1, end1), (h2, e2, _end2) in zip(lists, lists[1:]):
        if e2[0][0] > e1[-1][0]:
            continue
        if _same_list(e1, e2):
            spans.append((h1, end1))
            continue
        if _real_list_size(e1) or _APPENDIX_HEADING_RE.search(lines[h1]):
            raise _two_numbered_lists_error(lines, h1, e1, h2, e2)
    _check_authoryear_lists(lines, effective)
    return spans


def _select_heading_and_duplicates(lines: list[str]) -> tuple[int | None, list[tuple[int, int]]]:
    effective = _effective_biblio_headings(lines)
    if not effective:
        return None, []
    duplicates = _duplicate_bibliography_spans(lines, effective)

    last = effective[-1]
    if _region_has_bibliography_entry(lines[last + 1:]):
        return last, duplicates
    for candidate_index in range(len(effective) - 2, -1, -1):
        candidate = effective[candidate_index]
        end = effective[candidate_index + 1]
        if _region_has_sustained_bibliography_spine(lines[candidate + 1:end]):
            return candidate, duplicates
    return last, duplicates


def _select_biblio_heading_index(lines: list[str]) -> int | None:
    """Select a bibliography heading using raw entry evidence between candidates.

    The legacy last-heading choice remains the fallback.  A supported earlier
    heading wins only when a later heading has no entry evidence of its own; a
    later real list, including a one-entry list, remains selected.  Two lists
    under plain headings that restart their numbering refuse the document,
    unless they are the same list twice (see _duplicate_bibliography_spans).
    """
    return _select_heading_and_duplicates(lines)[0]


def _cut_at_last_biblio_heading(text: str) -> tuple[str, str, dict, int | None]:
    """Scan *text* for the last bibliography heading and split into (body, biblio).

    Returns ``(body, biblio, debug, cut_idx)`` where *cut_idx* is the line
    index of the heading, or ``None`` when no heading is found.

    Shared by all format handlers:
    * ``default_split_body_bibliography`` adds ``_find_biblio_end_index``
      on top of this result to detect trailing prose/appendix runs.
    * ``latex`` / ``markdown`` return ``end_idx=None`` directly — their
      bibliographies are structurally clean and never have post-biblio bleed.
    """
    lines = text.split("\n")
    cut_idx, duplicates = _select_heading_and_duplicates(lines)
    debug = {"cut_line_index": cut_idx, "total_lines": len(lines)}
    if cut_idx is None:
        debug["context"] = "(no bibliography heading found at start of line)"
        return text, "", debug, None
    # The same list printed twice: keep the copy under the selected heading, and
    # blank the earlier one in the body (line positions kept) so its labels are
    # not read as citations.  Recorded in the cut's debug view.
    duplicates = [span for span in duplicates if span[1] <= cut_idx]
    body_lines = list(lines[:cut_idx])
    for start, end in duplicates:
        body_lines[start:end] = [""] * (end - start)
    if duplicates:
        debug["duplicate_bibliography_lines"] = [(start + 1, end) for start, end in duplicates]
    body = "\n".join(body_lines)
    repeated = set(_repeated_heading_lines(lines, cut_idx))
    if repeated:
        debug["repeated_heading_lines"] = [index + 1 for index in sorted(repeated)]
    biblio = "\n".join(
        line for index, line in enumerate(lines[cut_idx + 1:], cut_idx + 1)
        if index not in repeated)
    # ~100 words around the cut, for debug
    around = " ".join(lines[max(0, cut_idx - 2): cut_idx + 3])
    debug["context"] = around[:800]
    debug["heading"] = lines[cut_idx]  # taken out again by reference_list_notices.keep_notices
    return body, biblio, debug, cut_idx
