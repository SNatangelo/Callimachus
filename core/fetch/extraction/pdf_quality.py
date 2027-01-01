# core/fetch/extraction/pdf_quality.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Is extracted PDF text readable prose, and does its layout look damaged."""
from __future__ import annotations

import re
from collections import Counter


# Minimum text quality to trust the extraction result.
_MIN_CHARS = 200
_MIN_ALPHA_RATIO = 0.35
_MIN_ALPHA_TOKENS = 50
_CID_MARKER_RE = re.compile(r"\(cid:\d+\)")
_WORD_TOKEN_RE = re.compile(r"[A-Za-zÀ-ÿ]{3,}")
_STRUCT_REPEATED_LINE_MIN = 5
_STRUCT_CHARS_PER_TOKEN_MAX = 10.0
_STRUCT_ALPHA_RATIO_MIN = 0.55
_STRUCT_FRAGMENTED_LINE_MIN_LINES = 200
_STRUCT_FRAGMENTED_LINE_RATIO_MIN = 0.80
_STRUCT_FRAGMENTED_LINE_RUN_MIN = 50
# ``fragmented_lines`` fires for at least 200 alphabetic lines when >=80% are
# one/two-token fragments and a run of >=50 such lines occurs consecutively.
_COMMON_WORDS = {
    "the", "and", "of", "to", "in", "for", "with", "that", "is",
    "are", "on", "by", "this", "from", "as", "or", "an", "be",
}


def _quality(text: str) -> bool:
    normalized = _CID_MARKER_RE.sub(" ", text or "")
    if len(normalized) < _MIN_CHARS:
        return False
    alpha = sum(c.isalpha() for c in normalized)
    if alpha / len(normalized) < _MIN_ALPHA_RATIO:
        return False
    # Reject header-only / page-number extracts that can look alphabetic enough
    # to pass the coarse ratio gate while containing far too little real text.
    tokens = _WORD_TOKEN_RE.findall(normalized)
    word_tokens = [tok.lower() for tok in tokens if tok.lower() != "cid"]
    if len(word_tokens) < _MIN_ALPHA_TOKENS:
        return False
    common_hits = sum(1 for tok in word_tokens if tok in _COMMON_WORDS)
    if (common_hits / len(word_tokens)) >= 0.02:
        return True
    vowel_counts = [sum(ch in "aeiouy" for ch in tok) for tok in word_tokens]
    two_vowel_ratio = sum(1 for count in vowel_counts if count >= 2) / len(vowel_counts)
    no_vowel_ratio = sum(1 for count in vowel_counts if count == 0) / len(vowel_counts)
    # English-centric word hits are a positive signal, but low English hit-rate alone
    # is not enough to reject legitimate full text in other Latin-alphabet languages.
    if two_vowel_ratio >= 0.35 and no_vowel_ratio <= 0.20:
        return True
    # Reject garbage that happens to meet the token-count minimum but has no
    # real readability signal.  A text that fails both the common-word path
    # and the vowel-distribution path is not trustworthy text regardless of
    # how many word-shaped tokens it contains.
    return False


def _quality_metrics(text: str) -> dict:
    """Small, serialisable metrics used to compare extraction variants."""
    normalized = _CID_MARKER_RE.sub(" ", text or "")
    chars = len(normalized)
    alpha = sum(c.isalpha() for c in normalized)
    word_tokens = [
        token for token in _WORD_TOKEN_RE.findall(normalized)
        if token.lower() != "cid"
    ]
    return {
        "chars": chars,
        "alpha_ratio": round(alpha / max(chars, 1), 4),
        "word_tokens": len(word_tokens),
    }


def structure_flags(text: str) -> list[str]:
    """Return deterministic signs that extracted PDF layout is damaged.

    ``_quality`` answers whether text is readable prose at all.  These signals
    instead catch structurally damaged yet readable-looking output, such as
    interleaved columns, repeated running headers, or whitespace bloat.
    """
    flags = set()
    normalized = _CID_MARKER_RE.sub(" ", text or "")
    chars = len(normalized)
    if not chars:
        return []
    alpha = sum(c.isalpha() for c in normalized)
    if alpha / chars < _STRUCT_ALPHA_RATIO_MIN:
        flags.add("low_alpha_ratio")
    word_tokens = [
        tok for tok in _WORD_TOKEN_RE.findall(normalized)
        if tok.lower() != "cid"
    ]
    if word_tokens and chars / len(word_tokens) > _STRUCT_CHARS_PER_TOKEN_MAX:
        flags.add("whitespace_bloat")
    lines = []
    # When the caller preserved page boundaries, a repeated line is suspicious
    # only when it recurs on several distinct pages.  Counting raw occurrences
    # made legitimate table rows repeated within one page look like running
    # headers (Attention/Vilt regression audit, 2026-07-23).
    page_lines: dict[str, set[int]] = {}
    has_page_boundaries = "\f" in (text or "")
    alpha_lines = []
    for page_index, page in enumerate((text or "").split("\f")):
        for raw_line in page.splitlines():
            line = _CID_MARKER_RE.sub(" ", raw_line).strip()
            if not any(c.isalpha() for c in line):
                continue
            tokens = _WORD_TOKEN_RE.findall(line)
            tokens = [tok for tok in tokens if tok.lower() != "cid"]
            if tokens:
                alpha_lines.append(len(tokens))
            # Repeated-line detection is for prose/header lines, not formula rows.
            if len(line) > 15 and len(tokens) >= 3:
                lines.append(line)
                page_lines.setdefault(line, set()).add(page_index)
    if len(alpha_lines) >= _STRUCT_FRAGMENTED_LINE_MIN_LINES:
        short = [count <= 2 for count in alpha_lines]
        longest_run = current_run = 0
        for is_short in short:
            current_run = current_run + 1 if is_short else 0
            longest_run = max(longest_run, current_run)
        short_ratio = sum(short) / len(short)
        if (short_ratio >= _STRUCT_FRAGMENTED_LINE_RATIO_MIN
                and longest_run >= _STRUCT_FRAGMENTED_LINE_RUN_MIN):
            flags.add("fragmented_lines")
    if lines:
        if has_page_boundaries:
            repeated = max((len(pages) for pages in page_lines.values()), default=0)
        else:
            # Page-less text still needs repeated-line detection, using the
            # same 15-occurrence threshold as page-aware extraction.
            repeated = Counter(lines).most_common(1)[0][1]
        if repeated >= _STRUCT_REPEATED_LINE_MIN:
            flags.add("repeated_line")
    return sorted(flags)
