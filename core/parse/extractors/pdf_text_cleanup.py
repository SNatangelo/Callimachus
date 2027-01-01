#!/usr/bin/env python3
# core/parse/extractors/pdf_text_cleanup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Text clean-up helpers for PDF extraction: soft hyphens, line-break hyphens, ligatures."""

from __future__ import annotations

import re


def _strip_soft_hyphens(text: str) -> str:
    """U+00AD is a *discretionary* hyphen: it marks where a word MAY break and is
    invisible unless the line actually breaks there.  Extraction keeps the codepoint
    either way (plus the newline, when the break did happen), so "Kusch\xadminder"
    and "Kusch\xad\nminder" both read as two tokens and the surname stops matching
    its bibliography entry.  Deleting it — with whatever break follows — puts the
    word back together."""
    return re.sub("­\\s*", "", text)


_LINE_END_HYPHEN_RE = re.compile(r"(?<=[A-Za-z])-\n(?=[A-Za-z])")
_HEAD_TOKEN_RE = re.compile(r"[A-Za-z0-9]+$")
_TAIL_WORD_RE = re.compile(r"[A-Za-z]+")


_HYPHENATED_FORM_RE = re.compile(r"(?<![A-Za-z])([A-Za-z]+)-(?=([A-Za-z]+)(?![A-Za-z]))")
_WORD_RUN_RE = re.compile(r"[A-Za-z]+")


class _CorpusForms:
    """The hyphenated and the joined spellings a document prints, read once.

    "non-small" is a printed hyphenated form when the corpus has the whole words
    "non" and "small" around a hyphen; "nonsmall" a joined one when it has that whole
    word.  Case is folded.  Both sets come from one pass over the corpus each, so a
    document with thousands of line-break hyphens is not scanned once per hyphen."""

    def __init__(self, corpus: str):
        self._corpus = corpus
        self._hyphenated: set[tuple[str, str]] | None = None
        self._words: set[str] | None = None

    def prints_hyphenated_not_joined(self, head: str, tail: str) -> bool:
        if self._hyphenated is None:
            self._hyphenated = {(m.group(1).lower(), m.group(2).lower())
                                for m in _HYPHENATED_FORM_RE.finditer(self._corpus)}
            self._words = {w.lower() for w in _WORD_RUN_RE.findall(self._corpus)}
        return ((head.lower(), tail.lower()) in self._hyphenated
                and (head + tail).lower() not in self._words)


def _hyphen_is_part_of_word(head: str, tail: str, forms: _CorpusForms) -> bool:
    """Whether the hyphen a line broke at belongs to the word, not to the typesetter.

    A compound keeps its hyphen when the part before it is an acronym or carries a
    digit ("PD-L1", "ALK-rearranged", "T-cell"), when the part after it opens with a
    capital ("Fei-Fei"), or when the document itself prints the hyphenated form
    elsewhere and never the joined one ("non-small" and no "nonsmall")."""
    if head.isupper() or any(c.isdigit() for c in head) or tail[:1].isupper():
        return True
    return forms.prints_hyphenated_not_joined(head, tail)


def _dehyphenate(text: str, corpus: str | None = None) -> str:
    """Join words that were hyphenated at line breaks by a text extractor.

    Two-column LaTeX PDFs often produce words like ``em-\\nbedding`` or
    ``Col-\\nlobert`` that break citation detection.  The heuristic requires a
    letter on both sides of the ``-\\n`` — the line-break hyphen is the
    distinguishing signal.  A hyphen that is part of a compound ("non-small-cell",
    "PD-L1", see :func:`_hyphen_is_part_of_word`) is kept and only the line break
    goes.  *corpus* is the whole document the evidence is looked up in (default:
    *text* itself)."""
    forms = _CorpusForms(text if corpus is None else corpus)
    verdicts: dict[tuple[str, str], bool] = {}

    def join(match: "re.Match") -> str:
        start, end = match.span()
        head = _HEAD_TOKEN_RE.search(text, max(0, start - 40), start)
        tail = _TAIL_WORD_RE.match(text, end)
        key = (head.group(0), tail.group(0))
        if key not in verdicts:
            verdicts[key] = _hyphen_is_part_of_word(*key, forms)
        return "-" if verdicts[key] else ""

    return _LINE_END_HYPHEN_RE.sub(join, text)


# Latin typographic ligatures that PDF extraction leaves intact.  NFC does not
# decompose them (only NFKC/NFKD would, but those also fold superscripts, math
# symbols, and full-width forms we rely on), so map the handful of Latin
# ligatures explicitly.  This is lossless and cannot touch our ⟦SUP⟧ markers.
_LIGATURES = str.maketrans({
    "ﬀ": "ff",   # ﬀ
    "ﬁ": "fi",   # ﬁ
    "ﬂ": "fl",   # ﬂ
    "ﬃ": "ffi",  # ﬃ
    "ﬄ": "ffl",  # ﬄ
    "ﬅ": "ft",   # ﬅ (long-s t)
    "ﬆ": "st",   # ﬆ
})


def _normalize_ligatures(text: str) -> str:
    return text.translate(_LIGATURES)


# A page that ends in the middle of its sentence, and the blank line that would keep
# it there.  Anything that could END a sentence — a full stop, a question mark, the
# quote or bracket that closes after one — leaves the paragraph break alone.
_MID_SENTENCE_PAGE_BREAK = re.compile(r"(?<![.!?…:;])[ \t]*\n\n\f[ \t]*")
