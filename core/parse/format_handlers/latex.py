#!/usr/bin/env python3
# core/parse/format_handlers/latex.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Format handler for LaTeX manuscripts.

LaTeX output from the extractor is already clean and structured:
``\\bibitem`` entries become ``[n] text``, headings are deterministic, and
there are no PDF artifacts (line-break hyphens, prose bleed, orphan DOIs).
This family **trusts** the extractor and disables the PDF-oriented heuristics
that the plain_text default applies.

The exception is a list that its author typed "1. ..." below the heading: nothing but its
numbers says where it ends, and numbered steps, or another list, can follow it.
"""

from __future__ import annotations

import re
from itertools import takewhile

try:
    from core.parse.parsing_common import (
        _cited_numbers,
        _cut_at_last_biblio_heading,
        _make_reference,
        _parse_structured_numbered_references,
        _split_authoryear_references,
        _structured_numbered_labels,
        _merge_standalone_doi_url,
    )
    from core.parse.biblio.label_sequence import _is_finished
    from core.parse.biblio.headings import _effective_biblio_headings
    from core.parse.reference_list_notices import (
        _AUTHOR_RE, _is_reference, has_year_or_address, looks_like_a_source,
    )
    import core.parse.parser_text as parser_text
except ImportError:
    from parsing_common import (
        _cited_numbers,
        _cut_at_last_biblio_heading,
        _make_reference,
        _parse_structured_numbered_references,
        _split_authoryear_references,
        _structured_numbered_labels,
        _merge_standalone_doi_url,
    )
    from biblio.label_sequence import _is_finished
    from biblio.headings import _effective_biblio_headings
    from reference_list_notices import (
        _AUTHOR_RE, _is_reference, has_year_or_address, looks_like_a_source,
    )
    import parser_text

NAME = "latex"


def is_table_row(sentence: str, markers: list) -> bool:
    """LaTeX table rows: ``&`` column separators + ``\\\\`` row endings.

    After ``tex.py`` strips ``\\begin{table}/\\end{tabular}`` etc., the
    cell content remains with ``&`` between columns and ``\\\\`` at row
    boundaries.  These artifacts never appear in natural-language prose
    extracted from LaTeX.

    Two-tier detection:

    * **< 30 % alpha** — catches sparse rows where ``\\\\`` was stripped
      during extraction (Signal B, formerly in the numeric scheme).
    * **< 60 % alpha** — requires explicit ``\\\\`` row boundaries.
      Even text-heavy result tables stay below this threshold while
      any genuine prose sentence with a stray ``\\\\`` (e.g. a LaTeX
      code snippet) exceeds it.
    """
    if sentence.count("&") >= 2:
        alpha = sum(1 for c in sentence if c.isalpha())
        total = len(sentence) or 1
        ratio = alpha / total
        # Very sparse — & separators alone are enough signal
        if ratio < 0.30:
            return True
        # Moderate text load — require explicit \\\\ row boundaries
        if "\\\\" in sentence and ratio < 0.60:
            return True
    return False


# The DOI of a reference can stand below it, in a paragraph of its own.
_NOT_AN_ADDRESS = r"(?!\s*(?:doi:?[ \t]*)?(?:https?://|10\.\d{4,9}/)\S+[ \t]*(?:\n|\Z))"
_END_OF_ENTRY_RE = re.compile(rf"\n[ \t]*\n{_NOT_AN_ADDRESS}", re.I)
# A list of notes ends at a paragraph that is not indented.
_END_OF_NOTES_RE = re.compile(rf"\n[ \t]*\n(?=\S){_NOT_AN_ADDRESS}", re.I)
_ADDRESS_RE = re.compile(r"(?:\bdoi:?[ \t]*)?\S*(?:https?://|\b10\.\d{4,9}/)\S*", re.I)


# "[1] Smith", "(1) Smith" and "$^1$ Smith".  The extractor writes "⟦1⟧": in the text a "[1]" typed by
# hand is no citation.  "(2019)" that opens a wrapped line is a year.  The last form is already read
# as a label.
_LABEL_NUMBER = r"\s*(\d{1,3}|1[0-4]\d\d)\s*"
_TYPED_LABEL_RE = re.compile(
    rf"""(?m)^(\s*)(?:⟦{_LABEL_NUMBER}⟧\.?(?=\s|["“‘']?[^\W\d_])|\({_LABEL_NUMBER}\)(?=\s)"""
    r"""|\$\s*\^\s*(\d{1,3})\s*\$(?=\s*["“‘']?[^\W\d_])"""
    r"|(\[\d+\]|\d+[.)])(?=\s))")
_RAISED_FORM, _READ_FORM = 4, 5
# "$^{13}$C NMR", "$^3$H-labelled": an isotope, not label 13 above an initial ("$^{13}$C. Rossi").
# "$^{2}$Yi Liu" reads the same way: see is_isotope.
_ELEMENT_RE = re.compile(r"[A-Z][a-z]?(?![\w.,])")
# "1 Smith J. ...": nothing but the count and what follows tells it from "12 patients".
_BARE_LABEL_RE = re.compile(r"""(?m)^([ \t]*)(\d{1,3})(?=[ \t]+["“‘']?[^\W\d_])""")


# "(2) 101-110." opens a wrapped line: an issue and its pages.
_PAGES_RE = re.compile(r"(?:pp?\.\s*)?[A-Za-z]?\d+\s*(?:[-–—.,;:]|\n|\Z)")
# "(3) 1990. Census of population." can be one too, or an entry.
_NUMBER_AND_WORDS_RE = re.compile(
    r"(?:(?:1[5-9]|20)\d\d(?:\s?[-–—]\s?\d{2,4})?|\d+)[.,:;]?\s+"
    r"(?!(?:Epub|Available|doi|PMID|PMC|Erratum|See)\b)[^\W\d_]{3}", re.I)
_NO_SMALL_LETTER_RE = re.compile(r"(?!\W*[a-zß-öø-ÿ])")
_AFTER_A_TITLE_RE = re.compile(r"\w{2}[.?!]\s+(?![a-z])[^\W\d_]")  # "Charter of the patient. Paris."


def _after(biblio: str, label: re.Match) -> int:
    """Where the entry of ``label`` begins."""
    return re.compile(r"\s*").match(biblio, label.end()).end()


def _is_complete(above: str, entry: str = "") -> bool:
    """Whether what stands ``above`` a line of ``entry`` can be a whole one.

    "Smith J. Neural Fields for" cannot, nor "... In Proceedings of the 2026" when the entry ends
    with a full stop."""
    last = above.split()[-1] if above.strip() else " "
    return has_year_or_address(above) and (last[-1] in ".)]" or (
        has_year_or_address(last) and not (last.isdigit() and entry.endswith("."))))


def is_isotope(text: str, labels: list[re.Match], form: int, index: int, last: int, opens: bool) -> bool:
    """Whether the raised number of ``labels[index]`` stands before an element, and out of the count.

    ``last`` is the label above.  The next number of the count is a label whatever follows it ("He J,
    Wang L.").  A line that does not open a paragraph (``opens``) can go on with the entry above:
    when the label 3 is still to come, "$^{3}$He NMR" does, and so does the last number below an
    entry that is not complete.  "$^{1}$H NMR" is label 1 only above a label 2."""
    if not _ELEMENT_RE.match(text, labels[index].end()):
        return False
    numbers = [int(label[form]) for label in labels]
    number, ahead = numbers[index], list(takewhile(lambda other: other != 1, numbers[index + 1:]))
    if number == 1:
        return 2 not in ahead
    in_order = number == last + 1 or (last < number <= last + 3 and ahead[:1] == [number + 1])
    if not in_order or opens:
        return not in_order
    above = text[labels[index - 1].end():labels[index].start()] if index else ""
    return number in ahead or (number + 1 not in ahead and not _is_complete(above.rstrip("\\ \t\n")))


def share_of_references(entries) -> float:
    entries = list(entries)
    return sum(map(_is_reference, entries)) / len(entries) if entries else 0.0


def _labels_of_the_list(biblio: str, labels: list[re.Match], form: int) -> list[re.Match]:
    """The labels that open an entry, among the lines that open with one of their form.

    All those that open a paragraph.  Another line can go on with the entry above it ("See also",
    "[12] for the protocol."): it opens one when it reads as a whole reference, or when its number
    goes on with the count (up to two can be missing) and neither it nor one that it skips comes
    before the count goes on: "[2] for the protocol." stands above the real "[2] ...".  More can be
    missing when none of them comes at all and the entry above is finished; the last label must
    then have a name, a year, an address or words after its title: "(12) Special issue on asthma."
    has none.  A number after the label is the pages of the entry above, unless words follow it."""
    labels = labels[:1] + [
        label for label in labels[1:] if "\n" in label[1] or not _PAGES_RE.match(biblio, _after(biblio, label))
        or _NUMBER_AND_WORDS_RE.match(biblio, _after(biblio, label))]
    numbers = [int(label[form]) for label in labels]
    paged = ["\n" not in label[1] and bool(_PAGES_RE.match(biblio, _after(biblio, label))) for label in labels]
    kept, last = labels[:1], numbers[0]
    for index, label in enumerate(labels[1:], start=1):
        number, following = numbers[index], numbers[index + 1:index + 2]
        if form == _RAISED_FORM and is_isotope(biblio, labels, form, index, last, "\n" in label[1]):
            continue
        end = labels[index + 1].start() if following else len(biblio)
        entry = _END_OF_ENTRY_RE.split(biblio[label.end():end].strip(), maxsplit=1)[0]
        if "\n" not in label[1] and not _is_reference(entry):
            def later():  # "(3) 101 ways" can be text: it tells nothing about the label "(3) Smith"
                return (numbers[at] for at in range(index + 1, len(numbers)) if paged[index] or not paged[at])

            below = takewhile(lambda other: other != 1 and not number < other <= number + 3, later())
            goes_on = last < number <= last + 3 and not any(last < other <= number for other in below)
            starts_again = number == 1 < last and following == [2] and not entry[:1].islower()
            if goes_on and paged[index]:
                goes_on = number == last + 1 and next(
                    (other for other in later() if other == 1 or number < other <= number + 3), 1) > 1
            if not goes_on and number > last and _NO_SMALL_LETTER_RE.match(entry):
                below = list(takewhile(lambda other: other != 1, later()))
                goes_on = (
                    _is_finished(biblio[max(0, label.start() - 300):label.start()].rstrip())
                    and not any(last < other <= number for other in below)
                    and (max(below, default=0) > number or looks_like_a_source(entry)
                         or bool(_AFTER_A_TITLE_RE.search(entry))))
            if not (goes_on or starts_again):
                continue
        kept.append(label)
        last = number
    return kept


def _has_entry_without_label(entry: str, reads, in_paragraphs: bool = False) -> bool:
    """Whether a paragraph below the first of ``entry`` ``reads`` as another one, or a line of it as a
    whole reference.

    Not a line of a list ``in_paragraphs``, with a blank line above each label: it goes on with its
    entry, and "Representation Learning. In ICLR, 2022" only looks like an author and a year."""
    paragraphs = _END_OF_ENTRY_RE.split(entry.strip())
    lines = [] if in_paragraphs else paragraphs[0].split("\n")
    return any(map(reads, paragraphs[1:])) or any(
        _is_reference(line) and _is_complete("\n".join(lines[:index]), paragraphs[0])
        for index, line in enumerate(lines[1:], start=1))


def _with_plain_bare_labels(biblio: str) -> str:
    """Type the labels of a list "1 Smith J. ..." as "1. Smith J. ...", or change nothing.

    All of them or none: they count 1, 2, 3 ... from the first line on, each stands once above
    a reference, no other number opens a paragraph, a reference or what can be a further entry, and
    no entry stands without one: "2 Sisters Food Group. ..." opens with a name."""
    lines = list(_BARE_LABEL_RE.finditer(biblio))
    if len(lines) < 2 or biblio[:lines[0].start()].strip():
        return biblio
    numbers = [int(line[2]) for line in lines]
    found: list[int] = []
    in_paragraphs = True
    end = len(biblio)
    for index, line in reversed(list(enumerate(lines))):
        entry = _END_OF_ENTRY_RE.split(biblio[line.end():end].strip(), maxsplit=1)[0]
        above = biblio.rfind("\n", 0, max(line.start() - 1, 0)) + 1
        opens = index == 0 or not biblio[above:line.start()].strip()
        # The count is the other half of the evidence: a name and a year are enough.
        if (opens or _AUTHOR_RE.match(entry)) and has_year_or_address(entry):
            found.insert(0, index)
            in_paragraphs = in_paragraphs and opens
            end = line.start()
        elif opens:
            return biblio
    if len(found) < 2 or [numbers[index] for index in found] != list(range(1, len(found) + 1)) or (
            len(found) + 1 in numbers[found[-1]:]):
        return biblio
    ends = [lines[index].start() for index in found[1:]] + [len(biblio)]
    if any(_has_entry_without_label(biblio[lines[index].end():end], looks_like_a_source, in_paragraphs)
           for index, end in zip(found, ends)):
        return biblio
    plain, end = "", 0
    for line in (lines[index] for index in found):
        plain += f"{biblio[end:line.end()]}."
        end = line.end()
    return plain + biblio[end:]


def _are_not_the_list(biblio: str, raised: list[re.Match], labels: list[re.Match]) -> bool:
    """Whether the raised numbers open notes above the references, or two lists of references.

    Notes read less like references than the list typed "1. ..." below them, or stand above
    references without a label."""
    def entries(of: list[re.Match]) -> list[str]:
        ends = [label.start() for label in of[1:]] + [len(biblio)]
        return [biblio[label.end():end] for label, end in zip(of, ends)]

    def openings(of: list[re.Match]) -> list[str]:
        return [_END_OF_ENTRY_RE.split(entry.strip(), maxsplit=1)[0] for entry in entries(of)]

    numbers = [int(label[_RAISED_FORM]) for label in raised]
    again = numbers.index(1, 1) if 1 in numbers[1:] else len(numbers)
    if set(numbers[:again]) & set(numbers[again:]) and share_of_references(openings(raised[again:])):
        return True
    share = share_of_references(openings(raised))
    typed = [label for label in labels if label.lastindex != _RAISED_FORM]
    first = next((index for index, label in enumerate(typed)
                  if re.sub(r"\D", "", label[label.lastindex]) == "1"), len(typed))
    return share < share_of_references(openings(typed[first:])) or (
        not share and any(_has_entry_without_label(entry, _is_reference) for entry in entries(raised)))


def _with_plain_labels(biblio: str) -> str:
    """Type the labels of a list "[1] ...", "(1) ..." or "$^1$ ..." as "1. ...", which every reader here knows.

    Only those of the form that the first label has: in a list typed "1. ..." a line
    that opens with "(3)" goes on with its entry.  Nothing changes when words stand above that
    label: they are references without numbers, and it opens a wrapped line or a list of steps.
    What \\setlength leaves there ("6pt") is no word.  Nor does a short list from 21 on, whose
    "21. ..." is not read as a label: it would lose the numbers that it prints.  Nor do raised
    numbers that open notes, or two lists."""
    labels = list(_TYPED_LABEL_RE.finditer(biblio))
    if not labels or re.search(r"[^\W\d_]{3}", biblio[:labels[0].start()]):
        return _with_plain_bare_labels(biblio)
    form = labels[0].lastindex
    alike = [label for label in labels if label.lastindex == form]
    if form == _READ_FORM or (form == _RAISED_FORM and is_isotope(biblio, alike, form, 0, 0, True)):
        return biblio
    own = _labels_of_the_list(biblio, alike, form)
    if form == _RAISED_FORM and _are_not_the_list(biblio, own, labels):
        return biblio
    plain, end = "", 0
    for label in own:
        plain += f"{biblio[end:label.start()]}{label[1]}{label[form]}. "
        end = label.end()
    plain += biblio[end:]
    return plain if _structured_numbered_labels(plain.strip()) else biblio


def _with_plain_lists(text: str) -> str:
    """The same for the list under each bibliography heading: two of them are told from their labels."""
    lines = text.split("\n")
    headings = _effective_biblio_headings(lines)
    for start, end in reversed(list(zip(headings, [*headings[1:], len(lines)]))):
        lines[start + 1:end] = _with_plain_labels("\n".join(lines[start + 1:end])).split("\n")
    return "\n".join(lines)


def _with_plain_lists_left_in_text(body: str) -> str:
    """The same for the lists "[1] ..." that stay in the text ("References for Chapter 1").

    ``reference_list_notices`` then tells of them.  Such a list opens with a whole reference, and
    ends where a paragraph without a label follows: any other "[3]" stays."""
    labels = [label for label in _TYPED_LABEL_RE.finditer(body) if label[2]]
    plain, end, last = "", 0, 0
    for index, label in enumerate(labels):
        number = int(label[2])
        below = body[label.end():labels[index + 1].start() if index + 1 < len(labels) else len(body)]
        entry, *text = _END_OF_ENTRY_RE.split(below.strip(), maxsplit=1)
        if number == 1:
            last = 1 if _is_reference(entry) else 0
        if last and last <= number <= last + 3:
            plain += f"{body[end:label.start()]}{label[1]}{number}. "
            end, last = label.end(), number
        if text:
            last = 0
    return plain + body[end:]


def restarted_lists(biblio: str, cited=frozenset()) -> list[tuple[int, int]]:
    """Where numbers start again from 1 below a list typed "1. ...", as (start, end) offsets.

    Each runs from the end of the entry above it, which a heading can follow, to the label that goes
    on with the first list (6 after 5), or to the end.  Nothing is moved when a 1 stands alone
    among other entries, or right below the first one: it is a mistyped label, a wrapped line,
    or a list typed "1. 1. 1.".  ``cited`` holds the numbers that the text cites."""
    labels = _structured_numbered_labels(biblio)
    if not labels or labels[0][0] != 1 or biblio[:labels[0][1].start()].strip():
        return []
    ends = [label.start() for _number, label in labels[1:]] + [len(biblio)]
    entries = [_END_OF_ENTRY_RE.split(biblio[label.end():end].rstrip(), maxsplit=1)[0]
               for (_number, label), end in zip(labels, ends)]
    sources = [looks_like_a_source(entry) for entry in entries]
    named = [looks_like_a_source(_ADDRESS_RE.sub("", entry)) for entry in entries]
    found: list[tuple[int, int]] = []
    last, start, first = 1, None, 0
    for index, (number, label) in enumerate(labels[1:], start=1):
        before, above = labels[index - 1]
        gap = _END_OF_ENTRY_RE.search(biblio, above.end(), label.start())
        following = labels[index + 1][0] if index + 1 < len(labels) else None
        headed = bool(gap and biblio[gap.end():label.start()].strip())
        goes_on = last < number <= last + 3
        if start is not None and goes_on and number == before + 1:
            # Step 4 below three references and three steps (or below fewer references, where it
            # can only be a step), unless it reads as a reference
            # and has a heading of its own or follows steps: when most of them read as sources
            # it is the fourth of a second list, which the reader is told of.  "4. Follow
            # https://..." is a web page only when the next entry reads as a reference
            # without its address.  An address alone, which no step is, needs the text to cite
            # it; with any other words nothing tells it from a step, and the reader is told.
            reads = named[index] or (sources[index] and following == number + 1 and named[index + 1]) or (
                number in cited and not _ADDRESS_RE.sub("", entries[index]).strip()
                and (following is None or sources[index + 1]))
            goes_on = reads and (headed or sum(sources[first:index]) * 2 <= index - first) and (
                number == last + 1
                # Reference 5 below three references and four steps: a full one, that the text cites.
                or (number in cited and _is_reference(_ADDRESS_RE.sub("", entries[index]))
                    and (following is None or sources[index + 1])))
        if start is not None and goes_on:
            found.append((start, label.start()))
            start = None
        elif start is None and number == 1:
            if following not in (2, None) or (last == 1 and not headed):
                return []
            start, first = gap.start() if gap else label.start(), index
        if start is None and goes_on:
            last = number
    return found + ([(start, len(biblio))] if start is not None else [])


def _without_bracket_labels(notes: str, above: str) -> str:
    """Type "[1] Adjusted for age." as "1.  Adjusted for age.": in the text it would cite reference 1.

    ``notes`` opens with a list that starts again from 1, below ``above``.  Only its labels change,
    1, 2, 3 ... up to the first line that is not a note, and those of a list that starts from 1 below
    it: any other "[3]" that opens a line cites reference 3.  So may a "[2]" with a small letter after it
    ("[1] Adjusted as in", "[2] and later work."), unless the notes above are single lines that open
    with one too, and so may one of two "[2]".  They stay: a false citation can be seen in the
    report, a lost one cannot."""
    labels = _structured_numbered_labels(notes)
    runs: list[list[re.Match]] = []  # for each note, the labels that can be its own
    last, end, small = 0, 0, False
    for index, (number, label) in enumerate(labels):
        lower = notes[label.end():label.end() + 1].islower() and not _ADDRESS_RE.match(notes, label.end())
        opening = label.start(1) - 1 if label.group(1) else label.start(2)
        following = labels[index + 1][0] if index + 1 < len(labels) else None
        if index == 0 or (number == 1 and following == 2 and not lower):
            last, small = 1, False
            if lower:
                # Not in "The adults were as in", "[1] and in": the line above is no entry, and not empty.
                line = (above + notes[:opening]).rstrip(" \t")[:-1].rsplit("\n", 1)[-1]
                small = not line.strip() or bool(re.match(r"\s*(?:\[\d+\]|\d+[.)])\s", line))
            runs.append([label] if small or not lower else [])
        elif last and _END_OF_NOTES_RE.search(notes, end, opening):
            last = 0
        elif last and number in (last, last + 1) and number > 1:
            if number > last:
                last = number
                runs.append([])
            if not lower or (small and "\n" not in notes[end:opening].strip()):
                runs[-1].append(label)
        end = label.end()
    for run in runs:
        if len(run) == 1 and run[0].group(1):
            digits = slice(*run[0].span(1))
            notes = f"{notes[:digits.start - 1]}{notes[digits]}. {notes[digits.stop + 1:]}"
    return notes


def return_restarted_lists(body: str, biblio: str, meta: dict) -> tuple[str, str]:
    """Give the body back what starts again from 1 below the list, in a text that cites by number.

    ``meta["_typed_lists_below"]`` then holds the numbers that the text cites and no reference has
    any more, for ``reference_list_notices``."""
    restarted = restarted_lists(biblio)
    cited = _cited_numbers(body, meta) if restarted else set()
    if cited:
        restarted = restarted_lists(biblio, cited)
        below = "".join(_without_bracket_labels(biblio[start:end], biblio[:start])
                        for start, end in restarted).strip("\n")
        for start, end in reversed(restarted):
            biblio = biblio[:start] + "\n" + biblio[end:]
        body += "\n" + below
        kept = {number for number, _label in _structured_numbered_labels(biblio)}
        meta["_typed_lists_below"] = cited - kept
    return body, biblio


def split_body_bibliography(text: str, meta=None) -> tuple[str, str, dict, int | None]:
    """LaTeX body/bibliography split — no post-biblio bleed detection.

    The extractor always places the ``References`` heading at the end of
    the document, immediately before the bibliography entries.  There are
    no appendices, acknowledgments, or prose sections after the reference
    list that could leak into the body, so ``_find_biblio_end_index`` is
    unnecessary.

    A list typed by hand can be labelled "[1]" or "(1)", and has no such end: in a text that
    cites by number, what starts again from 1 below it goes back to the body, where
    ``reference_list_notices`` tells of a list of sources.
    """
    typed = isinstance(meta, dict) and meta.get("bib_source", "") is None
    body, biblio, debug, _cut_idx = _cut_at_last_biblio_heading(_with_plain_lists(text) if typed else text)
    biblio = _with_plain_labels(biblio)
    if typed and biblio.lstrip()[:1].isdigit():  # "[1]" is what the extractor writes
        body = _with_plain_lists_left_in_text(body)
        body, biblio = return_restarted_lists(body, biblio, meta)
    return body, biblio, debug, None


# A number that _LABEL_NUMBER leaves out because it can be a year.
_YEARLIKE_LABEL_RE = re.compile(r"(?m)^\s*(?:⟦\s*(\d{4})\s*⟧|\((\d{4})\))\.?[ \t]*(\S.*)")


def _entries_beyond(text: str, last: int) -> dict | None:
    """The entries "[1500] ..." that go on with a list read up to ``last``, and are now part of it."""
    openings, number = [], last
    for label in _YEARLIKE_LABEL_RE.finditer(text) if last >= 1000 else ():
        if number < int(label[1] or label[2]) <= number + 3:
            number = int(label[1] or label[2])
            openings.append(label[3])
    return {"count": len(openings), "number": last, "opening": openings[0]} if openings else None


def parse_references(biblio: str, meta=None) -> list[dict]:
    """LaTeX reference parsing — clean numbered path without PDF heuristics.

    Skips ``_truncate_bleed`` (prose-bleed detection is a PDF artifact that
    never appears in LaTeX output) and relies on the fact that the extractor
    already converted ``\\bibitem{key}`` to ``[n]`` entries.

    The author-year fallback path is preserved for mixed-style bibliographies.
    """
    text = biblio.strip()
    if not text:
        return []

    numbered = _parse_structured_numbered_references(text)
    if numbered is not None:
        if isinstance(meta, dict):
            meta["_joined_entries"] = _entries_beyond(text, numbered[-1]["ref_number"])
        return numbered

    refs: list[dict] = []
    # --- Author-year fallback ---
    ay_refs = _split_authoryear_references(text)
    if len(ay_refs) >= 2:
        # No _truncate_bleed — LaTeX references don't have prose tails.
        for i, raw in enumerate(ay_refs, 1):
            refs.append(_make_reference(i, raw))
        return _merge_standalone_doi_url(refs)
    # Last-resort: one entry per non-empty line.
    lines = [l for l in text.split("\n") if l.strip()]
    for i, line in enumerate(lines, 1):
        refs.append(_make_reference(i, line.strip()))
    return _merge_standalone_doi_url(refs)
