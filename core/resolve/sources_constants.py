#!/usr/bin/env python3
# core/resolve/sources_constants.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Origin registry, tiers, identity thresholds and content-version vocabulary for retrieved sources.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import threading
from collections.abc import Iterator, Set


TIERS = ["fulltext", "abstract", "web"]          # from most to least reliable
TIER_RANK = {t: i for i, t in enumerate(reversed(TIERS))}  # fulltext ranks highest
_BASE_ORIGINS = frozenset({
    "user", "crossref", "europepmc", "pubmed", "webfetch", "websearch", "websearch_locate", "web_research",
    "manual", "unpaywall", "openlibrary", "openalex", "core", "arxiv", "ssrn", "ocr",
    "googlebooks", "internet_archive_item", "browser_session", "semantic_scholar", "elsevier", "acl", "jmlr", "neurips", "cvf",
    "pmlr", "curated_copies", "openai_reports",
})


def _provider_origins() -> set[str]:
    try:
        from . import providers
    except ImportError:  # direct execution fallback
        from resolve import providers
    origins = set()
    for module in providers.resolve_capable().values():
        origin = providers.origin_name(module)
        if origin:
            origins.add(origin)
    return origins


class _OriginRegistry(Set[str]):
    def _values(self) -> frozenset[str]:
        return _BASE_ORIGINS | frozenset(_provider_origins())

    def __contains__(self, value: object) -> bool:
        return value in self._values()

    def __iter__(self) -> Iterator[str]:
        return iter(self._values())

    def __len__(self) -> int:
        return len(self._values())


ORIGINS = _OriginRegistry()

# Subfolders under sources/ — the run keeps raw originals, parsed text and the OCR
# queue physically separate, so what a tool reads (parsed/) is never confused with
# raw inputs (provided/) or scans still awaiting OCR (ocr_queue/).
PARSED_SUBDIR = "parsed"
PROVIDED_SUBDIR = "provided"
OCR_SUBDIR = "ocr_queue"
_BOOTSTRAP_LOCK = threading.Lock()

# Thresholds (token-overlap entry<->text): strict auto-map, looser corroboration.
AUTO_THRESHOLD = 0.85
CORROBORATE_THRESHOLD = 0.60
# A preprint's DOI differs from the cited (published) DOI, so the strong identifier
# match is unavailable: a token match alone could latch onto a DIFFERENT paper with a
# similar title. For a non-record version we therefore demand a HIGHER title-token
# overlap AND, when known, the first-author surname.
PREPRINT_TITLE_THRESHOLD = 0.75
DOCUMENT_IDENTITY_TITLE_THRESHOLD = 0.75
DOCUMENT_IDENTITY_HEAD_CHARS = 6000
# PDF text extractors sometimes interleave title columns, running heads, or author
# blocks.  This is deliberately stricter than the ordinary head-title gate: it is
# only an escape hatch for an otherwise well identified front page, never a lower
# global title threshold.
DOCUMENT_IDENTITY_SPLIT_TITLE_OVERLAP = 0.85
DOCUMENT_IDENTITY_SPLIT_TITLE_ORDERED_RATIO = 0.85
DOCUMENT_IDENTITY_SPLIT_TITLE_MAX_SPAN_RATIO = 6.0

# Content version of a retrieved full text. Identity ("is this the same work?") and
# version ("preprint or version of record?") are SEPARATE axes — like the three axes
# never merged. Identity is answered by corroborate(); the version comes from provider
# metadata (OpenAlex/Unpaywall `version`) or a known preprint host. A non-record version
# is usable only PROVISIONALLY — never green — because peer review may have changed the
# very passage a claim cites.
PUBLISHED_VERSION = "published"
NON_RECORD_VERSIONS = ("preprint", "accepted_manuscript")
UNKNOWN_VERSION = "unknown"
CONTENT_VERSIONS = (PUBLISHED_VERSION,) + NON_RECORD_VERSIONS + (UNKNOWN_VERSION,)
PROVISIONAL_SOURCE_VERSIONS = NON_RECORD_VERSIONS + (UNKNOWN_VERSION,)
OFFICIALLY_SURFACED_COPY = "officially_surfaced_copy"
PROVENANCE_RELATIONS = (OFFICIALLY_SURFACED_COPY,)
