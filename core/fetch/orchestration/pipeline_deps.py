#!/usr/bin/env python3
# core/fetch/orchestration/pipeline_deps.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Construction of the Fetch pipeline dependency boundary."""

from __future__ import annotations

import os

from core.fetch import queue as _fetch_pipeline
from core.fetch.extraction import fetch_html as _fetch_html
from core.fetch.extraction import pdf as _pdf
from core.fetch.extraction.html_classification import (
    classify_html_content,
    _extract_page_text,
)
from core.fetch.extraction.validate import _html_fulltext_ok
from core.fetch.hosts import (
    _pdf_timeout,
    fetch_host_concurrency_limit,
    fetch_host_min_interval,
)
from core.fetch.orchestration.facade import service_module
from core.fetch.orchestration.html_adapters import (
    _abstract_corroborate,
    _decode_html,
    _decode_textual_body,
    _extract_abstract_text,
    _identity_corroboration_text,
    _is_challenge_html,
    _is_challenge_url,
    _is_paywalled_html,
    _landing_identity_profile,
    _meta_map,
    _store_if_new_abstract,
)
from core.fetch.orchestration.store_adapters import (
    _arxiv_version_callback_kwargs,
)
from core.fetch.refdata import _kind_from_url, _looks_pdf_url, _origin_for_method
from core.fetch.storage import fetch_cache as _fetch_cache
from core.fetch.storage import fetch_store as _fetch_store
from core.fetch.transport.http import TIMEOUT_API, _body_looks_html
from core.resolve import providers as _provider_registry
from core.resolve import sources as _sources


def new_fetch_run_context(environ: dict[str, str] | None = None):
    return _fetch_cache.FetchRunContext(
        host_concurrency=fetch_host_concurrency_limit(environ),
        host_min_interval=fetch_host_min_interval(environ),
    )


def _enqueue_landing_candidates(
    queue: list[dict],
    seen: set[str],
    base_url: str,
    html_text: str,
    meta: dict[str, list[str]],
    *,
    ref: dict | None = None,
    email: str | None = None,
    run_dir: str | None = None,
    fetch_context=None,
):
    queue_size = len(queue)
    _fetch_html.enqueue_landing_candidates(
        queue,
        seen,
        base_url,
        html_text,
        meta,
        kind_from_url=_kind_from_url,
        looks_pdf_url=_looks_pdf_url,
    )
    # Standard HTML metadata and links are cheaper and more portable.  Invoke
    # platform APIs only when that normal path exposed no downloadable file.
    if len(queue) != queue_size:
        return None
    items = _provider_registry.landing_items(
        base_url,
        ref=ref,
        email=email,
        kind_from_url=_kind_from_url,
        get_fn=service_module()._provider_get_fn(
            run_dir=run_dir,
            ref_id=(ref or {}).get("id"),
            fetch_context=fetch_context,
        ),
        environ=os.environ,
    )
    return _enqueue_provider_landing_items(queue, seen, items)


def _enqueue_provider_landing_items(queue: list[dict], seen: set[str], items):
    for item in items:
        url = item.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
        candidate = dict(item)
        candidate.setdefault("kind", _kind_from_url(url))
        queue.append(candidate)
    deferred = getattr(items, "fetch_admission_deferred", None)
    if deferred is None:
        return None
    return {
        "deferred_host": getattr(deferred, "host", None),
        "deferred_until": getattr(deferred, "not_before", None),
    }


def _cached_fetch_url(fetch_context, ref: dict | None):
    return lambda url, **kwargs: fetch_context.cached_fetch(
        service_module()._fetch_url,
        url,
        timeout=_pdf_timeout() if kwargs.get("profile") == "pdf" else TIMEOUT_API,
        ref_id=(ref or {}).get("id"),
        **kwargs,
    )


def _landing_enqueuer(email, ref, run_dir, fetch_context):
    return lambda queue, seen, base_url, html_text, meta: service_module()._enqueue_landing_candidates(
        queue, seen, base_url, html_text, meta, ref=ref, email=email,
        run_dir=run_dir, fetch_context=fetch_context,
    )


def _arxiv_aware_store(arxiv_version_get):
    def store_fulltext(*args, **kwargs):
        if len(args) >= 3:
            candidate_ref, resolve_result = args[1:3]
            source_ref = kwargs.get("source_ref")
            if (
                isinstance(candidate_ref, dict)
                and isinstance(resolve_result, dict)
                and isinstance(source_ref, str)
            ):
                kwargs.update(_arxiv_version_callback_kwargs(
                    candidate_ref, resolve_result, source_ref, arxiv_version_get,
                ))
        return service_module()._try_store_fulltext(*args, **kwargs)

    return store_fulltext


def _pipeline_deps(
    *, email: str | None, fetch_context=None, fetch_url=None,
    enqueue_landing_candidates=None, ref: dict | None = None,
    run_dir: str | None = None, deadline: float | None = None,
    arxiv_version_get=None,
):
    """Build the standard pipeline boundary, optionally with injected response I/O."""
    if fetch_url is None:
        if fetch_context is None:
            fetch_context = new_fetch_run_context()
        fetch_url = _cached_fetch_url(fetch_context, ref)
    if enqueue_landing_candidates is None:
        enqueue_landing_candidates = _landing_enqueuer(
            email, ref, run_dir, fetch_context,
        )
    if arxiv_version_get is None:
        arxiv_version_get = service_module()._arxiv_version_get_callback(
            run_dir=run_dir,
            ref_id=(ref or {}).get("id"),
            fetch_context=fetch_context,
            deadline=deadline,
        )
    store_fulltext = _arxiv_aware_store(arxiv_version_get)

    return _fetch_pipeline.FetchPipelineDeps(
        fetch_url=fetch_url,
        pdf_extract=_pdf.extract,
        text_ok=service_module()._text_ok,
        looks_pdf_url=_looks_pdf_url,
        body_looks_html=_body_looks_html,
        decode_html=_decode_html,
        decode_textual_body=_decode_textual_body,
        meta_map=_meta_map,
        enqueue_landing_candidates=enqueue_landing_candidates,
        extract_page_text=_extract_page_text,
        is_paywalled_html=_is_paywalled_html,
        is_challenge_html=_is_challenge_html,
        is_challenge_url=_is_challenge_url,
        html_fulltext_ok=_html_fulltext_ok,
        classify_html_content=classify_html_content,
        identity_corroboration_text=_identity_corroboration_text,
        landing_identity_profile=_landing_identity_profile,
        abstract_corroborate=_abstract_corroborate,
        sustained_paragraph_profile=_fetch_html._sustained_paragraph_profile,
        explicit_cited_route_ok=_fetch_store._explicit_cited_route_ok,
        origin_for_method=_origin_for_method,
        extract_abstract_text=_extract_abstract_text,
        store_if_new_abstract=_store_if_new_abstract,
        try_store_fulltext=store_fulltext,
        park_unreadable=_sources.park_unreadable,
        remember_challenge_host=(
            getattr(fetch_context, "remember_challenge_host", None)
            if fetch_context is not None else None
        ),
        pdf_extract_variants=_pdf.extract_variants,
        pdf_extract_with_quality=_pdf.extract_with_quality,
        pdf_structure_flags=_pdf.structure_flags,
        pdf_extract_native=(getattr(_pdf.extract, "__module__", "") == _pdf.__name__),
        candidate_headers=lambda candidate: _provider_registry.request_headers_for_candidate(
            candidate, environ=os.environ
        ),
    )
