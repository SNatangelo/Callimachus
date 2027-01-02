# tests/test_oa_fetch_phase.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused tests for fetch orchestration around table-only citations."""

from tests._bootstrap import *  # noqa: F401,F403

from types import SimpleNamespace
from unittest import mock
import io
import os
import tempfile

from core.app.phases import fetch as fetch_phase
from core.infra import perf
from core.app.fetch import answers as fetch_answers
from core.app.fetch import completion as fetch_completion
from core.app.fetch import ocr as fetch_ocr
from core.app.fetch import replay as fetch_replay


class TestAutomaticFetchFailureContainment(unittest.TestCase):
    def test_standalone_fetch_auto_ledger_resumes_missing_units_despite_stale_flag(self):
        from core.infra.db import RunRepository

        calls = []

        def fake_fetch(ref, *_args, **_kwargs):
            calls.append(ref["id"])
            return {"status": "download_error", "method": "test"}

        with tempfile.TemporaryDirectory(dir=os.getcwd()) as run:
            refs = {
                "r1": {"id": "r1", "ref_number": 1},
                "r2": {"id": "r2", "ref_number": 2},
            }
            repo = RunRepository.create(
                run, run_id="fetch-auto-ledger", input_path="input.pdf",
                input_sha256="abc", accuracy="standard", style=None,
                model_id=None, http_profile="default", challenge_mode="off",
                fixture_fingerprint="fixture",
            )
            repo.replace_parse_payload(claims=[], references=list(refs.values()), citations=[])
            for ref_id in refs:
                repo.upsert_resolve_result(ref_id, {"ref_id": ref_id, "status": "resolved"})
            repo.close()

            st = {"run_dir": run, "auto_fetch_attempted": True}
            with mock.patch.object(fetch_phase._fetch, "fetch_fulltext", side_effect=fake_fetch), \
                 mock.patch.object(fetch_phase, "_record_fetch_attempts"), \
                 mock.patch.object(fetch_phase, "_save_state"):
                first = fetch_phase._auto_fetch_fulltexts(st, [{"ref_id": "r1"}], refs)
                resumed = fetch_phase._auto_fetch_fulltexts(
                    st, [{"ref_id": "r1"}, {"ref_id": "r2"}, {"ref_id": "r2"}], refs,
                )

            repo = RunRepository.open(run)
            try:
                rows = repo.list_integrity_unit_completions("fetch_auto")
            finally:
                repo.close()

        self.assertEqual(calls, ["r1", "r2"])
        self.assertEqual([row["unit_id"] for row in rows], ["r1", "r2"])
        self.assertEqual([item["ref_id"] for item in first], ["r1"])
        self.assertEqual([item["ref_id"] for item in resumed], ["r1", "r2"])

    def test_fetch_auto_audit_failure_does_not_append_completion(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"status": "resolved"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value={"status": "download_error"}), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts", side_effect=RuntimeError("audit failed")) as record, \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            with self.assertRaisesRegex(RuntimeError, "audit failed"):
                fetch_phase._auto_fetch_fulltexts(
                    {"run_dir": "run"}, [{"ref_id": "r1"}],
                    {"r1": {"id": "r1", "ref_number": 1}},
                )

        repo.append_integrity_unit_completion.assert_not_called()
        record.assert_called_once()

    def test_fetch_auto_rejects_missing_or_malformed_completion_ledger(self):
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=None), mock.patch.object(fetch_completion, "_repo_open", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "completion repository is unavailable"):
                fetch_phase._auto_fetch_fulltexts({"run_dir": "run"}, [], {})

        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = [{
            "unit_id": "r1", "payload": {"ref_id": "other", "status": "stored"},
        }]
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo):
            with self.assertRaisesRegex(RuntimeError, "completion identity is invalid"):
                fetch_phase._auto_fetch_fulltexts({"run_dir": "run"}, [], {})

        repo.list_integrity_unit_completions.return_value = [{
            "unit_id": "r1#2", "payload": {"ref_id": "r1", "status": "stored"},
        }]
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo):
            with self.assertRaisesRegex(RuntimeError, "completion identity is invalid"):
                fetch_phase._auto_fetch_fulltexts({"run_dir": "run"}, [], {})

        repo.list_integrity_unit_completions.return_value = [{
            "unit_id": "r1",
            "payload": {
                "ref_id": "r1", "status": "stored", "stored_as": "parsed/r1.txt",
                "_fetch_auto_source": {
                    "source_text_id": "source-r2", "ref_id": "r2",
                    "stored_path": "sources/parsed/r1.txt", "sha256": "a",
                    "char_count": 1, "recorded_at": "now", "origin": "user",
                },
            },
        }]
        repo.list_source_texts.return_value = []
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo):
            with self.assertRaisesRegex(RuntimeError, "source binding is invalid"):
                fetch_phase._auto_fetch_fulltexts({"run_dir": "run"}, [], {})

    def test_invalidated_stored_completion_retries_once_and_resumes_latest_cycle(self):
        from core.infra.db import RunRepository

        calls = []
        with tempfile.TemporaryDirectory(dir=os.getcwd()) as run:
            ref = {"id": "r1", "ref_number": 1}
            repo = RunRepository.create(
                run, run_id="fetch-auto-retry", input_path="input.pdf",
                input_sha256="abc", accuracy="standard", style=None,
                model_id=None, http_profile="default", challenge_mode="off",
                fixture_fingerprint="fixture",
            )
            repo.replace_parse_payload(claims=[], references=[ref], citations=[])
            repo.upsert_resolve_result("r1", {"ref_id": "r1", "status": "resolved"})
            repo.close()
            original = fetch_phase._sources.store_text(
                run, ref, "fulltext", "user", "original full text",
                library_ref=ref,
            )
            repo = RunRepository.open(run)
            original_source = repo.list_source_texts("r1")[0]
            repo.append_integrity_unit_completion(
                "fetch_auto", "r1", {
                    "ref_id": "r1", "status": "stored", "method": "old",
                    "stored_as": original["stored_as"],
                    "_fetch_auto_source": fetch_completion._fetch_auto_source_binding(original_source),
                },
            )
            repo.close()
            os.unlink(os.path.join(run, "sources", original["stored_as"]))
            fetch_phase._sources.reconcile_materialized_texts(run)
            repo = RunRepository.open(run)
            self.assertEqual(repo.list_source_texts("r1"), [])
            repo.close()

            def fake_fetch(given_ref, *_args, **_kwargs):
                calls.append(given_ref["id"])
                entry = fetch_phase._sources.store_text(
                    run, given_ref, "fulltext", "user", f"replacement full text {len(calls)}",
                    library_ref=given_ref,
                )
                return {
                    "status": "stored", "method": "replacement",
                    "stored_as": entry["stored_as"],
                }

            state = {"run_dir": run}
            with mock.patch.object(fetch_phase._fetch, "fetch_fulltext", side_effect=fake_fetch), \
                 mock.patch.object(fetch_phase, "_save_state"):
                with mock.patch.object(
                    fetch_phase, "_record_fetch_attempts", side_effect=RuntimeError("audit failed"),
                ):
                    with self.assertRaisesRegex(RuntimeError, "audit failed"):
                        fetch_phase._auto_fetch_fulltexts(
                            state, [{"ref_id": "r1"}], {"r1": ref},
                        )
                repo = RunRepository.open(run)
                try:
                    self.assertEqual(
                        [row["unit_id"] for row in repo.list_integrity_unit_completions("fetch_auto")],
                        ["r1"],
                    )
                finally:
                    repo.close()
                with mock.patch.object(fetch_phase, "_record_fetch_attempts"):
                    fetch_phase._auto_fetch_fulltexts(state, [{"ref_id": "r1"}], {"r1": ref})
                    fetch_phase._auto_fetch_fulltexts(state, [{"ref_id": "r1"}], {"r1": ref})

            repo = RunRepository.open(run)
            try:
                rows = repo.list_integrity_unit_completions("fetch_auto")
            finally:
                repo.close()

        self.assertEqual(calls, ["r1", "r1"])
        self.assertEqual([row["unit_id"] for row in rows], ["r1", "r1#2"])

    def test_append_close_failure_keeps_durable_completion_and_rotates_checkpoint(self):
        repo = mock.Mock()
        repo.close.side_effect = RuntimeError("append close failed")
        checkpoint = mock.Mock()
        with mock.patch.object(fetch_completion, "_repo_open", return_value=repo):
            with self.assertRaisesRegex(RuntimeError, "append close failed"):
                fetch_completion._append_fetch_auto_completion(
                    {"run_dir": "run", "_integrity_unit_checkpoint": checkpoint},
                    "r1", {"ref_id": "r1", "status": "download_error"}, 0,
                )

        repo.append_integrity_unit_completion.assert_called_once_with(
            "fetch_auto", "r1", {"ref_id": "r1", "status": "download_error"},
        )
        checkpoint.assert_called_once_with("fetch_auto", "r1")

    def test_fetch_auto_append_failure_does_not_rotate_checkpoint(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        repo.append_integrity_unit_completion.side_effect = RuntimeError("append failed")
        checkpoint = mock.Mock()
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"status": "resolved"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value={"status": "download_error"}), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts") as record, \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            with self.assertRaisesRegex(RuntimeError, "append failed"):
                fetch_phase._auto_fetch_fulltexts(
                    {"run_dir": "run", "_integrity_unit_checkpoint": checkpoint},
                    [{"ref_id": "r1"}], {"r1": {"id": "r1", "ref_number": 1}},
                )

        record.assert_called_once()
        checkpoint.assert_not_called()

    def test_fetch_auto_callback_failure_keeps_durable_completion(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        checkpoint = mock.Mock(side_effect=RuntimeError("checkpoint failed"))
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"status": "resolved"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value={"status": "download_error"}), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts") as record, \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            with self.assertRaisesRegex(RuntimeError, "checkpoint failed"):
                fetch_phase._auto_fetch_fulltexts(
                    {"run_dir": "run", "_integrity_unit_checkpoint": checkpoint},
                    [{"ref_id": "r1"}], {"r1": {"id": "r1", "ref_number": 1}},
                )

        record.assert_called_once()
        repo.append_integrity_unit_completion.assert_called_once()
        checkpoint.assert_called_once_with("fetch_auto", "r1")

    def test_auto_fetch_reuses_resolve_context_and_keeps_frozen_queue_hooks(self):
        context = mock.Mock()
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        source = SimpleNamespace(
            source_text_id="source-r1", ref_id="r1", tier="fulltext", origin="oa",
            stored_path="sources/parsed/r1.txt", sha256="a", char_count=1, recorded_at="now",
        )
        repo.list_source_texts.return_value = [source]
        stored = {
            "status": "stored", "method": "oa", "fetch_trace": [],
            "stored_as": "parsed/r1.txt",
        }
        st = {"run_dir": "run"}
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/x"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=stored) as fetch_fulltext, \
             mock.patch.object(fetch_phase, "_record_fetch_attempts") as record, \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                st, [{"ref_id": "r1"}], {"r1": {"id": "r1", "ref_number": 1}},
                resolve_fetch_context=context,
            )

        context.begin_fetch_phase.assert_called_once_with()
        context.disable_persistence.assert_not_called()
        self.assertIs(fetch_fulltext.call_args.kwargs["fetch_context"], context)
        self.assertIsNotNone(fetch_fulltext.call_args.kwargs["queue_persistence_hooks"])
        record.assert_called_once()
        self.assertEqual(results[0]["status"], "stored")

    def test_auto_fetch_without_resolve_context_creates_a_fresh_context(self):
        context = mock.Mock()
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/x"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "new_fetch_run_context", return_value=context) as new_context, \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value={"status": "no_match"}) as fetch_fulltext, \
             mock.patch.object(fetch_phase, "_record_fetch_attempts"), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}],
                {"r1": {"id": "r1", "ref_number": 1}},
            )

        new_context.assert_called_once_with()
        context.begin_fetch_phase.assert_not_called()
        context.disable_persistence.assert_not_called()
        self.assertIs(fetch_fulltext.call_args.kwargs["fetch_context"], context)

    def test_serial_jobs_leave_historical_deadline_boundary_to_fetch(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        clock = [100.0]
        observed = {}

        def fake_fetch(ref, _run, _resolved, **kwargs):
            observed[ref["id"]] = kwargs.get("deadline")
            if ref["id"] == "r1":
                clock[0] += 50.0
            return {"status": "not_found", "method": "test", "fetch_deadline": 123.0}

        refs = {
            "r1": {"id": "r1", "ref_number": 1},
            "r2": {"id": "r2", "ref_number": 2},
        }
        st = {
            "run_dir": "run", "_integrity_unit_checkpoint": lambda *_args: None,
        }
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
            "r1": {"doi": "10/r1"}, "r2": {"doi": "10/r2"},
        }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
            fetch_completion, "_integrity_completed_unit_rows", return_value=[]
        ), mock.patch.object(fetch_phase._fetch, "fetch_fulltext", side_effect=fake_fetch), mock.patch.object(
            fetch_phase._fetch, "_fetch_budget_seconds", return_value=10.0
        ), mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), mock.patch.object(
            fetch_phase, "_record_fetch_attempts"
        ), mock.patch.object(fetch_phase, "_save_state"), mock.patch.object(
            fetch_phase, "_progress"
        ) as progress:
            fetch_phase._auto_fetch_fulltexts(st, [{"ref_id": "r1"}, {"ref_id": "r2"}], refs)

        self.assertEqual(observed, {"r1": None, "r2": None})
        messages = [call.args[0] for call in progress.call_args_list]
        self.assertEqual(
            messages[0],
            "automatic full-text retrieval: 0/2 references completed (1 worker)",
        )
        self.assertIn(
            "automatic full-text retrieval 1/2: reference [1] "
            "no full text stored (not_found)",
            messages,
        )
        self.assertIn(
            "automatic full-text retrieval 2/2: reference [2] "
            "no full text stored (not_found)",
            messages,
        )
        for call in repo.append_integrity_unit_completion.call_args_list:
            self.assertNotIn("fetch_deadline", call.args[2])

    def test_serial_scheduler_runs_ready_job_before_deferred_retry(self):
        old_perf = os.environ.get(perf.ENV_PERF)
        os.environ[perf.ENV_PERF] = "1"
        perf.reset()
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        clock = [100.0]
        calls, checkpoints, progress_messages = [], [], []
        sources = {
            ref_id: SimpleNamespace(
                source_text_id=f"source-{ref_id}", ref_id=ref_id, tier="fulltext",
                origin="test", stored_path=f"sources/parsed/{ref_id}.txt", sha256=ref_id,
                char_count=1, recorded_at="now",
            ) for ref_id in ("r1", "r2")
        }
        repo.list_source_texts.side_effect = lambda ref_id=None: (
            list(sources.values()) if ref_id is None else [sources[ref_id]]
        )

        def fake_fetch(ref, _run, _resolved, **_kwargs):
            calls.append(ref["id"])
            if ref["id"] == "r1" and calls.count("r1") == 1:
                return {
                    "status": "rate_limit_deferred", "method": "test",
                    "deferred_host": "user@WWW.Cooldown.test:443", "deferred_until": 105.0,
                }
            return {"status": "stored", "method": "test", "stored_as": f"parsed/{ref['id']}.txt"}

        refs = {
            "r1": {"id": "r1", "ref_number": 1},
            "r2": {"id": "r2", "ref_number": 2},
        }
        st = {
            "run_dir": "run",
            "_integrity_unit_checkpoint": lambda group, unit: checkpoints.append((group, unit)),
        }
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
            "r1": {"doi": "10/r1"}, "r2": {"doi": "10/r2"},
        }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
            fetch_completion, "_integrity_completed_unit_rows", return_value=[]
        ), mock.patch.object(fetch_phase._fetch, "fetch_fulltext", side_effect=fake_fetch), mock.patch.object(
            fetch_phase._fetch, "_fetch_budget_seconds", return_value=10.0
        ), mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), mock.patch.object(
            fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        ), mock.patch.object(fetch_phase, "_record_fetch_attempts"), mock.patch.object(
            fetch_phase, "_save_state"
        ), mock.patch.object(fetch_phase, "_progress", side_effect=progress_messages.append):
            fetch_phase._auto_fetch_fulltexts(st, [{"ref_id": "r1"}, {"ref_id": "r2"}], refs)

        try:
            self.assertEqual(calls, ["r1", "r2", "r1"])
            self.assertEqual(
                [unit for group, unit in checkpoints if group == "fetch_auto"], ["r2", "r1"],
            )
            self.assertEqual(
                [message for message in progress_messages if "starting reference" in message],
                [
                    "automatic full-text retrieval: starting reference [1]",
                    "automatic full-text retrieval: starting reference [2]",
                ],
            )
            assert perf.summary()["spans"]
            row = next(row for row in perf.summary()["spans"] if row["phase"] == "fetch_wait")
            self.assertEqual(row["key"], "cooldown.test")
        finally:
            if old_perf is None:
                os.environ.pop(perf.ENV_PERF, None)
            else:
                os.environ[perf.ENV_PERF] = old_perf
            perf.reset()

    def test_cooldown_replays_only_the_deferred_frozen_candidate(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        clock = [100.0]
        calls = []
        refs = {
            "r1": {"id": "r1", "ref_number": 1},
            "r2": {"id": "r2", "ref_number": 2},
        }

        def first_pass(ref, _run, _resolved, **_kwargs):
            calls.append(("full", ref["id"]))
            if ref["id"] == "r1":
                return {
                    "status": "rate_limit_deferred", "method": "doi",
                    "deferred_host": "cooldown.test", "deferred_until": 105.0,
                    "fetch_trace": {"execution": {"attempts": [{
                        "request": "none", "outcome": "rate_limit_deferred",
                        "reason_code": "host_cooldown", "frozen_candidate_id": 9,
                    }]}},
                }
            return {"status": "stored", "method": "ready", "stored_as": "parsed/r2.txt"}

        def replay(ref, _run, _resolved, candidate, candidate_id, **_kwargs):
            calls.append(("replay", ref["id"], candidate["url"], candidate_id))
            return {
                "status": "stored", "method": "cooled", "stored_as": "parsed/r1.txt",
                "fetch_trace": {"execution": {"attempts": [{
                    "status": 200, "request": "sent", "frozen_candidate_id": candidate_id,
                }]}},
            }

        repo.get_frozen_fetch_candidate_record.return_value = {
            "ref_id": "r1", "stage": "published", "candidate": {
                "method": "cooled", "url": "https://cooldown.test/a.pdf", "kind": "pdf",
            },
        }
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
            "r1": {"doi": "10/r1"}, "r2": {"doi": "10/r2"},
        }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
            fetch_phase._fetch, "fetch_fulltext", side_effect=first_pass
        ), mock.patch.object(
            fetch_phase._fetch, "_fetch_frozen_candidate", side_effect=replay
        ), mock.patch.object(
            fetch_phase.time, "monotonic", side_effect=lambda: clock[0]
        ), mock.patch.object(
            fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        ), mock.patch.object(fetch_phase, "_record_fetch_attempts"), mock.patch.object(
            fetch_phase, "_save_state"
        ), mock.patch.object(fetch_completion, "_bind_stored_fetch_auto_payload"), mock.patch.object(
            fetch_phase, "_fetch_worker_count", return_value=1
        ):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}, {"ref_id": "r2"}], refs,
            )

        self.assertEqual(calls, [
            ("full", "r1"), ("full", "r2"),
            ("replay", "r1", "https://cooldown.test/a.pdf", 9),
        ])
        self.assertEqual([row["status"] for row in results], ["stored", "stored"])

    def test_preflight_then_two_429s_allows_third_physical_attempt(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        repo.get_frozen_fetch_candidate_record.return_value = {
            "ref_id": "r1", "stage": "published", "candidate": {
                "method": "cooled", "url": "https://cooldown.test/a.pdf", "kind": "pdf",
            },
        }
        clock = [100.0]
        replay_calls = []

        def initial(*_args, **_kwargs):
            return {
                "status": "rate_limit_deferred", "method": "cooled",
                "deferred_host": "cooldown.test", "deferred_until": 105.0,
                "fetch_trace": {"execution": {"attempts": [{
                    "request": "none", "outcome": "rate_limit_deferred",
                    "reason_code": "host_cooldown", "frozen_candidate_id": 9,
                }]}},
            }

        def retried(*_args, **_kwargs):
            replay_calls.append(1)
            if len(replay_calls) == 3:
                return {
                    "status": "stored", "method": "cooled",
                    "stored_as": "parsed/r1.txt",
                    "fetch_trace": {"execution": {"attempts": [{
                        "status": 200, "request": "sent", "frozen_candidate_id": 9,
                    }]}},
                }
            return {
                "status": "rate_limit_deferred", "method": "cooled",
                "deferred_host": "cooldown.test", "deferred_until": clock[0] + 5.0,
                "fetch_trace": {"execution": {"attempts": [
                    {"status": 429, "request": "sent", "frozen_candidate_id": 9},
                    {"request": "none", "outcome": "rate_limit_deferred",
                     "reason_code": "host_cooldown", "frozen_candidate_id": 9},
                ]}},
            }

        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/r1"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", side_effect=initial), \
             mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate", side_effect=retried), \
             mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts"), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_completion, "_bind_stored_fetch_auto_payload"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}], {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(len(replay_calls), 3)
        self.assertEqual(results[0]["status"], "stored")

    def test_new_child_gets_two_retries_after_its_initial_429(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        repo.get_frozen_fetch_candidate_record.side_effect = lambda candidate_id: {
            "ref_id": "r1", "stage": "published", "candidate": {
                "method": f"candidate-{candidate_id}",
                "url": f"https://cooldown.test/{candidate_id}.pdf", "kind": "pdf",
            },
        }
        clock = [100.0]
        replay_calls = []
        initial = {
            "status": "rate_limit_deferred", "method": "parent",
            "deferred_host": "cooldown.test", "deferred_until": 105.0,
            "fetch_trace": {"execution": {"attempts": [{
                "request": "none", "outcome": "rate_limit_deferred",
                "reason_code": "host_cooldown", "frozen_candidate_id": 9,
            }]}},
        }

        def replay(_ref, _run, _resolved, _candidate, candidate_id, **_kwargs):
            replay_calls.append(candidate_id)
            deferred_id = 10
            return {
                "status": "rate_limit_deferred", "method": "child",
                "deferred_host": "cooldown.test", "deferred_until": clock[0] + 5.0,
                "fetch_trace": {"execution": {"attempts": [{
                    "status": 429, "request": "sent",
                    "outcome": "rate_limit_deferred", "reason_code": "rate_limit_response",
                    "frozen_candidate_id": deferred_id,
                }]}},
            }

        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/r1"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=initial), \
             mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate", side_effect=replay), \
             mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts"), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_completion, "_bind_stored_fetch_auto_payload"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}],
                {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(replay_calls, [9, 10, 10])
        self.assertEqual(results[0]["status"], "download_error")
        self.assertTrue(results[0]["rate_limit_exhausted"])

    def test_stored_new_child_invalidates_new_deferred_sibling(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        repo.get_frozen_fetch_candidate_record.return_value = {
            "ref_id": "r1", "stage": "published", "candidate": {
                "method": "parent", "url": "https://cooldown.test/landing", "kind": "document",
            },
        }
        initial = {
            "status": "rate_limit_deferred", "method": "parent",
            "deferred_host": "cooldown.test", "deferred_until": 105.0,
            "fetch_trace": {"execution": {"attempts": [{
                "request": "none", "outcome": "rate_limit_deferred",
                "reason_code": "host_cooldown", "frozen_candidate_id": 9,
            }]}},
        }
        stored = {
            "status": "stored", "method": "child-11", "stored_as": "parsed/r1.txt",
            "fetch_trace": {"execution": {"attempts": [
                {
                    "status": 429, "request": "sent", "outcome": "rate_limit_deferred",
                    "reason_code": "rate_limit_response", "frozen_candidate_id": 10,
                },
                {"status": 200, "request": "sent", "outcome": "stored", "frozen_candidate_id": 11},
            ]}},
        }
        clock = [100.0]
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/r1"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=initial), \
             mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate", return_value=stored), \
             mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts", return_value={9: 90, 10: 100, 11: 110}), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_completion, "_bind_stored_fetch_auto_payload"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}],
                {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(results[0]["status"], "stored")
        self.assertIn(
            mock.call(
                10, "retry_invalidated", reason_code="sibling_fulltext_stored",
                reason_detail="full text stored by another deferred candidate",
            ),
            repo.record_frozen_fetch_candidate_event.mock_calls,
        )

    def test_exhausted_candidate_does_not_cancel_other_deferred_candidate(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        repo.get_frozen_fetch_candidate_record.side_effect = lambda candidate_id: {
            "ref_id": "r1", "stage": "published", "candidate": {
                "method": f"candidate-{candidate_id}",
                "url": f"https://cooldown.test/{candidate_id}.pdf", "kind": "pdf",
            },
        }
        clock = [100.0]
        calls = {9: 0, 10: 0}
        initial = {
            "status": "rate_limit_deferred", "method": "cooled",
            "deferred_host": "cooldown.test", "deferred_until": 105.0,
            "fetch_trace": {"execution": {"attempts": [
                {"request": "none", "outcome": "rate_limit_deferred",
                 "reason_code": "host_cooldown", "frozen_candidate_id": 9},
                {"request": "none", "outcome": "rate_limit_deferred",
                 "reason_code": "host_cooldown", "frozen_candidate_id": 10},
            ]}},
        }

        def replay(_ref, _run, _resolved, _candidate, candidate_id, **_kwargs):
            calls[candidate_id] += 1
            if candidate_id == 10 and calls[candidate_id] == 3:
                return {
                    "status": "stored", "method": "candidate-10", "stored_as": "parsed/r1.txt",
                    "fetch_trace": {"execution": {"attempts": [{
                        "status": 200, "frozen_candidate_id": candidate_id,
                    }]}},
                }
            attempts = [{
                "request": "none", "outcome": "rate_limit_deferred",
                "reason_code": "host_cooldown", "frozen_candidate_id": candidate_id,
            }]
            if candidate_id == 9:
                attempts.insert(0, {"status": 429, "frozen_candidate_id": candidate_id})
            return {
                "status": "rate_limit_deferred", "method": f"candidate-{candidate_id}",
                "deferred_host": "cooldown.test", "deferred_until": clock[0] + 5.0,
                "fetch_trace": {"execution": {"attempts": attempts}},
            }

        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/r1"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=initial), \
             mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate", side_effect=replay), \
             mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts"), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_completion, "_bind_stored_fetch_auto_payload"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}], {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(calls, {9: 3, 10: 3})
        self.assertEqual(results[0]["status"], "stored")

    def test_new_child_deadline_replaces_exhausted_sibling_deadline(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        repo.get_frozen_fetch_candidate_record.side_effect = lambda candidate_id: {
            "ref_id": "r1", "stage": "published", "candidate": {
                "method": f"candidate-{candidate_id}",
                "url": f"https://cooldown.test/{candidate_id}", "kind": "document",
            },
        }
        clock = [0.0]
        sleeps = []
        calls = {9: 0, 10: 0, 11: 0}
        initial = {
            "status": "rate_limit_deferred", "method": "initial",
            "deferred_host": "cooldown.test", "deferred_until": 5.0,
            "fetch_trace": {"execution": {"attempts": [
                {"request": "none", "outcome": "rate_limit_deferred",
                 "reason_code": "host_cooldown", "frozen_candidate_id": 9},
                {"status": 429, "request": "sent", "outcome": "rate_limit_deferred",
                 "reason_code": "rate_limit_response", "frozen_candidate_id": 11},
            ]}},
        }

        def replay(_ref, _run, _resolved, _candidate, candidate_id, **_kwargs):
            calls[candidate_id] += 1
            if candidate_id == 9 and calls[candidate_id] == 1:
                deferred_id, due, request, reason_code = 9, 10.0, "none", "host_cooldown"
                status = None
            elif candidate_id == 9:
                deferred_id, due, request, reason_code = 10, 1000.0, "sent", "rate_limit_response"
                status = 429
            elif candidate_id == 11 and calls[candidate_id] == 1:
                deferred_id, due, request, reason_code = 11, 10.0, "sent", "rate_limit_response"
                status = 429
            elif candidate_id == 11:
                deferred_id, due, request, reason_code = 11, 500.0, "sent", "rate_limit_response"
                status = 429
            else:
                deferred_id, due, request, reason_code = 10, 1000.0, "none", "host_cooldown"
                status = None
            attempt = {
                "request": request, "outcome": "rate_limit_deferred",
                "reason_code": reason_code, "frozen_candidate_id": deferred_id,
            }
            if status is not None:
                attempt["status"] = status
            return {
                "status": "rate_limit_deferred", "method": f"candidate-{deferred_id}",
                "deferred_host": "cooldown.test", "deferred_until": due,
                "fetch_trace": {"execution": {"attempts": [attempt]}},
            }

        def sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds

        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/r1"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=initial), \
             mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate", side_effect=replay), \
             mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), \
             mock.patch.object(fetch_phase.time, "sleep", side_effect=sleep), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts", return_value={9: 90, 10: 100, 11: 110}), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_completion, "_bind_stored_fetch_auto_payload"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}],
                {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(sleeps, [5.0, 5.0])
        self.assertEqual(calls, {9: 2, 10: 0, 11: 2})
        self.assertEqual(results[0]["status"], "download_error")
        self.assertTrue(results[0]["rate_limit_exhausted"])
        self.assertIn("wait limit exhausted", results[0]["reason"])

    def test_rate_limit_wait_cap_does_not_sleep_past_ten_minutes(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        deferred = {
            "status": "rate_limit_deferred", "method": "cooled",
            "deferred_host": "cooldown.test", "deferred_until": 701.0,
            "fetch_trace": {"execution": {"attempts": [{
                "request": "none", "outcome": "rate_limit_deferred",
                "reason_code": "host_cooldown", "frozen_candidate_id": 9,
            }]}},
        }
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/r1"}}), \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=deferred), \
             mock.patch.object(fetch_phase.time, "monotonic", return_value=100.0), \
             mock.patch.object(fetch_phase.time, "sleep") as sleep, \
             mock.patch.object(fetch_phase, "_record_fetch_attempts"), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_completion, "_bind_stored_fetch_auto_payload"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}], {"r1": {"id": "r1", "ref_number": 1}},
            )

        sleep.assert_not_called()
        self.assertEqual(results[0]["status"], "download_error")
        self.assertIn("wait limit exhausted", results[0]["reason"])

    def test_interrupted_deferred_candidate_is_durably_resumable(self):
        """The initial no-request trace becomes retry_deferred before a crash."""
        from core.infra.db import RunRepository

        with tempfile.TemporaryDirectory(dir=os.getcwd()) as run:
            ref = {"id": "r1", "ref_number": 1, "raw_entry": "Example"}
            resolved = {"status": "resolved", "doi": "10/r1"}
            repo = RunRepository.create(
                run, run_id="deferred-resume", input_path="input.pdf", input_sha256="abc",
                accuracy="standard", style=None, model_id=None, http_profile="default",
                challenge_mode="off", fixture_fingerprint="fixture",
            )
            repo.replace_parse_payload(claims=[], references=[ref], citations=[])
            evidence = fetch_phase._fetch_evidence_payload(resolved)
            candidate_id = repo.freeze_fetch_candidate_stage(
                "r1", "published",
                fetch_phase._fetch._frozen_fetch_context(ref, resolved, evidence),
                [{
                    "queue_index": 0, "batch_index": 0, "method": "cooled",
                    "url": "https://cooldown.test/a.pdf", "kind": "pdf",
                }],
            )[0]
            assert repo.admit_frozen_fetch_candidate_batch([candidate_id])
            repo.close()

            initial = {
                "status": "rate_limit_deferred", "method": "cooled",
                "deferred_host": "cooldown.test", "deferred_until": 105.0,
                "fetch_trace": {"execution": {"attempts": [{
                    "queue_index": 0, "batch_index": 0, "method": "cooled",
                    "url": "https://cooldown.test/a.pdf", "kind": "pdf",
                    "request": "none", "outcome": "rate_limit_deferred",
                    "reason_code": "host_cooldown", "frozen_candidate_id": candidate_id,
                }]}},
            }
            with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": resolved}), \
                 mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=initial), \
                 mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1), \
                 mock.patch.object(fetch_phase, "_save_state"), \
                 mock.patch.object(fetch_phase.time, "monotonic", return_value=100.0), \
                 mock.patch.object(fetch_phase.time, "sleep", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    fetch_phase._auto_fetch_fulltexts(
                        {"run_dir": run}, [{"ref_id": "r1"}], {"r1": ref},
                    )

            repo = RunRepository.open(run)
            try:
                events = repo.list_frozen_fetch_candidate_lifecycle_summaries("r1")
            finally:
                repo.close()
            self.assertEqual(events[0]["lifecycle"], "retry_deferred")

            replay = {
                "status": "download_error", "method": "cooled",
                "fetch_trace": {"execution": {"attempts": [{
                    "queue_index": 0, "batch_index": 0, "method": "cooled",
                    "url": "https://cooldown.test/a.pdf", "kind": "pdf",
                    "status": 200, "final_url": "https://cooldown.test/a.pdf",
                    "content_type": "application/pdf", "outcome": "download_failed",
                    "reason": "download_failed",
                    "frozen_candidate_id": candidate_id,
                }]}},
            }
            with mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate", return_value=replay):
                resumed = fetch_replay._resume_one_frozen_fetch_candidate(
                    {"run_dir": run}, {"r1": ref}, {"r1": resolved},
                )
            self.assertEqual(resumed["status"], "completed")
            repo = RunRepository.open(run)
            try:
                events = repo.list_frozen_fetch_candidate_lifecycle_summaries("r1")
            finally:
                repo.close()
            self.assertEqual(events[0]["lifecycle"], "retry_completed")

    def test_rate_limit_cap_invalidates_durable_continuation(self):
        from core.infra.db import RunRepository

        with tempfile.TemporaryDirectory(dir=os.getcwd()) as run:
            ref = {"id": "r1", "ref_number": 1, "raw_entry": "Example"}
            resolved = {"status": "resolved", "doi": "10/r1"}
            repo = RunRepository.create(
                run, run_id="deferred-cap", input_path="input.pdf", input_sha256="abc",
                accuracy="standard", style=None, model_id=None, http_profile="default",
                challenge_mode="off", fixture_fingerprint="fixture",
            )
            repo.replace_parse_payload(claims=[], references=[ref], citations=[])
            candidate_id = repo.freeze_fetch_candidate_stage(
                "r1", "published",
                fetch_phase._fetch._frozen_fetch_context(
                    ref, resolved, fetch_phase._fetch_evidence_payload(resolved),
                ),
                [{
                    "queue_index": 0, "batch_index": 0, "method": "cooled",
                    "url": "https://cooldown.test/a.pdf", "kind": "pdf",
                }],
            )[0]
            assert repo.admit_frozen_fetch_candidate_batch([candidate_id])
            repo.close()
            deferred = {
                "status": "rate_limit_deferred", "method": "cooled",
                "deferred_host": "cooldown.test", "deferred_until": 700.0,
                "fetch_trace": {"execution": {"attempts": [{
                    "queue_index": 0, "batch_index": 0, "method": "cooled",
                    "url": "https://cooldown.test/a.pdf", "kind": "pdf",
                    "request": "none", "outcome": "rate_limit_deferred",
                    "reason_code": "host_cooldown", "frozen_candidate_id": candidate_id,
                }]}},
            }
            with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": resolved}), \
                 mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=deferred), \
                 mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1), \
                 mock.patch.object(fetch_phase, "_save_state"), \
                 mock.patch.object(fetch_phase.time, "monotonic", return_value=100.0):
                result = fetch_phase._auto_fetch_fulltexts(
                    {"run_dir": run}, [{"ref_id": "r1"}], {"r1": ref},
                )
            self.assertEqual(result[0]["status"], "download_error")
            repo = RunRepository.open(run)
            try:
                self.assertEqual(repo.list_eligible_frozen_fetch_candidates(), [])
                self.assertEqual(
                    repo.list_frozen_fetch_candidate_lifecycle_summaries("r1")[0]["lifecycle"],
                    "retry_invalidated",
                )
            finally:
                repo.close()
            with mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate") as replay:
                assert fetch_replay._resume_one_frozen_fetch_candidate(
                    {"run_dir": run}, {"r1": ref}, {"r1": resolved},
                ) is None
            replay.assert_not_called()

    def test_archive_circuit_invalidates_admitted_and_claimed_candidates_with_valid_provenance(self):
        """Circuit skips are terminal, including a replay already claimed for retry."""
        from core.infra.db import RunRepository

        for replay in (False, True):
            with self.subTest(replay=replay), tempfile.TemporaryDirectory(dir=os.getcwd()) as run:
                ref = {"id": "r1", "ref_number": 1, "raw_entry": "Example"}
                resolved = {"status": "resolved", "doi": "10/r1"}
                repo = RunRepository.create(
                    run, run_id=f"archive-circuit-{replay}", input_path="input.pdf",
                    input_sha256="abc", accuracy="standard", style=None,
                    model_id=None, http_profile="default", challenge_mode="off",
                    fixture_fingerprint="fixture",
                )
                repo.replace_parse_payload(claims=[], references=[ref], citations=[])
                candidate_id = repo.freeze_fetch_candidate_stage(
                    "r1", "published",
                    fetch_phase._fetch._frozen_fetch_context(
                        ref, resolved, fetch_phase._fetch_evidence_payload(resolved),
                    ),
                    [{
                        "queue_index": 0, "batch_index": 0, "method": "wayback",
                        "url": "https://archive.org/download/item/article.pdf", "kind": "pdf",
                    }],
                )[0]
                assert repo.admit_frozen_fetch_candidate_batch([candidate_id])
                repo.close()

                circuit_trace = {
                    "queue_index": 0, "batch_index": 0, "method": "wayback",
                    "url": "https://archive.org/download/item/article.pdf", "kind": "pdf",
                    "request": "none", "outcome": "skipped",
                    "reason_code": "archive_circuit_open", "frozen_candidate_id": candidate_id,
                }
                if replay:
                    initial = {
                        "status": "rate_limit_deferred", "method": "wayback",
                        "deferred_host": "archive.org", "deferred_until": 101.0,
                        "fetch_trace": {"execution": {"attempts": [{
                            **circuit_trace, "outcome": "rate_limit_deferred",
                            "reason_code": "host_cooldown",
                        }]}},
                    }
                    terminal = {
                        "status": "download_error", "method": "wayback",
                        "fetch_trace": {"execution": {"attempts": [circuit_trace]}},
                    }
                else:
                    initial = {
                        "status": "download_error", "method": "wayback",
                        "fetch_trace": {"execution": {"attempts": [circuit_trace]}},
                    }

                clock = [100.0]
                with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": resolved}), \
                     mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=initial), \
                     mock.patch.object(fetch_phase._fetch, "_fetch_frozen_candidate", return_value=terminal if replay else None) as frozen, \
                     mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1), \
                     mock.patch.object(fetch_phase, "_save_state"), \
                     mock.patch.object(fetch_phase.time, "monotonic", side_effect=lambda: clock[0]), \
                     mock.patch.object(fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
                    result = fetch_phase._auto_fetch_fulltexts(
                        {"run_dir": run}, [{"ref_id": "r1"}], {"r1": ref},
                    )

                self.assertEqual(result[0]["status"], "download_error")
                if replay:
                    frozen.assert_called_once()
                repo = RunRepository.open(run)
                try:
                    summary = repo.list_frozen_fetch_candidate_lifecycle_summaries("r1")[0]
                    self.assertEqual(summary["lifecycle"], "retry_invalidated")
                    events = repo._conn.execute(
                        "SELECT fetch_attempt_id FROM fetch_frozen_candidate_events "
                        "WHERE frozen_candidate_id=? AND event_type='retry_invalidated'",
                        (candidate_id,),
                    ).fetchall()
                finally:
                    repo.close()
                self.assertIsNotNone(events[0]["fetch_attempt_id"])

    def test_provider_row_defer_retries_and_persists_execution_observation(self):
        """A real provider cooldown reaches the scheduler without a diagnostic row."""
        import os
        import shutil
        import tempfile

        from core.fetch.transport.http import FetchAdmissionDeferred
        from core.infra.db import RunRepository
        from core.resolve.providers import _deferred_row

        run = tempfile.mkdtemp(dir=os.getcwd())
        os.makedirs(os.path.join(run, "sources"), exist_ok=True)
        repo = RunRepository.create(
            run, run_id="provider-row-defer", input_path="input.pdf", input_sha256="abc",
            accuracy="standard", style=None, model_id=None, http_profile="default",
            challenge_mode="off", fixture_fingerprint="fixture",
        )
        repo.replace_parse_payload(
            claims=[], references=[{"id": "r1", "ref_number": 1, "raw_entry": "Example"}],
            citations=[],
        )
        repo.close()

        def store_from_queue(*_args, **_kwargs):
            stored_ref = {"id": "r1", "ref_number": 1}
            stored = fetch_phase._sources.store_text(
                run, stored_ref, "fulltext", "user", "stored text",
                library_ref=stored_ref,
            )
            return {"status": "stored", "method": "ready", "stored_as": stored["stored_as"]}

        rows = iter([
            [_deferred_row("cooled", FetchAdmissionDeferred("cooldown.test", 0))],
            [{
                "provider": "ready", "items": [{
                    "method": "ready", "url": "https://ready.test/document.pdf", "kind": "pdf",
                }], "status": "success", "error": None,
            }],
        ])
        try:
            with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
                "r1": {"status": "resolved", "fulltext_exists": True},
            }), mock.patch.object(
                fetch_phase._fetch, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                fetch_phase._fetch, "_provider_candidate_rows", side_effect=lambda *_args: next(rows)
            ), mock.patch.object(
                fetch_phase._fetch._fetch_pipeline, "process_queue",
                side_effect=store_from_queue,
            ), mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1), mock.patch.object(
                fetch_phase, "_save_state"
            ):
                results = fetch_phase._auto_fetch_fulltexts(
                    {"run_dir": run}, [{"ref_id": "r1"}],
                    {"r1": {"id": "r1", "ref_number": 1}},
                )

            self.assertEqual(results[0]["status"], "stored")
            repo = RunRepository.open(run)
            try:
                attempts = repo.list_fetch_attempts("r1")
            finally:
                repo.close()
            deferred = [row for row in attempts if row["outcome"] == "rate_limit_deferred"]
            self.assertEqual(len(deferred), 1)
            self.assertEqual(deferred[0]["trace"]["request"], "none")
            self.assertNotEqual(deferred[0]["kind"], "provider_diagnostic")
            self.assertNotIn("provider_diagnostic", [row["kind"] for row in attempts])
        finally:
            shutil.rmtree(run, ignore_errors=True)

    def test_provider_retry_omits_completed_candidate_and_runs_new_candidate(self):
        """A provider cooldown retries discovery, not already-bound candidate I/O."""
        import os
        import shutil
        import tempfile

        from core.fetch import service
        from core.fetch.transport.http import FetchAdmissionDeferred
        from core.infra.db import RunRepository
        from core.resolve.providers import _deferred_row

        run = tempfile.mkdtemp(dir=os.getcwd())
        old_url = "https://old.test/article.pdf"
        new_url = "https://new.test/article.pdf"
        old_candidate = {"method": "old", "url": old_url, "kind": "landing"}
        new_candidate = {"method": "new", "url": new_url, "kind": "landing"}
        physical = []
        try:
            repo = RunRepository.create(
                run, run_id="provider-retry-completed-candidate",
                input_path="input.pdf", input_sha256="abc", accuracy="standard",
                style=None, model_id=None, http_profile="default",
                challenge_mode="off", fixture_fingerprint="fixture",
            )
            ref = {"id": "r1", "ref_number": 1, "raw_entry": "Example"}
            repo.replace_parse_payload(claims=[], references=[ref], citations=[])
            repo.close()

            provider_rows = iter([
                [_deferred_row("core", FetchAdmissionDeferred("core.test", 0))],
                [{"provider": "core", "items": [dict(old_candidate), dict(new_candidate)],
                  "status": "success", "error": None}],
            ])
            candidate_sets = iter([[dict(old_candidate)], [dict(old_candidate), dict(new_candidate)]])

            def fetch_url(url, **_kwargs):
                physical.append(url)
                if url == old_url:
                    if physical.count(old_url) > 1:
                        raise FetchAdmissionDeferred("old.test", 60)
                    return {"status": 500, "url": url, "content_type": "text/html", "body": b"error"}
                return {"status": 404, "url": url, "content_type": "text/html", "body": b"missing"}

            with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
                "r1": {"status": "unresolved", "fulltext_exists": "unknown"},
            }), mock.patch.object(
                service, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                service, "_provider_candidate_rows", side_effect=lambda *_args: next(provider_rows)
            ), mock.patch.object(
                service, "_candidate_specs", side_effect=lambda *_args, **_kwargs: next(candidate_sets)
            ), mock.patch.object(service, "_fetch_url", side_effect=fetch_url), mock.patch.object(
                service._wayback, "enabled", return_value=False
            ), mock.patch.object(
                service._perma, "enabled", return_value=False
            ), mock.patch.object(
                service, "_preprint_resolver_specs", return_value=[]
            ), mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1), mock.patch.object(
                fetch_phase, "_save_state"
            ):
                results = fetch_phase._auto_fetch_fulltexts(
                    {"run_dir": run}, [{"ref_id": "r1"}], {"r1": ref},
                )

            self.assertEqual(results[0]["status"], "not_found")
            self.assertEqual(physical, [old_url, new_url])
            repo = RunRepository.open(run)
            try:
                attempts = repo.list_fetch_attempts("r1")
                lifecycle = repo.list_frozen_fetch_candidate_lifecycle_summaries("r1")
                eligible = repo.list_eligible_frozen_fetch_candidates()
            finally:
                repo.close()
            self.assertEqual(
                [row["outcome"] for row in attempts if row["url"] == old_url],
                ["landing_no_store", "skipped", "reused_formal_fetch_candidate"],
            )
            self.assertEqual(
                [row["outcome"] for row in attempts if row["url"] == new_url],
                ["landing_no_store"],
            )
            self.assertFalse(any(row["lifecycle"] == "retry_claimed" for row in lifecycle))
            self.assertEqual(eligible, [])
        finally:
            shutil.rmtree(run, ignore_errors=True)

    def test_provider_admission_defer_does_not_start_fetch_deadline(self):
        """A provider cooldown before discovery must not consume Fetch budget."""
        from core.fetch.transport.http import FetchAdmissionDeferred

        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        clock = [100.0]
        observed_deadlines = []
        source = SimpleNamespace(
            source_text_id="source-r1", ref_id="r1", tier="fulltext", origin="test",
            stored_path="sources/parsed/r1.txt", sha256="a", char_count=1, recorded_at="now",
        )
        repo.list_source_texts.return_value = [source]

        def fake_fetch(_ref, _run, _resolved, **kwargs):
            observed_deadlines.append(kwargs.get("deadline"))
            if len(observed_deadlines) == 1:
                raise FetchAdmissionDeferred("cooldown.test", 5)
            if len(observed_deadlines) == 2:
                return {
                    "status": "rate_limit_deferred",
                    "method": "test",
                    "deferred_host": "cooldown.test",
                    "deferred_until": 106.0,
                    "fetch_deadline": 115.0,
                }
            return {"status": "stored", "method": "test", "stored_as": "parsed/r1.txt"}

        st = {"run_dir": "run"}
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
            "r1": {"doi": "10/r1"},
        }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
            fetch_phase._fetch, "fetch_fulltext", side_effect=fake_fetch
        ), mock.patch.object(
            fetch_phase.time, "monotonic", side_effect=lambda: clock[0]
        ), mock.patch.object(
            fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        ), mock.patch.object(fetch_phase, "_record_fetch_attempts"), mock.patch.object(
            fetch_phase, "_save_state"
        ), mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1), mock.patch.object(
            fetch_phase._fetch, "_fetch_budget_seconds", return_value=10.0
        ):
            results = fetch_phase._auto_fetch_fulltexts(
                st, [{"ref_id": "r1"}], {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(observed_deadlines, [None, None, 115.0])
        self.assertEqual(results[0]["status"], "stored")

    def test_typed_no_request_defer_pauses_active_fetch_budget(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        clock = [100.0]
        observed_deadlines = {}
        calls = []

        def fake_fetch(ref, _run, _resolved, **kwargs):
            ref_id = ref["id"]
            calls.append(ref_id)
            observed_deadlines.setdefault(ref_id, []).append(kwargs.get("deadline"))
            if ref_id == "r1" and calls.count("r1") == 1:
                return {
                    "status": "rate_limit_deferred",
                    "method": "provider",
                    "deferred_host": "cooldown.test",
                    "deferred_until": 105.0,
                    "fetch_deadline": 110.0,
                    "fetch_trace": {"execution": {"attempts": [{
                        "request": "none", "outcome": "rate_limit_deferred",
                        "reason_code": "host_cooldown",
                    }]}},
                }
            if ref_id == "r2":
                clock[0] += 20.0
                return {"status": "stored", "method": "ready", "stored_as": "parsed/r2.txt"}
            if kwargs["deadline"] <= clock[0]:
                return {"status": "deadline_exceeded", "method": "provider"}
            return {"status": "stored", "method": "provider", "stored_as": "parsed/r1.txt"}

        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
            "r1": {"doi": "10/r1"}, "r2": {"doi": "10/r2"},
        }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
            fetch_phase._fetch, "fetch_fulltext", side_effect=fake_fetch
        ), mock.patch.object(
            fetch_phase.time, "monotonic", side_effect=lambda: clock[0]
        ), mock.patch.object(
            fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        ), mock.patch.object(fetch_phase, "_record_fetch_attempts"), mock.patch.object(
            fetch_phase, "_save_state"
        ), mock.patch.object(
            fetch_completion, "_bind_stored_fetch_auto_payload"
        ), mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1), mock.patch.object(
            fetch_phase._fetch, "_fetch_budget_seconds", return_value=10.0
        ):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}, {"ref_id": "r2"}],
                {"r1": {"id": "r1", "ref_number": 1}, "r2": {"id": "r2", "ref_number": 2}},
            )

        self.assertEqual(observed_deadlines, {"r1": [None, 130.0], "r2": [None]})
        self.assertEqual([item["status"] for item in results], ["stored", "stored"])
        self.assertNotIn("deadline_exceeded", [item["status"] for item in results])
        for call in repo.append_integrity_unit_completion.call_args_list:
            self.assertNotIn("fetch_deadline", call.args[2])

    def test_automatic_frozen_replay_preserves_per_reference_deadline_for_child(self):
        import io
        import urllib.error
        from email.message import Message

        from core.fetch.transport import host_limiter
        from core.fetch.transport import http as fetch_http
        from core.fetch.transport.host_limiter import HostLimiter, HostRate
        from core.infra.db import RunRepository

        def run_case(label, budget_seconds):
            clock = [100.0]
            requests = []
            request_times = []
            host = f"landing-{label}.test"
            landing_url = f"https://{host}/record"
            child_url = f"https://{host}/fulltext.pdf"
            ref = {
                "id": "ref-active-budget",
                "ref_number": 1,
                "url": landing_url,
            }
            limiter = HostLimiter(
                default_rate=HostRate.per_second(0),
                time_fn=lambda: clock[0],
                sleep_fn=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
                wall_time_fn=lambda: clock[0],
                environ={},
            )
            original_limiter = host_limiter.get_shared_limiter()

            with tempfile.TemporaryDirectory(prefix="fetch-active-budget-") as run_dir:
                repo = RunRepository.create(
                    run_dir,
                    run_id=f"fetch-active-budget-{label}",
                    input_path="input.pdf",
                    input_sha256="abc",
                    accuracy="standard",
                    style=None,
                    model_id=None,
                    http_profile="default",
                    challenge_mode="off",
                    fixture_fingerprint="fixture",
                )
                repo.replace_parse_payload(claims=[], references=[ref], citations=[])
                repo.upsert_resolve_result("ref-active-budget", {
                    "ref_id": "ref-active-budget",
                    "status": "resolved",
                    "oa_status": "open",
                    "fulltext_exists": True,
                })
                repo.close()

                class FakeResponse:
                    def __init__(self, url, status, body):
                        self._url = url
                        self.status = status
                        self.headers = {"Content-Type": "text/html; charset=utf-8"}
                        self._body = body

                    def __enter__(self):
                        return self

                    def __exit__(self, *_args):
                        return None

                    def geturl(self):
                        return self._url

                    def read(self, _size=-1):
                        body, self._body = self._body, b""
                        return body

                def fake_http_transport(request, **_kwargs):
                    url = request.full_url
                    requests.append(url)
                    request_times.append((url, clock[0]))
                    if url == landing_url:
                        if requests.count(landing_url) == 1:
                            headers = Message()
                            headers["Retry-After"] = "5"
                            headers["Content-Type"] = "text/html; charset=utf-8"
                            raise urllib.error.HTTPError(
                                url,
                                429,
                                "Too Many Requests",
                                headers,
                                io.BytesIO(b"rate limited"),
                            )
                        # Simulate a response that consumes the remaining active
                        # budget and exposes a new PDF candidate to the real queue.
                        clock[0] += 2.0
                        return FakeResponse(
                            url,
                            200,
                            b"<html><body><p>Available document</p>"
                            b"<a href='/fulltext.pdf'>PDF</a></body></html>",
                        )
                    return FakeResponse(url, 404, b"missing")

                try:
                    host_limiter.set_shared_limiter(limiter)
                    with mock.patch.object(
                        fetch_phase.time, "monotonic", side_effect=lambda: clock[0]
                    ), mock.patch.object(
                        fetch_phase.time, "sleep",
                        side_effect=lambda seconds: clock.__setitem__(
                            0, clock[0] + seconds
                        ),
                    ), mock.patch.object(
                        fetch_phase._fetch, "_fetch_budget_seconds",
                        return_value=budget_seconds,
                    ), mock.patch.object(
                        fetch_http._http_headers_mod, "open_request",
                        side_effect=fake_http_transport,
                    ), mock.patch.object(
                        fetch_phase, "_fetch_worker_count", return_value=1
                    ):
                        results = fetch_phase._auto_fetch_fulltexts(
                            {"run_dir": run_dir},
                            [{"ref_id": "ref-active-budget"}],
                            {"ref-active-budget": ref},
                        )
                finally:
                    host_limiter.set_shared_limiter(original_limiter)

                repo = RunRepository.open(run_dir)
                try:
                    eligible_ids = repo.list_eligible_frozen_fetch_candidates()
                    eligible_records = [
                        repo.get_frozen_fetch_candidate_record(candidate_id)
                        for candidate_id in eligible_ids
                    ]
                    fetch_attempts = repo.list_fetch_attempts("ref-active-budget")
                    lifecycle = repo.list_frozen_fetch_candidate_lifecycle_summaries(
                        "ref-active-budget"
                    )
                finally:
                    repo.close()

            self.assertEqual(len(results), 1)
            return (
                requests,
                request_times,
                results[0],
                eligible_records,
                fetch_attempts,
                lifecycle,
                child_url,
            )

        with self.subTest(remaining_deadline="one second after physical 429 cooldown"):
            (
                requests,
                request_times,
                result,
                eligible_records,
                fetch_attempts,
                lifecycle,
                child_url,
            ) = run_case(
                "tight", 6.0
            )
            landing_url = "https://landing-tight.test/record"
            self.assertTrue(any(
                row.get("status_code") == 429
                and row.get("outcome") == "rate_limit_deferred"
                and (row.get("trace") or {}).get("frozen_candidate_id") is not None
                for row in fetch_attempts
            ))
            self.assertTrue(any(
                row.get("lifecycle") == "retry_completed" for row in lifecycle
            ))
            # The HTTP 429 returns at t=100 and the five-second cooldown counts
            # against the six-second per-reference deadline. Replay starts at
            # t=105 with one second left; its landing response consumes two.
            # The automatic child candidate remains persisted without a request.
            self.assertEqual(
                [
                    (url, at)
                    for url, at in request_times
                    if url.startswith("https://landing-tight.test/")
                ],
                [(landing_url, 100.0), (landing_url, 105.0)],
            )
            self.assertEqual(
                [url for url in requests if url.startswith("https://landing-tight.test/")],
                [landing_url, landing_url],
            )
            child_attempts = [
                attempt
                for attempt in result["fetch_trace"]["execution"]["attempts"]
                if attempt.get("url") == child_url
            ]
            self.assertEqual(len(child_attempts), 1)
            self.assertEqual(child_attempts[0].get("outcome"), "deadline_exceeded")
            self.assertEqual(child_attempts[0].get("request"), "none")
            self.assertEqual(
                [record["candidate"]["url"] for record in eligible_records],
                [child_url],
            )

        with self.subTest(remaining_deadline="ample"):
            requests, request_times, _result, _eligible_records, _fetch_attempts, _lifecycle, child_url = run_case(
                "ample", 10.0
            )
            landing_url = "https://landing-ample.test/record"
            self.assertEqual(
                [
                    (url, at)
                    for url, at in request_times
                    if url.startswith("https://landing-ample.test/")
                ],
                [(landing_url, 100.0), (landing_url, 105.0), (child_url, 107.0)],
            )
            self.assertEqual(
                [url for url in requests if url.startswith("https://landing-ample.test/")],
                [landing_url, landing_url, child_url],
            )

    def test_malformed_active_defer_trace_fails_closed(self):
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []

        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
            "r1": {"doi": "10/r1"},
        }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
            fetch_phase._fetch, "fetch_fulltext", return_value={
                "status": "rate_limit_deferred",
                "method": "provider",
                "deferred_host": "cooldown.test",
                "deferred_until": 105.0,
                "fetch_deadline": 110.0,
                "fetch_trace": "malformed",
            }
        ), mock.patch.object(
            fetch_phase.time, "monotonic", return_value=100.0
        ), mock.patch.object(fetch_phase, "_record_fetch_attempts"), mock.patch.object(
            fetch_phase, "_save_state"
        ), mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}],
                {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(results[0]["status"], "download_error")
        self.assertEqual(
            results[0]["reason"],
            "candidate admission defer has a malformed fetch trace",
        )
        self.assertNotIn("fetch_deadline", results[0])

    def test_repeated_provider_admission_defers_stop_at_admission_deadline(self):
        from core.fetch.transport.http import FetchAdmissionDeferred

        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        clock = [100.0]
        calls = []

        def fake_fetch(_ref, _run, _resolved, **kwargs):
            calls.append(kwargs.get("deadline"))
            raise FetchAdmissionDeferred("cooldown.test", 5)

        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
            "r1": {"doi": "10/r1"},
        }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
            fetch_phase._fetch, "fetch_fulltext", side_effect=fake_fetch
        ), mock.patch.object(
            fetch_phase._fetch, "_fetch_budget_seconds", return_value=10.0
        ), mock.patch.object(
            fetch_phase.time, "monotonic", side_effect=lambda: clock[0]
        ), mock.patch.object(
            fetch_phase.time, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        ), mock.patch.object(fetch_phase, "_record_fetch_attempts"), mock.patch.object(
            fetch_phase, "_save_state"
        ), mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            results = fetch_phase._auto_fetch_fulltexts(
                {"run_dir": "run"}, [{"ref_id": "r1"}],
                {"r1": {"id": "r1", "ref_number": 1}},
            )

        self.assertEqual(calls, [None, None])
        self.assertEqual(results[0]["status"], "download_error")
        self.assertIn("provider admission deadline expired", results[0]["reason"])

    def test_invalid_provider_admission_defer_is_terminal_without_sleep(self):
        for deferred_until in (None, "not-a-time", float("inf")):
            with self.subTest(deferred_until=deferred_until):
                repo = mock.Mock()
                repo.list_integrity_unit_completions.return_value = []
                deferred = {"status": "rate_limit_deferred", "method": "test"}
                if deferred_until is not None:
                    deferred["deferred_until"] = deferred_until
                with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={
                    "r1": {"doi": "10/r1"},
                }), mock.patch.object(fetch_phase, "_repo_open", return_value=repo), mock.patch.object(fetch_completion, "_repo_open", return_value=repo), mock.patch.object(
                    fetch_phase._fetch, "fetch_fulltext", return_value=deferred
                ), mock.patch.object(
                    fetch_phase._fetch, "_fetch_budget_seconds", return_value=10.0
                ), mock.patch.object(fetch_phase.time, "sleep") as sleep, mock.patch.object(
                    fetch_phase, "_record_fetch_attempts"
                ), mock.patch.object(fetch_phase, "_save_state"), mock.patch.object(
                    fetch_phase, "_fetch_worker_count", return_value=1
                ):
                    results = fetch_phase._auto_fetch_fulltexts(
                        {"run_dir": "run"}, [{"ref_id": "r1"}],
                        {"r1": {"id": "r1", "ref_number": 1}},
                    )

                self.assertEqual(results[0]["status"], "download_error")
                self.assertIn("finite not-before", results[0]["reason"])
                sleep.assert_not_called()

    def test_phase_fetch_consumes_runtime_context_before_pre_auto_failure(self):
        context = mock.Mock()
        st = {"run_dir": "run", "accuracy": "standard", "_fetch_run_context": context}
        with mock.patch.object(fetch_phase, "_load_parse_payload", side_effect=RuntimeError("boom")), \
             mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                fetch_phase.phase_fetch(st)
        self.assertNotIn("_fetch_run_context", st)

    def test_worker_repository_close_failure_propagates_without_completion(self):
        reader = mock.Mock()
        reader.list_integrity_unit_completions.return_value = []

        class FailingRepo:
            def freeze_fetch_candidate_stage(self, *args):
                return None

            def admit_frozen_fetch_candidate_batch(self, *args):
                return None

            def close(self):
                raise RuntimeError("close boom")

        stored = {
            "status": "stored",
            "method": "oa",
            "fetch_trace": [{"source": "example"}],
            "provenance": {"producer": "fetcher"},
        }
        with mock.patch.object(fetch_phase, "_load_resolve_map", return_value={"r1": {"doi": "10/x"}}), \
             mock.patch.object(fetch_phase, "_repo_open", side_effect=[FailingRepo()]), \
             mock.patch.object(fetch_completion, "_repo_open", return_value=reader), \
             mock.patch.object(fetch_phase._fetch, "fetch_fulltext", return_value=stored), \
             mock.patch.object(fetch_phase, "_record_fetch_attempts") as record, \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_phase, "_fetch_worker_count", return_value=1):
            with self.assertRaisesRegex(RuntimeError, "close boom"):
                fetch_phase._auto_fetch_fulltexts(
                    {"run_dir": "run"},
                    [{"ref_id": "r1"}],
                    {"r1": {"id": "r1", "ref_number": 1}},
                )

        record.assert_not_called()


class TestAutomaticFetchSummary(unittest.TestCase):
    def test_summary_uses_only_materialized_tiers_and_lists_only_fabrication_suspects(self):
        refs = {
            "r3": {"id": "r3", "ref_number": 3, "title": "Late suspect"},
            "r1": {"id": "r1", "ref_number": 1, "title": "Full text"},
            "r2": {"id": "r2", "ref_number": 2, "title": "Early suspect"},
            "r4": {"id": "r4", "ref_number": 4, "title": "Metadata abstract"},
            "r5": {"id": "r5", "ref_number": 5, "raw_entry": "Unresolved fallback"},
            "r6": {"id": "r6", "ref_number": 6, "title": "Missing resolve record"},
        }
        resolve_map = {
            "r2": {
                "reference_status_tag": "suspected_fabricated",
                "tag_reason": "DOI identifies a different work",
                "evidence_profile": {
                    "bibliographic_adjudication": {"outcome": "refuted"},
                },
            },
            "r3": {"reference_status_tag": "suspected_fabricated", "evidence_profile": {
                "bibliographic_adjudication": {"outcome": "refuted"},
            }},
            "r4": {"reference_status_tag": "high_risk_weak_metadata", "abstract": "metadata", "evidence_profile": {
                "bibliographic_adjudication": {"outcome": "not_corroborated"},
            }},
            "r5": {"reference_status_tag": "unresolved", "evidence_profile": {
                "bibliographic_adjudication": {"outcome": "checks_incomplete"},
            }},
        }
        manifest = {"entries": [
            {"ref_id": "r1", "tier": "fulltext"},
            {"ref_id": "r1", "tier": "abstract"},
            {"ref_id": "r2", "tier": "abstract"},
            {"ref_id": "outside-bibliography", "tier": "fulltext"},
        ]}

        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value=manifest), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        self.assertEqual(
            [call.args[0] for call in progress.call_args_list],
            [
                "automatic fetch summary: full text found 1/6; "
                "abstract-only among references without full text 1/5; "
                "neither full text nor abstract 4/6",
                "bibliographic adjudication: identified 0/6; "
                "identified with errors 0/6; refuted 2/6; "
                "not corroborated 1/6; checks incomplete 1/6; "
                "not adjudicated 2/6",
                "bibliographic review labels: completed independent searches 0 (none)",
                "bibliographic review labels: completed coordinate lookups 0 (none)",
                "bibliographic review labels: incomplete bibliographic sources 0 (none)",
                "bibliographic review labels: returned author-list discrepancies 0 (none)",
                "bibliographic review labels: cited pages inside another registered work 0 (none)",
                "elevated bibliographic suspicion: 0 (none)",
                "suspected fabricated references: 2",
                "suspected fabricated reference [2] Early suspect — "
                "DOI identifies a different work",
                "suspected fabricated reference [3] Late suspect — "
                "deterministic bibliographic evidence refuted the declared reference",
            ],
        )

    def test_summary_explicitly_reports_no_fabrication_suspects(self):
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Source"}}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, {"r1": {}})

        self.assertEqual(progress.call_args_list[-1].args[0], "suspected fabricated references: 0 (none)")

    def test_summary_reports_review_labels_separately_from_fabrication(self):
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Review source", "cited_coordinates": [
            {"kind": "container", "normalized_value": "Journal"},
            {"kind": "volume", "normalized_value": "1"},
        ]}}
        resolve_map = {"r1": {
            "status": "unverified",
            "attempts": [
                {"identity_search": {"resolver": "crossref", "completion": "complete", "outcome": "no_compatible_identity"}},
                {"identity_search": {"resolver": "openalex", "completion": "complete", "outcome": "candidate_incompatible"}},
            ],
            "evidence_profile": {
                "bibliographic_adjudication": {"outcome": "checks_incomplete", "identity_status": "not_identified", "check_status": "incomplete", "correction_status": "not_found"},
                "resolver_coverage": {"authority": {"record_id": "nlm:1", "snapshot_sha256": "a" * 64, "canonical_title": "Journal"}, "article_lookups": [{"resolver": "pubmed", "query_contract": "coordinates", "scope": "canonical journal/year/volume/first locator", "completion": "complete", "match_status": "no_compatible_article", "http_status": 200, "source_url": "https://example.invalid", "response_sha256": "b" * 64, "reason": "complete lookup"}]},
            },
        }}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        self.assertIn("bibliographic review labels: completed independent searches 1", lines)
        self.assertIn("bibliographic review labels: completed coordinate lookups 1", lines)
        self.assertIn("bibliographic review labels: incomplete bibliographic sources 1", lines)
        self.assertTrue(any("informational only, not proof" in line for line in lines))
        self.assertIn("elevated bibliographic suspicion: 0 (none)", lines)
        self.assertEqual(lines[-1], "suspected fabricated references: 0 (none)")

    def test_retired_coverage_suspicion_never_names_a_suspect(self):
        """A stored coverage ``high`` level is no longer read (A3 decision 4)."""
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Claimed source"}}
        resolve_map = {"r1": {"evidence_profile": {"resolver_coverage": {
            "suspicion_level": "high",
            "conclusion": "fresh_covered_same_resolver_complete_article_miss",
        }}}}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        self.assertIn("suspected fabricated references: 0 (none)", lines)
        self.assertIn("elevated bibliographic suspicion: 0 (none)", lines)

    def test_year_inventory_absence_is_an_elevated_review_flag(self):
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Claimed source"}}
        resolve_map = {"r1": {
            "reference_status_tag": "unverified",
            "evidence_profile": {"bibliographic_suspicion": {
                "suspicion_level": "elevated",
                "conclusion": "complete_year_inventory_absence_with_completed_identity_misses",
                "providers": ["crossref", "openalex"],
            }},
        }}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        self.assertIn("elevated bibliographic suspicion: 1", lines)
        explanation = next(
            line for line in lines
            if line.startswith("elevated bibliographic suspicion [1] Claimed source")
        )
        self.assertIn("complete Crossref year inventory", explanation)
        self.assertIn("(Crossref and OpenAlex)", explanation)
        self.assertNotIn("completed independent bibliographic searches", explanation)
        self.assertIn("suspected fabricated references: 0 (none)", lines)

    def test_cited_pages_inside_other_work_is_a_review_label_only(self):
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Claimed source"}}
        resolve_map = {"r1": {
            "status": "unverified",
            "reference_status_tag": "unverified",
            "attempts": [{
                "status": "unverified", "via": "crossref_coordinate_occupancy",
                "reason": "inside", "coordinate_finding": "cited_pages_inside_other_work",
            }],
            "evidence_profile": {},
        }}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        self.assertIn(
            "bibliographic review labels: cited pages inside another registered work 1", lines,
        )
        self.assertTrue(any(
            line.startswith("bibliographic review [1] Claimed source — the cited pages fall inside")
            and "the tag is unchanged" in line
            for line in lines
        ))
        self.assertIn("suspected fabricated references: 0 (none)", lines)

    def test_refuted_suspect_names_the_conflicting_work_from_persisted_evidence(self):
        refs = {"r1": {"id": "r1", "ref_number": 3, "title": "Claimed source"}}
        resolve_map = {"r1": {
            "reference_status_tag": "suspected_fabricated",
            "tag_reason": "generic refutation",
            "evidence_profile": {"bibliographic_adjudication": {
                "outcome": "refuted",
                "refutations": [{
                    "kind": "coordinate_occupied_by_other_work",
                    "field": "coordinates",
                    "cited_value": "Crit Care, 23, 261",
                    "observed_value": "A different article",
                    "source": "pubmed_coordinate_occupancy",
                    "basis": "positive coordinate occupancy",
                }],
            }},
        }}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        suspect_line = next(
            call.args[0] for call in progress.call_args_list
            if call.args[0].startswith("suspected fabricated reference [3]")
        )
        self.assertIn(
            'PubMed positively matched the cited coordinates "Crit Care, 23, 261" '
            'to a different work: "A different article"',
            suspect_line,
        )
        self.assertNotIn("generic refutation", suspect_line)

    def test_retired_elevated_conclusion_raises_no_flag(self):
        # Decision 4: only a genuinely complete search may raise the flag; a
        # coverage-era conclusion persisted elsewhere projects nothing.
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Claimed source"}}
        resolve_map = {"r1": {"evidence_profile": {"bibliographic_suspicion": {
            "suspicion_level": "elevated",
            "conclusion": "recognized_journal_with_fresh_coverage_and_completed_bibliographic_misses",
            "providers": ["crossref", "openalex"],
        }}}}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        self.assertIn("elevated bibliographic suspicion: 0 (none)", lines)
        self.assertIn("suspected fabricated references: 0 (none)", lines)

    def test_issue_absence_conclusion_without_its_refutation_raises_no_flag(self):
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Claimed source"}}
        resolve_map = {"r1": {"evidence_profile": {
            "bibliographic_adjudication": {"outcome": "checks_incomplete", "refutations": []},
            "bibliographic_suspicion": {
                "suspicion_level": "elevated",
                "conclusion": "complete_issue_absence_with_incomplete_identity_checks",
                "providers": ["crossref", "openalex"],
            },
        }}}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        self.assertIn("elevated bibliographic suspicion: 0 (none)", lines)

    def test_elevated_issue_absence_explains_incomplete_identity_checks(self):
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Claimed source"}}
        resolve_map = {"r1": {"evidence_profile": {
            "bibliographic_adjudication": {
                "outcome": "checks_incomplete",
                "refutations": [{
                    "kind": "absent_from_complete_issue",
                    "source": "springer_complete_issue",
                    "cited_value": "Journal of Tests, volume 23, issue 4, page 261",
                }],
            },
            "bibliographic_suspicion": {
                "suspicion_level": "elevated",
                "conclusion": "complete_issue_absence_with_incomplete_identity_checks",
                "providers": ["crossref", "openalex"],
            },
        }}}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        explanation = next(
            line for line in lines
            if line.startswith("elevated bibliographic suspicion [1]")
        )
        self.assertIn("Springer official issue archive", explanation)
        self.assertIn('"Journal of Tests, volume 23, issue 4, page 261"', explanation)
        self.assertIn("identity checks remain incomplete", explanation)
        self.assertIn("suspected fabricated references: 0 (none)", lines)

    def test_tagged_suspect_is_not_repeated_as_elevated(self):
        refs = {"r1": {"id": "r1", "ref_number": 1, "title": "Claimed source"}}
        resolve_map = {"r1": {
            "reference_status_tag": "suspected_fabricated",
            "tag_reason": "an attested complete issue does not contain the cited source",
            "evidence_profile": {
                "bibliographic_suspicion": {
                    "suspicion_level": "elevated",
                    "conclusion": "complete_year_inventory_absence_with_completed_identity_misses",
                    "providers": ["crossref", "openalex"],
                },
            },
        }}
        with mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            fetch_phase._print_automatic_fetch_summary("run", refs, resolve_map)

        lines = [call.args[0] for call in progress.call_args_list]
        self.assertFalse(any(line.startswith("high fabrication suspicion:") for line in lines))
        self.assertIn("elevated bibliographic suspicion: 0 (none)", lines)
        self.assertIn("suspected fabricated references: 1", lines)
        self.assertEqual(
            sum("Claimed source" in line for line in lines),
            1,
        )


class TestTableOnlyFetch(unittest.TestCase):
    def setUp(self):
        # These Fetch passes run without a Resolve pass in the process and
        # without a run database: the resumed-Fetch Resolve retry is out of scope.
        patcher = mock.patch.object(fetch_phase, "_retry_transient_resolve_failures")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pending_task_uses_latest_append_only_auto_completion(self):
        task = {"kind": "fetch", "ref_id": "r1", "answer": None}
        repo = mock.Mock()
        source = SimpleNamespace(
            source_text_id="source-r1", ref_id="r1", tier="fulltext", origin="user",
            stored_path="sources/parsed/r1.txt", sha256="a", char_count=1,
            recorded_at="now",
        )
        repo.list_source_texts.return_value = [source]
        repo.list_frozen_fetch_candidate_lifecycle_summaries.return_value = []
        repo.list_fetch_attempts.return_value = []
        repo.list_integrity_unit_completions.return_value = [
            {"unit_id": "r1", "payload": {"ref_id": "r1", "status": "download_error"}},
            {"unit_id": "r1#2", "payload": {
                "ref_id": "r1", "status": "stored", "stored_as": "parsed/r1.txt",
                "_fetch_auto_source": fetch_completion._fetch_auto_source_binding(source),
            }},
        ]
        with mock.patch.object(fetch_replay, "_pending_tasks", return_value=[("fetch:r1", task)]), \
             mock.patch.object(fetch_replay, "_repo_open", return_value=repo):
            self.assertEqual(fetch_replay._fetch_resume_pending_tasks("run"), [])

        repo.list_integrity_unit_completions.return_value[-1]["payload"]["_fetch_auto_source"]["sha256"] = "stale"
        with mock.patch.object(fetch_replay, "_pending_tasks", return_value=[("fetch:r1", task)]), \
             mock.patch.object(fetch_replay, "_repo_open", return_value=repo):
            self.assertEqual(fetch_replay._fetch_resume_pending_tasks("run"), [("fetch:r1", task)])

    def test_untouched_fetch_task_is_waived_only_for_stored_auto_completion(self):
        task = {"kind": "fetch", "ref_id": "r1", "answer": None}
        for status, expected in (("download_error", [("fetch:r1", task)]), ("stored", [])):
            with self.subTest(status=status):
                repo = mock.Mock()
                source = SimpleNamespace(
                    source_text_id="source-r1", ref_id="r1", tier="fulltext", origin="user",
                    stored_path="sources/parsed/r1.txt", sha256="a", char_count=1,
                    recorded_at="now",
                )
                repo.list_source_texts.return_value = [source]
                repo.list_frozen_fetch_candidate_lifecycle_summaries.return_value = []
                repo.list_fetch_attempts.return_value = []
                repo.list_integrity_unit_completions.return_value = [{
                    "unit_id": "r1", "payload": {
                        "ref_id": "r1", "status": status,
                        **({
                            "stored_as": "parsed/r1.txt",
                            "_fetch_auto_source": fetch_completion._fetch_auto_source_binding(source),
                        } if status == "stored" else {}),
                    },
                }]
                with mock.patch.object(fetch_replay, "_pending_tasks", return_value=[("fetch:r1", task)]), \
                     mock.patch.object(fetch_replay, "_repo_open", return_value=repo):
                    self.assertEqual(fetch_replay._fetch_resume_pending_tasks("run"), expected)
                repo.close.assert_called_once_with()

    def test_resume_keeps_unanswered_browser_tasks_pending(self):
        tasks = [
            ("challenge-pending", {"kind": "browser_challenge", "answer": None}),
            ("challenge-done", {"kind": "browser_challenge",
                                 "references": [{"ref_id": "r1"}],
                                 "answer": {"items": [{"ref_id": "r1", "found": False}]}}),
            ("fetch-pending", {"kind": "fetch", "answer": {}}),
        ]
        repo = mock.Mock()
        repo.list_integrity_unit_completions.return_value = []
        with mock.patch.object(fetch_replay, "_pending_tasks", return_value=tasks), \
             mock.patch.object(fetch_replay, "_repo_open", return_value=repo):
            pending = fetch_replay._fetch_resume_pending_tasks("run")
        self.assertEqual([handle for handle, _task in pending],
                         ["challenge-pending", "fetch-pending"])
        repo.close.assert_called_once_with()

    def test_browser_challenge_requires_one_ordered_item_per_declared_reference(self):
        task = {
            "kind": "browser_challenge",
            "references": [{"ref_id": "r1"}, {"ref_id": "r2"}],
        }
        invalid_answers = {
            "missing": {"items": [{"ref_id": "r1", "found": False}]},
            "duplicate": {"items": [
                {"ref_id": "r1", "found": False}, {"ref_id": "r1", "found": False},
            ]},
            "foreign": {"items": [
                {"ref_id": "r1", "found": False}, {"ref_id": "foreign", "found": False},
            ]},
            "no-ref": {"items": [
                {"ref_id": "r1", "found": False}, {"found": False},
            ]},
            "out-of-order": {"items": [
                {"ref_id": "r2", "found": False}, {"ref_id": "r1", "found": False},
            ]},
        }
        for name, answer in invalid_answers.items():
            with self.subTest(name=name):
                self.assertFalse(fetch_replay._fetch_task_answer_is_terminal({**task, "answer": answer}))

    def test_browser_challenge_rejects_malformed_content_before_any_ingest(self):
        task = {
            "kind": "browser_challenge",
            "references": [{"ref_id": "r1"}, {"ref_id": "r2"}],
            "answer": {"items": [
                {"ref_id": "r1", "found": True, "text": "first source"},
                {"ref_id": "r2", "found": False, "text": "must not be here"},
            ]},
        }
        with mock.patch.object(fetch_answers, "_answered_tasks", return_value=[("challenge", task)]), \
             mock.patch.object(fetch_answers, "_admit_controlled_fetch_answer") as ingest, \
             mock.patch.object(fetch_answers, "_reopen_task_with_error") as reopen:
            with self.assertRaisesRegex(ValueError, "does not cover"):
                fetch_answers._ingest_fetch_answers({"run_dir": "run"})
        ingest.assert_not_called()
        reopen.assert_called_once()

    def test_fetch_answer_preserves_authenticated_producer_on_source_registration(self):
        task = {
            "kind": "fetch",
            "ref_id": "r1",
            "answer": {"found": True, "text": "source text"},
        }
        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=[("fetch:r1", task)]
        ), mock.patch.object(
            fetch_answers,
            "_controlled_answer_source_provenance",
            return_value=("agent:codex", "controlled_task_answer:answer-1"),
        ), mock.patch.object(
            fetch_answers, "_admit_controlled_fetch_answer",
            return_value={"status": "stored"},
        ) as admit, mock.patch.object(fetch_answers, "_update_task"):
            fetch_answers._ingest_fetch_answers({"run_dir": "run"})
        assert admit.call_args.kwargs["supplied_by"] == "agent:codex"
        assert (
            admit.call_args.kwargs["supplied_via"]
            == "controlled_task_answer:answer-1"
        )

    def test_fetch_ingest_leaves_identity_answer_for_identity_application(self):
        identity_task = {
            "kind": "source_identity_attestation",
            "ref_id": "r1",
            "answer": {
                "action": "keep_unverified",
                "target_sha256": "a" * 64,
                "reason": "Identity remains unverified.",
            },
        }
        fetch_task = {
            "kind": "fetch",
            "ref_id": "r2",
            "answer": {"found": False},
        }
        with mock.patch.object(
            fetch_answers,
            "_answered_tasks",
            return_value=[
                ("verify-identity:r1", identity_task),
                ("fetch:r2", fetch_task),
            ],
        ), mock.patch.object(
            fetch_answers, "_controlled_answer_source_provenance",
            return_value=("agent:codex", "controlled_task_answer:answer-1"),
        ) as provenance, mock.patch.object(
            fetch_answers, "_admit_controlled_fetch_answer",
        ) as admit, mock.patch.object(fetch_answers, "_update_task") as update:
            fetch_answers._ingest_fetch_answers({"run_dir": "run"})

        provenance.assert_called_once_with("run", "fetch:r2")
        admit.assert_not_called()
        update.assert_called_once()
        assert update.call_args.args[2] == "fetch:r2"
        assert update.call_args.kwargs == {"status": "applied"}

    def test_guided_fetch_answer_registers_user_provenance(self):
        task = {
            "kind": "fetch",
            "ref_id": "r1",
            "answer": {
                "found": True, "text": "source text", "guided_fetch": True,
                "identity_attested": True,
            },
        }
        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=[("fetch:r1", task)]
        ), mock.patch.object(
            fetch_answers,
            "_controlled_answer_source_provenance",
            return_value=("operator:test", "controlled_task_answer:answer-1"),
        ), mock.patch.object(
            fetch_answers, "_admit_controlled_fetch_answer",
            return_value={"status": "stored"},
        ) as admit, mock.patch.object(fetch_answers, "_update_task"):
            fetch_answers._ingest_fetch_answers({"run_dir": "run"})
        assert admit.call_args.kwargs["supplied_by"] == "user"
        assert admit.call_args.kwargs["supplied_via"] == "controlled_task_answer:answer-1"

    def test_guided_fetch_answer_rejects_non_operator_provenance(self):
        task = {
            "kind": "fetch",
            "ref_id": "r1",
            "answer": {
                "found": True, "text": "source text", "guided_fetch": True,
                "identity_attested": True,
            },
        }
        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=[("fetch:r1", task)]
        ), mock.patch.object(
            fetch_answers,
            "_controlled_answer_source_provenance",
            return_value=("agent:codex", "controlled_task_answer:answer-1"),
        ), mock.patch.object(fetch_answers, "_reopen_task_with_error") as reopen:
            with self.assertRaisesRegex(ValueError, "authenticated operator"):
                fetch_answers._ingest_fetch_answers({"run_dir": "run"})
        reopen.assert_called_once()

    def test_browser_answer_file_and_inline_text_use_controlled_admission(self):
        task = {
            "kind": "browser_challenge",
            "references": [{"ref_id": "r1"}, {"ref_id": "r2"}],
            "answer": {"items": [
                {"ref_id": "r1", "found": True, "file_path": "/controlled/r1.pdf"},
                {"ref_id": "r2", "found": True, "text": "source text"},
            ]},
        }
        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=[("challenge", task)]
        ), mock.patch.object(
            fetch_answers, "_controlled_answer_source_provenance",
            return_value=("agent:codex", "controlled_task_answer:answer-1"),
        ), mock.patch.object(
            fetch_answers, "_admit_controlled_fetch_answer",
            return_value={"status": "stored"},
        ) as admit, mock.patch.object(fetch_answers, "_update_task"):
            fetch_answers._ingest_fetch_answers({"run_dir": "run"})
        self.assertEqual(admit.call_count, 2)
        self.assertEqual(
            [call.kwargs["origin"] for call in admit.call_args_list],
            ["browser_session", "browser_session"],
        )
        self.assertEqual(
            [call.kwargs["ref_id"] for call in admit.call_args_list], ["r1", "r2"],
        )

    def test_applied_fetch_answer_checkpoints_before_the_next_task(self):
        tasks = [
            ("fetch:r1", {
                "kind": "fetch", "ref_id": "r1",
                "answer": {"found": False},
            }),
            ("fetch:r2", {
                "kind": "fetch", "ref_id": "r2",
                "answer": {"found": False},
            }),
        ]
        applied = []
        checkpoints = []

        def update(_run, _slot, handle, _task, *, status):
            self.assertEqual(status, "applied")
            applied.append(handle)

        def checkpoint(group, handle):
            self.assertEqual(group, "fetch_answer")
            self.assertEqual(applied[-1], handle)
            checkpoints.append(handle)

        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=tasks
        ), mock.patch.object(
            fetch_answers,
            "_controlled_answer_source_provenance",
            return_value=("agent:codex", "controlled_task_answer:answer-1"),
        ), mock.patch.object(fetch_answers, "_update_task", side_effect=update):
            fetch_answers._ingest_fetch_answers({
                "run_dir": "run",
                "_integrity_unit_checkpoint": checkpoint,
            })

        self.assertEqual(applied, ["fetch:r1", "fetch:r2"])
        self.assertEqual(checkpoints, applied)

    def test_fetch_answer_progress_precedes_ingest_and_excludes_identity(self):
        tasks = [
            ("identity:r0", {
                "kind": "source_identity_attestation",
                "ref_id": "r0",
                "answer": {"action": "keep_unverified"},
            }),
            ("fetch:r1", {
                "kind": "fetch", "ref_id": "r1", "ref_number": 1,
                "answer": {"found": True, "file_path": "source.pdf"},
            }),
            ("fetch:r2", {
                "kind": "fetch", "ref_id": "r2", "ref_number": 2,
                "answer": {"found": False},
            }),
        ]
        progress = []
        events = []

        def admit(*_args, **_kwargs):
            self.assertEqual(
                progress[-1],
                "applying answered Fetch task 1/2 for [1] (source.pdf)",
            )
            events.append("admitted")
            return {"status": "stored"}

        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=tasks
        ), mock.patch.object(
            fetch_answers,
            "_controlled_answer_source_provenance",
            return_value=("agent:codex", "controlled_task_answer:answer-1"),
        ), mock.patch.object(
            fetch_answers, "_admit_controlled_fetch_answer", side_effect=admit
        ), mock.patch.object(
            fetch_answers, "_update_task"
        ), mock.patch.object(
            fetch_answers, "_progress", side_effect=progress.append
        ):
            fetch_answers._ingest_fetch_answers({"run_dir": "run"})

        self.assertEqual(
            progress,
            [
                "applying 2 answered Fetch task(s)",
                "applying answered Fetch task 1/2 for [1] (source.pdf)",
                "applied Fetch task 1/2 for [1] (source.pdf)",
                "applying answered Fetch task 2/2 for [2]",
                "applied Fetch task 2/2 for [2]: source recorded as not found",
            ],
        )
        self.assertEqual(events, ["admitted"])

    def test_fetch_answer_progress_reports_rejection_after_reopening(self):
        task = {
            "kind": "fetch", "ref_id": "r1", "ref_number": 1,
            "answer": {"found": True, "text": "source text", "guided_fetch": True},
        }
        events = []

        def reopen(*_args, **_kwargs):
            events.append("reopened")

        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=[("fetch:r1", task)]
        ), mock.patch.object(
            fetch_answers,
            "_controlled_answer_source_provenance",
            return_value=("operator:test", "controlled_task_answer:answer-1"),
        ), mock.patch.object(
            fetch_answers,
            "_admit_controlled_fetch_answer",
            return_value={"status": "rejected", "outcome": "identity_mismatch"},
        ), mock.patch.object(
            fetch_answers, "_reopen_task_with_error", side_effect=reopen
        ), mock.patch.object(
            fetch_answers, "_progress", side_effect=lambda message: events.append(message)
        ):
            fetch_answers._ingest_fetch_answers({"run_dir": "run"})

        self.assertIn("reopened", events)
        self.assertLess(
            events.index("reopened"),
            next(i for i, item in enumerate(events) if "rejected; task returned to pending" in item),
        )
        self.assertFalse(any(item.startswith("applied ") for item in events))

    def test_fetch_answer_progress_reports_failure_after_reopening(self):
        task = {
            "kind": "fetch", "ref_id": "r1", "ref_number": 1,
            "answer": {"found": True, "text": "source text"},
        }
        events = []

        def reopen(*_args, **_kwargs):
            events.append("reopened")

        with mock.patch.object(
            fetch_answers, "_answered_tasks", return_value=[("fetch:r1", task)]
        ), mock.patch.object(
            fetch_answers,
            "_controlled_answer_source_provenance",
            return_value=("agent:codex", "controlled_task_answer:answer-1"),
        ), mock.patch.object(
            fetch_answers,
            "_admit_controlled_fetch_answer",
            side_effect=ValueError("admission failed"),
        ), mock.patch.object(
            fetch_answers, "_reopen_task_with_error", side_effect=reopen
        ), mock.patch.object(
            fetch_answers, "_progress", side_effect=lambda message: events.append(message)
        ):
            with self.assertRaisesRegex(ValueError, "admission failed"):
                fetch_answers._ingest_fetch_answers({"run_dir": "run"})

        self.assertIn("reopened", events)
        self.assertLess(
            events.index("reopened"),
            next(i for i, item in enumerate(events) if "failed (ValueError); task returned to pending" in item),
        )
        self.assertFalse(any(item.startswith("applied ") for item in events))

    def test_browser_challenge_accepts_valid_mixed_group_only(self):
        task = {
            "kind": "browser_challenge",
            "references": [{"ref_id": "r1"}, {"ref_id": "r2"}],
            "answer": {"items": [
                {"ref_id": "r1", "found": True, "file_path": "/source/r1.txt",
                 "url": "https://publisher.test/r1"},
                {"ref_id": "r2", "found": False},
            ]},
        }
        self.assertTrue(fetch_replay._fetch_task_answer_is_terminal(task))

    def test_browser_challenge_accepts_guided_identity_attestation_for_found_item(self):
        task = {
            "kind": "browser_challenge",
            "references": [{"ref_id": "r1"}],
            "answer": {"items": [{
                "ref_id": "r1", "found": True, "file_path": "/source/r1.pdf",
                "guided_fetch": True, "identity_attested": True,
            }]},
        }
        self.assertTrue(fetch_replay._fetch_task_answer_is_terminal(task))

    def test_browser_challenge_rejects_unknown_fields_and_invalid_source_shapes(self):
        base = {
            "kind": "browser_challenge",
            "references": [{"ref_id": "r1"}],
        }
        invalid_answers = {
            "top-level": {"items": [{"ref_id": "r1", "found": False}], "extra": True},
            "unknown-item": {"items": [{"ref_id": "r1", "found": False, "extra": True}]},
            "both-sources": {"items": [{"ref_id": "r1", "found": True,
                                            "file_path": "/x", "text": "x"}]},
            "empty-source": {"items": [{"ref_id": "r1", "found": True, "text": " "}]},
            "nonboolean-found": {"items": [{"ref_id": "r1", "found": 1, "text": "x"}]},
            "empty-url": {"items": [{"ref_id": "r1", "found": False, "url": ""}]},
            "attestation-without-guided": {"items": [{"ref_id": "r1", "found": True,
                "file_path": "/x", "identity_attested": True}]},
            "attestation-not-found": {"items": [{"ref_id": "r1", "found": False,
                "guided_fetch": True, "identity_attested": True}]},
            "nonboolean-attestation": {"items": [{"ref_id": "r1", "found": True,
                "file_path": "/x", "guided_fetch": True, "identity_attested": 1}]},
        }
        for name, answer in invalid_answers.items():
            with self.subTest(name=name):
                self.assertFalse(fetch_replay._fetch_task_answer_is_terminal({**base, "answer": answer}))

    def test_browser_results_filter_materialized_refs_before_queue_fallback(self):
        """A stored browser result must disappear; abstract/identity failures remain queued."""
        groups = [{"domain": "publisher.test", "candidate_urls": ["https://publisher.test/a",
                  "https://publisher.test/b"], "references": [
                      {"ref_id": "r1", "candidate_urls": ["https://publisher.test/a"]},
                      {"ref_id": "r2", "candidate_urls": ["https://publisher.test/b"]}]}]
        with mock.patch.object(fetch_ocr, "_fulltext_ref_ids", return_value={"r1"}):
            pending = {"r1", "r2"} - fetch_ocr._fulltext_ref_ids("run")
        remaining = [ref for ref in groups[0]["references"] if ref["ref_id"] in pending]
        self.assertEqual([ref["ref_id"] for ref in remaining], ["r2"])
        self.assertEqual(remaining[0]["candidate_urls"], ["https://publisher.test/b"])

    def test_user_source_ingest_invokes_both_tiers_persists_audit_and_reports_rejection(self):
        audit = {
            "fulltext": [{"outcome": "needs_manual_confirmation", "file": "/secret/a.pdf",
                          "ref_number": 3, "reason": "ambiguous"}],
            "abstract": [{"outcome": "duplicate", "file": "/secret/b.txt", "ref_id": "r2"}],
        }
        dirs = {"fulltext": "/run/fulltexts", "abstract": "/run/abstracts"}
        repo = mock.Mock()
        with mock.patch.object(fetch_phase._user_sources, "ensure_user_source_dirs", return_value=dirs), \
             mock.patch.object(fetch_phase._user_sources, "identity_view", side_effect=lambda ref, payload: ref), \
             mock.patch.object(fetch_phase._provided_fulltext, "ingest_directory", return_value=audit["fulltext"]) as ingest_fulltext, \
             mock.patch.object(fetch_phase._user_sources, "ingest_directory", return_value=audit["abstract"]) as ingest_abstract, \
             mock.patch.object(fetch_phase, "_repo_open", return_value=repo), \
             mock.patch.object(fetch_phase, "_progress") as progress:
            result = fetch_phase._ingest_user_source_directories("run", {"r1": {"id": "r1"}}, {})
        self.assertEqual(result, audit)
        ingest_fulltext.assert_called_once_with(
            "run", {"r1": {"id": "r1"}}, {}, dirs["fulltext"]
        )
        ingest_abstract.assert_called_once_with(
            "run", {"r1": {"id": "r1"}}, dirs["abstract"], tier="abstract", resolve_by_id={}
        )
        repo.set_run_setting.assert_called_once_with("user_source_ingest", audit)
        text = " ".join(call.args[0] for call in progress.call_args_list)
        self.assertIn("needs_manual_confirmation", text)
        self.assertIn("a.pdf", text)
        self.assertNotIn("/secret/a.pdf", text)

    def test_user_source_ingest_fails_closed_when_audit_repository_is_missing(self):
        dirs = {"fulltext": "/run/fulltexts", "abstract": "/run/abstracts"}
        with mock.patch.object(
            fetch_phase._user_sources, "ensure_user_source_dirs", return_value=dirs
        ), mock.patch.object(
            fetch_phase._provided_fulltext, "ingest_directory", return_value=[]
        ), mock.patch.object(
            fetch_phase._user_sources, "ingest_directory", return_value=[]
        ), mock.patch.object(fetch_phase, "_repo_open", return_value=None):
            with self.assertRaisesRegex(
                RuntimeError, "ingest audit repository is unavailable"
            ):
                fetch_phase._ingest_user_source_directories("run", {}, {})

    def test_user_source_ingest_propagates_audit_write_failure_and_closes(self):
        dirs = {"fulltext": "/run/fulltexts", "abstract": "/run/abstracts"}
        repo = mock.Mock()
        repo.set_run_setting.side_effect = RuntimeError("audit write failed")
        with mock.patch.object(
            fetch_phase._user_sources, "ensure_user_source_dirs", return_value=dirs
        ), mock.patch.object(
            fetch_phase._provided_fulltext, "ingest_directory", return_value=[]
        ), mock.patch.object(
            fetch_phase._user_sources, "ingest_directory", return_value=[]
        ), mock.patch.object(fetch_phase, "_repo_open", return_value=repo):
            with self.assertRaisesRegex(RuntimeError, "audit write failed"):
                fetch_phase._ingest_user_source_directories("run", {}, {})
        repo.close.assert_called_once_with()

    def test_abstract_accuracy_ingests_before_early_return(self):
        with mock.patch.object(fetch_phase, "_load_parse_payload", return_value={"references": []}), \
             mock.patch.object(fetch_phase, "_resolve_map", return_value={}), \
             mock.patch.object(fetch_phase, "_ingest_user_source_directories") as ingest, \
             mock.patch.object(fetch_phase, "_materialize_resolve_abstracts") as materialize, \
             mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"), \
             mock.patch("core.fetch.diagnostics.gaps.build_gap_report", return_value={}), \
             mock.patch.object(fetch_phase, "_print_phase_credential_warnings"):
            self.assertEqual(
                fetch_phase.phase_fetch({"run_dir": "run", "accuracy": "abstract"}),
                "gaps",
            )
        ingest.assert_called_once_with("run", {}, {})
        materialize.assert_called_once_with("run")

    def test_no_fetch_ingests_before_early_return(self):
        with mock.patch.object(fetch_phase, "_load_parse_payload", return_value={"references": []}), \
             mock.patch.object(fetch_phase, "_resolve_map", return_value={}), \
             mock.patch.object(fetch_phase, "_ingest_user_source_directories") as ingest, \
             mock.patch.object(fetch_phase, "_materialize_resolve_abstracts") as materialize, \
             mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"), \
             mock.patch("core.fetch.diagnostics.gaps.build_gap_report", return_value={}), \
             mock.patch.object(fetch_phase, "_print_phase_credential_warnings"):
            self.assertEqual(
                fetch_phase.phase_fetch(
                    {"run_dir": "run", "accuracy": "standard", "no_fetch": True}
                ),
                "gaps",
            )
        ingest.assert_called_once_with("run", {}, {})
        materialize.assert_called_once_with("run")

    def test_network_blocked_is_reported_when_fetch_does_not_run(self):
        # --no-fetch and the abstract regime leave Fetch before the full path's
        # network check; an offline run must still say why nothing was read.
        for st in (
            {"run_dir": "run", "accuracy": "standard", "no_fetch": True},
            {"run_dir": "run", "accuracy": "abstract"},
        ):
            for blocked in (True, False):
                with self.subTest(state=st, blocked=blocked), \
                     mock.patch.object(fetch_phase, "_load_parse_payload", return_value={"references": []}), \
                     mock.patch.object(fetch_phase, "_resolve_map", return_value={}), \
                     mock.patch.object(fetch_phase, "_ingest_user_source_directories"), \
                     mock.patch.object(fetch_phase, "_materialize_resolve_abstracts"), \
                     mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"), \
                     mock.patch("core.fetch.diagnostics.gaps.build_gap_report",
                                return_value={"network_blocked": blocked}), \
                     mock.patch.object(fetch_phase, "_print_phase_credential_warnings"), \
                     mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                    self.assertEqual(fetch_phase.phase_fetch(dict(st)), "gaps")
                    self.assertEqual("Network blocked" in err.getvalue(), blocked)

    def test_paused_fetch_replays_frozen_candidate_before_pending_tasks(self):
        events = []
        # The un-mocked part of phase_fetch opens the run database: keep it out of the checkout.
        run_dir = tempfile.TemporaryDirectory()
        self.addCleanup(run_dir.cleanup)
        st = {"run_dir": os.path.join(run_dir.name, "run"), "accuracy": "standard", "fetch_paused": True}
        parse = {"references": [{"id": "r1", "ref_number": 1}]}
        with mock.patch.object(fetch_phase, "_load_parse_payload", return_value=parse), \
             mock.patch.object(fetch_phase, "_resolve_map", return_value={"r1": {}}), \
             mock.patch.object(fetch_phase, "_ingest_user_source_directories"), \
             mock.patch.object(fetch_phase, "_materialize_resolve_abstracts"), \
             mock.patch.object(fetch_phase, "_auto_fetch_fulltexts",
                               side_effect=lambda *_args, **_kwargs: events.append("auto") or []), \
             mock.patch.object(fetch_phase, "_fetchable_need_items",
                               side_effect=lambda need, *_args: need), \
             mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}), \
             mock.patch.object(fetch_replay, "_resume_one_frozen_fetch_candidate",
                               side_effect=lambda *_args: events.append("replay")) as replay, \
             mock.patch.object(fetch_phase, "_print_automatic_fetch_summary",
                               side_effect=lambda *_args: events.append("summary")), \
             mock.patch.object(fetch_replay, "_fetch_resume_pending_tasks",
                               side_effect=lambda *_args, **_kw: events.append("pending") or []), \
             mock.patch.object(fetch_phase, "_blocking_fetch_refs_without_trace", return_value=[]), \
             mock.patch.object(fetch_phase, "_write_manual_fetch_report"), \
             mock.patch.object(fetch_phase, "_print_phase_credential_warnings"), \
             mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"):
            with mock.patch("core.fetch.diagnostics.gaps.build_gap_report", return_value={
                "need_fulltext": [{"ref_id": "r1"}],
            }):
                self.assertEqual(fetch_phase.phase_fetch(st), "gaps")

        replay.assert_called_once()
        self.assertEqual(events, ["auto", "replay", "summary", "pending"])

    def test_fresh_fetch_replays_once_after_auto_fetch_before_ocr_or_tasks(self):
        events = []
        # The un-mocked part of phase_fetch opens the run database: keep it out of the checkout.
        run_dir = tempfile.TemporaryDirectory()
        self.addCleanup(run_dir.cleanup)
        st = {"run_dir": os.path.join(run_dir.name, "run"), "accuracy": "standard"}
        parse = {"references": [{"id": "r1", "ref_number": 1, "title": "Source"}]}
        gaps = {"need_fulltext": [{"ref_id": "r1"}]}
        identity_repository = SimpleNamespace(_conn=object(), close=mock.Mock())
        # This test owns phase ordering; the adjacent storage regression covers
        # deriving the identity from a real persisted Resolve result.
        repository_patch = mock.patch.object(
            fetch_phase, "_repo_open", return_value=identity_repository,
        )
        identity_patch = mock.patch(
            "core.infra.db.task_storage._source_identity",
            return_value={
                "reference_status_tag": None, "fabrication_risk": None,
                "tag_reason": None, "matched_title": None, "metadata_match": None,
            },
        )
        repository_patch.start()
        self.addCleanup(repository_patch.stop)
        identity_patch.start()
        self.addCleanup(identity_patch.stop)
        with mock.patch.object(fetch_phase, "_load_parse_payload", return_value=parse), \
             mock.patch.object(fetch_phase, "_resolve_map", return_value={"r1": {}}), \
             mock.patch.object(fetch_phase, "_ingest_user_source_directories"), \
             mock.patch.object(fetch_phase, "_materialize_resolve_abstracts"), \
             mock.patch.object(fetch_phase, "_seed_reusable_sources",
                               return_value={"fulltext": 0, "abstract": 0}), \
             mock.patch.object(fetch_phase, "_include_table_only_need", side_effect=lambda need, *_args: need), \
             mock.patch.object(fetch_phase, "_fetchable_need_items", side_effect=lambda need, *_args: need), \
             mock.patch.object(fetch_phase, "_auto_fetch_fulltexts",
                               side_effect=lambda *_args, **_kwargs: events.append("auto") or []), \
             mock.patch.object(fetch_replay, "_resume_one_frozen_fetch_candidate",
                               side_effect=lambda *_args: events.append("replay")) as replay, \
             mock.patch.object(fetch_ocr, "_auto_run_source_ocr",
                               side_effect=lambda *_args, **_kwargs: events.append("ocr") or {}), \
             mock.patch.object(fetch_phase, "_print_automatic_fetch_summary",
                               side_effect=lambda *_args: events.append("summary")), \
             mock.patch.object(fetch_phase._fetch_modes, "selected_module", return_value=None), \
             mock.patch.object(fetch_phase, "_create_task",
                               side_effect=lambda *_args: events.append("task")) as create_task, \
             mock.patch.object(fetch_phase, "_write_manual_fetch_report"), \
             mock.patch.object(fetch_phase, "_save_state"), \
             mock.patch.object(fetch_phase, "_pause", return_value="paused"), \
             mock.patch.object(fetch_phase, "_print_phase_credential_warnings"), \
             mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"), \
             mock.patch("core.fetch.diagnostics.gaps.build_gap_report", return_value=gaps):
            self.assertEqual(fetch_phase.phase_fetch(st), "paused")

        replay.assert_called_once()
        create_task.assert_called_once()
        self.assertEqual(events, ["auto", "replay", "ocr", "summary", "task"])

    def test_fresh_fetch_pauses_for_identity_after_retrieval_queue_is_empty(self):
        # The un-mocked part of phase_fetch opens the run database: keep it out of the checkout.
        run_dir = tempfile.TemporaryDirectory()
        self.addCleanup(run_dir.cleanup)
        st = {"run_dir": os.path.join(run_dir.name, "run"), "accuracy": "standard"}
        parse = {
            "references": [{"id": "r1", "ref_number": 1, "title": "Source"}],
            "citations": [{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
        }
        with mock.patch.object(fetch_phase, "_load_parse_payload", return_value=parse), \
             mock.patch.object(fetch_phase, "_resolve_map", return_value={"r1": {}}), \
             mock.patch.object(fetch_phase, "_ingest_user_source_directories"), \
             mock.patch.object(fetch_phase, "_materialize_resolve_abstracts"), \
             mock.patch.object(fetch_phase, "_seed_reusable_sources",
                               return_value={"fulltext": 0, "abstract": 0}), \
             mock.patch.object(fetch_phase, "_include_table_only_need", return_value=[]), \
             mock.patch.object(fetch_phase, "_fetchable_need_items", return_value=[]), \
             mock.patch.object(fetch_phase, "_auto_fetch_fulltexts", return_value=[]), \
             mock.patch.object(fetch_replay, "_resume_one_frozen_fetch_candidate"), \
             mock.patch.object(fetch_ocr, "_auto_run_source_ocr", return_value={}), \
             mock.patch.object(fetch_phase, "_print_automatic_fetch_summary"), \
             mock.patch.object(fetch_phase._fetch_modes, "selected_module", return_value=None), \
             mock.patch.object(fetch_phase, "_write_manual_fetch_report"), \
             mock.patch.object(fetch_phase, "_emit_fetch_identity_tasks", return_value=1) as emit, \
             mock.patch.object(fetch_phase, "_pending_fetch_identity_attestations",
                               return_value=1), \
             mock.patch.object(fetch_phase, "_save_state") as save, \
             mock.patch.object(fetch_phase, "_pause", return_value="paused") as pause, \
             mock.patch.object(fetch_phase, "_print_phase_credential_warnings"), \
             mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"), \
             mock.patch("core.fetch.diagnostics.gaps.build_gap_report", return_value={}):
            self.assertEqual(fetch_phase.phase_fetch(st), "paused")

        emit.assert_called_once_with(st, parse)
        save.assert_called_once_with(st)
        pause.assert_called_once()
        self.assertTrue(st["fetch_paused"])
        self.assertIn("identity", pause.call_args.args[3].lower())

    def test_table_only_references_are_added_without_duplicate_need_items(self):
        refs = {"r1": {"id": "r1"}, "r2": {"id": "r2"}}
        need = [{"ref_id": "r1"}]
        parse = {"table_only_citations": [
            {"ref_id": "r1", "ref_number": 1},
            {"ref_id": "r2", "ref_number": 2},
        ]}

        with mock.patch.object(fetch_phase, "_load_manifest_payload",
                               return_value={"entries": []}):
            result = fetch_phase._include_table_only_need(need, parse, refs, "run")

        self.assertEqual([item["ref_id"] for item in result], ["r1", "r2"])
        self.assertTrue(result[-1]["table_only"])

    def test_table_only_reference_is_not_added_when_it_is_not_in_parse_refs(self):
        with mock.patch.object(fetch_phase, "_load_manifest_payload",
                               return_value={"entries": []}):
            result = fetch_phase._include_table_only_need(
                [], {"table_only_citations": [{"ref_id": "missing"}]}, {}, "run"
            )
        self.assertEqual(result, [])

    def test_table_only_reference_is_not_readded_after_fulltext_is_stored(self):
        refs = {"r1": {"id": "r1"}}
        parse = {"table_only_citations": [{"ref_id": "r1", "ref_number": 1}]}

        with mock.patch.object(fetch_phase, "_load_manifest_payload",
                               return_value={"entries": [
                                   {"ref_id": "r1", "tier": "fulltext"},
                               ]}):
            result = fetch_phase._include_table_only_need([], parse, refs, "run")

        self.assertEqual(result, [])

    def test_fresh_phase_fetches_missing_table_only_ref_without_emitting_stale_task(self):
        parse = {
            "claims": [],
            "references": [{"id": "r1", "ref_number": 1, "title": "Table source"}],
            "table_only_citations": [{"ref_id": "r1", "ref_number": 1}],
        }
        manifest = {"entries": []}
        fetched_need = []

        def fake_auto_fetch(st, need, refs, *, resolve_fetch_context=None):
            fetched_need.extend(need)
            manifest["entries"].append({"ref_id": "r1", "tier": "fulltext"})
            return [{"ref_id": "r1", "status": "stored"}]

        # The un-mocked part of phase_fetch opens the run database: keep it out of the checkout.
        run_dir = tempfile.TemporaryDirectory()
        self.addCleanup(run_dir.cleanup)
        st = {"run_dir": os.path.join(run_dir.name, "run"), "accuracy": "standard"}
        with mock.patch.object(fetch_phase, "_load_parse_payload", return_value=parse), \
             mock.patch.object(fetch_phase, "_materialize_resolve_abstracts"), \
             mock.patch.object(fetch_phase, "_load_manifest_payload",
                               side_effect=lambda run: manifest), \
             mock.patch.object(fetch_phase, "_seed_reusable_sources",
                               return_value={"fulltext": 0, "abstract": 0}), \
             mock.patch.object(fetch_phase, "_resolve_map", return_value={"r1": {}}), \
             mock.patch.object(fetch_phase, "_ingest_user_source_directories",
                               return_value={"fulltext": [], "abstract": []}), \
             mock.patch.object(fetch_phase, "_auto_fetch_fulltexts",
                               side_effect=fake_auto_fetch), \
             mock.patch.object(fetch_replay, "_resume_one_frozen_fetch_candidate"), \
             mock.patch.object(fetch_ocr, "_auto_run_source_ocr", return_value={
                 "attempted": 0, "stored": 0, "failed": 0, "skipped": 0, "errors": [],
             }), \
             mock.patch.object(fetch_phase, "_print_automatic_fetch_summary"), \
             mock.patch.object(fetch_phase._fetch_modes, "selected_module",
                               return_value=None), \
             mock.patch.object(fetch_phase, "_create_task") as create_task, \
             mock.patch.object(fetch_phase, "_write_manual_fetch_report"), \
             mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"), \
             mock.patch.object(fetch_phase, "_print_phase_credential_warnings"), \
             mock.patch("core.fetch.diagnostics.gaps.build_gap_report", return_value={}):
            next_phase = fetch_phase.phase_fetch(st)

        self.assertEqual(fetched_need, [{"ref_id": "r1", "table_only": True}])
        create_task.assert_not_called()
        self.assertEqual(next_phase, "gaps")


class TestFetchTaskIdentityStorage(unittest.TestCase):
    def _fetch_run(self, *, with_title_alias, run_id):
        from core.infra.db import RunRepository

        doi = "10.5555/fetch-alias.1"
        pmid = "23456789"
        ref_id = "r-synthetic"
        reference = {
            "id": ref_id,
            "ref_number": 1,
            "raw_entry": "Synthetic Author. Synthetic cited title. 2021.",
            "title": "Synthetic cited title",
            "year": 2021,
            "doi": doi,
            "pmid": pmid,
        }
        resolve_result = {
            "ref_id": ref_id,
            "status": "resolved",
            "via": "crossref+doi.org",
            "matched_title": "Canonical synthetic title",
            "reference_status_tag": "unverified",
            "fabrication_risk": "low",
            "resolved_identifier": {
                "type": "doi", "value": doi, "validated_via": "crossref",
            },
        }
        alias = {
            "title": "Alternate synthetic title",
            "provider": "pubmed",
            "provider_record_id": pmid,
            "identifier": {"scheme": "doi", "value": doi},
            "source_field": "VernacularTitle",
        }
        identifiers = {"doi": doi, "pmid": pmid}
        if with_title_alias:
            resolve_result.update(
                matched_title_aliases=[alias], identifiers=identifiers,
            )

        with tempfile.TemporaryDirectory(dir=os.getcwd()) as run_dir:
            repo = RunRepository.create(
                run_dir, run_id=run_id, input_path="input.pdf",
                input_sha256="a" * 64, accuracy="standard", style=None,
                model_id=None, http_profile="default", challenge_mode="off",
                fixture_fingerprint="fetch-task-source-identity",
            )
            try:
                repo.replace_parse_payload(
                    claims=[], references=[reference], citations=[],
                )
                repo.upsert_resolve_result(ref_id, resolve_result)
            finally:
                repo.close()

            st = {"run_dir": run_dir, "accuracy": "standard"}
            with mock.patch.object(fetch_phase._sources, "reconcile_materialized_texts"), \
                 mock.patch.object(fetch_phase, "_ingest_user_source_directories"), \
                 mock.patch.object(fetch_phase, "_materialize_resolve_abstracts"), \
                 mock.patch.object(fetch_phase, "_seed_reusable_sources",
                                   return_value={"fulltext": 0, "abstract": 0}), \
                 mock.patch.object(fetch_phase, "_auto_fetch_fulltexts", return_value=[]), \
                 mock.patch.object(fetch_replay, "_resume_one_frozen_fetch_candidate"), \
                 mock.patch.object(fetch_ocr, "_auto_run_source_ocr", return_value={
                     "attempted": 0, "stored": 0, "failed": 0, "skipped": 0,
                     "errors": [],
                 }), \
                 mock.patch.object(fetch_phase, "_print_automatic_fetch_summary"), \
                 mock.patch.object(fetch_phase._fetch_modes, "selected_module",
                                   return_value=None), \
                 mock.patch.object(fetch_phase, "_write_manual_fetch_report"), \
                 mock.patch.object(fetch_phase, "_print_phase_credential_warnings"), \
                 mock.patch.object(fetch_phase, "_save_state"), \
                 mock.patch.object(fetch_phase, "_pause", return_value="paused"), \
                 mock.patch(
                     "core.fetch.diagnostics.gaps.build_gap_report",
                     side_effect=lambda *_args, **_kwargs: {
                         "need_fulltext": [{"ref_id": ref_id}],
                     },
                 ):
                self.assertEqual(fetch_phase.phase_fetch(st), "paused")

            repo = RunRepository.open(run_dir)
            try:
                task_id = f"fetch:{ref_id}"
                task = repo.get_task(task_id)
                self.assertIsNotNone(task)
                self.assertEqual(task.status, "pending")
                identity = task.task_payload["source_identity"]
                self.assertEqual(identity["reference_status_tag"], "unverified")
                if with_title_alias:
                    self.assertEqual(identity["matched_title_aliases"], [alias])
                    self.assertEqual(identity["identifiers"], identifiers)
                    self.assertEqual(
                        identity["resolve_result_identifier_rows"],
                        [
                            {"ordinal": 0, "scheme": "doi", "value": doi},
                            {"ordinal": 1, "scheme": "pmid", "value": pmid},
                        ],
                    )

                    altered = dict(task.task_payload)
                    altered_identity = dict(identity)
                    altered_alias = dict(alias)
                    altered_alias["title"] = "Changed synthetic title"
                    altered_identity["matched_title_aliases"] = [altered_alias]
                    altered["source_identity"] = altered_identity
                    with self.assertRaisesRegex(
                        ValueError, "does not match typed Resolve facts",
                    ):
                        repo.create_task(
                            task_id="fetch:synthetic-altered-alias",
                            slot="fetch",
                            ref_id=ref_id,
                            task_payload=altered,
                        )
                    self.assertIsNone(repo.get_task("fetch:synthetic-altered-alias"))
                else:
                    self.assertEqual(
                        set(identity),
                        {
                            "reference_status_tag", "fabrication_risk", "tag_reason",
                            "matched_title", "metadata_match",
                        },
                    )
            finally:
                repo.close()

    def test_phase_fetch_preserves_persisted_title_alias_binding_in_task(self):
        self._fetch_run(with_title_alias=True, run_id="fetch-alias-binding")
        self._fetch_run(with_title_alias=False, run_id="fetch-base-identity")


class TestManualFetchReport(unittest.TestCase):
    def _manual_report(self, ref, resolution):
        with tempfile.TemporaryDirectory() as run_dir:
            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return []
                def close(self):
                    pass
            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}):
                fetch_phase._write_manual_fetch_report(run_dir, {"r1": ref}, {"r1": resolution})
            return open(os.path.join(run_dir, "fetch_manual_sources.md"), encoding="utf-8").read()

    def test_manuscript_pointer_is_not_flagged_manual_action_required(self):
        # A pointer to the manuscript's own sections has no external document to
        # supply, so it must not ask the user for a source.
        report = self._manual_report(
            {"id": "r1", "ref_number": 1, "title": "supra Section III"},
            {"reference_status_tag": "manuscript_pointer"},
        )
        self.assertIn("- manual_action_required: **no**", report)

    def test_work_scoped_no_fulltext_is_not_flagged_manual_action_required(self):
        # The resolver established the work has no retrievable full text and there
        # is no contradictory candidate, so no manual source is expected.
        report = self._manual_report(
            {"id": "r1", "ref_number": 1, "title": "Out-of-print monograph"},
            {"fulltext_availability": {"status": "not_available", "scope": "work"}},
        )
        self.assertIn("- manual_action_required: **no**", report)

    def test_work_scoped_negative_with_reference_url_stays_actionable(self):
        # A reference URL is a contradictory candidate: fetch would still try it,
        # so the ref must keep manual_action_required: yes.
        report = self._manual_report(
            {"id": "r1", "ref_number": 1, "title": "Has a URL",
             "url": "https://example.org/paper"},
            {"fulltext_availability": {"status": "not_available", "scope": "work"}},
        )
        self.assertIn("- manual_action_required: **yes**", report)

    def test_ordinary_missing_fulltext_stays_manual_action_required(self):
        # A normal unresolved full text (no by-design skip) must still be flagged.
        report = self._manual_report(
            {"id": "r1", "ref_number": 1, "title": "Ordinary missing source"},
            {},
        )
        self.assertIn("- manual_action_required: **yes**", report)

    def test_report_exposes_abstract_only_as_observed_access(self):
        with tempfile.TemporaryDirectory() as run_dir:
            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return [{"method": "publisher", "outcome": "abstract_fallback"}]
                def close(self):
                    pass

            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}):
                fetch_phase._write_manual_fetch_report(
                    run_dir, {"r1": {"id": "r1", "ref_number": 1, "title": "Abstract only"}}, {"r1": {}}
                )
            report = open(os.path.join(run_dir, "fetch_manual_sources.md"), encoding="utf-8").read()

        self.assertIn("Observed access (Fetch): `abstract_only`", report)

    def test_report_separates_declared_oa_from_challenge_access_outcome(self):
        with tempfile.TemporaryDirectory() as run_dir:
            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return [{"method": "publisher", "url": "https://example.org/work",
                             "outcome": "challenge_blocked", "reason": "security challenge"}]
                def close(self):
                    pass

            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}):
                fetch_phase._write_manual_fetch_report(run_dir, {"r1": {
                    "id": "r1", "ref_number": 1, "title": "Licensed source",
                }}, {"r1": {"oa_declared_status": "licensed"}})
            report = open(os.path.join(run_dir, "fetch_manual_sources.md"), encoding="utf-8").read()

        self.assertIn("Declared OA status (metadata): `licensed`", report)
        self.assertIn("Observed access (Fetch): `challenge_blocked`", report)
        self.assertNotIn("Observed access (Fetch): `not_found`", report)
    def test_manual_fetch_dois_preserves_ref25_legacy_wiley_identifier_and_link(self):
        doi = "10.1002/(SICI)1097-4571(199210)43:9<628::AID-ASI5>3.0.CO;2-0"
        resolution = {
            "fulltext_links": [
                {
                    "url": "https://link.springer.com/content/pdf/10.1007%2Fs00253-024-12999-9.pdf",
                    "identity_context": {"identifiers": {}},
                },
                {
                    "url": "https://onlinelibrary.wiley.com/doi/10.1111/j.1365-2958.2008.06255.x/fulltext.html",
                    "identity_context": {
                        "identifiers": {
                            "doi": urllib.parse.quote(doi, safe=""),
                        }
                    },
                },
            ]
        }

        self.assertEqual(fetch_phase._manual_fetch_dois({"doi": doi}, resolution), [doi])

        with tempfile.TemporaryDirectory() as run_dir:
            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return []

                def close(self):
                    pass

            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}):
                fetch_phase._write_manual_fetch_report(
                    run_dir,
                    {"r25": {"id": "r25", "ref_number": 25, "title": "Legacy Wiley"}},
                    {"r25": resolution},
                )
            report = open(os.path.join(run_dir, "fetch_manual_sources.md"), encoding="utf-8").read()
        self.assertIn(
            f"[{doi}](https://doi.org/{urllib.parse.quote(doi, safe='')})",
            report,
        )

    def test_manual_fetch_dois_does_not_extract_doi_shaped_text_from_arbitrary_url(self):
        resolution = {
            "fulltext_links": [
                {"url": "https://link.springer.com/article/10.1007/s00253-024-12999-9.pdf"},
                {"url": "https://publisher.example/10.5555/not-an-identity/fulltext.html"},
            ]
        }

        self.assertEqual(fetch_phase._manual_fetch_dois({}, resolution), [])

    def test_manual_fetch_dois_keeps_doi_discovered_by_resolver(self):
        resolution = {
            "doi": "10.1073/pnas.2401231121",
            "canonical_doi": "10.1073/PNAS.2401231121",
            "resolved_identifier": {
                "type": "doi",
                "value": "10.1073/pnas.2401231121",
            },
            "fulltext_links": [{"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC11804702/"}],
        }

        self.assertEqual(
            fetch_phase._manual_fetch_dois({}, resolution),
            ["10.1073/PNAS.2401231121"],
        )

    def test_report_distinguishes_materialized_metadata_only_and_missing_abstracts(self):
        with tempfile.TemporaryDirectory() as run_dir:
            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return []
                def close(self):
                    pass
            refs = {f"r{i}": {"id": f"r{i}", "ref_number": i, "title": f"Source {i}"}
                    for i in range(1, 4)}
            manifest = {"entries": [{"ref_id": "r1", "tier": "abstract", "origin": "user"}]}
            resolutions = {
                "r1": {},
                "r2": {"abstract": "metadata abstract", "abstract_via": "crossref"},
                "r3": {},
            }
            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload", return_value=manifest):
                fetch_phase._write_manual_fetch_report(run_dir, refs, resolutions)
            report = open(os.path.join(run_dir, "fetch_manual_sources.md"), encoding="utf-8").read()
        self.assertIn("Materialized abstract (origin: `user`)", report)
        self.assertIn("Abstract available in metadata (origin: `crossref`, not materialized)", report)
        self.assertIn("Abstract missing or not indexed", report)
        self.assertIn("References without full text: **3**", report)
        self.assertIn("- With an available abstract: **2**", report)
        self.assertIn("- With neither full text nor abstract: **1**", report)
        self.assertIn("`" + os.path.join(run_dir, "user_sources", "abstracts") + "`", report)

    def test_report_marks_fulltext_abstract_and_terminal_manual_action(self):
        with tempfile.TemporaryDirectory() as run_dir:
            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return []

                def list_task_views(self, slot, statuses):
                    return [{"kind": "fetch", "ref_id": "r1",
                             "answer": {"found": False}, "status": "applied"}]

                def close(self):
                    pass

            refs = {
                "r1": {"id": "r1", "ref_number": 1, "title": "Terminal source"},
                "r2": {"id": "r2", "ref_number": 2, "title": "Still actionable"},
            }
            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload", return_value={"entries": []}):
                fetch_phase._write_manual_fetch_report(run_dir, refs, {
                    "r1": {"abstract": "metadata", "abstract_via": "crossref"},
                    "r2": {},
                })

            with open(os.path.join(run_dir, "fetch_manual_sources.md"), encoding="utf-8") as handle:
                report = handle.read()
        self.assertIn("- fulltext_missing: **2**", report)
        self.assertIn("- abstract_available: **1**", report)
        terminal = report.split("## Ref. 1", 1)[1].split("## Ref. 2", 1)[0]
        actionable = report.split("## Ref. 2", 1)[1]
        self.assertIn("- fulltext_missing: **yes**", terminal)
        self.assertIn("- abstract_available: **yes**", terminal)
        self.assertIn("- manual_action_required: **no**", terminal)
        self.assertIn("- manual_action_available: **no**", terminal)
        self.assertIn("- abstract_available: **no**", actionable)
        self.assertIn("- manual_action_required: **yes**", actionable)

    def test_report_deduplicates_urls_and_separates_deadline_tail(self):
        with tempfile.TemporaryDirectory() as run_dir:
            attempts = [
                SimpleNamespace(method="openalex", url="https://oa.example/a",
                                 final_url="https://oa.example/a", outcome="failed",
                                 reason="identity mismatch"),
                SimpleNamespace(method="openalex", url="https://oa.example/a",
                                 final_url="https://oa.example/a", outcome="failed",
                                 reason="identity mismatch"),
                SimpleNamespace(method="publisher", url="https://oa.example/b",
                                 final_url="https://oa.example/b", outcome="deadline_exceeded",
                                 reason="deadline before candidate"),
            ]

            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return attempts

                def close(self):
                    pass

            refs = {"r1": {"id": "r1", "ref_number": 1,
                           "title": "A source", "doi": "10.1234/example"}}
            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload",
                                   return_value={"entries": []}):
                fetch_phase._write_manual_fetch_report(run_dir, refs, {
                    "r1": {"status": "resolved", "via": "doi",
                           "reason": "source requires manual follow-up"}
                })

            with open(os.path.join(run_dir, "fetch_manual_sources.md"),
                      encoding="utf-8") as handle:
                report = handle.read()
            self.assertIn("[10.1234/example](https://doi.org/10.1234%2Fexample)", report)
            self.assertIn("- Attempts: 1 made; 1 skipped because of the deadline", report)
            self.assertIn("- Reason: source requires manual follow-up", report)
            self.assertEqual(report.count("https://oa.example/a"), 2)

    def test_report_accepts_dict_fetch_attempts_with_same_output_shape(self):
        with tempfile.TemporaryDirectory() as run_dir:
            attempts = [
                {
                    "method": "openalex",
                    "url": "https://oa.example/article",
                    "final_url": "https://oa.example/article",
                    "outcome": "failed",
                    "reason": "identity mismatch",
                    "http_status": 403,
                },
                {
                    "method": "crossref",
                    "url": None,
                    "final_url": "https://doi.org/10.5555/example-paper",
                    "outcome": "failed",
                    "reason": "paywall",
                    "http_status": 200,
                },
                {
                    "method": "publisher",
                    "url": "https://publisher.example/paper",
                    "final_url": "https://publisher.example/paper",
                    "outcome": "deadline_exceeded",
                    "reason": "deadline before candidate",
                },
            ]

            class FakeRepo:
                def list_fetch_attempts(self, ref_id):
                    return attempts

                def close(self):
                    pass

            refs = {"r1": {"id": "r1", "ref_number": 1,
                           "title": "Example paper", "doi": "10.5555/example-paper"}}
            with mock.patch.object(fetch_phase, "_repo_open", return_value=FakeRepo()), \
                 mock.patch.object(fetch_phase, "_load_manifest_payload",
                                   return_value={"entries": []}):
                fetch_phase._write_manual_fetch_report(run_dir, refs, {
                    "r1": {"status": "resolved", "via": "doi",
                           "reason": "manual retrieval required"}
                })

            with open(os.path.join(run_dir, "fetch_manual_sources.md"),
                      encoding="utf-8") as handle:
                report = handle.read()
            self.assertIn("- Label fetch: `failed`, `deadline_exceeded`", report)
            self.assertIn("- Attempts: 2 made; 1 skipped because of the deadline", report)
            self.assertIn("openalex, failed, identity mismatch: <https://oa.example/article>", report)
            self.assertIn("crossref, failed, paywall: <https://doi.org/10.5555/example-paper>", report)
            self.assertIn("publisher, deadline_exceeded, deadline before candidate: <https://publisher.example/paper>", report)
            self.assertIn("- Candidate URLs:", report)
