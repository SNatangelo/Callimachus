# core/verify/claim_evidence/application/scheduler.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Concurrent provider-neutral scheduling with one aggregate physical cap."""
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..domain.cooldown import (
    CooldownSettings, CooldownState, provider_retry_at_ms, success, transition,
)
from ..domain.pacing import PacingPolicy, PacingState, reserve_start
from ..domain.selection import (
    LaneControls, LaneSelection, SelectionState, role_profiles, select_lane,
    stage_role,
)
from ..domain.replies import normalise_jury_reply
from ..domain.types import (
    DispatchAssignment, LogicalRequest, ProviderPolicy, SchedulerState,
    TechnicalFailure, logical_request_provenance,
    technical_failure, validate_logical_request,
)
from .ports import (
    AggregateLimiterPort,
    DispatchStoppedError,
    FatalDispatchError,
    JuryReply,
    ProviderRateLimitedError,
    ProviderTransportPort,
)


# Longest provider Retry-After honoured for a key cooldown: ten minutes, the
# same wait ceiling as the fetch rate-limit deferral. A larger hint is clamped
# so one hostile or buggy header cannot park a key for hours.
MAX_RETRY_AFTER_SECONDS = 600
# With no other lane left, the longest wait stated by the provider that Verify
# waits out by itself; a longer one stops the run in order.
MAX_PROVIDER_WAIT_MS = 120_000
# How often one lane may come back after its stated wait without answering.
MAX_LANE_RETURNS = 3

# The pause before the second and last call to a model that answered in this
# run and is then found unavailable.
_LOST_LANE_PAUSE_MS = 10_000


class SchedulerError(RuntimeError):
    """Scheduler policy, state, or request provenance is invalid."""


@dataclass(slots=True)
class _LiveAttempt:
    provenance: tuple[str, str, int, str | None, int | None]
    logical_done: threading.Event = field(default_factory=threading.Event)
    physical_done: threading.Event = field(default_factory=threading.Event)
    result: JuryReply | None = None
    assignment: DispatchAssignment | None = None
    owner_active: bool = True
    error: FatalDispatchError | None = None


class ClaimEvidenceScheduler:
    def __init__(
        self, providers: tuple[ProviderPolicy, ...], seed: str,
        transport: ProviderTransportPort, *, aggregate_cap: int,
        limiter: AggregateLimiterPort | None = None,
        pacing: PacingPolicy = PacingPolicy(),
        cooldown: CooldownSettings = CooldownSettings(),
        cooldown_overrides: tuple[tuple[str, int], ...] = (),
        state: SchedulerState | None = None, attempt_timeout_ms: int = 300_000,
        clock_ms: Callable[[], int] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        cancelled: Callable[[], bool] | None = None, wait_quantum_ms: int = 50,
        on_rate_limit_exclusion: Callable[[tuple[str, str, str], int | None], None] | None = None,
        technical_backoff_ms: tuple[int, ...] = (2_000, 8_000, 30_000),
        on_credential_rejected: Callable[[tuple[str, str]], None] | None = None,
        on_lane_unavailable: Callable[[tuple[str, str, str]], None] | None = None,
        on_provider_wait: Callable[[tuple[str, str, str], int, int], None] | None = None,
    ) -> None:
        _validate_init(
            seed, aggregate_cap, state, attempt_timeout_ms, wait_quantum_ms,
            pacing, cooldown, cooldown_overrides,
        )
        if not technical_backoff_ms or any(
            isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in technical_backoff_ms
        ):
            raise SchedulerError("scheduler policy or state is invalid")
        self._backoff_ms = tuple(technical_backoff_ms)
        # In-memory only: request_id -> (consecutive retryable failures, not-before ms).
        self._retry_gate: dict[str, tuple[int, int]] = {}
        # Non-technical answers that arrived after the wall expired, keyed by
        # logical request id; the retry adopts them instead of a second call.
        self._late_answers: dict[str, JuryReply] = {}
        state = state or SchedulerState(SelectionState(), PacingState())
        self._providers, self._seed, self._transport = providers, seed, transport
        self._limiter = limiter or threading.BoundedSemaphore(aggregate_cap)
        self._pacing_policy, self._cooldown_policy = pacing, cooldown
        self._overrides, self._selection = dict(cooldown_overrides), state.selection
        self._pacing, self._cooldowns = state.pacing, dict(state.cooldowns)
        self._key_until = dict(state.key_eligibility_ms)
        self._disabled_credentials = set(state.disabled_credentials)
        self._disabled_lanes = set(state.disabled_lanes)
        # A typed rate limit excludes its lane until the wait the provider
        # stated has passed, for this execution when it stated none. The
        # exclusion is deliberately not part of ``snapshot()`` or the shared
        # runtime, so Resume retries the lane once the provider allows it.
        self._rate_limited: dict[tuple[str, str, str], int | None] = {}; self._on_exclusion = on_rate_limit_exclusion
        # Lanes already announced as excluded, when each came back, and how
        # often it was limited again after coming back, since its last answer.
        self._excluded_once: set[tuple[str, str, str]] = set()
        self._returned_at: dict[tuple[str, str, str], int] = {}
        self._returns: dict[tuple[str, str, str], int] = {}
        # The orderly stop of a role is final: its lanes do not come back while
        # the rest of the run closes.
        self._role_stops: dict[str, ProviderRateLimitedError] = {}
        self._on_wait, self._announced_wait_until = on_provider_wait, 0
        self._stopping = threading.Event()
        # (request id, payload fingerprint) -> (provider, model) pairs whose
        # window refused that prompt before sending. Execution only, so Resume
        # or a changed model or window is tried again.
        self._too_large: dict[tuple[str, str], set[tuple[str, str]]] = {}
        # The same for a request a lane answered with HTTP 400: that prompt is
        # closed for that lane, which stays available for every other one.
        self._bad_requests: dict[tuple[str, str], set[tuple[str, str, str]]] = {}
        # A rejected key is quarantined for this execution only and announced
        # once; like the exclusion callback it is advisory.
        self._on_rejected = on_credential_rejected
        # An unavailable lane (403, unusable CLI output, unsupported local
        # server) is likewise skipped for this execution only, announced once.
        self._on_unavailable = on_lane_unavailable
        # Lanes that answered in this execution, and when one of them was found
        # unavailable since its last answer: a gateway may lose a model for a
        # moment, so it is skipped only if a call after a pause fails too.
        self._answered: set[tuple[str, str, str]] = set()
        self._lost_at: dict[tuple[str, str, str], int] = {}
        self._counter, self._timeout = state.dispatch_counter, attempt_timeout_ms
        self._clock = clock_ms or (lambda: int(time.time() * 1000))
        self._sleep, self._cancelled, self._quantum = sleeper, cancelled, wait_quantum_ms
        self._condition = threading.Condition(threading.RLock())
        self._live: dict[str, _LiveAttempt] = {}

    def dispatch(self, request: LogicalRequest) -> JuryReply:
        """Dispatch one logical request. A typed rate limit excludes its lane
        and routes the same request to another lane admitted for its role;
        the failed attempt stays audited and never consumes the pair's
        technical budget."""
        try:
            validate_logical_request(request)
        except ValueError as exc: raise SchedulerError(str(exc)) from exc
        while True:
            late = self._take_late_answer(request)
            if late is not None:
                return late
            entry, owner, joined = self._claim(request)
            if not owner:
                target = entry.logical_done if joined else entry.physical_done
                if not self._await_event(target, request.deadline_ms):
                    return technical_failure(request, "timeout")
                if joined:
                    if entry.error is not None: raise entry.error
                    if entry.result is None:
                        raise SchedulerError("dispatch completed without result")
                    if not _rate_limited(entry.result): return entry.result
                continue
            result: JuryReply = technical_failure(request, "transport")
            try:
                result = self._dispatch_owner(request, entry)
            except FatalDispatchError as exc:  # joined waiters re-raise the stop
                with self._condition: entry.error = entry.error or exc
                raise
            finally:
                self._finish_owner(request, entry, result)
            self._update_retry_gate(request, result)
            if not _rate_limited(result): return result

    def stop(self) -> None:
        """End every wait at once; the pairs stay open and Resume goes on."""
        self._stopping.set()

    def rate_limit_exclusions(self) -> tuple[tuple[tuple[str, str, str], int | None], ...]:
        with self._condition:
            return tuple(sorted(self._rate_limited.items()))

    def snapshot(self) -> SchedulerState:
        with self._condition:
            return SchedulerState(
                self._selection, self._pacing, tuple(sorted(self._cooldowns.items())),
                tuple(sorted(self._key_until.items())),
                frozenset(self._disabled_credentials),
                frozenset(self._disabled_lanes), self._counter,
            )

    def _claim(self, request: LogicalRequest) -> tuple[_LiveAttempt, bool, bool]:
        with self._condition:
            entry = self._live.get(request.logical_request_id)
            if entry is not None:
                if logical_request_provenance(request) != entry.provenance:
                    raise SchedulerError("logical request has conflicting provenance")
                return entry, False, not entry.logical_done.is_set()
            entry = _LiveAttempt(logical_request_provenance(request))
            self._live[request.logical_request_id] = entry
            return entry, True, False

    def _take_late_answer(self, request: LogicalRequest) -> JuryReply | None:
        with self._condition:
            late = self._late_answers.pop(request.logical_request_id, None)
        if late is not None and late.payload_fingerprint != request.payload_fingerprint:
            raise SchedulerError("late answer has conflicting provenance")
        return late

    def _update_retry_gate(self, request: LogicalRequest, result: JuryReply) -> None:
        """Arm the back-off after a retryable transport/provider failure of
        this logical request; any other result clears it."""
        with self._condition:
            if not _backoff_failure(result):
                self._retry_gate.pop(request.logical_request_id, None)
                return
            consecutive = self._retry_gate.get(request.logical_request_id, (0, 0))[0] + 1
            delay = self._backoff_ms[min(consecutive, len(self._backoff_ms)) - 1]
            self._retry_gate[request.logical_request_id] = (consecutive, self._clock() + delay)

    def _retry_wait_ms(self, request: LogicalRequest) -> int:
        with self._condition:
            gate = self._retry_gate.get(request.logical_request_id)
            return 0 if gate is None else max(0, gate[1] - self._clock())

    def _dispatch_owner(self, request: LogicalRequest, entry: _LiveAttempt) -> JuryReply:
        while True:
            self._raise_if_stopped(request)
            backoff = self._retry_wait_ms(request)
            if backoff:
                if not self._wait_before_slot(backoff, request.deadline_ms):
                    return technical_failure(request, "timeout")
                continue
            selection, wait_ms, _ = self._prepare(request, False)
            if selection is None and not wait_ms:
                wait_ms = self._provider_wait_ms(request)
            if selection is None and not wait_ms:
                # Same cause as the refusal itself, without another call.
                if self._refusing_lanes(request):
                    if (request.logical_request_id, request.payload_fingerprint) in self._too_large:
                        return technical_failure(request, "context_window_exceeded")
                    return technical_failure(request, "provider_failure", status=400)
                self._raise_if_rate_limited(request)
                return technical_failure(request, "lane_unavailable")
            if wait_ms:
                if not self._wait_before_slot(wait_ms, request.deadline_ms):
                    return technical_failure(request, "timeout")
                continue
            if not self._acquire_slot(request.deadline_ms):
                return technical_failure(request, "timeout")
            transferred = False
            try:
                selection, wait_ms, prior_pacing = self._prepare(request, True)
                if selection is None or wait_ms:
                    continue
                assignment = self._assignment(selection, prior_pacing)
                entry.assignment = assignment
                worker = threading.Thread(target=self._physical_call, args=(request, entry, assignment), name=f"claim-evidence-{request.stage}", daemon=True)
                worker.start()
                transferred = True
                return self._await_physical(request, entry, assignment)
            finally:
                if not transferred:
                    self._limiter.release()

    def _prepare(
        self, request: LogicalRequest, commit: bool,
    ) -> tuple[LaneSelection | None, int, PacingState | None]:
        """Select a lane, or the wait for a cooled key that still serves the
        request's role (a key whose lanes are all excluded is never used)."""
        with self._condition:
            now = self._clock()
            self._return_rested_lanes(now)
            cooled = frozenset(k for k, until in self._key_until.items() if until > now)
            closed = self._disabled_lanes | self._rate_limited.keys() | self._refused_lanes(request)
            # Limited again, a model would pause its whole key: beside other
            # models on it, it only serves when no other lane can.
            for held in (self._held_back(), frozenset()):
                controls = LaneControls(frozenset(self._disabled_credentials), cooled, frozenset(closed | held))
                selection = select_lane(self._providers, self._selection,
                    stage=request.stage, seed=self._seed, logical_request_id=request.logical_request_id, controls=controls)
                if selection is not None:
                    break
            if selection is None:
                usable = {profile[:2] for profile in role_profiles(self._providers, request.stage, controls)}
                waits = [until - now for key, until in self._key_until.items() if until > now and key in usable]
                if waits and (back := self._soonest_return(request, now)) is not None:
                    waits.append(back[1] - now)
                return None, min(waits) if waits else 0, None
            reservation = reserve_start(self._pacing, self._pacing_policy,
                provider=selection.provider, model=selection.lane.model,
                now_ms=now, key_cooldown_until_ms=self._key_until.get(
                    (selection.provider, selection.lane.key_alias), 0))
            if reservation.wait_ms:
                return selection, reservation.wait_ms, None
            prior = self._pacing
            if commit:
                self._selection, self._pacing = selection.state, reservation.state
            return selection, 0, prior

    def _return_rested_lanes(self, now: int) -> None:
        """Readmit the lanes whose stated wait has passed."""
        for lane, retry_at in tuple(self._rate_limited.items()):
            if retry_at is not None and retry_at <= now and self._returns.get(lane, 0) < MAX_LANE_RETURNS:
                del self._rate_limited[lane]
                self._returned_at[lane] = now

    def _held_back(self) -> set[tuple[str, str, str]]:
        """Lanes limited in this run whose key also serves another model."""
        return {
            (name, alias, model) for name, alias, model in self._excluded_once
            if any(lane.key_alias == alias and lane.model != model
                   for provider in self._providers if provider.name == name
                   for lane in provider.lanes)
        }

    def _soonest_return(
        self, request: LogicalRequest, now: int,
    ) -> tuple[tuple[str, str, str], int] | None:
        """The rate-limited lane that serves this request again first, and
        when; None when that takes too long or no provider said it."""
        controls = LaneControls(frozenset(self._disabled_credentials), frozenset(), frozenset(self._disabled_lanes | self._refused_lanes(request)))
        found = None
        for lane in role_profiles(self._providers, request.stage, controls):
            retry_at = self._rate_limited.get(lane)
            if retry_at is None or self._returns.get(lane, 0) >= MAX_LANE_RETURNS:
                continue
            key_until = self._key_until.get(lane[:2], 0)
            # The key cooldown is kept in whole seconds, rounded up.
            if retry_at - now > MAX_PROVIDER_WAIT_MS or key_until - now >= MAX_PROVIDER_WAIT_MS + 1000:
                continue
            ready_at = max(retry_at, key_until, now + 1)
            if found is None or ready_at < found[1]:
                found = lane, ready_at
        return found

    def _provider_wait_ms(self, request: LogicalRequest) -> int:
        """The short wait a provider stated, once the role has no other lane;
        0 when there is none. Announced once, however many pairs wait."""
        with self._condition:
            now = self._clock()
            back = self._soonest_return(request, now)
            if back is None:
                return 0
            lane, ready_at = back
            # A few seconds more are the same pause, not another one.
            announce = now >= self._announced_wait_until or ready_at > self._announced_wait_until + 5_000
            if announce:
                self._announced_wait_until = ready_at
        if announce and self._on_wait is not None:
            try: self._on_wait(lane, ready_at - now, ready_at)
            except Exception: pass  # Advisory only, like the other notices.
        return ready_at - now

    def _raise_if_stopped(self, request: LogicalRequest | None = None) -> None:
        if self._stopping.is_set():
            raise DispatchStoppedError("the run was stopped")
        if request is not None and (stop := self._role_stops.get(stage_role(request.stage))):
            raise stop

    def _refused_lanes(self, request: LogicalRequest) -> set[tuple[str, str, str]]:
        """Lanes that already refused this exact prompt: too long, or HTTP 400."""
        prompt = (request.logical_request_id, request.payload_fingerprint)
        refused = self._too_large.get(prompt, ())
        return self._bad_requests.get(prompt, set()) | {
            (provider.name, lane.key_alias, lane.model)
            for provider in self._providers for lane in provider.lanes
            if (provider.name, lane.model) in refused
        }

    def _refusing_lanes(self, request: LogicalRequest) -> set[tuple[str, str, str]]:
        """Those of them that would still serve the request's role."""
        with self._condition:
            controls = LaneControls(frozenset(self._disabled_credentials), frozenset(), frozenset(self._disabled_lanes))
            return self._refused_lanes(request).intersection(
                role_profiles(self._providers, request.stage, controls))

    def _assignment(
        self,
        selection: LaneSelection,
        prior: PacingState | None,
    ) -> DispatchAssignment:
        with self._condition:
            self._counter += 1
            profile = (selection.provider, selection.lane.key_alias, selection.lane.model)
            state = self._cooldowns.get(profile)
            # A lane back from its stated wait follows the provider's figures: a
            # doubled local cooldown would be an invented wait.
            post = bool(profile not in self._excluded_once and state and state.last_applied_seconds is not None
                and state.post_cooldown_successes < self._cooldown_policy.stable_successes and self._clock() >= state.next_eligible_at * 1000)
            selector = f"{selection.provider}:{selection.lane.model}"
            prior = prior or PacingState()
            return DispatchAssignment(
                selection.provider, selection.lane.key_alias, selection.lane.key_fingerprint,
                selection.lane.model, selection.lane_id,
                f"{selection.provider}:{self._counter}", post, self._clock(),
                selection.state.credential_cursor, selection.state.model_draw_index, prior.last_global_start_ms,
                dict(prior.last_model_starts_ms).get(selector),
                max((self._pacing.last_global_start_ms or 0) + self._pacing_policy.global_interval_ms, dict(self._pacing.last_model_starts_ms).get(selector, 0) + dict(self._pacing_policy.per_model_interval_ms).get(selector, 0)),
                self._pacing_policy.global_interval_ms,
                dict(self._pacing_policy.per_model_interval_ms).get(selector, 0),
                state,
                self._overrides.get(selector),
            )

    def _physical_call(
        self, request: LogicalRequest, entry: _LiveAttempt,
        assignment: DispatchAssignment,
    ) -> None:
        try:
            raw = self._transport.dispatch(request, assignment)
        except FatalDispatchError as exc:
            raw = exc
        except Exception:
            raw = technical_failure(request, "transport", dispatch_id=assignment.dispatch_attempt_id)
        result = None if isinstance(raw, FatalDispatchError) else normalise_jury_reply(request, assignment, raw)
        excluded = rejected = unavailable = None
        key = (assignment.provider, assignment.credential_alias)
        lane = (*key, assignment.model)
        with self._condition:
            if not entry.logical_done.is_set():
                if isinstance(raw, FatalDispatchError):
                    entry.error = raw
                else:
                    try:
                        known = key in self._disabled_credentials
                        known_lane = lane in self._disabled_lanes
                        excluded = self._apply_result(assignment, result)
                        if not known and key in self._disabled_credentials:
                            rejected = key
                        if not known_lane and lane in self._disabled_lanes:
                            unavailable = lane
                    except Exception:
                        entry.error = FatalDispatchError("dispatch state projection failed")
                    entry.result = result
                entry.logical_done.set()
            elif result is not None and not isinstance(result, TechnicalFailure):
                # The wall expired but the provider did answer (and the answer
                # is already durable): keep it for the retry's adoption.
                self._late_answers[request.logical_request_id] = result
            entry.physical_done.set()
            self._limiter.release()
            if not entry.owner_active:
                self._live.pop(request.logical_request_id, None)
            self._condition.notify_all()
        if excluded is not None and self._on_exclusion is not None:
            try: self._on_exclusion(*excluded)
            except Exception: pass  # Advisory only; the attempt audit is durable.
        if rejected is not None and self._on_rejected is not None:
            try: self._on_rejected(rejected)
            except Exception: pass  # Advisory only; the attempt audit is durable.
        if unavailable is not None and self._on_unavailable is not None:
            try: self._on_unavailable(unavailable)
            except Exception: pass  # Advisory only; the attempt audit is durable.

    def _await_physical(
        self, request: LogicalRequest, entry: _LiveAttempt,
        assignment: DispatchAssignment,
    ) -> JuryReply:
        budget = self._timeout
        if request.deadline_ms is not None:
            budget = min(budget, max(0, request.deadline_ms - self._clock()))
        if self._await_event(entry.logical_done, self._clock() + budget):
            if entry.error is not None: raise entry.error
            if entry.result is None:
                raise SchedulerError("physical call completed without result")
            return entry.result
        result = technical_failure(request, "timeout", dispatch_id=assignment.dispatch_attempt_id)
        with self._condition:
            if not entry.logical_done.is_set():
                entry.result = result
                entry.logical_done.set()
                self._condition.notify_all()
            return entry.result or result

    def _apply_result(
        self, assignment: DispatchAssignment, result: JuryReply,
    ) -> tuple[tuple[str, str, str], int | None] | None:
        """Project one result; return a new rate-limit exclusion to announce.
        A repeated exclusion keeps the latest provider hint, unannounced."""
        key = (assignment.provider, assignment.credential_alias)
        profile = (*key, assignment.model)
        if isinstance(result, TechnicalFailure):
            if result.cause == "credential_invalid":
                self._disabled_credentials.add(key)
            elif result.cause == "lane_unavailable":
                if profile in self._answered and profile not in self._lost_at:
                    self._lost_at[profile] = self._clock()
                    self._key_until[key] = max(
                        self._key_until.get(key, 0), self._lost_at[profile] + _LOST_LANE_PAUSE_MS)
                # A call already out at the first failure says nothing new.
                elif assignment.started_at_ms > self._lost_at.get(profile, -1):
                    self._disabled_lanes.add(profile)
            elif result.cause == "context_window_exceeded":
                self._too_large.setdefault(
                    (result.logical_request_id, result.payload_fingerprint), set()
                ).add((assignment.provider, assignment.model))
            elif _request_refused(result):
                self._bad_requests.setdefault(
                    (result.logical_request_id, result.payload_fingerprint), set()
                ).add(profile)
            elif result.cause == "rate_limited":
                current = self._cooldowns.get(profile, CooldownState())
                updated = transition(
                    self._cooldown_policy, current,
                    now=((result.observed_at_ms or self._clock()) + 999) // 1000,
                    status=429,
                    retry_after_seconds=None if result.retry_after_seconds is None else min(result.retry_after_seconds, MAX_RETRY_AFTER_SECONDS),
                    configured_override_seconds=self._overrides.get(
                        f"{assignment.provider}:{assignment.model}"),
                    post_cooldown=assignment.post_cooldown,
                )
                self._cooldowns[profile] = updated
                self._key_until[key] = updated.next_eligible_at * 1000
                retry_at = provider_retry_at_ms(result.retry_after_seconds, result.observed_at_ms or self._clock())
                first = profile not in self._excluded_once
                self._excluded_once.add(profile)
                # Calls that were already out when the lane came back say
                # nothing about its return; of the later ones only the first counts.
                if assignment.started_at_ms >= self._returned_at.get(profile, assignment.started_at_ms + 1):
                    del self._returned_at[profile]
                    self._returns[profile] = self._returns.get(profile, 0) + 1
                self._rate_limited[profile] = max((t for t in (self._rate_limited.get(profile), retry_at) if t is not None), default=None)
                return (profile, retry_at) if first else None
            return None
        self._answered.add(profile)
        self._lost_at.pop(profile, None)
        self._returned_at.pop(profile, None)
        self._returns.pop(profile, None)
        state = self._cooldowns.get(profile)
        if state is not None and assignment.post_cooldown:
            self._cooldowns[profile] = success(
                self._cooldown_policy, state, post_cooldown=True)

    def _raise_if_rate_limited(self, request: LogicalRequest) -> None:
        """Stop in order when typed rate limits emptied the request's role."""
        with self._condition:
            controls = LaneControls(frozenset(self._disabled_credentials), frozenset(), frozenset(self._disabled_lanes))
            lanes = tuple(p for p in role_profiles(self._providers, request.stage, controls) if p in self._rate_limited)
            if lanes:
                role = stage_role(request.stage)
                self._role_stops[role] = ProviderRateLimitedError(role, lanes, min((t for t in map(self._rate_limited.get, lanes) if t is not None), default=None))
                raise self._role_stops[role]

    def _finish_owner(
        self, request: LogicalRequest, entry: _LiveAttempt, result: JuryReply,
    ) -> None:
        with self._condition:
            if not entry.logical_done.is_set():
                entry.result = result
                entry.logical_done.set()
                entry.physical_done.set()
            entry.owner_active = False
            if entry.physical_done.is_set():
                self._live.pop(request.logical_request_id, None)
            self._condition.notify_all()

    def _wait_before_slot(self, wait_ms: int, deadline_ms: int | None) -> bool:
        if self._cancelled and self._cancelled():
            return False
        before = self._clock()
        if deadline_ms is not None and before + wait_ms > deadline_ms:
            return False
        remaining = wait_ms
        while remaining > 0:
            # With a cancellation hook the wait is sliced so a stop is honoured
            # within one quantum instead of after the whole cooldown.
            step = min(self._quantum, remaining) if self._cancelled else remaining
            self._sleep(step / 1000)
            remaining -= step
            self._raise_if_stopped()
            if self._cancelled and self._cancelled():
                return False
        # The wall clock may lag the sleeper's monotonic time (clock slew):
        # an early wake is not a failure, the caller re-checks eligibility and
        # waits out the shortfall. Only a clock that never advanced is broken.
        if self._clock() <= before:
            raise SchedulerError("scheduler clock did not advance during wait")
        return not self._cancelled or not self._cancelled()

    def _acquire_slot(self, deadline_ms: int | None) -> bool:
        if self._cancelled is None and deadline_ms is None:
            return self._limiter.acquire()
        remaining = None if deadline_ms is None else deadline_ms - self._clock()
        while remaining is None or remaining > 0:
            self._raise_if_stopped()
            if self._cancelled and self._cancelled():
                return False
            step = self._quantum if remaining is None else min(self._quantum, remaining)
            if self._limiter.acquire(step / 1000):
                return True
            if remaining is not None:
                remaining -= step
        return False

    def _await_event(self, event: threading.Event, deadline_ms: int | None) -> bool:
        remaining = None if deadline_ms is None else max(0, deadline_ms - self._clock())
        while remaining is None or remaining > 0:
            self._raise_if_stopped()
            if self._cancelled and self._cancelled():
                return False
            step = self._quantum if remaining is None else min(self._quantum, remaining)
            if event.wait(step / 1000):
                return True
            if remaining is not None:
                remaining -= step
        return event.is_set()


def _backoff_failure(result: object) -> bool:
    """Retryable provider-side outage: transport, or a provider failure that
    is not a protocol-invalid reply. Timeout, rate limit, credential, lane and
    refused-request failures have their own handling and never arm the back-off."""
    return isinstance(result, TechnicalFailure) and not _request_refused(result) and (
        result.cause == "transport"
        or result.cause == "provider_failure" and result.protocol_error_code is None
    )


def _request_refused(result: TechnicalFailure) -> bool:
    return result.cause == "provider_failure" and result.http_status == 400


def _rate_limited(result: object) -> bool:
    return isinstance(result, TechnicalFailure) and result.cause == "rate_limited"


def _validate_init(
    seed: str, cap: int, state: SchedulerState | None,
    timeout: int, quantum: int, pacing: PacingPolicy,
    cooldown: CooldownSettings, overrides: tuple[tuple[str, int], ...],
) -> None:
    bad_int = lambda value: isinstance(value, bool) or not isinstance(value, int) or value < 1
    if not isinstance(seed, str) or not seed or bad_int(cap) or state is not None and not isinstance(state, SchedulerState) or any(bad_int(value) for value in (timeout, quantum)) or len(dict(overrides)) != len(overrides) or any(not key or bad_int(value) for key, value in overrides):
        raise SchedulerError("scheduler policy or state is invalid")
    reserve_start(PacingState(), pacing, provider="validation", model="validation", now_ms=0)
    transition(cooldown, CooldownState(), now=0, status=None)
