#!/usr/bin/env python3
# tests/test_fetch_budget.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the env-tunable PDF timeout and the coarse per-reference fetch budget
(core/fetch.py: _pdf_timeout, _fetch_budget_seconds, and the stage-1/stage-2 ladder)."""
import pytest

from tests._bootstrap import *  # noqa: F401,F403


class TestPdfTimeoutHelper(unittest.TestCase):
    def test_default_when_unset(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(fetch_mod._pdf_timeout({}), 45)

    def test_explicit_value_is_used(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(
            fetch_mod._pdf_timeout({"CITATION_VERIFIER_FETCH_PDF_TIMEOUT": "20"}), 20
        )

    def test_invalid_value_falls_back_to_default(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(
            fetch_mod._pdf_timeout({"CITATION_VERIFIER_FETCH_PDF_TIMEOUT": "not-a-number"}), 45
        )

    def test_huge_value_clamped_to_300(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(
            fetch_mod._pdf_timeout({"CITATION_VERIFIER_FETCH_PDF_TIMEOUT": "9999"}), 300
        )

    def test_tiny_value_clamped_to_5(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(
            fetch_mod._pdf_timeout({"CITATION_VERIFIER_FETCH_PDF_TIMEOUT": "1"}), 5
        )


class TestFetchBudgetHelper(unittest.TestCase):
    def test_default_when_unset(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(fetch_mod._fetch_budget_seconds({}), 120.0)

    def test_explicit_value_is_used(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(
            fetch_mod._fetch_budget_seconds({"CITATION_VERIFIER_FETCH_BUDGET_S": "30"}), 30.0
        )

    def test_zero_means_unlimited(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(
            fetch_mod._fetch_budget_seconds({"CITATION_VERIFIER_FETCH_BUDGET_S": "0"}), 0.0
        )

    def test_invalid_value_falls_back_to_default(self):
        from core.fetch import service as fetch_mod
        self.assertEqual(
            fetch_mod._fetch_budget_seconds({"CITATION_VERIFIER_FETCH_BUDGET_S": "nope"}), 120.0
        )


class TestFetchStallDiagnostics(unittest.TestCase):
    _REF = {
        "id": "private-ref-stall-test",
        "raw_entry": "Private citation text must not enter diagnostics",
        "url": "https://private.example/citation.pdf",
    }

    @staticmethod
    def _manual_timer_type(timers):
        class ManualTimer:
            def __init__(self, interval, function):
                self.interval = interval
                self.function = function
                self.daemon = False
                self.cancelled = False

            def start(self):
                timers.append(self)

            def cancel(self):
                self.cancelled = True

        return ManualTimer

    def _temporary_run_dir(self):
        return tempfile.TemporaryDirectory(
            dir=os.environ.get("TMPDIR") or "."
        )

    def test_blocked_fetch_captures_thread_stacks_without_source_material(self):
        from pathlib import Path
        from unittest import mock
        import threading
        import core.fetch.service as fetch_mod

        timers = []
        entered = threading.Event()
        release = threading.Event()
        result = []

        def blocking_fake_fetch(*_args, **_kwargs):
            entered.set()
            release.wait(timeout=5)
            return {"status": "stored"}

        def run_fetch(run_dir):
            result.append(
                fetch_mod.fetch_fulltext(self._REF, run_dir, {})
            )

        timer_type = self._manual_timer_type(timers)
        with self._temporary_run_dir() as run_dir, mock.patch.object(
            fetch_mod, "_fetch_budget_seconds", return_value=120.0
        ), mock.patch.object(
            fetch_mod.threading, "Timer", timer_type
        ), mock.patch.object(
            fetch_mod, "_fetch_fulltext_impl", side_effect=blocking_fake_fetch
        ) as fetch_impl:
            worker = threading.Thread(target=run_fetch, args=(run_dir,))
            worker.start()
            try:
                self.assertTrue(entered.wait(timeout=3))
                self.assertEqual(len(timers), 1)
                self.assertAlmostEqual(timers[0].interval, 180.0, places=3)
                self.assertTrue(timers[0].daemon)

                # Fire the timer deterministically while the fake implementation
                # is blocked, avoiding a real 180-second wait and any network.
                timers[0].function()
                diagnostic_files = list(
                    Path(run_dir).glob("diagnostics/fetch-stall-*.txt")
                )
                self.assertEqual(len(diagnostic_files), 1)
                diagnostic = diagnostic_files[0].read_text(encoding="utf-8")
                self.assertIn("blocking_fake_fetch", diagnostic)
                self.assertIn("capture_stacks", diagnostic)
                self.assertIn("ref_id_sha256_16=", diagnostic)
                self.assertIn("budget_s=120.000", diagnostic)
                self.assertIn("grace_s=60.000", diagnostic)
                self.assertNotIn(self._REF["id"], diagnostic)
                self.assertNotIn(self._REF["raw_entry"], diagnostic)
                self.assertNotIn(self._REF["url"], diagnostic)
            finally:
                release.set()
                worker.join(timeout=3)

            self.assertFalse(worker.is_alive())
            self.assertEqual(result, [{"status": "stored"}])
            self.assertTrue(timers[0].cancelled)
            fetch_impl.assert_called_once()

    def test_normal_return_cancels_timer_without_creating_diagnostic(self):
        from pathlib import Path
        from unittest import mock
        import core.fetch.service as fetch_mod

        timers = []
        timer_type = self._manual_timer_type(timers)
        with self._temporary_run_dir() as run_dir, mock.patch.object(
            fetch_mod, "_fetch_budget_seconds", return_value=120.0
        ), mock.patch.object(
            fetch_mod.threading, "Timer", timer_type
        ), mock.patch.object(
            fetch_mod, "_fetch_fulltext_impl", return_value={"status": "stored"}
        ):
            result = fetch_mod.fetch_fulltext(self._REF, run_dir, {})
            self.assertFalse((Path(run_dir) / "diagnostics").exists())

        self.assertEqual(result, {"status": "stored"})
        self.assertEqual(len(timers), 1)
        self.assertTrue(timers[0].cancelled)

    def test_explicit_deadline_sets_delay_and_unlimited_budget_skips_timer(self):
        from unittest import mock
        import core.fetch.service as fetch_mod

        timers = []
        timer_type = self._manual_timer_type(timers)
        with self._temporary_run_dir() as run_dir, mock.patch.object(
            fetch_mod, "_fetch_budget_seconds", return_value=10.0
        ), mock.patch.object(
            fetch_mod.time, "monotonic", return_value=100.0
        ), mock.patch.object(
            fetch_mod.threading, "Timer", timer_type
        ), mock.patch.object(
            fetch_mod, "_fetch_fulltext_impl", return_value={"status": "stored"}
        ):
            fetch_mod.fetch_fulltext(self._REF, run_dir, {}, deadline=250.0)

        self.assertEqual([timer.interval for timer in timers], [210.0])

        timers.clear()
        with self._temporary_run_dir() as run_dir, mock.patch.object(
            fetch_mod, "_fetch_budget_seconds", return_value=0.0
        ), mock.patch.object(
            fetch_mod.threading, "Timer", timer_type
        ), mock.patch.object(
            fetch_mod, "_fetch_fulltext_impl", return_value={"status": "stored"}
        ):
            fetch_mod.fetch_fulltext(self._REF, run_dir, {})

        self.assertEqual(timers, [])


class TestFetchBudgetSkipsPreprintStage(unittest.TestCase):
    """Functional check: when the budget is exhausted after stage 1 (published_queue),
    stage 2 (preprint_queue) must be skipped, and the outcome must stay a normal,
    retryable status -- never an accusation (e.g. never identity_mismatch/wrong_document)."""

    _REF = {
        "id": "ref-budget01", "ref_number": 1,
        "raw_entry": "Smith J. Title Here. J Med. 2020. doi:10.1234/budget-test",
        "doi": "10.1234/budget-test", "pmid": None, "isbn": None,
        "title": None, "source_type": "article",
    }
    _RESOLVE = {
        "status": "resolved", "oa_status": "open", "fulltext_exists": True,
    }

    def _make_run(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "sources"), exist_ok=True)
        return d

    def setUp(self):
        self._saved_budget = os.environ.get("CITATION_VERIFIER_FETCH_BUDGET_S")

    def tearDown(self):
        if self._saved_budget is None:
            os.environ.pop("CITATION_VERIFIER_FETCH_BUDGET_S", None)
        else:
            os.environ["CITATION_VERIFIER_FETCH_BUDGET_S"] = self._saved_budget

    @pytest.mark.usefixtures("unknown_work")
    def test_preprint_stage_skipped_when_budget_exhausted(self):
        import core.fetch.service as fetch_mod
        import core.fetch.queue as pipeline_mod

        run = self._make_run()
        calls = []
        orig_process_queue = pipeline_mod.process_queue

        def fake_process_queue(*, queue, **kwargs):
            calls.append(list(queue))
            # Consume more wall-clock time than the (tiny) configured budget so the
            # ladder's deadline check reliably observes it as exhausted, without
            # patching time.monotonic globally (which could destabilize unrelated
            # rate-limiting code paths elsewhere in the fetch pipeline).
            time.sleep(0.05)
            return {"status": "download_error", "method": "auto", "failures": []}

        os.environ["CITATION_VERIFIER_FETCH_BUDGET_S"] = "0.01"
        fetch_mod._fetch_pipeline.process_queue = fake_process_queue
        try:
            result = fetch_mod.fetch_fulltext(self._REF, run, self._RESOLVE)
        finally:
            fetch_mod._fetch_pipeline.process_queue = orig_process_queue
            import shutil
            shutil.rmtree(run, ignore_errors=True)

        # Only stage 1 (published_queue) ran; stage 2 (preprint_queue) was skipped.
        self.assertEqual(len(calls), 1)

        trace = result.get("fetch_trace") or {}
        candidate_gen = trace.get("candidate_generation") or {}
        self.assertEqual(
            candidate_gen.get("preprint_stage_skipped"), "fetch_budget_exhausted"
        )
        self.assertNotIn("preprint_queue", candidate_gen)

        # Degrade-gracefully contract: the outcome stays a normal, retryable status --
        # never an accusation like identity_mismatch or wrong_document.
        self.assertIn(
            result["status"],
            ("download_error", "not_found", "quality_error", "metadata_only", "abstract_only", "abstract_fallback"),
        )
        self.assertNotIn(result["status"], ("identity_mismatch", "wrong_document"))

    def test_normal_budget_reserves_tail_for_preprint_stage(self):
        """Published work cannot consume the bounded preprint fallback tail."""
        from unittest import mock
        import core.fetch.service as fetch_mod

        run = self._make_run()
        now = [0.0]
        calls = []

        def fake_process_queue(*, queue, deadline, **kwargs):
            calls.append((queue[0]["method"], deadline))
            if queue[0]["method"] == "publisher":
                # Published work used its allocation, but not the reference's
                # total budget: the preprint route must still run.
                now[0] = 91.0
                return {"status": "download_error", "method": "auto", "failures": []}
            return {"status": "stored", "method": "arxiv", "failures": []}

        published = {
            "method": "publisher", "url": "https://publisher.test/paper.pdf",
            "kind": "pdf", "content_version": "published",
        }
        preprint = {
            "method": "arxiv", "url": "https://arxiv.org/pdf/1234.5678",
            "kind": "pdf", "content_version": "preprint",
        }
        os.environ["CITATION_VERIFIER_FETCH_BUDGET_S"] = "120"
        try:
            with mock.patch.object(fetch_mod.time, "monotonic", side_effect=lambda: now[0]), mock.patch.object(
                fetch_mod, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_candidate_specs", return_value=[published]
            ), mock.patch.object(
                fetch_mod, "_preprint_resolver_specs", return_value=[preprint]
            ), mock.patch.object(
                fetch_mod._fetch_pipeline, "process_queue", side_effect=fake_process_queue
            ):
                result = fetch_mod.fetch_fulltext(self._REF, run, self._RESOLVE)
        finally:
            import shutil
            shutil.rmtree(run, ignore_errors=True)

        self.assertEqual([method for method, _ in calls], ["publisher", "arxiv"])
        self.assertEqual(calls[0][1], 90.0)
        self.assertEqual(calls[1][1], 120.0)
        self.assertEqual(result["status"], "stored")

    def test_non_preprint_source_keeps_the_complete_primary_budget(self):
        """Books/reports do not lose time to an unusable preprint reserve."""
        from unittest import mock
        import core.fetch.service as fetch_mod

        run = self._make_run()
        now = [0.0]
        deadlines = []

        def fake_process_queue(*, deadline, **_kwargs):
            deadlines.append(deadline)
            return {"status": "stored", "method": "publisher", "failures": []}

        book_ref = dict(
            self._REF,
            source_type="book",
            source_kind="book_like",
            isbn="9780262033848",
        )
        published = {
            "method": "publisher", "url": "https://publisher.test/book.pdf",
            "kind": "pdf", "content_version": "published",
        }

        class ArticleOnlyPreprintProvider:
            @staticmethod
            def supports(ref):
                return ref.get("source_type") == "article"

        os.environ["CITATION_VERIFIER_FETCH_BUDGET_S"] = "120"
        try:
            with mock.patch.object(fetch_mod.time, "monotonic", side_effect=lambda: now[0]), mock.patch.object(
                fetch_mod._provider_registry, "enabled_modules",
                return_value=[ArticleOnlyPreprintProvider],
            ), mock.patch.object(
                fetch_mod, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_candidate_specs", return_value=[published]
            ), mock.patch.object(
                fetch_mod._fetch_pipeline, "process_queue", side_effect=fake_process_queue
            ):
                result = fetch_mod.fetch_fulltext(book_ref, run, self._RESOLVE)
        finally:
            import shutil
            shutil.rmtree(run, ignore_errors=True)

        self.assertEqual(deadlines, [120.0])
        self.assertEqual(result["status"], "stored")

    def test_preprint_never_starts_after_overall_normal_budget_expires(self):
        """The reserved tail is inside, never in addition to, the total budget."""
        from unittest import mock
        import core.fetch.service as fetch_mod

        run = self._make_run()
        now = [0.0]
        calls = []

        def fake_process_queue(*, queue, **kwargs):
            calls.append(queue[0]["method"])
            now[0] = 121.0
            return {"status": "download_error", "method": "auto", "failures": []}

        published = {
            "method": "publisher", "url": "https://publisher.test/paper.pdf",
            "kind": "pdf", "content_version": "published",
        }
        preprint = {
            "method": "arxiv", "url": "https://arxiv.org/pdf/1234.5678",
            "kind": "pdf", "content_version": "preprint",
        }
        os.environ["CITATION_VERIFIER_FETCH_BUDGET_S"] = "120"
        try:
            with mock.patch.object(fetch_mod.time, "monotonic", side_effect=lambda: now[0]), mock.patch.object(
                fetch_mod, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_candidate_specs", return_value=[published]
            ), mock.patch.object(
                fetch_mod, "_preprint_resolver_specs", return_value=[preprint]
            ), mock.patch.object(
                fetch_mod._fetch_pipeline, "process_queue", side_effect=fake_process_queue
            ), mock.patch.object(
                fetch_mod._internet_archive_items, "lookup_key", return_value=None
            ), mock.patch.object(
                fetch_mod._perma, "enabled", return_value=False
            ), mock.patch.object(
                fetch_mod._wayback, "enabled", return_value=False
            ):
                result = fetch_mod.fetch_fulltext(self._REF, run, self._RESOLVE)
        finally:
            import shutil
            shutil.rmtree(run, ignore_errors=True)

        self.assertEqual(calls, ["publisher"])
        candidate_gen = (result.get("fetch_trace") or {}).get("candidate_generation") or {}
        self.assertEqual(candidate_gen.get("preprint_stage_skipped"), "fetch_budget_exhausted")


class TestQueuePersistenceHooks(unittest.TestCase):
    @staticmethod
    def _candidate(url):
        return {"method": "test", "url": url, "kind": "pdf"}

    def _process(self, queue, hooks, *, workers=1, deadline=None, handler=None):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import process_queue

        handler = handler or (lambda **_: {"return": None, "attempt": {"outcome": "download_failed"}})
        with mock.patch.object(
            fetch_pipeline,
            "_prefetch_batch",
            side_effect=lambda _deps, batch, _workers: [
                {"candidate": candidate, "fetched": {}} for candidate in batch
            ],
        ), mock.patch.object(fetch_pipeline, "_handle_pdf_candidate", side_effect=handler), mock.patch.object(
            fetch_pipeline, "_handle_document_candidate", side_effect=handler
        ):
            return process_queue(
                ref={"id": "ref-hook"}, run_dir=".", resolve_result={}, queue=queue,
                seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                max_fetch_candidates=20, candidate_workers=workers, deps=object(),
                trace={"batches": [], "attempts": []}, deadline=deadline,
                stage="published", persistence_hooks=hooks,
            )

    def test_freeze_admit_and_request_order(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks

        queue = [self._candidate("https://example.test/a.pdf")]
        original = [dict(candidate) for candidate in queue]
        events = []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda stage, records: (
                events.append(("freeze", stage, records)) or [11]
            ),
            admit_batch=lambda ids: events.append(("admit", list(ids))),
        )
        with mock.patch.object(
            fetch_pipeline,
            "_prefetch_batch",
            side_effect=lambda _deps, batch, _workers: (
                events.append(("prefetch", [item["url"] for item in batch]))
                or [{"candidate": item, "fetched": {}} for item in batch]
            ),
        ), mock.patch.object(
            fetch_pipeline, "_handle_pdf_candidate",
            return_value={"return": None, "attempt": {"outcome": "download_failed"}},
        ):
            from core.fetch.queue import process_queue
            process_queue(
                ref={"id": "ref-hook"}, run_dir=".", resolve_result={}, queue=queue,
                seen={queue[0]["url"]}, tmp_path="unused.pdf", max_fetch_candidates=1,
                candidate_workers=1, deps=object(), trace={"batches": [], "attempts": []},
                stage="published", persistence_hooks=hooks,
            )
        self.assertEqual([event[0] for event in events], ["freeze", "admit", "prefetch"])
        self.assertEqual(queue, original)

    def test_cited_landing_candidate_rehydrates_to_the_identity_gate(self):
        import sqlite3
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks, process_queue
        from core.fetch.storage import fetch_store
        from core.infra.db.fetch_candidates import admit_batch, freeze_stage, read_candidate
        from core.infra.db.schema import SCHEMA_SQL

        parent = "https://database.cyberpolicyportal.org/entity/dykx1kik2r?file=1659691180465kl1jzsk0a7.pdf"
        child = "https://database.cyberpolicyportal.org/api/files/1659691180465kl1jzsk0a7.pdf"
        candidate = {
            "method": "landing_link", "url": child, "kind": "pdf",
            "cited_landing_pdf": True, "cited_landing_url": parent,
        }
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO operational_references "
            "(ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at) "
            "VALUES('r1',1,'raw_parse','r1',NULL,NULL,'t')"
        )
        candidate_ids = []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda stage, records: candidate_ids.extend(
                freeze_stage(conn, "r1", stage, {"doi": "10/x"}, records)
            ) or list(candidate_ids),
            admit_batch=lambda ids: admit_batch(conn, ids),
        )
        with mock.patch.object(
            fetch_pipeline, "_prefetch_batch",
            return_value=[{"candidate": candidate, "fetched": {}}],
        ), mock.patch.object(
            fetch_pipeline, "_handle_pdf_candidate",
            return_value={"return": None, "attempt": {"outcome": "download_failed"}},
        ):
            process_queue(
                ref={"id": "r1"}, run_dir=".", resolve_result={}, queue=[candidate],
                seen={child}, tmp_path="unused.pdf", max_fetch_candidates=1,
                candidate_workers=1, deps=object(), trace={"batches": [], "attempts": []},
                stage="published", persistence_hooks=hooks,
            )
        self.assertEqual(len(candidate_ids), 1)
        replayed = read_candidate(conn, candidate_ids[0])
        self.assertEqual(replayed["cited_landing_url"], parent)

        ref = {
            "id": "uwazi-109", "ref_number": 109,
            "title": "Appendix: International Law in Cyberspace",
            "raw_entry": "Appendix: International Law in Cyberspace (2019), " + parent,
            "url": parent,
        }
        text = ("Appendix: International Law in Cyberspace. International law applies "
                "to cyberspace through established rules and state practice. ") * 80
        with tempfile.TemporaryDirectory(dir=".") as state_dir, mock.patch.dict(
            os.environ, {"CITATION_VERIFIER_STATE_DIR": state_dir}
        ), tempfile.TemporaryDirectory(dir=".") as run_dir:
            def handle(**kwargs):
                stored = fetch_store.try_store_fulltext(
                    run_dir, ref, {"status": "resolved", "fulltext_exists": True}, text,
                    method="landing_link", source_ref=child, extract_method="pdfminer",
                    candidate_context=fetch_pipeline._candidate_context(kwargs["candidate"]),
                )
                return {"return": stored, "attempt": {"outcome": stored["status"]}}

            with mock.patch.object(
                fetch_pipeline, "_prefetch_batch",
                return_value=[{"candidate": replayed, "fetched": {}}],
            ), mock.patch.object(fetch_pipeline, "_handle_pdf_candidate", side_effect=handle):
                result = process_queue(
                    ref=ref, run_dir=run_dir, resolve_result={"status": "resolved"},
                    queue=[replayed], seen={child}, tmp_path="unused.pdf",
                    max_fetch_candidates=1, candidate_workers=1, deps=object(),
                    trace={"batches": [], "attempts": []},
                    replay_frozen_candidate_ids=[candidate_ids[0]],
                )
        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["identity_status"], "cited_landing_pdf_confirmed")

    def test_deadline_freezes_without_admitting_or_requesting(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks

        frozen, admitted = [], []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: frozen.append(records) or [41],
            admit_batch=lambda ids: admitted.append(ids),
        )
        with mock.patch.object(fetch_pipeline.time, "monotonic", return_value=10.0), mock.patch.object(
            fetch_pipeline, "_prefetch_batch", side_effect=AssertionError("request sent")
        ):
            self._process([self._candidate("https://example.test/a.pdf")], hooks, deadline=9.0)
        self.assertEqual(admitted, [])
        self.assertEqual((frozen[0][0]["queue_index"], frozen[0][0]["batch_index"]), (0, 0))

    def test_dynamic_tail_coordinates_and_combined_admission(self):
        from core.fetch.queue import FetchQueuePersistenceHooks

        queue = [self._candidate(f"https://example.test/{index}.pdf") for index in range(3)]
        frozen, admitted, next_id, appended = [], [], [1], [False]

        def freeze(_stage, records):
            frozen.append(records)
            ids = list(range(next_id[0], next_id[0] + len(records)))
            next_id[0] += len(records)
            return ids

        hooks = FetchQueuePersistenceHooks(freeze_stage_segment=freeze, admit_batch=lambda ids: admitted.append(list(ids)))

        def append_once(**kwargs):
            if not appended[0]:
                appended[0] = True
                kwargs["queue"].append(self._candidate("https://example.test/dynamic.pdf"))
            return {"return": None, "attempt": {"outcome": "download_failed"}}

        self._process(queue, hooks, workers=2, handler=append_once)
        self.assertEqual(admitted, [[1], [2, 3], [4]])
        self.assertEqual((frozen[1][0]["queue_index"], frozen[1][0]["batch_index"]), (3, 2))
        self.assertNotIn("queue_index", queue[3])

    def test_dynamic_tail_admits_each_stage_freeze_before_requesting(self):
        import sqlite3
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks, process_queue
        from core.infra.db.fetch_candidates import admit_batch, freeze_stage
        from core.infra.db.schema import SCHEMA_SQL

        parent = {**self._candidate("https://example.test/parent"), "kind": "document"}
        existing = self._candidate("https://example.test/existing.pdf")
        dynamic = self._candidate("https://example.test/dynamic.pdf")
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO operational_references "
            "(ref_id,ref_number,provenance_kind,parse_ref_id,note_id,answer_id,created_at) "
            "VALUES('r1',1,'raw_parse','r1',NULL,NULL,'t')"
        )
        frozen_segments, candidate_ids_by_url, requested = [], {}, []

        def freeze(stage, records):
            ids = freeze_stage(conn, "r1", stage, {}, records)
            frozen_segments.append(ids)
            candidate_ids_by_url.update(
                {record["url"]: candidate_id for record, candidate_id in zip(records, ids)}
            )
            return ids

        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=freeze,
            admit_batch=lambda ids: admit_batch(conn, ids),
        )

        def prefetch(_deps, batch, _workers):
            for candidate in batch:
                admitted = conn.execute(
                    """SELECT 1 FROM fetch_frozen_candidate_events
                    WHERE frozen_candidate_id=? AND event_type='admitted'""",
                    (candidate_ids_by_url[candidate["url"]],),
                ).fetchone()
                self.assertIsNotNone(admitted)
            requested.extend(candidate["url"] for candidate in batch)
            return [{"candidate": candidate, "fetched": {}} for candidate in batch]

        def handle_parent(**kwargs):
            kwargs["queue"].append(dict(dynamic))
            return {"return": None, "attempt": {"outcome": "landing_parsed"}}

        with mock.patch.object(fetch_pipeline, "_prefetch_batch", side_effect=prefetch), mock.patch.object(
            fetch_pipeline, "_handle_document_candidate", side_effect=handle_parent,
        ), mock.patch.object(
            fetch_pipeline, "_handle_pdf_candidate",
            return_value={"return": None, "attempt": {"outcome": "download_failed"}},
        ):
            result = process_queue(
                ref={"id": "r1"}, run_dir=".", resolve_result={}, queue=[parent, existing],
                seen={parent["url"], existing["url"]}, tmp_path="unused.pdf",
                max_fetch_candidates=3, candidate_workers=2, deps=object(),
                trace={"batches": [], "attempts": []}, stage="published",
                persistence_hooks=hooks,
            )

        self.assertEqual(result["status"], "not_found")
        self.assertEqual(requested, [parent["url"], existing["url"], dynamic["url"]])
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM fetch_frozen_candidate_events WHERE event_type='admitted'").fetchone()[0],
            3,
        )
        with self.assertRaises(ValueError):
            admit_batch(conn, [frozen_segments[0][1], frozen_segments[1][0]])

    def test_automatic_frozen_replay_executes_discovered_child(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch import service as fetch_service
        from core.fetch.queue import FetchQueuePersistenceHooks

        parent = self._candidate("https://example.test/landing")
        parent["kind"] = "document"
        child = self._candidate("https://example.test/fulltext.pdf")
        frozen, admitted = [], []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: (
                frozen.extend(records) or [42]
            ),
            admit_batch=lambda ids: admitted.append(list(ids)),
        )
        requests = []

        def prefetch(_deps, batch, _workers):
            requests.extend(item["url"] for item in batch)
            return [{"candidate": item, "fetched": {}} for item in batch]

        def handle_parent(**kwargs):
            kwargs["queue"].append(dict(child))
            return {"return": None, "attempt": {"outcome": "landing_parsed"}}

        with tempfile.TemporaryDirectory(dir=".") as run_dir, mock.patch.object(
            fetch_pipeline, "_prefetch_batch", side_effect=prefetch,
        ), mock.patch.object(
            fetch_pipeline, "_handle_document_candidate", side_effect=handle_parent,
        ), mock.patch.object(
            fetch_pipeline, "_handle_pdf_candidate",
            return_value={"return": {"status": "stored"}, "attempt": {"outcome": "stored"}},
        ):
            result = fetch_service._fetch_frozen_candidate(
                {"id": "ref-replay-child"}, run_dir, {}, parent, 41,
                queue_persistence_hooks=hooks, stage="published",
            )

        self.assertEqual(result["status"], "stored")
        self.assertEqual(requests, [parent["url"], child["url"]])
        self.assertEqual(admitted, [[42]])
        self.assertEqual(frozen[0]["queue_index"], 1)
        self.assertEqual(
            [attempt["frozen_candidate_id"] for attempt in result["fetch_trace"]["execution"]["attempts"]],
            [41, 42],
        )

    def test_physical_429_keeps_frozen_candidate_deferred(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import process_queue

        candidate = self._candidate("https://cooldown.test/fulltext.pdf")
        trace = {"batches": [], "attempts": []}
        limiter = mock.Mock()
        limiter.cooldown_until.return_value = 125.0
        with mock.patch.object(
            fetch_pipeline, "_prefetch_batch",
            return_value=[{"candidate": candidate, "fetched": {
                "status": 429, "url": candidate["url"], "body": b"",
            }}],
        ), mock.patch.object(
            fetch_pipeline._hosts._host_limiter, "host_for_url", return_value="cooldown.test",
        ), mock.patch.object(
            fetch_pipeline._hosts, "_shared_host_limiter", return_value=limiter,
        ), mock.patch.object(fetch_pipeline.time, "monotonic", return_value=100.0):
            result = process_queue(
                ref={"id": "ref-429"}, run_dir=".", resolve_result={},
                queue=[candidate], seen={candidate["url"]}, tmp_path="unused.pdf",
                max_fetch_candidates=1, candidate_workers=1, deps=object(), trace=trace,
                replay_frozen_candidate_ids=[41],
            )

        self.assertEqual(result["status"], "rate_limit_deferred")
        self.assertEqual(result["deferred_until"], 125.0)
        self.assertEqual(trace["attempts"][0]["status"], 429)
        self.assertEqual(trace["attempts"][0]["reason_code"], "rate_limit_response")
        self.assertEqual(trace["attempts"][0]["frozen_candidate_id"], 41)

    def test_redirected_429_waits_for_the_host_that_answered(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import process_queue
        from core.fetch.transport.host_limiter import HostLimiter

        # The transport cools the redirect target that answered the 429.
        limiter = HostLimiter()
        limiter.cooldown_for_url("https://answering.test/summary", 30.0)
        candidate = self._candidate("http://requested.test/summary")
        with mock.patch.object(
            fetch_pipeline, "_prefetch_batch",
            return_value=[{"candidate": candidate, "fetched": {
                "status": 429, "url": "https://answering.test/summary", "body": b"",
            }}],
        ), mock.patch.object(
            fetch_pipeline._hosts, "_shared_host_limiter", return_value=limiter,
        ):
            result = process_queue(
                ref={"id": "ref-redirected-429"}, run_dir=".", resolve_result={},
                queue=[candidate], seen={candidate["url"]}, tmp_path="unused.pdf",
                max_fetch_candidates=1, candidate_workers=1, deps=object(),
                trace={"batches": [], "attempts": []},
                replay_frozen_candidate_ids=[41],
            )

        self.assertEqual(result["status"], "rate_limit_deferred")
        self.assertEqual(result["deferred_host"], "answering.test")
        self.assertEqual(result["deferred_until"], limiter.cooldown_until("answering.test"))

    def test_physical_429_keeps_expired_authoritative_deadline(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import process_queue

        candidate = self._candidate("https://cooldown.test/slow-batch.pdf")
        limiter = mock.Mock()
        # Another prefetched candidate may spend longer in parsing/OCR than the
        # server's wait. The positive limiter deadline still proves that the 429
        # established cooldown; the coordinator may re-admit it immediately.
        limiter.cooldown_until.return_value = 99.0
        with mock.patch.object(
            fetch_pipeline, "_prefetch_batch",
            return_value=[{"candidate": candidate, "fetched": {
                "status": 429, "url": candidate["url"], "body": b"",
            }}],
        ), mock.patch.object(
            fetch_pipeline._hosts._host_limiter, "host_for_url", return_value="cooldown.test",
        ), mock.patch.object(
            fetch_pipeline._hosts, "_shared_host_limiter", return_value=limiter,
        ), mock.patch.object(fetch_pipeline.time, "monotonic", return_value=100.0):
            result = process_queue(
                ref={"id": "ref-expired-429"}, run_dir=".", resolve_result={},
                queue=[candidate], seen={candidate["url"]}, tmp_path="unused.pdf",
                max_fetch_candidates=1, candidate_workers=1, deps=object(),
                trace={"batches": [], "attempts": []},
                replay_frozen_candidate_ids=[41],
            )

        self.assertEqual(result["status"], "rate_limit_deferred")
        self.assertEqual(result["deferred_until"], 99.0)

    def test_hook_on_matches_hook_off_queue_request_result_and_trace(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks, process_queue

        def run(hooks=None):
            queue = [
                self._candidate("https://example.test/a.pdf"),
                self._candidate("https://example.test/b.pdf"),
            ]
            original = [dict(candidate) for candidate in queue]
            requests, trace = [], {"batches": [], "attempts": []}
            with mock.patch.object(
                fetch_pipeline,
                "_prefetch_batch",
                side_effect=lambda _deps, batch, _workers: (
                    requests.extend(item["url"] for item in batch)
                    or [{"candidate": item, "fetched": {}} for item in batch]
                ),
            ), mock.patch.object(
                fetch_pipeline, "_handle_pdf_candidate",
                return_value={"return": None, "attempt": {"outcome": "download_failed"}},
            ):
                result = process_queue(
                    ref={"id": "ref-parity"}, run_dir=".", resolve_result={}, queue=queue,
                    seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                    max_fetch_candidates=20, candidate_workers=1, deps=object(), trace=trace,
                    **({"stage": "published", "persistence_hooks": hooks} if hooks else {}),
                )
            return requests, result, trace, queue, original

        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: list(range(1, len(records) + 1)),
            admit_batch=lambda _ids: None,
        )
        off = run()
        on = run(hooks)
        self.assertEqual(off[0], on[0])
        self.assertEqual(off[1], on[1])
        self.assertEqual(off[3], on[3])
        self.assertEqual(
            off[2],
            {**on[2], "attempts": [
                {key: value for key, value in attempt.items()
                 if key != "frozen_candidate_id"}
                for attempt in on[2]["attempts"]
            ]},
        )
        self.assertEqual(on[3], on[4])

    def test_successful_leader_does_not_prefetch_tail(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks

        queue = [
            self._candidate("https://example.test/a.pdf"),
            self._candidate("https://example.test/b.pdf"),
        ]
        requests, admitted, trace = [], [], {"batches": [], "attempts": []}
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: list(range(101, 101 + len(records))),
            admit_batch=lambda ids: admitted.append(list(ids)),
        )

        def prefetch(_deps, batch, _workers):
            requests.extend(item["url"] for item in batch)
            return [
                {
                    "candidate": item,
                    "fetched": {
                        "status": 200,
                        "url": item["url"],
                        "content_type": "application/pdf",
                    },
                }
                for item in batch
            ]

        with mock.patch.object(fetch_pipeline, "_prefetch_batch", side_effect=prefetch), mock.patch.object(
            fetch_pipeline,
            "_handle_pdf_candidate",
            return_value={"return": {"status": "full_text"}, "attempt": {"outcome": "full_text"}},
        ) as handle:
            result = fetch_pipeline.process_queue(
                ref={"id": "ref-prefetch-success"}, run_dir=".", resolve_result={}, queue=queue,
                seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                max_fetch_candidates=20, candidate_workers=2, deps=object(), trace=trace,
                stage="published", persistence_hooks=hooks,
            )

        self.assertEqual(result, {"status": "full_text"})
        self.assertEqual(requests, [queue[0]["url"]])
        self.assertEqual(admitted, [[101]])
        self.assertEqual(handle.call_count, 1)
        self.assertEqual(len(trace["attempts"]), 1)
        self.assertEqual(trace["attempts"][0]["frozen_candidate_id"], 101)
        self.assertNotIn("prefetched_not_processed", [item["outcome"] for item in trace["attempts"]])

    def test_deadline_after_leader_failure_does_not_admit_fallback(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks

        queue = [
            self._candidate("https://example.test/a.pdf"),
            self._candidate("https://example.test/b.pdf"),
        ]
        requests, admitted, trace = [], [], {"batches": [], "attempts": []}
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: list(range(201, 201 + len(records))),
            admit_batch=lambda ids: admitted.append(list(ids)),
        )

        def prefetch(_deps, batch, _workers):
            requests.extend(item["url"] for item in batch)
            return [
                {
                    "candidate": item,
                    "fetched": {
                        "status": 200,
                        "url": item["url"],
                        "content_type": "application/pdf",
                    },
                }
                for item in batch
            ]

        with mock.patch.object(fetch_pipeline, "_prefetch_batch", side_effect=prefetch), mock.patch.object(
            fetch_pipeline,
            "_handle_pdf_candidate",
            return_value={"return": None, "attempt": {"outcome": "download_failed"}},
        ) as handle, mock.patch.object(fetch_pipeline.time, "monotonic", side_effect=[0.0, 10.0]):
            fetch_pipeline.process_queue(
                ref={"id": "ref-prefetch-deadline"}, run_dir=".", resolve_result={}, queue=queue,
                seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                max_fetch_candidates=20, candidate_workers=2, deps=object(), trace=trace,
                deadline=1.0, stage="published", persistence_hooks=hooks,
            )

        self.assertEqual(requests, [queue[0]["url"]])
        self.assertEqual(admitted, [[201]])
        self.assertEqual(handle.call_count, 1)
        self.assertEqual(len(trace["attempts"]), 2)
        self.assertEqual([attempt["frozen_candidate_id"] for attempt in trace["attempts"]], [201, 202])
        self.assertEqual(trace["attempts"][1]["request"], "none")
        self.assertEqual(
            [attempt["outcome"] for attempt in trace["attempts"]],
            ["download_failed", "deadline_exceeded"],
        )
        self.assertEqual((trace["attempts"][1]["queue_index"], trace["attempts"][1]["batch_index"]), (1, 1))

    def test_leader_failure_prefetches_bounded_fallback_batch(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks

        queue = [self._candidate(f"https://example.test/{name}.pdf") for name in ("a", "b", "c", "d")]
        requests, admitted, frozen = [], [], []

        def freeze(_stage, records):
            frozen.extend(records)
            return list(range(301, 301 + len(records)))

        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=freeze,
            admit_batch=lambda ids: admitted.append(list(ids)),
        )

        def prefetch(_deps, batch, _workers):
            requests.append([item["url"] for item in batch])
            return [{"candidate": item, "fetched": {}} for item in batch]

        trace = {"batches": [], "attempts": []}
        with mock.patch.object(fetch_pipeline, "_prefetch_batch", side_effect=prefetch), mock.patch.object(
            fetch_pipeline,
            "_handle_pdf_candidate",
            side_effect=[
                {"return": None, "attempt": {"outcome": "download_failed"}},
                {"return": {"status": "full_text"}, "attempt": {"outcome": "full_text"}},
            ],
        ):
            result = fetch_pipeline.process_queue(
                ref={"id": "ref-leader-failure"}, run_dir=".", resolve_result={}, queue=queue,
                seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                max_fetch_candidates=20, candidate_workers=2, deps=object(),
                trace=trace, stage="published", persistence_hooks=hooks,
            )

        self.assertEqual(result, {"status": "full_text"})
        self.assertEqual(requests, [[queue[0]["url"]], [queue[1]["url"], queue[2]["url"]]])
        self.assertEqual(admitted, [[301], [302, 303]])
        self.assertEqual([record["batch_index"] for record in frozen], [0, 1, 1, 2])
        self.assertEqual(
            [attempt["outcome"] for attempt in trace["attempts"]],
            ["download_failed", "full_text", "prefetched_not_processed"],
        )
        self.assertEqual(
            (trace["attempts"][2]["queue_index"], trace["attempts"][2]["batch_index"]),
            (2, 1),
        )
        self.assertEqual(trace["attempts"][2]["frozen_candidate_id"], 303)

    def test_dynamic_tail_after_partial_fallback_starts_next_batch(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks

        queue = [self._candidate(f"https://example.test/{name}.pdf") for name in ("a", "b")]
        frozen, admitted, trace = [], [], {"batches": [], "attempts": []}
        next_id = [1]

        def freeze(_stage, records):
            frozen.append(records)
            ids = list(range(next_id[0], next_id[0] + len(records)))
            next_id[0] += len(records)
            return ids

        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=freeze,
            admit_batch=lambda ids: admitted.append(list(ids)),
        )
        requests = []

        def prefetch(_deps, batch, _workers):
            requests.append([item["url"] for item in batch])
            return [{"candidate": item, "fetched": {}} for item in batch]

        def append_after_partial_fallback(**kwargs):
            if kwargs["candidate"]["url"].endswith("/b.pdf"):
                kwargs["queue"].append(self._candidate("https://example.test/c.pdf"))
            return {"return": None, "attempt": {"outcome": "download_failed"}}

        with mock.patch.object(fetch_pipeline, "_prefetch_batch", side_effect=prefetch), mock.patch.object(
            fetch_pipeline, "_handle_pdf_candidate", side_effect=append_after_partial_fallback,
        ):
            fetch_pipeline.process_queue(
                ref={"id": "ref-partial-fallback"}, run_dir=".", resolve_result={}, queue=queue,
                seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                max_fetch_candidates=20, candidate_workers=3, deps=object(), trace=trace,
                stage="published", persistence_hooks=hooks,
            )

        self.assertEqual(requests, [["https://example.test/a.pdf"], ["https://example.test/b.pdf"], ["https://example.test/c.pdf"]])
        self.assertEqual(admitted, [[1], [2], [3]])
        self.assertEqual([record["batch_index"] for record in frozen[0]], [0, 1])
        self.assertEqual(frozen[1][0]["batch_index"], 2)
        self.assertEqual([batch["batch_index"] for batch in trace["batches"]], [0, 1, 2])

    @pytest.mark.usefixtures("unknown_work")
    def test_fetch_fulltext_forwards_closed_stage_labels_only_with_hook(self):
        from unittest import mock
        import shutil
        import core.fetch.service as fetch_mod
        from core.fetch.queue import FetchQueuePersistenceHooks

        run = tempfile.mkdtemp(dir=os.getcwd())
        ref = {"id": "ref-stages", "doi": "10.1/stages", "raw_entry": "citation"}
        published = self._candidate("https://example.test/published.pdf")
        alternate = self._candidate("https://example.test/alternate.pdf")
        preprint = self._candidate("https://example.test/preprint.pdf")
        perma = self._candidate("https://example.test/perma.pdf")
        wayback = self._candidate("https://example.test/wayback.pdf")
        labels, discovery = [], []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: list(range(1, len(records) + 1)),
            admit_batch=lambda _ids: None,
        )

        def fake_process_queue(**kwargs):
            labels.append(kwargs.get("stage"))
            return {"status": "download_error", "method": "test", "failures": []}

        try:
            with mock.patch.object(fetch_mod, "fetch_provider_status_rows", return_value=[]), mock.patch.object(
                fetch_mod, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", side_effect=lambda *_: discovery.append("provider") or []
            ), mock.patch.object(
                fetch_mod, "_candidate_specs", return_value=[published, alternate]
            ), mock.patch.object(
                fetch_mod, "_split_oa_fallback_specs", return_value=([published], [alternate])
            ), mock.patch.object(
                fetch_mod, "_oa_alternate_queue", return_value=[alternate]
            ), mock.patch.object(
                fetch_mod, "_preprint_resolver_specs", return_value=[preprint]
            ), mock.patch.object(fetch_mod._perma, "enabled", return_value=True), mock.patch.object(
                fetch_mod._perma, "build_candidates", side_effect=lambda *_args, **_kwargs: discovery.append("perma") or [perma]
            ), mock.patch.object(fetch_mod._wayback, "enabled", return_value=True), mock.patch.object(
                fetch_mod._wayback, "result_hit_access_wall", return_value=True
            ), mock.patch.object(fetch_mod._wayback, "soft_dead_link_original_url", return_value=None), mock.patch.object(
                fetch_mod._wayback, "build_candidates", side_effect=lambda *_args, **_kwargs: discovery.append("wayback") or [wayback]
            ), mock.patch.object(fetch_mod._fetch_pipeline, "process_queue", side_effect=fake_process_queue):
                fetch_mod.fetch_fulltext(
                    ref, run, {"status": "resolved", "oa_status": "open", "fulltext_exists": True},
                    queue_persistence_hooks=hooks,
                )
        finally:
            shutil.rmtree(run, ignore_errors=True)
        self.assertEqual(labels, ["published", "oa_alternate", "preprint", "perma", "wayback"])
        self.assertEqual(discovery, ["provider", "perma", "wayback"])

    def test_internet_archive_item_stores_before_wayback(self):
        from unittest import mock
        import shutil
        import core.fetch.service as fetch_mod
        from core.fetch.queue import FetchQueuePersistenceHooks

        run = tempfile.mkdtemp(dir=os.getcwd())
        ref = {"id": "ref-archive-item", "doi": "10.1/stages", "raw_entry": "citation"}
        published = self._candidate("https://example.test/published.pdf")
        item = self._candidate("https://archive.org/download/item/article.pdf")
        item.update({"method": "internet_archive_item", "fallback_stage": "internet_archive_item"})
        labels, discovery = [], []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: list(range(1, len(records) + 1)),
            admit_batch=lambda _ids: None,
        )

        def process(**kwargs):
            labels.append(kwargs["stage"])
            return {"status": "stored" if kwargs["stage"] == "internet_archive_item" else "download_error", "failures": []}

        try:
            with mock.patch.object(fetch_mod, "fetch_provider_status_rows", return_value=[]), mock.patch.object(
                fetch_mod, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(fetch_mod, "_provider_candidate_rows", return_value=[]), mock.patch.object(
                fetch_mod, "_candidate_specs", return_value=[published]
            ), mock.patch.object(fetch_mod, "_split_oa_fallback_specs", return_value=([published], [])
            ), mock.patch.object(fetch_mod, "_oa_alternate_queue", return_value=[]), mock.patch.object(
                fetch_mod, "_preprint_resolver_specs", return_value=[]
            ), mock.patch.object(fetch_mod._perma, "enabled", return_value=False), mock.patch.object(
                fetch_mod._internet_archive_items, "build_candidates", side_effect=lambda *_a, **_k: discovery.append("internet_archive_item") or [item]
            ), mock.patch.object(fetch_mod._wayback, "enabled", return_value=True), mock.patch.object(
                fetch_mod._wayback, "result_hit_access_wall", return_value=True
            ), mock.patch.object(fetch_mod._wayback, "build_candidates", side_effect=AssertionError("Wayback must not run after item store")), mock.patch.object(
                fetch_mod._fetch_pipeline, "process_queue", side_effect=process
            ):
                result = fetch_mod.fetch_fulltext(
                    ref, run, {"status": "resolved", "oa_status": "open", "fulltext_exists": True},
                    queue_persistence_hooks=hooks,
                )
        finally:
            shutil.rmtree(run, ignore_errors=True)
        self.assertEqual(result["status"], "stored")
        self.assertEqual(labels, ["published", "internet_archive_item"])
        self.assertEqual(discovery, ["internet_archive_item"])

    def test_presend_deferred_stage_keeps_same_host_alternate_eligible(self):
        from unittest import mock
        import shutil
        import core.fetch.service as fetch_mod
        from core.fetch.queue import FetchQueuePersistenceHooks

        run = tempfile.mkdtemp(dir=os.getcwd())
        ref = {"id": "ref-deferred-stages", "doi": "10.1/stages", "raw_entry": "citation"}
        published = self._candidate("https://example.test/published.pdf")
        alternate = self._candidate("https://example.test/alternate.pdf")
        preprint = self._candidate("https://example.test/preprint.pdf")
        labels = []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: list(range(1, len(records) + 1)),
            admit_batch=lambda _ids: None,
        )

        def deferred_then_stored(**kwargs):
            stage = kwargs.get("stage")
            labels.append(stage)
            if stage == "preprint":
                return {"status": "stored", "method": "test"}
            for candidate in kwargs["queue"]:
                kwargs["trace"]["attempts"].append({
                    "url": candidate["url"],
                    "outcome": "rate_limit_deferred",
                    "reason_code": "host_cooldown",
                    "request": "none",
                })
            return {
                "status": "rate_limit_deferred", "method": "test",
                "deferred_host": "example.test", "deferred_until": time.monotonic() + 1,
            }

        try:
            with mock.patch.object(fetch_mod, "fetch_provider_status_rows", return_value=[]), mock.patch.object(
                fetch_mod, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_candidate_specs", return_value=[published, alternate]
            ), mock.patch.object(
                fetch_mod, "_split_oa_fallback_specs", return_value=([published], [alternate])
            ), mock.patch.object(
                fetch_mod, "_preprint_resolver_specs", return_value=[preprint]
            ), mock.patch.object(fetch_mod._fetch_pipeline, "process_queue", side_effect=deferred_then_stored):
                result = fetch_mod.fetch_fulltext(
                    ref, run, {"status": "resolved", "oa_status": "open", "fulltext_exists": True},
                    queue_persistence_hooks=hooks,
                )
        finally:
            shutil.rmtree(run, ignore_errors=True)
        self.assertEqual(result["status"], "stored")
        self.assertEqual(labels, ["published", "oa_alternate", "preprint"])

    @pytest.mark.usefixtures("unknown_work")
    def test_all_deferred_stages_return_earliest_defer_with_deadline(self):
        from unittest import mock
        import shutil
        import core.fetch.service as fetch_mod
        from core.fetch.queue import FetchQueuePersistenceHooks

        run = tempfile.mkdtemp(dir=os.getcwd())
        ref = {"id": "ref-all-deferred", "doi": "10.1/deferred", "raw_entry": "citation"}
        published = self._candidate("https://first.test/published.pdf")
        preprint = self._candidate("https://second.test/preprint.pdf")
        labels = []
        hooks = FetchQueuePersistenceHooks(
            freeze_stage_segment=lambda _stage, records: list(range(1, len(records) + 1)),
            admit_batch=lambda _ids: None,
        )

        def deferred_queue(**kwargs):
            stage = kwargs.get("stage")
            labels.append(stage)
            return {
                "status": "rate_limit_deferred", "method": stage,
                "deferred_host": "first.test" if stage == "published" else "second.test",
                "deferred_until": 200.0 if stage == "published" else 100.0,
                "failures": [{"stage": stage}],
            }

        try:
            with mock.patch.object(fetch_mod, "fetch_provider_status_rows", return_value=[]), mock.patch.object(
                fetch_mod, "_provider_direct_text_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", return_value=[]
            ), mock.patch.object(
                fetch_mod, "_candidate_specs", return_value=[published]
            ), mock.patch.object(
                fetch_mod, "_split_oa_fallback_specs", return_value=([published], [])
            ), mock.patch.object(
                fetch_mod, "_preprint_resolver_specs", return_value=[preprint]
            ), mock.patch.object(fetch_mod._fetch_pipeline, "process_queue", side_effect=deferred_queue):
                result = fetch_mod.fetch_fulltext(
                    ref, run, {"status": "resolved", "oa_status": "open", "fulltext_exists": True},
                    queue_persistence_hooks=hooks,
                )
        finally:
            shutil.rmtree(run, ignore_errors=True)

        self.assertEqual(labels, ["published", "preprint"])
        self.assertEqual(result["status"], "rate_limit_deferred")
        self.assertEqual(result["method"], "preprint")
        self.assertEqual(result["deferred_host"], "second.test")
        self.assertEqual(result["deferred_until"], 100.0)
        self.assertEqual(result["failures"], [{"stage": "published"}, {"stage": "preprint"}])
        self.assertIsInstance(result["fetch_deadline"], float)

    def test_invalid_ids_fail_closed_before_http(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.queue import FetchQueuePersistenceHooks

        for ids in ([], [1, 1], ["1"], [True], [0], [[1]]):
            with self.subTest(ids=ids):
                hooks = FetchQueuePersistenceHooks(
                    freeze_stage_segment=lambda _stage, _records, ids=ids: ids,
                    admit_batch=lambda _ids: None,
                )
                with mock.patch.object(fetch_pipeline, "_prefetch_batch", side_effect=AssertionError("request sent")):
                    with self.assertRaises(ValueError):
                        self._process([self._candidate("https://example.test/a.pdf")], hooks)


class TestFetchCooldownDeferral(unittest.TestCase):
    def test_cooled_leader_allows_ready_fallback_to_store(self):
        from core.fetch import queue as fetch_pipeline
        from core.fetch.transport.http import FetchAdmissionDeferred
        from unittest import mock

        calls = []
        queue = [
            {"method": "leader", "url": "https://cooldown.test/leader.pdf", "kind": "pdf"},
            {"method": "fallback", "url": "https://ready.test/fallback.pdf", "kind": "pdf"},
        ]

        class Deps:
            candidate_headers = None
            def fetch_url(self, url, **_kwargs):
                calls.append(url)
                if "cooldown.test" in url:
                    raise FetchAdmissionDeferred("cooldown.test", 30)
                return {"status": 200, "url": url, "content_type": "application/pdf"}

        trace = {"batches": [], "attempts": []}
        with mock.patch.object(
            fetch_pipeline, "_handle_pdf_candidate",
            return_value={"return": {"status": "stored", "method": "fallback"}, "attempt": {"outcome": "stored"}},
        ):
            result = fetch_pipeline.process_queue(
                ref={"id": "ref-deferred"}, run_dir=".", resolve_result={}, queue=queue,
                seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                max_fetch_candidates=2, candidate_workers=2, deps=Deps(), trace=trace,
            )

        self.assertEqual(calls, [queue[0]["url"], queue[1]["url"]])
        self.assertEqual(result["status"], "stored")
        self.assertEqual([row["outcome"] for row in trace["attempts"]], ["rate_limit_deferred", "stored"])
        self.assertEqual(trace["attempts"][0]["request"], "none")

    def test_no_success_returns_earliest_cooldown_defer(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline
        from core.fetch.transport import http as fetch_http
        from core.fetch.transport.http import FetchAdmissionDeferred

        queue = [
            {"method": "first", "url": "https://first.test/a.pdf", "kind": "pdf"},
            {"method": "second", "url": "https://second.test/b.pdf", "kind": "pdf"},
        ]

        class Deps:
            candidate_headers = None
            def fetch_url(self, url, **_kwargs):
                if "first.test" in url:
                    raise FetchAdmissionDeferred("first.test", 60)
                raise FetchAdmissionDeferred("second.test", 30)

        trace = {"batches": [], "attempts": []}
        with mock.patch.object(fetch_http.time, "monotonic", return_value=100.0):
            result = fetch_pipeline.process_queue(
                ref={"id": "ref-two-defers"}, run_dir=".", resolve_result={}, queue=queue,
                seen={candidate["url"] for candidate in queue}, tmp_path="unused.pdf",
                max_fetch_candidates=2, candidate_workers=2, deps=Deps(), trace=trace,
            )

        self.assertEqual(result["status"], "rate_limit_deferred")
        self.assertEqual(result["method"], "second")
        self.assertEqual(result["deferred_host"], "second.test")
        self.assertEqual(result["deferred_until"], 130.0)
        self.assertEqual([row["outcome"] for row in trace["attempts"]], ["rate_limit_deferred", "rate_limit_deferred"])

    def test_invalid_cooldown_defer_fails_closed(self):
        from unittest import mock
        from core.fetch import queue as fetch_pipeline

        queue = [{"method": "bad", "url": "https://bad.test/a.pdf", "kind": "pdf"}]
        with mock.patch.object(
            fetch_pipeline,
            "_prefetch_batch",
            return_value=[{
                "candidate": queue[0],
                "fetched": {"fetch_deferred": True, "deferred_host": "bad.test", "deferred_until": "later"},
            }],
        ):
            with self.assertRaisesRegex(ValueError, "invalid fetch candidate admission deferral"):
                fetch_pipeline.process_queue(
                    ref={"id": "ref-invalid-defer"}, run_dir=".", resolve_result={}, queue=queue,
                    seen={queue[0]["url"]}, tmp_path="unused.pdf", max_fetch_candidates=1,
                    candidate_workers=1, deps=object(), trace={"batches": [], "attempts": []},
                )

    def test_active_cooldown_declines_before_admission(self):
        from core.fetch.transport import http
        from core.fetch.transport.host_limiter import HostLimiter, HostRate

        limiter = HostLimiter(
            rules={"cooldown.test": HostRate.per_second(1)},
            time_fn=lambda: 10.0,
            sleep_fn=lambda _seconds: self.fail("cooldown must not sleep a Fetch worker"),
        )
        limiter.cooldown("cooldown.test", 30)
        with self.assertRaises(http.FetchAdmissionDeferred):
            http._acquire_for_fetch(limiter, "https://cooldown.test/document")
        self.assertEqual(limiter._states["cooldown.test"].last_admission_token, 0)

    def test_active_cooldown_overrides_unlimited_fetch_rate(self):
        from core.fetch.transport import http
        from core.fetch.transport.host_limiter import HostLimiter, HostRate

        limiter = HostLimiter(
            rules={"cooldown.test": HostRate.per_second(0)}, time_fn=lambda: 10.0,
            sleep_fn=lambda _seconds: self.fail("cooldown must not sleep a Fetch worker"),
        )
        limiter.cooldown("cooldown.test", 30)
        with self.assertRaises(http.FetchAdmissionDeferred):
            http._acquire_for_fetch(limiter, "https://cooldown.test/document")

    def test_fetch_admission_keeps_normal_cookie_pacing_available(self):
        from core.fetch.transport.host_limiter import HostLimiter, HostRate

        now = [10.0]
        sleeps = []
        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += seconds
        limiter = HostLimiter(
            rules={"cookie.test": HostRate.per_second(1)},
            time_fn=lambda: now[0], sleep_fn=sleep,
        )
        self.assertEqual(limiter.acquire_for_fetch_url("https://cookie.test/"), 1)
        self.assertEqual(limiter.acquire_for_fetch_url("https://cookie.test/article"), 2)
        self.assertEqual(sleeps, [1.0])

    def test_concurrent_identical_defer_uses_one_admission_attempt(self):
        from core.fetch.storage.fetch_cache import FetchRunContext
        from core.fetch.transport.http import FetchAdmissionDeferred

        context = FetchRunContext()
        calls = [0]
        started = threading.Event()
        release = threading.Event()
        def fetch(_url, **_kwargs):
            calls[0] += 1
            started.set()
            release.wait(timeout=2)
            raise FetchAdmissionDeferred("cooldown.test", 30)
        def request(wait_for_leader=False):
            if wait_for_leader:
                started.wait(timeout=2)
            with self.assertRaises(FetchAdmissionDeferred):
                context.cached_fetch(fetch, "https://cooldown.test/document")

        with ThreadPoolExecutor(max_workers=2) as pool:
            leader = pool.submit(request)
            follower = pool.submit(request, True)
            started.wait(timeout=2)
            release.set()
            leader.result()
            follower.result()
        self.assertEqual(calls, [1])

    def test_provider_row_records_fetch_admission_defer(self):
        from core.fetch.transport.http import FetchAdmissionDeferred
        from core.resolve.providers import _provider_row

        class Provider:
            NAME = "deferred-provider"
            @staticmethod
            def candidate_items(**_kwargs):
                raise FetchAdmissionDeferred("cooldown.test", 30)

        row = _provider_row(Provider, "candidate_items", {})
        self.assertEqual(row["status"], "rate_limit_deferred")
        self.assertEqual(row["deferred_host"], "cooldown.test")
        self.assertIsInstance(row["deferred_until"], float)

    def test_provider_row_records_defer_caught_inside_provider(self):
        from core.fetch.transport.http import FetchAdmissionDeferred
        from core.resolve import http as resolve_http
        from core.resolve.providers import _provider_row

        class Provider:
            NAME = "deferred-provider"
            @staticmethod
            def candidate_items(*, get_fn, **_kwargs):
                try:
                    get_fn("https://cooldown.test/api")
                except Exception:
                    return []

        def deferred_callback(_url):
            exc = FetchAdmissionDeferred("cooldown.test", 30)
            resolve_http._record_provider_failure(exc)
            raise exc

        row = _provider_row(Provider, "candidate_items", {"get_fn": deferred_callback})
        self.assertEqual(row["status"], "rate_limit_deferred")
        self.assertEqual(row["deferred_host"], "cooldown.test")

    def test_provider_row_records_defer_caught_in_provider_child_thread(self):
        from core.fetch.transport.http import FetchAdmissionDeferred
        from core.resolve.providers import _provider_row

        class Callback:
            def __init__(self):
                self.deferred = None
                self.lock = threading.Lock()
            def __call__(self, _url):
                exc = FetchAdmissionDeferred("cooldown.test", 30)
                with self.lock:
                    self.deferred = exc
                raise exc
            def fetch_admission_deferred(self):
                with self.lock:
                    return self.deferred

        class Provider:
            NAME = "threaded-deferred-provider"
            @staticmethod
            def candidate_items(*, get_fn, **_kwargs):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(get_fn, "https://cooldown.test/api")
                    try:
                        future.result()
                    except Exception:
                        return []

        row = _provider_row(Provider, "candidate_items", {"get_fn": Callback()})
        self.assertEqual(row["status"], "rate_limit_deferred")
        self.assertEqual(row["deferred_host"], "cooldown.test")

    def test_provider_defer_does_not_discard_ready_provider_or_plan(self):
        from unittest import mock
        import core.fetch.service as fetch_mod
        from core.fetch.transport.http import FetchAdmissionDeferred
        from core.resolve.providers import _collect_provider_rows

        class CooledProvider:
            NAME = "cooled"

            @staticmethod
            def candidate_items(*, get_fn, **_kwargs):
                try:
                    get_fn("https://cooldown.test/api")
                except FetchAdmissionDeferred:
                    return []

        class ReadyProvider:
            NAME = "ready"

            @staticmethod
            def candidate_items(**_kwargs):
                return [{"method": "ready", "url": "https://ready.test/document.pdf", "kind": "pdf"}]

        rows = None
        for workers in ("1", "2"):
            with self.subTest(workers=workers):
                callback = fetch_mod._provider_get_fn()
                with mock.patch(
                    "core.fetch.candidates._provider_get",
                    side_effect=FetchAdmissionDeferred("cooldown.test", 30),
                ):
                    rows = _collect_provider_rows(
                        [CooledProvider, ReadyProvider],
                        "candidate_items",
                        {"get_fn": callback},
                        {"CITATION_VERIFIER_FETCH_PROVIDER_WORKERS": workers},
                    )
                self.assertEqual(rows[0]["status"], "rate_limit_deferred")
                self.assertEqual(
                    rows[1]["items"][0]["url"],
                    "https://ready.test/document.pdf",
                )

        run = tempfile.mkdtemp()
        os.makedirs(os.path.join(run, "sources"), exist_ok=True)
        ref = {"id": "provider-defer", "ref_number": 1, "doi": "10.1/provider-defer"}
        resolve_result = {"status": "resolved", "fulltext_exists": True}
        try:
            with mock.patch.object(fetch_mod, "_provider_direct_text_rows", return_value=[]), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", return_value=rows
            ), mock.patch.object(
                fetch_mod._fetch_pipeline, "process_queue", return_value={"status": "stored", "method": "ready"}
            ) as process_queue:
                result = fetch_mod.fetch_fulltext(ref, run, resolve_result)
        finally:
            import shutil
            shutil.rmtree(run, ignore_errors=True)

        self.assertEqual(result["status"], "stored")
        self.assertTrue(process_queue.called)
        queue = process_queue.call_args.kwargs["queue"]
        self.assertIn("https://ready.test/document.pdf", [item["url"] for item in queue])

    def test_all_deferred_provider_discovery_returns_typed_deferral(self):
        from unittest import mock
        import core.fetch.service as fetch_mod
        from core.fetch.transport.http import FetchAdmissionDeferred
        from core.resolve.providers import _deferred_row

        run = tempfile.mkdtemp()
        os.makedirs(os.path.join(run, "sources"), exist_ok=True)
        try:
            with mock.patch.object(fetch_mod, "_provider_direct_text_rows", return_value=[]), mock.patch.object(
                fetch_mod, "_provider_candidate_rows", return_value=[
                    _deferred_row("cooled", FetchAdmissionDeferred("cooldown.test", 0))
                ]
            ):
                result = fetch_mod.fetch_fulltext(
                    {"id": "all-deferred", "ref_number": 1}, run,
                    {"status": "resolved", "fulltext_exists": True},
                )
        finally:
            import shutil
            shutil.rmtree(run, ignore_errors=True)

        self.assertEqual(result["status"], "rate_limit_deferred")
        self.assertEqual(result["deferred_host"], "cooldown.test")
        attempt = result["fetch_trace"]["execution"]["attempts"][0]
        self.assertEqual(attempt["outcome"], "rate_limit_deferred")
        self.assertEqual(attempt["request"], "none")
        self.assertEqual(attempt["method"], "cooled")
        self.assertEqual(attempt["url"], "https://cooldown.test/")

    def test_landing_provider_defer_keeps_ready_candidate_and_stored_wins(self):
        from unittest import mock
        import core.fetch.service as fetch_mod
        from core.fetch import queue as fetch_pipeline
        from core.fetch.transport.http import FetchAdmissionDeferred

        class Items(list):
            pass

        def run(items):
            queue = [{"method": "landing", "url": "https://landing.test/article", "kind": "landing"}]
            trace = {"batches": [], "attempts": []}

            def prefetch(_deps, batch, _workers):
                return [{"candidate": candidate, "fetched": {"status": 200}} for candidate in batch]

            def handle_landing(*, queue, seen, **_kwargs):
                deferred = fetch_mod._enqueue_landing_candidates(
                    queue, seen, "https://landing.test/article", "<html></html>", {},
                )
                return {
                    "return": None,
                    "attempt": {"outcome": "landing_no_store"},
                    "landing_deferred": deferred,
                }

            with mock.patch.object(fetch_mod._provider_registry, "landing_items", return_value=items), mock.patch.object(
                fetch_pipeline, "_prefetch_batch", side_effect=prefetch
            ), mock.patch.object(
                fetch_pipeline, "_handle_document_candidate", side_effect=handle_landing
            ), mock.patch.object(
                fetch_pipeline, "_handle_pdf_candidate",
                return_value={"return": {"status": "stored", "method": "ready"}, "attempt": {"outcome": "stored"}},
            ):
                return fetch_pipeline.process_queue(
                    ref={"id": "landing-defer"}, run_dir=".", resolve_result={}, queue=queue,
                    seen={queue[0]["url"]}, tmp_path="unused.pdf", max_fetch_candidates=2,
                    candidate_workers=1, deps=object(), trace=trace,
                )

        deferred = FetchAdmissionDeferred("cooldown.test", 30)
        ready_and_deferred = Items([
            {"method": "ready", "url": "https://ready.test/document.pdf", "kind": "pdf"},
        ])
        ready_and_deferred.fetch_admission_deferred = deferred
        self.assertEqual(run(ready_and_deferred)["status"], "stored")

        only_deferred = Items()
        only_deferred.fetch_admission_deferred = FetchAdmissionDeferred("cooldown.test", 30)
        result = run(only_deferred)
        self.assertEqual(result["status"], "rate_limit_deferred")
        self.assertEqual(result["deferred_host"], "cooldown.test")

    def test_defer_trace_persists_without_internal_scheduler_fields(self):
        from core.app.runtime.fetch_audit import _record_fetch_attempts
        from core.infra.db import RunRepository

        run = tempfile.mkdtemp(dir=os.getcwd())
        try:
            repo = RunRepository.create(
                run, run_id="run-deferred", input_path="input.pdf", input_sha256="abc",
                accuracy="standard", style=None, model_id=None, http_profile="default",
                challenge_mode="off", fixture_fingerprint="fixture",
            )
            repo.replace_parse_payload(
                claims=[], references=[{"id": "r1", "raw_entry": "Example"}], citations=[]
            )
            repo.close()
            fetched = {
                "status": "rate_limit_deferred",
                "fetch_trace": {"execution": {"attempts": [{
                    "queue_index": 0, "batch_index": 0, "method": "test",
                    "url": "https://cooldown.test/document", "kind": "document",
                    "outcome": "rate_limit_deferred", "request": "none",
                    "reason_code": "host_cooldown",
                    "reason": "host cooldown deferred cooldown.test not-before 123",
                }]}},
            }
            _record_fetch_attempts(run, "r1", fetched)
            repo = RunRepository.open(run)
            try:
                row = repo.list_fetch_attempts("r1")[0]
            finally:
                repo.close()
            self.assertEqual(row["outcome"], "rate_limit_deferred")
            self.assertEqual(row["trace"]["request"], "none")
            self.assertNotIn("deferred_until", row["trace"])
        finally:
            import shutil
            shutil.rmtree(run, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
