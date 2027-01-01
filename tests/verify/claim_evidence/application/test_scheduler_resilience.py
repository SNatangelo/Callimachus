# tests/verify/claim_evidence/application/test_scheduler_resilience.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Technical back-off (LIM-5), late-answer adoption and the attempt wall (D2)."""
import threading
import time

import pytest

from core.verify.backends import ollama
from core.verify.claim_evidence.application.scheduler import (
    ClaimEvidenceScheduler, SchedulerError,
)
from core.verify.claim_evidence.domain.fingerprint import provider_prompt_fingerprint
from core.verify.claim_evidence.domain.jury1_decisions import SupportGateDecision
from core.verify.claim_evidence.domain.replies import SupportGateAnswer
from core.verify.claim_evidence.domain.types import (
    LogicalRequest, ProviderLane, ProviderPolicy, TechnicalFailure,
)
from core.verify.claim_evidence.adapters.llm.transport import attempt_wall_ms as _attempt_wall_ms


def _provider(keys=("p:1",), models=("m1",)):
    fingerprints = tuple(f"fingerprint-{i}" for i, _ in enumerate(keys))
    lanes = tuple(ProviderLane(k, f, m, True, True) for k, f, m in zip(keys, fingerprints, models))
    return (ProviderPolicy("p", keys, fingerprints, models, "positional_exclusive", lanes),)


def _request(name, stage="support_gate", deadline_ms=None):
    payload = f'{{"request":"{name}"}}'.encode()
    return LogicalRequest(
        stage, name, payload, provider_prompt_fingerprint("sys", payload), 1, "sys",
        None, deadline_ms,
    )


def _failure(request, cause="transport", protocol_error_code=None, retry_after=None):
    return TechnicalFailure(
        request.stage, request.logical_request_id, request.payload_fingerprint, cause,
        detail="protocol_invalid" if protocol_error_code else None,
        protocol_error_code=protocol_error_code, retry_after_seconds=retry_after,
    )


def _answer(request):
    return SupportGateAnswer(
        request.logical_request_id, request.payload_fingerprint, SupportGateDecision(False),
    )


class Clock:
    """Shared fake clock; the sleeper advances it (the scheduler requires that)."""

    def __init__(self):
        self.now = 0
        self.sleeps = []
        self._lock = threading.Lock()

    def clock(self):
        with self._lock:
            return self.now

    def sleep(self, seconds):
        ms = round(seconds * 1000)
        with self._lock:
            self.sleeps.append(ms)
            self.now += ms


def _scheduler(transport, clock, **kwargs):
    kwargs.setdefault("aggregate_cap", 1)
    return ClaimEvidenceScheduler(
        kwargs.pop("providers", _provider()), "seed", transport,
        clock_ms=clock.clock, sleeper=clock.sleep, **kwargs,
    )


class Scripted:
    def __init__(self, *causes):
        self.causes = list(causes)
        self.calls = 0

    def dispatch(self, request, assignment):
        self.calls += 1
        item = self.causes.pop(0) if self.causes else "ok"
        if item == "ok":
            return _answer(request)
        if isinstance(item, tuple):
            return _failure(request, *item)
        return _failure(request, item)


def test_backoff_follows_the_schedule_and_clamps_to_the_last_step():
    clock = Clock()
    scheduler = _scheduler(Scripted(*["transport"] * 5), clock)
    request = _request("r")
    for _ in range(5):
        assert scheduler.dispatch(request).cause == "transport"
    assert clock.sleeps == [2_000, 8_000, 30_000, 30_000]


@pytest.mark.parametrize("cause", ["transport", ("provider_failure", None)])
def test_transport_and_uncoded_provider_failure_arm_the_backoff(cause):
    clock = Clock()
    scheduler = _scheduler(Scripted(cause), clock)
    request = _request("r")
    scheduler.dispatch(request)
    assert scheduler.dispatch(request) == _answer(request)
    assert clock.sleeps == [2_000]


@pytest.mark.parametrize("cause", [
    "timeout", ("provider_failure", "response_fields_invalid"),
])
def test_other_failures_are_retried_without_delay(cause):
    clock = Clock()
    scheduler = _scheduler(Scripted(cause, cause), clock)
    request = _request("r")
    scheduler.dispatch(request)
    scheduler.dispatch(request)
    assert clock.sleeps == []


def test_success_clears_the_gate_so_the_next_failure_restarts_the_schedule():
    clock = Clock()
    scheduler = _scheduler(Scripted("transport", "ok", "transport"), clock)
    request = _request("r")
    scheduler.dispatch(request)
    scheduler.dispatch(request)
    assert clock.sleeps == [2_000]
    scheduler.dispatch(request)       # fails; no wait after the success
    scheduler.dispatch(request)
    assert clock.sleeps == [2_000, 2_000]


def test_rate_limit_rerouting_inside_one_dispatch_is_not_delayed():
    clock = Clock()
    scheduler = _scheduler(
        Scripted(("rate_limited", None, 600)), clock,
        providers=_provider(("p:1", "p:2"), ("m1", "m2")),
    )
    request = _request("r")
    assert scheduler.dispatch(request) == _answer(request)
    assert clock.sleeps == []


def test_cancellation_during_the_backoff_wait_returns_timeout_without_a_call():
    clock = Clock()
    cancel = threading.Event()

    def sleep(seconds):
        clock.sleep(seconds)
        if len(clock.sleeps) == 3:
            cancel.set()

    transport = Scripted("transport")
    scheduler = ClaimEvidenceScheduler(
        _provider(), "seed", transport, aggregate_cap=1, clock_ms=clock.clock,
        sleeper=sleep, cancelled=cancel.is_set, wait_quantum_ms=50,
    )
    request = _request("r")
    scheduler.dispatch(request)
    assert scheduler.dispatch(request).cause == "timeout"
    assert transport.calls == 1
    assert clock.sleeps == [50, 50, 50]


def test_529_burst_with_many_pairs_and_few_workers_exhausts_no_pair():
    clock = Clock()
    outage_ends_ms = 3_000

    class Burst:
        def __init__(self):
            self.calls = {}
            self._lock = threading.Lock()

        def dispatch(self, request, assignment):
            with self._lock:
                self.calls[request.logical_request_id] = self.calls.get(request.logical_request_id, 0) + 1
            return _answer(request) if clock.clock() >= outage_ends_ms else _failure(request)

    transport = Burst()
    scheduler = _scheduler(transport, clock, aggregate_cap=2)
    pairs = [_request(f"pair-{i}") for i in range(12)]
    queue, results, lock = list(pairs), {}, threading.Lock()

    def worker():
        while True:
            with lock:
                if not queue:
                    return
                request = queue.pop(0)
            for _ in range(3):               # the pair's technical retry budget
                reply = scheduler.dispatch(request)
                if not isinstance(reply, TechnicalFailure):
                    break
            with lock:
                results[request.logical_request_id] = reply

    threads = [threading.Thread(target=worker) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert len(results) == 12
    assert all(not isinstance(r, TechnicalFailure) for r in results.values())
    assert max(transport.calls.values()) <= 3


class _LateTransport:
    def __init__(self, late):
        self.gate = threading.Event()
        self.calls = 0
        self.late = late

    def dispatch(self, request, assignment):
        self.calls += 1
        if self.calls == 1:
            self.gate.wait(2)
            return self.late(request)
        return _answer(request)


def _timed_out_first_attempt(late):
    transport = _LateTransport(late)
    scheduler = ClaimEvidenceScheduler(
        _provider(), "seed", transport, aggregate_cap=1, attempt_timeout_ms=20, wait_quantum_ms=5,
    )
    request = _request("late")
    assert scheduler.dispatch(request).cause == "timeout"
    return scheduler, transport, request


def _wait_until(predicate):
    deadline = time.time() + 2
    while not predicate() and time.time() < deadline:
        time.sleep(0.005)
    assert predicate()


def test_late_answer_is_adopted_when_the_physical_call_finished_before_the_retry():
    scheduler, transport, request = _timed_out_first_attempt(_answer)
    transport.gate.set()
    _wait_until(lambda: request.logical_request_id not in scheduler._live)
    assert scheduler.dispatch(request) == _answer(request)
    assert transport.calls == 1


def test_late_answer_is_adopted_by_a_retry_waiting_on_the_physical_call():
    scheduler, transport, request = _timed_out_first_attempt(_answer)
    replies = []
    retry = threading.Thread(target=lambda: replies.append(scheduler.dispatch(request)))
    retry.start()
    time.sleep(0.03)
    assert transport.calls == 1 and not replies
    transport.gate.set()
    retry.join(2)
    assert replies == [_answer(request)]
    assert transport.calls == 1


def test_late_technical_failure_is_dropped_and_the_retry_takes_a_new_lease():
    scheduler, transport, request = _timed_out_first_attempt(_failure)
    replies = []
    retry = threading.Thread(target=lambda: replies.append(scheduler.dispatch(request)))
    retry.start()
    time.sleep(0.03)
    transport.gate.set()
    retry.join(2)
    assert replies == [_answer(request)]
    assert transport.calls == 2


def test_late_answer_with_conflicting_fingerprint_fails_closed():
    scheduler, transport, request = _timed_out_first_attempt(_answer)
    transport.gate.set()
    _wait_until(lambda: request.logical_request_id in scheduler._late_answers)
    other = _request("late")
    other = LogicalRequest(
        other.stage, other.logical_request_id, b"{}", provider_prompt_fingerprint("sys", b"{}"),
        1, "sys", None, None,
    )
    with pytest.raises(SchedulerError, match="conflicting provenance"):
        scheduler.dispatch(other)


def test_attempt_wall_covers_the_ollama_floor_and_tracks_the_llm_timeout(monkeypatch):
    monkeypatch.delenv("CITATION_VERIFIER_LLM_TIMEOUT", raising=False)
    monkeypatch.delenv("CITATION_VERIFIER_LLM_TOOLS_TIMEOUT", raising=False)
    assert _attempt_wall_ms() >= (ollama._ollama_timeout() + 60) * 1000
    monkeypatch.setenv("CITATION_VERIFIER_LLM_TIMEOUT", "1800")
    assert _attempt_wall_ms() == (1800 + 60) * 1000
    assert _attempt_wall_ms() >= (ollama._ollama_timeout() + 60) * 1000
