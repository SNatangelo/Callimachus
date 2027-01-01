# core/parse/source_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Canonical text preparation for fetched sources consumed by ``verify``.

This is deliberately narrower than :mod:`parse_manuscript`: a cited source is
evidence, not a manuscript to segment into claims or references.  It shares the
safe document-cleanup parts of the parser while keeping identity checks on the
unmodified extraction in the fetch layer.
"""

from __future__ import annotations

import re
import unicodedata

try:
    from core.parse import boilerplate, parser_text, parsing_common
except ImportError:  # pragma: no cover - direct-execution import path
    import boilerplate  # type: ignore
    import parser_text  # type: ignore
    import parsing_common  # type: ignore


# Increment this whenever a preparation change makes a cached verifier text
# incomparable with newly prepared source text.  The content store uses this
# value to decline unversioned or outdated prepared text rather than reuse it.
PREPARATION_VERSION = "source_prepare_v7"
_CATASTROPHIC_INPUT_CHARS = 2_000
_CATASTROPHIC_MIN_RETAINED_CHARS = 1_000
_CATASTROPHIC_RETAINED_RATIO = 0.10
_BIBLIO_ENTRY_RE = re.compile(r"^\s*(?:\[\s*\d+\s*\]|\d+[.)])\s+\S")
_BRACKET_ENTRY_RE = re.compile(r"^\s*\[\s*\d+\s*\](?:\s+\S|\s*$)")
_BIBLIO_ENTRY_MARKER_RE = re.compile(r"^\s*(?:\[\s*\d+\s*\]|\d+[.)])\s+")
# An entry number alone on its line; the entry text follows on the next line.
_ENTRY_LABEL_RE = re.compile(r"^\s*(?:\[\s*\d+\s*\]|\d+[.)])\s*$")


def _is_pdf_extraction(format_hint: str | None) -> bool:
    hint = (format_hint or "").lower()
    return any(token in hint for token in ("pdf", "pymupdf", "pdfminer", "pdftotext"))


# A line carrying the furniture of a bibliographic entry.  Prose rarely does;
# a wrapped entry has at most two or three lines without any of these.
_REFERENCE_LINE_RE = re.compile(
    r"""
    (?i:\bdoi\b) | \b10\.\d{4,9}/ | (?i:https?://|\bwww\.)
    | \bet\ al\b
    | \(\s*(?:1[6-9]|20)\d{2}[a-z]?\s*\)                      # (2015)  (2015a)
    | \b(?:1[6-9]|20)\d{2}[a-z]?\s*[;:]\s*\d                # 2015;372  2015:12
    | \b\d+\s*\(\s*[\w-]+\s*\)\s*[:,]\s*[a-zA-Z]?\d      # 372(4):1  12(S1), 5
    | \b\d+\s*[:,]\s*[a-zA-Z]?\d+\s*[-\u2013]\s*[a-zA-Z]?\d+\b  # 372:1-10  161, 1-10
    | ^\s*[A-Z][\w'\u2019-]+,?\s+(?:[A-Z]\.?\s?-?){1,3}[,.&]  # Smith J,  Smith, J. A.
    | [;,.:]\s*(?:1[6-9]|20)\d{2}[a-z]?[.;]?\s*$               # Geneva: WHO; 2020.
    """,
    re.VERBOSE,
)
# An in-text citation in prose, "(Smith et al., 2015)" or "Smith and Jones
# (2015)", is not a reference entry: it is removed before the test above.
_IN_TEXT_CITATION_RE = re.compile(
    r"\([^()]{0,300}?[A-Za-z][^()]{0,300}?(?:1[6-9]|20)\d{2}[a-z]?[^()]{0,300}\)"
    r"|\bet al\.?,?\s*\(?(?:1[6-9]|20)\d{2}[a-z]?\)?"
    r"|\b[A-Z][\w'\u2019-]+\s*\(\s*(?:1[6-9]|20)\d{2}[a-z]?"
    r"(?:\s*[;,]\s*(?:1[6-9]|20)\d{2}[a-z]?)*\s*\)"
)
# Letters of consecutive prose that end a reference region: longer than any
# signal-free stretch inside one wrapped entry.
_PROSE_RUN_CHARS = 250
_TRAILING_RUN_LINES = 2


# Furniture only a bibliographic entry carries: a DOI, "2015;372", "372(4):1",
# "372:1-10", an author list opening the entry, a closing "; 2020." year.
# "et al.", a URL or "(2015)" also occur in prose that cites, so they alone are
# weak: they never open a list and never count on a paragraph-length line.
_STRONG_FURNITURE_RE = re.compile(
    r"""
    (?i:\bdoi\b) | \b10\.\d{4,9}/
    | \b(?:1[6-9]|20)\d{2}[a-z]?\s*[;:]\s*\d
    | \b\d+\s*\(\s*[\w-]+\s*\)\s*[:,]\s*[a-zA-Z]?\d
    | \b\d+\s*:\s*[a-zA-Z]?\d+\s*[-\u2013]\s*[a-zA-Z]?\d+\b
    | ^\s*[A-Z][\w'\u2019-]+,?\s+(?:[A-Z]\.?\s?-?){1,3}[,.&]
    | [;,.:]\s*(?:1[6-9]|20)\d{2}[a-z]?[.;]?\s*$
    """,
    re.VERBOSE,
)
# A paragraph (one HTML paragraph per line) is longer than a wrapped PDF line or
# a single entry; on such a line only strong furniture counts as a reference...
_PARAGRAPH_CHARS = 240
# ...or a web reference that ends in its address ("Available from: https://...
# [Accessed 3 May 2023]"): a URL that closes the line, not one inside a sentence.
# Trailing dots and blanks are stripped before this is applied, so its quantifiers
# do not overlap and a run of dots cannot make the match superlinear.
_TRAILING_ADDRESS_RE = re.compile(
    r"(?i:(?:^|\s)(?:https?://|www\.)\S+(?:\s*(?:\[[^\]]{0,60}\]|\([^()]{0,60}\)))?$)"
)
# The author list that opens a bibliographic entry ("Smith J,", "Smith, J. A.").
_AUTHOR_OPENING_RE = re.compile(r"^\s*[A-Z][\w'\u2019-]+,?\s+(?:[A-Z]\.?\s?-?){1,3}[,.&]")
# Nonblank lines after a heading read to decide whether a list follows it.
_LIST_OPENING_LINES = 4
# A zero-signal line inside a list is kept in the region when this many of the
# next lines carry strong furniture again.
_LOOKAHEAD_STRONG_LINES = 2
# Continuation lines read with a numbered line to decide whether it is an entry.
_ENTRY_CONTINUATION_LINES = 8
# A line (or a numbered entry joined with its continuation lines, which stop being
# joined at this length) longer than this is not one reference entry: it is a body
# paragraph or an unsegmented text block.
# It counts as prose (strength 0) and is never handed to the furniture patterns,
# whose cost grows with the line, so one huge line cannot stall preparation.
_MAX_ENTRY_CHARS = 4_000
# A line longer than that is still a reference list when it is an unsegmented one
# (an extraction that lost its line breaks): entries carry a year about every 150
# to 250 characters, a body paragraph one every thousand.  Counted in linear time.
_LONG_LINE_YEARS_PER_1000 = 3
_YEAR_RE = re.compile(r"\b(?:1[6-9]|20)\d{2}[a-z]?\b")
# A note before a list ("References marked with an asterisk ...") wrapped over
# several short lines is skipped as a whole when reading how a list opens: at most
# this many lines and characters, every line but the last at least as long as a
# menu item, the last one closing the sentence.
_NOTE_MAX_LINES = 8
_NOTE_MAX_CHARS = 600
_NOTE_MIN_LINE_CHARS = 30
# Nonblank lines after a skipped note within which an entry's furniture must appear.
_NOTE_ENTRY_LINES = 2
# Share of lowercase words above which a line that opens with neither a number nor
# an author list reads as a sentence (a paragraph), not as a wrapped entry.
_PROSE_WORD_RATIO = 0.6


# A year in the place an entry puts it: "(2019).", "; 2019.", ", 2019." or "2019;12".
# A year inside a sentence ("In 1750 the council") is not one, so a long paragraph
# of dates is not read as an unsegmented list.
_ENTRY_YEAR_RE = re.compile(
    r"\(\s*(?:1[6-9]|20)\d{2}[a-z]?\s*\)\s*(?:[.,]|(?=[A-Z'\"\u2018\u201c]))"  # (2019). (2019) 'Title'
    r"|[;,.]\s*(?:1[6-9]|20)\d{2}[a-z]?\s*[.;]"
    r"|[.,]\s*(?:1[6-9]|20)\d{2}[a-z]?,\s*\d"                                  # J. Bone Res. 2019, 12
    r"|\b(?:1[6-9]|20)\d{2}[a-z]?\s*(?:;|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
    r"(?:\s*\d{1,2})?\s*;)"                                                       # 2019; 2019 May 2;
)
# The year that closes an entry whose title comes first ("Geneva: WHO; 2000."), not
# one that dates a header line ("Published online March 3, 2019.").
_CLOSING_YEAR_RE = re.compile(r";\s*(?:1[6-9]|20)\d{2}[a-z]?[.;]?\s*$")


def _long_line_strength(text: str) -> int:
    """2 for a line over the entry bound made of many entries, else 0."""
    years = sum(1 for _ in _ENTRY_YEAR_RE.finditer(text))
    return 2 if years * 1000 >= _LONG_LINE_YEARS_PER_1000 * len(text) else 0


def _signal_strength(text: str) -> int:
    """2 for strong bibliographic furniture, 1 for a weak signal, else 0.

    Text longer than ``_MAX_ENTRY_CHARS`` cannot be one entry: it scores 2 only as
    an unsegmented list (see ``_long_line_strength``) that opens like an entry, else
    0: a dated paragraph of prose is not a list.
    """
    if len(text) > _MAX_ENTRY_CHARS:
        if _starts_entry(text) or _AUTHOR_OPENING_RE.match(text):
            return _long_line_strength(text)
        return 0
    body = _IN_TEXT_CITATION_RE.sub(" ", text)
    body = _BIBLIO_ENTRY_MARKER_RE.sub("", body, count=1)
    if _STRONG_FURNITURE_RE.search(body):
        return 2
    if len(body) <= _PARAGRAPH_CHARS:
        return 1 if _REFERENCE_LINE_RE.search(body) else 0
    return 1 if _TRAILING_ADDRESS_RE.search(body.rstrip(" .\t")) else 0


def _is_reference_line(line: str) -> bool:
    return _signal_strength(line) > 0


def _starts_entry(line: str) -> bool:
    return bool(_BIBLIO_ENTRY_RE.match(line) or _ENTRY_LABEL_RE.match(line))


def _reference_strengths(lines: list[str], start: int = 0) -> list[int]:
    """Signal strength of each line from ``start``, reading a numbered line with its entry.

    A "1." line is an entry only when it, with its continuation lines up to the
    next numbered line or a blank, carries furniture: numbered recommendations
    and steps are prose.  The number may stand alone on its line, the entry text
    following.  A "[1]" line is a citation-list entry by its shape.  Lines before
    ``start`` (no reference heading above them) are not read.
    """
    strengths = [0] * len(lines)
    for index in range(start, len(lines)):
        line = lines[index].strip()
        if not line:
            continue
        if not _starts_entry(line):
            strengths[index] = _signal_strength(line)
            continue
        entry = [line]
        entry_chars = len(line)
        for follow in lines[index + 1:index + 1 + _ENTRY_CONTINUATION_LINES]:
            follow = follow.strip()
            entry_chars += len(follow) + 1
            # A continuation never makes the entry longer than an entry can be.
            if not follow or _starts_entry(follow) or entry_chars > _MAX_ENTRY_CHARS:
                break
            # A sentence printed under a finished entry, without a blank line
            # ("Funding: ..."), is a paragraph: joined, it would hide the entry's
            # closing year and the entry would read as prose.
            if _reads_as_sentence(follow) and _signal_strength(" ".join(entry)) == 2:
                break
            entry.append(follow)
        strengths[index] = _signal_strength(" ".join(entry))
        if _BRACKET_ENTRY_RE.match(line):
            strengths[index] = max(strengths[index], 1)
    return strengths


def _leading_note_end(lines: list[str], start: int) -> int:
    """Index past a wrapped note that opens the lines from ``start``, else ``start``.

    A note printed before a list is one sentence block: several consecutive lines,
    each long enough not to be a menu item, the last one ending the sentence.  A
    menu ("Article", "Figures") or a blank line before the sentence ends is not a
    note, so a page tab followed by an abstract is not skipped.
    """
    first = start
    while first < len(lines) and not lines[first].strip():
        first += 1
    chars = 0
    for index in range(first, min(len(lines), first + _NOTE_MAX_LINES)):
        line = lines[index].strip()
        chars += len(line)
        if not line or chars > _NOTE_MAX_CHARS or _starts_entry(line):
            return start
        if _signal_strength(line) == 2:
            # An entry wrapped over lines (the only one of a short list), not a note.
            return start
        if line.endswith((".", "!", "?")):
            return index + 1 if index > first else start
        if len(line) < _NOTE_MIN_LINE_CHARS:
            return start
    return start


def _closing_year_follows(lines: list[str], after: int) -> bool:
    """True when the next entry's lines show the title-first shape is a list's.

    That is another line closing with "; year", an entry-shaped line, or no line at
    all after a lone entry.
    """
    seen = 0
    for index in range(after + 1, len(lines)):
        line = lines[index].strip()
        if not line:
            continue
        if _CLOSING_YEAR_RE.search(line) or _entry_shaped(line, _signal_strength(line)):
            return True
        seen += 1
        if seen == _ENTRY_CONTINUATION_LINES:
            break
    return seen == 0


def _opens_a_list(lines: list[str], strengths: list[int], start: int) -> bool:
    """True when an entry is among the first nonblank lines from ``start``.

    A first line may be a note ("References marked with an asterisk ...") or a
    corporate-author entry with only weak furniture, so a few lines are read: one
    with strong furniture, or a numbered entry carrying any, opens the list.  A
    heading followed by a navigation item or a paragraph (a page tab, a menu)
    does not, even if later paragraphs cite their sources.  A note wrapped over
    several lines counts once, as the first line of the window does.
    """
    seen = completed = 0
    note_end = _leading_note_end(lines, start)
    for index in range(note_end, len(lines)):
        if not lines[index].strip():
            continue
        if _starts_entry(lines[index]):
            if strengths[index] > 0:
                return True
        elif strengths[index] == 2 and (
            # After a note the furniture must come with the first lines of an entry
            # (a wrapped one has it by its second line): the article header that
            # follows a page tab has it only further down ("Lancet Oncol 2019; 20:
            # 1-12"), and a wrapped paragraph can open "Vitamin D, calcium".
            note_end == start or seen < _NOTE_ENTRY_LINES
            # ...or it closes one of the first entries, wrapped over more lines: a
            # second entry closes soon after it (a header's "Geneva: WHO; 2019." does not).
            or (
                completed < _NOTE_ENTRY_LINES
                and _CLOSING_YEAR_RE.search(lines[index].strip())
                and _closing_year_follows(lines, index)
            )
        ) and (
            # A paragraph that merely carries a DOI or a ratio is not an entry.
            len(lines[index].strip()) <= _PARAGRAPH_CHARS
            or _AUTHOR_OPENING_RE.match(lines[index])
        ):
            return True
        seen += 1
        if _CLOSING_YEAR_RE.search(lines[index].strip()):
            completed += 1
        if seen == _LIST_OPENING_LINES + (_NOTE_ENTRY_LINES if note_end > start else 0):
            break
    return False


def _reads_as_sentence(line: str) -> bool:
    """True for a line of running text that begins a sentence.

    A paragraph that follows a list may carry a DOI, a year or "12, 3-5", but it
    is made of lowercase words; an entry (a numbered item, an author list, a
    corporate author) is mostly names, numbers and punctuation.  A line opening
    with two capitalised words is a name ("World Health Organization."), and one
    opening in lowercase is the wrapped rest of an entry or of a paragraph, which
    only its first line can tell apart: it stays a continuation.
    """
    if _starts_entry(line) or _AUTHOR_OPENING_RE.match(line):
        return False
    words = line.split()
    if not words or not words[0][0].isupper():
        return False
    if len(words) >= 2 and words[1][0].isupper():
        return False
    lowercase = sum(1 for word in words if word.strip("\"'()[],.;:!?").islower())
    return lowercase >= _PROSE_WORD_RATIO * len(words)


_ENTRY_CLOSING_RE = re.compile(
    r"[;:]\s*(?:1[6-9]|20)\d{2}[a-z]?[.;]?\s*$"                              # Geneva: WHO; 2019.
    r"|\b(?:1[6-9]|20)\d{2}[a-z]?\s*;\s*\d+\s*(?:\(\s*[\w-]+\s*\))?\s*:\s*"
    r"[a-zA-Z]?\d+(?:\s*[-\u2013]\s*[a-zA-Z]?\d+)?\.?\s*$"                    # 2018;19(3):161-75.
)


_ENTRY_TAIL_RE = re.compile(
    r"(?:[;,.:]\s*(?:1[6-9]|20)\d{2}[a-z]?[.;]?|\d\s*[-\u2013]\s*[a-zA-Z]?\d+\.?)\s*$"
)


# A line that ends in a DOI ("doi:10.1000/jbr.2001.001"): a one-line entry closed by it.
_TRAILING_DOI_RE = re.compile(r"\b10\.\d{4,9}/\S+$")


def _title_first_entry(lines: list[str], strengths: list[int], index: int) -> bool:
    """True for a short sentence-like line that closes like an entry among entries.

    A list of entries that open with a title ("Guidelines for the management of
    pain. Geneva: WHO; 2019.") reads as sentences.  One whose closing is a year or
    an address and whose next nonblank line carries furniture too is such an
    entry (so is the last one, closing with a publisher and year); a paragraph that follows the list ends in words, or stands alone.
    """
    line = lines[index].strip()
    if len(line) > _PARAGRAPH_CHARS:
        return False
    closing = line.rstrip(" .;,")
    if not (closing[-1:].isdigit() or _TRAILING_ADDRESS_RE.search(closing)):
        return False
    following = next((i for i in range(index + 1, len(lines)) if lines[i].strip()), None)
    if following is not None and strengths[following] > 0:
        return True
    # The last entry of the list has no entry after it: a publisher-and-year
    # closing ("Geneva: WHO; 2019.", "2018;19(3):161-75.") after an entry, which a sentence does not have.
    previous = next((i for i in range(index - 1, -1, -1) if lines[i].strip()), None)
    return (
        previous is not None
        and strengths[previous] > 0
        and bool(_ENTRY_CLOSING_RE.search(line))
    )


def _continues_prose(opening: str, line: str) -> bool:
    """True for a wrapped line that carries furniture mid-sentence in a prose run.

    The run opened with a sentence and the line follows one without furniture; it
    starts in lowercase, is neither numbered nor an author list, and does not end
    like an entry (a closing year, volume and pages, a page range): a wrapped
    paragraph that cites ("the Zenodo repository, https://doi.org/10.5281/"), not
    the end of an entry.
    """
    if not _reads_as_sentence(opening.strip()) or not line[:1].islower():
        return False
    if _starts_entry(line) or _AUTHOR_OPENING_RE.match(line):
        return False
    return not (_ENTRY_CLOSING_RE.search(line) or _ENTRY_TAIL_RE.search(line))


def _entry_shaped(line: str, strength: int) -> bool:
    """True for a line of strong furniture shaped like one entry, not a paragraph.

    Strong furniture alone also occurs in a paragraph (a DOI, a ratio, "Figure
    1(a), 2"), so an entry is a numbered or bracketed item, or a line no longer
    than an entry that opens with an author list.
    """
    return strength == 2 and (
        _starts_entry(line)
        or (len(line.strip()) <= _PARAGRAPH_CHARS and bool(_AUTHOR_OPENING_RE.match(line)))
    )


def _entries_resume(lines: list[str], strengths: list[int], after: int, limit: int) -> bool:
    """True when entry-shaped lines follow ``after`` on each of the next lines."""
    found = 0
    for index in range(after + 1, limit):
        if not lines[index].strip():
            continue
        if not _entry_shaped(lines[index], strengths[index]):
            return False
        found += 1
        if found == _LOOKAHEAD_STRONG_LINES:
            return True
    return False


def _opens_the_entry_of_the_run(lines: list[str], strengths: list[int], run_start: int) -> bool:
    """True when the line above the run opens an entry that is not yet complete.

    A wrapped entry's title and DOI line, joined to its author line above: that
    line is shaped like an entry and does not end like a finished one.  A one-line
    entry that ends in its DOI or address is finished: the statement under it is not
    the rest of that entry.
    """
    previous = next((i for i in range(run_start - 1, -1, -1) if lines[i].strip()), None)
    if previous is None or not _entry_shaped(lines[previous], strengths[previous]):
        return False
    line = lines[previous]
    return not (
        _ENTRY_CLOSING_RE.search(line)
        or _ENTRY_TAIL_RE.search(line)
        or _TRAILING_DOI_RE.search(line.rstrip(" .\t"))
        or _TRAILING_ADDRESS_RE.search(line.rstrip(" .\t"))
    )


def _reference_span_end(lines: list[str], strengths: list[int], start: int) -> int:
    """Index just past the reference region that starts at ``start``.

    The region ends where the shared parser finds a post-bibliography section
    or another bibliography heading, or earlier, where a run of prose begins:
    a body section printed after the list under any heading, or the next unit
    of a book or an abstract supplement.
    """
    tail = parsing_common._find_biblio_end_index(lines[start:])
    limit = start + tail if tail is not None else len(lines)
    run_start, run_chars, run_lines = None, 0, 0
    forgiven = False
    forgiven_at = start
    prior = start
    # The run may straddle the parser's boundary: a short table printed right
    # after the last entry belongs to the prose that follows it.
    for index in range(start, len(lines)):
        if run_start is None and index >= limit:
            break
        line = lines[index].strip()
        if not line:
            continue
        # Furniture alone does not keep a sentence in the list: a short paragraph
        # with a DOI or a year counts toward the prose run that ends the region.
        wrapped_prose = (
            run_start is not None
            and strengths[prior] == 0
            and _continues_prose(lines[run_start], line)
        )
        prior = index
        if strengths[index] and not wrapped_prose and (
            not _reads_as_sentence(line) or _title_first_entry(lines, strengths, index)
        ):
            run_start, run_chars, run_lines, forgiven = None, 0, 0, False
            continue
        if run_start is None:
            run_start = index
        if wrapped_prose and strengths[index] > 0:
            forgiven, forgiven_at = True, index
        run_chars += len(line)
        run_lines += 1
        if run_chars >= _PROSE_RUN_CHARS:
            # One entry without any furniture is not prose when entries resume.
            if run_lines == 1 and _entries_resume(lines, strengths, index, limit):
                run_start, run_chars, run_lines, forgiven = None, 0, 0, False
                continue
            # Nor is a wrapped entry whose year or DOI line the forgiveness above
            # joined to its title: the entries that follow tell.  Only the lines up
            # to the forgiven one belong to it; the run restarts at the lines after.
            if forgiven and _opens_the_entry_of_the_run(lines, strengths, run_start):
                rest = [i for i in range(forgiven_at + 1, index + 1) if lines[i].strip()]
                forgiven = False
                if rest:
                    run_start = rest[0]
                    run_chars = sum(len(lines[i].strip()) for i in rest)
                    run_lines = len(rest)
                else:
                    run_start, run_chars, run_lines = None, 0, 0
                continue
            return min(run_start, limit)
    # What follows the last entry at the end of the text is kept when it is more
    # than the tail of one entry: a short table, a statement.
    if (
        run_start is not None
        and run_lines >= _TRAILING_RUN_LINES
        and not (forgiven and _opens_the_entry_of_the_run(lines, strengths, run_start))
    ):
        return min(run_start, limit)
    return limit


def _drop_bibliography(text: str) -> tuple[str, bool, dict]:
    """Remove reference lists but keep every stretch of prose around them.

    The shared parser recognises multilingual reference headings.  A heading must
    occupy a whole line, so prose that merely mentions "references" is retained.
    A heading opens a region only when an entry is among the first lines after
    it; the region then ends where prose resumes.  A heading followed by a
    contents list, a navigation item or a paragraph (a page tab, a menu) removes
    nothing.  Every list in the text is removed, not only the first.
    """
    lines = text.splitlines()
    heading_re = parser_text.bibliography_heading_re()
    first_heading = next(
        (i for i, line in enumerate(lines) if heading_re.match(line)), len(lines)
    )
    strengths = _reference_strengths(lines, first_heading)
    kept: list[str] = []
    boundary_line = None
    entry_lines = reference_lines = regions = headings_without_list = 0
    index = 0
    while index < len(lines):
        if heading_re.match(lines[index]):
            if not _opens_a_list(lines, strengths, index + 1):
                headings_without_list += 1
                kept.append(lines[index])
                index += 1
                continue
            end = _reference_span_end(lines, strengths, index + 1)
            region = range(index + 1, end)
            region_references = sum(1 for i in region if strengths[i])
            if region_references:
                if boundary_line is None:
                    boundary_line = index
                regions += 1
                reference_lines += region_references
                entry_lines += sum(
                    1 for i in region if strengths[i] and _starts_entry(lines[i])
                )
                index = end
                continue
        kept.append(lines[index])
        index += 1
    if not regions:
        return text, False, {
            "boundary_line": None,
            "bibliography_entry_lines": 0,
            "reference_lines_removed": 0,
            "bibliography_regions_removed": 0,
            "bibliography_headings_without_list": headings_without_list,
        }
    return "\n".join(kept).strip(), True, {
        "boundary_line": boundary_line,
        "bibliography_entry_lines": entry_lines,
        "reference_lines_removed": reference_lines,
        "bibliography_regions_removed": regions,
        "bibliography_headings_without_list": headings_without_list,
    }


def _structural_quality(text: str) -> dict:
    """Small language-agnostic facts suitable for before/after comparison."""
    chars = len(text)
    alpha = sum(char.isalpha() for char in text)
    tokens = re.findall(r"\w+", text, flags=re.UNICODE)
    nonblank_lines = sum(1 for line in text.splitlines() if line.strip())
    return {
        "chars": chars,
        "alpha_ratio": round(alpha / max(chars, 1), 4),
        "word_tokens": len(tokens),
        "nonblank_lines": nonblank_lines,
    }


def _catastrophic_retention(before: str, after: str, stage: str) -> list[str]:
    """Flag a structural cleanup stage that discarded nearly all useful text."""
    before_chars = len(before)
    after_chars = len(after)
    if before_chars < _CATASTROPHIC_INPUT_CHARS:
        return []
    if (
        after_chars < _CATASTROPHIC_MIN_RETAINED_CHARS
        or after_chars / max(before_chars, 1) < _CATASTROPHIC_RETAINED_RATIO
    ):
        return [f"catastrophic_{stage}_truncation"]
    return []


def _unsafe_bibliography_removal(before: str, after: str, boundary: dict) -> list[str]:
    """Return structural reasons to retain ``before`` instead of a bad cut.

    This intentionally does not infer document meaning.  A heading-like token can
    occur in navigation or a layout artefact; removing almost an entire useful
    document is worse than leaving a bibliography in the verifier context.
    """
    flags: list[str] = []
    flags.extend(_catastrophic_retention(before, after, "bibliography"))
    # A very early heading with no numbered bibliography structure is usually a
    # navigation/layout boundary, not a terminal reference list.  The existing
    # heading detector remains the sole heading vocabulary; this is shape-only.
    line_count = max(len(before.splitlines()), 1)
    boundary_line = boundary.get("boundary_line")
    if (
        isinstance(boundary_line, int)
        and boundary_line / line_count < 0.08
        and not boundary.get("reference_lines_removed")
    ):
        flags.append("implausible_bibliography_boundary")
    return flags


def prepare_for_verify(text: str, *, format_hint: str | None = None) -> tuple[str, dict]:
    """Return readable source prose for the verifier and its cleanup metadata.

    The caller retains the original text for identity/provenance.  PDF cleanup
    reuses the manuscript parser's conservative dehyphenation, ligature repair,
    and page-break handling; all source types then share boilerplate and
    bibliography removal.
    """
    original = text or ""
    prepared = unicodedata.normalize("NFC", original)
    preparation_flags: list[str] = []
    before_pdf_postprocess = prepared
    pdf_postprocess_applied = False
    if _is_pdf_extraction(format_hint):
        try:
            from core.parse.extractors import pdf as pdf_extractor
            # A source's numbers stay as printed: without the PDF's glyph data the
            # superscript heuristic reads "12,5 mesi" as "12,\u27e6SUP:5\u27e7 mesi".
            pdf_candidate = pdf_extractor.postprocess(
                prepared, {}, superscripts=False
            )
            pdf_flags = _catastrophic_retention(
                before_pdf_postprocess, pdf_candidate, "pdf_postprocess"
            )
            if pdf_flags:
                preparation_flags.extend(pdf_flags)
                preparation_flags.append("pdf_postprocess_reverted")
            else:
                prepared = pdf_candidate
                pdf_postprocess_applied = True
        except Exception:
            # Fetch must never reject a source merely because optional parser
            # enrichment is unavailable; its native extractor remains usable.
            pass

    before_boilerplate = prepared
    furniture = boilerplate.boilerplate_lines(prepared)
    boilerplate_lines_removed = 0
    if furniture:
        boilerplate_candidate = boilerplate.strip_page_breaks(prepared, furniture)
        boilerplate_flags = _catastrophic_retention(
            before_boilerplate, boilerplate_candidate, "boilerplate"
        )
        if boilerplate_flags:
            preparation_flags.extend(boilerplate_flags)
            preparation_flags.append("boilerplate_removal_reverted")
        else:
            prepared = boilerplate_candidate
            boilerplate_lines_removed = len(furniture)
    before_bibliography = prepared
    candidate, bibliography_removed, boundary = _drop_bibliography(prepared)
    bibliography_flags = _unsafe_bibliography_removal(
        before_bibliography, candidate, boundary
    ) if bibliography_removed else []
    if bibliography_flags:
        # Safe degradation: preserving a little trailing bibliography costs less
        # than passing a tiny fragment to the verifier as if it were full text.
        prepared = before_bibliography
        bibliography_removed = False
        preparation_flags.extend(bibliography_flags)
        preparation_flags.append("bibliography_removal_reverted")
    else:
        prepared = candidate
    prepared = re.sub(r"[ \t]+\n", "\n", prepared)
    prepared = re.sub(r"\n{3,}", "\n\n", prepared).strip()
    return prepared, {
        "preparation_version": PREPARATION_VERSION,
        "original_char_count": len(original),
        "before_pdf_postprocess_char_count": len(before_pdf_postprocess),
        "pdf_postprocess_applied": pdf_postprocess_applied,
        "before_boilerplate_char_count": len(before_boilerplate),
        "before_bibliography_char_count": len(before_bibliography),
        "candidate_prepared_char_count": len(candidate),
        "prepared_char_count": len(prepared),
        "format_hint": format_hint,
        "bibliography_removed": bibliography_removed,
        "boilerplate_lines_detected": len(furniture),
        "boilerplate_lines_removed": boilerplate_lines_removed,
        "preparation_flags": sorted(set(preparation_flags)),
        "quality_before": _structural_quality(before_bibliography),
        "quality_after": _structural_quality(prepared),
        "bibliography_boundary": boundary,
    }
