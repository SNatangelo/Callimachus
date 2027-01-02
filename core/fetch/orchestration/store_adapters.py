#!/usr/bin/env python3
# core/fetch/orchestration/store_adapters.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Full-text store wrapper, arXiv version callbacks and the Springer JATS gate."""

from __future__ import annotations

import re
import urllib.parse

from core.fetch.orchestration.facade import service_module
from core.fetch.refdata import _normalize_doi
from core.fetch.storage import fetch_store as _fetch_store
from core.fetch.transport.http import TIMEOUT_API
from core.resolve import sources as _sources


def _try_store_fulltext(
    run_dir: str,
    ref: dict,
    resolve_result: dict,
    text: str,
    *,
    method: str,
    source_ref: str,
    extract_method: str | None = None,
    identity_extract_text: str | None = None,
    corroborate_text: str | None = None,
    content_version: str | None = None,
    candidate_context: dict | None = None,
    identity_extract_method: str | None = None,
    extraction_flags: list[str] | None = None,
    redirect_chain: list | None = None,
    original_source_path: str | None = None,
    original_source_bytes: bytes | None = None,
    original_file_format: str | None = None,
    source_metadata: dict | None = None,
    arxiv_version_get=None,
) -> dict:
    store_kwargs = {
        "method": method,
        "source_ref": source_ref,
        "extract_method": extract_method,
        "identity_extract_text": identity_extract_text,
        "corroborate_text": corroborate_text,
        "content_version": content_version,
        "candidate_context": candidate_context,
        "identity_extract_method": identity_extract_method,
        "extraction_flags": extraction_flags,
        "redirect_chain": redirect_chain,
        "original_source_path": original_source_path,
        "original_source_bytes": original_source_bytes,
        "original_file_format": original_file_format,
        "source_metadata": source_metadata,
    }
    if callable(arxiv_version_get):
        store_kwargs["arxiv_version_get"] = arxiv_version_get
    return _fetch_store.try_store_fulltext(
        run_dir,
        ref,
        resolve_result,
        text,
        **store_kwargs,
    )


def _arxiv_version_get_callback(
    *, run_dir: str | None, ref_id: str | None, fetch_context, deadline: float | None,
):
    """Build a traced provider GET callback for one reference's arXiv version check."""
    provider_get = service_module()._provider_get_fn(
        run_dir=run_dir,
        ref_id=ref_id,
        fetch_context=fetch_context,
        deadline=deadline,
    )

    def get_arxiv_atom(request_url: str):
        return provider_get(
            request_url,
            timeout=TIMEOUT_API,
            profile="api",
            accept="application/atom+xml",
            include_effective_url=True,
        )

    return get_arxiv_atom


def _arxiv_version_callback_kwargs(
    ref: dict, resolve_result: dict, source_ref: str, callback,
) -> dict:
    """Pass the optional callback only for a reference or route with an arXiv ID."""
    if not callable(callback):
        return {}
    values = [
        source_ref,
        ref.get("url"),
        ref.get("doi"),
        ref.get("raw_entry"),
        resolve_result.get("doi"),
    ]
    resolved_identifier = resolve_result.get("resolved_identifier")
    if isinstance(resolved_identifier, dict):
        values.append(resolved_identifier.get("value"))
    identifiers = resolve_result.get("identifiers")
    if isinstance(identifiers, dict):
        values.append(identifiers.get("arxiv_id"))
    if not any(_fetch_store._arxiv_id(value) for value in values):
        return {}
    return {"arxiv_version_get": callback}


def _springer_jats_source_url_ok(item: dict, context_doi: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(str(item.get("source_ref") or item.get("url") or ""))
        port = parsed.port
    except ValueError:
        return False
    expected_query = {"q": [f"doi:{context_doi}"], "p": ["1"], "s": ["1"]}
    if (
        parsed.scheme.lower() != "https"
        or (parsed.hostname or "").lower() != "api.springernature.com"
        or port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path != "/openaccess/jats"
        or parsed.fragment
        or urllib.parse.parse_qs(parsed.query, keep_blank_values=True) != expected_query
    ):
        return False
    return True


def _trusted_springer_jats_identity_extract(
    item: dict,
    cited_ref: dict,
    *,
    resolved_doi: str | None = None,
) -> tuple[str | None, str | None]:
    """Accept a separate identity extract only from the exact Springer JATS path."""
    context = item.get("identity_context")
    if (
        item.get("_direct_provider") != "springer_openaccess"
        or item.get("method") != "springer_openaccess"
        or item.get("extract_method") != "api_jats"
        or item.get("identity_extract_method") != "api_jats_front"
        or not isinstance(context, dict)
        or context.get("provider") != "springer_openaccess"
    ):
        return None, None
    identity_text = item.get("identity_extract_text")
    if not isinstance(identity_text, str) or not identity_text:
        return None, None
    identifiers = context.get("identifiers")
    if not isinstance(identifiers, dict):
        return None, None
    context_doi = _normalize_doi(identifiers.get("doi"))
    # DOIs compare without case: the provider lower-cases them, a citation may not.
    declared_doi = (_normalize_doi(cited_ref.get("doi")) or "").lower()
    expected_doi = (_normalize_doi(resolved_doi) or "").lower() or declared_doi
    if (
        not context_doi
        or not expected_doi
        or context_doi.lower() != expected_doi
        or (declared_doi and declared_doi != expected_doi)
    ):
        return None, None
    surname = _sources._first_author_surname(cited_ref)
    if surname and not re.search(rf"(?<!\w){re.escape(surname)}(?!\w)", identity_text, re.I):
        return None, None
    if not _springer_jats_source_url_ok(item, context_doi):
        return None, None
    return identity_text, "api_jats_front"
