#!/usr/bin/env python3
# core/resolve/identifier_repair_execution.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identifier-repair state construction, search, validation and continuation steps."""

import importlib

try:
    from .retraction_basis import merged_flag_basis
    from .identifier_repair import (
        ProviderDeferredWork,
        _append_identifier_repair_attempt,
        _cancel_identifier_repair_searches,
        _identifier_repair_fallback_view,
        _identifier_repair_module_via,
        _identifier_repair_record_fallback,
        _identifier_repair_without_unverified_doi,
        _queue_identifier_repair_task,
        _validate_identifier_repair_state,
    )
    from .provider_attempts import _append_provider_attempt
    from .bibliographic_adjudication import _doi_recovery_bibliography_matches
    from . import http as _http
    from .doi_values import _identifier_repair_candidate_doi, _normalize_doi_value
    from .providers._pubmed import coordinates as _pubmed_coordinates
    from .found_work_agreement import found_work_contradictions
    from .identifier_repair_admission import _identifier_repair_candidate_admitted, _identifier_repair_doi_authority, _identifier_repair_explicit_rejection_reason
except ImportError:  # direct execution
    from resolve.retraction_basis import merged_flag_basis
    from resolve.identifier_repair import (
        ProviderDeferredWork,
        _append_identifier_repair_attempt,
        _cancel_identifier_repair_searches,
        _identifier_repair_fallback_view,
        _identifier_repair_module_via,
        _identifier_repair_record_fallback,
        _identifier_repair_without_unverified_doi,
        _queue_identifier_repair_task,
        _validate_identifier_repair_state,
    )
    from resolve.provider_attempts import _append_provider_attempt
    from resolve.bibliographic_adjudication import _doi_recovery_bibliography_matches
    from resolve.doi_values import _identifier_repair_candidate_doi, _normalize_doi_value
    from resolve.providers._pubmed import coordinates as _pubmed_coordinates
    from resolve.found_work_agreement import found_work_contradictions
    from resolve.identifier_repair_admission import _identifier_repair_candidate_admitted, _identifier_repair_doi_authority, _identifier_repair_explicit_rejection_reason
    _http = importlib.import_module("resolve.http")


def _resolve_module():
    try:
        return importlib.import_module("core.resolve.service")
    except ImportError:  # direct execution fallback
        return importlib.import_module("service")


def _new_identifier_repair_state(
    ref: dict, result: dict, attempts: list[dict], *, status: str,
    raw_entry: str | None, titleless_crossref_certificate: bool,
    coverage_article_lookups: list[dict], coverage_payloads: list[dict],
    declared_journal_container_mismatch: bool, overlap: float | None,
    flag: str | None, identifier_check: dict, first_search: dict | None = None,
) -> dict:
    _svc = _resolve_module()
    _resolver_registry = _svc._resolver_registry
    registry = _resolver_registry()
    crossref_module = registry.get("crossref_metadata")
    if crossref_module is None:
        raise RuntimeError("crossref_metadata resolver missing")
    return {
        "ref": dict(ref),
        "result": dict(result),
        "attempts": attempts,
        "context": {
            "status": status,
            "raw_entry": raw_entry,
            "titleless_crossref_certificate": titleless_crossref_certificate,
            "coverage_article_lookups": list(coverage_article_lookups),
            "coverage_payloads": list(coverage_payloads),
            "declared_journal_container_mismatch": declared_journal_container_mismatch,
            "overlap": overlap,
            "flag": flag,
            "identifier_check": dict(identifier_check),
        },
        "repair": {
            "modules": [crossref_module, registry.get("openalex_search")],
            "pubmed_module": registry.get("europepmc"),
            "completed": [False, False],
            "pubmed_done": False,
            "pending": {},
            "fallback": None,
            # {"result": ...} when book discovery already ran the first search for this reference.
            "first_search": first_search,
            "admitted": None,
            "validation_candidate": None,
            "validation_done": False,
            "validation_conflict": False,
            "validation_conflict_reason": None,
            "incomplete": False,
            "attempted": False,
        },
    }


def _execute_identifier_repair_search(state: dict, index: int) -> None:
    _svc = _resolve_module()
    _call_registry_resolver = _svc._call_registry_resolver
    _identifier_fallback_search = _svc._identifier_fallback_search
    repair = state["repair"]
    module = repair["modules"][index]
    if module is None:
        repair["completed"][index] = True
        return
    repair["attempted"] = True
    ref = state["ref"]
    recorded = repair["first_search"] if index == 0 else None
    if recorded is not None:
        candidate = recorded["result"]
    else:
        candidate = (
            _identifier_fallback_search(ref)
            if index == 0
            else _call_registry_resolver(module, ref, mode="identifier_fallback")
        )
    repair["completed"][index] = True
    if not isinstance(candidate, dict):
        return
    _append_identifier_repair_attempt(state, candidate, module)
    identity_search = candidate.get("identity_search")
    if (
        candidate.get("status") == "unresolved"
        or isinstance(identity_search, dict)
        and identity_search.get("completion") == "incomplete"
    ):
        repair["incomplete"] = True
    _identifier_repair_record_fallback(ref, repair, candidate, index)
    provider = _identifier_repair_module_via(module)
    if not _identifier_repair_candidate_admitted(
        ref, candidate, state["attempts"], provider=provider,
    ):
        return
    selected_doi, doi_conflict = _identifier_repair_candidate_doi(candidate)
    if doi_conflict:
        return
    if selected_doi:
        selected_identifier = candidate.get("resolved_identifier")
        if (
            isinstance(selected_identifier, dict)
            and str(selected_identifier.get("type") or "").casefold() == "doi"
            and _normalize_doi_value(selected_identifier.get("value")) == selected_doi
            and selected_identifier.get("validated_via")
        ):
            authority = _identifier_repair_doi_authority(state, selected_doi)
            if authority.get("status") == "resolved":
                repair["admitted"] = dict(candidate)
            else:
                if authority.get("status") == "unresolved":
                    repair["incomplete"] = True
                repair["admitted"] = _identifier_repair_without_unverified_doi(candidate)
        else:
            repair["validation_candidate"] = dict(candidate)
            repair["validation_done"] = False
    else:
        repair["admitted"] = dict(candidate)
        repair["validation_candidate"] = None
        repair["validation_done"] = True
    if (
        state["context"]["status"] == "not_found" and ref.get("doi")
        and found_work_contradictions(ref, candidate)
    ):
        # It would accuse the citation: ask the other archives first. Only a
        # Crossref row already is the registry's own record.
        repair["admitted"] = None
        if index == 0:
            repair["validation_candidate"] = None


def _execute_identifier_repair_pubmed(state: dict) -> None:
    _svc = _resolve_module()
    _pubmed_citation_match = _svc._pubmed_citation_match
    _without_ecitmatch_audit = _svc._without_ecitmatch_audit
    repair = state["repair"]
    repair["attempted"] = True
    correction = _pubmed_coordinates.pubmed_coordinate_correction_search(
        state["ref"],
        citation_match=_pubmed_citation_match,
        normalize_doi=_normalize_doi_value,
    )
    repair["pubmed_done"] = True
    if not isinstance(correction, dict):
        return
    provider = correction.get("via") or "pubmed_citation_match"
    _append_provider_attempt(
        state["attempts"], _without_ecitmatch_audit(correction),
        prefix={
            "attempt_kind": "identifier_fallback",
            "provider_via": provider,
        },
    )
    if correction.get("status") == "unresolved":
        repair["incomplete"] = True
    if correction.get("status") == "resolved":
        corrected_doi, doi_conflict = _identifier_repair_candidate_doi(correction)
        if doi_conflict:
            repair["admitted"] = _identifier_repair_without_unverified_doi(correction)
            repair["validation_conflict"] = True
            repair["validation_conflict_reason"] = (
                "PubMed correction contains conflicting DOI evidence"
            )
            return
        if corrected_doi:
            authority = _identifier_repair_doi_authority(state, corrected_doi)
            if authority.get("status") == "resolved":
                # The PubMed record already provides independent same-work
                # metadata; DOI.org supplies the required registry authority.
                repair["admitted"] = dict(correction)
            else:
                if authority.get("status") == "unresolved":
                    repair["incomplete"] = True
                # Preserve PubMed recovery without selecting its unverified DOI.
                repair["admitted"] = _identifier_repair_without_unverified_doi(
                    correction,
                )
            return
        repair["admitted"] = dict(correction)
        return
    _identifier_repair_record_fallback(state["ref"], repair, correction, 1)


def _execute_identifier_repair_validation(state: dict) -> None:
    _svc = _resolve_module()
    _call_registry_resolver = _svc._call_registry_resolver
    repair = state["repair"]
    candidate = repair["validation_candidate"]
    module = repair["modules"][0]
    selected_doi, doi_conflict = _identifier_repair_candidate_doi(candidate or {})
    repair["validation_done"] = True
    if doi_conflict or not selected_doi:
        repair["validation_conflict"] = True
        repair["validation_conflict_reason"] = (
            "selected OpenAlex record contains conflicting or missing DOI evidence"
            if doi_conflict else "selected metadata record contains no DOI"
        )
        return
    authority = _identifier_repair_doi_authority(state, selected_doi)
    if authority.get("status") != "resolved":
        if authority.get("status") == "unresolved":
            repair["incomplete"] = True
        # A discovered DOI without a positive DOI.org authority check remains
        # metadata-only; a registry or provider miss never promotes it.
        repair["admitted"] = _identifier_repair_without_unverified_doi(candidate)
        return

    agency = authority.get("_registration_agency_observation")
    if not isinstance(agency, dict):
        agency = {
            "status": "unresolved", "registration_agency": None,
            "reason": "registration-agency observation unavailable after DOI authority check",
        }
    registration_agency = (
        agency.get("registration_agency")
        if agency.get("status") == "resolved" else None
    )
    agency_unknown = registration_agency not in {"crossref", "datacite"}
    try:
        from .providers import datacite as datacite_provider
    except ImportError:  # pragma: no cover - direct execution fallback
        from providers import datacite as datacite_provider

    validation = None
    if registration_agency != "datacite":
        if module is not None:
            validation = _call_registry_resolver(
                module, state["ref"], mode="identifier_validation",
                identifier={"type": "doi", "value": selected_doi},
            )
        if not isinstance(validation, dict):
            validation = {
                "status": "unresolved", "via": "crossref",
                "reason": "Crossref did not return a discovered DOI validation result",
            }
        validation_attempt = dict(validation)
        validation_attempt["via"] = "identifier_validation:crossref"
        _append_provider_attempt(
            state["attempts"], validation_attempt,
            prefix={"identifier_type": "doi", "identifier_value": selected_doi},
        )
        if validation.get("status") == "unresolved":
            repair["incomplete"] = True
            repair["admitted"] = _identifier_repair_without_unverified_doi(candidate)
            return
        if validation.get("status") == "not_found" and not agency_unknown:
            # DOI.org confirmed this DOI, but its known agency has no record;
            # the metadata candidate remains usable without this DOI identity.
            repair["admitted"] = _identifier_repair_without_unverified_doi(candidate)
            return
        if validation.get("status") not in {"not_found", "resolved"}:
            repair["validation_conflict"] = True
            repair["validation_conflict_reason"] = (
                "exact alternate DOI metadata did not corroborate the cited metadata"
            )
            return

    native_validation = None
    if registration_agency == "datacite" or (
        agency_unknown and validation is not None
        and validation.get("status") == "not_found"
    ):
        native_validation = datacite_provider.validate_doi(selected_doi)
    if native_validation is not None:
        native_attempt = {
            **native_validation,
            "via": "identifier_validation:datacite",
            "identifier_type": "doi",
            "identifier_value": selected_doi,
        }
        if native_validation.get("status") == "resolved":
            from .decision import (
                _DATACITE_NATIVE_DOI_VALIDATED_VIA,
                _datacite_native_doi_evidence,
            )
            profile, native_title, resource_type, issue = _datacite_native_doi_evidence(
                state["ref"], selected_doi,
                native_validation.get(datacite_provider.DATACITE_NATIVE_DOI_PROOF_FIELD),
            )
            if native_title:
                native_attempt["matched_title"] = native_title
            if isinstance(resource_type, str):
                native_attempt["work_type"] = resource_type
            if isinstance(profile, dict):
                native_attempt["metadata_match"] = profile
            if issue:
                native_attempt["reason"] = issue
            native_attempt["resolved_identifier"] = {
                "type": "doi", "value": selected_doi,
                "validated_via": _DATACITE_NATIVE_DOI_VALIDATED_VIA,
            }
        _append_provider_attempt(
            state["attempts"], native_attempt,
            prefix={"identifier_type": "doi", "identifier_value": selected_doi},
        )
        validation = native_attempt
        if validation.get("status") == "unresolved":
            repair["incomplete"] = True
            repair["admitted"] = _identifier_repair_without_unverified_doi(candidate)
            return
        if validation.get("status") == "not_found":
            repair["admitted"] = _identifier_repair_without_unverified_doi(candidate)
            return
    if not isinstance(validation, dict):
        repair["incomplete"] = True
        repair["admitted"] = _identifier_repair_without_unverified_doi(candidate)
        return
    validation_doi, validation_doi_conflict = _identifier_repair_candidate_doi(validation)
    selected_identifier = validation.get("resolved_identifier")
    if (
        validation.get("status") == "resolved"
        and not validation_doi_conflict
        and validation_doi
        and validation_doi.casefold() == selected_doi.casefold()
        and isinstance(selected_identifier, dict)
        and str(selected_identifier.get("type") or "").casefold() == "doi"
        and _normalize_doi_value(selected_identifier.get("value")) == selected_doi
        and selected_identifier.get("validated_via")
        and _identifier_repair_candidate_admitted(
            state["ref"], validation, state["attempts"],
            provider="crossref_validation", allow_crossref_short_title=False,
        )
        and _doi_recovery_bibliography_matches(state["ref"], candidate, require_complete=False)
        and _doi_recovery_bibliography_matches(state["ref"], validation)
    ):
        admitted = dict(candidate)
        admitted["retracted"] = (
            bool(candidate.get("retracted")) or bool(validation.get("retracted"))
        )
        retraction_basis = merged_flag_basis(candidate, validation)
        if retraction_basis is not None:
            admitted["retraction_basis"] = retraction_basis
        admitted["resolved_identifier"] = dict(selected_identifier)
        # Retain the actual selected DOI record's complete comparison before
        # the compact audit DTO removes private author/title scoring context.
        for field in ("metadata_match", "matched_author_records", "_selected_crossref_title_context"):
            if field in validation:
                admitted[field] = validation[field]
        identifiers = dict(admitted.get("identifiers") or {})
        identifiers["doi"] = selected_doi
        admitted["identifiers"] = identifiers
        repair["admitted"] = admitted
        return
    if validation.get("status") == "resolved" or validation.get("status") == "unverified":
        repair["validation_conflict"] = True
        repair["validation_conflict_reason"] = (
            "exact alternate DOI metadata did not corroborate the cited metadata"
        )


def _finish_identifier_repair_state(
    state: dict, *, deferred_work: ProviderDeferredWork | None = None,
    local_tasks: list[tuple[_http.ProviderCooldownDeferred, object]] | None = None,
) -> dict:
    _svc = _resolve_module()
    _finish_resolution_after_identifier_repair = _svc._finish_resolution_after_identifier_repair
    _project_recovered_content = _svc._project_recovered_content
    _validate_identifier_repair_state(state)
    repair = state["repair"]
    context = state["context"]
    result = state["result"]
    attempts = state["attempts"]
    candidate = repair["admitted"]
    fallback = candidate if candidate is not None else repair["fallback"]
    fallback_view = (
        _identifier_repair_fallback_view(
            fallback,
            admitted=candidate is not None,
            explicit_rejection_reason=(
                _identifier_repair_explicit_rejection_reason(
                    state["ref"], fallback, attempts,
                )
                if candidate is None and isinstance(fallback, dict)
                and fallback.get("status") == "resolved" else None
            ),
            validation_conflict_reason=(
                repair["validation_conflict_reason"]
                if repair["validation_conflict"] else None
            ),
        )
        if isinstance(fallback, dict) else None
    )
    if repair["incomplete"] and candidate is None and fallback_view is None:
        if fallback_view is None:
            fallback_view = {
                "status": "unresolved",
                "via": "crossref_metadata",
                "reason": "one or more independent identifier-repair checks did not complete",
            }
    if fallback_view is not None:
        result["identifier_fallback"] = fallback_view
    identifier_check = context["identifier_check"]
    identifier_check["fallback_attempted"] = bool(repair["attempted"])
    if fallback_view is not None:
        identifier_check.update({
            "fallback_status": fallback_view.get("status"),
            "fallback_via": fallback_view.get("via"),
            "fallback_reason": fallback_view.get("reason"),
            "fallback_matched_title": fallback_view.get("matched_title"),
            "fallback_metadata_match": fallback_view.get("metadata_match"),
        })
    if isinstance(candidate, dict):
        result = _project_recovered_content(result, candidate, state["ref"], attempts)
    return _finish_resolution_after_identifier_repair(
        state["ref"], result, attempts, status=context["status"],
        raw_entry=context["raw_entry"],
        titleless_crossref_certificate=context["titleless_crossref_certificate"],
        coverage_article_lookups=context["coverage_article_lookups"],
        coverage_payloads=context["coverage_payloads"],
        declared_journal_container_mismatch=context["declared_journal_container_mismatch"],
        overlap=context["overlap"], flag=context["flag"],
        identifier_check=identifier_check,
    )


def _continue_identifier_repair(
    state: dict, *, deferred_work: ProviderDeferredWork | None = None,
) -> dict:
    _validate_identifier_repair_state(state)
    repair = state["repair"]
    local_tasks: list[tuple[_http.ProviderCooldownDeferred, object]] = []
    crossref_module = repair["modules"][0]
    crossref_pending_search = any(
        pending["phase"] == "search" and pending["index"] == 0
        for pending in repair["pending"].values()
    )
    if (
        not repair["completed"][0]
        and not crossref_pending_search
        and repair["admitted"] is None
    ):
        try:
            _execute_identifier_repair_search(state, 0)
        except _http.ProviderCooldownDeferred as exc:
            if crossref_module is None:
                raise
            _queue_identifier_repair_task(
                state, exc, crossref_module, phase="search", index=0,
                deferred_work=deferred_work, local_tasks=local_tasks,
            )

    pubmed_pending = any(
        pending["phase"] == "pubmed" for pending in repair["pending"].values()
    )
    if (
        not repair["pubmed_done"]
        and not pubmed_pending
        and repair["admitted"] is None
    ):
        pubmed_module = repair["pubmed_module"]
        try:
            _execute_identifier_repair_pubmed(state)
        except _http.ProviderCooldownDeferred as exc:
            if pubmed_module is None:
                raise
            _queue_identifier_repair_task(
                state, exc, pubmed_module, phase="pubmed", index=2,
                deferred_work=deferred_work, local_tasks=local_tasks,
            )

    openalex_module = repair["modules"][1]
    openalex_pending = any(
        pending["phase"] == "search" and pending["index"] == 1
        for pending in repair["pending"].values()
    )
    if (
        not repair["completed"][1]
        and not openalex_pending
        and repair["admitted"] is None
        and repair["validation_candidate"] is None
    ):
        try:
            _execute_identifier_repair_search(state, 1)
        except _http.ProviderCooldownDeferred as exc:
            if openalex_module is None:
                raise
            _queue_identifier_repair_task(
                state, exc, openalex_module, phase="search", index=1,
                deferred_work=deferred_work, local_tasks=local_tasks,
            )
    if repair["validation_candidate"] is not None and not repair["validation_done"]:
        crossref_provider = repair["modules"][0]
        crossref_pending_search = any(
            pending["phase"] == "search" and pending["index"] == 0
            for pending in repair["pending"].values()
        )
        validation_pending = any(
            pending["phase"] == "validation"
            for pending in repair["pending"].values()
        )
        if not crossref_pending_search and not validation_pending:
            try:
                _execute_identifier_repair_validation(state)
            except _http.ProviderCooldownDeferred as exc:
                if crossref_provider is None:
                    raise
                _queue_identifier_repair_task(
                    state, exc, crossref_provider, phase="validation", index=1,
                    deferred_work=deferred_work, local_tasks=local_tasks,
                )
    if repair["admitted"] is not None:
        _cancel_identifier_repair_searches(
            state, deferred_work=deferred_work, local_tasks=local_tasks,
        )
    if deferred_work is not None and deferred_work.tasks:
        deferred_work.not_before = min(
            task["exc"].not_before for task in deferred_work.tasks.values()
        )
        raise deferred_work
    if local_tasks:
        raise ProviderDeferredWork(
            kind="identifier_repair", tasks=local_tasks, state=state,
        )
    result = _finish_identifier_repair_state(state, deferred_work=deferred_work)
    if deferred_work is not None:
        deferred_work.terminal = True
    return result
