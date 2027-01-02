# core/gui/guided/workers.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Guided Fetch background workers (QObject run-slots executed on a thread).

Qt is never imported at import time: the Qt module is passed to
:func:`build_guided_workers`, which builds the classes once per process. The
three readers that tests patch on ``core.gui.guided_fetch`` are injected so the
workers keep resolving them through that module at call time.
"""
from __future__ import annotations

from functools import lru_cache

from .files import _sha256_file


@lru_cache(maxsize=None)
def build_guided_workers(QtCore, _read_preview, _read_parsed_text, _preflight_source_file):
    class OcrWorker(QtCore.QObject):
        progress = QtCore.Signal(object)
        finished = QtCore.Signal(object)
        failed = QtCore.Signal(str)

        def __init__(self, action, jobs):
            super().__init__()
            self._action = action
            self._jobs = jobs

        @QtCore.Slot()
        def run(self):
            try:
                self.finished.emit(self._action(self._jobs, self.progress.emit))
            except Exception as exc:
                self.failed.emit(str(exc))

    class PreviewWorker(QtCore.QObject):
        loaded = QtCore.Signal(object, object)

        def __init__(self, request, path: str):
            super().__init__()
            self._request = request
            self._path = path

        @QtCore.Slot()
        def run(self):
            try:
                text = _read_preview(self._path)
            except Exception:
                text = None
            self.loaded.emit(self._request, text)

    class ParsedTextWorker(QtCore.QObject):
        loaded = QtCore.Signal(object, object)

        def __init__(self, request, path: str):
            super().__init__()
            self._request = request
            self._path = path

        @QtCore.Slot()
        def run(self):
            try:
                text = _read_parsed_text(self._path)
            except Exception:
                text = None
            self.loaded.emit(self._request, text)

    class PreflightWorker(QtCore.QObject):
        finished = QtCore.Signal(object, object)

        def __init__(self, request):
            super().__init__()
            self._request = request

        @QtCore.Slot()
        def run(self):
            try:
                status = _preflight_source_file(
                    self._request["path"], self._request["tier"], self._request["run_dir"]
                )
                expected_sha256 = self._request.get("expected_sha256")
                actual_sha256 = (
                    _sha256_file(self._request["path"])
                    if expected_sha256 is not None else None
                )
                if expected_sha256 is not None and actual_sha256 != expected_sha256:
                    raise ValueError(
                        "The captured file no longer matches the browser-confirmed SHA-256."
                    )
                result = {"status": status, "sha256": actual_sha256, "error": None}
            except Exception as exc:
                result = {"status": None, "sha256": None, "error": str(exc)}
            self.finished.emit(self._request, result)

    class ProceedWorker(QtCore.QObject):
        finished = QtCore.Signal(object)

        def __init__(self, action, *, skip_remaining_confirmed: bool):
            super().__init__()
            self._action = action
            self._skip_remaining_confirmed = skip_remaining_confirmed
            self.outcome = None

        @QtCore.Slot()
        def run(self):
            try:
                self.outcome = {
                    "result": self._action(
                        skip_remaining_confirmed=self._skip_remaining_confirmed,
                    ),
                    "error": None,
                }
            except Exception as exc:
                self.outcome = {"result": None, "error": f"{type(exc).__name__}: {exc}"}
            self.finished.emit(self.outcome)

    class BrowserInstallWorker(QtCore.QObject):
        finished = QtCore.Signal(object)

        def __init__(self, installer):
            super().__init__()
            self._installer = installer

        @QtCore.Slot()
        def run(self):
            try:
                outcome = {"result": self._installer(browser="chrome"), "error": None}
            except Exception as exc:
                outcome = {"result": None, "error": f"{type(exc).__name__}: {exc}"}
            self.finished.emit(outcome)

    return (
        OcrWorker,
        PreviewWorker,
        ParsedTextWorker,
        PreflightWorker,
        ProceedWorker,
        BrowserInstallWorker,
    )
