#!/usr/bin/env python3
# core/resolve/matching/generic_title_terms.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Title words every paper of a field shares, and so identify no work.

A cited title and a record title that share "placebo", "lung", "cancer" and "after"
agree on the subject of the paper, not on which paper it is.  A partial title overlap
that rests on these words alone is no support for a declared identifier.
"""

from __future__ import annotations

from .titles_scoring import _title_pair_tokens
from ..word_lists import word_list

# Closed list: words of a medical or scientific title that name the field, the design
# or the population, never the work.  A drug, a gene, a method or a place is not here.
GENERIC_TITLE_TERMS = frozenset(word_list("title_words", "generic_words"))


def shared_terms_are_generic(
    matched_title: str | None, raw_entry: str | None, cited_title: str | None = None,
) -> bool:
    """Whether the cited work differs from the record: every word the record title shares
    with the entry is generic.  When a title was parsed, it must also carry a distinctive
    word the record title lacks: a cited title that is only a generic subset of the record
    title ("Early breast cancer" against its guideline title) is a shortened citation, not
    another work.  Without a parsed title, the shared words alone decide."""
    if not matched_title or not raw_entry:
        return False
    title_tokens, entry_tokens = _title_pair_tokens(matched_title, raw_entry)
    shared = title_tokens & entry_tokens
    if not shared or not shared <= GENERIC_TITLE_TERMS:
        return False
    if not cited_title:
        return True
    record_tokens, cited_tokens = _title_pair_tokens(matched_title, cited_title)
    return bool(cited_tokens - record_tokens - GENERIC_TITLE_TERMS)
