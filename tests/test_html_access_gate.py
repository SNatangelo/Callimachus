#!/usr/bin/env python3
# tests/test_html_access_gate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A page that is long enough but does not carry the article body is not full text.

Reviewer cases B-1, B-2 and B-7: publisher previews, abstract landing pages, a
tab page whose body loads later, a PMC embargo notice, JATS front matter and a
MEDLINE record were stored as ``fulltext_complete`` because they cleared the
1200-character floor.
"""

from __future__ import annotations

import pytest

from core.fetch.extraction import html_access_gate as gate
from core.fetch.extraction.html_classification import classify_html_content

TITLE = "Zentuximab Vedotin plus Carboplatin in Recurrent Thymic Carcinoma"
URL = "https://journal.example.org/article/10.1016/j.fictonc.2022.03.014"
ABSTRACT = {
    "Background": "Recurrent thymic carcinoma has no established second-line standard of care, "
                  "and outcomes with single-agent chemotherapy remain poor. Zentuximab vedotin is "
                  "an antibody-drug conjugate directed against a surface antigen.",
    "Methods": "In this open-label phase 3 trial we randomly assigned 412 patients with recurrent "
               "thymic carcinoma after platinum-based therapy to receive zentuximab vedotin plus "
               "carboplatin or carboplatin plus paclitaxel every three weeks for up to six cycles.",
    "Results": "After a median follow-up of 21.4 months, median progression-free survival was 9.8 "
               "months in the zentuximab group and 6.1 months in the control group (hazard ratio, "
               "0.62; 95% confidence interval, 0.49 to 0.78; P&lt;0.001).",
    "Conclusions": "Among patients with recurrent thymic carcinoma, zentuximab vedotin plus "
                   "carboplatin resulted in longer progression-free survival than carboplatin plus "
                   "paclitaxel.",
}


def _body(chars: int) -> str:
    sentence = ("Patients in the experimental group received the conjugate on day one of each "
                "cycle, and dose reductions were allowed for grade three toxic effects. ")
    paragraphs, total, index = [], 0, 0
    while total < chars:
        text = f"{sentence * 3}Paragraph {index} closes the section."
        paragraphs.append(f"<p>{text}</p>")
        total += len(text)
        index += 1
    return "<h2>Methods</h2>" + "".join(paragraphs)


def _page(*, body: str = "", extra: str = "", meta: str = "", abstract: bool = True) -> str:
    section = ""
    if abstract:
        section = ('<section aria-labelledby="Abs1" data-title="Abstract" lang="en">'
                   '<div class="c-article-section" id="Abs1-section"><h2 id="Abs1">Abstract</h2>'
                   '<div class="c-article-section__content" id="Abs1-content">'
                   + "".join(f"<h3>{k}</h3><p>{v}</p>" for k, v in ABSTRACT.items())
                   + "</div></div></section>")
    return (
        f'<!DOCTYPE html><html><head><title>{TITLE}</title>'
        f'<meta name="citation_title" content="{TITLE}">{meta}</head><body><main><article>'
        f"<h1>{TITLE}</h1><p>Marit Lindqvist, Paolo Ferrante, Aiko Tanemura, Deborah Achterberg</p>"
        "<p>Fictional Oncology 2022;33(4):412-423. Department of Thoracic Oncology, Northbridge "
        "University Hospital, Northbridge.</p>"
        f"{section}{extra}{body}</article></main></body></html>"
    )


def _classify(html: str, url: str = URL) -> dict:
    return classify_html_content(url, html)


def _furniture(chars: int) -> str:
    line = "<p>Related article: outcomes in thymoma after resection and adjuvant therapy.</p>"
    return line * (chars // 70 + 1)


@pytest.mark.parametrize("box", [
    "<div><p>Check access to the full text by signing in through your organization.</p></div>",
    "<div><p>Access through <strong>your institution</strong></p></div>",
    '<div><p>This is a preview of subscription content, <a href="#">log in via an institution</a>'
    " to check access.</p></div>",
    "<section><h2>Continue reading this article</h2><p>Select an option below.</p></section>",
    "<div><h2>Access this chapter</h2><p>Log in via an institution</p><p>Buy Chapter</p></div>",
    "<section><p>This article has a delayed release (embargo) and will be available in PMC on "
    "1 May 2023.</p></section>",
], ids=["signing_in_org", "inline_markup_split", "subscription_preview", "continue_reading",
        "access_this_chapter", "pmc_embargo"])
def test_access_wording_keeps_a_preview_out_of_full_text(box):
    html = _page(extra=_furniture(2500) + box)
    profile = _classify(html)
    assert profile["content_kind"] == "abstract_html"
    assert profile["access_gated"] == gate.ACCESS_WORDING
    assert "access gate: access_wording" in profile["shell_markers"]


def test_open_access_article_and_unrelated_wording_stay_full_text():
    article = _page(body=_body(6000), extra="<h2>Access this article</h2><p>Download PDF</p>")
    assert _classify(article)["content_kind"] == "fulltext_html"
    news = _page(
        abstract=False,
        body=_body(3000) + "<p>Volunteers who work through your organization are welcome.</p>",
    )
    assert _classify(news)["access_gated"] is None


@pytest.mark.parametrize("chrome", [
    '<div hidden><h2>Continue reading this article</h2><p>Subscribe to read on.</p></div>',
    '<div class="modal" style="display: none"><p>Access through your institution</p></div>',
    '<span style="visibility:hidden">This is a preview of subscription content</span>',
], ids=["hidden_attribute", "display_none", "visibility_hidden"])
def test_hidden_access_prompt_does_not_gate_an_open_article(chrome):
    article = _page(body=_body(6000), extra=chrome)
    profile = _classify(article)
    assert profile["access_gated"] is None
    assert profile["content_kind"] == "fulltext_html"


def test_site_header_sign_in_link_does_not_gate_an_open_article():
    article = _page(body=_body(9000)).replace(
        "<body><main>",
        '<body><header><nav><a href="/login">Sign in through your institution</a>'
        '<a href="/register">Register</a></nav></header><main>',
    )
    profile = _classify(article)
    assert profile["access_gated"] is None
    assert profile["content_kind"] == "fulltext_html"


def test_abstract_page_with_header_is_not_full_text():
    profile = _classify(_page(extra=_furniture(200) + "<p>Download PDF</p>"))
    assert profile["content_kind"] == "abstract_html"
    assert profile["access_gated"] == gate.NO_BODY_BEYOND_ABSTRACT


def test_tab_page_whose_body_loads_later_is_not_full_text():
    captions = "".join(
        f"<p>Figure {i}. Kaplan-Meier estimates of progression-free survival in subgroup {i}, "
        "assessed by blinded independent central review in the intention-to-treat population.</p>"
        for i in range(1, 8)
    )
    html = _page(extra="<nav>Abstract Full text Figures and tables References</nav>" + captions)
    profile = _classify(html)
    assert profile["access_gated"] == gate.NO_BODY_BEYOND_ABSTRACT
    assert profile["content_kind"] == "abstract_html"


def test_brief_report_with_a_short_body_stays_full_text():
    assert _classify(_page(body=_body(1500)))["content_kind"] == "fulltext_html"


def test_metadata_abstract_absent_from_the_page_does_not_gate_it():
    meta = ('<meta name="citation_abstract" content="A summary of a different version of the '
            'trial that this page does not print anywhere at all in its text.">')
    profile = _classify(_page(abstract=False, body=_body(1400), meta=meta))
    assert profile["access_gated"] is None
    assert profile["content_kind"] == "fulltext_html"


def test_truncated_abstract_leaves_the_rule_silent():
    """Known limit (reviewer item B10): only the abstract the page was read with is subtracted.

    The same abstract page is caught with its whole abstract and passes with
    only the first sentence, because the rest of the abstract then counts as
    text beyond it.
    """
    abstract = "\n".join(ABSTRACT.values()).replace("&lt;", "<")
    furniture = "\n".join(["Related article: outcomes in thymoma after resection."] * 10)
    page = "\n".join([TITLE, "Marit Lindqvist, Paolo Ferrante", abstract, furniture, "Download PDF"])
    assert gate.no_body_beyond_abstract(page, abstract)
    assert not gate.no_body_beyond_abstract(page, ABSTRACT["Background"].split(". ")[0] + ".")


_FRONT = (
    '<?xml version="1.0"?><article article-type="research-article"><front>'
    "<journal-meta><journal-title>Fictional Oncology</journal-title></journal-meta>"
    f"<article-meta><title-group><article-title>{TITLE}</article-title></title-group>"
    "<abstract><p>" + " ".join(ABSTRACT.values()).replace("&lt;", "&amp;lt;") + "</p></abstract>"
    "</article-meta></front>"
)


@pytest.mark.parametrize("xml,gated", [
    (_FRONT + "</article>", True),
    (_FRONT + "<body><p>Full text is available as a scanned copy of the original print version. "
              "Get a printable copy (PDF file) of the complete article.</p></body></article>", True),
    (_FRONT + "<body><p>In the article by Lindqvist et al. the hazard ratio in Table 2 should have "
              "read 0.62 rather than 0.66. This error has been corrected online.</p></body></article>",
     False),
    (_FRONT + "<body><sec><title>Methods</title><p>Short body of a research letter.</p></sec>"
              "</body></article>", False),
    (_FRONT + "<body></body></article>", True),
    (_FRONT + "<body/><back><ref-list>"
              + "<ref><mixed-citation>Lindqvist M, et al. Thymic carcinoma outcomes after "
                "second-line therapy. Fict Oncol 2020;31:100-110.</mixed-citation></ref>" * 20
              + "</ref-list></back></article>", True),
], ids=["front_only", "scanned_copy_note", "erratum", "short_body", "empty_body",
        "self_closing_body_before_back_matter"])
def test_jats_without_a_body_is_a_record(xml, gated):
    assert gate.structured_record_without_body(xml) is gated


def test_medline_and_ris_exports_are_records():
    medline = "\n".join([
        "PMID- 35300149", "OWN - NLM", "STAT- MEDLINE", "DP  - 2022 Apr", f"TI  - {TITLE}.",
        "AB  - " + ABSTRACT["Background"], "FAU - Lindqvist, Marit", "AU  - Lindqvist M",
        "MH  - Thymoma/drug therapy", "SO  - Fict Oncol. 2022 Apr;33(4):412-423.",
    ])
    ris = "\n".join([
        "TY  - JOUR", f"T1  - {TITLE}", "AU  - Lindqvist, Marit", "JO  - Fictional Oncology",
        "PY  - 2022", "AB  - " + ABSTRACT["Background"], "ER  - ",
    ])
    assert gate.structured_record_without_body(medline)
    assert gate.structured_record_without_body(ris)
    profile = _classify(medline + "\n\n" + medline.replace("PMID- 35300149", "PMID- 35300150"),
                        url="https://pubmed.example.org/35300149/?format=pubmed")
    assert profile["content_kind"] != "fulltext_html"
    prose = "PMID- 35300149 is cited below.\n" + ("Plain prose line about the trial.\n" * 60)
    assert not gate.structured_record_without_body(prose)


def _fetch_with_page(monkeypatch, tmp_path, html, url):
    import core.fetch.service as fetch_mod
    from core.fetch import fetch_fulltext
    from core.resolve import sources as sources_mod

    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(fetch_mod, "_fetch_url", lambda requested, **_kw: {
        "status": 200, "body": html.encode("utf-8"),
        "content_type": "text/html; charset=utf-8", "url": requested,
    })
    run = tmp_path / "run"
    (run / "sources").mkdir(parents=True)
    result = fetch_fulltext(
        {"id": "gated", "ref_number": 3, "url": url, "source_type": "webpage",
         "title": TITLE, "raw_entry": f"Lindqvist M, et al. {TITLE}. {url}"},
        str(run), {"status": "unverified", "fulltext_exists": "unknown"},
    )
    tiers = {entry.get("tier") for entry in sources_mod.load_manifest(str(run))["entries"]}
    return result, tiers


@pytest.mark.usefixtures("unknown_work")
def test_preview_at_a_cited_url_is_not_stored_as_full_text(monkeypatch, tmp_path):
    html = _page(extra=_furniture(2500)
                 + "<p>Check access to the full text by signing in through your organization.</p>")
    result, tiers = _fetch_with_page(monkeypatch, tmp_path, html, URL)
    assert "fulltext" not in tiers
    assert result["status"] != "stored"


@pytest.mark.usefixtures("unknown_work")
def test_gated_explicit_webpage_is_not_recovered_from_its_paragraphs(monkeypatch, tmp_path):
    long_paragraph = ("<p>" + "Members of the society can read the archived position statement "
                      "on screening intervals and the evidence reviewed by the committee. " * 6
                      + "</p>")
    html = (
        f"<html><head><title>{TITLE}</title></head><body><article><h1>{TITLE}</h1>"
        + long_paragraph * 6
        + "</article><div><p>This archive is a preview of subscription content, log in via an "
          "institution to check access.</p></div></body></html>"
    )
    result, tiers = _fetch_with_page(monkeypatch, tmp_path, html, "https://society.example.org/statement")
    assert "fulltext" not in tiers
    assert result.get("extract_method") != "html:explicit-webpage-paragraph-fallback"


# Review finding 2.6: access wording on a page that also shows the article body.
_SECTIONS = ("Introduction", "Methods", "Results", "Discussion")
_TOPICS = (
    "prior platinum exposure", "performance status", "dose intensity", "central imaging review",
    "neutropenia", "sensory neuropathy", "treatment discontinuation", "post-progression therapy",
    "quality of life", "subgroup consistency", "follow-up duration", "central laboratory results",
)


def _prose_paragraphs(count: int) -> list[str]:
    """Distinct article paragraphs of about 450 characters each."""
    return [
        f"<p>Analysis {n} addressed {_TOPICS[n % len(_TOPICS)]} in the intention-to-treat "
        "population. Investigators recorded every event at scheduled visits, an independent "
        "committee reviewed all assessments without knowledge of the assigned group, and the "
        "statistical analysis plan fixed the comparison before the database was locked. "
        f"Observation {n} was consistent with the primary analysis across the prespecified "
        "strata, and no interaction with the baseline characteristics reached significance.</p>"
        for n in range(count)
    ]


def _article_body(count: int = 9) -> str:
    """Introduction, Methods, Results and Discussion over ``count`` paragraphs."""
    paragraphs = _prose_paragraphs(count)
    out = []
    for index, section in enumerate(_SECTIONS):
        share = paragraphs[index * count // 4:(index + 1) * count // 4]
        out.append(f"<h2>{section}</h2>" + "".join(share))
    return "".join(out)


_ACCESS_BOXES = {
    "login_link_in_div": (
        '<div class="site-bar"><a href="/shib">Sign in through your institution</a></div>'
    ),
    "tools_box": (
        '<div class="article-tools"><p>Access through your institution to save articles and '
        "set alerts.</p></div>"
    ),
    "embargo_sentence": (
        "<p>Under the journal's policy, the accepted manuscript is deposited in PubMed Central "
        "with a delayed release (embargo) of 12 months.</p>"
    ),
    "related_content_box": (
        '<div class="related"><h3>Related content</h3><p>Preview of subscription content from '
        "our partner journals.</p></div>"
    ),
}


@pytest.mark.parametrize("box", list(_ACCESS_BOXES.values()), ids=list(_ACCESS_BOXES))
def test_access_wording_beside_a_full_article_body_stays_full_text(box):
    profile = _classify(_page(extra=box, body=_article_body()))
    assert profile["access_gated"] is None
    assert profile["content_kind"] == "fulltext_html"
    assert "access gate: access_wording" not in profile["shell_markers"]


@pytest.mark.parametrize("box", list(_ACCESS_BOXES.values()), ids=list(_ACCESS_BOXES))
def test_access_wording_with_only_a_teaser_still_gates(box):
    teaser = "".join(_prose_paragraphs(2))
    profile = _classify(_page(extra=box, body="<h2>Introduction</h2>" + teaser))
    assert profile["access_gated"] == gate.ACCESS_WORDING
    assert profile["content_kind"] == "abstract_html"


def test_embargo_notice_without_a_body_still_gates():
    notice = ("<p>This article has a delayed release (embargo) and will be available in PMC "
              "on 1 May 2023.</p>")
    profile = _classify(_page(extra=_furniture(1500) + notice))
    assert profile["access_gated"] == gate.ACCESS_WORDING
    assert profile["content_kind"] == "abstract_html"


def test_access_wording_with_a_short_body_is_gated_as_before():
    """Fail closed below the threshold: four body paragraphs gate, a full body does not."""
    box = _ACCESS_BOXES["tools_box"]
    short = _classify(_page(extra=box, body=_article_body(4)))
    assert short["access_gated"] == gate.ACCESS_WORDING
    full = _classify(_page(extra=box, body=_article_body(9)))
    assert full["access_gated"] is None
    assert full["content_kind"] == "fulltext_html"


def test_repeated_boilerplate_paragraphs_are_not_an_article_body():
    box = _ACCESS_BOXES["related_content_box"]
    repeated = _prose_paragraphs(1)[0] * 12
    profile = _classify(_page(extra=box, body=repeated))
    assert profile["access_gated"] == gate.ACCESS_WORDING
