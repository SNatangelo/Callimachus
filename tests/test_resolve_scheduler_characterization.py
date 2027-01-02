#!/usr/bin/env python3
# tests/test_resolve_scheduler_characterization.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Characterization of phase_resolve's provider-cooldown scheduler.

These tests pin behaviour that the existing scheduler tests leave open (the
recovery probe with no continuation, the 600 second bound for each queue, the
discovery-before-finalization tie break, provider key re-insertion order,
exhaustion that itself raises or returns ProviderCooldownDeferred, and the
branch with no batch session).  They describe what phase_resolve does today; a change here
is a change of scheduler behaviour.
"""

from __future__ import annotations

import contextlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403
from core.infra.db import RunRepository
from core.resolve import http as http_mod
from core.resolve import service as resolve_mod
from core.app.phases import resolve as resolve_phase
from tests import test_pipeline_parallel as _pipeline_parallel

_RESULT = {"result": {"status": "unverified", "via": "p"}, "attempts": []}
_EXPIRED = "rate_limit_exhausted: Resolve cooldown exceeded 600 seconds"
_NO_CONTINUATION = "rate_limit_exhausted: recovery probe has no provider continuation"


def _cooldown(not_before, provider):
    return http_mod.ProviderCooldownDeferred(not_before=not_before, provider=provider)


def _work(ref, not_before, *, module, provider="p", providers=None, kind="discovery_provider"):
    return resolve_mod.ProviderDeferredWork(
        kind=kind,
        tasks=[(_cooldown(not_before, name), module) for name in (providers or (provider,))],
        state={"ref": ref, "result": None, "attempts": [], "discovery_only": True},
    )


class ResolveSchedulerCharacterizationTests(unittest.TestCase):
    _make_run = _pipeline_parallel.PipelineParallelTests._make_run

    def _run_with_refs(self, tmp, count):
        run = self._make_run(tmp)
        repo = RunRepository.open(run)
        try:
            refs = repo.effective_parse_payload()["references"][:count]
        finally:
            repo.close()
        return run, refs

    def _patch(self, stack, refs, *, clock, sleeps, workers=1, batch=True, **named):
        """Patch phase_resolve the way the existing scheduler tests do."""
        def patch(target, name, **kwargs):
            return stack.enter_context(mock.patch.object(target, name, **kwargs))

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        patch(resolve_phase, "_load_parse_payload", return_value={"references": refs})
        patch(resolve_phase, "cross_reference_map", return_value={})
        patch(resolve_phase, "manuscript_pointer_ids", return_value=set())
        patch(resolve_phase, "_resolve_worker_count", return_value=workers)
        patch(resolve_phase, "_persist_discovery_wave")
        patch(resolve_phase, "_prime_phase_batch_sessions")
        patch(resolve_phase.time, "monotonic", side_effect=lambda: clock[0])
        patch(resolve_phase.time, "sleep", side_effect=sleep)
        patch(resolve_phase._resolve, "new_openalex_batch_session", return_value=None)
        patch(resolve_phase._resolve, "new_semantic_scholar_batch_session",
              return_value=mock.Mock(close=mock.Mock()) if batch else None)
        patch(resolve_phase._resolve, "new_pubmed_batch_session", return_value=None)
        patch(resolve_phase._resolve, "new_pmc_idconv_batch_session", return_value=None)
        patch(resolve_phase._resolve, "new_scholar_archive_circuit_session", return_value=mock.Mock())
        mocks = {"progress": patch(resolve_phase, "_progress")}
        for name, kwargs in named.items():
            target = resolve_phase._resolve if name in {
                "exhaust_provider_cooldown", "resume_semantic_scholar_cooldown",
            } else resolve_phase
            mocks[name] = patch(target, name, **kwargs)
        return mocks

    @staticmethod
    def _messages(mocks):
        return [call.args[0] for call in mocks["progress"].call_args_list]

    @staticmethod
    def _reasons(mocks):
        return [call.kwargs["reason"] for call in mocks["exhaust_provider_cooldown"].call_args_list]

    def test_discovery_queue_recovery_probe_without_continuation_is_exhausted(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1, r2) = self._run_with_refs(tmp, 2)
            works = {
                r1["id"]: _work(r1, 5000, module=SimpleNamespace(NAME="p")),
                # No module: a recovery probe has nothing to run.
                r2["id"]: _work(r2, 610, module=None),
            }
            clock, sleeps, finalized = [0.0], [], []

            def discover(_run, ref, **_kwargs):
                if ref["id"] == r2["id"]:
                    clock[0] = 601.0  # late work opens the shared recovery window
                return works[ref["id"]]

            def pipeline(_st, _run, ref, _context, **kwargs):
                finalized.append((ref["id"], kwargs["discovery_state"]))
                return {}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1, r2], clock=clock, sleeps=sleeps,
                    _discover_reference={"side_effect": discover},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                    exhaust_provider_cooldown={"return_value": _RESULT},
                )
                probe = stack.enter_context(mock.patch.object(
                    resolve_phase._resolve._http, "provider_recovery_probe",
                ))
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(self._reasons(mocks), [_EXPIRED, _NO_CONTINUATION])
        probe.assert_not_called()
        self.assertEqual(sleeps, [9.0])
        self.assertEqual(finalized, [(r1["id"], _RESULT), (r2["id"], _RESULT)])
        messages = self._messages(mocks)
        self.assertIn("p cooldown: reference 2 deferred during discovery; retrying in 9s (1 deferred)", messages)
        self.assertEqual(
            [m for m in messages if m.startswith("resolving reference ")],
            ["resolving reference 1/2", "resolving reference 2/2"],
        )

    def test_finalization_queue_recovery_probe_without_continuation_is_exhausted(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1, r2) = self._run_with_refs(tmp, 2)
            works = {
                r1["id"]: _work(r1, 5000, module=SimpleNamespace(NAME="p")),
                r2["id"]: _work(r2, 610, module=None),
            }
            clock, sleeps, calls = [0.0], [], []

            def pipeline(_st, _run, ref, _context, **kwargs):
                if kwargs.get("resolution") is not None:
                    calls.append(("terminal", ref["id"]))
                    return {}
                calls.append(("defer", ref["id"]))
                if ref["id"] == r2["id"]:
                    clock[0] = 601.0  # late work opens the shared recovery window
                return {"_semantic_scholar_deferred": works[ref["id"]]}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1, r2], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _RESULT},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                    _finalize_resumed_semantic_scholar={"side_effect": lambda _ref, outcome, _session: outcome},
                    exhaust_provider_cooldown={"return_value": _RESULT},
                )
                probe = stack.enter_context(mock.patch.object(
                    resolve_phase._resolve._http, "provider_recovery_probe",
                ))
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(self._reasons(mocks), [_EXPIRED, _NO_CONTINUATION])
        probe.assert_not_called()
        self.assertEqual(sleeps, [9.0])
        self.assertEqual(calls, [
            ("defer", r1["id"]), ("defer", r2["id"]),
            ("terminal", r1["id"]), ("terminal", r2["id"]),
        ])
        messages = self._messages(mocks)
        self.assertIn("p cooldown: reference 2 deferred during finalization; retrying in 9s (1 deferred)", messages)
        self.assertEqual(
            [m for m in messages if m.startswith("resolving reference ")],
            ["resolving reference 1/2", "resolving reference 2/2"],
        )

    def test_back_reference_met_by_a_cooldown_is_resumed(self):
        for batch in (True, False):
            with self.subTest(batch=batch), tempfile.TemporaryDirectory() as tmp:
                run, (r1, r2) = self._run_with_refs(tmp, 2)
                work = _work(r2, 5, module=SimpleNamespace(NAME="p"))
                clock, sleeps, calls = [0.0], [], []

                def pipeline(_st, _run, ref, _context, *, semantic_scholar_deferred=None, **_kwargs):
                    if ref["id"] == r2["id"] and semantic_scholar_deferred is None:
                        calls.append(("defer", ref["id"]))
                        return {"_semantic_scholar_deferred": work}
                    calls.append(("terminal", ref["id"]))
                    return {}

                with contextlib.ExitStack() as stack:
                    mocks = self._patch(
                        stack, [r1, r2], clock=clock, sleeps=sleeps, batch=batch,
                        _discover_reference={"return_value": _RESULT},
                        _resolve_reference_pipeline={"side_effect": pipeline},
                        # The antecedent has no stored result to inherit.
                        _inherit_cross_reference={"return_value": False},
                    )
                    stack.enter_context(mock.patch.object(
                        resolve_phase, "cross_reference_map", return_value={r2["id"]: (r1["id"], None)},
                    ))
                    self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

                self.assertEqual(calls, [
                    ("terminal", r1["id"]), ("defer", r2["id"]), ("terminal", r2["id"]),
                ])
                self.assertEqual(sleeps, [5.0])
                self.assertEqual(
                    [m for m in self._messages(mocks) if m.startswith("resolving reference ")],
                    ["resolving reference 1/2", "resolving reference 2/2"],
                )

    def test_equal_wake_prefers_discovery_head_over_finalization_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1, r2) = self._run_with_refs(tmp, 2)
            clock, sleeps, events = [0.0], [], []
            resumed = {"result": {"status": "unverified"}, "attempts": []}

            def discover(_run, ref, **_kwargs):
                # r1 waits in the discovery queue; r2 reaches finalization first.
                return _cooldown(5.0, "dp") if ref["id"] == r1["id"] else resumed

            def pipeline(_st, _run, ref, _context, *, semantic_scholar_deferred=None, **_kwargs):
                if semantic_scholar_deferred is not None:
                    events.append(f"resume:{semantic_scholar_deferred.provider}:{ref['id']}")
                    return {}
                if ref["id"] == r2["id"]:
                    events.append(f"defer:{ref['id']}")
                    return {"_semantic_scholar_deferred": _cooldown(5.0, "fp")}
                events.append(f"final:{ref['id']}")
                return {}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1, r2], clock=clock, sleeps=sleeps,
                    _discover_reference={"side_effect": discover},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                    resume_semantic_scholar_cooldown={"return_value": resumed},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        waits = [m for m in self._messages(mocks) if "cooldown:" in m]
        self.assertEqual(
            waits, ["dp cooldown: reference 1 deferred during discovery; retrying in 5s (2 deferred)"],
        )
        self.assertEqual(sleeps, [5.0])
        self.assertEqual(events, ["defer:r2", "final:r1", "resume:fp:r2"])

    def test_provider_key_is_reinserted_at_the_end_after_its_queue_empties(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1, r2) = self._run_with_refs(tmp, 2)
            clock, sleeps, events = [0.0], [], []
            first_resume = {"r1": True}

            def pipeline(_st, _run, ref, _context, *, semantic_scholar_deferred=None, **_kwargs):
                if semantic_scholar_deferred is None:
                    events.append(f"defer:{ref['id']}")
                    provider, not_before = ("p", 5.0) if ref["id"] == r1["id"] else ("q", 10.0)
                    return {"_semantic_scholar_deferred": _cooldown(not_before, provider)}
                events.append(f"resume:{semantic_scholar_deferred.provider}:{ref['id']}")
                if ref["id"] == r1["id"] and first_resume["r1"]:
                    first_resume["r1"] = False
                    # p's queue empties, then p is deferred again to the same
                    # wake time as q: p is now behind q in the provider map.
                    return {"_semantic_scholar_deferred": _cooldown(10.0, "p")}
                return {}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1, r2], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _RESULT},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(
            events,
            ["defer:r1", "defer:r2", "resume:p:r1", "resume:q:r2", "resume:p:r1"],
        )
        self.assertEqual(sleeps, [5.0, 5.0])
        waits = [m for m in self._messages(mocks) if "cooldown:" in m]
        self.assertEqual(waits, [
            "p cooldown: reference 1 deferred during finalization; retrying in 5s (2 deferred)",
            "q cooldown: reference 2 deferred during finalization; retrying in 5s (2 deferred)",
        ])

    def test_discovery_exhaustion_that_raises_cooldown_drops_the_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1,) = self._run_with_refs(tmp, 1)
            clock, sleeps = [0.0], []
            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _cooldown(5000, "p")},
                    _resolve_reference_pipeline={"return_value": {}},
                    exhaust_provider_cooldown={"side_effect": _cooldown(9000, "p")},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(sleeps, [600.0])
        self.assertEqual(self._reasons(mocks), [_EXPIRED])
        mocks["_resolve_reference_pipeline"].assert_not_called()
        self.assertEqual([m for m in self._messages(mocks) if m.startswith("resolving reference ")], [])

    def test_discovery_exhaustion_of_finished_work_is_not_finalized_again(self):
        # A sibling provider already finished the work, so closing this task
        # is cancelled; the marker must not reach the discovery cohort.
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1,) = self._run_with_refs(tmp, 1)
            clock, sleeps = [0.0], []
            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _work(r1, 5000, module=None)},
                    _resolve_reference_pipeline={"return_value": {}},
                    exhaust_provider_cooldown={"return_value": {"_provider_deferred_cancelled": True}},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(self._reasons(mocks), [_EXPIRED])
        mocks["_resolve_reference_pipeline"].assert_not_called()

    def test_expired_bare_discovery_deferral_finalizes_an_explicit_bound(self):
        # Real exhaustion: a deferral without work state is not dropped.
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1,) = self._run_with_refs(tmp, 1)
            clock, sleeps, finalized = [0.0], [], []

            def pipeline(_st, _run, ref, _context, **kwargs):
                finalized.append((ref["id"], kwargs["discovery_state"]))
                return {}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _cooldown(5000, "p")},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(sleeps, [600.0])
        self.assertEqual(len(finalized), 1)
        ref_id, state = finalized[0]
        self.assertEqual(ref_id, r1["id"])
        self.assertEqual(state["result"]["status"], "unverified")
        self.assertEqual(state["result"]["reason"], _EXPIRED)
        self.assertEqual([a["reason"] for a in state["attempts"]], [_EXPIRED])
        progress = [m for m in self._messages(mocks) if m.startswith("resolving reference ")]
        self.assertEqual(progress, ["resolving reference 1/1"])

    def test_resumed_discovery_that_fails_fails_only_its_reference(self):
        # Real resume of a deferral with nothing to resume, before its window
        # closes: it fails this reference as discovery itself would.
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1,) = self._run_with_refs(tmp, 1)
            clock, sleeps, finalized = [0.0], [], []

            def pipeline(_st, _run, ref, _context, **kwargs):
                finalized.append((ref["id"], kwargs["discovery_state"]))
                return {}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _cooldown(5.0, "p")},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(sleeps, [5.0])
        self.assertEqual(len(finalized), 1)
        ref_id, state = finalized[0]
        self.assertEqual(ref_id, r1["id"])
        self.assertEqual(resolve_phase._validate_discovery_state(state, ref_id=ref_id), "exception")
        self.assertIn("invalid Semantic Scholar resolve continuation", state["exception_result"]["reason"])
        progress = [m for m in self._messages(mocks) if m.startswith("resolving reference ")]
        self.assertEqual(progress, ["resolving reference 1/1"])

    def test_expired_bare_finalization_deferral_persists_an_explicit_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1,) = self._run_with_refs(tmp, 1)
            clock, sleeps, persisted = [0.0], [], []

            def pipeline(_st, _run, _ref, _context, *, resolution=None, **_kwargs):
                if resolution is None:
                    return {"_semantic_scholar_deferred": _cooldown(5000, "p")}
                persisted.append(resolution)
                return {}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _RESULT},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                    _finalize_resumed_semantic_scholar={
                        "side_effect": lambda _ref, outcome, _session: outcome,
                    },
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(sleeps, [600.0])
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0]["result"]["reason"], _EXPIRED)
        progress = [m for m in self._messages(mocks) if m.startswith("resolving reference ")]
        self.assertEqual(progress, ["resolving reference 1/1"])

    def _exhaust_finalization_queue(self, first_deferral, exhaust, *, finalize=None):
        """Defer r1 at finalization, then drain its queue through exhaustion."""
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1,) = self._run_with_refs(tmp, 1)
            clock, sleeps, resolutions = [0.0], [], []

            def pipeline(_st, _run, _ref, _context, **kwargs):
                if kwargs.get("resolution") is not None:
                    # Persistence takes dict(resolution): a deferral there
                    # was the --resume TypeError.
                    self.assertIsInstance(kwargs["resolution"], dict)
                    resolutions.append(kwargs["resolution"])
                    return {}
                return {"_semantic_scholar_deferred": first_deferral(r1)}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _RESULT},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                    _finalize_resumed_semantic_scholar={
                        "side_effect": finalize or (lambda _ref, outcome, _session: outcome),
                    },
                    exhaust_provider_cooldown={"side_effect": exhaust},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")
        progress = [m for m in self._messages(mocks) if m.startswith("resolving reference ")]
        return mocks, sleeps, resolutions, progress

    def test_finalization_exhaustion_reraising_the_same_work_drops_only_its_head(self):
        works = []

        def first_deferral(ref):
            works.append(_work(ref, 5000, module=SimpleNamespace(NAME="p"), providers=("p", "q")))
            return works[0]

        def exhaust(deferred, provider, *, reason):
            deferred.tasks.pop(provider)
            if deferred.tasks:
                raise deferred  # the sibling q is still queued: no second entry
            return _RESULT

        mocks, sleeps, resolutions, progress = self._exhaust_finalization_queue(
            first_deferral, exhaust,
        )
        self.assertEqual(sleeps, [600.0])
        self.assertEqual(self._reasons(mocks), [_EXPIRED, _EXPIRED])
        self.assertEqual(resolutions, [_RESULT])
        self.assertEqual(progress, ["resolving reference 1/1"])

    def test_finalization_exhaustion_that_raises_a_new_cooldown_requeues_the_reference(self):
        outcomes = iter([_cooldown(9000, "p"), None])

        def exhaust(_deferred, _provider, *, reason):
            outcome = next(outcomes)
            if outcome is not None:
                raise outcome
            return _RESULT

        mocks, sleeps, resolutions, progress = self._exhaust_finalization_queue(
            lambda _ref: _cooldown(5000, "p"), exhaust,
        )
        # The new cooldown inherits the expired 600 second bound of p.
        self.assertEqual(sleeps, [600.0])
        self.assertEqual(self._reasons(mocks), [_EXPIRED, _EXPIRED])
        self.assertEqual(resolutions, [_RESULT])
        self.assertEqual(progress, ["resolving reference 1/1"])

    def test_exhaustion_returning_new_work_requeues_it_instead_of_persisting_it(self):
        # A further fallback provider is still cooling down: exhaustion
        # returns its new work instead of a resolution.
        returned = []

        def exhaust(deferred, _provider, *, reason):
            if returned:
                self.assertIs(deferred, returned[0])
                return _RESULT
            returned.append(_work(
                deferred.state["ref"], 9000, module=SimpleNamespace(NAME="p"),
                kind="discovery_fallback",
            ))
            return returned[0]

        mocks, sleeps, resolutions, progress = self._exhaust_finalization_queue(
            lambda ref: _work(ref, 5000, module=SimpleNamespace(NAME="p")), exhaust,
        )
        self.assertEqual(sleeps, [600.0])
        self.assertEqual(self._reasons(mocks), [_EXPIRED, _EXPIRED])
        self.assertEqual(resolutions, [_RESULT])
        self.assertEqual(progress, ["resolving reference 1/1"])

    def test_enrichment_deferred_while_finalizing_an_exhaustion_requeues_the_reference(self):
        # Finalizing the exhausted discovery state meets an enrichment
        # provider in cooldown: the reference waits for it, the run goes on.
        final = {"status": "resolved", "via": "p", "attempts": [], "trace": {}}
        enrichment = []

        def finalize(ref, outcome, _session):
            if not enrichment:
                enrichment.append(_work(
                    ref, 5000, module=SimpleNamespace(NAME="q"), provider="q",
                    kind="enrichment_provider",
                ))
                raise enrichment[0]
            return outcome

        def exhaust(deferred, _provider, *, reason):
            return final if enrichment and deferred is enrichment[0] else _RESULT

        mocks, sleeps, resolutions, progress = self._exhaust_finalization_queue(
            lambda ref: _work(ref, 5000, module=SimpleNamespace(NAME="p")), exhaust,
            finalize=finalize,
        )
        # q opens its own 600 second window when the enrichment is deferred.
        self.assertEqual(sleeps, [600.0, 600.0])
        self.assertEqual(self._reasons(mocks), [_EXPIRED, _EXPIRED])
        self.assertIs(mocks["exhaust_provider_cooldown"].call_args.args[0], enrichment[0])
        self.assertEqual(resolutions, [final])
        self.assertEqual(progress, ["resolving reference 1/1"])

    def _resume_finalization_queue(self, work, resume):
        """Defer r1 at finalization with ``work``, then drain it by resuming."""
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1,) = self._run_with_refs(tmp, 1)
            clock, sleeps, events = [0.0], [], []

            def pipeline(_st, _run, _ref, _context, *, semantic_scholar_deferred=None, **_kwargs):
                if semantic_scholar_deferred is None:
                    return {"_semantic_scholar_deferred": work}
                provider = semantic_scholar_deferred._resume_provider
                events.append((provider, clock[0]))
                return resume(provider, clock[0])

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, [r1], clock=clock, sleeps=sleeps,
                    _discover_reference={"return_value": _RESULT},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")
        progress = [m for m in self._messages(mocks) if m.startswith("resolving reference ")]
        return events, sleeps, progress

    def test_resumed_work_that_moves_to_a_new_provider_is_queued_there(self):
        # Identifier repair: the p search resumes, then the validation stage
        # waits on q and the same work is raised again without a p task.
        work = _work({"id": "r1"}, 5.0, module=SimpleNamespace(NAME="p"))

        def resume(provider, now):
            work.tasks.pop(provider)
            if provider == "p":
                work.tasks["q"] = {"exc": _cooldown(now + 5.0, "q"), "module": None}
                return {"_semantic_scholar_deferred": work}
            return {}

        events, sleeps, progress = self._resume_finalization_queue(work, resume)
        self.assertEqual(events, [("p", 5.0), ("q", 10.0)])
        self.assertEqual(sleeps, [5.0, 5.0])
        self.assertEqual(progress, ["resolving reference 1/1"])

    def test_resumed_work_deferred_again_on_its_provider_also_queues_a_new_one(self):
        work = _work({"id": "r1"}, 5.0, module=SimpleNamespace(NAME="p"))
        calls = []

        def resume(provider, now):
            calls.append(provider)
            if len(calls) == 1:
                # p is deferred again, and the work now also waits on q.
                work.tasks["p"]["exc"] = _cooldown(20.0, "p")
                work.tasks["q"] = {"exc": _cooldown(10.0, "q"), "module": None}
                return {"_semantic_scholar_deferred": work}
            work.tasks.pop(provider)
            return {"_semantic_scholar_deferred": work} if work.tasks else {}

        events, sleeps, progress = self._resume_finalization_queue(work, resume)
        # p keeps a single queue entry: q's new entry does not duplicate it.
        self.assertEqual(events, [("p", 5.0), ("q", 10.0), ("p", 20.0)])
        self.assertEqual(sleeps, [5.0, 5.0, 10.0])
        self.assertEqual(progress, ["resolving reference 1/1"])

    def test_parallel_discovery_collects_a_cooldown_raised_by_a_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, (r1, r2) = self._run_with_refs(tmp, 2)
            clock, sleeps, events = [0.0], [], []
            resumed = {"result": {"status": "unverified"}, "attempts": []}

            def discover(_run, ref, **_kwargs):
                if ref["id"] == r1["id"]:
                    raise _cooldown(5.0, "p")
                return resumed

            def pipeline(_st, _run, ref, _context, **_kwargs):
                events.append(ref["id"])
                return {}

            with contextlib.ExitStack() as stack:
                self._patch(
                    stack, [r1, r2], clock=clock, sleeps=sleeps, workers=2,
                    _discover_reference={"side_effect": discover},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                    resume_semantic_scholar_cooldown={"return_value": resumed},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        self.assertEqual(events, ["r2", "r1"])
        self.assertEqual(sleeps, [5.0])

    def test_asking_everything_again_takes_no_result_from_the_library(self):
        for ignored in (False, True):
            with self.subTest(ignored=ignored), tempfile.TemporaryDirectory() as tmp, \
                    contextlib.ExitStack() as stack:
                run, refs = self._run_with_refs(tmp, 1)
                mocks = self._patch(
                    stack, refs, clock=[0.0], sleeps=[], batch=False,
                    _library_resolutions_for_refs={"return_value": {}},
                    _resolve_reference_pipeline={"return_value": {}},
                )
                resolve_phase.phase_resolve({"run_dir": run, "ignore_saved_answers": ignored})
                offered = mocks["_library_resolutions_for_refs"].call_args.args[1]
                self.assertEqual([ref["id"] for ref in offered], [] if ignored else [refs[0]["id"]])

    def test_without_batch_sessions_finalizes_snapshots_then_refs_then_library_then_drains(self):
        with tempfile.TemporaryDirectory() as tmp:
            run, refs = self._run_with_refs(tmp, 4)
            r1, r2, r3, r4 = refs
            snapshot = {"result": {"status": "unverified"}, "attempts": []}
            library = {"status": "resolved", "via": "library"}
            clock, sleeps, calls = [0.0], [], []

            def pipeline(_st, _run, ref, _context, *, semantic_scholar_deferred=None, **kwargs):
                if semantic_scholar_deferred is not None:
                    calls.append(("resume", ref["id"]))
                    return {}
                calls.append((
                    ref["id"], kwargs["discovery_state"], kwargs["resolution"],
                    kwargs["resolution_from_library"],
                ))
                if ref["id"] == r1["id"]:
                    return {"_semantic_scholar_deferred": _cooldown(5.0, "p")}
                return {}

            with contextlib.ExitStack() as stack:
                mocks = self._patch(
                    stack, refs, clock=clock, sleeps=sleeps, batch=False,
                    _discover_reference={},
                    _library_resolutions_for_refs={"return_value": {r4["id"]: library}},
                    _load_discovery_snapshots={"return_value": {r2["id"]: snapshot}},
                    _resolve_reference_pipeline={"side_effect": pipeline},
                )
                self.assertEqual(resolve_phase.phase_resolve({"run_dir": run}), "fetch")

        mocks["_discover_reference"].assert_not_called()
        mocks["progress"].assert_called()
        self.assertEqual(calls, [
            (r2["id"], snapshot, None, False),
            (r1["id"], None, None, False),
            (r3["id"], None, None, False),
            (r4["id"], None, library, True),
            ("resume", r1["id"]),
        ])
        self.assertEqual(sleeps, [5.0])
        messages = self._messages(mocks)
        self.assertIn("p cooldown: reference 1 deferred during finalization; retrying in 5s (1 deferred)", messages)
        self.assertEqual(
            [m for m in messages if m.startswith("resolving reference ")],
            [f"resolving reference {n}/4" for n in (1, 2, 3, 4)],
        )


if __name__ == "__main__":
    unittest.main()
