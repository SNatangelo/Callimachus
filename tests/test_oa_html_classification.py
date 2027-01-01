# tests/test_oa_html_classification.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from tests._bootstrap import *  # noqa: F401,F403

import json


def _sustained_article_html(*, marker: str = "Cloudflare") -> str:
    paragraphs = []
    for index, topic in enumerate((
        "background and institutional context",
        "methods and source collection",
        "results and observed changes",
        "limitations and alternative explanations",
        "conclusions and future evaluation",
    ), start=1):
        sentence = (
            f"Section {index} discusses {topic} using independently documented "
            "facts, concrete examples, and enough explanatory detail to preserve "
            "the meaning of the cited webpage for later verification. "
        )
        text = sentence * 4
        if index == 1:
            text += f"The article mentions {marker} as part of its subject matter. "
        paragraphs.append(f"<p>{text}</p>")
    return (
        "<html><head><title>Documented network operations</title></head><body>"
        "<header><p>" + ("Navigation and account controls. " * 30) + "</p></header>"
        "<article>" + "".join(paragraphs) + paragraphs[0] + "</article>"
        "<footer><p>" + ("Related links and legal notices. " * 30) + "</p></footer>"
        "<script>var payload = '<p>script text must never count</p>';</script>"
        "</body></html>"
    )


def _short_article_html(
    *,
    title: str = "The Tubes Are Full of Ted Stevens!",
    year: int = 2006,
    article_type: str = "article",
    paragraph_count: int = 2,
) -> str:
    paragraph = (
        "This concise source article documents the disputed network-policy claim "
        "with direct context, attributed observations, contemporary examples, and "
        "enough connected explanation for a reader to verify what the cited author "
        "actually argued in the publication. "
    ) * 2
    paragraphs = "".join(f"<p>{paragraph}{index}</p>" for index in range(paragraph_count))
    return (
        "<html><head>"
        f"<title>{title}</title>"
        f'<meta property="og:type" content="{article_type}">'
        f'<meta property="og:title" content="{title}">'
        f'<meta property="article:published_time" content="{year}-07-14T16:22:43+00:00">'
        "</head><body><article>"
        f"{paragraphs}"
        "</article></body></html>"
    )


class TestOAHtmlClassification(unittest.TestCase):
    def test_high_precision_metadata_shell_signals_reject_long_shells(self):
        from core.fetch import classify_html_content

        filler = (
            "Bibliographic metadata and navigation details are displayed without "
            "the source body. " * 22
        )
        cases = (
            (
                "https://publisher.example/doi/abs/10.1000/example",
                "Abstract " + filler,
                "explicit abstract route",
            ),
            (
                "https://repository.example/record/1",
                "Cite this APA BIBTEX Harvard RIS Vancouver @article{record "
                + filler,
                "export-only record",
            ),
            (
                "https://repository.example/record/1",
                "Full text not available from this repository. " + filler,
                "fulltext unavailable",
            ),
            (
                "https://repository.example/record/1",
                "Authors Document Type Publication Date Recommended Citation "
                "Downloads Included in "
                + filler,
                "catalogue record",
            ),
            (
                "https://chooser.example/record/1",
                "The publisher supports multiple resolution. The work is available "
                "from the following locations. JSON XML "
                + filler,
                "multiple-resolution chooser",
            ),
            (
                "https://publisher.example/record/1",
                "Full text loading... "
                "<a href='/deliver/fulltext/journal/1'>Read full text</a> "
                + filler,
                "deferred-fulltext placeholder",
            ),
            (
                "https://publisher.example/book/1",
                "Table of Contents "
                "<a href='/book/1/chapter-1'>Open the PDF Link for Chapter 1</a> "
                "<a href='/book/1/chapter-2'>Open the PDF Link for Chapter 2</a> "
                + filler,
                "book toc landing",
            ),
        )
        for url, text, marker in cases:
            with self.subTest(marker=marker):
                profile = classify_html_content(
                    url,
                    f"<html><body><p>{text}</p></body></html>",
                )
                self.assertEqual(profile["content_kind"], "metadata_shell")
                self.assertGreaterEqual(profile["page_chars"], 1200)
                self.assertIn(marker, profile["shell_markers"])

    def test_shell_signals_do_not_mark_sustained_article_as_metadata(self):
        from core.fetch import classify_html_content

        html = _sustained_article_html().replace(
            "</footer>", "Export citation RIS BibTeX EndNote</footer>"
        ).replace(
            "</body>",
            "<section>Authors Document Type Publication Date Recommended Citation "
            "Downloads Included in</section></body>",
        )
        profile = classify_html_content(
            "https://publisher.example/abstract/documented-operations",
            html,
        )
        self.assertEqual(profile["content_kind"], "landing_page")
        self.assertNotIn("explicit abstract route", profile["shell_markers"])
        self.assertNotIn("export-only record", profile["shell_markers"])

    def test_shell_signals_do_not_mark_valid_short_article_as_metadata(self):
        from core.fetch import classify_html_content

        html = _short_article_html().replace(
            "</article>",
            "<footer>Authors Document Type Publication Date Recommended Citation "
            "Downloads</footer></article>",
        )
        profile = classify_html_content(
            "https://publisher.example/abstract/short-article",
            html,
        )

        self.assertEqual(profile["content_kind"], "landing_page")
        self.assertNotIn("explicit abstract route", profile["shell_markers"])
        self.assertNotIn("catalogue record", profile["shell_markers"])

    def test_fulltext_unavailable_variants_classify_long_shell_as_metadata(self):
        from core.fetch import classify_html_content

        filler = "Bibliographic record navigation and citation details only. " * 35
        for phrase in ("Full text not available.", "Full text not currently available."):
            with self.subTest(phrase=phrase):
                profile = classify_html_content(
                    "https://publisher.example/record/1",
                    f"<html><body><p>{phrase} {filler}</p></body></html>",
                )
                self.assertEqual(profile["content_kind"], "metadata_shell")
                self.assertIn("fulltext unavailable", profile["shell_markers"])

        prose = (
            "This structured article paragraph presents methods, evidence, and "
            "analysis sufficient for independent verification. " * 20
        )
        article = "<html><body><article>" + "".join(
            f"<p>{'Full text not currently available was a prior access notice. ' if index == 0 else ''}{prose}</p>"
            for index in range(5)
        ) + "</article></body></html>"
        profile = classify_html_content(
            "https://publisher.example/article/1", article
        )
        self.assertEqual(profile["content_kind"], "fulltext_html")
        self.assertNotIn("fulltext unavailable", profile["shell_markers"])

    def test_access_purchase_shell_signal_and_structured_prose_control(self):
        from core.fetch import classify_html_content

        shell = (
            "Abstract. Get access. Article purchase. "
            "Bibliographic metadata and navigation controls only. " * 35
        )
        profile = classify_html_content(
            "https://publisher.example/article/1",
            f"<html><body><p>{shell}</p></body></html>",
        )
        self.assertEqual(profile["content_kind"], "metadata_shell")
        self.assertIn("abstract/access/purchase shell", profile["shell_markers"])

        prose = (
            "This structured article paragraph provides documented evidence and "
            "analysis sufficient for independent verification. " * 20
        )
        article = " ".join(("Abstract. Get access. Article purchase.", prose))
        html = "<html><body><article>" + "".join(
            f"<p>{article}</p>" for _ in range(5)
        ) + "</article></body></html>"
        profile = classify_html_content("https://publisher.example/article/1", html)
        self.assertEqual(profile["content_kind"], "fulltext_html")
        self.assertNotIn("abstract/access/purchase shell", profile["shell_markers"])

    def test_doi_abstract_and_catalogue_shells_override_superficial_prose_shape(self):
        from core.fetch import classify_html_content

        long_paragraphs = "".join(
            f"<p>{'Abstract and bibliographic summary without source body. ' * 11}{index}</p>"
            for index in range(5)
        )
        cases = (
            (
                "https://publisher.example/abstract/10.1097/example",
                f"<html><body><h1>Abstract</h1>{long_paragraphs}</body></html>",
                "explicit abstract route",
            ),
            (
                "https://repository.example/faculty_scholarship/1281/",
                "<html><body><p>Authors</p><p>Document Type</p>"
                "<p>Publication Date</p><p>Recommended Citation</p>"
                f"{long_paragraphs}</body></html>",
                "catalogue record",
            ),
        )
        for url, html, marker in cases:
            with self.subTest(marker=marker):
                profile = classify_html_content(url, html)
                self.assertEqual(profile["content_kind"], "metadata_shell")
                self.assertIn(marker, profile["shell_markers"])

    def test_sustained_paragraph_profile_ignores_chrome_and_deduplicates(self):
        from core.fetch.extraction import fetch_html

        profile = fetch_html._sustained_paragraph_profile(_sustained_article_html())

        self.assertTrue(profile["eligible"])
        self.assertEqual(profile["paragraphs_80"], 5)
        self.assertEqual(profile["paragraphs_200"], 5)
        self.assertEqual(profile["paragraphs_400"], 5)
        self.assertNotIn("Navigation and account controls", profile["text"])
        self.assertNotIn("Related links and legal notices", profile["text"])
        self.assertNotIn("script text must never count", profile["text"])
        self.assertEqual(len(profile["text"].split("\n\n")), 5)

    def test_sustained_paragraph_profile_keeps_prose_under_layout_roots(self):
        from core.fetch.extraction import fetch_html

        paragraphs = "".join(
            f"<p>{'Documented article prose with evidence and analysis. ' * 9}{index}</p>"
            for index in range(5)
        )
        html = (
            '<html class="layout-article-with-sidebar"><body class="static-header">'
            '<main class="article-sidebar"><article class="pt-header-height">'
            f"{paragraphs}"
            "</article>"
            f"<div class=\"sidebar\"><p>{'Related navigation link. ' * 30}</p></div>"
            "</main></body></html>"
        )

        profile = fetch_html._sustained_paragraph_profile(html)

        self.assertTrue(profile["eligible"])
        self.assertEqual(profile["paragraphs_80"], 5)
        self.assertNotIn("Related navigation link", profile["text"])

    def test_sustained_paragraph_profile_requires_every_structural_threshold(self):
        from core.fetch.extraction import fetch_html

        rich = "Detailed source paragraph with documented evidence and analysis. " * 9
        only_four = "<html><body>" + "".join(f"<p>{rich}{i}</p>" for i in range(4)) + "</body></html>"
        five_short = "<html><body>" + "".join(
            f"<p>{'Short but readable source sentence. ' * 3}{i}</p>" for i in range(5)
        ) + "</body></html>"

        four_profile = fetch_html._sustained_paragraph_profile(only_four)
        short_profile = fetch_html._sustained_paragraph_profile(five_short)

        self.assertFalse(four_profile["eligible"])
        self.assertEqual(four_profile["paragraphs_80"], 4)
        self.assertFalse(short_profile["eligible"])
        self.assertEqual(short_profile["paragraphs_200"], 0)
        self.assertEqual(short_profile["paragraphs_400"], 0)

    def test_short_article_profile_is_distinct_from_sustained_prose(self):
        from core.fetch.extraction import fetch_html

        profile = fetch_html._sustained_paragraph_profile(_short_article_html())

        self.assertFalse(profile["eligible"])
        self.assertTrue(profile["short_article_eligible"])
        self.assertGreaterEqual(profile["chars"], 800)
        self.assertLess(profile["chars"], 1200)
        self.assertEqual(profile["paragraphs_200"], 2)
        self.assertEqual(profile["paragraphs_400"], 2)
        self.assertEqual(profile["candidate_text"].count("\n\n"), 1)

    @pytest.mark.usefixtures("unknown_work")
    def test_explicit_short_article_requires_structural_and_metadata_identity(self):
        import core.fetch.service as fetch_mod
        import core.resolve.sources as sources_mod
        from core.fetch import classify_html_content, fetch_fulltext

        url = "https://reason.example/2006/07/14/the-tubes-are-full"
        valid_html = _short_article_html()
        self.assertEqual(
            classify_html_content(url, valid_html)["content_kind"],
            "landing_page",
        )
        cases = (
            ("valid", valid_html, "The Tubes Are Full of Ted Stevens!", 2006, True),
            ("not article metadata", _short_article_html(article_type="website"),
             "The Tubes Are Full of Ted Stevens!", 2006, False),
            ("title mismatch", valid_html, "A Different Article", 2006, False),
            ("year mismatch", valid_html, "The Tubes Are Full of Ted Stevens!", 2007, False),
            ("one long paragraph", _short_article_html(paragraph_count=1),
             "The Tubes Are Full of Ted Stevens!", 2006, False),
        )
        original_fetch = fetch_mod._fetch_url
        try:
            for label, html, title, year, should_store in cases:
                with self.subTest(label=label):
                    fetch_mod._fetch_url = lambda requested, _html=html, **_kwargs: {
                        "status": 200,
                        "body": _html.encode("utf-8"),
                        "content_type": "text/html; charset=utf-8",
                        "url": requested,
                    }
                    with tempfile.TemporaryDirectory() as run:
                        os.makedirs(os.path.join(run, "sources"), exist_ok=True)
                        result = fetch_fulltext(
                            {
                                "id": "explicit-short-article-" + label.replace(" ", "-"),
                                "ref_number": 25,
                                "url": url,
                                "source_type": "webpage",
                                "title": title,
                                "year": year,
                                "raw_entry": f"{title}. {year}.",
                            },
                            run,
                            {
                                "status": "unverified",
                                "via": "crossref_metadata",
                                "matched_title": "Letter to Ted Stevens re: prohibition on torture",
                                "fulltext_exists": "unknown",
                            },
                        )
                        manifest = sources_mod.load_manifest(run)

                    self.assertEqual(result.get("status") == "stored", should_store)
                    fulltexts = [
                        row for row in manifest.get("entries", [])
                        if row.get("tier") == "fulltext"
                    ]
                    self.assertEqual(bool(fulltexts), should_store)
                    if should_store:
                        self.assertEqual(
                            result.get("extract_method"),
                            "html:explicit-webpage-short-article",
                        )
                        self.assertEqual(
                            fulltexts[0].get("extraction_method"),
                            "html:explicit-webpage-short-article",
                        )
        finally:
            fetch_mod._fetch_url = original_fetch

    def test_explicit_webpage_landing_uses_sustained_paragraph_fallback(self):
        import core.fetch.service as fetch_mod
        import core.resolve.sources as sources_mod
        from core.fetch import classify_html_content, fetch_fulltext

        html = _sustained_article_html()
        self.assertEqual(
            classify_html_content("https://example.org/documented-operations", html)["content_kind"],
            "landing_page",
        )
        original_fetch = fetch_mod._fetch_url
        try:
            fetch_mod._fetch_url = lambda url, **_kwargs: {
                "status": 200,
                "body": html.encode("utf-8"),
                "content_type": "text/html; charset=utf-8",
                "url": url,
            }
            with tempfile.TemporaryDirectory() as run:
                os.makedirs(os.path.join(run, "sources"), exist_ok=True)
                result = fetch_fulltext(
                    {
                        "id": "explicit-webpage-paragraph-recovery",
                        "ref_number": 17,
                        "url": "https://example.org/documented-operations",
                        "source_type": "webpage",
                        "title": None,
                        "raw_entry": "Documented network operations",
                    },
                    run,
                    {"status": "unverified", "fulltext_exists": "unknown"},
                )
                manifest = sources_mod.load_manifest(run)

            self.assertEqual(result["status"], "stored")
            self.assertEqual(
                result["extract_method"],
                "html:explicit-webpage-paragraph-fallback",
            )
            entry = next(row for row in manifest["entries"] if row.get("tier") == "fulltext")
            self.assertEqual(
                entry["extraction_method"],
                "html:explicit-webpage-paragraph-fallback",
            )
            self.assertTrue(any(
                attempt.get("outcome") == "stored"
                and attempt.get("html_content_kind") == "fulltext_html"
                for attempt in result["fetch_trace"]["execution"]["attempts"]
            ))
        finally:
            fetch_mod._fetch_url = original_fetch

    def test_sustained_paragraph_fallback_rejects_a_different_final_route(self):
        import core.fetch.service as fetch_mod
        import core.resolve.sources as sources_mod
        from core.fetch import fetch_fulltext

        html = _sustained_article_html()
        original_fetch = fetch_mod._fetch_url
        try:
            fetch_mod._fetch_url = lambda _url, **_kwargs: {
                "status": 200,
                "body": html.encode("utf-8"),
                "content_type": "text/html; charset=utf-8",
                "url": "https://example.org/different-resource",
            }
            with tempfile.TemporaryDirectory() as run:
                os.makedirs(os.path.join(run, "sources"), exist_ok=True)
                result = fetch_fulltext(
                    {
                        "id": "explicit-webpage-route-mismatch",
                        "ref_number": 18,
                        "url": "https://example.org/documented-operations",
                        "source_type": "webpage",
                        "title": None,
                        "raw_entry": "Documented network operations",
                    },
                    run,
                    {"status": "unverified", "fulltext_exists": "unknown"},
                )
                manifest = sources_mod.load_manifest(run)

            self.assertNotEqual(result["status"], "stored")
            self.assertFalse(any(
                row.get("tier") == "fulltext" for row in manifest.get("entries", [])
            ))
        finally:
            fetch_mod._fetch_url = original_fetch

    def test_sustained_paragraph_fallback_never_runs_outside_its_terminal_boundary(self):
        import core.fetch.service as fetch_mod
        from core.fetch import fetch_fulltext
        from core.fetch.extraction import fetch_html

        landing_html = _sustained_article_html()
        cases = (
            ("non-web source", landing_html, "article", "https://example.org/article", False),
            (
                "paywall",
                landing_html.replace("</body>", "<div>Subscription required.</div></body>"),
                "webpage",
                "https://example.org/paywalled",
                False,
            ),
            ("metadata shell", landing_html, "webpage", "https://example.org/login", False),
            (
                "challenge",
                landing_html.replace(
                    "<title>Documented network operations</title>",
                    "<title>Just a moment...</title>",
                ),
                "webpage",
                "https://example.org/challenge-page",
                False,
            ),
            (
                "already classified full text",
                _sustained_article_html(marker="a benign network provider"),
                "webpage",
                "https://example.org/already-fulltext",
                True,
            ),
        )
        original_fetch = fetch_mod._fetch_url
        original_profile = fetch_html._sustained_paragraph_profile

        def unexpected_fallback(_html):
            raise AssertionError("paragraph fallback crossed its terminal boundary")

        try:
            fetch_html._sustained_paragraph_profile = unexpected_fallback
            for label, html, source_type, url, should_store in cases:
                with self.subTest(label=label):
                    fetch_mod._fetch_url = lambda requested, **_kwargs: {
                        "status": 200,
                        "body": html.encode("utf-8"),
                        "content_type": "text/html; charset=utf-8",
                        "url": requested,
                    }
                    with tempfile.TemporaryDirectory() as run:
                        os.makedirs(os.path.join(run, "sources"), exist_ok=True)
                        result = fetch_fulltext(
                            {
                                "id": "boundary-" + label.lower().replace(" ", "-"),
                                "ref_number": 19,
                                "url": url,
                                "source_type": source_type,
                                "title": None,
                                "raw_entry": label,
                            },
                            run,
                            {"status": "unverified", "fulltext_exists": "unknown"},
                        )
                    self.assertEqual(result.get("status") == "stored", should_store)
                    if should_store:
                        self.assertEqual(result.get("extract_method"), "html")
        finally:
            fetch_mod._fetch_url = original_fetch
            fetch_html._sustained_paragraph_profile = original_profile

    def test_sustained_paragraph_fallback_never_overrides_identifier_conflict(self):
        import dataclasses

        import core.fetch.service as fetch_mod
        from core.fetch.queue import _maybe_handle_textual_response

        html = _sustained_article_html().replace(
            "</head>", '<meta name="citation_doi" content="10.1000/different"></head>',
        )

        def unexpected_fallback(_html):
            raise AssertionError("identifier conflict must stop before paragraph recovery")

        ref = {
            "id": "conflicting-webpage",
            "ref_number": 20,
            "doi": "10.1000/expected",
            "url": "https://example.org/documented-operations",
            "source_type": "webpage",
            "title": "Documented network operations",
            "raw_entry": "Documented network operations. doi:10.1000/expected",
        }
        deps = dataclasses.replace(
            fetch_mod._pipeline_deps(email=None, fetch_url=lambda *_args, **_kwargs: None, ref=ref),
            sustained_paragraph_profile=unexpected_fallback,
        )
        with tempfile.TemporaryDirectory() as run:
            os.makedirs(os.path.join(run, "sources"), exist_ok=True)
            outcome = _maybe_handle_textual_response(
                deps=deps,
                ref=ref,
                run_dir=run,
                resolve_result={"status": "resolved", "doi": "10.1000/expected"},
                queue=[],
                seen=set(),
                failures=[],
                method="reference_url",
                strategy="test",
                requested_url=ref["url"],
                final_url=ref["url"],
                html_text=html,
                status=200,
            )

        self.assertEqual(outcome["trace_outcome"], "identity_mismatch")
        self.assertEqual(outcome["last_identity"]["status"], "identity_mismatch")

    def test_erc_like_teaser_articles_do_not_hide_substantial_main_content(self):
        from core.fetch.extraction import fetch_html

        teasers = "".join(
            f"<article>News teaser {index}: ERC funding update.</article>"
            for index in range(26)
        )
        main = "European Research Council funding opportunities and programme guidance. " * 55
        html = f"<html><body>{teasers}<main>{main}</main></body></html>"

        self.assertEqual(fetch_html.extract_page_text(html), main.strip())
        self.assertTrue(fetch_html.html_fulltext_ok(fetch_html.extract_page_text(html)))

    def test_erc_like_explicit_webpage_is_stored_end_to_end_from_exact_route(self):
        import core.fetch.service as fetch_mod
        from core.fetch import fetch_fulltext

        teasers = "".join(f"<article>News teaser {index}.</article>" for index in range(26))
        main = "European Research Council grants, funding opportunities, and programme guidance. " * 55
        html = f"<html><body>{teasers}<main>{main}</main></body></html>"
        original_fetch = fetch_mod._fetch_url
        try:
            fetch_mod._fetch_url = lambda url, **_kwargs: {
                "status": 200,
                "body": html.encode("utf-8"),
                "content_type": "text/html; charset=utf-8",
                "url": url,
            }
            with tempfile.TemporaryDirectory() as run:
                os.makedirs(os.path.join(run, "sources"), exist_ok=True)
                result = fetch_fulltext(run_dir=run, ref={
                    "id": "erc-homepage", "ref_number": 12,
                    "url": "https://erc.example.eu/homepage", "source_type": "webpage",
                    "title": None, "raw_entry": "European Research Council homepage",
                }, resolve_result={"status": "unverified", "fulltext_exists": "unknown"})
            self.assertEqual(result["status"], "stored")
            self.assertEqual(result["method"], "reference_url")
            self.assertEqual(result["extract_method"], "html")
        finally:
            fetch_mod._fetch_url = original_fetch

    def test_erc_like_linked_unrelated_pdf_remains_identity_inconclusive(self):
        import core.fetch.service as fetch_mod
        import core.fetch.extraction.pdf as pdf_mod
        import core.resolve.sources as sources_mod
        from core.fetch import fetch_fulltext

        landing = "<html><body><main>ERC resource <a href='/documents/other.pdf'>PDF</a></main></body></html>"
        original_fetch, original_extract = fetch_mod._fetch_url, pdf_mod.extract
        original_corroborate, original_probe = sources_mod.corroborate, sources_mod.document_identity_probe
        try:
            def fake_fetch(url, **_kwargs):
                if url.endswith("other.pdf"):
                    return {"status": 200, "body": b"%PDF-1.4", "content_type": "application/pdf", "url": url}
                return {"status": 200, "body": landing.encode(), "content_type": "text/html", "url": url}

            fetch_mod._fetch_url = fake_fetch
            pdf_mod.extract = lambda _path: ("Unrelated annual report text. " * 100, "pdfminer")
            sources_mod.corroborate = lambda *_args, **_kwargs: ("tokens", 1.0)
            sources_mod.document_identity_probe = lambda *_args, **_kwargs: {
                "ok": False, "decision": "inconclusive", "reason": "unrelated PDF front matter",
            }
            with tempfile.TemporaryDirectory() as run:
                os.makedirs(os.path.join(run, "sources"), exist_ok=True)
                result = fetch_fulltext({
                    "id": "erc-pdf", "ref_number": 13, "url": "https://erc.example.eu/homepage",
                    "source_type": "webpage", "title": "ERC funding programme", "raw_entry": "ERC funding programme",
                }, run, {"status": "unverified", "fulltext_exists": "unknown"})
            self.assertEqual(result["status"], "identity_inconclusive")
            self.assertTrue(any(
                row.get("kind") == "pdf" and row.get("outcome") == "identity_inconclusive"
                for row in result["fetch_trace"]["execution"]["attempts"]
            ))
        finally:
            fetch_mod._fetch_url, pdf_mod.extract = original_fetch, original_extract
            sources_mod.corroborate, sources_mod.document_identity_probe = original_corroborate, original_probe

    def test_explicit_webpage_host_only_redirect_is_identity_inconclusive(self):
        from core.fetch.storage import fetch_store

        with tempfile.TemporaryDirectory() as run:
            os.makedirs(os.path.join(run, "sources"), exist_ok=True)
            result = fetch_store.try_store_fulltext(
                run,
                {
                    "id": "erc-webpage",
                    "url": "https://erc.example.eu/programme",
                    "source_type": "webpage",
                    "title": None,
                    "raw_entry": "ERC programme",
                },
                {"status": "unverified"},
                "ERC programme overview and funding calls. " * 100,
                method="reference_url",
                source_ref="https://erc.example.eu/",
                extract_method="html",
            )

        self.assertEqual(result["status"], "identity_inconclusive")
        self.assertEqual(result["reason_code"], "cited_url_route_mismatch")

    def test_login_and_search_pages_are_metadata_shells_even_when_navigation_is_long(self):
        from core.fetch import classify_html_content

        navigation = "Sign in to search results and manage your account. " * 120
        profile = classify_html_content(
            "https://example.org/search?q=climate", f"<html><body><main>{navigation}</main></body></html>"
        )

        self.assertEqual(profile["content_kind"], "metadata_shell")
        self.assertIn("login/search shell", profile["shell_markers"])

    def test_single_sign_in_navigation_does_not_hide_article_body(self):
        from core.fetch import classify_html_content

        body = "Substantial research article body with methods, results, and discussion. " * 80
        profile = classify_html_content(
            "https://example.org/articles/important-study",
            f"<html><body><nav>Sign in</nav><main>{body}</main></body></html>",
        )

        self.assertEqual(profile["content_kind"], "fulltext_html")

    def test_explicit_webpage_allows_same_route_http_to_https_upgrade(self):
        from core.fetch.storage import fetch_store

        with tempfile.TemporaryDirectory() as run:
            os.makedirs(os.path.join(run, "sources"), exist_ok=True)
            result = fetch_store.try_store_fulltext(
                run,
                {"id": "web", "url": "http://example.org/page", "source_type": "webpage"},
                {"status": "unverified"},
                "Substantial cited webpage body. " * 100,
                method="reference_url",
                source_ref="https://example.org/page",
                extract_method="html",
            )

        self.assertEqual(result["status"], "stored")

    def test_github_feature_flag_captcha_is_not_a_challenge(self):
        from core.fetch.extraction import fetch_html

        html = """
        <html><head><title>Repository · GitHub</title></head><body>
          <main><h1>Example repository</h1><p>Normal repository content.</p></main>
          <script>window.flags = {octocaptcha_origin_optimization: true};</script>
        </body></html>
        """

        self.assertFalse(fetch_html.is_challenge_html(html))

    def test_fastly_client_challenge_requires_asset_fingerprint(self):
        from core.fetch.extraction import fetch_html

        challenge = """
        <html><head><title>Client Challenge</title></head><body>
          <script src="/_fs-ch-1T1wmsGaOgGaSxcX/assets/script.js"></script>
        </body></html>
        """
        ordinary_page = """
        <html><head><title>Client Challenge</title></head><body>
          <main><p>A normal article discussing a client challenge.</p></main>
        </body></html>
        """

        self.assertTrue(fetch_html.is_challenge_html(challenge))
        self.assertFalse(fetch_html.is_challenge_html(ordinary_page))

    def test_project_muse_verification_title_is_scoped(self):
        from core.fetch.extraction import fetch_html

        challenge = """
        <html><head><title>Project MUSE -- Verification required!</title></head>
        <body><p>Your request must be verified before continuing.</p></body></html>
        """
        unrelated = """
        <html><head><title>Verification required!</title></head>
        <body><p>An ordinary application workflow.</p></body></html>
        """

        self.assertTrue(fetch_html.is_challenge_html(challenge))
        self.assertFalse(fetch_html.is_challenge_html(unrelated))

    def test_realistic_captcha_challenge_markup_is_detected(self):
        from core.fetch.extraction import fetch_html

        html = """
        <html><head><title>Security verification captcha</title></head><body>
          <form action="/captcha/verify" id="captcha-form">
            <label>Complete the captcha to verify you are human.</label>
          </form>
        </body></html>
        """

        self.assertTrue(fetch_html.is_challenge_html(html))

    def test_challenge_page_does_not_expose_description_as_abstract(self):
        from core.fetch.extraction import fetch_html

        html = """
        <html><head>
          <title>Just a moment...</title>
          <meta name="description" content="This is a long page summary which must never be promoted to an abstract merely because it is present in metadata and has enough alphabetic text to pass the quality threshold.">
        </head><body>Enable JavaScript and cookies to continue. Security verification.</body></html>
        """
        meta = fetch_html.meta_map(html)

        self.assertTrue(fetch_html.is_challenge_html(html))
        self.assertIsNone(fetch_html.extract_abstract_text(html, meta))

    def test_generic_description_is_never_an_abstract_source(self):
        from core.fetch.extraction import fetch_html

        html = """
        <html><head><meta name="description" content="This long catalogue description is not a source abstract even when the page mentions abstract records and contains enough prose to satisfy a length threshold."></head>
        <body><main>Browse abstract records, citation exports, and related items.</main></body></html>
        """

        self.assertIsNone(fetch_html.extract_abstract_text(html, fetch_html.meta_map(html)))

    def test_generic_dc_description_is_not_an_abstract_but_dcterms_abstract_is(self):
        from core.fetch.extraction import fetch_html

        prose = "This explicitly labelled abstract has enough detail about methods, results, limitations, and interpretation to clear the minimum abstract quality threshold."
        generic = '<meta name="dc.description" content="%s">' % prose
        labelled = '<meta name="dcterms.abstract" content="%s">' % prose

        self.assertIsNone(fetch_html.extract_abstract_text(generic, fetch_html.meta_map(generic)))
        self.assertEqual(fetch_html.extract_abstract_text(labelled, fetch_html.meta_map(labelled)), prose)

    def test_metadata_shell_visible_abstract_is_not_promoted(self):
        from core.fetch import classify_html_content

        abstract = (
            "This visible abstract describes the study population, methods, outcomes, "
            "limitations, and interpretation in enough detail to pass the abstract gate. "
        ) * 2
        shell = f"""
        <html><body><main>
          <div>Home Collections Hosted Content Basic Edition</div>
          <h1>Expected trial report</h1><h2>Abstract</h2><p>{abstract}</p>
          <div>References Cited By Index Terms Comments Review History</div>
          <a href="/paper.pdf">Download PDF</a>
        </main></body></html>
        """

        profile = classify_html_content("https://catalog.example.org/record/42", shell)

        self.assertEqual(profile["content_kind"], "metadata_shell")
        self.assertEqual(profile["abstract_source"], "visible")

    def test_repository_bibliographic_record_is_not_fulltext_html(self):
        from core.fetch import classify_html_content

        metadata_chrome = (
            "Export BibTeX EndNote RefWorks CC0 version of this metadata. "
            "Journal article. Publication status: Published. Actions Email Cite. "
            "Copy APA Style. Copy MLA Style. Copy Chicago Style. Authors. "
            "Bibliographic Details. Journal Volume Issue Pages Publication date ISSN. "
            "Source identifiers: 79232. Local pid: pubs:79232. Terms of use. "
        )
        html = """
        <html><body><main>
          <h1>A proposal for structured reporting of randomized controlled trials</h1>
          <p>%s</p>
        </main></body></html>
        """ % (metadata_chrome * 8)

        profile = classify_html_content(
            "https://ora.ox.ac.uk/objects/uuid:740095f5-373c-4c96-80e4-5e3bcd6745c9",
            html,
        )

        self.assertEqual(profile["content_kind"], "metadata_shell")
        self.assertIn("metadata/discovery shell", profile["shell_markers"])

    def test_metadata_shell_explicit_abstract_metadata_remains_eligible(self):
        from core.fetch import classify_html_content

        abstract = (
            "This explicit metadata abstract describes the study population, methods, "
            "outcomes, limitations, and interpretation in enough detail to pass review. "
        ) * 2
        shell = f"""
        <html><head><meta name="citation_abstract" content="{abstract}"></head><body><main>
          <div>Home Collections Hosted Content Basic Edition</div>
          <h1>Expected trial report</h1><h2>Abstract</h2><p>{abstract}</p>
          <div>References Cited By Index Terms Comments Review History</div>
          <a href="/paper.pdf">Download PDF</a>
        </main></body></html>
        """

        profile = classify_html_content("https://catalog.example.org/record/42", shell)

        self.assertEqual(profile["content_kind"], "abstract_html")
        self.assertEqual(profile["abstract_source"], "metadata")

    def test_metadata_shell_article_jsonld_abstract_remains_eligible(self):
        from core.fetch import classify_html_content

        abstract = (
            "This JSON-LD abstract describes the study population, methods, outcomes, "
            "limitations, and interpretation in enough detail to pass review. "
        ) * 2
        shell = f"""
        <html><head><script type="application/ld+json">
          {{"@context":"https://schema.org", "@type":"ScholarlyArticle", "abstract": {json.dumps(abstract)}}}
        </script></head><body><main>
          <div>Home Collections Hosted Content Basic Edition</div>
          <h1>Expected trial report</h1><h2>Abstract</h2><p>{abstract}</p>
          <div>References Cited By Index Terms Comments Review History</div>
          <a href="/paper.pdf">Download PDF</a>
        </main></body></html>
        """

        profile = classify_html_content("https://catalog.example.org/record/42", shell)

        self.assertEqual(profile["content_kind"], "abstract_html")
        self.assertEqual(profile["abstract_source"], "metadata")

    def test_metadata_shell_visible_abstract_needs_exact_identifier_match(self):
        from core.fetch.extraction import fetch_html
        from core.fetch.queue import _metadata_shell_abstract_ok

        ref = {"doi": "10.1000/expected", "title": "Expected trial report"}
        matched = fetch_html.landing_identity_profile(
            ref,
            {},
            fetch_html.meta_map(
                '<meta name="dc.identifier" content="doi:10.1000/expected">'
                '<meta name="citation_title" content="Expected trial report">'
            ),
        )
        unconfirmed = fetch_html.landing_identity_profile(
            {"title": "Expected trial report"},
            {},
            fetch_html.meta_map(
                '<meta name="citation_title" content="Expected trial report">'
            ),
        )
        candidate_only = fetch_html.landing_identity_profile(
            {"title": "Expected trial report"},
            {},
            fetch_html.meta_map(
                '<meta name="dc.identifier" content="doi:10.1000/candidate-only">'
                '<meta name="citation_title" content="Expected trial report">'
            ),
            candidate_context={"identifiers": {"doi": "10.1000/candidate-only"}},
        )

        self.assertEqual((matched["status"], matched["matched_scheme"]), ("matched", "doi"))
        self.assertTrue(_metadata_shell_abstract_ok(matched, "visible"))
        self.assertEqual(unconfirmed["status"], "unconfirmed")
        self.assertFalse(_metadata_shell_abstract_ok(unconfirmed, "visible"))
        self.assertEqual(candidate_only["expected_identifier_sources"]["doi"], "candidate")
        self.assertFalse(_metadata_shell_abstract_ok(candidate_only, "visible"))

    def test_doi_redirect_alias_requires_canonical_metadata_on_final_landing(self):
        from core.fetch.extraction import fetch_html

        short_doi = "10.1001/jama.272.24.1926"
        canonical_doi = "10.1001/jama.1994.03520240054041"
        final_url = "https://jamanetwork.com/journals/jama/fullarticle/385643"
        meta = fetch_html.meta_map(
            '<meta name="citation_doi" content="%s"><meta name="citation_title" content="Expected JAMA work">'
            '<meta name="citation_pdf_url" content="articlepdf/385643.pdf">' % canonical_doi
        )
        profile = fetch_html.landing_identity_profile(
            {"doi": short_doi, "title": "Expected JAMA work"}, {}, meta,
            requested_url="https://doi.org/10.1001%2Fjama.272.24.1926",
            final_url=final_url,
        )

        self.assertEqual(profile["status"], "matched")
        self.assertEqual(profile["matched_scheme"], "doi_redirect_alias")
        self.assertEqual(profile["canonical_doi"], canonical_doi)
        self.assertEqual(profile["pdf_url"], "https://jamanetwork.com/journals/jama/fullarticle/articlepdf/385643.pdf")

    def test_doi_redirect_with_different_landing_title_is_not_an_alias(self):
        from core.fetch.extraction import fetch_html

        meta = fetch_html.meta_map(
            '<meta name="citation_doi" content="10.1001/jama.1994.03520240054041">'
            '<meta name="citation_title" content="A different JAMA work">'
        )
        profile = fetch_html.landing_identity_profile(
            {"doi": "10.1001/jama.272.24.1926", "title": "Expected JAMA work"},
            {}, meta,
            requested_url="https://doi.org/10.1001%2Fjama.272.24.1926",
            final_url="https://jamanetwork.com/journals/jama/fullarticle/other",
        )

        self.assertEqual(profile["status"], "conflict")
        self.assertEqual(profile["conflict_scheme"], "doi")

    def test_reference_doi_conflict_beats_candidate_doi_match(self):
        from core.fetch.extraction import fetch_html

        meta = fetch_html.meta_map('<meta name="citation_doi" content="10.2222/other-work">')
        profile = fetch_html.landing_identity_profile(
            {"doi": "10.1111/cited-work"},
            {"doi": "10.1111/cited-work"},
            meta,
            candidate_context={"identifiers": {"doi": "10.2222/other-work"}},
        )

        self.assertEqual(profile["status"], "conflict")
        self.assertEqual(profile["conflict_scheme"], "doi")
        self.assertIsNone(profile["matched_scheme"])

    def test_reference_pmid_and_pmcid_conflicts_beat_candidate_matches(self):
        from core.fetch.extraction import fetch_html

        pmid_profile = fetch_html.landing_identity_profile(
            {"pmid": "11111111"}, {},
            fetch_html.meta_map('<meta name="citation_pmid" content="22222222">'),
            candidate_context={"identifiers": {"pmid": "22222222"}},
        )
        pmcid_profile = fetch_html.landing_identity_profile(
            {"pmcid": "PMC1111111"}, {},
            fetch_html.meta_map('<meta name="citation_pmcid" content="PMC2222222">'),
            candidate_context={"identifiers": {"pmcid": "PMC2222222"}},
        )

        self.assertEqual((pmid_profile["status"], pmid_profile["conflict_scheme"]), ("conflict", "pmid"))
        self.assertEqual((pmcid_profile["status"], pmcid_profile["conflict_scheme"]), ("conflict", "pmcid"))

    def test_authoritative_pmid_conflict_is_terminal_even_when_doi_matches(self):
        from core.fetch.extraction import fetch_html
        from core.fetch.queue import _abstract_identity_ok

        profile = fetch_html.landing_identity_profile(
            {"doi": "10.1111/cited-work", "pmid": "11111111"},
            {},
            fetch_html.meta_map(
                '<meta name="citation_doi" content="10.1111/cited-work">'
                '<meta name="citation_pmid" content="22222222">'
            ),
            candidate_context={"identifiers": {"doi": "10.1111/cited-work", "pmid": "22222222"}},
        )

        self.assertEqual(profile["status"], "conflict")
        self.assertEqual(profile["conflict_scheme"], "pmid")
        self.assertIsNone(profile["matched_scheme"])
        self.assertFalse(_abstract_identity_ok(profile, abstract_corroborated=True))

    def test_author_year_surname_match_uses_word_boundaries(self):
        from core.fetch.extraction import fetch_html

        profile = fetch_html.landing_identity_profile(
            {"title": "Expected trial report", "raw_entry": "Li J. Expected trial report. 2020.", "year": 2020},
            {},
            fetch_html.meta_map(
                '<meta name="citation_title" content="Expected trial report">'
                '<meta name="citation_author" content="Alice Williams">'
                '<meta name="citation_publication_date" content="2020-01-01">'
            ),
        )

        self.assertTrue(profile["title_match"])
        self.assertFalse(profile["author_year_match"])

    def test_identifierless_landing_needs_title_and_author_year_for_abstract(self):
        from core.fetch.extraction import fetch_html
        from core.fetch.queue import _abstract_identity_ok

        meta = fetch_html.meta_map('<meta name="citation_title" content="Different title entirely">')
        profile = fetch_html.landing_identity_profile(
            {"title": "Expected trial report", "raw_entry": "Smith J. Expected trial report. 2020.", "year": 2020},
            {}, meta,
        )

        self.assertEqual(profile["status"], "unconfirmed")
        self.assertFalse(profile["title_match"])
        self.assertFalse(_abstract_identity_ok(profile))

    def test_identifierless_exact_title_on_cited_route_can_supply_abstract(self):
        from core.fetch.extraction import fetch_html
        from core.fetch.queue import _abstract_identity_ok

        ref = {"title": "Expected trial report", "url": "https://example.org/article/42"}
        profile = fetch_html.landing_identity_profile(
            ref, {}, fetch_html.meta_map(
                '<meta name="citation_title" content="Expected trial report">'
            ),
            requested_url="https://example.org/article/42/",
            final_url="https://example.org/article/42/",
        )

        self.assertTrue(profile["title_match"])
        self.assertTrue(profile["cited_route_match"])
        self.assertTrue(_abstract_identity_ok(profile))

    def test_wrong_title_or_same_host_different_route_need_corroboration(self):
        from core.fetch.extraction import fetch_html
        from core.fetch.queue import _abstract_identity_ok

        wrong_title = fetch_html.landing_identity_profile(
            {"title": "Expected trial report", "url": "https://example.org/article/42"},
            {}, fetch_html.meta_map(
                '<meta name="citation_title" content="Different trial report">'
            ),
            requested_url="https://example.org/article/42",
            final_url="https://example.org/article/42",
        )
        same_host_different_route = fetch_html.landing_identity_profile(
            {"title": "Expected trial report", "url": "https://example.org/article/42"},
            {}, fetch_html.meta_map(
                '<meta name="citation_title" content="Expected trial report">'
            ),
            requested_url="https://example.org/article/43",
            final_url="https://example.org/article/43",
        )

        self.assertFalse(wrong_title["title_match"])
        self.assertFalse(_abstract_identity_ok(wrong_title, abstract_corroborated=False))
        self.assertTrue(same_host_different_route["title_match"])
        self.assertFalse(same_host_different_route["cited_route_match"])
        self.assertFalse(_abstract_identity_ok(same_host_different_route, abstract_corroborated=False))

    def test_normalized_meta_title_does_not_override_a_different_route(self):
        from core.fetch.extraction import fetch_html
        from core.fetch.queue import _abstract_identity_ok

        profile = fetch_html.landing_identity_profile(
            {
                "title": "Korsakoff's syndrome: a critical review",
                "url": "https://example.org/article/42",
            },
            {},
            fetch_html.meta_map(
                '<meta name="citation_title" '
                'content="Korsakoff&amp;amp;rsquo;s syndrome: a critical review">'
            ),
            requested_url="https://example.org/article/43",
            final_url="https://example.org/article/43",
        )

        self.assertTrue(profile["title_match"])
        self.assertFalse(profile["cited_route_match"])
        self.assertFalse(_abstract_identity_ok(profile, abstract_corroborated=False))

    def test_exact_meta_title_on_different_route_does_not_store_unrelated_abstract(self):
        from core.fetch.service import _abstract_corroborate
        from core.fetch.extraction import fetch_html
        from core.fetch.queue import FetchPipelineDeps, _maybe_handle_textual_response

        abstract = (
            "Unrelated botanical observations describe chlorophyll variation, soil moisture, "
            "and seasonal germination across experimental garden plots. "
        ) * 2
        html = (
            '<meta name="citation_title" content="Expected trial report">'
            f'<meta name="citation_abstract" content="{abstract}">'
        )
        stored_abstracts = []
        corroboration_inputs = []

        deps = FetchPipelineDeps(
            fetch_url=lambda *args, **kwargs: None,
            pdf_extract=lambda *args, **kwargs: ("", "none"),
            text_ok=lambda text: False,
            looks_pdf_url=lambda url: False,
            body_looks_html=lambda body, content_type: True,
            decode_html=lambda body: body.decode(),
            decode_textual_body=lambda body, content_type=None: body.decode(),
            meta_map=fetch_html.meta_map,
            enqueue_landing_candidates=lambda *args, **kwargs: None,
            extract_page_text=fetch_html.extract_page_text,
            is_paywalled_html=lambda text: False,
            is_challenge_html=lambda text: False,
            html_fulltext_ok=lambda text: False,
            classify_html_content=lambda *args, **kwargs: {
                "page_text": "",
                "abstract_text": abstract,
                "content_kind": "abstract_html",
                "force_metadata_shell": False,
            },
            identity_corroboration_text=lambda *args, **kwargs: (_ for _ in ()).throw(
                AssertionError("abstract corroboration must not use landing metadata")
            ),
            landing_identity_profile=fetch_html.landing_identity_profile,
            abstract_corroborate=lambda ref, text, result: (
                corroboration_inputs.append(text) or _abstract_corroborate(ref, text, result)
            ),
            origin_for_method=lambda method, result: "test",
            extract_abstract_text=fetch_html.extract_abstract_text,
            store_if_new_abstract=lambda *args: stored_abstracts.append(args) or {"stored_as": "x"},
            try_store_fulltext=lambda *args, **kwargs: {"status": "identity_mismatch", "reason": "unused"},
            park_unreadable=lambda *args, **kwargs: None,
        )

        outcome = _maybe_handle_textual_response(
            deps=deps,
            ref={
                "title": "Expected trial report",
                "raw_entry": "Smith J. Expected trial report. 2020.",
                "url": "https://example.org/articles/expected",
            },
            run_dir="unused",
            resolve_result={},
            queue=[],
            seen=set(),
            failures=[],
            method="reference_url",
            strategy="test",
            requested_url="https://example.org/articles/different",
            final_url="https://example.org/articles/different",
            html_text=html,
            status=200,
        )

        self.assertEqual(corroboration_inputs, [abstract])
        self.assertIsNone(outcome["abstract_entry"])
        self.assertEqual(stored_abstracts, [])

    def test_cinii_record_metadata_excerpt_is_metadata_shell(self):
        from core.fetch import classify_html_content

        # The real CiNii shell uses long <p> elements for navigation/metadata:
        # paragraph length is not evidence of an article body on this host.
        metadata_chrome = (
            "UI Search Bibliographic Information DOI Publisher Journal Citations Export "
            "record details author information publication history related records "
            "external links citation formats and discovery services "
        )
        paragraphs = "".join(
            "<p>%s</p>" % (metadata_chrome * (3 if index < 6 else 2))
            for index in range(10)
        )
        html = """
        <html><head>
          <title>CiNii Research</title>
          <meta name="citation_abstract" content="This bibliographic record summarizes the study for discovery. It contains enough abstract text to pass the abstract quality threshold, but it is not an article body.">
        </head><body>
          <nav>UI Search</nav>
          <main>
            <h1>Bibliographic Information</h1>
            <dl>
              <dt>DOI</dt><dd>10.1016/example.2020.01.001</dd>
              <dt>Publisher</dt><dd>Elsevier</dd>
              <dt>Journal</dt><dd>Journal of Example Studies</dd>
              <dt>Citations</dt><dd>Referenced by 12 records</dd>
            </dl>
            <section>Export citation RIS BibTeX EndNote. Search related records,
            author information, publication history, and links to external services.
            Bibliographic Information DOI Publisher Journal Citations Export.</section>
            <section>Title and author information are shown here for discovery and
            citation management. This record does not contain the article text. The
            page provides metadata, identifiers, journal information, and citation
            links only. Use the publisher or repository link to access the article.
            </section>
            %s
          </main>
        </body></html>
        """ % paragraphs

        profile = classify_html_content(
            "https://cir.nii.ac.jp/crid/1363107370267880576", html
        )

        self.assertEqual(profile["content_kind"], "metadata_shell")
        self.assertTrue(profile["force_metadata_shell"])
        self.assertEqual(profile["long_paragraphs_200"], 10)
        self.assertEqual(profile["long_paragraphs_400"], 6)
        self.assertEqual(profile["body_section_markers"], [])
        self.assertIn("CiNii metadata shell", profile["shell_markers"])

    def test_repository_article_with_sustained_prose_is_fulltext_html(self):
        from core.fetch import classify_html_content

        paragraph = (
            "The study evaluates the proposed method on a collection of independent "
            "observations and compares it with established baselines. The analysis "
            "describes the data preparation, experimental controls, and limitations "
            "so that the reported results can be reproduced by other researchers. "
        )
        html = """
        <html><body><article>
          <h1>A Repository Article with Full Text</h1>
          <h2>Introduction</h2><p>%s</p>
          <h2>Methods</h2><p>%s</p>
          <h2>Results</h2><p>%s</p>
          <h2>Discussion</h2><p>%s</p>
        </article></body></html>
        """ % (paragraph * 4, paragraph * 4, paragraph * 4, paragraph * 4)

        profile = classify_html_content(
            "https://repository.example.org/articles/123", html
        )

        self.assertEqual(profile["content_kind"], "fulltext_html")

    def test_repository_upload_placeholder_is_not_fulltext(self):
        from core.fetch import classify_html_content

        metadata = (
            "Title Testosterone administration modulates neural responses to crying "
            "infants in young females. Authors Bos PA; Hermans EJ; Montoya ER. "
            "Journal Psychoneuroendocrinology. Publication date 2010. Volume 35. "
            "Issue 1. Pages 114-121. DOI 10.1016/j.psyneuen.2009.09.013. "
            "Repository collections and bibliographic export details. "
        ) * 5
        upload_prompt = (
            "Upload full text. You may upload a file for processing by the "
            "repository team."
        )
        profile = classify_html_content(
            "https://repository.example.org/handle/2066/89042",
            f"<html><body><main><p>{metadata}</p><p>{upload_prompt}</p></main></body></html>",
        )

        self.assertGreaterEqual(profile["page_chars"], 1200)
        self.assertEqual(profile["content_kind"], "metadata_shell")
        self.assertIn("repository upload placeholder", profile["shell_markers"])

        article_paragraph = (
            "The repository manuscript reports its methods, observations, controls, "
            "results, limitations, and interpretation in connected prose that lets an "
            "independent reader evaluate the complete argument and reproduce the study. "
        ) * 6
        article_with_upload_ui = (
            "<html><body><article><h1>Complete manuscript</h1>"
            f"<p>{article_paragraph}</p><p>{article_paragraph}</p>"
            f"<p>{article_paragraph}</p></article><aside>{upload_prompt}</aside>"
            "</body></html>"
        )
        article_profile = classify_html_content(
            "https://repository.example.org/articles/real-paper",
            article_with_upload_ui,
        )
        self.assertEqual(article_profile["content_kind"], "fulltext_html")
        self.assertNotIn(
            "repository upload placeholder", article_profile["shell_markers"]
        )
