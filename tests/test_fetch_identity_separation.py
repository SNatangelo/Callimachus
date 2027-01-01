# tests/test_fetch_identity_separation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import tempfile
import unittest
from unittest import mock

from tests._bootstrap import *  # noqa: F401,F403

from core.fetch import queue as fetch_pipeline
from core.fetch.storage import fetch_store


_NATIVE_BODY = (
    "The document presents methods, experiments, results, and a detailed discussion "
    "of the evidence supporting the reported conclusions. "
) * 40


class TestFetchIdentitySeparation(unittest.TestCase):
    def test_article_cited_url_does_not_store_on_resolver_title_alone(self):
        ref = {
            "id": "ref-cited-url-resolver-title",
            "raw_entry": "Chen et al. 2019. 4:64–89.",
            "url": "https://example.test/article",
            "source_type": "article",
        }
        resolved = {"status": "resolved", "matched_title": "Wrong resolver-selected work"}
        text = "Wrong resolver-selected work\n" + _NATIVE_BODY

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run, ref, resolved, text, method="reference_url", source_ref=ref["url"],
            )

        self.assertEqual(result["status"], "identity_inconclusive")
        self.assertEqual(result["corroborate_branch"], "cited_tokens")

    def test_institutional_web_does_not_store_on_resolver_title_alone(self):
        ref = {"id": "ref-web-resolver-title", "raw_entry": "Chen et al. 2019. 4:64–89."}
        resolved = {
            "status": "resolved",
            "matched_title": "Wrong resolver-selected work",
            "identity_basis": "web_search",
        }
        text = "Wrong resolver-selected work\n" + _NATIVE_BODY

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run, ref, resolved, text, method="web", source_ref="https://example.test/report",
            )

        self.assertEqual(result["status"], "identity_inconclusive")
        self.assertEqual(result["corroborate_branch"], "cited_tokens")

    def test_article_cited_url_keeps_citation_token_fallback(self):
        ref = {
            "id": "ref-cited-url-citation-tokens",
            "raw_entry": "Chen policy implementation evidence report 2019.",
            "url": "https://example.test/article",
            "source_type": "article",
        }
        resolved = {"status": "resolved", "matched_title": "Wrong resolver-selected work"}
        text = "Wrong resolver-selected work\n" + (_NATIVE_BODY * 2) + "\nChen policy implementation evidence report 2019."

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run, ref, resolved, text, method="reference_url", source_ref=ref["url"],
            )

        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["identity_status"], "cited_url_unconfirmed")
        self.assertEqual(result["corroborate_branch"], "cited_tokens")

    def test_institutional_web_keeps_citation_token_fallback(self):
        ref = {
            "id": "ref-web-citation-tokens",
            "raw_entry": "Chen policy implementation evidence report 2019.",
        }
        resolved = {
            "status": "resolved",
            "matched_title": "Wrong resolver-selected work",
            "identity_basis": "web_search",
        }
        text = "Wrong resolver-selected work\n" + (_NATIVE_BODY * 2) + "\nChen policy implementation evidence report 2019."

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run, ref, resolved, text, method="web", source_ref="https://example.test/report",
            )

        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["identity_status"], "externally_corroborated_text")
        self.assertEqual(result["corroborate_branch"], "cited_tokens")

    def test_ordinary_resolver_title_confirmation_remains_stored(self):
        ref = {
            "id": "ref-deep-learning",
            "title": "Deep learning",
            "raw_entry": "Ian Goodfellow, Yoshua Bengio, Aaron Courville. Deep learning. MIT Press, 2016.",
        }
        resolved = {
            "status": "resolved",
            "existence_confidence": "low",
            "matched_title": "Deep Learning",
        }
        text = "Deep Learning\nIan Goodfellow\n" + _NATIVE_BODY

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run, ref, resolved, text, method="publisher", source_ref="https://example.test/book",
            )

        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["corroborate_branch"], "resolver_title")

    def test_discovery_ref_can_use_resolved_title_without_replacing_storage_ref(self):
        import core.fetch.service as fetch_mod

        ref = {"id": "ref-provider-boundary", "raw_entry": "Chen et al. 2019. 4:64–89."}
        resolved = {"status": "resolved", "matched_title": "Resolved discovery title"}
        seen = {}

        def direct_rows(provider_ref, _email):
            seen["provider_ref"] = dict(provider_ref)
            return [{"provider": "test", "status": "ok", "items": [{
                "method": "test",
                "text": _NATIVE_BODY,
                "source_ref": "https://example.test/direct",
            }]}]

        def store(_run, storage_ref, *_args, **_kwargs):
            seen["storage_ref"] = dict(storage_ref)
            return {"status": "stored"}

        with tempfile.TemporaryDirectory() as run, \
             mock.patch.object(fetch_mod, "_provider_direct_text_rows", side_effect=direct_rows), \
             mock.patch.object(fetch_mod, "_try_store_fulltext", side_effect=store):
            result = fetch_mod.fetch_fulltext(ref, run, resolved)

        self.assertEqual(result["status"], "stored")
        self.assertEqual(seen["provider_ref"]["title"], "Resolved discovery title")
        self.assertNotIn("title", seen["storage_ref"])

    def test_frozen_context_keeps_cited_ref_and_resolution_fingerprint_input(self):
        from core.fetch.service import _frozen_fetch_context

        ref = {"id": "ref-frozen-boundary", "raw_entry": "Chen et al. 2019. 4:64–89."}
        resolved = {"status": "resolved", "matched_title": "Resolved discovery title"}

        context = _frozen_fetch_context(ref, resolved)

        self.assertEqual(context["reference"], ref)
        self.assertEqual(context["resolution"]["matched_title"], resolved["matched_title"])

    def test_frozen_candidate_storage_uses_cited_ref(self):
        import core.fetch.service as fetch_mod

        ref = {"id": "ref-frozen-candidate", "raw_entry": "Chen et al. 2019. 4:64–89."}
        resolved = {"status": "resolved", "matched_title": "Resolved discovery title"}
        seen = {}

        def process_queue(*, ref, **_kwargs):
            seen["storage_ref"] = dict(ref)
            return {"status": "not_found"}

        with tempfile.TemporaryDirectory() as run, \
             mock.patch.object(fetch_mod._fetch_pipeline, "process_queue", side_effect=process_queue):
            fetch_mod._fetch_frozen_candidate(
                ref,
                run,
                resolved,
                {"url": "https://example.test/frozen.pdf", "kind": "pdf"},
                1,
            )

        self.assertNotIn("title", seen["storage_ref"])

    def test_matching_landing_title_does_not_replace_citation_reference(self):
        ref = {
            "id": "ref-1",
            "title": "Citation-owned title: original subtitle",
            "raw_entry": "Author. Citation-owned title: original subtitle. 2024.",
        }
        captured = {}

        def store(_run, stored_ref, _resolve, _text, **_kwargs):
            captured["ref"] = stored_ref
            return {"status": "stored"}

        deps = fetch_pipeline.FetchPipelineDeps(
            fetch_url=lambda *_args, **_kwargs: None,
            pdf_extract=lambda *_args, **_kwargs: None,
            text_ok=lambda *_args, **_kwargs: True,
            looks_pdf_url=lambda *_args, **_kwargs: False,
            body_looks_html=lambda *_args, **_kwargs: True,
            decode_html=lambda body, *_args, **_kwargs: body,
            decode_textual_body=lambda body, *_args, **_kwargs: body,
            meta_map=lambda _html: {},
            enqueue_landing_candidates=lambda *_args, **_kwargs: None,
            extract_page_text=lambda _html: _NATIVE_BODY,
            is_paywalled_html=lambda _html: False,
            is_challenge_html=lambda _html: False,
            html_fulltext_ok=lambda _html: True,
            classify_html_content=lambda *_args: {
                "content_kind": "fulltext_html", "page_text": _NATIVE_BODY,
            },
            identity_corroboration_text=lambda text, _meta: text,
            origin_for_method=lambda *_args: "test",
            extract_abstract_text=lambda *_args: None,
            store_if_new_abstract=lambda *_args, **_kwargs: None,
            try_store_fulltext=store,
            park_unreadable=lambda *_args, **_kwargs: None,
            landing_identity_profile=lambda *_args: {
                "status": "matched",
                "title": "Landing-page title that differs from the citation",
            },
        )

        outcome = fetch_pipeline._maybe_handle_textual_response(
            deps=deps,
            ref=ref,
            run_dir="run",
            resolve_result={"status": "resolved"},
            queue=[],
            seen=set(),
            failures=[],
            method="publisher",
            strategy="candidate",
            requested_url="https://example.test/work",
            final_url="https://example.test/work",
            html_text="<html></html>",
            status=200,
        )

        self.assertEqual(outcome["trace_outcome"], "stored")
        self.assertIs(captured["ref"], ref)
        self.assertEqual(captured["ref"]["title"], ref["title"])

    def test_landing_metadata_cannot_confirm_wrong_native_document(self):
        ref = {
            "id": "ref-2",
            "title": "Cited work on deterministic retrieval",
            "raw_entry": "Doe. Cited work on deterministic retrieval. 2024.",
            "doi": "10.1234/cited-work",
        }
        wrong_native_text = "Unrelated astronomy catalogue and observations.\n" + _NATIVE_BODY
        landing_metadata = (
            wrong_native_text
            + "\nCited work on deterministic retrieval\n10.1234/cited-work"
        )

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run,
                ref,
                {"status": "resolved", "doi": ref["doi"], "matched_title": ref["title"]},
                wrong_native_text,
                method="publisher",
                source_ref="https://example.test/article",
                corroborate_text=landing_metadata,
            )

        self.assertEqual(result["status"], "identity_inconclusive")
        self.assertEqual(result["corroborate_signal"], "doi")
        self.assertEqual(result["identity_probe"]["decision"], "inconclusive")

    def test_landing_doi_still_corroborates_matching_native_document(self):
        ref = {
            "id": "ref-3",
            "title": "Cited work on deterministic retrieval",
            "raw_entry": "Doe. Cited work on deterministic retrieval. 2024.",
            "doi": "10.1234/cited-work",
        }
        native_text = (
            "Cited work on deterministic retrieval\nJane Doe\n" + _NATIVE_BODY
        )

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run,
                ref,
                {"status": "resolved", "doi": ref["doi"], "matched_title": ref["title"]},
                native_text,
                method="publisher",
                source_ref="https://example.test/article",
                corroborate_text=native_text + "\n10.1234/cited-work",
            )

        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["corroborate_signal"], "doi")

    def test_landing_title_without_identifier_does_not_improve_corroboration(self):
        ref = {
            "id": "ref-4",
            "title": "Cited work on deterministic retrieval",
            "raw_entry": "Doe. Cited work on deterministic retrieval. 2024.",
        }
        wrong_native_text = "Unrelated astronomy catalogue and observations.\n" + _NATIVE_BODY

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run,
                ref,
                {"status": "resolved", "matched_title": ref["title"]},
                wrong_native_text,
                method="publisher",
                source_ref="https://example.test/article",
                corroborate_text=wrong_native_text + "\n" + ref["title"],
            )

        self.assertEqual(result["status"], "identity_mismatch")
        self.assertEqual(result["corroborate_signal"], "tokens")
        self.assertLess(result["corroborate_score"], 1.0)

    def test_landing_pmid_is_not_hidden_by_resolver_title(self):
        ref = {
            "id": "ref-5",
            "title": "Cited work on deterministic retrieval",
            "raw_entry": "Doe. Cited work on deterministic retrieval. 2024.",
            "pmid": "12345678",
        }
        native_text = (
            "Cited work on deterministic retrieval\nJane Doe\n" + _NATIVE_BODY
        )

        with tempfile.TemporaryDirectory() as run:
            result = fetch_store.try_store_fulltext(
                run,
                ref,
                {"status": "resolved", "matched_title": ref["title"]},
                native_text,
                method="publisher",
                source_ref="https://example.test/article",
                corroborate_text=native_text + "\n12345678",
            )

        self.assertEqual(result["status"], "stored")
        self.assertEqual(result["corroborate_signal"], "pmid")


if __name__ == "__main__":
    unittest.main()
