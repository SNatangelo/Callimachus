#!/usr/bin/env python3
# core/fetch/orchestration/html_adapters.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Thin adapters from the Fetch pipeline boundary to HTML/store helpers."""

from __future__ import annotations

from core.fetch.extraction import fetch_html as _fetch_html
from core.fetch.storage import fetch_store as _fetch_store
from core.resolve import sources as _sources


def _decode_html(body: bytes) -> str:
    return _fetch_html.decode_html(body)


def _decode_textual_body(body: bytes, content_type: str | None = None) -> str | None:
    return _fetch_html.decode_textual_body(body, content_type)


def _meta_map(html_text: str) -> dict[str, list[str]]:
    return _fetch_html.meta_map(html_text)


def _extract_abstract_text(html_text: str, meta: dict[str, list[str]]) -> str | None:
    return _fetch_html.extract_abstract_text(html_text, meta)


def _is_paywalled_html(html_text: str) -> bool:
    return _fetch_html.is_paywalled_html(html_text)


def _is_challenge_html(html_text: str) -> bool:
    return _fetch_html.is_challenge_html(html_text)


def _is_challenge_url(url: str | None) -> bool:
    return _fetch_html.is_challenge_url(url)


def _identity_corroboration_text(text: str, meta: dict[str, list[str]]) -> str:
    return _fetch_html.identity_corroboration_text(text, meta)


def _abstract_corroborate(ref: dict, text: str, resolve_result: dict | None = None):
    """Pipeline wrapper for the standard source-identity corroborator."""
    signal, score = _sources.corroborate(ref, text, resolve_result)
    return signal in ("doi", "pmid") or score >= _sources.CORROBORATE_THRESHOLD


def _landing_identity_profile(
    ref: dict,
    resolve_result: dict,
    meta: dict[str, list[str]],
    candidate_context: dict | None = None,
    requested_url: str | None = None,
    final_url: str | None = None,
) -> dict:
    return _fetch_html.landing_identity_profile(
        ref, resolve_result, meta, candidate_context, requested_url, final_url
    )


def _store_if_new_abstract(
    run_dir: str, ref: dict, origin: str, text: str, source_ref: str
) -> dict | None:
    return _fetch_store.store_if_new_abstract(run_dir, ref, origin, text, source_ref)
