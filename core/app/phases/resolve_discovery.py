#!/usr/bin/env python3
# core/app/phases/resolve_discovery.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Discovery sessions, durable discovery snapshots and cohort finalization for the resolve phase."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, replace
from importlib import import_module

from core.infra import perf as _perf
from core.resolve import service as _resolve
from core.app.runtime.resolve_failures import _resolve_exception_result


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


_DISCOVERY_UNIT_GROUP = "resolve_discovery"


@dataclass(frozen=True)
class BatchSessions:
    """The provider sessions one resolve pass shares between its references."""

    neurips_index_session: object
    openalex_batch_session: object
    semantic_scholar_batch_session: object
    pubmed_batch_session: object
    scholar_archive_circuit_session: object
    pmc_idconv_batch_session: object
    doi_authority_session: object
    # Whether discovery runs in batches; asked once, when the sessions are opened.
    active: bool

    def for_live_answers(self) -> BatchSessions:
        """Without the sessions that may hold answers saved before this run."""
        return replace(
            self, neurips_index_session=None, openalex_batch_session=None,
            semantic_scholar_batch_session=None, pubmed_batch_session=None,
            pmc_idconv_batch_session=None, doi_authority_session=None,
        )

    @property
    def all_kwargs(self) -> dict:
        return {
            "neurips_index_session": self.neurips_index_session,
            "scholar_archive_circuit_session": self.scholar_archive_circuit_session,
            **self.prime_kwargs,
        }

    @property
    def prime_kwargs(self) -> dict:
        """The sessions that can be primed with the identifiers of a whole cohort."""
        return {
            "doi_authority_session": self.doi_authority_session,
            "openalex_batch_session": self.openalex_batch_session,
            "semantic_scholar_batch_session": self.semantic_scholar_batch_session,
            "pubmed_batch_session": self.pubmed_batch_session,
            "pmc_idconv_batch_session": self.pmc_idconv_batch_session,
        }

    @property
    def exhaust_kwargs(self) -> dict:
        """What giving up on a provider may still use: neither one is a batch."""
        return {
            "neurips_index_session": self.neurips_index_session,
            "doi_authority_session": self.doi_authority_session,
        }


def open_batch_sessions(stack: contextlib.ExitStack, fetch_context) -> BatchSessions:
    """Open the sessions of one resolve pass; ``stack`` closes them."""
    openalex_batch_session = _resolve.new_openalex_batch_session()
    if openalex_batch_session is not None:
        stack.callback(openalex_batch_session.close)
        register_lookup = getattr(fetch_context, "register_provider_record_lookup", None)
        matched_record = getattr(openalex_batch_session, "matched_record", None)
        if callable(register_lookup) and callable(matched_record):
            register_lookup("openalex", matched_record)
    semantic_scholar_batch_session = _resolve.new_semantic_scholar_batch_session()
    if semantic_scholar_batch_session is not None:
        stack.callback(semantic_scholar_batch_session.close)
    pubmed_batch_session = _resolve.new_pubmed_batch_session()
    if pubmed_batch_session is not None:
        stack.callback(pubmed_batch_session.close)
    scholar_archive_circuit_session = _resolve.new_scholar_archive_circuit_session()
    stack.callback(scholar_archive_circuit_session.close)
    pmc_idconv_batch_session = _resolve.new_pmc_idconv_batch_session()
    if pmc_idconv_batch_session is not None:
        stack.callback(pmc_idconv_batch_session.close)
    from core.resolve.providers import neurips as neurips_provider

    neurips_index_session = neurips_provider.new_index_session()
    stack.callback(neurips_index_session.close)
    doi_authority_session = _resolve.new_doi_authority_session()
    return BatchSessions(
        neurips_index_session=neurips_index_session,
        openalex_batch_session=openalex_batch_session,
        semantic_scholar_batch_session=semantic_scholar_batch_session,
        pubmed_batch_session=pubmed_batch_session,
        scholar_archive_circuit_session=scholar_archive_circuit_session,
        pmc_idconv_batch_session=pmc_idconv_batch_session,
        doi_authority_session=doi_authority_session,
        active=any((
            openalex_batch_session,
            semantic_scholar_batch_session,
            pubmed_batch_session,
            pmc_idconv_batch_session,
        )),
    )


def _prime_phase_batch_sessions(
    run: str,
    real_refs: list[dict],
    *,
    doi_authority_session=None,
    openalex_batch_session=None,
    semantic_scholar_batch_session=None,
    pubmed_batch_session=None,
    pmc_idconv_batch_session=None,
    prime_pmc_idconv=False,
) -> None:
    """Prime declared identifiers for this pass before worker resolution.

    Priming only fills provider-local transport caches.  It intentionally does
    not call Resolve or produce a logical provider attempt for any reference.
    """
    has_provider_batch = any((
        openalex_batch_session,
        semantic_scholar_batch_session,
        pubmed_batch_session,
        pmc_idconv_batch_session,
    ))
    has_declared_doi = any(str(ref.get("doi") or "").strip() for ref in real_refs)
    if not real_refs or (
        not has_provider_batch
        and (doi_authority_session is None or not has_declared_doi)
    ):
        return
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        fulltext_ids = {
            row.ref_id for row in repo.list_source_texts()
            if row.tier == "fulltext"
        }
        resolved_ids = {row.ref_id for row in repo.list_resolve_results()}
    finally:
        repo.close()
    refs = [
        ref for ref in real_refs
        if ref["id"] not in fulltext_ids or ref["id"] not in resolved_ids
    ]
    if not refs:
        return
    from core.resolve import transport_telemetry

    authority_scope = (
        _resolve.bind_doi_authority_session(doi_authority_session)
        if doi_authority_session is not None else contextlib.nullcontext()
    )
    with transport_telemetry.bind_run(run), authority_scope:
        deferred_doi_ref_ids = set()
        if doi_authority_session is not None:
            deferred_doi_ref_ids = (
                _resolve.prime_doi_authority_session(doi_authority_session, refs)
                or set()
            )
        doi_batch_refs = [
            ref for ref in refs
            if str(ref.get("id") or "") not in deferred_doi_ref_ids
        ]
        if openalex_batch_session is not None:
            _resolve.prime_openalex_batch_session(openalex_batch_session, doi_batch_refs)
        if semantic_scholar_batch_session is not None:
            _resolve.prime_semantic_scholar_batch_session(
                semantic_scholar_batch_session, doi_batch_refs,
            )
        if pubmed_batch_session is not None:
            _resolve.prime_pubmed_batch_session(pubmed_batch_session, refs)
        if prime_pmc_idconv and pmc_idconv_batch_session is not None:
            _resolve.prime_pmc_idconv_batch_session(pmc_idconv_batch_session, refs)


def _bind_batch_sessions(
    stack: contextlib.ExitStack,
    *,
    neurips_index_session=None,
    openalex_batch_session=None,
    semantic_scholar_batch_session=None,
    pubmed_batch_session=None,
    scholar_archive_circuit_session=None,
    pmc_idconv_batch_session=None,
    doi_authority_session=None,
) -> None:
    if neurips_index_session is not None:
        from core.resolve.providers import neurips

        stack.enter_context(neurips.bind_index_session(neurips_index_session))
    if doi_authority_session is not None:
        stack.enter_context(_resolve.bind_doi_authority_session(doi_authority_session))
    if openalex_batch_session is not None:
        stack.enter_context(_resolve.bind_openalex_batch_session(openalex_batch_session))
    if semantic_scholar_batch_session is not None:
        stack.enter_context(_resolve.bind_semantic_scholar_batch_session(semantic_scholar_batch_session))
    if pubmed_batch_session is not None:
        stack.enter_context(_resolve.bind_pubmed_batch_session(pubmed_batch_session))
    if scholar_archive_circuit_session is not None:
        stack.enter_context(_resolve.bind_scholar_archive_circuit_session(scholar_archive_circuit_session))
    if pmc_idconv_batch_session is not None:
        stack.enter_context(_resolve.bind_pmc_idconv_batch_session(pmc_idconv_batch_session))


def _validate_discovery_state(state: dict, *, ref_id: str | None = None) -> str:
    if type(state) is not dict:
        raise ValueError("invalid resolve discovery state")
    if set(state) == {"result", "attempts"}:
        if (
            type(state["result"]) is not dict
            or type(state["attempts"]) is not list
            or any(type(attempt) is not dict for attempt in state["attempts"])
        ):
            raise ValueError("invalid resolve discovery state")
        return "discovered"
    if set(state) == {"exception_result"}:
        result = state["exception_result"]
        if (
            type(result) is not dict
            or result.get("status") != "unresolved"
            or result.get("via") != "resolver_exception"
            or (ref_id is not None and result.get("ref_id") != ref_id)
        ):
            raise ValueError("invalid resolve discovery exception state")
        return "exception"
    raise ValueError("invalid resolve discovery state")


def _discovery_payload(state: dict) -> dict:
    _validate_discovery_state(state)
    return {"state": state}


def _load_discovery_snapshots(run: str) -> dict[str, dict]:
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        rows = repo.list_integrity_unit_completions(_DISCOVERY_UNIT_GROUP)
        final_ids = {row.ref_id for row in repo.list_resolve_results()}
    finally:
        repo.close()
    snapshots = {}
    for row in rows:
        ref_id, payload = row["unit_id"], row["payload"]
        if ref_id in final_ids:
            # Final resolve output is authoritative; an earlier phase snapshot
            # must never override it on a subsequent invocation.
            continue
        if type(payload) is not dict or set(payload) != {"state"}:
            raise RuntimeError("invalid persisted resolve discovery payload")
        _validate_discovery_state(payload["state"], ref_id=ref_id)
        snapshots[ref_id] = payload["state"]
    return snapshots


def _final_resolve_ids(run: str) -> set[str]:
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        return {row.ref_id for row in repo.list_resolve_results()}
    finally:
        repo.close()


def _persist_discovery_wave(st: dict, run: str, states: list[tuple[dict, dict]]) -> None:
    """Persist a completed discovery wave after every worker has finished.

    A checkpoint is deliberately not written from worker threads: completion
    rotates the run lease, and doing that while sibling transport activity is
    in flight would split its audit boundary.
    """
    if not states:
        return
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        for ref, state in states:
            try:
                repo.append_integrity_unit_completion(
                    _DISCOVERY_UNIT_GROUP, ref["id"], _discovery_payload(state),
                )
            except (TypeError, ValueError) as exc:
                # The state cannot be written down. A snapshot only spares a
                # resumed run this search; a second one is still a fault.
                _phase()._progress_result_refused(
                    ref, exc, "the search could not be checkpointed; a resumed run repeats it")
    finally:
        repo.close()
    checkpoint = st.get("_integrity_unit_checkpoint")
    if callable(checkpoint):
        checkpoint(_DISCOVERY_UNIT_GROUP, "wave")


def _discover_reference(
    run: str, ref: dict, *,
    neurips_index_session=None,
    openalex_batch_session=None, semantic_scholar_batch_session=None,
    pubmed_batch_session=None,
    scholar_archive_circuit_session=None,
    pmc_idconv_batch_session=None,
    doi_authority_session=None,
) -> dict:
    from core.resolve import transport_telemetry
    with _perf.span("resolve", "discovery"):
        try:
            with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                with contextlib.ExitStack() as stack:
                    _bind_batch_sessions(
                        stack,
                        neurips_index_session=neurips_index_session,
                        openalex_batch_session=openalex_batch_session,
                        semantic_scholar_batch_session=semantic_scholar_batch_session,
                        pubmed_batch_session=pubmed_batch_session,
                        scholar_archive_circuit_session=scholar_archive_circuit_session,
                        pmc_idconv_batch_session=pmc_idconv_batch_session,
                        doi_authority_session=doi_authority_session,
                    )
                    return _resolve._discover_resolution(ref)
        except _resolve._http.ProviderCooldownDeferred:
            raise
        except Exception as exc:
            # Preserve the old per-reference failure boundary.  One unexpected
            # resolver error must not abort discovery for the whole manuscript.
            return {"exception_result": _resolve_exception_result(ref, exc)}


def _resume_discovery_continuation(ref: dict, deferred, provider: str) -> dict:
    """Resume deferred discovery behind discovery's own failure boundary.

    A resumed continuation is the rest of _discover_reference: a resolver
    error (or a deferral with nothing to resume) fails this reference as
    discovery would, instead of aborting the whole phase.
    """
    try:
        return _resolve.resume_semantic_scholar_cooldown(deferred, provider)
    except _resolve._http.ProviderCooldownDeferred:
        raise
    except Exception as exc:
        return {"exception_result": _resolve_exception_result(ref, exc)}

def _finalize_reference_discovery(ref: dict, state: dict, doi_authority_session=None) -> dict:
    # These two keyed spans are additive.  Together they replace the single
    # public resolve span on the split batch path without pretending that the
    # barrier wait belongs to an individual reference.
    with _perf.span("resolve", "finalization"):
        if doi_authority_session is None:
            return _resolve._finalize_discovery(ref, state)
        with _resolve.bind_doi_authority_session(doi_authority_session):
            return _resolve._finalize_discovery(ref, state)


def _finalize_resumed_semantic_scholar(ref: dict, resumed: dict, doi_authority_session=None) -> dict:
    """Normalize a cooldown continuation to a final Resolve payload.

    Discovery continuations intentionally resume to the discovery boundary
    (``{result, attempts}``).  The phase persistence boundary accepts only a
    finalized resolution carrying both attempts and a trace.  Enrichment and
    serial continuations already return that final payload and pass through.
    """
    if type(resumed) is dict and set(resumed) == {"result", "attempts"}:
        _validate_discovery_state(resumed, ref_id=ref["id"])
        return _phase()._finalize_reference_discovery(ref, resumed, doi_authority_session)
    return resumed


def _finalize_exhausted_continuation(ref: dict, outcome, doi_authority_session=None) -> dict:
    """Finalize what closing a cooldown left, or hand back its next deferral.

    Closing one provider can start a further one (a fallback provider, or an
    enrichment provider still in cooldown).  That deferral goes back to the
    scheduler as ``{"_semantic_scholar_deferred": ...}``, the contract of
    ``_resolve_reference_pipeline``: it never reaches persistence as a result.
    """
    if isinstance(outcome, _resolve._http.ProviderCooldownDeferred):
        return {"_semantic_scholar_deferred": outcome}
    try:
        return _phase()._finalize_resumed_semantic_scholar(ref, outcome, doi_authority_session)
    except _resolve._http.ProviderCooldownDeferred as deferred:
        return {"_semantic_scholar_deferred": deferred}
