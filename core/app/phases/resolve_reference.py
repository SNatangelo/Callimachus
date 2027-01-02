#!/usr/bin/env python3
# core/app/phases/resolve_reference.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Per-reference resolve pipeline and bibliographic-integrity persistence."""

from __future__ import annotations

import contextlib
import logging
from importlib import import_module

from core.fetch import service as _fetch
from core.infra import perf as _perf
from core.app import pipeline as _pipeline
from core.resolve import answer_cache, service as _resolve, transport_telemetry
from core.app.runtime.resolve_failures import RESULT_REFUSED_ERRORS, _resolve_exception_result
from core.resolve.evidence.proceedings_venue import (
    crossref_neurips_internal_author_notice,
    terminal_neurips_author_notice,
)
from core.resolve.bibliographic_reconciliation import (
    apply_year_in_future_advisory,
    reconcile_bibliographic_metadata,
)
from core.resolve.dblp_venue_proof import (
    apply_dblp_venue_proof, dblp_corroborated_fields, dblp_settled_authors, main_toc_confirmed_authors,
)
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.reference_status import dblp_corroborated_status
from core.app.phases.resolve_discovery import _bind_batch_sessions, _validate_discovery_state
from core.app.phases.resolve_library import _library_resolution_evidence
from core.app.phases.resolve_recheck import second_search_adds_nothing


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


def _persist_resolve_with_bibliographic_integrity(
    run: str,
    ref: dict,
    resolution: dict,
    *,
    trace_state: str,
    freshly_resolved: bool = False,
    resolution_from_library: bool = False,
):
    """Assess this reference against this selected Resolve result and store it."""
    answers = answer_cache.cache_for(run)
    if answers is not None:
        # The notices are added after the verdict was checked for saved answers.
        answers.require_live_answers(ref["id"], forget_uses=False)
    payload, observation, published_edition = _assessed_for_storage(
        run, ref, resolution, freshly_resolved=freshly_resolved,
        resolution_from_library=resolution_from_library,
    )
    trace = _phase()._repo_sync_resolve_result(
        run, ref["id"], {**payload, **observation, **published_edition},
        trace_state=trace_state,
    )
    if answers is not None:
        answers.result_stored(ref["id"])
    if "venue_notice" in observation:
        # Fetch may attach a repair result for this same resolution. Carry
        # only the saved receipt; the capture bodies stay in the run database.
        resolution["venue_notice"] = observation["venue_notice"]
    if "published_edition_observation" in published_edition:
        # Carry only the bound DTO; proof bodies remain in typed run storage.
        resolution["published_edition_observation"] = published_edition["published_edition_observation"]
    return trace


def _assessed_for_storage(
    run: str, ref: dict, resolution: dict, *, freshly_resolved: bool, resolution_from_library: bool,
) -> tuple[dict, dict, dict]:
    """The result with its bibliographic assessment, and the notices found for it.

    Returns the payload, the venue and author observations and the published
    edition; stored together they are the reference's result.
    """
    payload = dict(resolution)
    run_year = _phase()._repo_run_year(run)
    assessment = resolution.get("bibliographic_integrity") if freshly_resolved else None
    if (
        isinstance(assessment, dict)
        and assessment.get("fields", {}).get("authors", {}).get("reason")
        == "authors_internal_omission_pmlr_companion"
    ):
        # The in-process resolver used this exact reference and validated the
        # full publisher receipt before projecting its reduced attempt.
        payload["bibliographic_integrity"] = apply_year_in_future_advisory(assessment, ref, run_year=run_year)
    else:
        payload["bibliographic_integrity"] = reconcile_bibliographic_metadata(
            ref, resolution, run_year=run_year,
        )
    if resolution_from_library:
        # Stored as a typed fact next to the resolution; its checked_at is the
        # original provider check time the Library carried.
        payload["library_reuse"] = True
        # The cached work can corroborate identity without reassessing the
        # bibliographic fields for which the original Resolve trace is absent.
        profile = _library_resolution_evidence(ref, resolution)
        if profile is not None:
            payload["evidence_profile"] = profile
    observation = {}
    if "venue_notice" not in payload and not str(resolution.get("via") or "").startswith("cross_reference:"):
        try:
            with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                observation = _phase().proceedings_venue_notice(ref, resolution, _resolve._get_bytes_with_final_url)
                if resolution_from_library and not observation:
                    observation = _phase().library_neurips_review(ref, payload, _resolve._get_bytes_with_final_url)
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            logging.getLogger(__name__).warning(
                "Proceedings advisory could not be evaluated (%s)", type(exc).__name__,
            )
    if not str(resolution.get("via") or "").startswith("cross_reference:"):
        try:
            with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                terminal = terminal_neurips_author_notice(
                    ref, {**payload, **observation}, _resolve._get_bytes_with_final_url,
                    library_reuse=resolution_from_library,
                )
                observation.update(terminal)
                observation.update(crossref_neurips_internal_author_notice(
                    ref, {**payload, **observation}, _resolve._get_bytes_with_final_url,
                ))
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            logging.getLogger(__name__).warning(
                "Author-list advisory could not be evaluated (%s)", type(exc).__name__,
            )
    published_edition = {}
    if ("published_edition_observation" not in payload
            and not str(resolution.get("via") or "").startswith("cross_reference:")):
        try:
            with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                published_edition = _phase().published_edition_notice(
                    ref, payload, _resolve._get_bytes_with_final_url,
                )
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            logging.getLogger(__name__).warning(
                "Published-edition advisory could not be evaluated (%s)", type(exc).__name__,
            )
    if not str(resolution.get("via") or "").startswith("cross_reference:"):
        try:
            with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                # Same inputs give the same result for fresh and Library-reused resolutions.
                carrier = observation if "bibliographic_integrity" in observation else payload
                before = carrier.get("bibliographic_integrity")
                proven = apply_dblp_venue_proof(ref, resolution, before)
                carrier["bibliographic_integrity"] = proven
                if proven is not before:
                    # Only a proof run now (warm SPARQL memo) can raise the tag;
                    # both dicts get it so fresh and resumed runs agree.
                    venue = proven["fields"]["venue"]
                    authors = main_toc_confirmed_authors(ref, venue)
                    proven = dblp_settled_authors(ref, venue, authors, proven)
                    carrier["bibliographic_integrity"] = proven
                    raised = dblp_corroborated_status(payload, proven, ref, authors)
                    if raised is not None:
                        for target in (payload, resolution):
                            target["reference_status_tag"], target["tag_reason"] = raised
                        carrier["bibliographic_integrity"] = dblp_corroborated_fields(
                            ref, venue, authors, proven,
                        )
        except Exception as exc:  # noqa: BLE001 - optional evidence must never abort the reference
            # Any failure leaves the integrity record as it was: the proof only
            # adds evidence, so a defect in it must degrade to abstention.
            logging.getLogger(__name__).warning(
                "DBLP venue proof could not be evaluated (%s)", type(exc).__name__, exc_info=True,
            )
    return payload, observation, published_edition


def _progress_result_refused(ref: dict, exc: Exception, consequence: str) -> None:
    label = ref.get("ref_number") or ref.get("id") or "unknown"
    _phase()._progress(
        f"reference {label}: {consequence} ({type(exc).__name__}: {exc})"
    )


def _persist_or_block(st: dict, run: str, ref: dict, resolution: dict, **options):
    """Store *resolution*, or leave this reference alone without a result.

    Returns ``(stored, trace)``. A result storage refuses becomes the exception
    result a failed resolver leaves, so the other references go on; a fault of
    the run itself refuses that result too and still stops the phase.
    """
    try:
        return True, _phase()._persist_resolve_with_bibliographic_integrity(
            run, ref, resolution, **options,
        )
    except RESULT_REFUSED_ERRORS as exc:
        blocked = _resolve_exception_result(ref, exc)
        if second_search_adds_nothing(st, run, ref, blocked):
            _progress_result_refused(
                ref, exc, "the second search could not be saved; the first result stays")
            return False, None
        _phase()._persist_resolve_with_bibliographic_integrity(
            run, ref, blocked, trace_state="trace_not_produced",
        )
        _progress_result_refused(
            ref, exc, "the result could not be saved; only this reference is left without one")
        return False, None


# Not found, warned about, or accused on more than one count. A confirmation and
# a proven fabrication (levels 1, 2 and 5) stand on the saved answers.
_LEVELS_ASKED_AGAIN = frozenset({0, 3, 4})


def _resolve_again_live(
    run: str, ref: dict, resolution: dict, circuit_session, *, freshly_resolved: bool,
) -> dict:
    """Ask the archives again when saved answers leave this reference in doubt.

    The new result replaces the old one whatever it says: an archive that does
    not answer now leaves the reference unconfirmed, as without saved answers.
    A result that rests on saved answers carries the date of the oldest one.
    """
    answers = answer_cache.cache_for(run)
    if answers is None or str(resolution.get("via") or "").startswith("cross_reference:"):
        return resolution
    if answers.needs_live_answers(ref["id"]):
        # The notices can turn a confirmation into a warning; they are asked live.
        answers.require_live_answers(ref["id"], forget_uses=False)
        # On a copy: a tag raised here would hide its own proof when it is stored.
        payload, observation, published_edition = _assessed_for_storage(
            run, ref, dict(resolution), freshly_resolved=freshly_resolved, resolution_from_library=False,
        )
        assessed = {**payload, **observation, **published_edition}
        if bibliographic_verdict(assessed, reference=ref)["level"] in _LEVELS_ASKED_AGAIN:
            answers.require_live_answers(ref["id"], forget_uses=True)
            # The batch sessions are left out: they may hold saved answers.
            with transport_telemetry.bind_run(run, ref_id=ref["id"]), contextlib.ExitStack() as stack:
                _bind_batch_sessions(stack, scholar_archive_circuit_session=circuit_session)
                return _resolve.resolve(ref)
    oldest = answers.oldest_answer_used(ref["id"])
    return resolution if oldest is None else {**resolution, "checked_at": oldest}


def _resolve_reference_pipeline(
    st: dict,
    run: str,
    ref: dict,
    fetch_context,
    *,
    neurips_index_session=None,
    openalex_batch_session=None,
    semantic_scholar_batch_session=None,
    pubmed_batch_session=None,
    scholar_archive_circuit_session=None,
    pmc_idconv_batch_session=None,
    doi_authority_session=None,
    resolution: dict | None = None,
    resolution_from_library: bool = False,
    freshly_resolved: bool = False,
    discovery_state: dict | None = None,
    semantic_scholar_deferred=None,
) -> dict:
    repo = _phase()._repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        existing_resolution = repo.get_resolve_result(ref["id"])
        if existing_resolution is not None:
            existing_sources = repo.list_source_texts(ref["id"])
            has_fulltext = any(s.tier == "fulltext" for s in existing_sources)
            if has_fulltext:
                return {}
            # Resolution exists but no fulltext stored — conditions may have
            # changed since the last run (OCR installed, new OA copies, resolver
            # may have been wrong, user may have provided sources, etc.).
            # Fall through to re-resolve.  Downstream gates
            # (_cache_tiers_for_resolution, _should_fetch, evidence_payload)
            # will naturally avoid wasted fetches when fulltext is genuinely
            # unavailable.
    finally:
        repo.close()
    processed = None
    persisted_resolution = None
    persisted_trace_sections = None
    discovery_kind = (
        _validate_discovery_state(discovery_state, ref_id=ref["id"])
        if discovery_state is not None else None
    )
    if discovery_kind == "exception":
        res = dict(discovery_state["exception_result"])
        if second_search_adds_nothing(st, run, ref, res):
            return {}
    else:
        try:
            if resolution is None:
                from core.resolve import transport_telemetry
                with transport_telemetry.bind_run(run, ref_id=ref["id"]):
                    # Thread-local binding keeps phase-scoped accelerators and
                    # circuits confined to this paper while workers run concurrently.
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
                        if semantic_scholar_deferred is not None:
                            resolution = _resolve.resume_semantic_scholar_cooldown(
                                semantic_scholar_deferred
                            )
                            if (
                                isinstance(resolution, dict)
                                and resolution.get("_provider_deferred_cancelled") is True
                            ):
                                return resolution
                            resolution = _phase()._finalize_resumed_semantic_scholar(
                                ref, resolution, doi_authority_session,
                            )
                        else:
                            resolution = (
                                _phase()._finalize_reference_discovery(
                                    ref, discovery_state, doi_authority_session,
                                )
                                if discovery_state is not None else _resolve.resolve(ref)
                            )
                        freshly_resolved = True
            if resolution and not resolution_from_library:
                resolution = _resolve_again_live(
                    run, ref, resolution, scholar_archive_circuit_session,
                    freshly_resolved=freshly_resolved,
                )
        except _resolve._http.ProviderCooldownDeferred as deferred:
            # No terminal result, trace, or checkpoint is emitted for an
            # admission that did not send HTTP. The phase scheduler owns this
            # paper-local continuation.
            return {"_semantic_scholar_deferred": deferred}
        except Exception as e:
            res = _resolve_exception_result(ref, e)
            if second_search_adds_nothing(st, run, ref, res):
                return {}
        else:
            if resolution and second_search_adds_nothing(st, run, ref, resolution):
                return {}
            # Resolve is a completed, independently valuable phase. Persist it
            # before entering the long/retryable fetch window so KeyboardInterrupt,
            # SystemExit, or process termination cannot erase completed work.
            if resolution:
                stored, persisted_trace_sections = _persist_or_block(
                    st, run, ref, resolution,
                    trace_state=("trace_not_produced" if resolution_from_library else "produced"),
                    freshly_resolved=freshly_resolved and not resolution_from_library,
                    resolution_from_library=resolution_from_library,
                )
                if not stored:
                    return {}
                persisted_resolution = resolution
                _phase()._record_library_resolution(
                    run, ref, resolution,
                    method=("library_resolution_cache" if resolution_from_library else "resolver"),
                )
            try:
                with _perf.span("fetch", "landing"):
                    processed = _pipeline.process_source(
                        ref,
                        run,
                        deps=_pipeline.ProcessSourceDeps(
                            resolve_ref=lambda _ref, _resolution=resolution: _resolution,
                            fetch_fulltext=_fetch.fetch_fulltext,
                            mailto=st.get("mailto"),
                            fetch_context=fetch_context,
                            allow_inline_fulltext=not (
                                st.get("no_fetch") or st.get("accuracy") == "abstract"
                            ),
                        ),
                    )
            except Exception as e:
                processed = _pipeline.ProcessSourceResult(
                    resolution=resolution,
                    fetched={
                        "status": "error",
                        "method": "auto",
                        "reason": f"{type(e).__name__}: {e}",
                    },
                    cached_source=None,
                )
            res = processed.resolution
    if not res:
        return {}
    if res != persisted_resolution:
        trace_state = (
            "trace_not_produced"
            if processed is None and res.get("via") == "resolver_exception"
            else "produced"
        )
        stored, trace_sections = _persist_or_block(
            st, run, ref,
            # Finalizing a reused resolution must not erase its reuse marker.
            {**res, "library_reuse": True} if resolution_from_library else res,
            trace_state=trace_state,
        )
        if not stored:
            return {}
        _phase()._record_library_resolution(run, ref, res, method="resolver_finalized")
    else:
        trace_sections = persisted_trace_sections
    if processed is not None and processed.fetched is not None:
        fetched = dict(processed.fetched)
        fetched["ref_id"] = ref["id"]
        fetched["ref_number"] = ref.get("ref_number")
        _phase()._record_fetch_attempts(run, ref["id"], fetched, res)
    with _perf.span("fetch", "repair"):
        res = _phase()._maybe_inline_resolve_repair(
            st,
            ref,
            res,
            fetch_context=fetch_context,
        )
    stored_abstract, abstract_origin, abstract_signal, abstract_score = _phase()._store_resolve_abstract_if_needed(run, ref, res)
    # Verification tasks are emitted by phase_verify. Keeping this phase free
    # of task creation means an interrupted resolve cannot expose verify work
    # before the state machine has actually entered VERIFY.
    return {}
