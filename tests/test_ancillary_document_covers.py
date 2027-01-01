#!/usr/bin/env python3
# tests/test_ancillary_document_covers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A supplement, protocol or peer-review file is not the cited article.

Reviewer case A-1.  These files print the cited title and DOI on their cover,
so identity passed and they were stored and admitted as complete full text.
"""

from __future__ import annotations

import time

import pytest

from core.fetch.extraction import ancillary_documents as ancillary

_REF = {
    "title": "Pembrolizumab plus chemotherapy in metastatic non-small-cell lung cancer",
    "raw_entry": "Gandhi L, et al. Pembrolizumab plus chemotherapy in metastatic "
                 "non-small-cell lung cancer. N Engl J Med. 2018;378:2078-92.",
}
_CITATION = (
    "Gandhi L, Rodriguez-Abreu D, Gadgeel S, et al. Pembrolizumab plus chemotherapy in "
    "metastatic non-small-cell lung cancer. N Engl J Med 2018;378:2078-92. "
    "DOI: 10.1056/NEJMoa1801005"
)
_BODY = "\n\n".join(
    f"Table S{i}. Baseline characteristics of the patients in subgroup {i} by treatment arm."
    for i in range(1, 40)
)


def _issue(text: str, ref: dict | None = None) -> str | None:
    return ancillary.fulltext_material_issue(text, ref or _REF)


@pytest.mark.parametrize("cover", [
    "Supplementary Appendix\n\nThis appendix has been provided by the authors to give readers "
    f"additional information about their work.\n\nSupplement to: {_CITATION}",
    "Protocol\n\nThis trial protocol has been provided by the authors to give readers additional "
    f"information about their work.\n\nProtocol for: {_CITATION}",
    "Data Sharing Statement\n\nThis statement has been provided by the authors to give readers "
    f"additional information about their work.\n\nSupplement to: {_CITATION}",
    "Supplementary appendix\n\nThis appendix formed part of the original submission and has been "
    "peer reviewed. We post it as supplied by the authors.\n\n"
    f"Supplement to: {_CITATION}",
    "Peer Review File\n\nManuscript Title: Pembrolizumab plus chemotherapy in metastatic "
    "non-small-cell lung cancer\n\nReviewers' Comments:\n\nReviewer #1 (Remarks to the Author):",
], ids=["nejm_appendix", "nejm_protocol", "data_sharing", "lancet_appendix", "peer_review_file"])
def test_publisher_cover_of_an_accompanying_document_is_rejected(cover):
    assert _issue(cover + "\n\n" + _BODY) == "supplementary_information_not_cited_work"


def test_relation_sentence_wrapped_across_pdf_lines_after_a_long_etable_list():
    contents = "\n".join(f"eTable {i}. Outcome {i} by treatment arm" for i in range(1, 30))
    cover = (
        f"Supplemental Online Content\n{_CITATION}\n{contents}\n"
        "This supplemental material has been provided by the authors to give readers\n"
        "additional information about their work.\n"
    )
    assert _issue(cover + _BODY) == "supplementary_information_not_cited_work"


def test_protocol_article_without_a_relation_line_is_kept():
    text = (
        "Protocol\n\nEffect of early mobilisation after surgery: study protocol for a randomised "
        "controlled trial\n\nAbstract\n\nIntroduction Early mobilisation may shorten the stay.\n\n"
        + _BODY
    )
    assert _issue(text, {"title": "Effect of early mobilisation after surgery"}) is None


def test_trial_titled_with_protocol_is_still_protected_from_a_protocol_file():
    ref = {"title": "A randomized trial of protocol-based care for early septic shock"}
    cover = (
        "Protocol\n\nThis trial protocol has been provided by the authors to give readers "
        "additional information about their work.\n\nProtocol for: ProCESS Investigators. "
        "A randomized trial of protocol-based care for early septic shock.\n\n"
    )
    assert _issue(cover + _BODY, ref) == "supplementary_information_not_cited_work"
    known = "Supplementary Information\nSupplementary Information for\nA randomized trial\n\n"
    assert _issue(known + _BODY, ref) == "supplementary_information_not_cited_work"


def test_citation_that_names_the_appendix_keeps_it():
    ref = dict(_REF, raw_entry=_REF["raw_entry"] + " Supplementary Appendix.")
    cover = (
        "Supplementary Appendix\n\nThis appendix has been provided by the authors to give readers "
        f"additional information about their work.\n\nSupplement to: {_CITATION}\n\n"
    )
    assert _issue(cover + _BODY, ref) is None


@pytest.mark.parametrize("url", [
    "https://www.thelancet.com/cms/10.1016/S0140-6736(19)32222-6/attachment/8a4c/mmc1.pdf",
    "https://ars.els-cdn.com/content/image/1-s2.0-S0140673619322226-mmc1.pdf",
    "https://pmc.ncbi.nlm.nih.gov/articles/instance/7092819/bin/mmc1.pdf",
    "https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-021-09999-9/MediaObjects/"
    "41586_2021_9999_MOESM2_ESM.pdf",
    "https://www.bmj.com/content/bmj/suppl/2020/03/26/bmj.m1091.DC1/wyns055235.ww1.pdf",
    "https://www.medrxiv.org/content/medrxiv/early/2020/03/30/2020.03.24.20042937/DC1/embed/media-1.pdf",
    "https://cdn.jamanetwork.com/ama/content_public/journal/jama/938450/joi200052supp1_prod.pdf",
    "https://cdn.elifesciences.org/articles/12345/elife-12345-supp1-v2.pdf",
    "https://acsjournals.onlinelibrary.wiley.com/action/downloadSupplement?doi=10.3322%2Fcaac.21660"
    "&file=caac21660-sup-0001-TableS1.pdf",
    "https://www.nejm.org/doi/suppl/10.1056/NEJMoa1801005/suppl_file/nejmoa1801005_appendix.pdf",
    "https://example.org/files/article_protocol_appendix.pdf",
])
def test_supplement_files_do_not_enter_the_fetch_queue(url):
    assert ancillary.is_ancillary_document_url(url)


@pytest.mark.parametrize("url", [
    "https://academic.oup.com/annonc/article/30/Supplement_5/v851/5578526",
    "https://journals.example.org/content/45/suppl_1/S12.full.pdf",
    "https://www.thelancet.com/action/showPdf?pii=S0140-6736(19)32222-6",
    "https://www.nature.com/articles/s41586-021-09999-9.pdf",
    "https://www.bmj.com/content/368/bmj.m1091.full.pdf",
])
def test_article_urls_stay_eligible(url):
    assert not ancillary.is_ancillary_document_url(url)



_TITLE = "Graph attention for molecular property prediction"
_PROSE = (
    "Cells were cultured in standard medium and treated for the indicated times before lysis "
    "and analysis by immunoblotting, as described in the main text of the article. "
) * 6
_SUPPLEMENT_REF = {
    "title": _TITLE,
    "raw_entry": f"Roe A. {_TITLE}. Nature. 2021. doi:10.1234/title.of.work",
}


def _bare_supplement(heading, captions, headings=("Methods", "Results")):
    lines = [heading, _TITLE, "A. Roe, B. Poe", ""]
    for name in headings:
        lines += [name, _PROSE, ""]
    lines += [f"{caption} Characterisation of sample set {i}. {_PROSE[:150]}"
              for i, caption in enumerate(captions, 1)]
    return "\n".join(lines)


@pytest.mark.parametrize("heading,captions,headings", [
    ("Supplementary Information", [f"Supplementary Figure {i}." for i in range(1, 6)], ("Methods", "Results")),
    ("Supplementary Information", [f"Figure S{i}." for i in range(1, 6)], ("Methods", "Results")),
    ("Supplementary Material", [f"Supplementary Table {i}" for i in range(1, 4)], ("Methods",)),
    ("Supporting Information", [f"eTable {i}." for i in range(1, 4)], ("Materials and Methods", "Discussion")),
    ("Appendix A", ["Table A1.", "Table A2."], ("Methods",)),
    ("Supplementary Information", ["Supplementary Fig. 1.", "Supplementary Note 2."], ("Results",)),
], ids=["supp_figure", "figure_s", "supp_table", "etable", "appendix_a", "supp_note"])
def test_bare_supplement_heading_with_body_headings_and_captions_is_rejected(heading, captions, headings):
    """Review I1: methods and results headings no longer rescue a bare supplement heading."""
    text = _bare_supplement(heading, captions, headings)
    assert ancillary.fulltext_material_issue(text, _SUPPLEMENT_REF) == "supplementary_information_not_cited_work"


def test_tab_strip_over_an_article_with_an_abstract_heading_is_kept():
    article = "\n".join([
        "Article", "Supplementary Material", _TITLE, "A. Roe, B. Poe", "Abstract", _PROSE,
        "Introduction", _PROSE, "Methods", _PROSE, "Results", _PROSE, "Discussion", _PROSE,
    ])
    assert ancillary.fulltext_material_issue(article, _SUPPLEMENT_REF) is None
    # A supplement caption line in the same text makes it supplement content again.
    captioned = article + "\nSupplementary Figure 1. Sample set.\n"
    assert ancillary.fulltext_material_issue(captioned, _SUPPLEMENT_REF) == (
        "supplementary_information_not_cited_work"
    )


def test_a_run_of_blank_lines_in_the_head_is_read_in_linear_time():
    """Review I3: 20,000 newlines took 18 s in the heading and caption patterns."""
    import time

    text = "Supplementary Information\n" + _TITLE + "\n" + "\n" * 20000 + "Methods\n" + _PROSE
    started = time.perf_counter()
    issue = ancillary.fulltext_material_issue(text, _SUPPLEMENT_REF)
    assert time.perf_counter() - started < 1.0
    assert issue == "supplementary_information_not_cited_work"
    started = time.perf_counter()
    ancillary.fulltext_material_issue("Article\n" + "\n" * 20000 + "Supplementary Material\n", _SUPPLEMENT_REF)
    assert time.perf_counter() - started < 1.0


_ARTICLE_BODY = [
    "Introduction", _PROSE, "Methods", _PROSE, "Results", _PROSE, "Discussion", _PROSE,
]


@pytest.mark.parametrize("head", [
    ["Journal of Thoracic Studies", "Supplementary Material", _TITLE, "A. Roe, B. Poe"],
    ["Full Text", "Supplementary Materials", "Metrics", _TITLE, "A. Roe, B. Poe"],
    ["Article", "Supplementary Material", _TITLE, "A. Roe", "B. Poe", "Unit One", "Unit Two", "Unit Three"],
    ["PDF", "Supporting Information", _TITLE, "A. Roe, B. Poe"],
], ids=["journal_line", "full_text_tabs", "long_author_block", "pdf_link"])
def test_article_under_a_supplement_tab_label_is_kept(head):
    """R4-02: the words of a tab or link do not make an article a supplement."""
    article = "\n".join([*head, "Received: 3 March 2021", "Abstract", _PROSE, *_ARTICLE_BODY])
    assert ancillary.fulltext_material_issue(article, _SUPPLEMENT_REF) is None


@pytest.mark.parametrize("lines", [
    ["Supporting Information", _TITLE, "A. Roe", "Methods", _PROSE, "Results", _PROSE],
    ["Supplementary Material", _TITLE, "A. Roe", "Introduction", _PROSE, "Methods", _PROSE, "Results", _PROSE],
    ["Supporting Information", "for", _TITLE, "A. Roe", "Abstract", _PROSE, *_ARTICLE_BODY],
    ["Supporting Information", "Another work altogether", "Abstract", _PROSE, *_ARTICLE_BODY],
    ["Supporting Information", _TITLE, "Abstract", _PROSE, *_ARTICLE_BODY, "Supplementary Methods", _PROSE],
    ["Supplementary Material", _TITLE, "Abstract", _PROSE, *_ARTICLE_BODY, "Table S1. Samples."],
    ["Appendix A", _TITLE, "Abstract", _PROSE, *_ARTICLE_BODY],
    ["Supporting Information", _TITLE, "Abstract", "See the article.", "Methods", _PROSE, "Results", _PROSE,
     "Discussion", _PROSE],
], ids=["methods_results", "no_discussion", "for_next_line", "other_title", "supp_methods",
        "supp_table", "appendix", "no_running_opening"])
def test_supplement_with_an_article_like_shape_stays_rejected(lines):
    text = "\n".join(lines)
    assert ancillary.fulltext_material_issue(text, _SUPPLEMENT_REF) == (
        "supplementary_information_not_cited_work"
    )



@pytest.mark.parametrize("proof", [
    "Received 3 March 2021; accepted 9 May 2021", "Keywords: graphs, molecules",
    "J Chem Inf 2021;61:1234-1240", "Journal of Graphs, Volume 12, Article number 104",
    "Pattern Recognition 112 (2021) 107832",
], ids=["history", "keywords", "vancouver", "article_number", "elsevier"])
def test_only_the_article_own_front_lines_lift_the_tab_label(proof):
    """A supplement written as a companion paper carries none of them."""
    head = ["PDF", "Supporting Information", _TITLE, "A. Roe, B. Poe"]
    body = ["Abstract", _PROSE, *_ARTICLE_BODY]
    refused = "supplementary_information_not_cited_work"
    assert ancillary.fulltext_material_issue("\n".join([*head, *body]), _SUPPLEMENT_REF) == refused
    assert ancillary.fulltext_material_issue("\n".join([*head, proof, *body]), _SUPPLEMENT_REF) is None
    section = "\n".join([*head, proof, *body, "Supplementary Notes", _PROSE])
    assert ancillary.fulltext_material_issue(section, _SUPPLEMENT_REF) == refused


def _tab_page(*front, body=()):
    return "\n".join(["PDF", "Supporting Information", _TITLE, "A. Roe, B. Poe", *front,
                      "Abstract", _PROSE, *_ARTICLE_BODY, *body])


@pytest.mark.parametrize("line", [
    "Received: 4 March 2021", "Received 4 March 2021; accepted in revised form",
    "Received: March 4, 2021; Accepted: April 1, 2021", "(Received 4 March 2021; published 5 April 2021)",
    "Published online: 4 March 2021", "Article history: Received 2 January 2021",
    "Nature 590 (2021) 123456", "PLoS One. 2021;16(3):e0123456", "eLife 2021;10:e12345",
    "J. of the Society of Graphs, Vol. 12, pp. 34-56, 2021",
])
def test_a_front_matter_line_of_the_article_own(line):
    assert ancillary.fulltext_material_issue(_tab_page(line), _SUPPLEMENT_REF) is None


@pytest.mark.parametrize("front, body", [
    (["Received samples in 2020 were analysed first."], []),
    (["As shown before (Roe, Nature 2019;566:123-9), the model holds."], []),
    (["The values were taken from Nature 2019;566:123-9."], []),
    ([], ["Received 4 March 2021"]),
    ([], ["J Chem Inf 2021;61:1234-1240"]),
    (["Introduction", _PROSE, "Keywords: graphs"], []),
], ids=["received_sentence", "citation_in_sentence", "citation_ending_sentence", "date_in_body",
        "journal_in_body", "keywords_after_heading"])
def test_a_sign_outside_a_front_matter_line_of_its_own_does_not_count(front, body):
    assert ancillary.fulltext_material_issue(_tab_page(*front, body=body), _SUPPLEMENT_REF) == (
        "supplementary_information_not_cited_work"
    )


@pytest.mark.parametrize("front, body", [
    (["Supplementary Notes"], []), (["Supplementary Methods."], []),
    ([], ["Supplementary Movie 1. Samples."]), ([], ["Supplementary Data 2: samples"]),
    ([], ["Supplementary Audio S3 | samples"]), ([], ["Extended Data Figure 1. Samples."]),
    ([], ["S1 Table. Samples."]), ([], ["S2 Fig."]), (["belonging to the article"], []),
], ids=["notes_first", "methods_first", "movie", "data", "audio", "extended_data", "s1_table",
        "s2_fig", "belonging"])
def test_a_supplement_sign_wins_over_the_article_own_line(front, body):
    text = _tab_page("Received: 4 March 2021", *front, body=body)
    assert ancillary.fulltext_material_issue(text, _SUPPLEMENT_REF) == (
        "supplementary_information_not_cited_work"
    )


@pytest.mark.parametrize("sign", [
    "SI Appendix", "Online Resource 1. Samples.", "S1 Fig", "S1 Table",
])
def test_the_supplement_signs_of_other_publishers(sign):
    text = _tab_page("Received: 4 March 2021", body=[sign, _PROSE])
    assert ancillary.fulltext_material_issue(text, _SUPPLEMENT_REF) == (
        "supplementary_information_not_cited_work"
    )


@pytest.mark.parametrize("line", [
    "article history" + " " * 2900 + "received" + " " * 2900,
    "Received 4 March 2021" + " " * 5000 + "x",
    "Nature 590 (2021) 123456" + " " * 5000 + "x",
    "Supplementary Notes" + " " * 50000 + "x",
], ids=["history_label", "history_date", "journal_line", "supplement_heading"])
def test_a_padded_line_is_read_in_linear_time(line):
    started = time.perf_counter()
    ancillary.fulltext_material_issue(_tab_page("Keywords: graphs", line), _SUPPLEMENT_REF)
    ancillary.fulltext_material_issue(_tab_page(line), _SUPPLEMENT_REF)
    assert time.perf_counter() - started < 2
