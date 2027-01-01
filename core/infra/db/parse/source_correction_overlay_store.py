#!/usr/bin/env python3
# core/infra/db/parse/source_correction_overlay_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository source-correction replay, projection and overlay (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import json
from typing import Any
from core.infra.db.task_storage import (
    normalize_task_payload,
    read_task_payload,
    replace_task_payload,
)
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def _supersede_source_correction_tasks(
    repo, *, correction_id: str, target_ref_id: str,
    current_ref_ids: set[str], child_ref_ids: list[str], origin_task_id: str | None, now: str,
) -> None:
    """Retire obsolete task identities and preserve mixed browser work."""
    from core.app.source_corrections.contracts import sha256_json
    rows = repo._conn.execute(
        """SELECT task.* FROM tasks task
               WHERE task.status IN ('pending','answered') AND (
                 task.ref_id=? OR task.task_id=? OR EXISTS (
                   SELECT 1 FROM task_browser_challenge_references browser
                   WHERE browser.task_id=task.task_id AND browser.ref_id=?
                 ) OR EXISTS (
                   SELECT 1 FROM task_manual_parse_review_candidates candidate
                   WHERE candidate.task_id=task.task_id AND candidate.candidate_ref_id=?
                 )
               ) ORDER BY task.task_id""",
        (target_ref_id, origin_task_id, target_ref_id, target_ref_id),
    ).fetchall()
    for row in rows:
        successor_id = None
        successor_ids = []
        if row["task_kind"] == "manual_parse_review":
            successor_ids = repo._source_correction_review_successors(
                row, correction_id=correction_id, target_ref_id=target_ref_id,
                current_ref_ids=current_ref_ids, child_ref_ids=child_ref_ids, now=now,
            )
            successor_id = successor_ids[0] if successor_ids else None
        if row["task_kind"] == "browser_challenge":
            payload = read_task_payload(repo._conn, repo._run_dir, row)
            references = [
                reference for reference in payload["references"]
                if reference["ref_id"] in current_ref_ids
            ]
            if references:
                successor_id = "challenge:correction:" + sha256_json({
                    "correction_id": correction_id, "prior_task_id": row["task_id"],
                })[:40]
                payload["references"] = references
                payload["candidate_urls"] = list(dict.fromkeys(
                    url for reference in references for url in reference["candidate_urls"]
                ))
                payload["status"] = "pending"
                payload.pop("last_error", None)
                repo._conn.execute(
                    """INSERT INTO tasks(
                             task_id,slot,ref_id,note_id,claim_id,scope,status,created_at,
                             answered_at,applied_at,task_kind,generation
                           ) VALUES(?, 'fetch', NULL, NULL, NULL, NULL, 'pending', ?, NULL, NULL, 'fetch', 0)""",
                    (successor_id, now),
                )
                successor = repo._conn.execute(
                    "SELECT * FROM tasks WHERE task_id=?", (successor_id,),
                ).fetchone()
                normalized = normalize_task_payload(repo._conn, repo._run_dir, successor, payload)
                replace_task_payload(repo._conn, successor_id, normalized)
                successor_ids.append(successor_id)
        repo._conn.execute(
            """UPDATE tasks SET status='cancelled',last_error_stage=NULL,last_error_type=NULL,
                   last_error_message=NULL,last_error_traceback=NULL WHERE task_id=?""",
            (row["task_id"],),
        )
        repo._conn.execute(
            """INSERT INTO source_correction_task_successors(
                     correction_id,prior_task_id,successor_task_id,prior_status,created_at
                   ) VALUES(?,?,?,?,?)""",
            (correction_id, row["task_id"], successor_id, row["status"], now),
        )
        for successor in successor_ids:
            repo._conn.execute(
                "INSERT INTO source_correction_task_successor_members VALUES(?,?,?)",
                (correction_id, row["task_id"], successor),
            )
        if row["task_kind"] == "browser_challenge" and row["status"] == "answered" and successor_id:
            repo._replay_source_correction_browser_answer(
                row, successor_id=successor_id, correction_id=correction_id, now=now,
            )


def _source_correction_review_successors(
    repo, row, *, correction_id: str, target_ref_id: str,
    current_ref_ids: set[str], child_ref_ids: list[str], now: str,
) -> list[str]:
    """Reissue only reviews whose original source inventory became stale."""
    from core.app.source_corrections.contracts import sha256_json
    payload = read_task_payload(repo._conn, repo._run_dir, row)
    kind = payload["review_kind"]
    targets = []
    if kind == "citation_reference_review":
        # A correction decision already resolved this particular occurrence.
        resolved = repo._conn.execute(
            """SELECT 1 FROM source_correction_occurrences o
                   JOIN source_correction_attribution_decisions d
                     ON d.correction_id=o.correction_id AND d.occurrence_id=o.occurrence_id
                   WHERE o.correction_id=? AND json_extract(o.evidence_json,'$.unresolved_occurrence_id')=?""",
            (correction_id, row["scope"]),
        ).fetchone()
        if not resolved:
            candidates = [item for item in payload["candidates"] if item["id"] in current_ref_ids]
            known = {item["id"] for item in candidates}
            candidates.extend({"id": ref_id, "origin": "source_correction", "score": 0.0}
                              for ref_id in child_ref_ids if ref_id not in known)
            if candidates:
                targets.append((row["scope"], candidates))
    elif kind == "reference_claim_review" and row["ref_id"] == target_ref_id:
        targets.extend((ref_id, payload["candidates"]) for ref_id in child_ref_ids)
    result = []
    for target_id, candidates in targets:
        successor_id = "parse-review-correction-" + sha256_json({
            "correction_id": correction_id, "prior_task_id": row["task_id"], "target_id": target_id,
        })[:32]
        kwargs, successor_payload = repo._prepare_manual_parse_review(
            task_id=successor_id, review_kind=kind, target_id=target_id,
            instructions=payload["instructions"], candidates=candidates,
        )
        repo._conn.execute(
            """INSERT INTO tasks(task_id,slot,ref_id,note_id,claim_id,scope,status,
                       created_at,answered_at,applied_at,task_kind,generation)
                   VALUES(?,'parse_review',?,?,?,?,'pending',?,NULL,NULL,'fetch',0)""",
            (successor_id, kwargs.get("ref_id"), kwargs.get("note_id"), kwargs.get("claim_id"), kwargs.get("scope"), now),
        )
        successor = repo._conn.execute("SELECT * FROM tasks WHERE task_id=?", (successor_id,)).fetchone()
        normalized = normalize_task_payload(repo._conn, repo._run_dir, successor, successor_payload)
        replace_task_payload(repo._conn, successor_id, normalized)
        result.append(successor_id)
    return result


def _insert_source_correction_attribution_batch(
    repo, *, correction_id: str, decisions: list[tuple[str, list[int], str | None]],
    actor_type: str, reason: str, authority_id: str | None,
    created_at: str, batch_id: str,
) -> None:
    repo._conn.execute(
        "INSERT INTO source_correction_attribution_batches VALUES(?,?,?,?,?,?)",
        (batch_id, correction_id, actor_type, reason, authority_id, created_at),
    )
    for occurrence_id, child_orders, matching_rule in decisions:
        if not child_orders:
            child = repo._conn.execute(
                "SELECT 1 FROM source_correction_occurrences WHERE correction_id=? AND occurrence_id=?",
                (correction_id, occurrence_id),
            ).fetchone()
            if child is None:
                raise RuntimeError("source correction attribution occurrence is unavailable")
            repo._conn.execute(
                """INSERT INTO source_correction_attribution_decisions(
                         batch_id,correction_id,occurrence_id,action,child_ref_id,matching_rule
                       ) VALUES(?,?,?,'leave_unresolved',NULL,?)""",
                (batch_id, correction_id, occurrence_id, matching_rule),
            )
            continue
        for child_order in child_orders:
            child = repo._conn.execute(
                "SELECT child_ref_id FROM source_correction_children WHERE correction_id=? AND child_order=?",
                (correction_id, child_order),
            ).fetchone()
            if child is None:
                raise RuntimeError("source correction attribution child is unavailable")
            repo._conn.execute(
                """INSERT INTO source_correction_attribution_decisions(
                         batch_id,correction_id,occurrence_id,action,child_ref_id,matching_rule
                       ) VALUES(?,?,?,'assign_child',?,?)""",
                (batch_id, correction_id, occurrence_id, child["child_ref_id"], matching_rule),
            )


def source_correction_projection(repo) -> list[JsonDict]:
    """Return immutable source correction evidence and current attribution state."""
    revisions = list(repo._conn.execute(
        "SELECT * FROM source_correction_revisions ORDER BY created_at,correction_id"
    ))
    result = []
    for revision in revisions:
        correction_id = revision["correction_id"]
        children = [dict(row) for row in repo._conn.execute(
            """SELECT c.child_order,c.child_ref_id,c.source_text,c.source_sha256,
                          c.text_origin,c.original_start,c.original_end,o.ref_number
                   FROM source_correction_children c JOIN operational_references o
                     ON o.ref_id=c.child_ref_id
                   WHERE c.correction_id=? ORDER BY c.child_order""",
            (correction_id,),
        )]
        occurrences = []
        for row in repo._conn.execute(
            """SELECT * FROM source_correction_occurrences
                   WHERE correction_id=? ORDER BY occurrence_order,occurrence_id""",
            (correction_id,),
        ):
            occurrence = dict(row)
            occurrence["evidence"] = json.loads(occurrence.pop("evidence_json"))
            latest_batch = repo._conn.execute(
                """SELECT batch_id FROM source_correction_attribution_decisions
                       WHERE correction_id=? AND occurrence_id=?
                       ORDER BY decision_id DESC LIMIT 1""",
                (correction_id, occurrence["occurrence_id"]),
            ).fetchone()
            if latest_batch is None:
                occurrence["attribution"] = {
                    "action": "needs_confirmation", "child_ref_ids": [],
                    "actor_type": None, "matching_rule": None,
                }
            else:
                batch = repo._conn.execute(
                    "SELECT actor_type,reason,authority_id,created_at FROM source_correction_attribution_batches WHERE batch_id=?",
                    (latest_batch["batch_id"],),
                ).fetchone()
                rows = [dict(row) for row in repo._conn.execute(
                    """SELECT action,child_ref_id,matching_rule
                           FROM source_correction_attribution_decisions
                           WHERE batch_id=? AND correction_id=? AND occurrence_id=?
                           ORDER BY decision_id""",
                    (latest_batch["batch_id"], correction_id, occurrence["occurrence_id"]),
                )]
                action = "leave_unresolved" if any(
                    row["action"] == "leave_unresolved" for row in rows
                ) else "assign_children"
                occurrence["attribution"] = {
                    "action": action,
                    "child_ref_ids": [row["child_ref_id"] for row in rows if row["action"] == "assign_child"],
                    "matching_rules": [row["matching_rule"] for row in rows if row["matching_rule"]],
                    **dict(batch),
                }
            occurrences.append(occurrence)
        request = repo._conn.execute(
            "SELECT producer_class,producer_identity,authority_id,channel_id,parent_import_id,parent_base_sha256 FROM source_correction_requests WHERE request_id=?",
            (revision["request_id"],),
        ).fetchone()
        result.append({
            **dict(revision),
            "children": children,
            "occurrences": occurrences,
            "submission_provenance": dict(request) if request is not None else None,
        })
    return result


def source_correction_audit_payload(repo) -> JsonDict:
    """Return every correction fact, including superseded decisions, for sealing."""
    tables = (
        ("source_correction_requests", "request_id"),
        ("source_correction_revisions", "correction_id"),
        ("source_correction_children", "correction_id,child_order"),
        ("source_correction_occurrences", "correction_id,occurrence_order,occurrence_id"),
        ("source_correction_attribution_batches", "batch_id"),
        ("source_correction_attribution_decisions", "decision_id"),
        ("source_correction_pair_revisions", "correction_id,claim_id,ref_id,scope"),
        ("source_correction_task_successors", "correction_id,prior_task_id"),
        ("source_correction_task_successor_members", "correction_id,prior_task_id,successor_task_id"),
        ("source_correction_answer_replays", "correction_id,prior_task_id,successor_task_id"),
        ("source_correction_parent_imports", "import_id"),
        ("source_correction_imported_dispatch_events", "event_id"),
        ("source_correction_imported_pairs", "import_id,claim_id,ref_id,scope,input_generation"),
    )
    result = {
        table: [dict(row) for row in repo._conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]
        for table, order in tables
    }
    result["source_correction_work"] = [dict(row) for row in repo._conn.execute(
        "SELECT correction_id,resume_phase,created_at FROM source_correction_work ORDER BY correction_id"
    )]
    return result


def source_correction_work(repo, *, state: str | None = None) -> list[JsonDict]:
    if state is not None and state not in {"pending", "scheduled", "published", "failed"}:
        raise ValueError("source correction work state is invalid")
    query = "SELECT * FROM source_correction_work"
    parameters = ()
    if state is not None:
        query += " WHERE state=?"
        parameters = (state,)
    return [dict(row) for row in repo._conn.execute(query + " ORDER BY created_at,correction_id", parameters)]


def set_source_correction_work_state(repo, correction_id: str, *, expected: str, state: str) -> bool:
    if (expected, state) not in {("pending", "scheduled"), ("scheduled", "published"), ("scheduled", "failed")}:
        raise ValueError("source correction work transition is invalid")
    with repo._write_transaction():
        result = repo._conn.execute(
            "UPDATE source_correction_work SET state=?,updated_at=? WHERE correction_id=? AND state=?",
            (state, _now(), correction_id, expected),
        )
        return result.rowcount == 1


def _apply_source_correction_overlay(repo, payload: JsonDict) -> JsonDict:
    corrections = repo.source_correction_projection()
    if not corrections:
        payload["source_corrections"] = []
        payload["source_correction_unresolved"] = []
        return payload

    current_by_target: dict[str, JsonDict] = {}
    for correction in corrections:
        current_by_target[correction["target_ref_id"]] = correction
    child_by_id = {
        child["child_ref_id"]: child
        for correction in corrections for child in correction["children"]
    }
    reference_by_id = {row.get("id"): dict(row) for row in payload.get("references", ())}
    operational_by_id = {
        row["ref_id"]: dict(row)
        for row in repo._conn.execute("SELECT ref_id,ref_number,parse_ref_id,source_correction_id FROM operational_references")
    }
    children_by_correction = {
        row["correction_id"]: row["children"] for row in corrections
    }

    def project_reference(ref_id: str, active: frozenset[str] = frozenset()):
        correction = current_by_target.get(ref_id)
        if correction is None:
            existing = reference_by_id.get(ref_id)
            if existing is not None:
                return [existing]
            child = child_by_id.get(ref_id)
            if child is None:
                return []
            from core.app.source_corrections.contracts import parse_corrected_source
            op = operational_by_id.get(ref_id)
            projected = parse_corrected_source(
                child["source_text"], ref_id=ref_id, ref_number=child["ref_number"],
            )
            projected["_source_correction"] = {
                    "correction_id": op["source_correction_id"] if op else None,
                    "parent_ref_id": next((r["target_ref_id"] for r in corrections if ref_id in {c["child_ref_id"] for c in r["children"]}), None),
                    "child_order": child["child_order"],
                    "text_origin": child["text_origin"],
            }
            return [projected]
        if correction["correction_id"] in active:
            raise RuntimeError("source correction projection contains a cycle")
        next_active = active | {correction["correction_id"]}
        projected = []
        for child in children_by_correction.get(correction["correction_id"], ()):
            projected.extend(project_reference(child["child_ref_id"], next_active))
        return projected

    projected_references = []
    for reference in payload.get("references", ()):
        projected_references.extend(project_reference(reference.get("id")))
    payload["references"] = projected_references

    child_numbers = {child["child_ref_id"]: child["ref_number"] for correction in corrections for child in correction["children"]}
    from core.app.source_corrections.contracts import source_correction_occurrences

    unresolved: list[JsonDict] = []

    def project_occurrence(
        edge: JsonDict, correction: JsonDict, occurrence: JsonDict | None,
    ) -> list[JsonDict]:
        role = occurrence["role"] if occurrence else "unresolved_citation"
        occurrence_id = occurrence.get("occurrence_id") if occurrence else None
        attribution = occurrence.get("attribution") if occurrence else None
        child_ids = (
            list(attribution.get("child_ref_ids") or ())
            if attribution and attribution.get("action") == "assign_children"
            else []
        )
        if not child_ids:
            unresolved.append({
                "correction_id": correction["correction_id"],
                "occurrence_id": occurrence_id,
                "target_ref_id": correction["target_ref_id"],
                "claim_id": edge.get("claim_id"),
                "role": role,
                "marker_raw": edge.get("marker_raw"),
                "status": (
                    "left_unresolved"
                    if attribution and attribution.get("action") == "leave_unresolved"
                    else "needs_confirmation"
                ),
                "candidate_ref_ids": [item["child_ref_id"] for item in correction["children"]],
                "reason": (
                    "Operator left this citation occurrence unresolved."
                    if attribution and attribution.get("action") == "leave_unresolved"
                    else "No child has a confirmed attribution for this citation occurrence."
                ),
            })
            return []

        projected = []
        for child_ref_id in child_ids:
            child_ref = {
                "claim_id": edge.get("claim_id"),
                "ref_id": child_ref_id,
                "ref_number": child_numbers[child_ref_id],
                "marker_raw": edge.get("marker_raw"),
                "provenance": "link_silent_resolved" if role == "link_silent" else "manual_source_correction",
                "source_correction_id": correction["correction_id"],
                "original_ref_id": correction["target_ref_id"],
                "original_ref_number": edge.get("ref_number"),
                "citation_role": role,
                "source_correction_occurrence_id": occurrence_id,
            }
            if role in {"link_silent", "table_citation"}:
                child_ref["claim_id"] = None
            projected.append(child_ref)
        return projected

    # Apply revisions in order so a correction of an earlier child operates
    # on the already-projected occurrence and keeps every generation linked.
    for correction in corrections:
        target_ref_id = correction["target_ref_id"]
        captured = {
            row["occurrence_id"]: row for row in correction["occurrences"]
        }
        current_occurrences = source_correction_occurrences(payload, target_ref_id)
        citation_occurrences = iter(
            row for row in current_occurrences
            if row["role"] != "table_citation"
        )
        table_occurrences = iter(
            row for row in current_occurrences
            if row["role"] == "table_citation"
        )

        rewritten = []
        for edge in payload.get("citations", ()):
            candidate_refs = edge.get("candidate_ref_ids") or ()
            if edge.get("ref_id") != target_ref_id and target_ref_id not in candidate_refs:
                rewritten.append(edge)
                continue
            role = (
                "unresolved_citation" if target_ref_id in candidate_refs and not edge.get("ref_id") else
                "link_silent" if edge.get("claim_id") is None else
                "claim_citation"
            )
            # ``source_correction_occurrences`` scans citation edges in this
            # same stable order.  Match by position in that complete
            # occurrence stream instead of role/claim/marker heuristics;
            # identical markers in one scope are still separate evidence.
            current = next(citation_occurrences, None)
            if current is not None and current["role"] != role:
                raise RuntimeError(
                    "source correction citation occurrence order changed"
                )
            stored = captured.get(current["occurrence_id"]) if current else None
            rewritten.extend(project_occurrence(edge, correction, stored))
        payload["citations"] = rewritten

        table_rows = []
        for edge in payload.get("table_only_citations", ()):
            if edge.get("ref_id") != target_ref_id:
                table_rows.append(edge)
                continue
            current = next(table_occurrences, None)
            stored = captured.get(current["occurrence_id"]) if current else None
            table_rows.extend(project_occurrence(edge, correction, stored))
        payload["table_only_citations"] = table_rows

    payload["source_corrections"] = corrections
    payload["source_correction_unresolved"] = unresolved
    return payload
