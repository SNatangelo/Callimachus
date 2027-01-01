# tests/test_identity_admission_regressions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused regressions for persisted source-identity admission evidence."""

from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403

from core.fetch.storage import fetch_store
from core.resolve import sources
from core.verify import identity_gate


_REPO_ROOT = Path(__file__).resolve().parents[1]
_WEBPAGE_BODY = (
    "PyTorch Image Models is a collection of image models, layers, utilities, "
    "and scripts. " * 60
).strip()


def _task_from_entry(reference: dict, resolve: dict, entry: dict) -> dict:
    return {
        "reference": reference,
        "source_identity_evidence": {
            "identity_status": entry.get("identity_status"),
            "match_signal": entry.get("match_signal"),
            "match_score": entry.get("match_score"),
            "mapping": entry.get("mapping"),
            "provenance_relation": entry.get("provenance_relation"),
            "source_ref": entry.get("source_ref"),
            "arxiv_version": entry.get("arxiv_version"),
            "supplied_by": entry.get("supplied_by"),
            "supplied_via": entry.get("supplied_via"),
            "resolve": resolve,
        },
    }


def _fulltext_entry(run_dir: str) -> dict:
    return next(
        entry for entry in sources.load_manifest(run_dir).get("entries", [])
        if entry.get("tier") == "fulltext"
    )


class TestPersistedIdentityAdmission(unittest.TestCase):
    def test_explicit_arxiv_revision_constrains_storage_and_verify_admission(self):
        arxiv_id = "2501.12345"
        title = "A Synthetic Study of Explicit arXiv Revisions"
        resolve = {"status": "resolved", "matched_title": title}
        body = "A repeatable experimental finding supports the analysis. " * 90
        cases = (
            (
                "URL v1 match",
                {"url": f"https://arxiv.org/abs/{arxiv_id}v1"},
                1, 1, "stored", True, False,
            ),
            (
                "DOI v1 mismatch",
                {"doi": f"10.48550/arXiv.{arxiv_id}v1"},
                2, 2, "identity_mismatch", False, True,
            ),
            (
                "raw v1 unknown",
                {"raw_entry": f"A. Author. {title}. arXiv:{arxiv_id}v1."},
                None, None, "identity_inconclusive", False, False,
            ),
            (
                "raw DOI v1 match",
                {"raw_entry": f"A. Author. {title}. doi:10.48550/arXiv.{arxiv_id}v1."},
                1, 1, "stored", True, False,
            ),
            (
                "unversioned DOI",
                {"doi": f"10.48550/arXiv.{arxiv_id}"},
                2, 2, "stored", True, False,
            ),
            (
                "v1 route/header conflict",
                {"url": f"https://arxiv.org/abs/{arxiv_id}v1"},
                1, 2, "identity_inconclusive", False, False,
            ),
        )

        for index, (
            name, citation, route_version, header_version, status,
            expected_admitted, attested,
        ) in enumerate(cases):
            source_ref = (
                f"https://arxiv.org/pdf/{arxiv_id}v{route_version}.pdf"
                if route_version is not None
                else f"https://arxiv.org/pdf/{arxiv_id}.pdf"
            )
            header = (
                f"arXiv:{arxiv_id}v{header_version}\n"
                if header_version is not None else f"arXiv:{arxiv_id}\n"
            )
            with self.subTest(name=name), tempfile.TemporaryDirectory() as run_dir:
                reference = {
                    "id": f"ref-arxiv-revision-{index}",
                    "ref_number": index + 1,
                    "title": title,
                    "source_type": "preprint",
                    **citation,
                }
                source_text = header + title + "\nSynthetic Author\nAbstract\n" + body
                result = fetch_store.try_store_fulltext(
                    run_dir,
                    reference,
                    resolve,
                    source_text,
                    method="metadata",
                    source_ref=source_ref,
                    identity_attested=attested,
                    storage_provenance=(
                        {
                            "mapping": "controlled_task_answer",
                            "supplied_by": "user",
                            "supplied_via": "controlled_task_answer:revision-fix",
                        }
                        if attested else None
                    ),
                    # Local callback keeps the optional latest-version observer
                    # offline while exercising the same storage boundary.
                    arxiv_version_get=lambda _url: None,
                )
                self.assertEqual(result["status"], status)
                if status == "identity_mismatch":
                    self.assertEqual(
                        result.get("reason_code"), "arxiv_revision_mismatch",
                    )
                elif status == "identity_inconclusive":
                    self.assertEqual(
                        result.get("reason_code"), "arxiv_revision_unproven",
                    )

                if status == "stored":
                    entry = _fulltext_entry(run_dir)
                    self.assertEqual(
                        entry.get("arxiv_version", {}).get("version"),
                        route_version if route_version is not None else header_version,
                    )
                else:
                    self.assertFalse(sources.load_manifest(run_dir).get("entries", []))
                    entry = {
                        "identity_status": (
                            "operator_attested" if attested
                            else "exact_arxiv_id_confirmed"
                        ),
                        "match_signal": (
                            "operator_confirmation" if attested else "arxiv_id"
                        ),
                        "match_score": 1.0,
                        "mapping": "operator_attested" if attested else "auto",
                        "supplied_by": "user" if attested else None,
                        "supplied_via": (
                            "controlled_task_answer:revision-fix" if attested else None
                        ),
                        "source_ref": source_ref,
                        "arxiv_version": {
                            "arxiv_id": arxiv_id,
                            # Deliberately claim the cited v1 where Fetch had no
                            # revision proof. Verify must re-check source_ref/header.
                            "version": 1,
                            "version_evidence": "versioned_source_url",
                        },
                    }
                task = _task_from_entry(reference, resolve, entry)
                actual_admitted = identity_gate.bibliographic_identity_admitted(
                    task, source_text,
                )
                self.assertEqual(actual_admitted, expected_admitted)
                if attested:
                    self.assertFalse(
                        identity_gate.bibliographic_identity_admitted(
                            task, source_text, identity_attested=True,
                        )
                    )

        # A latest-version observation cannot substitute for fetched-version
        # evidence when the cited revision has no matching source proof.
        unknown_ref = {
            "id": "ref-arxiv-latest-is-not-fetched",
            "title": title,
            "source_type": "preprint",
            "doi": f"10.48550/arXiv.{arxiv_id}v1",
        }
        latest_only_task = _task_from_entry(unknown_ref, resolve, {
            "identity_status": "exact_arxiv_id_confirmed",
            "match_signal": "arxiv_id",
            "match_score": 1.0,
            "mapping": "auto",
            "source_ref": f"https://arxiv.org/pdf/{arxiv_id}.pdf",
            "arxiv_version": {"arxiv_id": arxiv_id, "latest_version": 1},
        })
        self.assertFalse(
            identity_gate.bibliographic_identity_admitted(
                latest_only_task, f"arXiv:{arxiv_id}\n{title}\n" + body,
            )
        )

        header_ref = {**unknown_ref, "id": "ref-arxiv-header-proof"}
        header_entry = {
            "identity_status": "exact_arxiv_id_confirmed",
            "match_signal": "arxiv_id",
            "match_score": 1.0,
            "mapping": "auto",
            "source_ref": f"https://arxiv.org/pdf/{arxiv_id}.pdf",
            "arxiv_version": {
                "arxiv_id": arxiv_id,
                "version": 1,
                "versioned_url": f"https://arxiv.org/pdf/{arxiv_id}v1",
                "version_evidence": "document_header",
            },
        }
        header_task = _task_from_entry(header_ref, resolve, header_entry)
        self.assertTrue(
            identity_gate.bibliographic_identity_admitted(
                header_task, f"{title}\nSynthetic Author\nAbstract\n" + body,
            )
        )
        self.assertFalse(
            identity_gate.bibliographic_identity_admitted(
                header_task,
                f"arXiv:{arxiv_id}v1\narXiv:{arxiv_id}v2\n{title}\n" + body,
            )
        )

    def test_acl_route_proof_survives_missing_parse_title(self):
        title = "What will it take to fix benchmarking in natural language understanding?"
        text = title + "\nSamuel R. Bowman and George Dahl\nNAACL 2021\nAbstract\n" + (
            "Language understanding benchmarks require reliable evaluation of generalization. " * 90
        )
        for paper_id in ("N21-1001", "2021.naacl-main.385"):
            for identity in (
                {"url": f"https://aclanthology.org/{paper_id}/"},
                {"doi": f"10.18653/v1/{paper_id}"},
            ):
                with self.subTest(paper_id=paper_id, identity=identity), tempfile.TemporaryDirectory(dir=_REPO_ROOT) as run:
                    ref = {"id": "acl-route", "ref_number": 22, "title": None,
                           "source_type": "webpage", "year": 2021,
                           "raw_entry": f"S. R. Bowman and G. Dahl, “{title}” NAACL, 2021.",
                           **identity}
                    resolved = {"status": "resolved", "via": "acl_search", "matched_title": title}
                    result = fetch_store.try_store_fulltext(
                        run, ref, resolved, text, method="metadata",
                        source_ref=f"https://aclanthology.org/{paper_id}.pdf",
                    )
                    self.assertEqual(result["status"], "stored")
                    entry = _fulltext_entry(run)
                    self.assertEqual(entry["identity_status"], "exact_acl_id_confirmed")
                    self.assertTrue(identity_gate.bibliographic_identity_admitted(
                        _task_from_entry(ref, resolved, entry), text,
                    ))

    def test_acl_route_proof_rejects_different_work_and_embedded_identifiers(self):
        source = "https://aclanthology.org/2021.naacl-main.385.pdf"
        for value in (
            "https://aclanthology.org/2021.naacl-main.386/",
            "https://example.org/2021.naacl-main.385/",
            "https://example.org/?url=https://aclanthology.org/2021.naacl-main.385/",
            "https://aclanthology.org/2021.naacl-main/",
        ):
            with self.subTest(value=value):
                self.assertIsNone(fetch_store._exact_acl_source_identity(
                    {"url": value}, {}, None, source,
                ))

    def _store_cited_webpage(self, run_dir: str) -> tuple[dict, dict, dict, str]:
        reference = {
            "id": "ref-cited-webpage",
            "ref_number": 20,
            "doi": None,
            "url": "https://github.com/rwightman/pytorch-image-models",
            "title": None,
            "source_type": "webpage",
        }
        resolve = {"status": "unverified", "fulltext_exists": "unknown"}
        result = fetch_store.try_store_fulltext(
            run_dir,
            reference,
            resolve,
            _WEBPAGE_BODY,
            method="reference_url",
            source_ref=reference["url"],
        )
        self.assertEqual(result["status"], "stored")
        entry = _fulltext_entry(run_dir)
        source_path = Path(run_dir, "sources", entry["stored_as"])
        return reference, resolve, entry, source_path.read_text(encoding="utf-8")

    def test_cited_url_reachable_persisted_by_fetch_skips_manual_identity_review(self):
        with tempfile.TemporaryDirectory(dir=_REPO_ROOT) as run_dir:
            reference, resolve, entry, source_text = self._store_cited_webpage(run_dir)
            self.assertEqual(entry.get("identity_status"), "cited_url_reachable")
            self.assertEqual(entry.get("mapping"), "cited_url")
            self.assertEqual(entry.get("match_signal"), "url")
            self.assertEqual(entry.get("match_score"), 1.0)
            self.assertEqual(
                sources.document_identity_probe(reference, source_text, resolve)["decision"],
                "inconclusive",
            )

            self.assertTrue(identity_gate.bibliographic_identity_admitted(
                _task_from_entry(reference, resolve, entry), source_text,
            ))

    def test_cited_url_admission_fails_closed_on_incomplete_or_conflicted_evidence(self):
        with tempfile.TemporaryDirectory(dir=_REPO_ROOT) as run_dir:
            reference, resolve, entry, source_text = self._store_cited_webpage(run_dir)
            task = _task_from_entry(reference, resolve, entry)
            incomplete = (
                ("mapping", "manual"),
                ("match_signal", "tokens"),
                ("match_score", 0.99),
            )
            for key, value in incomplete:
                with self.subTest(key=key):
                    candidate = copy.deepcopy(task)
                    candidate["source_identity_evidence"][key] = value
                    self.assertFalse(identity_gate.bibliographic_identity_admitted(
                        candidate, source_text,
                    ))
            for url in (None, "https://doi.org/10.1000/example"):
                with self.subTest(url=url):
                    candidate = copy.deepcopy(task)
                    candidate["reference"]["url"] = url
                    self.assertFalse(identity_gate.bibliographic_identity_admitted(
                        candidate, source_text,
                    ))

            for blocked_resolve in (
                {"identity_conflict": True},
                {"metadata_conflict": True},
                {"metadata_match": {"author_conflict": True}},
                {"evidence_profile": {"metadata_match": {"hard_conflicts": ["venue"]}}},
                {"status": "fabricated"},
                {"status": "identifier_mismatch"},
                {"retracted": True},
                {"reference_status_tag": "suspected_fabricated"},
                {"fabrication_risk": "HIGH"},
                {"identity_context_conflict": True},
            ):
                with self.subTest(blocked_resolve=blocked_resolve):
                    candidate = copy.deepcopy(task)
                    candidate["source_identity_evidence"]["resolve"] = {
                        **resolve, **blocked_resolve,
                    }
                    self.assertFalse(identity_gate.bibliographic_identity_admitted(
                        candidate, source_text,
                    ))

            with mock.patch.object(
                identity_gate._sources,
                "document_identity_probe",
                return_value={"decision": "rejected"},
            ):
                self.assertFalse(identity_gate.bibliographic_identity_admitted(
                    task, source_text,
                ))

    def test_cited_url_status_does_not_fall_through_when_mapping_is_incomplete(self):
        reference = {
            "id": "ref-forged-url",
            "url": "https://example.org/research/project",
            "title": "A Validated Study of Project Outcomes",
            "source_type": "webpage",
        }
        task = {
            "reference": reference,
            "source_identity_evidence": {
                "identity_status": "cited_url_reachable",
                "mapping": "manual",
                "match_signal": "title",
                "match_score": 1.0,
                "resolve": {
                    "status": "resolved",
                    "matched_title": reference["title"],
                },
            },
        }
        source_text = (
            reference["title"] + "\nSmith\nAbstract\n"
            + "A validated study reports outcomes. " * 80
        )
        self.assertFalse(identity_gate.bibliographic_identity_admitted(task, source_text))

    def test_resolver_title_counts_only_when_existing_citation_selector_confirms_it(self):
        cases = (
            {
                "ref_number": 14,
                "title": (
                    "ETHIC: Evaluating Large Language Models on Long-Context Tasks "
                    "with High Information Coverage 2024:5497\u2013512"
                ),
                "raw_entry": (
                    "Lee T, Yoon C, Jang K, Lee D, Song M, Kim H, et al. ETHIC: "
                    "Evaluating Large Language Models on Long-Context Tasks with High "
                    "Information Coverage 2024:5497\u2013512. "
                    "https://doi.org/10.18653/v1/2025.naacl-long.283."
                ),
                "matched_title": (
                    "ETHIC: Evaluating Large Language Models on Long-Context Tasks "
                    "with High Information Coverage"
                ),
                "author_line": "Lee T, Yoon C, Jang K",
            },
            {
                "ref_number": 47,
                "title": "Can LLMs Learn Uncertainty on Their Own?",
                "raw_entry": (
                    "Liu S, Li Z, Liu X, Zhan R, Wong DF, Chao LS, et al. Can LLMs "
                    "Learn Uncertainty on Their Own? Expressing Uncertainty Effectively "
                    "in A Self-Training Manner. EMNLP 2024 - 2024 Conference on Empirical "
                    "Methods in Natural Language Processing, Proceedings of the Conference "
                    "2024:21635\u201345. "
                    "https://doi.org/10.18653/V1/2024.EMNLP-MAIN.1205."
                ),
                "matched_title": (
                    "Can LLMs Learn Uncertainty on Their Own? Expressing Uncertainty "
                    "Effectively in A Self-Training Manner"
                ),
                "author_line": "Liu S, Li Z, Liu X",
            },
        )
        for case in cases:
            with self.subTest(ref_number=case["ref_number"]):
                reference = {
                    "id": f"ref-{case['ref_number']}",
                    "ref_number": case["ref_number"],
                    "title": case["title"],
                    "raw_entry": case["raw_entry"],
                }
                resolve = {
                    "status": "resolved",
                    "matched_title": case["matched_title"],
                }
                source_text = (
                    case["matched_title"] + "\n" + case["author_line"] + "\n"
                    "2024\nAbstract\n"
                    + "The paper describes its methods and findings. " * 60
                )
                expected_title, expected_source = sources._expected_probe_title_info(
                    reference, resolve,
                )
                self.assertEqual(expected_source, "citation_raw_entry")
                self.assertEqual(
                    sources._title_key(expected_title),
                    sources._title_key(case["matched_title"]),
                )
                probe = sources.document_identity_probe(reference, source_text, resolve)
                self.assertEqual(probe["decision"], "confirmed")
                evidence = {
                    "identity_status": None,
                    "match_signal": "title",
                    "match_score": 1.0,
                    "resolve": resolve,
                }
                task = {"reference": reference, "source_identity_evidence": evidence}
                self.assertTrue(identity_gate.bibliographic_identity_admitted(task, source_text))
                self.assertFalse(identity_gate.bibliographic_identity_corroborated(task, source_text))
                enriched = {"accepted": True, "outcome": "off_topic"}
                self.assertFalse(identity_gate.apply_off_topic_gate(
                    enriched, task, "off_topic", source_text,
                ))
                self.assertTrue(enriched["accepted"])

    def test_resolver_title_not_printed_in_citation_cannot_complete_three_way_identity(self):
        reference = {
            "id": "ref-title-prefix",
            "title": "Can LLMs Learn Uncertainty on Their Own?",
            "raw_entry": (
                "Liu S, Li Z, Liu X. Can LLMs Learn Uncertainty on Their Own? "
                "EMNLP 2024."
            ),
        }
        resolve = {
            "status": "resolved",
            "matched_title": (
                "Can LLMs Learn Uncertainty on Their Own? An Unrelated Subtitle"
            ),
        }
        source_text = (
            reference["title"] + "\nLiu S\nAbstract\n"
            + "The paper describes its methods and findings. " * 60
        )
        expected_title, expected_source = sources._expected_probe_title_info(
            reference, resolve,
        )
        self.assertEqual(expected_source, "citation")
        self.assertEqual(sources._title_key(expected_title), sources._title_key(reference["title"]))
        self.assertFalse(identity_gate.bibliographic_identity_admitted(
            {
                "reference": reference,
                "source_identity_evidence": {
                    "identity_status": None,
                    "match_signal": "title",
                    "match_score": 1.0,
                    "resolve": resolve,
                },
            },
            source_text,
        ))

    def test_explicit_cited_url_on_same_host_different_route_is_not_persisted(self):
        reference = {
            "id": "ref-route-mismatch",
            "url": "https://example.org/research/project",
            "title": None,
            "source_type": "webpage",
        }
        with tempfile.TemporaryDirectory(dir=_REPO_ROOT) as run_dir:
            result = fetch_store.try_store_fulltext(
                run_dir,
                reference,
                {"status": "unverified"},
                _WEBPAGE_BODY,
                method="reference_url",
                source_ref="https://example.org/research/other-project",
            )
            self.assertEqual(result.get("reason_code"), "cited_url_route_mismatch")
            self.assertEqual(sources.load_manifest(run_dir).get("entries"), [])


if __name__ == "__main__":
    unittest.main()
