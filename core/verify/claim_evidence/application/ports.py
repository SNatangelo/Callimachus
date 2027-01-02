# core/verify/claim_evidence/application/ports.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Narrow injected ports for claim-evidence application coordination."""
from __future__ import annotations

from typing import Protocol, TypeAlias

from ..domain.replies import (
    SupportGateAnswer,
    ContraryGateAnswer,
    ExplanationEvidenceAnswer,
    FullSupportGateAnswer,
    Jury2Answer,
    OverclaimGateAnswer,
    TopicGateAnswer,
)
from ..domain.types import (
    CandidateRecord,
    ControllerEvent,
    DispatchAssignment,
    LogicalRequest,
    TechnicalFailure,
)


JuryReply: TypeAlias = (
    SupportGateAnswer
    | OverclaimGateAnswer
    | FullSupportGateAnswer
    | ContraryGateAnswer
    | TopicGateAnswer
    | ExplanationEvidenceAnswer
    | Jury2Answer
    | TechnicalFailure
)


class FatalDispatchError(RuntimeError):
    """Audit or shared-state persistence failed around a physical dispatch."""


class ProviderRateLimitedError(FatalDispatchError):
    """Every lane admitted for one jury role is excluded by a typed rate limit.

    The run stops in order: no pair is terminalized and Resume retries the
    excluded lanes once the provider allows requests again.
    """

    def __init__(
        self,
        role: str,
        lanes: tuple[tuple[str, str, str], ...],
        retry_at_ms: int | None = None,
    ) -> None:
        self.role, self.lanes, self.retry_at_ms = role, lanes, retry_at_ms
        models = ", ".join(f"{provider}:{model}" for provider, _alias, model in lanes)
        super().__init__(
            f"provider rate limit excluded every {role} lane ({models})"
        )


class DispatchStoppedError(FatalDispatchError):
    """The user stopped the run: no pair is terminalized, Resume goes on."""


class RequestFactoryPort(Protocol):
    def jury1_flow_request(
        self,
        stage: str,
        candidate_cycle: int,
        excluded_span_ids: tuple[str, ...] = (),
        *,
        determined_outcome: str | None = None,
    ) -> LogicalRequest: ...

    def has_selectable_spans(
        self,
        excluded_span_ids: tuple[str, ...],
    ) -> bool: ...

    def prior_technical_failures(
        self,
        stage: str,
        candidate_cycle: int,
    ) -> int: ...

    def jury2_request(
        self,
        candidate: CandidateRecord,
    ) -> LogicalRequest: ...


class JuryDispatchPort(Protocol):
    def dispatch(self, request: LogicalRequest) -> JuryReply: ...


class ProviderTransportPort(Protocol):
    def dispatch(
        self,
        request: LogicalRequest,
        assignment: DispatchAssignment,
    ) -> JuryReply: ...


class AggregateLimiterPort(Protocol):
    def acquire(self, timeout: float | None = None) -> bool: ...

    def release(self) -> None: ...


class LedgerPort(Protocol):
    def append(self, event: ControllerEvent) -> None: ...


class CancellationPort(Protocol):
    def cancelled(self) -> bool: ...
