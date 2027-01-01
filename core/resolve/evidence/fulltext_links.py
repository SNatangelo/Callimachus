#!/usr/bin/env python3
# core/resolve/evidence/fulltext_links.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Full-text link merging, capture and identity-context helpers for resolver results."""

import json
import re
import urllib.parse

try:
    from .. import provider_config
    from .. import sources as _sources
    from ..decision import _has_published_journal_unit
    from ..matching.titles import _title_key
except ImportError:  # direct execution
    from resolve import provider_config
    from resolve import sources as _sources
    from resolve.decision import _has_published_journal_unit
    from resolve.matching.titles import _title_key


def _merge_fulltext_links(primary: list[dict] | None, extra: list[dict] | None) -> list[dict]:
    out = []
    by_url = {}
    for item in list(primary or []) + list(extra or []):
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        key = url or json.dumps(item, sort_keys=True, ensure_ascii=False)
        if key not in by_url:
            row = dict(item)
            by_url[key] = row
            out.append(row)
            continue
        current = by_url[key]
        contexts = []
        for context in (
            current.get("identity_context"),
            *(current.get("identity_contexts") or []),
            item.get("identity_context"),
            *(item.get("identity_contexts") or []),
        ):
            if isinstance(context, dict) and context not in contexts:
                contexts.append(context)
        if contexts:
            current["identity_context"] = contexts[0]
            if len(contexts) > 1:
                current["identity_contexts"] = contexts
                titles = {_title_key(ctx.get("title")) for ctx in contexts if ctx.get("title")}
                current["identity_context_conflict"] = bool(
                    current.get("identity_context_conflict") or item.get("identity_context_conflict")
                    or len(titles) > 1 or _sources._identity_context_identifiers_conflict(contexts)
                )
        provenance = list(current.get("provenance") or [])
        for value in (
            current.get("discovered_via"),
            item.get("discovered_via"),
            *((item.get("provenance") or [])),
        ):
            if value and value not in provenance:
                provenance.append(value)
        if provenance:
            current["provenance"] = provenance
    return out


def _candidate_identity_context(candidate: dict, via: str, link: dict | None = None) -> dict:
    """Build immutable per-link identity/provenance for downstream fetch probes."""
    link = link or {}
    metadata_match = candidate.get("metadata_match") or {}
    identifiers = {}
    doi = _result_doi(candidate)
    if doi:
        identifiers["doi"] = doi
    resolved = candidate.get("resolved_identifier") or {}
    if resolved.get("type") and resolved.get("value"):
        identifiers[str(resolved["type"])] = str(resolved["value"])
    url = str(link.get("url") or "")
    arxiv_match = re.search(r"arxiv\.org/(?:abs|pdf)/([^/?#]+?)(?:\.pdf)?$", url, re.I)
    if arxiv_match:
        identifiers.setdefault("arxiv_id", arxiv_match.group(1))
    confidence = candidate.get("existence_confidence")
    confidence_value = {"high": 0.98, "medium": 0.85, "low": 0.50}.get(confidence)
    score = metadata_match.get("score")
    if isinstance(score, (int, float)):
        confidence_value = float(score)
    host = urllib.parse.urlparse(url).netloc.lower().split(":", 1)[0]
    canonical_hosts = set(provider_config.provider_canonical_hosts())
    canonical_hosts.update(provider_config.load().get("jmlr_hosts") or [])
    context = {
        "title": candidate.get("matched_title"),
        "authors": list(candidate.get("matched_authors") or []),
        "year": metadata_match.get("matched_year") or candidate.get("matched_year"),
        "identifiers": identifiers,
        "provider": via,
        "provider_record_id": candidate.get("paper_id") or candidate.get("record_id"),
        "source_confidence": confidence_value,
        "canonical_host": any(host == suffix or host.endswith(f".{suffix}") for suffix in canonical_hosts),
    }
    # A resolver may attach an immutable, record-specific document relation to
    # one link.  Keep it with that link rather than inferring it from a host.
    # This is used only by narrowly scoped Fetch identity routes.
    if isinstance(link.get("identity_context"), dict):
        link_context = link["identity_context"]
        context.update(link_context)
        # Extra provider IDs must not erase an independently resolved DOI.
        # Explicit per-link values still take precedence for registered aliases.
        context["identifiers"] = {**identifiers, **(link_context.get("identifiers") or {})}
    return {key: value for key, value in context.items() if value not in (None, "", [], {})}


# Content-type tokens that denote a usable full-text resource. Crossref link
# objects carry the MIME type ("application/pdf"); OpenAlex-derived links use
# the short tag "pdf"; arXiv abstracts may be delivered as "text/plain".
_FULLTEXT_CONTENT_TYPES = ("application/pdf", "pdf", "text/plain")


def _links_have_fulltext(links: list[dict] | None) -> bool:
    return any(
        link.get("content_type") in _FULLTEXT_CONTENT_TYPES
        for link in (links or [])
        if isinstance(link, dict)
    )


def _capture_auxiliary_fulltext_links(
    target: dict,
    *,
    via: str,
    links: list[dict] | None,
    candidate: dict | None = None,
) -> bool:
    tagged = []
    for item in links or []:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row.setdefault("discovered_via", via)
        if candidate is not None:
            context = row.get("identity_context")
            if (
                isinstance(context, dict)
                and context.get("provider") == "openalex"
                and context.get("provider_record_id")
            ):
                row["identity_context"] = _candidate_identity_context(candidate, via, row)
            else:
                row.setdefault("identity_context", _candidate_identity_context(candidate, via, row))
        tagged.append(row)
    if not tagged:
        return False
    target["auxiliary_fulltext_links"] = _merge_fulltext_links(
        target.get("auxiliary_fulltext_links"),
        tagged,
    )
    return _links_have_fulltext(tagged)


def _result_has_fulltext(result: dict | None) -> bool:
    """True when a resolver result carries at least one PDF fulltext link.

    Accepts both the Crossref MIME form ("application/pdf") and the short
    OpenAlex form ("pdf").
    """
    if not result:
        return False
    return _links_have_fulltext(result.get("fulltext_links"))


def _result_doi(result: dict | None) -> str:
    if not result:
        return ""
    doi = str(result.get("doi") or "").strip()
    if doi:
        return re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    for link in result.get("fulltext_links") or []:
        url = str((link or {}).get("url") or "").strip()
        m = re.search(r"doi\.org/(10\.[^/\s]+/.+)$", url, flags=re.IGNORECASE)
        if m:
            return m.group(1)
    return ""


def _without_published_preprint_links(ref: dict | None, result: dict) -> dict:
    """Keep explicitly marked preprint files out of a published citation's content."""
    if not _has_published_journal_unit(ref):
        return result
    sources = _sources
    content_version_for = getattr(sources, "content_version_for", None)
    host_is_preprint = getattr(sources, "host_is_preprint", None)
    if not callable(content_version_for):
        return result

    def keep_link(link: object) -> bool:
        if not isinstance(link, dict):
            return True
        is_preprint = content_version_for(
            link.get("url"), link.get("content_version")
        ) == "preprint"
        if not is_preprint and callable(host_is_preprint):
            is_preprint = host_is_preprint(link.get("url"))
        return not is_preprint

    filtered = dict(result)
    for field in ("fulltext_links", "auxiliary_fulltext_links"):
        links = filtered.get(field)
        if isinstance(links, list):
            kept = [link for link in links if keep_link(link)]
            if kept != links:
                filtered[field] = kept
    return filtered
