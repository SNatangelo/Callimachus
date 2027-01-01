#!/usr/bin/env python3
# core/parse/biblio/label_sequence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which numbered-entry matches are real labels: the strictly increasing label sequence."""

import bisect
import re

try:
    from core.parse.reference_list_notices import _is_reference, has_year_or_address
except ImportError:  # direct file execution
    from reference_list_notices import _is_reference, has_year_or_address

from .list_heading import is_list_heading
from .lines import _looks_authoryear_ref_start
from .numbering import MONTH, _continues_wrapped_number, _entry_num
from .scoped import _SCOPED_DATE_CONTINUATION_RE
from .two_lists import two_lists_from_one


def _opens_like_entry(chunk: str) -> bool:
    """Whether a chunk opens with a capital and no continuation word."""
    chunk = chunk.lstrip()
    return chunk[:1].isupper() and not _continues_wrapped_number(chunk)


def _restarted_list_start(matches: list, chunks: list[str], index: int) -> int | None:
    """The match numbered 1 of the run 1, 2, ... that ends at *index*, or None.

    The run must go on to 2, and more than one entry, or the heading of a list, must stand
    before it: a lone "1" among other numbers, or the first one written twice, is a
    mistyped label."""
    number = _entry_num(matches[index])
    start = index - number + 1
    run = [_entry_num(match) for match in matches[start:start + max(number, 2)]]
    second = start > 1 or (
        start == 1 and is_list_heading(chunks[0].rstrip().rsplit("\n", 1)[-1].strip()))
    if second and run == list(range(1, max(number, 2) + 1)):
        return start
    return None


def _keep_sequential_labels(
    text: str,
    matches: list,
    numbered_chunks: list[str],
    preserve_entry_labels: bool,
    has_clear_shape,
) -> tuple[list, set[int]]:
    """The matches that continue the label sequence, and the duplicated numbers.

    Bibliography numbering is strictly increasing, so entry markers whose
    number leaps outside the sequence are dropped: a page range wrapped across
    a PDF line ("293 (2203-\\n2209) ...") exposes a bare "2209)" at line start
    that the entry regex would otherwise treat as reference #2209, splitting the
    real reference in two.  Dropping it keeps the fragment merged into its entry.
    *has_clear_shape* tells whether a chunk reads as a whole source."""
    kept = [matches[0]]
    _last_num = _entry_num(matches[0])
    seen_numbers = {_last_num}
    duplicate_numbers: set[int] = set()
    for match_index, m in enumerate(matches[1:], start=1):
        n = _entry_num(m)
        following = numbered_chunks[match_index]
        following_lines = [line.strip() for line in following.splitlines() if line.strip()]
        date_only_continuation = bool(
            preserve_entry_labels
            and following_lines
            and _SCOPED_DATE_CONTINUATION_RE.fullmatch(following_lines[0])
        )
        if n in seen_numbers:
            if preserve_entry_labels:
                next_match = next(
                    (candidate for candidate in matches if candidate.start() > m.start()),
                    None,
                )
                end = next_match.start() if next_match is not None else len(text)
                evidence = text[m.end():end]
                evidence_lines = [line.strip() for line in evidence.splitlines() if line.strip()]
                if (
                    evidence_lines
                    and not _SCOPED_DATE_CONTINUATION_RE.fullmatch(evidence_lines[0])
                    and (
                        _looks_authoryear_ref_start(
                            evidence_lines[0],
                            evidence_lines[1] if len(evidence_lines) > 1 else "",
                        )
                        or re.search(r"\b(?:10\.\d{4,9}/\S+|https?://\S+|ISBN[:\s])", evidence_lines[0], re.I)
                    )
                ):
                    duplicate_numbers.add(n)
                    kept.append(m)
            elif has_clear_shape(following):
                restart = _restarted_list_start(matches, numbered_chunks, match_index)
                if restart is not None and _entry_num(matches[0]) == 1:
                    raise two_lists_from_one(numbered_chunks[0], numbered_chunks[restart])
                first = next(k for k in kept if _entry_num(k) == n)
                raise ValueError(
                    f"duplicate numbered bibliography label {n}: lines "
                    + " and ".join(repr(text[k.start():].strip().splitlines()[0][:60])
                                   for k in (first, m)))
            continue
        if date_only_continuation or _continues_wrapped_number(following):
            # A wrapped day of month, page or year ("Epub 2020 Dec" / "10.
            # PMID: ..."), never the label of an entry.
            continue
        if _last_num < n <= _last_num + 3:
            kept.append(m)
            _last_num = n
            seen_numbers.add(n)
        elif (n > _last_num + 3 and has_clear_shape(following)
              and (_opens_like_entry(following) if match_index + 1 == len(matches)
                   else not (_entry_num(matches[match_index + 1]) == _last_num + 1
                             and (not re.match(r"\s*[A-Z]", following)
                                  or has_clear_shape(numbered_chunks[match_index + 1]))))):
            # Gaps can occur in a bibliography that contains only cited sources.
            # Keep a larger label only when its own chunk has a clear source shape
            # and the very next label is not the entry that resumes the sequence:
            # a last page ("446-" / "454. doi:...") or a year ("1833," / "2016.
            # doi:...") wrapped to a line start is followed by the real next
            # entry, and taking it would drop every entry after it.  The next
            # entry may end in a wrapped year too, so it need not look whole
            # when the jump's own chunk is a lower-case tail ("doi: ...").  Any
            # other later number (a stray "5. Epub", a figure legend) leaves
            # the gap.  A jump with no later label at all whose chunk opens with an
            # identifier or a lowercase/digit tail ("2020. doi: 10.1016/...") is the
            # continuation of the last entry, not a new one; one that opens like
            # an entry (a capital) is kept.
            kept.append(m)
            _last_num = n
            seen_numbers.add(n)
    return kept, duplicate_numbers


def _is_year(number: int) -> bool:
    return 1500 <= number <= 2099


def _is_wrapped_year(numbers: list[int], index: int, last: int) -> bool:
    """Whether the year at *index*, below the label *last*, is text that opens a wrapped line.

    "In ICLR," / "2022." goes on with its entry.  In a list that has itself come to such numbers
    it stays a label unless the next one goes on from *last* without it: no real label may be
    lost.  In any other list it is a label only when the count goes on from it, not from *last*."""
    number, following = numbers[index], numbers[index + 1] if index + 1 < len(numbers) else 0
    if number <= last + 100:
        return abs(number - last) > 3 and last < following <= last + 3
    below = next((later for later in numbers[index + 1:] if later < number), 0)
    return below > last or not number < following <= number + 3


def drop_wrapped_years(text: str, labels: list[tuple[int, re.Match]]) -> list[tuple[int, re.Match]]:
    """*labels*, as (number, match) pairs, without the years that open a wrapped line."""
    numbers = [number for number, _match in labels]
    if labels and _is_year(numbers[0]) and text[:labels[0][1].start()].strip():
        return labels  # words stand above it: a list without numbers, whose years tell nothing
    kept = labels[:1]
    for index, label in enumerate(labels[1:], start=1):
        if not (_is_year(label[0]) and _is_wrapped_year(numbers, index, kept[-1][0])):
            kept.append(label)
    return kept


# The line above ends with "Vol.", or in the middle of a sentence.  "3 vols." is the end of an entry,
# and so can be the other words of _EXPECTS_NUMBER_RE: "State of the Art".  Capitals are initials:
# "Hill P.", "Hill BD.".
_VOLUME_RE = re.compile(r"(?:(?<!\d )\b(?:[Vv]ol|VOL|[Nn]os?|[Nn]r|[Bb]d|[Pp]p|p|[Ff]asc))\.?\Z")
_UNFINISHED_RE = re.compile(r"(?:[,(:&]|\b(?:and|of|in|the|und|et|de))\Z")

# "12. Oxford University Press, Oxford, 2010." has the shape of a reference with its authors.
_PUBLISHER_RE = re.compile(
    r"\W*(?:Lecture Notes\b|(?:Springer|Wiley|Elsevier|Routledge)\b(?!,? [A-Z]{1,3}\b)"
    r"|[^.,:;(]*\b(?:(?:Univ(?:ersity|\.)|Academic|Clarendon|MIT|CRC) Press"
    r"|Publish(?:ers|ing)|Publications|Verlag|Books|Sons)\b)")


def _is_whole_reference(entry: str) -> bool:
    """Who wrote it, and where it is: a long entry that opens with a capital tells it by its year."""
    dated = len(entry.split()) > 9 and entry.lstrip("\"'“‘«*_")[:1].isupper() and has_year_or_address(entry)
    return (dated or _is_reference(entry)) and not _PUBLISHER_RE.match(entry)


def _opens_paragraph(match: re.Match) -> bool:
    label = match.group(0)
    return "\n" in label[:len(label) - len(label.lstrip())]


def _is_wrapped_number(
    text: str, labels: list[tuple[int, re.Match]], index: int, last: int, last_match: re.Match,
    misplaced: bool,
) -> bool:
    """Whether a number at *index* that jumps away from the label *last* is such text too.

    "... Vol." / "12. Springer" goes on with its entry when the next labels go on from *last*
    without it: the next two, or one when the text tells.  When in doubt it stays a label: a
    reference follows it, whatever is above, it is *misplaced* in the list, or it is the last one
    after a gap."""
    number, match = labels[index]
    if number <= last + 3 or _opens_paragraph(match):
        return False
    above = text[max(0, match.start() - 80):match.start()].rstrip()
    in_volume = bool(_VOLUME_RE.search(above))
    below = labels[index + 1:index + 5]
    if below and number < below[0][0] <= number + 3:
        return False  # the count goes on from it
    entry = text[match.end():below[0][1].start() if below else len(text)].strip()
    if _is_whole_reference(entry):
        return False
    # One more wrapped number can stand between: "Vol." / "12. Springer" / "412. ...".
    skipped = 1 if below and below[0][0] > last + 3 else 0
    following, label = below[skipped] if len(below) > skipped else (0, match)
    above_label = text[max(0, label.start() - 80):label.start()].rstrip()
    if not last < following <= last + 3 or _VOLUME_RE.search(above_label):
        return in_volume
    if in_volume or _UNFINISHED_RE.search(above):
        return True
    if misplaced or _is_reference(entry):
        return False
    return following == last + 1 and (
        any(after == last + 2 for after, _match in below[skipped + 1:skipped + 3])
        or _opens_paragraph(last_match) and _opens_paragraph(label))


def drop_wrapped_numbers(text: str, labels: list[tuple[int, re.Match]]) -> list[tuple[int, re.Match]]:
    """*labels* without the years, and without the other numbers, that open a wrapped line."""
    labels = drop_wrapped_years(text, labels)
    if labels and labels[0][0] > 20 and text[:labels[0][1].start()].strip():
        return labels  # as there: these can all be wrapped numbers of a list without numbers
    numbers = [number for number, _match in labels]
    # The last place of each number, and the last that is right below one just smaller.
    places = {number: index for index, number in enumerate(numbers)}
    in_order = {number: index for index, number in enumerate(numbers)
                if index and number - 3 <= numbers[index - 1] < number}
    kept = labels[:1]
    for index, label in enumerate(labels[1:], start=1):
        number = label[0]
        misplaced = in_order.get(number, 0) <= index + 1 and any(
            places.get(near, 0) > index for near in range(number - 3, number + 4))
        if _is_year(number) or not _is_wrapped_number(text, labels, index, *kept[-1], misplaced):
            kept.append(label)
    return kept


_YEAR_RE = re.compile(r"(?<!\d)(?:1[5-9]|20)\d\d(?!\d)")
_WORD_RE = re.compile(r"[^\W\d_]{2,}")
_ADDRESS_RE = re.compile(
    r"(?:https?://|\b10\.\d{4,9}/)\S*|\barXiv:|\bPMID\b|\bISBN\b", re.IGNORECASE)
# An address alone on the last line, below a finished sentence.
_CLOSING_ADDRESS_RE = re.compile(
    r"(?<=\.)[ \t]*\n\s*(?:(?:doi|PMID):?\s*|https?://)\S+\s*\Z", re.IGNORECASE)
_SENTENCE_END_RE = re.compile(r"[.!?][\"'”’»)\]*_]*\Z")
_ADDRESS_END_RE = re.compile(
    r"(?:(?:https?://|\b10\.\d{4,9}/)(?:\S*/\s*\n\s*)?\S*[^\s/(-]|\bPMID:?\s*\d+)\Z", re.IGNORECASE)
# "Vol." / "1. Oxford: ..." is one entry; "2nd ed." and "320 p." already have their number.
_EXPECTS_NUMBER_RE = re.compile(
    r"(?<![\w.])(?:vol(?:ume)?s?|nos?|nr|n[uú]m(?:ber)?s?|issues?|suppl(?:ement)?s?|parts?|pts?|bde?|band"
    r"|teile?|tl|abt|lfg|jg|bk|sv|cz|tom[eo]?s?|cap|ch(?:ap(?:ter)?)?s?|kap|fasc|heft|n|t|h|art"
    r"|sect?|ser|figs?"
    r"|(?<!\d )(?<!\d\. )(?<!\d[a-z][a-z] )(?:ed(?:n|s|ition)?|aufl(?:age)?|pp?|pages?|pag|s))[.:]?\Z",
    re.IGNORECASE)


def _dated_or_addressed(entry: str) -> bool:
    return bool(_YEAR_RE.search(entry) or _ADDRESS_RE.search(entry))


def _is_finished(text: str) -> bool:
    """Whether the next line can start something new: a sentence or an address ends here."""
    return bool(_ADDRESS_END_RE.search(text)
                or _SENTENCE_END_RE.search(text) and not _EXPECTS_NUMBER_RE.search(text))


def _restarts(matches: list, kept: list, chunks: list[str]) -> list:
    """The labels left out of the sequence that start a run 1, 2 again.

    When the 2 is reference 2 itself, the 1 above it is a wrapped line of reference 1
    ("diabetes type" / "1. Lancet ...") or a mistyped label, not a step."""
    labels = {match.start() for match in kept}
    return [match for match, following, chunk in zip(matches, matches[1:], chunks[1:])
            if _entry_num(match) == 1 and _entry_num(following) == 2
            and match.start() not in labels
            and not (following.start() in labels and _dated_or_addressed(chunk))]


# "15. International Conference on ...", "12. Auflage", "42. Volume", "30. November 2020":
# the number counts what follows it. "22. May R. The meaning of anxiety" opens with a name.
_COUNTED_RE = re.compile(
    r"(?-i:(?!\W*(?:Page|Street|Road|Rue|Via|March|April|May|June|August),?\s+[A-Z]{1,3}\b[.,]))"
    r"\W*(?:(?:[^\W\d_]+\s+){0,3}(?:Conference|Congress|Symposium|Workshop|Meeting|Kongress|Tagung"
    r"|Jahrestagung|Congresso|Convegno|Congr[èe]s)"
    r"|Volumes?|Vol|Pages?|Pp|Editions?|Ed|Aufl(?:age)?|Band|Jahrgang|Heft|Suppl(?:ement)?|Issue|Session"
    r"|Avenue|Street|Road|Rue|Via"
    rf"|{MONTH})\b", re.IGNORECASE)


def joined_entries(text: str, matches: list, kept: list, chunks: list[str]) -> dict | None:
    """The numbered lines that look like entries, but were left out of the sequence.

    A number that jumps ahead opens an entry only when its text reads as a whole source.  "22. The
    interpretation of dreams" below entry 4 does not, and becomes part of it: the reader is told.
    Only below an entry that is finished, and in the order of the labels that were read."""
    labels = [(match.start(), _entry_num(match)) for match in kept]
    found = []
    for match, chunk in zip(matches, chunks):
        index = bisect.bisect_right(labels, (match.start(), float("inf"))) - 1
        if index < 0 or labels[index][0] == match.start():
            continue
        number, last = _entry_num(match), labels[index][1]
        following = labels[index + 1][1] if index + 1 < len(labels) else 1000
        if not (last + 3 < number < following and _opens_like_entry(chunk)
                and len(_WORD_RE.findall(chunk[:400])) >= 3
                and not _PUBLISHER_RE.match(chunk) and not _COUNTED_RE.match(chunk)):
            continue
        # Only the two ends of what stands above it: thousands of such lines can follow one entry.
        start, end = kept[index].end(), match.start()
        above = text[max(start, end - 600):end].rstrip()
        if _is_finished(above) and (
                _dated_or_addressed(above) or _dated_or_addressed(text[start:min(start + 1000, end)])):
            found.append((last, chunk))
    if not found:
        return None
    return {"count": len(found), "number": found[0][0], "opening": found[0][1].strip().split("\n", 1)[0]}


def _end_before_steps(text: str, start: int, end: int, restarts: list) -> int:
    """Where the entry ``text[start:end]`` ends when numbered steps with an address follow it.

    The DOI of a step would become the DOI of the reference above, which then looks like
    another work.  The numbered parts of the reference itself stay in it: they follow a
    line that does not end a sentence, or they give the year that the text above them
    lacks.  An address alone below the last of them can be of either, and stays with the
    reference."""
    for label in restarts:
        if not start <= label.start() < end:
            continue
        above, steps = text[start:label.start()].rstrip(), text[label.end():end]
        if not _ADDRESS_RE.search(_CLOSING_ADDRESS_RE.sub("", steps)):
            break
        if _continues_wrapped_number(steps):
            continue
        if not _is_finished(above):
            # A short heading of its own ("Procedure:") below a finished entry is of the steps.
            entry, _gap, heading = above.rpartition("\n")
            above = entry.rstrip()
            if (len(heading) > 40 or _EXPECTS_NUMBER_RE.search(heading)
                    or not (heading.endswith(":") or entry.rstrip(" \t\r").endswith("\n"))
                    or not (_is_finished(above) and _dated_or_addressed(above))):
                continue
        if _dated_or_addressed(above) or not _YEAR_RE.search(_ADDRESS_RE.sub("", steps)):
            return label.start()
    return end
