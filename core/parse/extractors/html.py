#!/usr/bin/env python3
# core/parse/extractors/html.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""HTML manuscript extractor.

An HTML article page is treated like Markdown, not like plain text: it CAN
raise a digit (``<sup>1</sup>``, or a numeric link to a bibliography entry,
both preserved verbatim by :mod:`core.parse.html_text`), so whether THIS file
did is a question for the document, not the extension — see
:mod:`core.parse.extractors.superscript`.

The heavy lifting — finding the article inside the page, dropping chrome,
detecting a login/challenge wall or an empty JS-rendered body, and keeping a
structured bibliography when the markup has one — is Phase 1's job
(:func:`core.parse.html_text.to_canonical_text`).  This module only adapts
that result to the extractor registry's ``(text, fmt, meta)`` contract.
"""

from __future__ import annotations

from html import unescape
import re

try:
    from core.parse import html_text, html_tree, power_or_citation
except ImportError:  # pragma: no cover - standalone execution
    import html_text  # type: ignore
    import html_tree  # type: ignore
    import power_or_citation  # type: ignore

try:
    from core.parse.extractors import superscript
except ImportError:  # pragma: no cover - standalone execution
    import superscript  # type: ignore

try:
    from core.parse.biblio.two_lists import MERGE_OR_REMOVE, TwoNumberedLists
except ImportError:  # pragma: no cover - standalone execution
    from biblio.two_lists import MERGE_OR_REMOVE, TwoNumberedLists  # type: ignore


EXTENSIONS = (".html", ".htm", ".xhtml")


# "...600 mg<sup><a href="#ref-3">3</a>": the conversion to text drops the link.
_LINKED_SUP_RE = re.compile(
    r""">([^<>]{1,200})<sup\b[^<>]*>\s*<a\b[^<>]*?\shref\s*=\s*["']"""
    r"""([^"'<>]*)["'][^<>]*>\s*(\d{1,3})(?=\D)""", re.I)


def _linked_raised(raw: bytes) -> list[tuple[str, int]]:
    """(text before, number) of each raised number linked to the reference list."""
    found = []
    for m in _LINKED_SUP_RE.finditer(raw.decode("utf-8", "replace")):
        before = superscript.link_key(unescape(m[1]))
        if len(before) >= 4 and html_tree._REF_HREF_RE.search(m[2]):
            found.append((before, int(m[3])))
    return found


def extract(path: str, *, ocr_lang: str, ocr_notice, manuscript_ocr: bool):
    del ocr_lang, ocr_notice
    with open(path, "rb") as f:
        raw = f.read()
    result = html_text.to_canonical_text(raw)
    outcome = result["outcome"]

    if outcome == "challenge_or_login_page":
        raise ValueError(
            "HTML input is a login/challenge page, not the article — supply "
            "the article HTML or a PDF")
    if outcome == "hidden_body":
        raise ValueError(
            "the article text is inside an element the page hides (a closed tab "
            "or panel) — save the page with the article visible, or supply a PDF")
    if outcome == "two_reference_lists":
        raise TwoNumberedLists(
            "two different numbered reference lists restart their numbering, so "
            "a numeric citation in the text cannot be matched to either.  "
            + MERGE_OR_REMOVE)
    if outcome == "empty_body":
        raise ValueError(
            "HTML body is empty (JS-rendered page?) — save the fully-rendered "
            "HTML or supply a PDF")

    # HTML, like Markdown, CAN raise a digit (<sup>, or a numeric anchor that
    # html_text already rebracketed to "[n]"): ask the document rather than
    # assume from the extension.
    linked = _linked_raised(raw) if manuscript_ocr else []
    text, has_superscripts = superscript.convert(
        result["text"], manuscript=manuscript_ocr,
        linked=tuple(superscript.link_key(before + str(number)) for before, number in linked))
    meta = {
        "superscript_source": "markup" if has_superscripts else None,
        "html_container": result["container"],
    }
    if linked:  # as for Word: a linked number is a citation
        meta["linked_raised"] = linked
    if manuscript_ocr:  # before the tags go
        meta["raised_after_ten"] = power_or_citation.raised_after_ten(text, "html")
    # Superscripts of something other than a number ("21<sup>st</sup>") are left
    # behind by the conversion; they are not citations, and the tags are not prose.
    text = re.sub(r"</?sup>", "", text, flags=re.I)

    if outcome == "abstract_only":
        # Not fatal here: the manuscript path wants whatever text there is, and
        # the reference-coverage gate (which sees the whole document, not just
        # this flag) will catch a genuinely truncated parse on its own.
        meta["html_outcome"] = outcome
    return text, "html", meta
