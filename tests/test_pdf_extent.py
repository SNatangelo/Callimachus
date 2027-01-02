#!/usr/bin/env python3
# tests/test_pdf_extent.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A PDF that holds only part of the cited document is not its full text.

Reviewer case B-4: a publisher's first-page preview, a one-page title and
abstract, a repository cover sheet with the abstract, and a scan whose only
text layer is the cover were stored as ``fulltext_complete``.
"""

from __future__ import annotations

import sys

import pytest

from core.fetch.extraction import pdf_extent

DOI = "10.5555/fmed.29"
TITLE = "Native Article Identity Confirmed"
PAGE_TEXT = (
    "Patients in the experimental group received the conjugate on day one of each cycle, "
    "and dose reductions were allowed for grade three toxic effects. "
) * 22
CITED_PAGES = {"kind": "article_page_range", "normalized_value": "412-423"}


def _pdf(path, page_texts) -> str:
    # Only the tests that build a real PDF need PyMuPDF.  The pdfminer-fallback
    # tests fake both readers, so they run in an environment without PyMuPDF.
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for text in page_texts:
        page = doc.new_page()
        if text:
            page.insert_textbox(pymupdf.Rect(40, 40, 560, 800), text, fontsize=7)
    doc.save(str(path))
    doc.close()
    return str(path)


@pytest.mark.parametrize("value,span", [
    ("412-423", 12), ("412-23", 12), ("412–423", 12), ("S12-S20", 9), ("e1234", None),
    ("1-500", None), ("5-5", None), ("S12-20", 9), ("S12-T20", None), (None, None),
    ("iv192-iv237", 46), ("iv192–iv237", 46), ("e12-e20", 9), ("A1-A9", 9), ("iv192-v237", None),
])
def test_cited_page_span(value, span):
    assert pdf_extent.cited_page_span({"pages": value}) == span


@pytest.mark.parametrize("raw,span", [
    ("Planchard D, Popat S, Kerr K, et al. Metastatic non-small cell lung cancer: ESMO Clinical "
     "Practice Guidelines. Ann Oncol. 2018;29(Suppl 4):iv192-iv237.", 46),
    ("Planchard D, Popat S, Kerr K, et al. Metastatic non-small cell lung cancer: ESMO Clinical "
     "Practice Guidelines. Ann Oncol. 2018;29:iv192-iv237.", 46),
    ("Planchard D, Popat S, Kerr K, et al. Metastatic non-small cell lung cancer: ESMO Clinical "
     "Practice Guidelines. Ann Oncol. 2018;29(Suppl 4):192-237.", 46),
    ("Smith J, Jones K. A study of something important in plants. PLoS One. 2015;10(3):S12-S20.", 9),
    ("Smith J, Jones K. A study of something important in plants. PLoS One. 2015;10(3):e0118432.", None),
])
def test_cited_span_from_a_parsed_reference(raw, span):
    """Review 2.4: ``29(Suppl 4):iv192-iv237`` gave no span."""
    from core.parse import reference_builder

    assert pdf_extent.cited_page_span(reference_builder._make_reference(1, raw)) == span


def test_cited_span_comes_from_the_citation_before_the_resolver():
    ref = {"cited_coordinates": [CITED_PAGES]}
    assert pdf_extent.cited_page_span(ref, {"matched_page": "1-30"}) == 12
    assert pdf_extent.cited_page_span({}, {"matched_page": "100-109"}) == 10


def test_first_page_preview_of_a_cited_article_is_an_excerpt(tmp_path):
    path = _pdf(tmp_path / "preview.pdf", [PAGE_TEXT])
    ref = {"cited_coordinates": [CITED_PAGES]}
    assert pdf_extent.pdf_extent_issue(path, ref) == pdf_extent.EXCERPT_OF_CITED_PAGES


def test_complete_article_and_compact_author_copy_are_not_excerpts(tmp_path):
    ref = {"cited_coordinates": [CITED_PAGES]}
    complete = _pdf(tmp_path / "complete.pdf", [PAGE_TEXT] * 12)
    assert pdf_extent.pdf_extent_issue(complete, ref) is None
    # Fewer pages than the print, but each one dense: a preprint layout.
    dense = _pdf(tmp_path / "dense.pdf", [PAGE_TEXT * 2] * 7)
    assert pdf_extent.pdf_extent_issue(dense, ref) is None


def test_one_page_pdf_without_a_cited_span_is_not_judged(tmp_path):
    """Known limit: with no page range in the citation a one-page abstract passes."""
    path = _pdf(tmp_path / "abstract.pdf", [PAGE_TEXT])
    assert pdf_extent.pdf_extent_issue(path, {}) is None


def test_scan_with_a_text_cover_is_mostly_textless(tmp_path):
    header = "FICTIONAL ONCOLOGY   Lindqvist et al."
    path = _pdf(tmp_path / "scan.pdf", [PAGE_TEXT] + [header] * 11)
    assert pdf_extent.pdf_extent_issue(path, {}) == pdf_extent.MOSTLY_TEXTLESS_PAGES


def _fake_pages(monkeypatch, pages, truncated=False):
    """Fake the page reader: ``pages`` are ``(letters, markers[, caption])`` tuples."""
    stats = [pdf_extent.PageStats(*page) for page in pages]
    monkeypatch.setattr(
        pdf_extent, "_page_counts", lambda _path: pdf_extent.PageCounts(stats, truncated))


def test_a_page_of_unmapped_glyphs_is_unreadable(monkeypatch):
    _fake_pages(monkeypatch, [(1100, 0), (0, 420)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) == pdf_extent.UNREADABLE_PAGES
    _fake_pages(monkeypatch, [(1100, 0), (900, 25)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None


def test_pymupdf_replacement_characters_count_as_unmapped_glyphs():
    assert pdf_extent._counts("\ufffd" * 30 + " p. 2")[:3] == (1, 30, False)
    assert pdf_extent._counts("(cid:12)(cid:7) ab")[:3] == (2, 2, False)
    assert pdf_extent._counts("Figure 3. Waterfall plot.").caption


def test_ocr_text_is_judged_on_its_page_count_only(tmp_path):
    ref = {"cited_coordinates": [CITED_PAGES]}
    # A scanned one-page preview of a twelve-page article is still an excerpt.
    preview = _pdf(tmp_path / "preview.pdf", [PAGE_TEXT])
    assert pdf_extent.pdf_extent_issue(
        preview, ref, extract_method="pdf+ocr/tesseract") == pdf_extent.EXCERPT_OF_CITED_PAGES
    # A whole scan with a text-layer cover: its letters came from OCR, not the layer.
    header = "FICTIONAL ONCOLOGY   Lindqvist et al."
    scan = _pdf(tmp_path / "scan.pdf", [PAGE_TEXT] + [header] * 11)
    assert pdf_extent.pdf_extent_issue(scan, ref, extract_method="pdf+ocr/tesseract") is None


def test_unopenable_file_is_unverifiable_when_a_span_is_cited(tmp_path, monkeypatch):
    """No silent pass: neither reader can count the pages of a cited span."""
    _without_pymupdf(monkeypatch)
    _pdfminer_text(monkeypatch, ValueError("not a pdf"))
    ref = {"cited_coordinates": [CITED_PAGES]}
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.7 not a document")
    assert pdf_extent.pdf_extent_issue(str(broken), ref) == pdf_extent.PAGE_EXTENT_UNVERIFIABLE
    assert pdf_extent.pdf_extent_issue(
        str(broken), ref, extract_method="pdf+ocr/tesseract") == pdf_extent.PAGE_EXTENT_UNVERIFIABLE
    # With no span there is nothing to compare, and the file is not judged.
    assert pdf_extent.pdf_extent_issue(str(broken), {}) is None
    fields = pdf_extent.extent_rejection_fields(pdf_extent.PAGE_EXTENT_UNVERIFIABLE)
    assert fields["reason_code"] == "pdf_extent_unverifiable"
    assert fields["pdf_extent"] == "page_extent_unverifiable"


def _without_pymupdf(monkeypatch):
    monkeypatch.setitem(sys.modules, "pymupdf", None)  # `import pymupdf` raises ImportError


def _pdfminer_text(monkeypatch, text_or_error):
    def fake(_path, **_kwargs):
        if isinstance(text_or_error, Exception):
            raise text_or_error
        return text_or_error

    monkeypatch.setattr("core.fetch.extraction.pdfminer_pages.extract_text", fake)


def _basic(counts):
    return [page[:3] for page in counts.pages], counts.truncated


def test_pdfminer_decides_when_pymupdf_is_missing(monkeypatch):
    _without_pymupdf(monkeypatch)
    _pdfminer_text(monkeypatch, "p1 text\fp2\f")
    assert _basic(pdf_extent._page_counts("x.pdf")) == ([(5, 0, False), (1, 0, False)], False)
    _pdfminer_text(monkeypatch, "p1\f\f")  # a textless last page still counts
    assert _basic(pdf_extent._page_counts("x.pdf")) == ([(1, 0, False), (0, 0, False)], False)


def test_pdfminer_fallback_runs_the_partial_pdf_checks(monkeypatch):
    _without_pymupdf(monkeypatch)
    ref = {"cited_coordinates": [CITED_PAGES]}
    _pdfminer_text(monkeypatch, PAGE_TEXT + "\f")
    assert pdf_extent.pdf_extent_issue("x.pdf", ref) == pdf_extent.EXCERPT_OF_CITED_PAGES
    _pdfminer_text(monkeypatch, PAGE_TEXT + "\f" + "header\f" * 11)
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) == pdf_extent.MOSTLY_TEXTLESS_PAGES
    _pdfminer_text(monkeypatch, (PAGE_TEXT + "\f") * 12)
    assert pdf_extent.pdf_extent_issue("x.pdf", ref) is None


def test_pdfminer_decides_when_pymupdf_cannot_open_the_file(tmp_path, monkeypatch):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.7 not a document")
    _pdfminer_text(monkeypatch, PAGE_TEXT + "\f")
    ref = {"cited_coordinates": [CITED_PAGES]}
    assert pdf_extent.pdf_extent_issue(str(broken), ref) == pdf_extent.EXCERPT_OF_CITED_PAGES


def test_page_counts_is_none_when_both_readers_fail(monkeypatch):
    _without_pymupdf(monkeypatch)
    _pdfminer_text(monkeypatch, ValueError("not a pdf"))
    assert pdf_extent._page_counts("x.pdf") is None
    _pdfminer_text(monkeypatch, "")
    assert pdf_extent._page_counts("x.pdf") is None


def _store(tmp_path, monkeypatch, pdf_path, ref, **kwargs):
    from core.fetch.storage import content_store, fetch_store
    from core.resolve import sources

    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(tmp_path / "state"))
    run = tmp_path / "run"
    run.mkdir(exist_ok=True)
    text = f"{TITLE}\nJane Doe\ndoi: {DOI}\nAbstract\n{PAGE_TEXT}"
    resolved = {
        "status": "resolved", "matched_title": TITLE, "resolution_basis": "doi",
        "identity_state": "resolved_strong_declared",
        "identity": {"scheme": "doi", "value": DOI, "is_strong": True, "class_": "global"},
    }
    result = fetch_store.try_store_fulltext(
        str(run), ref, resolved, text, method="metadata",
        source_ref="https://publisher.example/article.pdf",
        candidate_context={"title": TITLE, "identifiers": {"doi": DOI}},
        original_source_path=pdf_path, original_file_format="pdf", **kwargs,
    )
    return result, sources.load_manifest(str(run)).get("entries", [])


def _ref(**extra):
    return {"id": "fmed-29", "ref_number": 29, "doi": DOI, "title": TITLE,
            "raw_entry": f"Doe J. {TITLE}. Fict Oncol. 2024;33:412-423.", **extra}


def test_fetched_preview_pdf_is_not_stored(tmp_path, monkeypatch):
    path = _pdf(tmp_path / "preview.pdf", [PAGE_TEXT])
    result, entries = _store(tmp_path, monkeypatch, path, _ref(cited_coordinates=[CITED_PAGES]))
    assert result["status"] == "quality_error"
    assert result["reason_code"] == "pdf_extent_incomplete"
    assert result["pdf_extent"] == pdf_extent.EXCERPT_OF_CITED_PAGES
    assert entries == []


def test_fetched_pdf_without_a_cited_span_is_stored(tmp_path, monkeypatch):
    path = _pdf(tmp_path / "preview.pdf", [PAGE_TEXT])
    result, entries = _store(tmp_path, monkeypatch, path, _ref())
    assert result["status"] == "stored"
    assert [entry["tier"] for entry in entries] == ["fulltext"]


def test_operator_attested_pdf_is_taken_on_the_operator_word(tmp_path, monkeypatch):
    path = _pdf(tmp_path / "preview.pdf", [PAGE_TEXT])
    result, _entries = _store(
        tmp_path, monkeypatch, path, _ref(cited_coordinates=[CITED_PAGES]),
        identity_attested=True,
        storage_provenance={"mapping": "controlled_task_answer", "supplied_by": "user",
                            "supplied_via": "controlled_task_answer:task-b4"},
    )
    assert result["status"] == "stored"


def test_fetched_pdf_with_uncountable_pages_is_rejected_not_stored(tmp_path, monkeypatch):
    """Review 2.4: with neither reader the extent check used to vanish and the file was stored."""
    _without_pymupdf(monkeypatch)
    _pdfminer_text(monkeypatch, ValueError("not a pdf"))
    path = tmp_path / "preview.pdf"
    path.write_bytes(b"%PDF-1.7 not a document")
    result, entries = _store(tmp_path, monkeypatch, str(path), _ref(cited_coordinates=[CITED_PAGES]))
    assert result["status"] == "quality_error"
    assert result["reason_code"] == "pdf_extent_unverifiable"
    assert result["pdf_extent"] == pdf_extent.PAGE_EXTENT_UNVERIFIABLE
    assert entries == []
    # No cited span: nothing to compare, the file is not judged.
    result, entries = _store(tmp_path, monkeypatch, str(path), _ref())
    assert result["status"] == "stored"


def test_pdfminer_reads_a_bounded_number_of_pages(monkeypatch):
    _without_pymupdf(monkeypatch)
    seen = {}

    def fake(_path, **kwargs):
        seen.update(kwargs)
        return (PAGE_TEXT + "\f") * (pdf_extent.PDFMINER_MAX_PAGES + 1)

    monkeypatch.setattr("core.fetch.extraction.pdfminer_pages.extract_text", fake)
    assert seen == {}
    counts = pdf_extent._page_counts("x.pdf")
    assert seen == {"maxpages": pdf_extent.PDFMINER_MAX_PAGES + 1}
    assert counts.truncated and len(counts.pages) == pdf_extent.PDFMINER_MAX_PAGES
    assert pdf_extent.PDFMINER_MAX_PAGES > pdf_extent._MAX_SPAN
    # The bound was hit: the file holds more pages than any cited span, so a
    # book-sized PDF is not rejected for a chapter or article citation.
    for ref in ({"cited_coordinates": [CITED_PAGES]}, {"pages": "1-200"}):
        assert pdf_extent.pdf_extent_issue("x.pdf", ref) is None
        assert pdf_extent.pdf_extent_issue("x.pdf", ref, extract_method="pdf+ocr/tesseract") is None
    # Without a span the text-layer checks still run on the pages that were read.
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None
    # A file exactly at the bound is complete, not truncated.
    monkeypatch.setattr(
        "core.fetch.extraction.pdfminer_pages.extract_text",
        lambda _path, **_kw: (PAGE_TEXT + "\f") * pdf_extent.PDFMINER_MAX_PAGES)
    assert not pdf_extent._page_counts("x.pdf").truncated


def test_cover_plus_abstract_on_two_pages_is_not_a_three_page_article(monkeypatch):
    """Review C1: 2 pages was not 'fewer than 3 minus 1'.  Citations of 2-4 pages get no allowance."""
    cover_abstract = [(300, 0, False), (1200, 0, False)]
    ref = {"pages": "412-414"}
    _fake_pages(monkeypatch, cover_abstract)
    assert pdf_extent.pdf_extent_issue("x.pdf", ref) == pdf_extent.EXCERPT_OF_CITED_PAGES
    assert pdf_extent.pdf_extent_issue(
        "x.pdf", ref, extract_method="pdf+ocr/tesseract") == pdf_extent.EXCERPT_OF_CITED_PAGES
    # A dense two-page layout of a three-page article is a compact copy, not an excerpt.
    _fake_pages(monkeypatch, [(3400, 0, False), (3400, 0, False)])
    assert pdf_extent.pdf_extent_issue("x.pdf", ref) is None
    # Longer citations keep the allowance for partial first and last pages.
    _fake_pages(monkeypatch, [(1200, 0, False)] * 4)
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-416"}) is None
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-417"}) == pdf_extent.EXCERPT_OF_CITED_PAGES


def test_a_whole_article_with_one_unreadable_page_is_kept(monkeypatch):
    """Review D1: five text pages plus one page of unmapped glyphs, cited over six pages."""
    pages = [(1500, 0, False)] * 5 + [(0, 60, False)]
    _fake_pages(monkeypatch, pages)
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-417"}) is None
    # Readable pages that cannot cover the cited span still reject.
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-423"}) == pdf_extent.UNREADABLE_PAGES
    # No span, nothing to cover: unchanged.
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) == pdf_extent.UNREADABLE_PAGES


def test_a_short_article_with_figure_pages_is_kept(monkeypatch):
    """Review D2: two text pages and three figure pages with short captions."""
    figures = [(45, 0, True)] * 3
    _fake_pages(monkeypatch, [(1500, 0, False)] * 2 + figures)
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-417"}) is None
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) == pdf_extent.MOSTLY_TEXTLESS_PAGES
    # The same page letters without caption lines are a scan's running headers.
    _fake_pages(monkeypatch, [(1500, 0, False)] * 2 + [(45, 0, False)] * 3)
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-417"}) == pdf_extent.MOSTLY_TEXTLESS_PAGES


def test_scan_with_a_text_cover_stays_rejected_for_any_cited_span(monkeypatch):
    """Review P4 must not be reopened by the coverage rule."""
    _fake_pages(monkeypatch, [(3000, 0, False)] + [(28, 0, False)] * 11)
    for ref in ({}, {"pages": "412-414"}, {"pages": "412-423"}):
        assert pdf_extent.pdf_extent_issue("x.pdf", ref) == pdf_extent.MOSTLY_TEXTLESS_PAGES


def test_real_pdf_figure_pages_are_recognised_by_their_caption(tmp_path):
    captions = [f"Figure {n}. Kaplan-Meier estimates of overall survival." for n in (1, 2, 3)]
    path = _pdf(tmp_path / "short.pdf", [PAGE_TEXT, PAGE_TEXT] + captions)
    assert pdf_extent.pdf_extent_issue(path, {"pages": "412-417"}) is None
    scan = _pdf(tmp_path / "scan.pdf", [PAGE_TEXT, PAGE_TEXT] + ["FICTIONAL ONCOLOGY   Lindqvist"] * 3)
    assert pdf_extent.pdf_extent_issue(scan, {"pages": "412-417"}) == pdf_extent.MOSTLY_TEXTLESS_PAGES


def _abstract_page(letters, **flags):
    return pdf_extent.PageStats(letters, 0, False, **flags)


def test_heading_flags_are_read_from_a_pages_text():
    assert pdf_extent._counts("Title\nAbstract\nBackground text").abstract
    assert not pdf_extent._counts("Title\nThe abstract of this paper is short").abstract
    assert pdf_extent._counts("Title\n2. Methods\nWe did").body_heading
    assert not pdf_extent._counts("Title\nMethods: we did").body_heading


def test_abstract_only_pdf_without_a_cited_span_is_an_excerpt(monkeypatch):
    """Rule A: article-number citation, one or two text pages, an Abstract heading, no body heading."""
    for pages in ([_abstract_page(2500, abstract=True)],
                  [_abstract_page(2500, abstract=True), _abstract_page(1500)]):
        _fake_pages(monkeypatch, pages)
        assert pdf_extent.pdf_extent_issue("x.pdf", {}) == pdf_extent.EXCERPT_OF_CITED_PAGES
    fields = pdf_extent.extent_rejection_fields(pdf_extent.EXCERPT_OF_CITED_PAGES)
    assert fields["reason_code"] == "pdf_extent_incomplete"


def test_short_letter_with_an_abstract_heading_is_rejected_as_the_accepted_cost(monkeypatch):
    """A genuine short research letter that prints "Abstract" and no body heading is rejected.

    Accepted cost of rule A (decided with the user): a short letter whose own text carries an
    Abstract heading but none of Introduction/Methods/Results/Discussion/References, under 6000
    letters, is indistinguishable from a publisher's abstract-only preview.  Only automatically
    fetched files are judged; a user-supplied file skips this check.
    """
    _fake_pages(monkeypatch, [_abstract_page(3000, abstract=True), _abstract_page(2000)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) == pdf_extent.EXCERPT_OF_CITED_PAGES


_MEETING_ABSTRACT_PAGE = [_abstract_page(2500, abstract=True)]


def test_a_meeting_abstract_cited_by_its_number_is_not_an_excerpt(monkeypatch):
    """Rule A rejects a one-page "Abstract" file; a cited meeting abstract is exactly that."""
    _fake_pages(monkeypatch, _MEETING_ABSTRACT_PAGE)
    article = {"title": "Pembrolizumab in brain metastases", "journal": "Ann Oncol",
               "volume": "30", "pages": None,
               "raw_entry": "Smith J. Pembrolizumab in brain metastases. Ann Oncol. 2019;30."}
    assert pdf_extent.pdf_extent_issue("x.pdf", article) == pdf_extent.EXCERPT_OF_CITED_PAGES
    abstracts = [
        {**article, "source_type": "meeting abstract"},
        {**article, "type": "Conference-Abstract"},
        {**article, "source_type": "poster"},
        {**article, "title": article["title"] + " [Abstract]"},
        {**article, "raw_entry": article["raw_entry"] + " Abstract no. 1234."},
        {**article, "raw_entry": article["raw_entry"] + " Abstract #LBA5."},
        {**article, "journal": "Proceedings of the Annual Meeting of the ASCO",
         "raw_entry": "Smith J. Pembrolizumab in brain metastases. Proc ASCO. 2019; Abstract 9001."},
        {**article, "issue": "Suppl 4", "raw_entry": article["raw_entry"] + " Abstract 1234."},
    ]
    for ref in abstracts:
        assert pdf_extent.cites_an_abstract(ref), ref
        assert pdf_extent.pdf_extent_issue("x.pdf", ref) is None, ref


def test_an_ordinary_article_citation_is_not_taken_for_an_abstract(monkeypatch):
    _fake_pages(monkeypatch, _MEETING_ABSTRACT_PAGE)
    ordinary = [
        {"source_type": "article", "journal": "Lancet Oncol", "title": "A pooled analysis",
         "raw_entry": "Smith J. A pooled analysis. Lancet Oncol. 2019;20:e0118432."},
        # An abstract number without a meeting or a supplement says nothing.
        {"journal": "Lancet Oncol", "raw_entry": "Smith J. A pooled analysis. Lancet 2019. Abstract 12."},
        # A meeting container without an abstract number says nothing.
        {"journal": "Proceedings of the National Academy of Sciences", "raw_entry": "Smith J. 2019."},
        {"journal": "Lancet", "issue": "Suppl 4", "raw_entry": "Smith J. A pooled analysis. 2019."},
        {},
    ]
    for ref in ordinary:
        assert not pdf_extent.cites_an_abstract(ref), ref
        assert pdf_extent.pdf_extent_issue("x.pdf", ref) == pdf_extent.EXCERPT_OF_CITED_PAGES, ref
    # Rule B (a repository cover) still applies to a cited abstract.
    cover = pdf_extent.PageStats(900, 0, False, cover=True)
    _fake_pages(monkeypatch, [])
    monkeypatch.setattr(pdf_extent, "_page_counts", lambda _p: pdf_extent.PageCounts(
        [cover, _abstract_page(1500, abstract=True)]))
    assert pdf_extent.pdf_extent_issue(
        "x.pdf", {"source_type": "abstract"}) == pdf_extent.EXCERPT_OF_CITED_PAGES


def test_letters_and_research_letters_without_a_cited_span_are_kept(monkeypatch):
    # A one- or two-page letter or correspondence with no Abstract heading.
    _fake_pages(monkeypatch, [_abstract_page(2500)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None
    _fake_pages(monkeypatch, [_abstract_page(2500), _abstract_page(1500)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None
    # A two-page research letter with an Abstract and an Introduction or References.
    for flags in ({"body_heading": True},):
        _fake_pages(monkeypatch, [_abstract_page(2500, abstract=True, **flags), _abstract_page(1500)])
        assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None
    # Abstract, no body heading, but 6000 letters or more, or three pages.
    _fake_pages(monkeypatch, [_abstract_page(3000, abstract=True), _abstract_page(3000)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None
    _fake_pages(monkeypatch, [_abstract_page(1000, abstract=True)] + [_abstract_page(1000)] * 2)
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None


def test_repository_cover_plus_one_thin_page_is_an_excerpt_without_a_span(monkeypatch):
    """Rule B: the cover is left out of the count; one page under 3500 letters is a preview."""
    cover = _abstract_page(400, cover=True)
    _fake_pages(monkeypatch, [cover, _abstract_page(2500)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) == pdf_extent.EXCERPT_OF_CITED_PAGES
    # A dense page, a second page, or no cover at all is not judged.
    _fake_pages(monkeypatch, [cover, _abstract_page(3500)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None
    _fake_pages(monkeypatch, [cover, _abstract_page(2500), _abstract_page(2500)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None
    _fake_pages(monkeypatch, [_abstract_page(2500)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}) is None


def test_cover_detection_is_the_ancillary_documents_one():
    from core.fetch.extraction import ancillary_documents

    cover = (
        "Citation for published version (APA): Smith (2020).\nDocument status and date: 2020.\n"
        "Please check the document version of this publication.\n" + "Policy text. " * 40
        + "\nGeneral rights\nTake down policy\nDownload date: 27 Aug. 2026\n"
    )
    assert ancillary_documents.is_repository_cover_sheet(cover)
    assert pdf_extent._counts(cover).cover
    assert not pdf_extent._counts("Plain page text.").cover


def test_ocr_pages_are_not_judged_by_the_no_span_rules(monkeypatch):
    _fake_pages(monkeypatch, [_abstract_page(2500, abstract=True)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {}, extract_method="pdf+ocr/tesseract") is None


def test_two_text_pages_do_not_waive_three_scanned_pages_of_a_two_page_citation(monkeypatch):
    """Review I4: the span was "covered" by two text pages of a five-page scan."""
    _fake_pages(monkeypatch, [(1500, 0, False)] * 2 + [(0, 0, False)] * 3)
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-413"}) == pdf_extent.MOSTLY_TEXTLESS_PAGES
    # At least half of the pages usable: the rule is still waived (two text pages and one scan).
    _fake_pages(monkeypatch, [(1500, 0, False)] * 2 + [(0, 0, False)])
    assert pdf_extent.pdf_extent_issue("x.pdf", {"pages": "412-413"}) is None


def test_a_run_of_blank_lines_is_read_in_linear_time():
    """Review I3: "^\\s*" at every line start made 20,000 newlines take a minute."""
    import time

    page = "Title\n" + "\n" * 20000 + "text"
    started = time.perf_counter()
    stats = pdf_extent._counts(page + "\nAbstract")
    assert time.perf_counter() - started < 1.0
    assert stats.abstract and not stats.caption and not stats.body_heading
    assert pdf_extent._counts("\n\nFigure 2.\n  Methods  \n").caption
    assert pdf_extent._counts("\n\n  Methods  \n").body_heading


_ORDINARY_ARTICLES_WITH_ABSTRACT_WORDING = [
    ("Learning abstract 3D shape representations", "Proceedings of the National Academy of Sciences",
     "Roe A. Learning abstract 3D shape representations. Proceedings of the National Academy of Sciences 2021;118:e2012345118."),
    ("Is the abstract no longer needed?", "Learned Publishing",
     "Roe A. Is the abstract no longer needed? Learned Publishing 2020;33:e1310."),
    ("Graphical abstracts: 10 tips for authors", "Mayo Clinic Proceedings",
     "Roe A. Graphical abstracts: 10 tips for authors. Mayo Clinic Proceedings 2020;95:e1310."),
    ("Structured abstracts 20 years on", "BMJ",
     "Roe A. Structured abstracts 20 years on. BMJ 2010;340(Suppl 2):c1234."),
]


def test_abstract_wording_inside_the_cited_title_is_not_a_cited_abstract():
    for title, journal, raw in _ORDINARY_ARTICLES_WITH_ABSTRACT_WORDING:
        ref = {"title": title, "journal": journal, "raw_entry": raw}
        assert not pdf_extent.cites_an_abstract(ref), title
        # Without the raw entry only the title field carries the wording.
        assert not pdf_extent.cites_an_abstract({"title": title, "journal": journal}), title


def test_an_abstract_marker_outside_the_cited_title_still_counts():
    article = {"title": "Zentuximab in thymic carcinoma", "journal": "Ann Oncol"}
    for raw in (
        "Lindqvist M. Zentuximab in thymic carcinoma. Ann Oncol 2019;30(suppl_5):v851. Abstract LBA8.",
        "Lindqvist M. Zentuximab in thymic carcinoma. Ann Oncol 2019. Abstract no. 12.",
    ):
        assert pdf_extent.cites_an_abstract({**article, "raw_entry": raw}), raw
    # A numbered title ("Abstract 4521: ...") is how a meeting abstract is catalogued.
    assert pdf_extent.cites_an_abstract({
        "title": "Abstract 4521: Zentuximab in thymic carcinoma",
        "journal": "Cancer Research", "issue": "16 Suppl",
        "raw_entry": "Lindqvist M. Abstract 4521: Zentuximab in thymic carcinoma. Cancer Res 2020;80(16 Suppl).",
    })


def test_supplement_and_proceedings_wordings_of_meeting_abstracts_are_recognised():
    title = "Zentuximab in thymic carcinoma"
    for raw in (
        "Lindqvist M. Zentuximab in thymic carcinoma. J Clin Oncol 2019;37(15_suppl):abstr 9501.",
        "Lindqvist M. Zentuximab in thymic carcinoma. Blood 2019;134(Supplement_1):567. Abstract 567.",
        "Lindqvist M. Zentuximab in thymic carcinoma. Blood 2019;134(Supplement 1):567. Abstract 567.",
        "Lindqvist M. Zentuximab in thymic carcinoma. Ann Oncol 2019;30(suppl_5):v851. Abstract LBA8.",
        "Lindqvist M. Zentuximab in thymic carcinoma. Proc Am Soc Clin Oncol 2003;22: abstr 1234.",
    ):
        assert pdf_extent.cites_an_abstract({"title": title, "raw_entry": raw}), raw
    # Near misses: a word that only contains "suppl", a number with no meeting or supplement.
    for raw in (
        "Lindqvist M. Zentuximab in thymic carcinoma. Blood 2019;134 (Supplementary data). Abstract 567.",
        "Lindqvist M. Zentuximab in thymic carcinoma. Blood 2019;134:567. Abstract 567.",
    ):
        assert not pdf_extent.cites_an_abstract({"title": title, "raw_entry": raw}), raw
