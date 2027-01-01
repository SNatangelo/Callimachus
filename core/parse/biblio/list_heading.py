#!/usr/bin/env python3
# core/parse/biblio/list_heading.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Whether a line heads a reference list: "References", "References for Appendix A"."""

import re

try:
    import core.parse.parser_text as parser_text
except ImportError:  # direct execution fallback
    import parser_text
try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list


def _any_of(terms) -> str:
    return "|".join(re.escape(term).replace(r"\ ", r"\s+")
                    for term in sorted(terms, key=len, reverse=True))


# A references heading is the whole line: the name of the list, alone or with the part of
# the document it belongs to ("References for Appendix A", "Chapter 1 references").  Words
# that also head something else ("Sources", "Literatur") count only with that part.
_GENERIC_WORDS = set(word_list("section_headings", "generic_bibliography_words"))
_LIST_NAME = _any_of({*parser_text.BIBLIOGRAPHY_HEADINGS,
                      *word_list("section_headings", "bibliography_alone_on_a_line")} - _GENERIC_WORDS)
_PART = (
    r"(?:(?:online|web|supplementary|supplemental)\s+)?"
    rf"(?:{_any_of(word_list('section_headings', 'parts_with_their_own_bibliography'))})")
_PART_LABEL = r"\s+(?:\d{1,3}(?:\.\d{1,3}){0,3}|[ivxlc]{1,7}|[a-z])"
_LINK = (
    r"(?:\s*[:.,–—-]\s*|\s*[(\[]\s*|\s+)"
    r"(?:(?:for|of|from|in|to|the|per|del|dello|della|degli|delle|di|il|la|le|al|alla|zu|zum|zur|für|des|der"
    r"|den|das|du|de|pour|para|el)\s+|(?:dell|all|l|d)['’]\s*){0,3}")
_JOIN = r"(?:\s*[:.,–—-]\s*|\s+)"
_GENERIC = _any_of(_GENERIC_WORDS)
_LIST_HEADING_RE = re.compile(
    rf"(?:{_LIST_NAME})(?:{_LINK}{_PART}(?:{_PART_LABEL})?[)\]]?)?"
    rf"|{_PART}(?:{_PART_LABEL})?{_JOIN}(?:{_LIST_NAME})"
    rf"|(?:{_GENERIC}){_LINK}{_PART}{_PART_LABEL}[)\]]?"
    rf"|{_PART}{_PART_LABEL}{_JOIN}(?:{_GENERIC})", re.I)
# The title of a single reference; it is also the title of many table columns, so it is never
# enough to find a list (see reference_list_notices._refuse_a_lone_reference).
_ONE_REFERENCE_RE = re.compile(
    r"(?:bibliographic\s+)?reference|riferimento(?:\s+bibliografico)?|référence(?:\s+bibliographique)?"
    r"|referencia(?:\s+bibliográfica)?|referência(?:\s+bibliográfica)?", re.I)
# Titles of a list of works that is not the bibliography.  They never cut or stop a document:
# see reference_list_notices._other_lists.
_INCLUDED = (r"(?:included\s+studies"
             r"|studies\s+included\s+in\s+(?:the|this)\s+(?:(?:systematic\s+)?review|meta-analysis))")
_OTHER_LIST_RE = re.compile(
    rf"(?:(?:further|suggested|recommended)\s+readings?|(?:key|additional)\s+references"
    rf"|(?:supplementary\s+)?sources|(?:references\s+to\s+(?:the\s+)?)?{_INCLUDED})"
    r"(?:\s*\(\s*n\s*=\s*\d{1,4}\s*\))?", re.I)
_SECTION_NUMBER_RE = re.compile(r"(?:\d+(?:\.\d+)*|[A-Z](?:\.\d+)+)[.)]?\s+(?=\S)")


def has_section_number(heading: str) -> bool:
    return bool(_SECTION_NUMBER_RE.match(re.sub(r"^[\W_]+", "", heading)))


def _heading_text(line: str) -> str:
    """The words of the heading, without marks and section number; "" when it cannot be one."""
    if len(line) > 100:
        return ""
    text = _SECTION_NUMBER_RE.sub("", re.sub(r"^[\W_]+", "", line), count=1)
    text = re.sub(r"[\s:.*_#]+$", "", text)
    return text if text[:1].isupper() else ""


def is_list_heading(line: str) -> bool:
    return bool(_LIST_HEADING_RE.fullmatch(_heading_text(line)))


def is_other_list_heading(line: str) -> bool:
    return bool(_OTHER_LIST_RE.fullmatch(_heading_text(line)))


def is_plain_heading(line: str) -> bool:
    """A short line that reads as a title: whatever it names, the section above it ends there."""
    text = _heading_text(line)
    return bool(text) and len(text.split()) <= 8 and not line.rstrip(" *_#").endswith((".", ",", ";", "?", "!"))


def is_one_reference_heading(line: str) -> bool:
    return bool(_ONE_REFERENCE_RE.fullmatch(_heading_text(line)))
