#!/usr/bin/env python3
# core/infra/db/parse/source_correction_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository source-correction requests and their application (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any
from core.infra.db.value_contracts import _validate_identifier
from core.infra.db.repository_helpers import _now

JsonDict = dict[str, Any]


def _source_correction_target(repo, target_ref_id: str) -> JsonDict:
    from core.app.source_corrections.contracts import (
        source_correction_occurrences,
        source_correction_snapshot,
        sha256_json,
    )

    payload = repo.effective_parse_payload()
    references = {row.get("id"): row for row in payload.get("references", ())}
    target = references.get(target_ref_id)
    if target is None:
        raise ValueError("source correction target is unavailable in the current revision")
    operational = repo._conn.execute(
        "SELECT parse_ref_id,source_correction_id FROM operational_references WHERE ref_id=?",
        (target_ref_id,),
    ).fetchone()
    if operational is None:
        raise RuntimeError("source correction target has no operational provenance")
    source_text = target.get("raw_entry")
    if type(source_text) is not str or not source_text.strip() or "\0" in source_text:
        raise ValueError("source correction target has no editable reference text")
    occurrences = source_correction_occurrences(payload, target_ref_id)
    snapshot = source_correction_snapshot(
        run_id=repo.get_run().run_id,
        target_ref_id=target_ref_id,
        target_text=source_text,
        parent_revision_id=operational["source_correction_id"],
        occurrences=occurrences,
    )
    root_ref = repo._conn.execute(
        "SELECT raw_entry FROM reference_entries WHERE ref_id=?",
        (operational["parse_ref_id"],),
    ).fetchone()
    if root_ref is None:
        raise RuntimeError("source correction original Parse reference is unavailable")
    return {
        "target_ref_id": target_ref_id,
        "target_text": source_text,
        "target_sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
        "base_sha256": sha256_json(snapshot),
        "snapshot": snapshot,
        "occurrences": occurrences,
        "original_ref_id": operational["parse_ref_id"],
        "original_text": root_ref["raw_entry"],
        "parent_revision_id": operational["source_correction_id"],
    }


def source_correction_target(repo, target_ref_id: str) -> JsonDict:
    """Return the current, hash-bound editable source and occurrence list."""
    return repo._source_correction_target(
        _validate_identifier("target_ref_id", target_ref_id)
    )


def create_source_correction_request(
    repo,
    *,
    target_ref_id: str,
    base_sha256: str,
    source_texts: list[str],
    attributions: list[JsonDict] | None = None,
    origin_kind: str = "source_inventory",
    origin_task_id: str | None = None,
    request_id: str | None = None,
    channel_id: str,
    producer_class: str,
    producer_identity: str,
    authority_id: str | None = None,
    parent_import_id: str | None = None,
    parent_base_sha256: str | None = None,
) -> JsonDict:
    """Persist one whole source correction request without applying it."""
    from core.app.source_corrections.contracts import (
        normalize_source_texts,
        origin_context,
        sha256_json,
    )

    texts = normalize_source_texts(source_texts)
    origin_kind, origin_task_id = origin_context(origin_kind, origin_task_id)
    if type(base_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", base_sha256) is None:
        raise ValueError("source correction target hash is invalid")
    if type(channel_id) is not str or re.fullmatch(r"[0-9a-f]{64}", channel_id) is None:
        raise ValueError("source correction channel identity is invalid")
    if producer_class not in {"authority_authenticated_operator", "local_operator_unattested"}:
        raise ValueError("source correction producer class is invalid")
    if type(producer_identity) is not str or not producer_identity.strip() or "\0" in producer_identity:
        raise ValueError("source correction producer identity is invalid")
    if authority_id is not None and (
        type(authority_id) is not str or not authority_id.strip() or "\0" in authority_id
    ):
        raise ValueError("source correction authority identity is invalid")
    if (parent_import_id is None) != (parent_base_sha256 is None):
        raise ValueError("source correction parent binding is incomplete")
    if parent_import_id is not None and (
        re.fullmatch(r"[0-9a-f]{64}", str(parent_import_id)) is None
        or re.fullmatch(r"[0-9a-f]{64}", str(parent_base_sha256)) is None
    ):
        raise ValueError("source correction parent binding is invalid")
    decisions = [] if attributions is None else attributions
    if type(decisions) is not list:
        raise ValueError("source correction attribution choices must be a list")
    normalized_decisions = []
    seen_occurrences: set[str] = set()
    for item in decisions:
        if type(item) is not dict or set(item) != {"occurrence_id", "child_orders"}:
            raise ValueError("source correction attribution choice has invalid shape")
        occurrence_id = item["occurrence_id"]
        child_orders = item["child_orders"]
        if (
            type(occurrence_id) is not str
            or re.fullmatch(r"[0-9a-f]{64}", occurrence_id) is None
            or occurrence_id in seen_occurrences
            or type(child_orders) is not list
            or any(type(order) is not int or not 0 <= order < len(texts) for order in child_orders)
            or len(set(child_orders)) != len(child_orders)
        ):
            raise ValueError("source correction attribution choice is invalid or stale")
        normalized_decisions.append({
            "occurrence_id": occurrence_id,
            "child_orders": sorted(child_orders),
        })
        seen_occurrences.add(occurrence_id)
    normalized_decisions.sort(key=lambda row: row["occurrence_id"])

    request_id = uuid.uuid4().hex if request_id is None else request_id
    if type(request_id) is not str or re.fullmatch(r"[0-9a-f]{32}", request_id) is None:
        raise ValueError("source correction request identity is invalid")
    target_ref_id = _validate_identifier("target_ref_id", target_ref_id)
    now = _now()
    with repo._write_transaction():
        existing = repo._conn.execute(
            "SELECT * FROM source_correction_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()
        if existing is not None:
            occurrence_count = None
            if existing["correction_id"] is not None:
                occurrence_count = int(repo._conn.execute(
                    "SELECT COUNT(*) FROM source_correction_occurrences WHERE correction_id=?",
                    (existing["correction_id"],),
                ).fetchone()[0])
            else:
                try:
                    current_target = repo._source_correction_target(target_ref_id)
                    if current_target["base_sha256"] == base_sha256:
                        occurrence_count = len(current_target["occurrences"])
                except ValueError:
                    pass
            expected = {
                "target_ref_id": target_ref_id,
                "base_sha256": base_sha256,
                "children_json": json.dumps(texts, ensure_ascii=False, separators=(",", ":")),
                "attributions_json": json.dumps(normalized_decisions, ensure_ascii=False, separators=(",", ":")),
                "origin_kind": origin_kind,
                "origin_task_id": origin_task_id,
                "producer_class": producer_class,
                "producer_identity": producer_identity,
                "authority_id": authority_id,
                "parent_import_id": parent_import_id,
                "parent_base_sha256": parent_base_sha256,
            }
            if any(existing[key] != value for key, value in expected.items()):
                raise ValueError("source correction request identity was reused with different contents")
            if existing["channel_id"] != channel_id and repo.get_run().status != "completed":
                # A retry is transport history, not a change to the already
                # sealed scientific inputs. It is still in the full signed
                # database checkpoint and copied into derived revisions.
                repo._conn.execute(
                    "INSERT OR IGNORE INTO source_correction_request_retries VALUES(?,?,?)",
                    (request_id, channel_id, now),
                )
            return {
                "request_id": request_id,
                "target_ref_id": target_ref_id,
                "source_count": len(texts),
                "occurrence_count": occurrence_count,
                "assigned_count": len(normalized_decisions),
                "status": existing["status"],
                "correction_id": existing["correction_id"],
                "error": existing["error"],
                "idempotent_replay": True,
                "base_sha256": existing["base_sha256"],
            }
        run = repo.get_run()
        if run.status not in {"active", "paused", "interrupted"}:
            raise ValueError("completed runs require a derived source-correction revision")
        if parent_import_id is not None and repo._conn.execute(
            "SELECT 1 FROM source_correction_parent_imports WHERE import_id=? AND parent_run_id=?",
            (parent_import_id, run.parent_run_id),
        ).fetchone() is None:
            raise ValueError("source correction parent import is unavailable")
        target = repo._source_correction_target(target_ref_id)
        if target["base_sha256"] != base_sha256:
            raise ValueError("source correction target changed; reload the source before applying")
        occurrence_ids = {row["occurrence_id"] for row in target["occurrences"]}
        if any(row["occurrence_id"] not in occurrence_ids for row in normalized_decisions):
            raise ValueError("source correction attribution choice is invalid or stale")
        repo._validate_source_correction_origin(
            target_ref_id, origin_kind, origin_task_id,
        )
        repo._conn.execute(
            """INSERT INTO source_correction_requests(
                     request_id,target_ref_id,base_sha256,children_json,attributions_json,
                     origin_kind,origin_task_id,channel_id,producer_class,producer_identity,
                     authority_id,parent_import_id,parent_base_sha256,status,correction_id,error,created_at,applied_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',NULL,NULL,?,NULL)""",
            (
                request_id, target_ref_id, base_sha256,
                json.dumps(texts, ensure_ascii=False, separators=(",", ":")),
                json.dumps(normalized_decisions, ensure_ascii=False, separators=(",", ":")),
                origin_kind, origin_task_id, channel_id, producer_class,
                producer_identity, authority_id, parent_import_id, parent_base_sha256, now,
            ),
        )
        repo._conn.execute("UPDATE run SET updated_at=?", (now,))
    return {
        "request_id": request_id,
        "target_ref_id": target_ref_id,
        "source_count": len(texts),
        "occurrence_count": len(target["occurrences"]),
        "assigned_count": len(normalized_decisions),
        "status": "pending",
        "base_sha256": sha256_json(target["snapshot"]),
    }


def _validate_source_correction_origin(
    repo, target_ref_id: str, origin_kind: str, origin_task_id: str | None,
) -> None:
    from core.app.source_corrections.contracts import origin_context

    origin_context(origin_kind, origin_task_id)
    if origin_kind == "source_inventory":
        if origin_task_id is not None:
            raise ValueError("source inventory correction cannot carry a review task")
        return
    if origin_task_id is None:
        raise ValueError("orphan correction requires its source review task")
    task = repo._conn.execute(
        "SELECT task_kind,ref_id,scope,status FROM tasks WHERE task_id=?",
        (origin_task_id,),
    ).fetchone()
    if task is None or task["task_kind"] != "manual_parse_review" or task["status"] not in {"pending", "answered"}:
        raise ValueError("source correction origin review task is unavailable")
    detail = repo._conn.execute(
        "SELECT review_kind FROM task_manual_parse_review_details WHERE task_id=?",
        (origin_task_id,),
    ).fetchone()
    if detail is None:
        raise ValueError("source correction origin review detail is unavailable")
    if origin_kind == "orphan_reference_claim_review":
        if detail["review_kind"] != "reference_claim_review" or task["ref_id"] != target_ref_id:
            raise ValueError("source correction origin does not match this reference")
    else:
        if detail["review_kind"] != "citation_reference_review":
            raise ValueError("source correction origin does not match a citation review")
        # The operator can deliberately pick any current source here.
        # Selection as a correction target does not adjudicate the citation.
        if repo.get_effective_reference(target_ref_id) is None:
            raise ValueError("source correction target is not in the current inventory")


def list_source_correction_requests(repo, *, status: str | None = None) -> list[JsonDict]:
    where = "" if status is None else " WHERE status=?"
    params = () if status is None else (status,)
    return [dict(row) for row in repo._conn.execute(
        "SELECT * FROM source_correction_requests" + where + " ORDER BY created_at,request_id",
        params,
    )]


def apply_source_correction_request(repo, request_id: str) -> JsonDict:
    """Atomically apply one current request as an immutable correction revision."""
    from core.app.source_corrections.contracts import (
        citation_groups,
        correction_text_provenance,
        deterministic_child_match,
        normalize_source_texts,
        sha256_json,
    )

    request_id = _validate_identifier("request_id", request_id)
    now = _now()
    with repo._write_transaction():
        request = repo._conn.execute(
            "SELECT * FROM source_correction_requests WHERE request_id=?",
            (request_id,),
        ).fetchone()
        if request is None:
            raise ValueError("source correction request is unavailable")
        if request["status"] == "applied":
            correction_id = request["correction_id"]
            children = [row[0] for row in repo._conn.execute(
                "SELECT child_ref_id FROM source_correction_children WHERE correction_id=? ORDER BY child_order",
                (correction_id,),
            )]
            occurrence_count = int(repo._conn.execute(
                "SELECT COUNT(*) FROM source_correction_occurrences WHERE correction_id=?",
                (correction_id,),
            ).fetchone()[0])
            unresolved_count = int(repo._conn.execute(
                """SELECT COUNT(*) FROM source_correction_occurrences o
                       WHERE o.correction_id=? AND NOT EXISTS(
                         SELECT 1 FROM source_correction_attribution_decisions d
                         WHERE d.correction_id=o.correction_id AND d.occurrence_id=o.occurrence_id
                       )""",
                (correction_id,),
            ).fetchone()[0])
            return {
                "request_id": request_id,
                "correction_id": correction_id,
                "target_ref_id": request["target_ref_id"],
                "child_ref_ids": children,
                "occurrence_count": occurrence_count,
                "ambiguous_count": unresolved_count,
                "status": "applied",
                "idempotent_replay": True,
            }
        if request["status"] in {"stale", "failed"}:
            return {
                "request_id": request_id,
                "status": request["status"],
                "error": request["error"],
            }
        if request["status"] != "pending":
            raise ValueError("source correction request is not pending")
        try:
            target = repo._source_correction_target(request["target_ref_id"])
        except ValueError as exc:
            if "source correction target is unavailable in the current revision" not in str(exc):
                raise
            message = "source correction request is stale because its target is no longer current"
            repo._conn.execute(
                "UPDATE source_correction_requests SET status='stale',error=? WHERE request_id=? AND status='pending'",
                (message, request_id),
            )
            return {"request_id": request_id, "status": "stale", "error": message}
        if target["base_sha256"] != request["base_sha256"]:
            message = "source correction request is stale because its target or occurrence set changed"
            repo._conn.execute(
                "UPDATE source_correction_requests SET status='stale',error=? WHERE request_id=? AND status='pending'",
                (message, request_id),
            )
            return {"request_id": request_id, "status": "stale", "error": message}

        before_groups = citation_groups(repo.effective_parse_payload())
        texts = normalize_source_texts(json.loads(request["children_json"]))
        attributions = json.loads(request["attributions_json"])
        correction_id = "scorr-" + request_id
        occurrence_snapshot_sha256 = sha256_json(target["occurrences"])
        repo._conn.execute(
            """INSERT INTO source_correction_revisions(
                     correction_id,request_id,target_ref_id,parent_revision_id,original_ref_id,
                     original_target_text,original_target_sha256,origin_kind,origin_task_id,
                     occurrence_snapshot_sha256,created_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                correction_id, request_id, request["target_ref_id"],
                target["parent_revision_id"], target["original_ref_id"],
                target["target_text"], target["target_sha256"],
                request["origin_kind"], request["origin_task_id"],
                occurrence_snapshot_sha256, now,
            ),
        )
        parse_ref_id = target["original_ref_id"]
        next_ref_number = int(repo._conn.execute(
            "SELECT COALESCE(MAX(ref_number),0)+1 FROM operational_references"
        ).fetchone()[0])
        spans = [correction_text_provenance(target["target_text"], text) for text in texts]
        occupied: list[tuple[int, int]] = []
        for index, (_kind, start, end) in enumerate(spans):
            if start is None or end is None:
                continue
            if any(start < prior_end and prior_start < end for prior_start, prior_end in occupied):
                spans[index] = ("manual", None, None)
            else:
                occupied.append((start, end))
        child_refs = []
        for order, source_text in enumerate(texts):
            child_ref_id = f"source-correction-{request_id}-{order + 1}"
            child_refs.append(child_ref_id)
            repo._conn.execute(
                """INSERT INTO operational_references(
                         ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,
                         source_correction_id,created_at
                       ) VALUES(?,?, 'manual_source_correction', ?,NULL,NULL,?,?)""",
                (child_ref_id, next_ref_number + order, parse_ref_id, correction_id, now),
            )
            text_origin, original_start, original_end = spans[order]
            repo._conn.execute(
                """INSERT INTO source_correction_children(
                         correction_id,child_order,child_ref_id,source_text,source_sha256,
                         text_origin,original_start,original_end
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    correction_id, order, child_ref_id, source_text,
                    hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                    text_origin, original_start, original_end,
                ),
            )
        occurrence_ids = {row["occurrence_id"] for row in target["occurrences"]}
        decisions_by_occurrence: dict[str, list[int]] = {}
        for item in attributions:
            if type(item) is not dict or set(item) != {"occurrence_id", "child_orders"}:
                raise RuntimeError("stored source correction attribution is malformed")
            occurrence_id, child_orders = item["occurrence_id"], item["child_orders"]
            if (
                occurrence_id not in occurrence_ids
                or occurrence_id in decisions_by_occurrence
                or type(child_orders) is not list
                or any(type(order) is not int or not 0 <= order < len(child_refs) for order in child_orders)
                or len(set(child_orders)) != len(child_orders)
            ):
                raise RuntimeError("stored source correction attribution is stale")
            decisions_by_occurrence[occurrence_id] = child_orders

        for occurrence in target["occurrences"]:
            repo._conn.execute(
                """INSERT INTO source_correction_occurrences(
                         correction_id,occurrence_id,target_ref_id,role,claim_id,marker_raw,
                         claim_scope,marker_group_index,marker_start,marker_end,occurrence_order,evidence_json
                       ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    correction_id, occurrence["occurrence_id"], request["target_ref_id"],
                    occurrence["role"], occurrence["claim_id"], occurrence["marker_raw"],
                    occurrence["claim_scope"], occurrence["marker_group_index"],
                    occurrence["marker_start"], occurrence["marker_end"],
                    occurrence["occurrence_order"],
                    json.dumps(occurrence["evidence"], ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                ),
            )

        engine_decisions: list[tuple[str, int, str]] = []
        for occurrence in target["occurrences"]:
            occurrence_id = occurrence["occurrence_id"]
            if occurrence_id in decisions_by_occurrence:
                continue
            child_order, rule = deterministic_child_match(occurrence, texts)
            if child_order is not None:
                engine_decisions.append((occurrence_id, child_order, rule))
        if attributions:
            repo._insert_source_correction_attribution_batch(
                correction_id=correction_id,
                decisions=[
                    (row["occurrence_id"], row["child_orders"], None)
                    for row in attributions
                ],
                actor_type="user",
                reason="Operator confirmed source attribution choices during correction.",
                authority_id=request["authority_id"],
                created_at=now,
                batch_id="scorr-user-" + request_id,
            )
        if engine_decisions:
            repo._insert_source_correction_attribution_batch(
                correction_id=correction_id,
                decisions=[(occurrence_id, [child_order], rule)
                           for occurrence_id, child_order, rule in engine_decisions],
                actor_type="engine",
                reason="One child uniquely matched an explicit identifier in the citation marker.",
                authority_id=None,
                created_at=now,
                batch_id="scorr-engine-" + request_id,
            )
        repo._conn.execute(
            "UPDATE source_correction_requests SET status='applied',correction_id=?,applied_at=? WHERE request_id=? AND status='pending'",
            (correction_id, now, request_id),
        )
        repo._conn.execute(
            """INSERT INTO source_correction_work(
                     correction_id,resume_phase,state,created_at,updated_at
                   ) VALUES(?,?,'pending',?,?)""",
            (correction_id, repo.get_run().phase, now, now),
        )
        effective = repo.effective_parse_payload()
        repo._supersede_source_correction_tasks(
            correction_id=correction_id, target_ref_id=request["target_ref_id"],
            current_ref_ids={row["id"] for row in effective.get("references", ())},
            child_ref_ids=child_refs, origin_task_id=request["origin_task_id"], now=now,
        )
        after_groups = citation_groups(effective)
        affected_claims = {
            occurrence["claim_id"] for occurrence in target["occurrences"]
            if occurrence.get("claim_id") is not None
            and before_groups.get(occurrence["claim_id"], []) != after_groups.get(occurrence["claim_id"], [])
        }
        current_pairs = {
            (row.get("claim_id"), row.get("ref_id"))
            for row in effective.get("citations", ())
            if row.get("claim_id") and row.get("ref_id")
        }
        for state in repo.verification_pair_state_payloads():
            identity = (state["claim_id"], state["ref_id"])
            if state["claim_id"] not in affected_claims or identity not in current_pairs:
                continue
            generation = sha256_json({
                "schema": "callimachus.correction-pair-input.v1",
                "correction_id": correction_id,
                "claim_id": state["claim_id"], "ref_id": state["ref_id"],
                "scope": state["scope"], "prior_generation": state["input_generation"],
                "citation_group": after_groups.get(state["claim_id"], []),
            })
            repo._conn.execute(
                """INSERT INTO source_correction_pair_revisions(
                         correction_id,claim_id,ref_id,scope,prior_generation,
                         input_generation,prior_status,created_at
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                (correction_id, state["claim_id"], state["ref_id"], state["scope"],
                 state["input_generation"], generation, state["status"], now),
            )
            repo._advance_verification_pair_generation(
                claim_id=state["claim_id"], ref_id=state["ref_id"], scope=state["scope"],
                expected_generation=state["input_generation"], input_generation=generation,
                correction_id=correction_id, now=now,
            )
            repo._conn.execute(
                """UPDATE tasks SET status='cancelled'
                       WHERE slot='verify' AND task_kind='claim_evidence'
                         AND claim_id=? AND ref_id=? AND COALESCE(scope,'')=?
                         AND status IN ('pending','answered') AND task_id IN (
                           SELECT task_id FROM task_claim_evidence_details WHERE input_generation=?
                         )""",
                (state["claim_id"], state["ref_id"], state["scope"], state["input_generation"]),
            )
        repo._conn.execute(
            """UPDATE tasks SET status='cancelled'
                   WHERE slot='verify' AND task_kind='claim_evidence' AND ref_id=?
                     AND status IN ('pending','answered')""",
            (request["target_ref_id"],),
        )
        repo._conn.execute("UPDATE run SET updated_at=?", (now,))
    return {
        "request_id": request_id,
        "correction_id": correction_id,
        "target_ref_id": target["target_ref_id"],
        "child_ref_ids": child_refs,
        "occurrence_count": len(target["occurrences"]),
        "ambiguous_count": max(0, len(target["occurrences"]) - len(attributions) - len(engine_decisions)),
        "status": "applied",
    }
