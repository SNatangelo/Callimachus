#!/usr/bin/env python3
# core/fetch/storage/fetch_corroboration.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Corroboration steps of ``try_store_fulltext``: which check answered, and the
citation-only re-check that a resolver-title match must survive."""

from __future__ import annotations

try:
    from core.resolve import sources as _sources
except ImportError:
    import sources as _sources

from core.fetch.storage.fetch_cited_route import corroborated


def corroborate_document(
    ref: dict, document_text: str, resolution: dict | None, landing_text: str | None,
) -> tuple[str, float, dict]:
    """``(signal, score, detail)`` for the document, with landing metadata as a booster.

    Metadata appended by an HTML landing page can supply only an explicit
    identifier signal.  Its title and generic tokens describe the landing, not
    the extracted document, so they must never improve corroboration.
    """
    detail: dict = {}
    sig, score = _sources.corroborate(ref, document_text, resolution, detail=detail)
    if not landing_text:
        return sig, score, detail
    metadata_detail: dict = {}
    metadata_sig, metadata_score = _sources.corroborate(
        ref, landing_text, resolution, detail=metadata_detail
    )
    # Resolver-title corroboration is deliberately ignored for landing
    # metadata, but it can precede a cited PMID in ``corroborate``.  Retry
    # without resolver context solely to recover a cited identifier.
    if metadata_sig not in ("doi", "pmid"):
        metadata_detail = {}
        metadata_sig, metadata_score = _sources.corroborate(
            ref, landing_text, None, detail=metadata_detail
        )
    if metadata_sig in ("doi", "pmid"):
        return metadata_sig, metadata_score, metadata_detail
    return sig, score, detail


def citation_only_recheck(
    ref: dict, document_text: str, method: str, identity_probe: dict,
    sig: str, score: float, detail: dict,
) -> tuple[dict | None, str, float, dict]:
    """Re-check a resolver-title corroboration against the citation alone.

    Returns ``(rejection, signal, score, detail)``.  ``rejection`` is an
    ``identity_inconclusive`` result when the citation alone does not
    corroborate; otherwise ``None`` with the citation-only signal.  A
    corroboration that did not rest on the resolver title is returned unchanged.
    """
    if detail.get("branch") != "resolver_title":
        return None, sig, score, detail
    only_detail: dict = {}
    only_sig, only_score = _sources.corroborate(ref, document_text, None, detail=only_detail)
    if corroborated(only_sig, only_score):
        return None, only_sig, only_score, only_detail
    return {
        "status": "identity_inconclusive",
        "method": method,
        "reason": identity_probe.get("reason")
        or "document front matter did not match the cited source identity",
        "corroborate_signal": only_sig,
        "corroborate_score": only_score,
        "corroborate_branch": only_detail.get("branch"),
        "corroborate_resolve_status": only_detail.get("resolve_status"),
        "identity_probe": identity_probe,
        "reason_code": identity_probe.get("reason_code"),
    }, only_sig, only_score, only_detail
