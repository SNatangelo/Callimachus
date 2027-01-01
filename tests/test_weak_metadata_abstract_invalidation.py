#!/usr/bin/env python3
# tests/test_weak_metadata_abstract_invalidation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression coverage for invalidated weak-metadata resolver abstracts."""

from tests._bootstrap import *  # noqa: F401,F403

from core.app.runtime import sources as source_runtime
from core.infra.db import RunRepository
from core.fetch.diagnostics import gaps
from core.resolve import sources


REF = {"id": "r1", "ref_number": 1, "title": "Cited work"}
DOI_URL = "https://doi.org/10.5555/wrong-work"


def _resolution(**overrides):
    result = {
        "ref_id": "r1",
        "status": "resolved",
        "via": "crossref_metadata",
        "resolution_basis": "metadata_search",
        "abstract": "Abstract from the wrong work.",
        "abstract_via": "crossref",
        "fulltext_links": [{"url": DOI_URL}],
        "auxiliary_fulltext_links": [],
        "fulltext_exists": "unknown",
    }
    result.update(overrides)
    return result


def _conflict(url=DOI_URL, **overrides):
    attempt = {
        "method": "metadata",
        "origin": "crossref",
        "url": url,
        "outcome": "identity_mismatch",
        "reason": "landing page identifier conflict",
    }
    attempt.update(overrides)
    return attempt


class TestWeakMetadataAbstractInvalidation(unittest.TestCase):
    def test_exact_crossref_doi_conflict_invalidates_only_weak_abstract(self):
        self.assertTrue(sources.weak_metadata_abstract_invalidated(
            REF, _resolution(), [_conflict()]
        ))

    def test_explicit_identifier_or_nonterminal_failure_keeps_abstract(self):
        explicit_doi_ref = {**REF, "doi": "10.5555/wrong-work"}
        self.assertFalse(sources.weak_metadata_abstract_invalidated(
            explicit_doi_ref, _resolution(), [_conflict()]
        ))
        self.assertFalse(sources.weak_metadata_abstract_invalidated(
            REF, _resolution(), [_conflict(outcome="challenge_blocked", reason="security challenge")]
        ))
        self.assertFalse(sources.weak_metadata_abstract_invalidated(
            REF, _resolution(), [_conflict(url="https://doi.org/10.5555/other-work")]
        ))
        self.assertFalse(sources.weak_metadata_abstract_invalidated(
            REF,
            _resolution(
                fulltext_links=[],
                auxiliary_fulltext_links=[{
                    "url": DOI_URL,
                    "discovered_via": "openalex",
                }],
            ),
            [_conflict()],
        ))
        self.assertFalse(sources.weak_metadata_abstract_invalidated(
            REF,
            _resolution(),
            [_conflict(), {"outcome": "stored"}],
        ))

    def test_materialization_and_gap_report_exclude_invalidated_abstract(self):
        import shutil

        run = tempfile.mkdtemp(
            dir=os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        )
        try:
            repo = RunRepository.create(
                run, run_id="weak-abstract", input_path="input.pdf", input_sha256="sha",
                accuracy="standard", style=None, model_id=None, http_profile="default",
                challenge_mode="off", fixture_fingerprint="fixture",
            )
            repo.replace_parse_payload(claims=[], references=[REF], citations=[])
            repo.upsert_resolve_result("r1", _resolution())
            repo.store_source_text(
                source_text_id="abstract-r1", ref_id="r1", identity_key="abstract-r1",
                tier="abstract", origin="crossref", stored_path="sources/parsed/r1.txt",
                sha256="sha", char_count=20, source_ref="resolve:crossref",
                mapping="tokens", match_signal="tokens", match_score=0.5,
                identity_status=None, identity_note=None, content_version=None,
                provenance_relation=None,
            )
            repo.append_fetch_attempt(
                "r1", method="metadata", url=DOI_URL, kind="landing", final_url=DOI_URL,
                status_code=200, content_type="text/html", outcome="identity_mismatch",
                reason="landing page identifier conflict", origin="crossref",
            )
            repo.close()

            source_runtime._materialize_resolve_abstracts(run)
            repo = RunRepository.open(run)
            try:
                self.assertFalse(any(
                    entry["tier"] == "abstract"
                    for entry in repo.source_manifest_payload()["entries"]
                ))
                self.assertEqual(
                    repo.resolve_payload_map()["r1"]["abstract"],
                    "Abstract from the wrong work.",
                )
            finally:
                repo.close()

            report = gaps.build_gap_report(run, accuracy="standard")
            self.assertEqual(report["summary"]["gaps_with_abstract_available"], 0)
            self.assertEqual(report["gaps"][0]["abstract_status"], "absent")
        finally:
            shutil.rmtree(run)
