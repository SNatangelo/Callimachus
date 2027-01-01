#!/usr/bin/env python3
# core/resolve/providers/curated_copies.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Small, auditable catalogue of public author/institutional copies.

Entries are data, not fetch-pipeline branches.  A candidate is emitted only on
an exact title plus compatible first-author/year match; the normal downloaded
document identity gate remains authoritative.
"""

from __future__ import annotations

import re
import unicodedata
import urllib.parse
from ..word_lists import record_list

NAME = "curated_copies"
OFFICIAL_LAYOUT_SPLIT_RELATION = "official_curated_exact_layout_split_document"
MANIFEST = {
    "canonical_hosts": [
        "yann.lecun.com",
        "meyn.ece.ufl.edu",
        "www.cs.toronto.edu",
        "www.image-net.org",
        "clarivate.com",
    ],
}

CATALOGUE = record_list("curated_records", "public_copies", ("title", "first_author", "year", "url"))


def official_canonical_hosts() -> tuple[str, ...]:
    """Hosts belonging to catalogue records explicitly declared official."""
    return tuple(sorted({
        parsed.hostname.lower()
        for entry in CATALOGUE if entry.get("official") is True
        for parsed in (urllib.parse.urlsplit(entry["url"]),)
        if parsed.hostname
    }))


def official_layout_split_catalogue_record(url: str) -> dict | None:
    """Return the sole opt-in record, only for its literal canonical URL.

    The Fetch fallback receives frozen candidate context, so it must recover
    these catalogue-only facts from an exact route rather than trusting
    provider-private candidate fields.
    """
    for entry in CATALOGUE:
        if (
            entry.get("official_identity_fallback") is True
            and url == entry["url"]
        ):
            return entry
    return None


def _norm(value: object) -> str:
    text = "".join(
        char for char in unicodedata.normalize("NFKD", str(value or ""))
        if not unicodedata.combining(char)
    )
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _first_author(ref: dict) -> str | None:
    # Keep author parsing consistent with the resolver.  The import is local
    # because sources imports the provider registry during module setup.
    from core.resolve.sources import _first_author_surname

    raw = str(ref.get("raw_entry") or "")
    title = str(ref.get("title") or "")
    if title:
        match = re.search(re.escape(title), raw, re.IGNORECASE)
        if match:
            raw = raw[:match.start()]
    legacy_first = re.split(r",|\s+(?:and|&)\s+", raw, maxsplit=1)[0]
    tokens = _norm(legacy_first).split()
    legacy_surname = tokens[-1] if tokens else None
    surname = _first_author_surname(ref)
    # Preserve the catalogue's established initial-first and institutional
    # forms, which the consolidated parser cannot always disambiguate.
    if re.match(r"\s*[A-Z]\.\s+", raw) or not surname:
        return legacy_surname
    return surname


def _normalized_doi(value: object) -> str:
    text = urllib.parse.unquote(str(value or "")).strip()
    text = re.sub(r"^https?://(?:www\.)?(?:dx\.)?doi\.org/", "", text, flags=re.I)
    text = re.sub(r"^doi:\s*", "", text, flags=re.I)
    return text.casefold().rstrip(".,;")


def _match(ref: dict) -> dict | None:
    title = _norm(ref.get("title"))
    author = _first_author(ref)
    try:
        year = int(ref.get("year")) if ref.get("year") is not None else None
    except (TypeError, ValueError):
        year = None
    for entry in CATALOGUE:
        if title != _norm(entry["title"]):
            continue
        entry_doi = _normalized_doi(entry.get("doi"))
        ref_doi = _normalized_doi(ref.get("doi"))
        if entry.get("require_doi") and not ref_doi:
            continue
        if entry_doi and ref_doi and entry_doi != ref_doi:
            continue
        if entry.get("require_author_year"):
            if author != entry["first_author"] or year != entry["year"]:
                continue
        else:
            # Preserve the catalogue's original tolerant behaviour for legacy
            # author copies whose citations omit an author or year.  Records
            # marked ``require_author_year`` deliberately require both.
            if author and author != entry["first_author"]:
                continue
            if year is not None and year != entry["year"]:
                continue
        raw = _norm(ref.get("raw_entry"))
        if any(_norm(marker) not in raw for marker in entry.get("require_raw_markers", ())):
            continue
        version = entry.get("require_raw_version")
        if version and not re.search(
            rf"(?<![0-9A-Za-z.-]){re.escape(str(version))}(?![0-9A-Za-z.-])",
            str(ref.get("raw_entry") or ""),
            re.IGNORECASE,
        ):
            continue
        return entry
    return None


def candidate_items(ref: dict, **kwargs) -> list[dict]:
    entry = _match(ref) if isinstance(ref, dict) else None
    if entry is None:
        return []
    identifiers = {"doi": entry["doi"]} if entry.get("doi") else {}
    identity_context = {
        "provider": NAME,
        "title": entry["title"],
        "year": entry["year"],
        "first_author": entry["first_author"],
        "identifiers": identifiers,
        "source_confidence": 0.98,
    }
    if entry.get("official") is True:
        identity_context.update({
            "official": True,
            "canonical_host": True,
            "canonical_url": entry["url"],
        })
    if entry.get("official_identity_fallback") is True:
        identity_context["official_document_relation"] = OFFICIAL_LAYOUT_SPLIT_RELATION
    return [{
        "method": NAME,
        "url": entry["url"],
        "kind": entry.get("kind", "pdf"),
        "content_type": entry.get("content_type", "application/pdf"),
        "content_version": "published",
        "discovered_via": NAME,
        "provenance": [NAME, "catalogue"],
        "discovery_reason": f"exact {entry['copy_kind']} catalogue match",
        "identity_context": identity_context,
    }]
