#!/usr/bin/env python3
# core/resolve/optional_discovery.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Optional-resolver discovery, provider-cooldown exhaustion and post-optional completion."""

import importlib
import re
import urllib.parse

try:
    from .identifier_repair import (
        ProviderDeferredWork,
        _identifier_repair_module_via,
        _validate_identifier_repair_state,
    )
    from .provider_attempts import _append_provider_attempt
    from .matching.titles import _article_like_resolution_candidate, _title_key, _title_key_contains
    from .evidence.fulltext_links import _capture_auxiliary_fulltext_links, _result_doi
    from .identifier_repair_execution import _continue_identifier_repair
    from .reference_status import _has_author
    from . import http as _http, providers as resolver_modules, policy as resolver_policy
    from .doi_values import _identifier_repair_candidate_doi, _normalized_declared_doi
    from .matching.profiles import _metadata_has_canonical_host
    from .identifier_trace import _resolved_identifier_summary
    from .resolver_fallback import _continue_resolver_fallback, _validate_discovery_fallback_state
    from . import identifier_fallback as _identifier_fallback
    from .book_catalog_confirmation import confirm_book as _confirm_book
    from .iclr_author_order import ask_openreview_author_order as _ask_openreview_author_order
    from .year_only_candidate import admit_year_only_candidate as _admit_year_only_candidate
    from .title_equivalence import _adopt_preferred_metadata_candidate, _metadata_result_title_equivalent, _promote_validated_identifier_once
except ImportError:  # direct execution
    from resolve.identifier_repair import (
        ProviderDeferredWork,
        _identifier_repair_module_via,
        _validate_identifier_repair_state,
    )
    from resolve.provider_attempts import _append_provider_attempt
    from resolve.matching.titles import (
        _article_like_resolution_candidate,
        _title_key,
        _title_key_contains,
    )
    from resolve.evidence.fulltext_links import _capture_auxiliary_fulltext_links, _result_doi
    from resolve.identifier_repair_execution import _continue_identifier_repair
    from resolve.reference_status import _has_author
    from resolve.doi_values import _identifier_repair_candidate_doi, _normalized_declared_doi
    from resolve.matching.profiles import _metadata_has_canonical_host
    from resolve.identifier_trace import _resolved_identifier_summary
    from resolve import providers as resolver_modules, policy as resolver_policy
    from resolve.resolver_fallback import _continue_resolver_fallback, _validate_discovery_fallback_state
    from resolve import identifier_fallback as _identifier_fallback
    from resolve.book_catalog_confirmation import confirm_book as _confirm_book
    from resolve.iclr_author_order import ask_openreview_author_order as _ask_openreview_author_order
    from resolve.year_only_candidate import admit_year_only_candidate as _admit_year_only_candidate
    from resolve.title_equivalence import _adopt_preferred_metadata_candidate, _metadata_result_title_equivalent, _promote_validated_identifier_once
    _http = importlib.import_module("resolve.http")


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _run_optional_resolvers(
    ref: dict, result: dict | None, attempts: list[dict], *, reason: str,
    modules: list[object] | None = None, start_index: int = 0,
    discovery_only: bool,
) -> dict | None:
    """Run optional resolvers without letting one provider stall the suffix."""
    _svc = _resolve_module()
    _article_title_candidate = _svc._article_title_candidate
    _call_registry_resolver = _svc._call_registry_resolver
    _complete_discovery_after_optional = _svc._complete_discovery_after_optional
    _load_fallback_order = _svc._load_fallback_order
    _resolver_registry = _svc._resolver_registry
    plan = modules if modules is not None else list(resolver_policy.optional_resolver_modules(
        attempts, load_order=_load_fallback_order, registry=_resolver_registry, reason=reason,
    ))
    deferred: list[tuple[_http.ProviderCooldownDeferred, object]] = []
    for index, module in enumerate(plan[start_index:], start=start_index):
        try:
            r = _call_registry_resolver(module, ref)
        except _http.ProviderCooldownDeferred as exc:
            # The provider did not send this request.  Continue the independent
            # suffix and retain only this provider's work for a later FIFO turn.
            # A later successful resolution makes the pending probe unnecessary.
            deferred.append((exc, module))
            attempts.append({
                "via": resolver_modules.origin_name(module) or str(getattr(module, "NAME", "resolver")),
                "status": "unresolved", "reason": "rate_limit_deferred (no request sent)",
            })
            continue
        if r is None:
            continue
        _append_provider_attempt(attempts, r)
        if (
            r.get("via") == "tac_search" and r.get("status") == "resolved"
            and r.get("resolution_basis") == "canonical_source"
            and r.get("existence_confidence") == "high"
        ):
            result = r
            continue
        preferred = _adopt_preferred_metadata_candidate(ref, result, r, attempts)
        if preferred is not None and preferred is not result:
            result = preferred
            continue
        result = resolver_policy.capture_same_work_companion_links(
            ref, result, r,
            article_title_candidate=_article_title_candidate,
            title_key=_title_key, title_key_contains=_title_key_contains,
            metadata_has_canonical_host=_metadata_has_canonical_host,
            capture_auxiliary_fulltext_links=_capture_auxiliary_fulltext_links,
        )
        if r["status"] == "unverified" and result is None:
            result = r
    if deferred and (result is None or result.get("status") != "resolved"):
        # A provider cooldown is not a reference-wide barrier.  Complete the
        # independent discovery tail now; if it resolves the work, the deferred
        # provider probe is obsolete.  Otherwise retain only the provider-local
        # probe and remember that the tail must not be replayed after wake-up.
        tail_state = _complete_discovery_after_optional(
            ref, result, attempts, discovery_only=True, providers_pending=True,
        )
        result = tail_state["result"]
        attempts = tail_state["attempts"]
        if result.get("status") == "resolved":
            return result
        raise ProviderDeferredWork(
            kind="discovery_provider", tasks=deferred, state={
                "ref": dict(ref), "result": dict(result) if result else None,
                "attempts": attempts, "discovery_only": discovery_only,
                "tail_complete": True,
            },
        )
    return result


def _apply_optional_result(ref: dict, result: dict | None, attempts: list[dict], r: dict | None) -> dict | None:
    """Apply one resumed optional result without rerunning its completed suffix."""
    _svc = _resolve_module()
    _article_title_candidate = _svc._article_title_candidate
    if r is None:
        return result
    _append_provider_attempt(attempts, r)
    if (r.get("via") == "tac_search" and r.get("status") == "resolved"
            and r.get("resolution_basis") == "canonical_source"
            and r.get("existence_confidence") == "high"):
        return r
    preferred = _adopt_preferred_metadata_candidate(ref, result, r, attempts)
    if preferred is not None and preferred is not result:
        return preferred
    result = resolver_policy.capture_same_work_companion_links(
        ref, result, r, article_title_candidate=_article_title_candidate,
        title_key=_title_key, title_key_contains=_title_key_contains,
        metadata_has_canonical_host=_metadata_has_canonical_host,
        capture_auxiliary_fulltext_links=_capture_auxiliary_fulltext_links,
    )
    return r if r["status"] == "unverified" and result is None else result


def exhaust_provider_cooldown(
    deferred: _http.ProviderCooldownDeferred, provider: str, *, reason: str,
) -> dict:
    """Close one bounded provider continuation without cancelling siblings."""
    _svc = _resolve_module()
    _apply_openalex_result = _svc._apply_openalex_result
    _complete_discovery_after_openalex = _svc._complete_discovery_after_openalex
    _complete_discovery_after_optional = _svc._complete_discovery_after_optional
    _finalize_discovery = _svc._finalize_discovery
    _finalize_resolution = _svc._finalize_resolution
    if not isinstance(deferred, ProviderDeferredWork):
        # A bare deferral carries no work to close.  Its reference still owes
        # a verdict: record the bound as an explicit unverified discovery.
        exhaustion = {
            "via": provider,
            "status": "unverified",
            "reason": reason,
            "error_type": "rate_limit",
            "error_reason": reason,
            "retryable": False,
        }
        return {"result": dict(exhaustion), "attempts": [exhaustion]}
    if deferred.terminal:
        # A sibling provider already finished this work, as on resume.
        return {"_provider_deferred_cancelled": True}
    if deferred.kind == _identifier_fallback.KIND:
        return _identifier_fallback.exhaust_identifier_fallback(deferred, provider, reason=reason)
    if deferred.kind == "discovery_fallback":
        _validate_discovery_fallback_state(deferred.state)
    elif deferred.kind == "identifier_repair":
        _validate_identifier_repair_state(deferred.state)
    task = deferred.tasks.pop(provider, None)
    if task is None:
        return {"_provider_deferred_cancelled": True}
    if deferred.kind == "identifier_repair":
        state = deferred.state
        repair = state["repair"]
        pending = repair["pending"].pop(provider, None)
        if pending is None:
            raise ValueError("strict identifier-repair task lost its cursor stage")
        phase = pending["phase"]
        module = task["module"]
        repair["incomplete"] = True
        if phase == "search":
            repair["completed"][pending["index"]] = True
        elif phase == "pubmed":
            repair["pubmed_done"] = True
        else:
            repair["validation_done"] = True
            if repair["validation_candidate"] is not None:
                repair["admitted"] = dict(repair["validation_candidate"])
        if phase == "validation":
            validation_doi, _ = _identifier_repair_candidate_doi(
                repair["validation_candidate"] or {},
            )
            state["attempts"].append({
                "via": "identifier_validation:crossref",
                "status": "unverified",
                "reason": reason,
                "error_type": "rate_limit",
                "error_reason": reason,
                "retryable": False,
                "identifier_type": "doi",
                "identifier_value": validation_doi,
            })
        else:
            via = _identifier_repair_module_via(module)
            state["attempts"].append({
                "via": via,
                "status": "unverified",
                "reason": reason,
                "error_type": "rate_limit",
                "error_reason": reason,
                "retryable": False,
                "attempt_kind": "identifier_fallback",
                "provider_via": via,
            })
        if deferred.tasks:
            deferred.not_before = min(
                item["exc"].not_before for item in deferred.tasks.values()
            )
            raise deferred
        return _continue_identifier_repair(state, deferred_work=deferred)
    via = resolver_modules.origin_name(task["module"]) or provider
    exhaustion = {
        "via": via,
        "status": "unverified",
        "reason": reason,
        "error_type": "rate_limit",
        "error_reason": reason,
        "retryable": False,
    }
    deferred.state["attempts"].append(exhaustion)
    if deferred.kind == "discovery_fallback":
        state = deferred.state
        if state["stage"] == "primary":
            state["stage"] = "fallback"
            state["primary_result"] = None
            state["blocked_preprint"] = False
            state["next_fallback_index"] = 0
        elif state["stage"] == "fallback_resume":
            state["stage"] = "fallback"
            state["deferred_fallback_index"] = -1
        else:
            state["next_fallback_index"] += 1
        state["finish_current_round"] = True
        if deferred.tasks:
            raise deferred
        deferred.terminal = True
        try:
            openalex_result = _continue_resolver_fallback(state)
            result = _apply_openalex_result(
                state["ref"], state["result"], state["attempts"], openalex_result,
            )
            return _complete_discovery_after_openalex(
                state["ref"], result, state["attempts"],
                publisher_uri_discovered_candidate_selected=(
                    state["publisher_uri_discovered_candidate_selected"]
                ),
                discovery_only=state["discovery_only"],
            )
        except ProviderDeferredWork as next_work:
            return next_work
    if deferred.kind == "discovery_provider" and deferred.state["result"] is None:
        # The absence of a response is uncertainty, never negative existence
        # evidence. Preserve the explicit bound in the final resolution while
        # allowing the normal deterministic suffix to replace it on success.
        deferred.state["result"] = dict(exhaustion)
    if deferred.tasks:
        raise deferred
    if deferred.kind == "discovery_provider":
        if deferred.state.get("tail_complete"):
            discovery_state = {
                "result": _ask_web_after_pause(deferred.state),
                "attempts": deferred.state["attempts"],
            }
            if deferred.state["discovery_only"]:
                return discovery_state
            return _finalize_discovery(deferred.state["ref"], discovery_state)
        return _complete_discovery_after_optional(
            deferred.state["ref"], deferred.state["result"], deferred.state["attempts"],
            discovery_only=deferred.state["discovery_only"],
        )
    return _finalize_resolution(
        deferred.state["ref"], deferred.state["result"], deferred.state["attempts"],
        enrichment_continuation={"kind": "enrichment_done", "enriched": deferred.state["enriched"]},
    )


def _canonical_record_replaces_weak_match(ref: dict, current: dict, candidate: dict) -> bool:
    """Whether a canonical repository names the cited work a weak search match missed.

    A title search hit freezes no identity while no identifier was validated and
    either its title is not the cited one at low confidence, or it comes from
    CORE, whose results carry no author: a title alone never confirms a work.
    A canonical record replaces it only under the exact cited title and with a
    confirmed first author; a record without author evidence stays an audited
    attempt.
    """
    names_no_author = (
        current.get("via") == "core_search"
        and current.get("existence_confidence") in {"low", "medium"}
        and not current.get("matched_authors") and not current.get("matched_author_records")
        and (current.get("metadata_match") or {}).get("author_match") is None
    )
    return (
        current.get("status") == "resolved"
        and current.get("resolution_basis") == "metadata_search"
        and not _resolved_identifier_summary(current)
        and (names_no_author or (
            current.get("existence_confidence") == "low"
            and not _metadata_result_title_equivalent(ref, current)))
        and candidate.get("status") == "resolved"
        and (candidate.get("metadata_match") or {}).get("author_match") is True
        and _metadata_result_title_equivalent(ref, candidate)
    )


def _ask_web_after_pause(state: dict) -> dict:
    """The web step of a tail that ran while an archive was paused.

    The tail already settled the result, so a candidate the archive returned
    later stands only among the attempts; it rules the web out all the same.
    """
    if state.get("late_candidate"):
        return state["result"]
    return _ask_web_last(state["ref"], state["result"], state["attempts"])


def _ask_web_last(ref: dict, result: dict, attempts: list[dict]) -> dict:
    """The cited page, then the web search when the user turned it on: the last
    resort, once every archive has answered.

    It runs only when no route found any work for this citation, so there is no
    finding to override. It can only confirm: a miss, or a silent search, stays
    on record in ``attempts`` and changes nothing.

    Then, whatever other work an archive proposed, the title search records
    whether the web has ever seen the cited title.
    """
    if result.get("status") not in {"unverified", "unresolved"} or result.get("_hard_identifier_error"):
        return result
    registry = _resolve_module()._resolver_registry()
    if not (result.get("matched_title") or result.get("metadata_match")):
        found = _confirm_on_web(ref, registry, attempts)
        if found is not None:
            return found
    title_search = registry.get("web_title_search")
    if title_search is not None and title_search.supports(ref) and title_search.archives_know_nothing(ref, attempts):
        seen = _resolve_module()._call_registry_resolver(title_search, ref)
        if seen is not None:
            _append_provider_attempt(attempts, seen)
            return _work_of_found_page(ref, seen, attempts) or result
    return result


def _work_of_found_page(ref: dict, seen: dict, attempts: list[dict]) -> dict | None:
    """The work Crossref registers under the DOI of the page the web search found.

    The citation did not print this DOI: the record is a candidate like any an
    archive proposes, compared with every cited field, and only for the same title.
    """
    doi = (seen.get("candidate_identifiers") or {}).get("doi")
    if not doi:
        return None
    svc = _resolve_module()
    record = svc._crossref_resolver_module()._resolve_discovered_doi_exact(doi, ref=ref)
    candidate = {**record, "doi": doi, "resolution_basis": "metadata_search", "existence_confidence": "medium",
                 "reason": f"Crossref record of the DOI declared by a web page with the cited title: {seen['record_id']}"}
    if record.get("status") != "resolved" or not _metadata_result_title_equivalent(ref, candidate):
        # The page's DOI, not the citation's: Crossref not knowing it is no error of the citation.
        _append_provider_attempt(attempts, {
            "via": record.get("via") or "crossref", "matched_title": record.get("matched_title"),
            "status": "unresolved" if record.get("status") == "unresolved" else "unverified",
            "reason": f"Crossref did not confirm the cited title for DOI {doi}, declared by a web page",
        })
        return None
    _append_provider_attempt(attempts, candidate)
    candidate["fulltext_links"] = [*(candidate.get("fulltext_links") or []), *seen["fulltext_links"]]
    return svc._promote_validated_identifier(ref, candidate, attempts)


def _confirm_on_web(ref: dict, registry: dict, attempts: list[dict]) -> dict | None:
    """The cited page, then the cited body's own site; every answer goes on record."""
    for name in ("cited_page", "web_fallback_search"):
        module = registry.get(name)
        if module is None or not module.supports(ref):
            continue
        web = _resolve_module()._call_registry_resolver(module, ref)
        if web is None:
            continue
        _append_provider_attempt(attempts, web)
        if web.get("status") == "resolved":
            return web
    return None


def _complete_discovery_after_optional(
    ref: dict, result: dict | None, attempts: list[dict], *, discovery_only: bool,
    providers_pending: bool = False,
) -> dict:
    """The discovery tail which must run exactly once after optional resolvers."""
    _svc = _resolve_module()
    _abbreviated_title_guard = _svc._abbreviated_title_guard
    _article_title_candidate = _svc._article_title_candidate
    _call_registry_resolver = _svc._call_registry_resolver
    _finalize_resolution = _svc._finalize_resolution
    _genuine_author_conflict = _svc._genuine_author_conflict
    _load_fallback_order = _svc._load_fallback_order
    _resolve_book = _svc._resolve_book
    _resolved_identity_is_locked = _svc._resolved_identity_is_locked
    _resolver_registry = _svc._resolver_registry
    isbn = ref.get("isbn")
    url = ref.get("url")
    source_type = ref.get("source_type", "unknown")
    source_kind = ref.get("source_kind")
    article_candidate = _article_like_resolution_candidate(ref)
    result = _promote_validated_identifier_once(ref, result, attempts)
    pmlr_companion = None
    if result is not None and result.get("status") == "resolved":
        for module in resolver_policy.canonical_companion_modules(
            attempts, load_order=_load_fallback_order, registry=_resolver_registry,
        ):
            r = _call_registry_resolver(module, ref)
            if r is None:
                continue
            _append_provider_attempt(attempts, r)
            if _canonical_record_replaces_weak_match(ref, result, r):
                preferred = _adopt_preferred_metadata_candidate(ref, result, r, attempts)
                if preferred is not None and preferred is not result:
                    result = _promote_validated_identifier_once(ref, preferred, attempts)
                    continue
            enriched = resolver_policy.capture_same_work_companion_links(
                ref, result, r,
                article_title_candidate=_article_title_candidate,
                title_key=_title_key, title_key_contains=_title_key_contains,
                metadata_has_canonical_host=_metadata_has_canonical_host,
                capture_auxiliary_fulltext_links=_capture_auxiliary_fulltext_links,
            )
            if (
                enriched is not result and r.get("via") == "pmlr_search"
                and r.get("selected_metadata_receipt") is not None
            ):
                pmlr_companion = r
            result = enriched
        registry = _resolver_registry()
        order = _ask_openreview_author_order(
            ref, result, attempts, call=_call_registry_resolver,
            modules=[registry[name] for name in _load_fallback_order() if name in registry],
        )
        if order is not None:
            _append_provider_attempt(attempts, order)
    if ((result is None or (source_kind == "book_like" and result.get("status") != "resolved"
            and not result.get("_hard_identifier_error")))
            and (isbn or source_type == "book" or source_kind == "book_like")):
        r = _resolve_book(ref)
        _append_provider_attempt(attempts, r)
        if r["status"] in ("resolved", "not_found", "unverified"):
            result = r
    if result is None or (result.get("status") != "resolved" and not result.get("_hard_identifier_error")):
        for identifier_key in ("un_digital_library", "courtlistener"):
            if result is not None and result.get("status") == "resolved":
                break
            module = _resolver_registry().get(identifier_key)
            if module is None or not getattr(module, "supports", lambda _r: False)(ref):
                continue
            found = _call_registry_resolver(module, ref)
            if found is not None:
                _append_provider_attempt(attempts, found)
                if found.get("status") == "resolved":
                    result = found
    if result is None or (result.get("status") != "resolved" and not result.get("_hard_identifier_error")):
        inst_module = _resolver_registry().get("institutional_search")
        if inst_module is not None and getattr(inst_module, "supports", lambda _r: False)(ref):
            inst = _call_registry_resolver(inst_module, ref)
            if inst is not None:
                _append_provider_attempt(attempts, inst)
                if inst.get("status") == "resolved":
                    result = inst
    if ((result is None or (result.get("status") != "resolved" and not result.get("_hard_identifier_error")))
            and article_candidate):
        sa_module = _resolver_registry().get("scholar_archive_search")
        if sa_module is not None:
            sa = _call_registry_resolver(sa_module, ref)
            if sa is not None:
                _append_provider_attempt(attempts, sa)
                if sa.get("status") == "resolved":
                    result = sa
    if (
        result is None
        and url
        and not any(str(ref.get(key) or "").strip() for key in ("doi", "pmid", "isbn"))
    ):
        # Official venue routes for a cited landing URL; each module's
        # supports() is the gate and each runs at most once.
        for venue_key in ("neurips_search", "jmlr_search", "tmlr_search", "pmlr_landing"):
            venue_module = _resolver_registry().get(venue_key)
            if (
                venue_module is None
                or any(attempt.get("via") == venue_key for attempt in attempts)
                or not getattr(venue_module, "supports", lambda _ref: False)(ref)
            ):
                continue
            venue_result = _call_registry_resolver(venue_module, ref)
            if venue_result is not None:
                _append_provider_attempt(attempts, venue_result)
                if venue_result.get("status") == "resolved":
                    result = venue_result
                    break
    declared_doi = _normalized_declared_doi(ref)
    declared_doi_refutation = next((
        attempt for attempt in attempts
        if isinstance(attempt, dict)
        and attempt.get("via") == "doi.org"
        and attempt.get("status") == "not_found"
        and isinstance(attempt.get("identifiers"), dict)
        and str(attempt["identifiers"].get("doi") or "").casefold()
        == str(declared_doi or "").casefold()
    ), None)
    if declared_doi_refutation is not None and not _declared_arxiv_record_names_citation(
        attempts, declared_doi,
    ) and not _declared_arxiv_record_carries_cited_title(ref, attempts, declared_doi) and (
        result is None or result.get("status") != "resolved"
    ):
        # The original DOI.org refutation remains the hard identifier error;
        # title and independent identifier recovery above still get to run.
        result = {
            "status": "not_found",
            "via": "doi.org",
            "reason": declared_doi_refutation.get("reason")
            or "DOI not found by DOI resolver",
            "_hard_identifier_error": True,
        }
    if result is None or (result.get("status") != "resolved" and not result.get("_hard_identifier_error")):
        # Added after every other route: a book the entry does not name as one
        # is confirmed by a catalog record, and never held against the citation.
        book = _confirm_book(ref)
        if book is not None:
            _append_provider_attempt(attempts, book)
            if book["status"] == "resolved":
                result = book
    if result is None or (result.get("status") != "resolved" and not result.get("_hard_identifier_error")):
        result = _admit_year_only_candidate(ref, attempts, _resolve_module()) or result
    if result is None:
        if attempts and any(a.get("status") == "unresolved" for a in attempts):
            reasons = "; ".join(f"{a.get('via')}: {a.get('reason')}" for a in attempts)
            result = {"status": "unresolved", "via": attempts[-1].get("via"),
                      "reason": f"all attempts failed (transient): {reasons}"}
        elif url:
            result = {"status": "unverified", "via": None,
                      "reason": "webpage: retrieval/verification delegated to agent WebFetch"}
        else:
            result = {"status": "unverified", "via": None,
                      "reason": "no identifier (DOI/PMID/ISBN/URL): search online to verify"}
    result = _abbreviated_title_guard(ref, result, attempts)
    resolved_identifier = _resolved_identifier_summary(result) or {}
    is_unique_same_work_correction = (
        resolved_identifier.get("type") == "doi"
        and bool(resolved_identifier.get("value"))
        and resolved_identifier.get("validated_via")
        == "crossref:unique_same_work_correction"
    )
    metadata_match = result.get("metadata_match")
    metadata_match = metadata_match if isinstance(metadata_match, dict) else {}
    weak_unlocked_year_mismatch = (
        metadata_match.get("year_match") is False
        and not _result_doi(result)
        and not _resolved_identifier_summary(result)
        and not _resolved_identity_is_locked(
            ref,
            {"has_author": _has_author(ref), "has_year": bool(ref.get("year"))},
            result,
            attempts,
        )
    )
    if (result.get("status") == "resolved" and result.get("resolution_basis") == "metadata_search"
            and _genuine_author_conflict(
                result.get("metadata_match"),
                title_equivalent=(
                    None if weak_unlocked_year_mismatch
                    else _metadata_result_title_equivalent(ref, result)
                ),
            )
            and not is_unique_same_work_correction):
        result = {"status": "unverified", "via": result.get("via"),
                  "matched_title": result.get("matched_title"),
                  "reason": "title match contradicted by first author — likely a different work",
                  "resolution_basis": "metadata_search", "existence_confidence": "low",
                  "metadata_match": result.get("metadata_match")}
    if pmlr_companion is not None:
        # The typed attempt deliberately does not preserve the publisher receipt.
        # Carry it across a discovery checkpoint, solely for the final report.
        result = {**result, "_pmlr_companion_metadata": pmlr_companion}
    if not providers_pending:
        result = _ask_web_last(ref, result, attempts)
    if discovery_only:
        return {"result": result, "attempts": attempts}
    return _finalize_resolution(ref, result, attempts)


def _declared_arxiv_listed(attempts: list, declared_doi: object) -> str | None:
    """The arXiv id of a declared arXiv DOI that arXiv's id_list lookup lists, else None."""
    try:
        from .providers._arxiv.identifiers import _arxiv_id_from_doi
    except ImportError:  # direct execution
        from resolve.providers._arxiv.identifiers import _arxiv_id_from_doi

    requested = _arxiv_id_from_doi(declared_doi if isinstance(declared_doi, str) else None)
    if not requested:
        return None
    declared_key = str(declared_doi).casefold()
    listed = any(
        isinstance(attempt, dict)
        and attempt.get("via") == "arxiv"
        and attempt.get("status") == "resolved"
        and attempt.get("enrichment_only") is True
        and "id_list" in str(attempt.get("record_id") or "")
        and isinstance(attempt.get("identifiers"), dict)
        and str(attempt["identifiers"].get("doi") or "").casefold() == declared_key
        for attempt in attempts
    )
    return requested if listed else None


_EXACT_LOOKUP_PREFIX = "https://export.arxiv.org/api/query?"


def _unversioned(arxiv_id: str) -> str:
    return re.sub(r"v\d+$", "", arxiv_id.strip(), flags=re.IGNORECASE).casefold()


def _exact_lookup_id(record_id: object) -> str | None:
    """The arXiv id an exact id_list lookup asked for, without its version."""
    if not isinstance(record_id, str) or not record_id.startswith(_EXACT_LOOKUP_PREFIX):
        return None
    ids = urllib.parse.parse_qs(record_id[len(_EXACT_LOOKUP_PREFIX):]).get("id_list") or []
    return _unversioned(ids[0]) if len(ids) == 1 and "," not in ids[0] else None


def _declared_arxiv_record_carries_cited_title(ref: dict, attempts: list, declared_doi: object) -> bool:
    """Whether arXiv lists a declared arXiv DOI whose own record is not another work.

    The record
    arXiv returns for the exact id failed the citation's gates, but only the
    graded title rule makes an identifier's record another work, exactly as
    for a registered DOI (``_declared_doi_other_work``: every title grades
    "mismatch"). A record under the cited title that fails the author gate
    alone proves no absence: DOI.org's not-found is then no hard identifier
    error, and the reference is unverified, never red. A record of another
    title, or one with no title, keeps the hard error.
    """
    try:
        from .matching.titles import title_flag, title_overlap
    except ImportError:  # direct execution
        from resolve.matching.titles import title_flag, title_overlap

    requested = _declared_arxiv_listed(attempts, declared_doi)
    cited = ref.get("title")
    if not requested or not isinstance(cited, str) or not cited.strip():
        return False
    return any(
        isinstance(attempt, dict)
        and attempt.get("via") == "arxiv_search"
        and attempt.get("status") == "unverified"
        and _exact_lookup_id(attempt.get("record_id")) == _unversioned(requested)
        and isinstance(attempt.get("matched_title"), str)
        and attempt["matched_title"].strip()
        and title_flag(title_overlap(attempt["matched_title"], cited)) != "mismatch"
        for attempt in attempts
    )


def _declared_arxiv_record_names_citation(attempts: list, declared_doi: object) -> bool:
    """Whether arXiv lists a declared arXiv DOI and its own record matched the citation.

    arXiv, not DOI.org, is the existence authority for an arXiv DOI (see
    ``arxiv_id_existence_check``), but the existence row carries no metadata.
    DOI.org's not-found stops being the hard identifier error only once the
    arXiv lookup also matched that id's record to the citation (title and
    author gates), even if the preprint was later withheld for a journal
    unit.  An arXiv DOI of another work keeps the hard error.
    """
    requested = _declared_arxiv_listed(attempts, declared_doi)
    if not requested:
        return False
    for attempt in attempts:
        if not (
            isinstance(attempt, dict)
            and attempt.get("via") == "arxiv_search"
            and attempt.get("status") == "resolved"
        ):
            continue
        for link in attempt.get("fulltext_links") or ():
            context = link.get("identity_context") if isinstance(link, dict) else None
            identifiers = context.get("identifiers") if isinstance(context, dict) else None
            if (
                isinstance(identifiers, dict)
                and str(identifiers.get("arxiv_id") or "").casefold() == requested.casefold()
            ):
                return True
    return False
