# tests/test_guided_fetch_panel_i18n.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Guided Fetch detail tabs and notes follow the GUI locale."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.gui.guided_fetch_viewmodel import GuidedFetchViewModel

_ROOT = Path(__file__).resolve().parents[1]
_ASSETS = _ROOT / "core" / "gui" / "assets"
_STATUSES = (
    "resolved", "not_found", "identifier_mismatch", "unresolved", "unverified", "other", None,
)
_CONFIRMATIONS = (
    {"identity_confirmation": {"status": "confirmed", "basis": "controlled_source_provision"}},
    {"identity_confirmation": {"status": "confirmed"}},
    {"identity_confirmation": {"status": "unverified"}},
    {"supplied_by": "user"},
)


def _locale(language: str) -> dict[str, str]:
    return json.loads((_ASSETS / "locales" / f"{language}.json").read_text(encoding="utf-8"))


class _NoFallback(dict):
    """Labels that refuse to fall back to the English text."""

    def get(self, key, default=None):
        assert key in self, f"no label for {key!r} ({default!r})"
        return self[key]


def _model(tmp_path) -> GuidedFetchViewModel:
    preview = tmp_path / "preview.txt"
    preview.write_text("testo", encoding="utf-8")
    references = [
        {
            "ref_id": f"lookup-{status}-{via}", "parsed": {},
            "resolve": {
                "status": status, "via": via, "reason": "recorded reason",
                "matched_title": "Recorded title", "url": "https://example.org/a",
                "resolved_identifier": {"type": "doi", "value": "10.1/a"},
            },
            "fetch": {"tier": None},
        }
        for status in _STATUSES for via in (None, "crossref")
    ]
    references += [
        {
            "ref_id": f"source-{tier}-{index}", "parsed": {}, "resolve": {},
            "fetch": {
                "tier": tier, "preview_path": str(preview),
                "best_source": {"url": "https://example.org/b", **confirmation},
            },
        }
        for tier in ("fulltext", "abstract") for index, confirmation in enumerate(_CONFIRMATIONS)
    ]
    references += [
        {"ref_id": "pending", "parsed": {}, "resolve": {},
         "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]}},
        {"ref_id": "ocr", "parsed": {}, "resolve": {},
         "fetch": {"tier": None, "preview_path": str(preview),
                   "preview_kind": "guided_ocr_staged"}},
        {"ref_id": "refuted", "parsed": {},
         "resolve": {"status": "identifier_mismatch", "evidence_profile": {
             "bibliographic_adjudication": {"refutations": [
                 {"kind": "coordinate_occupied_by_other_work", "field": "doi",
                  "source": "pubmed_coordinate_occupancy", "basis": "b",
                  "cited_value": "c", "observed_value": "o"}]}}},
         "fetch": {}, "bibliographic_concern": {"level": "reference_refuted"}},
        {"ref_id": "suspected", "parsed": {}, "resolve": {"status": "not_found"},
         "fetch": {}, "bibliographic_concern": {
             "level": "high_fabrication_suspicion", "resolver": "pubmed_coordinate_occupancy",
             "conclusion": "c", "basis": "b", "scope": "s", "journal": "j"}},
    ]
    return GuidedFetchViewModel({"references": references})


def test_italian_panels_never_fall_back_to_english(tmp_path):
    model = _model(tmp_path)
    italian = _NoFallback(_locale("it"))
    for ref_id in model._entries:
        english_panels = model.detail_panels(ref_id)
        panels = model.detail_panels(ref_id, labels=italian)
        for name in ("Resolved", "Acquired", "Preview"):
            panel, english = panels[name], english_panels[name]
            assert panel["headline"] != english["headline"]
            assert panel["message"] != english["message"], (ref_id, name)
            assert panel["raw"] == english["raw"]
            for group in ("rows", "evidence_rows"):
                assert len(panel[group]) == len(english[group])
                for (label, _value), (english_label, _english) in zip(
                    panel[group], english[group]
                ):
                    assert label != english_label


def test_italian_panels_use_the_words_of_the_app(tmp_path):
    model = _model(tmp_path)
    italian = _locale("it")

    resolved = model.detail_panels("lookup-unverified-crossref", labels=italian)["Resolved"]
    assert resolved["headline"] == "Ricerca bibliografica"
    rows = dict(resolved["rows"])
    assert rows["Esito della ricerca"] == "Non verificata"
    # Recorded facts are shown as recorded.
    assert rows["Percorso della ricerca"] == "crossref"
    assert rows["Titolo corrispondente"] == "Recorded title"
    assert rows["Spiegazione registrata"] == "recorded reason"

    for tier, words in (("fulltext", "Testo completo"), ("abstract", "Solo abstract")):
        acquired = model.detail_panels(f"source-{tier}-3", labels=italian)["Acquired"]
        rows = dict(acquired["rows"])
        assert acquired["headline"] == "Acquisizione della fonte"
        assert rows["Testo disponibile"] == words
        assert rows["Conferma dell’identità"].startswith("Fornita manualmente")


def test_english_panels_are_the_same_with_and_without_labels(tmp_path):
    model = _model(tmp_path)
    english = _NoFallback(_locale("en"))
    for ref_id in model._entries:
        assert model.detail_panels(ref_id, labels=english) == model.detail_panels(ref_id)

    resolved = model.detail_panels("lookup-resolved-crossref")["Resolved"]
    assert resolved["headline"] == "Bibliographic lookup"
    assert resolved["message"] == (
        "Callimachus matched the citation to a bibliographic record using crossref."
    )
    assert resolved["rows"] == [
        ("Lookup result", "Matched"), ("Lookup route", "crossref"),
        ("Resolved identifier", "DOI: 10.1/a"), ("Matched title", "Recorded title"),
        ("Resolved link", "https://example.org/a"), ("Full-text links recorded", "0"),
        ("Search attempts recorded", "0"), ("Recorded explanation", "recorded reason"),
    ]
    acquired = model.detail_panels("source-abstract-0")["Acquired"]
    assert acquired["headline"] == "Source acquisition"
    assert acquired["message"] == "Callimachus acquired abstract for this reference."
    assert acquired["rows"] == [
        ("Available text", "Abstract"), ("Sources recorded", "0"),
        ("Fetch attempts recorded", "0"), ("Pending actions", "0"),
        ("Best source", "https://example.org/b"),
        ("Identity confirmation",
         "Confirmed by an operator when this exact source was provided."),
    ]
    preview = model.detail_panels("source-abstract-0")["Preview"]
    assert preview["headline"] == "Source preview"
    assert [label for label, _value in preview["rows"]] == ["Preview file"]


def _guide_text(language: str) -> str:
    return (_ASSETS / "guide" / f"{language}.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("language", ["en", "it"])
def test_notes_name_the_continue_button_as_it_is(language):
    from core.gui.guided.labels import _OCR_DEFAULT

    locale = _locale(language)
    button = locale["guided_fetch_continue"]
    short = button.split(" / ")[0]
    sources = [locale]
    if language == "en":
        assert _OCR_DEFAULT["guided_fetch_continue"] == button
        sources.append(_OCR_DEFAULT)
    for labels in sources:
        for key in ("review_labels", "abstract", "no_text"):
            assert button in labels[f"guided_fetch_action_guidance_{key}"]
        for key in (
            "guided_fetch_staged_tier_detail", "guided_fetch_pending_source_admission",
            "guided_fetch_staged_source_message", "guided_fetch_staged_source_status",
            "guided_fetch_queued_readable_detail",
        ):
            assert short in labels[key], key
    assert short in locale["guided_fetch_waiting"]
    assert _guide_text(language).count(button) == 2
    pages = "".join(
        page.read_text(encoding="utf-8")
        for page in sorted((_ROOT / "docs" / "user" / language).glob("*.md"))
    )
    assert f"**{button}**" in pages
    assert "Proceed / skip remaining" not in pages


def test_view_model_notes_without_labels_name_the_continue_button(tmp_path):
    button = _locale("en")["guided_fetch_continue"]
    model = _model(tmp_path)
    assert button in model.action_guidance("pending")
    entry = model.entry("pending")
    entry["fetch"]["pending_tasks"][0]["last_error"] = {
        "stage": "fetch_answer_ingest", "message": "unreadable",
    }
    assert button in model.rejected_source_guidance("pending")
    entry["bibliographic_concern"] = {"level": "elevated_bibliographic_suspicion"}
    assert button in model.action_guidance("pending")


def test_italian_window_shows_the_panels_and_preview_in_italian(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    service_type = browser_capture.BrowserCaptureService
    monkeypatch.setattr(
        browser_capture, "BrowserCaptureService",
        lambda: service_type(state_root=tmp_path / "browser-capture-state"),
    )
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    references = [{
        "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Titolo {citato}"},
        "resolve": {"status": "not_found"}, "fetch": {"tier": None},
    }]
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": references}, ocr_text=_locale("it"),
    )
    try:
        window.table.selectRow(0)
        views = window._detail_views
        assert views["Resolved"]["headline"].text() == "Ricerca bibliografica"
        assert views["Resolved"]["message"].text().startswith("Callimachus ha completato")
        assert ("Esito della ricerca", "Nessuna opera compatibile trovata") in (
            views["Resolved"]["fields"].field_rows()
        )
        assert views["Acquired"]["headline"].text() == "Acquisizione della fonte"
        assert ("Testo disponibile", "Nessun testo utilizzabile") in (
            views["Acquired"]["fields"].field_rows()
        )
        button = views["Preview"]["preview_heading"]
        assert button.toolTip() == "Apri il testo estratto completo di Titolo {citato}"
        assert button.accessibleName() == (
            "Apri il testo estratto (Anteprima) di Titolo {citato}"
        )
        window.tabs.setCurrentWidget(window._preview_tab_widget)
        assert views["Preview"]["preview"].toPlainText() == "Nessuna anteprima disponibile."
    finally:
        window.close()


_REJECTIONS = (
    ("challenge_or_login_page", "pagina di accesso"),
    ("identity_mismatch", "in conflitto con l’identità"),
    ("insufficient_identity", "testo completo dell’opera citata"),
    ("unreadable", "testo completo leggibile"),
    ("something else", "è stata respinta"),
)


def _guidance_model() -> GuidedFetchViewModel:
    pending = {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]}
    review = [{"code": "author_list_discrepancy", "providers": ["crossref"]}]
    references = [
        {"ref_id": "retracted", "parsed": {}, "fetch": pending,
         "resolve": {"status": "resolved", "retracted": True}},
        {"ref_id": "elevated", "parsed": {}, "resolve": {}, "fetch": pending,
         "bibliographic_concern": {"level": "elevated_bibliographic_suspicion"}},
        {"ref_id": "elevated-review", "parsed": {}, "resolve": {}, "fetch": pending,
         "bibliographic_concern": {"level": "elevated_bibliographic_suspicion"},
         "bibliographic_review_labels": review},
        {"ref_id": "refuted", "parsed": {}, "resolve": {}, "fetch": pending,
         "bibliographic_concern": {"level": "reference_refuted"},
         "bibliographic_review_labels": review},
        {"ref_id": "none", "parsed": {}, "resolve": {}, "fetch": {"tier": None}},
    ]
    references += [
        {"ref_id": code, "parsed": {}, "resolve": {}, "fetch": {"tier": None, "pending_tasks": [
            {"task_kind": "fetch",
             "last_error": {"stage": "fetch_answer_ingest", "message": f"Error: {code.upper()}"}},
        ]}}
        for code, _words in _REJECTIONS
    ]
    return GuidedFetchViewModel({"references": references})


def test_italian_guidance_keeps_every_safety_statement():
    model = _guidance_model()
    italian = _NoFallback(_locale("it"))

    retracted = model.action_guidance("retracted", labels=italian)
    assert "registrata come ritirata" in retracted
    assert "non sostituirla con un’altra fonte" in retracted
    assert "resterà un rilievo sostanziale nel report finale" in retracted

    elevated = model.action_guidance("elevated", labels=italian)
    for words in (
        "non diagnostica", "non è un accertamento di invenzione", "esatta opera citata",
        "non sostituirla", "non ricostruire il testo mancante", "non inventare una fonte",
        italian["guided_fetch_continue"],
    ):
        assert words in elevated
    reviewed = model.action_guidance("elevated-review", labels=italian)
    assert reviewed.startswith(elevated + " Etichette di revisione: ")
    assert reviewed.endswith("non sono una prova di invenzione.")

    refuted = model.action_guidance("refuted", labels=italian)
    assert italian["guided_fetch_concern_strong_conflict"] in refuted
    assert "Review labels" not in refuted and "bibliographic checks" not in refuted

    nothing = model.action_guidance("none", labels=italian)
    assert "non allegare un’opera diversa" in nothing
    assert "non ricostruire il testo mancante" in nothing

    for code, words in _REJECTIONS:
        rejected = model.rejected_source_guidance(code, labels=italian)
        assert words in rejected, code
        assert italian["guided_fetch_continue"] in rejected
        assert "resta nella cronologia di audit" in rejected


def test_english_guidance_is_the_same_with_and_without_labels():
    model = _guidance_model()
    english = _NoFallback(_locale("en"))
    for ref_id in ("retracted", "elevated", "elevated-review", "none"):
        assert model.action_guidance(ref_id, labels=english) == model.action_guidance(ref_id)
    for code, _words in _REJECTIONS:
        assert model.rejected_source_guidance(code, labels=english) == (
            model.rejected_source_guidance(code)
        )
    assert model.action_guidance("retracted") == (
        "This cited work is recorded as retracted. Capture only the exact cited work if needed "
        "for the audit; do not substitute another source. The retraction will remain a material "
        "finding in the final report."
    )
    assert model.action_guidance("elevated-review") == (
        "Elevated bibliographic suspicion is non-diagnostic and not a fabrication finding. "
        "Supply only a captured file for the exact cited work; do not substitute a similar "
        "paper, reconstruct missing text, or invent a source. If you cannot verify it, leave it "
        "pending and use Continue / skip remaining. Review labels: Cited author absent from "
        "returned metadata. They are informational only and not proof of fabrication."
    )
    assert model.rejected_source_guidance("identity_mismatch") == (
        "The previous file conflicted with the cited work's identity. Open the source in your "
        "browser and confirm another capture in the extension, or leave this source unresolved "
        "and select Continue / skip remaining. The rejected answer remains in the audit history."
    )


def _footer(labels, **state):
    """The footer controller on a window that only records what it is told."""
    from types import SimpleNamespace

    from core.gui.guided.footer_proceed import build_footer_proceed_controller

    shown = []
    window = SimpleNamespace(
        _proceed_preparing=False, _proceed_thread=None, _proceed_worker=None, _ocr_thread=None,
        _proceed_outcome=None, _prepare_proceed=None, _browser_capture_ids_by_ref={},
        _pending_proceed_after_library_refresh=False, _source_mutation_active_request=None,
        _source_stage_busy=lambda: False, _background_library_refresh_only=lambda: False,
        _preflight_busy=lambda: False, _identity_operation_busy=lambda: False,
        _pending_identity_reviews=lambda: [], _ocr_jobs=lambda: [],
        _selected=lambda **_: None, _update_ocr_button=lambda: None,
        _update_proceed_button=lambda: None, _join_worker_thread=lambda _thread: None,
        _application_modal_critical=lambda title, text: shown.append((title, text)),
        _application_modal_warning=lambda title, text: shown.append((title, text)),
        statusBar=lambda: SimpleNamespace(
            clearMessage=lambda: None,
            showMessage=lambda text, _timeout: shown.append(("status", text)),
        ),
    )
    for name, value in state.items():
        setattr(window, name, value)
    return build_footer_proceed_controller(None, None, None)(window, labels), window, shown


def test_footer_messages_follow_the_labels():
    def refused():
        raise ValueError("recorded error")

    cases = (
        (lambda footer: footer.invoke_proceed(skip_remaining_confirmed=True), {},
         "failed_title", "skip_not_saved"),
        (lambda footer: footer.proceed_thread_finished(), {}, "failed_title", "no_result"),
        (lambda footer: footer.finish_proceed(),
         {"_proceed": lambda: {"proceeded": False}}, "failed_title", "not_admitted"),
        (lambda footer: footer.finish_proceed(), {"_proceed": refused}, "failed_title", None),
        (lambda footer: footer.proceed_clicked(),
         {"_source_stage_busy": lambda: True, "_background_library_refresh_only": lambda: True},
         None, "after_refresh"),
        (lambda footer: footer.proceed_clicked(),
         {"_pending_identity_reviews": lambda: [("r3", 3, {}), ("r9", None, {})]},
         "identity_title", "identity_text"),
    )
    locales = {language: _locale(language) for language in ("en", "it")}
    for act, state, title, text in cases:
        for language, locale in locales.items():
            footer, _window, shown = _footer(_NoFallback(locale), **state)
            act(footer)
            expected = (
                locale[f"guided_fetch_proceed_{title}"] if title else "status",
                locale[f"guided_fetch_proceed_{text}"].format(numbers="[3], [r9]")
                if text else "recorded error",
            )
            assert shown == [expected], (language, text)
        footer, _window, shown = _footer({}, **state)
        act(footer)
        assert shown[0][0] == (
            locales["en"][f"guided_fetch_proceed_{title}"] if title else "status"
        )
        if text:
            assert shown[0][1] == (
                locales["en"][f"guided_fetch_proceed_{text}"].format(numbers="[3], [r9]")
            )
        assert locales["it"][f"guided_fetch_proceed_{text or title}"] != (
            locales["en"][f"guided_fetch_proceed_{text or title}"]
        )


@pytest.mark.parametrize("language", ["en", "it"])
def test_confirmation_dialog_has_the_name_of_the_button_and_a_title_of_its_own(language):
    from core.gui.guided.labels import _OCR_DEFAULT

    sources = [_locale(language)] + ([_OCR_DEFAULT] if language == "en" else [])
    for labels in sources:
        title = labels["guided_fetch_proceed_dialog_title"]
        assert title == labels["guided_fetch_continue"].split(" / ")[0]
        # The dialog picks its short question by this title: no other question may share it.
        assert title not in {
            labels["guided_fetch_withdraw_answer"],
            labels["guided_fetch_identity_warnings_title"],
            labels["guided_fetch_replace_source_title"],
        }


def test_sources_page_identity_confirmation_follows_the_locale():
    from core.gui.sources.summary_sections import _fetch_rows

    for confirmation, key in zip(_CONFIRMATIONS, (
        "confirmed_when_provided", "confirmed", "kept_unverified", "provided_unconfirmed",
    )):
        fetched = {"tier": "fulltext", "best_source": {"source_text_id": "s", **confirmation}}
        for language in ("en", "it"):
            text = _locale(language)
            rows = dict(_fetch_rows(fetched, text))
            assert rows[text["summary_identity_confirmation"]] == (
                text[f"guided_fetch_identity_{key}"]
            )


@pytest.mark.parametrize("language", ["default", "en", "it"])
def test_instructions_dialog_follows_the_labels(language, monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    service_type = browser_capture.BrowserCaptureService
    monkeypatch.setattr(
        browser_capture, "BrowserCaptureService",
        lambda: service_type(state_root=tmp_path / "browser-capture-state"),
    )
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    shown = []
    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda dialog: shown.append((
        dialog.windowTitle(), dialog.findChild(QtWidgets.QPlainTextEdit).toPlainText(),
        dialog.findChild(QtWidgets.QPushButton).text(),
    )))
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": []},
        ocr_text=None if language == "default" else _locale(language),
    )
    try:
        window.selection_guidance.setText("Task {one}")
        window._show_instructions()
        install = window._detail_panel_controller._labels[
            "guided_fetch_extension_install_instructions"
        ]
    finally:
        window.close()
    title, text, close = shown[0]
    if language == "it":
        assert (title, close) == ("Istruzioni Fetch assistito", "Chiudi")
        assert text.startswith("Task {one}\n\nFornisci solo l’esatta opera citata. ")
        assert f" {install} Le decisioni d’identità in sospeso vanno completate" in text
        assert "prima di premere Continua / salta i rimanenti" in text
        assert text.endswith("Callimachus non inserisce mai il testo mancante di una fonte.")
        return
    assert (title, close) == ("Guided fetch instructions", "Close")
    assert text == (
        "Task {one}\n\n"
        "Provide only the exact cited work. Full text is an authentic document containing the "
        "work; Abstract is an authentic abstract or bibliographic record when full text is "
        "unavailable. Use Open in browser, then confirm the exact source in the Callimachus "
        "browser extension. Guided fetch asks you to review the captured file before it is "
        f"staged. {install} Pending identity decisions must be completed in the extension before "
        "Continue / skip remaining. That button can record unresolved retrievals as waived; "
        "Callimachus never fills in missing source text."
    )


_PROCEED_TEXTS = {
    "en": (
        "Continue with the available sources? Remaining retrievals will be skipped and unresolved "
        "identities will stay unverified.",
        "1 PDF still needs OCR. If you confirm, its full text will not be read and cannot be "
        "used for verification. The PDF stays saved: press Cancel to use Run OCR or provide another file.",
        "2 PDFs still need OCR. If you confirm, their full text will not be read and cannot be "
        "used for verification. The PDFs stay saved: press Cancel to use Run OCR or provide other "
        "files.",
    ),
    "it": (
        "Continuare con le fonti disponibili? I recuperi rimanenti saranno saltati e le identità "
        "irrisolte resteranno non verificate.",
        "1 PDF richiede ancora l’OCR. Se confermi, il suo testo integrale non sarà letto e non "
        "potrà essere usato per la verifica. Il PDF resta conservato: premi Annulla per usare Esegui OCR o "
        "fornire un altro file.",
        "2 PDF richiedono ancora l’OCR. Se confermi, il loro testo integrale non sarà letto e "
        "non potrà essere usato per la verifica. I PDF restano conservati: premi Annulla per usare "
        "Esegui OCR o fornire altri file.",
    ),
}


@pytest.mark.parametrize("width", (320, 1200))
@pytest.mark.parametrize("scans", (0, 1, 2))
@pytest.mark.parametrize("language", ("en", "it"))
def test_the_continue_dialog_says_which_pdfs_still_need_ocr(
    monkeypatch, tmp_path, language, scans, width
):
    """The dialog the user reads, with the note about the scans whole and Cancel harmless."""
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    service_type = browser_capture.BrowserCaptureService
    monkeypatch.setattr(
        browser_capture, "BrowserCaptureService",
        lambda: service_type(state_root=tmp_path / "browser-capture-state"),
    )
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    labels = _locale(language)
    prepared, proceeded, read = [], [], []
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: proceeded.append(True),
        prepare_proceed=lambda **_: prepared.append(True), run_ocr=lambda *_: [],
        inventory_loader=lambda _run: {
            "references": [
                {
                    "ref_id": f"r{number}", "ref_number": number,
                    "parsed": {"title": f"Work {number}"}, "resolve": {"status": "resolved"},
                    "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
                }
                for number in (1, 2)
            ],
            "ocr_queue": [
                {"ref_id": f"r{number}", "scan_id": f"scan-{number}", "status": "pending"}
                for number in range(1, scans + 1)
            ],
        },
        ocr_text=labels,
    )
    window._browser_capture_poll_timer.stop()
    original_exec = QtWidgets.QDialog.exec

    def cancel(box):
        def look():
            body = box.findChild(QtWidgets.QLabel, "messageBody")
            buttons = [button.text() for button in box.findChildren(QtWidgets.QPushButton)]
            needed = body.heightForWidth(body.width())
            whole = box.rect().contains(
                QtCore.QRect(body.mapTo(box, QtCore.QPoint()), body.size())
            )
            read.append((body.text(), buttons, body.height() >= needed > 0 and whole))
            box.findChild(QtWidgets.QPushButton, "dangerButton").click()

        QtCore.QTimer.singleShot(0, look)
        return original_exec(box)

    monkeypatch.setattr(QtWidgets.QDialog, "exec", cancel)
    try:
        # The dialog takes its width from the window, never below 240.
        monkeypatch.setattr(window, "width", lambda: width)
        before = window._ocr_jobs()
        assert len(before) == scans
        assert window.ocr_button.text().startswith(labels["ocr_button"]) or not scans
        window._proceed_clicked()
        app.processEvents()
        short, one, two = _PROCEED_TEXTS[language]
        assert read == [(
            {0: short, 1: f"{short}\n\n{one}", 2: f"{short}\n\n{two}"}[scans],
            [labels["guided_fetch_cancel_action"], labels["guided_fetch_confirm_action"]], True,
        )]
        assert labels["ocr_button"] in one and labels["guided_fetch_cancel_action"] in one
        assert not prepared and not proceeded and not window._proceed_preparing
        assert window._ocr_jobs() == before and window.proceed_button.isEnabled()
    finally:
        window.close()
