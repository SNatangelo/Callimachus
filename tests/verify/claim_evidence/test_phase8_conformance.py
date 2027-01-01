# tests/verify/claim_evidence/test_phase8_conformance.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused offline Phase 8 conformance checks."""
import hashlib
import json
import logging
import sqlite3
import threading
import time
from dataclasses import asdict
from types import SimpleNamespace

import pytest

import core.verify.claim_evidence.adapters.llm.transport as transport_module
import core.verify.claim_evidence.runtime as runtime_module
from core.infra.db import RunRepository
from core.report.render import render
from core.verify.backends.errors import BackendError
from core.verify.claim_evidence import ClaimEvidenceRuntime
from core.verify.claim_evidence.adapters.llm.credentials import Credential, CredentialResolver
from core.verify.claim_evidence.adapters.llm.registry import ProviderAdapter, ProviderRegistry
from core.verify.claim_evidence.adapters.llm.transport import ClaimEvidenceTransport
from core.verify.claim_evidence.adapters.runtime_repository import RuntimeRepository
from core.verify.claim_evidence.application.ports import ProviderRateLimitedError
from core.verify.claim_evidence.application.scheduler import ClaimEvidenceScheduler
from core.verify.claim_evidence.domain.pacing import PacingPolicy
from core.verify.claim_evidence.domain.jury1_decisions import (
    SupportGateDecision,
    ContraryGateDecision,
    ExplanationEvidenceDecision,
    TopicGateDecision,
)
from core.verify.claim_evidence.domain.replies import (
    SupportGateAnswer,
    ContraryGateAnswer,
    ExplanationEvidenceAnswer,
    TopicGateAnswer,
)
from core.verify.claim_evidence.domain.types import (
    LogicalRequest, ProviderLane, ProviderPolicy,
    TechnicalFailure,
)
from core.verify.claim_evidence.domain.fingerprint import provider_prompt_fingerprint


ENV = {
    "CITATION_VERIFIER_VERIFY_BACKENDS": "alpha",
    "CITATION_VERIFIER_VERIFY_JURY2_LEVEL": "off",
    "ALPHA_KEYS": "key-one",
    "ALPHA_MODELS": "model-one",
}
PROVIDERS = (("alpha", "ALPHA_KEYS", "ALPHA_MODELS", False),)


class _Clock:
    def __init__(self, start_ms=0):
        self.now, self.sleeps = start_ms, []
        self._lock = threading.Lock()

    def clock(self):
        with self._lock:
            return self.now

    def sleep(self, seconds):
        with self._lock:
            milliseconds = round(seconds * 1000)
            self.sleeps.append(milliseconds)
            self.now += milliseconds


class _Limiter:
    def __init__(self, cap):
        self._semaphore, self._lock = threading.BoundedSemaphore(cap), threading.Lock()
        self.active = self.maximum = 0

    def acquire(self, timeout=None):
        got = self._semaphore.acquire(timeout=timeout)
        if got:
            with self._lock:
                self.active += 1
                self.maximum = max(self.maximum, self.active)
        return got

    def release(self):
        with self._lock:
            self.active -= 1
        self._semaphore.release()


def _provider(models=("model-one",)):
    alias, fingerprint = "alpha:1", "f" * 64
    lanes = tuple(ProviderLane(alias, fingerprint, model, True, True) for model in models)
    pairing = "positional_exclusive" if len(models) == 1 else "seeded_cross_product"
    return (ProviderPolicy("alpha", (alias,), (fingerprint,), tuple(models), pairing, lanes),)


def _request(name):
    payload = json.dumps({"request": name}).encode()
    return LogicalRequest("support_gate", name, payload, provider_prompt_fingerprint("test system prompt", payload), 1, "test system prompt")


def _answer(request):
    if request.stage == "support_gate":
        return SupportGateAnswer(
            request.logical_request_id, request.payload_fingerprint,
            SupportGateDecision(False),
        )
    if request.stage == "contrary_gate":
        return ContraryGateAnswer(
            request.logical_request_id, request.payload_fingerprint,
            ContraryGateDecision(False),
        )
    if request.stage == "topic_gate":
        return TopicGateAnswer(
            request.logical_request_id, request.payload_fingerprint,
            TopicGateDecision(True),
        )
    if request.stage == "explanation_evidence":
        return ExplanationEvidenceAnswer(
            request.logical_request_id,
            request.payload_fingerprint,
            ExplanationEvidenceDecision(
                "The source is related but supplies no usable support.",
                None,
                None,
                None,
                (),
                None,
            ),
        )
    raise AssertionError(f"unexpected stage: {request.stage}")


def _repo(path, run_id):
    path.mkdir()
    repository = RunRepository.create(
        str(path), run_id=run_id, input_path="input.pdf",
        input_sha256="a" * 64, accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None,
        fixture_fingerprint="fixture",
    )
    repository.replace_parse_payload(
        claims=[], references=[], citations=[],
    )
    return repository


def _task(claim_id):
    payload, context = ClaimEvidenceRuntime.prepare_task(
        {"sentence": "Claim", "context_window": "Manuscript context.", "marker_raw": "[1]"}, "Source text",
    )
    return {"kind": "claim_evidence", "semantic_contract": ClaimEvidenceRuntime.contract_id,
            "claim_id": claim_id, "ref_id": "ref-1", "scope": "fulltext_complete",
            "claim_evidence_payload": payload, "effective_context": context}


def test_phase8_concurrency_cap_dedup_and_waits_are_slot_free():
    """More than four concurrent logical requests never exceed the physical cap."""
    clock, limiter = _Clock(), _Limiter(3)
    wait_started, release_wait, release_calls = (threading.Event() for _ in range(3))

    class Transport:
        def __init__(self):
            self.calls, self._lock = [], threading.Lock()

        def dispatch(self, request, assignment):
            with self._lock:
                self.calls.append((request.logical_request_id, assignment))
                number = len(self.calls)
            if number == 1:
                return TechnicalFailure(request.stage, request.logical_request_id,
                                        request.payload_fingerprint, "rate_limited",
                                        retry_after_seconds=5, http_status=429)
            release_calls.wait(1)
            return _answer(request)

    transport = Transport()

    def sleeper(seconds):
        if round(seconds * 1000) >= 5_000 and not wait_started.is_set():
            assert len(transport.calls) == 1
            wait_started.set()
            assert release_wait.wait(1)
        clock.sleep(seconds)

    # Two models behind one credential: the typed 429 excludes its model for
    # the run, and the same logical request waits out the key-wide cooldown
    # without holding a physical slot before moving to the other model.
    scheduler = ClaimEvidenceScheduler(_provider(("model-one", "model-two")), "seed", transport,
        aggregate_cap=3, limiter=limiter, pacing=PacingPolicy(100),
        clock_ms=clock.clock, sleeper=sleeper, attempt_timeout_ms=2_000)
    rerouted = []
    cooling = threading.Thread(target=lambda: rerouted.append(scheduler.dispatch(_request("rate"))))
    cooling.start()
    assert wait_started.wait(1)
    assert limiter.active == 0
    assert len(transport.calls) == 1
    release_wait.set()
    logical = [_request(f"request-{i}") for i in range(8)]
    replies = []
    workers = [threading.Thread(target=lambda item=item: replies.append(scheduler.dispatch(item)))
               for item in logical for _ in range(2)]
    for worker in workers:
        worker.start()
    deadline = time.monotonic() + 1
    while len(transport.calls) < 4 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert limiter.maximum == 3
    release_calls.set()
    cooling.join(1)
    for worker in workers:
        worker.join(1)
    assert len(replies) == 16
    assert all(isinstance(reply, SupportGateAnswer) for reply in replies)
    assert len(rerouted) == 1 and isinstance(rerouted[0], SupportGateAnswer)
    assert len(transport.calls) == 10
    assert {name for name, _ in transport.calls} == {"rate", *(r.logical_request_id for r in logical)}
    limited = transport.calls[0][1].model
    assert all(assignment.model != limited for _, assignment in transport.calls[1:])
    assert clock.sleeps[0] == 5_000


def test_phase8_second_fresh_run_reuses_persisted_cooldown_profile(tmp_path, monkeypatch):
    """A new run reconstructs learned shared cooldown state before dispatch."""
    # The audited transport stamps every typed failure with the wall clock and
    # the scheduler compares persisted eligibility with its own clock, which is
    # the wall clock in production; the fake clock therefore starts at "now".
    clock = _Clock(int(time.time() * 1000))
    real_scheduler = ClaimEvidenceScheduler

    class FakeTimeScheduler(real_scheduler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, clock_ms=clock.clock, sleeper=clock.sleep, **kwargs)

    monkeypatch.setattr(runtime_module, "ClaimEvidenceScheduler", FakeTimeScheduler)
    runtime_path = tmp_path / "llm_runtime.sqlite"

    class Transport:
        def __init__(self, limited_model=None):
            self.calls, self.assignments = 0, []
            self.limited_model = limited_model

        def dispatch(self, request, assignment):
            self.calls += 1
            self.assignments.append(assignment)
            if assignment.model == self.limited_model:
                self.limited_model = None
                return TechnicalFailure(request.stage, request.logical_request_id,
                    request.payload_fingerprint, "rate_limited", retry_after_seconds=5,
                    http_status=429)
            return _answer(request)

    # The first run has a second model behind the same key, so the typed 429
    # excludes model-one for that run and the claims continue on model-two.
    two_models = {**ENV, "ALPHA_MODELS": "model-one,model-two"}
    first_repo, first_transport = _repo(tmp_path / "run-one", "run-one"), Transport("model-one")
    first_shared = RuntimeRepository(first_repo._conn, runtime_conn=sqlite3.connect(str(runtime_path), check_same_thread=False))
    first = ClaimEvidenceRuntime.for_run(first_repo, two_models, run_id="run-one", transport=first_transport,
        runtime_repository=first_shared, provider_metadata=PROVIDERS)
    try:
        assert first.execute(_task("claim-one"), source_text="Source text")["status"] == "accepted"
        assert first.execute(_task("claim-two"), source_text="Source text")["status"] == "accepted"
        assert [a.model for a in first_transport.assignments].count("model-one") == 1
        controls = first_shared.scheduler_controls()
        persisted = controls["cooldowns"][("alpha", "alpha:1", "model-one")]
        # Excluded for the rest of run one, the profile never gets its
        # post-cooldown successes there: the applied cooldown is persisted,
        # learning is completed by the next run that uses the profile.
        assert persisted["last_applied_seconds"] == 5
        assert persisted["learned_seconds"] is None
        assert persisted["post_cooldown_successes"] == 0
        assert ("alpha", "alpha:1", "model-one") not in controls.get("disabled_lanes", ())
    finally:
        first.close()
        first_repo.close()

    # A fresh run is not bound by the earlier run's exclusion: it reconstructs
    # the persisted cooldown profile, dispatches model-one again as the
    # post-cooldown probe, and its stable successes complete the learning.
    second_repo, second_transport = _repo(tmp_path / "run-two", "run-two"), Transport()
    second_shared = RuntimeRepository(second_repo._conn, runtime_conn=sqlite3.connect(str(runtime_path), check_same_thread=False))
    second = ClaimEvidenceRuntime.for_run(second_repo, ENV, run_id="run-two", transport=second_transport,
        runtime_repository=second_shared, provider_metadata=PROVIDERS)
    try:
        assert second.execute(_task("claim-three"), source_text="Source text")["status"] == "accepted"
        assert second.execute(_task("claim-four"), source_text="Source text")["status"] == "accepted"
        assert second_transport.assignments[0].model == "model-one"
        assert second_transport.assignments[0].prior_cooldown.last_applied_seconds == 5
        assert second_transport.assignments[0].post_cooldown is True
        learned = second_shared.scheduler_controls()["cooldowns"][("alpha", "alpha:1", "model-one")]
        assert learned["learned_seconds"] == 5
        assert second_shared._repo.debug_snapshot()["profiles"][0]["baseline_seconds"] == 5
    finally:
        second.close()
        second_repo.close()


@pytest.mark.parametrize("stated_wait", [90, 500])
def test_phase8_a_wait_stated_to_one_run_is_kept_by_the_next(tmp_path, monkeypatch, stated_wait):
    """No run calls a model before the time its provider stated to another run."""
    clock, called_at = _Clock(int(time.time()) * 1000), []
    # The audited transport stamps each refusal: same clock as the scheduler.
    monkeypatch.setattr(transport_module, "time", SimpleNamespace(
        time=lambda: clock.clock() / 1000, perf_counter=time.perf_counter))

    class FakeTimeScheduler(ClaimEvidenceScheduler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, clock_ms=clock.clock, sleeper=clock.sleep, **kwargs)

    class Transport:
        def __init__(self, *, limited):
            self.limited = limited

        def dispatch(self, request, assignment):
            called_at.append(clock.clock())
            if self.limited:
                return TechnicalFailure(request.stage, request.logical_request_id,
                    request.payload_fingerprint, "rate_limited",
                    retry_after_seconds=stated_wait, http_status=429)
            return _answer(request)

    monkeypatch.setattr(runtime_module, "ClaimEvidenceScheduler", FakeTimeScheduler)

    def run(name, transport):
        repo = _repo(tmp_path / name, name)
        shared = RuntimeRepository(repo._conn, runtime_conn=sqlite3.connect(
            str(tmp_path / "llm_runtime.sqlite"), check_same_thread=False))
        runtime = ClaimEvidenceRuntime.for_run(repo, ENV, run_id=name, transport=transport,
            runtime_repository=shared, provider_metadata=PROVIDERS)
        try:
            return runtime.execute(_task(name), source_text="Source text")
        finally:
            runtime.close()
            repo.close()

    with pytest.raises(ProviderRateLimitedError):
        run("run-one", Transport(limited=True))
    limited = list(called_at)
    assert len(limited) == (4 if stated_wait == 90 else 1)
    assert all(later - sooner >= stated_wait * 1000 for sooner, later in zip(limited, limited[1:]))
    assert run("run-two", Transport(limited=False))["status"] == "accepted"
    assert called_at[len(limited)] - limited[-1] >= stated_wait * 1000


def test_phase8_secret_canary_is_absent_from_authoritative_artifacts(tmp_path):
    """Raw credential material never crosses the runtime's persisted boundary."""
    canary = "sk-phase8-raw-secret-canary"
    digest = hashlib.sha256(canary.encode()).hexdigest()
    repo = _repo(tmp_path / "run", "run-secret")
    runtime_path = tmp_path / "llm_runtime.sqlite"
    shared = RuntimeRepository(repo._conn, runtime_conn=sqlite3.connect(str(runtime_path), check_same_thread=False))
    registry = ProviderRegistry()
    registry.register(ProviderAdapter("alpha", lambda *_: (_ for _ in ()).throw(BackendError(canary))))
    transport = ClaimEvidenceTransport(registry, CredentialResolver({
        "alpha:1": Credential("alpha:1", digest, canary)}))
    captured = []
    handler = logging.Handler()
    handler.emit = lambda record: captured.append(record.getMessage())
    logging.getLogger().addHandler(handler)
    runtime = ClaimEvidenceRuntime.for_run(repo, ENV, run_id="run-secret", transport=transport,
        runtime_repository=shared, provider_metadata=PROVIDERS)
    try:
        terminal = runtime.execute(_task("claim-secret"), source_text="Source text")
        assert terminal["status"] == "exhausted"
        serialized = [str(terminal), json.dumps(asdict(runtime._scheduler.snapshot()), default=str, sort_keys=True),
                      json.dumps(shared._repo.debug_snapshot(), sort_keys=True),
                      *captured]
        report, summary = render(str(tmp_path / "run"))
        serialized.extend((report, json.dumps(summary, sort_keys=True)))
        for path in (tmp_path / "run" / "run.sqlite", runtime_path,
                     tmp_path / "run" / "run.sqlite-wal", runtime_path.with_name(runtime_path.name + "-wal")):
            if path.exists():
                serialized.append(path.read_bytes().decode("latin1"))
        assert all(canary not in artifact for artifact in serialized)
        assert '"credential_fingerprint"' in serialized[2]
    finally:
        runtime.close()
        logging.getLogger().removeHandler(handler)
        repo.close()
