#!/usr/bin/env python3
# core/resolve/resolve_entry.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Public resolve entry points, CLI, discovery completion and Semantic Scholar resume."""

import importlib
import os
import json
import argparse
import re

try:
    from . import (
        sources as _sources, providers as resolver_modules, policy as resolver_policy,
        http as _http,
    )
    from core.infra import perf as _perf
    from .books import _extract_book_title
    from .identifiers import (
        bind_doi_authority_session as _bind_doi_authority_session, DoiAuthoritySession,
        _doi_authority_session,
    )
    from .matching.titles import _article_like_resolution_candidate
    from .provider_attempts import _append_provider_attempt
    from .evidence.fulltext_links import _result_doi, _result_has_fulltext, _links_have_fulltext
    from .identifier_trace import _resolved_identifier_summary
    from .doi_values import _official_oa_doi_prefixes
    from .identifier_repair import _validate_identifier_repair_state, ProviderDeferredWork
    from . import identifier_fallback as _identifier_fallback
    from .identifier_repair_execution import (
        _execute_identifier_repair_pubmed, _continue_identifier_repair,
        _execute_identifier_repair_validation, _execute_identifier_repair_search,
    )
    from .metadata_enrichment import _apply_registry_enrichment
    from .title_equivalence import (
        _adopt_preferred_metadata_candidate, _promote_validated_identifier_once,
        _result_title_overlap,
    )
    from .optional_discovery import _apply_optional_result, _ask_web_after_pause
    from .resolver_fallback import _validate_discovery_fallback_state, _continue_resolver_fallback
except ImportError:  # direct execution
    from resolve import (
        sources as _sources, providers as resolver_modules, policy as resolver_policy,
    )
    import perf as _perf
    from resolve.books import _extract_book_title
    _http = importlib.import_module('resolve.http')
    from resolve.identifiers import (
        bind_doi_authority_session as _bind_doi_authority_session, DoiAuthoritySession,
        _doi_authority_session,
    )
    from resolve.matching.titles import _article_like_resolution_candidate
    from resolve.provider_attempts import _append_provider_attempt
    from resolve.evidence.fulltext_links import (
        _result_doi, _result_has_fulltext, _links_have_fulltext,
    )
    from resolve.identifier_trace import _resolved_identifier_summary
    from resolve.doi_values import _official_oa_doi_prefixes
    from resolve.identifier_repair import _validate_identifier_repair_state, ProviderDeferredWork
    _identifier_fallback = importlib.import_module("resolve.identifier_fallback")
    from resolve.identifier_repair_execution import (
        _execute_identifier_repair_pubmed, _continue_identifier_repair,
        _execute_identifier_repair_validation, _execute_identifier_repair_search,
    )
    from resolve.metadata_enrichment import _apply_registry_enrichment
    from resolve.title_equivalence import (
        _adopt_preferred_metadata_candidate, _promote_validated_identifier_once,
        _result_title_overlap,
    )
    from resolve.optional_discovery import _apply_optional_result, _ask_web_after_pause
    from resolve.resolver_fallback import (
        _validate_discovery_fallback_state, _continue_resolver_fallback,
    )


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")

def _identifier_fallback_search(ref: dict) -> dict | None:
    """Independent metadata lookup after a hard identifier failure.

    This does not erase the identifier error. It only asks whether the source identity
    itself is corroborated by title/author/year/venue metadata.
    """
    source_kind = ref.get("source_kind") or ref.get("source_type")
    source_type = ref.get("source_type")
    if (source_kind == "book_like" or source_type == "book") and not _article_like_resolution_candidate(ref):
        if ref.get("isbn") and _extract_book_title(ref):
            title_ref = dict(ref)
            title_ref["isbn"] = None
            return _resolve_module()._resolve_book(title_ref)
        return None
    if (source_kind == "article_like" or source_type == "article"
            or ref.get("doi") or ref.get("pmid") or _resolve_module()._article_title_candidate(ref)):
        return _resolve_module()._call_registry_resolver(
            _resolve_module()._crossref_resolver_module(), ref, mode="identifier_fallback",
        )
    return None


def _without_ecitmatch_audit(value: dict) -> dict:
    """Keep raw ECitMatch transport evidence out of ordinary resolve attempts."""
    return {key: item for key, item in value.items() if not key.startswith("ecitmatch_")}


def _has_searchable_title(ref: dict) -> bool:
    if ref.get("title"):
        return True
    raw = ref.get("raw_entry") or ""
    return bool(_resolve_module()._article_title_candidate(ref) or _extract_book_title(ref) or len(_sources._tokens(raw)) >= 6)


def resolve(ref: dict) -> dict:
    if _doi_authority_session.get() is None:
        session = DoiAuthoritySession()
        with _bind_doi_authority_session(session):
            try:
                with _perf.span("resolve", None):
                    return _resolve_module()._finalize_discovery(ref, _resolve_module()._discover_resolution(ref))
            except _http.ProviderCooldownDeferred as deferred:
                deferred._doi_authority_session = session
                raise
    with _perf.span("resolve", None):
        return _resolve_module()._finalize_discovery(ref, _resolve_module()._discover_resolution(ref))


def _discover_resolution(ref: dict) -> dict:
    """Perform candidate discovery without identifier-driven enrichment.

    This private phase boundary is used by the run phase to prime identifiers
    discovered from title searches together.  ``resolve`` remains the public,
    sequential-compatible entry point.
    """
    return _resolve_module()._resolve_impl(ref, discovery_only=True)


def _finalize_discovery(ref: dict, state: dict) -> dict:
    """Finish a previously discovered resolution state deterministically."""
    if (
        type(state) is not dict
        or set(state) != {"result", "attempts"}
        or type(state["result"]) is not dict
        or type(state["attempts"]) is not list
        or any(type(attempt) is not dict for attempt in state["attempts"])
    ):
        raise ValueError("invalid resolve discovery state")
    return _resolve_module()._finalize_resolution(ref, dict(state["result"]), list(state["attempts"]))


def _apply_openalex_result(
    ref: dict, result: dict | None, attempts: list[dict], candidate: dict | None,
) -> dict | None:
    """Apply one OpenAlex/fallback result using the normal resolver rules."""
    if candidate is not None and candidate.get("status") == "resolved":
        if result is None or result.get("status") != "resolved":
            return candidate
        preferred = _adopt_preferred_metadata_candidate(ref, result, candidate, attempts)
        return preferred if preferred is not None and preferred is not result else result
    if candidate is not None and candidate.get("status") == "unverified" and result is None:
        return candidate
    return result


def _complete_discovery_after_openalex(
    ref: dict, result: dict | None, attempts: list[dict], *,
    publisher_uri_discovered_candidate_selected: bool, discovery_only: bool,
) -> dict:
    """Run the unchanged discovery suffix after the OpenAlex fallback stage."""
    article_candidate = _article_like_resolution_candidate(ref)
    if publisher_uri_discovered_candidate_selected:
        result = _promote_validated_identifier_once(
            ref,
            result,
            attempts,
            trusted_publisher_uri_attestation=True,
        )
    else:
        result = _promote_validated_identifier_once(ref, result, attempts)

    # 4.5) arXiv API title search — universal last-resort for papers that should be on
    #      arXiv but lack a DOI in the citation.  Many machine learning papers cite
    #      arXiv preprints without including the arXiv DOI.  This is the deepest
    #      fallback: when Crossref, OpenAlex, Europe PMC all come up empty, arXiv
    #      often has the right paper because it was posted there first.
    need_arxiv = result is None
    if not need_arxiv and result is not None:
        # Also try arXiv when the current result is too weak to be useful:
        # - unverified with low/medium confidence (no confirmed match)
        # - resolved but to a clearly wrong work (title overlap < 0.85)
        # - unresolved (network error)
        # - DOI is an ACL/ACM paywalled DOI (many are also on arXiv OA)
        st = result.get("status")
        cr_overlap = _result_title_overlap(result)
        if st == "unverified":
            need_arxiv = True
        elif st == "resolved" and cr_overlap < 0.85:
            # Crossref resolved but title match is less than excellent;
            # arXiv might have the canonical version with a better DOI.
            need_arxiv = True
        elif st == "unresolved":
            need_arxiv = True
        elif st == "resolved":
            # Even for well-matched resolved results, check if the DOI is a
            # paywalled publisher DOI.  Many CS papers (ACL, IEEE/CVPR, ACM)
            # are also posted on arXiv and the OA version is preferable.
            # The DOI may be in the result directly OR in the fulltext_links
            # (Crossref bibliographic search puts it only in fulltext_links).
            resolved_identifier = _resolved_identifier_summary(result) or {}
            resolved_doi = result.get("doi", "") or (
                resolved_identifier.get("value")
                if resolved_identifier.get("type") == "doi" else ""
            )
            official_oa_doi_prefixes = _official_oa_doi_prefixes()
            if not resolved_doi:
                for attempt in result.get("attempts", []):
                    for link in attempt.get("fulltext_links", []):
                        u = link.get("url", "")
                        for prefix in official_oa_doi_prefixes:
                            m = re.search(rf"{re.escape(prefix)}[^/\s]+", u, re.IGNORECASE)
                            if m:
                                resolved_doi = m.group(0)
                                break
                        if resolved_doi:
                            break
                    if resolved_doi:
                        break
            # The discovery loop above is best-effort and may find no DOI even
            # if attempts are present; guard against None before string operations.
            if resolved_doi and any(resolved_doi.lower().startswith(prefix) for prefix in official_oa_doi_prefixes):
                need_arxiv = True
    if need_arxiv and article_candidate:
        arxiv_module = _resolve_module()._resolver_registry().get("arxiv_search")
        source_relation = getattr(
            arxiv_module, "_source_published_relation_unit", None,
        ) if arxiv_module is not None else None
        source_relation_unit = (
            source_relation(ref)
            if callable(source_relation) else None
        )
        if arxiv_module is not None and (
            _resolve_module()._article_title_candidate(ref) or source_relation_unit is not None
        ):
            arxiv_result = _resolve_module()._call_registry_resolver(arxiv_module, ref)
            if arxiv_result is not None:
                _append_provider_attempt(attempts, arxiv_result)
                if arxiv_result["status"] == "resolved":
                    published_relation_check = getattr(
                        arxiv_module, "_published_relation_proof_is_valid", None,
                    )
                    relation_proven = bool(
                        callable(published_relation_check)
                        and published_relation_check(ref, arxiv_result, attempts)
                    )
                    if relation_proven:
                        result = arxiv_result
                    else:
                        preferred = _adopt_preferred_metadata_candidate(
                            ref, result, arxiv_result, attempts,
                        )
                        if preferred is not None:
                            result = preferred
    if publisher_uri_discovered_candidate_selected:
        result = _promote_validated_identifier_once(
            ref,
            result,
            attempts,
            trusted_publisher_uri_attestation=True,
        )
    else:
        result = _promote_validated_identifier_once(ref, result, attempts)

    # 4.6) Semantic Scholar + Lens — optional metadata resolvers, consulted when
    #      the result is still missing or only a weak metadata match.  (They are
    #      also reached automatically as 429-fallbacks via the OpenAlex chain;
    #      this block additionally covers the weak-but-not-rate-limited case.)
    optional_stage_reason = resolver_policy.optional_stage_reason(
        ref,
        result,
        article_title_candidate=_resolve_module()._article_title_candidate,
        result_title_overlap=_result_title_overlap,
        result_has_fulltext=_result_has_fulltext,
        result_doi=_result_doi,
        normalize_doi=_resolve_module()._normalize_doi_value,
        normalize_content_version=getattr(_sources, "normalize_content_version", None),
        host_is_preprint=getattr(_sources, "host_is_preprint", None),
        ref_is_preprint=getattr(_sources, "ref_is_preprint", None),
        article_like_resolution_candidate=_article_like_resolution_candidate,
        non_record_versions=getattr(_sources, "NON_RECORD_VERSIONS", ()),
    )
    if optional_stage_reason:
        result = _resolve_module()._run_optional_resolvers(
            ref, result, attempts, reason=optional_stage_reason,
            discovery_only=discovery_only,
        )
    return _resolve_module()._complete_discovery_after_optional(
        ref, result, attempts, discovery_only=discovery_only,
    )


def resume_semantic_scholar_cooldown(deferred: _http.ProviderCooldownDeferred, provider: str | None = None) -> dict:
    """Resume one validated, memory-only Semantic Scholar continuation."""
    session = getattr(deferred, "_doi_authority_session", None)
    if session is not None and _doi_authority_session.get() is None:
        try:
            with _bind_doi_authority_session(session):
                return _resolve_module().resume_semantic_scholar_cooldown(deferred, provider)
        except _http.ProviderCooldownDeferred as next_deferred:
            next_deferred._doi_authority_session = session
            raise
    if isinstance(deferred, ProviderDeferredWork):
        if deferred.terminal:
            return {"_provider_deferred_cancelled": True}
        provider = provider or getattr(deferred, "_resume_provider", None) or next(iter(deferred.providers()), None)
        task = deferred.task(provider)
        if task is None:
            return {"_provider_deferred_cancelled": True}
        state, module = deferred.state, task["module"]
        try:
            if deferred.kind == _identifier_fallback.KIND:
                return _identifier_fallback.resume_identifier_fallback(deferred, provider)
            if deferred.kind == "discovery_provider":
                r = _resolve_module()._call_registry_resolver(module, state["ref"])
                if r is not None and (r.get("matched_title") or r.get("metadata_match")):
                    state["late_candidate"] = True
                state["result"] = _apply_optional_result(
                    state["ref"], state["result"], state["attempts"], r,
                )
                deferred.tasks.pop(provider, None)
                if state["result"] is not None and state["result"].get("status") == "resolved":
                    deferred.terminal = True
                    return _resolve_module()._complete_discovery_after_optional(
                        state["ref"], state["result"], state["attempts"],
                        discovery_only=state["discovery_only"],
                    )
                if deferred.tasks:
                    raise deferred
                if state.get("tail_complete"):
                    discovery_state = {
                        "result": _ask_web_after_pause(state),
                        "attempts": state["attempts"],
                    }
                    if state["discovery_only"]:
                        return discovery_state
                    return _resolve_module()._finalize_discovery(state["ref"], discovery_state)
                return _resolve_module()._complete_discovery_after_optional(
                    state["ref"], state["result"], state["attempts"],
                    discovery_only=state["discovery_only"],
                )
            if deferred.kind == "discovery_fallback":
                _validate_discovery_fallback_state(state)
                try:
                    openalex_result = _continue_resolver_fallback(
                        state, deferred_work=deferred,
                    )
                except _http.ProviderCooldownDeferred as exc:
                    module = (
                        state["primary_module"] if state["stage"] == "primary"
                        else state["fallback_modules"][state["deferred_fallback_index"]]
                    )
                    if exc.provider == provider and task["module"] is module:
                        task["exc"] = exc
                        deferred.not_before = exc.not_before
                        raise deferred
                    raise ProviderDeferredWork(
                        kind="discovery_fallback", tasks=[(exc, module)], state=state,
                    ) from exc
                deferred.tasks.pop(provider, None)
                deferred.terminal = True
                result = _apply_openalex_result(
                    state["ref"], state["result"], state["attempts"], openalex_result,
                )
                return _resolve_module()._complete_discovery_after_openalex(
                    state["ref"], result, state["attempts"],
                    publisher_uri_discovered_candidate_selected=(
                        state["publisher_uri_discovered_candidate_selected"]
                    ),
                    discovery_only=state["discovery_only"],
                )
            if deferred.kind == "identifier_repair":
                _validate_identifier_repair_state(state)
                repair = state["repair"]
                pending = repair["pending"].get(provider)
                if pending is None:
                    raise ValueError("strict identifier-repair cooldown lost its cursor stage")
                phase = pending["phase"]
                try:
                    if phase == "search":
                        _execute_identifier_repair_search(state, pending["index"])
                    elif phase == "pubmed":
                        _execute_identifier_repair_pubmed(state)
                    else:
                        _execute_identifier_repair_validation(state)
                except _http.ProviderCooldownDeferred as exc:
                    task["exc"] = exc
                    deferred.not_before = min(
                        item["exc"].not_before for item in deferred.tasks.values()
                    )
                    raise deferred
                deferred.tasks.pop(provider, None)
                repair["pending"].pop(provider, None)
                return _continue_identifier_repair(state, deferred_work=deferred)
            with _http.provider_failure_scope(module=module):
                with resolver_modules.credential_scope_for_resolver(module):
                    enrichment = module.enrich(state["effective_ref"])
        except ProviderDeferredWork:
            raise
        except _http.ProviderCooldownDeferred as exc:
            task["exc"] = exc
            raise deferred
        deferred.tasks.pop(provider, None)
        state["auxiliary_has_fulltext"] = (
            _apply_registry_enrichment(
                state["ref"], state["enriched"], state["attempts"], module, enrichment,
            )
            or state["auxiliary_has_fulltext"]
        )
        sufficient = state["enriched"].get("abstract") and (
            _links_have_fulltext(state["enriched"].get("fulltext_links"))
            or state["auxiliary_has_fulltext"]
        )
        if sufficient:
            deferred.terminal = True
            return _resolve_module()._finalize_resolution(state["ref"], state["result"], state["attempts"],
                                        enrichment_continuation={"kind": "enrichment_done", "enriched": state["enriched"]})
        if deferred.tasks:
            raise deferred
        return _resolve_module()._finalize_resolution(state["ref"], state["result"], state["attempts"],
                                    enrichment_continuation={"kind": "enrichment_done", "enriched": state["enriched"]})
    continuation = getattr(deferred, "continuation", None)
    if not isinstance(continuation, dict) or not isinstance(continuation.get("kind"), str):
        raise ValueError("invalid Semantic Scholar resolve continuation")
    if continuation["kind"] == "discovery_provider":
        expected = {"kind", "ref", "result", "attempts", "module", "discovery_only"}
        if (set(continuation) != expected or type(continuation["ref"]) is not dict
                or continuation["result"] is not None and type(continuation["result"]) is not dict
                or type(continuation["attempts"]) is not list
                or not callable(getattr(continuation["module"], "discover", None))
                or type(continuation["discovery_only"]) is not bool):
            raise ValueError("invalid provider-local discovery continuation")
        try:
            r = _resolve_module()._call_registry_resolver(continuation["module"], continuation["ref"])
        except _http.ProviderCooldownDeferred as exc:
            exc.continuation = continuation
            raise
        result = _apply_optional_result(
            continuation["ref"], continuation["result"], continuation["attempts"], r,
        )
        return _resolve_module()._complete_discovery_after_optional(
            continuation["ref"], result, continuation["attempts"],
            discovery_only=continuation["discovery_only"],
        )
    if continuation["kind"] == "discovery_optional":
        expected = {
            "kind", "ref", "result", "attempts", "optional_stage_reason", "modules",
            "next_index", "discovery_only",
        }
        if (set(continuation) != expected or type(continuation["ref"]) is not dict
                or continuation["result"] is not None and type(continuation["result"]) is not dict
                or type(continuation["attempts"]) is not list
                or type(continuation["optional_stage_reason"]) is not str
                or type(continuation["modules"]) is not list
                or type(continuation["next_index"]) is not int
                or type(continuation["discovery_only"]) is not bool):
            raise ValueError("invalid Semantic Scholar discovery continuation")
        result = _resolve_module()._run_optional_resolvers(
            continuation["ref"], continuation["result"], continuation["attempts"],
            reason=continuation["optional_stage_reason"], modules=continuation["modules"],
            start_index=continuation["next_index"],
            discovery_only=continuation["discovery_only"],
        )
        return _resolve_module()._complete_discovery_after_optional(
            continuation["ref"], result, continuation["attempts"],
            discovery_only=continuation["discovery_only"],
        )
    if continuation["kind"] == "enrichment_provider":
        expected = {
            "kind", "ref", "result", "attempts", "enriched", "effective_ref",
            "auxiliary_has_fulltext", "module",
        }
        if (set(continuation) != expected or type(continuation["ref"]) is not dict
                or type(continuation["result"]) is not dict
                or type(continuation["attempts"]) is not list
                or type(continuation["enriched"]) is not dict
                or type(continuation["effective_ref"]) is not dict
                or type(continuation["auxiliary_has_fulltext"]) is not bool
                or not callable(getattr(continuation["module"], "enrich", None))):
            raise ValueError("invalid provider-local enrichment continuation")
        return _resolve_module()._finalize_resolution(
            continuation["ref"], continuation["result"], continuation["attempts"],
            enrichment_continuation=continuation,
        )
    if continuation["kind"] != "enrichment":
        raise ValueError("unknown Semantic Scholar resolve continuation")
    expected = {
        "kind", "ref", "result", "attempts", "enriched", "effective_ref",
        "auxiliary_has_fulltext", "enrichers", "next_index",
    }
    if set(continuation) != expected:
        raise ValueError("invalid Semantic Scholar enrichment continuation")
    return _resolve_module()._finalize_resolution(
        continuation["ref"], continuation["result"], continuation["attempts"],
        enrichment_continuation=continuation,
    )


def main():
    from core.infra.db import RunRepository

    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="DB-backed run directory")
    ap.add_argument("--ref-id", required=True, help="reference id from the run database")
    ap.add_argument("--text-out", help="where to save the retrieved abstract/text")
    ap.add_argument("--mailto", help="contact email for the polite pool "
                    "(or CITATION_VERIFIER_MAILTO env var); optional")
    args = ap.parse_args()

    _resolve_module().set_contact(args.mailto or os.environ.get("CITATION_VERIFIER_MAILTO"))
    repo = RunRepository.open(args.run)
    try:
        matches = [
            ref for ref in repo.effective_parse_payload().get("references", [])
            if ref.get("id") == args.ref_id
        ]
    finally:
        repo.close()
    if len(matches) != 1:
        raise SystemExit(
            f"reference {args.ref_id!r} is not present exactly once in the run"
        )
    ref = matches[0]
    res = _resolve_module().resolve(ref)

    repo = RunRepository.open(args.run)
    try:
        repo.upsert_resolve_result(args.ref_id, res, trace_state="produced")
    finally:
        repo.close()

    if args.text_out and res.get("abstract"):
        os.makedirs(os.path.dirname(os.path.abspath(args.text_out)), exist_ok=True)
        with open(args.text_out, "w", encoding="utf-8") as f:
            f.write(res["abstract"])
    public_result = dict(res)
    # Proof bodies, including linked PDF bytes, are carried to typed run storage
    # by the application phase and are not part of the CLI JSON projection.
    public_result.pop("published_edition_payloads", None)
    print(json.dumps(public_result, ensure_ascii=False, indent=2))
