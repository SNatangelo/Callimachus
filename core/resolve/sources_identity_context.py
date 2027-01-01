#!/usr/bin/env python3
# core/resolve/sources_identity_context.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identifier-context conflict and weak-metadata abstract invalidation checks.

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import re
import urllib.parse


_DOI_URL_HOSTS = frozenset({"doi.org", "www.doi.org", "dx.doi.org", "www.dx.doi.org"})
_DOI_SHAPE_RE = re.compile(r"10\.\d{4,9}/\S+", re.IGNORECASE)


def _doi_url_value(value: object) -> str | None:
    """Return a normalised DOI only when ``value`` is a DOI resolver URL."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or (parsed.hostname or "").lower() not in _DOI_URL_HOSTS:
        return None
    candidate = urllib.parse.unquote(parsed.path.lstrip("/"))
    match = _DOI_SHAPE_RE.fullmatch(candidate)
    return match.group(0).rstrip(".,;)").lower() if match else None


def _identity_context_identifiers_conflict(contexts: list[dict]) -> bool:
    """Keep contradictory identifiers visible when candidates share a URL.

    Missing identifiers are not disagreements. Local record IDs are comparable
    only within the same provider; global identifiers retain their namespaces.
    This flags competing claims, without deciding which record is authoritative.
    """
    seen: dict[tuple[str, str], str] = {}
    for context in contexts:
        identifiers = context.get("identifiers") or {}
        values = []
        for scheme in ("doi", "pmid", "pmcid", "openalex_id"):
            value = str(identifiers.get(scheme) or "").strip()
            if not value:
                continue
            if scheme == "doi":
                value = _doi_url_value(value) or value.removeprefix("doi:").strip().casefold()
            elif scheme == "pmcid":
                value = value.upper()
            elif scheme == "openalex_id":
                value = value.rstrip("/").rsplit("/", 1)[-1].upper()
            values.append((("global", scheme), value))
        provider = str(context.get("provider") or "").strip().casefold()
        record = str(context.get("provider_record_id") or "").strip()
        if provider and record:
            values.append((("provider", provider), record))
        for key, value in values:
            if key in seen and seen[key] != value:
                return True
            seen[key] = value
    return False


def weak_metadata_abstract_invalidated(
    ref: dict,
    resolve_result: dict,
    fetch_attempts: list[dict] | tuple[dict, ...],
) -> bool:
    """Whether a resolver abstract is unusable after its exact DOI is rejected.

    This is deliberately narrower than a generic fetch failure: it protects
    explicit identifiers and preserves the raw resolver payload for audit.
    """
    if not resolve_result.get("abstract"):
        return False
    if (
        resolve_result.get("via") != "crossref_metadata"
        or resolve_result.get("resolution_basis") != "metadata_search"
    ):
        return False
    if any(str(ref.get(key) or "").strip() for key in ("doi", "pmid", "isbn", "url")):
        return False

    candidate_dois = set()
    for role, links in (
        ("primary", resolve_result.get("fulltext_links") or []),
        ("auxiliary", resolve_result.get("auxiliary_fulltext_links") or []),
    ):
        for link in links:
            if not isinstance(link, dict):
                continue
            discovered_via = str(link.get("discovered_via") or "").lower()
            if discovered_via and discovered_via not in {
                "crossref",
                "crossref_metadata",
            }:
                continue
            if role == "auxiliary" and not discovered_via:
                continue
            doi = _doi_url_value(link.get("url"))
            if doi:
                candidate_dois.add(doi)
    if not candidate_dois:
        return False

    attempts = [attempt for attempt in fetch_attempts if isinstance(attempt, dict)]
    for index, attempt in enumerate(attempts):
        attempted_doi = _doi_url_value(attempt.get("url") or attempt.get("final_url"))
        if attempted_doi not in candidate_dois:
            continue
        if (
            attempt.get("method") == "metadata"
            and attempt.get("origin") == "crossref"
            and attempt.get("outcome") == "identity_mismatch"
            and attempt.get("reason") == "landing page identifier conflict"
        ):
            return not any(later.get("outcome") == "stored" for later in attempts[index + 1:])
    return False
