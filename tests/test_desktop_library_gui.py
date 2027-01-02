# tests/test_desktop_library_gui.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_gui_preferences(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from PySide6 import QtCore

    settings_type = QtCore.QSettings

    class IsolatedQSettings(settings_type):
        def __init__(self, *args):
            if args == ("Callimachus", "Callimachus"):
                super().__init__(str(tmp_path / "callimachus.ini"), settings_type.Format.IniFormat)
            else:
                super().__init__(*args)

    monkeypatch.setattr(QtCore, "QSettings", IsolatedQSettings)


@pytest.fixture(autouse=True)
def _message_box_titles_on_macos(monkeypatch):
    """Keep QMessageBox titles readable: Qt discards them on macOS by design.

    These tests tell the library prompts apart by title; the production
    dialogs are unchanged and macOS still shows no message-box title.
    """
    import sys

    if sys.platform != "darwin":
        return
    from PySide6 import QtWidgets

    monkeypatch.setattr(
        QtWidgets.QMessageBox, "setWindowTitle",
        lambda dialog, title: QtWidgets.QWidget.setWindowTitle(dialog, title),
    )


def _events_until(app, predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _qt(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    return app, QtCore, QtWidgets, create_desktop_window


def test_document_pickers_and_drop_follow_enabled_extractor_registry(monkeypatch, tmp_path):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    from PySide6 import QtGui
    from core.parse import extract

    monkeypatch.setattr(extract, "supported_extensions", lambda: (".future", ".htm"))
    filters = []
    def choose_many(*_args, **kwargs):
        filters.append(kwargs["filter"])
        return [], ""
    def choose_one(*_args, **kwargs):
        filters.append(kwargs["filter"])
        return "", ""
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileNames", choose_many)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", choose_one)
    window = create_window(settings_loader=lambda: [], library_import_callback=lambda *_args: [])
    try:
        window.library_import_button.menu().actions()[0].trigger()
        window._browse_paper()
        assert len(filters) == 2
        for file_filter in filters:
            assert "*.future" in file_filter
            assert "*.htm" in file_filter
            assert "*.pdf" not in file_filter
        mime = QtCore.QMimeData()
        mime.setUrls([QtCore.QUrl.fromLocalFile(str(tmp_path / "paper.FUTURE"))])
        def drag():
            event = QtGui.QDragEnterEvent(
                QtCore.QPoint(), QtCore.Qt.DropAction.CopyAction, mime,
                QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
            )
            window.eventFilter(window.paper_drop, event)
            return event.isAccepted()
        assert drag()
        monkeypatch.setattr(extract, "supported_extensions", lambda: (".htm",))
        assert not drag()
    finally:
        window.close()
        app.processEvents()


def test_legacy_library_prompt_choices_and_cancel_block_analysis(monkeypatch, tmp_path):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    from PySide6 import QtGui, QtTest
    import sqlite3
    from core.app.library_recovery import (
        inspect_library_store, recover_legacy_library_store,
    )
    from core.fetch.storage import content_store
    from core.gui.desktop import load_translations

    text = load_translations("en")
    choice = {"action": "cancel", "delete": "no", "fail_recovery": False}
    events = []
    warnings = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "information", lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "warning",
        lambda _parent, _title, message: warnings.append(message),
    )

    def execute_dialog(dialog):
        if dialog.windowTitle() == text["library_legacy_title"]:
            events.append("prompt")
            assert dialog.defaultButton().text() == text["cancel_action"]
            action = choice["action"]
            if action == "close":
                dialog.reject()
                return 0
            labels = {
                "delete": text["library_legacy_delete"],
                "move": text.get("library_legacy_move", "Move library…"),
                "cancel": text["cancel_action"],
            }
            cancel_button = next(
                button for button in dialog.buttons()
                if button.text() == text["cancel_action"]
            )
            assert cancel_button.objectName() == "dangerButton"
            button = next(
                button for button in dialog.buttons()
                if button.text() == labels[action]
            )
            button.click()
            return 0
        if dialog.windowTitle() == text["library_legacy_delete_confirm_title"]:
            no_button = dialog.button(QtWidgets.QMessageBox.StandardButton.No)
            yes_button = dialog.button(QtWidgets.QMessageBox.StandardButton.Yes)
            assert dialog.defaultButton() is no_button
            button = yes_button if choice["delete"] == "yes" else no_button
            button.click()
            return 0
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", execute_dialog)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory",
        lambda *_args, **_kwargs: choice["destination"],
    )

    for index, (selected, confirmation, accepted) in enumerate((
        ("cancel", "no", False),
        ("close", "no", False),
        ("move", "no", True),
        ("delete", "no", False),
        ("delete", "yes", True),
    )):
        state = tmp_path / f"legacy-{index}"
        run_dir = str(state / "runs" / ".desktop-cache-anchor")
        environ = {content_store.ENV_STATE_DIR: str(state)}
        root = Path(content_store.storage_root(run_dir, environ=environ))
        destination_parent = tmp_path / f"destination-{index}"
        destination_parent.mkdir()
        root.mkdir(parents=True)
        database = sqlite3.connect(root / content_store.DB_FILENAME)
        database.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        database.execute("INSERT INTO meta VALUES('schema_version', '4')")
        database.commit()
        database.close()
        original = root / "user_library" / "original.pdf"
        original.parent.mkdir(parents=True)
        original.write_bytes(b"original bytes")
        before = {
            path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file()
        }
        launched = []

        def recovery(action, *, expected=None, destination_parent=None):
            if action == "inspect":
                return inspect_library_store(run_dir, environ=environ)
            if choice["fail_recovery"]:
                raise OSError("synthetic recovery failure")
            if action == "move":
                choice["forwarded_destination"] = str(destination_parent)
            return recover_legacy_library_store(
                run_dir, action, environ=environ, expected=expected,
                destination_parent=destination_parent,
            )

        choice.update(
            action=selected, delete=confirmation, fail_recovery=False,
            destination=str(destination_parent), forwarded_destination=None,
        )
        events.clear()
        history_row = {
            "paper": "old.pdf", "run_dir": run_dir, "run_status": "paused",
            "phase": "parse", "parse_review_pending": 0,
        }
        snapshot = {"phase": "parse", "run_status": "paused", "parse_review_pending": 0}
        window = create_window(
            language="en", background_loading=False, history_loader=lambda: [history_row],
            snapshot_loader=lambda _run: snapshot,
            library_store_recovery_callback=recovery,
            command_builder=lambda *_args: launched.append("command") or ["child"],
            resume_command_builder=lambda *_args: launched.append("resume") or ["child"],
        )
        try:
            assert events == []
            assert not window.start_button.isEnabled()
            window.show()
            window._finish_library_startup()
            if selected == "move" or (selected == "delete" and confirmation == "yes"):
                assert _events_until(app, lambda: window._library_store_ready)
            assert window._library_store_ready is accepted
            if selected in {"cancel", "close"}:
                choice["action"] = "cancel"
                window._paper_path = "paper.pdf"
                window._confirm_no_jury_run = lambda: True
                window._start_analysis()
                window._resume_run_row(history_row)
                window._launch_process = lambda *_args, **_kwargs: launched.append("launch")
                window._start_process(["child", "--references-only"])
                window._after_jury_readiness(["child"], environment=None, auto_open_report=True)
                assert launched == []
                assert {
                    path.relative_to(root).as_posix(): path.read_bytes()
                    for path in root.rglob("*") if path.is_file()
                } == before
                if selected == "cancel":
                    assert not window.start_button.isEnabled()
                    assert not window.resume_latest_button.isEnabled()
                    assert window.start_button.toolTip() == text["library_legacy_blocked"]
                    assert window.paper_drop.isEnabled()
                    assert not window.commands_run_button.isEnabled()
                    assert window.commands_run_button.toolTip() == text["library_legacy_blocked"]
                    window.commands_input.setText("run paper.pdf")
                    with monkeypatch.context() as isolated:
                        isolated.setattr(
                            window._console_controller,
                            "begin_capture",
                            lambda: launched.append("capture"),
                        )
                        isolated.setattr(QtCore, "QProcess", lambda *_args: pytest.fail("started a command"))
                        window._run_commands()
                    assert window._console_controller.active_process is None
                    assert launched == []

                    window.set_run_dir(run_dir)
                    window.history_table.selectRow(0)
                    window._update_history_actions()
                    assert window.open_parse_review_button.text() == text["resume"]
                    assert not window.open_parse_review_button.isEnabled()
                    assert window.open_parse_review_button.toolTip() == text["library_legacy_blocked"]
                    assert window.history_parse_review_button.text() == text["resume"]
                    assert not window.history_parse_review_button.isEnabled()
                    assert window.history_parse_review_button.toolTip() == text["library_legacy_blocked"]
                    snapshot["parse_review_pending"] = 1
                    history_row["parse_review_pending"] = 1
                    window._refresh_snapshot()
                    window._apply_history_rows([history_row])
                    window.history_table.selectRow(0)
                    window._update_history_actions()
                    assert window.open_parse_review_button.isEnabled()
                    assert window.history_parse_review_button.isEnabled()

                    window._set_paper("")
                    paper = tmp_path / "selected.pdf"
                    paper.write_bytes(b"test document")
                    monkeypatch.setattr(
                        QtWidgets.QFileDialog, "getOpenFileName",
                        lambda *_args, **_kwargs: events.append("picker") or (str(paper), ""),
                    )
                    app.processEvents()
                    for key in (None, QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter,
                                QtCore.Qt.Key.Key_Space):
                        events.clear()
                        if key is None:
                            QtTest.QTest.mouseClick(window.paper_drop, QtCore.Qt.MouseButton.LeftButton)
                        else:
                            QtTest.QTest.keyClick(window.paper_drop, key)
                        assert events == ["prompt"]
                        assert not getattr(window, "_paper_path", "")
                    mime = QtCore.QMimeData()
                    mime.setUrls([QtCore.QUrl.fromLocalFile(str(paper))])
                    drag = QtGui.QDragEnterEvent(
                        QtCore.QPoint(), QtCore.Qt.DropAction.CopyAction, mime,
                        QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                    )
                    QtWidgets.QApplication.sendEvent(window.paper_drop, drag)
                    assert drag.isAccepted()
                    drop = QtGui.QDropEvent(
                        QtCore.QPointF(), QtCore.Qt.DropAction.CopyAction, mime,
                        QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                    )
                    events.clear()
                    QtWidgets.QApplication.sendEvent(window.paper_drop, drop)
                    assert events == ["prompt"]
                    assert not drop.isAccepted()
                    assert not getattr(window, "_paper_path", "")
                    choice.update(action="move", fail_recovery=True)
                    events.clear()
                    QtTest.QTest.mouseClick(window.paper_drop, QtCore.Qt.MouseButton.LeftButton)
                    assert events == ["prompt"]
                    assert _events_until(app, lambda: not window._library_busy)
                    assert "synthetic recovery failure" in warnings[-1]
                    assert not window.start_button.isEnabled()
                    assert {
                        path.relative_to(root).as_posix(): path.read_bytes()
                        for path in root.rglob("*") if path.is_file()
                    } == before
                    choice["fail_recovery"] = False
                    events.clear()
                    QtTest.QTest.mouseClick(window.paper_drop, QtCore.Qt.MouseButton.LeftButton)
                    assert events == ["prompt"]
                    assert _events_until(app, lambda: window._library_store_ready)
                    assert choice["forwarded_destination"] == str(destination_parent)
                    archive = next(destination_parent.glob(
                        f"{root.name}.legacy-v4-moved-*"
                    ))
                    assert {
                        path.relative_to(archive / root.name).as_posix(): path.read_bytes()
                        for path in (archive / root.name).rglob("*") if path.is_file()
                    } == before
                    events.clear()
                    QtTest.QTest.mouseClick(window.paper_drop, QtCore.Qt.MouseButton.LeftButton)
                    assert events == ["picker"]
                    assert window._paper_path == str(paper)
                    assert window.start_button.isEnabled()
                    assert window.resume_latest_button.isEnabled()
                    assert window.commands_run_button.isEnabled()
                    assert launched == []
                else:
                    choice["action"] = "move"
                    window._start_process(["child", "--references-only"])
                    assert _events_until(app, lambda: window._library_store_ready)
                    assert window._library_store_ready
                    assert window.start_button.isEnabled()
                    assert launched == []
            elif selected == "move":
                assert choice["forwarded_destination"] == str(destination_parent)
                archive = next(destination_parent.glob(
                    f"{root.name}.legacy-v4-moved-*"
                ))
                assert {
                    path.relative_to(archive / root.name).as_posix(): path.read_bytes()
                    for path in (archive / root.name).rglob("*") if path.is_file()
                } == before
                connection = sqlite3.connect(root / content_store.DB_FILENAME)
                assert connection.execute(
                    "SELECT value FROM meta WHERE key='schema_version'"
                ).fetchone()[0] == str(content_store.SCHEMA_VERSION)
                connection.close()
            elif confirmation == "no":
                assert {
                    path.relative_to(root).as_posix(): path.read_bytes()
                    for path in root.rglob("*") if path.is_file()
                } == before
                choice["action"] = "move"
                window.commands_input.setText("run paper.pdf")
                with monkeypatch.context() as isolated:
                    isolated.setattr(
                        window._console_controller,
                        "begin_capture",
                        lambda: launched.append("capture"),
                    )
                    isolated.setattr(QtCore, "QProcess", lambda *_args: pytest.fail("started a command"))
                    window._run_commands()
                assert _events_until(app, lambda: window._library_store_ready)
                assert window._library_store_ready
                assert window.commands_run_button.isEnabled()
                assert window._console_controller.active_process is None
                assert launched == []
            else:
                assert not (root / "user_library").exists()
                connection = sqlite3.connect(root / content_store.DB_FILENAME)
                assert connection.execute(
                    "SELECT value FROM meta WHERE key='schema_version'"
                ).fetchone()[0] == str(content_store.SCHEMA_VERSION)
                connection.close()
        finally:
            window.close()
            app.processEvents()


@pytest.mark.parametrize("action", ["cancel", "move", "delete"])
@pytest.mark.parametrize("store_kind", ["opaque_database", "missing_database", "damaged_current", "newer"])
def test_owned_opaque_store_offers_safe_recovery_actions_and_keeps_gate_closed(
    action, store_kind, monkeypatch, tmp_path,
):
    app, _QtCore, QtWidgets, create_window = _qt(monkeypatch)
    import sqlite3
    import shutil
    from core.app.library_recovery import (
        inspect_library_store, recover_legacy_library_store,
    )
    from core.fetch.storage import content_store
    from core.gui.desktop import load_translations

    text = load_translations("en")
    run_dir = str(tmp_path / "runs" / "opaque" / ".desktop-cache-anchor")
    environ = {content_store.ENV_STATE_DIR: str(tmp_path / "opaque-state")}
    root = Path(content_store.storage_root(run_dir, environ=environ))
    if store_kind in {"damaged_current", "newer"}:
        content_store.preflight(run_dir, environ=environ)
        db = sqlite3.connect(root / content_store.DB_FILENAME)
        db.execute(
            "DROP INDEX idx_parsed_texts_lookup" if store_kind == "damaged_current"
            else "UPDATE meta SET value='10' WHERE key='schema_version'"
        )
    else:
        root.mkdir(parents=True)
        db = sqlite3.connect(root / content_store.DB_FILENAME)
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO meta VALUES('unrecognized_key', 'opaque value')")
    db.commit()
    db.close()
    for relative, contents in (
        ("user_library/original.pdf", b"original document"),
        ("parsed_cache/fulltext/article.txt", b"parsed text"),
    ):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contents)
    if store_kind == "missing_database":
        (root / content_store.DB_FILENAME).unlink()
        shutil.rmtree(root / content_store.PARSED_CACHE_SUBDIR)
        (root / ".content-store-bootstrap.lock").write_bytes(b"")
        (root / "resolver-coverage.sqlite").write_bytes(b"catalog bytes")
        (root / "journal-authority").mkdir()

    def contents(folder):
        # Reading a store in WAL mode creates an empty journal and its index.
        return {
            path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob("*")
            if path.is_file() and not path.name.endswith(("-shm", "-wal"))
        }

    before = contents(root)
    destination = tmp_path / "chosen-destination"
    destination.mkdir()
    entered = threading.Event()
    release = threading.Event()
    prompts = []
    launched = []
    choice_text = {"dialog": ""}

    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getExistingDirectory",
        lambda *_args, **_kwargs: str(destination),
    )

    def execute_dialog(dialog):
        if dialog.windowTitle() == text["library_legacy_title"]:
            prompts.append(dialog)
            choice_text["dialog"] = dialog.text()
            assert dialog.defaultButton().text() == text["cancel_action"]
            cancel = next(
                button for button in dialog.buttons()
                if button.text() == text["cancel_action"]
            )
            assert cancel.objectName() == "dangerButton"
            labels = {
                "move": text.get("library_legacy_move", "Move library…"),
                "delete": text["library_legacy_delete"],
                "cancel": text["cancel_action"],
            }
            next(button for button in dialog.buttons() if button.text() == labels[action]).click()
            return 0
        if dialog.windowTitle() == text["library_legacy_delete_confirm_title"]:
            assert "Permanently delete" in dialog.text()
            assert dialog.defaultButton() is dialog.button(
                QtWidgets.QMessageBox.StandardButton.No,
            )
            dialog.button(QtWidgets.QMessageBox.StandardButton.Yes).click()
            return 0
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", execute_dialog)

    def recovery(selected_action, *, expected=None, destination_parent=None):
        if selected_action == "inspect":
            return inspect_library_store(run_dir, environ=environ)
        assert selected_action == action
        assert destination_parent == (str(destination) if action == "move" else None)
        entered.set()
        if not release.wait(10):
            raise TimeoutError("recovery test worker was not released")
        return recover_legacy_library_store(
            run_dir, selected_action, environ=environ, expected=expected,
            destination_parent=destination_parent,
        )

    window = create_window(
        language="en", background_loading=False,
        library_store_recovery_callback=recovery,
        command_builder=lambda *_args: launched.append("command") or ["child"],
    )
    try:
        window.show()
        window._finish_library_startup()
        assert prompts
        assert choice_text["dialog"] == text[
            "library_recovery_body_newer_version" if store_kind == "newer"
            else "library_legacy_opaque_body"
        ]
        assert not window._library_store_ready
        assert not window.start_button.isEnabled()
        assert launched == []
        if action == "cancel":
            assert not entered.is_set()
            assert contents(root) == before
        else:
            assert entered.wait(2)
            assert window._library_busy
            assert not window._library_store_ready
            from PySide6 import QtCore, QtGui
            paper = tmp_path / "new-analysis.pdf"
            paper.write_bytes(b"not admitted during recovery")
            mime = QtCore.QMimeData()
            mime.setUrls([QtCore.QUrl.fromLocalFile(str(paper))])
            drag = QtGui.QDragEnterEvent(
                QtCore.QPoint(), QtCore.Qt.DropAction.CopyAction, mime,
                QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
            )
            QtWidgets.QApplication.sendEvent(window.paper_drop, drag)
            assert drag.isAccepted()
            drop = QtGui.QDropEvent(
                QtCore.QPointF(), QtCore.Qt.DropAction.CopyAction, mime,
                QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
            )
            QtWidgets.QApplication.sendEvent(window.paper_drop, drop)
            assert not drop.isAccepted()
            assert not getattr(window, "_paper_path", "")
            release.set()
            assert _events_until(app, lambda: window._library_store_ready)
            assert launched == []
            if action == "move":
                version = {"damaged_current": "9", "newer": "10"}.get(store_kind, "unknown")
                archive = next(destination.glob(f"content_store.legacy-v{version}-moved-*"))
                assert contents(archive / root.name) == before
            else:
                assert not (root / "user_library").exists()
                assert not (root / "parsed_cache").exists()
    finally:
        release.set()
        if action != "cancel":
            _events_until(app, lambda: not window._library_busy)
        window.close()
        app.processEvents()


@pytest.mark.parametrize("language,made_by,update", [
    ("en", "made by a newer version of the program", "update the program to open it again"),
    ("it", "creata da una versione più recente del programma",
     "aggiorna il programma per aprirla di nuovo"),
])
@pytest.mark.parametrize("code", ["newer_version", "newer_version_damaged"])
def test_library_of_a_newer_program_is_described_truthfully(
    code, language, made_by, update, monkeypatch,
):
    app, _QtCore, QtWidgets, create_window = _qt(monkeypatch)
    from core.app.library_recovery import LibraryStoreStatus
    from core.gui.desktop import load_translations

    text = load_translations(language)
    status = LibraryStoreStatus(
        "blocked", Path("content_store"), "10", "raw english",
        _opaque_recovery=True, _recovery_signature="x", reason_code=code,
    )
    shown, asked = [], []

    def cancel(dialog):
        if dialog.windowTitle() == text["library_legacy_title"]:
            shown.append((dialog.text(), [button.text() for button in dialog.buttons()]))
            dialog.defaultButton().click()
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", cancel)

    def recovery(action, **_options):
        asked.append(action)
        return status

    window = create_window(
        language=language, background_loading=False, library_store_recovery_callback=recovery,
    )
    try:
        window.show()
        window._finish_library_startup()
        message, buttons = shown[0]
        assert made_by in message
        assert (update in message) is (code == "newer_version")
        assert "raw english" not in message
        assert {text["library_legacy_move"], text["library_legacy_delete"], text["cancel_action"]} == set(buttons)
        assert set(asked) == {"inspect"}
        assert not window._library_store_ready
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("language", ["en", "it"])
def test_unavailable_library_says_why_in_the_program_language(language, monkeypatch):
    app, _QtCore, QtWidgets, create_window = _qt(monkeypatch)
    from core.app.library_recovery import LibraryStoreStatus
    from core.gui.desktop import load_translations

    text = load_translations(language)
    status = LibraryStoreStatus(
        "blocked", Path("content_store"), "9", "raw english", reason_code="in_use",
    )
    warnings = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "warning",
        lambda _parent, _title, message: warnings.append(message),
    )
    window = create_window(
        language=language, background_loading=False,
        library_store_recovery_callback=lambda _action, **_options: status,
    )
    try:
        window.show()
        window._finish_library_startup()
        assert warnings[-1] == text["library_legacy_unavailable"].format(
            reason=text["library_recovery_reason_in_use"],
        )
        assert "legacy" not in warnings[-1]
        assert not window._library_store_ready
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("language", ["en", "it"])
@pytest.mark.parametrize("failure", ["changed", "copy_failed", "open_file", "unknown"])
def test_failed_library_recovery_says_why_in_the_program_language(failure, language, monkeypatch):
    app, _QtCore, QtWidgets, create_window = _qt(monkeypatch)
    from core.app.library_recovery import LibraryStoreStatus
    from core.gui.desktop import load_translations

    text = load_translations(language)
    warnings = []
    monkeypatch.setattr(
        QtWidgets.QMessageBox, "warning",
        lambda _parent, _title, message: warnings.append(message),
    )
    status = LibraryStoreStatus("legacy", Path("content_store"), "7")
    error, code, params = {
        "changed": (ValueError("raw english"), "changed", {}),
        "copy_failed": (RuntimeError("raw english"), "copy_failed", {"detail": "disk"}),
        "open_file": (PermissionError("disk"), "file_error", {"detail": "disk"}),
        "unknown": (ValueError("raw english"), None, {}),
    }[failure]
    if failure in {"changed", "copy_failed"}:
        error.reason_code, error.reason_params = code, params

    def recovery(action, **_options):
        if action == "inspect":
            return status
        raise error

    window = create_window(
        language=language, background_loading=False, library_store_recovery_callback=recovery,
    )
    try:
        window._library_operations_controller._start_legacy_library_recovery(
            "delete", status, destination_parent=None,
        )
        assert _events_until(app, lambda: warnings)
        reason = "raw english" if code is None else (
            text["library_recovery_reason_" + code].format(**params)
        )
        assert warnings == [text["library_legacy_recovery_failed"].format(reason=reason)]
    finally:
        window.close()
        app.processEvents()


def test_startup_recovery_cancel_keeps_window_after_splash_handoff(monkeypatch):
    app, QtCore, QtWidgets, _ = _qt(monkeypatch)
    from PySide6 import QtTest
    from core.app.library_recovery import LibraryStoreStatus
    from core.gui import desktop
    from core.gui.desktop import load_translations
    from core.gui.startup_splash import run_with_splash

    text = load_translations("en")
    observations = {}
    prompts = []
    pickers = []
    real_create = desktop.create_desktop_window

    def create_with_pending_input(**kwargs):
        window = real_create(**kwargs)

        def input_during_handoff():
            observations["pre_handoff_splash_visible"] = app._callimachus_startup_session.splash.isVisible()
            QtTest.QTest.keyClick(window.paper_drop, QtCore.Qt.Key.Key_Return)
            observations["pre_handoff_prompt_count"] = len(prompts)
            observations["pre_handoff_picker_count"] = len(pickers)

        QtCore.QTimer.singleShot(0, input_during_handoff)
        return window

    monkeypatch.setattr(desktop, "create_desktop_window", create_with_pending_input)
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName",
        lambda *_args, **_kwargs: pickers.append(True) or ("", ""),
    )

    def cancel_recovery(dialog):
        if dialog.windowTitle() == text["library_legacy_title"]:
            prompts.append(True)
            window = dialog.parent()
            session = app._callimachus_startup_session
            observations.update(
                window_visible=window.isVisible(),
                splash_visible=session.splash.isVisible(),
                start_enabled=window.start_button.isEnabled(),
                history_paper=window._history_rows[0]["paper"],
            )
            next(
                button for button in dialog.buttons()
                if button.text() == text["cancel_action"]
            ).click()

            def inspect_after_cancel():
                observations["visible_after_cancel"] = window.isVisible()
                observations["start_enabled_after_cancel"] = window.start_button.isEnabled()
                observations["paper_input_enabled_after_cancel"] = window.paper_drop.isEnabled()
                window.navigation.setCurrentRow(1)
                observations["history_usable_after_cancel"] = (
                    window._page_index == 1 and window._history_rows[0]["paper"] == "preserved-history.pdf"
                )
                window.navigation.setCurrentRow(3)
                observations["settings_usable_after_cancel"] = window._page_index == 3
                window.close()

            QtCore.QTimer.singleShot(0, inspect_after_cancel)
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", cancel_recovery)
    status = LibraryStoreStatus("legacy", Path("C:/unused-test-store"), "4")
    previous_quit_setting = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(True)
    watchdog = QtCore.QTimer(app)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: app.exit(99))
    try:
        watchdog.start(30000)
        result = run_with_splash(
            prepare=lambda: None,
            start=lambda: desktop.run_desktop(
                language="en",
                background_loading=False,
                history_loader=lambda: [{
                    "paper": "preserved-history.pdf", "available": True,
                    "run_status": "complete",
                }],
                library_store_recovery_callback=lambda action, **_kwargs: status,
            ),
        )
    finally:
        watchdog.stop()
        app.setQuitOnLastWindowClosed(previous_quit_setting)
    assert result == 0
    assert observations == {
        "window_visible": True,
        "splash_visible": False,
        "start_enabled": False,
        "history_paper": "preserved-history.pdf",
        "pre_handoff_splash_visible": True,
        "pre_handoff_prompt_count": 0,
        "pre_handoff_picker_count": 0,
        "visible_after_cancel": True,
        "start_enabled_after_cancel": False,
        "paper_input_enabled_after_cancel": True,
        "history_usable_after_cancel": True,
        "settings_usable_after_cancel": True,
    }


def test_recovery_without_splash_waits_for_window_paint(monkeypatch, tmp_path):
    app, QtCore, QtWidgets, _ = _qt(monkeypatch)
    from core.app.library_recovery import LibraryStoreStatus
    from core.gui import desktop

    observed = {"painted": False}
    real_create = desktop.create_desktop_window
    observers = []

    class PaintObserver(QtCore.QObject):
        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.Type.Paint:
                observed["painted"] = True
            return False

    def create_with_paint_observer(**kwargs):
        window = real_create(**kwargs)
        observer = PaintObserver(window)
        observers.append(observer)
        window.installEventFilter(observer)
        return window

    def cancel_recovery(dialog):
        window = dialog.parent()
        observed["visible_at_prompt"] = window.isVisible()
        observed["painted_at_prompt"] = observed["painted"]
        next(
            button for button in dialog.buttons()
            if button.text() == desktop.load_translations("en")["cancel_action"]
        ).click()
        QtCore.QTimer.singleShot(0, window.close)
        return 0

    monkeypatch.setattr(desktop, "create_desktop_window", create_with_paint_observer)
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", cancel_recovery)
    status = LibraryStoreStatus("legacy", tmp_path / "legacy", "4")
    previous_quit_setting = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(True)
    watchdog = QtCore.QTimer(app)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: app.exit(99))
    try:
        watchdog.start(30000)
        assert desktop.run_desktop(
            language="en", background_loading=False,
            library_store_recovery_callback=lambda action, **_kwargs: status,
        ) == 0
    finally:
        watchdog.stop()
        app.setQuitOnLastWindowClosed(previous_quit_setting)
    assert observed == {"painted": True, "visible_at_prompt": True, "painted_at_prompt": True}


def test_ready_library_file_input_waits_for_splash_handoff(monkeypatch):
    app, QtCore, QtWidgets, _ = _qt(monkeypatch)
    from PySide6 import QtTest
    from core.gui import desktop
    from core.gui.startup_splash import run_with_splash

    picker_splash_visibility = []
    observed = {}
    real_create = desktop.create_desktop_window

    def create_with_pending_input(**kwargs):
        window = real_create(**kwargs)

        def before_handoff():
            QtTest.QTest.keyClick(window.paper_drop, QtCore.Qt.Key.Key_Return)
            observed["pickers_before_handoff"] = len(picker_splash_visibility)

        def after_handoff():
            if app._callimachus_startup_session.splash.isVisible():
                QtCore.QTimer.singleShot(10, after_handoff)
                return
            observed["splash_closed"] = True

            def use_after_handoff():
                QtTest.QTest.keyClick(window.paper_drop, QtCore.Qt.Key.Key_Return)
                window.close()

            QtCore.QTimer.singleShot(0, use_after_handoff)

        QtCore.QTimer.singleShot(0, before_handoff)
        QtCore.QTimer.singleShot(10, after_handoff)
        return window

    def picker(*_args, **_kwargs):
        picker_splash_visibility.append(app._callimachus_startup_session.splash.isVisible())
        return "", ""

    monkeypatch.setattr(desktop, "create_desktop_window", create_with_pending_input)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", picker)
    previous_quit_setting = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(True)
    watchdog = QtCore.QTimer(app)
    watchdog.setSingleShot(True)
    watchdog.timeout.connect(lambda: app.exit(99))
    try:
        watchdog.start(30000)
        assert run_with_splash(
            prepare=lambda: None,
            start=lambda: desktop.run_desktop(language="en", background_loading=False),
        ) == 0
    finally:
        watchdog.stop()
        app.setQuitOnLastWindowClosed(previous_quit_setting)
    assert observed == {"pickers_before_handoff": 0, "splash_closed": True}
    assert picker_splash_visibility == [False]


def _row(dialog, index):
    return dialog._row_widgets[index]


def _open_identity_editor(app, QtWidgets, dialog, index):
    _row(dialog, index).review_button.click()
    app.processEvents()
    return dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor")


def _verify_edited_row(app, QtWidgets, dialog, index=0, **changes):
    editor = _open_identity_editor(app, QtWidgets, dialog, index)
    for field, value in changes.items():
        editor.findChild(QtWidgets.QLineEdit, f"libraryIdentity{field}").setText(value)
    editor.findChild(QtWidgets.QPushButton, "libraryIdentityOk").click()
    assert _events_until(app, lambda: dialog._rows[index].get("status") == "identified" and not dialog._busy)


def test_library_import_multiple_files_review_edit_and_explicit_save(monkeypatch, tmp_path):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    imported = []
    saved = []
    cache_calls = []
    import_thread = []
    paths = [str(tmp_path / "one.pdf"), str(tmp_path / "two.pdf")]
    rows = [
        {
            "file": path,
            "sha256": f"sha-{index}",
            "status": "identified" if index == 0 else "unidentified",
            "title": f"Title {index}",
            "doi": "",
            "pmid": "",
            "year": "",
            "authors": "",
            "method": "local metadata" if index == 0 else "none",
            "reason": "Needs review" if index else "Embedded DOI",
            "score": 0.4 if index else 1.0,
            "private_source": f"source-{index}",
        }
        for index, path in enumerate(paths)
    ]

    def import_callback(received, _progress):
        import_thread.append(threading.current_thread())
        imported.extend(received)
        return rows

    def save_callback(received, _progress):
        saved.extend(received)
        return [dict(row, status="stored") for row in received]

    monkeypatch.setattr(
        QtWidgets.QFileDialog,
        "getOpenFileNames",
        lambda *_args, **_kwargs: (paths, "PDF files (*.pdf)"),
    )
    window = create_window(
        library_import_callback=import_callback,
        library_save_callback=save_callback,
        library_identity_callback=lambda row, _scheme, _identifier: dict(row, status="identified", reason=None, reason_code=None),
        cache_loader=lambda: cache_calls.append(True) or [
            {"work_id": "stored-work", "title": "Edited title", "tier": "fulltext"}
        ],
    )
    window.library_import_button.menu().actions()[0].trigger()
    assert _events_until(app, lambda: window._library_dialog is not None)
    assert imported == paths
    assert import_thread and import_thread[0] is not threading.current_thread()
    dialog = window._library_dialog
    assert len(dialog._row_widgets) == 2
    assert _row(dialog, 0).title.full_text() == "Title 0"
    from core.gui.desktop import load_translations
    assert _row(dialog, 1).reason.text() == load_translations("en")["library_reason_generic"]
    assert _row(dialog, 0).checkbox.isChecked()  # a Ready row starts selected; the other one is not eligible
    assert not _row(dialog, 1).checkbox.isEnabled() and not _row(dialog, 1).checkbox.isChecked()

    _row(dialog, 0).checkbox.setChecked(False)
    _row(dialog, 0).checkbox.setChecked(True)
    assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is None  # no inline editing without Review
    _verify_edited_row(app, QtWidgets, dialog, Title="Edited title", Doi="10.1000/example")
    _row(dialog, 0).checkbox.setChecked(True)
    cache_calls.clear()
    dialog.save_button.click()
    assert _events_until(app, lambda: not window._library_busy)
    assert len(saved) == 1
    assert saved[0]["title"] == "Edited title"
    assert saved[0]["doi"] == "10.1000/example"
    assert saved[0]["sha256"] == "sha-0"
    assert saved[0]["private_source"] == "source-0"
    assert not dialog.isVisible() and window._library_dialog is None
    assert window.library_progress.text() == load_translations("en")["library_save_done"].format(count=1, failed=0)
    assert cache_calls == [True]
    assert window.cache_table.rowCount() == 1
    window.close()


def test_library_folder_and_cancel_choices(monkeypatch, tmp_path):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    imported = []
    folder = str(tmp_path / "pdf-folder")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileNames", lambda *_a, **_k: ([], ""))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: folder)
    folder_row = {
        "file": folder, "sha256": "folder", "status": "needs_review",
        "title": "", "method": None,
    }
    window = create_window(
        library_import_callback=lambda paths, _progress: imported.extend(paths) or [folder_row]
    )
    window.library_import_button.menu().actions()[0].trigger()
    app.processEvents()
    assert imported == []
    window.library_import_button.menu().actions()[1].trigger()
    assert _events_until(app, lambda: window._library_dialog is not None)
    assert imported == [folder]
    window.close()


@pytest.mark.parametrize("existing_count,file_count", [(0, 2), (2, 2), (2, 250)])
def test_import_progress_prepends_paged_placeholders_and_counts_completed_pdfs(
    monkeypatch, existing_count, file_count,
):
    app, QtCore, _QtWidgets, create_window = _qt(monkeypatch)
    advance = threading.Event()
    finish = threading.Event()
    paths = [f"paper-{index}.pdf" for index in range(file_count)]
    existing = [{"work_id": str(index), "title": f"Stored {index}", "tier": "fulltext"}
                for index in range(existing_count)]

    def inspect(received, progress):
        assert received == paths
        progress({"stage": "queued", "files": paths, "completed": 0, "total": file_count})
        progress({"stage": "extracting", "index": 0, "file": paths[0], "completed": 0, "total": file_count})
        assert advance.wait(5)
        progress({"stage": "processed", "index": 0, "file": paths[0], "completed": 1, "total": file_count})
        progress({"stage": "identifying", "index": 1, "file": paths[1], "completed": 1, "total": file_count})
        assert finish.wait(5)
        return [{"file": path, "status": "needs_review"} for path in paths]

    window = create_window(
        library_import_callback=inspect, cache_loader=lambda: existing,
        background_loading=file_count > 2,
    )
    window.resize(1000, 700)
    window.show()
    window.navigation.setCurrentRow(2)
    app.processEvents()
    try:
        assert _events_until(app, lambda: window._cache_rows == existing)
        window._start_library_import(paths)
        assert _events_until(app, lambda: "Extracting text" in window.library_progress.text())
        assert window.library_progress_bar.isVisible()
        assert window.library_progress_bar.maximum() == file_count
        assert window.library_progress_bar.value() == 0
        assert window.cache_table.item(0, 1).text() == paths[0]
        assert window.cache_table.item(0, 2).text() == "Extracting text…"
        assert window.cache_table.cellWidget(0, 3) is not None
        assert window.cache_table.rowCount() <= 80
        assert len(window._library_import_rows) == file_count
        assert window._cache_rows == existing
        if file_count == 2:
            assert window.cache_table.rowCount() == file_count + existing_count
            if existing_count:
                assert window.cache_table.item(2, 1).text() == "Stored 0"
        else:
            assert window.cache_more_button.isVisible()
            previous = window.cache_table.rowCount()
            window._show_more_cache()
            assert previous < window.cache_table.rowCount() < file_count
            window.navigation.setCurrentRow(0)
            window.navigation.setCurrentRow(2)
            assert _events_until(app, lambda: window._cache_rows == existing)
            assert window.cache_stack.currentIndex() == 0
            assert window.cache_table.item(0, 1).text() == paths[0]
            window._advance_spinner()
        window.cache_select_all.click()
        assert len(window._checked_cache_rows()) == existing_count
        assert not window.cache_table.item(0, 0).flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable
        assert window.cache_table.item(0, 0).checkState() != QtCore.Qt.CheckState.Checked
        window.cache_search.setText("no stored item matches this")
        assert window.cache_table.item(0, 1).text() == paths[0]
        advance.set()
        assert _events_until(app, lambda: window.library_progress_bar.value() == 1 and "Identifying the paper" in window.library_progress.text())
        assert window.library_progress_bar.value() < window.library_progress_bar.maximum()
        assert "Identifying the paper" in window.library_progress.text()
        assert paths[1] in window.library_progress.text()
        assert window.cache_table.cellWidget(0, 3) is None
        finish.set()
        assert _events_until(app, lambda: window._library_dialog is not None)
        assert not window._library_import_rows
        assert not window._library_skeleton_effects
        assert window.library_progress_bar.isHidden()
        window.cache_search.clear()
        assert window.cache_table.rowCount() == existing_count
    finally:
        advance.set()
        finish.set()
        _events_until(app, lambda: not window._library_busy)
        window.close()


def test_failed_import_clears_placeholders_and_preserves_library(monkeypatch):
    app, _QtCore, QtWidgets, create_window = _qt(monkeypatch)
    finish = threading.Event()
    warnings = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *_args: warnings.append(True))

    def inspect(_paths, progress):
        progress({"stage": "queued", "files": ["broken.pdf"], "completed": 0, "total": 1})
        assert finish.wait(5)
        raise RuntimeError("private diagnostic")

    existing = [{"work_id": "old", "title": "Existing", "tier": "fulltext"}]
    window = create_window(library_import_callback=inspect, cache_loader=lambda: existing)
    try:
        window._start_library_import(["broken.pdf"])
        assert _events_until(app, lambda: len(window._library_import_rows) == 1)
        finish.set()
        assert _events_until(app, lambda: not window._library_busy)
        assert warnings == [True]
        assert window._library_dialog is None
        assert window.library_progress_bar.isHidden()
        assert not window._library_import_rows
        assert not window._library_skeleton_effects
        assert window.cache_table.rowCount() == 1
        assert window.cache_table.item(0, 1).text() == "Existing"
        assert "private diagnostic" not in window.library_progress.text()
    finally:
        finish.set()
        _events_until(app, lambda: not window._library_busy)
        window.close()


def test_save_closes_review_and_keeps_progress_and_navigation_responsive(monkeypatch):
    app, QtCore, _QtWidgets, create_window = _qt(monkeypatch)
    finish = threading.Event()
    rows = [{"file": f"paper-{index}.pdf", "status": "identified", "_file_id": str(index)}
            for index in range(2)]

    def save(received, progress):
        progress({"stage": "extracting", "index": 1, "file": received[1]["file"], "completed": 1, "total": 2})
        assert finish.wait(5)
        return [dict(row, status="stored") for row in received]

    window = create_window(library_import_callback=lambda _paths, _progress: rows, library_save_callback=save)
    try:
        window._start_library_import([row["file"] for row in rows])
        assert _events_until(app, lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        for index in range(2):
            _row(dialog, index).checkbox.setChecked(True)
        dialog.save_button.click()
        assert not dialog.isVisible() and window._library_dialog is None
        assert _events_until(app, lambda: window.library_progress_bar.value() == 1)
        assert not window.library_progress_bar.isHidden()
        assert window.library_progress_bar.maximum() == 2
        assert "Extracting text" in window.library_progress.text()
        assert rows[1]["file"] in window.library_progress.text()
        window.navigation.setCurrentRow(3)
        app.processEvents()
        assert window._page_index == 3
        assert window._library_busy
        ticked = []
        QtCore.QTimer.singleShot(0, lambda: ticked.append(True))
        assert _events_until(app, lambda: bool(ticked))
        finish.set()
        assert _events_until(app, lambda: not window._library_busy)
        assert window.library_progress_bar.isHidden()
        assert "2" in window.library_progress.text()
        assert window._library_dialog is None
    finally:
        finish.set()
        _events_until(app, lambda: not window._library_busy)
        window.close()


def test_library_background_save_error_is_visible_and_pending_review_reopens(monkeypatch):
    app, QtCore, _QtWidgets, create_window = _qt(monkeypatch)
    source = {
        "file": "paper.pdf", "sha256": "sha", "status": "needs_review",
        "title": "Original", "doi": "", "pmid": "", "year": "",
        "authors": "", "method": "metadata", "reason": "Ambiguous",
        "score": 0.4,
    }
    attempts = []

    def fail_save(rows, _progress):
        attempts.extend(rows)
        raise RuntimeError("storage unavailable")

    window = create_window(
        library_pending_loader=lambda: [source],
        library_save_callback=fail_save,
        library_identity_callback=lambda row, _scheme, _identifier: dict(row, status="identified", reason=None, reason_code=None),
    )
    window.library_pending_button.click()
    assert _events_until(app, lambda: window._library_dialog is not None)
    dialog = window._library_dialog
    _verify_edited_row(app, _QtWidgets, dialog, Title="Corrected title")
    _row(dialog, 0).checkbox.setChecked(True)
    dialog.save_button.click()
    assert _events_until(app, lambda: not window._library_busy)
    assert attempts[0]["title"] == "Corrected title"
    from core.gui.desktop import load_translations
    error_text = load_translations("en")
    assert not dialog.isVisible() and window._library_dialog is None
    assert window.library_progress.text() == error_text["library_save_error"].format(
        reason=error_text["library_operation_failed"]
    )
    window.library_pending_button.click()
    assert _events_until(app, lambda: window._library_dialog is not None)
    assert window._library_dialog is not dialog
    assert all(row.review_button.isEnabled() for row in window._library_dialog._row_widgets)
    window.close()


def test_library_empty_folder_reports_no_supported_documents(monkeypatch):
    app, _QtCore, QtWidgets, create_window = _qt(monkeypatch)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *_a, **_k: "folder")
    window = create_window(library_import_callback=lambda _paths, _progress: [])
    window.library_import_button.menu().actions()[1].trigger()
    assert _events_until(app, lambda: not window._library_busy)
    assert window.library_progress.text() == "No supported documents were found in that selection."
    assert window._library_dialog is None
    window.close()


def test_library_save_results_match_session_and_file_tokens(monkeypatch):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    base = {
        "sha256": "same-sha", "_file_id": "same-sha", "file": "paper.pdf",
        "title": "Paper", "status": "identified", "method": "pymupdf",
    }
    rows = [dict(base, _session_id="session-one"), dict(base, _session_id="session-two")]

    attempts = []
    pending_rows = []

    def save(received, _progress):
        attempts.append([row["_session_id"] for row in received])
        if len(received) == 1:
            return [dict(received[0], status="stored", reason="")]
        outcomes = [
            dict(received[1], status="needs_review", reason="Needs a year"),
            dict(received[0], status="stored", reason=""),
        ]
        pending_rows[:] = [outcomes[0]]
        return outcomes

    window = create_window(
        library_import_callback=lambda _paths, _progress: rows,
        library_save_callback=save,
        library_pending_loader=lambda: pending_rows,
        library_identity_callback=lambda row, _scheme, _identifier: dict(row, status="identified", reason=None, reason_code=None),
    )
    window._start_library_import(["paper.pdf"])
    assert _events_until(app, lambda: window._library_dialog is not None)
    dialog = window._library_dialog
    for index in range(2):
        _row(dialog, index).checkbox.setChecked(True)
    dialog.save_button.click()
    assert _events_until(app, lambda: not window._library_busy)
    assert not dialog.isVisible() and window._library_dialog is None
    from core.gui.desktop import load_translations
    assert window.library_progress.text() == load_translations("en")["library_save_done"].format(count=1, failed=1)
    window.library_pending_button.click()
    assert _events_until(app, lambda: window._library_dialog is not None)
    dialog = window._library_dialog
    assert dialog._rows[0]["_session_id"] == "session-two"
    assert not _row(dialog, 0).checkbox.isEnabled()
    _verify_edited_row(app, QtWidgets, dialog)
    _row(dialog, 0).checkbox.setChecked(True)
    dialog.save_button.click()
    assert _events_until(app, lambda: not window._library_busy)
    assert attempts == [["session-one", "session-two"], ["session-two"]]
    assert not dialog.isVisible() and window._library_dialog is None
    assert window.library_progress.text() == load_translations("en")["library_save_done"].format(count=1, failed=0)
    window.close()


@pytest.mark.parametrize("scheme,identifier,suffix", [
    ("doi", "10.1234/manual", "Doi"),
    ("pmid", "123456", "Pmid"),
    ("pmcid", "PMC123456", "Pmcid"),
    ("arxiv", "2401.12345", "Arxiv"),
    ("isbn", "9780306406157", "Isbn"),
])
def test_identifier_lookup_fills_fields_and_enables_only_verified_rows(monkeypatch, scheme, identifier, suffix):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    finish = threading.Event()
    received = []
    saved = []
    original = {"file": "paper.pdf", "status": "needs_review", "title": "Uncertain",
                "_session_id": "session", "_file_id": "file", "sha256": "digest"}

    def review(row, kind, value):
        received.append((dict(row), kind, value, threading.current_thread()))
        assert finish.wait(5)
        return dict(row, title="Verified paper title", authors="Researcher, Ada", year=2024,
                    status="identified", reason=None, reason_code=None)

    window = create_window(
        library_pending_loader=lambda: [original], library_identity_callback=review,
        library_save_callback=lambda rows, _progress: saved.extend(rows) or [],
    )
    try:
        window._review_library_pending()
        assert _events_until(app, lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        assert not dialog.save_button.isEnabled()
        dialog.select_all.click()
        assert dialog.selected_rows() == []
        editor = _open_identity_editor(app, QtWidgets, dialog, 0)
        editor.findChild(QtWidgets.QPushButton, f"libraryIdentitySegment{suffix}").click()
        field = editor.findChild(QtWidgets.QLineEdit, f"libraryIdentity{suffix}")  # storage behind the shared input
        shared = editor.findChild(QtWidgets.QLineEdit, "libraryIdentityIdentifier")
        shared.setText(identifier)
        shared.textEdited.emit(identifier)
        lookup = editor.findChild(QtWidgets.QPushButton, "libraryIdentityLookup")
        lookup.click()
        assert _events_until(app, lambda: bool(received))
        assert received[0][1:3] == (scheme, identifier)
        assert received[0][3] is not threading.current_thread()
        assert not lookup.isEnabled() and not shared.isEnabled()
        # The editor cannot be dismissed while the lookup is running.
        assert not editor.findChild(QtWidgets.QPushButton, "libraryIdentityCancel").isEnabled()
        assert not _row(dialog, 0).review_button.isEnabled()
        assert editor.isVisible()
        assert not dialog.save_button.isEnabled()
        finish.set()
        assert _events_until(app, lambda: not window._library_busy)
        assert editor.findChild(QtWidgets.QLineEdit, "libraryIdentityTitle").text() == "Verified paper title"
        assert editor.findChild(QtWidgets.QLineEdit, "libraryIdentityAuthors").text() == "Researcher, Ada"
        assert editor.findChild(QtWidgets.QLineEdit, "libraryIdentityYear").text() == "2024"
        assert field.text() == identifier and shared.text() == identifier
        assert _row(dialog, 0).checkbox.isEnabled()
        _row(dialog, 0).checkbox.setChecked(True)
        assert dialog.save_button.isEnabled()
        selected = dialog.selected_rows()[0]
        assert selected["_session_id"] == "session" and selected["_file_id"] == "file"
        assert saved == []
        assert isinstance(_row(dialog, 0).title, QtWidgets.QLabel)  # read-only text; edits go through the editor
        editor.findChild(QtWidgets.QLineEdit, "libraryIdentityTitle").setText("A later unverified draft")
        assert dialog.selected_rows()[0]["title"] == "Verified paper title"
        editor.close()
        assert dialog.selected_rows()[0]["title"] == "Verified paper title"
    finally:
        finish.set()
        _events_until(app, lambda: not window._library_busy)
        window.close()


@pytest.mark.parametrize("failure", ["provider", "pdf", "token"])
def test_failed_identifier_review_does_not_enable_save_or_expose_diagnostics(monkeypatch, failure):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    original = {"file": "paper.pdf", "status": "needs_review", "title": "Original",
                "_session_id": "session", "_file_id": "file"}

    def review(row, _scheme, _identifier):
        if failure == "provider":
            class Unavailable(RuntimeError):
                reason_code = "identity_metadata_unavailable"
            raise Unavailable("private provider diagnostic")
        if failure == "token":
            return dict(row, _file_id="another-file", title="Wrong token", status="identified")
        return dict(row, title="Different paper", status="needs_review", reason_code="identity_pdf_mismatch")

    window = create_window(
        library_pending_loader=lambda: [original], library_identity_callback=review,
        library_save_callback=lambda _rows, _progress: pytest.fail("unverified PDF must not be saved"),
    )
    try:
        window._review_library_pending()
        assert _events_until(app, lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        editor = _open_identity_editor(app, QtWidgets, dialog, 0)
        editor.findChild(QtWidgets.QLineEdit, "libraryIdentityDoi").setText("10.1234/requested")
        editor.findChild(QtWidgets.QPushButton, "libraryIdentitySegmentDoi").click()  # no type is preselected
        editor.findChild(QtWidgets.QPushButton, "libraryIdentityLookup").click()
        assert _events_until(app, lambda: not window._library_busy)
        assert not dialog.save_button.isEnabled()
        assert not _row(dialog, 0).checkbox.isEnabled()
        assert "private provider diagnostic" not in editor.findChild(QtWidgets.QLabel, "libraryIdentityStatus").text()
        assert editor.findChild(QtWidgets.QPushButton, "libraryIdentityLookup").isEnabled()
        if failure != "pdf":
            assert editor.findChild(QtWidgets.QLineEdit, "libraryIdentityTitle").text() == "Original"
    finally:
        _events_until(app, lambda: not window._library_busy)
        window.close()


def test_identity_ok_commits_unchanged_lookup_without_second_review_or_save(monkeypatch):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    calls = []
    saved = []
    original = {
        "file": "paper.pdf", "status": "needs_review", "title": "Uncertain",
        "_session_id": "session", "_file_id": "file", "sha256": "digest",
    }

    def review(row, scheme, identifier):
        calls.append((dict(row), scheme, identifier))
        assert scheme == "doi"
        return dict(
            row, title="Accepted DOI Work", doi=identifier,
            authors="Ada Researcher", year=2024, status="identified",
            reason=None, reason_code=None,
        )

    window = create_window(
        library_pending_loader=lambda: [original],
        library_identity_callback=review,
        library_save_callback=lambda rows, _progress: saved.extend(rows) or [],
    )
    try:
        window._review_library_pending()
        assert _events_until(app, lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        editor = _open_identity_editor(app, QtWidgets, dialog, 0)
        editor.findChild(QtWidgets.QLineEdit, "libraryIdentityDoi").setText(
            "10.1234/accepted"
        )
        editor.findChild(QtWidgets.QPushButton, "libraryIdentitySegmentDoi").click()  # no type is preselected
        editor.findChild(QtWidgets.QPushButton, "libraryIdentityLookup").click()
        assert _events_until(app, lambda: not window._library_busy)
        assert len(calls) == 1
        assert dialog._rows[0]["status"] == "identified"
        assert not dialog.save_button.isEnabled()

        editor.findChild(QtWidgets.QPushButton, "libraryIdentityOk").click()
        assert not editor.isVisible()
        assert len(calls) == 1
        assert _row(dialog, 0).checkbox.isChecked()
        assert dialog.selected_rows()[0]["doi"] == "10.1234/accepted"
        assert dialog.save_button.isEnabled()
        assert saved == []
    finally:
        window.close()
        app.processEvents()


def test_identity_ok_manually_attests_inconclusive_lookup_and_selects_for_save(monkeypatch):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    calls = []
    saved = []
    original = {
        "file": "paper.pdf", "status": "needs_review", "title": "Uncertain",
        "_session_id": "session", "_file_id": "file", "sha256": "digest",
    }

    def review(row, scheme, identifier):
        calls.append((dict(row), scheme, identifier))
        if scheme:
            return dict(
                row, title="DOI Metadata Candidate", doi=identifier,
                status="needs_review", reason_code="identity_inconclusive",
            )
        assert row.get("_operator_attested") is True
        return dict(row, status="identified", reason=None, reason_code=None)

    window = create_window(
        library_pending_loader=lambda: [original],
        library_identity_callback=review,
        library_save_callback=lambda rows, _progress: saved.extend(rows) or [],
    )
    try:
        window._review_library_pending()
        assert _events_until(app, lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        editor = _open_identity_editor(app, QtWidgets, dialog, 0)
        editor.findChild(QtWidgets.QLineEdit, "libraryIdentityDoi").setText(
            "10.1234/manual-attestation"
        )
        editor.findChild(QtWidgets.QPushButton, "libraryIdentitySegmentDoi").click()  # no type is preselected
        editor.findChild(QtWidgets.QPushButton, "libraryIdentityLookup").click()
        assert _events_until(app, lambda: not window._library_busy)
        assert dialog._rows[0]["status"] == "needs_review"
        assert not dialog.save_button.isEnabled()

        editor.findChild(QtWidgets.QLineEdit, "libraryIdentityTitle").setText("Operator corrected title")
        editor.findChild(QtWidgets.QPushButton, "libraryIdentityOk").click()
        assert _events_until(app, lambda: not window._library_busy)
        assert len(calls) == 2
        assert calls[1][0]["title"] == "Operator corrected title"
        assert calls[1][1:] == ("", "")
        assert calls[1][0]["_operator_attested"] is True
        assert not editor.isVisible()
        assert _row(dialog, 0).checkbox.isChecked()
        assert dialog.selected_rows()[0]["doi"] == "10.1234/manual-attestation"
        assert dialog.save_button.isEnabled()
        assert saved == []
    finally:
        window.close()
        app.processEvents()


def test_identity_cancel_does_not_attest_or_select_lookup_result(monkeypatch):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    calls = []
    saved = []
    original = {
        "file": "paper.pdf", "status": "needs_review", "title": "Uncertain",
        "_session_id": "session", "_file_id": "file", "sha256": "digest",
    }

    def review(row, scheme, identifier):
        calls.append((dict(row), scheme, identifier))
        return dict(
            row, title="Accepted DOI Work", doi=identifier,
            status="identified", reason=None, reason_code=None,
        )

    window = create_window(
        library_pending_loader=lambda: [original],
        library_identity_callback=review,
        library_save_callback=lambda rows, _progress: saved.extend(rows) or [],
    )
    try:
        window._review_library_pending()
        assert _events_until(app, lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        editor = _open_identity_editor(app, QtWidgets, dialog, 0)
        editor.findChild(QtWidgets.QLineEdit, "libraryIdentityDoi").setText(
            "10.1234/cancelled-identity"
        )
        editor.findChild(QtWidgets.QPushButton, "libraryIdentitySegmentDoi").click()  # no type is preselected
        editor.findChild(QtWidgets.QPushButton, "libraryIdentityLookup").click()
        assert _events_until(app, lambda: not window._library_busy)
        assert dialog._rows[0]["status"] == "identified"
        editor.findChild(QtWidgets.QLineEdit, "libraryIdentityTitle").setText(
            "Unsubmitted draft"
        )
        editor.findChild(QtWidgets.QPushButton, "libraryIdentityCancel").click()

        assert len(calls) == 1
        assert not editor.isVisible()
        assert not _row(dialog, 0).checkbox.isChecked()
        assert dialog.selected_rows() == []
        assert not dialog.save_button.isEnabled()
        assert dialog._rows[0]["title"] == "Accepted DOI Work"
        assert saved == []
    finally:
        window.close()
        app.processEvents()


def test_library_reason_cell_hides_diagnostics_and_leaves_success_blank(monkeypatch):
    app, QtCore, QtWidgets, _create_window = _qt(monkeypatch)
    from core.gui.desktop import load_translations
    from core.gui.reviews.library import create_library_review_dialog

    text = load_translations("en")
    diagnostic = "Private parser diagnostic"
    dialog = create_library_review_dialog(QtCore, QtWidgets, text, [
        {"file": "identified.pdf", "status": "identified", "reason": None},
        {"file": "legacy-failure.pdf", "status": "needs_review", "reason": diagnostic},
        {
            "file": "future-case.pdf", "status": "needs_review",
            "reason_code": "unrecognized_backend_code", "reason": diagnostic,
        },
    ])
    try:
        assert _row(dialog, 0).reason.text() == text["library_status_identified"]  # success shows no failure reason
        assert _row(dialog, 1).reason.text() == text["library_reason_generic"]
        assert _row(dialog, 2).reason.text() == text["library_reason_generic"]
        assert all(
            diagnostic not in _row(dialog, index).reason.toolTip()
            and diagnostic not in _row(dialog, index).reason.text()
            for index in range(len(dialog._row_widgets))
        )
    finally:
        dialog.close()
        app.processEvents()


@pytest.mark.parametrize("opens", [True, False])
def test_review_open_file_uses_original_path_and_reports_failure(monkeypatch, tmp_path, opens):
    app, QtCore, QtWidgets, create_window = _qt(monkeypatch)
    path = str(tmp_path / "document with spaces.pdf")
    opened, warnings = [], []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *args: warnings.append(args))
    def opener(value):
        opened.append(value)
        return opens
    window = create_window(
        library_pending_loader=lambda: [{"file": path, "status": "identified", "title": "Paper"}],
        open_path_callback=opener,
    )
    try:
        window.library_pending_button.click()
        assert _events_until(app, lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        editor = _open_identity_editor(app, QtWidgets, dialog, 0)
        assert editor is not None and editor.isVisible()
        editor.findChild(QtWidgets.QPushButton, "libraryIdentityCancel").click()
        app.processEvents()
        assert dialog.findChild(QtWidgets.QFrame, "libraryIdentityEditor") is None
        _row(dialog, 0).file_link.activated.emit()
        assert opened == [path]
        assert len(warnings) == (0 if opens else 1)
        if warnings:
            assert path in warnings[0][2]
    finally:
        window.close()


def test_empty_pending_load_clears_stale_badge_without_opening_review(monkeypatch):
    app, C, W, create_window = _qt(monkeypatch)
    from core.gui.presentation.library_history import set_pending_count

    window = create_window(library_pending_loader=lambda: [])
    set_pending_count(window, 1)
    try:
        window._review_library_pending()
        assert _events_until(app, lambda: not window._library_busy)
        assert window._atlas_library_pending_count == 0
        assert window._atlas_library_pending_banner.isHidden()
        assert window._library_dialog is None
    finally:
        window.close()


@pytest.mark.parametrize("remaining", [0, 2])
def test_library_save_refreshes_badge_from_authoritative_pending_rows(monkeypatch, remaining):
    app, C, W, create_window = _qt(monkeypatch)
    pending = [{"file": f"pending-{i}.pdf", "status": "needs_review"} for i in range(remaining)]
    entered, release = threading.Event(), threading.Event()
    def save(rows, _progress):
        entered.set()
        assert release.wait(3)
        return [dict(row, status="stored") for row in rows]
    window = create_window(library_pending_loader=lambda: pending, library_save_callback=save)
    try:
        window._save_library_rows([{"file": "selected.pdf", "status": "identified"}])
        assert entered.wait(2)
        # The selected-row count must never stand in for the pending inventory.
        assert getattr(window, "_atlas_library_pending_count", None) is None
        release.set()
        assert _events_until(app, lambda: not window._library_busy)
        assert window._atlas_library_pending_count == remaining
        assert window._library_dialog is None
    finally:
        release.set()
        window.close()


def test_pending_count_completion_cannot_finish_active_operation_or_replace_newer_count(monkeypatch):
    app, C, W, create_window = _qt(monkeypatch)
    window = create_window()
    try:
        window._library_pending_generation = 2
        window._set_library_busy(True)
        window._library_completed("pending_count", {"generation": 2, "count": 3}, None)
        assert window._library_busy and window._atlas_library_pending_count == 3
        window._library_completed("pending_count", {"generation": 1, "count": 0}, None)
        assert window._library_busy and window._atlas_library_pending_count == 3
        assert window._library_dialog is None
    finally:
        window._set_library_busy(False)
        window.close()


@pytest.mark.parametrize("paged", (False, True))
def test_library_doi_url_search_survives_gui_filtering(monkeypatch, tmp_path, paged):
    app, _QtCore, _QtWidgets, create_window = _qt(monkeypatch)
    from core.app.desktop import load_cache_page, load_cache_inventory
    from core.fetch.storage import content_store

    run = str(tmp_path / "synthetic-run")
    env = {content_store.ENV_STATE_DIR: str(tmp_path / "synthetic-store")}
    monkeypatch.setenv(content_store.ENV_STATE_DIR, env[content_store.ENV_STATE_DIR])
    target = {"doi": "10.1000/gui-target", "title": "Synthetic target", "year": 2020}
    other = {"doi": "10.1000/gui-target-extra", "title": "Other synthetic item", "year": 2021}
    for ref in (target, other):
        content_store.record_parsed_text(run, ref, "abstract", "fixture", "synthetic abstract", environ=env)
    content_store.record_parsed_text(run, target, "fulltext", "fixture", "synthetic fulltext", environ=env)
    kwargs = {"cache_loader": lambda: load_cache_inventory(run, environ=env)}
    if paged:
        kwargs["cache_page_loader"] = lambda offset, limit, **filters: load_cache_page(
            run, environ=env, offset=offset, limit=limit, **filters)
        kwargs["background_loading"] = True
    window = create_window(**kwargs)
    window.show()
    window.navigation.setCurrentRow(2)
    try:
        assert _events_until(app, lambda: window.cache_table.rowCount() == 2)
        window.cache_search.setText("HTTPS://DOI.ORG/10.1000/GUI-target")
        assert _events_until(app, lambda: "cache_page" not in window._loading_kinds and window.cache_table.rowCount() == 1)
        assert window.cache_table.item(0, 1).text() == target["title"]
        if paged:
            assert window._atlas_cache_total == 1 and not window.cache_more_button.isVisible()
        window.cache_search.setText("missing-doi")
        assert _events_until(app, lambda: "cache_page" not in window._loading_kinds and window.cache_table.rowCount() == 0)
        window.cache_search.clear()
        assert _events_until(app, lambda: "cache_page" not in window._loading_kinds and window.cache_table.rowCount() == 2)
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("error, expected", [
    ({"reason_code": "bibliography_identity_conflict",
      "reason_params": {"record": 2, "field": "DOI", "value": "10.5555/gb.dup"}},
     "the DOI of entry 2 (10.5555/gb.dup) already belongs to a different work"),
    ({"reason_code": None, "reason_params": {}}, "The bibliography could not be processed."),
], ids=["identity-conflict", "other-failure"])
def test_a_refused_bibliography_import_names_the_conflicting_entry(monkeypatch, error, expected):
    # B7-03: an entry carrying another work's identifier is refused with its own warning.
    app, C, W, create_window = _qt(monkeypatch)
    window = create_window()
    notices = []
    try:
        monkeypatch.setattr(window, "_show_library_transfer_notice",
                            lambda message, **_kwargs: notices.append(message))
        window._library_completed("bibliography_import", None, error)
        assert len(notices) == 1 and expected in notices[0]
    finally:
        window.close()


@pytest.mark.parametrize("save", [True, False])
def test_library_select_all_takes_only_shown_rows_after_an_import(monkeypatch, save):
    app, QtCore, _W, create_window = _qt(monkeypatch)
    works = [{"work_id": f"w{i:02}", "title": f"Stored {i}", "tier": "fulltext"}
             for i in range(60)]

    def cache_page(offset, limit, *, query="", tier=""):
        rows = [dict(row) for row in works[offset:offset + limit]]
        return {"rows": rows, "total": len(works), "has_more": offset + limit < len(works)}

    def save_callback(rows, _progress):
        works.append({"work_id": "new", "title": "Imported", "tier": "fulltext"})
        return [dict(row, status="stored") for row in rows]

    def import_callback(paths, progress):
        progress({"stage": "queued", "files": paths, "total": 1})
        return [{"file": paths[0], "status": "identified"}]

    window = create_window(
        background_loading=True, latest_loader=lambda: None,
        cache_page_loader=cache_page, cache_loader=lambda: [dict(row) for row in works],
        library_import_callback=import_callback,
        library_save_callback=save_callback,
    )
    try:
        window.resize(1000, 700)
        window.show()
        window.navigation.setCurrentRow(2)
        assert _events_until(app, lambda: window._cache_rows)
        batch = len(window._cache_rows)
        window._show_more_cache()
        assert _events_until(app, lambda: len(window._cache_rows) == 2 * batch)

        window._start_library_import(["paper.pdf"])
        assert _events_until(app, lambda: window._library_dialog is not None)
        assert window.cache_table.rowCount() == len(window._cache_rows) == 2 * batch
        if save:
            window._save_library_rows([{"file": "paper.pdf", "status": "identified"}])
            assert _events_until(
                app, lambda: not window._library_busy and len(works) == 61
                and len(window._cache_rows) == batch
                and "cache_page" not in window._loading_kinds)
        else:
            window._library_dialog.close()

        shown = window.cache_table.rowCount()
        assert shown == len(window._cache_rows) < len(works)
        assert window._atlas_cache_total == len(works)
        assert window.cache_more_button.isVisible()
        window.cache_select_all.click()
        assert len(window._checked_cache_rows()) == shown
        assert len(window._cache_delete_targets()) == shown
        assert window._atlas_library_selected_label.text().startswith(f"{shown} ")
    finally:
        window.close()
