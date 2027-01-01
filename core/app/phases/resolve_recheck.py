# core/app/phases/resolve_recheck.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""One more search, at the end of Resolve, for citations an archive never answered.

A burst of requests can make an archive refuse the following ones for minutes.
The citations that fell in that window are left unconfirmed although nobody
looked them up.  Once every reference is done and the refusal has expired, they
are resolved again: once, through the pass that already retries transient
failures, so a frozen Fetch plan or a stored full text still protects its result.
"""
from __future__ import annotations

import time
from importlib import import_module

from core.app.phases.resolve_resume import is_transient_resolve_failure, recheckable_references
from core.app.runtime.repository import _load_resolve_map, _repo_open
from core.app.runtime.sources import _resolve_abstract_origin
from core.infra import perf as _perf
from core.resolve import sources as _sources
from core.resolve.blocked_lookups import blocked_hosts

RECHECK_REFS = "_resolve_recheck_refs"
_RECHECK_OPTIONAL = "_resolve_recheck_optional"
_CONFIRMED_TAGS = frozenset({"verified", "weakly_verified", "confirmed_by_user_source"})
_MAX_WAIT_SECONDS = 300.0
# Searched first: if the archives still answer none of them, the rest is left alone.
_PROBE_SIZE = 5


def _phase():
    """The public phase module: tests and callers patch names there."""
    return import_module("core.app.phases.resolve")


def is_unanswered(result: object, *, optional: bool = False) -> bool:
    """Whether an archive that gave no answer left this citation unconfirmed."""
    return (
        isinstance(result, dict)
        and result.get("reference_status_tag") not in _CONFIRMED_TAGS
        and result.get("library_reuse") is not True
        and bool(blocked_hosts(result.get("attempts"), optional=optional))
    )


def unanswered_references(run: str, *, optional: bool = False) -> dict[str, dict]:
    """``{ref id: reference}`` a further search may still settle.

    ``optional`` also counts OpenAlex, which the automatic second search leaves out.
    """
    stored = _load_resolve_map(run)
    blocked = {ref_id for ref_id, result in stored.items() if is_unanswered(result, optional=optional)}
    if not blocked:
        return {}
    references = {ref["id"]: ref for ref in _phase()._load_parse_payload(run).get("references", [])}
    return {
        ref_id: references[ref_id]
        for ref_id in recheckable_references(run, stored, list(references.values()), blocked)
        if not _phase()._ref_has_source_tier(run, ref_id, "fulltext")
    }


def second_search_adds_nothing(st: dict, run: str, ref: dict, result: dict) -> bool:
    """Whether a recheck must leave the stored first result in place.

    The second search replaces it when it confirms the work or when fewer
    archives are left without an answer; losing an answer the first search had
    is not progress.
    """
    if ref["id"] not in st.get(RECHECK_REFS, ()):
        return False
    if is_transient_resolve_failure(result):
        return True
    if result.get("reference_status_tag") in _CONFIRMED_TAGS:
        return False
    first = _load_resolve_map(run)[ref["id"]]
    optional = st.get(_RECHECK_OPTIONAL) is True
    return not (
        blocked_hosts(result.get("attempts"), optional=optional)
        < blocked_hosts(first.get("attempts"), optional=optional)
    )


def _wait_for_archives(hosts: set[str], count: int) -> None:
    limiter = _phase()._resolve._http._shared_host_limiter()
    until = max((limiter.cooldown_until(host) for host in hosts), default=0.0)
    wait = min(until - time.monotonic(), _MAX_WAIT_SECONDS)
    _phase()._progress(
        f"searching again for {count} reference(s) an archive did not answer"
        + (f", in {wait:.0f}s" if wait > 0 else "")
    )
    if wait > 0:
        with _perf.span("resolve_wait", "blocked_archives"):
            time.sleep(wait)


def _record_restart(run: str, refs: list[str]) -> None:
    """The new results replace stored ones: say so before any archive is asked."""
    repo = _repo_open(run)
    if repo is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    try:
        repo.append_phase_event("resolve", "resume", payload={
            "restart_reason": "an archive did not answer; searching again: " + ", ".join(refs),
        })
    finally:
        repo.close()


def _replace_superseded_abstract(run: str, ref: dict, before: dict, after: dict) -> None:
    """Drop the abstract of the record the first search had matched, if it changed."""
    def matched(result):
        return result.get("resolved_identifier"), result.get("matched_title")

    if not before.get("abstract") or matched(before) == matched(after):
        return
    _sources.delete_text(
        run, ref["id"], tier="abstract", origin=_resolve_abstract_origin(before),
    )
    _phase()._store_resolve_abstract_if_needed(run, ref, after)


def recheck_blocked_references(st: dict, resolve_pass, *, optional: bool = False) -> None:
    """Resolve again, once, the unconfirmed references an archive did not answer.

    ``resolve_pass(st)`` runs one Resolve pass over the references named in
    ``st[RECHECK_REFS]``.  ``optional`` is for a retry the user asked for: it takes
    the references that wait for OpenAlex alone, so that its refusal never stops
    the search in the other archives.
    """
    run = st["run_dir"]
    before = _load_resolve_map(run)
    blocked = unanswered_references(run, optional=optional)
    if optional:
        blocked = {ref_id: ref for ref_id, ref in blocked.items() if not is_unanswered(before[ref_id])}
    if not blocked:
        return

    def silent(result):
        return blocked_hosts(result.get("attempts"), optional=optional)

    _wait_for_archives(set().union(*(silent(before[ref_id]) for ref_id in blocked)), len(blocked))
    ordered = sorted(blocked)
    # Fetch replays bytes from the pass that covered every reference.
    fetch_context = st.get("_fetch_run_context")
    for batch in (ordered[:_PROBE_SIZE], ordered[_PROBE_SIZE:]):
        if not batch:
            break
        _record_restart(run, batch)
        st[RECHECK_REFS] = frozenset(batch)
        st[_RECHECK_OPTIONAL] = optional
        try:
            resolve_pass(st)
        finally:
            st.pop(RECHECK_REFS, None)
            st.pop(_RECHECK_OPTIONAL, None)
            if fetch_context is not None:
                st["_fetch_run_context"] = fetch_context
        after = _load_resolve_map(run)
        for ref_id in batch:
            _replace_superseded_abstract(run, blocked[ref_id], before[ref_id], after[ref_id])
        if all(silent(after[ref_id]) for ref_id in batch):
            break
