#!/usr/bin/env python3
# core/fetch/storage/fetch_origin.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Origin and abstract storage helpers for fetch storage."""

from __future__ import annotations

try:
    from core.resolve import sources as _sources
except ImportError:
    import sources as _sources

from core.fetch.storage.fetch_library import _library_ref_for_resolution, library_resolution
from core.infra.db import RunRepository
from core.shared.url_text import without_unreadable_url


def metadata_origin(resolve_result: dict) -> str:
    via = str(resolve_result.get("via") or "").lower()
    if "europepmc" in via:
        return "europepmc"
    if "crossref" in via:
        return "crossref"
    return "webfetch"


def _web_search_identity(resolve_result: dict | None) -> bool:
    """True when the resolution was recovered by web search of a non-scholarly,
    link-less citation (e.g. the institutional-report resolver). Such content is
    stored as externally-corroborated so its claims can never be fully green.

    Keyed on ``resolution_basis`` (a persisted resolve column that survives the
    round-trip to the database and back into fetch) as well as the in-memory
    ``identity_basis`` hint, so the cap holds regardless of which one is present."""
    rr = resolve_result or {}
    return (str(rr.get("identity_basis") or "") == "web_search"
            or str(rr.get("resolution_basis") or "") == "institutional_web")


def origin_for_method(
    method: str,
    resolve_result: dict,
    candidate_context: dict | None = None,
) -> str:
    if method in _sources.ORIGINS:
        return method
    provider = str((candidate_context or {}).get("provider") or "").strip().lower()
    if provider:
        try:
            from core.resolve import providers as provider_registry
            provider = provider_registry.provider_name_for_via(provider) or provider
        except ImportError:
            pass
        provider = str(provider).removesuffix("_search")
        if provider in _sources.ORIGINS:
            return provider
    if method == "metadata":
        return metadata_origin(resolve_result)
    return "webfetch"


def abstract_origin(resolve_result: dict) -> str:
    via = str(resolve_result.get("abstract_via") or resolve_result.get("via") or "").strip().lower()
    if via in _sources.ORIGINS:
        return via
    try:
        from core.resolve import providers as provider_registry
    except ImportError:
        return "webfetch"
    provider = provider_registry.provider_name_for_via(via)
    if provider in _sources.ORIGINS:
        return provider
    return "webfetch"


def abstract_source_ref(resolve_result: dict) -> str:
    via = resolve_result.get("abstract_via") or resolve_result.get("via") or abstract_origin(resolve_result)
    return resolve_result.get("url") or f"resolve:{via}"


def _persisted_resolve_result(run_dir: str, ref_id: str) -> dict | None:
    """This reference's persisted resolve export; no other reference's row is read."""
    from core.infra.db.resolve.result_records import _resolve_result_export_dict

    repo = RunRepository.open_readonly(run_dir)
    try:
        record = repo.get_resolve_result(ref_id)
    finally:
        repo.close()
    return None if record is None else _resolve_result_export_dict(record)


def store_if_new_abstract(
    run_dir: str, ref: dict, origin: str, text: str, source_ref: str
) -> dict | None:
    man = _sources.load_manifest(run_dir)
    existing = [
        e
        for e in man.get("entries", [])
        if e.get("ref_id") == ref["id"] and e.get("tier") == "abstract"
    ]
    if existing:
        return existing[0]
    sig, score = _sources.corroborate(ref, text)
    # Declared identifiers nothing verified must not become Library aliases:
    # filter against the run's persisted resolve result (absent = unresolved).
    resolve_result = _persisted_resolve_result(run_dir, ref["id"])
    return _sources.store_text(
        run_dir,
        without_unreadable_url(ref),
        "abstract",
        origin,
        text,
        source_ref=source_ref,
        mapping="auto" if sig in ("doi", "pmid") else "tokens",
        signal=sig,
        score=score,
        library_ref=_library_ref_for_resolution(
            ref, library_resolution(run_dir, ref["id"], resolve_result)),
    )


def store_resolver_abstract_if_present(run_dir: str, ref: dict, resolve_result: dict) -> dict | None:
    abstract = resolve_result.get("abstract")
    if not abstract:
        return None
    return store_if_new_abstract(
        run_dir,
        ref,
        abstract_origin(resolve_result),
        abstract,
        abstract_source_ref(resolve_result),
    )
