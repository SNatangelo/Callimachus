# tests/test_service_settings_gui.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import pytest


@pytest.fixture
def gui(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtTest import QTest
    original = QtCore.QSettings
    class Preferences(original):
        def __init__(self, *_args, **_kwargs):
            super().__init__(str(tmp_path / "preferences.ini"), original.Format.IniFormat)
    monkeypatch.setattr(QtCore, "QSettings", Preferences)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    previous_font = app.font()
    if not QtGui.QFontDatabase.families():
        from pathlib import Path
        for filename in ("segoeui.ttf", "segoeuib.ttf"):
            font_path = Path("C:/Windows/Fonts") / filename
            if font_path.is_file():
                QtGui.QFontDatabase.addApplicationFont(str(font_path))
    from core.gui.desktop import create_desktop_window
    windows = []
    def make(**kwargs):
        window = create_desktop_window(**kwargs)
        window.show()
        app.processEvents()
        windows.append(window)
        return window
    yield QtCore, QtWidgets, QTest, app, make
    for window in windows:
        window._settings_dirty.clear()
        window.close()
    app.processEvents()
    app.setFont(previous_font)


def _select_settings_category(window, category):
    index = next(
        index for index in range(len(window.settings_tabs.keys))
        if window._settings_categories_key(index) == category
    )
    window._select_settings_category(index)
    return index


def _scroll_widget_fully_into_view(QtCore, app, scroll, widget):
    viewport = scroll.viewport()
    scroll_bar = scroll.verticalScrollBar()
    rect = QtCore.QRect(widget.mapTo(viewport, QtCore.QPoint()), widget.size())
    if rect.top() < 0:
        scroll_bar.setValue(scroll_bar.value() + rect.top())
    elif rect.bottom() >= viewport.height():
        scroll_bar.setValue(scroll_bar.value() + rect.bottom() - viewport.height() + 1)
    app.processEvents()
    rect = QtCore.QRect(widget.mapTo(viewport, QtCore.QPoint()), widget.size())
    return viewport.rect().contains(rect)


def test_personalization_category_persists_and_console_is_opt_in(gui):
    QtCore, W, QTest, app, make = gui
    window = make()
    assert window._console_nav_button.isHidden()
    assert window.theme_toggle.isHidden()
    assert window.font_increase.isHidden()
    window.navigation.setCurrentRow(3)
    assert [
        window._settings_categories_key(index)
        for index in range(len(window.settings_tabs.keys))
    ] == ["general", "resolution", "fetch", "personalization"]
    assert "CITATION_VERIFIER_MAILTO" in window._settings_editors
    assert "CITATION_VERIFIER_STATE_DIR" not in window._settings_editors
    personalization_index = _select_settings_category(window, "personalization")
    tab = window.settings_tabs._buttons["personalization"]
    assert tab.accessibleName() == "Personalization" and tab.isChecked()
    assert not tab.icon().pixmap(QtCore.QSize(18, 18)).isNull()
    theme = window.findChild(W.QPushButton, "appearanceDark")
    font = window.findChild(W.QPushButton, "appearanceLarger")
    console = window.findChild(W.QCheckBox, "enableCliConsole")
    theme.click()
    font.click()
    font.click()
    console.setChecked(True)
    assert not window._console_nav_button.isHidden()
    another = make()
    assert another._dark is True
    assert another._font_size == 18
    assert another._console_enabled is True
    assert QtCore.QSettings().value("dark_theme", False, type=bool)


@pytest.mark.parametrize("dark", [False, True])
def test_personalization_category_uses_palette_icon_in_both_render_paths(gui, monkeypatch, dark):
    import core.gui.presentation.icons as atlas_icons

    QtCore, _W, _QTest, app, make = gui
    seen = []
    original_icon = atlas_icons.icon

    def record_icon(*args, **kwargs):
        color = args[3] if len(args) > 3 else kwargs.get("color", "#52617d")
        seen.append((args[2], color))
        return original_icon(*args, **kwargs)

    monkeypatch.setattr(atlas_icons, "icon", record_icon)
    window = make()
    try:
        window._apply_theme(dark)
        window.navigation.setCurrentRow(3)
        app.processEvents()

        expected_ink = "#afbfdb" if dark else "#455374"
        tab = window.settings_tabs._buttons["personalization"]
        assert tab.property("atlasIcon") == "palette"

        seen.clear()
        window._apply_theme(dark)
        assert seen.count(("palette", expected_ink)) == 1
        assert window.theme_toggle.property("atlasIcon") == ("sun" if dark else "moon")
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("control, changed", [("appearanceLarger", 17), ("appearanceSmaller", 15)])
def test_visible_font_reset_restores_default_after_settings_rebuild(gui, control, changed):
    C, W, QTest, app, make = gui
    from core.app.settings.preferences import default_preferences

    window = make()
    window.navigation.setCurrentRow(3)
    app.processEvents()
    # Rebuilding queues deletion of retired controls; interaction must update
    # the visible replacement, even before DeferredDelete is delivered.
    _select_settings_category(window, "resolution")
    _select_settings_category(window, "personalization")
    app.processEvents()

    def visible(name):
        matches = [button for button in window.findChildren(W.QPushButton, name)
                   if button.isVisibleTo(window)]
        assert len(matches) == 1
        return matches[0]

    default = default_preferences()["font_size"]
    baseline_size = window.settings_save_button.font().pixelSize()
    reset = visible("appearanceReset")
    assert window._font_size == default and not reset.isEnabled()
    QTest.mouseClick(visible(control), C.Qt.MouseButton.LeftButton)
    assert window._font_size == changed
    assert C.QSettings().value("font_size", type=int) == changed
    assert reset.isEnabled()
    QTest.mouseClick(reset, C.Qt.MouseButton.LeftButton)
    assert window._font_size == default
    assert C.QSettings().value("font_size", type=int) == default
    assert window.settings_save_button.font().pixelSize() == baseline_size
    assert not reset.isEnabled()

    another = make()
    assert another._font_size == default


@pytest.mark.parametrize("ok", [True, False])
def test_service_key_get_one_becomes_background_check_and_colored_result(gui, monkeypatch, ok):
    QtCore, W, QTest, app, make = gui
    seen = []
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *args: seen.append(args[-1]))
    saved_name = "GOOGLE_BOOKS_API_KEY"
    calls = []
    def check(key, updates):
        calls.append((key, updates))
        return {"ok": ok, "error": "Invalid API key (401)." if not ok else ""}
    window = make(
        settings_loader=lambda: [{
            "name": saved_name, "control": "secret", "configured": True,
            "value": "", "group": "resolution",
        }],
        source_service_check_callback=check,
    )
    monkeypatch.setattr(window, "_show_provider_check_warning", lambda message: seen.append(message))
    window.navigation.setCurrentRow(3)
    window._select_settings_category(1)
    from PySide6 import QtGui

    opened = []
    monkeypatch.setattr(
        QtGui,
        "QDesktopServices",
        type(
            "PrivateDesktopServices",
            (),
            {"openUrl": staticmethod(lambda url: opened.append(url.toString()))},
        ),
    )
    button_ref, editor_ref, _provider = window._api_key_actions[saved_name]
    button, editor = button_ref(), editor_ref()
    assert button.text() == "Check"
    QTest.mouseClick(
        editor,
        QtCore.Qt.MouseButton.LeftButton,
        pos=QtCore.QPoint(18, max(1, editor.height() // 2)),
    )
    assert editor.text() == ""
    assert saved_name not in window._settings_dirty
    assert editor.hasFocus()
    button.click()
    for _ in range(100):
        QTest.qWait(10)
        if button.property("checkStatus"):
            break
    assert calls == [(saved_name, {})]
    assert opened == []
    assert button.property("checkStatus") == ("success" if ok else "error")
    assert button.text() == ("" if ok else "Retry")
    assert bool(seen) is not ok
    QTest.qWait(100)
    assert button.property("checkStatus") == ("success" if ok else "error")
    assert bool(seen) is not ok

    name = "TAVILY_API_KEY"
    window._render_settings([{
        "name": name, "control": "secret", "value": "", "group": "resolution",
    }])
    window._select_settings_category(1)
    app.processEvents()
    button_ref, editor_ref, _provider = window._api_key_actions[name]
    button, editor = button_ref(), editor_ref()
    assert button.text() == "Get a key"
    QTest.keyClicks(editor, "test-key")
    assert button.text() == "Check"
    assert abs(button.geometry().center().y() - editor.rect().center().y()) <= 2
    button.click()
    for _ in range(100):
        QTest.qWait(10)
        if button.property("checkStatus"):
            break
    assert calls[-1] == (name, {name: "test-key"})
    assert button.property("checkStatus") == ("success" if ok else "error")
    assert button.text() == ("" if ok else "Retry")
    assert bool(seen) is not ok
    QTest.qWait(100)
    assert button.property("checkStatus") == ("success" if ok else "error")
    assert bool(seen) is not ok


def test_bibliographic_service_groups_keep_keys_and_sort_by_localized_label(gui):
    from core.app.source_service_checks import SOURCE_SERVICE_KEY_NAMES
    from core.gui.desktop import load_translations
    from core.gui.settings.services import BIBLIOGRAPHIC_SERVICE_GROUPS, group_service_rows

    rows = [
        {"name": name, "label": f"Fallback {name}"}
        for name in reversed((
            *SOURCE_SERVICE_KEY_NAMES, "BIBLIO_GLUTTON_URL", "SEARXNG_URL",
            "CITATION_VERIFIER_RESOLVE_WEB_SEARCH",
        ))
    ]
    for language in ("en", "it"):
        text = load_translations(language)
        groups, remaining = group_service_rows(rows, text)
        assert not remaining
        assert [group_id for group_id, _icon_key, _rows in groups] == [
            group_id for group_id, _icon_key, _names in BIBLIOGRAPHIC_SERVICE_GROUPS
        ]
        grouped_rows = [row for _group_id, _icon_key, group_rows in groups for row in group_rows]
        assert len(grouped_rows) == len(rows)
        assert {row["name"] for row in grouped_rows} == {row["name"] for row in rows}
        assert sum(row["name"] == "NCBI_API_KEY" for row in grouped_rows) == 1
        assert sum(row["name"] == "ENTREZ_API_KEY" for row in grouped_rows) == 1
        assert sum(row["name"] == "SPRINGER_NATURE_META_API_KEY" for row in grouped_rows) == 1
        assert sum(row["name"] == "SPRINGER_NATURE_OPEN_ACCESS_API_KEY" for row in grouped_rows) == 1
        for _group_id, _icon_key, group_rows in groups:
            labels = [text[f"setting_{row['name']}_label"] for row in group_rows]
            assert labels == sorted(labels, key=str.casefold)
        # The web-search switch closes its group, below the keys and the address.
        search = next(group_rows for group_id, _icon_key, group_rows in groups if group_id == "search")
        assert search[-1]["name"] == "CITATION_VERIFIER_RESOLVE_WEB_SEARCH"

    unknown = {"name": "UNRELATED_SETTING", "label": "Untouched"}
    groups, remaining = group_service_rows([*rows, unknown], load_translations("en"))
    assert remaining == (unknown,)
    assert sum(len(group_rows) for _group_id, _icon_key, group_rows in groups) == len(rows)


def test_web_search_switch_and_address_are_edited_on_the_services_page(gui, tmp_path):
    from pathlib import Path
    from core.app.settings.config import load_gui_settings_inventory

    _C, _W, _Q, app, make = gui
    window = make()
    window._render_settings(load_gui_settings_inventory(
        env_path=tmp_path / ".env",
        template_path=Path(__file__).resolve().parents[1] / ".env.example", environ={},
    ))
    window._select_settings_category(1)
    app.processEvents()
    switch = window._settings_editors["CITATION_VERIFIER_RESOLVE_WEB_SEARCH"]
    assert isinstance(switch, _W.QCheckBox) and not switch.isChecked()
    switch.click()
    window._settings_editors["SEARXNG_URL"].textEdited.emit("http://localhost:8888")
    assert window._settings_dirty == {
        "CITATION_VERIFIER_RESOLVE_WEB_SEARCH": "1", "SEARXNG_URL": "http://localhost:8888",
    }
    switch.click()
    assert "CITATION_VERIFIER_RESOLVE_WEB_SEARCH" not in window._settings_dirty


def test_source_key_check_expires_and_late_success_cannot_validate_retry(gui, monkeypatch):
    import threading
    from time import monotonic

    import core.gui.desktop as desktop

    _C, _W, Q, _app, make = gui
    monkeypatch.setattr(desktop, "_SOURCE_SERVICE_CHECK_TIMEOUT_MS", 60, raising=False)
    name = "GOOGLE_BOOKS_API_KEY"
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    calls, warnings = [], []

    def check(key, updates):
        calls.append((key, updates))
        if len(calls) == 1:
            started.set()
            release.wait(4)
            finished.set()
            return {"ok": True}
        return {"ok": False, "error": "Synthetic rejected key."}

    window = make(
        language="en",
        settings_loader=lambda: [{"name": name, "control": "secret", "value": "", "group": "resolution"}],
        source_service_check_callback=check,
    )
    monkeypatch.setattr(window, "_show_provider_check_warning", warnings.append)
    window.navigation.setCurrentRow(3)
    window._select_settings_category(1)
    button_ref, editor_ref, _provider = window._api_key_actions[name]
    button, editor = button_ref(), editor_ref()
    Q.keyClicks(editor, "synthetic-key")

    def wait_until(predicate, seconds=2):
        deadline = monotonic() + seconds
        while monotonic() < deadline and not predicate():
            Q.qWait(10)
        assert predicate()

    try:
        button.click()
        wait_until(started.is_set)
        wait_until(button.isEnabled)
        assert button.property("checkStatus") == "error"
        assert len(warnings) == 1 and "timed out" in warnings[0].lower()
        button.click()
        wait_until(lambda: len(warnings) == 2)
        assert button.isEnabled() and button.property("checkStatus") == "error"
        assert calls == [(name, {name: "synthetic-key"})] * 2
        release.set()
        wait_until(finished.is_set)
        Q.qWait(50)
        assert len(warnings) == 2
        assert button.property("checkStatus") == "error"
        assert button.text() == "Retry"
    finally:
        release.set()


def test_source_key_check_edit_cancels_deadline_for_stale_request(gui, monkeypatch):
    import threading
    from time import monotonic

    import core.gui.desktop as desktop

    _C, _W, Q, _app, make = gui
    monkeypatch.setattr(desktop, "_SOURCE_SERVICE_CHECK_TIMEOUT_MS", 60)
    name = "GOOGLE_BOOKS_API_KEY"
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    warnings = []

    def check(_key, _updates):
        started.set()
        release.wait(2)
        finished.set()
        return {"ok": True}

    window = make(
        language="en",
        settings_loader=lambda: [{"name": name, "control": "secret", "value": "", "group": "resolution"}],
        source_service_check_callback=check,
    )
    monkeypatch.setattr(window, "_show_provider_check_warning", warnings.append)
    window.navigation.setCurrentRow(3)
    window._select_settings_category(1)
    button_ref, editor_ref, _provider = window._api_key_actions[name]
    button, editor = button_ref(), editor_ref()
    Q.keyClicks(editor, "synthetic-old-key")

    def wait_until(predicate, seconds=2):
        deadline = monotonic() + seconds
        while monotonic() < deadline and not predicate():
            Q.qWait(10)
        assert predicate()

    try:
        button.click()
        wait_until(started.is_set)
        editor.selectAll()
        Q.keyClicks(editor, "synthetic-new-key")
        assert button.isEnabled()
        Q.qWait(100)
        assert warnings == []
        assert button.property("checkStatus") == ""
        assert name not in window._service_check_state
        release.set()
        wait_until(finished.is_set)
        Q.qWait(40)
        assert warnings == []
        assert button.property("checkStatus") == ""
        assert name not in window._service_check_state
    finally:
        release.set()


def test_source_key_check_queue_failure_reenables_action(gui, monkeypatch):
    _C, _W, Q, _app, make = gui
    name = "GOOGLE_BOOKS_API_KEY"
    calls, warnings = [], []
    window = make(
        language="en",
        settings_loader=lambda: [{"name": name, "control": "secret", "value": "", "group": "resolution"}],
        source_service_check_callback=lambda key, updates: calls.append((key, updates)),
    )
    monkeypatch.setattr(window, "_show_provider_check_warning", warnings.append)
    window.navigation.setCurrentRow(3)
    window._select_settings_category(1)
    button_ref, editor_ref, _provider = window._api_key_actions[name]
    button, editor = button_ref(), editor_ref()
    Q.keyClicks(editor, "synthetic-key")

    def fail_submit(_loader):
        raise RuntimeError("synthetic queue failure")

    monkeypatch.setattr(window._load_pool, "submit", fail_submit)
    button.click()

    assert calls == []
    assert button.isEnabled()
    assert button.property("checkStatus") == "error"
    assert button.text() == "Retry"
    assert warnings == ["Provider check failed."]


def _settings_search_entries(window, QtCore):
    return [
        window.settings_search_results.item(index).data(QtCore.Qt.ItemDataRole.UserRole)
        for index in range(window.settings_search_results.count())
    ]


@pytest.mark.parametrize(
    "language, query",
    [("en", "Zenodo API"), ("it", "chiave Zénodo")],
)
def test_settings_search_matches_localized_secret_metadata_without_values(gui, language, query):
    _C, _W, _Q, app, make = gui
    secret_value = "SECRET_VALUE_MUST_NEVER_APPEAR_IN_SEARCH"
    window = make(
        language=language,
        settings_loader=lambda: [{
            "name": "ZENODO_ACCESS_TOKEN", "control": "secret", "configured": True,
            "value": secret_value, "group": "resolution",
        }],
    )
    window.navigation.setCurrentRow(3)
    app.processEvents()

    assert window.settings_search.isClearButtonEnabled()
    assert window.settings_search_results.isHidden()
    window.settings_search.setText(query)
    app.processEvents()

    entries = _settings_search_entries(window, _C)
    assert any(entry["name"] == "ZENODO_ACCESS_TOKEN" for entry in entries)
    rendered = [
        window.settings_search_results.item(index).text()
        for index in range(window.settings_search_results.count())
    ]
    assert rendered == [entry["title"] for entry in entries]
    assert "ZENODO_ACCESS_TOKEN" not in "\n".join(rendered)
    assert secret_value not in "\n".join(rendered)
    assert secret_value not in repr(entries)

    window.settings_search.setText("ZENODO_ACCESS_TOKEN")
    app.processEvents()
    assert any(
        entry and entry["name"] == "ZENODO_ACCESS_TOKEN"
        for entry in _settings_search_entries(window, _C)
    )


@pytest.mark.parametrize("language", ["en", "it"])
def test_settings_search_sits_on_the_title_line_and_overlays_results(gui, language):
    C, W, Q, app, make = gui
    window = make(language=language, settings_loader=lambda: [])
    window.navigation.setCurrentRow(3)
    page = window.pages.widget(3)
    heading = page.findChild(W.QLabel, "pageTitle")
    tabs = window.settings_tabs.bar
    assert page.findChild(W.QLabel, "settingsDescription") is None

    def page_rect(widget):
        return C.QRect(widget.mapTo(page, C.QPoint()), widget.size())

    for width, pixels in ((1100, 18), (1500, 16), (980, 24)):
        window._font_size = pixels
        window._apply_theme(False)
        window.resize(width, 820)
        Q.qWait(300)
        app.processEvents()
        page.layout().activate()
        page.grab()
        app.processEvents()
        page.layout().activate()
        search = window.settings_search
        search_rect = page_rect(search)
        heading_rect = page_rect(heading)
        assert abs(search_rect.center().y() - heading_rect.center().y()) <= 4
        assert search_rect.right() == page.layout().contentsRect().right()
        assert heading_rect.right() < search_rect.left()
        assert 240 <= search.width() <= 360
        search.setText("browser")
        app.processEvents()
        Q.qWait(10)
        results = window.settings_search_results
        results_rect = page_rect(results)
        before = page_rect(tabs)
        assert results_rect.width() == search.width()
        assert results_rect.left() == search_rect.left()
        assert results_rect.top() >= search_rect.bottom() + 1
        assert results.height() == min(
            176, 2 * results.frameWidth()
            + sum(results.sizeHintForRow(row) for row in range(results.count())),
        )
        assert results.parentWidget() is page
        assert page.layout().indexOf(results) == -1
        assert page_rect(tabs) == before
        window.resize(width - 80, 820)
        Q.qWait(300)
        app.processEvents()
        search_rect = page_rect(search)
        results_rect = page_rect(results)
        assert results_rect.left() == search_rect.left()
        assert results_rect.width() == search_rect.width()
        assert results_rect.top() == search_rect.bottom() + 5
        search.clear()


def test_settings_search_empty_and_no_result_states_are_explicit_and_clearable(gui):
    C, _W, Q, app, make = gui
    window = make(settings_loader=lambda: [{
        "name": "ZENODO_ACCESS_TOKEN", "control": "secret", "value": "", "group": "resolution",
    }])
    window.navigation.setCurrentRow(3)
    app.processEvents()
    search = window.settings_search
    results = window.settings_search_results

    assert results.isHidden()
    search.setText("definitely no matching setting")
    app.processEvents()
    assert not results.isHidden()
    assert results.count() == 1
    assert results.item(0).data(C.Qt.ItemDataRole.UserRole) is None
    assert "no" in results.item(0).text().casefold()

    Q.keyClick(search, C.Qt.Key.Key_Escape)
    app.processEvents()
    assert results.isHidden()
    assert search.text()

    search.setText("definitely no matching setting")
    app.processEvents()
    Q.mouseClick(
        window.pages.widget(3).findChild(_W.QLabel, "pageTitle"),
        C.Qt.MouseButton.LeftButton,
    )
    app.processEvents()
    assert results.isHidden()

    search.setText("another definitely unmatched setting")
    app.processEvents()
    window.navigation.setCurrentRow(0)
    app.processEvents()
    assert results.isHidden()

    window.navigation.setCurrentRow(3)
    app.processEvents()
    window.navigation.setFocus()
    search.setFocus()
    app.processEvents()
    assert not results.isHidden()
    search.clear()
    app.processEvents()
    assert results.isHidden()


def test_settings_search_enter_keeps_current_editor_fully_visible_after_category_render(gui):
    C, W, Q, app, make = gui
    from time import monotonic
    from core.app.settings.config import load_settings_inventory

    rows = load_settings_inventory(
        env_path=None, template_path=".env.example", environ={}
    )
    window = make(settings_loader=lambda: rows)
    window.resize(1080, 800)
    window._font_size = 16
    window._apply_theme(False)
    window.navigation.setCurrentRow(3)
    app.processEvents()
    window.settings_search.setText("Zenodo API")
    app.processEvents()

    results = window.settings_search_results
    Q.keyClick(window.settings_search, C.Qt.Key.Key_Return)
    viewport = window.settings_scroll.viewport()
    deadline = monotonic() + 3.0
    stable_polls = 0
    while monotonic() < deadline and stable_polls < 5:
        app.processEvents()
        editor = window._settings_editors.get("ZENODO_ACCESS_TOKEN")
        settled = False
        if editor is not None:
            editor_rect = C.QRect(editor.mapTo(viewport, C.QPoint(0, 0)), editor.size())
            settled = (
                window.settings_tabs.keys.index(window.settings_tabs.current_key()) == 1
                and results.isHidden()
                and editor.hasFocus()
                and viewport.rect().contains(editor_rect)
            )
        stable_polls = stable_polls + 1 if settled else 0
        if stable_polls < 5:
            Q.qWait(10)
    app.processEvents()

    editor = window._settings_editors["ZENODO_ACCESS_TOKEN"]
    editor_rect = C.QRect(editor.mapTo(viewport, C.QPoint(0, 0)), editor.size())
    assert window.settings_tabs.keys.index(window.settings_tabs.current_key()) == 1
    assert viewport.rect().contains(editor_rect), (
        f"search target {editor_rect} is outside settings viewport {viewport.rect()}"
    )
    assert editor.hasFocus()
    assert window.settings_search_results.isHidden()

    # Manual scrolling is respected, and a later reflow must not steal focus.
    scrollbar = window.settings_scroll.verticalScrollBar()
    scrollbar.setValue(0)
    Q.qWait(20)
    assert scrollbar.value() == 0
    window.settings_search.setFocus()
    window.resize(1040, 800)
    Q.qWait(150)
    assert window.settings_search.hasFocus()
    assert scrollbar.value() == 0


def test_settings_search_enter_routes_to_manual_fetch_control(gui):
    C, _W, Q, app, make = gui
    window = make(settings_loader=lambda: [])
    window.navigation.setCurrentRow(3)
    app.processEvents()
    window.settings_search.setText("search engine")
    app.processEvents()

    Q.keyClick(window.settings_search, C.Qt.Key.Key_Return)
    Q.qWait(10)
    app.processEvents()

    assert window.settings_tabs.keys.index(window.settings_tabs.current_key()) == 2
    assert window._settings_search_targets["guidedSearchProvider"].hasFocus()
    assert window.settings_search_results.isHidden()


def test_settings_search_enter_routes_appearance_to_personalization(gui):
    C, _W, Q, app, make = gui
    window = make(settings_loader=lambda: [])
    window.navigation.setCurrentRow(3)
    app.processEvents()
    window.settings_search.setText("dark theme")
    app.processEvents()

    Q.keyClick(window.settings_search, C.Qt.Key.Key_Return)
    Q.qWait(10)
    app.processEvents()

    assert window._settings_categories_key(window.settings_tabs.keys.index(window.settings_tabs.current_key())) == "personalization"
    assert window._settings_search_targets["appearanceTheme"].hasFocus()
    assert window.settings_search_results.isHidden()


def test_settings_search_enter_routes_signing_key_to_general_action(gui):
    C, _W, Q, app, make = gui
    window = make(settings_loader=lambda: [])
    window.navigation.setCurrentRow(3)
    app.processEvents()
    window.settings_search.setText("signing key")
    app.processEvents()

    Q.keyClick(window.settings_search, C.Qt.Key.Key_Return)
    Q.qWait(10)
    app.processEvents()

    assert window._settings_categories_key(window.settings_tabs.keys.index(window.settings_tabs.current_key())) == "general"
    assert window.signing_key_button.hasFocus()
    assert window.settings_search_results.isHidden()


def test_settings_search_refreshes_when_background_settings_arrive(gui):
    import threading

    _C, _W, Q, app, make = gui
    started = threading.Event()
    release = threading.Event()

    def load_settings():
        started.set()
        release.wait(2)
        return [{
            "name": "ZENODO_ACCESS_TOKEN", "control": "secret", "value": "", "group": "resolution",
        }]

    window = make(background_loading=True, settings_loader=load_settings)
    window.navigation.setCurrentRow(3)
    assert started.wait(1)
    window.settings_search.setText("Zenodo API")
    app.processEvents()
    assert window.settings_search_results.count() == 1
    assert window.settings_search_results.item(0).data(_C.Qt.ItemDataRole.UserRole) is None

    release.set()
    for _ in range(100):
        Q.qWait(10)
        if window._settings_loaded:
            break
    app.processEvents()
    assert window._settings_loaded
    assert any(
        entry and entry["name"] == "ZENODO_ACCESS_TOKEN"
        for entry in _settings_search_entries(window, _C)
    )


def test_settings_search_navigation_preserves_dirty_secret_and_routes_model_providers(gui):
    C, W, Q, app, make = gui
    rows = [
        {"name": "ZENODO_ACCESS_TOKEN", "control": "secret", "value": "", "group": "resolution"},
        {"name": "MISTRAL_API_KEY", "control": "secret", "value": "", "group": "models"},
        {"name": "GROQ_API_KEY", "control": "secret", "value": "", "group": "models"},
        {"name": "XAI_API_KEY", "control": "secret", "value": "", "group": "models"},
    ]
    window = make(
        settings_loader=lambda: rows,
        verify_candidates_loader=lambda: [{
            "provider": "mistral", "selector": "mistral:test", "label": "Mistral test",
            "jury1_selected": True,
        }],
    )
    window.navigation.setCurrentRow(3)
    app.processEvents()
    window._select_settings_category(1)
    app.processEvents()
    secret = window._settings_editors["ZENODO_ACCESS_TOKEN"]
    Q.keyClicks(secret, "unsaved-secret-draft")
    assert window._settings_dirty["ZENODO_ACCESS_TOKEN"] == "unsaved-secret-draft"

    window.settings_search.setText("search engine")
    app.processEvents()
    result = window.settings_search_results.item(0)
    Q.mouseClick(
        window.settings_search_results.viewport(), C.Qt.MouseButton.LeftButton,
        pos=window.settings_search_results.visualItemRect(result).center(),
    )
    Q.qWait(10)
    app.processEvents()
    assert window.settings_tabs.keys.index(window.settings_tabs.current_key()) == 2
    assert window._settings_dirty["ZENODO_ACCESS_TOKEN"] == "unsaved-secret-draft"
    assert "ZENODO_ACCESS_TOKEN" not in window._settings_replacing

    assigned_before = window._selected_llm_roles()
    assert assigned_before["jury1"] == ["mistral:test"]
    for provider, query in (
        ("mistral", "Mistral API"),
        ("groq", "Groq API"),
        ("xai", "Grok xAI API"),
    ):
        window.settings_search.setText(query)
        app.processEvents()
        entries = _settings_search_entries(window, C)
        match = next(
            index for index, entry in enumerate(entries)
            if entry and entry.get("provider_id") == provider
        )
        item = window.settings_search_results.item(match)
        Q.mouseClick(
            window.settings_search_results.viewport(), C.Qt.MouseButton.LeftButton,
            pos=window.settings_search_results.visualItemRect(item).center(),
        )
        app.processEvents()
        assert window._atlante_jury_chooser.current_provider() == provider
        assert window._selected_llm_roles() == assigned_before
        if provider == "xai":
            assert window._secret_editors["XAI_API_KEY"].echoMode() == W.QLineEdit.EchoMode.Password
        window.llm_choice_dialog.reject()
        app.processEvents()


def test_service_groups_render_editors_and_checks_once_in_settings(gui):
    _C, W, _Q, app, make = gui
    names = ["ZENODO_ACCESS_TOKEN", "GOOGLE_BOOKS_API_KEY", "CORE_API_KEY", "ELSEVIER_API_KEY"]
    rows = [{"name": name, "control": "secret", "value": "", "group": "resolution",
             "check_provider": "source-check"} for name in names]
    window = make(settings_loader=lambda: rows, provider_check_callback=lambda *_: {})
    window.navigation.setCurrentRow(3)
    window._select_settings_category(1)
    app.processEvents()
    cards = [card for card in window.settings_content.findChildren(W.QFrame, "settingsSection")
             if card.property("serviceGroup")]
    assert [card.property("serviceGroup") for card in cards] == ["books", "publishers", "aggregators"]
    assert set(window._settings_editors) == set(names)
    assert len(window.settings_content.findChildren(W.QLabel, "serviceGroupIcon")) == 3
    # Grouping does not drop the existing provider check associated with a key.
    assert "source-check" in window._provider_check_controls
    for name in names:
        assert window._settings_editors[name].isVisibleTo(window)
    before = cards[0].findChild(W.QLabel, "serviceGroupIcon").pixmap().toImage()
    window._apply_theme(True)
    after = cards[0].findChild(W.QLabel, "serviceGroupIcon").pixmap().toImage()
    assert before != after


def test_bibliographic_group_icons_render_in_both_theme_colors(gui):
    C, _W, _Q, _app, _make = gui
    from PySide6 import QtGui
    from core.gui.presentation.icons import icon
    from core.gui.settings.services import BIBLIOGRAPHIC_SERVICE_GROUPS

    for _group_id, icon_key, _names in BIBLIOGRAPHIC_SERVICE_GROUPS:
        for color in ("#455374", "#afbfdb"):
            rendered = icon(C, QtGui, icon_key, color, size=24).pixmap(C.QSize(24, 24))
            assert not rendered.isNull()
            image = rendered.toImage()
            assert any(
                image.pixelColor(x, y).name() == color
                for y in range(image.height())
                for x in range(image.width())
            )


def test_guided_search_presets_hide_custom_fields_and_stage_values(gui):
    _C, W, _Q, _app, make = gui
    window = make()
    window.navigation.setCurrentRow(3)
    window._select_settings_category(2)
    _app.processEvents()
    selector = window.findChild(W.QComboBox, "guidedSearchProvider")
    url = window.findChild(W.QLineEdit, "guidedSearchUrl")
    assert not url.isVisible()
    url_help = next(icon for icon in window.findChildren(W.QLabel, "settingHelpIcon")
                    if icon.property("settingName") == "CITATION_VERIFIER_GUIDED_SEARCH_URL")
    query_help = next(icon for icon in window.findChildren(W.QLabel, "settingHelpIcon")
                      if icon.property("settingName") == "CITATION_VERIFIER_GUIDED_SEARCH_QUERY")
    assert not url_help.isVisible() and not query_help.isVisible()
    selector.setCurrentIndex(selector.findData("custom"))
    assert url.isVisible()
    assert url_help.isVisible() and query_help.isVisible()
    assert url.text() == ""
    assert "example.com" in url.placeholderText()
    _Q.keyClicks(url, "https://example.org/search?q={query}")
    selector.setCurrentIndex(1)
    assert "bing.com" in window._settings_dirty["CITATION_VERIFIER_GUIDED_SEARCH_URL"]
    assert not url.isVisible()
    selector.setCurrentIndex(selector.findData("custom"))
    assert url.text() == "https://example.org/search?q={query}"


def test_guided_search_custom_fields_have_clickable_help_controls(gui, monkeypatch):
    C, W, QTest, app, make = gui
    window = make()
    window.resize(1200, 800)
    window.navigation.setCurrentRow(3)
    window._select_settings_category(2)
    for _ in range(6):
        QTest.qWait(30)
    selector = window.findChild(W.QComboBox, "guidedSearchProvider")
    selector.setCurrentIndex(selector.findData("custom"))
    app.processEvents()
    url = window.findChild(W.QLineEdit, "guidedSearchUrl")
    query = window.findChild(W.QLineEdit, "guidedSearchQuery")
    url_help, query_help = (
        next(icon for icon in window.findChildren(W.QLabel, "settingHelpIcon")
             if icon.property("settingName") == name)
        for name in ("CITATION_VERIFIER_GUIDED_SEARCH_URL", "CITATION_VERIFIER_GUIDED_SEARCH_QUERY")
    )
    assert url_help is not None and url_help.isVisible()
    assert query_help is not None and query_help.isVisible()
    assert url.isVisible() and query.isVisible()
    assert not url.toolTip() and not query.toolTip()
    assert "example.com" in url_help.toolTip()
    assert query_help.toolTip()
    centre = lambda widget: widget.mapTo(window, widget.rect().center()).y()
    assert abs(centre(url_help) - centre(url)) <= 4
    assert abs(centre(query_help) - centre(query)) <= 4
    shown = []
    monkeypatch.setattr(W.QToolTip, "showText", lambda *args: shown.append(args[1]))
    QTest.mouseClick(url_help, C.Qt.MouseButton.LeftButton)
    QTest.mouseClick(query_help, C.Qt.MouseButton.LeftButton)
    assert shown == [url_help.toolTip(), query_help.toolTip()]


def test_email_validation_rejects_invalid_value_before_saving(gui, monkeypatch):
    _C, W, _Q, _app, make = gui
    saved, warnings = [], []
    window = make(settings_saver=lambda values: saved.append(values))
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *_: warnings.append(True))
    window._stage_setting("CITATION_VERIFIER_MAILTO", "invalid\n@example.com")
    assert window._save_settings() is False
    assert not saved and warnings


def test_optional_contact_can_be_declined_permanently_without_saving_email(gui):
    C, W, _Q, _app, make = gui
    from core.gui.settings.services import ask_contact
    from core.gui.desktop import load_translations
    window = make()
    saved = []
    def decline():
        dialog = W.QApplication.activeModalWidget()
        next(button for button in dialog.findChildren(W.QPushButton) if button.text() == "No, do not ask again").click()
    C.QTimer.singleShot(0, decline)
    assert ask_contact(window, C, W, load_translations("en"), lambda values: saved.append(values))
    assert not saved
    assert C.QSettings().value("source_contact_suppressed", False, type=bool)


def test_startup_prompts_for_missing_email_without_selected_manuscript(gui, monkeypatch):
    C, W, _Q, app, make = gui
    from core.gui.desktop import load_translations

    loader_calls = []
    window = make(
        source_contact_loader=lambda: loader_calls.append(True) or {
            "has_mail": False,
            "has_keys": True,
        },
        settings_saver=lambda _values: None,
    )
    assert not getattr(window, "_paper_path", "")
    startup_order = []
    monkeypatch.setattr(
        window, "_finish_library_startup", lambda: startup_order.append("library")
    )
    observed = {}

    def inspect_prompt():
        dialog = app.activeModalWidget()
        observed["window_visible"] = window.isVisible()
        observed["dialog_visible"] = dialog is not None and dialog.isVisible()
        observed["email_field"] = (
            dialog.findChild(W.QLineEdit, "sourceContactEmail")
            if dialog is not None else None
        ) is not None
        observed["loader_called"] = len(loader_calls) == 1
        if dialog is not None:
            next(
                button for button in dialog.findChildren(W.QPushButton)
                if button.text() == load_translations("en")["source_contact_never"]
            ).click()

    C.QTimer.singleShot(0, inspect_prompt)
    window._finish_startup()

    assert startup_order == ["library"]
    assert observed == {
        "window_visible": True,
        "dialog_visible": True,
        "email_field": True,
        "loader_called": True,
    }
    assert C.QSettings("Callimachus", "Callimachus").value(
        "source_contact_suppressed", False, type=bool
    )


@pytest.mark.parametrize(("has_mail", "suppressed"), [(True, False), (False, True)])
def test_startup_skips_email_prompt_when_configured_or_suppressed(
    gui, monkeypatch, has_mail, suppressed,
):
    C, W, _Q, app, make = gui
    loader_calls = []
    window = make(
        source_contact_loader=lambda: loader_calls.append(True) or {
            "has_mail": has_mail,
            "has_keys": False,
        },
        settings_saver=lambda _values: None,
    )
    monkeypatch.setattr(window, "_finish_library_startup", lambda: None)
    settings = C.QSettings("Callimachus", "Callimachus")
    settings.setValue("source_contact_suppressed", suppressed)
    observed = {}

    def inspect_prompt():
        dialog = app.activeModalWidget()
        observed["dialog_opened"] = dialog is not None and dialog.isVisible()
        if observed["dialog_opened"]:
            dialog.reject()

    C.QTimer.singleShot(0, inspect_prompt)
    window._finish_startup()
    app.processEvents()

    assert observed["dialog_opened"] is False
    assert loader_calls == ([] if suppressed else [True])


def _inspect_contact(C, app, callback):
    failures = []
    def inspect():
        dialog = app.activeModalWidget()
        try:
            callback(dialog)
        except BaseException as error:
            failures.append(error)
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.reject()
    C.QTimer.singleShot(0, inspect)
    return failures


@pytest.mark.parametrize("font_size,dark", [(16, False), (18, False), (24, True)])
@pytest.mark.parametrize("language", ["en", "it"])
def test_optional_contact_dialog_fits_compact_window_and_keeps_full_text_reachable(gui, font_size, dark, language):
    C, W, _Q, app, make = gui
    from core.gui.desktop import load_translations
    from core.gui.settings.services import ask_contact

    window = make()
    window.resize(840, 450)
    window._font_size = font_size
    window._apply_theme(dark)
    app.processEvents()
    observed = {}
    text = load_translations(language)

    def inspect_and_decline(dialog):
        explanation = dialog.findChild(W.QLabel, "sourceContactExplanation")
        scroll = dialog.findChild(W.QScrollArea, "sourceContactScroll")
        actions_widget = dialog.findChild(W.QWidget, "sourceContactActionsWidget")
        buttons = {
            button.text(): button
            for button in dialog.findChildren(W.QPushButton)
        }
        dialog_rect = C.QRect(dialog.mapTo(window, C.QPoint()), dialog.size())
        observed["dialog_inside_parent"] = window.rect().contains(dialog_rect)
        footer_rect = C.QRect(actions_widget.mapTo(dialog, C.QPoint()), actions_widget.size())
        scroll_rect = C.QRect(scroll.mapTo(dialog, C.QPoint()), scroll.size())
        button_rects = [
            C.QRect(button.mapTo(dialog, C.QPoint()), button.size())
            for button in buttons.values()
        ]
        observed["actions_in_footer"] = not scroll.widget().isAncestorOf(actions_widget)
        observed["footer_separate_from_scroll"] = not footer_rect.intersects(scroll_rect)
        observed["all_actions_inside_footer"] = all(
            footer_rect.contains(rect) and dialog.rect().contains(rect)
            and button.isVisibleTo(dialog)
            for button, rect in zip(buttons.values(), button_rects)
        )
        observed["explanation_text"] = explanation.text()
        observed["explanation_height"] = explanation.height()
        observed["explanation_height_for_width"] = explanation.heightForWidth(explanation.width())
        observed["scroll_viewport_height"] = scroll.viewport().height()
        scroll_bar = scroll.verticalScrollBar()
        explanation_content_rect = C.QRect(
            explanation.mapTo(scroll.widget(), C.QPoint()), explanation.size()
        )
        line_height = min(explanation.fontMetrics().lineSpacing(), explanation.height())
        scroll_bar.setValue(scroll_bar.minimum())
        app.processEvents()
        observed["scroll_top_reached"] = scroll_bar.value() == scroll_bar.minimum()
        first_line_value = max(
            scroll_bar.minimum(),
            min(scroll_bar.maximum(), explanation_content_rect.top()),
        )
        scroll_bar.setValue(first_line_value)
        app.processEvents()
        explanation_rect = C.QRect(
            explanation.mapTo(scroll.viewport(), C.QPoint()), explanation.size()
        )
        first_line = C.QRect(
            explanation_rect.left(), explanation_rect.top(), explanation_rect.width(),
            line_height,
        )
        observed["explanation_start_reachable"] = scroll.viewport().rect().contains(first_line)
        last_line_value = max(
            scroll_bar.minimum(),
            min(
                scroll_bar.maximum(),
                explanation_content_rect.bottom() - scroll.viewport().height() + 1,
            ),
        )
        scroll_bar.setValue(last_line_value)
        app.processEvents()
        explanation_rect = C.QRect(
            explanation.mapTo(scroll.viewport(), C.QPoint()), explanation.size()
        )
        last_line = C.QRect(
            explanation_rect.left(), explanation_rect.bottom() - line_height + 1,
            explanation_rect.width(), line_height,
        )
        observed["explanation_end_reachable"] = scroll.viewport().rect().contains(last_line)
        observed["only_outer_scroll"] = dialog.findChildren(W.QScrollArea) == [scroll]
        observed["geometry"] = {
            "dialog": dialog.size().toTuple(),
            "viewport": scroll.viewport().size().toTuple(),
            "content": scroll.widget().size().toTuple(),
            "footer": actions_widget.geometry().getRect(),
            "buttons": [(button.text(), button.geometry().getRect()) for button in buttons.values()],
        }
        email = dialog.findChild(W.QLineEdit, "sourceContactEmail")
        observed["email_reachable"] = _scroll_widget_fully_into_view(
            C, app, scroll, email
        )
        email.setText("invalid")
        buttons[text["source_contact_save"]].click()
        app.processEvents()
        error = dialog.findChild(W.QLabel, "errorText")
        observed["invalid_error_visible"] = error.isVisibleTo(dialog)
        observed["invalid_error_text"] = error.text()
        scroll.ensureWidgetVisible(error, 0, 0)
        app.processEvents()
        observed["scroll_bottom_reached"] = (
            scroll.verticalScrollBar().value() == scroll.verticalScrollBar().maximum()
        )
        observed["whole_error_visible"] = scroll.viewport().rect().contains(
            C.QRect(error.mapTo(scroll.viewport(), C.QPoint()), error.size()))
        footer_rect = C.QRect(actions_widget.mapTo(dialog, C.QPoint()), actions_widget.size())
        scroll_rect = C.QRect(scroll.mapTo(dialog, C.QPoint()), scroll.size())
        observed["footer_stays_visible_after_error"] = (
            not scroll.widget().isAncestorOf(actions_widget)
            and not footer_rect.intersects(scroll_rect)
            and all(
                footer_rect.contains(C.QRect(button.mapTo(dialog, C.QPoint()), button.size()))
                and dialog.rect().contains(C.QRect(button.mapTo(dialog, C.QPoint()), button.size()))
                and button.isVisibleTo(dialog)
                for button in buttons.values()
            )
        )
        buttons[text["source_contact_skip"]].click()

    failures = _inspect_contact(C, app, inspect_and_decline)
    accepted = ask_contact(window, C, W, text, lambda _values: None)
    assert not failures, failures
    assert accepted
    assert observed["dialog_inside_parent"]
    assert observed["actions_in_footer"]
    assert observed["footer_separate_from_scroll"]
    assert observed["all_actions_inside_footer"], observed["geometry"]
    assert observed["explanation_text"] == text["source_contact_explanation"]
    assert observed["scroll_viewport_height"] > 0
    assert observed["explanation_height"] >= observed["explanation_height_for_width"]
    assert observed["scroll_top_reached"]
    assert observed["explanation_start_reachable"], observed["geometry"]
    assert observed["explanation_end_reachable"], observed["geometry"]
    assert observed["only_outer_scroll"]
    assert observed["email_reachable"], observed["geometry"]
    assert observed["invalid_error_visible"]
    assert observed["invalid_error_text"] == text["source_contact_invalid"]
    assert observed["scroll_bottom_reached"]
    assert observed["whole_error_visible"]
    assert observed["footer_stays_visible_after_error"]


@pytest.mark.parametrize("language", ["en", "it"])
@pytest.mark.parametrize("font_size,dark", [(18, False), (24, True)])
def test_optional_contact_actions_reflow_from_actual_localized_sizes(gui, monkeypatch, language, font_size, dark):
    C, W, Q, app, make = gui
    from core.gui.desktop import load_translations
    from core.gui.settings.services import ask_contact

    window = make()
    window.resize(1200, 800)
    window._font_size = font_size
    window._apply_theme(dark)
    app.processEvents()
    # The offscreen plugin defaults to an 800px display; this case qualifies
    # a wide window on a normal desktop-sized available screen.
    from types import SimpleNamespace
    monkeypatch.setattr(window, "screen", lambda: SimpleNamespace(
        availableGeometry=lambda: C.QRect(0, 0, 1920, 1080)))
    text = load_translations(language)
    observed = []
    def inspect(dialog):
        scroll = dialog.findChild(W.QScrollArea, "sourceContactScroll")
        explanation = dialog.findChild(W.QLabel, "sourceContactExplanation")
        actions = dialog.findChild(W.QBoxLayout, "sourceContactActions")
        buttons = [next(button for button in dialog.findChildren(W.QPushButton)
                        if button.text() == text[key]) for key in
                   ("source_contact_save", "source_contact_skip", "source_contact_never")]
        actions_widget = dialog.findChild(W.QWidget, "sourceContactActionsWidget")
        initial = dialog.size()
        def record(inline):
            app.processEvents();Q.qWait(10)
            positions = [button.mapTo(dialog, C.QPoint()) for button in buttons]
            observed.append((actions.direction(), inline))
            assert explanation.height() >= explanation.heightForWidth(explanation.width())
            assert all(button.width() >= button.sizeHint().width() for button in buttons)
            assert window.rect().contains(C.QRect(dialog.mapTo(window, C.QPoint()), dialog.size()))
            if inline:
                assert max(point.y() for point in positions) - min(point.y() for point in positions) <= 2
                assert all(positions[index].x() + buttons[index].width() <= positions[index + 1].x()
                           for index in (0, 1))
                assert scroll.verticalScrollBar().maximum() == 0
            else:
                assert positions[0].y() < positions[1].y() < positions[2].y()
        record(True)
        margins = actions.contentsMargins()
        padding = dialog.width() - actions_widget.width() + margins.left() + margins.right()
        narrow = max(button.sizeHint().width() for button in buttons) + padding
        dialog.resize(narrow, initial.height())
        record(False)
        dialog.resize(initial)
        record(True)
        buttons[1].click()
    failures = _inspect_contact(C, app, inspect)
    accepted = ask_contact(window, C, W, text, lambda _values: None)
    assert not failures, failures
    assert accepted
    assert observed == [(W.QBoxLayout.Direction.LeftToRight, True),
                        (W.QBoxLayout.Direction.TopToBottom, False),
                        (W.QBoxLayout.Direction.LeftToRight, True)]


def test_optional_contact_tiny_height_scrolls_whole_page_and_reaches_every_action(gui):
    C, W, Q, app, make = gui
    from core.gui.desktop import load_translations
    from core.gui.settings.services import ask_contact

    window = make()
    window.resize(840, 450)
    window._font_size = 18
    window._apply_theme(True)
    app.processEvents()
    checked = []
    text = load_translations("en")
    def inspect(dialog):
        scroll = dialog.findChild(W.QScrollArea, "sourceContactScroll")
        actions_widget = dialog.findChild(W.QWidget, "sourceContactActionsWidget")
        normal_size = dialog.size()
        dialog.resize(dialog.width(), 140)
        app.processEvents();Q.qWait(10)
        explanation = dialog.findChild(W.QLabel, "sourceContactExplanation")
        assert dialog.findChildren(W.QScrollArea) == [scroll]
        assert scroll.widget().isAncestorOf(actions_widget)
        assert scroll.widget().isAncestorOf(explanation)
        assert explanation.height() >= explanation.heightForWidth(explanation.width())
        assert scroll.verticalScrollBar().maximum() > 0
        email = dialog.findChild(W.QLineEdit, "sourceContactEmail")
        assert _scroll_widget_fully_into_view(C, app, scroll, email)
        buttons = dialog.findChildren(W.QPushButton)
        buttons_by_text = {button.text(): button for button in buttons}
        for button in buttons:
            assert scroll.widget().isAncestorOf(button)
            scroll.ensureWidgetVisible(button, 0, 0)
            button.setFocus();app.processEvents()
            assert scroll.viewport().rect().contains(
                C.QRect(button.mapTo(scroll.viewport(), C.QPoint()), button.size()))
            assert button.hasFocus()
            checked.append(button.text())
        dialog.resize(normal_size)
        app.processEvents();Q.qWait(10)
        assert not scroll.widget().isAncestorOf(actions_widget)
        assert not C.QRect(scroll.mapTo(dialog, C.QPoint()), scroll.size()).intersects(
            C.QRect(actions_widget.mapTo(dialog, C.QPoint()), actions_widget.size()))
        for button in buttons:
            button_rect = C.QRect(button.mapTo(dialog, C.QPoint()), button.size())
            assert dialog.rect().contains(button_rect)
            assert button.isVisibleTo(dialog)
        buttons_by_text[text["source_contact_skip"]].click()
    failures = _inspect_contact(C, app, inspect)
    accepted = ask_contact(window, C, W, text, lambda _values: None)
    assert not failures, failures
    assert accepted
    assert len(checked) == 3
    assert not C.QSettings().value("source_contact_suppressed", False, type=bool)


@pytest.mark.parametrize("save_fails", [False, True])
def test_optional_contact_save_keeps_trimmed_email_and_handles_failure(gui, save_fails):
    C, W, _Q, app, make = gui
    from core.gui.desktop import load_translations
    from core.gui.settings.services import ask_contact

    text = load_translations("en")
    saved, errors = [], []
    def save(values):
        saved.append(values)
        if save_fails and len(saved) == 1:
            raise OSError("synthetic save failure")
    window = make()
    window.resize(840, 450)
    window._font_size = 24
    window._apply_theme(True)
    app.processEvents()
    def submit(dialog):
        email = dialog.findChild(W.QLineEdit, "sourceContactEmail")
        scroll = dialog.findChild(W.QScrollArea, "sourceContactScroll")
        assert _scroll_widget_fully_into_view(C, app, scroll, email)
        email.setText(" reader@example.invalid ")
        button = next(button for button in dialog.findChildren(W.QPushButton)
                      if button.text() == text["source_contact_save"])
        button.click()
        if save_fails:
            app.processEvents()
            error = dialog.findChild(W.QLabel, "errorText")
            errors.append(error.text())
            assert error.isVisibleTo(dialog)
            scroll = dialog.findChild(W.QScrollArea, "sourceContactScroll")
            actions_widget = dialog.findChild(W.QWidget, "sourceContactActionsWidget")
            footer_rect = C.QRect(actions_widget.mapTo(dialog, C.QPoint()), actions_widget.size())
            scroll_rect = C.QRect(scroll.mapTo(dialog, C.QPoint()), scroll.size())
            assert not scroll.widget().isAncestorOf(actions_widget)
            assert not footer_rect.intersects(scroll_rect)
            for action in dialog.findChildren(W.QPushButton):
                action_rect = C.QRect(action.mapTo(dialog, C.QPoint()), action.size())
                assert footer_rect.contains(action_rect)
                assert dialog.rect().contains(action_rect)
                assert action.isVisibleTo(dialog)
            button.click()
    failures = _inspect_contact(C, app, submit)
    accepted = ask_contact(window, C, W, text, save)
    assert not failures, failures
    assert accepted
    assert saved == [{"CITATION_VERIFIER_MAILTO": "reader@example.invalid"}] * (2 if save_fails else 1)
    assert errors == ([text["source_contact_save_failed"]] if save_fails else [])


@pytest.mark.parametrize("action", ["export", "import", "reset"])
def test_settings_operation_dialogs_require_explicit_confirmation(gui, action):
    C, W, _Q, _app, make = gui
    from core.gui.settings.transfer import options
    from core.gui.desktop import load_translations
    window = make()
    def reject():
        W.QApplication.activeModalWidget().reject()
    C.QTimer.singleShot(0, reject)
    assert options(window, W, load_translations("en"), action) is None


@pytest.mark.parametrize("language", ["en", "it"])
def test_export_encryption_requires_six_characters_and_matching_confirmation(gui, language):
    C, W, _Q, _app, make = gui
    from core.gui.settings.transfer import options
    from core.gui.desktop import load_translations
    window = make()
    password_editors = []
    def accept():
        dialog = W.QApplication.activeModalWidget()
        try:
            assert dialog.findChild(W.QCheckBox, "encryptSettings").isChecked()
            password = dialog.findChild(W.QLineEdit, "settingsPassword")
            repeat = dialog.findChild(W.QLineEdit, "settingsPasswordRepeat")
            password_editors.extend((password, repeat))
            button = dialog.findChild(W.QPushButton, "primaryButton")
            password.setText("abcde")
            repeat.setText("abcde")
            button.click()
            error = dialog.findChild(W.QLabel, "errorText")
            assert "6" in error.text()
            assert dialog.isVisible()
            error.clear()
            password.setText("abcdef")
            repeat.setText("abcdeg")
            button.click()
            assert error.text() and dialog.isVisible()
            repeat.setText("abcdef")
            button.click()
        finally:
            if dialog.isVisible():
                dialog.reject()
    C.QTimer.singleShot(0, accept)
    assert options(window, W, load_translations(language), "export") == {"password": "abcdef"}
    assert all(not editor.text() for editor in password_editors)


def test_reset_clears_live_jury_choices_and_applies_preferences_in_background(gui, monkeypatch):
    C, W, Q, app, make = gui
    from core.app.settings.preferences import default_preferences
    import core.gui.settings.transfer as forms
    monkeypatch.setattr(forms, "options", lambda *_args: {"keep_api_keys": False})
    C.QSettings().setValue("llm_role_selection", '{"jury1":["openai:test"],"jury2":["openai:test"]}')
    calls = []
    def transfer(action, payload):
        calls.append((action, payload))
        return {"ok": True, "action": action, "preferences": default_preferences(), "environment_names": ["OPENAI_API_KEY"]}
    window = make(settings_transfer_callback=transfer, verify_candidates_loader=lambda: [{"provider": "openai", "selector": "openai:test", "label": "Test"}])
    assert window._selected_llm_roles()["jury1"] == ["openai:test"]
    window._transfer_settings("reset")
    assert not window.centralWidget().isEnabled()
    for _ in range(100):
        Q.qWait(10)
        if "settings_transfer" not in window._loading_kinds:
            break
    assert calls == [("reset", {"keep_api_keys": False})]
    assert window.centralWidget().isEnabled()
    assert window._selected_llm_roles() == {"jury1": [], "jury2": []}
    assert window._settings_environment_names == {"OPENAI_API_KEY"}
    assert not window._console_enabled and not window._dark


@pytest.mark.parametrize(("action", "kept"), [("import", True), ("reset", False)])
def test_import_keeps_the_consents_and_choices_of_this_computer(gui, action, kept):
    C, _W, _Q, _app, make = gui
    from core.app.settings.preferences import default_preferences

    local = {"network_permissions": '["example"]', "ai_summary_selector": "openai:test"}
    settings = C.QSettings("Callimachus", "Callimachus")
    for key, value in local.items():
        settings.setValue(key, value)
    window = make()

    window._apply_transferred_preferences(
        {**default_preferences(), "font_size": 18}, reset=action == "reset",
    )

    settings = C.QSettings("Callimachus", "Callimachus")
    assert int(settings.value("font_size")) == 18
    assert {key: settings.value(key) for key in local} == (
        local if kept else dict.fromkeys(local)
    )


def test_reset_forgets_the_consents_and_summary_choice_held_by_the_window(gui):
    C, _W, _Q, _app, make = gui
    from core.app.settings.preferences import default_preferences

    settings = C.QSettings("Callimachus", "Callimachus")
    settings.setValue("ai_summary_enabled", True)
    settings.setValue("ai_summary_selector", "openai:test")
    window = make()
    scope = {
        "origin": "https://example.org:443", "connection_host": "example.org",
        "connection_port": 443, "addresses": ["198.51.100.7"], "via_proxy": False,
    }
    assert window._get_network_permissions_store().decide(scope, "always")
    assert window._get_network_permissions_store().decide(
        {**scope, "addresses": ["198.51.100.8"]}, "session",
    )
    assert len(window._get_network_permissions_store().entries()) == 2
    assert window.ai_summary_enabled.isChecked()

    window._apply_transferred_preferences(default_preferences(), reset=True)

    # A grant still held in memory would be written back with the next one.
    assert window._get_network_permissions_store().entries() == []
    assert not window.ai_summary_enabled.isChecked()
    assert window._ai_summary_selector == ""
    saved = C.QSettings("Callimachus", "Callimachus")
    assert saved.value("ai_summary_enabled") is None
    assert not saved.value("ai_summary_selector")


def test_import_drops_the_unsaved_marker_of_the_replaced_jury_selection(gui):
    C, _W, _Q, _app, make = gui
    from core.app.settings.preferences import default_preferences

    C.QSettings("Callimachus", "Callimachus").setValue(
        "llm_role_unsaved_overlay", '["openai:test"]',
    )
    window = make()

    window._apply_transferred_preferences(default_preferences(), reset=False)

    assert window._unsaved_llm_overlay_selectors() == set()


@pytest.mark.parametrize(("language", "words"), [
    ("en", ("network permissions", "AI summary")),
    ("it", ("permessi di rete", "sintesi AI")),
])
def test_reset_confirmation_names_the_consents_it_removes(language, words):
    from core.gui.desktop import load_translations

    note = load_translations(language)["settings_reset_note"]
    assert all(word in note for word in words)


def test_provider_check_controls_say_that_a_check_saves(gui, monkeypatch):
    _C, W, _Q, _app, make = gui
    from core.gui.desktop import load_translations

    tip = load_translations("en")["provider_check_saves_tip"]
    window = make(provider_check_callback=lambda _provider, _updates: {})
    parent = W.QWidget(window)
    window._add_provider_check_control(W.QFormLayout(parent), parent, "openai")
    assert window._provider_check_controls["openai"][0].toolTip() == tip
    monkeypatch.setattr(window, "_jury_picker_provider", lambda: "openai")
    window._refresh_jury_picker_check()
    assert window.llm_picker_check.toolTip() == tip
    # Listing a command-line model list saves nothing.
    monkeypatch.setattr(window, "_jury_picker_provider", lambda: "codex_cli")
    window._refresh_jury_picker_check()
    assert window.llm_picker_check.toolTip() == ""


def _open_summary_chooser(C, app, make, **callbacks):
    settings = C.QSettings("Callimachus", "Callimachus")
    settings.setValue("ai_summary_enabled", True)
    settings.setValue("ai_summary_selector", "openai:test")
    settings.setValue("llm_role_selection", '{"jury1":["openai:test"],"jury2":["openai:test"]}')
    settings.sync()
    window = make(verify_candidates_loader=lambda: [
        {"provider": "openai", "selector": "openai:test", "label": "Test"},
    ], **callbacks)
    window._show_jury_models("jury1", summary_mode=True)
    app.processEvents()
    assert window.llm_choice_dialog.isVisible()
    return window


def _wait_for_load(Q, window, kind):
    for _ in range(300):
        Q.qWait(10)
        if kind not in window._loading_kinds:
            return
    raise AssertionError(kind + " did not finish")


@pytest.mark.parametrize("reset", [True, False])
def test_an_open_jury_chooser_cannot_undo_applied_settings(gui, reset):
    C, _W, _Q, app, make = gui
    from core.app.settings.preferences import default_preferences

    window = _open_summary_chooser(C, app, make)
    values = default_preferences()
    if not reset:
        values["llm_role_selection"] = '{"jury1":["openai:other"],"jury2":[]}'

    window._apply_transferred_preferences(values, reset=reset)
    app.processEvents()

    assert not window.llm_choice_dialog.isVisible()
    window._atlante_jury_chooser._session_ctl.cancel()
    app.processEvents()
    saved = C.QSettings("Callimachus", "Callimachus")
    import json
    expected = values["llm_role_selection"]
    assert json.loads(saved.value("llm_role_selection")) == (
        json.loads(expected) if isinstance(expected, str) else expected
    )
    if reset:
        assert saved.value("ai_summary_enabled") is None
        assert not saved.value("ai_summary_selector")
        assert not window.ai_summary_enabled.isChecked()


def test_a_failed_transfer_leaves_the_jury_chooser_as_it_was(gui, monkeypatch):
    C, W, Q, app, make = gui
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *a: None)
    window = _open_summary_chooser(
        C, app, make, settings_transfer_callback=lambda *_a: {"ok": False, "error": "no"},
    )
    snapshot = window._atlante_jury_chooser._session_ctl._snapshot

    window._queue_settings_operation("reset", {})
    _wait_for_load(Q, window, "settings_transfer")

    assert window.llm_choice_dialog.isVisible()
    assert snapshot is not None
    assert window._atlante_jury_chooser._session_ctl._snapshot is snapshot


@pytest.mark.parametrize("action", ["reset", "import"])
def test_preferences_that_cannot_be_written_are_reported(gui, monkeypatch, action):
    C, W, Q, _app, make = gui
    from core.app.settings.preferences import default_preferences
    from core.gui.desktop import load_translations

    text = load_translations("en")
    warnings = []
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    window = make(settings_transfer_callback=lambda name, _payload: {
        "ok": True, "action": name, "preferences": default_preferences(),
        "environment_names": [],
    })
    scope = {
        "origin": "https://example.org:443", "connection_host": "example.org",
        "connection_port": 443, "addresses": ["198.51.100.7"], "via_proxy": False,
    }
    assert window._get_network_permissions_store().decide(scope, "always")
    window._llm_overlay_marker_unwritable = True

    class Unwritable(C.QSettings):
        def clear(self):
            pass

        def status(self):
            return C.QSettings.Status.AccessError

    monkeypatch.setattr(C, "QSettings", Unwritable)
    window._queue_settings_operation(action, {})
    _wait_for_load(Q, window, "settings_transfer")

    assert warnings == [text["settings_transfer_not_saved"]]
    assert text["settings_transfer_done"] not in window.statusBar().currentMessage()
    assert window._llm_overlay_marker_unwritable
    if action == "reset":
        assert window._get_network_permissions_store().entries() == []


def test_a_verified_key_row_says_when_the_click_also_saves(gui):
    _C, W, _Q, _app, make = gui
    import weakref
    from core.gui.desktop import load_translations

    text = load_translations("en")
    window = make(provider_check_callback=lambda _provider, _updates: {})
    window._settings_rows = [
        {"name": "OPENAI_API_KEY", "control": "secret", "check_provider": "openai",
         "value": "", "configured": True},
        {"name": "OPENAI_MODEL", "control": "text", "check_provider": "openai",
         "value": "old", "configured": True},
    ]
    window._settings_initial.update({"OPENAI_API_KEY": "", "OPENAI_MODEL": "old"})
    button, editor = W.QPushButton(window), W.QLineEdit(window)
    editor.setProperty("secretConfigured", True)
    window._api_key_actions["OPENAI_API_KEY"] = (
        weakref.ref(button), weakref.ref(editor), "openai",
    )
    window._provider_check_state["openai"] = {"status": "success"}

    window._stage_setting("OPENAI_MODEL", "new")
    assert button.toolTip() == text["api_key_recheck_saves"]
    window._stage_setting("OPENAI_MODEL", "old")
    assert button.toolTip() == text["api_key_recheck"]


def test_refused_search_keys_read_separately_are_named_together(gui, monkeypatch):
    C, _W, _Q, _app, make = gui
    import codecs
    from core.gui.desktop import load_translations

    text = load_translations("en")
    window = make()
    line = ("[warning] Fetch: {0} rejected the API credential (${1}_API_KEY; HTTP {2}). "
            "Update it.\n")
    chunks = [line.format("Mojeek", "MOJEEK", 403), line.format("Tavily", "TAVILY", 401)]

    class Process:
        def readAllStandardOutput(self):
            return b""

        def readAllStandardError(self):
            return chunks.pop(0).encode()

    window._process = Process()
    window._analysis_stderr_decoder = codecs.getincrementaldecoder("utf-8")()
    window._read_output(stream="stderr")
    window._read_output(stream="stderr")
    assert window.statusBar().currentMessage() == text["search_key_rejected"].format(
        keys="Mojeek (HTTP 403), Tavily (HTTP 401)",
    )

    # A new run starts with no refused key.
    window._process = None
    monkeypatch.setattr(C.QProcess, "start", lambda *a: None)
    window._launch_process(["python", "-c", "pass"])
    chunks.append(line.format("Tavily", "TAVILY", 401))
    started, window._process = window._process, Process()
    window._analysis_stderr_decoder = codecs.getincrementaldecoder("utf-8")()
    window._read_output(stream="stderr")
    assert window.statusBar().currentMessage() == text["search_key_rejected"].format(
        keys="Tavily (HTTP 401)",
    )
    window._process = None
    started.deleteLater()


@pytest.mark.parametrize("action", ["export", "import", "reset"])
def test_settings_success_message_timeout_hides_status_bar_and_restores_space(gui, action):
    from time import monotonic

    _C, _W, Q, app, make = gui
    from core.app.settings.preferences import default_preferences

    calls = []

    def transfer(callback_action, payload):
        calls.append((callback_action, payload))
        return {
            "ok": True,
            "action": callback_action,
            "preferences": default_preferences(),
            "environment_names": [],
        }

    window = make(settings_transfer_callback=transfer)
    central = window.centralWidget()
    baseline_height = central.height()
    status_bar = window.statusBar()

    window._queue_settings_operation(action, {})
    app.processEvents()
    assert status_bar.isVisible()
    assert central.height() < baseline_height

    deadline = monotonic() + 3
    while monotonic() < deadline and (
        not central.isEnabled()
        or "settings_transfer" in window._loading_kinds
        or not status_bar.currentMessage()
    ):
        Q.qWait(10)

    assert calls == [(action, {})]
    assert central.isEnabled()
    assert status_bar.isVisible()
    assert status_bar.currentMessage()
    assert central.height() < baseline_height

    status_bar.showMessage(status_bar.currentMessage(), 80)
    deadline = monotonic() + 3
    while monotonic() < deadline and status_bar.currentMessage():
        Q.qWait(10)
    assert not status_bar.currentMessage()

    deadline = monotonic() + 2
    while monotonic() < deadline and (
        not status_bar.isHidden() or central.height() != baseline_height
    ):
        Q.qWait(10)
    assert status_bar.isHidden()
    assert central.height() == baseline_height




@pytest.mark.parametrize("replacement", [None, "new-key-for-test"])
def test_imported_settings_do_not_inherit_replaced_process_credentials(gui, monkeypatch, tmp_path, replacement):
    _C, _W, _Q, app, make = gui
    monkeypatch.setenv("OPENAI_API_KEY", "old-key-for-test")
    window = make()
    from PySide6 import QtCore
    seen = []
    original = QtCore.QProcess.setProcessEnvironment
    def capture(process, values):
        seen.append(QtCore.QProcessEnvironment(values))
        original(process, values)
    monkeypatch.setattr(QtCore.QProcess, "setProcessEnvironment", capture)
    window._settings_environment_names = {"OPENAI_API_KEY"}
    environment = {} if replacement is None else {"OPENAI_API_KEY": replacement}
    window._launch_process([str(tmp_path / "nonexistent-executable")], environment=environment)
    assert seen
    values = seen[-1]
    assert values.contains("OPENAI_API_KEY") is (replacement is not None)
    if replacement is not None:
        assert values.value("OPENAI_API_KEY") == replacement
    app.processEvents()


@pytest.mark.parametrize("encrypted", [False, True])
def test_import_selects_file_then_inspects_before_requesting_password(gui, monkeypatch, encrypted):
    _C, W, Q, _app, make = gui
    import core.gui.settings.transfer as forms
    order = []
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *_: (order.append("file") or "demo.json", ""))
    def options(*_args, **kwargs):
        order.append(("confirm", kwargs["encrypted"]))
        return None  # cancel must never import or mutate settings
    monkeypatch.setattr(forms, "options", options)
    def transfer(action, payload):
        order.append((action, payload))
        return {"ok": True, "action": "inspect", "encrypted": encrypted}
    window = make(settings_transfer_callback=transfer)
    window._transfer_settings("import")
    for _ in range(100):
        Q.qWait(10)
        if len(order) == 3:
            break
    assert order == ["file", ("inspect", {"path": "demo.json"}), ("confirm", encrypted)]
    assert window.centralWidget().isEnabled()


def test_confirmed_encrypted_import_uses_inspected_path_and_password(gui, monkeypatch):
    _C, W, Q, _app, make = gui
    from core.app.settings.preferences import default_preferences
    import core.gui.settings.transfer as forms
    calls = []
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *_: ("chosen.json", ""))
    monkeypatch.setattr(forms, "options", lambda *_args, **kwargs: {"password": "demo password"} if kwargs == {"encrypted": True} else None)
    def transfer(action, payload):
        calls.append((action, payload))
        return {"ok": True, "action": action, "encrypted": True} if action == "inspect" else {"ok": True, "action": "import", "preferences": default_preferences()}
    window = make(settings_transfer_callback=transfer)
    window._transfer_settings("import")
    for _ in range(100):
        Q.qWait(10)
        if len(calls) == 2 and "settings_transfer" not in window._loading_kinds:
            break
    assert calls == [("inspect", {"path": "chosen.json"}), ("import", {"path": "chosen.json", "password": "demo password"})]
    assert window.centralWidget().isEnabled()


@pytest.mark.parametrize("cancel_file", [False, True])
def test_cancelled_file_or_failed_inspection_does_not_open_import_form(gui, monkeypatch, cancel_file):
    _C, W, Q, _app, make = gui
    import core.gui.settings.transfer as forms
    prompts, errors, calls = [], [], []
    monkeypatch.setattr(W.QFileDialog, "getOpenFileName", lambda *_: ("" if cancel_file else "bad.json", ""))
    monkeypatch.setattr(forms, "options", lambda *_args, **_kwargs: prompts.append(True))
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *_: errors.append(True))
    def transfer(action, payload):
        calls.append(action)
        return {"ok": False, "error": "Invalid backup."}
    window = make(settings_transfer_callback=transfer)
    window._transfer_settings("import")
    for _ in range(100):
        Q.qWait(10)
        if "settings_inspect" not in window._loading_kinds:
            break
    assert not prompts
    assert calls == ([] if cancel_file else ["inspect"])
    assert bool(errors) is not cancel_file
    assert window.centralWidget().isEnabled()


@pytest.mark.parametrize("encrypted", [False, True])
def test_import_dialog_only_has_password_for_encrypted_file(gui, encrypted):
    C, W, _Q, _app, make = gui
    from core.gui.settings.transfer import options
    from core.gui.desktop import load_translations
    window = make()
    observed = []
    def accept():
        dialog = W.QApplication.activeModalWidget()
        editor = dialog.findChild(W.QLineEdit, "settingsPassword")
        observed.append(editor is not None)
        if editor is not None:
            editor.setText("demo password")
        dialog.findChild(W.QPushButton, "dangerButton").click()
    C.QTimer.singleShot(0, accept)
    assert options(window, W, load_translations(), "import", encrypted=encrypted) == {"password": "demo password" if encrypted else None}
    assert observed == [encrypted]


def test_google_key_can_be_checked_after_failed_replacement(gui, monkeypatch):
    _C, W, Q, _app, make = gui
    name = "GOOGLE_BOOKS_API_KEY"
    calls = []
    def check(key, updates):
        assert key == name
        calls.append(updates[name])
        return {"ok": updates[name] == "demo-complete-key", "error": "Invalid API key (401)."}
    window = make(settings_loader=lambda: [{"name": name, "control": "secret", "value": "", "group": "resolution"}], source_service_check_callback=check)
    monkeypatch.setattr(window, "_show_provider_check_warning", lambda *_: None)
    window.navigation.setCurrentRow(3)
    window._select_settings_category(1)
    button_ref, editor_ref, _provider = window._api_key_actions[name]
    button, editor = button_ref(), editor_ref()
    for value, status in (("demo-complete-key", "success"), ("demo", "error"), ("demo-complete-key", "success")):
        editor.selectAll()
        Q.keyClicks(editor, value)
        assert button.text() == "Check"
        button.click()
        for _ in range(100):
            Q.qWait(10)
            if button.property("checkStatus") == status:
                break
        assert button.property("checkStatus") == status
    assert calls == ["demo-complete-key", "demo", "demo-complete-key"]
    assert button.text() == "" and button.toolTip() == "Key verified. Click to check it again."
    assert button._key_row["chip"]._label.text() == "Verified"


def test_new_dropdown_popups_follow_current_theme(gui):
    C, W, _Q, app, make = gui
    from PySide6 import QtGui
    window = make()
    for dark, expected in ((False, "#ffffff"), (True, "#101722")):
        window._apply_theme(dark)
        window.navigation.setCurrentRow(3)
        window._select_settings_category(2)
        app.processEvents()
        for name in ("guidedSearchProvider",):
            combo = window.findChildren(W.QComboBox, name)[-1]
            assert combo.view().palette().color(QtGui.QPalette.ColorRole.Base).name() == expected
            combo.showPopup()
            app.processEvents()
            assert combo.view().window().palette().color(QtGui.QPalette.ColorRole.Base).name() == expected
            combo.hidePopup()


@pytest.mark.parametrize(("dark", "surface"), [(False, "#ffffff"), (True, "#182330")])
def test_settings_line_edit_context_menu_paints_opaque_theme_surface(gui, dark, surface):
    C, W, _Q, app, make = gui
    from PySide6 import QtGui

    window = make(language="en")
    window._apply_theme(dark)
    window.navigation.setCurrentRow(3)
    window._select_settings_category(0)
    app.processEvents()
    editor = window._settings_editors["CITATION_VERIFIER_MAILTO"]

    # Put a contrasting widget behind the popup so a transparent menu cannot
    # pass by exposing the settings card's matching background.
    witness = W.QWidget(window)
    witness.setAttribute(C.Qt.WidgetAttribute.WA_StyledBackground, True)
    witness.setStyleSheet("background-color: #ff00ff;")
    witness.setGeometry(20, 20, 120, 60)
    witness.show()
    app.processEvents()
    assert witness.grab().toImage().pixelColor(10, 10) == QtGui.QColor("#ff00ff")

    menu = editor.createStandardContextMenu()
    menu.popup(witness.mapToGlobal(C.QPoint(0, 0)))
    app.processEvents()
    image = menu.grab().toImage()
    rendered_surface = image.pixelColor(10, 3)
    menu.hide()

    assert image.width() > 10 and image.height() > 3
    assert rendered_surface == QtGui.QColor(surface)


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("language,keep_label", [("en", "Keep editing"), ("it", "Continua a modificare")])
def test_unsaved_settings_confirmation_marks_discard_destructive(gui, dark, language, keep_label):
    C, W, QTest, app, make = gui
    window = make(language=language)
    window._apply_theme(dark)
    app.processEvents()

    def red_coverage(button):
        image = button.grab().toImage()
        pixels = [
            image.pixelColor(x, y)
            for x in range(4, image.width() - 4)
            for y in range(3, image.height() - 3)
        ]
        return sum(
            color.red() > 90
            and color.red() > color.green() * 1.3
            and color.red() > color.blue() * 1.3
            for color in pixels
        ) / len(pixels)

    expected = {"save": "save", "discard": "discard", "cancel": "cancel", "escape": "cancel"}
    for choice, result in expected.items():
        observed = {}

        def answer_prompt(choice=choice):
            prompt = app.activeModalWidget()
            if not isinstance(prompt, W.QMessageBox):
                observed["error"] = "settings confirmation was not the active modal"
                return
            buttons = {}
            by_name = {
                "primaryButton": "save", "dangerButton": "discard",
                "settingsKeepEditing": "cancel",
            }
            for button in prompt.buttons():
                if button.objectName() in by_name:
                    buttons[by_name[button.objectName()]] = button
            try:
                if set(buttons) != {"save", "discard", "cancel"}:
                    observed["error"] = "confirmation choices were not available"
                else:
                    assert buttons["save"].objectName() == "primaryButton"
                    positions = [
                        buttons[name].mapTo(prompt, C.QPoint()).x()
                        for name in ("discard", "cancel", "save")
                    ]
                    assert positions == sorted(positions), "order: discard, keep, save"
                    assert buttons["cancel"].text() == keep_label
                    assert prompt.defaultButton() is buttons["cancel"]
                    assert prompt.escapeButton() is buttons["cancel"]
                    observed["red_coverage"] = {
                        name: red_coverage(button)
                        for name, button in buttons.items()
                    }
                if choice == "escape":
                    QTest.keyClick(prompt, C.Qt.Key.Key_Escape)
                elif choice in buttons:
                    QTest.mouseClick(buttons[choice], C.Qt.MouseButton.LeftButton)
                else:
                    prompt.reject()
            except Exception as exc:
                observed["error"] = repr(exc)
                prompt.reject()

        C.QTimer.singleShot(0, answer_prompt)
        # A missed timer/modal interaction should fail promptly instead of
        # leaving QMessageBox.exec() blocked indefinitely.
        watchdog = C.QTimer(window)
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(
            lambda: app.activeModalWidget().reject()
            if isinstance(app.activeModalWidget(), W.QMessageBox) else None,
        )
        watchdog.start(2000)
        assert window._confirm_settings_changes() == result
        watchdog.stop()
        assert "error" not in observed, observed.get("error")
        coverage = observed["red_coverage"]
        assert coverage["discard"] > 0.35
        assert coverage["save"] < 0.08
        assert coverage["cancel"] < 0.08


def test_save_bar_appears_only_with_changes_and_stays_at_bottom(gui):
    C, W, Q, app, make = gui
    name = "CITATION_VERIFIER_MAILTO"
    window = make(
        language="en",
        settings_loader=lambda: [{"name": name, "control": "text", "value": "", "group": "general"}],
    )
    window.resize(1100, 700)
    window.navigation.setCurrentRow(3)
    app.processEvents()
    bar = window.findChild(W.QFrame, "settingsSaveBar")
    assert bar is window._settings_footer and bar.isHidden()
    window._stage_setting(name, "me@example.test")
    app.processEvents()
    assert not bar.isHidden()
    assert window.settings_unsaved_label.text() == "1 unsaved change"
    assert window.settings_discard_button.text() == "Discard"
    assert window.settings_save_button.text() == "Save"
    window._stage_setting("OTHER_SETTING", "x")
    assert window.settings_unsaved_label.text() == "2 unsaved changes"
    before = window.settings_save_button.mapTo(window, C.QPoint(0, 0))
    scroll = window.settings_scroll
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
    app.processEvents()
    assert window.settings_save_button.mapTo(window, C.QPoint(0, 0)) == before
    assert scroll.geometry().bottom() + 1 == bar.geometry().top()
    window.settings_discard_button.click()
    app.processEvents()
    assert bar.isHidden() and not window._settings_dirty


@pytest.mark.parametrize("answer, started", [(False, True), (True, True), (True, False)])
def test_language_change_offers_restart_and_keeps_window_on_launch_failure(gui, monkeypatch, answer, started):
    C, W, _Q, app, make = gui
    saved, launches, errors = [], [], []
    monkeypatch.setattr(W.QMessageBox, "question", lambda *_: W.QMessageBox.StandardButton.Yes if answer else W.QMessageBox.StandardButton.No)
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *_: errors.append(True))
    monkeypatch.setattr(C.QProcess, "startDetached", lambda *args: (launches.append(args) or (started, 123)))
    window = make(language="en", preference_saver=saved.append)
    window.navigation.setCurrentRow(3)
    selector = window.findChild(W.QComboBox, "applicationLanguage")
    selector.setCurrentIndex(selector.findData("it"))
    app.processEvents()
    assert saved == ["it"]
    assert bool(launches) == answer
    if launches:
        assert launches[0][1][-3:] == ["app", "--language", "it"]
    assert window.isVisible() == (not answer or not started)
    assert bool(errors) == (answer and not started)
    if not answer:
        window._select_settings_category(1)
        window._select_settings_category(0)
        app.processEvents()
        assert window.findChildren(W.QComboBox, "applicationLanguage")[-1].currentData() == "it"


def test_language_restart_respects_busy_run_and_is_not_armed_for_later(gui, monkeypatch):
    C, W, _Q, _app, make = gui
    monkeypatch.setattr(W.QMessageBox, "question", lambda *_: W.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *_: None)
    launches = []
    monkeypatch.setattr(C.QProcess, "startDetached", lambda *args: launches.append(args))
    window = make(language="en", preference_saver=lambda *_: None)
    window._process = object()
    window._change_language("it")
    assert window.isVisible() and not launches
    assert window._restart_language is None
    window._process = None

@pytest.mark.parametrize("decision", ["save", "discard"])
def test_language_restart_resolves_staged_settings_before_launch(gui, monkeypatch, decision):
    C, W, _Q, app, make = gui
    events = []
    monkeypatch.setattr(W.QMessageBox, "question", lambda *_: W.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *_: None)
    window = make(settings_saver=lambda values: events.append(("save", dict(values))))
    window._stage_setting("CITATION_VERIFIER_MAILTO", "reader@example.org")
    monkeypatch.setattr(window, "_confirm_settings_changes", lambda: events.append(("decision", decision)) or decision)
    original_close = window.close
    def observed_close():
        events.append(("close", bool(window._settings_dirty)))
        original_close()
    monkeypatch.setattr(window, "close", observed_close)
    monkeypatch.setattr(C.QProcess, "startDetached", lambda *args: (events.append(("launch", tuple(args))) or (True, 123)))

    window._change_language("it")
    app.processEvents()

    assert events[0] == ("decision", decision)
    if decision == "save":
        assert events[1] == ("save", {"CITATION_VERIFIER_MAILTO": "reader@example.org"})
        assert events[2] == ("close", False)
        assert events[3][0] == "launch"
    else:
        assert events[1] == ("close", False)
        assert events[2][0] == "launch"
    assert not window._settings_dirty
    assert not window.isVisible()


@pytest.mark.parametrize("decision", ["cancel", "save"])
def test_language_restart_stays_open_when_staged_settings_are_unresolved(gui, monkeypatch, decision):
    C, W, _Q, _app, make = gui
    monkeypatch.setattr(W.QMessageBox, "question", lambda *_: W.QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(W.QMessageBox, "warning", lambda *_: None)
    launches = []
    window = make(settings_saver=lambda _values: (_ for _ in ()).throw(RuntimeError("write failed")))
    window._stage_setting("CITATION_VERIFIER_MAILTO", "reader@example.org")
    monkeypatch.setattr(window, "_confirm_settings_changes", lambda: decision)
    close_requests = []
    original_close = window.close
    def observed_close():
        close_requests.append(True)
        original_close()
    monkeypatch.setattr(window, "close", observed_close)
    monkeypatch.setattr(C.QProcess, "startDetached", lambda *args: launches.append(args))

    window._change_language("it")

    assert window.isVisible()
    assert window._settings_dirty == {"CITATION_VERIFIER_MAILTO": "reader@example.org"}
    assert window._restart_language is None
    assert not launches
    assert not close_requests


def test_setting_rows_share_one_control_column_and_stack_when_narrow(gui):
    C, W, Q, app, make = gui
    rows = [
        {"name": name, "control": "secret", "value": "", "group": "resolution"}
        for name in ("GOOGLE_BOOKS_API_KEY", "ELSEVIER_API_KEY", "TAVILY_API_KEY")
    ]
    rows.append({"name": "CITATION_VERIFIER_MAILTO", "control": "text", "value": ""})
    window = make(language="en", settings_loader=lambda: rows)
    window.navigation.setCurrentRow(3)
    app.processEvents()

    def settle():
        for _ in range(6):
            Q.qWait(30)
            app.processEvents()

    def geometry(card):
        labels = card.findChildren(W.QLabel, "settingLabel")
        assert labels
        return [
            (
                label.parentWidget().mapTo(card, C.QPoint(0, 0)),
                label.parentWidget().height(),
                row.control.mapTo(card, C.QPoint(0, 0)),
            )
            for label in labels
            if (row := getattr(label.parentWidget(), "_setting_row", None)) is not None
        ]

    for category, wide_width in (("resolution", 1180), ("general", 1180), ("personalization", 980)):
        window._select_settings_category(window.settings_tabs.keys.index(category))
        for width, narrow in ((wide_width, False), (600, True), (wide_width, False)):
            window.resize(width, 760)
            settle()
            cards = window.settings_content.findChildren(W.QFrame, "settingsSection")
            assert cards
            for card in cards:
                rows_geometry = geometry(card)
                assert rows_geometry
                if narrow:
                    for label_pos, label_height, control_pos in rows_geometry:
                        assert control_pos.y() >= label_pos.y() + label_height - 1
                        assert control_pos.x() <= label_pos.x() + 2
                else:
                    assert len({control_pos.x() for _l, _h, control_pos in rows_geometry}) == 1
                    for label_pos, _height, control_pos in rows_geometry:
                        assert control_pos.x() > label_pos.x()
                        assert abs(control_pos.y() - label_pos.y()) < 60


def test_personalization_and_transfer_controls_remain_reachable_after_portrait_resizes(gui):
    C, W, Q, app, make = gui
    from time import monotonic
    from PySide6 import QtGui

    font = QtGui.QFont("Segoe UI")
    font.setPixelSize(18)
    app.setFont(font)
    C.QSettings().setValue("language", "it")
    C.QSettings().setValue("font_size", 18)

    window = make(settings_transfer_callback=lambda _action, _payload: {})
    window.navigation.setCurrentRow(3)
    Q.qWait(300)
    _select_settings_category(window, "personalization")
    Q.qWait(100)

    personalization = next(
        card for card in window.settings_content.findChildren(W.QFrame, "settingsSection")
        if card.findChild(W.QWidget, "appearanceTheme") is not None
    )
    appearance_controls = [
        *personalization.findChildren(W.QPushButton),
        *personalization.findChildren(W.QCheckBox),
    ]
    assert {control.objectName() for control in appearance_controls} >= {
        "appearanceLight", "appearanceDark", "appearanceSmaller", "appearanceReset",
        "appearanceLarger", "enableCliConsole",
    }
    assert all(
        control.isEnabled() for control in appearance_controls
        if control.objectName() != "appearanceLarger"
    )

    for width, height in ((1200, 900), (600, 1200), (480, 600), (1200, 900)):
        window.resize(width, height)
        deadline = monotonic() + 3.0
        previous = None
        stable_polls = 0
        captions = personalization.findChildren(W.QLabel, "settingCaption")
        while monotonic() < deadline and stable_polls < 5:
            app.processEvents()
            current = tuple(
                (label.height(), label.contentsMargins().top()) for label in captions
            )
            stable_polls = stable_polls + 1 if current == previous else 0
            previous = current
            if stable_polls < 5:
                Q.qWait(10)
        assert stable_polls >= 5, "settings caption geometry did not settle"

        if width <= 600:
            assert all(label.contentsMargins().top() == 0 for label in captions)
            assert all(label.height() <= label.heightForWidth(label.width()) + 1 for label in captions)

        viewport = window.settings_scroll.viewport()
        for control in appearance_controls:
            assert control.isVisibleTo(window), control.objectName()
            window.settings_scroll.ensureWidgetVisible(control)
            app.processEvents()
            position = control.mapTo(viewport, C.QPoint(0, 0))
            assert viewport.rect().contains(C.QRect(position, control.size())), control.objectName()

    _select_settings_category(window, "general")
    Q.qWait(100)
    transfer_controls = window._settings_transfer_row.parentWidget().findChildren(W.QPushButton)
    assert {control.objectName() for control in transfer_controls} >= {
        "settingsTransferExport", "settingsTransferImport", "dangerButton",
    }
    for width, height in ((1200, 900), (600, 1200), (480, 600), (1200, 900)):
        window.resize(width, height)
        scrollbar = window.settings_scroll.verticalScrollBar()
        deadline = monotonic() + 3.0
        previous = None
        stable_polls = 0
        while monotonic() < deadline and stable_polls < 5:
            app.processEvents()
            current = (
                window.settings_content.size().toTuple(),
                window.settings_scroll.viewport().size().toTuple(),
                scrollbar.maximum(),
                tuple(
                    (control.mapTo(window.settings_content, C.QPoint(0, 0)).toTuple(),
                     control.size().toTuple())
                    for control in transfer_controls
                ),
            )
            stable_polls = stable_polls + 1 if current == previous else 0
            previous = current
            if stable_polls < 5:
                Q.qWait(10)
        assert stable_polls >= 5, "settings transfer geometry did not settle"
        transfer_row = window._settings_transfer_row
        reset_gap = transfer_row.itemAt(
            window._settings_transfer_reset_gap_index
        ).spacerItem()
        if transfer_row.direction() == W.QBoxLayout.Direction.TopToBottom:
            assert reset_gap.sizeHint().width() == 0
        if width >= 1200:
            assert transfer_row.direction() == W.QBoxLayout.Direction.LeftToRight
            transfer_buttons = [
                window.settings_content.findChild(W.QPushButton, name)
                for name in (
                    "settingsTransferExport", "settingsTransferImport", "dangerButton",
                )
            ]
            assert all(button is not None for button in transfer_buttons)
            card = transfer_row.parentWidget()
            positions = [
                button.mapTo(card, C.QPoint(0, 0)).x()
                for button in transfer_buttons
            ]
            widths = [button.width() for button in transfer_buttons]
            assert all(
                abs(button.width() - button.sizeHint().width()) <= 2
                for button in transfer_buttons
            )
            assert positions[0] <= transfer_row.geometry().x() + 2
            assert positions[0] < positions[1] < positions[2]
            assert positions[2] - positions[1] - widths[1] >= (
                positions[1] - positions[0] - widths[0] + 8
            )
            assert reset_gap.sizeHint().width() == 12
        scrollbar.setValue(scrollbar.maximum())
        app.processEvents()
        viewport = window.settings_scroll.viewport()
        for control in transfer_controls:
            assert control.isVisibleTo(window), control.objectName()
            window.settings_scroll.ensureWidgetVisible(control)
            app.processEvents()
            Q.qWait(10)
            position = control.mapTo(viewport, C.QPoint(0, 0))
            assert viewport.rect().contains(C.QRect(position, control.size())), control.objectName()


@pytest.mark.parametrize("exit_action", ["leave", "close"])
def test_settings_browsing_and_immediate_preferences_do_not_prompt(gui, monkeypatch, exit_action):
    C, W, QTest, app, make = gui
    rows = [
        {"name": "CITATION_VERIFIER_MAILTO", "control": "text", "value": "reader@example.org", "group": "general"},
        {"name": "ZENODO_ACCESS_TOKEN", "control": "secret", "value": "", "configured": True, "group": "resolution"},
    ]
    saved, prompts = [], []
    window = make(settings_loader=lambda: rows, settings_saver=lambda updates: saved.append(updates))
    monkeypatch.setattr(window, "_confirm_settings_changes", lambda: prompts.append(True) or "cancel")
    window.navigation.setCurrentRow(3)
    for category in ("general", "resolution", "fetch", "personalization"):
        _select_settings_category(window, category)
        app.processEvents()
        assert window._settings_dirty == {}
    for name in ("appearanceDark", "appearanceLarger"):
        button = next(button for button in window.findChildren(W.QPushButton, name) if button.isVisibleTo(window))
        button.click()
    console = next(button for button in window.findChildren(W.QCheckBox, "enableCliConsole") if button.isVisibleTo(window))
    console.setChecked(True)
    app.processEvents()
    assert C.QSettings().value("cli_console_enabled", type=bool)
    assert window._settings_dirty == {}
    if exit_action == "leave":
        window.navigation.setCurrentRow(0)
        assert window._page_index == 0
    else:
        assert window.close()
        assert not window.isVisible()
    assert prompts == [] and saved == []


def test_settings_saved_text_revert_clears_only_that_draft(gui, monkeypatch):
    C, W, QTest, app, make = gui
    rows = [{"name": "CITATION_VERIFIER_MAILTO", "control": "text", "value": "reader@example.org", "group": "general"}]
    window = make(settings_loader=lambda: rows)
    window.navigation.setCurrentRow(3)
    _select_settings_category(window, "general")
    editor = window._settings_editors["CITATION_VERIFIER_MAILTO"]
    editor.selectAll()
    QTest.keyClicks(editor, "draft@example.org")
    assert window._settings_dirty == {"CITATION_VERIFIER_MAILTO": "draft@example.org"}
    editor.selectAll()
    QTest.keyClicks(editor, "reader@example.org")
    assert window._settings_dirty == {}
    prompts = []
    monkeypatch.setattr(window, "_confirm_settings_changes", lambda: prompts.append(True) or "cancel")
    window.navigation.setCurrentRow(0)
    assert window._page_index == 0 and prompts == []


@pytest.mark.parametrize("secret_draft", [False, True])
def test_settings_return_to_implicit_search_defaults_preserves_other_drafts(gui, monkeypatch, secret_draft):
    C, W, QTest, app, make = gui
    from core.gui.settings.services import SEARCH_PRESETS

    rows = [{"name": "ZENODO_ACCESS_TOKEN", "control": "secret", "value": "", "group": "resolution"}]
    window = make(settings_loader=lambda: rows)
    window.navigation.setCurrentRow(3)
    if secret_draft:
        _select_settings_category(window, "resolution")
        QTest.keyClicks(window._settings_editors["ZENODO_ACCESS_TOKEN"], "synthetic-secret-draft")
    _select_settings_category(window, "fetch")
    app.processEvents()
    selector = next(control for control in window.findChildren(W.QComboBox, "guidedSearchProvider") if control.isVisibleTo(window))
    baseline = selector.findData(SEARCH_PRESETS[0][2])
    assert selector.currentIndex() == baseline
    selector.setCurrentIndex(selector.findData(SEARCH_PRESETS[1][2]))
    assert window._settings_dirty["CITATION_VERIFIER_GUIDED_SEARCH_URL"] == SEARCH_PRESETS[1][2]
    selector.setCurrentIndex(baseline)
    expected = {"ZENODO_ACCESS_TOKEN": "synthetic-secret-draft"} if secret_draft else {}
    assert window._settings_dirty == expected
    prompts = []
    monkeypatch.setattr(window, "_confirm_settings_changes", lambda: prompts.append(True) or "cancel")
    window.navigation.setCurrentRow(0)
    assert prompts == ([True] if secret_draft else [])
    assert window._page_index == (3 if secret_draft else 0)
    assert window._settings_dirty == expected


def test_settings_explicit_empty_search_value_is_not_an_implicit_default(gui):
    C, W, QTest, app, make = gui
    from core.gui.settings.services import SEARCH_PRESETS

    name = "CITATION_VERIFIER_GUIDED_SEARCH_URL"
    window = make(settings_loader=lambda: [{"name": name, "value": "", "control": "text", "group": "fetch"}])
    window._stage_setting(name, SEARCH_PRESETS[0][2])
    assert window._settings_dirty == {name: SEARCH_PRESETS[0][2]}
    window._stage_setting(name, "")
    assert window._settings_dirty == {}


@pytest.mark.parametrize("width,height", [(480, 530), (620, 600), (1200, 850)])
def test_contact_prompt_fills_main_area_only_when_compact(gui, width, height):
    C, W, QTest, app, make = gui
    from core.gui.settings.services import ask_contact
    from core.gui.desktop import load_translations
    window = make()
    window.resize(width, height)
    QTest.qWait(120)
    observations = {}
    def inspect(dialog):
        QTest.qWait(30)
        bounds = C.QRect(window.pages.mapToGlobal(C.QPoint()), window.pages.size())
        actual = C.QRect(dialog.mapToGlobal(C.QPoint()), dialog.size())
        observations["bounds"] = bounds
        observations["actual"] = actual
        dialog.reject()
    failures = _inspect_contact(C, app, inspect)
    ask_contact(window, C, W, load_translations("en"), lambda _values: None)
    assert not failures, failures
    if width < 700:
        assert observations["actual"] == observations["bounds"]
    else:
        assert observations["actual"].width() < observations["bounds"].width()
        assert observations["actual"].height() < observations["bounds"].height()


def test_contact_prompt_reflows_when_parent_crosses_compact_boundary(gui):
    C, W, QTest, app, make = gui
    from core.gui.settings.services import ask_contact
    from core.gui.desktop import load_translations
    window = make()
    window.resize(1200, 850)
    QTest.qWait(100)
    def inspect(dialog):
        for width, height in ((480, 530), (1200, 850), (620, 600)):
            window.resize(width, height)
            QTest.qWait(100)
            bounds = C.QRect(window.pages.mapToGlobal(C.QPoint()), window.pages.size())
            actual = C.QRect(dialog.mapToGlobal(C.QPoint()), dialog.size())
            if width < 700:
                assert actual == bounds
            else:
                assert actual.width() < bounds.width()
                assert actual.height() < bounds.height()
        scroll = dialog.findChild(W.QScrollArea, "sourceContactScroll")
        assert scroll.horizontalScrollBar().maximum() == 0
    failures = _inspect_contact(C, app, inspect)
    ask_contact(window, C, W, load_translations("en"), lambda _values: None)
    assert not failures, failures


def test_service_key_row_offers_portal_link_chip_and_localised_actions(gui):
    QtCore, W, QTest, app, make = gui
    name = "TAVILY_API_KEY"
    window = make(
        settings_loader=lambda: [{
            "name": name, "control": "secret", "configured": False,
            "value": "", "group": "resolution",
        }],
        source_service_check_callback=lambda key, updates: {"ok": True, "error": ""},
    )
    window.navigation.setCurrentRow(3)
    _select_settings_category(window, "resolution")
    app.processEvents()
    button_ref, editor_ref, _provider = window._api_key_actions[name]
    button, editor = button_ref(), editor_ref()
    row = button._key_row
    # Empty: the primary action opens the portal and names the host.
    assert button.text() == "Get a key"
    assert "app.tavily.com" in button.toolTip()
    assert row["link"].isHidden()
    # Filled: Check stays and an icon-only portal button appears.
    QTest.keyClicks(editor, "test-key")
    assert button.text() == "Check"
    assert not row["link"].isHidden()
    assert row["link"].toolTip() == row["link"].accessibleName() == "Open app.tavily.com in the browser"
    assert row["link"].text() == ""
    button.click()
    for _ in range(100):
        QTest.qWait(10)
        if button.property("checkStatus"):
            break
    # Verified: a green chip replaces the Check label.
    assert not row["chip"].isHidden()
    assert row["chip"].property("chipKind") == "success"
    assert row["chip"]._label.text() == "Verified"


def test_signing_key_row_absorbs_key_file_path_and_rows_share_height(gui, monkeypatch):
    """The key-file path is not its own row; rows carry no icons and equal-height controls."""
    C, W, _Q, app, make = gui
    name = "CITATION_VERIFIER_SIGNING_KEY_FILE"
    window = make(settings_loader=lambda: [{
        "name": name, "label": "Signing key file", "group": "integrity",
        "control": "text", "value": "/keys/custom.key", "configured": True,
    }])
    window.navigation.setCurrentRow(3)
    _select_settings_category(window, "general")
    app.processEvents()

    assert name not in window._settings_editors
    assert window.settings_content.findChildren(W.QToolButton, "settingRowIcon") == []
    assert "/keys/custom.key" in window.signing_key_status.text()
    choose = window.settings_content.findChild(W.QPushButton, "signingKeyFileButton")
    assert choose is not None
    monkeypatch.setattr(
        W.QFileDialog, "getOpenFileName", lambda *_a, **_k: ("/keys/other.key", ""),
    )
    choose.click()
    assert window._settings_dirty[name] == "/keys/other.key"
    assert "/keys/other.key" in window.signing_key_status.text()

    heights = {
        widget.height()
        for widget in window.settings_content.findChildren(W.QWidget)
        if isinstance(widget, (W.QComboBox, W.QLineEdit, W.QPushButton))
        and widget.isVisible() and widget.parentWidget().objectName() == "settingControl"
        or isinstance(widget, W.QPushButton) and widget.objectName() == "signingKeyFileButton"
    }
    assert len(heights) == 1, heights
