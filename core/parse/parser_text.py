#!/usr/bin/env python3
# core/parse/parser_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared prose-level parser knobs."""

from __future__ import annotations

import re
try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list


PROTECTED_ABBREVIATIONS = word_list("manuscript_words", "abbreviations_inside_a_sentence")

# Section-heading words that mark the start of a reference list (multilingual,
# loaded from config/bibliography_headings.json — edit there, not here).
BIBLIOGRAPHY_HEADINGS = tuple(
    heading.lower() for heading in word_list("bibliography_headings", "bibliography_headings"))


def _heading_re(headings: tuple[str, ...], *, numbered: bool = False) -> re.Pattern:
    alt = "|".join(re.escape(h).replace(r"\ ", r"\s+") for h in headings)
    section_number = r"(?:\d+(?:\.\d+)*\.?\s+)?" if numbered else ""
    return re.compile(
        r"(?im)^\s*[\W_]{0,3}" + section_number
        + r"(?:" + alt + r")\s*[:.]?\s*$"
    )


def bibliography_heading_re() -> re.Pattern:
    """A line that is a bibliography heading: any BIBLIOGRAPHY_HEADINGS entry,
    tolerating a leading section-marker glyph ("■References"), an anchored
    numeric section label ("8.1 References"), and a trailing ':'/'.'. Shared by
    bibliography splitters so heading recognition has one source of truth."""
    return _heading_re(BIBLIOGRAPHY_HEADINGS, numbered=True)


# The heading of the SECOND list some publishers print after the references —
# recommended works the authors never cite (config/bibliography_headings.json).
FURTHER_READING_HEADINGS = tuple(
    heading.lower() for heading in word_list("bibliography_headings", "further_reading_headings"))


def further_reading_heading_re() -> re.Pattern:
    return _heading_re(FURTHER_READING_HEADINGS)

# Section headings that signal the END of a bibliography region.
# Bilingual (English + Italian).  Used by _find_biblio_end_index().
_POST_BIBLIO_HEADINGS = frozenset(word_list("section_headings", "after_bibliography"))

# Regex for appendix-variant prefixes ("Appendix A", "Appendix B. Results", etc.).
# Used by _find_biblio_end_index() as a supplement to _POST_BIBLIO_HEADINGS exact match.
_APPENDIX_PREFIX_RE = re.compile(r"^appendix\b", re.IGNORECASE)
