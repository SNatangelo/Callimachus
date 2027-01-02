# core/app/phases/verify_aggregate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Verify step: one aggregator decision per closed, activated citation group.

Runs after every claim-evidence pair of the run has closed. Groups whose
pairs are still open, or whose claim has an unfinished claim-evidence task,
are skipped (no request). Activation, payload and fingerprint are the pure
``core.verify.aggregate`` functions; requests, attempts and decisions go to
the append-only aggregate ledger.

Calls are serial. A persisted decision is reused on resume (zero calls). One
retry follows a provider failure or a non-JSON answer. When the last attempt
got a non-JSON answer, or failed technically (backend, timeout, OS error), an
invalid decision is recorded (``json_invalid`` or ``provider_error``; badge
unchanged downstream) and the run goes on, like a claim-evidence pair whose
technical retries are exhausted; Resume reuses it. The code names the last
attempt only: every attempt keeps its own ``error_code`` in the ledger. The
log counts ``provider_error`` apart from other invalid decisions. A provider rate
limit stops the phase through ``ProviderRateLimitedError`` without any
decision, so Resume retries the group. When Claude Code is missing, not signed
in or not usable, the group is skipped: its attempt is recorded with a
``provider_unavailable`` code and no decision, the single-source verdicts stand
and the report names the reason. The prompt sha and the model are
frozen per run: a stored request of the claim made with another prompt or
model stops the run instead of silently switching.
"""
from __future__ import annotations

from collections import Counter
import json
import sys
import time
from typing import Any, Callable, Mapping

from core.app.runtime.repository import _repo_open
from core.infra.db.verify.claim_aggregate_storage import (
    PROVIDER_UNAVAILABLE,
    PairInput,
    insert_request,
    list_requests_for_claim,
    load_decision,
    record_attempt,
    record_decision,
)
from core.report.io import load_run_projection
from core.verify.aggregate.activation import evaluate_activation
from core.verify.aggregate.fingerprint import aggregate_fingerprint, aggregate_task_id
from core.verify.aggregate.group_inputs import GroupInputs
from core.verify.aggregate.group_loader import plan_groups
from core.verify.aggregate.payload import AggregatePayload, build_aggregate_payload
from core.verify.aggregate.prompt import AGGREGATE_PROMPT_SPEC
from core.verify.aggregate.response import (
    AggregateDecision,
    AggregateInvalid,
    validate_aggregate_response,
)
from core.verify.backends import claude_cli
from core.verify.backends.errors import AuthError, BackendError, ConfigError, RateLimitError
from core.verify.claim_evidence import ProviderRateLimitedError

# D3: frozen for the run; the alias of the offline replay (Haiku).
AGGREGATE_BACKEND = "claude_cli"
AGGREGATE_MODEL = "haiku"
AGGREGATE_CALL_PARAMS: Mapping[str, Any] = {"backend": AGGREGATE_BACKEND, "max_tokens": 1500}
AGGREGATE_MAX_ATTEMPTS = 2            # D4: one technical retry
CHECKPOINT_KIND = "verify_aggregate"
ROLE = "aggregate"

_TECHNICAL_ERRORS = (BackendError, TimeoutError, OSError)


def _log(message: str) -> None:
    print(f"[verify] aggregate: {message}", file=sys.stderr, flush=True)


def _busy_claim_ids(repository) -> frozenset[str]:
    return frozenset(
        task.claim_id for task in repository.list_tasks(slot="verify")
        if task.task_kind == "claim_evidence" and task.status in {"pending", "answered"}
    )


def _require_frozen_config(repository, claim_id: str, prompt_sha256: str, model: str) -> None:
    for record in list_requests_for_claim(repository, claim_id):
        if record.prompt_sha256 != prompt_sha256 or record.model != model:
            raise SystemExit(
                f"aggregate request {record.request_id} was made with prompt "
                f"{record.prompt_sha256} and model {record.model}; this run now uses "
                f"prompt {prompt_sha256} and model {model}. The aggregator configuration "
                "is frozen per run: restore it or start a new run."
            )


def _rate_limited(exc: RateLimitError) -> ProviderRateLimitedError:
    retry_at_ms = None
    if exc.retry_after is not None:
        retry_at_ms = int(time.time() * 1000 + float(exc.retry_after) * 1000)
    lane = (AGGREGATE_BACKEND, AGGREGATE_MODEL, AGGREGATE_MODEL)
    return ProviderRateLimitedError(ROLE, (lane,), retry_at_ms)


def _decide(
    repository, request_id: str, aggregate: AggregatePayload, call: Callable[..., str],
) -> AggregateDecision | AggregateInvalid | None:
    """Call the model (with one retry); record every attempt.

    None means the provider is unavailable: no decision may be recorded.
    """
    system = AGGREGATE_PROMPT_SPEC.system_prompt
    user = json.dumps(aggregate.payload, ensure_ascii=False, separators=(",", ":"))
    failure = AggregateInvalid("no_attempt", "no provider attempt was made")
    for _attempt in range(AGGREGATE_MAX_ATTEMPTS):
        try:
            raw = call(system, user, AGGREGATE_MODEL)
        except RateLimitError as exc:
            record_attempt(repository, request_id, raw_response=None, error_code="rate_limited")
            raise _rate_limited(exc) from exc
        except (AuthError, ConfigError) as exc:
            # A stored invalid decision would be reused on resume and never retried.
            record_attempt(repository, request_id, raw_response=None,
                           error_code=f"{PROVIDER_UNAVAILABLE}:{type(exc).__name__}")
            _log(f"WARNING: set verdict skipped, Claude Code is unavailable "
                 f"({type(exc).__name__}): {exc}"[:500])
            return None
        except _TECHNICAL_ERRORS as exc:
            code = f"provider_error:{type(exc).__name__}"
            record_attempt(repository, request_id, raw_response=None, error_code=code)
            failure = AggregateInvalid("provider_error", f"{type(exc).__name__}: {exc}"[:500])
            continue
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            record_attempt(repository, request_id, raw_response=str(raw), error_code="json_invalid")
            failure = AggregateInvalid("json_invalid", "the answer is not JSON")
            continue
        record_attempt(repository, request_id, raw_response=raw, error_code=None)
        return validate_aggregate_response(value, aggregate.payload)
    return failure


def _aggregate_group(
    repository, inputs: GroupInputs, pairs: Mapping[str, PairInput], call: Callable[..., str],
) -> tuple[str, str | None]:
    """Persist the decision of one group.

    Return the outcome code and, when a new decision or skip was recorded, its
    request id.
    """
    activation = evaluate_activation(inputs.rows)
    if not activation.activated:
        return f"not_activated:{activation.reason}", None
    aggregate = build_aggregate_payload(
        inputs.sentence, inputs.claim_context, inputs.markers, inputs.citation_id,
        activation, inputs.passages,
    )
    prompt_sha256 = AGGREGATE_PROMPT_SPEC.sha256
    _require_frozen_config(repository, inputs.citation_id, prompt_sha256, AGGREGATE_MODEL)
    request_id = aggregate_task_id(inputs.citation_id, aggregate_fingerprint(
        aggregate.payload, prompt_sha256=prompt_sha256, model=AGGREGATE_MODEL,
        call_params=AGGREGATE_CALL_PARAMS,
    ))
    if load_decision(repository, request_id) is not None:
        return "reused", None
    recorded = insert_request(
        repository, claim_id=inputs.citation_id, aggregate=aggregate,
        prompt_id=AGGREGATE_PROMPT_SPEC.prompt_id, prompt_sha256=prompt_sha256,
        model=AGGREGATE_MODEL, call_params=AGGREGATE_CALL_PARAMS,
        activation_reason=activation.reason,
        unread_ref_ids=frozenset(activation.unread_ref_ids), pairs=pairs,
    )
    if recorded != request_id:
        raise RuntimeError("aggregate request id disagrees with its fingerprint")
    decision = _decide(repository, request_id, aggregate, call)
    if decision is None:
        return PROVIDER_UNAVAILABLE, request_id
    record_decision(repository, request_id, decision)
    if isinstance(decision, AggregateDecision):
        return "decided", request_id
    return ("provider_error" if decision.code == "provider_error" else "invalid"), request_id


def run_claim_aggregation(st: dict) -> int:
    """Aggregate every ready citation group of the run; return the decisions made."""
    run = st["run_dir"]
    projection = load_run_projection(run)
    repository = _repo_open(run)
    if repository is None:
        raise SystemExit(f"no sqlite run database found in {run}")
    checkpoint = st.get("_integrity_unit_checkpoint")
    outcomes: Counter[str] = Counter()
    try:
        planned = plan_groups(
            projection, repository.current_verification_pair_states(),
            _busy_claim_ids(repository),
        )
        for group in planned:
            if group.not_ready is not None:
                outcomes[f"skipped:{group.not_ready}"] += 1
                continue
            if not isinstance(group.inputs, GroupInputs):
                outcomes[f"not_activatable:{group.inputs.reason}"] += 1
                continue
            outcome, request_id = _aggregate_group(
                repository, group.inputs, group.pairs, claude_cli._call_cli,
            )
            outcomes[outcome] += 1
            if request_id is not None and callable(checkpoint):
                # D2: a signed checkpoint follows every persisted decision or skip.
                checkpoint(CHECKPOINT_KIND, request_id)
    finally:
        repository.close()
        if outcomes:
            _log(", ".join(f"{key}={count}" for key, count in sorted(outcomes.items())))
    return outcomes["decided"] + outcomes["invalid"] + outcomes["provider_error"]
