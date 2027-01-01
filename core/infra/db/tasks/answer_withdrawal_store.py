# core/infra/db/tasks/answer_withdrawal_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Rows behind a withdrawn task answer: what it produced and how its task reopens.

The answer, its provenance and the registration record of its text are never
deleted: they stay tied to the generation the answer was given for.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from core.infra.db.repository_helpers import _now
from core.shared.filesystem_paths import io_path, logical_path

# What Fetch writes in ``source_texts.supplied_via`` for a task answer.
_ANSWER_INGRESS = "controlled_task_answer:"
RECORD_SCHEMA = "answer_withdrawal_v1"


def withdrawal_root(run_dir: str) -> Path:
    return logical_path(run_dir) / "sources" / "answer_withdrawals"


def withdrawal_records(repo) -> list[dict[str, Any]]:
    """What was taken back in this run, or in the parent it was forked from.

    The record is written before the task reopens: one left by a withdrawal
    that did not finish has no effect, because its answer is still the current
    one. A fork carries the records but not every answer.
    """
    root = withdrawal_root(repo._run_dir)
    if not os.path.isdir(io_path(root)):
        return []
    records = []
    for name in sorted(os.listdir(io_path(root))):
        path = root / name / "record.json"
        try:
            record = json.loads(Path(io_path(path)).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise ValueError(f"unreadable withdrawal record: {path}") from exc
        if (
            not isinstance(record, dict) or record.get("schema") != RECORD_SCHEMA
            or record.get("answer_id") != name
        ):
            raise ValueError(f"unreadable withdrawal record: {path}")
        standing = repo._conn.execute(
            """SELECT 1 FROM task_answers AS answer
               JOIN tasks AS task ON task.task_id = answer.task_id
               WHERE answer.answer_id=? AND answer.generation >= task.generation""",
            (name,),
        ).fetchone()
        if standing is None:
            records.append(record)
    return sorted(records, key=lambda item: (item["withdrawn_at"], item["answer_id"]))


def withdrawal_record_files(repo) -> list[dict[str, Any]]:
    """The records a fork copies, in the form its file copier checks."""
    files = []
    for record in withdrawal_records(repo):
        path = withdrawal_root(repo._run_dir) / record["answer_id"] / "record.json"
        content = Path(io_path(path)).read_bytes()
        files.append({
            "relative": path.relative_to(logical_path(repo._run_dir)).as_posix(),
            "sha256": hashlib.sha256(content).hexdigest(), "byte_count": len(content),
        })
    return files


def _withdrawn_ingress(records: list[dict[str, Any]]) -> set[str]:
    return {_ANSWER_INGRESS + record["answer_id"] for record in records}


def answer_source_rows(repo, answer_id: str) -> list[dict[str, Any]]:
    """The current source rows this answer created."""
    return [dict(row) for row in repo._conn.execute(
        """SELECT source_text_id, ref_id, tier, origin, sha256, supplied_via FROM source_texts
           WHERE supplied_via=? ORDER BY ref_id, tier, source_text_id""",
        (_ANSWER_INGRESS + answer_id,),
    )]


def replaced_an_earlier_text(repo, row: dict[str, Any]) -> bool:
    """Whether registering this row dropped another text nobody withdrew."""
    earlier = repo._conn.execute(
        """SELECT DISTINCT earlier.supplied_via FROM source_text_materialization_intents AS earlier
           JOIN source_text_materialization_outcomes AS outcome
             ON outcome.intent_id = earlier.intent_id AND outcome.outcome = 'registered'
           WHERE earlier.ref_id=? AND earlier.tier=? AND earlier.origin=?
             AND earlier.supplied_via IS NOT ?""",
        (row["ref_id"], row["tier"], row["origin"], row["supplied_via"]),
    ).fetchall()
    withdrawn = _withdrawn_ingress(withdrawal_records(repo))
    return any(supplied_via not in withdrawn for (supplied_via,) in earlier)


def source_text_in_use(repo, source_text_id: str) -> bool:
    """Whether an identity review, its decision or a check is bound to this row."""
    return repo._conn.execute(
        """SELECT 1 FROM task_source_identity_attestation_details WHERE source_text_id=:id
           UNION ALL
           SELECT 1 FROM source_identity_attestation_decisions WHERE source_text_id=:id
           UNION ALL
           SELECT 1 FROM task_claim_evidence_details WHERE source_text_id=:id
           LIMIT 1""",
        {"id": source_text_id},
    ).fetchone() is not None


def withdrawn_text_sha256s(run_dir: str, ref_id: str | None) -> set[str]:
    """Texts taken back for this reference and not supplied again since.

    A source correction gives the reference a new id: what was withdrawn before
    it still counts. A run without a withdrawal does not open its database here.
    """
    if not ref_id or not os.path.isdir(io_path(withdrawal_root(run_dir))):
        return set()
    from core.infra.db.repository import RunRepository

    repo = RunRepository.open_readonly(run_dir)
    try:
        records = withdrawal_records(repo)
        same = [row["ref_id"] for row in repo._conn.execute(
            """WITH RECURSIVE same(ref_id) AS (
                 SELECT ?
                 UNION
                 SELECT revision.target_ref_id FROM same
                 JOIN source_correction_children AS child ON child.child_ref_id = same.ref_id
                 JOIN source_correction_revisions AS revision
                   ON revision.correction_id = child.correction_id)
               SELECT ref_id FROM same""",
            (ref_id,),
        )]
        marks = ",".join("?" for _ in same)
        # A fork has the current texts of its parent, not their history.
        # A text that never got registered was not supplied again.
        supplied = repo._conn.execute(
            f"""SELECT sha256, supplied_via FROM source_text_materialization_intents
                JOIN source_text_materialization_outcomes AS outcome USING (intent_id)
                WHERE ref_id IN ({marks}) AND supplied_via IS NOT NULL AND library_reused=0
                  AND outcome.outcome = 'registered'
                UNION
                SELECT sha256, supplied_via FROM source_texts
                WHERE ref_id IN ({marks}) AND supplied_via IS NOT NULL AND library_reused=0""",
            (*same, *same),
        ).fetchall()
    finally:
        repo.close()
    withdrawn = _withdrawn_ingress(records)
    taken_back = {
        row["sha256"] for record in records for row in record["source_rows"]
        if row["ref_id"] in same
    }
    return taken_back - {
        row["sha256"] for row in supplied if row["supplied_via"] not in withdrawn
    }


def standing_retrieval_answers(repo) -> dict[str, dict[str, Any]]:
    """The latest Fetch answer still standing for each reference.

    A reference with an open request is left out: that one is answered instead.
    """
    rows = repo._conn.execute(
        """WITH asked AS (
             SELECT task_id, ref_id FROM tasks WHERE task_kind='fetch'
             UNION ALL
             SELECT task_id, ref_id FROM task_browser_challenge_references)
           SELECT asked.ref_id, task.task_id, task.generation, task.status,
                  (SELECT COUNT(*) FROM asked AS peer WHERE peer.task_id=task.task_id) AS ref_count
           FROM asked JOIN tasks AS task ON task.task_id = asked.task_id
           WHERE asked.ref_id IS NOT NULL AND task.status IN ('answered', 'applied')
             AND EXISTS (SELECT 1 FROM task_answers AS answer
                         WHERE answer.task_id = task.task_id
                           AND answer.generation = task.generation
                           AND answer.accepted_for_processing = 1)
             AND NOT EXISTS (SELECT 1 FROM asked AS other
                             JOIN tasks AS open ON open.task_id = other.task_id
                             WHERE other.ref_id = asked.ref_id AND open.status = 'pending')
           ORDER BY task.status = 'answered', task.applied_at, task.task_id"""
    )
    return {
        row["ref_id"]: {
            "task_id": row["task_id"], "task_generation": row["generation"],
            "status": row["status"], "reference_count": row["ref_count"],
        }
        for row in rows
    }


def reopen_for_withdrawal(
    repo, *, task_id: str, answer_id: str, expected_status: str,
    expected_generation: int, source_text_ids: tuple[str, ...] = (),
) -> None:
    """Drop the rows an answer created and reopen its task, all or nothing."""
    now = _now()
    try:
        with repo._write_transaction():
            for source_text_id in source_text_ids:
                dropped = repo._conn.execute(
                    "DELETE FROM source_texts WHERE source_text_id=? AND supplied_via=?",
                    (source_text_id, _ANSWER_INGRESS + answer_id),
                )
                if dropped.rowcount != 1:
                    raise ValueError("the source changed while its answer was being withdrawn")
            reopened = repo._conn.execute(
                """UPDATE tasks
                   SET status='pending', answered_at=NULL, applied_at=NULL,
                       generation=generation+1,
                       last_error_stage=NULL, last_error_type=NULL,
                       last_error_message=NULL, last_error_traceback=NULL
                   WHERE task_id=? AND status=? AND generation=?""",
                (task_id, expected_status, expected_generation),
            )
            if reopened.rowcount != 1:
                raise ValueError("the task changed while its answer was being withdrawn")
            repo._conn.execute("UPDATE run SET updated_at=?", (now,))
    except sqlite3.IntegrityError as exc:
        raise ValueError("later work already refers to the source of this answer") from exc
