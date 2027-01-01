# core/app/fetch/replay.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fetch answer completion checks and frozen-candidate replay."""
from __future__ import annotations

from core.app.runtime.fetch_audit import _record_fetch_attempts
from core.app.runtime.repository import _repo_open
from core.app.runtime.settings import _progress
from core.app.runtime.sources import _fetch_evidence_payload
from core.app.runtime.tasks import _pending_tasks
from core.fetch import service as _fetch
from core.app.fetch import answers as _fetch_answers
from core.app.fetch import completion as _fetch_completion



def _fetch_task_answer_is_terminal(task: dict) -> bool:
    """True when a fetch task has an explicit terminal answer.

    A task counts as complete only when it either supplied source text
    (`file_path`/`text`/browser-challenge items/`proceed=true` for OCR) or it
    explicitly recorded that nothing was found (`found=false` / `proceed=false`).
    Missing answers must keep the run in the fetch phase.
    """
    answer = (task or {}).get("answer") or {}
    kind = (task or {}).get("kind")
    if kind == "browser_challenge":
        return _fetch_answers._browser_challenge_answer_is_valid(task)
    if kind == "ocr":
        return "proceed" in answer or answer.get("found") is False
    if answer.get("found") is False:
        return True
    return bool(answer.get("file_path") or answer.get("text"))


def _fetch_resume_pending_tasks(
    run_dir: str, *, not_waivable: frozenset[str] | set[str] = frozenset(),
) -> list[tuple[str, dict]]:
    """Fetch tasks that still require an explicit answer before fetch can finish.

    ``not_waivable`` names references whose stored full text does not satisfy
    the accuracy grade (a preprint where the version of record is required):
    an automatic store of that text cannot discharge their task.
    """
    pending = [
        (handle, task)
        for handle, task in _pending_tasks(run_dir, "fetch")
        if task.get("kind") in {"fetch", "browser_challenge", "ocr"}
        and not _fetch_task_answer_is_terminal(task)
    ]
    repo = _repo_open(run_dir)
    if repo is None:
        return pending
    try:
        auto_completed, _completion_counts = _fetch_completion._validated_fetch_auto_completion_payloads(
            repo.list_integrity_unit_completions("fetch_auto")
        )
        sources_by_ref: dict[str, list] = {}
        for _handle, task in pending:
            ref_id = task.get("ref_id")
            if isinstance(ref_id, str) and ref_id and ref_id not in sources_by_ref:
                sources_by_ref[ref_id] = repo.list_source_texts(ref_id)
        waived_ref_ids: set[str] = set()
        for _handle, task in pending:
            # Only an untouched ordinary fetch task can be discharged by the
            # provenance-bound retry.  Malformed/non-terminal answers remain
            # blocking and browser/OCR tasks keep their prior semantics.
            ref_id = task.get("ref_id")
            if (
                task.get("kind") != "fetch"
                or task.get("answer") is not None
                or not isinstance(ref_id, str)
                or not ref_id
                or ref_id in not_waivable
            ):
                continue
            auto_result = auto_completed.get(ref_id) or {}
            if (
                auto_result.get("status") in {"stored", "already_stored"}
                and _fetch_completion._stored_fetch_auto_payload_is_current(auto_result, sources_by_ref)
            ):
                waived_ref_ids.add(ref_id)
                continue
            summaries = repo.list_frozen_fetch_candidate_lifecycle_summaries(ref_id)
            attempt_outcomes = {
                row["fetch_attempt_id"]: row["outcome"]
                for row in repo.list_fetch_attempts(ref_id)
            }
            has_ambiguous_or_invalidated_retry = any(
                summary["lifecycle"] == "retry_claimed"
                or (
                    summary["lifecycle"] == "retry_invalidated"
                    and summary["reason_code"] != "fulltext_present"
                )
                for summary in summaries
            )
            has_audited_fulltext_resolution = any(
                (
                    summary["lifecycle"] == "retry_completed"
                    and attempt_outcomes.get(summary["fetch_attempt_id"]) == "stored"
                )
                or (
                    summary["lifecycle"] == "retry_invalidated"
                    and summary["reason_code"] == "fulltext_present"
                )
                for summary in summaries
            )
            if (
                not has_ambiguous_or_invalidated_retry
                and has_audited_fulltext_resolution
            ):
                waived_ref_ids.add(ref_id)
        return [
            (handle, task)
            for handle, task in pending
            if not (
                task.get("kind") == "fetch"
                and task.get("answer") is None
                and task.get("ref_id") in waived_ref_ids
            )
        ]
    finally:
        repo.close()


def _frozen_replay_attempt_without_request(repo, ref_id, attempt_id):
    """Return the persisted no-I/O trace facts for one replay attempt, if any."""
    for attempt in repo.list_fetch_attempts(ref_id):
        if attempt.get("fetch_attempt_id") != attempt_id:
            continue
        trace = attempt.get("trace") or {}
        if trace.get("request") != "none":
            return None
        reason = trace.get("reason")
        return {
            "outcome": trace.get("outcome"),
            "reason_code": trace.get("reason_code") or "request_not_issued",
            "reason_detail": (
                reason
                if isinstance(reason, str) and reason
                else "frozen candidate replay did not issue a request"
            ),
        }
    raise RuntimeError("claimed frozen candidate persisted attempt is unavailable")


def _resume_one_frozen_fetch_candidate(st, refs, resolve_map):
    """Claim and replay one globally eligible deadline candidate, fail closed."""
    repo = _repo_open(st["run_dir"])
    if repo is None:
        return None
    candidate_id = None
    try:
        eligible = repo.list_eligible_frozen_fetch_candidates()
        if not eligible:
            return None
        candidate_id = eligible[0]
        record = repo.get_frozen_fetch_candidate_record(candidate_id)
        ref_id = record["ref_id"]
        ref, resolved = refs.get(ref_id), resolve_map.get(ref_id)
        if not ref or not resolved:
            repo.record_frozen_fetch_candidate_event(
                candidate_id,
                "retry_invalidated",
                reason_code="missing_context",
                reason_detail="reference or resolution unavailable",
            )
            return None
        evidence = _fetch_evidence_payload(resolved)
        context = _fetch._frozen_fetch_context(ref, resolved, evidence)
        from core.infra.db.fetch_candidates import fingerprints

        context_fp, plan_fp = fingerprints(ref_id, context)
        if (
            context_fp != record["context_fingerprint"]
            or plan_fp != record["plan_fingerprint"]
        ):
            repo.record_frozen_fetch_candidate_event(
                candidate_id,
                "retry_invalidated",
                reason_code="context_mismatch",
                reason_detail="frozen fetch context no longer matches",
            )
            return None
        if any(row.tier == "fulltext" for row in repo.list_source_texts(ref_id)):
            repo.record_frozen_fetch_candidate_event(
                candidate_id,
                "retry_invalidated",
                reason_code="fulltext_present",
                reason_detail="full text already materialized",
            )
            return None
        if not repo.claim_frozen_fetch_candidate(candidate_id):
            return None
    except Exception:
        if candidate_id is not None:
            try:
                repo.record_frozen_fetch_candidate_event(
                    candidate_id,
                    "retry_invalidated",
                    reason_code="record_invalid",
                    reason_detail="frozen record could not be validated",
                )
            except Exception:
                pass
        return None
    finally:
        repo.close()
    try:
        # A claim is retried only when its persisted trace proves host cooldown
        # prevented the request from being issued.
        fetched = _fetch._fetch_frozen_candidate(
            ref,
            st["run_dir"],
            resolved,
            record["candidate"],
            candidate_id,
            mailto=st.get("mailto"),
            fetch_context=_fetch.new_fetch_run_context(),
            evidence_payload=evidence,
        )
        mapping = _record_fetch_attempts(st["run_dir"], ref_id, fetched, resolved)
        attempt_id = mapping.get(candidate_id)
        if attempt_id is None:
            raise RuntimeError("claimed frozen candidate produced no persisted attempt")
        repo = _repo_open(st["run_dir"])
        if repo is None:
            raise RuntimeError("frozen completion repository unavailable")
        try:
            deferred = _frozen_replay_attempt_without_request(
                repo, ref_id, attempt_id
            )
            if deferred is not None:
                if (
                    fetched.get("status") == "rate_limit_deferred"
                    and deferred["outcome"] == "rate_limit_deferred"
                    and deferred["reason_code"] == "host_cooldown"
                ):
                    repo.record_frozen_fetch_candidate_event(
                        candidate_id,
                        "retry_deferred",
                        fetch_attempt_id=attempt_id,
                        reason_code="host_cooldown",
                        reason_detail=deferred["reason_detail"],
                    )
                    _progress(
                        "frozen fetch candidate "
                        f"[{ref.get('ref_number')}] deferred before issuing a request"
                    )
                    return {
                        "status": "rate_limit_deferred",
                        "candidate_id": candidate_id,
                        "ref_id": ref_id,
                        "fetched": fetched,
                    }
                repo.record_frozen_fetch_candidate_event(
                    candidate_id,
                    "retry_invalidated",
                    fetch_attempt_id=attempt_id,
                    reason_code="replay_request_not_issued",
                    reason_detail=deferred["reason_detail"],
                )
                return {
                    "status": "invalidated",
                    "candidate_id": candidate_id,
                    "ref_id": ref_id,
                    "fetched": fetched,
                }
            repo.record_frozen_fetch_candidate_event(
                candidate_id,
                "retry_completed",
                fetch_attempt_id=attempt_id,
            )
        finally:
            repo.close()
        _progress(f"resumed frozen fetch candidate for reference [{ref.get('ref_number')}]")
        return {
            "status": "completed",
            "candidate_id": candidate_id,
            "ref_id": ref_id,
            "fetched": fetched,
        }
    except Exception as exc:
        _progress(
            f"frozen fetch candidate [{ref.get('ref_number')}] remains claimed: "
            f"{type(exc).__name__}"
        )
        return {
            "status": "ambiguous_claim",
            "candidate_id": candidate_id,
            "ref_id": ref_id,
            "error": type(exc).__name__,
        }
