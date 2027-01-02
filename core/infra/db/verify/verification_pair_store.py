#!/usr/bin/env python3
# core/infra/db/verify/verification_pair_store.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only

"""RunRepository verification pair state and projections (bodies moved from repository.py).

RunRepository keeps a delegator with the identical signature for every function
here; the first argument `repo` is the RunRepository the method was called on.
"""

from __future__ import annotations

from functools import wraps
from typing import Any
from core.infra.db.connection import read_snapshot
from core.infra.db.unit_progress_storage import list_completions as _list_integrity_unit_completions
from core.infra.db.value_contracts import _clean_text, _validate_identifier
from core.infra.db.repository_helpers import _identifier_batches, _now, _validated_ref_ids

JsonDict = dict[str, Any]


def ensure_verification_pair(
    repo, *, claim_id: str, ref_id: str, scope: str, input_generation: str = "",
) -> None:
    """Create the mutable OPEN state for a jury pair if it is absent."""
    from ..llm_dispatches import require_input_generation
    require_input_generation(input_generation)
    claim_id = _validate_identifier("claim_id", claim_id)
    ref_id = _validate_identifier("ref_id", ref_id)
    now = _now()
    with repo._conn:
        repo._conn.execute(
            """
                INSERT INTO verification_pair_state(
                  claim_id, ref_id, scope, input_generation, status, opened_at
                ) VALUES(?, ?, ?, ?, 'open', ?)
                ON CONFLICT(claim_id, ref_id, scope) DO NOTHING
                """,
            (claim_id, ref_id, _clean_text(scope) or "", input_generation, now),
        )
        state = repo.get_verification_pair_state(claim_id=claim_id, ref_id=ref_id, scope=_clean_text(scope) or "")
        if state is None or state["input_generation"] != input_generation:
            raise ValueError("verification input generation is no longer current")


def advance_verification_pair_generation(
    repo, *, claim_id: str, ref_id: str, scope: str,
    expected_generation: str, input_generation: str, correction_id: str,
) -> bool:
    """Reopen a pair by CAS while preserving its prior generation's facts."""
    from ..llm_dispatches import require_input_generation
    require_input_generation(expected_generation)
    require_input_generation(input_generation)
    if not input_generation or input_generation == expected_generation:
        raise ValueError("new verification generation must differ from the prior generation")
    correction_id = _validate_identifier("correction_id", correction_id)
    now = _now()
    with repo._write_transaction():
        return repo._advance_verification_pair_generation(
            claim_id=claim_id, ref_id=ref_id, scope=scope,
            expected_generation=expected_generation, input_generation=input_generation,
            correction_id=correction_id, now=now,
        )


def _advance_verification_pair_generation(
    repo, *, claim_id: str, ref_id: str, scope: str, expected_generation: str,
    input_generation: str, correction_id: str, now: str,
) -> bool:
    state = repo.get_verification_pair_state(claim_id=claim_id, ref_id=ref_id, scope=scope)
    if state is None:
        raise ValueError("verification pair is unavailable")
    if state["input_generation"] == input_generation:
        return False
    if state["input_generation"] != expected_generation:
        raise ValueError("verification input generation changed")
    updated = repo._conn.execute(
        """UPDATE verification_pair_state
               SET input_generation=?,status='open',terminal_outcome=NULL,
                   terminal_cause=NULL,winner_call_id=NULL,opened_at=?,terminal_at=NULL,
                   active_elapsed_ms=0
               WHERE claim_id=? AND ref_id=? AND scope=? AND input_generation=?""",
        (input_generation, now, claim_id, ref_id, scope, expected_generation),
    )
    if updated.rowcount != 1:
        raise RuntimeError("verification input generation compare-and-set failed")
    repo._conn.execute(
        """INSERT INTO verification_pair_transitions(
                 claim_id,ref_id,scope,input_generation,from_status,to_status,
                 call_id,cause,created_at
               ) VALUES(?,?,?,?,?,'open',?,?,?)""",
        (claim_id, ref_id, scope, input_generation, state["status"],
         state["winner_call_id"], correction_id, now),
    )
    repo._conn.execute("UPDATE run SET updated_at=?", (now,))
    return True


def get_verification_pair_state(
    repo, *, claim_id: str, ref_id: str, scope: str
) -> dict | None:
    """Return the authoritative lifecycle state for one verification pair."""
    row = repo._conn.execute(
        """
            SELECT * FROM verification_pair_state
            WHERE claim_id = ? AND ref_id = ? AND scope = ?
            """,
        (claim_id, ref_id, scope),
    ).fetchone()
    return dict(row) if row is not None else None


def verification_pair_state_payloads(
    repo, *, ref_ids: list[str] | None = None,
) -> list[JsonDict]:
    """Return authoritative pair states, optionally limited to references."""
    if ref_ids is not None:
        ref_ids = _validated_ref_ids(ref_ids)
        if not ref_ids:
            return []
        placeholders = ",".join("?" for _ in ref_ids)
        rows = repo._conn.execute(
            f"""
                SELECT * FROM verification_pair_state
                WHERE ref_id IN ({placeholders})
                ORDER BY claim_id, ref_id, scope
                """,
            ref_ids,
        ).fetchall()
    else:
        rows = repo._conn.execute(
            """
                SELECT * FROM verification_pair_state
                ORDER BY claim_id, ref_id, scope
                """
        ).fetchall()
    return [dict(row) for row in rows]


def run_progress_counts(repo) -> JsonDict:
    """Return durable desktop progress aggregates without projecting rows."""
    corrected = repo._conn.execute("SELECT 1 FROM source_correction_revisions LIMIT 1").fetchone() is not None
    if corrected:
        parse = repo.effective_parse_payload()
        reference_ids = {row["id"] for row in parse["references"]}
        resolve_completed = len(reference_ids.intersection(repo.resolve_payload_map()))
        citation_pairs_total = len({
            (row["claim_id"], row["ref_id"]) for row in parse["citations"]
            if row.get("claim_id") and row.get("ref_id")
        })
        current = repo.current_verification_pair_states(ref_ids=sorted(reference_ids))
        verify_total = len(current)
        verify_completed = sum(row["status"] != "open" for row in current)
    else:
        reference_rows = repo._conn.execute("SELECT ref_id FROM reference_entries").fetchall()
        reference_ids = {row[0] for row in reference_rows}
        resolve_completed = int(repo._conn.execute(
            """SELECT COUNT(*) FROM reference_entries AS reference
                   JOIN resolve_results AS result ON result.ref_id = reference.ref_id"""
        ).fetchone()[0])
        citation_pairs_total = int(repo._conn.execute("SELECT COUNT(*) FROM citations").fetchone()[0])
        verify_total, verify_completed = repo._conn.execute(
            """SELECT COUNT(*), COALESCE(SUM(CASE WHEN status != 'open' THEN 1 ELSE 0 END), 0)
                   FROM verification_pair_state"""
        ).fetchone()

    # Fetch completions are append-only but a later cycle uses ref_id#N.
    # Count only the same consecutive, reference-bound identities used by
    # the desktop's full projection.
    completion_counts: dict[str, int] = {}
    completed_fetch_ids: set[str] = set()
    for row in _list_integrity_unit_completions(repo._conn, "fetch_auto"):
        payload = row.get("payload")
        ref_id = payload.get("ref_id") if isinstance(payload, dict) else None
        unit_id = row.get("unit_id")
        if not isinstance(ref_id, str) or not ref_id or not isinstance(unit_id, str):
            continue
        prior_count = completion_counts.get(ref_id, 0)
        expected_unit_id = ref_id if prior_count == 0 else f"{ref_id}#{prior_count + 1}"
        if unit_id != expected_unit_id:
            continue
        completion_counts[ref_id] = prior_count + 1
        if ref_id in reference_ids:
            completed_fetch_ids.add(ref_id)

    return {
        "sources_total": len(reference_ids),
        "resolve_completed": resolve_completed,
        "fetch_completed": len(completed_fetch_ids),
        "citation_pairs_total": citation_pairs_total,
        "verify_total": int(verify_total),
        "verify_completed": int(verify_completed),
    }


def _one_read(read):
    """Read the ledger and its pair states from one database snapshot."""
    @wraps(read)
    def consistent(repo, *args, **kwargs):
        with read_snapshot(repo._conn):
            return read(repo, *args, **kwargs)
    return consistent


@_one_read
def verification_raw_payloads(repo) -> JsonDict:
    """Export immutable claim-evidence facts for report-only projections."""
    snapshot = repo.claim_evidence_adapter().resume_snapshot()
    snapshot["pair_states"] = repo.verification_pair_state_payloads()
    return snapshot


def current_verification_pair_states(
    repo, *, ref_ids: list[str] | None = None,
) -> list[JsonDict]:
    """Select current cited pairs without removing their historical facts."""
    states = repo.verification_pair_state_payloads(ref_ids=ref_ids)
    return repo._filter_current_verification_pair_states(states, repo.effective_parse_payload())


@_one_read
def current_verification_payloads(repo) -> JsonDict:
    """Project current generations while retaining the complete ledger on disk."""
    raw = repo.verification_raw_payloads()
    parse = repo.effective_parse_payload()
    if not parse.get("source_corrections"):
        return raw
    states = repo._filter_current_verification_pair_states(raw["pair_states"], parse)
    identities = {
        (row["claim_id"], row["ref_id"], row["scope"], row.get("input_generation", ""))
        for row in states
    }
    def current(row):
        return (row.get("claim_id"), row.get("ref_id"), row.get("scope"),
                row.get("input_generation", "")) in identities
    candidates = [row for row in raw["candidates"] if current(row)]
    requests = [row for row in raw["logical_requests"] if current(row)]
    candidate_ids = {row["candidate_id"] for row in candidates}
    request_ids = {row["logical_request_id"] for row in requests}
    attempts = [row for row in raw["dispatch_attempts"] if row["logical_request_id"] in request_ids]
    attempt_ids = {row["dispatch_attempt_id"] for row in attempts}
    events = [row for row in raw["dispatch_events"] if row.get("logical_request_id") in request_ids]
    return {
        **raw, "pair_states": states, "candidates": candidates,
        "candidate_events": [row for row in raw["candidate_events"] if row["candidate_id"] in candidate_ids],
        "candidate_state": {key: value for key, value in raw["candidate_state"].items() if key in candidate_ids},
        "logical_requests": requests,
        "jury1_rejections": [row for row in raw["jury1_rejections"] if row["logical_request_id"] in request_ids],
        "dispatch_attempts": attempts,
        "dispatch_events": events,
        "dispatch_leases": [row for row in raw["dispatch_leases"] if row["dispatch_attempt_id"] in attempt_ids],
        "pacing": {key: value for key, value in raw["pacing"].items() if key in request_ids},
        "terminals": [row for row in states if row["status"] != "open"],
        "raw_call_count": sum(row["event_type"] == "started" for row in events),
    }


@_one_read
def verification_pair_projection_payloads(
    repo, *, ref_ids: list[str],
) -> JsonDict:
    """Read and validate only candidate facts for a bounded pair projection."""
    from core.verify.claim_evidence.domain.fingerprint import (
        candidate_fingerprint,
        payload_fingerprint,
    )
    from .. import jury1_rejections, llm_dispatches, verification_candidates

    ref_ids = _validated_ref_ids(ref_ids)
    pair_states = repo.current_verification_pair_states(ref_ids=ref_ids)
    if not ref_ids:
        return {
            "pair_states": [], "candidates": [], "candidate_events": [],
            "logical_requests": [],
        }

    ref_placeholders = ",".join("?" for _ in ref_ids)
    candidate_rows = repo._conn.execute(
        f"""
            SELECT * FROM verification_candidates
            WHERE ref_id IN ({ref_placeholders})
            ORDER BY candidate_cycle, candidate_id
            """,
        ref_ids,
    ).fetchall()
    candidates = {}
    adapter = repo.claim_evidence_adapter()
    fingerprint_version = adapter.fingerprint_version()
    for row in candidate_rows:
        candidate = verification_candidates.decode_candidate(
            dict(row), conn=repo._conn,
        )
        grounded = tuple(
            {
                name: item[name]
                for name in ("span_id", "raw_start", "raw_end", "text", "source_hash")
                if name in item
            }
            for item in candidate.get("grounded", [])
        )
        expected_fingerprint = candidate_fingerprint(
            outcome=candidate.get("outcome"),
            evidence=tuple(candidate.get("evidence", [])),
            outcome_fields=candidate.get("outcome_fields", {}),
            grounded=grounded,
            version=fingerprint_version,
        )
        if candidate.get("fingerprint") != expected_fingerprint:
            raise ValueError("stored candidate fingerprint mismatch")
        candidates[candidate["candidate_id"]] = candidate

    if not candidates:
        return {
            "pair_states": pair_states,
            "candidates": [],
            "candidate_events": [],
            "logical_requests": [],
        }

    candidate_ids = list(candidates)
    origin_request_ids = {
        candidate["origin_logical_request_id"]
        for candidate in candidates.values()
    }
    request_rows: dict[str, Any] = {}
    for request_ids in _identifier_batches(sorted(origin_request_ids)):
        placeholders = ",".join("?" for _ in request_ids)
        for row in repo._conn.execute(
            "SELECT * FROM llm_logical_requests WHERE logical_request_id IN ("
            + placeholders + ")",
            request_ids,
        ):
            request_rows[row["logical_request_id"]] = row
    for candidate_batch in _identifier_batches(candidate_ids):
        placeholders = ",".join("?" for _ in candidate_batch)
        for row in repo._conn.execute(
            "SELECT * FROM llm_logical_requests WHERE stage='jury2' "
            "AND candidate_id IN (" + placeholders + ")",
            candidate_batch,
        ):
            request_rows[row["logical_request_id"]] = row

    requests = {}
    for request_id, row in request_rows.items():
        request = llm_dispatches.decode_request(dict(row), conn=repo._conn)
        if request.get("payload_hash") != payload_fingerprint(
            request["payload"], version=fingerprint_version,
        ):
            raise ValueError("logical request payload hash mismatch")
        adapter._require_prompt_hash(request)
        requests[request_id] = request
    verification_candidates.validate_links(requests, candidates)

    candidate_events = []
    for candidate_batch in _identifier_batches(candidate_ids):
        placeholders = ",".join("?" for _ in candidate_batch)
        rows = repo._conn.execute(
            "SELECT * FROM verification_candidate_events WHERE candidate_id IN ("
            + placeholders + ") ORDER BY created_at, event_id",
            candidate_batch,
        ).fetchall()
        candidate_events.extend(
            verification_candidates.decode_candidate_event(
                dict(row), conn=repo._conn,
            )
            for row in rows
        )
    verification_candidates.validate_event_links(candidate_events, requests)
    verification_candidates.candidate_state(candidate_events, candidates)

    for request_id in origin_request_ids:
        row = repo._conn.execute(
            "SELECT * FROM jury1_rejection_events WHERE logical_request_id=?",
            (request_id,),
        ).fetchone()
        if row is not None:
            jury1_rejections.validate_input(
                event_id=row["event_id"],
                request=requests.get(request_id),
                state_cause=row["state_cause"],
                cause=row["cause"],
            )
            raise ValueError("persisted Jury1 rejection conflicts with candidate")

    return {
        "pair_states": pair_states,
        "candidates": list(candidates.values()),
        "candidate_events": candidate_events,
        "logical_requests": list(requests.values()),
    }
