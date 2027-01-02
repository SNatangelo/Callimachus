#!/usr/bin/env python3
# core/parse/manuscript_input.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Parse refusals and the manuscript input digest (moved verbatim from parse_manuscript)."""

import hashlib


class CitationMarkersLost(ValueError):
    """The document's citation markers are not in the file we were given.

    Raised, rather than warned, when the format cannot represent them at all: there
    is nothing to salvage and no reason to spend a verification run on 40% of a
    manuscript.  The fix is not in our code, it is a better copy of the paper."""

    headline = "Refusing to verify a manuscript whose citations are missing."


class CitationsWithoutList(CitationMarkersLost):
    """The same refusal when the markers were read, but could not be linked to the lists."""

    headline = "Refusing to verify a manuscript whose citations cannot be matched to a reference list."


class ManuscriptInputChanged(ValueError):
    """The file's contents changed while being parsed."""


def _sha256_file(path: str) -> str:
    """Return a streaming SHA-256 digest without relying on Python 3.11 APIs."""
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
