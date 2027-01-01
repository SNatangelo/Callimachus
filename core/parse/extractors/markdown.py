#!/usr/bin/env python3
# core/parse/extractors/markdown.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Markdown manuscript extractor."""

from __future__ import annotations

import re

try:
    from core.parse import parser_text, power_or_citation
    from core.parse.extractors import markdown_citeproc, superscript, text_decode
except ImportError:
    import parser_text
    import power_or_citation
    import markdown_citeproc
    import superscript
    import text_decode


EXTENSIONS = (".md", ".markdown")

# A citation marker is very often a link to its entry in the reference list:
# "[1](#ref-1)".  Unwrapping that to the link TEXT alone would leave a bare "1" and
# throw the marker away with the brackets, so a numeric link keeps them.
_CITATION_LINK_TEXT_RE = re.compile(superscript.NUMBER_RUN)


def _unwrap_link(m: "re.Match") -> str:
    text = m.group(1)
    return f"[{text}]" if _CITATION_LINK_TEXT_RE.fullmatch(text.strip()) else text


_ATX_RE = re.compile(r"(#{1,6})[ \t]+(.*?)(?:[ \t]*\{[^{}\n]*\})?(?:[ \t]+#+)?[ \t]*$")
_HTML_HEADING_RE = re.compile(r"(?i)[ \t]*<h([1-6])\b[^>\n]*>(.*?)</h[1-6]>[ \t]*$")
_UNDERLINE_RE = re.compile(r"[ \t]{0,3}(=+|-{2,})[ \t]*$")
_NOT_A_TITLE_RE = re.compile(r"[ \t]*(?:[-*+>|#<]|\[\^?\w|\d+[.)])")
_FENCE_RE = re.compile(r"[ \t]{0,3}(```|~~~)")
_BOLD_LINE_RE = re.compile(r"[ \t]{0,3}(\*\*|__)(?!\s)([^*_\n]+?)(?<!\s)\1[ \t]*[:.]?[ \t]*$")


def _headings(txt: str) -> list[tuple[int, str]]:
    """(level, words) of each heading: the marks that show it are about to be taken off."""
    found, fence = [], None
    lines = txt.split("\n")
    for index, line in enumerate(lines):
        mark = _FENCE_RE.match(line)
        if mark:
            fence = None if fence == mark[1] else fence or mark[1]
        if mark or fence:
            continue
        heading = _ATX_RE.match(line) or _HTML_HEADING_RE.match(line)
        under = None if heading or not index else _UNDERLINE_RE.match(line)
        if heading:
            level = len(heading[1]) if heading[1].startswith("#") else int(heading[1])
            found.append((level, heading[2]))
        elif (under and lines[index - 1].strip() and not _NOT_A_TITLE_RE.match(lines[index - 1])
                and (index < 2 or not lines[index - 2].strip())):
            found.append((1 if under[1][0] == "=" else 2, lines[index - 1]))
        # "**Data availability**" alone: a heading only when it is one that ends a reference
        # list. Read on, its DOI became the DOI of the last reference.
        elif ((bold := _BOLD_LINE_RE.match(line))
                and bold[2].casefold().rstrip(":.") in parser_text._POST_BIBLIO_HEADINGS):
            found.append((6, bold[2]))
    return [(level, title.replace("**", "").replace("__", "").strip(" \t*_")) for level, title in found]


def _md_text(path: str, headings: list | None = None) -> str:
    # pandoc --citeproc: entry divs become entry lines, "\[1\]" becomes "[1]".
    txt = markdown_citeproc.read_citeproc(text_decode.read_text(path))
    # Pandoc escapes a list number it does not want read as an ordered list
    # ("1\. Siegel RL") and a bracket that could open a link ("\[1\] Siegel").
    # Left escaped, the numbered parser sees no marker and the author-year
    # splitter cuts the list where it likes.  Only a number opening a line is
    # unescaped: that is the shape a reference-list label takes.
    txt = re.sub(r"(?m)^([ \t]*\d{1,3})\\([.)])", r"\1\2", txt)
    txt = re.sub(r"(?m)^([ \t]*)\\\[(\d{1,3})\\\]", r"\1[\2]", txt)
    txt = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", txt)
    txt = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _unwrap_link, txt)
    if headings is not None:
        headings += _headings(txt)
    # A heading keeps only its text: pandoc attributes ("## References {#refs}"),
    # a closing sequence ("## References ##"), HTML heading tags and a heading
    # set as a whole emphasised line ("*References*") hid the bibliography
    # heading, and the whole reference list was lost.
    txt = re.sub(r"(?m)^#{1,6}[ \t]*(.*?)(?:[ \t]*\{[^{}\n]*\})?(?:[ \t]+#+)?[ \t]*$", r"\1", txt)
    txt = re.sub(r"(?im)^[ \t]*<h[1-6]\b[^>\n]*>(.*?)</h[1-6]>[ \t]*$", r"\1", txt)
    txt = re.sub(r"(?m)^[ \t]*[*_]([^\s*_](?:[^*_\n]*[^\s*_])?)[*_][ \t]*$", r"\1", txt)
    txt = re.sub(r"(?m)^(?:-{3,}|\*{3,})\s*$", "", txt)
    txt = txt.replace("**", "").replace("__", "")
    return txt


def extract(path: str, *, ocr_lang: str, ocr_notice, manuscript_ocr: bool):
    del ocr_lang, ocr_notice
    # Markdown, unlike plain text, CAN raise a digit — three ways, and the converters
    # use all three (see superscript.py).  Whether this particular file did is a
    # question for the file, so we ask it instead of assuming from the extension.
    headings: list[tuple[int, str]] = []
    text, has_superscripts = superscript.convert(_md_text(path, headings), manuscript=manuscript_ocr)
    meta = {"superscript_source": "markup" if has_superscripts else None}
    if keys := markdown_citeproc.citation_keys(text_decode.read_text(path)):  # the file as written
        meta[markdown_citeproc.META_KEY] = keys
    if headings:
        meta["_headings"] = headings
    if manuscript_ocr:  # before the tags go
        meta["raised_after_ten"] = power_or_citation.raised_after_ten(text)
    # Superscripts of something other than a number ("21<sup>st</sup>") are left behind
    # by the conversion; they are not citations, and the tags are not prose.
    # The number that labels an entry ("<sup>1</sup>Smith J", "<sup>2</sup>WHO") keeps apart from
    # the name, not the mass number of "<sup>18</sup>F".
    text = re.sub(
        r"(?m)^([ \t]*<(?i:sup)>\d{1,3}</(?i:sup)>)(?=[^\W\d_](?:['’]?[^\W\d_]|\.))", r"\1 ", text)
    text = re.sub(r"</?sup>", "", text, flags=re.I)
    return text, "markdown", meta
