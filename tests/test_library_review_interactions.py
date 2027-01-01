# tests/test_library_review_interactions.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Library review controls must be discoverable, translated and theme-aware."""
import pytest


@pytest.fixture
def review(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from core.gui.desktop import load_translations
    from core.gui.reviews.library import create_library_review_dialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    rows = [
        {"file": "identified.pdf", "sha256": "one", "_session_id": "session", "_file_id": "one",
         "title": "A known paper", "doi": "10.1234/one", "status": "identified"},
        {"file": "unknown.pdf", "sha256": "two", "_session_id": "session", "_file_id": "two",
         "title": "", "doi": "", "status": "unidentified"},
        {"file": "saved.pdf", "sha256": "three", "_session_id": "session", "_file_id": "three",
         "title": "Already catalogued", "status": "stored"},
    ]
    dialog = create_library_review_dialog(QtCore, QtWidgets, load_translations("it"), rows)
    dialog.show()
    app.processEvents()
    yield app, QtCore, QtGui, QtTest, QtWidgets, dialog
    for child in dialog.findChildren(QtWidgets.QDialog):
        child.close()
    dialog.close()
    app.processEvents()


def _row(dialog, index):
    return dialog._row_widgets[index]


def test_ready_rows_start_selected_and_select_all_excludes_unverified_and_stored_rows(review):
    app, QtCore, _QtGui, _QtTest, QtWidgets, dialog = review
    select_all = dialog.findChild(QtWidgets.QCheckBox, "librarySelectAll")
    assert select_all is not None
    # Identified rows are preselected; nothing else can be selected.
    assert {row["sha256"] for row in dialog.selected_rows()} == {"one"}
    assert select_all.checkState() == QtCore.Qt.CheckState.Checked
    select_all.click()
    assert dialog.selected_rows() == []
    select_all.click()
    assert {row["sha256"] for row in dialog.selected_rows()} == {"one"}
    _row(dialog, 0).checkbox.setChecked(False)
    app.processEvents()
    assert select_all.checkState() == QtCore.Qt.CheckState.Unchecked
    assert dialog.selected_rows() == []
    for index in (1, 2):  # unidentified and stored rows are not selectable
        assert not _row(dialog, index).checkbox.isEnabled()
        assert not _row(dialog, index).checkbox.isChecked()


def test_save_button_counts_only_confirmed_rows(review):
    app, QtCore, _QtGui, QtTest, QtWidgets, dialog = review
    from core.gui.desktop import load_translations

    text = load_translations("it")
    assert dialog.save_button.text() == text["library_save_papers_one"]
    assert dialog.save_button.isEnabled()
    _row(dialog, 0).checkbox.setChecked(False)
    assert dialog.save_button.text() == text["library_save_papers_none"]
    assert not dialog.save_button.isEnabled()
    _row(dialog, 0).checkbox.setChecked(True)
    assert dialog.save_button.text() == text["library_save_papers_one"]
    saves = []
    dialog.save_requested.connect(saves.append)
    dialog.save_button.click()
    assert [row["sha256"] for row in saves[0]] == ["one"]
    # More confirmed rows change the count.
    dialog._rows.append({"file": "b.pdf", "sha256": "four", "_session_id": "session",
                         "_file_id": "four", "title": "B", "status": "identified"})
    dialog._row_widgets.append(dialog._make_row(3))
    dialog._refresh_row(3)
    dialog._relayout()
    dialog._row_widgets[3].checkbox.setChecked(True)
    assert dialog.save_button.text() == text["library_save_papers"].format(count=2)


def test_rows_are_grouped_with_counters_and_no_old_selection_help(review):
    app, _QtCore, _QtGui, _QtTest, QtWidgets, dialog = review
    headers = {key: header for key, header in dialog._group_headers.items() if header.isVisibleTo(dialog)}
    assert set(headers) == {"ready", "review"}  # no unreadable row, so no empty group
    assert headers["ready"].count.text() == "1"  # the saved row is listed but not counted and headers["review"].count.text() == "1"
    assert dialog.findChild(QtWidgets.QLabel, "libraryReviewHelp") is None
    assert not hasattr(dialog, "table") and not hasattr(dialog, "edit_identity_button")
    # Every row offers the same fixed-width Review button; there is no "more" or discard action.
    buttons = [_row(dialog, index).review_button for index in range(3)]
    assert {button.width() for button in buttons} == {120}
    names = {button.objectName() for button in dialog.findChildren(QtWidgets.QPushButton)}
    assert not {name for name in names if "more" in name.lower() or "discard" in name.lower()}
    assert not buttons[2].isEnabled()  # a stored row cannot be re-identified


def test_doi_origin_is_shown_only_when_the_data_exists(review):
    app, _QtCore, _QtGui, _QtTest, _QtWidgets, dialog = review
    assert "10.1234/one" in _row(dialog, 0).meta.full_text()
    assert "·" not in _row(dialog, 0).meta.full_text().replace("DOI 10.1234/one", "")
    assert "page" not in _row(dialog, 0).meta.full_text()
    dialog._rows[0]["doi_origin"] = "page 1"
    dialog._refresh_row(0)
    assert _row(dialog, 0).meta.full_text().endswith("10.1234/one · page 1")


def test_row_checkbox_toggles_once_with_click_and_keyboard(review):
    app, QtCore, _QtGui, QtTest, _QtWidgets, dialog = review
    box = _row(dialog, 0).checkbox
    assert box.isChecked()
    QtTest.QTest.mouseClick(box, QtCore.Qt.MouseButton.LeftButton)
    assert not box.isChecked()
    box.setFocus()
    QtTest.QTest.keyClick(box, QtCore.Qt.Key.Key_Space)
    app.processEvents()
    assert box.isChecked()


def test_inline_editor_assigns_identity_without_saving_or_losing_file_tokens(review):
    app, QtCore, _QtGui, _QtTest, QtWidgets, dialog = review
    saves = []
    dialog.save_requested.connect(saves.append)
    requests = []
    dialog.set_identity_enabled(True)
    dialog.identity_requested.connect(lambda row, scheme, identifier: requests.append((row, scheme, identifier)))
    button = _row(dialog, 1).review_button
    assert button.isEnabled()
    from core.gui.desktop import load_translations
    assert button.text() == load_translations("it")["library_review_button"]
    button.click()
    app.processEvents()
    editor = dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor")
    assert editor is not None and editor.isVisible()
    assert dialog.findChild(QtWidgets.QDialog, "libraryIdentityEditor") is None  # inline, not a second window
    assert editor.findChild(QtWidgets.QPushButton, "libraryIdentityOk").text() == load_translations("it")["library_confirm_identity"]
    changes = {
        "Title": "Identità assegnata manualmente",
        "Doi": "10.1234/manual",
        "Pmid": "123456",
        "Pmcid": "PMC123",
        "Arxiv": "2401.00001",
        "Isbn": "9780000000002",
        "Year": "2024",
        "Authors": "Ada Ricercatrice; Bruno Autore",
    }
    for suffix, value in changes.items():
        field = editor.findChild(QtWidgets.QLineEdit, f"libraryIdentity{suffix}")
        assert field is not None
        field.setText(value)
    assert editor.findChild(QtWidgets.QPushButton, "libraryIdentitySegmentPmid") is not None  # identifier type segments
    assert editor.findChild(QtWidgets.QPushButton, "libraryIdentityLookup") is not None
    editor.findChild(QtWidgets.QPushButton, "libraryIdentityOk").click()
    app.processEvents()
    assert saves == []
    assert len(requests) == 1 and requests[0][1:] == ("", "")
    assert not _row(dialog, 1).checkbox.isEnabled()
    dialog.apply_identity_result(dict(requests[0][0], status="identified", reason_code=None, reason=None))
    assert _row(dialog, 1).title.full_text() == changes["Title"]
    assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is None  # confirmed: editor closes
    assert _row(dialog, 1).checkbox.isChecked()  # confirmed rows are selected for saving
    selected = [row for row in dialog.selected_rows() if row["sha256"] == "two"][0]
    assert selected["title"] == changes["Title"]
    assert selected["doi"] == changes["Doi"]
    assert selected["pmid"] == changes["Pmid"]
    assert selected["year"] == changes["Year"]
    assert selected["authors"] == changes["Authors"]
    assert selected["_session_id"] == "session" and selected["_file_id"] == "two"
    assert dialog._group_of(dialog._rows[1]) == "ready"


def test_review_button_opens_and_closes_inline_editor_without_requesting_identity(review):
    app, QtCore, _QtGui, QtTest, QtWidgets, dialog = review
    requests = []
    dialog.identity_requested.connect(
        lambda row, scheme, identifier: requests.append((row, scheme, identifier))
    )
    _row(dialog, 1).review_button.click()
    app.processEvents()
    editor = dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor")
    assert editor is not None and editor.isVisible()
    assert requests == []
    assert dialog._rows[1]["status"] == "unidentified"
    _row(dialog, 1).review_button.click()  # the same button closes it again
    app.processEvents()
    assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is None


def test_file_link_and_editor_open_file_emit_the_full_path(review):
    app, QtCore, _QtGui, QtTest, QtWidgets, dialog = review
    opened = []
    dialog.file_open_requested.connect(opened.append)

    # The file name is a link, also for a stored row, and carries the full path on hover.
    link = _row(dialog, 2).file_link
    assert link.toolTip() == "saved.pdf"
    link.activated.emit()
    assert opened == ["saved.pdf"]
    assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is None

    _row(dialog, 1).review_button.click()
    app.processEvents()
    editor = dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor")
    editor.findChild(QtWidgets.QPushButton, "libraryIdentityOpenFile").click()
    assert opened == ["saved.pdf", "unknown.pdf"]
    editor.findChild(QtWidgets.QPushButton, "libraryIdentityCancel").click()
    app.processEvents()
    assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is None


def test_review_uses_light_and_dark_callimachus_colours(review):
    app, _QtCore, QtGui, _QtTest, _QtWidgets, dialog = review
    assert hasattr(dialog, "set_dark_theme")
    dialog.set_dark_theme(False)
    app.processEvents()
    light_background = dialog.palette().color(QtGui.QPalette.ColorRole.Window)
    light_sheet = dialog.styleSheet()
    for tone in ("#145e34", "#6e4800", "#8f2434"):  # ready, review, unreadable
        assert tone in light_sheet
    dialog.set_dark_theme(True)
    app.processEvents()
    dark_background = dialog.palette().color(QtGui.QPalette.ColorRole.Window)
    dark_sheet = dialog.styleSheet()
    assert light_background.lightness() > dark_background.lightness() + 80
    for tone in ("#b5eed3", "#ffe0a1", "#ffb8bd"):
        assert tone in dark_sheet and tone not in light_sheet
    assert _row(dialog, 0).reason.property("tone") == "ready"
    assert _row(dialog, 1).reason.property("tone") == "review"
    dialog.apply_saved([{"_session_id": "session", "_file_id": "two", "status": "stored"}])
    assert _row(dialog, 1).reason.property("tone") == "ready"
    assert dialog._group_headers["review"].isHidden()


@pytest.mark.parametrize("language", ["en", "it"])
def test_details_are_rendered_from_external_catalogue_instead_of_backend_english(review, language):
    app, QtCore, _QtGui, _QtTest, QtWidgets, _dialog = review
    from core.gui.desktop import load_translations
    from core.gui.reviews.library import create_library_review_dialog

    text = load_translations(language)
    text["library_reason_choose_doi"] = "TRANSLATED DETAIL FROM CATALOGUE"
    rows = [{
        "file": "ambiguous.pdf", "status": "needs_review",
        "reason_code": "choose_doi", "reason_params": {},
        "reason": "Internal English diagnostic that must never be displayed",
    }]
    dialog = create_library_review_dialog(QtCore, QtWidgets, text, rows)
    try:
        detail = dialog._row_widgets[0].reason
        assert detail.text() == text["library_reason_choose_doi"]
        assert "Internal English" not in detail.toolTip()
        dialog.apply_saved([{**rows[0], "status": "needs_review"}])
        assert detail.text() == text["library_reason_choose_doi"]
    finally:
        dialog.close()
        app.processEvents()


def test_all_library_reason_codes_have_external_english_and_italian_messages():
    from core.gui.desktop import load_translations

    codes = (
        "title_conflict", "multiple_identifiers", "multiple_matches", "no_identity",
        "missing_author_year", "identity_inconclusive", "author_mismatch", "unreadable_pdf",
        "choose_doi", "choose_pmid", "doi_conflict", "pmid_conflict", "invalid_doi",
        "invalid_pmid", "invalid_title", "invalid_year", "missing_stable_identity",
        "invalid_review_record", "item_unavailable", "staged_pdf_missing",
        "staged_pdf_changed", "save_failed", "pending_review_unreadable",
        "identity_review_required", "invalid_identity_identifier",
        "identity_metadata_unavailable", "identity_metadata_mismatch",
        "identity_pdf_mismatch", "identity_review_persist_failed",
        "choose_identifier", "identifier_conflict",
    )
    params = {"metadata_title": "Metadata title", "layout_title": "Visible title"}
    for language in ("en", "it"):
        text = load_translations(language)
        for code in codes:
            value = text[f"library_reason_{code}"]
            assert value.strip()
            assert value.format(**params).strip()


def test_open_library_and_identity_editor_follow_main_window_theme(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.gui.desktop import create_desktop_window
    import time

    settings_type = QtCore.QSettings

    class Settings(settings_type):
        def __init__(self, *args):
            if args == ("Callimachus", "Callimachus"):
                super().__init__(str(tmp_path / "preferences.ini"), settings_type.Format.IniFormat)
            else:
                super().__init__(*args)

    monkeypatch.setattr(QtCore, "QSettings", Settings)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = create_desktop_window(library_import_callback=lambda paths, _progress: [{
        "file": paths[0], "status": "unidentified", "_file_id": "one",
    }])
    try:
        window._dark = False
        window._apply_theme()
        window._start_library_import(["unknown.pdf"])
        deadline = time.monotonic() + 3
        while window._library_dialog is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        dialog = window._library_dialog
        assert dialog is not None
        dialog._row_widgets[0].review_button.click()
        app.processEvents()
        editor = dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor")
        assert editor is not None and editor.isVisible()
        role = QtGui.QPalette.ColorRole.Window
        text_role = QtGui.QPalette.ColorRole.WindowText
        initial_dialog = dialog.palette().color(role).lightness()
        initial_editor = editor.palette().color(text_role).lightness()  # the editor is transparent
        window._dark = True
        window._apply_theme()
        app.processEvents()
        assert initial_dialog > dialog.palette().color(role).lightness() + 80
        assert editor.palette().color(text_role).lightness() > initial_editor + 80
    finally:
        if window._library_dialog is not None:
            for child in window._library_dialog.findChildren(QtWidgets.QDialog):
                child.close()
            window._library_dialog.close()
        window.close()
        app.processEvents()


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("font_size", [13, 22])
@pytest.mark.parametrize("requested_height", [540, 420])
def test_identity_editor_reserves_readable_fields_and_separated_rows(
    review, dark, font_size, requested_height
):
    app, C, G, Q, W, dialog = review
    dialog.set_dark_theme(dark)
    if font_size != 13:
        from core.gui.presentation.desktop_layout import stylesheet as atlante_stylesheet
        from core.gui.desktop import _stylesheet

        dialog.setStyleSheet(
            _stylesheet(dark=dark, font_size=font_size)
            + atlante_stylesheet(dark=dark, font_size=font_size)
        )
    dialog.resize(560, requested_height)
    _row(dialog, 1).review_button.click()
    app.processEvents()
    editor = dialog._identity_editor
    assert editor is not None

    fields = [
        editor.findChild(W.QLineEdit, f"libraryIdentity{suffix}")
        for _key, suffix in dialog.identity_fields
    ]
    assert all(fields)
    fields = [field for field in fields if field.isVisible()]  # identifiers live in the shared identifier input
    assert len(fields) >= 3
    minimum_gap = max(8, max((field.fontMetrics().height() + 2) // 3 for field in fields))
    rects = [
        C.QRect(field.mapToGlobal(C.QPoint(0, 0)), field.size()) for field in fields
    ]
    for first in range(len(fields)):
        for second in range(first + 1, len(fields)):
            a, b = rects[first], rects[second]
            assert not a.intersects(b), (fields[first].objectName(), fields[second].objectName())
            if a.left() < b.right() and b.left() < a.right():  # same column: rows stay separated
                gap = max(b.top() - a.bottom(), a.top() - b.bottom()) - 1
                assert gap >= minimum_gap, (fields[first].objectName(), fields[second].objectName(), gap)

    for field in fields:
        option = W.QStyleOptionFrame()
        field.initStyleOption(option)
        contents = field.style().subElementRect(W.QStyle.SubElement.SE_LineEditContents, option, field)
        margins = field.textMargins()
        assert contents.height() - margins.top() - margins.bottom() >= field.fontMetrics().height()
        assert field.height() >= field.sizeHint().height()
        assert contents.height() > 0

    # The list scrolls instead of squeezing the editor.
    assert dialog.scroll.horizontalScrollBar().maximum() == 0


def test_manual_identity_confirmation_has_distinct_progress_copy(review):
    app, C, G, Q, W, dialog = review
    from core.gui.desktop import load_translations

    dialog.set_identity_enabled(True)
    _row(dialog, 1).review_button.click()
    app.processEvents()
    editor = dialog._identity_editor
    dialog.identity_requested.connect(lambda *_args: dialog.set_busy(True))
    editor.findChild(W.QPushButton, "libraryIdentityOk").click()
    assert editor.findChild(W.QLabel, "libraryIdentityStatus").text() == load_translations("it")["library_confirming_identity"]
    dialog.set_busy(False)


def test_escape_is_ignored_while_busy_and_closes_the_editor_before_the_dialog(review):
    app, QtCore, _QtGui, QtTest, QtWidgets, dialog = review
    _row(dialog, 1).review_button.click()
    app.processEvents()
    editor = dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor")
    title = editor.findChild(QtWidgets.QLineEdit, "libraryIdentityTitle")
    title.setFocus()
    title.setText("A draft")

    dialog.set_busy(True)
    QtTest.QTest.keyClick(title, QtCore.Qt.Key.Key_Escape)
    app.processEvents()
    assert dialog.isVisible() and editor.isVisible() and title.text() == "A draft"

    dialog.set_busy(False)
    QtTest.QTest.keyClick(title, QtCore.Qt.Key.Key_Escape)  # first Esc: only the editor closes
    app.processEvents()
    assert dialog.isVisible()
    assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is None
    QtTest.QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)  # second Esc closes the dialog
    app.processEvents()
    assert not dialog.isVisible()


def test_close_button_closes_the_dialog_even_with_an_open_editor(review):
    app, _QtCore, _QtGui, _QtTest, QtWidgets, dialog = review
    _row(dialog, 1).review_button.click()
    app.processEvents()
    assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is not None
    dialog.close_button.click()
    app.processEvents()
    assert not dialog.isVisible()


def test_ready_counter_excludes_rows_that_are_already_saved(review):
    _app, _QtCore, _QtGui, _QtTest, _QtWidgets, dialog = review
    # One identified row and one already-saved row are both listed under Ready.
    assert dialog._group_headers["ready"].count.text() == "1"
    from core.gui.desktop import load_translations
    assert dialog.save_button.text() == load_translations("it")["library_save_papers_one"]
    assert len(dialog.selected_rows()) == 1


def test_elided_label_survives_deletion_with_a_pending_restyle(review):
    app, QtCore, _QtGui, _QtTest, QtWidgets, _dialog = review
    import sys
    import shiboken6
    from core.gui.presentation.library_rows import elided_label

    errors = []
    previous = sys.excepthook
    sys.excepthook = lambda *info: errors.append(info)
    try:
        label = elided_label(QtCore, QtWidgets, None, "A long title that needs elision")
        font = label.font()
        font.setPointSize(font.pointSize() + 2)
        label.setFont(font)  # queues the deferred re-elision
        shiboken6.delete(label)
        for _ in range(3):
            app.processEvents()
    finally:
        sys.excepthook = previous
    assert errors == []


def test_fit_to_text_label_minimum_follows_the_live_font(review):
    app, QtCore, _QtGui, _QtTest, QtWidgets, _dialog = review
    from core.gui.presentation.library_rows import elided_label

    label = elided_label(QtCore, QtWidgets, None, "Mostra testo", link=True)
    label.fit_to_text(24)
    before = label.minimumSizeHint().width()
    assert before == label.fontMetrics().horizontalAdvance("Mostra testo") + 24
    font = label.font()
    font.setPointSize(font.pointSize() + 6)
    label.setFont(font)
    assert label.minimumSizeHint().width() > before
