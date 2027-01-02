#!/usr/bin/env python3
# tests/test_verify_helpers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for the active verify helpers retained after cleanup."""
import hashlib
import importlib
import os
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403

from core.app import run as run_module
from core.app.phases import verify as verify_phase
from core.resolve import sources
from core.resolve.providers import crossref_metadata
from core.verify import identity_gate, outcomes
from core.verify.claim_evidence import ConfigError
from tests._parse_fixtures import stored_claims


class TestOutcomeTaxonomy(unittest.TestCase):
    def test_canonical_set(self):
        self.assertEqual(
            outcomes.VALID_OUTCOMES,
            frozenset({"supports", "partial", "related", "off_topic", "contradicts"}),
        )

    def test_is_valid_outcome(self):
        self.assertTrue(outcomes.is_valid_outcome("supports"))
        self.assertFalse(outcomes.is_valid_outcome("not_relevant"))
        self.assertFalse(outcomes.is_valid_outcome("maybe"))
        self.assertFalse(outcomes.is_valid_outcome(None))


class TestResolvedVerifyRuntimeLabels(unittest.TestCase):
    def test_provider_model_overrides_generic_fallback_in_runtime_setting(self):
        frozen_config = {
            "providers": [
                {
                    "name": "openai_compat",
                    "lanes": [{"model": "deepseek-v4-flash"}],
                }
            ]
        }
        runtime = {"backend": "openai_compat", "model": "qwen3.5:9b", "reasoning": "off"}
        repository = mock.Mock()
        repository.get_run_setting.side_effect = [frozen_config, runtime]

        verify_phase._sync_verify_runtime_setting(repository)

        repository.set_run_setting.assert_called_once_with(
            "verify_runtime",
            {**runtime, "backend": "openai_compat", "model": "deepseek-v4-flash"},
        )

    def test_frozen_policy_overrides_ambient_runtime_without_pending_verify_tasks(self):
        frozen_config = {
            "providers": [
                {
                    "name": "openai_compat",
                    "lanes": [{"model": "deepseek-v4-flash"}],
                }
            ]
        }

        class Repository:
            def __init__(self):
                self.settings = {"verify_claim_evidence_config": frozen_config}

            def get_run_setting(self, key):
                return self.settings.get(key)

            def set_run_setting(self, key, value):
                self.settings[key] = value

        repository = Repository()
        run_module._store_verify_runtime_setting(
            repository,
            {"backend": "openai_compat", "model": "qwen3.5:9b"},
        )

        self.assertEqual(
            repository.get_run_setting("verify_runtime"),
            {"backend": "openai_compat", "model": "deepseek-v4-flash"},
        )
        render = importlib.import_module("core.report.render")

        self.assertEqual(
            render._verify_runtime_display_labels(
                repository.get_run_setting("verify_runtime"),
                {"by_provider_model_role": []},
            ),
            ("openai_compat", "deepseek-v4-flash"),
        )


class TestVerifyRuntimeMaxSourceCharsRecord(unittest.TestCase):
    def test_record_is_the_resolved_budget(self):
        record = run_module._resolved_max_source_chars_record
        self.assertEqual(record({}), "")
        self.assertEqual(
            record({"CITATION_VERIFIER_CONTEXT_PROFILE": "medium"}), "60000")
        self.assertEqual(
            record({"CITATION_VERIFIER_CONTEXT_PROFILE": "small"}), "12000")
        self.assertEqual(
            record({"CITATION_VERIFIER_VERIFY_CONTEXT_MODE": "extractive_rag"}),
            "60000")
        self.assertEqual(
            record({"CITATION_VERIFIER_CONTEXT_PROFILE": "small",
                    "CITATION_VERIFIER_MAX_SOURCE_CHARS": "5000"}), "5000")
        self.assertEqual(
            record({"CITATION_VERIFIER_VERIFY_CONTEXT_MODE": "full_text",
                    "CITATION_VERIFIER_CONTEXT_PROFILE": "small"}), "")


class TestBibliographicIdentityGate(unittest.TestCase):
    def _task(self, **evidence):
        return {
            "reference": {
                "title": "A Deterministic Trial",
                "raw_entry": "Smith J. A Deterministic Trial. 2020.",
                "year": 2020,
            },
            "source_identity_evidence": {
                "identity_status": "",
                "match_signal": "title",
                "match_score": 1.0,
                "resolve": {
                    "status": "resolved",
                    "matched_title": "A Deterministic Trial",
                },
                **evidence,
            },
        }

    def test_requires_entry_metadata_and_front_matter(self):
        task = self._task()
        text = "A Deterministic Trial\nSmith et al.\nAbstract\nThe study was conducted."
        self.assertTrue(identity_gate.bibliographic_identity_corroborated(task, text))

        task = self._task(
            resolve={"status": "resolved", "matched_title": "A Different Trial"}
        )
        self.assertFalse(identity_gate.bibliographic_identity_corroborated(task, text))

    def test_supported_inline_styles_compare_equal_in_title_keys(self):
        plain_title = "A Deterministic Trial"
        marked_titles = (
            "A <i>Deterministic</i> Trial",
            "A <em>Deterministic</em> Trial",
            "A <b>Deterministic</b> Trial",
            "A <strong>Deterministic</strong> Trial",
            'A <EMPH TYPE="ITAL">Deterministic</EMPH> Trial',
        )
        for marked_title in marked_titles:
            with self.subTest(marked_title=marked_title):
                self.assertEqual(
                    sources._title_key(plain_title),
                    sources._title_key(marked_title),
                )

    def test_inline_style_identity_gate_preserves_year_error_and_conflict(self):
        text = "A Deterministic Trial\nSmith et al.\nAbstract\nThe study was conducted."
        task = self._task(resolve={
            "status": "resolved",
            "matched_title": "A <i>Deterministic</i> Trial",
            "metadata_match": {"year_match": False, "matched_year": 2019},
        })
        self.assertTrue(identity_gate.bibliographic_identity_corroborated(task, text))
        self.assertTrue(identity_gate.bibliographic_identity_admitted(task, text))
        self.assertFalse(
            task["source_identity_evidence"]["resolve"]["metadata_match"]["year_match"]
        )

        for conflict in ({"identity_conflict": True}, {"metadata_conflict": True}):
            with self.subTest(conflict=conflict):
                blocked = self._task(resolve={
                    "status": "resolved",
                    "matched_title": "A <i>Deterministic</i> Trial",
                    **conflict,
                })
                self.assertFalse(identity_gate.bibliographic_identity_admitted(blocked, text))

    def test_supported_inline_style_probe_uses_visible_citation_title(self):
        plain_title = "A Deterministic Interval Trial"
        text = f"{plain_title}\nSmith et al.\nAbstract\nThe invented study was conducted."
        styled_titles = (
            "A <i>Deterministic</i> Interval Trial",
            "A <em>Deterministic</em> Interval Trial",
            "A <b>Deterministic</b> Interval Trial",
            "A <strong>Deterministic</strong> Interval Trial",
            'A <EMPH TYPE="ITAL">Deterministic</EMPH> Interval Trial',
        )
        for matched_title in styled_titles:
            with self.subTest(matched_title=matched_title):
                task = self._task(resolve={
                    "status": "resolved",
                    "matched_title": matched_title,
                    "metadata_match": {"year_match": False, "matched_year": 2019},
                })
                task["reference"]["title"] = plain_title
                task["reference"]["raw_entry"] = f"Smith J. {matched_title}. 2020."
                expected_title, expected_source = sources._expected_probe_title_info(
                    task["reference"], task["source_identity_evidence"]["resolve"]
                )
                self.assertEqual(expected_source, "citation_raw_entry")
                self.assertEqual(expected_title, plain_title)
                self.assertEqual(
                    sources.document_identity_probe(
                        task["reference"], text, task["source_identity_evidence"]["resolve"]
                    )["decision"],
                    "confirmed",
                )
                self.assertTrue(identity_gate.bibliographic_identity_corroborated(task, text))
                self.assertTrue(identity_gate.bibliographic_identity_admitted(task, text))
                self.assertFalse(
                    task["source_identity_evidence"]["resolve"]["metadata_match"]["year_match"]
                )

        # A coherent title change in both the citation and resolver must still
        # fail against the original document, with title-only identity evidence.
        wrong_title = "A Deterministic Interval Report"
        wrong_task = self._task(resolve={
            "status": "resolved",
            "matched_title": "A <i>Deterministic</i> Interval Report",
        })
        wrong_task["reference"].update({
            "title": wrong_title,
            "raw_entry": f"Smith J. {wrong_title}. 2020.",
        })
        wrong_probe = sources.document_identity_probe(
            wrong_task["reference"], text, wrong_task["source_identity_evidence"]["resolve"]
        )
        self.assertNotEqual(wrong_probe["decision"], "confirmed")
        self.assertFalse(identity_gate.bibliographic_identity_corroborated(wrong_task, text))
        self.assertFalse(identity_gate.bibliographic_identity_admitted(wrong_task, text))

        # A qualifier is substantive: matching the remaining words cannot erase it.
        qualifier_task = self._task(resolve={
            "status": "resolved",
            "matched_title": "A <em>Binding</em> Interval Trial",
        })
        qualifier_task["reference"].update({
            "title": "A Binding Interval Trial",
            "raw_entry": "Smith J. A Binding Interval Trial. 2020.",
        })
        self.assertFalse(identity_gate.bibliographic_identity_corroborated(qualifier_task, text))
        self.assertFalse(identity_gate.bibliographic_identity_admitted(qualifier_task, text))

        # Unsupported markup remains opaque to the title-equivalence gate.
        unsupported_task = self._task(resolve={
            "status": "resolved",
            "matched_title": "A <jats:italic>Deterministic</jats:italic> Interval Trial",
        })
        self.assertFalse(
            identity_gate.bibliographic_identity_admitted(unsupported_task, text)
        )

        conflicted_task = self._task(resolve={
            "status": "resolved",
            "matched_title": "A <i>Deterministic</i> Interval Trial",
            "metadata_conflict": True,
        })
        conflicted_task["reference"]["raw_entry"] = (
            "Smith J. A <i>Deterministic</i> Interval Trial. 2020."
        )
        self.assertFalse(
            identity_gate.bibliographic_identity_admitted(conflicted_task, text)
        )

    def test_inline_style_title_keys_preserve_words_qualifiers_and_unsupported_markup(self):
        self.assertEqual(
            sources._title_key("A non-binding trial"),
            sources._title_key("A <em>non</em>-binding trial"),
        )
        self.assertNotEqual(
            sources._title_key("A non-binding trial"),
            sources._title_key("A <em>binding</em> trial"),
        )
        self.assertNotEqual(
            sources._title_key("A Deterministic Trial"),
            sources._title_key("A <em>Different</em> Trial"),
        )

        for unsupported_title in (
            'A <em class="term">Deterministic</em> Trial',
            "A <em>Deterministic Trial",
            "A <jats:italic>Deterministic</jats:italic> Trial",
            "A &lt;em&gt;Deterministic&lt;/em&gt; Trial",
            "A Fe<sub>2</sub> Trial",
        ):
            with self.subTest(unsupported_title=unsupported_title):
                self.assertNotEqual(
                    sources._title_key("A Deterministic Trial"),
                    sources._title_key(unsupported_title),
                )

    def test_short_title_probe_does_not_corrobate_unrelated_text(self):
        task = {
            "reference": {"title": "BERT", "year": 2018},
            "source_identity_evidence": {
                "identity_status": "exact_identifier",
                "resolve": {
                    "status": "resolved",
                    "matched_title": "BERT",
                },
            },
        }
        self.assertFalse(
            identity_gate.bibliographic_identity_corroborated(
                task, "This is an unrelated document with no matching front matter."
            )
        )

    def test_fulltext_admission_accepts_exact_fetch_routes_with_inconclusive_probe(self):
        text = "A document whose front matter could not be parsed."
        statuses = (
            "exact_arxiv_id_confirmed",
            "exact_acl_id_confirmed",
            "exact_author_copy_confirmed",
            "exact_official_curated_document_confirmed",
        )
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "inconclusive"},
        ):
            for status in statuses:
                with self.subTest(status=status):
                    task = self._task(identity_status=status)
                    self.assertFalse(
                        identity_gate.bibliographic_identity_corroborated(task, text)
                    )
                    self.assertTrue(
                        identity_gate.bibliographic_identity_admitted(task, text)
                    )

    def test_springer_body_probe_ignores_prose_references_but_rejects_bibliography_heading(self):
        title = "Contestable AI by Design: Towards a Framework"
        doi = "10.1007/s11023-022-09611-z"
        task = self._task(
            identity_status="trusted_springer_jats_front_confirmed",
            match_signal="doi",
            match_score=1.0,
            resolve={
                "status": "resolved",
                "matched_title": title,
                "metadata_match": {
                    "title_overlap": 1.0,
                    "author_match": True,
                    "year_match": True,
                },
                "resolved_identifier": {
                    "type": "doi",
                    "value": doi,
                    "validated_via": "crossref",
                },
            },
        )
        task["reference"].update({
            "title": title,
            "raw_entry": (
                "Alfrink K, Keller I, Kortuem G, and Doorn N. "
                "Contestable AI by Design: Towards a Framework. 2022."
            ),
            "year": 2022,
            "doi": doi,
            "first_author": "alfrink",
        })
        filler = (
            "The method evaluates evidence from multiple settings and reports comparisons.\n"
            * 350
        )
        prose_references_body = (
            "Introduction\nThis study draws on their references (i.e. ‘backward snowball’).\n"
            + filler
            + title
            + "\nWe have mapped the identified features in relation to the main actors.\n"
        )
        probe = sources.document_identity_probe(
            task["reference"], prose_references_body,
            task["source_identity_evidence"]["resolve"],
        )
        self.assertEqual(probe["decision"], "inconclusive")
        self.assertEqual(probe["reason_code"], "front_matter_unreadable")
        self.assertFalse(identity_gate.bibliographic_identity_corroborated(
            task, prose_references_body,
        ))
        self.assertTrue(identity_gate.bibliographic_identity_admitted(
            task, prose_references_body,
        ))

        for heading in (
            "References\nAlfrink K et al. 2022. ",
            "References: Alfrink K et al. 2022. ",
        ):
            with self.subTest(heading=heading):
                actual_bibliography_body = (
                    "Introduction\nThis study draws on their references "
                    "(i.e. ‘backward snowball’).\n"
                    + filler
                    + heading
                    + title
                    + "\n"
                )
                bibliography_probe = sources.document_identity_probe(
                    task["reference"], actual_bibliography_body,
                    task["source_identity_evidence"]["resolve"],
                )
                self.assertEqual(bibliography_probe["decision"], "rejected")
                self.assertEqual(
                    bibliography_probe["reason_code"], "expected_title_only_in_bibliography",
                )
                self.assertFalse(identity_gate.bibliographic_identity_admitted(
                    task, actual_bibliography_body,
                ))

    def test_fulltext_admission_accepts_only_strong_exact_identifier_signals(self):
        text = "A document whose front matter could not be parsed."
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "inconclusive"},
        ):
            for signal in ("doi", "pmid"):
                with self.subTest(signal=signal):
                    self.assertTrue(identity_gate.bibliographic_identity_admitted(
                        self._task(
                            identity_status="exact_identifier",
                            match_signal=signal,
                            match_score=0.95,
                        ),
                        text,
                    ))
            self.assertFalse(identity_gate.bibliographic_identity_admitted(
                self._task(
                    identity_status="exact_identifier",
                    match_signal="identifier",
                    match_score=1.0,
                ),
                text,
            ))
            self.assertFalse(identity_gate.bibliographic_identity_admitted(
                self._task(
                    identity_status="exact_identifier",
                    match_signal="doi",
                    match_score=0.94,
                ),
                text,
            ))

    def test_fulltext_admission_accepts_validated_resolved_doi_with_citation_probe(self):
        task = self._task(
            resolve={
                "status": "resolved",
                "matched_title": "Canonical title with a subtitle",
                "resolved_identifier": {
                    "type": "doi",
                    "value": "https://doi.org/10.1000/Resolved-Work",
                    "validated_via": "crossref",
                },
            },
        )
        text = (
            "A Deterministic Trial\nSmith et al.\ndoi:10.1000/resolved-work\n"
            "Abstract\nThe study was conducted."
        )
        probe = {
            "decision": "confirmed",
            "author_ok": True,
            "expected_title_source": "citation",
        }
        with mock.patch.object(
            identity_gate._sources, "document_identity_probe", return_value=probe,
        ):
            self.assertFalse(identity_gate.bibliographic_identity_corroborated(task, text))
            self.assertTrue(identity_gate.bibliographic_identity_admitted(task, text))

    def test_validated_resolved_doi_admission_fails_closed_without_all_evidence(self):
        task = self._task(
            resolve={
                "status": "resolved",
                "matched_title": "Canonical title with a subtitle",
                "resolved_identifier": {
                    "type": "doi",
                    "value": "10.1000/resolved-work",
                    "validated_via": "crossref",
                },
            },
        )
        front_matter = (
            "A Deterministic Trial\nSmith et al.\ndoi:10.1000/resolved-work\n"
            "Abstract\nThe study was conducted."
        )
        confirmed_probe = {
            "decision": "confirmed",
            "author_ok": True,
            "expected_title_source": "citation_raw_entry",
        }
        cases = (
            (
                "doi_only_in_bibliography",
                "A Deterministic Trial\nSmith et al.\nAbstract\nReferences\n"
                "doi:10.1000/resolved-work",
                confirmed_probe,
                None,
            ),
            (
                "missing_abstract_boundary",
                front_matter.replace("Abstract\n", "The study was conducted.\n"),
                confirmed_probe,
                None,
            ),
            (
                "different_front_matter_doi",
                front_matter.replace("10.1000/resolved-work", "10.1000/other-work"),
                confirmed_probe,
                None,
            ),
            (
                "missing_validation",
                front_matter,
                confirmed_probe,
                {"validated_via": ""},
            ),
            (
                "unconfirmed_probe",
                front_matter,
                {**confirmed_probe, "decision": "inconclusive"},
                None,
            ),
            (
                "author_not_confirmed",
                front_matter,
                {**confirmed_probe, "author_ok": False},
                None,
            ),
            (
                "hard_conflict",
                front_matter,
                confirmed_probe,
                {"identity_conflict": True},
            ),
        )
        for name, text, probe, override in cases:
            with self.subTest(name=name):
                candidate = {
                    **task,
                    "source_identity_evidence": {
                        **task["source_identity_evidence"],
                        "resolve": {
                            **task["source_identity_evidence"]["resolve"],
                        },
                    },
                }
                resolve = candidate["source_identity_evidence"]["resolve"]
                if override:
                    if "validated_via" in override:
                        resolve["resolved_identifier"] = {
                            **resolve["resolved_identifier"], **override,
                        }
                    else:
                        resolve.update(override)
                with mock.patch.object(
                    identity_gate._sources, "document_identity_probe", return_value=probe,
                ):
                    self.assertFalse(
                        identity_gate.bibliographic_identity_admitted(candidate, text)
                    )

    def test_validated_doi_admission_rejects_body_abstract_word_and_body_doi(self):
        task = self._task(
            resolve={
                "status": "resolved",
                "matched_title": "Canonical title with a subtitle",
                "resolved_identifier": {
                    "type": "doi", "value": "10.1000/resolved-work",
                    "validated_via": "crossref",
                },
            },
        )
        task["reference"]["ay_surname"] = "smith"
        text = (
            "A Deterministic Trial\nSmith et al.\nIntroduction\n"
            "We previously described this method in doi:10.1000/resolved-work.\n"
            "The abstract notion of determinism is useful."
        )
        self.assertFalse(identity_gate.bibliographic_identity_corroborated(task, text))
        self.assertFalse(identity_gate.bibliographic_identity_admitted(task, text))

    def test_validated_doi_admission_preserves_balanced_identifier_parentheses(self):
        task = self._task(
            resolve={
                "status": "resolved",
                "matched_title": "Canonical title with a subtitle",
                "resolved_identifier": {
                    "type": "doi", "value": "10.1000/work(a)",
                    "validated_via": "crossref",
                },
            },
        )
        task["reference"]["ay_surname"] = "smith"
        malformed = (
            "A Deterministic Trial\nSmith et al.\ndoi:10.1000/work(a\n"
            "Abstract\nThe study was conducted."
        )
        exact = malformed.replace("work(a\n", "work(a)\n")
        self.assertFalse(identity_gate.bibliographic_identity_admitted(task, malformed))
        self.assertTrue(identity_gate.bibliographic_identity_admitted(task, exact))

    def test_fulltext_admission_rejects_hard_resolve_conflicts(self):
        text = "A document whose front matter could not be parsed."
        conflicts = (
            {"identity_conflict": True},
            {"metadata_conflict": True},
            {"evidence_profile": {"metadata_match": {"metadata_conflict": True}}},
            {"evidence_profile": {"metadata_match": {"hard_conflicts": ["author"]}}},
            {"evidence_profile": {"metadata_match": {"hard_conflicts": ["venue"]}}},
        )
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "inconclusive"},
        ):
            for conflict in conflicts:
                with self.subTest(conflict=conflict):
                    resolve = {
                        "status": "resolved",
                        "matched_title": "A Deterministic Trial",
                        **conflict,
                    }
                    self.assertFalse(identity_gate.bibliographic_identity_admitted(
                        self._task(
                            identity_status="exact_arxiv_id_confirmed",
                            resolve=resolve,
                        ),
                        text,
                    ))

    def test_fulltext_admission_rejects_exact_route_when_probe_rejects(self):
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "rejected"},
        ):
            for evidence in (
                {"identity_status": "exact_acl_id_confirmed"},
                {
                    "identity_status": "exact_identifier",
                    "match_signal": "doi",
                    "match_score": 1.0,
                },
            ):
                with self.subTest(evidence=evidence):
                    self.assertFalse(identity_gate.bibliographic_identity_admitted(
                        self._task(**evidence),
                        "Unrelated document.",
                    ))

    def test_fulltext_admission_fails_closed_on_probe_failure_or_malformed_result(self):
        task = self._task(identity_status="exact_acl_id_confirmed")
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            side_effect=ValueError("bad probe"),
        ):
            self.assertFalse(identity_gate.bibliographic_identity_admitted(task, "Text."))
        for probe in (None, {}, {"decision": "unknown"}):
            with self.subTest(probe=probe), mock.patch.object(
                identity_gate._sources,
                "document_identity_probe",
                return_value=probe,
            ):
                self.assertFalse(identity_gate.bibliographic_identity_admitted(task, "Text."))

    def test_fulltext_admission_rejects_malformed_identity_inputs(self):
        valid = self._task(identity_status="exact_acl_id_confirmed")
        malformed = (
            {"reference": valid["reference"], "source_identity_evidence": []},
            {"reference": [], "source_identity_evidence": valid["source_identity_evidence"]},
            {
                "reference": valid["reference"],
                "source_identity_evidence": {
                    **valid["source_identity_evidence"],
                    "resolve": [],
                },
            },
        )
        for task in malformed:
            with self.subTest(task=task):
                self.assertFalse(identity_gate.bibliographic_identity_admitted(task, "Text."))

    def test_user_manifest_is_not_identity_evidence(self):
        task = self._task(
            identity_status="externally_corroborated_text",
            resolve={"status": "unverified", "identity_conflict": True},
            origin="user",
            mapping="user_manifest",
            supplied_by="user",
            supplied_via="user_manifest",
        )
        self.assertFalse(identity_gate.bibliographic_identity_admitted(task, "user text"))
        self.assertFalse(identity_gate.bibliographic_identity_corroborated(task, "user text"))
        for key, value in (
            ("origin", "webfetch"),
            ("mapping", "manual"),
            ("supplied_by", "operator"),
            ("supplied_via", "user_fulltext"),
        ):
            with self.subTest(key=key):
                incomplete = self._task(
                    identity_status="externally_corroborated_text",
                    origin="user",
                    mapping="user_manifest",
                    supplied_by="user",
                    supplied_via="user_manifest",
                )
                incomplete["source_identity_evidence"][key] = value
                self.assertFalse(identity_gate.bibliographic_identity_admitted(incomplete, "user text"))

    def test_operator_attestation_admits_only_an_inconclusive_nonconflicting_identity(self):
        task = self._task(
            identity_status="unverified",
            resolve={"status": "unverified", "matched_title": None},
            origin="user",
            mapping="user_manifest",
            supplied_by="user",
            supplied_via="user_manifest",
        )
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "inconclusive"},
        ):
            self.assertTrue(identity_gate.bibliographic_identity_admitted(
                task, "operator-inspected source", identity_attested=True,
            ))
        self.assertFalse(
            identity_gate.bibliographic_identity_corroborated(
                task, "operator-inspected source",
            )
        )

    def test_controlled_guided_attestation_needs_no_later_identity_task(self):
        task = self._task(
            identity_status="operator_attested", mapping="operator_attested",
            supplied_by="user", supplied_via="controlled_task_answer:answer-1",
        )
        task["source_identity_evidence"].update(
            match_signal="operator_confirmation", match_score=1.0,
        )
        self.assertTrue(identity_gate.bibliographic_identity_admitted(task, "operator source"))
        task["source_identity_evidence"]["supplied_by"] = "agent:codex"
        self.assertFalse(identity_gate.bibliographic_identity_admitted(task, "operator source"))

    def test_operator_attestation_cannot_override_hard_identity_facts(self):
        blocked_resolve_facts = (
            {"status": "identifier_mismatch"},
            {"status": "fabricated"},
            {"status": "unverified", "retracted": True},
            {"status": "unverified", "reference_status_tag": "suspected_fabricated"},
            {"status": "unverified", "fabrication_risk": "HIGH"},
            {"status": "unverified", "identity_conflict": True},
            {"status": "unverified", "metadata_match": {"author_conflict": True}},
            {"status": "unverified", "evidence_profile": {"metadata_match": {"venue_conflict": True}}},
            {"status": "unverified", "evidence_profile": {"best_candidate": {"metadata_match": {"hard_conflicts": ["author", "year"]}}}},
            {"status": "unverified", "identity_context_conflict": True},
        )
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "inconclusive"},
        ):
            for resolve in blocked_resolve_facts:
                with self.subTest(resolve=resolve):
                    task = self._task(resolve=resolve)
                    self.assertIsNotNone(
                        identity_gate.source_identity_attestation_block_reason(
                            task, "operator-inspected source",
                        )
                    )
                    self.assertFalse(identity_gate.bibliographic_identity_admitted(
                        task, "operator-inspected source", identity_attested=True,
                    ))

        relation_conflict = self._task(
            resolve={"status": "unverified"},
            provenance_relation="different_work",
        )
        self.assertEqual(
            identity_gate.source_identity_attestation_block_reason(
                relation_conflict, "operator-inspected source",
            ),
            "unsupported_source_relation",
        )
        for probe in ({"decision": "rejected"}, {}, None):
            with self.subTest(probe=probe), mock.patch.object(
                identity_gate._sources,
                "document_identity_probe",
                return_value=probe,
            ):
                task = self._task(resolve={"status": "unverified"})
                self.assertFalse(identity_gate.bibliographic_identity_admitted(
                    task, "operator-inspected source", identity_attested=True,
                ))

    def test_attestation_never_enables_the_semantic_off_topic_override(self):
        task = self._task(
            identity_status="unverified",
            resolve={"status": "unverified", "matched_title": None},
        )
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "inconclusive"},
        ):
            self.assertTrue(identity_gate.bibliographic_identity_admitted(
                task, "operator-inspected source", identity_attested=True,
            ))
        enriched = {"accepted": True, "outcome": "off_topic"}
        self.assertFalse(identity_gate.apply_off_topic_gate(
            enriched, task, "off_topic", "operator-inspected source",
        ))
        self.assertEqual(enriched, {"accepted": True, "outcome": "off_topic"})

    def test_identity_corroborated_off_topic_degrades_to_uncertain(self):
        task = self._task()
        enriched = {"accepted": True, "outcome": "off_topic"}
        text = "A Deterministic Trial\nSmith et al.\nAbstract\nThe study was conducted."
        identity_gate.apply_off_topic_gate(enriched, task, "off_topic", text)
        self.assertFalse(enriched["accepted"])
        self.assertEqual(enriched["outcome"], "uncertain")
        self.assertEqual(enriched["terminal_cause"], "identity_corroborated_off_topic")

    def test_gate_never_converts_identity_into_support(self):
        task = self._task()
        enriched = {"accepted": True, "outcome": "supports"}
        text = "A Deterministic Trial\nSmith et al.\nAbstract\nThe study was conducted."
        identity_gate.apply_off_topic_gate(enriched, task, "supports", text)
        self.assertEqual(enriched, {"accepted": True, "outcome": "supports"})

    def test_emit_verify_tasks_transports_identity_evidence(self):
        from core.infra.db import RunRepository
        from core.verify.claim_evidence import ClaimEvidenceRuntime

        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.abspath(tmp)
            source_rel = "sources/parsed/1_fulltext_manual.txt"
            source_path = os.path.join(run, source_rel)
            source_text = (
                "A Deterministic Trial\nSmith et al.\nAbstract\n"
                "The study was conducted."
            )
            source_sha256 = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(source_text)

            repo = RunRepository.create(
                run,
                run_id="run-identity-transport",
                input_path="paper.pdf",
                input_sha256="sha-paper",
                accuracy="standard",
                style=None,
                model_id="test-model",
                http_profile="default",
                challenge_mode="off",
                fixture_fingerprint="identity-transport",
            )
            repo.replace_parse_payload(
                manuscript_text="Complete manuscript text.",
                claims=[{
                    "id": "c1",
                    "sentence": "The study was conducted [1].",
                    "context_window": "The study was conducted [1].",
                    "marker_raw": "[1]",
                }],
                references=[
                    {
                        "id": "r1",
                        "ref_number": 1,
                        "raw_entry": "Smith J. A Deterministic Trial. 2020.",
                        "title": "A Deterministic Trial",
                        "year": 2020,
                    }
                ],
                citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
            )
            repo.store_source_text(
                source_text_id="src-identity-transport",
                ref_id="r1",
                identity_key="path:parsed/1_fulltext_manual.txt",
                tier="fulltext",
                origin="manual",
                stored_path=source_rel,
                sha256=source_sha256,
                char_count=len(source_text),
                match_signal="doi",
                match_score=1.0,
                identity_status="exact_identifier",
            )
            repo.upsert_resolve_result(
                "r1",
                {
                    "ref_id": "r1",
                    "status": "resolved",
                    "matched_title": "A Deterministic Trial",
                },
            )
            repo.close()

            info = verify_phase._emit_verify_tasks(
                {"run_dir": run, "model": "test-model"}
            )
            self.assertEqual(info["created"], 1)
            repo = RunRepository.open(run)
            try:
                task = repo.get_task("verify:c1:r1:fulltext_complete")
            finally:
                repo.close()

        payload = task.task_payload
        self.assertEqual(payload["kind"], "claim_evidence")
        self.assertEqual(payload["semantic_contract"], ClaimEvidenceRuntime.contract_id)
        self.assertEqual(payload["source_text_id"], "src-identity-transport")
        self.assertEqual(payload["source_text_sha256"], source_sha256)
        self.assertNotIn("source_text_path", payload)
        self.assertIn("claim_evidence_payload", payload)
        self.assertEqual(
                payload["claim_evidence_payload"]["claim_context"],
                "The study was conducted [1].",
        )
        self.assertNotIn(
            "manuscript_text", payload["claim_evidence_payload"]
        )
        self.assertNotIn("target_record", payload)

    def test_emit_verify_tasks_keeps_weak_identity_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            source_rel = "sources/unrelated.txt"
            source_path = os.path.join(tmp, source_rel)
            source_text = "A different document with unrelated front matter."
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source_text)
            reference = {
                "id": "r4",
                "title": "The cited study",
                "raw_entry": "Smith. The cited study. 2020.",
                "year": 2020,
            }
            entry = {
                "source_text_id": "src-r4",
                "tier": "fulltext",
                "sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                "identity_status": "externally_corroborated_text",
                "match_signal": "title",
                "match_score": 1.0,
                "_identity_reference": reference,
                "_resolve_result": {
                    "status": "resolved",
                    "matched_title": "The cited study",
                },
            }
            repository = mock.Mock()
            repository.list_tasks.return_value = []
            repository.get_task.return_value = None
            repository.get_verification_pair_state.return_value = None
            repository.get_source_text.return_value = SimpleNamespace(
                ref_id="r4", tier="fulltext", mapping=None, supplied_by=None, supplied_via=None,
                sha256=entry["sha256"],
                stored_path=source_rel,
                char_count=len(source_text),
            )
            repository.source_identity_attestation_target.return_value = {
                "ref_id": "r4",
                "source_tier": "fulltext",
                "reference": reference,
                "source_text_id": "src-r4",
                "source_text_sha256": entry["sha256"],
                "source_identity": {
                    "identity_status": entry["identity_status"],
                    "match_signal": entry["match_signal"],
                    "match_score": entry["match_score"],
                },
                "resolve_identity": entry["_resolve_result"],
                "target_sha256": "a" * 64,
            }
            repository.source_identity_attestation_for.return_value = None
            with (
                mock.patch.object(verify_phase, "_repo_open", return_value=repository),
                mock.patch.object(
                    verify_phase,
                    "_verify_pairs",
                return_value=[(
                    {"id": "c4"},
                    reference,
                    "fulltext_complete",
                    source_path,
                    entry,
                )],
                ),
                mock.patch.object(
                    verify_phase,
                    "_selected_contract",
                    return_value="claim-evidence-v1",
                ),
                mock.patch.object(verify_phase, "_claim_evidence_task") as create_task,
            ):
                info = verify_phase._emit_verify_tasks({"run_dir": tmp})

        self.assertEqual(info["created"], 0)
        self.assertEqual(info["identity_created"], 0)
        create_task.assert_not_called()
        repository.create_source_identity_attestation.assert_not_called()
        repository.claim_verification_pair_terminal.assert_called_once_with(
            claim_id="c4",
            ref_id="r4",
            scope="fulltext_complete",
            status="uncertain",
            outcome=None,
            cause="bibliographic_identity_not_corroborated",
            input_generation="",
        )

    def test_emit_verify_tasks_admits_exact_arxiv_with_inconclusive_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            source_rel = "sources/arxiv.txt"
            source_path = os.path.join(tmp, source_rel)
            source_text = "A document whose front matter could not be parsed."
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source_text)
            reference = {
                "id": "r-arxiv",
                "title": "The cited study",
                "raw_entry": "Smith. The cited study. 2020.",
                "year": 2020,
            }
            entry = {
                "source_text_id": "src-arxiv",
                "sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                "identity_status": "exact_arxiv_id_confirmed",
                "match_signal": "identifier",
                "match_score": 1.0,
                "_identity_reference": reference,
                "_resolve_result": {
                    "status": "resolved",
                    "matched_title": "The cited study",
                },
            }
            repository = mock.Mock()
            repository.list_tasks.return_value = []
            repository.get_task.return_value = None
            repository.get_source_text.return_value = SimpleNamespace(
                sha256=entry["sha256"],
                stored_path=source_rel,
                char_count=len(source_text),
            )
            with (
                mock.patch.object(verify_phase, "_repo_open", return_value=repository),
                mock.patch.object(
                    verify_phase,
                    "_verify_pairs",
                    return_value=[(
                        {"id": "c-arxiv"},
                        reference,
                        "fulltext_complete",
                        source_path,
                        entry,
                    )],
                ),
                mock.patch.object(
                    verify_phase,
                    "_selected_contract",
                    return_value="claim-evidence-v1",
                ),
                mock.patch.object(
                    identity_gate._sources,
                    "document_identity_probe",
                    return_value={"decision": "inconclusive"},
                ),
                mock.patch.object(
                    verify_phase,
                    "_claim_evidence_task",
                    return_value={"kind": "claim_evidence"},
                ),
                mock.patch.object(verify_phase, "_create_task") as create_task,
            ):
                info = verify_phase._emit_verify_tasks({"run_dir": tmp})

        self.assertEqual(info["created"], 1)
        create_task.assert_called_once()
        repository.claim_verification_pair_terminal.assert_not_called()

    def test_emit_verify_tasks_admits_validated_resolved_doi_in_front_matter(self):
        with tempfile.TemporaryDirectory() as tmp:
            source_rel = "sources/validated-doi.txt"
            source_path = os.path.join(tmp, source_rel)
            source_text = (
                "A Deterministic Trial\nSmith et al.\n"
                "https://doi.org/10.1000/resolved-work\n"
                "Abstract\nThe study was conducted."
            )
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(source_text)
            reference = {
                "id": "r-doi", "title": "A Deterministic Trial",
                "raw_entry": "Smith J. A Deterministic Trial. 2020.", "year": 2020,
                "ay_surname": "smith",
            }
            entry = {
                "source_text_id": "src-doi",
                "sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                "identity_status": "unverified",
                "_identity_reference": reference,
                "_resolve_result": {
                    "status": "resolved",
                    "matched_title": "Canonical title with a subtitle",
                    "resolved_identifier": {
                        "type": "doi", "value": "10.1000/resolved-work",
                        "validated_via": "crossref",
                    },
                },
            }
            repository = mock.Mock()
            repository.list_tasks.return_value = []
            repository.get_task.return_value = None
            repository.get_source_text.return_value = SimpleNamespace(
                sha256=entry["sha256"], stored_path=source_rel,
                char_count=len(source_text),
            )
            with (
                mock.patch.object(verify_phase, "_repo_open", return_value=repository),
                mock.patch.object(verify_phase, "_verify_pairs", return_value=[(
                    {"id": "c-doi"}, reference, "fulltext_complete", source_path, entry,
                )]),
                mock.patch.object(
                    verify_phase, "_selected_contract", return_value="claim-evidence-v1",
                ),
                mock.patch.object(
                    verify_phase, "_claim_evidence_task", return_value={"kind": "claim_evidence"},
                ),
                mock.patch.object(verify_phase, "_create_task") as create_task,
            ):
                info = verify_phase._emit_verify_tasks({"run_dir": tmp})

        self.assertEqual(info["created"], 1)
        self.assertEqual(info["identity_created"], 0)
        create_task.assert_called_once()
        repository.create_source_identity_attestation.assert_not_called()

    def test_emit_verify_tasks_rejects_unauthorized_user_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            source_rel = "sources/user.txt"
            source_text = "User-supplied source text."
            source_path = os.path.join(tmp, source_rel)
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8") as handle:
                handle.write(source_text)
            reference = {"id": "r-user", "title": "A cited study", "year": 2020}
            entry = {
                "source_text_id": "src-user",
                "sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                "identity_status": "externally_corroborated_text",
                "origin": "user", "mapping": "user_manifest",
                "supplied_by": "user", "supplied_via": "user_manifest",
                "_identity_reference": reference,
                "_resolve_result": {"status": "unverified", "identity_conflict": True},
            }
            repository = mock.Mock()
            repository.list_tasks.return_value = []
            repository.get_task.return_value = None
            repository.get_source_text.return_value = SimpleNamespace(
                sha256=entry["sha256"], stored_path=source_rel,
                char_count=len(source_text),
            )
            repository.source_identity_attestation_target.return_value = {
                "ref_id": "r-user",
                "source_tier": "fulltext",
                "reference": reference,
                "source_text_id": "src-user",
                "source_text_sha256": entry["sha256"],
                "source_identity": {
                    "identity_status": entry["identity_status"],
                    "origin": entry["origin"],
                    "mapping": entry["mapping"],
                    "supplied_by": entry["supplied_by"],
                    "supplied_via": entry["supplied_via"],
                },
                "resolve_identity": entry["_resolve_result"],
                "target_sha256": "b" * 64,
            }
            repository.source_identity_attestation_for.return_value = None
            with (
                mock.patch.object(verify_phase, "_repo_open", return_value=repository),
                mock.patch.object(verify_phase, "_verify_pairs", return_value=[(
                    {"id": "c-user"}, reference, "fulltext_complete", source_path, entry,
                )]),
                mock.patch.object(verify_phase, "_selected_contract", return_value="claim-evidence-v1"),
                mock.patch.object(verify_phase, "_claim_evidence_task", return_value={"kind": "claim_evidence"}),
                mock.patch.object(verify_phase, "_create_task") as create_task,
            ):
                info = verify_phase._emit_verify_tasks({"run_dir": tmp})
        self.assertEqual(info["created"], 0)
        create_task.assert_not_called()
        repository.claim_verification_pair_terminal.assert_called_once()

    def test_cross_reference_uses_antecedent_identity_and_keeps_citing_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            source_rel = "sources/antecedent.txt"
            source_path = os.path.join(tmp, source_rel)
            source_text = (
                "A Distinctive Evaluation of Robust Citation Systems in Clinical Records\n"
                "Jane Smith, Robert Jones\nAbstract\nEvidence."
            )
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(source_text)
            antecedent = {
                "id": "r1",
                "title": "A Distinctive Evaluation of Robust Citation Systems in Clinical Records",
                "raw_entry": "Smith J. A Distinctive Evaluation of Robust Citation Systems in Clinical Records. 2020.",
                "year": 2020,
                "ay_surname": "smith",
            }
            citing_reference = {"id": "r2", "title": "See reference 1"}
            claim = {
                "id": "c-cross-reference",
                "sentence": "Citation systems were evaluated [2].",
                "context_window": "Citation systems were evaluated [2].",
                "marker_raw": "[2]",
            }
            entry = {
                "source_text_id": "src-r1",
                "sha256": hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
                "identity_status": "externally_corroborated_text",
                "match_signal": "title",
                "match_score": 1.0,
                "_identity_reference": antecedent,
                "_resolve_result": {
                    "status": "resolved",
                    "matched_title": antecedent["title"],
                },
            }
            repository = mock.Mock()
            repository.list_tasks.return_value = []
            repository.get_task.return_value = None
            repository.get_verification_pair_state.return_value = None
            repository.get_source_text.return_value = SimpleNamespace(
                sha256=entry["sha256"],
                stored_path=source_rel,
                char_count=len(source_text),
            )
            with (
                mock.patch.object(verify_phase, "_repo_open", return_value=repository),
                mock.patch.object(
                    verify_phase,
                    "_verify_pairs",
                    return_value=[(claim, citing_reference, "fulltext_complete", source_path, entry)],
                ),
                mock.patch.object(
                    verify_phase,
                    "_selected_contract",
                    return_value="claim-evidence-v1",
                ),
                mock.patch.dict(os.environ, {}, clear=True),
                mock.patch.object(verify_phase, "_create_task") as persist_task,
            ):
                info = verify_phase._emit_verify_tasks({"run_dir": tmp})

        self.assertEqual(info["created"], 1)
        task_id, payload = persist_task.call_args.args[2:4]
        self.assertEqual(task_id, "verify:c-cross-reference:r2:fulltext_complete")
        self.assertEqual(payload["ref_id"], "r2")
        self.assertEqual(payload["source_text_id"], "src-r1")
        self.assertEqual(payload["source_text_sha256"], entry["sha256"])
        self.assertEqual(payload["effective_context"]["text"], source_text)
        repository.ensure_verification_pair.assert_called_once_with(
            claim_id="c-cross-reference", ref_id="r2", scope="fulltext_complete",
            input_generation="",
        )

    def test_verify_pairs_prefers_cross_reference_antecedent_entry(self):
        antecedent = {
            "id": "r1",
            "ref_number": 1,
            "title": "Antecedent Study",
            "raw_entry": "Smith. Antecedent Study. 2020.",
        }
        citing_reference = {
            "id": "r2",
            "ref_number": 2,
            "raw_entry": "Id. at 96.",
        }
        antecedent_entry = {
            "stored_as": "sources/antecedent.txt",
            "source_text_id": "src-r1",
        }
        direct_entry = {
            "stored_as": "sources/spurious-cross-reference.txt",
            "source_text_id": "src-r2",
        }
        resolve_map = {
            "r1": {"status": "resolved", "matched_title": "Antecedent Study"},
            "r2": {"status": "resolved", "matched_title": "Id. at 96."},
        }
        parse = {
            "references": [antecedent, citing_reference],
            "claims": [{"id": "c1"}],
            "citations": [{"claim_id": "c1", "ref_id": "r2"}],
        }

        with (
            mock.patch.object(verify_phase, "_load_parse_payload", return_value=parse),
            mock.patch.object(verify_phase, "_load_manifest_payload", return_value={}),
            mock.patch.object(verify_phase, "_resolve_map", return_value=resolve_map),
            mock.patch.object(
                verify_phase,
                "_load_unreadable_payload",
                return_value={"entries": []},
            ),
            mock.patch.object(
                verify_phase._sources,
                "best_for",
                side_effect=lambda _manifest, ref_id: {
                    "r1": antecedent_entry,
                    "r2": direct_entry,
                }.get(ref_id),
            ),
            mock.patch.object(
                verify_phase,
                "_scope_for_source",
                return_value="fulltext_complete",
            ),
        ):
            pairs = verify_phase._verify_pairs("/run")

        self.assertEqual(len(pairs), 1)
        entry = pairs[0][4]
        self.assertEqual(entry["source_text_id"], "src-r1")
        self.assertEqual(entry["_identity_reference"], antecedent)
        self.assertEqual(entry["_resolve_result"], resolve_map["r1"])
        self.assertEqual(entry["cross_reference_pinpoint"], "96")

    def test_verify_pairs_excludes_claimless_link_silent_coverage_marker(self):
        reference = {"id": "r1", "ref_number": 1, "raw_entry": "Smith. Study. 2020."}
        entry = {"stored_as": "sources/r1.txt", "source_text_id": "src-r1"}
        parse = {
            "references": [reference],
            "claims": [{"id": "c1"}],
            "citations": [
                {"claim_id": "c1", "ref_id": "r1"},
                {
                    "claim_id": None,
                    "ref_id": "r1",
                    "ref_number": 1,
                    "provenance": "link_silent_resolved",
                    "marker_raw": "2020",
                },
            ],
        }

        with (
            mock.patch.object(verify_phase, "_load_parse_payload", return_value=parse),
            mock.patch.object(verify_phase, "_load_manifest_payload", return_value={}),
            mock.patch.object(verify_phase, "_resolve_map", return_value={"r1": {}}),
            mock.patch.object(verify_phase, "_load_unreadable_payload", return_value={"entries": []}),
            mock.patch.object(verify_phase._sources, "best_for", return_value=entry),
            mock.patch.object(verify_phase, "_scope_for_source", return_value="fulltext_complete"),
        ):
            pairs = verify_phase._verify_pairs("/run")

        self.assertEqual([(claim["id"], ref["id"]) for claim, ref, *_ in pairs], [("c1", "r1")])

    def test_emit_verify_defaults_to_final_and_rejects_removed_selector(self):
        from core.infra.db import RunRepository
        from core.verify.claim_evidence import ClaimEvidenceRuntime

        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.abspath(tmp)
            source_rel = "sources/parsed/1_fulltext_manual.txt"
            source_path = os.path.join(run, source_rel)
            source_text = "A Deterministic Trial\nSmith et al.\nThe trial reduced risk."
            source_sha256 = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(source_text)
            repo = RunRepository.create(
                run,
                run_id="run-v3-transport",
                input_path="paper.pdf",
                input_sha256="sha-paper",
                accuracy="standard",
                style=None,
                model_id="test-model",
                http_profile="default",
                challenge_mode="off",
                fixture_fingerprint="v3-transport",
            )
            claim = {
                "id": "c1",
                "sentence": "The trial reduced risk [1].",
                "context_window": "The trial reduced risk [1].",
                "claim_scope": "sentence_fragment",
                "marker_raw": "[1]",
                "marker_numbers": [1],
                "order": 1,
                "parser_sentence_index": 0,
                "marker_group_index": 0,
                "marker_group_count": 1,
                "marker_start": 23,
                "marker_end": 26,
            }
            reference = {
                "id": "r1",
                "ref_number": 1,
                "raw_entry": "Smith J. A Deterministic Trial. 2020.",
                "title": "A Deterministic Trial",
                "year": 2020,
            }
            repo.replace_parse_payload(
                manuscript_text="Complete manuscript text.",
                claims=stored_claims([claim]),
                references=[reference],
                citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
            )
            persisted_claim = repo.parse_payload()["claims"][0]
            self.assertEqual(persisted_claim["claim_scope"], "sentence_fragment")
            self.assertEqual(persisted_claim["marker_numbers"], [1])
            repo.store_source_text(
                source_text_id="src-v3-transport",
                ref_id="r1",
                identity_key="path:parsed/1_fulltext_manual.txt",
                tier="fulltext",
                origin="manual",
                stored_path=source_rel,
                sha256=source_sha256,
                char_count=len(source_text),
                match_signal="title",
                match_score=1.0,
                identity_status="exact_identifier",
            )
            repo.upsert_resolve_result(
                "r1",
                {
                    "ref_id": "r1",
                    "status": "resolved",
                    "matched_title": "A Deterministic Trial",
                },
            )
            repo.close()

            with mock.patch.dict(
                os.environ,
                {"CITATION_VERIFIER_VERIFY_CONTRACT": ClaimEvidenceRuntime.contract_id},
                clear=False,
            ):
                info = verify_phase._emit_verify_tasks(
                    {"run_dir": run, "model": "test-model"}
                )
            self.assertEqual(info["created"], 1)
            repo = RunRepository.open(run)
            try:
                task = repo.get_task("verify:c1:r1:fulltext_complete")
                self.assertEqual(
                    repo.get_run_setting("verify_semantic_contract"),
                    ClaimEvidenceRuntime.contract_id,
                )
            finally:
                repo.close()

            payload = task.task_payload
            self.assertEqual(payload["kind"], "claim_evidence")
            self.assertEqual(
                payload["semantic_contract"], ClaimEvidenceRuntime.contract_id
            )
            self.assertEqual(payload["source_text_id"], "src-v3-transport")
            self.assertEqual(payload["source_text_sha256"], source_sha256)
            self.assertNotIn("source_text_path", payload)
            self.assertNotIn("target_record", payload)

            with mock.patch.dict(
                os.environ,
                {"CITATION_VERIFIER_VERIFY_CONTRACT": "removed-contract"},
                clear=False,
            ):
                with self.assertRaises(SystemExit):
                    verify_phase._emit_verify_tasks(
                        {"run_dir": run, "model": "test-model"}
                    )

    def test_accepts_exact_typographic_title_equivalence_only(self):
        cited = (
            "Inflammationbased prognostic scores and neutrophil-tolymphocyte "
            "ratio in patients"
        )
        resolved = (
            "Inflammation-Based prognostic scores and neutrophil-to-lymphocyte "
            "ratio in patients"
        )
        task = self._task()
        task["reference"]["title"] = cited
        task["source_identity_evidence"]["resolve"]["matched_title"] = resolved
        with mock.patch.object(
            identity_gate._sources,
            "document_identity_probe",
            return_value={"decision": "confirmed", "reason_code": "title_author"},
        ):
            self.assertTrue(
                identity_gate.bibliographic_identity_corroborated(task, "")
            )

            task["source_identity_evidence"]["resolve"]["matched_title"] = (
                resolved + " cohort"
            )
            self.assertFalse(
                identity_gate.bibliographic_identity_corroborated(task, "")
            )

    def test_crossref_escaped_html_wrapper_is_closed_title_equivalence_only(self):
        cited = "Inflammation-Based prognostic scores"
        matched = "&lt;p&gt;Inflammation-Based prognostic scores&lt;/p&gt;"

        self.assertTrue(crossref_metadata._titles_exactly_equivalent(cited, matched))
        self.assertFalse(crossref_metadata._titles_exactly_equivalent(
            cited, "&lt;p&gt;Inflammation-Based prognostic scores cohort&lt;/p&gt;",
        ))


class TestStructuralClaimProvenanceGate(unittest.TestCase):
    def test_page_layout_interruption_terminalizes_without_task(self):
        repository = mock.Mock()
        repository.list_tasks.return_value = []
        repository.get_verification_pair_state.return_value = {"input_generation": "b" * 64}
        pairs = [
            (
                {"id": "c1", "structural_provenance": {"boundary_kinds": ["page_layout_interruption"]}},
                {"id": "r1"},
                "fulltext_complete",
                "unused",
                {},
            )
        ]
        with (
            mock.patch.object(verify_phase, "_verify_pairs", return_value=pairs),
            mock.patch.object(verify_phase, "_repo_open", return_value=repository),
            mock.patch.object(verify_phase, "_selected_contract", return_value="claim-evidence-v1"),
            mock.patch.object(verify_phase, "_create_task") as create_task,
        ):
            info = verify_phase._emit_verify_tasks({"run_dir": "unused"})
        self.assertEqual(info["created"], 0)
        create_task.assert_not_called()
        repository.ensure_verification_pair.assert_called_once_with(
            claim_id="c1", ref_id="r1", scope="fulltext_complete",
            input_generation="b" * 64,
        )
        repository.claim_verification_pair_terminal.assert_called_once_with(
            claim_id="c1",
            ref_id="r1",
            scope="fulltext_complete",
            status="uncertain",
            outcome=None,
            cause="structural_claim_contamination",
            input_generation="b" * 64,
        )
        repository.close.assert_called_once()

    def test_other_structural_provenance_follows_normal_task_path(self):
        repository = mock.Mock()
        repository.list_tasks.return_value = []
        repository.get_task.return_value = None
        repository.get_verification_pair_state.return_value = None
        claim = {
            "id": "c-abstract-fallback",
            "sentence": "The study reports a measured effect.",
            "context_window": "The study reports a measured effect.",
            "marker_raw": "[1]",
            "structural_provenance": {"boundary_kinds": ["page_layout_repaired"]},
        }
        abstract_text = "We study a deterministic process and report its measured effect."
        reference = {
            "id": "r-abstract", "title": "Deterministic Process",
            "raw_entry": "Smith. Deterministic Process. 2020.", "year": 2020,
        }
        source_sha256 = hashlib.sha256(abstract_text.encode("utf-8")).hexdigest()
        entry = {
            "source_text_id": "src-r-abstract", "sha256": source_sha256,
            "tier": "abstract", "identity_status": "unverified",
            "match_signal": "title", "match_score": 1.0,
            "_identity_reference": reference,
            "_resolve_result": {
                "status": "resolved", "matched_title": reference["title"],
                "abstract": abstract_text,
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            source_rel = "sources/abstracts/r1.md"
            source_path = os.path.join(tmp, source_rel)
            os.makedirs(os.path.dirname(source_path), exist_ok=True)
            with open(source_path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(abstract_text)
            repository.get_source_text.return_value = SimpleNamespace(
                sha256=source_sha256, stored_path=source_rel,
                char_count=len(abstract_text),
            )
            repository.source_identity_attestation_target.return_value = {
                "source_tier": "abstract", "reference": reference,
                "source_identity": {"identity_status": "unverified"},
                "resolve_identity": {
                    "status": "resolved", "matched_title": reference["title"],
                },
            }
            pairs = [(claim, reference, "abstract_fallback", source_path, entry)]
            with (
                mock.patch.object(verify_phase, "_verify_pairs", return_value=pairs),
                mock.patch.object(verify_phase, "_repo_open", return_value=repository),
                mock.patch.object(verify_phase, "_selected_contract", return_value="claim-evidence-v1"),
                mock.patch.object(verify_phase, "_create_task") as create_task,
            ):
                info = verify_phase._emit_verify_tasks({"run_dir": tmp})
        self.assertEqual(info["created"], 1)
        create_task.assert_called_once()
        task_id, payload = create_task.call_args.args[2:4]
        self.assertEqual(task_id, "verify:c-abstract-fallback:r-abstract:abstract_fallback")
        self.assertEqual(payload["kind"], "claim_evidence")
        self.assertEqual(payload["claim_id"], "c-abstract-fallback")
        self.assertEqual(payload["ref_id"], "r-abstract")
        self.assertEqual(payload["scope"], "abstract_fallback")
        self.assertEqual(payload["source_text_id"], "src-r-abstract")
        self.assertEqual(payload["source_text_sha256"], source_sha256)
        repository.ensure_verification_pair.assert_called_once_with(
            claim_id="c-abstract-fallback", ref_id="r-abstract", scope="abstract_fallback",
            input_generation="",
        )
        repository.claim_verification_pair_terminal.assert_not_called()


class TestClaimEvidenceSourceBinding(unittest.TestCase):
    def test_reads_only_the_run_local_file_bound_to_id_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.join(tmp, "relocated-run")
            stored_path = "sources/parsed/source.txt"
            absolute_path = os.path.join(run, *stored_path.split("/"))
            os.makedirs(os.path.dirname(absolute_path), exist_ok=True)
            source_text = "portable evidence text"
            with open(absolute_path, "w", encoding="utf-8") as handle:
                handle.write(source_text)
            source_sha256 = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
            record = SimpleNamespace(
                sha256=source_sha256,
                stored_path=stored_path,
                char_count=len(source_text),
            )
            repository = SimpleNamespace(
                get_source_text=lambda source_text_id: (
                    record if source_text_id == "source-1" else None
                )
            )

            loaded_record, loaded = verify_phase._read_claim_evidence_source(
                repository,
                run,
                {
                    "source_text_id": "source-1",
                    "source_text_sha256": source_sha256,
                },
            )

            self.assertIs(loaded_record, record)
            self.assertEqual(loaded, source_text)

    def test_rejects_identity_hash_path_and_file_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = os.path.join(tmp, "run")
            stored_path = "sources/parsed/source.txt"
            absolute_path = os.path.join(run, *stored_path.split("/"))
            os.makedirs(os.path.dirname(absolute_path), exist_ok=True)
            source_text = "bound evidence text"
            with open(absolute_path, "w", encoding="utf-8") as handle:
                handle.write(source_text)
            source_sha256 = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
            task = {
                "source_text_id": "source-1",
                "source_text_sha256": source_sha256,
            }

            cases = {
                "missing identity": (
                    None,
                    task,
                    "identity is unavailable",
                ),
                "ledger hash": (
                    SimpleNamespace(
                        sha256="0" * 64,
                        stored_path=stored_path,
                        char_count=len(source_text),
                    ),
                    task,
                    "hashes disagree",
                ),
                "absolute path": (
                    SimpleNamespace(
                        sha256=source_sha256,
                        stored_path=absolute_path,
                        char_count=len(source_text),
                    ),
                    task,
                    "not run-local",
                ),
                "path traversal": (
                    SimpleNamespace(
                        sha256=source_sha256,
                        stored_path="sources/../outside.txt",
                        char_count=len(source_text),
                    ),
                    task,
                    "not run-local",
                ),
            }
            for label, (record, candidate_task, message) in cases.items():
                with self.subTest(label=label):
                    repository = SimpleNamespace(get_source_text=lambda _source_id, row=record: row)
                    with self.assertRaisesRegex(RuntimeError, message):
                        verify_phase._read_claim_evidence_source(
                            repository, run, candidate_task
                        )

            with open(absolute_path, "w", encoding="utf-8") as handle:
                handle.write("tampered evidence")
            record = SimpleNamespace(
                sha256=source_sha256,
                stored_path=stored_path,
                char_count=len(source_text),
            )
            repository = SimpleNamespace(get_source_text=lambda _source_id: record)
            with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
                verify_phase._read_claim_evidence_source(repository, run, task)

    def test_rag_dependency_failure_stops_before_task_creation(self):
        source_text = "Evidence text"
        source_sha256 = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
        unavailable = verify_phase.Bm25DependencyUnavailable(
            "bm25s==0.3.17 is required; install it with "
            "pip install -r requirements-rag.txt"
        )
        env = {
            "CITATION_VERIFIER_VERIFY_CONTEXT_MODE": "extractive_rag",
            "CITATION_VERIFIER_CONTEXT_PROFILE": "large",
            "CITATION_VERIFIER_MAX_SOURCE_CHARS": "12000",
        }

        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(
                verify_phase.ClaimEvidenceRuntime,
                "prepare_task",
                side_effect=unavailable,
            ) as prepare_task,
        ):
            with self.assertRaisesRegex(SystemExit, "requirements-rag.txt"):
                verify_phase._claim_evidence_task(
                    {"id": "claim-1", "sentence": "Claim"},
                    {"id": "ref-1"},
                    "fulltext_complete",
                    source_text,
                    source_text_id="source-1",
                    source_text_sha256=source_sha256,
                )

        settings = prepare_task.call_args.kwargs["context_settings"]
        self.assertEqual(settings.mode, "extractive_rag")
        self.assertEqual(settings.profile, "large")
        self.assertEqual(settings.max_source_chars, 12000)


class TestClaimEvidenceApplicationRouting(unittest.TestCase):
    def _make_run(self, root, run_id):
        from core.infra.db import RunRepository

        run = os.path.abspath(root)
        source_text = "Exact source\nSmith et al.\nComplete source text for the exact claim."
        source_rel = "sources/parsed/1_fulltext_manual.txt"
        source_path = os.path.join(run, source_rel)
        os.makedirs(os.path.dirname(source_path), exist_ok=True)
        with open(source_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(source_text)
        repo = RunRepository.create(
            run,
            run_id=run_id,
            input_path="paper.pdf",
            input_sha256="a" * 64,
            accuracy="standard",
            style=None,
            model_id=None,
            http_profile="default",
            challenge_mode="off",
            fixture_fingerprint="claim-evidence-routing",
        )
        repo.replace_parse_payload(
            manuscript_text="Complete manuscript text.",
            claims=[{
                "id": "c1",
                "sentence": "Exact claim [1].",
                "context_window": "Exact manuscript context [1].",
                "marker_raw": "[1]",
            }],
            references=[
                {
                    "id": "r1",
                    "ref_number": 1,
                    "raw_entry": "Smith J. Exact source. 2020.",
                    "title": "Exact source",
                    "year": 2020,
                }
            ],
            citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
        )
        repo.store_source_text(
            source_text_id=f"{run_id}:source",
            ref_id="r1",
            identity_key="path:parsed/1_fulltext_manual.txt",
            tier="fulltext",
            origin="manual",
            stored_path=source_rel,
                sha256=hashlib.sha256(source_text.encode()).hexdigest(),
                char_count=len(source_text),
                match_signal="title",
                match_score=1.0,
                identity_status="exact_identifier",
            )
        repo.upsert_resolve_result(
            "r1",
            {
                "ref_id": "r1",
                "status": "resolved",
                "matched_title": "Exact source",
            },
        )
        repo.close()
        return run, source_text

    def test_manual_and_autonomous_use_the_same_facade(self):
        from core.infra.db import RunRepository
        from core.verify.claim_evidence import ClaimEvidenceRuntime

        class FakeRuntime:
            def __init__(self):
                self.calls = []
                self.closed = False
                self.aggregate_in_flight = 1

            def execute(self, task, *, source_text, task_id=None):
                self.calls.append((task, source_text))
                return {"status": "accepted"}

            def close(self):
                self.closed = True

        contract = ClaimEvidenceRuntime.contract_id
        for autonomous in (False, True):
            with self.subTest(autonomous=autonomous), tempfile.TemporaryDirectory() as tmp:
                run, source_text = self._make_run(tmp, f"run-routing-{int(autonomous)}")
                runtime = FakeRuntime()
                with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(
                ClaimEvidenceRuntime,
                "for_run",
                return_value=runtime,
            ), mock.patch.object(verify_phase, "_sync_verify_runtime_setting"):
                    os.environ.pop("CITATION_VERIFIER_VERIFY_CONTRACT", None)
                    result = verify_phase.phase_verify(
                        {
                            "run_dir": run,
                            "model": None,
                            "verify_emitted": False,
                            "autonomous": autonomous,
                        }
                    )

                self.assertEqual(result, "report")
                self.assertTrue(runtime.closed)
                self.assertEqual(len(runtime.calls), 1)
                task, observed_source = runtime.calls[0]
                self.assertEqual(observed_source, source_text)
                self.assertEqual(task["kind"], "claim_evidence")
                self.assertEqual(task["semantic_contract"], contract)
                self.assertEqual(
                    task["claim_evidence_payload"],
                    {
                        "claim": "Exact claim [1].",
                        "claim_context": "Exact manuscript context [1].",
                        "citation_marker": "[1]",
                    },
                )
                self.assertEqual(task["effective_context"]["text"], source_text)
                for forbidden in (
                    "target_record",
                    "attribution_contract",
                    "claim_projection",
                ):
                    self.assertNotIn(forbidden, task)

                repo = RunRepository.open(run)
                try:
                    record = repo.get_task("verify:c1:r1:fulltext_complete")
                    self.assertEqual(record.status, "applied")
                    self.assertEqual(record.task_payload["status"], "done")
                    self.assertEqual(repo.get_run_setting("verify_semantic_contract"), contract)
                finally:
                    repo.close()


class TestClaimEvidenceTaskConfiguration(unittest.TestCase):
    def test_typesafe_jury1_context_error_has_actionable_console_message(self):
        class FakeRepository:
            def __init__(self):
                self.closed = False

            def get_run(self):
                return SimpleNamespace(run_id="run-1")

            def close(self):
                self.closed = True

        repository = FakeRepository()
        task = {
            "kind": "claim_evidence",
            "claim_id": "c1",
            "source_text_id": "source-1",
            "source_text_sha256": hashlib.sha256(b"source").hexdigest(),
        }
        with tempfile.TemporaryDirectory() as run, mock.patch.object(
            verify_phase, "_pending_tasks", return_value=[("task-1", task)]
        ), mock.patch.object(
            verify_phase, "_repo_open", return_value=repository
        ), mock.patch.object(
            verify_phase, "_read_claim_evidence_source",
            return_value=(SimpleNamespace(tier="fulltext"), "source"),
        ), mock.patch.object(
            verify_phase.ClaimEvidenceRuntime,
            "for_run",
            side_effect=ConfigError(
                "TypeSafe Jury1 requires extractive_rag context. Set "
                "CITATION_VERIFIER_VERIFY_CONTEXT_MODE=extractive_rag "
                "(optionally with CITATION_VERIFIER_MAX_SOURCE_CHARS=<positive integer>; "
                "blank uses the profile default), or "
                "make every TypeSafe lane Jury2-only with "
                "CITATION_VERIFIER_VERIFY_JURY2_ONLY=typesafe:<jev-model>."
            ),
        ):
            with self.assertRaises(SystemExit) as raised:
                verify_phase._execute_claim_evidence_tasks({"run_dir": run})

        self.assertEqual(
            str(raised.exception),
            "invalid Verify configuration: TypeSafe Jury1 requires "
            "extractive_rag context. Set "
            "CITATION_VERIFIER_VERIFY_CONTEXT_MODE=extractive_rag "
            "(optionally with CITATION_VERIFIER_MAX_SOURCE_CHARS=<positive integer>; "
            "blank uses the profile default), or "
            "make every TypeSafe lane Jury2-only with "
            "CITATION_VERIFIER_VERIFY_JURY2_ONLY=typesafe:<jev-model>.",
        )
        self.assertTrue(raised.exception.__suppress_context__)
        self.assertTrue(repository.closed)


class TestClaimEvidenceTaskConcurrency(unittest.TestCase):
    def _run(self, cap, *, failing=False, checkpointing=False):
        active = 0
        max_active = 0
        lock = threading.Lock()
        checkpoints = []

        class FakeRuntime:
            aggregate_in_flight = cap

            def execute(self, task, *, source_text, task_id=None):
                nonlocal active, max_active
                with lock:
                    active += 1
                    max_active = max(max_active, active)
                time.sleep(0.03 if task["claim_id"] == "c1" else 0.08)
                with lock:
                    active -= 1
                if failing and task["claim_id"] == "c2":
                    raise RuntimeError("worker failed")
                return {"status": "accepted"}

            def close(self):
                pass

        class FakeRepository:
            def __init__(self):
                self.applied = []
                self.settings = {
                    "verify_runtime": {"backend": "openai_compat", "model": "qwen3.5:9b"},
                    "verify_claim_evidence_config": {
                        "providers": [
                            {
                                "name": "openai_compat",
                                "lanes": [{"model": "deepseek-v4-flash"}],
                            }
                        ]
                    },
                }

            def get_run(self):
                return SimpleNamespace(run_id="run-1")

            def get_task(self, handle):
                return SimpleNamespace(status="pending", task_payload={"kind": "claim_evidence"})

            def get_run_setting(self, key):
                return self.settings.get(key)

            def set_run_setting(self, key, value):
                self.settings[key] = value

            def apply_task(self, handle, *, task_payload):
                with lock:
                    if active:
                        raise AssertionError(
                            "task state changed while a Verify worker was active"
                        )
                self.applied.append((handle, task_payload["status"]))

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as run:
            tasks = [
                (f"task-{index}", {
                    "kind": "claim_evidence", "claim_id": f"c{index}",
                    "source_text_id": f"source-{index}",
                    "source_text_sha256": hashlib.sha256(b"source").hexdigest(),
                })
                for index in (1, 2)
            ]
            repository = FakeRepository()
            with mock.patch.object(
                verify_phase, "_pending_tasks", return_value=tasks
            ), mock.patch.object(
                verify_phase, "_repo_open", return_value=repository
            ), mock.patch.object(
                verify_phase.ClaimEvidenceRuntime, "for_run", return_value=FakeRuntime()
            ), mock.patch.object(
                verify_phase, "_read_claim_evidence_source",
                return_value=(SimpleNamespace(tier="fulltext"), "source"),
            ):
                state = {"run_dir": run}
                if checkpointing:
                    def checkpoint(group, handle):
                        self.assertEqual(group, "verify_pair")
                        self.assertEqual(repository.applied[-1], (handle, "done"))
                        checkpoints.append(handle)
                    state["_integrity_unit_checkpoint"] = checkpoint
                if failing:
                    with self.assertRaisesRegex(RuntimeError, "worker failed"):
                        verify_phase._execute_claim_evidence_tasks(state)
                else:
                    self.assertEqual(
                        verify_phase._execute_claim_evidence_tasks(state), 2
                    )
        return max_active, repository.applied, checkpoints

    def test_parallel_dispatch_honors_frozen_aggregate_cap(self):
        max_active, applied, _checkpoints = self._run(2)
        self.assertEqual(max_active, 2)
        self.assertEqual(applied, [("task-1", "done"), ("task-2", "done")])

    def test_single_slot_cap_remains_serial(self):
        max_active, applied, _checkpoints = self._run(1)
        self.assertEqual(max_active, 1)
        self.assertEqual(applied, [("task-1", "done"), ("task-2", "done")])

    def test_worker_error_applies_completed_task_before_propagating(self):
        _max_active, applied, _checkpoints = self._run(2, failing=True)
        self.assertEqual(applied, [("task-1", "done")])

    def test_integrity_checkpoint_mode_is_serial_and_commits_each_pair(self):
        max_active, applied, checkpoints = self._run(2, checkpointing=True)
        self.assertEqual(max_active, 1)
        self.assertEqual(applied, [("task-1", "done"), ("task-2", "done")])
        self.assertEqual(checkpoints, ["task-1", "task-2"])
if __name__ == "__main__":
    unittest.main()
