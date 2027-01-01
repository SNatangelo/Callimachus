# tests/test_guided_fetch_gui_optional.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from core.gui import GuidedFetchViewModel
from core.gui import launcher
from core.gui.launcher import launch_guided_fetch


@pytest.fixture(autouse=True)
def _isolate_browser_capture_service(monkeypatch, tmp_path):
    import core.app.browser_capture as browser_capture

    service_type = browser_capture.BrowserCaptureService
    monkeypatch.setattr(
        browser_capture,
        "BrowserCaptureService",
        lambda: service_type(state_root=tmp_path / "browser-capture-state"),
    )


def _pump_until_qt(app, predicate, timeout=3):
    import time

    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    app.processEvents()
    return predicate()


def _create_pending_browser_capture_run(run_dir):
    from core.infra.db.repository import RunRepository

    run_dir.mkdir()
    repo = RunRepository.create(
        str(run_dir), run_id="guided-capture-ack-test", input_path="refs.txt",
        input_sha256="x", accuracy="standard", style=None, model_id=None,
        http_profile="default", challenge_mode="off", fixture_fingerprint="fixture",
    )
    try:
        repo.replace_parse_payload(
            claims=[],
            references=[{
                "id": "r1", "ref_number": 1,
                "raw_entry": "Doe J. A captured source. Journal of Tests. 2020.",
                "doi": "10.1234/capture.ack", "title": "A captured source",
                "url": "https://example.test/source", "source_type": "article",
            }],
            citations=[],
        )
        repo.upsert_resolve_result("r1", {
            "status": "resolved", "fulltext_exists": "unknown",
            "reference_status_tag": "confirmed", "fabrication_risk": "low",
            "tag_reason": "fixture",
        })
        row = repo._conn.execute(
            "SELECT * FROM reference_entries WHERE ref_id='r1'"
        ).fetchone()
        reference = {field: row[field] for field in (
            "ref_number", "raw_entry", "title", "doi", "pmid", "url", "isbn",
            "year", "source_type", "source_kind", "indexability",
            "source_type_confidence",
        )}
        repo.create_task(
            task_id="fetch:r1", slot="fetch", ref_id="r1", claim_id=None,
            scope=None,
            task_payload={
                "kind": "fetch", "ref_id": "r1", "answer": None,
                "status": "pending", "ref_number": 1, "reference": reference,
                "source_identity": {
                    "reference_status_tag": "confirmed", "fabrication_risk": "low",
                    "tag_reason": "fixture", "matched_title": None,
                    "metadata_match": None,
                },
                "instructions": "Retrieve an auditable source.",
            },
        )
    finally:
        repo.close()


def _confirm_browser_task_capture(service, run_dir, request_id, capture_id, body):
    import base64
    import hashlib
    import uuid

    digest = hashlib.sha256(body).hexdigest()

    def send(kind, **fields):
        result = service.handle_message({
            "id": str(uuid.uuid4()), "version": 1, "type": kind, **fields,
        })
        assert result["ok"], result
        return result["result"]

    send(
        "begin", capture_id=capture_id, request_id=request_id,
        file_name="captured.txt", content_type="text/plain;charset=utf-8",
        source_url="https://example.test/source", role="main", size=len(body),
        sha256=digest,
    )
    send(
        "chunk", capture_id=capture_id, sequence=0,
        data=base64.b64encode(body).decode("ascii"),
    )
    send("commit", capture_id=capture_id)
    send(
        "task_confirm", request_id=request_id, capture_id=capture_id,
        source_tier="fulltext", reason="Selected as the cited paper.", metadata={},
    )
    return next(
        capture for capture in service.pending_task_captures(run_dir=run_dir)
        if capture["capture_id"] == capture_id
    )


def _browser_capture_status(service, capture_id):
    import uuid

    result = service.handle_message({
        "id": str(uuid.uuid4()), "version": 1, "type": "status",
        "capture_id": capture_id,
    })
    assert result["ok"], result
    return result["result"]


def test_gui_modules_are_importable_without_initializing_qt():
    assert GuidedFetchViewModel({"references": []}).rows() == []


def test_browser_queue_and_guided_controller_import_when_playwright_is_unavailable():
    script = '''
import builtins
original_import = builtins.__import__
def block_playwright(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "playwright" or name.startswith("playwright."):
        raise AssertionError("the desktop browser flow must not import Playwright")
    return original_import(name, globals, locals, fromlist, level)
builtins.__import__ = block_playwright
from core.app.guided_fetch import GuidedFetchController
from core.app.browser_capture import queue_task_capture
from core.gui.guided_fetch import create_guided_fetch_window
assert GuidedFetchController is not None and callable(queue_task_capture)
assert callable(create_guided_fetch_window)
'''
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["QT_QPA_PLATFORM"] = "offscreen"
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_selected_browser_action_routes_task_or_identity_through_the_same_button(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtGui, QtWidgets
    from PySide6.QtWidgets import QApplication, QMessageBox
    import core.app.browser_capture as browser_capture
    from core.app.commands import tasks
    from core.gui.guided_fetch import create_guided_fetch_window

    queued_tasks = []
    queued_identity = []
    opened = []
    system_opened = []
    extension_checks = []
    warnings = []
    proceeded = []
    upgrade_requests = []
    flagged_manual_requests = []
    abstract_fetch = {"tier": "abstract", "pending_tasks": [], "tasks": []}
    flagged_fetch = {"tier": None, "pending_tasks": [], "tasks": []}

    def request_fulltext(
        run_dir, ref_id, *, replace_existing=False, allow_flagged_no_text=False,
    ):
        if allow_flagged_no_text:
            flagged_manual_requests.append((run_dir, ref_id))
            flagged_task = {
                "task_kind": "fetch", "task_id": "fetch:guided-fulltext:flagged",
            }
            flagged_fetch["pending_tasks"] = [flagged_task]
            flagged_fetch["tasks"] = [flagged_task]
            return flagged_task["task_id"]
        upgrade_requests.append((run_dir, ref_id))
        task = {"task_kind": "fetch", "task_id": "fetch:guided-fulltext:abstract"}
        abstract_fetch["pending_tasks"] = [task]
        abstract_fetch["tasks"] = [task]

    def queue_capture(run_dir, ref_id, *, service=None, navigation_url=None):
        if ref_id == "abstract":
            assert upgrade_requests == [(run_dir, ref_id)]
        if ref_id == "flagged":
            assert flagged_manual_requests == [(run_dir, ref_id)]
        queued_tasks.append((run_dir, ref_id, navigation_url))
        return {"request_id": "task-request"}

    monkeypatch.setattr(tasks, "request_guided_fulltext", request_fulltext)
    service = browser_capture.BrowserCaptureService()
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda browser=None, *, service=None: (
            extension_checks.append((browser, service)) or {"status": "connected"}
        ),
    )
    monkeypatch.setattr(
        browser_capture, "pending_task_captures",
        lambda run_dir=None, *, service=None: [],
    )
    monkeypatch.setattr(
        browser_capture, "pending_identity_decisions",
        lambda run_dir=None, *, service=None: [],
    )
    monkeypatch.setattr(browser_capture, "queue_task_capture", queue_capture)
    monkeypatch.setattr(
        browser_capture, "queue_identity_review",
        lambda run_dir, ref_id, *, service=None, navigation_url=None: (
            queued_identity.append((run_dir, ref_id, navigation_url))
            or {"request_id": "identity-request"}
        ),
    )
    monkeypatch.setattr(
        browser_capture, "open_task_source",
        lambda request_id, *, service=None: opened.append(request_id),
    )
    monkeypatch.setattr(
        QtGui.QDesktopServices, "openUrl",
        lambda url: system_opened.append(url.toString()) or True,
    )

    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: proceeded.append(True),
        inventory_loader=lambda _run: {"run": {"phase": "fetch", "status": "paused"}, "references": [
            {
                "ref_id": "source", "ref_number": 1,
                "parsed": {"raw_entry": "Smith J (2020) Source."},
                "resolve": {"fulltext_links": [{"url": "https://publisher.example/source.pdf"}]},
                "fetch": {"tier": None, "pending_tasks": [{
                    "task_kind": "fetch", "task_id": "fetch:source",
                }]},
            },
            {
                "ref_id": "identity", "ref_number": 2,
                "parsed": {"raw_entry": "Jones A (2021) Identity."},
                "resolve": {"resolved_identifier": {"type": "doi", "value": "10.1234/identity"}},
                "fetch": {"tier": "fulltext", "pending_tasks": [{
                    "task_kind": "source_identity_attestation",
                    "task_id": "identity:source", "target_sha256": "a" * 64,
                    "reference": {"ref_number": 2, "title": "Identity"},
                    "source_identity": {}, "resolve_identity": {},
                }]},
            },
            {
                "ref_id": "abstract", "ref_number": 3,
                "parsed": {"raw_entry": "Rossi G (2022) Abstract."},
                "resolve": {"status": "resolved", "url": "https://publisher.example/abstract"},
                "fetch": deepcopy(abstract_fetch),
            },
            {
                "ref_id": "full", "ref_number": 4,
                "parsed": {"raw_entry": "Bianchi M (2023) Full text."},
                "resolve": {"status": "resolved", "url": "https://publisher.example/full"},
                "fetch": {"tier": "fulltext", "pending_tasks": []},
            },
            {
                "ref_id": "flagged", "ref_number": 5,
                "parsed": {"raw_entry": "Smith R (1968) Cited title. Science, 159, 56–62."},
                "resolve": {
                    "status": "unverified", "url": "https://pubmed.example/record",
                    "reference_status_tag": "suspected_fabricated",
                    "fabrication_risk": "high",
                    "tag_reason": "another work is recorded at the cited coordinates",
                    "evidence_profile": {
                        "bibliographic_adjudication": {
                            "outcome": "refuted",
                            "refutations": [{
                                "kind": "coordinate_occupied_by_other_work",
                                "field": "coordinates",
                                "cited_value": "Science, 159, 56–62",
                                "observed_value": "Another article at the cited coordinates.",
                                "source": "pubmed_coordinate_occupancy",
                                "basis": "PubMed metadata identifies another article at those coordinates.",
                            }],
                        },
                    },
                },
                "bibliographic_concern": {
                    "level": "reference_refuted", "conclusion": "refuted",
                    "basis": "positive_refutation", "resolver": "pubmed_coordinate_occupancy",
                    "cited_coordinates": "Science, 159, 56–62",
                    "observed_work": "Another article at the cited coordinates.",
                    "refutation_kind": "coordinate_occupied_by_other_work",
                    "refutation_basis": "PubMed metadata identifies another article at those coordinates.",
                },
                "fabrication_suspicion": {
                    "suspected": True, "fabrication_risk": "high",
                    "reason": "another work is recorded at the cited coordinates",
                },
                "fetch": flagged_fetch,
            },
        ]},
    )
    extension_checks_after_init = len(extension_checks)
    confirmation_calls = []
    confirmation_decision = {"allow": True}

    def confirm_replacement(title, message):
        confirmation_calls.append((title, message))
        return confirmation_decision["allow"]

    monkeypatch.setattr(window, "_application_modal_question", confirm_replacement)

    def confirm_chrome_launch(*, replacing_source):
        if replacing_source:
            return confirm_replacement(
                "Replace source", "Are you sure you want to replace this source?",
            )
        return True

    # This test covers browser routing and replacement semantics. The launch
    # confirmation itself is exercised with real buttons in its own test.
    monkeypatch.setattr(window, "_confirm_chrome_launch", confirm_chrome_launch)
    try:
        monkeypatch.setattr(
            window, "_application_modal_warning",
            lambda title, message: warnings.append((title, message)),
        )
        assert " ".join(window.upload_source_button.text().split()) == "Upload or drop source…"
        assert " ".join(window.open_in_browser_button.text().split()) == "Open in Chrome"
        assert " ".join(window.open_in_system_browser_button.text().split()) == "Open in browser"
        assert "does not create or bind a capture request" in window.open_in_system_browser_button.toolTip()
        assert "Choose Open in Chrome" in window.browser_extension_status.toolTip()
        assert "capture destination" in window.browser_extension_status.toolTip()
        assert "available" not in window.browser_extension_status.toolTip().casefold()
        assert " ".join(window.install_extension_button.text().split()) == "Install extension"
        assert not window.open_in_browser_button.icon().isNull()
        assert not hasattr(window, "choose_file")
        assert not hasattr(window, "file_drop_zone")
        assert not hasattr(window, "tier_switch")
        assert not hasattr(window, "submit")

        window.table.selectRow(0)
        window._selected()
        window.open_in_system_browser_button.click()
        assert system_opened == ["https://publisher.example/source.pdf"]
        assert queued_tasks == []
        assert queued_identity == []
        assert upgrade_requests == []
        assert len(extension_checks) == extension_checks_after_init
        window.open_in_browser_button.click()
        assert window._current_ref_id == "source"
        assert queued_tasks == [(str(tmp_path), "source", "https://publisher.example/source.pdf")]
        assert "callimachus" in window.statusBar().currentMessage().casefold()
        assert "toolbar" in window.statusBar().currentMessage().casefold()
        assert "capture panel" in window.statusBar().currentMessage().casefold()

        window.table.selectRow(1)
        window._selected()
        assert not window.upload_source_button.isEnabled()
        window.open_in_browser_button.click()
        assert window._current_ref_id == "identity"
        assert queued_identity == [(str(tmp_path), "identity", "https://doi.org/10.1234/identity")]
        assert opened == ["task-request", "identity-request"]

        window.table.selectRow(2)
        window._selected()
        assert window.upload_source_button.isEnabled()
        window.tabs.setCurrentIndex(1)
        assert window.open_in_browser_button.isEnabled()
        extension_checks_before_system_navigation = len(extension_checks)
        window.open_in_system_browser_button.click()
        assert system_opened[-1] == "https://publisher.example/abstract"
        assert upgrade_requests == []
        assert queued_tasks[-1:] == [(str(tmp_path), "source", "https://publisher.example/source.pdf")]
        assert len(extension_checks) == extension_checks_before_system_navigation
        window.open_in_browser_button.click()
        assert upgrade_requests == [(str(tmp_path), "abstract")]
        assert queued_tasks[-1] == (str(tmp_path), "abstract", "https://publisher.example/abstract")
        assert opened[-1] == "task-request"
        assert window._current_ref_id == "abstract"
        assert window.tabs.currentIndex() == 1

        # A subsequent click follows the existing retrieval request.
        window.open_in_browser_button.click()
        assert upgrade_requests == [(str(tmp_path), "abstract")]
        assert queued_tasks[-2:] == [(str(tmp_path), "abstract", "https://publisher.example/abstract")] * 2
        assert warnings == []

        window.table.selectRow(3)
        window._selected()
        assert window.open_in_browser_button.isEnabled()
        assert window.open_in_system_browser_button.isEnabled()
        assert window.upload_source_button.isEnabled()
        queue_state = (list(queued_tasks), list(queued_identity), list(opened))
        upgrade_state = list(upgrade_requests)
        extension_check_count = len(extension_checks)
        window.open_in_system_browser_button.click()
        assert system_opened[-1] == "https://publisher.example/full"
        assert (queued_tasks, queued_identity, opened) == queue_state
        assert upgrade_requests == upgrade_state
        assert len(extension_checks) == extension_check_count
        confirmation_decision["allow"] = False
        window.open_in_browser_button.click()
        assert confirmation_calls[-1] == (
            "Replace source", "Are you sure you want to replace this source?",
        )
        assert (queued_tasks, queued_identity, opened) == queue_state
        assert upgrade_requests == upgrade_state
        file_dialog_calls = []
        monkeypatch.setattr(
            QtWidgets.QFileDialog, "getOpenFileName",
            lambda *_args, **_kwargs: file_dialog_calls.append(True) or ("", ""),
        )
        window.upload_source_button.click()
        assert file_dialog_calls == []
        assert (queued_tasks, queued_identity, opened) == queue_state
        assert upgrade_requests == upgrade_state

        window.table.selectRow(2)
        window._selected()
        window._proceed_clicked()
        assert warnings and warnings[0][0] == "Identity review required"
        assert proceeded == []

        window.table.selectRow(4)
        window._selected()
        assert window.upload_source_button.isEnabled()
        assert window.open_in_browser_button.isEnabled()
        assert window._detail_views["Parsed"]["fields"]._rows[0][0] == "Citation as received"
        resolved_view = window._detail_views["Resolved"]
        assert "refuted" in resolved_view["message"].text().casefold()
        assert not resolved_view["evidence_group"].isHidden()
        assert not resolved_view["evidence_group"].isChecked()
        evidence_rows = {
            label: value
            for label, value in resolved_view["evidence_fields"]._rows
        }
        assert evidence_rows["Cited coordinates"] == "Science, 159, 56–62"
        assert evidence_rows["Field"] == "coordinates"
        assert evidence_rows["Observed work"] == "Another article at the cited coordinates."
        assert "proof_url" not in str(evidence_rows)
        before_navigation = (list(queued_tasks), list(opened), list(flagged_manual_requests))
        window.open_in_system_browser_button.click()
        assert system_opened[-1] == "https://pubmed.example/record"
        assert (queued_tasks, opened, flagged_manual_requests) == before_navigation
        window.open_in_browser_button.click()
        assert flagged_manual_requests == [(str(tmp_path), "flagged")]
        assert queued_tasks[-1] == (str(tmp_path), "flagged", "https://pubmed.example/record")
        assert opened[-1] == "task-request"
        assert flagged_fetch["pending_tasks"][0]["task_id"] == "fetch:guided-fulltext:flagged"
    finally:
        window.close()
        app.processEvents()




def test_overview_row_refresh_does_not_flash_fetch_actions(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    def reference(ref_id, number):
        return {
            "ref_id": ref_id,
            "ref_number": number,
            "parsed": {
                "title": f"Cited work {number}",
                "raw_entry": f"Cited work {number}.",
            },
            "resolve": {
                "status": "unverified",
                "reference_status_tag": "unverified",
            },
            "fetch": {"tier": "abstract", "pending_tasks": [], "tasks": []},
        }

    inventory = {
        "run": {"phase": "fetch", "status": "paused"},
        "references": [reference("first", 1), reference("selected", 2)],
    }
    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: inventory,
        partial_report=lambda: None,
    )
    window.show()
    app.processEvents()
    window.table.selectRow(1)
    app.processEvents()
    assert window.open_in_browser_button.isEnabled()
    assert window.upload_source_button.isEnabled()

    enabled_changes = []

    class EnabledChangeWatcher(QtCore.QObject):
        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.Type.EnabledChange:
                enabled_changes.append((watched.objectName(), watched.isEnabled()))
            return False

    watcher = EnabledChangeWatcher(window)
    window.open_in_browser_button.installEventFilter(watcher)
    window.upload_source_button.installEventFilter(watcher)
    window._model = GuidedFetchViewModel({
        "run": {"phase": "fetch", "status": "paused"},
        "references": [reference("selected", 2)],
    })
    window._render_rows(select_ref_id="selected")
    window._selected()
    app.processEvents()

    assert window._current_ref_id == "selected"
    assert window.open_in_browser_button.isEnabled()
    assert window.upload_source_button.isEnabled()
    assert enabled_changes == []
    window.close()
    app.processEvents()


def test_chrome_launch_dialog_gates_browser_queue_and_fulltext_request(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from core.app.commands import tasks
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    service = browser_capture.BrowserCaptureService()
    queued_tasks = []
    queued_identity = []
    opened = []
    fulltext_requests = []
    popups = []

    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda browser=None, *, service=None: {
            "status": "disconnected", "extension_installed": True,
        },
    )
    monkeypatch.setattr(browser_capture, "pending_task_captures", lambda *a, **k: [])
    monkeypatch.setattr(browser_capture, "pending_identity_decisions", lambda *a, **k: [])
    monkeypatch.setattr(
        browser_capture, "queue_task_capture",
        lambda run_dir, ref_id, *, service=None, navigation_url=None: (
            queued_tasks.append((run_dir, ref_id, navigation_url))
            or {"request_id": f"task-{ref_id}"}
        ),
    )
    monkeypatch.setattr(
        browser_capture, "queue_identity_review",
        lambda run_dir, ref_id, *, service=None, navigation_url=None: (
            queued_identity.append((run_dir, ref_id, navigation_url))
            or {"request_id": f"identity-{ref_id}"}
        ),
    )
    monkeypatch.setattr(
        browser_capture, "open_task_source",
        lambda request_id, *, service=None: opened.append(request_id),
    )
    monkeypatch.setattr(
        tasks, "request_guided_fulltext",
        lambda run_dir, ref_id, *, replace_existing=False: fulltext_requests.append(
            (run_dir, ref_id, replace_existing)
        ),
    )

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_a, **_k: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {
            "run": {"phase": "fetch", "status": "paused"},
            "references": [
                {
                    "ref_id": "task", "ref_number": 1,
                    "parsed": {"raw_entry": "Smith J (2020) Source."},
                    "resolve": {"url": "https://publisher.example/task"},
                    "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch", "task_id": "fetch:task"}]},
                },
                {
                    "ref_id": "identity", "ref_number": 2,
                    "parsed": {"raw_entry": "Jones A (2021) Identity."},
                    "resolve": {"resolved_identifier": {"type": "doi", "value": "10.1234/identity"}},
                    "fetch": {"tier": "fulltext", "pending_tasks": [{
                        "task_kind": "source_identity_attestation", "task_id": "identity:identity",
                        "target_sha256": "a" * 64, "reference": {"ref_number": 2},
                        "source_identity": {}, "resolve_identity": {},
                    }]},
                },
                {
                    "ref_id": "abstract", "ref_number": 3,
                    "parsed": {"raw_entry": "Rossi G (2022) Abstract."},
                    "resolve": {"url": "https://publisher.example/abstract"},
                    "fetch": {"tier": "abstract", "tasks": [], "pending_tasks": []},
                },
                {
                    "ref_id": "full", "ref_number": 4,
                    "parsed": {"raw_entry": "Bianchi M (2023) Full text."},
                    "resolve": {"url": "https://publisher.example/full"},
                    "fetch": {"tier": "fulltext", "tasks": [], "pending_tasks": []},
                },
            ],
        },
    )
    window._application_modal_warning = lambda title, text: pytest.fail(
        f"Unexpected modal warning: {title}: {text}"
    )

    pending_label = {"value": None}
    pulse_observations = []
    pulse_animations = []
    replacement_confirmations = []
    prepare_modal = window._prepare_browser_modal

    def prepare_and_respond(dialog):
        prepare_modal(dialog)
        if dialog.objectName() == "guidedFetchConfirmationDialog":
            replacement_confirmations.append(dialog)
            cancel = next(
                button for button in dialog.findChildren(QtWidgets.QPushButton)
                if button.text() == "Cancel"
            )
            QtCore.QTimer.singleShot(0, cancel.click)
            return
        if dialog.objectName() != "guidedFetchChromeLaunchDialog":
            return
        label = pending_label["value"]
        popups.append(dialog)
        assert dialog.findChild(
            QtWidgets.QFrame, "guidedFetchChromeToolbarIllustration",
        ) is not None
        icon_label = dialog.findChild(
            QtWidgets.QLabel, "guidedFetchChromeExtensionIcon",
        )
        assert icon_label is not None and not icon_label.pixmap().isNull()
        if len(popups) == 1:
            outline = icon_label.findChild(QtWidgets.QFrame)
            assert outline is not None
            effect = outline.graphicsEffect()
            pulse = outline.findChild(QtCore.QPropertyAnimation)
            assert isinstance(effect, QtWidgets.QGraphicsOpacityEffect)
            assert pulse is not None
            assert pulse.duration() > 800
            icon_geometry = icon_label.geometry()
            outline_geometry = outline.geometry()
            pixmap = icon_label.pixmap()
            pulse_animations.append(pulse)

            def sample_pulse():
                # Drive the animation clock through a full smooth pulse after
                # four complete cycles, independent of timer scheduling.
                for cycle_offset in (130, 325, 650, 975, 1170):
                    pulse.setCurrentTime(4 * pulse.duration() + cycle_offset)
                    pulse_observations.append((
                        pulse.currentTime(), effect.opacity(),
                        icon_label.geometry(), outline.geometry(),
                        icon_label.pixmap().cacheKey(), pixmap.cacheKey(),
                    ))

            QtCore.QTimer.singleShot(100, sample_pulse)
        button = next(
            button for button in dialog.findChildren(QtWidgets.QPushButton)
            if button.text() == label
        )
        QtCore.QTimer.singleShot(950 if len(popups) == 1 else 0, button.click)

    window._prepare_browser_modal = prepare_and_respond

    def choose_modal(label):
        before = len(popups)
        pending_label["value"] = label
        window.open_in_browser_button.click()
        assert len(popups) == before + 1

    try:
        window.table.selectRow(0)
        window._selected()
        choose_modal("Cancel")
        assert queued_tasks == [] and opened == [] and fulltext_requests == []
        assert len(pulse_observations) == 5
        assert [sample[0] for sample in pulse_observations] == [
            4 * pulse_animations[0].duration() + offset
            for offset in (130, 325, 650, 975, 1170)
        ]
        opacities = [sample[1] for sample in pulse_observations]
        assert opacities[0] > opacities[1] > opacities[2]
        assert opacities[2] < opacities[3] < opacities[4]
        assert opacities[0] > 0.8 and opacities[2] < 0.55
        assert pulse_animations[0].loopCount() == -1
        _, _, icon_geometry, outline_geometry, current_pixmap, original_pixmap = pulse_observations[2]
        assert icon_geometry == popups[0].findChild(
            QtWidgets.QLabel, "guidedFetchChromeExtensionIcon",
        ).geometry()
        assert icon_geometry.size() == QtCore.QSize(36, 36)
        assert outline_geometry == QtCore.QRect(0, 0, 36, 36)
        assert current_pixmap == original_pixmap
        assert pulse_animations[0].state() == QtCore.QAbstractAnimation.State.Stopped

        choose_modal("OK")
        assert queued_tasks == [(str(tmp_path), "task", "https://publisher.example/task")]
        assert opened == ["task-task"]
        assert fulltext_requests == []

        window.table.selectRow(1)
        window._selected()
        chrome_prompt_count = len(popups)
        window.open_in_browser_button.click()
        assert len(popups) == chrome_prompt_count
        assert queued_identity == [(
            str(tmp_path), "identity", "https://doi.org/10.1234/identity",
        )]
        assert opened[-1] == "identity-identity"

        window.table.selectRow(2)
        window._selected()
        confirmation_count = len(replacement_confirmations)
        window.open_in_browser_button.click()
        assert len(replacement_confirmations) == confirmation_count + 1
        assert fulltext_requests == []
        assert len(queued_tasks) == 1
        assert len(opened) == 2

        window.table.selectRow(3)
        window._selected()
        confirmation_count = len(replacement_confirmations)
        window.open_in_browser_button.click()
        assert len(replacement_confirmations) == confirmation_count + 1
        body = replacement_confirmations[-1].findChild(
            QtWidgets.QLabel, "messageBody",
        ).text()
        assert "Are you sure you want to replace this source?" in body
        assert fulltext_requests == []
        assert len(queued_tasks) == 1
        assert len(opened) == 2
        assert len(popups) == 2
        assert len(replacement_confirmations) == 2
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("source_input", ["click", "drop", "drop-accepted-close", "drop-ignored-close"])
def test_local_abstract_source_uses_preflight_and_existing_stage_callback(
    monkeypatch, tmp_path, source_input,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtGui, QtWidgets
    from core.app.commands import tasks
    from core.gui import guided_fetch

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    source_file = tmp_path / "abstract.txt"
    source_file.write_text("An abstract for the cited work.", encoding="utf-8")
    submitted = []
    preflight_calls = []
    tier_options = []
    task_requests = []
    file_dialog_calls = []
    monkeypatch.setattr(
        guided_fetch, "_preflight_source_file",
        lambda path, tier, run_dir: (
            preflight_calls.append((path, tier, run_dir)) or "readable"
        ),
    )
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName",
        lambda *_args, **_kwargs: file_dialog_calls.append(True) or (str(source_file), "PDF and text files"),
    )

    def choose_tier(_parent, _title, _prompt, options, *_args):
        tier_options.append(list(options))
        return ("Abstract", True)

    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", choose_tier)
    monkeypatch.setattr(
        tasks, "request_guided_fulltext",
        lambda *_args, **_kwargs: task_requests.append(True),
    )

    def submit_source(ref_id, payload, **kwargs):
        submitted.append((ref_id, payload, kwargs))

    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path),
        submit_source=submit_source,
        proceed=lambda: None,
        inventory_loader=lambda _run: {
            "run": {"phase": "fetch", "status": "paused"},
            "references": [
                {
                    "ref_id": "pending", "ref_number": 1,
                    "parsed": {"title": "Pending work"}, "resolve": {},
                    "fetch": {"tier": None, "pending_tasks": [{
                        "task_kind": "fetch", "task_id": "fetch:pending",
                        "task_generation": 0,
                    }]},
                },
                {
                    "ref_id": "idle", "ref_number": 2,
                    "parsed": {"title": "Idle work"}, "resolve": {},
                    "fetch": {"tier": None, "pending_tasks": []},
                },
            ],
        },
    )
    confirmations = []
    monkeypatch.setattr(
        window, "_application_modal_question",
        lambda title, message: confirmations.append((title, message)) or True,
    )

    def drop_urls(urls):
        mime = QtCore.QMimeData()
        mime.setUrls(urls)
        enter = QtGui.QDragEnterEvent(
            QtCore.QPoint(5, 5), QtCore.Qt.DropAction.CopyAction | QtCore.Qt.DropAction.MoveAction, mime,
            QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.ShiftModifier,
        )
        QtWidgets.QApplication.sendEvent(window.upload_source_button, enter)
        if not enter.isAccepted():
            return False
        drop = QtGui.QDropEvent(
            QtCore.QPointF(5, 5), QtCore.Qt.DropAction.CopyAction | QtCore.Qt.DropAction.MoveAction, mime,
            QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.ShiftModifier,
        )
        QtWidgets.QApplication.sendEvent(window.upload_source_button, drop)
        if drop.isAccepted():
            assert drop.dropAction() == QtCore.Qt.DropAction.CopyAction
        return drop.isAccepted()

    window.show()
    app.processEvents()
    try:
        window.table.selectRow(1)
        window._selected()
        assert not window.upload_source_button.isEnabled()
        if source_input.startswith("drop"):
            assert not drop_urls([QtCore.QUrl.fromLocalFile(str(source_file))])

        window.table.selectRow(0)
        window._selected()
        assert window.upload_source_button.isEnabled()
        if source_input == "click":
            window.upload_source_button.click()
        else:
            source_url = QtCore.QUrl.fromLocalFile(str(source_file))
            assert not drop_urls([QtCore.QUrl("https://example.test/abstract.txt")])
            assert not drop_urls([source_url, source_url])
            unsupported = tmp_path / "unsupported.csv"
            unsupported.write_text("not a supported source", encoding="utf-8")
            assert not drop_urls([QtCore.QUrl.fromLocalFile(str(unsupported))])
            assert drop_urls([source_url])
            if source_input == "drop-accepted-close":
                window.close()
                app.processEvents()
                assert not window.isVisible()
                assert preflight_calls == submitted == file_dialog_calls == []
                assert tier_options == []
                return
            if source_input == "drop-ignored-close":
                window._proceed_thread = object()
                window.close()
                assert window.isVisible()
                window._proceed_thread = None
                app.processEvents()
                assert preflight_calls == submitted == file_dialog_calls == []
                assert tier_options == []
                return
            window.table.selectRow(1)
            window._selected()
            app.processEvents()
            assert preflight_calls == submitted == file_dialog_calls == []
            window.table.selectRow(0)
            window._selected()
            assert drop_urls([source_url])
        assert _pump_until_qt(
            app,
            lambda: (
                len(submitted) == 1
                and not window._preflight_busy()
                and not window._source_stage_busy()
            ),
        )

        assert confirmations == []
        assert file_dialog_calls == ([True] if source_input == "click" else [])
        assert preflight_calls == [(
            str(source_file), "abstract", str(tmp_path),
        )]
        assert tier_options == [["Full text", "Abstract"]]
        assert task_requests == []
        assert submitted == [(
            "pending",
            {
                "found": True,
                "guided_fetch": True,
                "identity_attested": True,
                "source_tier": "abstract",
                "file_path": str(source_file),
            },
            {
                "expected_task_id": "fetch:pending",
                "expected_task_generation": 0,
            },
        )]
    finally:
        window.close()
        app.processEvents()


def test_fulltext_replacement_creates_task_after_preflight_and_binds_generation(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from core.app.commands import tasks
    from core.gui import guided_fetch

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    source_file = tmp_path / "replacement.txt"
    source_file.write_text("A replacement full text.", encoding="utf-8")
    events = []
    task_created = {"value": False}
    submitted = []
    confirms = []
    task_id = "fetch:replacement"
    monkeypatch.setattr(
        guided_fetch, "_preflight_source_file",
        lambda *_args: events.append("preflight") or "readable",
    )
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName",
        lambda *_args, **_kwargs: (str(source_file), "PDF and text files"),
    )
    monkeypatch.setattr(
        QtWidgets.QInputDialog, "getItem",
        lambda *_args, **_kwargs: ("Full text", True),
    )

    def request_fulltext(run_dir, ref_id, *, replace_existing=False):
        assert (run_dir, ref_id, replace_existing) == (
            str(tmp_path), "full", True,
        )
        events.append("create_task")
        task_created["value"] = True
        return task_id

    monkeypatch.setattr(tasks, "request_guided_fulltext", request_fulltext)

    def inventory(_run):
        fetch = {"tier": "fulltext", "tasks": [], "pending_tasks": []}
        if task_created["value"]:
            fetch["tasks"] = [{
                "task_kind": "fetch", "task_id": task_id,
                "task_generation": 0,
            }]
            fetch["pending_tasks"] = list(fetch["tasks"])
        return {
            "run": {"phase": "fetch", "status": "paused"},
            "references": [{
                "ref_id": "full", "ref_number": 1,
                "parsed": {"title": "Existing full text"}, "resolve": {},
                "fetch": fetch,
            }],
        }

    def submit_source(ref_id, payload, **kwargs):
        events.append("stage")
        submitted.append((ref_id, payload, kwargs))

    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path),
        submit_source=submit_source,
        proceed=lambda: None,
        inventory_loader=inventory,
    )
    monkeypatch.setattr(
        window, "_application_modal_question",
        lambda title, message: confirms.append((title, message)) or True,
    )
    try:
        window._selected()
        assert window.upload_source_button.isEnabled()
        window.upload_source_button.click()
        assert _pump_until_qt(
            app,
            lambda: (
                len(submitted) == 1
                and not window._preflight_busy()
                and not window._source_stage_busy()
            ),
        )

        assert events == ["preflight", "create_task", "stage"]
        assert confirms == [(
            "Replace source", "Are you sure you want to replace this source?",
        )]
        assert submitted == [(
            "full",
            {
                "found": True,
                "guided_fetch": True,
                "identity_attested": True,
                "source_tier": "fulltext",
                "file_path": str(source_file),
            },
            {
                "expected_task_id": task_id,
                "expected_task_generation": 0,
            },
        )]
    finally:
        window.close()
        app.processEvents()


def test_unreadable_fulltext_replacement_does_not_create_a_fetch_task(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from core.app.commands import tasks
    from core.gui import guided_fetch

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    source_file = tmp_path / "unreadable.txt"
    source_file.write_text("not readable as a source", encoding="utf-8")
    task_requests = []
    submitted = []
    warnings = []
    confirms = []
    tier_options = []
    monkeypatch.setattr(
        guided_fetch, "_preflight_source_file",
        lambda *_args: (_ for _ in ()).throw(ValueError("no readable text")),
    )
    monkeypatch.setattr(
        QtWidgets.QFileDialog, "getOpenFileName",
        lambda *_args, **_kwargs: (str(source_file), "PDF and text files"),
    )

    def choose_tier(_parent, _title, _prompt, options, *_args):
        tier_options.append(list(options))
        return ("Full text", True)

    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", choose_tier)
    monkeypatch.setattr(
        tasks, "request_guided_fulltext",
        lambda *_args, **_kwargs: task_requests.append(True),
    )
    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda *args, **kwargs: submitted.append((args, kwargs)),
        proceed=lambda: None,
        inventory_loader=lambda _run: {
            "run": {"phase": "fetch", "status": "paused"},
            "references": [{
                "ref_id": "full", "ref_number": 1,
                "parsed": {"title": "Existing full text"}, "resolve": {},
                "fetch": {"tier": "fulltext", "tasks": [], "pending_tasks": []},
            }],
        },
    )
    monkeypatch.setattr(
        window, "_application_modal_question",
        lambda title, message: confirms.append((title, message)) or True,
    )
    monkeypatch.setattr(
        window, "_application_modal_warning",
        lambda title, message: warnings.append((title, message)),
    )
    try:
        window._selected()
        assert window.upload_source_button.isEnabled()
        window.upload_source_button.click()
        assert _pump_until_qt(app, lambda: not window._preflight_busy())

        assert confirms == [(
            "Replace source", "Are you sure you want to replace this source?",
        )]
        assert tier_options == [["Full text"]]
        assert task_requests == []
        assert submitted == []
        assert warnings == [("Source file", "no readable text")]
    finally:
        window.close()
        app.processEvents()


def test_source_preflight_rejects_html_without_readable_text(monkeypatch, tmp_path):
    from core.fetch.extraction import fetch_html
    from core.gui.guided_fetch import _preflight_source_file
    from core.parse import extract as parse_extract

    candidate = tmp_path / "empty.html"
    candidate.write_text("<html><body></body></html>", encoding="utf-8")
    monkeypatch.setattr(parse_extract, "probe_file", lambda _path: {})
    monkeypatch.setattr(parse_extract, "extract_text", lambda _path: ("", "html", {}))
    monkeypatch.setattr(fetch_html, "is_challenge_html", lambda _text: False)

    with pytest.raises(ValueError, match="empty.html contains no readable text"):
        _preflight_source_file(str(candidate), "fulltext")


def test_source_preflight_reports_js_rendered_html_before_proceed(tmp_path):
    from core.gui.guided_fetch import _preflight_source_file

    candidate = tmp_path / "rendered-shell.html"
    candidate.write_text(
        "<!doctype html><html><head><title>Article</title></head>"
        "<body><div id='app'></div><script>loadArticle()</script></body></html>",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="save the fully-rendered HTML or supply a PDF") as error:
        _preflight_source_file(str(candidate), "fulltext")
    assert "\u2014" not in str(error.value)


def test_qt_cancel_queued_source_save_preserves_previous_durable_source(
    monkeypatch, tmp_path
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6.QtWidgets import QApplication, QMessageBox
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    first = tmp_path / "active.pdf"
    waiting = tmp_path / "replacement.pdf"
    first.write_bytes(b"active")
    waiting.write_bytes(b"replacement")
    started = threading.Event()
    release = threading.Event()
    submitted = []
    discarded = []

    def submit_source(ref_id, payload):
        submitted.append(ref_id)
        if ref_id == "r1":
            started.set()
            release.wait(5)

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=submit_source, proceed=lambda: None,
        discard_source=discarded.append,
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1,
                "parsed": {"title": "First work"}, "resolve": {},
                "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
            {
                "ref_id": "r2", "ref_number": 2,
                "parsed": {"title": "Second work"}, "resolve": {},
                "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
        ]},
    )

    def enqueue(ref_id, path, name):
        assert window._queue_source_stage(
            ref_id,
            {"file_path": str(path), "source_tier": "fulltext"},
            display_name=name, audit_path=None, preflight="readable",
        )

    try:
        enqueue("r1", first, first.name)
        assert started.wait(2)
        window._mark_queued("r2", "previous.pdf")
        enqueue("r2", waiting, waiting.name)
        window.table.selectRow(1)
        assert window._current_ref_id == "r2"
        assert window.discard_source_button.text() == "Cancel queued save"
        assert window.discard_source_button.isEnabled()

        window.discard_source_button.click()
        assert window._queued_sources["r2"] == ("previous.pdf", None)
        assert [request["ref_id"] for request in window._source_mutation_queue] == []
        assert submitted == ["r1"]
        assert discarded == []

        release.set()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy())
        assert submitted == ["r1"]
        assert window._queued_sources["r2"] == ("previous.pdf", None)
    finally:
        release.set()
        _pump_until_qt(app, lambda: not window._source_stage_busy())
        window.close()


def test_qt_source_mutation_errors_recover_and_discard_off_thread_before_close(
    monkeypatch, tmp_path
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6.QtWidgets import QApplication, QMessageBox
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    source = tmp_path / "source.pdf"
    source.write_bytes(b"source")
    gui_thread = threading.get_ident()
    stage_threads = []
    discard_threads = []
    stage_calls = []
    discard_started = threading.Event()
    release_discard = threading.Event()
    errors = []
    notices = []

    def submit_source(ref_id, payload):
        stage_calls.append(ref_id)
        stage_threads.append(threading.get_ident())
        if len(stage_calls) == 1:
            raise RuntimeError()

    def discard_source(ref_id):
        discard_threads.append(threading.get_ident())
        discard_started.set()
        release_discard.wait(5)

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=submit_source, proceed=lambda: None,
        discard_source=discard_source,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1,
            "parsed": {"title": "Cited work"}, "resolve": {},
            "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    monkeypatch.setattr(
        window, "_application_modal_critical", lambda title, message: errors.append((title, message))
    )
    monkeypatch.setattr(
        window, "_application_modal_information", lambda *args: notices.append(args)
    )
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes
    )

    def enqueue():
        return window._queue_source_stage(
            "r1", {"file_path": str(source), "source_tier": "fulltext"},
            display_name=source.name, audit_path=str(source), preflight="readable",
        )

    try:
        window._mark_queued("r1", "previous.pdf", audit_path="previous.pdf")
        assert enqueue()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy())
        assert errors == [(
            "Source not captured", "RuntimeError: source mutation failed",
        )]
        assert len(stage_threads) == 1
        assert stage_threads[0] != gui_thread
        assert window._queued_sources["r1"] == ("previous.pdf", "previous.pdf")

        assert enqueue()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy())
        assert stage_calls == ["r1", "r1"]
        assert stage_threads[1] != gui_thread
        assert window._queued_sources["r1"] == (source.name, str(source))

        window.show()
        window.discard_source_button.click()
        assert discard_started.wait(2)
        assert discard_threads[0] != gui_thread
        assert window._source_stage_busy()
        window.close()
        app.processEvents()
        assert window.isVisible()

        release_discard.set()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy())
        assert not window.isVisible()
        assert discard_threads[0] != gui_thread
        assert "r1" not in window._queued_sources
        assert notices == [(
            "Source discarded",
            "The artifact is no longer queued. Its captured audit file was not deleted.",
        )]
    finally:
        release_discard.set()
        _pump_until_qt(app, lambda: not window._source_stage_busy())
        window.close()


def test_qt_library_refresh_reuses_new_fulltext_and_serializes_close_and_staging(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6 import QtCore, QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    gui_thread = threading.get_ident()
    lock = threading.Lock()
    library_has_fulltext = False
    refresh_entered = threading.Event()
    release_refresh = threading.Event()
    stage_entered = threading.Event()
    proceeded = []
    refresh_threads = []
    inventory_threads = []
    events = []
    ticks = []

    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda *args, **kwargs: {"status": "connected"},
    )
    monkeypatch.setattr(browser_capture, "pending_task_captures", lambda *a, **k: [])
    monkeypatch.setattr(browser_capture, "pending_identity_decisions", lambda *a, **k: [])

    def inventory_loader(_run):
        nonlocal library_has_fulltext
        inventory_threads.append(threading.get_ident())
        with lock:
            has_fulltext = library_has_fulltext
        refs = [
            {
                "ref_id": "r1", "ref_number": 1,
                "parsed": {"title": "Library source"}, "resolve": {},
                "fetch": {
                    "tier": "fulltext" if has_fulltext else "abstract",
                    "pending_tasks": [] if has_fulltext else [{
                        "task_kind": "fetch", "task_id": "fetch:r1",
                        "task_generation": 0,
                    }],
                },
            },
            {
                "ref_id": "r2", "ref_number": 2,
                "parsed": {"title": "Serialized stage"}, "resolve": {},
                "fetch": {"tier": None, "pending_tasks": [{
                    "task_kind": "fetch", "task_id": "fetch:r2",
                    "task_generation": 0,
                }]},
            },
        ]
        return {"references": refs}

    def refresh_library_sources():
        nonlocal library_has_fulltext
        refresh_threads.append(threading.get_ident())
        events.append("refresh-started")
        refresh_entered.set()
        if not release_refresh.wait(5):
            raise TimeoutError("library refresh test was not released")
        with lock:
            library_has_fulltext = True
        events.append("refresh-returned")
        return ["r1"]

    def submit_source(ref_id, _payload):
        events.append(f"stage-started:{ref_id}")
        stage_entered.set()

    staged_file = tmp_path / "queued-source.txt"
    staged_file.write_text("synthetic stage payload", encoding="utf-8")
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=submit_source,
        proceed=lambda: proceeded.append(True),
        inventory_loader=inventory_loader,
        refresh_library_sources=refresh_library_sources,
    )
    window.show()
    try:
        row = next(
            index for index in range(window.table.rowCount())
            if window.table.item(index, 0).data(QtCore.Qt.ItemDataRole.UserRole) == "r1"
        )
        window.table.selectRow(row)
        app.processEvents()
        assert window._current_ref_id == "r1"
        assert window.table.item(row, 2).text() == "Abstract"

        assert _pump_until_qt(app, refresh_entered.is_set, timeout=4)
        assert len(refresh_threads) == 1
        assert refresh_threads[0] != gui_thread

        QtCore.QTimer.singleShot(0, lambda: ticks.append(True))
        assert _pump_until_qt(app, lambda: bool(ticks))
        assert window._source_stage_busy()
        assert window.proceed_button.isEnabled()
        window.proceed_button.click()
        app.processEvents()
        assert proceeded == []
        assert not window.proceed_button.isEnabled()

        assert window._queue_source_stage(
            "r2", {"file_path": str(staged_file), "source_tier": "fulltext"},
            display_name=staged_file.name, audit_path=str(staged_file),
            preflight="readable",
        )
        assert not stage_entered.is_set()
        assert "stage-started:r2" not in events

        window.close()
        app.processEvents()
        assert window.isVisible()

        release_refresh.set()
        assert _pump_until_qt(app, stage_entered.is_set, timeout=5)
        assert _pump_until_qt(app, lambda: not window.isVisible(), timeout=5)
        assert proceeded == []
        assert events.index("refresh-returned") < events.index("stage-started:r2")
        assert len(inventory_threads) >= 2
        assert inventory_threads[0] == gui_thread
        assert inventory_threads[-1] != gui_thread
        assert window._current_ref_id == "r1"
        assert window.table.item(row, 2).text() == "Full text"

        # A full poll interval plus the library-refresh cooldown has elapsed.
        QtCore.QTimer.singleShot(6200, lambda: ticks.append("closed-wait"))
        assert _pump_until_qt(app, lambda: "closed-wait" in ticks, timeout=7)
        assert len(refresh_threads) == 1
    finally:
        release_refresh.set()
        if window._source_stage_busy():
            _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=5)
        window.close()
        app.processEvents()


def test_qt_noop_background_library_refresh_keeps_proceed_enabled(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6 import QtCore, QtWidgets
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    refresh_entered = threading.Event()
    release_refresh = threading.Event()

    def refresh_library_sources():
        refresh_entered.set()
        if not release_refresh.wait(5):
            raise TimeoutError("background library refresh test was not released")
        return []

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {"references": []},
        refresh_library_sources=refresh_library_sources,
    )
    enabled_changes = []

    class EnabledChangeWatcher(QtCore.QObject):
        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.Type.EnabledChange:
                enabled_changes.append(watched.isEnabled())
            return False

    watcher = EnabledChangeWatcher(window)
    window.proceed_button.installEventFilter(watcher)
    window.show()
    try:
        window._queue_library_refresh()
        assert _pump_until_qt(app, refresh_entered.is_set, timeout=3)
        assert window._source_stage_busy()
        assert window.proceed_button.isEnabled()

        release_refresh.set()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=4)
        assert enabled_changes == []
        assert window.proceed_button.isEnabled()
    finally:
        release_refresh.set()
        if window._source_stage_busy():
            _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=5)
        window.close()
        app.processEvents()


def test_qt_proceed_waits_for_library_refresh_and_queued_stage(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6 import QtCore, QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    lock = threading.Lock()
    library_has_fulltext = False
    refresh_entered = threading.Event()
    release_refresh = threading.Event()
    stage_entered = threading.Event()
    release_stage = threading.Event()
    events = []
    proceeded = []
    questions = []

    def proceed():
        events.append("proceed")
        proceeded.append(True)

    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda *args, **kwargs: {"status": "connected"},
    )
    monkeypatch.setattr(browser_capture, "pending_task_captures", lambda *a, **k: [])
    monkeypatch.setattr(browser_capture, "pending_identity_decisions", lambda *a, **k: [])

    def inventory_loader(_run):
        with lock:
            has_fulltext = library_has_fulltext
        events.append("inventory-fulltext" if has_fulltext else "inventory-abstract")
        return {"references": [
            {
                "ref_id": "r1", "ref_number": 1,
                "parsed": {"title": "Library source"}, "resolve": {},
                "fetch": {
                    "tier": "fulltext" if has_fulltext else "abstract",
                    "pending_tasks": [] if has_fulltext else [{
                        "task_kind": "fetch", "task_id": "fetch:r1",
                        "task_generation": 0,
                    }],
                },
            },
            {
                "ref_id": "r2", "ref_number": 2,
                "parsed": {"title": "Confirmed stage"}, "resolve": {},
                "fetch": {"tier": None, "pending_tasks": [{
                    "task_kind": "fetch", "task_id": "fetch:r2",
                    "task_generation": 0,
                }]},
            },
        ]}

    def refresh_library_sources():
        nonlocal library_has_fulltext
        refresh_entered.set()
        if not release_refresh.wait(5):
            raise TimeoutError("background library refresh test was not released")
        with lock:
            library_has_fulltext = True
        events.append("refresh-returned")
        return []

    def submit_source(ref_id, _payload):
        events.append(f"stage-started:{ref_id}")
        stage_entered.set()
        if not release_stage.wait(5):
            raise TimeoutError("confirmed stage test was not released")
        events.append(f"stage-returned:{ref_id}")

    staged_file = tmp_path / "confirmed-source.txt"
    staged_file.write_text("synthetic source payload", encoding="utf-8")
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=submit_source,
        proceed=proceed,
        inventory_loader=inventory_loader,
        refresh_library_sources=refresh_library_sources,
    )
    window._application_modal_question = lambda title, text: (
        questions.append((title, text)) or True
    )
    window.show()
    try:
        window._queue_library_refresh()
        assert _pump_until_qt(app, refresh_entered.is_set, timeout=3)
        assert window.proceed_button.isEnabled()

        window.proceed_button.click()
        app.processEvents()
        assert proceeded == []
        assert not window.proceed_button.isEnabled()

        assert window._queue_source_stage(
            "r2", {"file_path": str(staged_file), "source_tier": "fulltext"},
            display_name=staged_file.name, audit_path=str(staged_file),
            preflight="readable",
        )
        assert not stage_entered.is_set()
        assert proceeded == []

        release_refresh.set()
        assert _pump_until_qt(app, stage_entered.is_set, timeout=5)
        assert proceeded == []
        assert events.index("refresh-returned") < events.index("inventory-fulltext")
        assert events.index("inventory-fulltext") < events.index("stage-started:r2")
        assert window.table.item(
            next(
                row for row in range(window.table.rowCount())
                if window.table.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole) == "r1"
            ),
            2,
        ).text() == "Full text"

        release_stage.set()
        assert _pump_until_qt(app, lambda: not window.isVisible(), timeout=5)
        assert proceeded == [True]
        assert events.index("stage-returned:r2") < events.index("proceed")
        assert questions == []
        settled = threading.Event()
        QtCore.QTimer.singleShot(150, settled.set)
        assert _pump_until_qt(app, settled.is_set, timeout=1)
        assert proceeded == [True]
    finally:
        release_refresh.set()
        release_stage.set()
        if window._source_stage_busy():
            _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=5)
        window.close()
        app.processEvents()


def test_qt_ignored_close_keeps_browser_acknowledgement_retries_alive(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    attempts = []

    def acknowledge(capture_id, status, **_kwargs):
        attempts.append((capture_id, status))
        if len(attempts) == 1:
            raise OSError("temporary acknowledgement failure")

    monkeypatch.setattr(capture, "pending_task_captures", lambda *a, **k: [
        {"capture_id": "capture-one", "status": "staged"},
    ])
    monkeypatch.setattr(capture, "ack_task_capture", acknowledge)
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _: {"references": []},
    )
    window.show()
    try:
        window._browser_capture_ids_by_ref["r1"] = "capture-one"
        window._browser_capture_completion_pending = True
        assert window._retry_browser_capture_completion() is False
        window.close()
        app.processEvents()
        assert window.isVisible()
        assert _pump_until_qt(app, lambda: not window.isVisible(), timeout=4)
        assert attempts == [("capture-one", "answered")] * 2
        assert not window._browser_capture_completion_pending
    finally:
        window._browser_capture_completion_pending = False
        window.close()
        app.processEvents()


@pytest.mark.parametrize("failure_at", ["inventory", "second_source"])
def test_qt_library_refresh_recovers_inventory_after_partial_success(
    monkeypatch, tmp_path, failure_at,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    monkeypatch.setattr(capture, "pending_task_captures", lambda *a, **k: [])
    monkeypatch.setattr(capture, "pending_identity_decisions", lambda *a, **k: [])
    changed = False
    refresh_count = 0
    failed_inventory = False

    def refresh():
        nonlocal changed, refresh_count
        refresh_count += 1
        if refresh_count > 1:
            return []
        changed = True
        if failure_at == "second_source":
            raise OSError("the next source could not be copied")
        return ["r1"]

    def inventory(_run):
        nonlocal failed_inventory
        if changed and failure_at == "inventory" and not failed_inventory:
            failed_inventory = True
            raise OSError("temporary inventory read failure")
        return {"references": [{
            "ref_id": "r1", "ref_number": 1,
            "parsed": {"title": "Saved Library source"}, "resolve": {},
            "fetch": {"tier": "fulltext" if changed else "abstract", "pending_tasks": []},
        }]}

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=inventory, refresh_library_sources=refresh,
    )
    window.show()
    try:
        assert window.table.item(0, 2).text() == "Abstract"
        assert _pump_until_qt(app, lambda: (
            refresh_count >= 2 and not window._source_stage_busy()
            and window.table.item(0, 2).text() == "Full text"
            and not window._library_inventory_refresh_pending
        ), timeout=9)
    finally:
        _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=3)
        window.close()
        app.processEvents()


def test_qt_queued_source_file_change_fails_closed_before_staging(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    first = tmp_path / "active.pdf"
    waiting = tmp_path / "waiting.pdf"
    first.write_bytes(b"active")
    waiting.write_bytes(b"confirmed bytes")
    started = threading.Event()
    release = threading.Event()
    submitted = []
    errors = []

    def submit_source(ref_id, payload):
        submitted.append(ref_id)
        if ref_id == "r1":
            started.set()
            release.wait(5)

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=submit_source, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1,
                "parsed": {"title": "First work"}, "resolve": {},
                "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
            {
                "ref_id": "r2", "ref_number": 2,
                "parsed": {"title": "Second work"}, "resolve": {},
                "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
        ]},
    )
    monkeypatch.setattr(
        window, "_application_modal_critical", lambda title, message: errors.append(message)
    )

    def enqueue(ref_id, path):
        return window._queue_source_stage(
            ref_id, {"file_path": str(path), "source_tier": "fulltext"},
            display_name=path.name, audit_path=None, preflight="readable",
        )

    try:
        window._mark_queued("r2", "previous.pdf")
        assert enqueue("r1", first)
        assert started.wait(2)
        assert enqueue("r2", waiting)
        waiting.write_bytes(b"changed after confirmation")

        release.set()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy())
        assert submitted == ["r1"]
        assert errors == [
            "ValueError: The source file changed after confirmation while waiting to be saved. "
            "Confirm the current file again."
        ]
        assert window._queued_sources["r2"] == ("previous.pdf", None)
    finally:
        release.set()
        _pump_until_qt(app, lambda: not window._source_stage_busy())
        window.close()




def test_qt_window_smoke_when_optional_extra_is_installed(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPlainTextEdit, QPushButton
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda _ref, _payload: None, proceed=lambda: None,
        inventory_loader=lambda _run: {
            "references": [{
                "ref_id": "r1",
                "ref_number": 1,
                "parsed": {"title": "Claimed paper"},
                "resolve": {},
                "fetch": {"tier": None, "pending_tasks": []},
                "fabrication_suspicion": {
                    "suspected": True,
                    "reason": "The indexed journal does not contain this article",
                },
                "bibliographic_review_labels": [{
                    "code": "not_found_after_completed_searches",
                    "providers": ["crossref", "openalex"],
                }],
            }],
        },
    )
    assert window.windowTitle() == "Callimachus: Guided fetch"
    logo = window.findChild(QLabel, "brandLogo")
    selection = window.findChild(QLabel, "selectionGuidance")
    assert logo is not None and logo.pixmap() is not None and not logo.pixmap().isNull()
    assert window.findChild(QLabel, "workflowGuidance") is None
    assert window._detail_views["Resolved"]["message"].objectName() == "detailMessage"
    assert all(
        view.get("message") is None
        for name, view in window._detail_views.items()
        if name != "Resolved"
    )
    assert selection is not None
    assert "high fabrication suspicion" in selection.text().casefold()
    assert "not a positive refutation" in selection.text().casefold()
    assert "Recorded basis:" in selection.text()
    assert "indexed journal does not contain this article" in selection.text()
    assert window.table.columnCount() == 6
    assert window.table.horizontalHeaderItem(2).text() == "Text availability"
    assert window.table.horizontalHeaderItem(3).text() == "OCR"
    assert window.table.horizontalHeaderItem(4).text() == "Risk signal"
    assert window.table.horizontalHeaderItem(5).text() == "Review labels"
    assert window.table.item(0, 4).toolTip() == (
        "The indexed journal does not contain this article"
    )
    assert window.table.item(0, 5).text() == (
        "⚠ High fabrication suspicion; Not found after completed bibliographic searches"
    )
    assert "informational only" in window.table.item(0, 5).toolTip().lower()
    assert window.proceed_button.text() == "Continue / skip remaining"
    assert all(
        button.text() not in {"Capture HTML", "Capture PDF"}
        for button in window.findChildren(QPushButton)
    )
    assert not hasattr(window, "choose_file")
    assert not hasattr(window, "submit")
    assert not window.windowIcon().isNull()
    assert app.windowIcon().isNull() is False
    show_json = window._detail_views["Parsed"]["button"]
    assert " ".join(show_json.text().split()) == "Show original JSON"
    instructions = window._detail_views["Parsed"]["fields"].window().findChild(
        QPushButton, "instructionsButton"
    )
    assert instructions is not None
    assert " ".join(instructions.text().split()) == "Guided fetch instructions"
    assert not instructions.icon().isNull()
    assert instructions.toolTip() == "Guided fetch instructions"
    assert instructions.accessibleName() == "Guided fetch instructions"
    dialogs = []
    monkeypatch.setattr(QDialog, "exec", lambda dialog: dialogs.append(dialog))
    show_json.click()
    assert dialogs[-1].windowTitle() == "Original audit JSON"
    assert '"title": "Claimed paper"' in dialogs[-1].findChild(QPlainTextEdit).toPlainText()
    instructions.click()
    assert dialogs[-1].windowTitle() == "Guided fetch instructions"
    assert "Full text" in dialogs[-1].findChild(QPlainTextEdit).toPlainText()
    assert "browser extension" in dialogs[-1].findChild(QPlainTextEdit).toPlainText()
    window.close()
    assert app is not None


def test_install_extension_reports_when_chrome_is_missing(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    service = browser_capture.BrowserCaptureService()
    installs = []
    dialogs = []
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture,
        "extension_status",
        lambda browser=None, *, service=None: {
            "status": "disconnected", "host_registered": True,
            "extension_installed": False,
        },
    )
    def install_extension(browser="chrome", *, state_root=None):
        assert state_root == service.state_root
        installs.append(browser)
        return {
            "opened": False, "reason": "chrome_not_found",
            "url": "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk",
            "registered": True, "extension_installed": False,
            "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
            "install_requested": False, "install_reason": "store_confirmation",
        }
    monkeypatch.setattr(browser_capture, "install_extension", install_extension)
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1,
            "parsed": {"raw_entry": "Smith J (2020) Source."}, "resolve": {},
            "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    monkeypatch.setattr(
        window, "_application_modal_information",
        lambda title, details: dialogs.append((title, details)),
    )
    warnings = []
    monkeypatch.setattr(
        window, "_application_modal_warning",
        lambda title, details: warnings.append((title, details)),
    )
    try:
        window.show()
        app.processEvents()
        lease = service.store.active_guided_session()
        assert lease is not None
        assert lease["session_id"] == window._guided_session_id
        assert lease["run_dir"] == str(Path(tmp_path).resolve())
        window.install_extension_button.click()
        assert _pump_until_qt(app, lambda: window._browser_install_thread is None)
        status = window.statusBar().currentMessage()
        assert installs == ["chrome"]
        assert "Chrome could not open the Store listing" in status
        assert "Add to Chrome" in status
        assert "chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk" in status
        assert "Developer mode" not in status
        assert dialogs and dialogs[0][0] == "Install browser extension"
        assert "Add to Chrome" in dialogs[0][1]
        assert "chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk" in dialogs[0][1]
        assert "Extension directory" not in dialogs[0][1]
        assert "Load unpacked" not in dialogs[0][1]
        assert "Native host registered: True" in window.browser_extension_status.toolTip()
        assert warnings == []
    finally:
        window.close()
        app.processEvents()
    assert service.store.active_guided_session() is None


@pytest.mark.parametrize(
    ("install_result", "status", "expected_message", "store_url_visible"),
    [
        (
            {"registered": True, "extension_installed": False,
             "install_requested": True, "install_reason": "automatic_install_pending", "opened": True},
            {"status": "disconnected", "extension_installed": False, "host_registered": True},
            "check for the extension",
            False,
        ),
        (
            {"registered": True, "extension_installed": False,
             "install_requested": False, "install_reason": "authorization_failed", "opened": True},
            {"status": "disconnected", "extension_installed": False, "host_registered": True},
            "System authorization could not be obtained",
            False,
        ),
        (
            {"registered": True, "extension_installed": False,
             "install_requested": False, "install_reason": "authorization_unavailable", "opened": True},
            {"status": "disconnected", "extension_installed": False, "host_registered": True},
            "A graphical authorization service is unavailable",
            False,
        ),
        (
            {
                "registered": True, "extension_installed": False,
                "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
                "install_requested": True, "install_reason": "restart_required",
                "opened": True,
                "url": "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk",
            },
            {"status": "disconnected", "extension_installed": False,
             "host_registered": True},
            "Confirm activation if Chrome asks",
            False,
        ),
        (
            {
                "registered": True, "extension_installed": False,
                "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
                "install_requested": False, "install_reason": "cancelled",
                "opened": True,
                "url": "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk",
            },
            {"status": "disconnected", "extension_installed": False,
             "host_registered": True},
            "permission was cancelled or denied",
            False,
        ),
        (
            {
                "registered": True, "extension_installed": False,
                "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
                "install_requested": False, "install_reason": "permission_denied",
                "opened": True,
                "url": "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk",
            },
            {"status": "disconnected", "extension_installed": False,
             "host_registered": True},
            "permission was cancelled or denied",
            False,
        ),
        (
            {
                "registered": True, "extension_installed": False,
                "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
                "install_requested": False, "install_reason": "failed",
                "opened": True,
                "url": "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk",
            },
            {"status": "disconnected", "extension_installed": False,
             "host_registered": True},
            "Automatic extension installation did not finish",
            False,
        ),
        (
            {
                "registered": True, "extension_installed": True,
                "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
                "install_requested": False, "install_reason": "already_installed",
                "opened": False,
            },
            {"status": "disconnected", "extension_installed": True,
             "host_registered": True},
            "The extension was already installed",
            False,
        ),
        (
            {
                "registered": True, "extension_installed": True,
                "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
                "install_requested": False, "install_reason": "already_installed",
                "opened": False,
            },
            {"status": "connected", "extension_installed": True,
             "host_registered": True},
            "connected to this desktop app",
            False,
        ),
    ],
)
def test_install_extension_outcomes_report_store_and_setup_truthfully(
    monkeypatch, tmp_path, install_result, status, expected_message, store_url_visible,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    service = browser_capture.BrowserCaptureService()
    installs = []
    dialogs = []
    opened = []
    reported_status = dict(status)
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda browser=None, *, service=None: dict(reported_status),
    )
    def install_extension(browser="chrome", *, state_root=None):
        assert state_root == service.state_root
        installs.append(browser)
        return dict(install_result)
    monkeypatch.setattr(browser_capture, "install_extension", install_extension)
    monkeypatch.setattr(
        browser_capture, "open_task_source",
        lambda request_id, *, service=None: opened.append(request_id),
    )
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1,
            "parsed": {"raw_entry": "Smith J (2020) Source."}, "resolve": {},
            "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    if expected_message == "connected to this desktop app":
        reported_status["guided_fetch"] = {
            "session_id": window._guided_session_id,
            "run_dir": str(Path(window._run_dir).resolve()),
            "linked": True,
        }
        window._refresh_browser_extension_status()
    monkeypatch.setattr(
        window, "_application_modal_information",
        lambda title, details: dialogs.append((title, details)),
    )
    warnings = []
    monkeypatch.setattr(
        window, "_application_modal_warning",
        lambda title, details: warnings.append((title, details)),
    )
    try:
        window.show()
        app.processEvents()
        if status.get("extension_installed") is True:
            # Keep this worker-outcome owner independent of the status button's
            # reconnect action for an already-installed extension.
            window._install_browser_extension()
        else:
            window.install_extension_button.click()
        assert _pump_until_qt(app, lambda: window._browser_install_thread is None)
        assert installs == ["chrome"]
        assert opened == []
        assert dialogs and dialogs[0][0] == "Install browser extension"
        details = dialogs[0][1]
        assert expected_message in details
        assert ("chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk" in details) is store_url_visible
        assert "Developer mode" not in details
        assert "Load unpacked" not in details
        assert "Extension directory" not in details
        assert warnings == []
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize(
    ("install_reason", "installer_error", "expected_opened"),
    [
        ("restart_required", False, ["request-1"]),
        ("automatic_install_pending", False, ["request-1"]),
        ("authorization_unavailable", False, []),
        ("authorization_failed", False, []),
        ("cancelled", False, []),
        ("failed", False, []),
        ("failed", True, []),
    ],
)
def test_browser_install_wait_does_not_block_gui_and_resumes_queued_source(
    monkeypatch, tmp_path, install_reason, installer_error, expected_opened,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from threading import Event
    from PySide6 import QtCore, QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window, _OCR_DEFAULT

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    service = browser_capture.BrowserCaptureService()
    started = Event()
    release = Event()
    opened = []
    install_state_roots = []
    result = {
        "registered": True, "extension_installed": False,
        "extension_id": "ihplplepapoplfahhebbagdinndnpobk",
        "install_requested": install_reason in {"restart_required", "automatic_install_pending"},
        "install_reason": install_reason,
        "opened": True,
        "url": "https://chromewebstore.google.com/detail/ihplplepapoplfahhebbagdinndnpobk",
    }

    def blocking_install(browser="chrome", *, state_root=None):
        assert state_root == service.state_root
        install_state_roots.append(state_root)
        started.set()
        release.wait(timeout=3)
        if installer_error:
            raise RuntimeError("native setup failed")
        return dict(result)

    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda browser=None, *, service=None: {
            "status": "disconnected", "extension_installed": False,
            "host_registered": True,
        },
    )
    monkeypatch.setattr(browser_capture, "install_extension", blocking_install)
    monkeypatch.setattr(
        browser_capture, "open_task_source",
        lambda request_id, *, service=None: opened.append(request_id),
    )
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1,
            "parsed": {"raw_entry": "Smith J (2020) Source."}, "resolve": {},
            "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    monkeypatch.setattr(window, "_application_modal_information", lambda *_args: None)
    warnings = []
    monkeypatch.setattr(
        window, "_application_modal_warning",
        lambda title, detail: warnings.append((title, detail)),
    )

    def choose_yes(box):
        prepare(box)
        if box.windowTitle() == _OCR_DEFAULT["guided_fetch_extension_prompt_title"]:
            yes_button = next(
                button for button in box.buttons()
                if button.text() == _OCR_DEFAULT["guided_fetch_extension_install_yes"]
            )
            QtCore.QTimer.singleShot(0, yes_button.click)

    prepare = window._prepare_browser_modal
    window._prepare_browser_modal = choose_yes
    try:
        window._open_queued_browser_request(
            {"request_id": "request-1"},
            status={"status": "disconnected", "extension_installed": False,
                    "host_registered": True},
        )
        assert _pump_until_qt(app, started.is_set)
        assert window._browser_install_thread is not None
        assert opened == []
        timer_events = []
        QtCore.QTimer.singleShot(0, lambda: timer_events.append(True))
        assert _pump_until_qt(app, lambda: bool(timer_events))
        assert opened == []
        release.set()
        assert _pump_until_qt(app, lambda: window._browser_install_thread is None)
        assert opened == expected_opened
        assert install_state_roots == [service.state_root]
        assert bool(warnings) is installer_error
        if installer_error:
            assert window.statusBar().currentMessage() == _OCR_DEFAULT["guided_fetch_extension_setup_failed"]
    finally:
        release.set()
        window.close()
        app.processEvents()


@pytest.mark.parametrize(
    ("installer_registration", "refreshed_registration"),
    [(True, True), (False, False), (True, False)],
    ids=["registered", "registration-failed", "stale-registration-result"],
)
def test_open_queued_request_repairs_missing_profile_registration(
    monkeypatch, tmp_path, installer_registration, refreshed_registration,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from threading import Event
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window, _OCR_DEFAULT

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    service = browser_capture.BrowserCaptureService()
    registration = {"host_registered": False}
    install_started = Event()
    install_release = Event()
    events = []
    prompts = []

    def extension_status(*, service=None):
        return {
            "status": "connected",
            "extension_installed": True,
            "host_registered": registration["host_registered"],
        }

    def repair_registration(browser="chrome", *, state_root=None, _repair_only=False):
        assert browser == "chrome"
        assert state_root == service.state_root
        assert _repair_only is True
        install_started.set()
        install_release.wait(timeout=3)
        events.append("register")
        registration["host_registered"] = refreshed_registration
        return {
            "registered": installer_registration,
            "extension_installed": True,
            "install_reason": "already_installed",
            "opened": False,
        }

    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(browser_capture, "extension_status", extension_status)
    monkeypatch.setattr(browser_capture, "install_extension", repair_registration)
    monkeypatch.setattr(
        browser_capture,
        "open_task_source",
        lambda request_id, *, service=None: events.append(("open", request_id)),
    )
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1,
            "parsed": {"raw_entry": "Smith J (2020) Source."}, "resolve": {},
            "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    monkeypatch.setattr(
        window, "_application_modal_information",
        lambda *args: prompts.append(("information", args)),
    )
    monkeypatch.setattr(
        window, "_application_modal_warning",
        lambda *args: prompts.append(("warning", args)),
    )
    try:
        assert not window.install_extension_button.isHidden()
        window._open_queued_browser_request(
            {"request_id": "request-1"},
            status={
                "status": "connected",
                "extension_installed": True,
                "host_registered": False,
            },
        )
        assert _pump_until_qt(app, install_started.is_set)
        assert events == []
        install_release.set()
        assert _pump_until_qt(app, lambda: window._browser_install_thread is None)
        assert events == (
            ["register", ("open", "request-1")]
            if installer_registration and refreshed_registration else ["register"]
        )
        if not (installer_registration and refreshed_registration):
            assert window.statusBar().currentMessage() == _OCR_DEFAULT[
                "guided_fetch_extension_registration_failed"
            ]
        assert prompts == []
    finally:
        install_release.set()
        window.close()
        app.processEvents()


@pytest.mark.parametrize("installed", [True, False, None], ids=["installed", "missing", "unknown"])
def test_automatic_profile_repair_uses_exported_installer_without_store(
    monkeypatch, tmp_path, installed,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    import core.app.browser_capture.install as native_install
    import core.app.browser_capture.service as service_module
    from core.app.browser_capture.service import BrowserCaptureService as Service
    from core.gui.guided_fetch import create_guided_fetch_window
    from core.infra.platforms.browser_host import linux

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    root = tmp_path / "selected profile"
    root.mkdir()
    resources = tmp_path / "resources"
    host_script = resources / "packaging" / "browser_native_host.py"
    host_script.parent.mkdir(parents=True)
    host_script.write_text("# temporary native host entry point\n", encoding="utf-8")
    manifest_path = tmp_path / "Chrome config" / "native-host.json"
    manifest_path.parent.mkdir()

    monkeypatch.setattr(native_install.sys, "platform", "linux")
    monkeypatch.setattr(native_install, "_native_platform", lambda: linux)
    monkeypatch.setattr(native_install, "_manifest_path", lambda _root: manifest_path)
    monkeypatch.setattr(native_install, "_registered_path", lambda _root: manifest_path)
    monkeypatch.setattr(native_install, "is_frozen", lambda: False)
    monkeypatch.setattr(native_install, "resource_root", lambda: resources)
    monkeypatch.setattr(
        native_install, "extension_installed",
        lambda *_args, **_kwargs: installed,
    )

    service = Service(root, environ={})
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(service_module, "BrowserCaptureService", lambda *_args, **_kwargs: service)
    real_exported_installer = browser_capture.install_extension
    installer_calls = []
    events = []

    def exported_installer(browser="chrome", *, state_root=None, _repair_only=False):
        installer_calls.append((browser, state_root, _repair_only))
        events.append("installer-start")
        result = real_exported_installer(
            browser=browser, state_root=state_root, _repair_only=_repair_only,
        )
        events.append("installer-return")
        return result

    monkeypatch.setattr(browser_capture, "install_extension", exported_installer)
    real_register_host = native_install._register_host

    def register_host(profile):
        assert profile == root
        result = real_register_host(profile)
        events.append("registered")
        return result

    monkeypatch.setattr(native_install, "_register_host", register_host)
    store_actions = []
    monkeypatch.setattr(
        native_install, "_chrome_extension_installation",
        lambda **_kwargs: store_actions.append("profile-inspection"),
    )
    monkeypatch.setattr(
        native_install, "_chrome_binary",
        lambda: store_actions.append("chrome-detection") or "chrome",
    )
    monkeypatch.setattr(
        linux, "request_store_extension_install",
        lambda *_args: store_actions.append("store-request")
        or {"requested": False, "reason": "test"},
    )
    monkeypatch.setattr(
        native_install, "open_browser_url",
        lambda *_args, **_kwargs: store_actions.append("browser-open")
        or {"opened": True},
    )
    monkeypatch.setattr(
        browser_capture, "open_task_source",
        lambda request_id, *, service=None: events.append(("open", request_id)),
    )

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None, inventory_loader=lambda _run: {"references": []},
    )
    prompts = []
    monkeypatch.setattr(window, "_application_modal_information", lambda *args: prompts.append(args))
    monkeypatch.setattr(window, "_application_modal_warning", lambda *args: prompts.append(args))
    try:
        window._open_queued_browser_request(
            {"request_id": "request-1"},
            status={
                "status": "connected",
                "extension_installed": True,
                "host_registered": False,
            },
        )
        assert _pump_until_qt(app, lambda: window._browser_install_thread is None)

        assert installer_calls == [("chrome", root, True)]
        assert native_install.native_host_registered(root) is True
        assert store_actions == []
        assert prompts == []
        assert events == (
            ["installer-start", "registered", "installer-return", ("open", "request-1")]
            if installed is True
            else ["installer-start", "registered", "installer-return"]
        )
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize(
    ("choice_key", "expected_installs", "expected_suppression"),
    [
        ("guided_fetch_extension_install_yes", ["chrome"], False),
        ("guided_fetch_extension_install_no", [], False),
        ("guided_fetch_extension_dont_ask", [], True),
        (None, [], False),
    ],
)
def test_extension_disconnect_prompt_actions_persist_with_qsettings(
    monkeypatch, tmp_path, choice_key, expected_installs, expected_suppression,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window, _OCR_DEFAULT

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    settings_path = tmp_path / "guided-fetch-settings.ini"
    real_qsettings = QtCore.QSettings
    monkeypatch.setattr(
        QtCore,
        "QSettings",
        lambda *_args: real_qsettings(
            str(settings_path), real_qsettings.Format.IniFormat
        ),
    )
    service = browser_capture.BrowserCaptureService()
    installs = []
    opened = []
    prompted = []
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture,
        "extension_status",
        lambda browser=None, *, service=None: {
            "status": "disconnected",
            "extension_installed": choice_key is None,
            "host_registered": True,
        },
    )
    def install_extension(browser="chrome", *, state_root=None):
        assert state_root == service.state_root
        installs.append(browser)
        return {"opened": True, "registered": True}
    monkeypatch.setattr(browser_capture, "install_extension", install_extension)
    monkeypatch.setattr(
        browser_capture,
        "open_task_source",
        lambda request_id, *, service=None: opened.append(request_id),
    )

    def new_window():
        return create_guided_fetch_window(
            str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
            proceed=lambda: None,
            inventory_loader=lambda _run: {"references": [{
                "ref_id": "r1", "ref_number": 1,
                "parsed": {"raw_entry": "Smith J (2020) Source."}, "resolve": {},
                "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            }]},
        )

    choice_text = _OCR_DEFAULT[choice_key or "guided_fetch_extension_install_no"]

    def automate_prompt(window):
        prepare = window._prepare_browser_modal

        def prepare_and_select(box):
            prepare(box)
            if box.windowTitle() != _OCR_DEFAULT["guided_fetch_extension_prompt_title"]:
                return
            prompted.append(box)
            button = next(button for button in box.buttons() if button.text() == choice_text)
            QtCore.QTimer.singleShot(0, button.click)

        window._prepare_browser_modal = prepare_and_select

    window = new_window()
    monkeypatch.setattr(window, "_application_modal_information", lambda *_args: None)
    warnings = []
    monkeypatch.setattr(
        window, "_application_modal_warning",
        lambda title, details: warnings.append((title, details)),
    )
    automate_prompt(window)
    try:
        window._open_queued_browser_request(
            {"request_id": "request-1"},
            status={"status": "disconnected", "extension_installed": choice_key is None,
                    "host_registered": True},
        )
        if choice_key == "guided_fetch_extension_install_yes":
            assert _pump_until_qt(app, lambda: window._browser_install_thread is None)
        assert opened == ["request-1"]
        assert installs == expected_installs
        assert warnings == []
        settings = real_qsettings(str(settings_path), real_qsettings.Format.IniFormat)
        assert settings.value("browser_capture/dont_ask_again", False, type=bool) is expected_suppression
        assert len(prompted) == (choice_key is not None)
        if choice_key is None:
            assert not window.install_extension_button.isHidden()
            assert not window.install_extension_button.isEnabled()
            assert window.browser_extension_status.text() == _OCR_DEFAULT[
                "guided_fetch_connection_pending"
            ]
    finally:
        window.close()
        app.processEvents()

    if choice_key == "guided_fetch_extension_dont_ask":
        second_window = new_window()
        monkeypatch.setattr(
            second_window, "_application_modal_information", lambda *_args: None
        )
        monkeypatch.setattr(
            second_window, "_application_modal_warning",
            lambda title, details: warnings.append((title, details)),
        )
        automate_prompt(second_window)
        try:
            second_window._open_queued_browser_request(
                {"request_id": "request-2"},
                status={"status": "disconnected", "extension_installed": True,
                        "host_registered": True},
            )
            assert _pump_until_qt(app, lambda: second_window._browser_install_thread is None)
            assert opened == ["request-1", "request-2"]
            assert installs == []
            assert len(prompted) == 1
            assert warnings == []
        finally:
            second_window.close()
            app.processEvents()








def test_qt_proceed_skips_confirmation_when_browser_fetch_work_is_resolved(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    source_file = tmp_path / "answer.txt"
    source_file.write_text("Exact cited work text", encoding="utf-8")
    submitted = []
    proceeded = []
    questions = []
    monkeypatch.setattr(guided_fetch, "_preflight_source_file", lambda *_: "readable")
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda ref_id, payload: submitted.append((ref_id, payload)),
        proceed=lambda: proceeded.append(True),
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Work 1"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{
                    "task_kind": "fetch", "task_id": "fetch:r1",
                }]},
            },
            {
                "ref_id": "r2", "ref_number": 2, "parsed": {"title": "Work 2"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": []},
            },
        ]},
    )
    monkeypatch.setattr(
        window, "_application_modal_question",
        lambda title, message: questions.append((title, message)) or True,
    )
    assert window._queue_source_stage(
        "r1", {"file_path": str(source_file), "source_tier": "fulltext"},
        display_name=source_file.name, audit_path=str(source_file), preflight="readable",
    )
    assert _pump_until_qt(app, lambda: not window._source_stage_busy())
    assert submitted and submitted[0][0] == "r1"
    assert window._queued_sources.keys() == {"r1"}

    window.proceed_button.click()
    app.processEvents()

    assert questions == []
    assert proceeded == [True]
    window.close()


def test_qt_proceed_still_confirms_unresolved_fetch_work(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    questions = []
    proceeded = []
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None,
        proceed=lambda: proceeded.append(True),
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Work 1"},
            "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{
                "task_kind": "fetch", "task_id": "fetch:r1",
            }]},
        }]},
    )
    monkeypatch.setattr(
        window, "_application_modal_question",
        lambda title, message: questions.append((title, message)) or False,
    )
    window.proceed_button.click()
    app.processEvents()

    assert len(questions) == 1
    assert questions[0][0] == "Continue"
    assert "Continue with the available sources?" in questions[0][1]
    assert proceeded == []
    window.close()








def test_qt_proceed_preparation_runs_off_gui_and_defers_close(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6 import QtCore, QtWidgets
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    entered, release = threading.Event(), threading.Event()
    prepared_threads, resumed_threads, ticks = [], [], []

    def prepare(*, skip_remaining_confirmed=False):
        prepared_threads.append(threading.get_ident())
        entered.set()
        if not release.wait(5):
            raise TimeoutError("test preparation was not released")

    window = create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda *_: None,
        prepare_proceed=prepare,
        proceed=lambda: resumed_threads.append(threading.get_ident()),
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1, "parsed": {"title": "First"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
            {
                "ref_id": "r2", "ref_number": 2, "parsed": {"title": "Second"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
        ]},
    )
    window._queued_sources.update({
        "r1": ("first.pdf", str(tmp_path / "first.pdf")),
        "r2": ("second.pdf", str(tmp_path / "second.pdf")),
    })
    window._selected(preserve_tab=True)
    monkeypatch.setattr(window, "_application_modal_question", lambda *_args: True)
    errors = []
    monkeypatch.setattr(
        window, "_application_modal_critical",
        lambda *args: errors.append(args),
    )
    window.show()
    try:
        window._proceed_clicked()
        assert _pump_until_qt(app, entered.is_set)
        assert window._proceed_preparing
        assert not window.proceed_button.isEnabled()
        assert not window.open_in_browser_button.isEnabled()

        QtCore.QTimer.singleShot(0, lambda: ticks.append(True))
        window.table.selectRow(1)
        window._proceed_clicked()
        assert _pump_until_qt(app, lambda: bool(ticks))
        assert window._current_ref_id == "r2"
        assert len(prepared_threads) == 1
        assert resumed_threads == []

        window.close()
        app.processEvents()
        assert window.isVisible()

        release.set()
        assert _pump_until_qt(
            app, lambda: bool(resumed_threads) and window._proceed_thread is None
        )
        assert prepared_threads[0] != threading.get_ident()
        assert resumed_threads == [threading.get_ident()]
        assert errors == []
        assert not window.isVisible()
    finally:
        release.set()
        if window.isVisible():
            window.close()


def test_qt_proceed_passes_only_explicit_generic_confirmation_to_preparation(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    questions, decisions = [], []
    def inventory(*, pending):
        return {"references": [{
            "ref_id": "r1", "ref_number": 1, "parsed": {"title": "First"},
            "resolve": {},
            "fetch": {
                "tier": None,
                "pending_tasks": ([{"task_kind": "fetch", "task_id": "fetch:r1"}]
                                  if pending else []),
            },
        }]}

    def create_window(root, *, pending):
        return create_guided_fetch_window(
            str(root),
            submit_source=lambda *_args: None,
            prepare_proceed=lambda *, skip_remaining_confirmed: decisions.append(
                skip_remaining_confirmed
            ),
            proceed=lambda: None,
            inventory_loader=lambda _run: inventory(pending=pending),
        )

    confirmed = create_window(tmp_path / "confirmed", pending=True)
    monkeypatch.setattr(
        confirmed, "_application_modal_question",
        lambda _title, text: questions.append(text) or True,
    )
    (tmp_path / "confirmed").mkdir()
    confirmed._selected(preserve_tab=True)
    confirmed.show()
    confirmed._proceed_clicked()
    assert _pump_until_qt(app, lambda: confirmed._proceed_thread is None)
    assert len(questions) == 1
    assert decisions == [True]
    assert "unresolved identities will stay unverified" in questions[0]
    confirmed.close()

    no_work = create_window(tmp_path / "no-work", pending=False)
    monkeypatch.setattr(
        no_work, "_application_modal_question",
        lambda _title, text: questions.append(text) or True,
    )
    (tmp_path / "no-work").mkdir()
    no_work._selected(preserve_tab=True)
    no_work._proceed_clicked()
    assert _pump_until_qt(app, lambda: len(decisions) == 2)
    assert len(questions) == 1
    assert decisions == [True, False]
    no_work.close()




def test_qt_proceed_waits_for_native_worker_thread_cleanup(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    import time
    import shiboken6
    from PySide6 import QtCore, QtWidgets
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    prepare_entered, release_prepare = threading.Event(), threading.Event()
    finished_slot_entered, cleanup_done = threading.Event(), threading.Event()
    prepared_threads, proceed_observations = [], []
    proceed_thread = None

    def prepare(*, skip_remaining_confirmed=False):
        prepared_threads.append(threading.get_ident())
        prepare_entered.set()
        if not release_prepare.wait(5):
            raise TimeoutError("test preparation was not released")

    def slow_final_cleanup():
        finished_slot_entered.set()
        time.sleep(.15)
        cleanup_done.set()

    def proceed():
        thread = proceed_thread[0]
        proceed_observations.append({
            "cleanup_done": cleanup_done.is_set(),
            "native_thread_wait": thread.wait(0),
        })

    window = create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda *_: None,
        prepare_proceed=prepare,
        proceed=proceed,
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1, "parsed": {"title": "First"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
        ]},
    )
    window._queued_sources["r1"] = ("first.pdf", str(tmp_path / "first.pdf"))
    window._selected(preserve_tab=True)
    monkeypatch.setattr(window, "_application_modal_question", lambda *_args: True)
    window.show()
    try:
        window._proceed_clicked()
        assert _pump_until_qt(app, prepare_entered.is_set)
        thread = window._proceed_thread
        assert thread is not None
        proceed_thread = [thread]
        thread.finished.connect(
            slow_final_cleanup,
            QtCore.Qt.ConnectionType.DirectConnection,
        )

        release_prepare.set()
        # Wait until the QThread.finished emission is held in a direct slot,
        # then let the GUI process its queued completion callback concurrently.
        assert _pump_until_qt(app, finished_slot_entered.is_set, timeout=2)
        assert _pump_until_qt(app, lambda: bool(proceed_observations), timeout=2)

        assert proceed_observations == [{
            "cleanup_done": True,
            "native_thread_wait": True,
        }]
        assert prepared_threads[0] != threading.get_ident()
        assert not window.isVisible()
        assert window._proceed_thread is None
    finally:
        release_prepare.set()
        if proceed_thread is not None and shiboken6.isValid(proceed_thread[0]):
            proceed_thread[0].wait(2000)
        app.processEvents()
        if window.isVisible():
            window.close()




@pytest.mark.parametrize("failure_stage", ["prepare", "prepare_empty", "resume"])
def test_qt_proceed_failure_keeps_guided_fetch_recoverable(
    monkeypatch, tmp_path, failure_stage
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    errors, resumed = [], []

    def prepare(*, skip_remaining_confirmed=False):
        if failure_stage.startswith("prepare"):
            raise ValueError("" if failure_stage == "prepare_empty" else "preparation failed")

    def proceed():
        resumed.append(True)
        if failure_stage == "resume":
            raise ValueError("resume launch failed")

    window = create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda *_: None,
        prepare_proceed=prepare,
        proceed=proceed,
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1, "parsed": {"title": "First"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            },
        ]},
    )
    window._queued_sources["r1"] = ("queued.pdf", str(tmp_path / "queued.pdf"))
    window._selected(preserve_tab=True)
    monkeypatch.setattr(
        window, "_application_modal_critical", lambda *args: errors.append(args)
    )
    window.show()
    try:
        assert window._invoke_proceed()
        assert _pump_until_qt(app, lambda: window._proceed_thread is None)
        assert window.isVisible()
        assert window._queued_sources == {
            "r1": ("queued.pdf", str(tmp_path / "queued.pdf"))
        }
        assert len(errors) == 1
        assert errors[0][0] == "Unable to proceed"
        assert ("ValueError" if failure_stage == "prepare_empty" else "failed") in errors[0][1]
        assert resumed == ([] if failure_stage.startswith("prepare") else [True])
        assert not window._proceed_preparing
        assert window.install_extension_button.isEnabled()
    finally:
        window.close()
        app.processEvents()


def test_qt_synchronous_proceed_freezes_and_restores_browser_controls(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    observed = []
    errors = []

    def proceed():
        observed.append((window._proceed_preparing, window.install_extension_button.isEnabled()))
        raise ValueError("resume launch failed")

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=proceed,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1, "parsed": {"title": "First"},
            "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    window._selected(preserve_tab=True)
    monkeypatch.setattr(
        window, "_application_modal_critical", lambda *args: errors.append(args)
    )
    window.show()
    try:
        assert window._invoke_proceed() is False
        assert observed == [(True, False)]
        assert not window._proceed_preparing
        assert window.install_extension_button.isEnabled()
        assert window.isVisible()
        assert errors and errors[0][0] == "Unable to proceed"
    finally:
        window.close()
        app.processEvents()






def test_qt_source_filters_use_persisted_status_and_preserve_row_binding(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtTest
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    service = browser_capture.BrowserCaptureService()
    queued_tasks = []
    queued_identity = []
    opened = []
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda browser=None, *, service=None: {"status": "connected"},
    )
    monkeypatch.setattr(
        browser_capture, "pending_task_captures",
        lambda run_dir=None, *, service=None: [],
    )
    monkeypatch.setattr(
        browser_capture, "pending_identity_decisions",
        lambda run_dir=None, *, service=None: [],
    )
    monkeypatch.setattr(
        browser_capture, "queue_task_capture",
        lambda run_dir, ref_id, *, service=None, navigation_url=None: (
            queued_tasks.append((run_dir, ref_id))
            or {"request_id": f"task-{ref_id}-{len(queued_tasks)}"}
        ),
    )
    monkeypatch.setattr(
        browser_capture, "queue_identity_review",
        lambda run_dir, ref_id, *, service=None, navigation_url=None: (
            queued_identity.append((run_dir, ref_id))
            or {"request_id": f"identity-{ref_id}-{len(queued_identity)}"}
        ),
    )
    monkeypatch.setattr(
        browser_capture, "open_task_source",
        lambda request_id, *, service=None: opened.append(request_id),
    )
    refs = []
    for ref_id, number, tier in (
        ("none", 1, None), ("abstract", 2, "abstract"),
        ("full", 3, "fulltext"), ("review", 4, "fulltext"),
    ):
        pending = [{"task_kind": "fetch"}]
        if ref_id == "review":
            pending.append({
                "task_kind": "source_identity_attestation",
                "task_id": "identity:review", "target_sha256": "4" * 64,
                "reference": {"title": "Work review"},
            })
        refs.append({
            "ref_id": ref_id, "ref_number": number,
            "parsed": {
                "title": f"Work {ref_id}",
                "raw_entry": f"Doe J. Work {ref_id}. 2020.",
            }, "resolve": {},
            "fetch": {"tier": tier, "pending_tasks": pending},
        })
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        submit_identity_review=lambda *_: None,
        inventory_loader=lambda _run: {"references": refs},
    )
    # Routing is covered here; the launch modal's actual OK/Cancel buttons are
    # covered by the dedicated owner regression below.
    monkeypatch.setattr(
        window, "_confirm_chrome_launch", lambda *, replacing_source: True,
    )

    def visible_refs():
        return [
            window.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            for row in range(window.table.rowCount())
            if not window.table.isRowHidden(row)
        ]

    def open_filter_menu():
        if not window.source_filter_menu.isVisible():
            QtTest.QTest.mouseClick(
                window.source_filter, Qt.MouseButton.LeftButton,
            )
            app.processEvents()
        assert window.source_filter_menu.isVisible()

    def assert_menu_fits_host():
        host_bounds = QtCore.QRect(
            window.mapToGlobal(QtCore.QPoint(0, 0)), window.size(),
        ).adjusted(1, 1, -1, -1)
        menu_bounds = QtCore.QRect(
            window.source_filter_menu.mapToGlobal(QtCore.QPoint(0, 0)),
            window.source_filter_menu.size(),
        )
        assert host_bounds.contains(menu_bounds), (
            host_bounds.getRect(), menu_bounds.getRect(),
        )
        assert window.source_filter_menu.width() <= host_bounds.width()
        assert window.source_filter_menu.width() >= min(
            window.source_filter.width(), host_bounds.width(),
        )
        assert all(
            window.source_filter_menu.rect().contains(check.geometry())
            for check in window.source_filter_checks.values()
        )

    def toggle_filter(key):
        open_filter_menu()
        window.source_filter_checks[key].click()
        app.processEvents()

    assert window.source_filter.accessibleName() == "Filter sources"
    assert window.source_filter.objectName() == "sourceFilter"
    assert window.source_filter.minimumWidth() > 0
    assert window.source_filter.minimumHeight() > 0
    assert window.source_filter_menu.objectName() == "sourceFilterPopup"
    assert set(window.source_filter_checks) == {
        "fulltext", "abstract", "none", "identity_required",
    }

    window._set_dark_theme(False)
    light_style = window.styleSheet()
    window._set_dark_theme(True)
    assert window.styleSheet() != light_style
    window._set_dark_theme(False)

    available = window.screen().availableGeometry()
    window.setMinimumSize(1, 1)
    window.resize(
        max(1, min(480, available.width() - 24)),
        max(1, min(560, available.height() - 24)),
    )
    for _ in range(4):
        window.font_larger.click()
    window.show()
    app.processEvents()

    open_filter_menu()
    assert_menu_fits_host()
    expected_counts = {
        "fulltext": 2, "abstract": 1, "none": 1, "identity_required": 1,
    }
    for key, count in expected_counts.items():
        check = window.source_filter_checks[key]
        full_label = f"{check.property('filterLabel')}  {count}"
        assert check.property("filterCount") == count
        assert check.accessibleName() == full_label
        assert check.toolTip() == full_label
        assert check.text().endswith(f"  {count}")

    window.source_filter_menu.hide()
    narrow_width = max(1, min(320, available.width() - 24))
    window.resize(narrow_width, window.height())
    app.processEvents()
    open_filter_menu()
    assert_menu_fits_host()
    for key, count in expected_counts.items():
        check = window.source_filter_checks[key]
        assert check.toolTip() == f"{check.property('filterLabel')}  {count}"

    toggle_filter("fulltext")
    assert visible_refs() == ["full", "review"]
    toggle_filter("none")
    assert visible_refs() == ["none", "full", "review"]
    toggle_filter("fulltext")
    assert visible_refs() == ["none"]
    toggle_filter("identity_required")
    assert visible_refs() == ["none", "review"]
    toggle_filter("none")
    assert visible_refs() == ["review"]

    window.source_filter_menu.hide()
    app.processEvents()
    review_row = next(
        row for row in range(window.table.rowCount())
        if window.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == "review"
    )
    window.table.selectRow(review_row)
    app.processEvents()
    assert window._current_ref_id == "review"

    assert window.open_in_browser_button.isEnabled()
    assert not hasattr(window, "choose_file")
    assert not hasattr(window, "file_drop_zone")
    assert not hasattr(window, "tier_switch")
    assert not hasattr(window, "submit")

    open_filter_menu()
    identity_check = window.source_filter_checks["identity_required"]
    assert identity_check.property("filterCount") == 1
    assert identity_check.toolTip() == f"{identity_check.property('filterLabel')}  1"
    proceed_enabled = window.proceed_button.isEnabled()
    clear_action = next(
        action for action in window.source_filter_menu.actions()
        if action.objectName() == "clearSourceFiltersAction"
    )
    clear_action.trigger()
    app.processEvents()
    assert not any(check.isChecked() for check in window.source_filter_checks.values())
    assert visible_refs() == ["none", "abstract", "full", "review"]
    assert window.proceed_button.isEnabled() == proceed_enabled
    assert window.table.item(3, 0).data(Qt.ItemDataRole.UserRole) == "review"
    window.open_in_browser_button.click()
    assert window._current_ref_id == "review"
    assert queued_identity == [(str(tmp_path), "review")]
    assert queued_tasks == []
    assert opened == ["identity-review-1"]

    refs[3]["fetch"]["pending_tasks"] = [refs[3]["fetch"]["pending_tasks"][0]]
    window._model = GuidedFetchViewModel({"references": refs})
    window._render_rows(select_ref_id="review")
    window._selected()
    monkeypatch.setattr(
        window, "_application_modal_question", lambda *_args: True,
    )
    window.open_in_browser_button.click()
    assert window._current_ref_id == "review"
    assert queued_identity == [(str(tmp_path), "review")]
    assert queued_tasks == [(str(tmp_path), "review")]
    assert opened[-1] == "task-review-1"
    window.close()
    assert app is not None





def test_qt_theme_toggle_and_task_kind_control_browser_actions(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "parsed": {"title": "Cited work"},
            "resolve": {"status": "resolved"},
            "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
            "bibliographic_concern": {
                "level": "elevated_bibliographic_suspicion",
                "conclusion": "complete_year_inventory_absence_with_completed_identity_misses",
            },
            "bibliographic_review_labels": [{
                "code": "not_found_after_completed_searches",
            }],
        }]},
    )
    assert window.open_in_browser_button.isEnabled()
    assert window.install_extension_button.isEnabled()
    assert not hasattr(window, "choose_file")
    assert not hasattr(window, "file_drop_zone")
    assert not hasattr(window, "tier_switch")
    assert "#ffffff" in window.styleSheet()
    assert "QPushButton:hover" in window.styleSheet()
    assert "QPushButton:pressed" in window.styleSheet()
    assert "QScrollBar::handle:vertical" in window.styleSheet()
    assert "#brandHeader" in window.styleSheet()
    logo = window.findChild(QLabel, "brandLogo")
    assert logo.parentWidget().layout().itemAt(0).widget() is logo
    assert logo.parentWidget().layout().itemAt(1).spacerItem() is not None
    assert window.font_smaller.text() == "A−" and window.font_larger.text() == "A+"
    window.font_larger.click()
    assert "font-size: 14px" in window.styleSheet()
    assert "QPushButton:hover { background: #e3efff; color: #1351c4;" in window.styleSheet()
    assert "QPushButton:pressed { background: #0f419f; color: white;" in window.styleSheet()
    assert "QPushButton:checked:hover { background: #1351c4; color: white;" in window.styleSheet()
    assert "#proceedButton { background: #175fe6; color: white;" in window.styleSheet()
    assert "#proceedButton:hover { background: #1351c4; color: white;" in window.styleSheet()
    assert "#proceedButton:pressed { background: #0f419f; color: white;" in window.styleSheet()
    assert "#proceedButton:disabled, #discardSourceButton:disabled { background: #f8fbfe; color: #66769c;" in window.styleSheet()
    assert "QTabBar#guidedFetchSourceTabBar::tab:hover" in window.styleSheet()
    assert "background: #e3efff;" in window.styleSheet()
    assert "color: #1351c4;" in window.styleSheet()
    assert "border: 1px solid #d1def2;" in window.styleSheet()
    availability = window.table.item(0, 2)
    assert availability.toolTip() == (
        "The bibliographic identity was identified, but no usable text was acquired."
    )
    assert availability.foreground().color().name() == "#4b5563"
    assert window.table.item(0, 4).foreground().color().name() == "#b42318"
    assert window.table.item(0, 5).foreground().color().name() == "#b42318"
    window.theme_toggle.setChecked(True)
    assert "#111923" in window.styleSheet()
    assert "QPushButton { background: #223b59; color: #7ab4ff;" in window.styleSheet()
    assert "QPushButton:hover { background: #274b73; color: #e9f1ff;" in window.styleSheet()
    assert "QPushButton:pressed { background: #124cba; color: white;" in window.styleSheet()
    assert "QPushButton:checked:hover { background: #3679ee; color: white;" in window.styleSheet()
    assert "QPushButton:disabled { background: #111923; color: #adbed7;" in window.styleSheet()
    assert "#proceedButton { background: #175fe6; color: white;" in window.styleSheet()
    assert "#proceedButton:pressed { background: #124cba; color: white;" in window.styleSheet()
    assert "#proceedButton:disabled, #discardSourceButton:disabled { background: #111923; color: #adbed7;" in window.styleSheet()
    assert "QTabBar#guidedFetchSourceTabBar::tab:hover" in window.styleSheet()
    assert "background: #274b73;" in window.styleSheet()
    assert "color: #e9f1ff;" in window.styleSheet()
    assert "border: 1px solid #34455b;" in window.styleSheet()
    assert window.open_in_browser_button.isEnabled()
    assert "QPushButton:hover" in window.styleSheet()
    assert "QPushButton:pressed" in window.styleSheet()
    assert availability.foreground().color().name() == "#e5e7eb"
    assert window.table.item(0, 4).foreground().color().name() == "#ff8787"
    assert window.table.item(0, 5).foreground().color().name() == "#ff8787"
    window.close()
    assert app is not None


@pytest.mark.parametrize("receipt_in_memory", [False, True])
def test_qt_discard_queued_browser_source_preserves_audit_capture(
    monkeypatch, tmp_path, receipt_in_memory,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import create_guided_fetch_window

    discarded = []
    notices = []
    retired = []
    monkeypatch.setattr(browser_capture, "pending_task_captures", lambda *_args, **_kwargs: [
        {"capture_id": "staged-r1", "ref_id": "r1", "status": "staged"},
        {"capture_id": "staged-r2", "ref_id": "r2", "status": "staged"},
        {"capture_id": "answered-r1", "ref_id": "r1", "status": "answered"},
    ])
    monkeypatch.setattr(
        browser_capture, "ack_task_capture",
        lambda capture_id, status, **kwargs: retired.append((capture_id, status)),
    )
    app = QApplication.instance() or QApplication([])
    audit_path = tmp_path / "audit" / "exact.pdf"
    audit_path.parent.mkdir()
    audit_path.write_bytes(b"captured audit artifact")
    window = create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda *_: None,
        proceed=lambda: None,
        discard_source=discarded.append,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Cited work"},
            "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *_args: QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        QMessageBox,
        "information",
        lambda _parent, title, text: notices.append((title, text)),
    )
    monkeypatch.setattr(
        window, "_application_modal_information",
        lambda title, text: notices.append((title, text)),
    )
    assert window.capture_status_panel.isHidden()
    assert window.action_panel.isAncestorOf(window.discard_source_button)
    window._mark_queued("r1", "exact.pdf", audit_path=str(audit_path))
    if receipt_in_memory:
        window._browser_capture_ids_by_ref["r1"] = "staged-r1"

    assert window.discard_source_button.isEnabled()
    assert not window.discard_source_button.isHidden()
    # The footer strip is never shown; the supplied-source card carries its detail.
    assert window.capture_status_panel.isHidden()
    assert str(audit_path) in window.supplied_source_meta.toolTip()
    window.discard_source_button.click()
    assert _pump_until_qt(app, lambda: not window._source_stage_busy())

    assert discarded == ["r1"]
    assert retired == [("staged-r1", "rejected")]
    assert "r1" not in window._browser_capture_ids_by_ref
    assert audit_path.read_bytes() == b"captured audit artifact"
    assert "r1" not in window._queued_sources
    assert window.capture_status_panel.isHidden()
    # Spec: Discard is hidden once there is nothing left to discard.
    assert window.discard_source_button.isHidden()
    assert not window.discard_source_button.isEnabled()
    assert window.capture_status.isHidden()
    assert "Queued" not in window.table.item(0, 0).text()
    assert notices == [("Source discarded", "The artifact is no longer queued. Its captured audit file was not deleted.")]
    window.close()
    assert app is not None


@pytest.mark.parametrize("tier", ["fulltext", "abstract"])
def test_qt_staged_file_shows_available_tier_without_admitting_fetch(
    monkeypatch, tmp_path, tier,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    source_path = tmp_path / f"captured-{tier}.txt"
    source_path.write_text("Captured source for the pending Fetch task.", encoding="utf-8")
    submitted = []
    window = create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda ref_id, payload: submitted.append((ref_id, payload)),
        proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Cited work"},
            "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{
                "task_kind": "fetch", "task_id": "fetch:r1",
            }]},
        }]},
    )
    expected_label = {"fulltext": "Full text", "abstract": "Abstract"}[tier]
    try:
        assert window._queue_source_stage(
            "r1", {"file_path": str(source_path), "source_tier": tier},
            display_name=source_path.name, audit_path=str(source_path),
            preflight="ready",
        )
        assert _pump_until_qt(app, lambda: not window._source_stage_busy())

        assert submitted == [("r1", {
            "file_path": str(source_path), "source_tier": tier,
        })]
        assert window.table.item(0, 2).text() == expected_label
        # The table pill describes the staged file's tier. Fetch remains pending;
        # the draft is not reported as admitted source text.
        fetch = window._model.entry("r1")["fetch"]
        assert fetch["tier"] is None
        assert fetch["pending_tasks"][0]["task_id"] == "fetch:r1"
        assert f"{expected_label} received. Select Continue" in window.table.item(0, 2).toolTip()
        assert "before Continue" in window.capture_status.toolTip()

        replacement_tier = "abstract" if tier == "fulltext" else "fulltext"
        replacement_path = tmp_path / f"replacement-{replacement_tier}.txt"
        replacement_path.write_text(
            "Replacement source for the same pending Fetch task.", encoding="utf-8",
        )
        assert window._queue_source_stage(
            "r1", {
                "file_path": str(replacement_path),
                "source_tier": replacement_tier,
            },
            display_name=replacement_path.name,
            audit_path=str(replacement_path),
            preflight="ready",
        )
        assert _pump_until_qt(app, lambda: not window._source_stage_busy())
        assert len(submitted) == 2
        assert window._queued_sources["r1"] == (
            replacement_path.name, str(replacement_path),
        )
        assert window.table.item(0, 2).text() == {
            "fulltext": "Full text", "abstract": "Abstract",
        }[replacement_tier]
        assert window._model.entry("r1")["fetch"]["tier"] is None
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("tier,metadata", [
    ("abstract", {"authors": [], "editors": []}),
    ("abstract", {"title": "Cited work", "journal": "Journal of Tests"}),
    ("fulltext", {"title": "Cited work", "journal": "Journal of Tests"}),
])
def test_qt_browser_capture_metadata_respects_source_tier(monkeypatch, tmp_path, tier, metadata):
    pytest.importorskip("PySide6")
    import hashlib
    from PySide6.QtWidgets import QApplication, QMessageBox
    import core.app.browser_capture as browser_capture
    from core.app.guided_fetch import _validate_staged_source
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "captured.txt"
    path.write_text("A complete captured source for this reference. " * 20, encoding="utf-8")
    staged = []
    errors = []
    acknowledgements = []
    live_binding_checks = []
    source_stage = []

    def submit(ref_id, payload, **binding):
        _validate_staged_source(ref_id, payload)
        staged.append((ref_id, payload, binding))

    monkeypatch.setattr(guided_fetch, "_preflight_source_file", lambda *_args: "ready")
    monkeypatch.setattr(browser_capture, "pending_task_captures", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        browser_capture, "ack_task_capture",
        lambda capture_id, status, **kwargs: acknowledgements.append((capture_id, status)),
    )
    monkeypatch.setattr(
        QMessageBox, "exec",
        lambda *_args, **_kwargs: pytest.fail("desktop confirmation popup must not be shown"),
    )
    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path), submit_source=submit, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "parsed": {"title": "Cited work"}, "resolve": {},
            "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }]},
    )
    monkeypatch.setattr(
        window, "_live_task_matches_capture",
        lambda item: live_binding_checks.append((item.get("task_id"), item.get("task_generation")))
        or (item.get("task_id") == "fetch:r1" and item.get("task_generation") == 1),
    )
    original_queue_source_stage = window._queue_source_stage

    def record_source_stage(*args, **kwargs):
        source_stage.append(dict(kwargs))
        return original_queue_source_stage(*args, **kwargs)

    monkeypatch.setattr(window, "_queue_source_stage", record_source_stage)
    monkeypatch.setattr(window, "_application_modal_critical", lambda title, detail: errors.append(detail))
    monkeypatch.setattr(window, "_application_modal_warning", lambda title, detail: errors.append(detail))
    capture = {
        "capture_id": "00000000-0000-4000-8000-000000000001", "ref_id": "r1",
        "run_dir": str(tmp_path), "task_id": "fetch:r1", "task_generation": 1,
        "task_kind": "fetch", "role": "main", "operator_confirmed": True,
        "source_tier": tier,
        "file_name": path.name, "file_path": str(path), "metadata": metadata,
        "source_url": "https://example.test/source",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    try:
        stale = {**capture, "capture_id": "stale-capture", "task_generation": 2}
        window._review_browser_capture(stale)
        assert acknowledgements == [("stale-capture", "rejected")]
        assert not staged
        assert not window._queued_sources

        window._review_browser_capture(capture)
        assert _pump_until_qt(app, lambda: not window._preflight_busy() and not window._source_stage_busy())
        assert not errors
        assert len(staged) == 1, (
            acknowledgements, live_binding_checks, source_stage,
            window._source_mutation_queue, window.statusBar().currentMessage(),
        )
        ref_id, payload, binding = staged[0]
        assert ref_id == "r1"
        assert binding == {"expected_task_id": "fetch:r1", "expected_task_generation": 1}
        assert live_binding_checks == [("fetch:r1", 2), ("fetch:r1", 1)]
        assert source_stage[0]["expected_capture_sha256"] == capture["sha256"]
        assert source_stage[0]["expected_task_id"] == "fetch:r1"
        assert source_stage[0]["expected_task_generation"] == 1
        assert payload["source_tier"] == tier
        if tier == "fulltext":
            assert payload["source_metadata"] == metadata
        else:
            assert "source_metadata" not in payload
        assert acknowledgements == [
            ("stale-capture", "rejected"), (capture["capture_id"], "staged"),
        ]
        assert window._browser_capture_ids_by_ref["r1"] == capture["capture_id"]
        assert window._source_origin_by_ref["r1"] == "browser"
        assert window._queued_sources["r1"] == (path.name, str(path))
        assert window.table.item(0, 2).text() == {
            "fulltext": "Full text", "abstract": "Abstract",
        }[tier]
        assert window._model.entry("r1")["fetch"]["tier"] is None
        assert window._model.can_submit_source("r1")
        assert window._detail_views["Acquired"]["headline"].text() == "Browser source ready for Fetch."
    finally:
        window.close()
        app.processEvents()


def test_qt_browser_capture_poll_holds_reservation_through_ack_and_allows_retry(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    import uuid
    from PySide6.QtWidgets import QApplication
    import core.app.browser_capture as browser_capture
    from core.app.browser_capture import install as browser_install
    from core.app.browser_capture import queue_task_capture
    from core.app.guided_fetch import (
        GuidedFetchController, build_source_inventory,
    )
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    run_dir = tmp_path / "run"
    _create_pending_browser_capture_run(run_dir)
    service = browser_capture.BrowserCaptureService()
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_install, "open_browser_url",
        lambda *_args, **_kwargs: {"opened": True},
    )
    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda *_args, **_kwargs: {"status": "disconnected"},
    )
    preflight_paths = []
    original_preflight = guided_fetch._preflight_source_file

    def record_preflight(path, *args, **kwargs):
        preflight_paths.append(path)
        return original_preflight(path, *args, **kwargs)

    monkeypatch.setattr(guided_fetch, "_preflight_source_file", record_preflight)

    controller = GuidedFetchController(str(run_dir))
    first_stage_started = threading.Event()
    release_first_stage = threading.Event()
    first_capture_path = None
    fail_next_stage = [False]
    stage_paths = []

    def submit_source(ref_id, payload, **binding):
        path = payload["file_path"]
        stage_paths.append(path)
        if path == first_capture_path:
            first_stage_started.set()
            if not release_first_stage.wait(8):
                raise RuntimeError("test did not release the source-stage worker")
        if fail_next_stage[0]:
            fail_next_stage[0] = False
            raise RuntimeError("controlled source staging failure")
        return controller.stage_source(ref_id, payload, **binding)

    window = guided_fetch.create_guided_fetch_window(
        str(run_dir), submit_source=submit_source, proceed=lambda: None,
        inventory_loader=build_source_inventory,
    )
    critical_messages = []
    monkeypatch.setattr(
        window, "_application_modal_critical",
        lambda title, message: critical_messages.append((title, message)),
    )

    def new_request():
        request = queue_task_capture(str(run_dir), "r1", service=service)
        service.open_task_source(request["request_id"])
        return request

    def add_capture(request, capture_id, text):
        return _confirm_browser_task_capture(
            service, str(run_dir), request["request_id"], capture_id,
            (text * 12).encode("utf-8"),
        )

    def status(capture_id):
        return _browser_capture_status(service, capture_id)

    first_id = "00000000-0000-4000-8000-000000000001"
    second_id = "00000000-0000-4000-8000-000000000002"
    first_request = new_request()
    second_request = new_request()
    first = add_capture(first_request, first_id, "First captured source. ")
    second = add_capture(second_request, second_id, "Second captured source. ")
    first_capture_path = first["file_path"]
    assert status(first_id)["status"] == "awaiting_desktop_stage"
    assert status(second_id)["status"] == "awaiting_desktop_stage"

    try:
        window._browser_capture_poll_timer.stop()
        window.show()
        window._browser_capture_poll_timer.stop()
        app.processEvents()

        # Start the real queue poll, then hold its source mutation while the
        # next poll sees both the same capture ID and a distinct ID for r1.
        window._drain_browser_capture_queue()
        assert _pump_until_qt(app, first_stage_started.is_set)
        assert _pump_until_qt(app, lambda: not window._preflight_busy())
        assert window._source_stage_busy()
        window._drain_browser_capture_queue()
        second_rejected = _pump_until_qt(
            app,
            lambda: status(second_id)["status"] == "rejected"
            and not window._preflight_busy(),
        )
        assert second_rejected, (
            f"first={status(first_id)['status']}; second={status(second_id)['status']}; "
            f"preflights={len(preflight_paths)}; "
            f"reserved={sorted(window._capture_ids_in_progress)}; "
            f"preflight_busy={window._preflight_busy()}; "
            f"poll_status={window.statusBar().currentMessage()}"
        )
        assert status(first_id)["status"] == "awaiting_desktop_stage"
        assert status(second_id)["reason"] == (
            "another source mutation is already queued for this reference"
        )
        assert preflight_paths.count(first["file_path"]) == 1
        assert stage_paths == [first["file_path"]]
        assert not critical_messages

        release_first_stage.set()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=6)
        assert status(first_id)["status"] == "staged"
        assert not critical_messages
        staged = build_source_inventory(str(run_dir))["staged_sources"]
        assert len(staged) == 1
        assert Path(staged[0]["file_path"]).read_bytes() == (
            "First captured source. " * 12
        ).encode("utf-8")

        # A failed source mutation rejects its own capture and releases the
        # reservation, allowing a new request/capture for the still-pending task.
        fail_next_stage[0] = True
        third_id = "00000000-0000-4000-8000-000000000003"
        third = add_capture(new_request(), third_id, "Failed source attempt. ")
        window._drain_browser_capture_queue()
        assert _pump_until_qt(
            app,
            lambda: status(third_id)["status"] == "rejected"
            and not window._source_stage_busy()
            and not window._preflight_busy(),
        ), {"third": status(third_id), "critical": critical_messages}
        assert "controlled source staging failure" in status(third_id)["reason"]

        fourth_id = "00000000-0000-4000-8000-000000000004"
        fourth = add_capture(new_request(), fourth_id, "Retry source attempt. ")
        window._drain_browser_capture_queue()
        assert _pump_until_qt(
            app,
            lambda: status(fourth_id)["status"] == "staged"
            and not window._source_stage_busy()
            and not window._preflight_busy(),
        ), {"fourth": status(fourth_id), "critical": critical_messages}
        assert len(stage_paths) == 3
        assert preflight_paths.count(second["file_path"]) == 1
        assert preflight_paths.count(third["file_path"]) == 1
        assert preflight_paths.count(fourth["file_path"]) == 1
        assert not critical_messages
        staged = build_source_inventory(str(run_dir))["staged_sources"]
        assert len(staged) == 1
        assert Path(staged[0]["file_path"]).read_bytes() == (
            "Retry source attempt. " * 12
        ).encode("utf-8")
    finally:
        release_first_stage.set()
        _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=6)
        window.close()
        app.processEvents()


def test_qt_browser_capture_keeps_owned_stage_after_refresh_error(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    from PySide6.QtWidgets import QApplication
    import core.app.browser_capture as browser_capture
    from core.app.browser_capture import install as browser_install
    from core.app.browser_capture import queue_task_capture
    from core.app.guided_fetch import GuidedFetchController, build_source_inventory
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    run_dir = tmp_path / "run"
    _create_pending_browser_capture_run(run_dir)
    service = browser_capture.BrowserCaptureService()
    monkeypatch.setattr(browser_capture, "BrowserCaptureService", lambda: service)
    monkeypatch.setattr(
        browser_capture, "extension_status",
        lambda *_args, **_kwargs: {"status": "disconnected"},
    )
    monkeypatch.setattr(
        browser_install, "open_browser_url",
        lambda *_args, **_kwargs: {"opened": True},
    )
    request = queue_task_capture(str(run_dir), "r1", service=service)
    service.open_task_source(request["request_id"])
    capture_id = "00000000-0000-4000-8000-000000000011"
    capture = _confirm_browser_task_capture(
        service, str(run_dir), request["request_id"], capture_id,
        b"A source whose UI refresh fails once after stage ownership. " * 8,
    )

    controller = GuidedFetchController(str(run_dir))
    stage_started = threading.Event()
    release_stage = threading.Event()

    def submit_source(ref_id, payload, **binding):
        stage_started.set()
        if not release_stage.wait(8):
            raise RuntimeError("test did not release the source-stage worker")
        return controller.stage_source(ref_id, payload, **binding)

    window = guided_fetch.create_guided_fetch_window(
        str(run_dir), submit_source=submit_source, proceed=lambda: None,
        inventory_loader=build_source_inventory,
    )
    critical_messages = []
    monkeypatch.setattr(
        window, "_application_modal_critical",
        lambda title, message: critical_messages.append((title, message)),
    )
    original_refresh = window._refresh_source_mutation_ui
    refresh_failed = [False]

    def fail_once_after_stage_ownership():
        active = window._source_mutation_active_request
        if (
            not refresh_failed[0]
            and active is not None
            and active.get("capture_id") == capture_id
        ):
            refresh_failed[0] = True
            raise RuntimeError("controlled display refresh failure")
        return original_refresh()

    monkeypatch.setattr(
        window, "_refresh_source_mutation_ui", fail_once_after_stage_ownership,
    )
    try:
        window._browser_capture_poll_timer.stop()
        window.show()
        window._browser_capture_poll_timer.stop()
        app.processEvents()
        window._drain_browser_capture_queue()
        assert _pump_until_qt(app, stage_started.is_set)
        assert _pump_until_qt(app, lambda: not window._preflight_busy())
        assert refresh_failed == [True]
        assert window._source_stage_busy()
        assert _browser_capture_status(service, capture_id)["status"] == (
            "awaiting_desktop_stage"
        )
        assert "could not refresh the display" in window.statusBar().currentMessage().lower()
        assert not critical_messages

        release_stage.set()
        assert _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=6)
        assert _browser_capture_status(service, capture_id)["status"] == "staged"
        assert not critical_messages
        staged = build_source_inventory(str(run_dir))["staged_sources"]
        assert len(staged) == 1
    finally:
        release_stage.set()
        _pump_until_qt(app, lambda: not window._source_stage_busy(), timeout=6)
        window.close()
        app.processEvents()


@pytest.mark.parametrize("tier", ["fulltext", "abstract"])
def test_qt_reopened_staged_source_is_queued_previewable_and_discardable(
    monkeypatch, tmp_path, tier,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    staged_path = tmp_path / "controlled" / "captured-source.txt"
    staged_path.parent.mkdir()
    staged_path.write_text("Captured source preview", encoding="utf-8")
    references = [{
        "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Cited work"},
        "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
    }]
    staged = {
        "ref_id": "r1", "task_id": "fetch:r1", "task_kind": "fetch",
        "task_generation": 1, "source_tier": tier, "identity_attested": False,
        "source_ref": "https://example.test/source", "display_name": "captured-source.txt",
        "file_path": str(staged_path), "sha256": "a" * 64,
        "byte_count": staged_path.stat().st_size,
    }
    discarded = []
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *_args: QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(QMessageBox, "information", lambda *_args: None)
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        discard_source=discarded.append,
        inventory_loader=lambda _run: {
            "references": references, "staged_sources": [staged],
        },
    )

    expected_label = {"fulltext": "Full text", "abstract": "Abstract"}[tier]
    assert window._queued_sources["r1"] == ("captured-source.txt", str(staged_path))
    assert window.table.item(0, 2).text() == expected_label
    assert not window.discard_source_button.isHidden()
    assert window.discard_source_button.isEnabled()
    assert window._selected_preview_path == str(staged_path)
    assert window._detail_views["Preview"]["headline"].text() == (
        "Source received · select Continue to apply it"
    )
    assert window._model.row("r1").status == "none"
    window.tabs.setCurrentWidget(window._preview_tab_widget)
    assert _pump_until_qt(
        app,
        lambda: window._preview_loaded_key == ("r1", str(staged_path)),
    )
    assert window._detail_views["Preview"]["preview"].toPlainText() == (
        "Captured source preview"
    )
    assert _pump_until_qt(app, lambda: window._preview_thread is None)

    window._refresh_inventory_preserving_navigation({
        "references": references, "staged_sources": [],
    })
    assert "r1" not in window._queued_sources
    # Spec: Discard is hidden once there is nothing left to discard.
    assert window.discard_source_button.isHidden()
    assert not window.discard_source_button.isEnabled()
    assert window._model.row("r1").status == "none"
    assert window.table.item(0, 2).text() != expected_label
    window._refresh_inventory_preserving_navigation({
        "references": references, "staged_sources": [staged],
    })
    assert window._queued_sources["r1"] == ("captured-source.txt", str(staged_path))
    assert window.table.item(0, 2).text() == expected_label
    assert not window.discard_source_button.isHidden()
    monkeypatch.setattr(window, "_application_modal_information", lambda *_args: None)
    window.discard_source_button.click()
    assert _pump_until_qt(app, lambda: not window._source_stage_busy())
    assert discarded == ["r1"]
    assert "r1" not in window._queued_sources
    # Spec: Discard is hidden once there is nothing left to discard.
    assert window.discard_source_button.isHidden()
    assert not window.discard_source_button.isEnabled()
    assert window._model.row("r1").status == "none"
    assert window.table.item(0, 2).text() != expected_label
    assert _pump_until_qt(app, lambda: window._preview_thread is None)
    window.close()
    assert app is not None


def test_qt_window_marks_retracted_resolved_source(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path),
        submit_source=lambda *_: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1",
            "parsed": {"title": "Retracted work"},
            "resolve": {"status": "resolved", "retracted": True},
            "fetch": {"tier": None, "pending_tasks": []},
        }]},
    )

    assert window.table.item(0, 4).text() == "⚠ Retracted source"
    assert window.table.item(0, 4).toolTip() == (
        "The resolved cited work is recorded as retracted."
    )
    assert "recorded as retracted" in window.selection_guidance.text()
    window.close()
    assert app is not None


def test_qt_pending_ocr_shows_pdf_and_row_progress_without_leaving_fetch(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    import time
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    release = threading.Event()
    calls = []
    proceeded = []
    questions = []

    def run_ocr(jobs, progress):
        calls.extend(jobs)
        progress({"ref_id": "r1", "scan_id": "scan-1", "status": "running"})
        release.wait(3)
        progress({"ref_id": "r1", "scan_id": "scan-1", "status": "done"})
        return [{"ref_id": "r1", "scan_id": "scan-1", "status": "done"}]

    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None,
        proceed=lambda: proceeded.append(True), run_ocr=run_ocr,
        inventory_loader=lambda _run: {
            "references": [{"ref_id": "r1", "ref_number": 1,
                            "parsed": {"title": "Scanned work"}, "resolve": {},
                            "fetch": {"tier": None, "pending_tasks": []}}],
            "ocr_queue": [{"ref_id": "r1", "ref_number": 1, "scan_id": "scan-1",
                           "display_name": "paper.pdf", "status": "pending",
                           "reason": "PDF has no text layer"}],
        },
    )
    monkeypatch.setattr(
        window, "_application_modal_question",
        lambda title, message: questions.append((title, message)) or False,
    )
    try:
        assert not window.table.item(0, 3).icon().isNull()
        assert window.ocr_button.text() == "Run OCR · 1 PDF"
        assert "OCR" in window.proceed_button.text()
        window.proceed_button.click()
        assert proceeded == []
        assert "1 PDF" in questions[0][1]

        window.ocr_button.click()
        deadline = time.monotonic() + 3
        while window.table.cellWidget(0, 3) is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert window.table.cellWidget(0, 3) is not None
        assert window.proceed_button.isEnabled() is False
        assert calls == [{"ref_id": "r1", "scan_id": "scan-1"}]
    finally:
        release.set()
        deadline = time.monotonic() + 3
        while window._ocr_thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert window._ocr_thread is None
        assert "Text extracted" in window.table.item(0, 3).text()
        assert window.proceed_button.isEnabled()
        window.close()


def test_qt_ocr_labels_follow_desktop_language(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.desktop import load_translations
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        run_ocr=lambda *_: [], ocr_text=load_translations("it"),
        inventory_loader=lambda _run: {
            "references": [{"ref_id": "r1", "ref_number": 1,
                            "parsed": {"title": "Scansione"}, "resolve": {},
                            "fetch": {"tier": None, "pending_tasks": []}}],
            "ocr_queue": [{"ref_id": "r1", "scan_id": "scan-1", "status": "pending"}],
        },
    )
    assert window.ocr_button.text() == "Esegui OCR · 1 PDF"
    assert "PDF da elaborare" in window.table.item(0, 3).text()
    assert window.proceed_button.text() == "Procedi / salta Fetch e OCR"
    window.close()
    assert app is not None


def test_qt_reopened_completed_ocr_is_visible_without_requeue(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        run_ocr=lambda *_: [],
        inventory_loader=lambda _run: {
            "references": [{"ref_id": "r1", "ref_number": 1,
                            "parsed": {"title": "Scanned work"}, "resolve": {},
                            "fetch": {"tier": None, "pending_tasks": []}}],
            "ocr_queue": [{"ref_id": "r1", "scan_id": "scan-1", "status": "done"}],
        },
    )
    assert "Text extracted" in window.table.item(0, 3).text()
    assert not window.table.item(0, 3).icon().isNull()
    assert not window.ocr_button.isVisible()
    window.close()
    assert app is not None


def test_qt_reopened_failed_ocr_can_be_retried(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        run_ocr=lambda *_: [],
        inventory_loader=lambda _run: {
            "references": [{"ref_id": "r1", "ref_number": 1,
                            "parsed": {"title": "Scanned work"}, "resolve": {},
                            "fetch": {"tier": None, "pending_tasks": []}}],
            "ocr_queue": [{"ref_id": "r1", "scan_id": "scan-1", "status": "failed",
                           "reason": "OCR backend unavailable"}],
        },
    )
    assert "OCR failed" in window.table.item(0, 3).text()
    assert window.ocr_button.isEnabled()
    assert window.ocr_button.text() == "Run OCR · 1 PDF"
    assert "OCR" in window.proceed_button.text()
    window.close()
    assert app is not None


def test_launcher_reports_missing_optional_qt(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def missing_qt(name, *args, **kwargs):
        if name == "PySide6":
            raise ModuleNotFoundError("No module named 'PySide6'", name="PySide6")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing_qt)
    result = launch_guided_fetch("run", submit_source=lambda *_: None, proceed=lambda: None)
    assert result.started is False and "PySide6" in result.reason


@pytest.mark.parametrize(("environment", "expected"), [
    ({}, False),
    ({"DISPLAY": ":0"}, True),
    ({"WAYLAND_DISPLAY": "wayland-0"}, True),
    ({"QT_QPA_PLATFORM": "offscreen"}, True),
    ({"DISPLAY": " "}, True),
])
def test_linux_display_availability_accepts_each_supported_environment_hint(
    monkeypatch, environment, expected,
):
    from core.gui.platforms.display.linux import _linux_gui_environment_available

    names = ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)

    assert _linux_gui_environment_available() is expected


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux display guard")
def test_launcher_without_linux_display_returns_without_native_qt_abort(tmp_path):
    pytest.importorskip("PySide6")
    environment = os.environ.copy()
    project_root = str(Path(__file__).resolve().parents[1])
    environment["PYTHONPATH"] = os.pathsep.join(
        value for value in (project_root, environment.get("PYTHONPATH")) if value
    )
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM"):
        environment.pop(name, None)
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from core.gui.launcher import launch_guided_fetch\n"
                "result = launch_guided_fetch('run', submit_source=lambda *_: None, proceed=lambda: None)\n"
                "assert not result.started\n"
                "assert 'No Linux graphical display' in result.reason\n"
            ),
        ],
        cwd=tmp_path,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr


def test_launcher_reports_qt_probe_failure(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(launcher, "_probe_qapplication_startup", lambda: "Qt probe failed")
    result = launch_guided_fetch("run", submit_source=lambda *_: None, proceed=lambda: None)
    assert result == launcher.GuiLaunchResult(False, "Qt probe failed")


def test_launcher_reports_window_exception(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(launcher, "_probe_qapplication_startup", lambda: None)
    prepare_proceed = lambda *, skip_remaining_confirmed=False: None

    def fail_window(*_args, **_kwargs):
        assert _kwargs["prepare_proceed"] is prepare_proceed
        raise RuntimeError("window setup failed")

    monkeypatch.setitem(
        sys.modules,
        "core.gui.guided_fetch",
        SimpleNamespace(run_guided_fetch_window=fail_window),
    )
    result = launch_guided_fetch(
        "run",
        submit_source=lambda *_: None,
        proceed=lambda: None,
        prepare_proceed=prepare_proceed,
    )
    assert result == launcher.GuiLaunchResult(
        False,
        "Guided fetch could not be launched: window setup failed",
    )


@pytest.mark.parametrize(
    ("runner", "expected"),
    [
        (
            lambda _argv, **_kwargs: (_ for _ in ()).throw(
                subprocess.TimeoutExpired(["python"], 5),
            ),
            "timed out",
        ),
        (
            lambda _argv, **_kwargs: (_ for _ in ()).throw(OSError("unavailable")),
            "failed",
        ),
        (lambda _argv, **_kwargs: SimpleNamespace(returncode=134), "exited with 134"),
    ],
)
def test_qt_probe_reports_child_startup_failures(runner, expected):
    result = launcher._probe_qapplication_startup(runner=runner)
    assert result is not None and expected in result




def test_qt_selected_source_preview_is_lazy_cleared_and_reports_missing_text(
    monkeypatch, tmp_path
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import time
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    source_path = tmp_path / "selected-source.txt"
    source_path.write_text("Extracted text from the selected source.", encoding="utf-8")
    missing_path = tmp_path / "disappeared-source.txt"
    missing_path.write_text("This file will be removed before preview.", encoding="utf-8")
    read_calls = []
    original_read = guided_fetch._read_preview

    def read_preview(path):
        read_calls.append(path)
        return original_read(path)

    monkeypatch.setattr(guided_fetch, "_read_preview", read_preview)
    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1, "parsed": {"title": "Selected"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [],
                                           "preview_path": str(source_path)},
            },
            {
                "ref_id": "r2", "ref_number": 2, "parsed": {"title": "No source"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": []},
            },
            {
                "ref_id": "r3", "ref_number": 3, "parsed": {"title": "Unavailable"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [],
                                           "preview_path": str(missing_path)},
            },
        ]},
    )

    def pump_until(predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        app.processEvents()
        return predicate()

    def select_ref(ref_id):
        for index in range(window.table.rowCount()):
            item = window.table.item(index, 0)
            if item.data(Qt.ItemDataRole.UserRole) == ref_id:
                window.table.selectRow(index)
                app.processEvents()
                return
        pytest.fail(f"missing table row for {ref_id}")

    try:
        view = window._detail_views["Preview"]
        assert read_calls == []
        assert view["preview"].toPlainText() == ""
        assert view["headline"].text() == ""
        assert view["headline"].isHidden()

        window.tabs.setCurrentWidget(window._preview_tab_widget)
        assert pump_until(lambda: view["preview"].toPlainText().startswith("Extracted text"))
        assert view["preview"].toPlainText() == "Extracted text from the selected source."
        assert read_calls == [str(source_path)]

        window.tabs.setCurrentIndex(0)
        app.processEvents()
        assert view["preview"].toPlainText() == ""
        select_ref("r2")
        window.tabs.setCurrentWidget(window._preview_tab_widget)
        assert view["preview"].toPlainText() == "No preview available."
        assert read_calls == [str(source_path)]

        window.tabs.setCurrentIndex(0)
        select_ref("r3")
        missing_path.unlink()
        window.tabs.setCurrentWidget(window._preview_tab_widget)
        assert pump_until(lambda: view["preview"].toPlainText() == "Preview unavailable.")
        assert read_calls == [str(source_path), str(missing_path)]
    finally:
        deadline = time.monotonic() + 3
        while window._preview_thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        window.close()


def test_qt_full_text_button_lazily_opens_complete_parsed_text(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import time
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    source_path = tmp_path / "parsed-source.txt"
    content = "Extracted paragraph for full text.\n" * 4500
    source_path.write_text(content, encoding="utf-8")
    source_title = "A long article title that remains available in full " * 14
    source_title = source_title.rstrip()
    full_reads = []
    original_read = guided_fetch._read_parsed_text

    def read_parsed_text(path):
        full_reads.append(path)
        return original_read(path)

    monkeypatch.setattr(guided_fetch, "_read_parsed_text", read_parsed_text)
    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [{
            "ref_id": "r1", "ref_number": 1,
            "parsed": {"title": source_title},
            "resolve": {"status": "resolved"},
            "fetch": {
                "tier": "abstract", "pending_tasks": [],
                "preview_path": str(source_path),
                "preview_kind": "guided_ocr_staged",
            },
        }]},
    )

    def pump_until(predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        app.processEvents()
        return predicate()

    try:
        window.resize(1120, 700)
        window.show()
        app.processEvents()
        view = window._detail_views["Preview"]
        button = view["preview_tier_button"]
        assert button.text() == "Full text"
        assert not view["headline"].isHidden()
        assert "OCR" in view["headline"].toolTip()
        assert view["preview_title"].full_text() == source_title
        assert view["preview_title"].toolTip() == source_title
        assert window.selected_source_heading.toolTip() == (
            window.selected_source_heading.full_text()
        )
        assert view["preview_title"].text() != source_title
        assert window.selected_source_heading.text() != (
            window.selected_source_heading.full_text()
        )
        assert full_reads == []

        button.click()
        assert pump_until(
            lambda: window._parsed_text_editor is not None
            and window._parsed_text_editor.toPlainText() == content
        )
        assert full_reads == [str(source_path)]
        assert len(window._parsed_text_editor.toPlainText()) > 100_000
        assert window._parsed_text_dialog.minimumWidth() >= 560
        assert window._parsed_text_editor.isReadOnly()
        assert window._parsed_text_dialog.isVisible()
        from PySide6.QtWidgets import QLabel
        warning = window._parsed_text_dialog.findChild(QLabel, "parsedTextStatus")
        assert warning is not None and warning.isVisible()
        assert warning.text() == view["headline"].toolTip()
        assert "not admitted" in warning.text()
        from PySide6.QtWidgets import QPushButton, QToolButton
        from core.gui.sources.extracted_text_dialog import DEFAULT_FONT_PX
        dialog = window._parsed_text_dialog
        smaller, larger = dialog.findChildren(QToolButton)[:2]
        assert (smaller.text(), larger.text()) == ("A−", "A+")
        editor = window._parsed_text_editor
        assert editor.font().pixelSize() == DEFAULT_FONT_PX
        larger.click()
        assert editor.font().pixelSize() == DEFAULT_FONT_PX + 1
        smaller.click()
        smaller.click()
        assert editor.font().pixelSize() == DEFAULT_FONT_PX - 1
        copy = [b for b in dialog.findChildren(QPushButton)
                if b.text() == "Copy text"][0]
        assert copy.isEnabled()
        copy.click()
        assert app.clipboard().text() == editor.toPlainText()
    finally:
        deadline = time.monotonic() + 4
        while window._parsed_text_thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        window.close()


def test_qt_full_text_reader_ignores_source_switch_and_closes_cleanly(
    monkeypatch, tmp_path
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    import time
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    first_path = tmp_path / "first-parsed.txt"
    second_path = tmp_path / "second-parsed.txt"
    pdf_path = tmp_path / "no-text-sidecar.pdf"
    first_path.write_text("ignored after source switch", encoding="utf-8")
    second_path.write_text("Current parsed text", encoding="utf-8")
    pdf_path.write_bytes(b"PDF bytes must never be extracted by this reader")
    first_started = threading.Event()
    release_first = threading.Event()
    reads = []
    original_read = guided_fetch._read_parsed_text

    def read_parsed_text(path):
        reads.append(path)
        if path == str(first_path):
            first_started.set()
            release_first.wait(4)
            return "Stale first source text"
        return original_read(path)

    monkeypatch.setattr(guided_fetch, "_read_parsed_text", read_parsed_text)
    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1,
                "parsed": {"title": "First"}, "resolve": {"status": "resolved"},
                "fetch": {"tier": "fulltext", "pending_tasks": [],
                          "preview_path": str(first_path)},
            },
            {
                "ref_id": "r2", "ref_number": 2,
                "parsed": {"title": "Second"}, "resolve": {"status": "resolved"},
                "fetch": {"tier": "abstract", "pending_tasks": [],
                          "preview_path": str(second_path)},
            },
            {
                "ref_id": "r3", "ref_number": 3,
                "parsed": {"title": "PDF has no parsed TXT"},
                "resolve": {"status": "resolved"},
                "fetch": {"tier": "fulltext", "pending_tasks": [],
                          "preview_path": str(pdf_path)},
            },
        ]},
    )

    def pump_until(predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        app.processEvents()
        return predicate()

    def select_ref(ref_id):
        for row in range(window.table.rowCount()):
            item = window.table.item(row, 0)
            if item.data(Qt.ItemDataRole.UserRole) == ref_id:
                window.table.selectRow(row)
                app.processEvents()
                return
        pytest.fail(f"missing table row for {ref_id}")

    try:
        window.show()
        app.processEvents()
        first_button = window._detail_views["Preview"]["preview_tier_button"]
        first_button.click()
        assert pump_until(first_started.is_set)
        assert window._parsed_text_dialog.isVisible()
        from PySide6.QtWidgets import QPushButton

        def copy_button():
            return [b for b in window._parsed_text_dialog.findChildren(QPushButton)
                    if b.text() == "Copy text"][0]

        assert window._parsed_text_editor.toPlainText() == "Loading parsed text…"
        assert not copy_button().isEnabled()

        select_ref("r2")
        assert window._parsed_text_dialog is None
        release_first.set()
        assert pump_until(lambda: window._parsed_text_thread is None)
        assert window._parsed_text_dialog is None

        second_button = window._detail_views["Preview"]["preview_tier_button"]
        assert second_button.text() == "Abstract"
        second_button.click()
        assert pump_until(
            lambda: window._parsed_text_editor is not None
            and window._parsed_text_editor.toPlainText() == "Current parsed text"
        )
        assert copy_button().isEnabled()
        dialog = window._parsed_text_dialog
        dialog.close()
        app.processEvents()
        assert window._parsed_text_dialog is None
        assert pump_until(lambda: window._parsed_text_thread is None)
        assert reads == [str(first_path), str(second_path)]

        select_ref("r3")
        pdf_button = window._detail_views["Preview"]["preview_tier_button"]
        pdf_button.click()
        app.processEvents()
        assert window._parsed_text_editor.toPlainText() == (
            "Parsed text unavailable."
        )
        assert not copy_button().isEnabled()
        assert window._parsed_text_thread is None
        assert reads == [str(first_path), str(second_path)]
    finally:
        release_first.set()
        deadline = time.monotonic() + 4
        while window._parsed_text_thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        window.close()


def test_qt_source_preview_uses_pulsing_skeleton_and_ignores_stale_reads(
    monkeypatch, tmp_path
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    import time
    from PySide6.QtCore import Qt, QAbstractAnimation
    from PySide6.QtWidgets import QApplication, QFrame
    from core.gui import guided_fetch

    app = QApplication.instance() or QApplication([])
    first_path = tmp_path / "first-source.txt"
    second_path = tmp_path / "second-source.txt"
    first_path.write_text("First source", encoding="utf-8")
    second_path.write_text("Second source", encoding="utf-8")
    first_started = threading.Event()
    release_first = threading.Event()
    calls = []

    def read_preview(path):
        calls.append(path)
        if path == str(first_path):
            first_started.set()
            release_first.wait(5)
            return "Stale first source text"
        return "Current second source text"

    monkeypatch.setattr(guided_fetch, "_read_preview", read_preview)
    window = guided_fetch.create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": [
            {
                "ref_id": "r1", "ref_number": 1, "parsed": {"title": "First"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [],
                                           "preview_path": str(first_path)},
            },
            {
                "ref_id": "r2", "ref_number": 2, "parsed": {"title": "Second"},
                "resolve": {}, "fetch": {"tier": None, "pending_tasks": [],
                                           "preview_path": str(second_path)},
            },
        ]},
    )

    def pump_until(predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        app.processEvents()
        return predicate()

    try:
        window.show()
        app.processEvents()
        window.tabs.setCurrentWidget(window._preview_tab_widget)
        assert pump_until(first_started.is_set)

        view = window._detail_views["Preview"]
        assert view["preview_stack"].currentWidget() is view["preview_loader"]
        bars = view["preview_loader"].findChildren(QFrame, "previewSkeletonBar")
        assert len(bars) == 6
        assert all(
            animation.state() == QAbstractAnimation.State.Running
            for animation in view["preview_animations"]
        )

        window.table.selectRow(1)
        app.processEvents()
        assert window._current_ref_id == "r2"
        assert view["preview"].toPlainText() == ""
        release_first.set()
        assert pump_until(lambda: view["preview"].toPlainText() == "Current second source text")
        assert calls == [str(first_path), str(second_path)]
        assert view["preview"].toPlainText() != "Stale first source text"

        window.tabs.setCurrentIndex(0)
        app.processEvents()
        assert view["preview"].toPlainText() == ""
        assert all(
            animation.state() == QAbstractAnimation.State.Stopped
            for animation in view["preview_animations"]
        )
        window.tabs.setCurrentWidget(window._preview_tab_widget)
        assert pump_until(lambda: view["preview"].toPlainText() == "Current second source text")
        assert calls == [str(first_path), str(second_path), str(second_path)]
    finally:
        release_first.set()
        deadline = time.monotonic() + 3
        while window._preview_thread is not None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        window.close()


def test_preview_reader_keeps_the_existing_100k_character_limit(tmp_path):
    from core.gui.guided_fetch import _read_preview

    source_path = tmp_path / "long-source.txt"
    expected = "x" * 100_000
    source_path.write_text(expected + "trailing text", encoding="utf-8")

    assert _read_preview(str(source_path)) == expected


def test_qt_guided_ocr_completion_refreshes_the_selected_staged_preview(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import threading
    import time
    from types import SimpleNamespace
    from PySide6 import QtCore, QtGui
    from PySide6.QtWidgets import QApplication, QFrame, QMessageBox
    from core.app.commands import tasks as task_app
    from core.app.guided_fetch import (
        GuidedFetchController,
        build_source_inventory,
        source_payload,
    )
    from core.fetch.admission import provided_fulltext
    from core.fetch.extraction import ocr as fetch_ocr
    from core.gui import guided_fetch
    from core.infra.db.repository import RunRepository

    app = QApplication.instance() or QApplication([])
    qt_warnings = []
    run_dir = tmp_path / "ocr"
    run_dir.mkdir()
    repo = RunRepository.create(
        str(run_dir), run_id="guided-ocr-preview", input_path="ms.pdf",
        input_sha256="x", accuracy="standard", style=None, model_id=None,
        http_profile="default", challenge_mode="off", fixture_fingerprint="fixture",
    )
    try:
        repo.replace_parse_payload(
            claims=[],
            references=[{
                "id": "r1", "ref_number": 1,
                "raw_entry": "Doe J. A scanned article. Journal of Tests. 2020.",
                "doi": "10.1234/scanned", "title": "A scanned article",
                "source_type": "article",
            }],
            citations=[],
        )
        repo.upsert_resolve_result("r1", {
            "status": "resolved", "fulltext_exists": "unknown",
            "reference_status_tag": "confirmed", "fabrication_risk": "low",
            "tag_reason": "fixture",
        })
        row = repo._conn.execute(
            "SELECT * FROM reference_entries WHERE ref_id='r1'"
        ).fetchone()
        reference = {field: row[field] for field in (
            "ref_number", "raw_entry", "title", "doi", "pmid", "url", "isbn",
            "year", "source_type", "source_kind", "indexability",
            "source_type_confidence",
        )}
        repo.create_task(
            task_id="fetch:r1", slot="fetch", ref_id="r1", claim_id=None,
            scope=None,
            task_payload={
                "kind": "fetch", "ref_id": "r1", "answer": None,
                "status": "pending", "ref_number": 1, "reference": reference,
                "source_identity": {
                    "reference_status_tag": "confirmed", "fabrication_risk": "low",
                    "tag_reason": "fixture", "matched_title": None,
                    "metadata_match": None,
                },
                "instructions": "Retrieve an auditable source.",
            },
        )
        assurance = repo.get_execution_assurance()
    finally:
        repo.close()

    scan = tmp_path / "scanned-source.pdf"
    scan.write_bytes(b"%PDF-1.4 fixture scan")
    parsed_text = (
        "A detailed source text recovered by OCR for the cited scanned article. " * 8
    )
    ocr_started = threading.Event()
    release_ocr = threading.Event()

    def delayed_ocr(*_args, **_kwargs):
        ocr_started.set()
        if not release_ocr.wait(5):
            raise RuntimeError("OCR test did not release its worker")
        return parsed_text, "fixture"

    monkeypatch.setattr(
        task_app, "_answer_gate",
        lambda _args: SimpleNamespace(gate=None, assurance=assurance),
    )
    monkeypatch.setattr(
        provided_fulltext.parse_extract, "probe_file",
        lambda _path: {"format": "pdf"},
    )
    monkeypatch.setattr(fetch_ocr, "ocr_pdf", delayed_ocr)
    monkeypatch.setattr(guided_fetch, "_preflight_source_file", lambda *_args: "ocr_pending")
    questions = []
    monkeypatch.setattr(QMessageBox, "information", lambda *_args: None)

    controller = GuidedFetchController(str(run_dir))
    proceeded = []
    window = guided_fetch.create_guided_fetch_window(
        str(run_dir), submit_source=controller.stage_source,
        proceed=lambda: proceeded.append(True), run_ocr=controller.run_ocr,
        inventory_loader=build_source_inventory,
    )
    critical_messages = []
    monkeypatch.setattr(
        window, "_application_modal_critical",
        lambda title, message: critical_messages.append((title, message)),
    )
    monkeypatch.setattr(
        window, "_application_modal_question",
        lambda title, message: questions.append((title, message)) or False,
    )

    def pump_until(predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        app.processEvents()
        return predicate()

    previous_message_handler = QtCore.qInstallMessageHandler(
        lambda _kind, _context, message: qt_warnings.append(str(message))
    )
    reopened_window = None
    try:
        window.show()
        window.tabs.setCurrentWidget(window._preview_tab_widget)
        app.processEvents()
        preview = window._detail_views["Preview"]
        assert preview["preview"].toPlainText() == "No preview available."
        assert window._queue_source_stage(
            "r1", source_payload(file_path=str(scan), tier="fulltext"),
            display_name=scan.name, audit_path=str(scan), preflight="ocr_pending",
        )
        assert pump_until(ocr_started.is_set)
        assert not window._preflight_busy()
        assert not window._source_stage_busy()
        assert critical_messages == []
        assert questions == []
        assert window.table.item(0, 2).text() != "Full text"
        pending_inventory = build_source_inventory(str(run_dir))
        assert pending_inventory["staged_sources"][0]["source_tier"] == "fulltext"
        assert any(
            scan["ref_id"] == "r1" and scan["status"] == "pending"
            for scan in pending_inventory["ocr_queue"]
        )
        reopened_window = guided_fetch.create_guided_fetch_window(
            str(run_dir), submit_source=controller.stage_source,
            proceed=lambda: None, run_ocr=controller.run_ocr,
            inventory_loader=build_source_inventory,
        )
        assert reopened_window.table.item(0, 2).text() != "Full text"
        release_ocr.set()
        assert pump_until(lambda: window._ocr_thread is None)
        assert window.table.item(0, 2).text() == "Full text"
        reopened_window._refresh_inventory_preserving_navigation(
            build_source_inventory(str(run_dir))
        )
        assert reopened_window.table.item(0, 2).text() == "Full text"
        preview_ready = pump_until(
            lambda: preview["preview"].toPlainText() == parsed_text
        )
        assert preview_ready, {
            "ocr_thread_active": window._ocr_thread is not None,
            "ocr_active_jobs": window._ocr_active_jobs,
            "ocr_pending_jobs": window._pending_auto_ocr_jobs,
            "ocr_row_status": window._ocr_row_status,
            "staged_ocr_refs": sorted(window._staged_ocr_refs),
            "status_bar": window.statusBar().currentMessage(),
            "preview": preview["preview"].toPlainText(),
            "critical_messages": critical_messages,
        }
        fetch = window._model.entry("r1")["fetch"]
        assert fetch["preview_kind"] == "guided_ocr_staged"
        assert fetch["tier"] is None
        assert fetch["sources"] == []
        assert "pending Fetch checks" in preview["headline"].text()
        assert "not admitted" in preview["headline"].text()

        # Refresh the real staged OCR preview through a delayed reader, then
        # exercise Continue while its painted loading bars are still visible.
        refresh_started = threading.Event()
        release_refresh = threading.Event()

        def delayed_preview(_path):
            refresh_started.set()
            release_refresh.wait(5)
            return parsed_text

        monkeypatch.setattr(guided_fetch, "_read_preview", delayed_preview)
        window._clear_preview()
        window._request_preview()
        assert pump_until(refresh_started.is_set)
        bars = preview["preview_loader"].findChildren(
            QFrame, "previewSkeletonBar"
        )
        assert len(bars) == 6
        assert all(bar.graphicsEffect() is None for bar in bars)
        assert all(
            animation.state() == QtCore.QAbstractAnimation.State.Running
            for animation in preview["preview_animations"]
        )

        for dark in (False, True):
            window._set_dark_theme(dark)
            app.processEvents()
            for bar in bars:
                image = QtGui.QImage(
                    bar.size(), QtGui.QImage.Format.Format_ARGB32_Premultiplied
                )
                image.fill(QtCore.Qt.GlobalColor.transparent)
                bar.render(image)
                assert image.pixelColor(image.width() // 2, image.height() // 2).alpha() > 0

        monkeypatch.setattr(
            window, "_application_modal_question",
            lambda title, message: questions.append((title, message)) or True,
        )
        window._proceed_clicked()
        assert proceeded == [True]
        assert window._preview_close_when_finished
        assert all(
            animation.state() == QtCore.QAbstractAnimation.State.Stopped
            for animation in preview["preview_animations"]
        )
        release_refresh.set()
        assert pump_until(lambda: not window.isVisible() and window._preview_thread is None)
        assert not [
            message for message in qt_warnings
            if "QPainter" in message or "QWidgetEffectSourcePrivate" in message
        ]
    finally:
        release_ocr.set()
        if "release_refresh" in locals():
            release_refresh.set()
        deadline = time.monotonic() + 3
        while (
            window._ocr_thread is not None or window._preflight_busy()
        ) and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        if reopened_window is not None:
            reopened_window.close()
        window.close()
        app.processEvents()
        QtCore.qInstallMessageHandler(previous_message_handler)


def test_extension_status_box_requires_a_matching_guided_fetch_proof_and_reflows(
    monkeypatch, tmp_path,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    import core.app.browser_capture as browser_capture
    from core.gui.guided_fetch import _OCR_DEFAULT, create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    reported = {"value": {
        "status": "connected",
        "extension_installed": True,
        "host_registered": True,
        "guided_fetch": None,
    }, "error": None}
    def read_extension_status(*, service=None):
        if reported["error"] is not None:
            raise RuntimeError(reported["error"])
        return reported["value"]
    monkeypatch.setattr(
        browser_capture, "extension_status", read_extension_status,
    )
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None, inventory_loader=lambda _run: {"references": []},
    )
    try:
        window.show()
        app.processEvents()
        session_id = window._guided_session_id
        run_dir = str(Path(window._run_dir).resolve())
        expected_linked = _OCR_DEFAULT["guided_fetch_connection_linked"]
        expected_waiting = _OCR_DEFAULT["guided_fetch_connection_automatic"]

        # A live extension heartbeat and registered host can describe the
        # Library connection; they do not prove this Guided fetch session.
        invalid_proofs = [
            None,
            {"session_id": "older-session", "run_dir": run_dir, "linked": True},
            {"session_id": session_id, "run_dir": str(tmp_path / "other-run"), "linked": True},
            {"session_id": session_id, "run_dir": run_dir, "linked": False},
            {"session_id": session_id, "run_dir": run_dir},
            {"session_id": session_id, "run_dir": ".", "linked": True},
            "malformed",
        ]
        for proof in invalid_proofs:
            reported["value"] = {
                "status": "connected", "extension_installed": True,
                "host_registered": True, "guided_fetch": proof,
            }
            window._refresh_browser_extension_status()
            assert window.browser_extension_status.text() == expected_waiting
            assert window.install_extension_button.isVisible()
            assert window.install_extension_button.isEnabled()

        reported["value"] = {
            "status": "connected", "extension_installed": True,
            "host_registered": True,
            "guided_fetch": {
                "session_id": session_id, "run_dir": run_dir, "linked": True,
            },
        }
        window._refresh_browser_extension_status()
        assert window.browser_extension_status.text() == expected_linked
        assert window.install_extension_button.isHidden()

        reported["error"] = "status pipe failed"
        window._refresh_browser_extension_status()
        assert window.browser_extension_status.text() == _OCR_DEFAULT[
            "guided_fetch_connection_error"
        ]
        assert window.install_extension_button.isVisible()
        reported["error"] = None

        # The real widget remains plain text, borderless, and non-overlapping
        # at compact and wide dialog sizes in both themes.
        reported["value"]["guided_fetch"] = None
        window._refresh_browser_extension_status()
        box = window.extension_status_box
        assert box.frameShape() == QtWidgets.QFrame.Shape.NoFrame
        assert window.browser_extension_detail.textFormat() == QtCore.Qt.TextFormat.PlainText
        assert window.browser_extension_icon.size() == QtCore.QSize(28, 28)
        measured_widths = {}
        for width, height, detail_width in ((1120, 700, 360), (1600, 900, 550)):
            window.resize(width, height)
            window.detail_splitter.setSizes([width - detail_width, detail_width])
            app.processEvents()
            measured_widths[width] = box.width()
            for dark in (False, True):
                window._set_dark_theme(dark)
                app.processEvents()
                content_widgets = (
                    window.browser_extension_icon,
                    window.browser_extension_status,
                    window.browser_extension_detail,
                    window.install_extension_button,
                )
                rects = [
                    QtCore.QRect(
                        widget.mapTo(box, QtCore.QPoint(0, 0)), widget.size(),
                    )
                    for widget in content_widgets
                ]
                assert all(not rects[left].intersects(rects[right])
                           for left in range(len(rects))
                           for right in range(left + 1, len(rects)))
                assert box.width() >= max(rect.width() for rect in rects)
        assert measured_widths[1120] < measured_widths[1600]
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("host_registered", [False, True], ids=["repair-host", "open-existing-host"])
def test_extension_status_action_reconnects_without_a_source_or_store_enrollment(
    monkeypatch, tmp_path, host_registered,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from threading import Event
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    import core.app.browser_capture.install as native_install
    from core.gui.guided_fetch import _OCR_DEFAULT, create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    state = {
        "host_registered": host_registered,
        "extension_installed": True,
        "status_read_error": False,
    }
    installed = []
    opened = []
    installer_started = Event()

    def extension_status(*, service=None):
        if state["status_read_error"]:
            raise RuntimeError("status pipe failed")
        return {
            "status": "connected" if state["host_registered"] else "disconnected",
            "extension_installed": state["extension_installed"],
            "host_registered": state["host_registered"],
            "guided_fetch": None,
        }

    def repair(browser="chrome", *, state_root=None, _repair_only=False):
        installed.append((browser, state_root, _repair_only))
        installer_started.set()
        state["host_registered"] = True
        return {"registered": True, "extension_installed": True}

    monkeypatch.setattr(browser_capture, "extension_status", extension_status)
    monkeypatch.setattr(browser_capture, "install_extension", repair)
    monkeypatch.setattr(
        native_install, "open_browser_url",
        lambda url, browser="chrome": opened.append((url, browser)) or {"opened": True},
    )
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None, inventory_loader=lambda _run: {"references": []},
    )
    lease_refreshes = []
    monkeypatch.setattr(
        window._browser_capture_service.store, "refresh_active_guided_session",
        lambda session_id, run_dir: lease_refreshes.append((session_id, run_dir)) or True,
    )
    try:
        window.show()
        app.processEvents()
        assert window.install_extension_button.isVisible()
        assert window.install_extension_button.text() == _OCR_DEFAULT[
            "guided_fetch_connection_reconnect"
        ]
        # If a reconnect button's next status read now says the extension is
        # missing, change the offer to Install but do not start Store setup in
        # the same click. The caption may wrap on a narrow panel; dispatch
        # follows the rendered action mode rather than comparing that text.
        window.install_extension_button.setText("Reconnect\nto Fetch")
        state["extension_installed"] = False
        window.install_extension_button.click()
        assert window.browser_extension_status.text() == _OCR_DEFAULT[
            "guided_fetch_connection_unlinked"
        ]
        assert window.install_extension_button.text() == _OCR_DEFAULT[
            "guided_fetch_assisted_browser"
        ]
        assert installed == []
        assert opened == []
        assert lease_refreshes == []
        state["extension_installed"] = True
        window.install_extension_button.click()
        assert window.browser_extension_status.text() == _OCR_DEFAULT[
            "guided_fetch_connection_pending"
        ]
        assert not window.install_extension_button.isEnabled()
        assert window._extension_status_wait_timer.interval() == 20_000
        assert window._extension_status_wait_timer.isActive()
        assert window._extension_status_spinner_timer.isActive()
        assert lease_refreshes == [(window._guided_session_id, window._run_dir)]
        if host_registered:
            assert installed == []
            assert opened == [(None, "chrome")]
        else:
            assert _pump_until_qt(app, installer_started.is_set)
            assert _pump_until_qt(app, lambda: window._browser_install_thread is None)
            assert installed == [("chrome", window._browser_capture_service.state_root, True)]
            assert opened == [(None, "chrome")]

        # No acknowledgement was returned. The action stays pending until its
        # explicit deadline, then becomes actionable error state.
        assert window.browser_extension_status.text() == _OCR_DEFAULT[
            "guided_fetch_connection_pending"
        ]
        window._extension_status_wait_timer.timeout.emit()
        assert window.browser_extension_status.text() == _OCR_DEFAULT[
            "guided_fetch_connection_error"
        ]
        assert window.install_extension_button.isEnabled()
        assert not window._extension_status_spinner_timer.isActive()
        assert opened == [(None, "chrome")]

        # A failed status read is red; retrying it cannot silently enroll the
        # extension if the next read says it is missing.
        state["status_read_error"] = True
        window.install_extension_button.click()
        assert window.browser_extension_status.text() == _OCR_DEFAULT[
            "guided_fetch_connection_error"
        ]
        assert window.install_extension_button.text() == _OCR_DEFAULT[
            "guided_fetch_connection_reconnect"
        ]
        assert installed == ([] if host_registered else [
            ("chrome", window._browser_capture_service.state_root, True)
        ])
        assert opened == [(None, "chrome")]
        state["status_read_error"] = False
        state["extension_installed"] = False
        window.install_extension_button.click()
        assert window.browser_extension_status.text() == _OCR_DEFAULT[
            "guided_fetch_connection_unlinked"
        ]
        assert window.install_extension_button.text() == _OCR_DEFAULT[
            "guided_fetch_assisted_browser"
        ]
        assert opened == [(None, "chrome")]
    finally:
        window.close()
        app.processEvents()


@pytest.mark.parametrize("issue", ["translocated", "protected_folder", None])
def test_connection_panel_shows_macos_chrome_access_warning_until_connected(
    monkeypatch, tmp_path, issue,
):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtWidgets
    import core.app.browser_capture as browser_capture
    import core.app.browser_capture.install as native_install
    from core.gui.guided_fetch import _OCR_DEFAULT, create_guided_fetch_window

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    status = {
        "status": "disconnected", "extension_installed": True,
        "host_registered": True, "guided_fetch": None,
    }
    monkeypatch.setattr(browser_capture, "extension_status", lambda *, service=None: status)
    monkeypatch.setattr(native_install, "native_host_access_issue", lambda *a, **k: issue)
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_args, **_kwargs: None,
        proceed=lambda: None, inventory_loader=lambda _run: {"references": []},
    )
    try:
        window.show()
        app.processEvents()
        warning = window.browser_extension_access_warning
        assert window._extension_status_tone != "green"
        if issue is None:
            assert not warning.isVisible()
            assert warning.text() == ""
        else:
            assert warning.isVisible()
            assert warning.text() == _OCR_DEFAULT[
                f"guided_fetch_connection_access_{issue}"
            ]
        window._set_extension_status_state(
            "green", "guided_fetch_connection_linked",
            "guided_fetch_connection_linked_detail", status,
        )
        app.processEvents()
        assert not warning.isVisible()
        window._set_extension_status_state(
            "blue", "guided_fetch_connection_pending",
            "guided_fetch_connection_pending_detail", status,
        )
        app.processEvents()
        assert warning.isVisible() is (issue is not None)
    finally:
        window.close()
        app.processEvents()


def _overview_reference(number, kind, **extra):
    reference = {
        "ref_id": f"r{number}",
        "ref_number": number,
        "parsed": {"title": f"Cited work {number}"},
        "resolve": {},
        "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
    }
    if kind == "abstract":
        reference["resolve"] = {"status": "resolved"}
        reference["fetch"] = {"tier": "abstract", "pending_tasks": []}
    elif kind == "full":
        reference["resolve"] = {"status": "resolved"}
        reference["fetch"] = {
            "tier": "fulltext", "pending_tasks": [],
            "sources": [{"available": True, "tier": "fulltext"}],
        }
    reference.update(extra)
    return reference


def _overview_window(monkeypatch, tmp_path, kinds, reports=None):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    references = [
        _overview_reference(number, kind)
        for number, kind in enumerate(kinds, start=1)
    ]
    app = QApplication.instance() or QApplication([])
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_a, **_k: None,
        proceed=lambda: None,
        inventory_loader=lambda _run: {
            "run": {"phase": "fetch", "status": "paused"},
            "references": references,
        },
        partial_report=(lambda: reports.append(True)) if reports is not None
        else (lambda: None),
    )
    window.resize(1290, 820)
    window.show()
    app.processEvents()
    return app, window


from PySide6.QtWidgets import QFrame, QLabel, QPushButton  # noqa: E402


def _attention_rows(window):
    from PySide6.QtWidgets import QPushButton

    return window.overview_page.findChildren(
        QPushButton, "guidedFetchOverviewAttentionRow"
    )


def _visible_table_refs(window):
    from PySide6.QtCore import Qt

    return [
        window.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        for row in range(window.table.rowCount())
        if not window.table.isRowHidden(row)
    ]


_OVERVIEW_KINDS = ["none", "none", "full", "abstract", "full", "abstract", "none", "full"]


def test_overview_attention_list_matches_next_predicate_and_opens_source(
    monkeypatch, tmp_path,
):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        expected = ["r1", "r2", "r4", "r6", "r7"]
        assert [r for r in expected if window._source_needs_attention(r)] == expected
        assert not any(
            window._source_needs_attention(r) for r in ("r3", "r5", "r8")
        )
        rows = _attention_rows(window)
        # Grouped by type: identity-uncertain rows first, then abstract-only.
        assert [row.property("refId") for row in rows] == ["r1", "r2", "r7", "r4", "r6"]
        assert window.overview_attention_title.text() == "5 sources need your attention"
        assert not window.overview_attention_more.isVisible()
        assert not window.overview_attention_empty.isVisible()
        assert rows[0].cursor().shape() == Qt.CursorShape.PointingHandCursor
        assert rows[0].focusPolicy() == Qt.FocusPolicy.StrongFocus
        assert "Cited work 1" in rows[0].accessibleName()
        window.table.selectRow(0)
        app.processEvents()
        window.table.clearSelection()
        window._selected()
        app.processEvents()
        rows[2].setFocus()
        QTest.keyClick(rows[2], Qt.Key.Key_Return)
        app.processEvents()
        assert _selected_ref(window) == "r7"
        assert window.detail_page_stack.currentWidget() is window.detail_scroll
        window.close_detail_button.click()
        app.processEvents()
        assert window.detail_page_stack.currentWidget() is window.overview_scroll
        _attention_rows(window)[3].click()
        app.processEvents()
        assert _selected_ref(window) == "r4"
        assert window.detail_page_stack.currentWidget() is window.detail_scroll
    finally:
        window.close()
        app.processEvents()


def _selected_ref(window):
    from PySide6.QtCore import Qt

    rows = window.table.selectionModel().selectedRows()
    return (
        window.table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        if rows else None
    )


def test_overview_start_button_selects_first_attention_source(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, ["full", "abstract", "none"])
    try:
        assert window.overview_start_button.isVisible()
        window.overview_start_button.click()
        app.processEvents()
        assert _selected_ref(window) == "r2"
        assert window.detail_page_stack.currentWidget() is window.detail_scroll
    finally:
        window.close()
        app.processEvents()


def test_select_source_opens_requested_source_detail(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, ["full", "abstract", "none"])
    try:
        window.select_source("r3")
        app.processEvents()
        assert _selected_ref(window) == "r3"
        assert window.detail_page_stack.currentWidget() is window.detail_scroll
    finally:
        window.close()
        app.processEvents()


def test_overview_attention_list_is_capped_and_show_all_filters_table(
    monkeypatch, tmp_path,
):
    kinds = ["full", "none", "none", "abstract", "none", "none", "abstract", "none", "full"]
    app, window = _overview_window(monkeypatch, tmp_path, kinds)
    try:
        assert len(_attention_rows(window)) == 6
        assert window.overview_attention_more.isVisible()
        assert window.overview_attention_more.text() == "Show all 7 in the list"
        window.overview_attention_more.click()
        app.processEvents()
        assert _visible_table_refs(window) == [
            "r2", "r3", "r4", "r5", "r6", "r7", "r8",
        ]
    finally:
        window.close()
        app.processEvents()


def test_overview_without_attention_sources_shows_full_text_line(
    monkeypatch, tmp_path,
):
    app, window = _overview_window(monkeypatch, tmp_path, ["full", "full"])
    try:
        assert _attention_rows(window) == []
        assert window.overview_attention_empty.isVisible()
        assert window.overview_attention_empty.text() == "Every source has full text."
        assert not window.overview_start_button.isVisible()
        assert not window.overview_attention_head.isVisible()
        assert not window.overview_attention_more.isVisible()
    finally:
        window.close()
        app.processEvents()


def _overview_labels(window, name):
    return [label.text() for label in window.overview_page.findChildren(QLabel, name)]


def test_overview_has_no_segments_and_lists_attention_directly(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        assert not hasattr(window, "overview_segment")
        assert not hasattr(window, "overview_segment_buttons")
        assert not window.overview_page.findChildren(
            QPushButton, "guidedFetchOverviewFilterPill"
        )
        assert window.overview_attention_title.text() == "5 sources need your attention"
        assert window.overview_ready_summary.isVisible()
        assert window.overview_ready_text.text() == (
            "The other 3 sources already have full text."
        )
        window.overview_start_button.click()
        app.processEvents()
        assert _selected_ref(window) == "r1"
    finally:
        window.close()
        app.processEvents()


def test_overview_groups_rows_by_type_when_types_differ(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        assert _overview_labels(window, "guidedFetchOverviewAttentionGroup") == [
            "Identity uncertain · 3", "Abstract · 2",
        ]
        # Rows follow their group: first-appearing type first, table order inside.
        assert [r.property("refId") for r in _attention_rows(window)] == [
            "r1", "r2", "r7", "r4", "r6",
        ]
        assert [r.findChildren(QLabel)[0].text() for r in _attention_rows(window)] == [
            "1", "2", "7", "4", "6",
        ]
    finally:
        window.close()
        app.processEvents()


def test_overview_single_type_has_no_group_headers_and_singular_text(
    monkeypatch, tmp_path,
):
    app, window = _overview_window(monkeypatch, tmp_path, ["none", "full"])
    try:
        assert _overview_labels(window, "guidedFetchOverviewAttentionGroup") == []
        assert len(_attention_rows(window)) == 1
        assert window.overview_attention_title.text() == "1 source needs your attention"
        assert window.overview_ready_text.text() == (
            "The other source already has full text."
        )
    finally:
        window.close()
        app.processEvents()


def test_overview_every_status_chip_carries_an_icon(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        for row in _attention_rows(window):
            chip = row.findChild(QFrame, "guidedFetchOverviewStatusChip")
            icon = chip.findChild(QLabel, "guidedFetchOverviewStatusChipIcon")
            text = chip.findChild(QLabel, "guidedFetchOverviewStatusChipText")
            assert icon is not None and not icon.pixmap().isNull()
            assert icon.property("iconKey")
            assert text.text()
        icons = [
            label.property("iconKey") for label in window.overview_page.findChildren(
                QLabel, "guidedFetchOverviewStatusChipIcon"
            )
        ]
        assert icons[:3] == ["hist-question"] * 3
    finally:
        window.close()
        app.processEvents()


def test_overview_ready_summary_hidden_without_attention_or_ready(
    monkeypatch, tmp_path,
):
    app, window = _overview_window(monkeypatch, tmp_path, ["full", "full"])
    try:
        assert not window.overview_ready_summary.isVisible()
        assert window.overview_attention_empty.isVisible()
    finally:
        window.close()
        app.processEvents()
    app, window = _overview_window(monkeypatch, tmp_path, ["none", "none"])
    try:
        assert not window.overview_ready_summary.isVisible()
        assert window.overview_attention_title.text() == "2 sources need your attention"
    finally:
        window.close()
        app.processEvents()


def test_overview_partial_report_button_is_quiet_and_calls_callback(
    monkeypatch, tmp_path,
):
    reports = []
    app, window = _overview_window(
        monkeypatch, tmp_path, ["none", "full"], reports=reports
    )
    try:
        button = window.overview_report_button
        assert button.isVisible() and button.isEnabled()
        assert "background: transparent" in button.styleSheet()
        assert button.parent() is window.overview_stop_box
        assert button.icon().isNull()
        button.click()
        assert reports == [True]
        monkeypatch.setattr(window, "_partial_report_busy", lambda: True)
        window._update_partial_report_button()
        assert not button.isEnabled()
    finally:
        window.close()
        app.processEvents()


def test_overview_clean_pill_hides_when_alerts_exist(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, ["none", "full"])
    try:
        assert not hasattr(window, "overview_no_source_title")
        assert not hasattr(window, "overview_clean_status")
        assert not hasattr(window, "overview_clean_icon")
        assert not window.overview_heading.isVisible()
        assert not window.overview_suspects_card.isVisible()
        window._model = GuidedFetchViewModel({
            "run": {"phase": "fetch", "status": "paused"},
            "references": [
                _overview_reference(
                    1, "none", fabrication_suspicion={"suspected": True}
                ),
                _overview_reference(2, "full"),
            ],
        })
        window._render_rows()
        app.processEvents()
        assert window.overview_heading.isVisible()
        assert window.overview_suspects_card.isVisible()
        assert [r.property("refId") for r in _attention_rows(window)] == ["r1"]
    finally:
        window.close()
        app.processEvents()


def test_overview_has_no_guidance_chips_and_rebuilds_on_theme_and_font(
    monkeypatch, tmp_path,
):
    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        assert not hasattr(window, "_overview_chips")
        assert window.overview_page.findChild(
            QFrame, "guidedFetchOverviewChip"
        ) is None
        window._set_dark_theme(True)
        window._change_font_size(2)
        app.processEvents()
        assert len(_attention_rows(window)) == 5
        assert "#223b59" in _attention_rows(window)[0].styleSheet()
        assert window.overview_attention_title.styleSheet().count("font-size") == 1
        assert "dashed" in window.overview_stop_box.styleSheet()
    finally:
        window.close()
        app.processEvents()


def _primary_buttons(window):
    return [
        b for b in window.overview_page.findChildren(QPushButton)
        if b.isVisible() and "#175fe6" in b.styleSheet().split("{")[1][:60]
        and "background: #175fe6" in b.styleSheet()
    ]


def test_overview_title_has_count_and_single_primary_button(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        assert window.overview_attention_title.text() == "5 sources need your attention"
        assert _primary_buttons(window) == [window.overview_start_button]
        assert window.overview_start_button.full_text().startswith("Start with the first source")
        assert not window.overview_page.findChildren(QLabel, "guidedFetchOverviewNoSourceTitle")
        for button in window.overview_page.findChildren(QPushButton):
            assert button.text() not in ("Open in Chrome", "Open in browser")
    finally:
        window.close()
        app.processEvents()


def test_overview_has_no_skip_remaining_button_and_stop_box_sits_below_start(
    monkeypatch, tmp_path,
):
    app, window = _overview_window(monkeypatch, tmp_path, ["none", "full"], reports=[])
    try:
        assert not hasattr(window, "overview_skip_button")
        assert not hasattr(window, "overview_footer")
        assert window.overview_page.findChild(
            QPushButton, "guidedFetchOverviewSkipRemaining"
        ) is None
        assert window.proceed_button.isVisible()
        for width in (320, 900):
            window.overview_scroll.setFixedWidth(width)
            app.processEvents()
            box, start = window.overview_stop_box, window.overview_start_button
            report = window.overview_report_button
            assert box.isVisible() and report.isVisible()
            assert box.geometry().top() >= start.geometry().bottom()
            assert window.overview_stop_tip.geometry().top() >= box.geometry().bottom()
            assert report.geometry().left() >= 0
            assert report.geometry().right() <= box.width()
        style = window.overview_report_button.styleSheet().split("QPushButton:hover")[0]
        assert "background: transparent" in style and "#175fe6" not in style
        assert "border: 1px solid transparent" not in style
    finally:
        window.close()
        app.processEvents()


def test_overview_stop_box_text_singular_plural_and_zero(monkeypatch, tmp_path):
    expected = {
        ("none", "full", "full"): (
            "The analysis is interrupted and the report includes only the "
            "2 sources that are already ready."
        ),
        ("none", "full"): (
            "The analysis is interrupted and the report includes only the "
            "source that is already ready."
        ),
        ("none", "none"): (
            "The analysis is interrupted and the report includes no source, "
            "because none is ready yet."
        ),
    }
    for kinds, text in expected.items():
        app, window = _overview_window(monkeypatch, tmp_path, list(kinds))
        try:
            assert window.overview_stop_heading.text() == "Want to stop here?"
            assert window.overview_stop_text.text() == text
        finally:
            window.close()
            app.processEvents()


def test_overview_stop_button_calls_partial_report_and_respects_busy(
    monkeypatch, tmp_path,
):
    reports = []
    app, window = _overview_window(
        monkeypatch, tmp_path, ["none", "full"], reports=reports
    )
    try:
        assert window.overview_report_button.text().replace("\n", " ") == (
            "Stop and create partial report"
        )
        window.overview_report_button.click()
        assert reports == [True]
        monkeypatch.setattr(window, "_partial_report_busy", lambda: True)
        window._update_partial_report_button()
        assert not window.overview_report_button.isEnabled()
        window.overview_report_button.click()
        assert reports == [True]
    finally:
        window.close()
        app.processEvents()


def test_overview_tip_points_to_continue_and_hides_without_attention(
    monkeypatch, tmp_path,
):
    app, window = _overview_window(monkeypatch, tmp_path, ["none", "none", "full"])
    try:
        assert window.overview_stop_tip.isVisible()
        assert window.overview_stop_tip.text() == (
            "To continue without the missing sources, use \u201cContinue\u201d below."
        )
    finally:
        window.close()
        app.processEvents()
    app, window = _overview_window(monkeypatch, tmp_path, ["none", "full"])
    try:
        assert window.overview_stop_tip.text() == (
            "To continue without the missing source, use \u201cContinue\u201d below."
        )
    finally:
        window.close()
        app.processEvents()
    app, window = _overview_window(monkeypatch, tmp_path, ["full"])
    try:
        assert not window.overview_stop_tip.isVisible()
    finally:
        window.close()
        app.processEvents()


def test_overview_layout_never_clips_at_narrow_and_wide_widths(monkeypatch, tmp_path):
    from PySide6.QtCore import QPoint

    long_title = "A very long cited work title " * 6
    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        window.overview_scroll.setFixedWidth(900)
        for width in (320, 480, 900):
            window.overview_scroll.setFixedWidth(width)
            window.overview_scroll.setMinimumWidth(0)
            window.resize(max(window.width(), 1290), 820)
            app.processEvents()
            page = window.overview_page
            assert page.width() <= window.overview_scroll.viewport().width()
            assert not window.overview_scroll.horizontalScrollBar().isVisible()
            for chip in page.findChildren(QFrame, "guidedFetchOverviewStatusChip"):
                left = chip.mapTo(page, QPoint(0, 0)).x()
                assert left >= 0 and left + chip.width() <= page.width()
            for button in (
                window.overview_start_button, window.overview_report_button,
            ):
                shown = button.text()
                if shown.replace("\n", " ") != button.full_text():
                    assert shown.endswith("\u2026")
                assert max(
                    button.fontMetrics().horizontalAdvance(line)
                    for line in shown.split("\n")
                ) <= button.width()
            for row in _attention_rows(window):
                labels = [c for c in row.children() if hasattr(c, "full_text")]
                assert labels and labels[0].toolTip() == labels[0].full_text()
                assert row.toolTip() == labels[0].full_text()
                badges = [
                    c for c in row.findChildren(QFrame, "guidedFetchOverviewStatusChip")
                    if c.sizePolicy().horizontalPolicy().name == "Maximum"
                    and c.findChild(QLabel, "guidedFetchOverviewStatusChipText").text()
                ]
                assert len(badges) == 1
                badge = badges[0]
                left = badge.mapTo(row, QPoint(0, 0)).x()
                assert left >= 0 and left + badge.width() <= row.width()
                assert badge.width() >= badge.sizeHint().width()
    finally:
        window.close()
        app.processEvents()


def test_overview_row_title_is_elided_with_full_text_tooltip(monkeypatch, tmp_path):
    app, window = _overview_window(monkeypatch, tmp_path, ["none", "full"])
    try:
        window.overview_scroll.setFixedWidth(480)
        window.table.item(0, 1).setText("A very long cited work title " * 6)
        window._refresh_overview_summary()
        app.processEvents()
        row = _attention_rows(window)[0]
        title = next(c for c in row.children() if hasattr(c, "full_text"))
        assert title.text().endswith("\u2026") and title.text() != title.full_text()
        assert title.toolTip() == title.full_text() == row.toolTip()
    finally:
        window.close()
        app.processEvents()


def test_source_list_shows_open_hint_pointer_and_whole_row_hover(
    monkeypatch, tmp_path,
):
    from PySide6.QtCore import Qt

    app, window = _overview_window(monkeypatch, tmp_path, _OVERVIEW_KINDS)
    try:
        # The pointer cursor and row hover replace the redundant hint line.
        assert not window.source_list_hint.isVisible()
        assert window.table.viewport().cursor().shape() == Qt.CursorShape.PointingHandCursor
        assert window.table.hasMouseTracking()
        delegate = window._source_row_delegate
        window._set_source_hover_row(2)
        assert delegate.hover_row == 2
        window._set_source_hover_row(-1)
        assert delegate.hover_row == -1
    finally:
        window.close()
        app.processEvents()


def test_qt_source_search_filters_the_session_table_and_clears_with_filters(tmp_path):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from core.gui.guided_fetch import create_guided_fetch_window

    app = QApplication.instance() or QApplication([])
    refs = [
        {
            "ref_id": ref_id, "ref_number": number,
            "parsed": {"title": title, "raw_entry": f"{title}. 2020."},
            "resolve": {}, "fetch": {"tier": None, "pending_tasks": [{"task_kind": "fetch"}]},
        }
        for ref_id, number, title in (
            ("a", 1, "Irrigazione a goccia"), ("b", 2, "Ombreggiamento del basilico"),
            ("c", 3, "Temperatura nelle serre"),
        )
    ]
    window = create_guided_fetch_window(
        str(tmp_path), submit_source=lambda *_: None, proceed=lambda: None,
        inventory_loader=lambda _run: {"references": refs},
    )
    try:
        def visible():
            return [
                window.table.item(row, 0).data(Qt_UserRole)
                ["ref_id"] if isinstance(window.table.item(row, 0).data(Qt_UserRole), dict)
                else window.table.item(row, 0).data(Qt_UserRole)
                for row in range(window.table.rowCount())
                if not window.table.isRowHidden(row)
            ]

        from PySide6.QtCore import Qt
        Qt_UserRole = Qt.ItemDataRole.UserRole
        assert len(visible()) == 3
        window.source_search.setText("BASIL")
        app.processEvents()
        assert len(visible()) == 1
        window.source_search.setText("zzz")
        assert visible() == []
        window.clear_source_filter_button.click()
        assert window.source_search.text() == ""
        assert len(visible()) == 3
    finally:
        window.close()

