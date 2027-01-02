#!/usr/bin/env python3
# core/parse/footnote_apparatus.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Recover the numbered footnote apparatus of a manuscript (text and PDF font based)."""

from __future__ import annotations

import collections
import importlib
import re
import unicodedata

try:
    from core.parse import parser_text
except ImportError:  # direct execution fallback
    import parser_text

PAGE_BREAK = "\f"

# A footnote line: the note number, whitespace, then citation text.  A bare page
# footer / manuscript line number ("81") is just digits and never matches this.
_NOTE_START_RE = re.compile(r"^(\d{1,3})\s+(\S.*)$")
_SUBSECTION_START_RE = re.compile(r"^(\d{1,3})(?:\.\d+)+[.)]?\s+[^\W\d_]")
_SECTION_POINTER_RE = re.compile(
    r"\b(?:see(?:\s+also)?|cf\.)\s+(?:(?:sub)?sections?|§{1,2})$", re.I)
_PAREN_YEAR_RE = re.compile(r"\((19|20)\d{2}[a-z]?\)")
_BARE_NUMBER_RE = re.compile(r"^\d{1,3}$")
# Minimum run length before we trust that this really is a footnote apparatus.
_MIN_NOTES = 3

# --- font-aware footnote apparatus (law-review OSCOLA / Bluebook) ---------------
#
# A law review carries no end bibliography: its sources ARE its numbered footnotes, and
# the in-text marker is the note number (a tiny raised digit).  The text-based scan above
# does not lift them — krishnamurthy numbers notes "230." (a period the note-start regex
# rejects) and GroJIL drops a note number onto its own line — and relaxing it to "N." on
# the raw text would swallow section headings ("1. Introduction") whole.
#
# The footnote apparatus is set in a smaller font than the body (body 11pt, note text
# ~9pt, note number ~6pt), so reading it off the small-font spans isolates it cleanly:
# section headings are body-size and never appear.  A note starts at "N", "N." or "N)"
# (the text may wrap to the next small-font line); the run must be sequential from 1 and
# citation-like, so a stray small-font run (captions, affiliations) never triggers it.
_FONT_MIN_NOTES = 8
_NOTE_START_RELAXED_RE = re.compile(r"^(\d{1,3})[.)]?\s*(.*)$")
# The signals of a legal citation apparatus — cross-references between the notes
# (id./ibid/supra/(n N)), case names (v.), pinpoints and reporter forms.  An author-year
# article's occasional explanatory footnote carries none of these, so requiring a good
# fraction of the notes to show one tells a real footnote apparatus (GroJIL 55%,
# krishnamurthy 74%) from a handful of explanatory notes (icae138 18%).
_APPARATUS_SIGNAL_RE = re.compile(
    r"\bsupra\b|\bibid\b|\bid\.|\(n\s*\d|\bv\.\s|§|\bat\s+\d|\bparas?\b|\bart\b|\bcf\b"
    r"|\breprinted\b|,\s*\d{1,4}\s*\(", re.I)
# Text-only author-year notes need more than a parenthesised year: require an
# author-initial lead and a publication/volume/year tail. This admits journal
# references whose sparse fields are not recognized by the shared classifier.
_TEXT_AUTHOR_JOURNAL_RE = re.compile(
    r"^\s*[A-ZÀ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+,\s+[A-Z]\."
    r".+\.\s+[A-Z][A-Za-zÀ-ÖØ-öø-ÿ&.'’/-]*"
    r"(?:\s+[A-Za-zÀ-ÖØ-öø-ÿ&.'’/-]+){0,6}\s+"
    r"\d{1,4}(?:,\s*\d{1,5}(?:[-–]\d{1,5})?)?\s+"
    r"\((?:19|20)\d{2}[a-z]?\)",
)
_APPARATUS_MIN_FRACTION = 0.4


def _resolve_parsing_common():
    try:
        return importlib.import_module("core.parse.parsing_common")
    except ImportError:
        return importlib.import_module("parsing_common")


def _text_note_has_citation_evidence(text: str, parsing_common) -> bool:
    """Return whether one text-derived note has positive source structure.

    A year alone is common in ordinary prose. Keep the established legal-note
    signals, and otherwise require the shared reference parser to identify a
    source-like type with evidence or an explicit external identifier.
    """
    if _APPARATUS_SIGNAL_RE.search(text) or _TEXT_AUTHOR_JOURNAL_RE.search(text):
        return True
    ref = parsing_common._make_reference(1, text)
    if any(ref.get(field) for field in ("doi", "isbn", "issn", "url")):
        return True
    return (
        ref.get("source_kind") in {"article_like", "book_like"}
        and ref.get("source_type_confidence") in {"medium", "high"}
        and bool(ref.get("source_type_evidence"))
    )


def _note_continues_at_subsection(first_line: str) -> bool:
    """Use only the opening line: a DOI below a heading may belong to body prose."""
    if _SECTION_POINTER_RE.search(first_line):
        return True
    if not _PAREN_YEAR_RE.search(first_line):
        return False
    pc = _resolve_parsing_common()
    return bool(
        pc._closed_source_author_head_end(first_line)
        or pc._VANCOUVER_SINGLE_TERMINAL_INITIAL_HEAD_RE.match(first_line)
        or pc._VANCOUVER_TERMINAL_INITIAL_HEAD_RE.match(first_line)
    )


def extract_footnote_references(text: str) -> dict[int, str] | None:
    """Recover numbered footnotes from ``\\f``-delimited page text.

    Returns ``{n: citation_text}`` for a sequential run starting at 1 only when
    enough notes show positive citation/source evidence.  Continuation lines (a
    wrapped footnote) are joined; the current note is closed at each page boundary
    so it can never absorb the next page's body text.  This evidence gate keeps
    numbered prose with years or section numbers from becoming a note apparatus.

    A numbered list that runs on under a bibliography heading is the reference list,
    not notes: footnotes sit at the foot of the page that cites them, before the
    heading.  Where the numbered lines after the heading and a run of notes before it
    cannot be told apart, the document is refused naming both readings."""
    if PAGE_BREAK not in text:
        return None
    notes: dict[int, str] = {}
    expected = 1
    cur: list | None = None
    heading_re = parser_text.bibliography_heading_re()
    heading_page: int | None = None
    opened_after_heading: dict[int, int] = {}  # note number -> page it opens on
    for page_index, page in enumerate(text.split(PAGE_BREAK)):
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            if heading_re.match(line):
                if heading_page is None:
                    heading_page = page_index
                if cur:
                    notes[cur[0]] = cur[1].strip()
                    cur = None
                continue
            m = _NOTE_START_RE.match(line)
            if m and int(m.group(1)) == expected:
                if heading_page is not None:
                    opened_after_heading[expected] = page_index
                if cur:
                    notes[cur[0]] = cur[1].strip()
                    cur = None
                # A parent heading followed by its numbered subsection belongs
                # to the body, even if the prose below contains a DOI or URL.
                if index + 1 < len(lines) and not line.endswith((".", "?", "!", ";")):
                    child = _SUBSECTION_START_RE.match(lines[index + 1])
                    if (child and child.group(1) == m.group(1)
                            and not _note_continues_at_subsection(m.group(2))):
                        continue
                cur = [expected, m.group(2)]
                expected += 1
            elif cur is not None and not _BARE_NUMBER_RE.match(line):
                cur[1] += " " + line
        if cur:  # a footnote never wraps across a page boundary
            notes[cur[0]] = cur[1].strip()
            cur = None
    if len(notes) < _MIN_NOTES:
        return None
    listed = {n: pg for n, pg in opened_after_heading.items() if n in notes}
    if len(listed) >= _MIN_NOTES:
        before = len(notes) - len(listed)
        if before < _MIN_NOTES:
            return None  # the reference list, with at most a stray body line before it
        if any(pg > heading_page for pg in listed.values()):
            raise ValueError(
                f"the numbered lines of this document read both as page-bottom footnotes "
                f"({before} notes before the bibliography heading) and as a numbered "
                f"reference list ({len(listed)} entries after it, running on past the "
                f"heading's page), and nothing in the layout tells them apart; supply a "
                f"copy with one reading, for example the reference list as plain text")
    parsing_common = _resolve_parsing_common()
    apparatus = sum(
        1 for note_text in notes.values()
        if _text_note_has_citation_evidence(note_text, parsing_common)
    )
    if apparatus < _APPARATUS_MIN_FRACTION * len(notes):
        return None
    return notes


def _page_footnote_lines(page_dict, body_size: float) -> list[str]:
    """The small-font (footnote) lines of one page, in reading order.

    A line is footnote material when its dominant font size sits a step below the body
    size — which excludes the body and its section headings.  The tiny raised note
    number and the note text are different spans of the same line, so joining the line's
    spans keeps "230" together with the citation it opens.

    A page with essentially no body text is front matter — a small-font table of
    contents or abstract, whose numbered TOC entries ("1. Physical Disconnection 2386")
    would otherwise be read as the first footnotes.  Footnotes only ever sit beneath a
    page's body, so a page that is all small font carries no footnotes and is skipped."""
    small_lines: list[str] = []
    small_chars = big_chars = 0
    for block in page_dict.get("blocks", ()):
        for line in block.get("lines", ()):
            by_size: dict[float, int] = collections.defaultdict(int)
            texts: list[str] = []
            for span in line.get("spans", ()):
                t = span.get("text", "")
                texts.append(t)
                if t.strip():
                    by_size[round(span.get("size", 0.0), 1)] += len(t.strip())
            if not by_size:
                continue
            dominant = max(by_size, key=lambda z: by_size[z])
            n = sum(by_size.values())
            if dominant <= body_size - 0.75:
                small_chars += n
                joined = "".join(texts).strip()
                if joined:
                    small_lines.append(joined)
            else:
                big_chars += n
    if big_chars < 0.08 * (small_chars + big_chars):
        return []
    return small_lines


def _segment_font_notes(page_lines: list[list[str]]) -> dict[int, str] | None:
    """Reconstruct ``{n: text}`` from per-page small-font lines.

    The run must be sequential from 1 (a note number that wraps onto its own line opens
    an empty note the next lines fill), a note never wraps across a page boundary, and a
    majority of the notes must read like citations — a year or a legal signal — so a
    small-font run that is not a footnote apparatus is rejected."""
    notes: dict[int, str] = {}
    expected = 1
    cur: list | None = None
    for lines in page_lines:
        for line in lines:
            m = _NOTE_START_RELAXED_RE.match(line)
            if m and int(m.group(1)) == expected:
                if cur:
                    notes[cur[0]] = cur[1].strip()
                cur = [expected, m.group(2)]
                expected += 1
            elif cur is not None and not _BARE_NUMBER_RE.match(line):
                cur[1] += " " + line
        if cur:  # a footnote never wraps across a page boundary
            notes[cur[0]] = cur[1].strip()
            cur = None
    if len(notes) < _FONT_MIN_NOTES:
        return None
    apparatus = sum(1 for t in notes.values() if _APPARATUS_SIGNAL_RE.search(t))
    if apparatus < _APPARATUS_MIN_FRACTION * len(notes):
        return None
    return notes


def extract_footnote_references_from_pdf(path: str) -> dict[int, str] | None:
    """Recover a law review's numbered footnote apparatus off the PDF's font sizes.

    A last resort for the footnote papers the text scan cannot lift: it reads the
    small-font footnote text directly, so the note format (``73`` vs ``230.``) and a note
    number wrapped onto its own line stop mattering, and section headings — set in the
    body font — never intrude.  Returns ``{n: citation_text}`` or ``None``."""
    try:
        import pymupdf as fitz
    except ImportError:
        return None
    try:
        doc = fitz.open(path)
    except Exception:
        return None
    try:
        sizes: dict[float, int] = collections.defaultdict(int)
        page_dicts = []
        for page in doc:
            try:
                pd = page.get_text("dict")
            except Exception:
                pd = {"blocks": ()}
            page_dicts.append(pd)
            for block in pd.get("blocks", ()):
                for line in block.get("lines", ()):
                    for span in line.get("spans", ()):
                        t = span.get("text", "")
                        if t.strip():
                            sizes[round(span.get("size", 0.0), 1)] += len(t.strip())
        if not sizes:
            return None
        body_size = max(sizes, key=lambda z: sizes[z])
        page_lines = [_page_footnote_lines(pd, body_size) for pd in page_dicts]
    finally:
        try:
            doc.close()
        except Exception:
            pass
    return {n: _normalize_pdf_note_text(t)
            for n, t in (_segment_font_notes(page_lines) or {}).items()}


def _normalize_pdf_note_text(text: str) -> str:
    """Give font-read notes the cleanup the text extractor already performs.

    `extract_footnote_references_from_pdf` reads glyphs straight off the page, so
    it never passes through `extractors.pdf.postprocess` and gets none of what
    lives there.  Two artefacts survive into the notes and then into everything
    derived from them: typographic ligatures ("ﬁles", "brieﬂy", "reﬂects"), and a
    word split across two lines keeping both the justification hyphen and the
    space that replaced the newline ("trans- boundary", "Fragmenta- tion",
    ".../re- source/blob/...").  A title carrying either does not match on
    lookup, and a URL carrying either resolves to a host or path that does not
    exist — which is how one law-review paper produced 39 damaged references and
    a fistful of 404s.

    Requiring a letter on both sides is the rule `_dehyphenate` already uses for
    body text: it rejoins a split word while leaving "…/northern-ontario- 1101895"
    alone, where the hyphen belongs to the slug and the continuation is a number.
    """
    from core.parse.extractors.pdf import _normalize_ligatures, _strip_soft_hyphens
    out = _strip_soft_hyphens(unicodedata.normalize("NFC", text or ""))
    return re.sub(r"([A-Za-z])-\s+([a-z])", r"\1\2", _normalize_ligatures(out))
