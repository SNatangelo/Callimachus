# tests/verify/claim_evidence/test_runtime.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest

import core.verify.claim_evidence.application.task as task_module
import core.verify.claim_evidence.config as config_module
import core.verify.claim_evidence.runtime as runtime_module
from core.infra.db import RunRepository
from core.verify.claim_evidence import ClaimEvidenceRuntime
from core.verify.claim_evidence.context_config import ContextSettings
from core.verify.claim_evidence.evidence.retrieval import (
    ALGORITHM_ID,
    Bm25DependencyUnavailable,
    Bm25RetrievalResult,
)
from core.verify.claim_evidence.domain.fingerprint import (
    FINGERPRINT_VERSION_V2, candidate_fingerprint,
)
from core.verify.claim_evidence.adapters.runtime_repository import RuntimeRepository
from core.verify.claim_evidence.application.ports import (
    FatalDispatchError,
    ProviderRateLimitedError,
)
from core.verify.claim_evidence.domain.jury1_flow import (
    SupportGateDecision,
    ContraryGateDecision,
    ExplanationEvidenceDecision,
    FullSupportGateDecision,
    OverclaimGateDecision,
    TopicGateDecision,
)
from core.verify.claim_evidence.domain.replies import (
    SupportGateAnswer,
    ContraryGateAnswer,
    ExplanationEvidenceAnswer,
    FullSupportGateAnswer,
    OverclaimGateAnswer,
    Jury2Answer,
    TopicGateAnswer,
)
from core.verify.claim_evidence.domain.types import (
    Jury2Decision,
    Jury2PassageVerdict,
    TechnicalFailure,
)


ENV = {
    "CITATION_VERIFIER_VERIFY_BACKENDS": "alpha",
    "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "off",
    "ALPHA_KEYS": "key-one",
    "ALPHA_MODELS": "model-one",
}
PROVIDERS = (("alpha", "ALPHA_KEYS", "ALPHA_MODELS", False),)
ENV_TWO = {
    **ENV,
    "ALPHA_KEYS": "key-one,key-two",
    "ALPHA_MODELS": "model-one,model-two",
}
ENV_JURY2 = {
    **ENV,
    "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "high",
}


class ObservedRuntimeRepository(RuntimeRepository):
    def __init__(self, run_conn, events, runtime_path=None):
        super().__init__(
            run_conn,
            runtime_conn=sqlite3.connect(
                str(runtime_path) if runtime_path is not None else ":memory:",
                check_same_thread=False,
            ),
        )
        self.events = events

    def replay_dispatch_observations(self):
        self.events.append("replay")
        return super().replay_dispatch_observations()


class ForeignQuarantineRuntimeRepository(ObservedRuntimeRepository):
    def scheduler_controls(self):
        return {
            "disabled_credentials": frozenset({("foreign", "foreign:1")}),
            "disabled_lanes": frozenset(),
            "key_eligibility_ms": (),
            "cooldowns": {},
        }


class RelatedTransport:
    def __init__(self, events):
        self.events = events
        self.calls = 0

    def dispatch(self, request, assignment):
        self.events.append("provider")
        self.calls += 1
        if request.stage == "support_gate":
            return SupportGateAnswer(
                request.logical_request_id,
                request.payload_fingerprint,
                SupportGateDecision(False),
            )
        if request.stage == "contrary_gate":
            decision = ContraryGateDecision(False)
            answer_type = ContraryGateAnswer
        elif request.stage == "topic_gate":
            decision = TopicGateDecision(True)
            answer_type = TopicGateAnswer
        elif request.stage == "explanation_evidence":
            decision = ExplanationEvidenceDecision(
                "The source concerns the same subject but supplies no usable support.",
                None,
                None,
                None,
                (),
                None,
            )
            answer_type = ExplanationEvidenceAnswer
        else:
            raise AssertionError(f"unexpected stage: {request.stage}")
        return answer_type(
            request.logical_request_id, request.payload_fingerprint, decision
        )


class BarrierRelatedTransport(RelatedTransport):
    def __init__(self, events):
        super().__init__(events)
        self._barrier = threading.Barrier(2)
        self._lock = threading.Lock()
        self._active = 0
        self.max_active = 0

    def dispatch(self, request, assignment):
        with self._lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        try:
            self._barrier.wait(timeout=2)
            return super().dispatch(request, assignment)
        finally:
            with self._lock:
                self._active -= 1


class RateThenRelatedTransport(RelatedTransport):
    def __init__(self, events):
        super().__init__(events)
        self.assignments = []

    def dispatch(self, request, assignment):
        self.assignments.append(assignment)
        if not self.calls:
            self.events.append("provider")
            self.calls += 1
            return TechnicalFailure(
                request.stage,
                request.logical_request_id,
                request.payload_fingerprint,
                "rate_limited",
                retry_after_seconds=60,
                http_status=429,
            )
        return super().dispatch(request, assignment)


class InvalidThenRelatedTransport(RelatedTransport):
    def __init__(self, events):
        super().__init__(events)
        self.assignments = []

    def dispatch(self, request, assignment):
        self.assignments.append(assignment)
        if not self.calls:
            self.events.append("provider")
            self.calls += 1
            return TechnicalFailure(
                request.stage,
                request.logical_request_id,
                request.payload_fingerprint,
                "credential_invalid",
                http_status=401,
            )
        return super().dispatch(request, assignment)


class Jury2YesTransport:
    def __init__(self, source_text):
        self.source_text = source_text
        self.calls = 0

    def dispatch(self, request, assignment):
        self.calls += 1
        if request.stage == "support_gate":
            return SupportGateAnswer(
                request.logical_request_id,
                request.payload_fingerprint,
                SupportGateDecision(True),
            )
        if request.stage == "overclaim_gate":
            return OverclaimGateAnswer(
                request.logical_request_id, request.payload_fingerprint,
                OverclaimGateDecision(False))
        if request.stage == "full_support_gate":
            return FullSupportGateAnswer(
                request.logical_request_id,
                request.payload_fingerprint,
                FullSupportGateDecision(True),
            )
        if request.stage == "explanation_evidence":
            span = json.loads(request.payload)["source_spans"][0]
            return ExplanationEvidenceAnswer(
                request.logical_request_id, request.payload_fingerprint,
                ExplanationEvidenceDecision(
                    "The passage documents the complete citation-linked use.",
                    "The source establishes its complete assigned role.",
                    None,
                    None,
                    (span["span_id"],),
                    None,
                ),
            )
        if request.stage == "jury2":
            return Jury2Answer(
                request.logical_request_id,
                request.payload_fingerprint,
                Jury2Decision(tuple(
                    Jury2PassageVerdict(item, True, "The passage fits the claim.")
                    for item in _jury2_ids(request)
                )),
            )
        raise AssertionError(f"unexpected stage: {request.stage}")


def _jury2_ids(request):
    return tuple(item["id"] for item in json.loads(request.payload)["passages"])


class Jury2UncertainTransport(Jury2YesTransport):
    """Every Jury2 reply is below the provider's confidence floor."""

    def __init__(self, source_text):
        super().__init__(source_text)
        self.jury2_calls = 0

    def dispatch(self, request, assignment):
        if request.stage != "jury2":
            return super().dispatch(request, assignment)
        self.calls += 1
        self.jury2_calls += 1
        return Jury2Answer(
            request.logical_request_id,
            request.payload_fingerprint,
            Jury2Decision(tuple(
                Jury2PassageVerdict(item, True, None, 0.7)
                for item in _jury2_ids(request)
            ), True),
        )


class CrashControlRuntimeRepository(ObservedRuntimeRepository):
    def _apply_control(self, payload):
        raise RuntimeError("simulated shared-control crash")


class CrashAfterCompletedAnswer(ObservedRuntimeRepository):
    def __init__(self, run_conn, events, runtime_path, target):
        super().__init__(run_conn, events, runtime_path)
        self.target = target
        self.crashed = False

    def replay_dispatch_observations(self):
        result = super().replay_dispatch_observations()
        completed = self._run_conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_events "
            "WHERE event_type='completed'"
        ).fetchone()[0]
        if not self.crashed and completed >= self.target:
            self.crashed = True
            raise RuntimeError("simulated crash after completed answer")
        return result


class FailureTransport:
    def __init__(self):
        self.stages = []

    def dispatch(self, request, assignment):
        self.stages.append(request.stage)
        return TechnicalFailure(
            request.stage,
            request.logical_request_id,
            request.payload_fingerprint,
            "provider_failure",
            http_status=503,
        )


def _repo(tmp_path):
    repository = RunRepository.create(
        str(tmp_path),
        run_id="run-1",
        input_path="input.pdf",
        input_sha256="a" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile=None,
        challenge_mode=None,
        fixture_fingerprint="fixture",
    )
    repository.replace_parse_payload(
        claims=[], references=[], citations=[],
    )
    return repository


def _task(source_text):
    payload, context = ClaimEvidenceRuntime.prepare_task(
        {"sentence": "Claim", "context_window": "Manuscript context.", "marker_raw": "[1]"}, source_text,
    )
    return {
        "kind": "claim_evidence",
        "semantic_contract": ClaimEvidenceRuntime.contract_id,
        "claim_id": "claim-1",
        "ref_id": "ref-1",
        "scope": "fulltext",
        "claim_evidence_payload": payload,
        "effective_context": context,
    }


def _task_for_pair(source_text, claim_id, ref_id):
    task = _task(source_text)
    task["claim_id"] = claim_id
    task["ref_id"] = ref_id
    return task


def test_runtime_binds_frozen_output_and_reasoning_controls_to_registry(
    tmp_path, monkeypatch
):
    observed = {}

    def fake_registry(names, **controls):
        observed["names"] = names
        observed.update(controls)
        return object()

    monkeypatch.setattr(runtime_module, "provider_registry", fake_registry)
    repo = _repo(tmp_path)
    runtime = ClaimEvidenceRuntime.for_run(
        repo,
        {
            **ENV,
            "CITATION_VERIFIER_VERIFY_MAX_TOKENS": "none",
            "CITATION_VERIFIER_REASONING": "off",
            "CITATION_VERIFIER_REASONING_EFFORT": "high",
        },
        run_id="run-1",
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    try:
        assert observed == {
            "names": ("alpha",),
            "max_tokens": None,
            "reasoning": "off",
            "reasoning_effort": "high",
        }
    finally:
        runtime.close()
        repo.close()


def test_runtime_ignores_foreign_quarantine_and_dispatches(tmp_path):
    repo = _repo(tmp_path)
    events = []
    transport = RelatedTransport(events)
    runtime = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=transport,
        runtime_repository=ForeignQuarantineRuntimeRepository(repo._conn, events),
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = runtime.execute(_task("Source text"), source_text="Source text")
        assert terminal["status"] == "accepted"
        assert transport.calls >= 1
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_attempts"
        ).fetchone()[0] >= 1
    finally:
        runtime.close()
        repo.close()


def test_resume_stops_before_dispatch_when_frozen_prompt_identity_drifts(
    tmp_path, monkeypatch,
):
    repo = _repo(tmp_path)
    first_transport = RelatedTransport([])
    first_shared = ObservedRuntimeRepository(
        repo._conn, [], runtime_path=tmp_path / "runtime.sqlite",
    )
    first = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=first_transport,
        runtime_repository=first_shared,
        provider_metadata=PROVIDERS,
    )
    first.close()

    monkeypatch.setattr(
        config_module,
        "JURY1_PROMPT_SPEC",
        replace(
            config_module.JURY1_PROMPT_SPEC,
            version=config_module.JURY1_PROMPT_SPEC.version + 1,
        ),
    )
    resumed_transport = RelatedTransport([])
    resumed_shared = ObservedRuntimeRepository(
        repo._conn, [], runtime_path=tmp_path / "runtime.sqlite",
    )
    with pytest.raises(ValueError, match="config differs from the run"):
        ClaimEvidenceRuntime.for_run(
            repo,
            ENV,
            run_id="run-1",
            transport=resumed_transport,
            runtime_repository=resumed_shared,
            provider_metadata=PROVIDERS,
        )
    assert resumed_transport.calls == 0
    resumed_shared.close()
    repo.close()


def test_shared_runtime_executes_independent_pairs_concurrently(tmp_path):
    repo = _repo(tmp_path)
    events = []
    shared = ObservedRuntimeRepository(
        repo._conn, events, runtime_path=tmp_path / "runtime.sqlite"
    )
    transport = BarrierRelatedTransport(events)
    runtime = ClaimEvidenceRuntime.for_run(
        repo,
        {**ENV, "CITATION_VERIFIER_VERIFY_MAX_IN_FLIGHT": "2"},
        run_id="run-1",
        transport=transport,
        runtime_repository=shared,
        provider_metadata=PROVIDERS,
    )
    try:
        assert runtime.aggregate_in_flight == 2
        assert (
            repo._claim_evidence_connection_lock
            is shared._run_lock
            is runtime._run_repository._lock
        )
        tasks = (
            _task_for_pair("Source one", "claim-1", "ref-1"),
            _task_for_pair("Source two", "claim-2", "ref-2"),
        )
        with ThreadPoolExecutor(max_workers=2) as executor:
            terminals = list(executor.map(
                lambda task: runtime.execute(
                    task, source_text=task["effective_context"]["text"]
                ),
                tasks,
            ))
        assert transport.max_active == 2
        assert [terminal["status"] for terminal in terminals] == ["accepted", "accepted"]
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM verification_pair_state WHERE status = 'accepted'"
        ).fetchone()[0] == 2
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM verification_pair_transitions"
        ).fetchone()[0] == 2
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_attempts"
        ).fetchone()[0] == 8
    finally:
        runtime.close()
        repo.close()


def test_contract_selection_is_shared_and_persisted_run_wins():
    contract = ClaimEvidenceRuntime.contract_id
    assert ClaimEvidenceRuntime.select_contract(
        None, {"CITATION_VERIFIER_VERIFY_CONTRACT": contract}
    ) == contract
    assert ClaimEvidenceRuntime.select_contract(contract, {}) == contract
    with pytest.raises(ValueError, match="not supported"):
        ClaimEvidenceRuntime.select_contract(
            "removed-contract", {"CITATION_VERIFIER_VERIFY_CONTRACT": contract}
        )
    with pytest.raises(ValueError, match="not supported"):
        ClaimEvidenceRuntime.select_contract(
            contract, {"CITATION_VERIFIER_VERIFY_CONTRACT": "removed-contract"}
        )


def test_contract_selection_defaults_to_final_and_rejects_unknown_persistence():
    contract = ClaimEvidenceRuntime.contract_id
    assert ClaimEvidenceRuntime.select_contract(None, {}) == contract
    with pytest.raises(ValueError, match="not supported"):
        ClaimEvidenceRuntime.select_contract("unknown", {})


def test_runtime_replays_before_provider_and_publishes_one_terminal(tmp_path):
    repo = _repo(tmp_path)
    events = []
    shared = ObservedRuntimeRepository(repo._conn, events)
    transport = RelatedTransport(events)
    runtime = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=transport,
        runtime_repository=shared,
        provider_metadata=PROVIDERS,
    )
    try:
        task = _task("Source text")
        terminal = runtime.execute(task, source_text="Source text")

        assert terminal["status"] == "accepted"
        assert terminal["terminal_outcome"] == "related"
        assert transport.calls == 4
        provider_index = events.index("provider")
        assert events[provider_index - 1] == "replay"
        assert shared.replay_dispatch_observations() == 0

        resumed = runtime.execute(task, source_text="Source text")
        assert resumed["status"] == "accepted"
        assert transport.calls == 4
        transitions = repo._conn.execute(
            "SELECT COUNT(*) FROM verification_pair_transitions"
        ).fetchone()[0]
        assert transitions == 1
    finally:
        runtime.close()
        repo.close()


def test_changed_input_generation_runs_new_work_and_rejects_old_terminal(tmp_path):
    from core.report.verification_projection import project_verification_pairs

    repo = _repo(tmp_path)
    transport = RelatedTransport([])
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    try:
        task = _task("Source text")
        old = runtime.execute(task, source_text="Source text")
        assert transport.calls == 4
        generation = "b" * 64
        assert repo.advance_verification_pair_generation(
            claim_id="claim-1", ref_id="ref-1", scope="fulltext",
            expected_generation="", input_generation=generation,
            correction_id="scorr-example",
        )
        assert not repo.claim_verification_pair_terminal(
            claim_id="claim-1", ref_id="ref-1", scope="fulltext",
            status="accepted", outcome="related", cause="jury2_off",
            call_id=old["winner_call_id"], input_generation="",
        )
        current = runtime.execute({**task, "input_generation": generation}, source_text="Source text")
        assert current["status"] == "accepted"
        assert current["winner_call_id"] != old["winner_call_id"]
        assert transport.calls == 8
        raw = repo.verification_raw_payloads()
        assert len(raw["candidates"]) == 2
        projected = project_verification_pairs(raw["pair_states"], raw["candidates"], raw["candidate_events"])
        assert len(projected) == 1
        assert projected[0]["representative_candidate_id"] == current["winner_call_id"]
        assert runtime.execute({**task, "input_generation": generation}, source_text="Source text") == current
        assert transport.calls == 8
        with pytest.raises(ValueError, match="generation"):
            runtime.execute(task, source_text="Source text")
    finally:
        runtime.close()
        repo.close()


def test_revision_logical_copy_retains_verified_history_without_parent_leases(tmp_path):
    from core.app.run import _copy_frozen_fetch_metadata

    parent_dir = tmp_path / "parent"
    child_dir = tmp_path / "child"
    parent = _repo(parent_dir)
    runtime = ClaimEvidenceRuntime.for_run(
        parent, ENV, run_id="run-1", transport=RelatedTransport([]),
        runtime_repository=ObservedRuntimeRepository(parent._conn, []),
        provider_metadata=PROVIDERS,
    )
    try:
        runtime.execute(_task("Source text"), source_text="Source text")
        expected = parent.verification_raw_payloads()
        assert expected["dispatch_leases"]
    finally:
        runtime.close()
        parent.close()
    child = _repo(child_dir)
    child.close()
    _copy_frozen_fetch_metadata(
        str(parent_dir / "run.sqlite"), str(child_dir / "run.sqlite"),
        copy_completed_parse_adjudications=True, copy_correction_history=True,
    )
    child = RunRepository.open_readonly(str(child_dir))
    try:
        actual = child.verification_raw_payloads()
        assert actual["dispatch_leases"] == []
        assert {key: value for key, value in actual.items() if key != "dispatch_leases"} == {
            key: value for key, value in expected.items() if key != "dispatch_leases"
        }
    finally:
        child.close()


def test_support_gate_technical_exhaustion_stops_before_later_jury1_stages(tmp_path):
    repo = _repo(tmp_path)
    transport = FailureTransport()
    runtime = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = runtime.execute(_task("Source text"), source_text="Source text")

        assert terminal["status"] == "exhausted"
        assert terminal["terminal_cause"] == "jury1_technical"
        assert transport.stages
        assert set(transport.stages) == {"support_gate"}
        assert {
            row[0] for row in repo._conn.execute(
                "SELECT DISTINCT stage FROM llm_logical_requests"
            )
        } == {"support_gate"}
    finally:
        runtime.close()
        repo.close()


def test_support_gate_technical_cap_counts_failures_across_resume(tmp_path):
    repo = _repo(tmp_path)
    runtime_path = tmp_path / "runtime.sqlite"

    class RateLimitedTransport:
        calls = 0

        def dispatch(self, request, assignment):
            self.calls += 1
            return TechnicalFailure(
                request.stage,
                request.logical_request_id,
                request.payload_fingerprint,
                "rate_limited",
                retry_after_seconds=0,
                http_status=429,
            )

    first_transport = RateLimitedTransport()
    first = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=first_transport,
        runtime_repository=CrashControlRuntimeRepository(
            repo._conn, [], runtime_path
        ),
        provider_metadata=PROVIDERS,
    )
    try:
        with pytest.raises(FatalDispatchError, match="terminal audit"):
            first.execute(_task("Source text"), source_text="Source text")
    finally:
        first.close()
    assert first_transport.calls == 1

    resumed_transport = FailureTransport()
    resumed = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=resumed_transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, [], runtime_path),
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = resumed.execute(_task("Source text"), source_text="Source text")

        # The durable 429 excludes its lane but never consumes the pair's
        # technical budget: the resumed run still has all three attempts.
        assert terminal["status"] == "exhausted"
        assert len(resumed_transport.stages) == 3
        assert set(resumed_transport.stages) == {"support_gate"}
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_attempts"
        ).fetchone()[0] == 4
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_terminal_details "
            "WHERE retry_cause='rate_limited'"
        ).fetchone()[0] == 1
    finally:
        resumed.close()
        repo.close()


class ModelRateLimitedTransport(RelatedTransport):
    """Answer like RelatedTransport except on rate-limited models."""

    def __init__(self, limited_models, *, retry_after=None):
        super().__init__([])
        self.limited_models = set(limited_models)
        self.retry_after = retry_after
        self.models = []

    def dispatch(self, request, assignment):
        self.models.append(assignment.model)
        if assignment.model in self.limited_models:
            return TechnicalFailure(
                request.stage, request.logical_request_id,
                request.payload_fingerprint, "rate_limited",
                retry_after_seconds=self.retry_after, http_status=429,
            )
        return super().dispatch(request, assignment)


def _audited_rate_limit_exclusions(conn):
    """Rebuild every per-run exclusion from the durable attempt ledger alone."""
    rows = conn.execute(
        "SELECT a.provider_id, a.credential_id, a.model_id, "
        "d.retry_after_seconds, d.http_status "
        "FROM llm_dispatch_terminal_details d "
        "JOIN llm_dispatch_events e ON e.event_id = d.event_id "
        "JOIN llm_dispatch_attempts a "
        "ON a.dispatch_attempt_id = e.dispatch_attempt_id "
        "WHERE d.retry_cause = 'rate_limited'"
    ).fetchall()
    return {
        (provider, credential, model): (retry_after, status)
        for provider, credential, model, retry_after, status in rows
    }


def test_rate_limit_exclusions_are_reconstructible_from_attempt_audit(tmp_path):
    repo = _repo(tmp_path)
    transport = ModelRateLimitedTransport({"model-one"}, retry_after=90)
    announced = []
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV_TWO, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
        on_rate_limit_exclusion=lambda lane, retry_at: announced.append(lane),
    )
    try:
        runtime.execute(_task("Source text"), source_text="Source text")
        in_memory = dict(runtime._scheduler.rate_limit_exclusions())
        audited = _audited_rate_limit_exclusions(repo._conn)

        # No new schema: the typed attempt rows carry the excluded profile and
        # the provider's own hint, so every exclusion is in the run audit.
        assert set(audited) == set(in_memory) == set(announced)
        assert len(audited) == 1
        assert [profile[2] for profile in audited] == ["model-one"]
        assert set(audited.values()) == {(90, 429)}
        assert all(retry_at is not None for retry_at in in_memory.values())
    finally:
        runtime.close()
        repo.close()


def test_rate_limited_model_is_excluded_and_pair_continues_on_other_lane(tmp_path):
    repo = _repo(tmp_path)
    transport = ModelRateLimitedTransport({"model-one"})
    exclusions = []
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV_TWO, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
        on_rate_limit_exclusion=lambda lane, retry_at: exclusions.append(lane),
    )
    try:
        terminal = runtime.execute(_task("Source text"), source_text="Source text")

        assert terminal["status"] != "open"
        assert terminal.get("terminal_cause") != "jury1_technical"
        assert [lane[2] for lane in exclusions] == ["model-one"]
        assert transport.models.count("model-one") <= 1
        assert set(transport.models[1:]) <= {"model-two"}
        # Every excluded attempt stays in the run audit as a typed 429.
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_terminal_details "
            "WHERE retry_cause='rate_limited'"
        ).fetchone()[0] == transport.models.count("model-one")
    finally:
        runtime.close()
        repo.close()


def test_only_lane_rate_limited_stops_run_and_leaves_pair_open(tmp_path):
    # One second more than Verify waits out by itself.
    repo = _repo(tmp_path)
    runtime_path = tmp_path / "runtime.sqlite"
    transport = ModelRateLimitedTransport({"model-one"}, retry_after=121)
    first = ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, [], runtime_path),
        provider_metadata=PROVIDERS,
    )
    try:
        with pytest.raises(ProviderRateLimitedError) as stopped:
            first.execute(_task("Source text"), source_text="Source text")
        assert stopped.value.role == "jury1"
        assert [lane[2] for lane in stopped.value.lanes] == ["model-one"]
        assert stopped.value.retry_at_ms is not None
        assert transport.models == ["model-one"]
        state = first._run_repository.pair_state(
            claim_id="claim-1", ref_id="ref-1", scope="fulltext")
        assert state is not None and state["status"] == "open"
        assert "jury1_technical" not in repr(state)
        # The stop is explained by the audited attempts alone.
        assert set(_audited_rate_limit_exclusions(repo._conn)) == set(
            stopped.value.lanes)
    finally:
        first.close()

    # Resume retries the same lane once the provider allows it: the stop
    # neither disabled the lane nor spent the pair's technical budget.
    resumed_transport = FailureTransport()
    resumed = ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=resumed_transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, [], runtime_path),
        provider_metadata=PROVIDERS,
    )
    try:
        now = [10**15]  # the sleeper advances the clock (technical back-off waits)
        resumed._scheduler._sleep = lambda seconds: now.__setitem__(0, now[0] + round(seconds * 1000))
        resumed._scheduler._clock = lambda: now[0]
        terminal = resumed.execute(_task("Source text"), source_text="Source text")
        assert terminal["status"] == "exhausted"
        assert len(resumed_transport.stages) == 3
    finally:
        resumed.close()
        repo.close()


@pytest.mark.parametrize("failure_point", ["post_dispatch", "terminal_write"])
def test_res_01_completed_answer_resumes_without_provider_recall(
    tmp_path, monkeypatch, failure_point,
):
    run_path = tmp_path / "run"
    run_path.mkdir()
    repo = _repo(run_path)
    events = []
    runtime_path = tmp_path / "runtime.sqlite"
    transport = RelatedTransport(events)
    first = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=transport,
        runtime_repository=ObservedRuntimeRepository(
            repo._conn, events, runtime_path
        ),
        provider_metadata=PROVIDERS,
    )
    task = _task("Source text")

    def fail_after_dispatch(*_args):
        raise RuntimeError("simulated post-dispatch crash")

    try:
        if failure_point == "terminal_write":
            # Fail at the second statement of terminal publication, after its
            # pair-state UPDATE. The authoritative transaction must roll back.
            repo._conn.execute("""
                CREATE TEMP TRIGGER fail_verify_terminal
                BEFORE INSERT ON verification_pair_transitions
                BEGIN SELECT RAISE(ABORT, 'simulated terminal storage failure'); END
            """)
            with pytest.raises(sqlite3.IntegrityError, match="simulated terminal storage failure"):
                first.execute(task, source_text="Source text")
        else:
            with monkeypatch.context() as crash:
                crash.setattr(runtime_module.RunLedger, "append", fail_after_dispatch)
                with pytest.raises(RuntimeError, match="simulated post-dispatch crash"):
                    first.execute(task, source_text="Source text")
    finally:
        first.close()
        repo.close()

    repo = RunRepository.open(str(run_path))
    assert transport.calls == 4
    assert repo.get_verification_pair_state(
        claim_id="claim-1", ref_id="ref-1", scope="fulltext"
    )["status"] == "open"
    assert repo._conn.execute(
        "SELECT COUNT(*) FROM verification_pair_transitions"
    ).fetchone()[0] == 0

    resumed = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=transport,
        runtime_repository=ObservedRuntimeRepository(
            repo._conn, events, runtime_path
        ),
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = resumed.execute(task, source_text="Source text")
        assert terminal["status"] == "accepted"
        assert terminal["terminal_outcome"] == "related"
        assert transport.calls == 4
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_attempts"
        ).fetchone()[0] == 4
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM verification_pair_transitions"
        ).fetchone()[0] == 1
    finally:
        resumed.close()
        repo.close()


def test_an_uncertain_jury2_answer_is_replayed_without_calling_anyone_again(
    tmp_path,
):
    repo = _repo(tmp_path)
    runtime_path = tmp_path / "runtime.sqlite"
    provider = Jury2UncertainTransport(
        "Evidence for the exact claim."
    )
    task = _task("Evidence for the exact claim.")
    first = ClaimEvidenceRuntime.for_run(
        repo,
        ENV_JURY2,
        run_id="run-1",
        transport=provider,
        runtime_repository=CrashAfterCompletedAnswer(
            repo._conn, [], runtime_path, 5
        ),
        provider_metadata=PROVIDERS,
    )
    try:
        with pytest.raises(FatalDispatchError, match="terminal audit"):
            first.execute(task, source_text="Evidence for the exact claim.")
    finally:
        first.close()
    assert provider.calls == 5
    assert provider.jury2_calls == 1

    resumed = ClaimEvidenceRuntime.for_run(
        repo,
        ENV_JURY2,
        run_id="run-1",
        transport=provider,
        runtime_repository=ObservedRuntimeRepository(
            repo._conn, [], runtime_path
        ),
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = resumed.execute(
            task, source_text="Evidence for the exact claim."
        )
        assert terminal["status"] == "uncertain"
        assert terminal["terminal_outcome"] == "supports"
        assert terminal["terminal_cause"] == "jury2_provider_uncertain"
        assert provider.calls == 5
        assert provider.jury2_calls == 1
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM verification_candidates"
        ).fetchone()[0] == 1
        assert [row[0] for row in repo._conn.execute(
            "SELECT event_type FROM verification_candidate_events ORDER BY event_type"
        )] == ["guard_accepted", "terminal"]
    finally:
        resumed.close()
        repo.close()


@pytest.mark.parametrize(
    ("branch", "crash_after", "expected_calls", "expected_outcome"),
    [
        ("related", 1, 4, "related"),
        ("related", 2, 4, "related"),
        ("related", 3, 4, "related"),
        ("related", 4, 4, "related"),
        ("support", 1, 4, "supports"),
        ("support", 2, 4, "supports"),
        ("support", 3, 4, "supports"),
        ("support", 4, 4, "supports"),
    ],
)
def test_completed_jury1_gate_resumes_without_recalling_prior_gate(
    tmp_path, branch, crash_after, expected_calls, expected_outcome,
):
    repo = _repo(tmp_path)
    events = []
    runtime_path = tmp_path / "runtime.sqlite"
    transport = (
        RelatedTransport(events)
        if branch == "related"
        else Jury2YesTransport("Evidence for the exact claim.")
    )
    source_text = (
        "Source text"
        if branch == "related"
        else "Evidence for the exact claim."
    )
    task = _task(source_text)
    first = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=transport,
        runtime_repository=CrashAfterCompletedAnswer(
            repo._conn, events, runtime_path, crash_after
        ),
        provider_metadata=PROVIDERS,
    )
    try:
        with pytest.raises(FatalDispatchError, match="terminal audit"):
            first.execute(task, source_text=source_text)
    finally:
        first.close()
    assert transport.calls == crash_after

    resumed = ClaimEvidenceRuntime.for_run(
        repo,
        ENV,
        run_id="run-1",
        transport=transport,
        runtime_repository=ObservedRuntimeRepository(
            repo._conn, events, runtime_path
        ),
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = resumed.execute(task, source_text=source_text)
        assert terminal["status"] == "accepted"
        assert terminal["terminal_outcome"] == expected_outcome
        assert transport.calls == expected_calls
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_attempts"
        ).fetchone()[0] == expected_calls
    finally:
        resumed.close()
        repo.close()


class DescribedPartialTransport(Jury2YesTransport):
    """A partial verdict whose explanation carries the given descriptive notes."""

    def __init__(self, exact_text, notes):
        super().__init__(exact_text)
        self.notes = notes

    def dispatch(self, request, assignment):
        reply = super().dispatch(request, assignment)
        if request.stage == "full_support_gate":
            return replace(reply, decision=FullSupportGateDecision(False))
        if request.stage == "explanation_evidence":
            return replace(reply, decision=replace(
                reply.decision, unsupported_content="the wider population", **self.notes,
            ))
        return reply


@pytest.mark.parametrize("notes", [
    {"citation_role": "premise", "discrepancies": ("scope", "causality")},
    {"citation_role": "finding"},
    {"discrepancies": ("certainty",)},
    {"diagnostics_status": "invalid"},
    {},
])
def test_explanation_notes_survive_a_crash_before_the_candidate_is_recorded(tmp_path, notes):
    source_text = "Evidence for the exact claim."
    recorded = []
    for name, crash in (("whole", False), ("resumed", True)):
        folder = tmp_path / name
        folder.mkdir()
        repo, events, runtime_path = _repo(folder), [], folder / "runtime.sqlite"
        transport = DescribedPartialTransport(source_text, notes)
        repositories = [ObservedRuntimeRepository(repo._conn, events, runtime_path)]
        if crash:
            repositories.insert(0, CrashAfterCompletedAnswer(repo._conn, events, runtime_path, 4))
        try:
            for repository in repositories:
                runtime = ClaimEvidenceRuntime.for_run(
                    repo, ENV, run_id="run-1", transport=transport,
                    runtime_repository=repository, provider_metadata=PROVIDERS,
                )
                try:
                    if repository is not repositories[-1]:
                        with pytest.raises(FatalDispatchError, match="terminal audit"):
                            runtime.execute(_task(source_text), source_text=source_text)
                        assert repo._conn.execute(
                            "SELECT COUNT(*) FROM verification_candidates").fetchone()[0] == 0
                        continue
                    terminal = runtime.execute(_task(source_text), source_text=source_text)
                finally:
                    runtime.close()
            assert terminal["terminal_outcome"] == "partial"
            assert transport.calls == 4
            recorded.append(json.loads(repo._conn.execute(
                "SELECT explanation_fields_json FROM verification_candidates").fetchone()[0]))
        finally:
            repo.close()

    whole, resumed = recorded
    assert resumed == whole
    assert {key: whole.get(key) for key in ("citation_role", "discrepancies", "diagnostics_status")} == {
        "citation_role": notes.get("citation_role"),
        "discrepancies": list(notes["discrepancies"]) if "discrepancies" in notes else None,
        "diagnostics_status": notes.get("diagnostics_status"),
    }


def test_res_01_missing_429_projection_replays_before_next_provider(
    tmp_path,
):
    run_path = tmp_path / "run"
    run_path.mkdir()
    repo = _repo(run_path)
    events = []
    runtime_path = tmp_path / "runtime.sqlite"
    transport = RateThenRelatedTransport(events)
    first = ClaimEvidenceRuntime.for_run(
        repo,
        ENV_TWO,
        run_id="run-1",
        transport=transport,
        runtime_repository=CrashControlRuntimeRepository(
            repo._conn, events, runtime_path
        ),
        provider_metadata=PROVIDERS,
    )
    task = _task("Source text")
    try:
        with pytest.raises(
            FatalDispatchError,
            match="terminal audit or shared replay failed",
        ):
            first.execute(task, source_text="Source text")
    finally:
        first.close()

    assert transport.calls == 1
    cooldown_status = repo._conn.execute(
        "SELECT cooldown.status "
        "FROM llm_dispatch_events AS event "
        "JOIN llm_dispatch_scheduler_controls AS control "
        "ON control.event_id = event.event_id "
        "JOIN llm_dispatch_scheduler_cooldowns AS cooldown "
        "ON cooldown.event_id = control.event_id "
        "WHERE event.event_type = 'failed'"
    ).fetchone()[0]
    assert cooldown_status == "cooldown"

    shared = ObservedRuntimeRepository(repo._conn, events, runtime_path)
    resumed = ClaimEvidenceRuntime.for_run(
        repo,
        ENV_TWO,
        run_id="run-1",
        transport=transport,
        runtime_repository=shared,
        provider_metadata=PROVIDERS,
    )
    try:
        controls = shared.scheduler_controls()
        assert dict(controls["key_eligibility_ms"])[
            ("alpha", "alpha:1")
        ] > 0
        terminal = resumed.execute(task, source_text="Source text")
        assert terminal["status"] == "accepted"
        assert [row.credential_alias for row in transport.assignments] == [
            "alpha:1",
            "alpha:2",
            "alpha:2",
            "alpha:2",
            "alpha:2",
        ]
        assert transport.calls == 5
        assert shared.replay_scheduler_controls() == 0
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_attempts"
        ).fetchone()[0] == 5
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM verification_pair_transitions"
        ).fetchone()[0] == 1
    finally:
        resumed.close()
        repo.close()


def test_credential_invalid_quarantine_is_local_to_the_execution(tmp_path):
    repo = _repo(tmp_path)
    events = []
    shared = ObservedRuntimeRepository(repo._conn, events)
    transport = InvalidThenRelatedTransport(events)

    runtime = ClaimEvidenceRuntime.for_run(
        repo,
        ENV_TWO,
        run_id="run-1",
        transport=transport,
        runtime_repository=shared,
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = runtime.execute(
            _task("Source text"), source_text="Source text"
        )
        assert terminal["status"] == "accepted"
        assert [row.credential_alias for row in transport.assignments] == [
            "alpha:1",
            "alpha:2",
            "alpha:2",
            "alpha:2",
            "alpha:2",
        ]
        # The rejection quarantines the key for this execution only: nothing
        # shared marks it disabled for a later run.
        assert ("alpha", "alpha:1") not in shared.scheduler_controls()[
            "disabled_credentials"
        ]
    finally:
        runtime.close()
        repo.close()


def test_runtime_persists_jury2_candidate_and_terminal_once(tmp_path):
    repo = _repo(tmp_path)
    source_text = "Evidence for the exact claim."
    transport = Jury2YesTransport(source_text)
    runtime = ClaimEvidenceRuntime.for_run(
        repo,
        ENV_JURY2,
        run_id="run-1",
        transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    task = _task(source_text)
    try:
        terminal = runtime.execute(task, source_text=source_text)
        assert terminal["status"] == "accepted"
        assert terminal["terminal_outcome"] == "supports"
        assert transport.calls == 5
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM verification_candidates"
        ).fetchone()[0] == 1
        candidate = repo._conn.execute(
            "SELECT fingerprint, outcome, claim_hash, source_hash FROM verification_candidates"
        ).fetchone()
        grounding = repo._conn.execute(
            "SELECT span_id, raw_start, raw_end, text FROM verification_candidate_grounding"
        ).fetchone()
        assert candidate[0] == candidate_fingerprint(
            outcome=candidate[1], evidence=(source_text,),
            outcome_fields={"claim_hash": candidate[2], "source_hash": candidate[3],
                            "supported_part": "The source establishes its complete assigned role.", "incompatible_proposition": None,
                            "reason": None},
            grounded=({"span_id": grounding[0], "raw_start": grounding[1],
                       "raw_end": grounding[2], "text": grounding[3],
                       "source_hash": candidate[3]},),
            version=FINGERPRINT_VERSION_V2,
        )
        events = {
            row[0] for row in repo._conn.execute(
                "SELECT event_type FROM verification_candidate_events"
            )
        }
        assert events == {"guard_accepted", "jury2_yes", "terminal"}

        assert runtime.execute(task, source_text=source_text) == terminal
        assert transport.calls == 5
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM verification_pair_transitions"
        ).fetchone()[0] == 1
    finally:
        runtime.close()
        repo.close()


def test_prepare_task_freezes_exact_claim_and_complete_source():
    payload, context = ClaimEvidenceRuntime.prepare_task(
        {"sentence": "Claim", "context_window": "Manuscript context.", "marker_raw": "[1]"}, "Source text",
    )

    assert payload == {
        "claim": "Claim",
        "claim_context": "Manuscript context.",
        "citation_marker": "[1]",
    }
    assert context["mode"] == "full_text"
    assert context["text"] == "Source text"


def test_prepare_task_resolves_medium_and_small_profiles_to_frozen_rag(monkeypatch):
    source = "Alpha evidence. Beta evidence."
    retrieval = Bm25RetrievalResult(
        ((0, len("Alpha evidence.")),),
        ALGORITHM_ID,
        (
            ("library", "bm25s-0.3.17"),
            ("neighbor_window", 1),
            ("tokenizer", "unicode-word-casefold-v1"),
        ),
    )
    calls = []

    def select(catalog, query, *, budget):
        calls.append((catalog.source_hash, query, budget))
        return retrieval

    monkeypatch.setattr(task_module, "select_bm25_ranges", select)

    _, medium = ClaimEvidenceRuntime.prepare_task(
        {"sentence": "Alpha", "context_window": "Manuscript context.", "marker_raw": "[1]"},
        source,
        context_settings=ContextSettings("auto", "medium", 15),
    )
    _, small = ClaimEvidenceRuntime.prepare_task(
        {"sentence": "Alpha", "context_window": "Manuscript context.", "marker_raw": "[1]"},
        source,
        context_settings=ContextSettings("auto", "small", 15),
    )
    _, short_medium = ClaimEvidenceRuntime.prepare_task(
        {"sentence": "Alpha", "context_window": "Manuscript context.", "marker_raw": "[1]"},
        source,
        context_settings=ContextSettings("auto", "medium", len(source)),
    )

    assert medium["mode"] == small["mode"] == "extractive_rag"
    assert medium["text"] == small["text"] == "Alpha evidence."
    assert medium["retrieval_algorithm"] == small["retrieval_algorithm"] == ALGORITHM_ID
    assert medium["retrieval_config"] == small["retrieval_config"] == dict(retrieval.config)
    assert short_medium["mode"] == "full_text"
    assert len(calls) == 2


def test_prepare_task_propagates_optional_bm25_dependency_failure(monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise Bm25DependencyUnavailable(
            "bm25s==0.3.17 is required; install with "
            "pip install -r requirements-rag.txt"
        )

    monkeypatch.setattr(task_module, "select_bm25_ranges", unavailable)

    with pytest.raises(Bm25DependencyUnavailable, match="requirements-rag.txt"):
        ClaimEvidenceRuntime.prepare_task(
            {
                "sentence": "Claim",
                "context_window": "Manuscript context.",
                "marker_raw": "[1]",
            },
            "Source text",
            context_settings=ContextSettings("extractive_rag", "large", 20),
        )


def test_full_text_cap_failure_names_source_and_both_lengths(monkeypatch):
    from core.app.phases import verify as verify_phase

    source = "Drug X reduced mortality in the pilot cohort. " * 3
    monkeypatch.setenv("CITATION_VERIFIER_VERIFY_CONTEXT_MODE", "full_text")
    monkeypatch.setenv("CITATION_VERIFIER_CONTEXT_PROFILE", "large")
    monkeypatch.setenv("CITATION_VERIFIER_MAX_SOURCE_CHARS", "100")

    with pytest.raises(SystemExit) as raised:
        verify_phase._claim_evidence_task(
            {"id": "c1", "sentence": "Drug X reduced mortality [1].",
             "context_window": "Drug X reduced mortality [1].", "marker_raw": "[1]"},
            {"id": "r1"},
            "fulltext_complete",
            source,
            source_text_id="source-text-7",
            source_text_sha256="a" * 64,
        )

    message = str(raised.value)
    assert "source-text-7" in message
    assert f"{len(source)} characters" in message
    assert "budget of 100 characters" in message
    assert "CITATION_VERIFIER_MAX_SOURCE_CHARS" in message


@pytest.mark.parametrize(
    "claim_id,ref_id,stage,error_codes",
    [
        ("claim-ac5ef49ffa", "ref-5c57f22567", "full_support_gate", ("response_content_empty",) * 3),
        ("claim-4867145c4a", "ref-5c57f22567", "support_gate", ("response_content_empty",) * 3),
        ("claim-bbf1895f59", "ref-5ccbc34d93", "full_support_gate", ("response_content_empty",) * 3),
        ("claim-1f89f83ef5", "ref-6f6cbaea76", "full_support_gate", ("response_content_empty",) * 3),
        ("claim-a5b7833c1e", "ref-1bdfecb042", "jury2", ("response_content_empty",) * 3),
        ("claim-557652c903", "ref-3e3e4018e9", "jury2", ("response_content_empty", "json_object_missing", "response_content_empty")),
    ],
)
def test_thesis_provider_protocol_failures_exhaust_one_immutable_request(
    tmp_path, claim_id, ref_id, stage, error_codes,
):
    """The thesis failures are provider exhaustion, never missing source text."""
    class EmptyStageTransport(Jury2YesTransport):
        def __init__(self):
            super().__init__("NCCN guideline passage.")
            self.failed_requests = []
            self.failed_lanes = []

        def dispatch(self, request, assignment):
            if request.stage == stage:
                error = error_codes[len(self.failed_requests)]
                self.failed_requests.append(request)
                self.failed_lanes.append(assignment.lane_id)
                return TechnicalFailure(
                    request.stage, request.logical_request_id,
                    request.payload_fingerprint, "provider_failure",
                    detail="protocol_invalid", protocol_error_code=error,
                    response_hash="a" * 64,
                )
            return super().dispatch(request, assignment)

    repo = _repo(tmp_path)
    transport = EmptyStageTransport()
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV_JURY2, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    try:
        task = _task_for_pair("NCCN guideline passage.", claim_id, ref_id)
        terminal = runtime.execute(task, source_text="NCCN guideline passage.")
        # A lost Jury2 keeps the verdict Jury1 had already given.
        assert (
            terminal["status"], terminal["terminal_cause"], terminal["terminal_outcome"],
        ) == (("uncertain", "jury2_technical", "supports") if stage == "jury2"
              else ("exhausted", "jury1_technical", None))
        assert len(transport.failed_requests) == 3
        assert len({request.logical_request_id for request in transport.failed_requests}) == 1
        assert len({request.payload for request in transport.failed_requests}) == 1
        assert len(set(transport.failed_lanes)) == 1
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_events WHERE event_type='failed'"
        ).fetchone()[0] == 3
    finally:
        runtime.close()
        repo.close()


def test_empty_provider_reply_rotates_to_another_configured_credential(tmp_path):
    class EmptyThenRelated(RelatedTransport):
        def __init__(self):
            super().__init__([])
            self.attempts = []

        def dispatch(self, request, assignment):
            self.attempts.append((request, assignment))
            if len(self.attempts) == 1:
                return TechnicalFailure(
                    request.stage, request.logical_request_id,
                    request.payload_fingerprint, "provider_failure",
                    detail="protocol_invalid", protocol_error_code="response_content_empty",
                    response_hash="a" * 64,
                )
            return super().dispatch(request, assignment)

    repo = _repo(tmp_path)
    transport = EmptyThenRelated()
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV_TWO, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    try:
        terminal = runtime.execute(_task("Source text"), source_text="Source text")
        assert terminal["status"] == "accepted"
        first_request, first_assignment = transport.attempts[0]
        retry_request, retry_assignment = transport.attempts[1]
        assert first_request.logical_request_id == retry_request.logical_request_id
        assert first_request.payload == retry_request.payload
        assert first_assignment.credential_alias != retry_assignment.credential_alias
        assert first_assignment.model != retry_assignment.model
    finally:
        runtime.close()
        repo.close()


class _Frozen(threading.Event):
    """Block the calling thread for good: the driver died at this point."""

    def freeze(self):
        self.set()
        threading.Event().wait()


class KillAfterStartTransport(RelatedTransport):
    def __init__(self, frozen):
        super().__init__([])
        self.frozen = frozen

    def dispatch(self, request, assignment):
        self.calls += 1
        self.frozen.freeze()


def _kill_driver(repo, tmp_path, monkeypatch, *, after="start"):
    """Leave a live lease (leased, or leased+started) as a killed driver would.

    The driver thread is parked forever at the kill point (a daemon thread that
    never resumes), so no later audit write can happen from it.
    """
    frozen = _Frozen()
    if after == "lease":
        monkeypatch.setattr(
            runtime_module.ClaimEvidenceRunRepository, "start_dispatch",
            lambda self, **_kwargs: frozen.freeze(),
        )
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=KillAfterStartTransport(frozen),
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    threading.Thread(
        target=lambda: runtime.execute(_task("Source text"), source_text="Source text"),
        daemon=True,
    ).start()
    assert frozen.wait(10)
    monkeypatch.undo()
    return repo._conn.execute(
        "SELECT dispatch_attempt_id FROM llm_dispatch_leases WHERE status='live'"
    ).fetchall()


def _claim(tmp_path, *, crash_recovered=False):
    if crash_recovered:  # as the recovery before the claim does
        from core.app.runtime.run_ownership import judge_recovered_session

        judge_recovered_session(str(tmp_path))
    from core.app.runtime.driver_session import _claim_driver_session

    return _claim_driver_session(
        {"run_dir": str(tmp_path), "phase": "verify"},
        resumed=True, crash_recovered=crash_recovered,
    )


def _resume_runtime(repo, transport):
    return ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )


@pytest.mark.parametrize("after", ["start", "lease"])
def test_killed_driver_lease_is_abandoned_by_session_claim_and_pair_completes(
    tmp_path, monkeypatch, capsys, after
):
    from core.app.runtime.driver_session import _end_driver_session
    from core.verify.claim_evidence.application.controller import ControllerError

    repo = _repo(tmp_path)
    try:
        assert len(_kill_driver(repo, tmp_path, monkeypatch, after=after)) == 1
        # Same-session resume refuses a live lease: unchanged fail-closed rule.
        with pytest.raises(ControllerError):
            _resume_runtime(repo, RelatedTransport([]))
        capsys.readouterr()
        session = _claim(tmp_path, crash_recovered=True)
        assert "[verify] recovered 1 interrupted model call(s)" in capsys.readouterr().out
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_leases WHERE status='live'"
        ).fetchone()[0] == 0
        rows = repo._conn.execute(
            "SELECT e.event_type, d.technical_result, d.retry_cause "
            "FROM llm_dispatch_events e JOIN llm_dispatch_terminal_details d "
            "ON d.event_id = e.event_id WHERE e.event_type='abandoned'"
        ).fetchall()
        assert [tuple(r) for r in rows] == [("abandoned", "not_started", "lease_expired")]
        transport = RelatedTransport([])
        runtime = _resume_runtime(repo, transport)
        try:
            terminal = runtime.execute(_task("Source text"), source_text="Source text")
        finally:
            runtime.close()
        assert terminal["status"] == "accepted"
        assert transport.calls > 0
        _end_driver_session(str(tmp_path), session, status="completed")
    finally:
        repo.close()


def test_second_driver_within_heartbeat_window_is_refused_and_keeps_lease(
    tmp_path, monkeypatch
):
    repo = _repo(tmp_path)
    try:
        assert len(_kill_driver(repo, tmp_path, monkeypatch)) == 1
        _claim(tmp_path, crash_recovered=True)
        with pytest.raises(SystemExit):
            _claim(tmp_path)
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_events WHERE event_type='abandoned'"
        ).fetchone()[0] == 1
    finally:
        repo.close()


def test_repeated_driver_kills_on_one_stage_end_exhausted(tmp_path, monkeypatch):
    from core.app.runtime.driver_session import _end_driver_session

    repo = _repo(tmp_path)
    try:
        for _ in range(3):
            _kill_driver(repo, tmp_path, monkeypatch)
            _end_driver_session(str(tmp_path), _claim(tmp_path, crash_recovered=True),
                                status="interrupted")
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_events WHERE event_type='abandoned'"
        ).fetchone()[0] == 3
        runtime = _resume_runtime(repo, RelatedTransport([]))
        try:
            terminal = runtime.execute(_task("Source text"), source_text="Source text")
        finally:
            runtime.close()
        assert terminal["status"] == "exhausted"
    finally:
        repo.close()


class AlwaysRejectedTransport(RelatedTransport):
    """Reject every call with HTTP 401 and remember which key was used."""

    def __init__(self):
        super().__init__([])
        self.aliases = []

    def dispatch(self, request, assignment):
        self.calls += 1
        self.aliases.append(assignment.credential_alias)
        return TechnicalFailure(
            request.stage, request.logical_request_id,
            request.payload_fingerprint, "credential_invalid", http_status=401,
        )


class AliasRelatedTransport(RelatedTransport):
    def __init__(self):
        super().__init__([])
        self.aliases = []

    def dispatch(self, request, assignment):
        self.aliases.append(assignment.credential_alias)
        return super().dispatch(request, assignment)


def _rejected_runtime(repo, env, transport, announced=None):
    return ClaimEvidenceRuntime.for_run(
        repo, env, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
        on_credential_rejected=(announced.append if announced is not None else None),
    )


def test_rejected_key_is_skipped_for_this_execution_and_tried_again_by_the_next(tmp_path):
    repo = _repo(tmp_path)
    rejected, announced = AlwaysRejectedTransport(), []
    runtime = _rejected_runtime(repo, ENV, rejected, announced)
    try:
        first = runtime.execute(
            _task_for_pair("Source text", "claim-1", "ref-1"), source_text="Source text")
        calls_after_first = rejected.calls
        later = runtime.execute(
            _task_for_pair("Source text", "claim-2", "ref-2"), source_text="Source text")
    finally:
        runtime.close()
    try:
        assert first["status"] == "exhausted" and later["status"] == "exhausted"
        assert calls_after_first == 1
        assert rejected.calls == 1  # later pairs made zero calls on the rejected key
        assert announced == [("alpha", "alpha:1")]
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM llm_dispatch_terminal_details "
            "WHERE technical_result='credential_invalid'"
        ).fetchone()[0] == 1  # audit stays durable
        # A new execution with the same key calls the provider again.
        again = AliasRelatedTransport()
        runtime = _rejected_runtime(repo, ENV, again)
        try:
            terminal = runtime.execute(
                _task_for_pair("Source text", "claim-3", "ref-3"), source_text="Source text")
        finally:
            runtime.close()
        assert terminal["status"] == "accepted"
        assert again.aliases and set(again.aliases) == {"alpha:1"}
    finally:
        repo.close()


def test_credential_rejection_never_disables_shared_credential_state(tmp_path):
    repo = _repo(tmp_path)
    runtime_path = tmp_path / "runtime.sqlite"
    shared = ObservedRuntimeRepository(repo._conn, [], runtime_path)
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=AlwaysRejectedTransport(),
        runtime_repository=shared, provider_metadata=PROVIDERS,
    )
    try:
        runtime.execute(_task("Source text"), source_text="Source text")
        assert shared.scheduler_controls()["disabled_credentials"] == frozenset()
    finally:
        runtime.close()
        repo.close()
    check = sqlite3.connect(runtime_path)
    try:
        assert check.execute(
            "SELECT COUNT(*) FROM credential_state WHERE disabled = 1"
        ).fetchone()[0] == 0
    finally:
        check.close()


def test_end_of_phase_warning_reads_the_failed_credential_attempts(
    tmp_path, capsys, monkeypatch,
):
    import core.verify.claim_evidence.adapters.llm.registry as registry
    from core.app.runtime.credentials import _print_phase_credential_warnings

    monkeypatch.setattr(registry, "registered_provider_metadata", lambda: PROVIDERS)

    repo = _repo(tmp_path)
    runtime = _rejected_runtime(repo, ENV, AlwaysRejectedTransport())
    try:
        runtime.execute(_task("Source text"), source_text="Source text")
        capsys.readouterr()
        _print_phase_credential_warnings(str(tmp_path), "verify", since="2000-01-01")
        err = capsys.readouterr().err
        assert err.startswith("[warning] Verify: alpha rejected the API credential (")
        assert "$ALPHA_KEYS" in err and "HTTP 401" in err and "key-one" not in err
        _print_phase_credential_warnings(str(tmp_path), "verify", since="9999-01-01")
        assert capsys.readouterr().err == ""
    finally:
        runtime.close()
        repo.close()


def test_stored_terminal_requires_the_same_claim_text(tmp_path):
    repo = _repo(tmp_path)
    transport = RelatedTransport([])
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    try:
        first = runtime.execute(_task("Source text"), source_text="Source text")
        calls = transport.calls
        assert first["status"] == "accepted" and calls > 0
        again = runtime.execute(_task("Source text"), source_text="Source text")
        assert again["status"] == "accepted" and transport.calls == calls
        negated = _task("Source text")
        negated["claim_evidence_payload"] = {
            **negated["claim_evidence_payload"], "claim": "It is not true that Claim",
        }
        with pytest.raises(runtime_module.RuntimeError, match="different claim text"):
            runtime.execute(negated, source_text="Source text")
        assert transport.calls == calls
    finally:
        runtime.close()
        repo.close()


def test_stored_terminal_accepts_marker_annotated_claim_text(tmp_path):
    sentence = "Claim [1]."
    repo = _repo(tmp_path)
    repo.replace_parse_payload(
        claims=[{
            "id": "claim-1", "sentence": sentence,
            "context_window": f"Intro. {sentence} Outro.", "marker_raw": "[1]",
            "marker_numbers": [1], "parser_sentence_index": 0,
            "marker_group_index": 0, "marker_group_count": 1,
            "marker_start": 6, "marker_end": 9, "marker_display": "[1]", "claim_order": 0,
        }],
        references=[{"id": "ref-1", "ref_number": 1, "raw_entry": "One"}],
        citations=[{"claim_id": "claim-1", "ref_id": "ref-1", "ref_number": 1}],
    )
    transport = RelatedTransport([])
    runtime = ClaimEvidenceRuntime.for_run(
        repo, ENV, run_id="run-1", transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, []),
        provider_metadata=PROVIDERS,
    )
    task = _task("Source text")
    task["claim_evidence_payload"], task["effective_context"] = (
        ClaimEvidenceRuntime.prepare_task(
            {"sentence": sentence, "context_window": f"Intro. {sentence} Outro.",
             "marker_raw": "[1]"}, "Source text"))
    try:
        first = runtime.execute(task, source_text="Source text")
        calls = transport.calls
        stored = repo._conn.execute(
            "SELECT claim_text FROM llm_jury1_request_payloads").fetchall()
        assert stored and all("[THIS SOURCE]" in row[0] for row in stored)
        again = runtime.execute(task, source_text="Source text")
        assert again["status"] == first["status"] and transport.calls == calls
        changed = {**task, "claim_evidence_payload": {
            **task["claim_evidence_payload"], "claim": "It is not true that Claim [1].",
        }}
        with pytest.raises(runtime_module.RuntimeError, match="different claim text"):
            runtime.execute(changed, source_text="Source text")
        assert transport.calls == calls
    finally:
        runtime.close()
        repo.close()


# --- GB-RUNTIME: B11-01 (key rotated in its slot) and B11-02 (lane scope) ---

def _repo_for_run(path, run_id):
    path.mkdir()
    repository = RunRepository.create(
        str(path), run_id=run_id, input_path="input.pdf", input_sha256="a" * 64,
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="fixture",
    )
    repository.replace_parse_payload(claims=[], references=[], citations=[])
    return repository


def _shared_run(path, run_id, env, transport, runtime_path, task_ids=("claim-1", "ref-1"), announced=None):
    repo = _repo_for_run(path, run_id)
    runtime = ClaimEvidenceRuntime.for_run(
        repo, env, run_id=run_id, transport=transport,
        runtime_repository=ObservedRuntimeRepository(repo._conn, [], runtime_path),
        provider_metadata=PROVIDERS,
        on_lane_unavailable=(announced.append if announced is not None else None),
    )
    return repo, runtime


def test_a_new_run_accepts_a_key_rotated_into_the_same_slot(tmp_path):
    # B11-01 (probe b11/q02 "rotate", q01 runs C-E): run A binds alpha:1 to
    # key-one in the shared state dir; a key replaced in the same variable
    # and position must not fail every later run.
    runtime_path = tmp_path / "runtime.sqlite"
    statuses = []
    for name, key in (("a", "key-one"), ("b", "key-rotated"), ("d", "key-rotated"), ("e", "key-one")):
        repo, runtime = _shared_run(
            tmp_path / name, f"run-{name}", {**ENV, "ALPHA_KEYS": key},
            RelatedTransport([]), runtime_path)
        try:
            statuses.append(runtime.execute(
                _task("Source text"), source_text="Source text")["status"])
        finally:
            runtime.close()
            repo.close()
    assert statuses == ["accepted"] * 4
    check = sqlite3.connect(runtime_path)
    try:
        identities = check.execute(
            "SELECT credential_id, credential_fingerprint FROM credentials ORDER BY credential_id"
        ).fetchall()
    finally:
        check.close()
    import hashlib
    one, rotated = (hashlib.sha256(k.encode()).hexdigest() for k in ("key-one", "key-rotated"))
    assert identities == [("alpha:1", one), (f"alpha:1#{rotated}", rotated)]


class AlwaysUnavailableTransport(RelatedTransport):
    def __init__(self):
        super().__init__([])

    def dispatch(self, request, assignment):
        self.calls += 1
        return TechnicalFailure(
            request.stage, request.logical_request_id,
            request.payload_fingerprint, "lane_unavailable", http_status=403,
        )


def test_an_unavailable_lane_is_skipped_for_this_run_and_tried_again_by_the_next(tmp_path):
    # B11-02, decision D-3 (probes b11/q02 "403", q03 gemini_cli, q04 old
    # Ollama): the lane is off for the run that met the failure, announced
    # once; the shared state dir never switches it off for later runs.
    runtime_path = tmp_path / "runtime.sqlite"
    unavailable, announced = AlwaysUnavailableTransport(), []
    repo, runtime = _shared_run(
        tmp_path / "a", "run-a", ENV, unavailable, runtime_path, announced=announced)
    try:
        first = runtime.execute(
            _task_for_pair("Source text", "claim-1", "ref-1"), source_text="Source text")
        calls_after_first = unavailable.calls
        later = runtime.execute(
            _task_for_pair("Source text", "claim-2", "ref-2"), source_text="Source text")
    finally:
        runtime.close()
        repo.close()
    assert first["status"] == "exhausted" and later["status"] == "exhausted"
    assert calls_after_first == 1 and unavailable.calls == 1
    assert announced == [("alpha", "alpha:1", "model-one")]
    healed = RelatedTransport([])
    repo, runtime = _shared_run(tmp_path / "b", "run-b", ENV, healed, runtime_path)
    try:
        terminal = runtime.execute(_task("Source text"), source_text="Source text")
    finally:
        runtime.close()
        repo.close()
    assert healed.calls > 0 and terminal["status"] == "accepted"
