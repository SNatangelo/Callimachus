#!/usr/bin/env python3
# core/parse/biblio/scoped.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Scoped bibliographies: per-section reference lists split out of the manuscript body."""

import re

try:
    import core.parse.parser_text as parser_text
except ImportError:  # direct execution fallback
    import parser_text

try:
    from core.parse.provenance.markers import (
        STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        STRUCTURAL_TABLE_SENTINEL,
    )
except ImportError:  # direct execution fallback
    from provenance.markers import (
        STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL,
        STRUCTURAL_TABLE_SENTINEL,
    )

try:
    from core.parse.layout.labels import (
        _LAYOUT_CONNECTORS, _looks_like_layout_label,
    )
except ImportError:  # direct execution fallback
    from layout.labels import (
        _LAYOUT_CONNECTORS, _looks_like_layout_label,
    )

from .numbering import (
    _NUM_MARKER, _entry_num,
)
from .boundary import (
    _find_biblio_end_index,
)
from .headings import (
    _region_has_bibliography_entry, _select_biblio_heading_index,
)


_SCOPED_BIBLIOGRAPHY_HEADING_RE = re.compile(
    r"^(?:(?P<section>(?:\d+|[A-Z])(?:\.\d+)+)[.)]?\s+)?"
    r"(?:references|bibliography|works\s+cited)\s+for\s+"
    r"(?P<kind>chapter|appendix)\s+"
    r"(?P<label>[A-Z]+|\d+|[IVXLCDM]+)\s*[:.]?$",
    re.IGNORECASE,
)
_SCOPED_SECTION_HEADING_RE = re.compile(
    r"^\s*(?P<section>(?:\d+|[A-Z])(?:\.\d+)+)[.)]?\s+"
    r"(?P<title>\S(?:.*\S)?)\s*$",
)
_EXPLICIT_SCOPE_HEADING_RE = re.compile(
    r"^\s*(?P<kind>chapter|chap\.?|appendix)\s+"
    r"(?P<label>[A-Z]+|\d+|[IVXLCDM]+)\b",
    re.IGNORECASE,
)
_SCOPED_DATE_CONTINUATION_RE = re.compile(
    r"^(?:january|february|march|april|may|june|july|august|september|"
    r"october|november|december)\s*(?:19|20)\d{2}[a-z]?[.,;:]?$",
    re.IGNORECASE,
)


def _scope_key(kind: str, label: str) -> str:
    normalized = label.strip().upper()
    if kind.casefold() == "chapter" and normalized.isdigit():
        normalized = str(int(normalized))
    return f"{kind.casefold()}:{normalized}"


def _scoped_bibliography_heading(lines: list[str], index: int) -> dict | None:
    line = lines[index].strip()
    match = _SCOPED_BIBLIOGRAPHY_HEADING_RE.fullmatch(line)
    consumed = 1
    section = match.group("section") if match else None
    if match is None and index + 1 < len(lines):
        prefix = re.fullmatch(r"(?P<section>(?:\d+|[A-Z])(?:\.\d+)+)[.)]?\s*", line)
        continuation = _SCOPED_BIBLIOGRAPHY_HEADING_RE.fullmatch(
            lines[index + 1].strip(),
        )
        if prefix and continuation:
            match = continuation
            section = prefix.group("section")
            consumed = 2
    if match is None:
        return None
    kind = match.group("kind").casefold()
    label = match.group("label")
    key = _scope_key(kind, label)
    if section:
        first = section.split(".", 1)[0].upper()
        if kind == "chapter" and label.isdigit() and first != str(int(label)):
            return None
        if kind == "appendix" and label.isalpha() and first != label.upper():
            return None
    return {
        "scope": key,
        "kind": kind,
        "label": label,
        "section": section,
        "start_line": index,
        "content_line": index + consumed,
        "heading_lines": consumed,
    }


def _explicit_scope_heading(line: str) -> str | None:
    if (
        STRUCTURAL_TABLE_SENTINEL in line
        or STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL in line
    ):
        return None
    match = _EXPLICIT_SCOPE_HEADING_RE.match(line)
    if not match:
        return None
    title = line[match.end():].strip()
    if (
        title.endswith((".", "!", "?", ";"))
        or re.search(r"\[[^\]]+\]|\b(?:19|20)\d{2}[a-z]?\b", title, re.I)
    ):
        return None
    kind = "appendix" if match.group("kind").casefold() == "appendix" else "chapter"
    return _scope_key(kind, match.group("label"))


def _numbered_section_heading(line: str) -> tuple[str, str] | None:
    match = _SCOPED_SECTION_HEADING_RE.fullmatch(line)
    if not match or not _looks_like_layout_label(line):
        return None
    return match.group("section"), match.group("title")


def _root_numbered_scope_heading(line: str) -> str | None:
    """Return a chapter scope from a bare-numbered, title-like first-level heading."""
    if (
        STRUCTURAL_TABLE_SENTINEL in line
        or STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL in line
    ):
        return None
    match = re.fullmatch(
        r"\s*(?P<label>\d{1,3})\s+(?P<title>\S(?:.*\S)?)\s*",
        line,
    )
    if not match:
        return None
    label = match.group("label")
    title = match.group("title").strip()
    if title.endswith((".", "!", "?", ":", ";")):
        return None
    if re.search(r"\[[^\]]+\]|\b(?:19|20)\d{2}[a-z]?\b", title, re.I):
        return None
    words = re.findall(r"[A-Za-zÀ-ÿ]+", title)
    if not words or not all(
        word.lower() in _LAYOUT_CONNECTORS
        or word[:1].isupper()
        or word.isupper()
        for word in words
    ):
        return None
    return _scope_key("chapter", label)


def _scoped_list_boundary(
    lines: list[str], heading: dict, start: int,
) -> int:
    section = heading.get("section")
    scope_major = heading["label"].upper()
    scope_depth = len(section.split(".")) if section else None
    for index in range(start, len(lines)):
        if _scoped_bibliography_heading(lines, index) is not None:
            return index
        if parser_text.bibliography_heading_re().fullmatch(lines[index].strip()):
            return index
        explicit = _explicit_scope_heading(lines[index])
        if explicit is not None:
            return index
        root_scope = _root_numbered_scope_heading(lines[index])
        if root_scope is not None and root_scope != heading["scope"]:
            return index
        numbered = _numbered_section_heading(lines[index])
        if numbered is not None:
            candidate_section, _title = numbered
            major = candidate_section.split(".", 1)[0].upper()
            candidate_depth = len(candidate_section.split("."))
            if major != scope_major or scope_depth is None or candidate_depth <= scope_depth:
                return index
        stripped = lines[index].strip().casefold().rstrip(":.")
        if stripped in parser_text._POST_BIBLIO_HEADINGS:
            return index
    return len(lines)


def _split_scoped_bibliographies(text: str) -> tuple[str, str, dict, list[dict]] | None:
    """Extract multiple explicitly chapter-scoped, locally numbered lists.

    This deliberately requires several distinct, explicit scope identifiers and
    a numbered entry spine in each list.  Ordinary single end bibliographies
    continue through the established split path.
    """
    lines = text.split("\n")
    headings = []
    index = 0
    while index < len(lines):
        heading = _scoped_bibliography_heading(lines, index)
        if heading is None:
            index += 1
            continue
        headings.append(heading)
        index += heading["heading_lines"]
    if len({heading["scope"] for heading in headings}) < 2:
        return None
    blocks: list[dict] = []
    removed: list[tuple[int, int]] = []
    for heading in headings:
        start = heading["content_line"]
        end = _scoped_list_boundary(lines, heading, start)
        content_lines = lines[start:end]
        block_text = "\n".join(content_lines).strip("\n")
        entry_matches = list(re.finditer(r"(?m)^\s*" + _NUM_MARKER, block_text))
        if not entry_matches:
            return None
        first = _entry_num(entry_matches[0])
        if first > 20:
            return None
        blocks.append({
            "scope": heading["scope"],
            "kind": heading["kind"],
            "label": heading["label"],
            "section": heading["section"],
            "text": block_text,
        })
        removed.append((heading["start_line"], end))
    if len({block["scope"] for block in blocks}) < 2:
        return None
    body_lines = list(lines)
    for start, end in removed:
        for index in range(start, end):
            body_lines[index] = ""
    # A trailing document-wide list is not part of the last chapter's scope.
    # Retain its sources independently, without inventing chapter ownership for
    # its local labels. Keep line positions intact for sentence provenance.
    global_heading = _select_biblio_heading_index(body_lines)
    if global_heading is not None and global_heading >= max(end for _, end in removed):
        start = global_heading + 1
        global_lines = body_lines[start:]
        if _region_has_bibliography_entry(global_lines):
            end_offset = _find_biblio_end_index(global_lines)
            end = start + end_offset if end_offset is not None else len(lines)
            blocks.append({
                "scope": None,
                "kind": "document",
                "label": None,
                "heading": body_lines[global_heading],
                "section": None,
                "text": "\n".join(body_lines[start:end]).strip("\n"),
            })
            for index in range(global_heading, end):
                body_lines[index] = ""
    body = "\n".join(body_lines)
    biblio = "\n\n".join(block["text"] for block in blocks)
    first_line = min(start for start, _ in removed)
    debug = {
        "cut_line_index": first_line,
        "total_lines": len(lines),
        "context": "Multiple explicitly scoped chapter/appendix reference lists.",
    }
    return body, biblio, debug, blocks
