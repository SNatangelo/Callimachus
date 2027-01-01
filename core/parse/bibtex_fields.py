# core/parse/bibtex_fields.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Read fields from one closed, single-entry BibTeX literal."""

from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class _BibTeXValue:
    parts: tuple[str, ...]
    kinds: tuple[str, ...]


# OpenReview citation keys encode umlauts as `\\"u`; braces remain structural
# everywhere else in the BibTeX entry.
_TEX_DIAERESIS_KEY_GROUP = re.compile(r'\{\\"[A-Za-z]\}')


def _delimited_value(
    text: str, index: int, opener: str, closer: str,
) -> tuple[str, int] | None:
    if opener == closer:
        start = index + 1
        index += 1
        brace_depth = 0
        while index < len(text):
            char = text[index]
            if char == "\\":
                index += 2
                continue
            if char == "{":
                brace_depth += 1
            elif char == "}":
                if brace_depth == 0:
                    return None
                brace_depth -= 1
            elif char == closer and brace_depth == 0:
                return text[start:index], index + 1
            index += 1
        return None

    depth = 1
    start = index + 1
    index += 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return text[start:index], index + 1
        index += 1
    return None


def _value(
    text: str, index: int, entry_close: str,
) -> tuple[_BibTeXValue, int] | None:
    parts = []
    kinds = []
    while True:
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            return None

        if text[index] == "{":
            parsed = _delimited_value(text, index, "{", "}")
            kind = "braced"
        elif text[index] == '"':
            parsed = _delimited_value(text, index, '"', '"')
            kind = "quoted"
        else:
            start = index
            while index < len(text):
                char = text[index]
                if char.isspace() or char in {",", "#", ")", "}"}:
                    break
                if char in {'{', '"'}:
                    return None
                index += 1
            if index == start:
                return None
            parsed = (text[start:index], index)
            kind = "bare"

        if parsed is None:
            return None
        part, index = parsed
        parts.append(part)
        kinds.append(kind)

        while index < len(text) and text[index].isspace():
            index += 1
        if index < len(text) and text[index] == "#":
            index += 1
            continue
        if index < len(text) and text[index] in {",", entry_close}:
            return _BibTeXValue(tuple(parts), tuple(kinds)), index
        return None


def _read_closed_bibtex_fields(text: str) -> dict[str, _BibTeXValue] | None:
    """Read one complete BibTeX entry while preserving literal and bare values."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    entry = re.match(r"@\s*([A-Za-z][A-Za-z0-9_-]*)\s*([({])", text)
    if not entry:
        return None
    if entry.group(1).casefold() in {"comment", "string", "preamble"}:
        return None

    entry_open = entry.group(2)
    entry_close = "}" if entry_open == "{" else ")"
    key_start = entry.end()
    index = key_start
    while index < len(text) and text[index] != ",":
        if text[index] == "{":
            group = _TEX_DIAERESIS_KEY_GROUP.match(text, index)
            if group is None:
                return None
            index = group.end()
            continue
        if text[index] in "{}()@%":
            return None
        index += 1
    if index >= len(text) or not text[key_start:index].strip():
        return None
    index += 1
    fields: dict[str, _BibTeXValue] = {}

    while index < len(text):
        while index < len(text) and (text[index].isspace() or text[index] == ","):
            index += 1
        if index >= len(text):
            return None
        if text[index] == entry_close:
            return fields if not text[index + 1:].strip() else None

        field = re.match(r"[A-Za-z][A-Za-z0-9_-]*", text[index:])
        if not field:
            return None
        name = field.group(0).casefold()
        index += field.end()
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text) or text[index] != "=" or name in fields:
            return None

        parsed = _value(text, index + 1, entry_close)
        if parsed is None:
            return None
        field_value, index = parsed
        fields[name] = field_value
        if text[index] == ",":
            index += 1
        elif text[index] == entry_close:
            return fields if not text[index + 1:].strip() else None
        else:
            return None

    return None
