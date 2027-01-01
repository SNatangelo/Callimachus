#!/usr/bin/env python3
# core/resolve/sources_versions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Content-version and provenance-relation classification of retrieved sources (preprint vs record).

Split verbatim from core/resolve/sources.py; core.resolve.sources re-exports every name.
"""

import re
import urllib.parse

try:
    from . import provider_config
    from .sources_constants import (
        CONTENT_VERSIONS,
        NON_RECORD_VERSIONS,
        OFFICIALLY_SURFACED_COPY,
        PREPRINT_TITLE_THRESHOLD,
        PUBLISHED_VERSION,
        UNKNOWN_VERSION,
    )
    from .sources_identity_text import _norm, _tokens, _venue_aliases_from_ref
except ImportError:  # direct execution fallback
    from resolve import provider_config
    from resolve.sources_constants import (
        CONTENT_VERSIONS,
        NON_RECORD_VERSIONS,
        OFFICIALLY_SURFACED_COPY,
        PREPRINT_TITLE_THRESHOLD,
        PUBLISHED_VERSION,
        UNKNOWN_VERSION,
    )
    from resolve.sources_identity_text import _norm, _tokens, _venue_aliases_from_ref


# OpenAlex / Unpaywall report a per-location `version` field.
_VERSION_LABELS = {
    "submittedversion": "preprint",
    "acceptedversion": "accepted_manuscript",
    "publishedversion": PUBLISHED_VERSION,
}


def _url_host(url: str | None) -> str:
    if not url:
        return ""
    try:
        host = (urllib.parse.urlparse(url).netloc or "").strip().lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host.split(":", 1)[0]


_PREPRINT_PATTERN_CACHE: tuple[tuple[str, ...], tuple[re.Pattern[str], ...]] | None = None


def _preprint_markers() -> dict[str, tuple[str, ...]]:
    return provider_config.preprint_markers()


def _preprint_doi_patterns() -> tuple[re.Pattern[str], ...]:
    global _PREPRINT_PATTERN_CACHE
    raw_patterns = tuple(_preprint_markers().get("doi_patterns") or ())
    if _PREPRINT_PATTERN_CACHE is None or _PREPRINT_PATTERN_CACHE[0] != raw_patterns:
        _PREPRINT_PATTERN_CACHE = (
            raw_patterns,
            tuple(re.compile(pattern, re.I) for pattern in raw_patterns),
        )
    return _PREPRINT_PATTERN_CACHE[1]


def host_is_preprint(url: str | None) -> bool:
    host = _url_host(url)
    host_suffixes = _preprint_markers().get("host_suffixes") or ()
    return bool(host) and any(host == suffix or host.endswith(f".{suffix}") for suffix in host_suffixes)


def normalize_content_version(version: str | None) -> str | None:
    """Map a provider version string to a canonical content_version value."""
    if version is None:
        return None
    canonical = str(version).strip().lower()
    if canonical in CONTENT_VERSIONS:
        return canonical
    key = re.sub(r"[\s_-]+", "", canonical)
    if not key:
        return None
    return _VERSION_LABELS.get(key, UNKNOWN_VERSION)


def preprint_identity_ok(ref: dict, text: str) -> bool:
    """Stricter identity gate for a non-record version (preprint / accepted manuscript).

    Identity ("same work?") stays separate from version: here we re-check identity at a
    higher bar because the cited identifier cannot vouch for a different-DOI preprint.
    Requires a high overlap of the cited entry's distinctive tokens (title preferred,
    else the raw entry) AND, when a first-author surname is known, its presence in the
    text."""
    ref_tokens = _tokens(ref.get("title") or "") or _tokens(ref.get("raw_entry") or "")
    if not ref_tokens:
        return False
    overlap = len(ref_tokens & _tokens(text)) / len(ref_tokens)
    if overlap < PREPRINT_TITLE_THRESHOLD:
        return False
    surname = str(ref.get("ay_surname") or "").strip().lower()
    if len(surname) >= 3 and surname not in _norm(text):
        return False
    return True


def ref_is_preprint(ref: dict, resolve_result: dict | None = None) -> bool:
    """True when the CITED source is itself a preprint (so reading the preprint is
    faithful to the citation, not a degraded stand-in for a version of record).
    Driven by the cited DOI shape and, when available, the resolver's work type."""
    rr = resolve_result or {}
    if str(rr.get("type") or "").strip().lower() in ("posted-content", "preprint"):
        return True
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(ref.get("doi") or "").strip(),
                 flags=re.IGNORECASE).strip()
    return any(pattern.match(doi) for pattern in _preprint_doi_patterns())


def content_version_for(url: str | None, version: str | None = None) -> str:
    """Resolve the content version of a retrieved text: an already-normalised value is
    kept as-is; otherwise raw provider metadata (`submittedVersion`...) is mapped, then
    a known preprint host, otherwise the version of record (published) when no version
    metadata was supplied. A nonempty unrecognised provider value remains unknown."""
    normalized = version if version in CONTENT_VERSIONS else normalize_content_version(version)
    # PMC's article/JATS routes are authoritative full-text copies.  Candidate
    # providers can attach weaker "preprint" metadata to the same URL; do not
    # let that downgrade an exact PMC article.  Preserve manuscript evidence.
    if normalized == "preprint" and _is_authoritative_pmc_fulltext_url(url):
        return PUBLISHED_VERSION
    return normalized or (
        "preprint" if host_is_preprint(url) else PUBLISHED_VERSION
    )


def _is_authoritative_pmc_fulltext_url(url: str | None) -> bool:
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
    except ValueError:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in {"pmc.ncbi.nlm.nih.gov", "europepmc.org"}:
        return False
    # Covers HTML, PDF, and JATS/XML descendants while requiring an exact PMC
    # article identifier rather than a search/result or citation URL.
    return bool(re.search(r"/(?:articles|article)/(PMC\d+)(?:/|$)", parsed.path, re.I))


def infer_provenance_relation(
    ref: dict,
    text: str,
    *,
    content_version: str | None = None,
) -> str | None:
    """Infer when a non-record copy is surfaced as an official citation-path copy."""
    if content_version not in NON_RECORD_VERSIONS or not text:
        return None
    aliases = _venue_aliases_from_ref(ref)
    if not aliases:
        return None
    front = _norm(text[:4000])
    if not any(marker in front for marker in (
        "published as",
        "published in",
        "appeared in",
        "appears in",
        "accepted at",
        "accepted for",
        "to appear in",
        "conference paper at",
        "workshop paper at",
        "poster at",
    )):
        return None
    cited_year = str(ref.get("year") or "").strip()
    if cited_year and cited_year not in front:
        return None
    if any(alias in front for alias in aliases):
        return OFFICIALLY_SURFACED_COPY
    return None


def non_record_identity_note(
    content_version: str,
    *,
    provenance_relation: str | None = None,
) -> str:
    label = "preprint" if content_version == "preprint" else "accepted manuscript"
    if provenance_relation == OFFICIALLY_SURFACED_COPY:
        return (
            f"retrieved text is the {label} publicly surfaced as an official "
            "citation-path copy; it is not the formal version of record, but it "
            "is not treated as a mismatched fallback"
        )
    return (
        f"retrieved text is the {label}, NOT the version of record; "
        "peer review may have changed the cited passage - verdict is provisional"
    )
