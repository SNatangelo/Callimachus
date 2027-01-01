# core/resolve/identifier_fallback.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The independent identifier fallback after a hard identifier failure, and its cooldown.

A reference whose declared identifier failed (``not_found`` or ``identifier_mismatch``) and
that the strict identifier repair does not take asks one metadata search whether the work
itself is corroborated, then a PubMed coordinate correction, and Resolve finishes. A provider
cooldown on that search defers only the search: the continuation keeps the declared-identifier
resolution and the finishing context. A resume runs the search and finishes; an exhaustion
records the search as not completed (the checks stay incomplete, never a refutation) and
finishes with the declared-identifier resolution.
"""

import importlib

try:
    from . import http as _http
    from .adjudication_declared_record import untitled_entry_doi_other_work
    from .identifier_repair import (
        ProviderDeferredWork, _fallback_evidence_view, _identifier_repair_module_via,
    )
    from .matching.titles import _short_quoted_title_identifier_fallback_match
    from .provider_attempts import _append_provider_attempt
    from .providers._europepmc.pubmed_lookup import UNKNOWN_JOURNAL
    from .providers._openalex.place_search import search_cited_place
    from .providers._pubmed import coordinates as _pubmed_coordinates
    from .recovered_content import _project_recovered_content
except ImportError:  # direct execution
    from resolve.adjudication_declared_record import untitled_entry_doi_other_work
    from resolve.identifier_repair import (
        ProviderDeferredWork, _fallback_evidence_view, _identifier_repair_module_via,
    )
    from resolve.matching.titles import _short_quoted_title_identifier_fallback_match
    from resolve.provider_attempts import _append_provider_attempt
    from resolve.providers._europepmc.pubmed_lookup import UNKNOWN_JOURNAL
    from resolve.providers._openalex.place_search import search_cited_place
    from resolve.providers._pubmed import coordinates as _pubmed_coordinates
    from resolve.recovered_content import _project_recovered_content
    _http = importlib.import_module("resolve.http")

KIND = "identifier_fallback"
_CONTEXT = frozenset({
    "status", "raw_entry", "titleless_crossref_certificate", "coverage_article_lookups",
    "coverage_payloads", "declared_journal_container_mismatch", "overlap", "flag",
    "identifier_check", "book_membership",
})


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def run_identifier_fallback(
    ref: dict, result: dict, attempts: list[dict], *, search, context: dict,
) -> dict:
    """Search, correct and finish; a cooldown on the search raises its own continuation."""
    state = {"ref": ref, "result": result, "attempts": attempts, "context": context}
    try:
        fallback = search(ref)
    except _http.ProviderCooldownDeferred as exc:
        raise _deferred_search(state, exc) from exc
    return _finish(state, fallback, completed=True)


def resume_identifier_fallback(deferred: ProviderDeferredWork, provider: str) -> dict:
    """Run the deferred search again, then finish; a further cooldown defers the same work."""
    _validate_identifier_fallback_state(deferred.state)
    task = deferred.task(provider)
    if task is None:
        return {"_provider_deferred_cancelled": True}
    try:
        fallback = _resolve_module()._identifier_fallback_search(deferred.state["ref"])
    except _http.ProviderCooldownDeferred as exc:
        if isinstance(exc, ProviderDeferredWork) or str(exc.provider) != provider:
            raise ValueError("identifier fallback search deferred by another provider") from exc
        task["exc"] = exc
        deferred.not_before = exc.not_before
        raise deferred from exc
    deferred.tasks.pop(provider, None)
    deferred.terminal = True
    return _finish(deferred.state, fallback, completed=True)


def exhaust_identifier_fallback(
    deferred: ProviderDeferredWork, provider: str, *, reason: str,
) -> dict:
    """Close the deferred search as not completed and finish with the declared resolution."""
    _validate_identifier_fallback_state(deferred.state)
    task = deferred.tasks.pop(provider, None)
    if task is None:
        return {"_provider_deferred_cancelled": True}
    via = _identifier_repair_module_via(task["module"])
    deferred.state["attempts"].append({
        "via": via,
        "status": "unverified",
        "reason": reason,
        "error_type": "rate_limit",
        "error_reason": reason,
        "retryable": False,
        "attempt_kind": "identifier_fallback",
        "provider_via": via,
    })
    deferred.terminal = True
    unfinished = {
        "status": "unresolved",
        "via": via,
        "reason": f"the independent identifier fallback search did not complete: {reason}",
    }
    return _finish(deferred.state, unfinished, completed=False)


def _deferred_search(state: dict, exc: _http.ProviderCooldownDeferred) -> ProviderDeferredWork:
    # Only the Crossref metadata search defers here (its identifier-fallback mode propagates a
    # pre-send cooldown); any other deferral has no continuation and fails this reference.
    module = _resolve_module()._crossref_resolver_module()
    if isinstance(exc, ProviderDeferredWork) or str(exc.provider) != _identifier_repair_module_via(module):
        raise ValueError("identifier fallback search deferred by another provider") from exc
    # The continuation outlives this call: it keeps its own reference and result, as the
    # strict repair state does.
    state = {**state, "ref": dict(state["ref"]), "result": dict(state["result"])}
    _validate_identifier_fallback_state(state)
    return ProviderDeferredWork(kind=KIND, tasks=[(exc, module)], state=state)


def _finish(state: dict, fallback: dict | None, *, completed: bool) -> dict:
    _svc = _resolve_module()
    ref, result, attempts, context = state["ref"], state["result"], state["attempts"], state["context"]
    identifier_check = context["identifier_check"]
    identifier_check["fallback_attempted"] = fallback is not None
    if fallback is not None:
        if completed:
            _append_provider_attempt(
                attempts,
                fallback,
                prefix={
                    "attempt_kind": "identifier_fallback",
                    "provider_via": fallback.get("via"),
                },
                exclude_fields={"candidate_identifiers"},
            )
            result["identifier_fallback"] = _fallback_evidence_view(fallback)
        else:
            result["identifier_fallback"] = dict(fallback)
        identifier_check.update({
            "fallback_status": fallback.get("status"),
            "fallback_via": fallback.get("via"),
            "fallback_reason": fallback.get("reason"),
            "fallback_matched_title": fallback.get("matched_title"),
            "fallback_metadata_match": fallback.get("metadata_match"),
        })
        # A hard identifier error (e.g. a mangled/garbled DOI) still names a
        # real work: when the independent title search lands on the SAME work
        # — coherent author, year and title — recover its full-text links and
        # abstract so the source is retrievable, WITHOUT promoting the status
        # (it stays flagged; the tag is verified_with_identifier_error). If the
        # other identifiers do not agree, nothing is borrowed and the weaker
        # corroboration tags stand.
        mm = fallback.get("metadata_match") or {}
        short_title_fallback_match = _short_quoted_title_identifier_fallback_match(
            ref,
            fallback.get("matched_title"),
            mm,
            identifier_fallback=True,
        )
        if (fallback.get("status") == "resolved"
                and fallback.get("ordinal_conflict") is not True
                and fallback.get("metadata_conflict") is not True
                and mm.get("ordinal_conflict") is not True
                and mm.get("metadata_conflict") is not True
                and (
                    (
                        mm.get("author_match") is True
                        and mm.get("year_match") is not False
                        and (mm.get("title_overlap") or 0) >= 0.90
                    )
                    or short_title_fallback_match
                )):
            result = _project_recovered_content(result, fallback, ref, attempts)

    place = None
    if completed and fallback is not None and fallback.get("status") not in ("resolved", "unresolved"):
        # The words of an entry without a title may miss the article it cites: before
        # its DOI can accuse it, the cited volume and page are looked up as well.
        untitled = untitled_entry_doi_other_work(ref, [result, *attempts])
        if untitled is not None:
            place = search_cited_place(ref, untitled["place"], resolve_mod=_svc)
            _append_provider_attempt(
                attempts, place,
                prefix={"attempt_kind": "identifier_fallback", "provider_via": "openalex"})

    if fallback is None or fallback.get("status") != "resolved":
        correction = _pubmed_coordinates.pubmed_coordinate_correction_search(
            ref,
            citation_match=_svc._pubmed_citation_match,
            normalize_doi=_svc._normalize_doi_value,
        )
        if (
            correction is not None and correction.get("reason") == UNKNOWN_JOURNAL
            and place is not None and place["status"] == "not_found"
        ):
            # An entry without a title often leaves its authors in the journal name;
            # the other search has just answered for the journals PubMed does not know.
            _append_provider_attempt(attempts, _svc._without_ecitmatch_audit(correction), prefix={"enrichment_only": True})
            correction = None
        if correction is not None:
            _append_provider_attempt(
                attempts,
                _svc._without_ecitmatch_audit(correction),
                prefix={
                    "attempt_kind": "identifier_fallback",
                    "provider_via": correction.get("via"),
                },
            )
            view = _fallback_evidence_view(correction)
            if not completed and (view.get("status") != "resolved" or _project_recovered_content(
                    result, correction, ref, attempts,
            ).get("identifier_error_recovered") is not True):
                # The search did not complete: only a correction that recovers the cited work
                # may replace its unresolved record (the projection is pure and reads neither
                # record, so it decides here as it does below). A PubMed miss, or a match that
                # recovers nothing, never completes the checks.
                return _svc._finish_resolution_after_identifier_repair(ref, result, attempts, **context)
            fallback = view
            result["identifier_fallback"] = fallback
            identifier_check.update({
                "fallback_attempted": True,
                "fallback_status": fallback.get("status"),
                "fallback_via": fallback.get("via"),
                "fallback_reason": fallback.get("reason"),
                "fallback_matched_title": fallback.get("matched_title"),
                "fallback_metadata_match": fallback.get("metadata_match"),
            })
            if fallback.get("status") == "resolved":
                # The compact fallback view deliberately omits attempt-only
                # identifiers.  This accepted PubMed correction is the
                # validated content source, so project from the correction
                # itself while retaining the compact audit summary above.
                result = _project_recovered_content(result, correction, ref, attempts)

    return _svc._finish_resolution_after_identifier_repair(ref, result, attempts, **context)


def _validate_identifier_fallback_state(state: object) -> None:
    if (type(state) is not dict or set(state) != {"ref", "result", "attempts", "context"}
            or type(state["ref"]) is not dict or type(state["result"]) is not dict
            or type(state["attempts"]) is not list
            or any(type(item) is not dict for item in state["attempts"])):
        raise ValueError("invalid identifier-fallback continuation")
    context = state["context"]
    if (type(context) is not dict or set(context) != _CONTEXT
            or context["status"] not in ("not_found", "identifier_mismatch")
            or type(context["titleless_crossref_certificate"]) is not bool
            or type(context["coverage_article_lookups"]) is not list
            or type(context["coverage_payloads"]) is not list
            or type(context["declared_journal_container_mismatch"]) is not bool
            or type(context["identifier_check"]) is not dict
            or context["book_membership"] is not None and type(context["book_membership"]) is not dict):
        raise ValueError("invalid identifier-fallback finishing context")
