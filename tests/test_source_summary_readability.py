# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence display reflows PDF lines while keeping recorded facts unchanged."""
from contextlib import closing
from copy import deepcopy

import pytest

from tests.test_desktop_gui_optional import _isolated_gui_preferences  # noqa: F401

from core.gui.desktop import load_translations
from core.gui.sources.outcomes import outcome_color
from core.gui.sources.summary_html import _source_evidence_html, _source_summary_html


def _pair(number=1, evidence=None):
    return {
        "claim_id": f"c{number}", "ref_id": "r1", "status": "open",
        "claim_text": f"Synthetic claim {number}.",
        "jury1_record": {
            "explanation": "Recorded explanation.",
            "evidence": evidence or [],
        },
        "jury2_record": {"result": "pending", "reason": "Recorded review."},
    }


def _completed_pair(number=1, evidence=None):
    pair = _pair(number, evidence)
    pair.update({
        "status": "accepted",
        "terminal_outcome": "supports",
        "terminal_cause": "jury2_accepted",
        "winner_call_id": f"winner-{number}",
        "jury1_outcome": "supports",
    })
    pair["jury2_record"] = {**pair["jury2_record"], "result": "accepted"}
    return pair


def _row(pairs):
    return {
        "title": "Synthetic source", "ref_id": "r1",
        "details": {"verification_pairs": pairs},
        "_summary_expanded_verification_pairs": {
            (pair["claim_id"], "r1", "") for pair in pairs
            if isinstance(pair, dict) and pair.get("claim_id")
        },
    }


@pytest.mark.parametrize(
    ("language", "expected_label", "cited_language", "record_language"),
    [
        ("en", "Probable title translation", "German", "English"),
        ("it", "Probabile traduzione del titolo", "Tedesco", "Inglese"),
    ],
)
def test_source_summary_shows_validated_title_language_without_relabeling_identity(
    monkeypatch, language, expected_label, cited_language, record_language,
):
    from tests.test_multilingual_title_language_phase3 import (
        _GERMAN_TITLE,
        _ENGLISH_TITLE,
        _DOI_PREFIX,
        _reference,
        _resolve_direct,
    )

    reference = _reference(_GERMAN_TITLE, doi=f"{_DOI_PREFIX}.gui-summary")
    resolved = _resolve_direct(
        monkeypatch,
        cited_title=_GERMAN_TITLE,
        record_title=_ENGLISH_TITLE,
        doi=f"{_DOI_PREFIX}.gui-summary",
    )
    assert resolved["status"] == "resolved"
    assert resolved["title_discrepancy"]["kind"] == "probable_translation"

    html = _source_summary_html({
        "title": "<script>source title</script>",
        "_summary_technical_details_expanded": True,
        "details": {"parsed": reference, "resolved": resolved},
    }, load_translations(language), dark=False)

    assert expected_label in html
    assert cited_language in html and record_language in html
    assert "A global survey" in html
    assert "Lookup result:" in html if language == "en" else "Esito della ricerca:" in html
    assert "Matched" in html if language == "en" else "Corrispondenza trovata" in html
    assert "&lt;script&gt;source title&lt;/script&gt;" in html
    assert "<script>source title</script>" not in html


def test_source_summary_omits_unknown_title_language_advisory_kind():
    row = {
        "title": "Cited title",
        "details": {
            "parsed": {"title": "A different current title"},
            "resolved": {
                "status": "resolved",
                "matched_title": "Record title",
                "title_discrepancy": {"version": 1, "kind": "unknown"},
            },
        },
    }
    html = _source_summary_html(row, load_translations("en"), dark=False)
    assert "Probable title translation" not in html
    assert "Title discrepancy for identified work" not in html
    assert "Title language undetermined" not in html


@pytest.mark.parametrize("language", ["en", "it"])
def test_source_summary_shows_terminal_author_omission_with_only_safe_evidence_link(language):
    text = load_translations(language)
    provenance = {
        "provider": "neurips_search", "record_scheme": "url",
        "record_value": "https://proceedings.neurips.cc/paper_files/paper/2023/hash/0123456789abcdef0123456789abcdef-Abstract-Conference.html",
        "metadata_field": "citation_author",
    }
    row = {"details": {"parsed": {"title": "Cited work"}, "resolved": {
        "status": "resolved",
        "bibliographic_integrity": {"fields": {"authors": {
            "status": "mismatch",
            "reason": "authors_terminal_omission_corroborated_edition",
            "cited": "Alice Adams; Bea Barr",
            "observed": "Alice Adams; Bea Barr; Cam Chen",
            "provenance": provenance,
        }}},
    }}}

    html = _source_summary_html(row, text, dark=False)
    assert text["summary_terminal_author_omission"] in html
    assert "Cam Chen" in html
    assert f"href='{provenance['record_value']}'" in html

    unsafe = deepcopy(row)
    unsafe["details"]["resolved"]["bibliographic_integrity"]["fields"]["authors"]["provenance"]["record_value"] = (
        "https://evil.example/paper/2023/hash/0123456789abcdef0123456789abcdef-Abstract.html"
    )
    unsafe_html = _source_summary_html(unsafe, text, dark=False)
    assert "href='https://evil.example/" not in unsafe_html


@pytest.mark.parametrize("language", ["en", "it"])
@pytest.mark.parametrize("provenance", [
    {
        "provider": "crossref", "record_scheme": "doi",
        "record_value": "10.1234/other", "metadata_field": "author",
    },
    {
        "provider": "openreview_search", "record_scheme": "openreview_id",
        "record_value": "forum123", "metadata_field": "content.authors",
    },
    {
        "provider": "neurips_search", "record_scheme": "url",
        "record_value": "https://proceedings.neurips.cc/paper_files/paper/2023/hash/0123456789abcdef0123456789abcdef-Abstract-Conference.html",
        "metadata_field": "paper-authors",
    },
    {
        "provider": "neurips_search", "record_scheme": "url",
        "record_value": "https://evil.example/paper_files/paper/2023/hash/0123456789abcdef0123456789abcdef-Abstract-Conference.html",
        "metadata_field": "citation_author",
    },
])
def test_source_summary_hides_terminal_notice_for_unqualified_provenance(language, provenance):
    text = load_translations(language)
    row = {"details": {"parsed": {"title": "Cited work"}, "resolved": {
        "status": "resolved",
        "bibliographic_integrity": {"fields": {"authors": {
            "status": "mismatch",
            "reason": "authors_terminal_omission_corroborated_edition",
            "cited": "Alice Adams; Bea Barr",
            "observed": "Alice Adams; Bea Barr; Cam Chen",
            "provenance": provenance,
        }}}},
    }}

    html = _source_summary_html(row, text, dark=False)

    assert text["summary_terminal_author_omission"] not in html
    assert f"href='{provenance['record_value']}'" not in html


@pytest.mark.parametrize("language", ["en", "it"])
def test_source_summary_omits_unproven_venue_observation(language):
    doi = "10.1234/example.venue-1"
    row = {
        "details": {
            "parsed": {"title": "A <careful> title", "doi": doi},
            "resolved": {
                "status": "resolved",
                "identifiers": {"doi": doi},
                "bibliographic_integrity": {
                    "fields": {
                        "venue": {
                            "status": "unverified",
                            "reason": "registered_doi_venue_name_differs",
                            "cited": "Journal <One>",
                            "observed": "Journal & Two",
                            "provenance": {
                                "provider": "crossref", "record_scheme": "doi",
                                "record_value": doi,
                                "metadata_field": "container-title[0]",
                            },
                        },
                    },
                },
            },
        },
    }
    text = load_translations(language)
    html = _source_summary_html(row, text, dark=False)

    # A venue projection without a current selected-record receipt is not
    # source authority, even when a saved integrity summary claims provenance.
    assert "Journal &lt;One&gt;" not in html
    assert "Journal &amp; Two" not in html
    assert text["summary_venue_integrity_unverified"] not in html
    assert f"href='https://doi.org/{doi}'" not in html
    assert "A &lt;careful&gt; title" in html


@pytest.mark.parametrize(("entry_type", "venue_fields", "expected"), [
    ("inproceedings", "booktitle={CVPR}", "CVPR"),
    ("article", 'journal="Workshop <A>"', "Workshop &lt;A&gt;"),
    ("article", "journal={Journal {with Braces}}", None),
    ("article", "journal={Workshop A′}", None),
    ("article", "journal={Journal A}, booktitle={Proceedings B}", None),
    ("article", "journal={arXiv preprint}", None),
    ("article", "journal={arXiv preprint arXiv:2602.12251}", None),
    ("article", "journal={CoRR abs/2602.12251v1}", None),
    ("article", "journal={Workshop A}, publisher={doi:10.48550/arXiv.2602.12345v1}", None),
])
def test_source_summary_shows_literal_bibtex_venue_from_reopened_run(
    tmp_path, entry_type, venue_fields, expected,
):
    from core.infra.db.repository import RunRepository
    from core.parse.parse_manuscript import parse
    from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata

    title = "A Geometric Method for Sparse Spectral Graph Embeddings"
    record_id = "2602.12251v1"
    doi = f"10.48550/arXiv.{record_id}"
    tex = tmp_path / "test.tex"
    tex.write_text(
        "\\begin{document}\nA useful method \\cite{work}.\n"
        "\\bibliography{refs}\n\\end{document}\n", encoding="utf-8",
    )
    (tmp_path / "refs.bib").write_text(
        f"@{entry_type}{{work, author={{Ada Rivera}}, title={{{title}}}, "
        f"{venue_fields}, year={{2026}}, doi={{{doi}}}}}", encoding="utf-8",
    )
    result, _ = parse(str(tex), window=1, citations_mode="numeric")
    reference, = result["references"]
    record_id = reference["doi"].casefold().removeprefix("10.48550/arxiv.")
    links = [{"url": f"https://arxiv.org/pdf/{record_id}.pdf", "content_type": "pdf"}]
    observed = {
        "status": "resolved", "via": "arxiv_search", "matched_title": title,
        "fulltext_links": links,
    }
    assessed = {
        **observed,
        "identity_state": "resolved_strong_discovered",
        "identity": {"scheme": "arxiv_id", "value": record_id, "is_strong": True},
        "evidence_profile": {"bibliographic_adjudication": {"identity_status": "identified"}},
    }
    run = tmp_path / "run"
    run.mkdir()
    with closing(RunRepository.create(
        str(run), run_id="bibtex-venue", input_path=str(tex), input_sha256="fixture",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )) as repository:
        repository.replace_parse_payload(claims=[], references=[reference], citations=[])
        repository.upsert_resolve_result(reference["id"], {
            **observed,
            "attempts": [observed],
            "bibliographic_integrity": reconcile_bibliographic_metadata(reference, assessed),
        })
    with closing(RunRepository.open_readonly(str(run))) as repository:
        parsed, = repository.parse_payload()["references"]
        resolved = repository.resolve_payload_map()[reference["id"]]

    assert not any(field in parsed for field in ("venue", "booktitle", "journal"))
    text = load_translations("it")
    label = "Sede citata non verificata"

    def render(match):
        return _source_summary_html(
            {"details": {"parsed": parsed, "resolved": match}}, text, dark=False,
        )

    html = render(resolved)
    assert (label in html) is (expected is not None)
    if expected:
        assert expected in html
        assert label not in render(dict(resolved, matched_title=f"{title}: Supplement"))
        assert label not in render(dict(resolved, matched_venue="Verified proceedings"))
        assert label not in render(dict(resolved, attempts=[]))


def test_source_summary_anchor_opens_only_canonical_doi_urls(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.gui.desktop import create_desktop_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    opened = []
    monkeypatch.setattr(
        QtGui.QDesktopServices, "openUrl",
        staticmethod(lambda url: opened.append(url.toString()) or True),
    )
    window = create_desktop_window(language="en", background_loading=False)
    view = QtWidgets.QTextBrowser()
    window._connect_source_summary_links(view, {})
    try:
        for value in (
            "https://doi.org/10.1234/example.venue-1",
            "https://doi.org.attacker.example/10.1234/example.venue-1",
            "https://doi.org/10.1234/example.venue-1?next=https://example.org",
            "http://kdd.org/kdd2022/toc",
            "https://kdd.org.attacker.example/kdd2022/toc",
            "https://example.org/not-official",
        ):
            view.anchorClicked.emit(QtCore.QUrl(value))
        assert opened == [
            "https://doi.org/10.1234/example.venue-1",
        ]
    finally:
        view.close()
        window.close()
        app.processEvents()


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_evidence_reflows_soft_lines_and_preserves_paragraphs_lists_and_hyphens(newline):
    recorded = newline.join([
        "Publications describe ini-", "tiatives and reporting", "standards.",
        "", "A separate paragraph.", "- First item", "continued.",
        "- Second item", "1. Numbered item", "continued.",
        "2. Another item with <script> & quotes.",
    ])
    assert _source_evidence_html(recorded) == (
        "Publications describe ini-tiatives and reporting standards.<br><br>"
        "A separate paragraph.<br>- First item continued.<br>- Second item<br>"
        "1. Numbered item continued.<br>2. Another item with &lt;script&gt; &amp; quotes."
    )


def test_evidence_display_does_not_change_records_offsets_or_other_fields():
    evidence = [{
        "quotation": "Quoted <words>\ncontinue here.",
        "source_text": "Original <words>\ncontinue here.",
        "raw_start": 7, "raw_end": 41,
    }]
    pair = _completed_pair(evidence=evidence)
    pair["jury1_record"]["explanation"] = "Recorded\nexplanation."
    row = _row([pair])
    original = deepcopy(row)
    html = _source_summary_html(row, load_translations("en"), dark=False)
    assert "Quoted &lt;words&gt; continue here." in html
    assert "Original &lt;words&gt; continue here." in html
    assert "Recorded<br>explanation." in html
    assert row == original
    row["_summary_expanded_verification_pairs"] = set()
    collapsed = _source_summary_html(row, load_translations("en"), dark=False)
    assert "Quoted &lt;words&gt;" not in collapsed


@pytest.mark.parametrize("language,label", [("en", "Claim"), ("it", "Affermazione")])
@pytest.mark.parametrize("count", [1, 2])
def test_claim_blocks_are_not_list_items_and_number_only_multiple_valid_claims(language, label, count):
    pairs = [None, *[_completed_pair(number) for number in range(1, count + 1)], "invalid"]
    html = _source_summary_html(_row(pairs), load_translations(language), dark=False)
    assert "<ul>" not in html and "<li>" not in html
    assert html.count("<div class='verdict-pair'>") == count
    for number in range(1, count + 1):
        expected = label if count == 1 else f"{label} {number}"
        assert f"<b>{expected}</b>" in html
        assert f"<br>Synthetic claim {number}." in html
        # Link indices still address the original persisted pair list.
        assert f"callimachus://source-verdict/{number}" in html
    assert "Recorded explanation." in html
    assert "Recorded review." in html
    assert "callimachus://source-details/technical" in html
    assert "<div class='technical-disclosure'>" not in html
    assert load_translations(language)["summary_technical_expand"] in html


@pytest.mark.parametrize(
    "received,identified,raw_entry,expected_rows",
    [
        ("Same title", "Same title", "Same title", 1),
        ("Received title", "Identified title", "Received title", 2),
    ],
)
def test_source_title_is_deduplicated_only_when_received_and_identified_match(
    received, identified, raw_entry, expected_rows,
):
    html = _source_summary_html({
        "title": received,
        "details": {"parsed": {"title": identified, "raw_entry": raw_entry}},
    }, load_translations("en"), dark=False)
    assert html.count(received) + (0 if received == identified else html.count(identified)) == expected_rows
    if received != identified:
        assert "Reference as read:" in html
        assert "<h1>Identified title</h1>" in html
    else:
        assert "<h1>Same title</h1>" in html
        assert "Reference as read:" not in html


@pytest.mark.parametrize(
    "matched,expected_label",
    [("Identified title", False), ("Different matched work", True)],
)
def test_matched_title_is_deduplicated_or_surfaced_in_identity_summary(
    matched, expected_label,
):
    html = _source_summary_html({
        "title": "Identified title",
        "details": {
            "parsed": {"title": "Identified title"},
            "resolved": {"status": "resolved", "matched_title": matched},
        },
    }, load_translations("en"), dark=False)
    assert html.count("Identified title") == 1
    if expected_label:
        assert "Matched title:" in html
        assert "Different matched work" in html
    else:
        assert "Matched title:" not in html


def test_metadata_rows_and_assessment_disclosure_preserve_recorded_details(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    pair = _pair(evidence=[{
        "quotation": "Recorded evidence passage.",
        "source_text": "Recorded source passage.",
    }])
    pair.update({
        "status": "accepted", "terminal_outcome": "supports",
        "terminal_cause": "jury2_accepted", "winner_call_id": "winner-1",
        "jury1_outcome": "supports",
    })
    pair["jury2_record"] = {"result": "accepted", "reason": "Accepted recorded evidence."}
    row = {
        "title": "Received title", "ref_id": "r1",
        "phase": "verify", "status": "completato",
        "details": {
            "parsed": {
                "title": "Identified title", "raw_entry": "Received title",
                "authors": ["P. Jüni", "D. G. Altman"],
                "journal": "BMJ", "year": 2001, "volume": "323",
                "pages": "42–46", "doi": "10.1136/bmj.323.7303.42",
            },
            "resolved": {
                "status": "resolved", "matched_title": "Matched work",
                "via": "DOI", "reason": "Recorded lookup note.",
            },
            "fetch": {
                "tier": "fulltext", "best_source": {"url": "https://example.test/paper"},
            },
            "verification_pairs": [pair],
        },
    }
    window = create_desktop_window(language="en", background_loading=False)
    view = QtWidgets.QTextBrowser()
    window._connect_source_summary_links(view, row)
    window._render_source_summary(view, row)
    try:
        collapsed = view.toHtml()
        assert "<h1>Identified title</h1>" in _source_summary_html(
            row, load_translations("en"), dark=False,
        )
        assert "Received title" in collapsed and "Identified title" in collapsed
        assert "P. Jüni; D. G. Altman" in collapsed
        assert "BMJ" in collapsed and "2001" in collapsed and "42–46" in collapsed
        assert "Recorded lookup note." not in collapsed
        # The completed panel now states the origin of the retrieved text, but the
        # technical "Best recorded source" row stays hidden until disclosed.
        assert "Retrieved text" in collapsed and "example.test/paper" in collapsed
        assert "Best recorded source:" not in collapsed
        assert "No bibliographic lookup" not in collapsed
        assert "Recorded explanation." not in view.toPlainText()

        window._toggle_source_summary_verdict(
            view, row, QtCore.QUrl("callimachus://source-details/technical"),
        )
        assert row["_summary_technical_details_expanded"] is True
        expanded = view.toPlainText()
        assert "Recorded lookup note." in expanded
        assert "example.test/paper" in expanded
        assert "Best recorded source:" in expanded
        assert row.get("_summary_expanded_verification_pairs") is None

        window._toggle_source_summary_verdict(
            view, row, QtCore.QUrl("callimachus://source-verdict/0"),
        )
        assert row["_summary_technical_details_expanded"] is True
        assert row["_summary_expanded_verification_pairs"]
        assert "Recorded explanation." in view.toPlainText()
        assert "Recorded evidence passage." in view.toPlainText()

        window._toggle_source_summary_verdict(
            view, row, QtCore.QUrl("callimachus://source-details/technical"),
        )
        assert row["_summary_technical_details_expanded"] is False
        assert row["_summary_expanded_verification_pairs"]
        assert "Recorded explanation." in view.toPlainText()
        app.processEvents()
    finally:
        view.close()
        window.close()


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_qt_outcome_row_toggle_and_body_line_spacing_render(monkeypatch, tmp_path, dark):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    import os
    from pathlib import Path
    from PySide6 import QtGui, QtWidgets
    from core.gui.presentation.desktop_layout import stylesheet as atlante_stylesheet
    from core.gui.desktop import _stylesheet, create_desktop_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    original_app_font = app.font()
    font_id = -1
    font_candidates = (
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/System/Library/Fonts/Helvetica.ttc"),
    )
    for font_path in font_candidates:
        if font_path.is_file():
            font_id = QtGui.QFontDatabase.addApplicationFont(str(font_path))
            if font_id >= 0:
                families = QtGui.QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    app.setFont(QtGui.QFont(families[0], 16))
                    break
    pair = _pair()
    pair.update({
        "status": "accepted", "terminal_outcome": "supports",
        "terminal_cause": "jury2_accepted", "winner_call_id": "winner-1",
        "jury1_outcome": "supports",
    })
    pair["jury2_record"] = {"result": "accepted"}
    row = _row([pair])
    window = create_desktop_window(language="en", background_loading=False)
    window._dark = dark
    window._font_size = 16
    from core.gui.sources.summary_view import SourceSummaryBrowser
    view = SourceSummaryBrowser()
    view.setObjectName("sourceDetailText")
    view.setStyleSheet(
        _stylesheet(dark=dark, font_size=16)
        + atlante_stylesheet(dark=dark, font_size=16)
    )
    view.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    view.resize(640, 520)
    try:
        window._render_source_summary(view, row)
        view.show()
        app.processEvents()

        def child_tables(frame):
            for child in frame.childFrames():
                if isinstance(child, QtGui.QTextTable):
                    yield child
                yield from child_tables(child)

        # The flat layout has no card or verdict frames to decorate.
        assert len(view.summary_decorations()) == 0

        verdict_cursor = view.document().find("Supports")
        assert not verdict_cursor.isNull()
        assert verdict_cursor.charFormat().foreground().color().name() == outcome_color(
            "supports", dark=dark,
        )
        toggle_cursor = view.document().find(load_translations("en")["done_reasoning_toggle"])
        assert toggle_cursor.charFormat().isAnchor()
        assert toggle_cursor.charFormat().anchorHref() == "callimachus://source-verdict/0"
        claim_cursor = view.document().find("Synthetic claim 1.")
        claim_format = claim_cursor.block().blockFormat()
        assert claim_format.lineHeightType() == (
            QtGui.QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
        )
        assert claim_format.lineHeight() == pytest.approx(160.0)

        output_root = os.environ.get("REORDER_TEST_OUT")
        theme = "dark" if dark else "light"
        screenshot_name = f"source-reading-{theme}-{view.width()}.png"
        screenshot_path = (
            Path(output_root) / screenshot_name if output_root
            else tmp_path / screenshot_name
        )
        screenshot_path.parent.mkdir(parents=True, exist_ok=True)
        assert view.grab().save(str(screenshot_path))
    finally:
        view.close()
        window.close()
        app.processEvents()
        app.setFont(original_app_font)
        if font_id >= 0:
            QtGui.QFontDatabase.removeApplicationFont(font_id)


@pytest.mark.parametrize("width", [360, 900])
def test_two_long_evidence_blocks_keep_usable_width_and_claim_alignment(monkeypatch, width):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6 import QtGui, QtWidgets

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    row = _row([_completed_pair(evidence=[
        {"quotation": "Publications describe reporting standards and their application. " * 12},
        {"quotation": "Reporting of trials and their results should remain readable. " * 14},
    ])])
    view = QtWidgets.QTextBrowser()
    view.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    view.resize(width, 600)
    view.setHtml(_source_summary_html(row, load_translations("en"), dark=False))
    view.show()
    app.processEvents()
    try:
        blocks = {}
        block = view.document().begin()
        while block.isValid():
            for prefix in ("\u00abPublications", "\u00abReporting of trials", "Claim", "Synthetic source"):
                if block.text().startswith(prefix):
                    blocks[prefix] = block
            block = block.next()
        document_layout = view.document().documentLayout()
        first = document_layout.blockBoundingRect(blocks["\u00abPublications"])
        second = document_layout.blockBoundingRect(blocks["\u00abReporting of trials"])
        assert abs(first.left() - second.left()) <= 1
        assert abs(first.width() - second.width()) <= 1
        for prefix in ("\u00abPublications", "\u00abReporting of trials"):
            layout = blocks[prefix].layout()
            assert layout.lineCount() > 1
            for index in range(layout.lineCount() - 1):
                line = layout.lineAt(index)
                assert line.width() >= view.viewport().width() * .45
                assert line.textLength() >= 6
        claim = document_layout.blockBoundingRect(blocks["Claim"])
        title = document_layout.blockBoundingRect(blocks["Synthetic source"])
        assert claim.left() > title.left()  # claim text sits beside its icon, no card inset
        assert blocks["Claim"].textList() is None
    finally:
        view.close()


@pytest.mark.parametrize("dark", [False, True])
def test_native_summary_is_flat_and_keeps_qt_text_interaction(monkeypatch, tmp_path, dark):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.desktop import create_desktop_window, _stylesheet
    from core.gui.presentation.desktop_layout import stylesheet
    from core.gui.sources.summary_view import SourceSummaryBrowser
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    pair = _completed_pair(evidence=[{"quotation": "A recorded evidence passage."}])
    row = _row([pair])
    window = create_desktop_window(language="en", background_loading=False)
    window._dark = dark
    view = SourceSummaryBrowser()
    view.setObjectName("sourceDetailText")
    view.setStyleSheet(_stylesheet(dark=dark, font_size=16) + stylesheet(dark=dark, font_size=16))
    view.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    view.resize(640, 900)
    window._connect_source_summary_links(view, row)
    window._render_source_summary(view, row)
    view.show()
    QTest.qWait(30)
    try:
        # Flat layout: no card or verdict frames are decorated any more.
        assert view.summary_decorations() == []
        assert "Recorded explanation." in view.toPlainText()
        assert "A recorded evidence passage." in view.toPlainText()
        cursor = view.document().find("Synthetic claim 1.")
        view.setTextCursor(cursor)
        assert view.textCursor().selectedText() == "Synthetic claim 1."
        # Clicking the reasoning toggle link collapses the expanded pair.
        toggle = view.document().find(load_translations("en")["done_reasoning_toggle"])
        assert not toggle.isNull()
        toggle.setPosition(toggle.selectionStart() + 3)
        QTest.mouseClick(view.viewport(), QtCore.Qt.MouseButton.LeftButton,
                         pos=view.cursorRect(toggle).center())
        assert not row["_summary_expanded_verification_pairs"]
        assert "Recorded explanation." not in view.toPlainText()
        view.setFocus()
        cursor = QtGui.QTextCursor(view.document())
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.Start)
        view.setTextCursor(cursor)
        assert view.focusNextPrevChild(True)
        QTest.keyClick(view, QtCore.Qt.Key.Key_Return)
        assert row["_summary_expanded_verification_pairs"]
        assert "Recorded explanation." in view.toPlainText()
        assert view.grab().save(str(tmp_path / "expanded-wide.png"))
        view.resize(340, 700)
        QTest.qWait(30)
        assert view.horizontalScrollBar().maximum() == 0
        assert view.property("summaryDark") == dark
        import os
        from pathlib import Path
        output = Path(os.environ.get("REORDER_TEST_OUT") or tmp_path)
        output.mkdir(parents=True, exist_ok=True)
        assert view.grab().save(str(output / f"native-summary-{'dark' if dark else 'light'}.png"))
    finally:
        view.close()
        window.close()
        app.processEvents()


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("width", [360, 900])
def test_native_summary_reflows_metadata_and_keeps_reasoning_evidence_and_jury2_ordered(monkeypatch, tmp_path, dark, width):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtTest import QTest
    from core.gui.desktop import create_desktop_window, _stylesheet
    from core.gui.presentation.desktop_layout import stylesheet
    from core.gui.sources.summary_view import SourceSummaryBrowser
    import os
    from pathlib import Path
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    pair = _pair(evidence=[{"quotation": "The original evidence remains available as recorded."}])
    pair.update(status="accepted", terminal_cause="jury2_accepted", winner_call_id="winner",
                jury1_outcome="supports")
    pair["jury2_record"] = {"result": "accepted", "reason": "Recorded review accepts this evidence."}
    row = _row([pair])
    row["details"]["parsed"] = {"authors": ["Author One", "Author Two"],
                                "journal": "An exceptionally long publication name for responsive wrapping."}
    text = load_translations("en")
    window = create_desktop_window(language="en", background_loading=False)
    window._dark = dark
    view = SourceSummaryBrowser()
    view.setObjectName("sourceDetailText")
    view.setStyleSheet(_stylesheet(dark=dark, font_size=16) + stylesheet(dark=dark, font_size=16))
    view.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    view.resize(width, 1200)
    window._connect_source_summary_links(view, row)
    window._render_source_summary(view, row)
    view.show()
    QTest.qWait(30)
    try:
        assert view.horizontalScrollBar().maximum() == 0
        doc = view.document()
        layout = doc.documentLayout()
        label = doc.find(text["summary_authors"])
        value = doc.find("Author One; Author Two")
        assert not label.isNull() and not value.isNull()
        label_rect = layout.blockBoundingRect(label.block())
        value_rect = layout.blockBoundingRect(value.block())
        if width < 480:
            assert label_rect.left() == pytest.approx(value_rect.left())
            assert label_rect.bottom() <= value_rect.top()
        else:
            assert label_rect.top() == pytest.approx(value_rect.top())
            assert label_rect.right() < value_rect.left()
        assert view.summary_decorations() == []
        plain = view.toPlainText()
        reasoning_at = plain.index("Recorded explanation.")
        evidence_at = plain.index("The original evidence remains available as recorded.")
        jury2_at = plain.index("Recorded review accepts this evidence.")
        assert reasoning_at < evidence_at < jury2_at
        outcome = doc.find(text["source_outcome_supports"])
        assert not outcome.isNull()
        assert outcome.charFormat().foreground().color().name() == outcome_color(
            "supports", dark=dark,
        )
        toggle = doc.find(text["done_reasoning_toggle"])
        toggle.setPosition(toggle.selectionEnd() - 2)
        assert view.anchorAt(view.cursorRect(toggle).center()) == "callimachus://source-verdict/0"
        output = Path(os.environ.get("REORDER_TEST_OUT") or tmp_path)
        output.mkdir(parents=True, exist_ok=True)
        assert view.grab().save(str(output / f"native-summary-expanded-{'dark' if dark else 'light'}-{width}.png"))
        view.resize(900 if width < 480 else 360, 1200)
        QTest.qWait(40)
        assert view.horizontalScrollBar().maximum() == 0
        assert "Recorded explanation." in view.toPlainText()
        assert "The original evidence remains available as recorded." in view.toPlainText()
    finally:
        view.close()
        window.close()
        app.processEvents()


@pytest.mark.parametrize("delete_parent", [False, True])
def test_native_summary_queued_reflow_stops_with_its_view(monkeypatch, delete_parent):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    import sys
    from PySide6 import QtCore, QtWidgets
    from shiboken6 import delete, isValid
    from core.gui.sources.summary_view import SourceSummaryBrowser
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    view = SourceSummaryBrowser(parent)
    calls = []
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *error: errors.append(error))
    view.configure_summary_reflow(lambda: calls.append(True), 480)
    parent.show(); view.show(); app.processEvents()
    calls.clear()
    view.resize(300, 400)
    assert view._summary_timer.isActive()
    delete(parent if delete_parent else view)
    app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    app.processEvents()
    assert not calls and not errors
    if isValid(parent):
        delete(parent)


@pytest.mark.parametrize("dark", [False, True])
def test_identity_card_field_labels_carry_their_read_field_icons(dark):
    from core.gui.sources.summary_icons import _inline_icon_html

    text = load_translations("it")
    row = {"ref_id": "r3", "title": "Callimaco e la poesia ellenistica", "details": {
        "parsed": {
            "title": "Callimaco e la poesia ellenistica",
            "authors": ["Rossi, Maria"], "year": "2019",
        },
    }}
    html = _source_summary_html(row, text, dark=dark)
    muted = "#9faec4" if dark else "#66769c"
    assert text["summary_identity"] in html
    for icon, label in (("user", text["summary_authors"]), ("calendar", text["summary_year"])):
        icon_html = _inline_icon_html(icon, muted, 13)
        assert icon_html
        assert f"width='110'>{icon_html}{label}</td>" in html
