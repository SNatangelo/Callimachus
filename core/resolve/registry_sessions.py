#!/usr/bin/env python3
# core/resolve/registry_sessions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Resolver-registry access, phase-scoped provider sessions, batch priming and provider-facing key/link helpers."""

import importlib
import os
import re

try:
    from . import providers as resolver_modules, http as _http
    from .identifiers import _doi_authority_session
    from .matching.titles import _article_like_resolution_candidate
    from .doi_values import _doi_is_superseded_by_authority, _normalized_declared_doi
except ImportError:  # direct execution
    from resolve import providers as resolver_modules
    _http = importlib.import_module('resolve.http')
    from resolve.identifiers import _doi_authority_session
    from resolve.matching.titles import _article_like_resolution_candidate
    from resolve.doi_values import _doi_is_superseded_by_authority, _normalized_declared_doi


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")

def _tex_strip_braces(raw: str) -> str:
    r"""Remove LaTeX braces from a string, preserving the content inside.

    ``{\L}ukasz`` → ``ukasz``, ``{NIPS}`` → ``NIPS``,
    ``{Advances in Neural...}`` → ``Advances in Neural...``.
    """
    return re.sub(r"[{}]", "", raw)


def _configured_key(env_name: str) -> str | None:
    value = str(os.environ.get(env_name) or "").strip()
    return value or None


def _content_type_hint(url: str | None, kind: str | None = None) -> str:
    kind_text = str(kind or "").lower()
    url_text = str(url or "").lower()
    if "pdf" in kind_text or url_text.endswith(".pdf"):
        return "pdf"
    if "doi" in kind_text or "doi.org/" in url_text:
        return "doi"
    if "html" in kind_text or kind_text == "landing_page":
        return "html"
    return "link"


def prime_doi_authority_session(session, refs: list[dict]) -> set[str]:
    """Verify declared DOI authority before phase batch providers are primed."""
    deferred_ref_ids: set[str] = set()
    for ref in refs:
        doi = _normalized_declared_doi(ref)
        if doi and not _doi_is_superseded_by_authority(ref):
            try:
                result = session.authority(doi, ref_id=ref.get("id"))
            except _http.ProviderCooldownDeferred:
                deferred_ref_ids.add(str(ref.get("id") or ""))
                continue
            if result.get("status") != "resolved":
                deferred_ref_ids.add(str(ref.get("id") or ""))
    return deferred_ref_ids


def _routing_authority_for_batch(doi: str, *, ref_id=None) -> dict:
    """Reuse preflight evidence for batch routing without another authority call."""
    session = _doi_authority_session.get()
    if session is None:
        return _resolve_module()._doi_authority(doi, ref_id=ref_id)
    result = session.routing_authority(doi)
    return (
        result if isinstance(result, dict)
        else session.authority(doi, ref_id=ref_id)
    )


# Phase 2 registry overrides: resolver iteration is routed through
# file-backed modules and core/resolve/providers.json.
def _resolver_registry() -> dict[str, object]:
    return resolver_modules.resolve_capable()


def new_openalex_batch_session():
    """Create the opt-in, phase-scoped OpenAlex DOI batch accelerator."""
    from .providers import openalex

    return openalex.new_batch_session() if openalex.batch_enabled() else None


def bind_openalex_batch_session(session):
    from .providers import openalex

    return openalex.bind_batch_session(session)


def _declared_doi_batch_items(refs: list[dict]) -> list[tuple[str, str]]:
    return [
        (ref["id"], ref.get("doi"))
        for ref in refs
        if _article_like_resolution_candidate(ref)
        and _resolve_module()._normalize_doi_value(ref.get("doi"))
        and not _doi_is_superseded_by_authority(ref)
        and _resolve_module()._routing_authority_for_batch(
            _normalized_declared_doi(ref), ref_id=ref.get("id"),
        ).get("status") == "resolved"
    ]


def prime_openalex_batch_session(session, refs: list[dict]) -> None:
    """Prime declared DOI records without assigning resolver outcomes."""
    from .providers import openalex

    items = _declared_doi_batch_items(refs)
    if items:
        with resolver_modules.credential_scope_for_resolver(openalex):
            session.prime_many(
                items,
                get_fn=_resolve_module()._get,
                normalize_doi=_resolve_module()._normalize_doi_value,
                email=_http._CONTACT_EMAIL,
            )


def new_semantic_scholar_batch_session():
    """Create the opt-in, phase-scoped Semantic Scholar DOI batch accelerator."""
    from .providers import semantic_scholar

    return semantic_scholar.new_batch_session() if semantic_scholar.batch_enabled() else None


def bind_semantic_scholar_batch_session(session):
    from .providers import semantic_scholar

    return semantic_scholar.bind_batch_session(session)


def new_pubmed_batch_session():
    """Create the opt-in, phase-scoped PubMed EFetch batch accelerator."""
    from .providers import europepmc

    return europepmc.new_pubmed_batch_session() if europepmc.pubmed_batch_enabled() else None


def bind_pubmed_batch_session(session):
    from .providers import europepmc

    return europepmc.bind_pubmed_batch_session(session)


def new_pmc_idconv_batch_session():
    from .providers import europepmc

    return europepmc.new_pmc_idconv_batch_session() if europepmc.pubmed_batch_enabled() else None


def bind_pmc_idconv_batch_session(session):
    from .providers import europepmc
    return europepmc.bind_pmc_idconv_batch_session(session)


def prime_pmc_idconv_batch_session(session, refs: list[dict]) -> None:
    items = [
        (ref["id"], ref.get("pmid"))
        for ref in refs
        if _article_like_resolution_candidate(ref)
        and str(ref.get("pmid") or "").strip().isdigit()
    ]
    if items:
        session.prime_many(items, get_fn=_resolve_module()._get, ncbi_url=_resolve_module()._ncbi_url)


def prime_pubmed_batch_session(session, refs: list[dict]) -> None:
    """Prime declared PMID metadata without deriving or admitting identifiers."""
    items = [
        (ref["id"], ref.get("pmid"))
        for ref in refs
        if _article_like_resolution_candidate(ref)
        and str(ref.get("pmid") or "").strip()
    ]
    if items:
        session.prime_many(items, get_fn=_resolve_module()._get, ncbi_url=_resolve_module()._ncbi_url)


def _load_fallback_order() -> list[str]:
    """Return resolver order from core/resolve/providers.json plus discovery merge."""
    return resolver_modules.load_order()


def _crossref_resolver_module():
    module = _resolve_module()._resolver_registry().get("crossref_metadata")
    if module is None:
        raise RuntimeError("crossref_metadata resolver missing")
    return module


def _acl_resolver_module():
    return _resolve_module()._resolver_registry().get("acl_search")


def new_scholar_archive_circuit_session():
    from .providers import scholar_archive

    return scholar_archive.new_circuit_session()


def bind_scholar_archive_circuit_session(session):
    from .providers import scholar_archive

    return scholar_archive.bind_circuit_session(session)


def _call_registry_resolver(
    module, ref: dict, *, mode: str | None = None,
    identifier: dict | None = None,
) -> dict | None:
    # Route the current mapping-or-null resolver contract through the registry's
    # diagnostic normalizer.
    if mode is None and identifier is None:
        return resolver_modules.call_resolver(module, ref)
    return resolver_modules.call_resolver(
        module, ref, mode=mode, identifier=identifier,
    )
