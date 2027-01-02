#!/usr/bin/env python3
# core/parse/extractors/tex_bib.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reader of BibTeX ``.bib`` files for the LaTeX extractor.

Each entry is rendered as one line of bibliography text, and the fields that can
be taken literally (year, title, byline, venue) are carried beside it for the
parse step to trust.
"""

from __future__ import annotations

import re
import unicodedata

try:
    from core.parse.bibtex_fields import (
        _BibTeXValue, _delimited_value, _read_closed_bibtex_fields,
    )
    from core.parse.extractors.tex_accents import decode_tex_accents
    from core.parse.extractors.text_decode import read_tex_source
except ImportError:  # pragma: no cover - standalone execution
    from bibtex_fields import (
        _BibTeXValue, _delimited_value, _read_closed_bibtex_fields,
    )
    from tex_accents import decode_tex_accents
    from text_decode import read_tex_source

# Fields whose text is an address, not prose: ``\~`` in a URL is not an accent.
_VERBATIM_FIELDS = frozenset({"doi", "url", "eprint", "file", "isbn", "issn"})
_BIB_ENTRY_START_RE = re.compile(r"@\s*([A-Za-z][A-Za-z0-9_-]*)\s*([({])")
_BIBTEX_ACCENTS = {
    "`": "\u0300", "'": "\u0301", "^": "\u0302", "~": "\u0303",
    "=": "\u0304", "u": "\u0306", ".": "\u0307", '"': "\u0308",
    "r": "\u030a", "H": "\u030b", "v": "\u030c", "c": "\u0327",
    "k": "\u0328",
}
_GROUPED_BIBTEX_ACCENT_RE = re.compile(
    r"\{\\([" + re.escape("".join(_BIBTEX_ACCENTS)) + r"])"
    r"(?:\{([A-Za-z])\}|(?:(?<![A-Za-z])|\s+)([A-Za-z]))\}"
)


_FIELD_NAME_RE = re.compile(r"(\w+)\s*=\s*")
# The value shapes read when braces do not balance: one level, quoted, bare.
_SHALLOW_VALUE_RE = re.compile(
    r"\{((?:[^{}]|\{[^{}]*\})*)\}|\"((?:[^\"\\]|\\.)*)\"|(\w+)"
)
_NEXT_ENTRY_RE = re.compile(r"^[ \t]*@\w+\s*[({]", re.MULTILINE)
_TEX_DASH_RE = re.compile(r"\\text(en|em)dash(?![A-Za-z])(?:\{\}|\s+)?")
# A plain biblatex date; ranges and uncertain dates are left alone.
_BIBLATEX_DATE_RE = re.compile(r"([0-9]{4})(?:-[0-9]{2}(?:-[0-9]{2})?)?")


def _balanced_value(text: str, index: int) -> tuple[str, int] | None:
    """The braced or quoted value at *index*, braces balanced at any depth.

    It never runs into the next entry: a brace still open there is a broken one."""
    closer = {"{": "}", '"': '"'}.get(text[index:index + 1])
    if closer is None:
        return None
    following = _NEXT_ENTRY_RE.search(text, index)
    stop = following.start() if following else len(text)
    value = _delimited_value(text[index:stop], 0, text[index], closer)
    return None if value is None else (value[0], index + value[1])


def _plain_tex(text: str) -> str:
    """Accents and the dashes Zotero writes as macros, as the characters they print."""
    text = decode_tex_accents(text)
    return _TEX_DASH_RE.sub(lambda m: "\u2013" if m[1] == "en" else "\u2014", text)


def _bib_field_values(block: str):
    """Yield ``(name, value, deep)``; *deep* marks a value only the balanced
    scan reads whole."""
    index = 0
    while field := _FIELD_NAME_RE.search(block, index):
        start = field.end()
        shallow = _SHALLOW_VALUE_RE.match(block, start)
        balanced = _balanced_value(block, start)
        if balanced:
            value, index = balanced
            deep = shallow is None or shallow.end() != index
        elif shallow:
            value = shallow[1] or shallow[2] or shallow[3] or ""
            index, deep = shallow.end(), False
        else:
            index = field.start() + 1
            continue
        yield field[1].lower(), value, deep


def _read_biblatex_names(fields: dict, closed_fields: dict | None) -> None:
    """Read ``date`` and ``journaltitle`` where the BibTeX field is absent."""
    date = _BIBLATEX_DATE_RE.fullmatch(fields.get("date", ""))
    if date and not fields.get("year"):
        fields["year"] = date[1]
    if fields.get("journaltitle") and not fields.get("journal"):
        fields["journal"] = fields["journaltitle"]
    if closed_fields is None:
        return
    if "journaltitle" in closed_fields and "journal" not in closed_fields:
        closed_fields["journal"] = closed_fields.pop("journaltitle")
    literal = closed_fields.get("date")
    if literal and len(literal.parts) == 1 and "year" not in closed_fields:
        date = _BIBLATEX_DATE_RE.fullmatch(literal.parts[0].strip())
        if date:
            del closed_fields["date"]
            closed_fields["year"] = _BibTeXValue((date[1],), literal.kinds)


def _top_level_bibtex_entry_starts(text: str) -> set[int]:
    """Find entry starts outside comments and other entries for metadata only."""
    starts = set()
    i = 0
    while i < len(text):
        if text[i] == "%":
            newline = text.find("\n", i)
            i = len(text) if newline < 0 else newline + 1
            continue
        match = _BIB_ENTRY_START_RE.match(text, i)
        if not match:
            i += 1
            continue

        starts.add(i)
        entry_type = match.group(1).casefold()
        opener = match.group(2)
        i = match.end()
        if opener == "{":
            depth = 1
            while i < len(text) and depth:
                if text[i] == "\\":
                    i += 2
                    continue
                if entry_type != "comment" and depth == 1 and text[i] == '"':
                    quoted_value = _delimited_value(text, i, '"', '"')
                    if quoted_value is None:
                        i = len(text)
                        break
                    _, i = quoted_value
                    continue
                elif (
                    entry_type != "comment" and depth == 1
                    and text[i] == "%"
                ):
                    newline = text.find("\n", i)
                    i = len(text) if newline < 0 else newline + 1
                    continue
                elif text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                i += 1
            continue

        paren_depth = 1
        brace_depth = 0
        while i < len(text) and paren_depth:
            if text[i] == "\\":
                i += 2
                continue
            at_entry_level = brace_depth == 0 and paren_depth == 1
            if entry_type != "comment" and at_entry_level and text[i] == '"':
                quoted_value = _delimited_value(text, i, '"', '"')
                if quoted_value is None:
                    i = len(text)
                    break
                _, i = quoted_value
                continue
            elif (
                entry_type != "comment" and at_entry_level
                and text[i] == "%"
            ):
                newline = text.find("\n", i)
                i = len(text) if newline < 0 else newline + 1
                continue
            elif text[i] == "{":
                brace_depth += 1
            elif text[i] == "}" and brace_depth:
                brace_depth -= 1
            elif brace_depth == 0 and text[i] == "(":
                paren_depth += 1
            elif brace_depth == 0 and text[i] == ")":
                paren_depth -= 1
            i += 1
    return starts


def _literal(text: str) -> str:
    """A field's literal text as the renderer prints it: accent macros decoded."""
    return _plain_tex(text).strip()


def parse_bib(
    path: str, txt: str | None = None, *, codec: str | None = None,
) -> list[tuple[str, str, int | None, str | None, dict | None]]:
    """Return each key and rendered entry with its unambiguous literal fields.

    *txt*, when given, is the .bib text itself (a filecontents block)."""
    if txt is None:
        txt = read_tex_source(path, codec)
    entries = []
    top_level_entries = _top_level_bibtex_entry_starts(txt)
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", txt):
        if m.group(1).lower() in ("comment", "preamble", "string"):
            continue
        key = m.group(2)
        start = txt.index("{", m.start())
        closed = _balanced_value(txt, start)
        if closed:  # \{ and \} do not open or close the entry
            i = closed[1] - 1
        else:
            depth, i = 0, start
            while i < len(txt):
                if txt[i] == "{":
                    depth += 1
                elif txt[i] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
        block = txt[start:i + 1]
        raw_bib_entry = txt[m.start():i + 1]
        closed_fields = (
            _read_closed_bibtex_fields(raw_bib_entry)
            if m.start() in top_level_entries else None
        )
        fields = {}
        for name, val, deep in _bib_field_values(block):
            if name not in _VERBATIM_FIELDS:
                val = _plain_tex(val)
            val = re.sub(r"[{}]", "", val).strip()
            # A deep byline still carrying TeX or a comment is not a name list.
            if deep and name == "author" and any(c in val for c in "\\%\ufffd\x00"):
                continue
            fields[name] = val
        _read_biblatex_names(fields, closed_fields)
        literal_author = (closed_fields or {}).get("author")
        if (
            not fields.get("author")
            and literal_author is not None
            and literal_author.kinds in {("braced",), ("quoted",)}
        ):
            # Restore a byline dropped by the shallow renderer when its
            # accents nest braces. Leave arbitrary TeX commands uninterpreted.
            author, accents = _GROUPED_BIBTEX_ACCENT_RE.subn(
                lambda accent: (accent[2] or accent[3]) + _BIBTEX_ACCENTS[accent[1]],
                literal_author.parts[0],
            )
            author = author.strip()
            if accents and not any(char in author for char in "{}\\%~^$_#&\ufffd\x00"):
                fields["author"] = unicodedata.normalize("NFC", author)
        parts = []
        part_positions = {}
        for f in ("author", "title", "journal", "booktitle", "publisher", "year"):
            if fields.get(f):
                part_positions[f] = sum(len(part) for part in parts) + 2 * len(parts)
                parts.append(fields[f])
        core = ". ".join(parts)
        if fields.get("volume"):
            vol = fields["volume"]
            if fields.get("number"):
                vol += f"({fields['number']})"
            if fields.get("pages"):
                vol += f":{fields['pages']}"
            core += f". {vol}"
        if fields.get("doi"):
            core += f". doi:{fields['doi']}"
        if fields.get("url"):
            core += f". {fields['url']}"
        rendered_entry = core + "."

        explicit_year = None
        year_value = (closed_fields or {}).get("year")
        if (
            year_value is not None
            and len(year_value.parts) == 1
            and len(year_value.kinds) == 1
        ):
            literal_year = year_value.parts[0].strip()
            year_number = (
                int(literal_year)
                if re.fullmatch(r"[0-9]{4}", literal_year) else 0
            )
            if (
                year_number > 0
                and fields.get("year") == literal_year
            ):
                explicit_year = year_number

        explicit_title = None
        title_value = (closed_fields or {}).get("title")
        if (
            title_value is not None
            and title_value.kinds in {("braced",), ("quoted",)}
        ):
            literal_title = _literal(title_value.parts[0])
            # The legacy rendering strips braces, which can change TeX math.
            # A lossy rendering cannot establish this literal field.
            if (
                literal_title
                and "\ufffd" not in literal_title and "\x00" not in literal_title
                and fields.get("title") == literal_title
            ):
                explicit_title = literal_title

        literal_transport = {}
        venue_fields = (closed_fields or {}).keys() & {"booktitle", "journal"}
        literal_doi = (closed_fields or {}).get("doi")
        if (
            literal_author is not None and literal_author.kinds in {("braced",), ("quoted",)}
            and literal_doi is not None and literal_doi.kinds in {("braced",), ("quoted",)}
            and literal_doi.parts[0].strip() == fields.get("doi")
            and re.fullmatch(r"10\.\d{4,9}/\S+", fields["doi"], re.IGNORECASE)
        ):
            byline = _literal(literal_author.parts[0])
            if byline and byline == fields.get("author"):
                literal_transport["cited_byline_end"] = len(byline)
        if (
            len(venue_fields) == 1
            and literal_doi is not None and literal_doi.kinds in {("braced",), ("quoted",)}
            and literal_doi.parts[0].strip() == fields.get("doi")
            and re.fullmatch(r"10\.\d{4,9}/\S+", fields["doi"], re.IGNORECASE)
        ):
            venue_field, = venue_fields
            literal_venue = closed_fields[venue_field]
            if literal_venue.kinds in {("braced",), ("quoted",)}:
                cited_venue = _literal(literal_venue.parts[0])
                if (
                    cited_venue and cited_venue == fields.get(venue_field)
                    and not any(char in cited_venue for char in "{}\\%~^$_#\ufffd\x00")
                ):
                    literal_transport["cited_venue"] = (
                        venue_field, cited_venue, part_positions[venue_field], fields["doi"],
                    )
        literal_booktitle = (closed_fields or {}).get("booktitle")
        allowed_literal_fields = {"author", "title", "booktitle", "year"}
        if (
            m.group(1).casefold() in {"inproceedings", "conference"}
            and closed_fields is not None
            and {"author", "booktitle"} <= set(closed_fields)
            and set(closed_fields) <= allowed_literal_fields
            and literal_author is not None and len(literal_author.parts) == 1
            and literal_author.kinds in {("braced",), ("quoted",)}
            and literal_booktitle is not None and len(literal_booktitle.parts) == 1
            and literal_booktitle.kinds in {("braced",), ("quoted",)}
        ):
            author_text = _literal(literal_author.parts[0])
            booktitle_text = _literal(literal_booktitle.parts[0])
            # Keep only literals the renderer emitted without loss.
            rendered_author = fields.get("author", "")
            rendered_booktitle = fields.get("booktitle", "")
            separators = [(0, 0), *(match.span() for match in re.finditer(
                r"\s+and\s+", author_text, re.IGNORECASE,
            )), (len(author_text), len(author_text))]
            author_bounds = [(left[1], right[0]) for left, right in zip(separators, separators[1:])]
            author_names = [author_text[start:end] for start, end in author_bounds]
            normalized_names = [" ".join(name.split()).casefold() for name in author_names]
            if (
                author_text == rendered_author
                and booktitle_text == rendered_booktitle
                and author_text and booktitle_text
                and not any(ch in author_text or ch in booktitle_text for ch in "{}\ufffd\x00")
                and all(name and not re.search(r"[…⋯‥]|(?:\.\s*){3}", name) for name in author_names)
                and len(set(normalized_names)) == len(normalized_names)
                and "author" in part_positions and "booktitle" in part_positions
            ):
                literal_transport.update({
                    "authors": author_names,
                    "author_name_offsets": author_bounds,
                    "author_offset": part_positions["author"],
                    "booktitle": booktitle_text,
                    "booktitle_offset": part_positions["booktitle"],
                })

        entries.append((key, rendered_entry, explicit_year, explicit_title, literal_transport or None))
    return entries
