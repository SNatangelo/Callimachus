#!/usr/bin/env python3
# core/parse/biblio/two_lists.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The refusal of a document with two numbered lists that both could be the bibliography."""

import re


# What helps in every format.  A scope in the heading ("References for Chapter 1") does
# not: HTML lists are refused before their headings are read.
MERGE_OR_REMOVE = (
    "Merge the two lists or renumber them into one sequence (and update the citations to "
    "match), or remove the one that is not the bibliography, then run again.")

# Control characters other than white space, and the marks that reverse the text direction.
_UNSEEN_RE = re.compile(
    r"[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class TwoNumberedLists(ValueError):
    """Two numbered lists restart their numbering: a citation [1] could mean either."""


def first_words(entry: str, limit: int = 60) -> str:
    """The opening of an entry, safe inside double quotes and in a desktop label."""
    text = " ".join(re.sub(r'["<>]', " ", _UNSEEN_RE.sub("", entry)).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" .,;:") + "…"


def two_lists_from_one(first: str, second: str) -> TwoNumberedLists:
    """The error for two lists that both start from 1, given the first entry of each.

    The desktop reads the words after "open with" (core/gui/analysis/activity_text.py)."""
    return TwoNumberedLists(
        "the bibliography holds two numbered lists, both starting from 1; they open with "
        f'"{first_words(first)}" and "{first_words(second)}".  A citation [1] in the text '
        "could point to either, so the program stops instead of guessing.  " + MERGE_OR_REMOVE)
