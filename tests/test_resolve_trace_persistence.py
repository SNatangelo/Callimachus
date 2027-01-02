#!/usr/bin/env python3
# tests/test_resolve_trace_persistence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Phase 5 tests for persisted resolution traces."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from core.infra.db import RunRepository
from core.resolve import service as resolve_service
from tests._bootstrap import offline_doi_authority


def _trace_fixture() -> list[dict]:
    return [
        {
            "stage": "declared_present",
            "outcome": "present",
            "detail": {
                "class_": "global",
                "is_strong": True,
                "scheme": "doi",
                "value": "10.1000/example",
            },
            "at": "stage_01",
        },
        {
            "stage": "declared_cache_lookup",
            "outcome": "not_checked",
            "detail": {"reason": "resolver has no declared-identity cache gate"},
            "at": "stage_02",
        },
        {
            "stage": "declared_validation",
            "outcome": "failed",
            "detail": {"status": "not_found", "via": "crossref"},
            "at": "stage_03",
        },
        {
            "stage": "weak_aggregation",
            "outcome": "declared_identifier_failed",
            "detail": {
                "status": "not_found",
                "reference_status_tag": "searched_not_found",
                "fabrication_risk": "low",
            },
            "at": "stage_04",
        },
        {
            "stage": "retraction_check",
            "outcome": "unknown",
            "detail": {"checked_via": "none", "retracted": False, "registry_available": False, "registry_reinstated": False},
            "at": "stage_05",
        },
        {
            "stage": "final_resolution",
            "outcome": "declared_identifier_failed",
            "detail": {"status": "not_found", "via": "crossref", "attempt_count": 1},
            "at": "stage_06",
        },
    ]


def _retracted_trace(**overrides) -> list[dict]:
    """The fixture trace with a retracted work's retraction stage."""
    trace = _trace_fixture()
    stage = next(row for row in trace if row["stage"] == "retraction_check")
    stage["outcome"] = "retracted"
    stage["detail"] = {
        "checked_via": "authority_metadata", "retracted": True,
        "registry_available": True, "registry_reinstated": True, **overrides,
    }
    return trace


class ResolveTracePersistenceTests(unittest.TestCase):
    def _make_repo(self, run_dir: str) -> RunRepository:
        repo = RunRepository.create(
            run_dir,
            run_id="run-resolve-trace",
            input_path="C:\\paper.pdf",
            input_sha256="abc123",
            accuracy="standard",
            style="vancouver",
            model_id=None,
            http_profile="default",
            challenge_mode="off",
            fixture_fingerprint="fixture-1",
        )
        repo.replace_parse_payload(
            claims=[{"id": "c1", "sentence": "Claim [1]."}],
            references=[{
                "id": "r1",
                "ref_number": 1,
                "raw_entry": "Smith. Example paper. 2020.",
                "title": "Example paper",
                "doi": "10.1000/example",
                "source_type": "article",
            }],
            citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
        )
        return repo

    def test_record_resolution_trace_roundtrips_queryable_sections(self):
        trace = _trace_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            try:
                repo.upsert_resolve_result(
                    "r1",
                    {
                        "ref_id": "r1",
                        "status": "not_found",
                        "via": "crossref",
                        "matched_title": "Example paper",
                        "retracted": False,
                        "fulltext_exists": "unknown",
                        "oa_status": "unknown",
                        "attempts": [{"via": "crossref", "status": "not_found"}],
                    },
                )
                sections = repo.record_resolution_trace("r1", trace)
                result = repo.get_resolve_result("r1")
                exported = repo.resolve_payload_map()["r1"]
            finally:
                repo.close()

        self.assertIsNotNone(result)
        self.assertEqual(result.trace, trace)
        self.assertEqual(sections["trace"], trace)
        self.assertEqual(
            [row["stage"] for row in sections["resolver_attempts"]],
            ["declared_present", "declared_cache_lookup", "final_resolution"],
        )
        self.assertEqual(
            [row["stage"] for row in sections["identifier_validations"]],
            ["declared_validation"],
        )
        self.assertEqual(
            [row["stage"] for row in sections["retraction_checks"]],
            ["retraction_check"],
        )
        self.assertEqual(
            [row["stage"] for row in sections["weak_corroboration_events"]],
            ["weak_aggregation"],
        )
        self.assertEqual(exported["trace"][2]["stage"], "declared_validation")
        self.assertEqual(exported["retraction_checks"][0]["outcome"], "unknown")

    def test_provider_diagnostics_persist_with_resolver_attempt_audit_data(self):
        diagnostic = {
            "via": "openalex_search",
            "status": "unresolved",
            "reason": "HTTP 429",
            "error_type": "rate_limit",
            "error_reason": "rate_limit (HTTP 429)",
            "retryable": True,
            "http_status": 429,
        }
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            try:
                repo.upsert_resolve_result("r1", {
                    "ref_id": "r1", "status": "unresolved", "via": "openalex_search",
                    "attempts": [diagnostic],
                })
                result = repo.get_resolve_result("r1")
                exported = repo.resolve_payload_map()["r1"]
            finally:
                repo.close()

        self.assertEqual(result.attempts[0]["error_type"], "rate_limit")
        self.assertEqual(result.attempts[0]["http_status"], 429)
        self.assertTrue(exported["attempts"][0]["retryable"])

    def test_registry_facts_round_trip_through_the_run_database(self):
        for available, reinstated in ((True, True), (True, False), (False, False)):
            trace = _retracted_trace(
                registry_available=available, registry_reinstated=reinstated,
            )
            with tempfile.TemporaryDirectory() as tmp:
                repo = self._make_repo(tmp)
                try:
                    repo.upsert_resolve_result("r1", {
                        "ref_id": "r1", "status": "not_found", "via": "crossref",
                        "matched_title": "Example paper", "retracted": False,
                        "fulltext_exists": "unknown", "oa_status": "unknown",
                        "attempts": [{"via": "crossref", "status": "not_found"}],
                    })
                    repo.record_resolution_trace("r1", trace)
                    stored = repo.get_resolve_result("r1").trace
                    checks = repo.list_retraction_checks("r1")
                finally:
                    repo.close()
            self.assertEqual(stored, trace)
            self.assertEqual(checks[0]["detail"]["registry_available"], available)
            self.assertEqual(checks[0]["detail"]["registry_reinstated"], reinstated)
            self.assertIs(type(checks[0]["detail"]["registry_available"]), bool)

    def test_reinstatement_without_a_retracted_work_is_refused(self):
        trace = _trace_fixture()
        stage = next(row for row in trace if row["stage"] == "retraction_check")
        stage["detail"] = {
            "checked_via": "authority_metadata", "retracted": False,
            "registry_available": True, "registry_reinstated": True,
        }
        stage["outcome"] = "not_retracted"
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            try:
                repo.upsert_resolve_result("r1", {
                    "ref_id": "r1", "status": "not_found", "via": "crossref",
                    "matched_title": "Example paper", "retracted": False,
                    "fulltext_exists": "unknown", "oa_status": "unknown",
                    "attempts": [{"via": "crossref", "status": "not_found"}],
                })
                with self.assertRaisesRegex(ValueError, "reinstatement"):
                    repo.record_resolution_trace("r1", trace)
            finally:
                repo.close()

    def test_registry_facts_must_be_present_and_boolean(self):
        from core.infra.db.resolve_trace_storage import validate_resolution_trace

        for bad in (1, 0, "true", None):
            for key in ("registry_available", "registry_reinstated"):
                with self.assertRaises(ValueError, msg=(key, bad)):
                    validate_resolution_trace(_retracted_trace(**{key: bad}))
        trace = _retracted_trace()
        del next(r for r in trace if r["stage"] == "retraction_check")["detail"]["registry_available"]
        with self.assertRaisesRegex(ValueError, "detail shape"):
            validate_resolution_trace(trace)

    def test_schema_refuses_a_reinstatement_on_a_work_that_is_not_retracted(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            try:
                repo.upsert_resolve_result("r1", {
                    "ref_id": "r1", "status": "not_found", "via": "crossref",
                    "matched_title": "Example paper", "retracted": False,
                    "fulltext_exists": "unknown", "oa_status": "unknown",
                    "attempts": [{"via": "crossref", "status": "not_found"}],
                })
                repo.record_resolution_trace("r1", _trace_fixture())
                order = repo._conn.execute(
                    "SELECT stage_order FROM resolve_trace_stages "
                    "WHERE ref_id='r1' AND stage='retraction_check'"
                ).fetchone()[0]
                repo._conn.execute("DELETE FROM resolve_trace_retraction_details WHERE ref_id='r1'")
                for values in ((0, 1, 1), (0, 2, 0), (2, 1, 0)):
                    with self.assertRaises(sqlite3.IntegrityError):
                        repo._conn.execute(
                            "INSERT INTO resolve_trace_retraction_details("
                            "ref_id,stage_order,checked_via,retracted,registry_available,"
                            "registry_reinstated) VALUES('r1',?,'none',?,?,?)",
                            (order, *values),
                        )
                repo._conn.execute(
                    "INSERT INTO resolve_trace_retraction_details("
                    "ref_id,stage_order,checked_via,retracted,registry_available,"
                    "registry_reinstated) VALUES('r1',?,'none',1,1,1)", (order,),
                )
            finally:
                repo.close()

    def test_phase_resolve_persists_trace_without_db_arg_to_resolve(self):
        from core.app import run as driver

        trace = _trace_fixture()
        calls: list[dict] = []
        resolution = {
            "ref_id": "r1",
            "status": "not_found",
            "via": "crossref",
            "matched_title": "Example paper",
            "retracted": False,
            "fulltext_exists": "unknown",
            "oa_status": "unknown",
            "attempts": [{"via": "crossref", "status": "not_found"}],
            "identity": {
                "scheme": "doi",
                "value": "10.1000/example",
                "source": "declared",
                "declared": True,
                "strong": True,
            },
            "identity_state": "not_found",
            "evidence_payload": {},
            "retraction": {"status": "unknown", "checked_via": "none", "evidence": {}},
            "trace": trace,
        }

        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(tmp)
            repo.update_run_settings(
                {
                    "debug_mode": True,
                    "debug_labels": ["phase5"],
                }
            )
            repo.close()

            st = {
                "run_dir": tmp,
                "phase": "resolve",
                "debug_mode": True,
                "debug_labels": ["phase5"],
            }
            original_resolve = driver._resolve.resolve
            try:
                def fake_resolve(ref, *extra, **kwargs):
                    calls.append({"ref_id": ref["id"], "extra": extra, "kwargs": kwargs})
                    return dict(resolution)

                driver._resolve.resolve = fake_resolve
                # phase_resolve primes the DOI authority for the declared DOI.
                authority = mock.patch.object(
                    resolve_service, "_get", offline_doi_authority("10.1000/example"))
                authority.start()
                self.addCleanup(authority.stop)
                nxt = driver.phase_resolve(st)
                self.assertEqual(nxt, "fetch")
            finally:
                driver._resolve.resolve = original_resolve

            repo = RunRepository.open(tmp)
            try:
                result = repo.get_resolve_result("r1")
                identifier_validations = repo.list_identifier_validations("r1")
                retraction_checks = repo.list_retraction_checks("r1")
            finally:
                repo.close()

            self.assertIsNotNone(result)
            self.assertEqual(result.trace, trace)
            self.assertEqual(identifier_validations[0]["detail"]["status"], "not_found")
            self.assertEqual(retraction_checks[0]["outcome"], "unknown")

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["ref_id"], "r1")
        self.assertEqual(calls[0]["extra"], ())
        self.assertEqual(calls[0]["kwargs"], {})


if __name__ == "__main__":
    unittest.main()
