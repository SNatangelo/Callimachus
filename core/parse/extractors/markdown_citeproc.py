#!/usr/bin/env python3
# core/parse/extractors/markdown_citeproc.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Pandoc's citeproc output, read back as plain bibliography text.

``pandoc --citeproc`` wraps the bibliography in divs, one per entry, and writes the
body's numeric citations with escaped brackets:

* ``-t markdown`` -> fenced divs ``::: {#refs .references .csl-bib-body}`` holding
  ``::: {#ref-k1 .csl-entry}`` children, with bracketed spans
  ``[\\[1\\]]{.csl-left-margin}[Siegel ...]{.csl-right-inline}``;
* ``-t gfm`` -> raw HTML ``<div id="refs" class="references csl-bib-body">`` holding
  ``<div id="ref-k1" class="csl-entry">`` children with ``<span>`` markup.

Each entry becomes one line of text (its label, if any, first), the wrapper markup
disappears, and ``\\[1\\]`` in the body is the citation ``[1]`` again.  Text that has
no csl-entry is returned untouched: nothing is guessed.

A manuscript that still has pandoc's citation keys (``[@key]``) and no reference
list is a different case: the references are in another file, so it is refused.
"""

from __future__ import annotations

import html
import os
import re

try:
    from core.parse.manuscript_input import CitationMarkersLost
    from core.parse.word_lists import any_of, word_list
except ImportError:  # direct file execution
    from manuscript_input import CitationMarkersLost
    from word_lists import any_of, word_list

_HTML_ENTRY_RE = re.compile(
    r"(?is)<div\b[^>]*\bcsl-entry\b[^>]*>(.*?)</div>")
_FENCE_OPEN_RE = re.compile(r"(?m)^[ \t]*:{3,}[ \t]*\{[^}\n]*\bcsl-entry\b[^}\n]*\}[ \t]*$")
_FENCE_LINE_RE = re.compile(r"(?m)^[ \t]*:{3,}[^\n]*\n?")
_DIV_TAG_LINE_RE = re.compile(r"(?im)^[ \t]*</?div\b[^>]*>[ \t]*\n?")
_BRACKET_SPAN_RE = re.compile(r"\[((?:\\.|[^\[\]\\])*)\]\{[^{}\n]*\}")
_HTML_TAG_RE = re.compile(r"</?(?:span|a|em|i|b|strong)\b[^>]*>", re.I)
_ESCAPED_NUMERIC_CITE_RE = re.compile(r"\\\[(\d[\d,\s\u2013\u2014\u2212-]{0,40})\\\]")


def _entry_text(raw: str) -> str:
    text = raw
    previous = None
    while previous != text:  # spans nest: the label span sits inside the entry
        previous = text
        text = _BRACKET_SPAN_RE.sub(r"\1", text)
    text = html.unescape(_HTML_TAG_RE.sub("", text))
    return " ".join(text.split())


def _fenced_entries(text: str) -> str:
    out: list[str] = []
    entry: list[str] | None = None
    for line in text.split("\n"):
        if entry is None:
            if _FENCE_OPEN_RE.match(line):
                entry = []
            else:
                out.append(line)
        elif re.fullmatch(r"[ \t]*:{3,}[ \t]*", line):
            out.extend(["", _entry_text("\n".join(entry)), ""])
            entry = None
        else:
            entry.append(line)
    if entry is not None:  # an unclosed entry: keep it as written
        out.extend(entry)
    return "\n".join(out)


def read_citeproc(text: str) -> str:
    """Flatten pandoc citeproc divs to entry lines; leave other text as it is."""
    if "csl-entry" in text:
        text = _HTML_ENTRY_RE.sub(lambda m: f"\n{_entry_text(m.group(1))}\n", text)
        text = _fenced_entries(text)
        # What is left of the wrappers: <div id="refs" ...>, </div>, "::: {#refs ...}", ":::".
        text = _DIV_TAG_LINE_RE.sub("", text)
        text = _FENCE_LINE_RE.sub("", text)
    return _ESCAPED_NUMERIC_CITE_RE.sub(lambda m: f"[{m.group(1)}]", text)


META_KEY = "pandoc_keys"
WARNING_OPENING = "pandoc citation keys without a reference list"
_ADVICE = (
    "Export the manuscript to Word, or to Markdown with the references written out (for example: "
    "pandoc manuscript.md --citeproc --bibliography references.bib -t docx -o manuscript.docx), "
    "then run that file.")

# What is not the author's text: comments and code.
_UNREAD_RE = re.compile(
    r"(?ms)<!--.*?-->|<(pre|code)\b.*?</\1>"
    r"|^[ \t]*(```+|~~~+).*?(?:^[ \t]*\2[`~]*[ \t]*$|\Z)"
    r"|(?:\A|(?<=\n\n))(?:(?: {4}|\t)[^\n]*(?:\n|\Z))+")
_INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(?:(?!\n[ \t]*\n).)*?(?<!`)\1(?!`)", re.S)
_HEADER_RE = re.compile(r"\A\ufeff?---[ \t]*\n(.*?)\n(?:---|\.\.\.)[ \t]*(?:\n|\Z)", re.S)
# Link definitions, links and bare addresses: an "@" there names an account, not a work.
_LINKS_RE = re.compile(
    r"(?m)^[ \t]*\[(?!\^)[^\]\n]*\]:[ \t].*$|!?\[[^\[\]]*\]\([^()\s]*(?:[ \t]+\"[^\"\n]*\")?\)"
    r"|(?<!\{)(?:https?://|mailto:)[^\s>\]]+")
# "@key" or "@{key}"; a letter, dot or slash before the "@" makes it an address.
_KEY_RE = re.compile(
    r"(?<![\w.@/\\])@(?:\{([^{}\s]+)\}|(\w(?:\w|[:.#$%&+?<>~/-](?=\w))*))")
_BRACKET_RE = re.compile(r"\[((?:(?!\n[ \t]*\n)[^\[\]]){1,300})\](?![(\[])")
# A key made from an author and a year ("reck2016"): what tells it from an @mention.
_YEAR_KEY_RE = re.compile(r"(?=.*[^\W\d_])(?:.*(?<!\d)(?:1[5-9]|20)\d\d(?!\d))")
# pandoc-crossref writes "@fig:x" and the like: a figure or a table, not a work.
_CROSSREF_RE = re.compile(
    rf"(?i)(?:{any_of(word_list('manuscript_words', 'pandoc_crossref_prefixes'))})[:-]")
_LIST_HEADINGS = frozenset(
    " ".join(words.casefold().split())
    for words in word_list("bibliography_headings", "bibliography_headings"))
_HEADING_RE = re.compile(r"[ \t]{0,3}#{1,6}[ \t]*(.*?)(?:[ \t]*\{[^{}\n]*\})?(?:[ \t]+#+)?[ \t]*$")
# Lines that put nothing under a heading: pandoc divs and page breaks.
_EMPTY_LINE_RE = re.compile(r"[ \t]*(?::{3,}.*|</?div\b[^>]*>|\\(?:newpage|pagebreak))?[ \t]*$")


def _empty_list_heading(lines: list[str]) -> bool:
    """Whether a reference-list heading has nothing under it."""
    for index, line in enumerate(lines):
        under = lines[index + 1] if index + 1 < len(lines) else ""
        setext = bool(re.fullmatch(r"[ \t]{0,3}(?:=+|-{2,})[ \t]*", under))
        heading = _HEADING_RE.match(line)
        words = heading[1] if heading else line if setext else ""
        if " ".join(words.strip(" \t*_:.").casefold().split()) not in _LIST_HEADINGS:
            continue
        for below in lines[index + (2 if setext and not heading else 1):]:
            if _HEADING_RE.match(below):
                return True
            if not _EMPTY_LINE_RE.match(below):
                break
        else:
            return True
    return False


def citation_keys(text: str) -> str | None:
    """One citation as written, when the file cites with pandoc keys; None otherwise.

    One stray "[@x]" or an @mention is not enough.  A sign that the list is meant to be
    elsewhere (a ``bibliography:`` line, an empty "References") makes one citation enough.
    """
    if "@" not in text:
        return None
    text = text.replace("\r\n", "\n")
    header = _HEADER_RE.match(text)
    sign = bool(header and re.search(r"(?m)^bibliography[ \t]*:", header[1]))
    body = _UNREAD_RE.sub("\n", text[header.end():] if header else text)
    body = _LINKS_RE.sub(" ", _INLINE_CODE_RE.sub(" ", body))
    sign = sign or _empty_list_heading(body.split("\n"))
    bracketed: dict[str, str] = {}
    for span in _BRACKET_RE.finditer(body):
        for found in _KEY_RE.finditer(span[1]):
            key = found[1] or found[2]
            if not _CROSSREF_RE.match(key):
                bracketed.setdefault(key, " ".join(span[0].split()))
    running = [key for found in _KEY_RE.finditer(_BRACKET_RE.sub(" ", body))
               if _YEAR_KEY_RE.match(key := found[1] or found[2]) and not _CROSSREF_RE.match(key)]
    keys = {*bracketed, *running}
    if sign:
        enough = bool(keys)
    else:
        enough = bool(bracketed) and len(keys) > 1 and any(re.search(r"\d", key) for key in keys)
    if not enough:
        return None
    example = next(iter(bracketed.values()), None) or f"@{running[0]}"
    return example if len(example) <= 60 else example[:60] + "…"


def _explanation(example: str) -> str:
    return (f'this Markdown file cites with pandoc keys (for example "{example}"), and the reference '
            "list those keys point to is not written out in this file, so no cited work can be "
            f"checked. {_ADVICE}")


class KeysWithoutList(CitationMarkersLost):
    """The citations are pandoc keys and the references are in another file."""

    headline = "Refusing to verify a manuscript whose reference list is not in the file."


def warning_text(example: str) -> str:
    """The line for a run told to go on anyway; the desktop reads its opening."""
    return f"{WARNING_OPENING}: {_explanation(example)}"


def refuse_keys_without_list(extract_meta: dict, references: list) -> None:
    """Stop when the keys have no list; with a list that was read, say nothing."""
    if references:
        extract_meta.pop(META_KEY, None)
        return
    example = extract_meta.get(META_KEY)
    if example and os.environ.get("CITATION_VERIFIER_ALLOW_LOST_MARKERS", "").strip().lower() \
            not in ("1", "true", "yes", "on"):
        text = _explanation(example)
        raise KeysWithoutList(text[0].upper() + text[1:])
