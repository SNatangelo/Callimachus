# core/app/phases/resolve_resume.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Which stored Resolve results a later Resolve invocation may touch.

A reference's Resolve result is stored before its inline fetch and repair, so
an interruption must never erase it (05-tasks-and-recovery: completed work is
not erased).  A later invocation therefore leaves every finished result alone
and only:

* resolves again a reference whose stored result is a transient resolver
  failure (the provider was unreachable, no answer about the work was
  obtained), together with the back-references that inherited that failure --
  but only while no Fetch candidate plan has been frozen for it or for one of
  those back-references: a frozen plan is bound to the resolution it was built
  from, so such a reference is resolved again only by a ``--fresh-start``
  child.  A frozen-fetch fork child never resolves again: its Resolve records
  are its parent's by construction;
* resolves again, under the same limits, the references that the end of the
  phase names because an archive did not answer (:mod:`resolve_recheck`);
* runs the inline repair still owed by a stored weak result that the
  interruption cut off before its repair step.  The pass a resumed Fetch runs
  (``retry_only``) does no repair: it only retries transient failures.
"""
from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module

from core.app.runtime.repository import _load_resolve_map, _repo_open

TRANSIENT_RESOLVE_VIA = "resolver_exception"
_REPAIR_TRACE_VIAS = frozenset({"repair_failed", "repair_exception"})


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


@dataclass(frozen=True)
class ResolveResumePlan:
    finished: frozenset[str]
    retry: frozenset[str]
    repair: frozenset[str]


@dataclass(frozen=True)
class TransientResolveFailures:
    """Transient failures a Resolve pass may (``retry``) and may not resolve again."""

    retry: frozenset[str]
    frozen: frozenset[str]


def is_transient_resolve_failure(result) -> bool:
    """True for a stored result the provider never answered.

    Classified by the first attempt too: a failure whose inline repair also
    raised is stored with ``via == "repair_exception"`` but is still a
    transient resolver failure.
    """
    if not isinstance(result, dict):
        return False
    if result.get("via") == TRANSIENT_RESOLVE_VIA:
        return True
    attempts = result.get("attempts") or ()
    first = attempts[0] if attempts else None
    return (
        result.get("status") == "unresolved"
        and isinstance(first, dict)
        and first.get("via") == TRANSIENT_RESOLVE_VIA
    )


def _repair_owed(st: dict, run: str, ref_id: str, result: dict) -> bool:
    if st.get("no_fetch") or st.get("accuracy") == "abstract":
        return False
    if _phase()._resolve_repair_trigger(result) is None:
        return False
    if any(
        isinstance(attempt, dict) and attempt.get("via") in _REPAIR_TRACE_VIAS
        for attempt in result.get("attempts") or ()
    ):
        return False
    return not _phase()._ref_has_source_tier(run, ref_id, "fulltext")


def _fetch_plan_state(run: str) -> tuple[set[str], bool]:
    """References with a frozen Fetch plan, and whether this is a frozen fork child."""
    repo = _repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        planned = {row[0] for row in repo._conn.execute("SELECT ref_id FROM fetch_candidate_plans")}
        return planned, repo.get_run_setting("frozen_fetch_provenance") is not None
    finally:
        repo.close()


def _split_transient_failures(
    stored: dict[str, dict], xmap: dict, planned: set[str], frozen_run: bool,
    failed: set[str] | None = None,
) -> TransientResolveFailures:
    if failed is None:
        failed = {ref_id for ref_id, result in stored.items() if is_transient_resolve_failure(result)}
    if frozen_run:
        return TransientResolveFailures(retry=frozenset(), frozen=frozenset(failed))
    dependents = {
        ref_id: antecedent_id for ref_id, (antecedent_id, _pinpoint) in xmap.items()
        if ref_id in stored and antecedent_id in failed
    }
    frozen = {ref_id for ref_id in failed if ref_id in planned}
    # A back-reference re-inherits its antecedent's new resolution.  When its
    # own plan is frozen it cannot, so the antecedent keeps its failure too.
    frozen |= {antecedent_id for ref_id, antecedent_id in dependents.items() if ref_id in planned}
    # An inherited back-reference stores its antecedent's attempts, so it
    # looks transient itself: it follows its antecedent, never on its own.
    blocked = {ref_id for ref_id, antecedent_id in dependents.items() if antecedent_id in frozen}
    retry = (failed - frozen - blocked) | (set(dependents) - blocked)
    # A blocked back-reference also needs --fresh-start: it is reported too.
    return TransientResolveFailures(retry=frozenset(retry), frozen=frozenset(frozen | blocked))


def resolve_resume_plan(
    st: dict, run: str, stored: dict[str, dict], xmap: dict, *, retry_only: bool = False,
) -> ResolveResumePlan:
    """Classify the references that already have a stored Resolve result."""
    planned, frozen_run = _fetch_plan_state(run) if stored else (set(), False)
    # The end-of-phase recheck names its references: nothing else is touched.
    recheck = st.get("_resolve_recheck_refs")
    failed = None if recheck is None else set(recheck)
    retry = set(_split_transient_failures(stored, xmap, planned, frozen_run, failed).retry)
    repair = set() if retry_only or recheck is not None else {
        ref_id for ref_id, result in stored.items()
        if ref_id not in retry and ref_id not in xmap and isinstance(result, dict)
        and _repair_owed(st, run, ref_id, result)
    }
    return ResolveResumePlan(
        finished=frozenset(set(stored) - retry - repair),
        retry=frozenset(retry),
        repair=frozenset(repair),
    )


def run_owed_repair(st: dict, run: str, ref: dict, result: dict, fetch_context) -> None:
    """Finish a reference whose stored result was cut off before its repair."""
    repaired = _phase()._maybe_inline_resolve_repair(
        st, ref, result, fetch_context=fetch_context,
    )
    _phase()._store_resolve_abstract_if_needed(run, ref, repaired)


def transient_resolve_failures(run: str) -> TransientResolveFailures:
    """Transient Resolve failures a resumed Fetch may and may not retry.

    ``retry`` holds what a Resolve pass will resolve again (back-references
    included); ``frozen`` holds failures only a ``--fresh-start`` child can
    resolve again.  Both use the same rule as :func:`resolve_resume_plan`.
    """
    stored = _load_resolve_map(run)
    if not any(is_transient_resolve_failure(result) for result in stored.values()):
        return TransientResolveFailures(retry=frozenset(), frozen=frozenset())
    refs = _phase()._load_parse_payload(run).get("references", [])
    planned, frozen_run = _fetch_plan_state(run)
    return _split_transient_failures(
        stored, _phase().cross_reference_map(refs), planned, frozen_run,
    )


def progress_references_without_result(st: dict) -> None:
    """Say at the end of Resolve how many references an error left without a result."""
    run = st["run_dir"]
    stored = _load_resolve_map(run)
    failed = {ref_id for ref_id, result in stored.items() if is_transient_resolve_failure(result)}
    if not failed:
        return
    labels = [
        str(ref.get("ref_number") or ref["id"])
        for ref in _phase()._load_parse_payload(run).get("references", []) if ref["id"] in failed
    ]
    _phase()._progress(
        f"WARNING: {len(failed)} of {len(stored)} reference(s) left without a result by an "
        f"error, not by the citation; run Resolve again: {', '.join(labels)}"
    )


def recheckable_references(
    run: str, stored: dict[str, dict], refs: list[dict], blocked: set[str],
) -> set[str]:
    """The ``blocked`` references a second search may still replace.

    A back-reference follows its antecedent; a frozen Fetch plan keeps its result.
    """
    xmap = _phase().cross_reference_map(refs)
    own = {ref["id"] for ref in refs if ref["id"] in blocked and ref["id"] not in xmap}
    planned, frozen_run = _fetch_plan_state(run)
    return own & _split_transient_failures(stored, xmap, planned, frozen_run, own).retry
