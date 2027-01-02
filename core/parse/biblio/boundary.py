#!/usr/bin/env python3
# core/parse/biblio/boundary.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bibliography end detection: where the reference list stops and trailing material begins."""

import re

try:
    import core.parse.parser_text as parser_text
except ImportError:  # direct execution fallback
    import parser_text

from .lines import (
    _AY_YEAR, _clean_biblio_line, _looks_authoryear_ref_start, _has_biblio_signal,
    _is_prose_like, _line_has_ref_marker,
)
from .numbering import (
    _REF_ENTRY_NUM_RE, _entry_num, _entry_start_num, _opaque_page_furniture_end,
)
from .entries import (
    _numbered_bibliography_continues,
)
from .authoryear_keys import _authoryear_list_continues


def _numbered_refs_resume(lines: list[str], start_i: int, max_ref_seen: int) -> bool:
    """True when numbered reference entries resume at/after *start_i*, continuing
    the sequence already seen (``max_ref_seen``).

    Used to recognise blocks (Acknowledgments, Author Contributions, ...) that a
    two-column PDF interposes *between* references: the reference list is not
    over, it merely pauses.  Requires a run of >=2 consecutive-ish entries so a
    stray year like ``2010)`` or a one-off numbered list item cannot trigger it.
    """
    seq: list[int] = []
    for j in range(start_i, len(lines)):
        n = _entry_start_num(lines[j].strip())
        if n is None or not (1 <= n <= 999):
            continue
        if not seq:
            # The first resumed entry must continue the pre-block sequence.
            if max_ref_seen and max_ref_seen < n <= max_ref_seen + 3:
                seq.append(n)
            continue
        if n in (seq[-1] + 1, seq[-1] + 2):
            seq.append(n)
            if len(seq) >= 2:
                return True
        elif max_ref_seen and max_ref_seen < n <= max_ref_seen + 3:
            seq = [n]
    return False


def _strong_authoryear_spine(lines: list[str], end: int) -> bool:
    """Whether the lines before *end* independently establish an author-year list.

    An ``Appendix`` token can occur in a title or a venue, so an unnumbered list
    must not be cut merely because that word lands on a line of its own.  Five
    author-and-date starts are deliberately more evidence than a single wrapped
    reference can supply.
    """
    starts = 0
    for i in range(end):
        line = _clean_biblio_line(lines[i])
        nxt = _clean_biblio_line(lines[i + 1]) if i + 1 < end else ""
        if (_looks_authoryear_ref_start(line, nxt)
                and re.search(rf"\b{_AY_YEAR}\b", f"{line} {nxt}")):
            starts += 1
            if starts >= 5:
                return True
    return False


def _authoryear_list_resumes(lines: list[str], start_i: int) -> bool:
    """True when an author-year bibliography RESUMES at/after *start_i*.

    The unnumbered mirror of :func:`_numbered_refs_resume`: an ``Appendix`` token
    can fall inside a reference's own title or venue, and there the list is not
    over — it goes on below.  It reuses the same five-start spine the head uses,
    so a handful of prose lines that happen to look like a name cannot revive it,
    but a genuine run of references does.  When nothing resumes (a real appendix,
    prose — BERT's GLUE-task descriptions), the heading is the true end.
    """
    tail = lines[start_i:]
    return _strong_authoryear_spine(tail, len(tail))


_APPENDIX_FOR_QUOTED_TITLE_START_RE = re.compile(
    r'^\s*appendix\s+for\s+(?P<quote>[“"])[^”"]+\s*$',
    re.IGNORECASE,
)


def _is_short_multiline_quoted_appendix_heading(lines: list[str], heading_i: int) -> bool:
    """Whether *heading_i* begins BERT's short, wrapped appendix title.

    BERT extracts its heading as ``Appendix for “BERT: Pre-training of`` / ``Deep
    Bidirectional Transformers for`` / ``Language Understanding”``.  A title in a
    bibliography can use the same words, so require the closing matching quote
    within two short continuation lines and reject every bibliographic signal.
    """
    first = _clean_biblio_line(lines[heading_i])
    opening = _APPENDIX_FOR_QUOTED_TITLE_START_RE.match(first)
    if not opening or _has_biblio_signal(first) or _looks_authoryear_ref_start(first):
        return False
    closing = "”" if opening.group("quote") == "“" else '"'
    for offset in range(1, 3):  # BERT wraps the title across at most two more lines.
        i = heading_i + offset
        if i >= len(lines):
            return False
        line = _clean_biblio_line(lines[i])
        nxt = _clean_biblio_line(lines[i + 1]) if i + 1 < len(lines) else ""
        if (not line or len(line) > 80 or len(line.split()) > 10
                or _has_biblio_signal(line) or _looks_authoryear_ref_start(line, nxt)):
            return False
        if re.search(rf"{re.escape(closing)}\s*[:.]?\s*$", line):
            return True
    return False


def _authoryear_refs_resume(lines: list[str], start_i: int) -> bool:
    """Whether another author-year reference begins below a proposed boundary."""
    for i in range(start_i, len(lines)):
        line = _clean_biblio_line(lines[i])
        nxt = _clean_biblio_line(lines[i + 1]) if i + 1 < len(lines) else ""
        if not (_looks_authoryear_ref_start(line, nxt)
                and re.search(rf"\b{_AY_YEAR}\b", f"{line} {nxt}")):
            continue
        # ``Dataset (Rajpurkar et al., 2016)`` is an appendix sentence, not a
        # reference start.  Keep a genuine ``Author (2021)`` APA entry eligible,
        # but reject a capitalised subject followed by an in-text citation.
        if re.match(rf"^[A-Z][\w'’.-]*\s*\((?!{_AY_YEAR}\b)", line):
            continue
        return True
    return False


def _is_structured_peer_review_end(
    lines: list[str], heading_i: int, max_ref_seen: int
) -> bool:
    """Recognize an Open Peer Review appendix from its surrounding structure."""
    heading = _clean_biblio_line(lines[heading_i]).strip().casefold().rstrip(":.")
    if heading != "open peer review":
        return False

    # Require a nearby completed journal tuple so a matching phrase in a title
    # does not become an end marker by itself.
    publication_tuple = re.compile(
        rf"\b{_AY_YEAR}\s*;\s*\d{{1,4}}\s*:\s*"
        r"[A-Za-z]?\d+(?:\s*[–—−-]\s*[A-Za-z]?\d+)?\b"
    )
    before = [
        _clean_biblio_line(line)
        for line in lines[max(0, heading_i - 4):heading_i]
        if line.strip()
    ]
    if not publication_tuple.search(" ".join(before)):
        return False

    following = [
        (index, _clean_biblio_line(line).strip())
        for index, line in enumerate(lines[heading_i + 1:heading_i + 12], heading_i + 1)
        if line.strip()
    ]
    patterns = (
        re.compile(r"current peer review status\s*:?\s*", re.IGNORECASE),
        re.compile(r"version\s+\d+", re.IGNORECASE),
        re.compile(r"reviewer report\s+\d{1,2}\s+[A-Za-z]+\s+\d{4}", re.IGNORECASE),
    )
    last_index = heading_i
    for pattern in patterns:
        match = next(
            ((index, line) for index, line in following
             if index > last_index and pattern.fullmatch(line)),
            None,
        )
        if match is None:
            return False
        last_index = match[0]

    # A review block interposed in the bibliography is not its end.
    if _numbered_refs_resume(lines, heading_i + 1, max_ref_seen):
        return False
    if _authoryear_refs_resume(lines, heading_i + 1):
        return False
    return True


def _appendix_table_boundary(lines: list[str], heading_i: int) -> int | None:
    """Return the first table line adjacent to an Appendix heading, if proven.

    This is intentionally not a generic prose test: the author-year end boundary
    is only safe for the ViT shape when an explicit Appendix heading introduces a
    table.  In extracted ViT text the table comes *before* ``APPENDIX``; clean
    text can put it after.  Two tabular rows prevent a caption mentioning "Table"
    on its own from cutting a bibliography.
    """
    table_re = re.compile(r"^(?:table|tab\.)\s*[A-Z]?\d+\b", re.IGNORECASE)
    # A dense extracted table can be much taller than its final reference; keep
    # enough look-behind to reach that reference without treating arbitrary
    # document-wide prose as table context.
    lo = max(0, heading_i - 200)
    hi = min(len(lines), heading_i + 25)
    # The nearest caption is the one belonging to this appendix; an earlier table
    # elsewhere in the (long) reference tail is not evidence for this boundary.
    caption = next((i for i in range(hi - 1, lo - 1, -1)
                    if table_re.match(lines[i].strip())), None)
    if caption is None:
        return None
    window = [line.strip() for line in lines[lo:hi] if line.strip()]
    rows = sum("|" in line or "\t" in line for line in window)
    rows += sum(bool(re.match(r"^[A-Za-z][A-Za-z _-]{1,30}\s+[-+]?\d+(?:\.\d+)?(?:\s+[-+]?\d+(?:\.\d+)?)+\s*$", line))
                for line in window)
    # PDF column extraction may put every cell on a separate line (ViT's
    # ``Models / Dataset / Epochs / …`` table).  Its compact, signal-free run
    # before the caption is still a table, but a lone caption is not.
    stacked = sum(
        bool(line.strip()) and len(line.strip()) <= 50 and not _has_biblio_signal(line)
        for line in lines[max(lo, caption - 40):caption]
    )
    if rows < 2 and stacked < 10:
        return None
    # Table before Appendix: cut before its first line, immediately after the
    # final bibliographic signal.  Table after Appendix: the heading is the cut.
    if caption < heading_i:
        signals = [i for i in range(lo, caption) if _has_biblio_signal(lines[i])]
        return signals[-1] + 1 if signals else None
    return heading_i


def _closes_the_sentence_above(lines: list[str], index: int) -> bool:
    """Whether a lone heading word is the last word of a wrapped sentence.

    "…the available evidence in the empirical / literature." is prose: the line
    opens in lower case, ends with a full stop, and the line right above it has
    words and stops on a word, a number, a closing bracket or a closing quote."""
    line = lines[index].strip()
    above = lines[index - 1].strip() if index else ""
    unfinished = above[-1:].isalnum() or above.endswith((")", "]", "”", "’", "»", '"', "'"))
    return (line[:1].islower() and line.endswith(".")
            and unfinished and any(char.isalpha() for char in above))


def _find_biblio_end_index(
    lines: list[str], *, opaque_keyed_spine: bool = False,
) -> int | None:
    """Detect where the reference list ends and trailing prose/appendices begin.

    Detection returns the earliest (lowest index) match:
      A. Section heading: exact _POST_BIBLIO_HEADINGS match (short line, < 10 words)
         plus appendix-variant prefix match (\"Appendix A\", \"Appendix B\", etc.).
      B. Prose run: ≥4 consecutive prose-like lines, reference-boundary-aware,
         anchored to the last 30% of the biblio.
      The Open Peer Review marker additionally requires its ordered metadata tail.

    Both methods are suppressed when numbered reference entries resume after the
    candidate boundary (a two-column PDF interposing Acknowledgments / Author
    Contributions blocks in the middle of the reference list).

    Returns None if no end boundary is detected."""
    if len(lines) < 4:
        return None

    total = len(lines)
    scan_start = max(0, int(total * 0.7))  # only scan last 30% for prose runs

    # --- Method A: section heading match ---
    max_ref_seen = 0
    last_entry_idx = None
    entry_count = 0
    for i, line in enumerate(lines):
        # Track the running reference number so an interposed heading can be told
        # apart from the true end: only accept a marker that continues the
        # sequence (guards against a year like "2010)" at a line start).
        n = _entry_start_num(line)
        if n is not None:
            if 1 <= n <= 999 and (max_ref_seen == 0 and n <= 3 or n in (max_ref_seen + 1, max_ref_seen + 2)):
                max_ref_seen = n
                last_entry_idx = i
                entry_count += 1
        stripped = line.strip().lower().rstrip(":.")
        if not stripped:
            continue
        # BERT ends its unnumbered bibliography with the standalone heading
        # ``Appendix for “…”`` (some extractors use straight quotes).  Unlike a
        # generic ``Appendix A``, this short wrapped title-shaped heading is safe
        # once the author-year spine is independently proven — unless references
        # resume below it, in which case it is text embedded in the list.
        if (max_ref_seen == 0
                and _is_short_multiline_quoted_appendix_heading(lines, i)
                and _strong_authoryear_spine(lines, i)
                and not _authoryear_refs_resume(lines, i + 1)):
            return i
        if stripped == "open peer review" and _is_structured_peer_review_end(lines, i, max_ref_seen):
            return i
        word_count = len(stripped.split())
        if word_count >= 10:
            continue
        is_appendix = bool(parser_text._APPENDIX_PREFIX_RE.match(stripped))
        if (
            opaque_keyed_spine
            and is_appendix
            and _opaque_page_furniture_end(lines, i) is not None
        ):
            continue
        if stripped in parser_text._POST_BIBLIO_HEADINGS:
            if _numbered_refs_resume(lines, i + 1, max_ref_seen):
                continue  # interposed block; references resume below
            # Numbered lists have their own spine.  An unnumbered author-year
            # bibliography needs both a strong spine and the explicit table shape
            # that follows ViT's Appendix; otherwise keep the text in the list.
            if is_appendix and max_ref_seen == 0:
                boundary = (_appendix_table_boundary(lines, i)
                            if _strong_authoryear_spine(lines, i) else None)
                if boundary is not None:
                    return boundary
                # No ViT-style table below the heading: it ends the list unless an
                # author-year bibliography resumes past it.  Restoring the old cut
                # here is what BERT needs — its "Appendix B" is prose (GLUE-task
                # descriptions carrying citations found nowhere else), so leaving it
                # trapped in the discarded bibliography loses those citations.
                if _authoryear_list_resumes(lines, i + 1):
                    continue
                return i
            return i
        if (stripped in parser_text.BIBLIOGRAPHY_HEADINGS
                and not _closes_the_sentence_above(lines, i)):
            # A repeated bibliography heading can be page furniture inside a
            # continued numbered list.  Without printed numeric progression,
            # keep the later heading as a distinct candidate.
            if _numbered_bibliography_continues(lines, i + 1, max_ref_seen):
                continue
            if max_ref_seen == 0 and _authoryear_list_continues(lines[:i], lines[i + 1:]):
                continue  # author-year entries go on alphabetically: one list
            return i
        # Watch-item 1: prefix-match appendix variants ("Appendix A", etc.)
        if is_appendix:
            if _numbered_refs_resume(lines, i + 1, max_ref_seen):
                continue
            if max_ref_seen == 0:
                boundary = (_appendix_table_boundary(lines, i)
                            if _strong_authoryear_spine(lines, i) else None)
                if boundary is not None:
                    return boundary
                # An ``Appendix for "<title>"`` heading is the other check's
                # territory, not this one.  The early check above accepts the true
                # end-heading (closed quote, spine proven, nothing resuming) and
                # returns; where it DECLINES — the quote never closes, or references
                # resume below — the line is a title-shaped entry, not a boundary,
                # so this generic-appendix cut must not fire on it.
                if _APPENDIX_FOR_QUOTED_TITLE_START_RE.match(_clean_biblio_line(lines[i])):
                    continue
                # No ViT-style table below the heading: it ends the list unless an
                # author-year bibliography resumes past it.  Restoring the old cut
                # here is what BERT needs — its "Appendix B" is prose (GLUE-task
                # descriptions carrying citations found nowhere else), so leaving it
                # trapped in the discarded bibliography loses those citations.
                if _authoryear_list_resumes(lines, i + 1):
                    continue
                return i
            return i

    # --- Method B: prose run in last 30% ---
    consecutive = 0
    run_start = None
    b_max_ref = 0
    for i in range(scan_start, total):
        line = lines[i].strip()
        if not line:
            # Empty lines don't break a prose run but don't count toward it.
            continue
        rm = _REF_ENTRY_NUM_RE.match(line)
        if rm:
            n = _entry_num(rm)
            if 1 <= n <= 999 and (b_max_ref == 0 or n in (b_max_ref + 1, b_max_ref + 2)):
                b_max_ref = n
        if _is_prose_like(line) and not _line_has_ref_marker(line):
            if consecutive == 0:
                run_start = i
            consecutive += 1
            if consecutive >= 4:
                # Interposed block, not the end, if numbered refs resume below.
                if _numbered_refs_resume(lines, i + 1, b_max_ref):
                    consecutive = 0
                    run_start = None
                    continue
                return run_start
        else:
            consecutive = 0
            run_start = None

    # --- Method C: the numbering runs out ---
    # A numbered reference list ends where its numbering ends.  Whatever follows
    # the last entry — an appendix, a table dump, attention visualisations — is
    # not a reference, and while it sits inside the bibliography every citation
    # it makes is invisible: the references it cites read as "never cited".
    # Methods A and B miss it when the appendix opens with a heading that is not
    # in the list ("A. Variants") and its two-column lines are too short to read
    # as prose.
    #
    # The cut is anchored to the blank line that closes the last entry, so a
    # wrapped entry is never cut in half; and it is refused when anything below
    # could still be an entry — if the number tracker lost the sequence, the rest
    # of the list is down there and dropping it would lose real references.
    if entry_count >= 5 and last_entry_idx is not None:
        end = last_entry_idx + 1
        while end < total and lines[end].strip():          # the entry's own wrap
            end += 1
        while end < total and not lines[end].strip():       # the blank run
            end += 1
        if end < total and not _numbered_refs_resume(lines, end, max_ref_seen):
            below = (_entry_start_num(ln) for ln in lines[end:])
            if not any(n > max_ref_seen for n in below if n is not None):
                return end

    return None
