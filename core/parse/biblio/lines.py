#!/usr/bin/env python3
# core/parse/biblio/lines.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bibliography line primitives: the year pattern, noise and tail lines, bibliographic-signal tests, author-year entry starts and dated-entry patterns."""

import re

try:
    import core.parse.parser_text as parser_text
    from core.parse.name_chars import LOWER, UPPER
except ImportError:  # direct execution fallback
    import parser_text
    from name_chars import LOWER, UPPER
try:
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct execution fallback
    from word_lists import any_of, word_list


# Year pattern used across author-year detection, biblio splitting, and
# reference parsing.  Exported so citation_schemes can use it without
# importing parse_manuscript.
#
# The same span of centuries the in-text side reads (authoryear.YEAR), and it has to
# be: a paper that cites "(Blackwell 1875)" — or Darwin, or Mendel — must be able to
# hold Blackwell in its bibliography.  Read as 19xx-or-20xx only, the entry carries no
# year at all, is taken for a fragment of the entry above it, and is folded back into
# it; the work then exists nowhere, and the citation of it is an orphan with no cause.
_AY_YEAR = r"(?:1[5-9]|20)\d{2}[a-z]?"


# ---------------------------------------------------------------------------
# Default format-handler hooks (shared by all format families unless
# overridden).  These are the current implementations from parse_manuscript,
# moved verbatim so that the format_handlers.Family facade can route to them.
#
# Each hook accepts an optional *meta* dict (extract metadata) so that
# format-specific overrides can inspect the source format, OCR status, etc.
# The default implementations ignore it.
# ---------------------------------------------------------------------------


def _clean_biblio_line(line: str) -> str:
    line = " ".join((line or "").split())
    line = re.sub(r"\s+([,.;:])", r"\1", line)
    line = re.sub(r"\(\s+", "(", line)
    line = re.sub(r"\s+\)", ")", line)
    # PDF extraction sometimes spaces out URLs character by character.
    line = re.sub(r"h\s*t\s*t\s*p\s*s?\s*:\s*/\s*/", "https://", line, flags=re.I)
    line = re.sub(r"w\s*w\s*w\s*\.", "www.", line, flags=re.I)
    line = re.sub(r"\b(Publisher's Note|Publisher.s Note)\b.*$", "", line).strip()
    return line


# A running header a two-column PDF interleaves between reference entries, e.g.
# "Published as a conference paper at ICLR 2021".  No real reference starts this
# way, so treating it as noise lets the boundary splitter see the period → next
# author transition it would otherwise straddle.
_RUNNING_HEADER_RE = re.compile(
    r"(?:published|accepted|submitted|under\s+review)\s+as\s+a\s+"
    r"(?:conference|workshop)\s+paper\b",
    re.IGNORECASE,
)

# "Further reading" and its kin: a heading, so no entry may swallow it.
_FURTHER_READING_RE = parser_text.further_reading_heading_re()


def _is_biblio_noise_line(line: str) -> bool:
    if not line:
        return True
    if _FURTHER_READING_RE.match(line):
        return True
    low = line.lower()
    if low in {"retracted article", "1 3", "institutional affiliations."}:
        return True
    # A standalone number is a page-footer artefact (1-2 digits for short papers,
    # 3-5 for longer ones); a real reference is never reduced to bare digits.
    if re.fullmatch(r"\d{1,5}", line):
        return True
    if _RUNNING_HEADER_RE.match(line):
        return True
    if low.startswith("publisher's note") or low.startswith("publisher.s note"):
        return True
    if low.startswith("springer nature or its licensor"):
        return True
    if low == "authors and affiliations":
        return True
    return False


def _is_biblio_tail_line(line: str) -> bool:
    low = line.lower()
    return (
        low.startswith("publisher's note")
        or low.startswith("publisher’s note")
        or low.startswith("publisher.s note")
        or low.startswith("springer nature or its licensor")
        or low == "authors and affiliations"
        or low == "how to cite this article"
        or low.startswith("how to cite this article:")
    )


# The bare initials CSE and Vancouver set after a surname — "Bedford JM", "Lachance
# M-A".  A compound forename keeps its hyphen there, so the cluster is not simply a run
# of capitals.
_INITIAL_CLUSTER = rf"[{UPPER}]{{1,4}}(?:-[{UPPER}]{{1,4}})*"


# Shared by line starts and the full-text author boundary scan. Lowercase
# particles require a capitalized surname; this is name shape, not a paper list.
_AY_NAME_PARTICLES = (
    rf"(?:(?:{any_of(word_list('name_particles', 'author_year_entries'), blank=' ')})\s+){{1,2}}"
)


# "———. 1960. …": the author printed above, repeated as a dash, then the date.
_REPEATED_AUTHOR_START_RE = re.compile(
    rf"^[—―–-]{{2,}}\.?\s*(?:\(\s*)?(?:{_AY_YEAR}|n\.\s?d\.|in press|forthcoming)", re.IGNORECASE)


# A source that says it has no year: "(n.d.)", "(in press)", "(forthcoming)", "(s.d.)".
_PAREN_UNDATED = r"\((?:n\.\s?d\.|s\.\s?d\.|in press|forthcoming)\)"


_ONE_LETTER_HEAD_RE = re.compile(
    r"^(?![AI]\s)[A-Z]\s+[A-Z][^\W\d_][\w'’.-]*(?:\s+[A-Z][^\W\d_][\w'’.-]*){0,3}\s*(?:\.\s|\()")


# A surname opens on any capital ("Østergaard", "Šimić"): read as ASCII only, the
# line is no entry start and the reference is folded into the one above it.
_CAP = rf"[{UPPER}]"
_SMALL = rf"[{LOWER}]"


def _looks_authoryear_ref_start(line: str, next_line: str = "") -> bool:
    """APA-ish reference start for non-numbered bibliographies.

    *next_line* (when provided) allows year lookahead for PDF text where the
    author names and year land on different lines."""
    if _is_biblio_noise_line(line):
        return False
    # A repeated author ("———. 1960. …") opens a new work by the author above.
    if _REPEATED_AUTHOR_START_RE.match(line):
        return True
    # Chicago NB entry start: "Surname, Firstname" — may not have the year
    # on the same line due to PDF line wrapping.
    if re.match(rf"^{_CAP}{_SMALL}+(?:[-']{_CAP}{_SMALL}+)?,\s+(?:{_CAP}\.\s+)*{_CAP}{_SMALL}", line):
        return True
    # Organizational author with period: "Clarivate. Journal Title..." or
    # "European Research Council. "Grants..."  — must contain a year.
    if re.match(
        rf"^{_CAP}[\w'.-]+(?:\s+(?:(?:of|and|the|for|in|on)\s+)*"
        rf"{_CAP}[\w'.-]+)*\.\s+[{UPPER}\"'(]",
        line,
    ):
        if re.search(rf"\b{_AY_YEAR}\b|{_PAREN_UNDATED}", line, re.IGNORECASE):
            return True
    # Skip publisher-location continuation lines: "Cambridge, MA: MIT Press, 1996."
    if re.match(rf"^{_CAP}[a-zÀ-ÿ]+,\s*[A-Z]{{2}}\b", line):
        return False
    # Year can be on the current line OR the next line (PDF line wrapping).
    year_here = re.search(
        rf"\({_AY_YEAR}\)|\b{_AY_YEAR}\b|{_PAREN_UNDATED}", line[:180], re.IGNORECASE)
    year_next = bool(next_line) and bool(
        re.search(rf"\b{_AY_YEAR}\b", next_line[:80]))
    if not year_here and not year_next:
        # Even without a year nearby, a strong author-list pattern on this
        # line signals a reference start: "Firstname Surname, Othername..."
        if re.match(rf"^{_CAP}{_SMALL}+ {_CAP}[{LOWER}'\-]+, {_CAP}", line):
            return True
        return False
    # The year gate above also applies to a lowercase particle. Require the
    # existing punctuated-initial human-author shape before reusing the ordinary
    # start check; stripping "de" from prose must not enable the Chicago shortcut.
    particle = re.match(rf"^{_AY_NAME_PARTICLES}(?={_CAP}[^\W\d_])", line)
    if particle:
        author = line[particle.end():]
        if not re.match(
            rf"^{_CAP}(?:'{_CAP})?[^\W\d_][\w'’.-]*"
            rf"(?:\s+{_CAP}[^\W\d_][\w'’.-]*){{0,3}},\s*{_CAP}\.",
            author,
        ):
            return False
        return _looks_authoryear_ref_start(author, next_line)
    if re.match(rf"^{_CAP}(?:'{_CAP})?[^\W\d_][\w'’.-]*(?:\s+{_CAP}\.)?,", line):
        return True
    if re.match(rf"^{_CAP}[^\W\d_][\w'’.-]*(?:\s+{_CAP}[^\W\d_][\w'’.-]*){{1,3}},\s*{_CAP}\.", line):
        return True
    if re.match(rf"^{_CAP}[^\W\d_][\w'’.-]*(?:\s+{_CAP}[^\W\d_][\w'’.-]*){{0,4}}\s*\(", line):
        return True
    if re.match(
        rf"^{_CAP}[^\W\d_][\w'’.-]*(?:\s+(?:of|and|the|for|in|on|{_CAP}[^\W\d_][\w'’.-]*)){{1,7}}"
        rf"\.?\s*\({_AY_YEAR}\)",
        line,
    ):
        return True
    if re.match(rf"^{_CAP}[^\W\d_][\w'’.-]*(?:\s+&\s+|\s+and\s+){_CAP}", line):
        return True
    # Chicago names an organisation and dates it bare: "World Bank. 2020. World …".
    if re.match(
        rf"^{_CAP}[^\W\d_][\w'’.-]*(?:\s+(?:of|and|the|for|in|on|{_CAP}[^\W\d_][\w'’.-]*)){{1,6}}"
        rf"\.\s+{_AY_YEAR}\.\s",
        line,
    ):
        return True
    # An author named with a one-letter word, "R Core Team. (2023)" / "R Core Team. R: …".
    # The article "A" and the pronoun "I" open titles, not authors.
    if _ONE_LETTER_HEAD_RE.match(line):
        return True
    if re.match(rf"^{_CAP}[^\W\d_][\w'’.-]*(?:,\s*{_CAP}\.)+(?:,\s*&\s*{_CAP}|,\s*{_CAP})", line):
        return True
    # CSE / Vancouver name-year, where the initials follow the surname BARE — no
    # period between them, no comma before them: "Adkins-Regan E. 1990.", "Bedford
    # JM, Mock OB, Goodman SM. 2004."  Every rule above expects the initials to be
    # punctuated ("Bedford, J. M.") and so reads that entry as prose: the whole
    # bibliography then has one recognisable start in 290 lines, and its references
    # merge into each other by the dozen.  The bare cluster is the signature — a
    # title or a venue never stands a run of capitals where a forename would go.
    # The initial of a compound forename is compound too: Marc-André is "M-A", and
    # "Lachance M-A, Burke C, …" opens a reference exactly as "Bedford JM," does.
    # Read without the hyphen, the cluster is no initial, the line is no start, and the
    # whole reference is swallowed by the entry above it.
    if re.match(rf"^{_CAP}[^\W\d_][\w'’-]*(?:[- ]{_CAP}[^\W\d_][\w'’-]*)?\s+" + _INITIAL_CLUSTER + r"[,.]", line):
        return True
    return False


def _merge_hyphen_wraps(text: str) -> str:
    return re.sub(r"([A-Za-z])-\s+([A-Za-z])", r"\1\2", text)


_PUBLISHER_RE = re.compile(
    rf"\b(?:{any_of(word_list('reference_words', 'publishers_in_author_year_lists'))})\b",
    re.IGNORECASE,
)


_REF_MARKER_RE = re.compile(r"^\s*(?:\[?\d+\]?|[\d]+[.)])\s")


def _has_biblio_signal(line: str) -> bool:
    """Anything that marks the line as part of a reference entry: a year, a DOI, a
    page range, a volume(issue), a publisher, a URL."""
    if re.search(rf"\b{_AY_YEAR}\b", line):
        return True
    if re.search(r"10\.\d{4,9}/", line):
        return True
    if re.search(r"\bpp?\.\s*\d+", line):
        return True
    if re.search(r"\b\d+\s*\(\s*\d+\s*\)\s*[:,]", line):
        return True
    if _PUBLISHER_RE.search(line):
        return True
    if re.search(r"https?://", line):
        return True
    return False


def _is_prose_like(line: str) -> bool:
    """A line is prose-like when it is long and lacks ALL bibliographic structure."""
    return len(line) > 80 and not _has_biblio_signal(line)


def _line_has_ref_marker(line: str) -> bool:
    """True when the line opens a reference: a numbered marker, or an author-year start."""
    return bool(_REF_MARKER_RE.match(line)) or _looks_authoryear_ref_start(line)


# An author-date entry dates itself right after naming its authors:
# "Winkelman, P. (2012),", "North Carolina State Board of Education (2006),".
# Nothing may come between but the names — no digits (a volume or a page range),
# no other bracket (an "(Ed.)" belongs further in).  A source with no year says so
# in the same breath ("(n.d.)"), and that is still an entry dating itself.
_AY_ENTRY_DATE = rf"(?:{_AY_YEAR}|n\.\s?d\.|s\.\s?d\.|in press|forthcoming)"
_DATED_START_RE = re.compile(rf"^[^()\d]{{1,200}}?\({_AY_ENTRY_DATE}\)", re.IGNORECASE)
_PAREN_YEAR_RE = re.compile(rf"\({_AY_ENTRY_DATE}\)", re.IGNORECASE)
