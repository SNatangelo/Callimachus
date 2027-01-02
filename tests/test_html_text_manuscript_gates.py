#!/usr/bin/env python3
# tests/test_html_text_manuscript_gates.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Manuscript-path gates of the HTML reader.

A reference list the page keeps closed or sets in a footer is still the
document's list; an article the page hides is refused for that reason, not as
"empty"; the word CAPTCHA in prose does not reject an article; layout classes and
slug-like section ids are not page furniture; two reference lists that both
restart at 1 are refused instead of merged.
"""

from __future__ import annotations

import pytest

from core.parse import html_text
from core.parse.extractors import html as html_extractor

_P = "The visible article paragraph reports the trial's primary outcome. "
_PROSE = "<p>" + _P * 8 + "</p>"
_REFS = (
    "<ol><li>Siegel RL, Miller KD. Cancer statistics, 2023. CA Cancer J Clin. 2023;73(1):17-48.</li>"
    "<li>Herbst RS, Morgensztern D. Biology of lung cancer. Nature. 2018;553(7689):446-454.</li></ol>"
)


def _page(body: str) -> str:
    return f"<html><head><title>A trial</title></head><body>{body}</body></html>"


def _run(body: str, **kwargs) -> dict:
    return html_text.to_canonical_text(_page(body), **kwargs)


# --------------------------------------------------------------------------- R1 / P6c

@pytest.mark.parametrize("wrapper", [
    '<section id="references" style="display:none">{h}{refs}</section>',
    '<section id="bibliography" hidden>{h}{refs}</section>',
    '<div class="accordion-panel" aria-hidden="true">{h}{refs}</div>',
    '<div class="panel" style="visibility:hidden">{h}{refs}</div>',
], ids=["display_none", "hidden_attr", "aria_hidden", "visibility_hidden"])
def test_reference_list_in_a_hidden_panel_is_collected(wrapper):
    block = wrapper.format(h="<h2>References</h2>", refs=_REFS)
    result = _run(f"<article>{_PROSE}{block}</article>")
    assert result["outcome"] == "ok"
    assert "References\n1. Siegel RL" in result["text"]
    assert "2. Herbst RS" in result["text"]
    # the panel's prose is not the body's: the list sits only in the final block
    assert result["text"].count("Siegel RL") == 1
    assert result["text"].index("Siegel RL") > result["text"].index("visible article")


@pytest.mark.parametrize("tag", ["footer", "aside"])
def test_reference_list_in_a_footer_or_aside_is_collected(tag):
    result = _run(f"<h1>A trial</h1>{_PROSE}<{tag}><h2>References</h2>{_REFS}</{tag}>")
    assert "References\n1. Siegel RL" in result["text"]
    assert result["text"].count("Siegel RL") == 1


def test_hidden_reference_container_is_collected_without_a_heading():
    result = _run(f'<h1>A trial</h1>{_PROSE}<ol class="references" hidden>'
                  "<li>Siegel RL. Cancer statistics. 2023.</li></ol>")
    assert "1. Siegel RL" in result["text"]


def test_hidden_subtree_without_reference_heading_or_container_stays_excluded():
    popup = f'<div hidden><h2>Abstract</h2><p>HIDDEN-POPUP prose.</p>{_REFS}</div>'
    result = _run(f"<article>{_PROSE}{popup}</article>")
    assert "HIDDEN-POPUP" not in result["text"]
    assert "Siegel RL" not in result["text"]


def test_hidden_translation_with_late_references_heading_stays_excluded():
    translation = f'<div hidden><h1>Traduzione</h1><p>HIDDEN-TRANSLATION.</p><h2>References</h2>{_REFS}</div>'
    result = _run(f"<article>{_PROSE}{translation}</article>")
    assert "HIDDEN-TRANSLATION" not in result["text"]
    assert "Siegel RL" not in result["text"]


def test_visible_reference_list_wins_over_a_concealed_one():
    hidden = '<aside><h2>References</h2><ol><li>FOOTER-COPY Other A. 2020.</li></ol></aside>'
    result = _run(f"<article>{_PROSE}<h2>References</h2>{_REFS}</article>{hidden}")
    assert "Siegel RL" in result["text"]
    assert "FOOTER-COPY" not in result["text"]


def test_source_path_does_not_collect_a_concealed_reference_list():
    block = f'<section id="references" hidden><h2>References</h2>{_REFS}</section>'
    result = _run(f"<article>{_PROSE}{block}</article>", preserve_markers=False)
    assert "Siegel RL" not in result["text"]


# --------------------------------------------------------------------------- R2

def test_article_inside_a_hidden_tab_is_hidden_body_not_empty_body():
    hidden = '<div id="tab-article" style="display: none;"><h1>A trial</h1>' + _PROSE * 4 + "</div>"
    result = _run(f'{hidden}<div id="tab-references"><h2>References</h2>{_REFS}</div>')
    assert result["outcome"] == "hidden_body"
    assert "visible article paragraph" not in result["text"]


def test_truly_empty_body_stays_empty_body():
    result = _run('<div id="root"></div><script>render()</script>')
    assert result["outcome"] == "empty_body"


def test_hidden_noise_does_not_turn_an_empty_page_into_hidden_body():
    result = _run('<div id="root"></div><div hidden><p>A short popup.</p></div>')
    assert result["outcome"] == "empty_body"


def test_hidden_body_is_a_manuscript_only_outcome():
    hidden = '<div style="display:none">' + _PROSE * 4 + "</div>"
    assert _run(hidden, preserve_markers=False)["outcome"] == "empty_body"


def test_extractor_explains_a_hidden_body(tmp_path):
    path = tmp_path / "tab.html"
    path.write_text(_page('<div hidden>' + _PROSE * 4 + "</div>"), encoding="utf-8")
    with pytest.raises(ValueError, match="inside an element the page hides"):
        html_extractor.extract(str(path), ocr_lang="eng", ocr_notice=None, manuscript_ocr=False)


# --------------------------------------------------------------------------- F12

def test_word_captcha_in_article_prose_does_not_reject_a_manuscript():
    prose = ("<p>Participants solved a CAPTCHA before the online survey [1]. "
             "Each site passed a security check [2]. " + _P * 24 + "</p>")
    result = _run(f"<article>{prose}</article>")
    assert result["outcome"] == "ok"
    assert "solved a CAPTCHA" in result["text"]


def test_enable_javascript_inside_noscript_does_not_reject_a_manuscript():
    result = _run(f"<article>{_PROSE}</article><noscript>Please enable JavaScript to view the comments."
                  "</noscript>")
    assert result["outcome"] == "ok"
    assert "enable JavaScript" not in result["text"]


@pytest.mark.parametrize("stub", [
    "<p>Please complete the CAPTCHA to continue.</p>",
    "<p>Please sign in to continue reading.</p>",
    "<p>Verify you are human before accessing this page.</p>",
], ids=["captcha", "sign_in", "verify_human"])
def test_real_challenge_page_with_little_text_is_still_rejected(stub):
    assert _run(stub)["outcome"] == "challenge_or_login_page"


def test_challenge_phrase_in_a_noscript_only_page_is_not_an_article():
    result = _run('<div id="root"></div><noscript>Please enable JavaScript.</noscript>')
    assert result["outcome"] == "empty_body"


def test_fetched_source_path_still_rejects_the_word_captcha_page():
    prose = "<p>Participants solved a CAPTCHA before the survey. " + _P * 24 + "</p>"
    assert _run(f"<article>{prose}</article>", preserve_markers=False)["outcome"] == (
        "challenge_or_login_page")


def test_fetched_source_path_still_reads_noscript_phrases():
    result = _run(f"<article>{_PROSE}</article><noscript>Please enable JavaScript.</noscript>",
                  preserve_markers=False)
    assert result["outcome"] == "challenge_or_login_page"


# --------------------------------------------------------------------------- S37

@pytest.mark.parametrize("document", [
    '<html class="js chrome"><body>{article}</body></html>',
    '<html><body class="cookie-consent-accepted">{article}</body></html>',
    '<html><body class="single-post has-sidebar">{article}</body></html>',
    '<html><body><div id="page" class="with-top-banner">{article}</div></body></html>',
    '<html><body><div class="has-login-toolbar">{article}</div></body></html>',
    '<html><body><main class="cookie-wall paywall">{article}</main></body></html>',
], ids=["html_chrome", "body_cookie", "body_has_sidebar", "wrapper_with_banner",
        "has_login", "main_cookie"])
def test_layout_classes_and_page_elements_are_not_furniture(document):
    article = "<article>" + _PROSE + "</article>"
    for preserve in (True, False):
        text = html_text.to_canonical_text(
            document.format(article=article), preserve_markers=preserve)["text"]
        assert "visible article paragraph" in text


@pytest.mark.parametrize("section_id, heading", [
    ("consent-to-participate", "Consent to participate"),
    ("login-and-access", "Login and access"),
    ("paywall-effects", "Paywall effects"),
    ("banner-blindness", "Banner blindness"),
])
def test_section_whose_id_is_the_slug_of_its_heading_is_article(section_id, heading):
    section = f'<section id="{section_id}"><h2>{heading}</h2><p>SECTION-KEPT {_P * 3}</p></section>'
    for preserve in (True, False):
        text = _run(f"<article>{_PROSE}{section}</article>", preserve_markers=preserve)["text"]
        assert "SECTION-KEPT" in text


@pytest.mark.parametrize("furniture", [
    '<div class="cookie-banner"><p>FURNITURE accept all cookies. {p}</p></div>',
    '<div id="CybotCookiebotDialog"><p>FURNITURE we use cookies. {p}</p></div>',
    '<div class="login-toolbar"><p>FURNITURE log in. {p}</p></div>',
    '<div id="sidebar"><p>FURNITURE related links. {p}</p></div>',
    '<div class="paywall"><p>FURNITURE subscribe. {p}</p></div>',
    '<section id="cookie-settings"><h2>Privacy preferences</h2><p>FURNITURE {p}</p></section>',
], ids=["cookie_class", "cybot_id", "login_toolbar", "sidebar_id", "paywall", "unrelated_heading"])
def test_real_furniture_is_still_dropped(furniture):
    for preserve in (True, False):
        text = _run(f"<article>{_PROSE}</article>{furniture.format(p=_P)}",
                    preserve_markers=preserve)["text"]
        assert "visible article paragraph" in text
        assert "FURNITURE" not in text


# --------------------------------------------------------------------------- P4

_MAIN_LIST = "".join(f"<li>Main author {n}. Main title {n}. 20{10 + n}.</li>" for n in range(1, 7))
_APPENDIX_LIST = "<li>Appendix author A. Appendix title A. 2015.</li><li>Appendix author B. Appendix title B. 2016.</li>"


def _two_lists(second_ol: str) -> str:
    return (f"<article>{_PROSE}<h2>References</h2><ol>{_MAIN_LIST}</ol>"
            f"<h2>Supplementary methods</h2>{_PROSE}<h2>References</h2>{second_ol}</article>")


def test_two_reference_lists_that_restart_at_one_are_refused():
    result = _run(_two_lists(f"<ol>{_APPENDIX_LIST}</ol>"))
    assert result["outcome"] == "two_reference_lists"


def test_two_reference_lists_whose_numbers_continue_are_merged():
    result = _run(_two_lists(f'<ol start="7">{_APPENDIX_LIST}</ol>'))
    assert result["outcome"] == "ok"
    assert "7. Appendix author A" in result["text"]
    assert "8. Appendix author B" in result["text"]


def test_a_single_reference_list_is_unaffected():
    result = _run(f"<article>{_PROSE}<h2>References</h2><ol>{_MAIN_LIST}</ol></article>")
    assert result["outcome"] == "ok"
    assert "6. Main author 6" in result["text"]


def test_restarting_lists_are_not_judged_on_the_source_path():
    result = _run(_two_lists(f"<ol>{_APPENDIX_LIST}</ol>"), preserve_markers=False)
    assert result["outcome"] == "ok"


def test_extractor_refuses_two_restarting_lists(tmp_path):
    path = tmp_path / "two.html"
    path.write_text(_page(_two_lists(f"<ol>{_APPENDIX_LIST}</ol>")), encoding="utf-8")
    with pytest.raises(ValueError, match="restart their numbering"):
        html_extractor.extract(str(path), ocr_lang="eng", ocr_notice=None, manuscript_ocr=False)
