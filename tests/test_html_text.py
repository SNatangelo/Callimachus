#!/usr/bin/env python3
# tests/test_html_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for core.parse.html_text: HTML -> canonical text (Phase 1).

Synthetic HTML fixtures only (no copyrighted publisher pages) — small enough to
show exactly which rule each assertion is exercising.
"""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import html_text


class TestSupAndAnchorMarkers(unittest.TestCase):
    def test_sup_wrapped_anchor_becomes_plain_sup_tag(self):
        html = (
            "<html><body><article><p>A claim was made"
            "<sup><a href=\"#B3\">3</a></sup>.</p>"
            "<p>" + ("padding word " * 60) + "</p>"
            "</article></body></html>"
        )
        result = html_text.to_canonical_text(html)
        self.assertIn("<sup>3</sup>", result["text"])
        # The bracket must not leak into the sup tag: superscript.convert's regex
        # only accepts digits/separators inside <sup>...</sup>.
        self.assertNotIn("<sup>[3]</sup>", result["text"])

    def test_numeric_bibliography_anchor_is_bracketed(self):
        html = (
            "<html><body><article><p>See ref<a href=\"#ref-3\">3</a> for details."
            "</p><p>" + ("padding word " * 60) + "</p></article></body></html>"
        )
        result = html_text.to_canonical_text(html)
        self.assertIn("[3]", result["text"])

    def test_figure_anchor_is_not_bracketed(self):
        html = (
            "<html><body><article><p>See <a href=\"#fig2\">Figure 2</a> below."
            "</p><p>" + ("padding word " * 60) + "</p></article></body></html>"
        )
        result = html_text.to_canonical_text(html)
        self.assertIn("Figure 2", result["text"])
        self.assertNotIn("[Figure 2]", result["text"])
        self.assertNotIn("[2]", result["text"])


class TestOutcomes(unittest.TestCase):
    def test_challenge_page_is_flagged_and_body_withheld(self):
        html = (
            "<html><head><title>Just a moment...</title></head>"
            "<body><p>Please wait while we are verifying your browser before "
            "accessing the website. This process is automatic.</p></body></html>"
        )
        result = html_text.to_canonical_text(html)
        self.assertEqual(result["outcome"], "challenge_or_login_page")
        self.assertEqual(result["text"], "")
        self.assertIsNone(result["container"])

    def test_fulltext_page_with_subscribe_chrome_is_not_rejected(self):
        # A full-text article page on a subscription platform routinely carries
        # "Access through your institution" / "Subscribe" chrome around a body
        # that IS present. A paywall marker must not withhold it as a login wall.
        body = "This is the genuine article body with methods and results. " * 40
        html = (
            "<html><body>"
            "<header>Access through your institution. Subscribe to this journal.</header>"
            f"<main>{body}</main>"
            "<footer>Institutional access options.</footer>"
            "</body></html>"
        )
        result = html_text.to_canonical_text(html)
        self.assertEqual(result["outcome"], "ok")
        self.assertIn("genuine article body", result["text"])

    def test_sign_in_message_does_not_hide_a_rendered_article_inside_a_form(self):
        prose = "The study population was recruited before the intervention. " * 12
        article = f'<div class="article-body"><p>{prose}</p><p>{prose}</p></div>'
        document = (
            '<html><head><meta name="citation_title" content="A clinical study">'
            '<meta name="citation_doi" content="10.1000/study"></head>'
            '<body><form><div class="modal">Sign in to access this PDF</div>'
            '{article}</form></body></html>'
        )
        result = html_text.to_canonical_text(document.format(article=article))
        self.assertEqual(result["outcome"], "ok")
        self.assertIn("The study population", result["text"])
        self.assertNotIn("Sign in to access", result["text"])

        for unavailable in (
            "",
            f'<div hidden>{article}</div>',
            f'<div class="article-body"><div hidden><p>{prose}</p><p>{prose}</p></div></div>',
            f'<div>Verify you are human</div>{article}',
        ):
            with self.subTest(unavailable=unavailable[:70]):
                result = html_text.to_canonical_text(document.format(article=unavailable))
                self.assertEqual(result["outcome"], "challenge_or_login_page")
                self.assertEqual(result["text"], "")

    def test_js_only_spa_page_is_empty_body(self):
        html = (
            "<html><body><div id=\"root\"></div>"
            "<script>console.log('render app here');</script></body></html>"
        )
        result = html_text.to_canonical_text(html)
        self.assertEqual(result["outcome"], "empty_body")

    def test_normal_article_is_ok(self):
        paragraph = "This is real article prose with enough alphabetic content. " * 20
        html = f"<html><body><article><p>{paragraph}</p></article></body></html>"
        result = html_text.to_canonical_text(html)
        self.assertEqual(result["outcome"], "ok")


class TestStructuredBibliography(unittest.TestCase):
    def test_jats_style_reference_list_becomes_numbered_block(self):
        html = (
            "<html><body><article><p>A claim<sup><a href=\"#B1\">1</a></sup> was made."
            "</p><p>" + ("padding word " * 60) + "</p></article>"
            "<ol class=\"references\">"
            "<li id=\"B1\">Smith J. Title one. Journal. 2020.</li>"
            "<li id=\"B2\">Doe J. Title two. Journal. 2021.</li>"
            "</ol>"
            "</body></html>"
        )
        result = html_text.to_canonical_text(html)
        text = result["text"]
        self.assertIn("References", text)
        self.assertIn("1. Smith J. Title one. Journal. 2020.", text)
        self.assertIn("2. Doe J. Title two. Journal. 2021.", text)

    def test_reference_list_inside_container_is_not_duplicated(self):
        # A ref list rendered INSIDE the selected article body must appear once,
        # as the structured block — not also inline, where its volume/issue
        # numbers (2018;12(3)) would be misread as citation markers.
        html = (
            "<html><body><article class=\"c-article-body\">"
            "<p>Prior work reduced throughput<sup><a href=\"#B1\">1</a></sup>."
            "</p><p>" + ("padding word " * 60) + "</p>"
            "<h2>References</h2>"
            "<ol class=\"references\">"
            "<li id=\"B1\">Smith J. Widget throughput. J Systems. 2018;12(3):100-110.</li>"
            "</ol></article></body></html>"
        )
        result = html_text.to_canonical_text(html)
        text = result["text"]
        # Exactly one rendering of the entry: the numbered structured block.
        self.assertEqual(text.count("Widget throughput"), 1)
        self.assertIn("1. Smith J. Widget throughput.", text)

    def test_no_marked_reference_list_leaves_text_unchanged(self):
        paragraph = "Plain article text with no marked-up bibliography here. " * 10
        html = f"<html><body><article><p>{paragraph}</p></article></body></html>"
        result = html_text.to_canonical_text(html)
        self.assertNotIn("References", result["text"])


class TestContainerSelection(unittest.TestCase):
    def test_article_layout_with_sidebar_keeps_article_and_skips_sidebar(self):
        article_text = "Detailed methods, observations, and results from the article. " * 12
        html = (
            '<html><body class="article-page">'
            '<div id="content" class="c-article-main eds-l-with-sidebar">'
            '<div class="c-article-sidebar">Unrelated sidebar links and suggestions.</div>'
            f'<div class="c-article-body"><p>{article_text}</p></div>'
            '</div></body></html>'
        )
        result = html_text.to_canonical_text(html)
        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["container"], "family:springer_nature")
        self.assertIn("Detailed methods, observations", result["text"])
        self.assertNotIn("Unrelated sidebar", result["text"])

    def test_publisher_selector_picks_article_body_over_nav(self):
        nav_text = "Home About Contact Login Subscribe " * 30
        article_text = (
            "This is the real article body with a supporting claim and enough "
            "alphabetic content to be treated as genuine prose rather than a "
            "navigation caption. "
        ) * 5
        html = (
            "<html><body>"
            f"<nav class=\"toolbar\"><p>{nav_text}</p></nav>"
            f"<div class=\"c-article-body\"><p>{article_text}</p></div>"
            "</body></html>"
        )
        result = html_text.to_canonical_text(html)
        self.assertTrue(result["container"].startswith("family:"))
        self.assertIn("real article body", result["text"])
        self.assertNotIn("Login", result["text"])
        self.assertNotIn("Subscribe", result["text"])

    def test_elsevier_class_selector_requires_an_exact_class_token(self):
        main_text = "The European Research Council supports frontier research. " * 80
        html = (
            "<html><body>"
            '<div class="clearfix text-formatted field field--name-field-body '
            'field--type-text-long field--label-visually_hidden">'
            "Short Drupal field content.</div>"
            f"<main>{main_text}</main>"
            "</body></html>"
        )

        result = html_text.to_canonical_text(html)

        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["container"], "main_or_article")
        self.assertIn("The European Research Council supports", result["text"])
        self.assertNotIn("Short Drupal field content", result["text"])

    def test_id_selector_requires_a_whole_id_match(self):
        main_text = "This is substantial content from the ERC homepage. " * 80
        html = (
            "<html><body>"
            '<div id="erc-body">Short body label.</div>'
            f"<main>{main_text}</main>"
            "</body></html>"
        )

        result = html_text.to_canonical_text(html)

        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["container"], "main_or_article")
        self.assertIn("substantial content from the ERC homepage", result["text"])

    def test_unprefixed_selector_requires_an_exact_class_token(self):
        main_text = "This is substantial article content for the main page. " * 80
        html = (
            "<html><body>"
            '<div class="c-article-body-summary">Short teaser.</div>'
            f"<main>{main_text}</main>"
            "</body></html>"
        )

        result = html_text.to_canonical_text(html)

        self.assertEqual(result["outcome"], "ok")
        self.assertEqual(result["container"], "main_or_article")
        self.assertIn("substantial article content for the main page", result["text"])

    def test_exact_elsevier_id_and_class_selectors_still_match(self):
        article_text = "The publisher container holds substantial article content. " * 20
        for attribute in ('id="body"', 'class="Body"'):
            with self.subTest(attribute=attribute):
                result = html_text.to_canonical_text(
                    f"<html><body><div {attribute}>{article_text}</div></body></html>"
                )

                self.assertEqual(result["outcome"], "ok")
                self.assertEqual(result["container"], "family:elsevier")
                self.assertIn("substantial article content", result["text"])


    def test_article_teaser_cards_do_not_hide_main_content(self):
        # A homepage/listing shaped as many bare <article> teaser cards plus the
        # real content in <main>: a publisher family must NOT latch onto a card
        # via the generic <article> tag and short-circuit past the big <main>.
        teasers = "".join(
            f"<article>Teaser {i}: short blurb.</article>" for i in range(20)
        )
        main = "Substantial real article body. " * 80
        html = f"<html><body>{teasers}<main>{main}</main></body></html>"
        result = html_text.to_canonical_text(html)
        self.assertEqual(result["container"], "main_or_article")
        self.assertIn("Substantial real article body", result["text"])
        self.assertNotIn("Teaser 10", result["text"])


class TestSelectorConfig(unittest.TestCase):
    def tearDown(self):
        html_text.reset_for_tests()

    def test_missing_selector_file_falls_back_to_defaults(self):
        missing = Path("/nonexistent/html_selectors_missing.json")
        families = html_text.load_selector_families(path=missing)
        self.assertEqual(families, html_text.DEFAULT_SELECTOR_FAMILIES)


if __name__ == "__main__":
    unittest.main()
