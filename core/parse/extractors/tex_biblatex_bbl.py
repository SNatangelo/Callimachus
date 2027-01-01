#!/usr/bin/env python3
# core/parse/extractors/tex_biblatex_bbl.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Reader of the ``.bbl`` file biblatex (biber) writes.

A BibTeX ``.bbl`` is a ``thebibliography`` environment; biblatex's is a list of
``\\entry{key}{type}{options} ... \\endentry`` records carrying the fields
(``\\field{title}{...}``), the names (``\\name{author}{n}{}{...}``) and verbatim
values (``\\verb{doi} ... \\endverb``).  An arXiv source ships this file instead
of the ``.bib``.  Each record is rendered in the layout of a ``.bib`` entry so
the rest of the parser reads both alike.  A ``.bib`` title is also passed on
literally and a ``.bbl`` one is not, so where that layout would lose the title
of a work that is not a journal article, the line takes a shape the entry readers
read.
"""

from __future__ import annotations

import re

try:
    from core.parse.extractors.tex_accents import decode_tex_accents
except ImportError:  # pragma: no cover - standalone execution
    from tex_accents import decode_tex_accents

_ENTRY_RE = re.compile(
    r"\\entry\{([^{}]+)\}\{([^{}]*)\}\{[^{}]*\}(.*?)\\endentry", re.DOTALL)
_FIELD_RE = re.compile(r"\\field\{(\w+)\}\{")
_LIST_RE = re.compile(r"\\list\{(\w+)\}\{\d+\}\{")
_VERB_RE = re.compile(r"\\verb\{(\w+)\}\s*\\verb\s+(.*?)\s*\\endverb", re.DOTALL)
_KEY_VALUE_RE = re.compile(r"(\w+)=\{")

_ARTICLE_TYPES = frozenset({"article", "periodical", "suppperiodical"})
# No journal around the title: the readers can take the institution for it, or
# find none, unless the title is quoted.  A work inside a book may be quoted too.
_QUOTED_TYPES = frozenset({
    "online", "electronic", "www", "misc",
    "thesis", "phdthesis", "mastersthesis", "report", "techreport"})
_YEAR_IN_TEXT_RE = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


def has_biblatex_entries(text: str) -> bool:
    return bool(_ENTRY_RE.search(text))


def _group(text: str, start: int) -> tuple[str, int]:
    """Content of the balanced {...} group opened just before ``start``, and the
    index after its closing brace."""
    depth, i = 1, start
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], len(text)


def _clean(value: str, *, initials: bool = False) -> str:
    value = re.sub(r"\\bibinit(?:period|delim|hyphendelim)\s*", "", value) if initials else value
    value = re.sub(r"\\bibnamedelim[a-d]\s*", " ", value)
    value = re.sub(r"\\bibrangedash\s*", "-", value)
    value = re.sub(r"\\bibrangessep\s*", ", ", value)
    value = re.sub(r"\\bibinit(?:period|delim|hyphendelim)\s*", ". ", value)
    value = re.sub(r"\\(?:mkbib\w+|textit|emph|textbf)\s*\{([^{}]*)\}", r"\1", value)
    value = decode_tex_accents(value.replace("\\&", "&").replace("\\_", "_"))
    value = re.sub(r"\\[A-Za-z]+\s*", "", value)
    return " ".join(value.replace("{", "").replace("}", "").replace("~", " ").split())


def _name_parts(item: str) -> dict[str, str] | None:
    """The parts of one name record, or ``None`` for a layout not known."""
    parts = {}
    for kv in _KEY_VALUE_RE.finditer(item):
        value, _ = _group(item, kv.end())
        parts.setdefault(kv.group(1), value)
    if parts:
        return parts
    # Before biblatex 3.3 the parts are told by position: hash, family, given,
    # prefix, suffix, each of the last four followed by its initials.
    groups, pos = [], 0
    while (start := item.find("{", pos)) >= 0:
        value, pos = _group(item, start + 1)
        groups.append(value)
    if len(groups) != 9:
        return None
    return dict(zip(("family", "familyi", "given", "giveni", "prefix"), groups[1:]))


def _names(body: str, role: str = "author") -> str:
    """The authors (or editors) of one record as ``Family GI, Family GI``, or ``""``."""
    m = re.search(rf"\\name\{{{role}\}}\{{\d+\}}\{{[^{{}}]*\}}\{{", body)
    if not m:
        return ""
    names_text, _end = _group(body, m.end())
    names = []
    pos = 0
    while True:
        start = names_text.find("{{", pos)
        if start < 0:
            break
        _item, pos = _group(names_text, start + 1)
        parts = _name_parts(_item)
        if parts is None:  # a shortened byline would misstate the work
            return ""
        family = " ".join(x for x in (_clean(parts.get("prefix", "")),
                                      _clean(parts.get("family", ""))) if x)
        given = (_clean(parts["giveni"], initials=True) if "giveni" in parts
                 else _clean(parts.get("given", "")))
        if family:
            names.append(f"{family} {given}".strip())
    if re.search(rf"\\true\{{more{role}\}}", body):
        names.append("et al")
    return ", ".join(names)


def _fields(body: str) -> dict[str, str]:
    fields = {}
    for m in _FIELD_RE.finditer(body):
        value, _ = _group(body, m.end())
        fields.setdefault(m.group(1), _clean(value))
    for m in _LIST_RE.finditer(body):
        value, _ = _group(body, m.end())
        items = [_clean(i) for i in re.findall(r"\{([^{}]*)\}", value)]
        fields.setdefault(m.group(1), " and ".join(i for i in items if i))
    for m in _VERB_RE.finditer(body):
        fields.setdefault(m.group(1), m.group(2).strip())
    return fields


def _reads_title(line: str, title: str) -> bool:
    """Whether the entry readers give ``title`` back from ``line``."""
    try:
        from core.parse.reference_readers import parse_entry
    except ImportError:  # pragma: no cover - standalone execution
        from reference_readers import parse_entry
    record = parse_entry(line)
    return (record["status"] == "parsed"
            and (record["fields"].get("title") or {}).get("value") == title)


def _render(key: str, kind: str, body: str, source: str) -> str:
    fields = _fields(body)
    authors = _names(body)
    if not fields.get("title") and not authors:
        raise ValueError(
            f"the biblatex entry {key!r} in {source} has no title or author the "
            f"reader can find, so \\cite{{{key}}} cannot be matched to a work.  "
            f"Run biber again, or supply the .bib file beside the source.")
    title = fields.get("title", "")
    if title and fields.get("subtitle"):
        joint = " " if title.endswith((":", "?", "!")) else ": "
        title += joint + fields["subtitle"]
    venue = fields.get("journaltitle") or fields.get("journal") or ""
    booktitle = booktitle_name = fields.get("booktitle", "")
    year = fields.get("year") or fields.get("date", "")[:4]
    article = kind in _ARTICLE_TYPES
    byline = authors
    if not article and not authors:
        editors = _names(body, "editor")
        if editors:
            byline = f"{editors}, editor{'s' if ',' in editors else ''}"
    arxiv = ""
    if (not venue and not booktitle and not fields.get("doi")
            and fields.get("eprinttype", "").lower() == "arxiv"):
        arxiv = fields.get("eprint", "")
    tail = ""
    if fields.get("volume"):
        volume = fields["volume"]
        if fields.get("number"):
            volume += f"({fields['number']})"
        if fields.get("pages"):
            volume += f":{fields['pages']}"
        tail += f". {volume}"
    if fields.get("doi"):
        tail += f". doi:{fields['doi']}"
    if fields.get("url"):
        tail += f". {fields['url']}"
    # Without "In:" the two titles are read as one.  It is left out where a year
    # in the book's title would then be taken for the work's.
    if (not article and title and booktitle and not venue
            and set(_YEAR_IN_TEXT_RE.findall(booktitle)) <= {year}):
        booktitle = f"In: {booktitle}"
    preprint = f"arXiv preprint arXiv:{arxiv}" if arxiv else ""
    parts = [byline, title, venue, booktitle,
             fields.get("publisher", ""), preprint, year]
    plain = ". ".join(p for p in parts if p) + tail + "."
    # An arXiv record with no journal or book is a preprint, whatever its type.
    if (authors and not venue and re.fullmatch(r"\d{4}", year)
            and (not article or arxiv)):
        holders = [f"In: {booktitle_name}" if booktitle_name else ""] + [
            fields.get(n) for n in ("publisher", "institution", "organization")]
        line = ", ".join([f"{authors} ({year}), \u201c{title}\u201d",
                          *dict.fromkeys(h for h in holders if h)]) + tail
        line += f". arXiv:{arxiv}." if arxiv else "."
        # Other types, a book among them, keep a plain line that is already
        # read.  The quoted line is never used unless it is read.
        if ((kind in _QUOTED_TYPES or booktitle_name or arxiv
             or not _reads_title(plain, title)) and _reads_title(line, title)):
            return line
    return plain


def biblatex_bbl_entries(text: str, source: str) -> list[tuple[str, str]]:
    """``(key, rendered entry)`` for each ``\\entry`` of a biblatex ``.bbl``."""
    return [(m.group(1).strip(), _render(m.group(1).strip(), m.group(2).strip().lower(),
                                         m.group(3), source))
            for m in _ENTRY_RE.finditer(text)]
