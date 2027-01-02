#!/usr/bin/env python3
# core/infra/db/run/audit_ledger_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository frozen Fetch candidates, artifact integrity, raw HTTP and performance ledgers (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

from typing import Any

from core.infra.db.fetch_candidates import add_event as _add_frozen_fetch_candidate_event, admit_batch as _admit_frozen_fetch_candidate_batch, claim as _claim_frozen_fetch_candidate, eligible as _eligible_frozen_fetch_candidates, freeze_stage as _freeze_fetch_candidate_stage, lifecycle_summaries as _frozen_fetch_candidate_lifecycle_summaries, read_record as _read_frozen_fetch_candidate_record
from core.infra.db.http_trace_storage import insert_http_attempt, read_http_attempts
from core.infra.db.integrity_storage import append_checkpoint as _append_artifact_checkpoint, append_override as _append_artifact_override, append_recovery as _append_artifact_recovery, append_violation as _append_artifact_violation, integrity_summary as _artifact_integrity_summary, list_checkpoints as _list_artifact_checkpoints, list_recoveries as _list_artifact_recoveries
from core.infra.db.performance_storage import read_performance_spans
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def freeze_fetch_candidate_stage(
    repo, ref_id: str, stage: str, context: JsonDict, candidates: list[JsonDict]
) -> list[int]:
    """Persist one immutable finalized Fetch stage in one transaction."""
    with repo._write_transaction():
        return _freeze_fetch_candidate_stage(repo._conn, ref_id, stage, context, candidates)


def record_frozen_fetch_candidate_event(
    repo, candidate_id: int, event_type: str, *, fetch_attempt_id: int | None = None,
    reason_code: str | None = None, reason_detail: str | None = None,
) -> bool:
    with repo._write_transaction():
        return _add_frozen_fetch_candidate_event(
            repo._conn, candidate_id, event_type, fetch_attempt_id=fetch_attempt_id,
            reason_code=reason_code, reason_detail=reason_detail,
        )


def list_eligible_frozen_fetch_candidates(repo) -> list[int]:
    return _eligible_frozen_fetch_candidates(repo._conn)


def admit_frozen_fetch_candidate_batch(repo, candidate_ids: list[int]) -> bool:
    with repo._write_transaction():
        return _admit_frozen_fetch_candidate_batch(repo._conn, candidate_ids)


def claim_frozen_fetch_candidate(repo, candidate_id: int) -> bool:
    """Atomically claim an eligible candidate for one replay attempt."""
    with repo._write_transaction():
        return _claim_frozen_fetch_candidate(repo._conn, candidate_id)


def get_frozen_fetch_candidate_record(repo, candidate_id: int) -> JsonDict:
    return _read_frozen_fetch_candidate_record(repo._conn, candidate_id)


def list_frozen_fetch_candidate_lifecycle_summaries(
    repo, ref_id: str
) -> list[JsonDict]:
    """Return validated frozen retry lifecycle facts for one reference."""
    return _frozen_fetch_candidate_lifecycle_summaries(repo._conn, ref_id)


def append_artifact_checkpoint(
    repo, record: JsonDict, files: list[JsonDict]
) -> None:
    with repo._write_transaction():
        _append_artifact_checkpoint(repo._conn, record, files)


def append_artifact_integrity_violation(
    repo, record: JsonDict, differences: list[JsonDict]
) -> None:
    with repo._write_transaction():
        _append_artifact_violation(repo._conn, record, differences)


def append_artifact_integrity_override(repo, record: JsonDict) -> None:
    with repo._write_transaction():
        _append_artifact_override(repo._conn, record)


def append_artifact_crash_recovery(
    repo, record: JsonDict, entries: list[JsonDict]
) -> None:
    with repo._write_transaction():
        _append_artifact_recovery(repo._conn, record, entries)


def list_artifact_crash_recoveries(repo) -> list[JsonDict]:
    return _list_artifact_recoveries(repo._conn)


def append_artifact_integrity_override_bundle(
    repo,
    *,
    violation: JsonDict,
    differences: list[JsonDict],
    checkpoint: JsonDict,
    files: list[JsonDict],
    override: JsonDict,
) -> None:
    """Atomically mirror a trusted violation, debug baseline, and override."""
    with repo._write_transaction():
        _append_artifact_violation(repo._conn, violation, differences)
        _append_artifact_checkpoint(repo._conn, checkpoint, files)
        _append_artifact_override(repo._conn, override)


def list_artifact_checkpoints(repo) -> list[JsonDict]:
    return _list_artifact_checkpoints(repo._conn)


def artifact_integrity_summary(repo, *, settled_ids: list[str] | None = None) -> JsonDict:
    return _artifact_integrity_summary(repo._conn, settled_ids=settled_ids)


def append_http_attempt(repo, payload: JsonDict) -> None:
    """Append one closed raw-transport observation."""
    with repo._write_transaction():
        insert_http_attempt(repo._conn, payload, created_at=_now())


def list_http_attempts(repo) -> list[JsonDict]:
    return read_http_attempts(repo._conn)


def list_performance_spans(repo) -> list[JsonDict]:
    return read_performance_spans(repo._conn)
