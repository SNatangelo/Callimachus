# tests/verify/claim_evidence/adapters/test_runtime_repository.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import hashlib
import json
import sqlite3

import pytest

from core.infra.db.schema_bootstrap import ensure_schema
from core.infra.db import llm_dispatches
from core.verify.claim_evidence.adapters.runtime_repository import (
    RuntimeRepository,
)
from core.verify.claim_evidence.domain.types import ProviderLane, ProviderPolicy
from core.verify.claim_evidence.domain.fingerprint import answer_fingerprint, payload_fingerprint, FINGERPRINT_VERSION_V2


def _hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _run_connection():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_schema(conn)
    manuscript = "run manuscript"
    conn.execute(
        "INSERT INTO manuscript_text VALUES(1,?,?,?)",
        (manuscript, _hash(manuscript), len(manuscript)),
    )
    conn.execute(
        "INSERT INTO run VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("test-run", "t", "t", "active", "verify", "input", "a" * 64,
         "standard", None, None, None, None, "b" * 64, None, "fresh"),
    )
    return conn


def _provider_policy():
    return ProviderPolicy(
        "provider", ("provider:1",), (_hash("credential"),), ("model",),
        "seeded_cross_product",
        (ProviderLane("provider:1", _hash("credential"), "model", True, True),),
    )


def _append_dispatch(
    conn,
    *,
    prefix,
    provider,
    model,
    credential_id,
    credential_fingerprint,
    terminal,
    technical_result,
    retry_cause,
    scheduler_control=None,
):
    request_id = f"{prefix}:request:support_gate:1"
    attempt_id = f"{prefix}:attempt"
    hashes = tuple(_hash(f"{prefix}:{index}") for index in range(6))
    payload = {
        "source_spans": [{"span_id": "span-1", "text": "source"}],
        "source_hash": hashes[0],
        "cited_source_mode": "full_text",
        "claim": f"{prefix}:claim",
        "claim_context": "manuscript context",
        "citation_marker": "[1]",
        "task": {"task_id": "support_gate", "instructions": "Question."},
    }
    llm_dispatches.append_logical_request(conn, request={
        "logical_request_id": request_id, "claim_id": f"{prefix}:claim",
        "ref_id": f"{prefix}:ref", "scope": "", "candidate_id": None,
        "candidate_cycle": 1, "stage": "support_gate", "payload": payload,
        "payload_hash": payload_fingerprint(payload, version=FINGERPRINT_VERSION_V2),
        "source_hash": hashes[0], "context_hash": hashes[1], "retrieval_hash": hashes[2],
        "prompt_hash": hashes[3], "model_hash": hashes[4], "policy_hash": hashes[5],
    }, created_at=f"{prefix}:queued")
    lane_id = f"{provider}:{model}:{credential_id}"
    conn.execute(
        "INSERT INTO llm_dispatch_attempts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            attempt_id,
            request_id,
            provider,
            model,
            credential_id,
            credential_fingerprint,
            lane_id,
            0,
            0,
            _hash(f"{prefix}:selection"),
            _hash(f"{prefix}:pacing"),
            None,
            None,
            None,
            0,
            0,
            f"{prefix}:queued",
            f"{prefix}:leased",
            f"{prefix}:created",
        ),
    )
    llm_dispatches.append_dispatch_event(conn, event_id=f"{attempt_id}:started", logical_request_id=request_id, dispatch_attempt_id=attempt_id, event_type="started", payload={}, created_at=f"{prefix}:started-at")
    payload = {
        "technical_result": technical_result,
        "http_status": 429 if retry_cause == "rate_limited" else 200,
        "latency_ms": 8,
        "retry_cause": retry_cause,
        "retry_after_seconds": None,
        "answer_hash": _hash(f"{prefix}:answer")
        if terminal == "completed"
        else None,
    }
    if terminal == "completed":
        answer = {"logical_request_id": request_id, "payload_fingerprint": conn.execute("SELECT prompt_hash FROM llm_logical_requests WHERE logical_request_id=?", (request_id,)).fetchone()[0], "decision": {"source_supports_any": False}}
        payload["answer"] = answer
        payload["answer_hash"] = answer_fingerprint(answer, version=FINGERPRINT_VERSION_V2)
    if scheduler_control is not None:
        payload["scheduler_control"] = scheduler_control
    terminal_id = f"{attempt_id}:terminal"
    llm_dispatches.append_dispatch_event(conn, event_id=terminal_id, logical_request_id=request_id, dispatch_attempt_id=attempt_id, event_type=terminal, payload=payload, created_at=f"{prefix}:terminal-at")
    return terminal_id, lane_id


def test_replay_is_idempotent_secret_free_and_does_not_mutate_run():
    run = _run_connection()
    rate_event, lane_id = _append_dispatch(
        run,
        prefix="rate",
        provider="provider",
        model="model",
        credential_id="provider:1",
        credential_fingerprint=_hash("credential"),
        terminal="failed",
        technical_result="rate_limited",
        retry_cause="rate_limited",
    )
    _append_dispatch(
        run,
        prefix="local",
        provider="local",
        model="model",
        credential_id="local:credentialless",
        credential_fingerprint=None,
        terminal="completed",
        technical_result="answer_received",
        retry_cause=None,
    )
    before = run.total_changes
    runtime_conn = sqlite3.connect(":memory:")
    adapter = RuntimeRepository(run, runtime_conn=runtime_conn)

    assert adapter.replay_dispatch_observations() == 4
    assert adapter.replay_dispatch_observations() == 0
    assert run.total_changes == before
    assert runtime_conn.execute(
        "SELECT COUNT(*) FROM model_observations"
    ).fetchone()[0] == 4
    credentials = runtime_conn.execute(
        """
        SELECT credential_id, credential_fingerprint
        FROM credentials ORDER BY credential_id
        """
    ).fetchall()
    assert [tuple(row) for row in credentials] == [
        ("local:credentialless", None),
        ("provider:1", _hash("credential")),
    ]

    assert adapter.project_lane(
        run_event_id=rate_event,
        credential_id="provider:1",
        model_id="model",
        lane_id=lane_id,
        available=True,
    )
    cooldown = dict(
        run_event_id=rate_event,
        credential_id="provider:1",
        model_id="model",
        next_eligible_at=1760000005000,
        status="cooldown",
        disabled=False,
        reason="rate_limited",
        payload={"next_eligible_at": 1760000005, "last_applied_seconds": 5, "learned_seconds": None, "post_cooldown_successes": 0, "policy_version": "v1"},
    )
    assert adapter.project_cooldown(**cooldown)
    assert not adapter.project_cooldown(**cooldown)
    profile = dict(
        run_event_id=rate_event,
        provider_id="provider",
        credential_fingerprint=_hash("credential"),
        model_id="model",
        profile_version="cooldown-policy-v1",
        baseline_seconds=5,
        multiplier=2,
        local_max_seconds=300,
        stable_successes=0,
    )
    assert adapter.project_backoff_profile(**profile)
    assert not adapter.project_backoff_profile(**profile)
    assert run.total_changes == before


def test_credential_invalid_never_emits_a_shared_quarantine_control(tmp_path):
    from types import SimpleNamespace

    from core.verify.claim_evidence.domain.cooldown import CooldownSettings
    from core.verify.claim_evidence.domain.types import TechnicalFailure

    assignment = SimpleNamespace(
        dispatch_attempt_id="bad:attempt", credential_alias="provider:1",
        credential_fingerprint=_hash("credential"), model="model",
        prior_cooldown=None, post_cooldown=False,
    )
    result = TechnicalFailure(
        "support_gate", "request", _hash("payload"), "credential_invalid",
        http_status=401,
    )
    # A rejected key is quarantined in the scheduler's memory for one
    # execution; nothing shared (and nothing resumable) records it.
    assert RuntimeRepository.terminal_control(
        assignment, result, CooldownSettings()) is None
    run = _run_connection()
    adapter = RuntimeRepository(
        run, runtime_conn=sqlite3.connect(tmp_path / "runtime.sqlite"))
    try:
        assert adapter.scheduler_controls()["disabled_credentials"] == frozenset()
    finally:
        adapter.close()


def test_control_projection_must_match_an_authoritative_terminal_event():
    run = _run_connection()
    terminal_id, lane_id = _append_dispatch(
        run,
        prefix="lane",
        provider="provider",
        model="model",
        credential_id="provider:1",
        credential_fingerprint=_hash("credential"),
        terminal="failed",
        technical_result="lane_unavailable",
        retry_cause="lane_unavailable",
    )
    adapter = RuntimeRepository(
        run, runtime_conn=sqlite3.connect(":memory:")
    )
    with pytest.raises(ValueError, match="authoritative"):
        adapter.project_lane(
            run_event_id=terminal_id,
            credential_id="provider:2",
            model_id="model",
            lane_id=lane_id,
            available=False,
        )
    with pytest.raises(ValueError, match="terminal"):
        adapter.project_lane(
            run_event_id="lane:started",
            credential_id="provider:1",
            model_id="model",
            lane_id=lane_id,
            available=False,
        )


def test_scheduler_state_uses_started_queued_at_for_pacing_and_last_cursor():
    adapter = RuntimeRepository(runtime_conn=sqlite3.connect(":memory:"))
    snapshot = {
        "dispatch_attempts": [
            {
                "dispatch_attempt_id": "p:1",
                "provider_id": "p",
                "model_id": "m1",
                "credential_cursor": 1,
                "model_draw_index": 10,
                "queued_at": 100,
                "next_eligible_at": 1_000,
            },
            {
                "dispatch_attempt_id": "p:2",
                "provider_id": "p",
                "model_id": "m1",
                "credential_cursor": 2,
                "model_draw_index": 11,
                "queued_at": 250,
                "next_eligible_at": 2_000,
            },
            {
                "dispatch_attempt_id": "p:3",
                "provider_id": "p",
                "model_id": "m2",
                "credential_cursor": 3,
                "model_draw_index": 12,
                "queued_at": 400,
                "next_eligible_at": 3_000,
            },
            {
                "dispatch_attempt_id": "p:4",
                "provider_id": "p",
                "model_id": "m2",
                "credential_cursor": 9,
                "model_draw_index": 19,
                "queued_at": 999,
                "next_eligible_at": 4_000,
            },
        ],
        "dispatch_events": [
            {"dispatch_attempt_id": "p:1", "event_type": "started"},
            {"dispatch_attempt_id": "p:2", "event_type": "started"},
            {"dispatch_attempt_id": "p:3", "event_type": "started"},
            {"dispatch_attempt_id": "p:4", "event_type": "leased"},
        ],
    }
    snapshot["dispatch_attempts"] = [
        snapshot["dispatch_attempts"][index] for index in (2, 0, 3, 1)
    ]
    try:
        state = adapter.scheduler_state(snapshot, (_provider_policy(),))
        assert state.selection.credential_cursor == 9
        assert state.selection.model_draw_index == 19
        assert state.pacing.last_global_start_ms == 400
        assert state.pacing.last_model_starts_ms == (("p:m1", 250), ("p:m2", 400))
        assert state.key_eligibility_ms == ()
        assert state.disabled_credentials == frozenset()
        assert state.disabled_lanes == frozenset()
        assert state.dispatch_counter == 4
    finally:
        adapter.close()


def test_scheduler_state_excludes_foreign_controls_and_preserves_active_controls(
    monkeypatch,
):
    adapter = RuntimeRepository(runtime_conn=sqlite3.connect(":memory:"))
    controls = {
        "disabled_credentials": frozenset({
            ("provider", "provider:1"), ("foreign", "foreign:1"),
        }),
        "disabled_lanes": frozenset({
            ("provider", "provider:1", "model"),
            ("foreign", "foreign:1", "foreign-model"),
        }),
        "key_eligibility_ms": (
            (("provider", "provider:1"), 100),
            (("foreign", "foreign:1"), 200),
        ),
        "cooldowns": {
            ("provider", "provider:1", "model"): {
                "next_eligible_at": 100,
                "last_applied_seconds": 1,
                "learned_seconds": 1,
                "post_cooldown_successes": 0,
                "policy_version": "cooldown-policy-v1",
            },
            ("foreign", "foreign:1", "foreign-model"): {
                "next_eligible_at": 200,
                "last_applied_seconds": 1,
                "learned_seconds": 1,
                "post_cooldown_successes": 0,
                "policy_version": "cooldown-policy-v1",
            },
        },
    }
    monkeypatch.setattr(adapter, "scheduler_controls", lambda: controls)
    try:
        state = adapter.scheduler_state(
            {"dispatch_attempts": [], "dispatch_events": []},
            (_provider_policy(),),
        )
        assert state.disabled_credentials == frozenset({("provider", "provider:1")})
        assert state.disabled_lanes == frozenset({("provider", "provider:1", "model")})
        assert state.key_eligibility_ms == ((("provider", "provider:1"), 100),)
        assert state.cooldowns[0][0] == ("provider", "provider:1", "model")
    finally:
        adapter.close()


def _run_connection_for(run_id):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    ensure_schema(conn)
    manuscript = "run manuscript"
    conn.execute("INSERT INTO manuscript_text VALUES(1,?,?,?)", (manuscript, _hash(manuscript), len(manuscript)))
    conn.execute(
        "INSERT INTO run VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, "t", "t", "active", "verify", "input", "a" * 64,
         "standard", None, None, None, None, "b" * 64, None, "fresh"),
    )
    return conn


def _rate_limited_run(run_id, key, next_eligible_at):
    run = _run_connection_for(run_id)
    _append_dispatch(
        run, prefix="rate", provider="provider", model="model",
        credential_id="provider:1", credential_fingerprint=_hash(key),
        terminal="failed", technical_result="rate_limited", retry_cause="rate_limited",
        scheduler_control={
            "source_event_id": "rate:attempt:terminal", "lane": None, "profile": None,
            "cooldown": {
                "credential_id": "provider:1", "model_id": "model",
                "next_eligible_at": next_eligible_at * 1000, "status": "cooldown",
                "disabled": False, "reason": "rate_limited",
                "payload": {"next_eligible_at": next_eligible_at, "last_applied_seconds": 5,
                            "learned_seconds": None, "post_cooldown_successes": 0,
                            "policy_version": "v1"}}},
    )
    return run


def _keyed_policy(key):
    return ProviderPolicy(
        "provider", ("provider:1",), (_hash(key),), ("model",), "seeded_cross_product",
        (ProviderLane("provider:1", _hash(key), "model", True, True),),
    )


def test_a_key_rotated_into_its_slot_gets_its_own_shared_identity_and_controls(tmp_path):
    # B11-01: the slot alias stays bound to the first key; a rotated key is
    # accepted under ``alias#fingerprint`` and never inherits the earlier
    # key's cooldown, while each run's replay stays idempotent.
    path = tmp_path / "runtime.sqlite"
    for run_id, key, until in (("run-a", "key-one", 1760000005), ("run-b", "key-two", 1760000009)):
        adapter = RuntimeRepository(_rate_limited_run(run_id, key, until), runtime_conn=sqlite3.connect(path))
        try:
            assert adapter.replay_dispatch_observations() == 2
            assert adapter.replay_scheduler_controls() == 1
            assert adapter.replay_dispatch_observations() == 0
            assert adapter.replay_scheduler_controls() == 0
        finally:
            adapter.close()
    adapter = RuntimeRepository(runtime_conn=sqlite3.connect(path))
    empty = {"dispatch_attempts": [], "dispatch_events": []}
    try:
        identities = adapter._conn.execute(
            "SELECT credential_id, credential_fingerprint FROM credentials ORDER BY credential_id").fetchall()
        assert [tuple(row) for row in identities] == [
            ("provider:1", _hash("key-one")),
            (f"provider:1#{_hash('key-two')}", _hash("key-two"))]
        for key, until in (("key-one", 1760000005), ("key-two", 1760000009), ("key-three", None)):
            state = adapter.scheduler_state(empty, (_keyed_policy(key),))
            expected = () if until is None else ((("provider", "provider:1"), until * 1000),)
            assert state.key_eligibility_ms == expected
            assert [c[1].next_eligible_at for c in state.cooldowns] == ([] if until is None else [until])
    finally:
        adapter.close()


def test_shared_unavailable_lanes_never_disable_a_lane_for_a_later_run(tmp_path):
    # B11-02 (D-3): a lane_unavailable control stays in the shared audit but
    # scheduler state of any run never reads it back.
    path = tmp_path / "runtime.sqlite"
    run = _run_connection()
    terminal_id, lane_id = _append_dispatch(
        run, prefix="lane", provider="provider", model="model",
        credential_id="provider:1", credential_fingerprint=_hash("credential"),
        terminal="failed", technical_result="lane_unavailable", retry_cause="lane_unavailable",
        scheduler_control={
            "source_event_id": "lane:attempt:terminal", "cooldown": None, "profile": None,
            "lane": {"credential_id": "provider:1", "model_id": "model",
                     "lane_id": "provider:model:provider:1", "available": False}},
    )
    adapter = RuntimeRepository(run, runtime_conn=sqlite3.connect(path))
    try:
        adapter.replay_dispatch_observations()
        assert adapter.replay_scheduler_controls() == 1
        assert [tuple(row) for row in adapter._conn.execute("SELECT available FROM credential_models")] == [(0,)]
        state = adapter.scheduler_state({"dispatch_attempts": [], "dispatch_events": []}, (_provider_policy(),))
        assert state.disabled_lanes == frozenset()
        assert adapter.scheduler_controls()["disabled_lanes"] == frozenset()
    finally:
        adapter.close()


def test_a_slot_bound_by_a_concurrent_run_gives_the_key_its_own_identity(tmp_path):
    # B11-01 race: another run binds the empty slot to its key between this
    # run's lookup and its registration; the key then takes its scoped id.
    adapter = RuntimeRepository(
        _rate_limited_run("run-b", "key-two", 1760000009),
        runtime_conn=sqlite3.connect(tmp_path / "runtime.sqlite"))
    register = adapter._register
    raced = []

    def concurrent_bind(source, shared):
        if not raced:
            raced.append(shared)
            adapter._repo.register_credential(
                credential_id="provider:1", provider_id="provider", credential_alias="provider:1",
                credential_fingerprint=_hash("key-one"), created_at="other-run")
        register(source, shared)

    adapter._register = concurrent_bind
    try:
        assert adapter.replay_dispatch_observations() == 2
        assert raced == ["provider:1"]
        assert [tuple(row) for row in adapter._conn.execute(
            "SELECT DISTINCT credential_id FROM model_observations")] == [(f"provider:1#{_hash('key-two')}",)]
    finally:
        adapter.close()
