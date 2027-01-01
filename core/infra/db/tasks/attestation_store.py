#!/usr/bin/env python3
# core/infra/db/tasks/attestation_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository source-identity attestations and manual parse review tasks (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any
from core.infra.db.task_storage import (
    _read_source_text,
    _source_identity_attestation_sha,
    _source_identity_attestation_snapshot,
    manual_review_correction_binding,
    manual_review_reference_text,
    read_task_answer,
    read_task_payload,
)
from core.infra.db.task_answer_provenance_storage import (
    read_provenance as _read_task_answer_provenance,
)
from core.infra.db.models import TaskRecord
from core.infra.db.value_contracts import _validate_identifier
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def create_source_identity_attestation(
    repo, *, task_id: str, ref_id: str, source_text_id: str,
    instructions: str, slot: str = "verify",
) -> None:
    target = repo.source_identity_attestation_target(
        ref_id=ref_id, source_text_id=source_text_id,
    )
    repo.create_task(
        task_id=task_id,
        slot=slot,
        ref_id=ref_id,
        task_payload={
            "kind": "source_identity_attestation",
            "status": "pending",
            "answer": None,
            **target,
            "instructions": instructions,
        },
    )


def source_identity_attestation_target(
    repo, *, ref_id: str, source_text_id: str,
) -> JsonDict:
    """Return the closed, current non-secret facts an operator would attest."""
    ref_id = _validate_identifier("ref_id", ref_id)
    source_text_id = _validate_identifier("source_text_id", source_text_id)
    snapshot = _source_identity_attestation_snapshot(
        repo._conn, ref_id, source_text_id,
        effective_reference=repo._reference_payload(ref_id),
    )
    return {
        **snapshot,
        "target_sha256": _source_identity_attestation_sha(snapshot),
    }


def apply_source_identity_attestation(repo, task_id: str) -> None:
    """Apply one provenance-authorized, hash-bound identity decision."""
    task_id = _validate_identifier("task_id", task_id)
    now = _now()
    with repo._write_transaction():
        task = repo._conn.execute(
            "SELECT * FROM tasks WHERE task_id=?", (task_id,),
        ).fetchone()
        if (
            task is None
            or task["task_kind"] != "source_identity_attestation"
            or task["slot"] not in {"fetch", "verify"}
            or task["ref_id"] is None
            or task["status"] != "answered"
        ):
            raise ValueError("source identity attestation is not awaiting application")
        task_payload = read_task_payload(
            repo._conn, repo._run_dir, task,
            effective_reference=repo._effective_reference_for_task(task),
        )
        answer = repo._conn.execute(
            """
                SELECT * FROM task_answers
                WHERE task_id=? AND accepted_for_processing=1 AND generation=?
                ORDER BY submitted_at DESC, answer_id DESC LIMIT 1
                """,
            (task_id, task["generation"]),
        ).fetchone()
        if answer is None or answer["actor_type"] != "user":
            raise ValueError("source identity attestation answer is invalid")
        answer_payload = read_task_answer(repo._conn, answer)
        detail = repo._conn.execute(
            """
                SELECT source_text_id,source_text_sha256,target_sha256
                FROM task_source_identity_attestation_details WHERE task_id=?
                """,
            (task_id,),
        ).fetchone()
        if (
            detail is None
            or answer_payload["target_sha256"] != detail["target_sha256"]
            or task_payload.get("target_sha256") != detail["target_sha256"]
        ):
            raise ValueError("source identity attestation answer is stale")
        provenance = _read_task_answer_provenance(
            repo._conn, answer["answer_id"],
        )
        if not provenance or provenance.get("producer_class") != "operator":
            raise ValueError("source identity attestation requires operator provenance")
        snapshot = _source_identity_attestation_snapshot(
            repo._conn, task["ref_id"], detail["source_text_id"],
            effective_reference=repo._reference_payload(task["ref_id"]),
        )
        target_sha256 = _source_identity_attestation_sha(snapshot)
        if (
            target_sha256 != detail["target_sha256"]
            or snapshot["source_text_sha256"] != detail["source_text_sha256"]
        ):
            raise ValueError("source identity attestation target changed")
        source_text = _read_source_text(
            repo._conn,
            repo._run_dir,
            detail["source_text_id"],
            detail["source_text_sha256"],
            task["ref_id"],
        )
        if answer_payload["action"] == "attest_identity":
            source_record = repo.get_source_text(detail["source_text_id"])
            if (
                source_record is None
                or source_record.ref_id != task["ref_id"]
                or source_record.sha256 != detail["source_text_sha256"]
            ):
                raise ValueError("source identity attestation source row is unavailable")
            from core.verify.identity_gate import (
                source_identity_attestation_block_reason,
            )

            gate_task = {
                "source_tier": snapshot["source_tier"],
                "reference": snapshot["reference"],
                "source_identity_evidence": {
                    **snapshot["source_identity"],
                    "resolve": snapshot["resolve_identity"],
                    "source_ref": source_record.source_ref,
                    "arxiv_version": source_record.arxiv_version,
                },
            }
            if source_identity_attestation_block_reason(
                gate_task, source_text,
            ) is not None:
                raise ValueError("source identity attestation is hard-ineligible")
        if repo._conn.execute(
            """
                SELECT 1 FROM source_identity_attestation_decisions
                WHERE task_id=? OR source_text_id=?
                """,
            (task_id, detail["source_text_id"]),
        ).fetchone() is not None:
            raise ValueError("source identity attestation is already applied")
        applied = repo._conn.execute(
            """
                UPDATE tasks SET status='applied',applied_at=?
                WHERE task_id=? AND status='answered' AND generation=?
                """,
            (now, task_id, task["generation"]),
        ).rowcount
        if applied != 1:
            raise RuntimeError("source identity attestation lifecycle changed")
        repo._conn.execute(
            """
                INSERT INTO source_identity_attestation_decisions(
                  task_id,ref_id,source_text_id,action,target_sha256,answer_id,applied_at
                ) VALUES(?,?,?,?,?,?,?)
                """,
            (
                task_id,
                task["ref_id"],
                detail["source_text_id"],
                answer_payload["action"],
                target_sha256,
                answer["answer_id"],
                now,
            ),
        )
        repo._conn.execute("UPDATE run SET updated_at=?", (now,))


def source_identity_attestation_for(repo, source_text_id: str) -> JsonDict | None:
    source_text_id = _validate_identifier("source_text_id", source_text_id)
    row = repo._conn.execute(
        """
            SELECT d.*,t.status,t.task_kind,t.slot,t.generation,
                   a.actor_type,a.answer_kind,a.generation AS answer_generation,
                   a.accepted_for_processing,a.submitted_at,
                   x.action AS answer_action,x.target_sha256 AS answer_target,
                   x.reason,td.source_text_sha256,
                   td.target_sha256 AS task_target
            FROM source_identity_attestation_decisions d
            JOIN tasks t ON t.task_id=d.task_id
            JOIN task_answers a ON a.answer_id=d.answer_id
            JOIN task_source_identity_attestation_answers x
              ON x.answer_id=a.answer_id
            JOIN task_source_identity_attestation_details td
              ON td.task_id=t.task_id
            WHERE d.source_text_id=?
            """,
        (source_text_id,),
    ).fetchone()
    if row is None:
        return None
    task_row = repo._conn.execute(
        "SELECT * FROM tasks WHERE task_id=?", (row["task_id"],),
    ).fetchone()
    answer_row = repo._conn.execute(
        "SELECT * FROM task_answers WHERE answer_id=?", (row["answer_id"],),
    ).fetchone()
    if task_row is None or answer_row is None:
        raise RuntimeError("source identity attestation binding is incomplete")
    task_payload = read_task_payload(
        repo._conn, repo._run_dir, task_row,
        effective_reference=repo._effective_reference_for_task(task_row),
    )
    answer_payload = read_task_answer(repo._conn, answer_row)
    provenance = _read_task_answer_provenance(
        repo._conn, row["answer_id"],
    )
    if (
        row["status"] != "applied"
        or row["task_kind"] != "source_identity_attestation"
        or row["slot"] not in {"fetch", "verify"}
        or row["actor_type"] != "user"
        or row["answer_kind"] != "source_identity_attestation"
        or not bool(row["accepted_for_processing"])
        or int(row["answer_generation"]) != int(row["generation"])
        or row["answer_action"] != row["action"]
        or row["answer_target"] != row["target_sha256"]
        or row["task_target"] != row["target_sha256"]
        or task_payload.get("target_sha256") != row["target_sha256"]
        or answer_payload.get("action") != row["action"]
        or answer_payload.get("target_sha256") != row["target_sha256"]
        or answer_payload.get("reason") != row["reason"]
        or provenance is None
        or provenance.get("producer_class") != "operator"
    ):
        raise RuntimeError("source identity attestation provenance is inconsistent")
    snapshot = _source_identity_attestation_snapshot(
        repo._conn, row["ref_id"], source_text_id,
        effective_reference=repo._reference_payload(row["ref_id"]),
    )
    if (
        _source_identity_attestation_sha(snapshot) != row["target_sha256"]
        or snapshot["source_text_sha256"] != row["source_text_sha256"]
    ):
        raise RuntimeError("source identity attestation target is inconsistent")
    _read_source_text(
        repo._conn,
        repo._run_dir,
        source_text_id,
        row["source_text_sha256"],
        row["ref_id"],
    )
    authority_id = provenance["authority_id"]
    return {
        "task_id": row["task_id"],
        "answer_id": row["answer_id"],
        "ref_id": row["ref_id"],
        "source_text_id": row["source_text_id"],
        "action": row["action"],
        "target_sha256": row["target_sha256"],
        "reason": row["reason"],
        "applied_at": row["applied_at"],
        "submitted_at": row["submitted_at"],
        "provenance": {
            "producer_class": provenance["producer_class"],
            "producer_identity": provenance["producer_identity"],
            "authenticated_uid": provenance["authenticated_uid"],
            "ingress_kind": provenance["ingress_kind"],
            "authority_id": authority_id,
            "classification": (
                "local_operator_unattested"
                if authority_id == "local-unattested"
                else "authority_authenticated_operator"
            ),
        },
    }


def _prepare_manual_parse_review(
    repo, *, task_id: str, review_kind: str, target_id: str,
    instructions: str, candidates: list[JsonDict] | None = None,
) -> None:
    """Create one hash-bound Parse review task from immutable Parse facts."""
    if review_kind == "footnote_source_review":
        row = repo._conn.execute("SELECT raw_note FROM footnote_notes WHERE note_id=?", (target_id,)).fetchone()
        kwargs = {"note_id": target_id}
    elif review_kind == "reference_identity_review":
        row = repo._conn.execute("SELECT raw_entry FROM reference_entries WHERE ref_id=?", (target_id,)).fetchone()
        kwargs = {"ref_id": target_id}
    elif review_kind == "citation_reference_review":
        row = repo._conn.execute("SELECT raw_citation_json FROM unresolved_citations WHERE occurrence_id=?", (target_id,)).fetchone()
        claim = repo._conn.execute("SELECT claim_id FROM unresolved_citations WHERE occurrence_id=?", (target_id,)).fetchone()
        if claim is None or claim["claim_id"] is None:
            raise ValueError("manual citation review target has no claim")
        kwargs = {"claim_id": claim["claim_id"], "scope": target_id}
    elif review_kind == "reference_claim_review":
        raw = manual_review_reference_text(repo._conn, target_id)
        row = None if raw is None else (raw,)
        kwargs = {"ref_id": target_id}
    else:
        raise ValueError("manual Parse review kind is invalid")
    if row is None:
        raise ValueError("manual Parse review target is unavailable")
    target_material = row[0]
    if review_kind in {"citation_reference_review", "reference_claim_review"}:
        if not candidates:
            raise ValueError("manual citation review requires candidates")
        try:
            candidates = [
                {"id": item["id"], "origin": item["origin"], "score": float(item["score"])}
                for item in candidates
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("manual citation review candidate is invalid") from exc
        if review_kind == "citation_reference_review":
            claim_row = repo._conn.execute("SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?", (kwargs["claim_id"],)).fetchone()
            target_material += json.dumps(dict(claim_row), sort_keys=True, separators=(",", ":"))
        else:
            claim_rows = [dict(x) for item in candidates for x in repo._conn.execute("SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?", (item["id"],))]
            target_material += json.dumps(claim_rows, sort_keys=True, separators=(",", ":"))
        target_material += json.dumps(candidates, sort_keys=True, separators=(",", ":"))
        target_material += manual_review_correction_binding(repo._conn, candidates)
    target_sha256 = hashlib.sha256(target_material.encode("utf-8")).hexdigest()
    return kwargs, {
        "kind": "manual_parse_review", "status": "pending", "answer": None,
        "review_kind": review_kind, "target_sha256": target_sha256,
        "instructions": instructions,
        **({"candidates": candidates} if candidates is not None else {}),
    }


def create_manual_parse_review(
    repo, *, task_id: str, review_kind: str, target_id: str,
    instructions: str, candidates: list[JsonDict] | None = None,
) -> None:
    kwargs, payload = repo._prepare_manual_parse_review(
        task_id=task_id, review_kind=review_kind, target_id=target_id,
        instructions=instructions, candidates=candidates,
    )
    repo.create_task(task_id=task_id, slot="parse_review", task_payload=payload, **kwargs)


def apply_manual_parse_review(repo, task_id: str) -> None:
    """Atomically apply the current accepted, hash-bound Parse review once."""
    task_id = _validate_identifier("task_id", task_id)
    now = _now()
    with repo._write_transaction():
        task = repo._conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if task is None or task["task_kind"] != "manual_parse_review" or task["status"] != "answered":
            raise ValueError("manual Parse review is not awaiting application")
        answer = repo._conn.execute("""
                SELECT a.*, x.action, x.target_sha256 AS answer_hash, x.title_present, x.title, COALESCE(x.selected_ref_id,x.selected_claim_id) AS selected_id,
                       x.doi_present, x.doi, d.review_kind, d.target_sha256 AS task_hash
                FROM task_answers a JOIN task_manual_parse_review_answers x ON x.answer_id=a.answer_id
                JOIN task_manual_parse_review_details d ON d.task_id=a.task_id
                WHERE a.task_id=? AND a.accepted_for_processing=1 AND a.generation=?
                ORDER BY a.submitted_at DESC,a.answer_id DESC LIMIT 1
            """, (task_id, task["generation"])).fetchone()
        if answer is None or answer["answer_hash"] != answer["task_hash"]:
            raise ValueError("manual Parse review answer is unavailable or stale")
        if answer["review_kind"] in {"citation_reference_review", "reference_claim_review"}:
            provenance = _read_task_answer_provenance(
                repo._conn, answer["answer_id"],
            )
            if (
                answer["actor_type"] != "user"
                or provenance is None
                or provenance.get("producer_class") != "operator"
            ):
                raise ValueError(
                    "manual citation attribution requires operator provenance"
                )
            task_candidates = [{"id": x["candidate_ref_id"] or x["candidate_claim_id"], "origin": x["candidate_origin"], "score": x["candidate_score"]} for x in repo._conn.execute("SELECT candidate_ref_id,candidate_claim_id,candidate_origin,candidate_score FROM task_manual_parse_review_candidates WHERE task_id=? ORDER BY candidate_order", (task_id,))]
            if answer["review_kind"] == "citation_reference_review":
                occurrence = repo._conn.execute("SELECT claim_id,raw_citation_json FROM unresolved_citations WHERE occurrence_id=?", (task["scope"],)).fetchone()
                claim_snapshot = repo._conn.execute("SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?", (occurrence["claim_id"],)).fetchone() if occurrence is not None else None
                current_hash = hashlib.sha256((occurrence["raw_citation_json"] + json.dumps(dict(claim_snapshot), sort_keys=True, separators=(",", ":")) + json.dumps(task_candidates, sort_keys=True, separators=(",", ":")) + manual_review_correction_binding(repo._conn, task_candidates)).encode("utf-8")).hexdigest() if occurrence is not None and claim_snapshot is not None else None
                if occurrence is None or occurrence["claim_id"] != task["claim_id"] or current_hash != answer["task_hash"]:
                    raise ValueError("manual citation target changed")
            else:
                target_text = manual_review_reference_text(repo._conn, task["ref_id"])
                claim_snapshots = [dict(x) for item in task_candidates for x in repo._conn.execute("SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?", (item["id"],))]
                current_hash = hashlib.sha256((target_text + json.dumps(claim_snapshots, sort_keys=True, separators=(",", ":")) + json.dumps(task_candidates, sort_keys=True, separators=(",", ":"))).encode("utf-8")).hexdigest() if target_text is not None else None
                if current_hash != answer["task_hash"]:
                    raise ValueError("manual inverse attribution target is unavailable")
            if answer["action"] in {"keep_unresolved", "skip_review"}:
                pass
            else:
                selected = answer["selected_id"]
                column = "candidate_ref_id" if answer["review_kind"] == "citation_reference_review" else "candidate_claim_id"
                candidate = repo._conn.execute(f"SELECT candidate_origin,candidate_score FROM task_manual_parse_review_candidates WHERE task_id=? AND {column}=?", (task_id, selected)).fetchone()
                if candidate is None:
                    raise ValueError("manual citation attribution candidate is unavailable")
                if answer["review_kind"] == "citation_reference_review":
                    occurrence = repo._conn.execute("SELECT claim_id,raw_citation_json FROM unresolved_citations WHERE occurrence_id=?", (task["scope"],)).fetchone()
                    task_candidates = [{"id": x["candidate_ref_id"] or x["candidate_claim_id"], "origin": x["candidate_origin"], "score": x["candidate_score"]} for x in repo._conn.execute("SELECT candidate_ref_id,candidate_claim_id,candidate_origin,candidate_score FROM task_manual_parse_review_candidates WHERE task_id=? ORDER BY candidate_order", (task_id,))]
                    claim_snapshot = repo._conn.execute("SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?", (occurrence["claim_id"],)).fetchone() if occurrence is not None else None
                    if occurrence is None or occurrence["claim_id"] != task["claim_id"] or claim_snapshot is None or candidate["candidate_origin"] not in {"parser", "orphan_match", "source_correction"} or current_hash != answer["task_hash"]:
                        raise ValueError("manual citation target changed")
                    if occurrence["claim_id"] is None or repo.get_effective_reference(selected) is None:
                        raise ValueError("manual citation attribution target is dangling")
                    repo._conn.execute("INSERT INTO manual_citation_attribution_overrides VALUES(?,?,?,?,?,?,?,?,?)", (task_id, task["scope"], None, selected, "citation_to_reference", candidate["candidate_origin"], candidate["candidate_score"], answer["answer_id"], now))
                else:
                    target = repo.get_effective_reference(task["ref_id"])
                    task_candidates = [{"id": x["candidate_ref_id"] or x["candidate_claim_id"], "origin": x["candidate_origin"], "score": x["candidate_score"]} for x in repo._conn.execute("SELECT candidate_ref_id,candidate_claim_id,candidate_origin,candidate_score FROM task_manual_parse_review_candidates WHERE task_id=? ORDER BY candidate_order", (task_id,))]
                    claim_snapshots = [dict(x) for item in task_candidates for x in repo._conn.execute("SELECT claim_id,sentence,context_window,marker_raw FROM claims WHERE claim_id=?", (item["id"],))]
                    if target is None or candidate["candidate_origin"] != "orphan_match_inverse" or hashlib.sha256((target.raw_entry + json.dumps(claim_snapshots, sort_keys=True, separators=(",", ":")) + json.dumps(task_candidates, sort_keys=True, separators=(",", ":"))).encode("utf-8")).hexdigest() != answer["task_hash"] or repo._conn.execute("SELECT 1 FROM claims WHERE claim_id=?", (selected,)).fetchone() is None:
                        raise ValueError("manual inverse attribution target is unavailable")
                    repo._conn.execute("INSERT INTO manual_citation_attribution_overrides VALUES(?,?,?,?,?,?,?,?,?)", (task_id, None, selected, task["ref_id"], "reference_to_claim", candidate["candidate_origin"], candidate["candidate_score"], answer["answer_id"], now))
        elif answer["review_kind"] == "footnote_source_review":
            target = repo._conn.execute("SELECT * FROM footnote_notes WHERE note_id=?", (task["note_id"],)).fetchone()
            if target is None or hashlib.sha256(target["raw_note"].encode("utf-8")).hexdigest() != answer["task_hash"]:
                raise ValueError("manual Parse footnote target changed")
            if answer["action"] not in {"no_sources", "split_sources", "keep_ambiguous", "skip_review"}:
                raise ValueError("manual Parse footnote action is invalid")
            if answer["action"] == "split_sources":
                pieces = list(repo._conn.execute("SELECT source_order,source_text FROM task_manual_parse_review_split_sources WHERE answer_id=? ORDER BY source_order", (answer["answer_id"],)))
                if len(pieces) < 2 or [r["source_order"] for r in pieces] != list(range(len(pieces))):
                    raise ValueError("manual Parse split sources are incomplete")
                spans = []
                for piece in pieces:
                    text = piece["source_text"]
                    start = target["raw_note"].find(text)
                    if start < 0 or target["raw_note"].find(text, start + 1) >= 0:
                        raise ValueError("manual Parse split source must occur exactly once")
                    spans.append((start, start + len(text), text))
                if spans != sorted(spans) or any(spans[i][1] > spans[i + 1][0] for i in range(len(spans)-1)):
                    raise ValueError("manual Parse split sources overlap or are out of order")
            else:
                spans = []
            if answer["action"] != "skip_review":
                if repo._conn.execute(
                    "SELECT 1 FROM manual_footnote_source_overrides WHERE note_id=?",
                    (task["note_id"],),
                ).fetchone() is not None:
                    raise ValueError("manual Parse footnote decision is already applied")
                repo._conn.execute(
                    "INSERT INTO manual_footnote_source_overrides VALUES(?,?,?,?,?)",
                    (task["note_id"], answer["action"], answer["task_hash"], answer["answer_id"], now),
                )
                next_ref_number = int(repo._conn.execute(
                    "SELECT COALESCE(MAX(ref_number),0)+1 FROM operational_references"
                ).fetchone()[0])
                for order, (start, end, text) in enumerate(spans):
                    ref_id = "footnote-source-" + hashlib.sha256(
                        f"{task['note_id']}:{order}:{text}".encode()
                    ).hexdigest()[:24]
                    repo._conn.execute(
                        "INSERT INTO operational_references("
                        "ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at"
                        ") VALUES(?,?,?,?,?,?,?)",
                        (ref_id, next_ref_number + order, "manual_footnote_split",
                         repo._conn.execute(
                             "SELECT ref_id FROM footnote_note_parents WHERE note_id=?",
                             (task["note_id"],),
                         ).fetchone()[0], task["note_id"], answer["answer_id"], now),
                    )
                    repo._conn.execute(
                        "INSERT INTO manual_footnote_source_override_sources VALUES(?,?,?,?,?,?)",
                        (task["note_id"], ref_id, order, text, start, end),
                    )
        else:
            target = repo._conn.execute("SELECT raw_entry FROM reference_entries WHERE ref_id=?", (task["ref_id"],)).fetchone()
            if target is None or hashlib.sha256(target[0].encode("utf-8")).hexdigest() != answer["task_hash"]:
                raise ValueError("manual Parse identity target changed")
            if answer["action"] == "correct_identity":
                repo._conn.execute("INSERT INTO manual_reference_identity_overrides VALUES(?,?,?,?,?,?,?,?)", (task["ref_id"], answer["task_hash"], answer["title_present"], answer["title"], answer["doi_present"], answer["doi"], answer["answer_id"], now))
            elif answer["action"] not in {"keep_ambiguous", "skip_review"}:
                raise ValueError("manual Parse identity action is invalid")
        applied = repo._conn.execute("UPDATE tasks SET status='applied',applied_at=? WHERE task_id=? AND status='answered' AND generation=?", (now, task_id, task["generation"])).rowcount
        if applied != 1:
            raise RuntimeError("manual Parse review lifecycle changed")
        repo._conn.execute("INSERT INTO manual_parse_review_applications VALUES(?,?,?,?)", (task_id, answer["answer_id"], task["generation"], now))
        repo._conn.execute("UPDATE run SET updated_at=?", (now,))


def _manual_parse_review_target_view(repo, task: TaskRecord) -> JsonDict:
    """Expose only the immutable raw target of a manual Parse review."""
    payload = task.task_payload
    kind = payload.get("review_kind")
    target_hash = payload.get("target_sha256")
    parent = repo._conn.execute(
        "SELECT ref_id,note_id,scope FROM tasks WHERE task_id=?",
        (task.task_id,),
    ).fetchone()
    if parent is None:
        raise ValueError("manual Parse review task unavailable")
    if kind == "footnote_source_review":
        note_id = parent["note_id"]
        row = repo._conn.execute(
            "SELECT note_id,note_number,raw_note FROM footnote_notes WHERE note_id=?",
            (note_id,),
        ).fetchone()
        if row is None:
            raise ValueError("manual Parse review footnote target unavailable")
        return {
            "review_kind": kind,
            "target_sha256": target_hash,
            "note_id": row["note_id"],
            "note_number": row["note_number"],
            "raw_note": row["raw_note"],
        }
    if kind == "reference_identity_review":
        ref_id = parent["ref_id"]
        row = repo._conn.execute(
            "SELECT ref_id,ref_number,raw_entry,title,doi FROM reference_entries WHERE ref_id=?",
            (ref_id,),
        ).fetchone()
        if row is None:
            raise ValueError("manual Parse review identity target unavailable")
        return {
            "review_kind": kind,
            "target_sha256": target_hash,
            "ref_id": row["ref_id"],
            "ref_number": row["ref_number"],
            "raw_entry": row["raw_entry"],
            "title": row["title"],
            "doi": row["doi"],
        }
    if kind == "citation_reference_review":
        row = repo._conn.execute("SELECT * FROM unresolved_citations WHERE occurrence_id=?", (parent["scope"],)).fetchone()
        if row is None:
            raise ValueError("manual citation review target unavailable")
        candidates = list(repo._conn.execute("SELECT candidate_ref_id,candidate_claim_id,candidate_origin,candidate_score FROM task_manual_parse_review_candidates WHERE task_id=? ORDER BY candidate_order", (task.task_id,)))
        return {"review_kind": kind, "target_sha256": target_hash, "occurrence_id": row["occurrence_id"], "claim_id": row["claim_id"], "marker_raw": row["marker_raw"], "candidates": [{"id": x["candidate_ref_id"] or x["candidate_claim_id"], "origin": x["candidate_origin"], "score": x["candidate_score"]} for x in candidates]}
    if kind == "reference_claim_review":
        row = repo._conn.execute("SELECT ref_id,ref_number FROM operational_references WHERE ref_id=?", (parent["ref_id"],)).fetchone()
        raw_entry = manual_review_reference_text(repo._conn, parent["ref_id"])
        if row is None or raw_entry is None:
            raise ValueError("manual inverse citation review target unavailable")
        candidates = list(repo._conn.execute("SELECT candidate_ref_id,candidate_claim_id,candidate_origin,candidate_score FROM task_manual_parse_review_candidates WHERE task_id=? ORDER BY candidate_order", (task.task_id,)))
        return {"review_kind": kind, "target_sha256": target_hash, "ref_id": row["ref_id"], "ref_number": row["ref_number"], "raw_entry": raw_entry, "candidates": [{"id": x["candidate_ref_id"] or x["candidate_claim_id"], "origin": x["candidate_origin"], "score": x["candidate_score"]} for x in candidates]}
    raise ValueError("manual Parse review kind invalid")
