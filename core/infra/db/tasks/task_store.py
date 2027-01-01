#!/usr/bin/env python3
# core/infra/db/tasks/task_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository tasks and task answers (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any
from core.infra.db.task_storage import (
    normalize_task_answer,
    normalize_task_payload,
    replace_task_answer,
    replace_task_payload,
)
from core.infra.db.task_answer_provenance_storage import (
    read_provenance as _read_task_answer_provenance,
)
from core.infra.db.models import TaskAnswerRecord, TaskRecord
from core.infra.db.projections import _task_answer_record, _task_record, _task_view
from core.infra.db.value_contracts import _clean_text, _validate_identifier
from core.infra.db.repository_helpers import _now, _validated_ref_ids

JsonDict = dict[str, Any]


def create_task(
    repo,
    *,
    task_id: str,
    slot: str,
    ref_id: str | None = None,
    note_id: str | None = None,
    claim_id: str | None = None,
    scope: str | None = None,
    task_payload: JsonDict,
) -> None:
    task_id = _validate_identifier("task_id", task_id)
    if ref_id is not None:
        ref_id = _validate_identifier("ref_id", ref_id)
    if note_id is not None:
        note_id = _validate_identifier("note_id", note_id)
    if claim_id is not None:
        claim_id = _validate_identifier("claim_id", claim_id)
    now = _now()
    with repo._write_transaction():
        existing = repo._conn.execute(
            "SELECT task_id FROM tasks WHERE task_id=?", (task_id,),
        ).fetchone()
        if existing is None:
            repo._conn.execute(
                """
                    INSERT INTO tasks(
                      task_id, slot, ref_id, note_id, claim_id, scope, status,
                      created_at, answered_at, applied_at, task_kind, generation
                    ) VALUES(?, ?, ?, ?, ?, ?, 'pending', ?, NULL, NULL, 'fetch', 0)
                    """,
                (
                    task_id,
                    _clean_text(slot) or "",
                    ref_id,
                    note_id,
                    claim_id,
                    _clean_text(scope),
                    now,
                ),
            )
            row = repo._conn.execute(
                "SELECT * FROM tasks WHERE task_id=?", (task_id,),
            ).fetchone()
            normalized = normalize_task_payload(
                repo._conn, repo._run_dir, row, task_payload,
                effective_reference=(
                    repo._reference_payload(ref_id)
                    if task_payload.get("kind") == "source_identity_attestation"
                    else None
                ),
            )
            replace_task_payload(repo._conn, task_id, normalized)
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def get_task(repo, task_id: str) -> TaskRecord | None:
    row = repo._conn.execute(
        """
            SELECT *
            FROM tasks
            WHERE task_id = ?
            """,
        (task_id,),
    ).fetchone()
    return None if row is None else _task_record(
        row, repo._conn, repo._run_dir,
        effective_reference=repo._effective_reference_for_task(row),
    )


def update_task_payload(repo, task_id: str, task_payload: JsonDict) -> None:
    task_id = _validate_identifier("task_id", task_id)
    now = _now()
    with repo._write_transaction():
        row = repo._conn.execute(
            "SELECT * FROM tasks WHERE task_id=?", (task_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"task not found: {task_id}")
        normalized = normalize_task_payload(
            repo._conn, repo._run_dir, row, task_payload,
            effective_reference=repo._effective_reference_for_task(row),
        )
        if normalized["kind"] != row["task_kind"]:
            raise ValueError("task kind cannot change")
        replace_task_payload(repo._conn, task_id, normalized)
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def list_tasks(
    repo,
    *,
    slot: str | None = None,
    status: str | None = None,
    ref_ids: list[str] | None = None,
) -> list[TaskRecord]:
    where = []
    params: list[Any] = []
    if slot is not None:
        where.append("t.slot = ?")
        params.append(slot)
    if status is not None:
        where.append("t.status = ?")
        params.append(status)
    if ref_ids is not None:
        ref_ids = _validated_ref_ids(ref_ids)
        if not ref_ids:
            return []
        placeholders = ",".join("?" for _ in ref_ids)
        where.append(
            "(t.ref_id IN (" + placeholders + ") OR ("
            "t.task_kind = 'browser_challenge' AND EXISTS ("
            "SELECT 1 FROM task_browser_challenge_references AS challenge_ref "
            "WHERE challenge_ref.task_id = t.task_id AND challenge_ref.ref_id IN ("
            + placeholders + "))))"
        )
        params.extend(ref_ids)
        params.extend(ref_ids)
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    rows = repo._conn.execute(
        f"""
            SELECT t.*
            FROM tasks AS t
            {where_sql}
            ORDER BY t.created_at, t.task_id
            """,
        params,
    ).fetchall()
    return [
        _task_record(
            row, repo._conn, repo._run_dir,
            effective_reference=repo._effective_reference_for_task(row),
        )
        for row in rows
    ]


def list_pending_tasks(
    repo, *, slot: str | None = None, ref_ids: list[str] | None = None,
) -> list[TaskRecord]:
    return repo.list_tasks(slot=slot, status="pending", ref_ids=ref_ids)


def list_answered_tasks_waiting_apply(
    repo, *, slot: str | None = None, ref_ids: list[str] | None = None,
) -> list[TaskRecord]:
    return repo.list_tasks(slot=slot, status="answered", ref_ids=ref_ids)


def store_task_answer(
    repo,
    *,
    answer_id: str,
    task_id: str,
    actor_type: str,
    raw_payload: JsonDict,
    accepted_for_processing: bool = False,
) -> None:
    answer_id = _validate_identifier("answer_id", answer_id)
    task_id = _validate_identifier("task_id", task_id)
    now = _now()
    with repo._write_transaction():
        repo._insert_task_answer(
            answer_id=answer_id,
            task_id=task_id,
            actor_type=actor_type,
            raw_payload=raw_payload,
            accepted_for_processing=accepted_for_processing,
            submitted_at=now,
        )
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def _insert_task_answer(
    repo,
    *,
    answer_id: str,
    task_id: str,
    actor_type: str,
    raw_payload: JsonDict,
    accepted_for_processing: bool,
    submitted_at: str,
) -> sqlite3.Row:
    """Insert one validated answer inside the caller-owned transaction."""
    task = repo._conn.execute(
        "SELECT * FROM tasks WHERE task_id=?", (task_id,),
    ).fetchone()
    if task is None:
        raise ValueError(f"task not found: {task_id}")
    if task["task_kind"] == "source_identity_attestation" and actor_type != "user":
        raise ValueError("source identity attestation requires a user answer")
    if task["task_kind"] == "manual_parse_review":
        detail = repo._conn.execute("SELECT review_kind FROM task_manual_parse_review_details WHERE task_id=?", (task_id,)).fetchone()
        if detail is not None and detail["review_kind"] in {"citation_reference_review", "reference_claim_review"} and actor_type != "user":
            raise ValueError("manual citation attribution requires a user answer")
    normalized = normalize_task_answer(repo._conn, task, raw_payload)
    repo._conn.execute(
        """
            INSERT INTO task_answers(
              answer_id, task_id, actor_type, submitted_at,
              accepted_for_processing, generation, answer_kind
            ) VALUES(?, ?, ?, ?, ?, ?, ?)
            """,
        (
            answer_id, task_id, _clean_text(actor_type) or "", submitted_at,
            1 if accepted_for_processing else 0, int(task["generation"]),
            normalized["kind"],
        ),
    )
    replace_task_answer(repo._conn, answer_id, normalized)
    return task


def validate_task_answer(
    repo,
    *,
    task_id: str,
    raw_payload: JsonDict,
) -> None:
    """Validate one answer against its persisted task without writing it."""
    task_id = _validate_identifier("task_id", task_id)
    task = repo._conn.execute(
        "SELECT * FROM tasks WHERE task_id=?", (task_id,),
    ).fetchone()
    if task is None:
        raise ValueError(f"task not found: {task_id}")
    normalize_task_answer(repo._conn, task, raw_payload)


def submit_task_answer(
    repo,
    *,
    task_id: str,
    actor_type: str,
    raw_payload: JsonDict,
    answer_id: str | None = None,
    accepted_for_processing: bool = True,
) -> str:
    answer_id = _validate_identifier(
        "answer_id", answer_id or f"answer-{uuid.uuid4().hex[:12]}",
    )
    task_id = _validate_identifier("task_id", task_id)
    now = _now()
    with repo._write_transaction():
        task = repo._insert_task_answer(
            answer_id=answer_id,
            task_id=task_id,
            actor_type=actor_type,
            raw_payload=raw_payload,
            accepted_for_processing=accepted_for_processing,
            submitted_at=now,
        )
        if accepted_for_processing:
            if task["status"] != "pending":
                raise ValueError("accepted task answers require a pending task")
            cursor = repo._conn.execute(
                """
                    UPDATE tasks
                    SET status='answered',answered_at=?,applied_at=NULL,
                        last_error_stage=NULL,last_error_type=NULL,
                        last_error_message=NULL,last_error_traceback=NULL
                    WHERE task_id=? AND status='pending' AND generation=?
                    """,
                (now, task_id, int(task["generation"])),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("task lifecycle changed while accepting its answer")
        repo._conn.execute("UPDATE run SET updated_at=?", (now,))
    return answer_id


def get_task_answer_provenance(repo, answer_id: str) -> JsonDict | None:
    return _read_task_answer_provenance(
        repo._conn, _validate_identifier("answer_id", answer_id)
    )


def get_latest_task_answer(repo, task_id: str) -> TaskAnswerRecord | None:
    row = repo._conn.execute(
        """
            SELECT answer.* FROM task_answers AS answer
            JOIN tasks AS task ON task.task_id = answer.task_id
            WHERE answer.task_id=? AND answer.accepted_for_processing=1
              AND answer.generation=task.generation
            ORDER BY answer.submitted_at DESC, answer.answer_id DESC LIMIT 1
            """, (task_id,),
    ).fetchone()
    return None if row is None else _task_answer_record(
        row, repo._conn,
    )


def unanswered_fetch_refs(repo) -> list[str]:
    """References whose request for a text is still open and has no answer.

    A resume with --no-fetch leaves such requests pending. One declared not
    found, or whose text was refused, had an answer; one whose answer was
    withdrawn (reopened with no error) has none; one that now has a full text
    no longer needs it.
    """
    rows = repo._conn.execute(
        """
            SELECT DISTINCT asked.ref_id FROM (
                SELECT task_id, ref_id FROM tasks WHERE task_kind = 'fetch'
                UNION ALL
                SELECT task_id, ref_id FROM task_browser_challenge_references
            ) asked
            JOIN tasks task ON task.task_id = asked.task_id
            WHERE task.status = 'pending' AND asked.ref_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM task_answers answer WHERE answer.task_id = task.task_id
                  AND NOT (task.last_error_stage IS NULL
                           AND answer.generation < task.generation))
              AND NOT EXISTS (
                SELECT 1 FROM source_texts st
                WHERE st.ref_id = asked.ref_id AND st.tier = 'fulltext')
            ORDER BY asked.ref_id
            """
    ).fetchall()
    return [str(row["ref_id"]) for row in rows]


def list_task_answers(repo, task_id: str) -> list[TaskAnswerRecord]:
    rows = repo._conn.execute(
        """
            SELECT *
            FROM task_answers
            WHERE task_id = ?
            ORDER BY submitted_at, answer_id
            """,
        (task_id,),
    ).fetchall()
    return [
        _task_answer_record(row, repo._conn)
        for row in rows
    ]


def mark_task_answered(repo, task_id: str) -> None:
    with repo._conn:
        repo._conn.execute(
            """
                UPDATE tasks
                SET status = 'answered', answered_at = ?, applied_at = NULL,
                    last_error_stage = NULL, last_error_type = NULL,
                    last_error_message = NULL, last_error_traceback = NULL
                WHERE task_id = ? AND status = 'pending'
                """,
            (_now(), task_id),
        )
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))


def reopen_task(repo, task_id: str, *, task_payload: JsonDict) -> None:
    task_id = _validate_identifier("task_id", task_id)
    now = _now()
    with repo._write_transaction():
        row = repo._conn.execute(
            "SELECT * FROM tasks WHERE task_id=?", (task_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"task not found: {task_id}")
        prospective = dict(row)
        prospective.update(status="pending", answered_at=None, applied_at=None)
        normalized = normalize_task_payload(
            repo._conn, repo._run_dir, prospective, task_payload,
            effective_reference=repo._effective_reference_for_task(prospective),
        )
        if normalized["kind"] != row["task_kind"]:
            raise ValueError("task kind cannot change")
        repo._conn.execute(
            """
                UPDATE tasks
                SET status = 'pending', answered_at = NULL, applied_at = NULL,
                    generation = generation + 1
                WHERE task_id = ?
                """,
            (task_id,),
        )
        replace_task_payload(repo._conn, task_id, normalized)
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def apply_task(
    repo,
    task_id: str,
    *,
    task_payload: JsonDict | None = None,
    expected_status: str | None = None,
    expected_generation: int | None = None,
    expected_ref_id: str | None = None,
    expected_task_kind: str | None = None,
) -> None:
    task_id = _validate_identifier("task_id", task_id)
    now = _now()
    with repo._write_transaction():
        row = repo._conn.execute(
            "SELECT * FROM tasks WHERE task_id=?", (task_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"task not found: {task_id}")
        where = ["task_id = ?"]
        params: list[Any] = [task_id]
        if expected_status is not None:
            where.append("status = ?")
            params.append(expected_status)
        if expected_generation is not None:
            where.append("generation = ?")
            params.append(expected_generation)
        if expected_ref_id is not None:
            where.append("ref_id = ?")
            params.append(expected_ref_id)
        if expected_task_kind is not None:
            where.append("task_kind = ?")
            params.append(expected_task_kind)
        if task_payload is not None:
            prospective = dict(row)
            prospective.update(status="applied", applied_at=now)
            normalized = normalize_task_payload(
                repo._conn, repo._run_dir, prospective, task_payload,
                effective_reference=repo._effective_reference_for_task(prospective),
            )
            if normalized["kind"] != row["task_kind"]:
                raise ValueError("task kind cannot change")
            replace_task_payload(repo._conn, task_id, normalized)
        updated = repo._conn.execute(
            f"""
                UPDATE tasks
                SET status = 'applied', applied_at = ?,
                    last_error_stage=NULL,last_error_type=NULL,
                    last_error_message=NULL,last_error_traceback=NULL
                WHERE {' AND '.join(where)}
                """,
            (now, *params),
        )
        guarded = any(value is not None for value in (
            expected_status, expected_generation, expected_ref_id,
            expected_task_kind,
        ))
        if guarded and updated.rowcount != 1:
            raise ValueError("task changed before guarded application")
        repo._conn.execute("UPDATE run SET updated_at = ?", (now,))


def mark_task_applied(repo, task_id: str) -> None:
    with repo._conn:
        repo._conn.execute(
            """
                UPDATE tasks
                SET status = 'applied', applied_at = ?,
                    last_error_stage=NULL,last_error_type=NULL,
                    last_error_message=NULL,last_error_traceback=NULL
                WHERE task_id = ? AND status IN ('answered', 'pending')
                """,
            (_now(), task_id),
        )
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))


def task_view(repo, task_id: str) -> JsonDict | None:
    task = repo.get_task(task_id)
    if task is None:
        return None
    answer = repo.get_latest_task_answer(task_id)
    view = _task_view(task, answer)
    if task.task_kind == "manual_parse_review":
        view.update(repo._manual_parse_review_target_view(task))
    return view


def list_task_views(
    repo,
    *,
    slot: str | None = None,
    statuses: tuple[str, ...] | None = None,
) -> list[JsonDict]:
    tasks = repo.list_tasks(slot=slot)
    out = []
    for task in tasks:
        if statuses is not None and task.status not in statuses:
            continue
        out.append(repo.task_view(task.task_id) or {})
    return out


def cancel_task(repo, task_id: str) -> None:
    task_id = _validate_identifier("task_id", task_id)
    with repo._conn:
        repo._conn.execute(
            """
                UPDATE tasks
                SET status = 'cancelled',
                    last_error_stage=NULL,last_error_type=NULL,
                    last_error_message=NULL,last_error_traceback=NULL
                WHERE task_id = ? AND status != 'applied'
                """,
            (task_id,),
        )
        repo._conn.execute("UPDATE run SET updated_at = ?", (_now(),))
