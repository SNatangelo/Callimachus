# tests/test_desktop_library_integration.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A real PDF goes from desktop import review to reusable library text."""
import json
import time
from pathlib import Path

import pytest

from core.app.commands.desktop import _cache_rows
from core.app.library.importer import LibraryImporter
from core.fetch.storage import content_store


def test_real_pdf_review_save_refreshes_library_and_is_reusable(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    fitz = pytest.importorskip("pymupdf")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtCore, QtWidgets
    from core.gui.desktop import create_desktop_window

    original_settings = QtCore.QSettings

    class Settings(original_settings):
        def __init__(self, *args):
            if args == ("Callimachus", "Callimachus"):
                super().__init__(str(tmp_path / "preferences.ini"), original_settings.Format.IniFormat)
            else:
                super().__init__(*args)

    monkeypatch.setattr(QtCore, "QSettings", Settings)
    pdf = tmp_path / "paper.pdf"
    title = "Deterministic Library Integration Research"
    doi = "10.1234/library.integration"
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 100), title, fontsize=18)
    page.insert_text((72, 135), "Research Group 2024", fontsize=11)
    page.insert_text((72, 160), f"DOI: {doi}", fontsize=10)
    page.insert_textbox(
        (72, 190, 520, 760),
        "This paper presents readable evidence for the research and its results. " * 30,
        fontsize=10,
    )
    document.set_metadata({"title": "Thomson"})
    document.save(pdf)
    document.close()
    original_bytes = pdf.read_bytes()
    environ = {content_store.ENV_STATE_DIR: str(tmp_path / "state")}
    anchor = str(tmp_path / "runs" / ".desktop-cache-anchor")

    def importer():
        return LibraryImporter(anchor, environ)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from core.app.library import metadata as library_metadata

    def lookup(scheme, identifier):
        assert scheme == "doi" and identifier == doi
        return {
            "fields": {"doi": doi, "title": title, "authors": "Research Group", "year": 2024},
            "provenance": {
                "provider": "doi.org", "scheme": "doi",
                "requested_identifier": doi, "returned_identifier": doi,
                "response_sha256": "a" * 64,
            },
        }

    monkeypatch.setattr(library_metadata, "lookup_identity", lookup)
    window = create_desktop_window(
        cache_loader=lambda: _cache_rows(anchor, environ),
        library_import_callback=lambda paths, progress: importer().inspect(paths, progress_callback=progress),
        library_save_callback=lambda rows, progress: importer().save(rows, progress_callback=progress),
        library_pending_loader=lambda: importer().pending_rows(),
        library_identity_callback=lambda row, scheme, identifier: importer().review_identity(row, scheme, identifier),
    )

    def wait_for(condition):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            app.processEvents()
            if condition():
                return
            time.sleep(0.01)
        pytest.fail("library operation did not complete")

    try:
        window._start_library_import([str(pdf)])
        wait_for(lambda: window._library_dialog is not None)
        dialog = window._library_dialog
        row = dialog._row_widgets[0]
        assert row.title.full_text() == title
        assert doi in row.meta.full_text()
        pending = importer().pending_rows()
        assert len(pending) == 1
        assert pending[0]["status"] == "identified"
        assert row.checkbox.isEnabled()
        # A Ready row starts selected, so Save is already available.
        assert dialog.save_button.isEnabled()
        session_id = pending[0]["_session_id"]
        digest = pending[0]["sha256"]
        row.checkbox.setChecked(True)
        dialog._request_save()
        wait_for(lambda: not window._library_busy and len(window._cache_rows) == 1)
        assert not dialog.isVisible()
        assert window._library_dialog is None
        assert "1" in window.library_progress.text()
        assert importer().pending_rows() == []
        review_path = tmp_path / "state" / "library_imports" / session_id / "review.json"
        review = json.loads(review_path.read_text(encoding="utf-8"))["files"][digest]
        assert review["accepted_identity"]["source"] == "automatic_identifier_metadata"
        assert review["identity_review"]["metadata_lookup"]["response_sha256"] == "a" * 64
        assert review["revisions"][-2]["decision"] == "automatic_identity_accepted"
        assert review["revisions"][-1]["evidence"]["identity_source"] == "automatic_identifier_metadata"
        cached = content_store.find_reusable_parsed_text(
            anchor, {"title": title, "doi": doi}, environ=environ,
        )
        assert cached is not None
        assert Path(cached["stored_path"]).is_file()
        assert pdf.read_bytes() == original_bytes
    finally:
        if window._library_dialog is not None:
            window._library_dialog.close()
        window.close()
        app.processEvents()
