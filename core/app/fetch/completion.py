# core/app/fetch/completion.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fetch completion integrity and automatic-result persistence."""
from __future__ import annotations

from core.app.runtime.repository import _repo_open



def _integrity_completed_unit_rows(st: dict, group: str) -> list[dict]:
    """Return crash-resumable unit markers only under an integrity lease."""
    if not callable(st.get("_integrity_unit_checkpoint")):
        return []
    repo = _repo_open(st["run_dir"])
    if repo is None:
        raise RuntimeError("integrity unit progress repository is unavailable")
    try:
        return repo.list_integrity_unit_completions(group)
    finally:
        repo.close()


def _integrity_completed_units(st: dict, group: str) -> set[str]:
    return {
        row["unit_id"] for row in _integrity_completed_unit_rows(st, group)
    }


def _checkpoint_integrity_unit(
    st: dict, group: str, unit_id: str, *, payload: dict | None = None
) -> None:
    """Persist a completed Fetch unit, then rotate the signed checkpoint."""
    callback = st.get("_integrity_unit_checkpoint")
    if not callable(callback):
        return
    if not isinstance(unit_id, str) or not unit_id:
        raise RuntimeError("integrity unit identity is unavailable")
    repo = _repo_open(st["run_dir"])
    if repo is None:
        raise RuntimeError("integrity unit progress repository is unavailable")
    try:
        repo.append_integrity_unit_completion(
            group, unit_id, payload or {}
        )
    finally:
        repo.close()
    callback(group, unit_id)


def _validated_fetch_auto_completion_payloads(rows: list[dict]) -> tuple[dict[str, dict], dict[str, int]]:
    """Return latest automatic-Fetch conclusions and their append counts.

    A reference's first completion is its ref id.  Later completion cycles use
    ``<ref_id>#<ordinal>``.  Checking every row makes a corrupted ledger fail
    closed rather than silently selecting an arbitrary prior conclusion.
    """
    completed: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for row in rows:
        unit_id = row.get("unit_id")
        payload = row.get("payload")
        ref_id = payload.get("ref_id") if isinstance(payload, dict) else None
        if not isinstance(ref_id, str) or not ref_id:
            raise RuntimeError("fetch automatic completion identity is invalid")
        prior_count = counts.get(ref_id, 0)
        expected_unit_id = ref_id if prior_count == 0 else f"{ref_id}#{prior_count + 1}"
        if not isinstance(unit_id, str) or unit_id != expected_unit_id:
            raise RuntimeError("fetch automatic completion identity is invalid")
        counts[ref_id] = prior_count + 1
        completed[ref_id] = payload
    return completed, counts


def _fetch_auto_source_binding(source) -> dict:
    return {
        "source_text_id": source.source_text_id,
        "ref_id": source.ref_id,
        "stored_path": source.stored_path,
        "sha256": source.sha256,
        "char_count": source.char_count,
        "recorded_at": source.recorded_at,
        "origin": source.origin,
    }


def _stored_fetch_auto_payload_is_current(payload: dict, sources_by_ref: dict[str, list]) -> bool:
    """True only for a stored completion bound to its exact current source."""
    binding = payload.get("_fetch_auto_source")
    if binding is None:
        return False
    expected_keys = {
        "source_text_id", "ref_id", "stored_path", "sha256", "char_count",
        "recorded_at", "origin",
    }
    if not isinstance(binding, dict) or set(binding) != expected_keys:
        raise RuntimeError("fetch automatic completion source binding is invalid")
    ref_id = payload.get("ref_id")
    stored_as = payload.get("stored_as")
    if (
        not isinstance(ref_id, str) or not ref_id
        or not isinstance(stored_as, str) or not stored_as
        or binding.get("ref_id") != ref_id
        or binding.get("stored_path") != f"sources/{stored_as}"
    ):
        raise RuntimeError("fetch automatic completion source binding is invalid")
    if (
        not all(isinstance(binding[key], str) and binding[key] for key in expected_keys - {"char_count"})
        or not isinstance(binding["char_count"], int)
        or isinstance(binding["char_count"], bool)
        or binding["char_count"] < 0
    ):
        raise RuntimeError("fetch automatic completion source binding is invalid")
    return any(
        row.tier == "fulltext" and _fetch_auto_source_binding(row) == binding
        for row in sources_by_ref.get(binding["ref_id"], [])
    )


def _bind_stored_fetch_auto_payload(run_dir: str, payload: dict) -> None:
    if payload.get("status") not in {"stored", "already_stored"}:
        return
    ref_id = payload.get("ref_id")
    stored_as = payload.get("stored_as")
    if not isinstance(ref_id, str) or not ref_id or not isinstance(stored_as, str) or not stored_as:
        raise RuntimeError("stored fetch result cannot bind a registered fulltext")
    expected_path = f"sources/{stored_as}"
    repo = _repo_open(run_dir)
    if repo is None:
        raise RuntimeError("fetch automatic completion repository is unavailable")
    try:
        matches = [
            row for row in repo.list_source_texts(ref_id)
            if row.tier == "fulltext" and row.stored_path == expected_path
        ]
    finally:
        repo.close()
    if len(matches) != 1:
        raise RuntimeError("stored fetch result cannot bind a registered fulltext")
    payload["_fetch_auto_source"] = _fetch_auto_source_binding(matches[0])


def _fetch_auto_completion_payloads(st: dict) -> tuple[dict[str, dict], dict[str, int]]:
    """Load durable automatic-Fetch conclusions, independent of integrity signing."""
    repo = _repo_open(st["run_dir"])
    if repo is None:
        raise RuntimeError("fetch automatic completion repository is unavailable")
    try:
        rows = repo.list_integrity_unit_completions("fetch_auto")
        completed, counts = _validated_fetch_auto_completion_payloads(rows)
        stored_refs = {
            ref_id for ref_id, payload in completed.items()
            if payload.get("status") in {"stored", "already_stored"}
        }
        sources_by_ref: dict[str, list] = {}
        if stored_refs:
            for row in repo.list_source_texts():
                if row.ref_id in stored_refs:
                    sources_by_ref.setdefault(row.ref_id, []).append(row)
    finally:
        repo.close()
    for ref_id in stored_refs:
        if not _stored_fetch_auto_payload_is_current(completed[ref_id], sources_by_ref):
            del completed[ref_id]
    return completed, counts


# Conclusions that say nothing about the source: the network, a rate limit or
# a host cooldown stopped every request.  The next Fetch invocation (a resume)
# retries them and appends its own conclusion; the earlier one stays recorded.
# A conclusion with any substantive failure (a 404, a paywall, a mismatch) is
# an answer about the source and is never retried.
_TRANSIENT_FETCH_STATUSES = frozenset({"rate_limit_deferred"})
_TRANSIENT_FAILURE_CODES = frozenset({"transport_error", "rate_limit_response", "host_cooldown"})
# Automatic attempts per reference, counting the first: after this many
# appended conclusions the latest one stands, so resuming a run whose host is
# permanently unreachable does not repeat its retrieval forever.
FETCH_AUTO_ATTEMPT_LIMIT = 3


def _fetch_auto_conclusion_is_transient(payload: dict) -> bool:
    status = payload.get("status")
    if status in {"stored", "already_stored"}:
        return False
    if status in _TRANSIENT_FETCH_STATUSES:
        return True
    failures = list(payload.get("failures") or ())
    return bool(failures) and all(
        isinstance(failure, dict) and failure.get("reason_code") in _TRANSIENT_FAILURE_CODES
        for failure in failures
    )


def _fetch_auto_conclusion_is_retryable(payload: dict, conclusion_count: int) -> bool:
    """A resumed Fetch re-runs a reference only for a transient conclusion under the cap."""
    return (
        conclusion_count < FETCH_AUTO_ATTEMPT_LIMIT
        and _fetch_auto_conclusion_is_transient(payload)
    )


def _append_fetch_auto_completion(
    st: dict, ref_id: str, payload: dict, prior_count: int
) -> None:
    """Append an audited automatic-Fetch conclusion, then rotate integrity state."""
    if (
        not isinstance(ref_id, str) or not ref_id
        or payload.get("ref_id") != ref_id
        or not isinstance(prior_count, int) or isinstance(prior_count, bool)
        or prior_count < 0
    ):
        raise RuntimeError("fetch automatic completion identity is invalid")
    unit_id = ref_id if prior_count == 0 else f"{ref_id}#{prior_count + 1}"
    repo = _repo_open(st["run_dir"])
    if repo is None:
        raise RuntimeError("fetch automatic completion repository is unavailable")
    try:
        repo.append_integrity_unit_completion("fetch_auto", unit_id, payload)
        callback = st.get("_integrity_unit_checkpoint")
        if callable(callback):
            callback("fetch_auto", unit_id)
    finally:
        repo.close()
