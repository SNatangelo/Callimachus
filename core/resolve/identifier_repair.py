#!/usr/bin/env python3
# core/resolve/identifier_repair.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identifier-repair attempt, deferred-work and fallback-view helpers."""

try:
    from . import http as _http
    from . import providers as resolver_modules
    from .doi_values import _identifier_repair_candidate_doi, _normalize_doi_value
    from .found_work_agreement import found_work_contradictions
    from .matching.titles import _article_like_resolution_candidate, _titles_exactly_match
    from .provider_attempts import (
        _CANDIDATE_IDENTIFIER_TYPES, _append_provider_attempt, _provider_attempt_view,
    )
except ImportError:  # direct execution
    import importlib
    _http = importlib.import_module("resolve.http")
    from resolve import providers as resolver_modules
    from resolve.doi_values import _identifier_repair_candidate_doi, _normalize_doi_value
    from resolve.found_work_agreement import found_work_contradictions
    from resolve.matching.titles import _article_like_resolution_candidate, _titles_exactly_match
    from resolve.provider_attempts import (
        _CANDIDATE_IDENTIFIER_TYPES, _append_provider_attempt, _provider_attempt_view,
    )


def _fallback_evidence_view(candidate: dict) -> dict:
    """Project fallback evidence through the shared provider DTO ownership rules."""
    exclude_fields = {
        "pmid", "matched_year", "resolved_identifier", "identifiers",
        "identity_search", "matched_title_aliases",
        "_selected_crossref_title_context", "candidate_identifiers",
        # Attempt-only facts: the bound repair DOI and registry transport
        # diagnostics stay on the provider attempt row, not in the profile.
        "doi", "error_type", "error_reason", "retryable", "http_status",
        # The retraction signal's provenance is stored on the attempt row; the
        # profile keeps only the boolean verdict.
        "retraction_basis",
    }
    exclude_fields.update(
        key for key in candidate
        if isinstance(key, str) and key.startswith("ecitmatch_")
    )
    projected = _provider_attempt_view(
        candidate, exclude_fields=exclude_fields,
    )
    candidate_identifiers = candidate.get("candidate_identifiers")
    if "candidate_identifiers" in candidate and (
        type(candidate_identifiers) is not dict
        or set(candidate_identifiers) - _CANDIDATE_IDENTIFIER_TYPES
    ):
        # Keep unsupported shapes visible to the strict profile validator.  A
        # well-formed candidate DOI is only a lookup lead, not fallback evidence.
        projected["candidate_identifiers"] = candidate_identifiers
    weak_fields = ("matched_title", "metadata_match", "resolution_basis", "existence_confidence")
    if (
        projected.get("status") in {"unverified", "unresolved"}
        and projected.get("resolution_basis") == "metadata_search"
        and projected.get("existence_confidence") == "low"
        and any(field not in projected for field in weak_fields)
    ):
        # No complete matched record: a partial weak candidate is not fallback
        # evidence; what was seen or rejected stays on the attempt rows.
        for field in weak_fields:
            projected.pop(field, None)
    return projected


class ProviderDeferredWork(_http.SemanticScholarCooldownDeferred):
    """In-memory provider-local continuations for one already-processed reference."""

    def __init__(self, *, kind: str, tasks: list[tuple[_http.ProviderCooldownDeferred, object]], state: dict):
        providers = [exc.provider for exc, _module in tasks]
        if len(set(providers)) != len(providers):
            raise ValueError("duplicate provider-local deferred task")
        _http.ProviderCooldownDeferred.__init__(
            self, not_before=min(exc.not_before for exc, _module in tasks), provider="_provider_deferred"
        )
        self.kind = kind
        self.tasks = {exc.provider: {"exc": exc, "module": module} for exc, module in tasks}
        self.state = state
        self.terminal = False

    def providers(self):
        return tuple(self.tasks)

    def task(self, provider):
        return self.tasks.get(provider)


def _strict_identifier_repair_eligible(ref: dict) -> bool:
    return bool(
        _normalize_doi_value(ref.get("doi"))
        and _article_like_resolution_candidate(ref)
    )


def _identifier_repair_without_unverified_doi(candidate: dict) -> dict:
    """Keep recovered metadata while withholding an unverified DOI identity."""
    guarded = dict(candidate)
    resolved_identifier = guarded.get("resolved_identifier")
    if (
        isinstance(resolved_identifier, dict)
        and str(resolved_identifier.get("type") or "").casefold() == "doi"
    ):
        guarded.pop("resolved_identifier", None)
    guarded.pop("doi", None)
    identifiers = guarded.get("identifiers")
    if isinstance(identifiers, dict) and "doi" in identifiers:
        identifiers = dict(identifiers)
        identifiers.pop("doi", None)
        if identifiers:
            guarded["identifiers"] = identifiers
        else:
            guarded.pop("identifiers", None)
    return guarded


def _identifier_repair_module_via(module: object) -> str:
    return str(
        getattr(module, "RESOLVE_NAME", None)
        or getattr(module, "NAME", None)
        or resolver_modules.origin_name(module)
        or "resolver"
    )


def _validate_identifier_repair_state(state: dict) -> None:
    if type(state) is not dict or set(state) != {
        "ref", "result", "attempts", "context", "repair",
    }:
        raise ValueError("invalid strict identifier-repair continuation")
    if (type(state["ref"]) is not dict or type(state["result"]) is not dict
            or type(state["attempts"]) is not list
            or any(type(item) is not dict for item in state["attempts"])):
        raise ValueError("invalid strict identifier-repair reference state")
    context = state["context"]
    if type(context) is not dict or set(context) != {
        "status", "raw_entry", "titleless_crossref_certificate",
        "coverage_article_lookups", "coverage_payloads",
        "declared_journal_container_mismatch", "overlap", "flag",
        "identifier_check",
    }:
        raise ValueError("invalid strict identifier-repair finalizer context")
    if (type(context["status"]) is not str
            or type(context["titleless_crossref_certificate"]) is not bool
            or type(context["coverage_article_lookups"]) is not list
            or type(context["coverage_payloads"]) is not list
            or type(context["declared_journal_container_mismatch"]) is not bool
            or type(context["identifier_check"]) is not dict):
        raise ValueError("invalid strict identifier-repair finalizer values")
    repair = state["repair"]
    if type(repair) is not dict or set(repair) != {
        "modules", "pubmed_module", "completed", "pubmed_done", "pending", "fallback", "admitted", "first_search",
        "validation_candidate", "validation_done", "validation_conflict",
        "validation_conflict_reason", "incomplete", "attempted",
    }:
        raise ValueError("invalid strict identifier-repair cursor")
    if (type(repair["modules"]) is not list or len(repair["modules"]) != 2
            or type(repair["completed"]) is not list or len(repair["completed"]) != 2
            or any(type(item) is not bool for item in repair["completed"])
            or type(repair["pubmed_done"]) is not bool
            or type(repair["pending"]) is not dict
            or repair["fallback"] is not None and type(repair["fallback"]) is not dict
            or repair["first_search"] is not None and (
                type(repair["first_search"]) is not dict or set(repair["first_search"]) != {"result"}
                or repair["first_search"]["result"] is not None
                and type(repair["first_search"]["result"]) is not dict)
            or repair["admitted"] is not None and type(repair["admitted"]) is not dict
            or repair["validation_candidate"] is not None
            and type(repair["validation_candidate"]) is not dict
            or type(repair["validation_done"]) is not bool
            or type(repair["validation_conflict"]) is not bool
            or repair["validation_conflict_reason"] is not None
            and type(repair["validation_conflict_reason"]) is not str
            or type(repair["incomplete"]) is not bool
            or type(repair["attempted"]) is not bool):
        raise ValueError("invalid strict identifier-repair cursor values")
    for provider, item in repair["pending"].items():
        if (type(provider) is not str or type(item) is not dict
                or set(item) != {"phase", "index"}
                or item["phase"] not in {"search", "pubmed", "validation"}
                or type(item["index"]) is not int
                or item["index"] not in {0, 1, 2}
                or item["phase"] == "pubmed" and item["index"] != 2
                or item["phase"] == "validation" and item["index"] != 1
                or item["phase"] == "search" and item["index"] not in {0, 1}):
            raise ValueError("invalid strict identifier-repair pending stage")


def _names_the_cited_title(ref: dict, candidate: dict) -> bool:
    """Whether the row a provider returned carries exactly the cited title."""
    return (
        isinstance(candidate.get("metadata_match"), dict)
        and all(
            isinstance(title, str) and title
            for title in (ref.get("title"), candidate.get("matched_title"))
        )
        and _titles_exactly_match(ref["title"], candidate["matched_title"])
    )


def _cited_title_rank(ref: dict, candidate: dict) -> int:
    """2: the cited title and nothing against it; 1: the cited title; 0: another row."""
    if not _names_the_cited_title(ref, candidate):
        return 0
    return 1 if found_work_contradictions(ref, candidate) else 2


def _identifier_repair_record_fallback(
    ref: dict, repair: dict, candidate: dict, index: int,
) -> None:
    current = repair["fallback"]
    # Crossref answers with its nearest row even when it lacks the work: such a
    # row never hides the cited title found by another provider, and a record of
    # that title which contradicts the citation never hides one that agrees.
    rank = _cited_title_rank(ref, candidate)
    current_rank = _cited_title_rank(ref, current) if current is not None else -1
    if current is None:
        repair["fallback"] = dict(candidate)
    elif rank != current_rank:
        if rank > current_rank:
            repair["fallback"] = dict(candidate)
    elif index == 0 and isinstance(candidate.get("metadata_match"), dict):
        repair["fallback"] = dict(candidate)
    elif (
        index in {1, 2}
        and not isinstance(current.get("metadata_match"), dict)
        and isinstance(candidate.get("metadata_match"), dict)
    ):
        repair["fallback"] = dict(candidate)


def _append_identifier_repair_attempt(
    state: dict, candidate: dict, module: object,
) -> None:
    _append_provider_attempt(
        state["attempts"], dict(candidate),
        prefix={
            "attempt_kind": "identifier_fallback",
            "provider_via": _identifier_repair_module_via(module),
        },
        exclude_fields={"candidate_identifiers"},
    )


def _append_identifier_repair_deferred(
    state: dict, module: object, *, phase: str, reason: str,
) -> None:
    if phase == "validation":
        candidate = state["repair"]["validation_candidate"] or {}
        selected_doi, _ = _identifier_repair_candidate_doi(candidate)
        state["attempts"].append({
            "via": "identifier_validation:crossref",
            "status": "unresolved",
            "reason": reason,
            "identifier_type": "doi",
            "identifier_value": selected_doi,
        })
        return
    via = _identifier_repair_module_via(module)
    state["attempts"].append({
        "via": via,
        "status": "unresolved",
        "reason": reason,
        "attempt_kind": "identifier_fallback",
        "provider_via": via,
    })


def _queue_identifier_repair_task(
    state: dict, exc: _http.ProviderCooldownDeferred, module: object, *,
    phase: str, index: int, deferred_work: ProviderDeferredWork | None,
    local_tasks: list[tuple[_http.ProviderCooldownDeferred, object]],
) -> None:
    repair = state["repair"]
    provider = str(exc.provider)
    if provider in repair["pending"]:
        raise ValueError("duplicate strict identifier-repair provider stage")
    repair["pending"][provider] = {"phase": phase, "index": index}
    _append_identifier_repair_deferred(
        state, module, phase=phase, reason="rate_limit_deferred (no request sent)",
    )
    if deferred_work is None:
        local_tasks.append((exc, module))
    else:
        if provider in deferred_work.tasks:
            raise ValueError("duplicate strict identifier-repair cooldown task")
        deferred_work.tasks[provider] = {"exc": exc, "module": module}
        deferred_work.not_before = min(
            task["exc"].not_before for task in deferred_work.tasks.values()
        )


def _identifier_repair_attempt_for_deferred(
    state: dict, module: object, *, phase: str, reason: str,
) -> None:
    _append_identifier_repair_deferred(state, module, phase=phase, reason=reason)


def _cancel_identifier_repair_searches(
    state: dict, *, deferred_work: ProviderDeferredWork | None,
    local_tasks: list[tuple[_http.ProviderCooldownDeferred, object]],
) -> None:
    repair = state["repair"]
    for provider, item in list(repair["pending"].items()):
        if item["phase"] not in {"search", "pubmed"}:
            continue
        repair["pending"].pop(provider)
        if item["phase"] == "search":
            repair["completed"][item["index"]] = True
        else:
            repair["pubmed_done"] = True
        module = None
        if deferred_work is not None:
            task = deferred_work.tasks.pop(provider, None)
            module = task["module"] if task else None
        if module is None:
            for exc, candidate_module in local_tasks:
                if str(exc.provider) == provider:
                    module = candidate_module
                    break
            local_tasks[:] = [
                (exc, candidate_module) for exc, candidate_module in local_tasks
                if str(exc.provider) != provider
            ]
        if module is not None:
            _identifier_repair_attempt_for_deferred(
                state, module, phase=item["phase"],
                reason="rate_limit_deferred (stage no longer needed after admission)",
            )


def _identifier_repair_fallback_view(
    candidate: dict, *, admitted: bool,
    explicit_rejection_reason: str | None = None,
    validation_conflict_reason: str | None = None,
) -> dict:
    """Project only the persisted compact fallback contract, preserving provider truth."""
    via = candidate.get("via")
    status = candidate.get("status")
    reason = (
        validation_conflict_reason
        or explicit_rejection_reason
        or candidate.get("reason")
    )
    if via in {"crossref_metadata", "openalex_search"}:
        metadata_match = candidate.get("metadata_match")
        preserve_crossref_discovery_status = bool(
            status == "resolved"
            and not admitted
            and via == "crossref_metadata"
            and explicit_rejection_reason is None
            and validation_conflict_reason is None
        )
        if status == "resolved" and not admitted and not preserve_crossref_discovery_status:
            status = "unverified"
            reason = reason or explicit_rejection_reason or (
                "metadata candidate did not pass strict independent identifier-repair admission"
            )
        if status == "ambiguous":
            status = "unverified"
        out = {"status": status, "via": via, "reason": reason}
        if (
            status == "unverified"
            and isinstance(candidate.get("matched_title"), str)
            and isinstance(metadata_match, dict)
            and candidate.get("resolution_basis") == "metadata_search"
        ):
            out.update({
                "matched_title": candidate["matched_title"],
                "resolution_basis": "metadata_search",
                "existence_confidence": "low",
                "metadata_match": metadata_match,
            })
        elif status == "resolved":
            for key in (
                "matched_title", "matched_authors", "abstract", "retracted",
                "fulltext_exists", "oa_status", "work_type", "resolution_basis",
                "existence_confidence", "metadata_match",
            ):
                if key in candidate:
                    out[key] = candidate[key]
            links = []
            for link in candidate.get("fulltext_links") or ():
                if not isinstance(link, dict) or not isinstance(link.get("url"), str):
                    continue
                compact_link = {"url": link["url"]}
                for key in ("content_type", "intended_application"):
                    if isinstance(link.get(key), str):
                        compact_link[key] = link[key]
                links.append(compact_link)
            out["fulltext_links"] = links
        return out
    return _fallback_evidence_view(candidate)
