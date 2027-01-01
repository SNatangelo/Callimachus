#!/usr/bin/env python3
# core/parse/authoryear_split.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-year reference splitting, further-reading marking and bleed truncation."""

import re

if __package__:
    from .authoryear_boundaries import (
        _author_run_continuation_span, _closed_colon_author_spine_refs,
        _continues_author_list, _dated_entry_start, _HANGING_AUTHORS_RE,
        _initial_first_author_entry_end, _long_author_list_dated, _opens_inside_title,
        _page_furniture_lines, _rejoin_author_date_heads,
        _split_hanging_authoryear_references, _split_surname_initial_year_start,
    )
    from .biblio.lines import (
        _AY_ENTRY_DATE, _AY_NAME_PARTICLES, _clean_biblio_line, _FURTHER_READING_RE,
        _is_biblio_noise_line, _is_biblio_tail_line, _looks_authoryear_ref_start,
        _merge_hyphen_wraps,
    )
    from .parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from .name_chars import LETTER, LOWER, UPPER
    from .ranges import (
        RANGE_DASHES,
    )
else:  # Existing direct-module execution path.
    from authoryear_boundaries import (
        _author_run_continuation_span, _closed_colon_author_spine_refs,
        _continues_author_list, _dated_entry_start, _HANGING_AUTHORS_RE,
        _initial_first_author_entry_end, _long_author_list_dated, _opens_inside_title,
        _page_furniture_lines, _rejoin_author_date_heads,
        _split_hanging_authoryear_references, _split_surname_initial_year_start,
    )
    from biblio.lines import (
        _AY_ENTRY_DATE, _AY_NAME_PARTICLES, _clean_biblio_line, _FURTHER_READING_RE,
        _is_biblio_noise_line, _is_biblio_tail_line, _looks_authoryear_ref_start,
        _merge_hyphen_wraps,
    )
    from parsing_common_lookup import (
        parsing_common as _parsing_common,
    )
    from name_chars import LETTER, LOWER, UPPER
    from ranges import (
        RANGE_DASHES,
    )


def _authoryear_entry_starts(raw_lines: list[str]) -> set[int]:
    """Which lines open a reference — with the wrapped ones taken back out.

    A journal name wrapping across the column ("… Administrative Issues Journal:
    Connecting" / "Education, Practice, and Research, Vol. 8 No. 1, pp. 18-27…")
    reads exactly like a surname followed by a forename, so the entry-start test
    fires on it and cuts the reference in two: the head loses its venue, and the
    tail becomes a reference nobody ever cited — a phantom that inflates the list
    and shows up as a coverage hole.

    The list itself says which of the two a line is.  Where the entries date
    themselves — "Winkelman, P. (2012)," — a candidate that does not carry its year
    is a wrap, not an entry.  Only a list that overwhelmingly dates its entries this
    way opens the gate: a bibliography that dates them some other way (Chicago's
    "Smith, John. 2020. …") never does, and keeps the old behaviour untouched."""
    cand: list[tuple[int, bool]] = []
    prev_line = ""

    def _next_content_line(start: int) -> tuple[int, str]:
        # PDF extraction can insert empty physical lines inside an entry. Skip only
        # those blanks; non-empty furniture or headings remain lookahead barriers.
        while start < len(raw_lines) and not raw_lines[start].strip():
            start += 1
        line = _clean_biblio_line(raw_lines[start]) if start < len(raw_lines) else ""
        return start, line

    author_run_ends: dict[int, int] = {}
    author_run_continuations: set[int] = set()
    for start in range(len(raw_lines)):
        if start in author_run_continuations:
            continue
        end = _author_run_continuation_span(raw_lines, start)
        if end is None:
            continue
        author_run_ends[start] = end
        author_run_continuations.update(range(start + 1, end + 1))

    initial_first_author_ends: dict[int, int] = {}
    initial_first_author_continuations: set[int] = set()
    for start in range(len(raw_lines)):
        if start in initial_first_author_continuations:
            continue
        end = _initial_first_author_entry_end(raw_lines, start)
        if end is None:
            continue
        previous_index = start - 1
        while previous_index >= 0:
            previous = _clean_biblio_line(raw_lines[previous_index]).strip()
            if previous and not _is_biblio_noise_line(previous):
                break
            previous_index -= 1
        previous = previous if previous_index >= 0 else ""
        previous_has_open_author_list = bool(
            previous.rstrip().endswith((",", "&"))
            or re.search(r"\band\s*$", previous, re.IGNORECASE)
        )
        if previous_has_open_author_list:
            # The initial-first shape can also be a carried author-list line.  Keep
            # the whole dated run attached to that existing entry.
            initial_first_author_continuations.update(range(start, end + 1))
        else:
            initial_first_author_ends[start] = end
            initial_first_author_continuations.update(range(start + 1, end + 1))

    for i, raw in enumerate(raw_lines):
        line = _clean_biblio_line(raw)
        if _is_biblio_noise_line(line):
            continue
        if (i in author_run_continuations
                or i in initial_first_author_continuations):
            # The date-bearing coauthor line closes the original author list; it
            # does not open a second reference under that coauthor's surname.
            prev_line = line
            continue
        if i in author_run_ends or i in initial_first_author_ends:
            cand.append((i, True))
            prev_line = line
            continue
        next_index, nxt = _next_content_line(i + 1)
        _, third = _next_content_line(next_index + 1)
        if _split_surname_initial_year_start(line, nxt, third):
            # A three-line author/year shape may still be the final co-author
            # of an author list that the column wrapped after a trailing comma.
            # In that case it cannot open a new entry.
            if not _HANGING_AUTHORS_RE.search(prev_line):
                joined = f"{line} {nxt} {third}"
                cand.append((i, _dated_entry_start(joined)))
            prev_line = line
            continue
        if _continues_author_list(line, prev_line):
            prev_line = line
            continue
        # An author list that wraps twice pushes the year out of reach: the entry's own
        # line ends on a surname, the next carries that surname's initials, and only the
        # third says 1875 or 2023.  The line that continues the list is where the list
        # goes on, so that is where the year is still being looked for.
        if _continues_author_list(nxt, line) and third:
            nxt = f"{nxt} {third}"
        if ((_looks_authoryear_ref_start(line, nxt) or _long_author_list_dated(line))
                and not _HANGING_AUTHORS_RE.search(prev_line)
                and not _opens_inside_title(line, prev_line)):
            cand.append((i, _dated_entry_start(line, nxt)))
        prev_line = line
    dated = [i for i, ok in cand if ok]
    # A simple majority: the two kinds of list sit far apart — one dates nearly every
    # entry this way (the wraps are the minority), the other dates none of them at
    # all (Chicago's bare year, MLA's year at the end), so the middle is empty and
    # the line can be drawn there without straining either side.
    if len(cand) >= 5 and len(dated) > len(cand) / 2:
        return set(dated)
    return {i for i, _ in cand}


def mark_further_reading(references: list[dict], biblio: str) -> list[dict]:
    """Flag the entries of a "Further reading" list — works the paper recommends and
    never cites.

    They are not references, so reporting them as references nobody cited announces a
    hole in a bibliography that has none.  The heading alone cannot say WHICH entries
    are theirs: this back matter is set in two columns, and the extractor drops the
    heading beside an entry from the *other* column — "Further reading" lands right
    above O'Malley, a reference the body does cite.

    The list's own order says it instead.  An alphabetical bibliography runs A→Z once;
    a second list restarts the alphabet.  So three signals together: the document
    PRINTS such a heading, the list is alphabetical, and it restarts exactly once, near
    the end — and the flag reaches only the short tail past that restart.  Any doubt
    leaves every entry a reference, which is the safe direction, and the flag itself
    is bounded: an entry that turns out to be cited stays counted (see
    ``_reference_coverage``), so it can only ever excuse an entry nobody cites."""
    if not references or not biblio or not _FURTHER_READING_RE.search(biblio):
        return []
    keys = [(r.get("ay_surname") or "").lower() for r in references]
    if len(keys) < 15 or not all(keys):
        return []
    breaks = [i for i in range(1, len(keys)) if keys[i] < keys[i - 1]]
    if len(breaks) != 1:
        return []
    cut = breaks[0]
    tail = references[cut:]
    if not 1 <= len(tail) <= 5 or cut < 0.75 * len(keys):
        return []
    for r in tail:
        r["further_reading"] = True
    return tail


def _split_authoryear_references(biblio: str) -> list[str]:
    """Split an author-year bibliography into individual references.

    Uses a two-pass strategy: first tries to split the full text at reference
    boundaries (period + author-list start), falling back to the line-based
    approach when that produces too few entries."""
    # --- Pass 0: hanging-author layout (Chicago author-date) ---
    # Only fires on the year-in-a-hanging-column shape, which the two passes below
    # cannot split correctly; every other bibliography falls straight through.
    hanging = _split_hanging_authoryear_references(biblio)
    if hanging and len(hanging) >= 5:
        return hanging

    # --- Pass 1: full-text boundary split ---
    # A reference boundary: period, whitespace, then an author-list start
    # pattern: 2+ capitalized name-tokens followed by a comma, "and", or "&".
    # Exclude common sentence-start words that are NOT name starts.
    # Allow an O'/D' apostrophe prefix so "O'Malley"/"D'Angelo" read as one name
    # token (apostrophes are already folded to ASCII "'" upstream).
    _NAME_TOK = rf"[{UPPER}](?:'[{UPPER}])?[{LOWER}][{LETTER}'\-]*"
    # An initial is a capital letter STANDING ALONE.  Without that, the four capitals of
    # an acronym read as four initials — "NIST." and "ICLR" become an author list, the
    # run leaps over the venue of one reference and swallows the authors of the next,
    # and the boundary lands a whole entry early.
    _INIT_TOK = rf"(?<![{LETTER}])[{UPPER}]\."
    _BARE_INIT = rf"(?<![{LETTER}])[{UPPER}](?![{LETTER}])"   # "William B Dolan"
    _TOK = rf"(?:{_NAME_TOK}|{_INIT_TOK}|{_BARE_INIT})"
    _NOT_NAME_START = (
        r"(?!In\s|The\s|This\s|These\s|We\s|It\s|They\s|Our\s|"
        r"A\s|An\s|For\s|With\s|Using\s|Both\s|All\s|Each\s|"
        r"Some\s|Many\s|More\s|Most\s|No\s|New\s|Two\s|One\s|"
        r"arXiv\s|Also\s|Its\s|Their\s|Our\s|"
        r"Journal\s|Computational\s|International\s|Conference\s|"
        r"Proceedings\s|Association\s|Technical\s)"
    )
    # An author list ends in one of two ways, and the bibliography's style decides
    # which — so both are boundaries, and nothing else is.
    #
    # (a) The entry DATES ITSELF right after the names: "Ajzen, I. (1998).",
    #     "American Psychiatric Association. (1994).", "Kristina Toutanova. 2019.",
    #     "Crane, C. (in press).".
    #
    # (b) The style dates the entry at the END instead ("… In ICLR, 2021."), so the
    #     names are followed by nothing but the title: "Samira Abnar and Willem
    #     Zuidema. Quantifying attention flow…".  Capitalised words plus a comma are
    #     not enough to call that an author list: "Behaviour Research and Therapy, 39,
    #     373–393." has exactly that shape, and an APA bibliography ends nearly every
    #     entry with one — so the boundary landed in the middle of the references
    #     instead of between them, and each "entry" came out as the tail of one
    #     reference glued to the head of the next.  What tells them apart is the
    #     VOLUME: a journal puts a number where the rest of the names would stand.
    #
    # Neither rule spells the author list out.  Spelling it out is what breaks: the
    # names carry every alphabet there is, and PDF extraction breaks them further —
    # "Łukasz Kaiser", "Lo¨ıc Barrault", "van der Maaten", "deLeon, V.", "et al.".  A
    # run that has to recognise each of those loses the boundary on the first one it
    # has never seen.  So the run only has to be free of the two things an author list
    # cannot contain: a DIGIT (that is the volume, the year, the page), and a period
    # that is not an INITIAL's — an initial's period follows a single letter, a
    # sentence's period follows a word.  That one distinction is what stops the run
    # from crossing out of the entry: in "Cognition & Emotion. Smith, J. (2001)" the
    # period after the venue follows "on", so the run dies there instead of reading the
    # venue and the next author as one list.
    #
    # What closes the author list is only ever LOOKED at, never eaten: the period that
    # ends one entry is the period that opens the next boundary, and a match that
    # consumed it took the following reference's boundary down with it — ". Curran
    # Associates, Inc." reads like an author list, and the entry standing behind it was
    # never even tried.
    #
    # And the period that OPENS a boundary is never an initial's own period, or a
    # wrapped "Williams, J.\nM. G., Golden, A.-M." is split down the middle of a name.
    _LETTER = r"[^\W\d_]"                                    # a letter, any script
    _INIT_DOT = rf"(?<!{_LETTER}{_LETTER})\."                # the period of an initial, not of a sentence
    # The run crosses a line break: an author list is where a bibliography wraps.
    # Author runs accept the same Unicode dash forms used by citation coordinates.
    _RUN_CHAR = rf"[^\W\d_]|[\s,&'{re.escape(RANGE_DASHES)}¨´`^~]"
    # A corporate author's registered acronym — "National Institute for Health and Care
    # Excellence (NICE). (2019)." — is part of the name; a short all-capitals word in
    # parentheses holds no digit and no sentence period, so it cannot carry the run out
    # of the entry.
    _ACRONYM = r"\([A-Z]{2,10}\)"
    _AUTHOR_RUN = _TOK + rf"(?:{_RUN_CHAR}|{_INIT_DOT}|{_ACRONYM})*"
    _NAME_DELIM = r"\s*(?:,| and | & )"
    # An author list may open on a lower-case name particle — "de Decker, A. (2001)",
    # "van Minnen, N. (2005)", "von Restorff" — where the capital that _TOK demands
    # sits on the SECOND word.  Without this the boundary before such a name is
    # invisible: the entry merges into the one above it and, dated by the year that
    # follows, files itself under the wrong surname (a phantom "(Dalgleish, 2001)"
    # built from Dalgleish's "(in press)" glued to de Decker's 2001).  Only the known
    # particles, only in lower case, and only when a capitalised name follows — ". de
    # facto results" cannot match it, because the word after the particle is not a
    # _TOK.  Longer particles first so the alternation prefers "van der" over "van".
    _LEAD = _AY_NAME_PARTICLES
    _BOUNDARY_RE = re.compile(
        rf"(?<!\b[{UPPER}])\.\s+"
        + _NOT_NAME_START
        + r"(?:"
        + rf"(?:{_LEAD})?" + _AUTHOR_RUN
        # (a) the names, then the date.  A dash never introduces a date, it glues a
        # number to a title word — without this, "Semeval-2017 task 1" is an author
        # dated 2017 and the title becomes a reference of its own.
        + rf"(?<![-‐-―−])(?=\.?\s*\(?\s*(?i:{_AY_ENTRY_DATE}))"
        + r"|"
        + rf"(?:{_LEAD})?" + _TOK + r"(?:\s+" + _TOK + r")+" + _NAME_DELIM
        + r"(?=[^.\d]*\.)"                                   # (b) the names, then a period, with no volume in between
        + r")"
    )

    # Drop running-header / page-number lines the PDF interleaves between
    # entries before the boundary scan; otherwise the period → next-author
    # transition is hidden behind them and two references merge into one.
    furniture = _page_furniture_lines(biblio)
    _kept = [ln for ln in biblio.splitlines()
             if not _is_biblio_noise_line(_clean_biblio_line(ln))
             and ln.strip() not in furniture]
    text = "\n".join(_kept).strip() if _kept else biblio.strip()
    boundary_refs: list[str] = []
    if _BOUNDARY_RE.search(text):
        # Split at each boundary.  The boundary period belongs to the
        # preceding reference; everything after it (whitespace + author
        # list) starts the next reference.
        splits: list[str] = []
        prev_end = 0
        for m in _BOUNDARY_RE.finditer(text):
            # Capture from the previous boundary (or start of text) to the
            # period that ends the current reference.
            ref_end = m.start() + 1  # include the period
            splits.append(text[prev_end:ref_end].strip())
            prev_end = ref_end
        # Last reference: from the last period to end of text.
        splits.append(text[prev_end:].strip())
        # Rejoin yearless mis-splits rather than dropping them, then keep the
        # references (each now carries a year).
        year_splits = _parsing_common()._coalesce_yearless_splits(
            _rejoin_author_date_heads(splits))
        if len(year_splits) >= 3:
            boundary_refs = year_splits

    # --- Pass 2: line-based, where a reference starts a line ---
    refs: list[str] = []
    buf: list[str] = []
    raw_lines = biblio.splitlines()
    starts = _authoryear_entry_starts(raw_lines)
    for i, raw_line in enumerate(raw_lines):
        line = _clean_biblio_line(raw_line)
        if _is_biblio_tail_line(line):
            break
        if _is_biblio_noise_line(line) or raw_line.strip() in furniture:
            continue
        if i in starts and buf:
            refs.append(_merge_hyphen_wraps(" ".join(buf)))
            buf = [line]
        else:
            buf.append(line)
    if buf:
        refs.append(_merge_hyphen_wraps(" ".join(buf)))
    line_refs = _parsing_common()._coalesce_yearless_splits(refs)

    colon_spine_refs = _closed_colon_author_spine_refs(raw_lines, furniture)
    if colon_spine_refs is not None:
        return colon_spine_refs

    # The two passes read the same bibliography through different windows, and each is
    # blind where the other sees.  Pass 1 only ever cuts at a PERIOD, so a reference
    # whose predecessor does not end in one — the entry the extractor truncated at
    # "SUNY Press,", the one behind a running header, the one after a bare URL — is
    # invisible to it, and merges into its neighbour without a sound.  Pass 2 only ever
    # cuts at a LINE START, so it cannot see two entries sharing a line at all.
    # Whichever pass separated more references saw boundaries the other one missed, and
    # a boundary missed is a reference that nothing can ever cite.  A boundary imagined
    # would be the worse error — but a cut inside an entry leaves a fragment carrying no
    # year, and those have already been rejoined above, in both passes alike.
    if len(boundary_refs) > len(line_refs):
        return boundary_refs
    return line_refs


def _truncate_bleed(raw_entries: list[str]) -> list[str]:
    """Truncate outlier entries that have a large prose tail after the last
    bibliographic structural element.

    Watch-item 3: preserves list length and order — entries ≤ threshold are
    returned unchanged, elements are never dropped or merged, only truncated
    in-place.  The numbered path in _parse_references depends on this invariant
    for its num↔raw alignment via zip()."""

    if len(raw_entries) < 3:
        return list(raw_entries)  # too few entries to establish a median

    lengths = [len(e) for e in raw_entries]
    median = sorted(lengths)[len(lengths) // 2]
    threshold = max(700, 3 * median)

    # Combined structural-element pattern — find ALL bib markers in one pass.
    # Anchored to STRONG elements only: DOI, URL, page-range, vol(issue):pages,
    # publisher.  These do not occur in ordinary body prose, unlike bare
    # punctuated years which are everywhere in prose tails and would shift
    # last_bib_end to the wrong end of the entry.
    _BIB_ELEMENT_RE = re.compile(
        r"10\.\d{4,9}/\S+"              # DOI
        r"|https?://[^\s)]+"             # URL
        r"|\b(?:pp?\.|pages?)\s*\d+\s*[–\-]\s*\d+"  # page range pp. 123-145 or pages 434-443
        r"|\b\d+\s*\(\s*\d+\s*\)\s*[:,]\s*\d+"  # volume(issue):pages
        r"|\b(?:Press|Wiley|Springer|Elsevier|Routledge|MIT\s+Press|SAGE|University\s+Press)\b"  # publisher
    )

    result: list[str] = []
    for entry in raw_entries:
        if len(entry) <= threshold:
            result.append(entry)
            continue

        # Find the last structural element position.
        last_bib_end = 0
        for m in _BIB_ELEMENT_RE.finditer(entry):
            last_bib_end = max(last_bib_end, m.end())

        if last_bib_end == 0:
            # No bib element found — leave unchanged (watch-item 2: fails safe).
            result.append(entry)
            continue

        tail_len = len(entry) - last_bib_end
        if tail_len > len(entry) * 0.5:
            # More than half the entry is prose after the last structural element.
            # Truncate at last_bib_end + small buffer for trailing punctuation.
            result.append(entry[: last_bib_end + 20])
        else:
            result.append(entry)

    return result
