# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""B7-04: the desktop file import protects the Library's existing text and works.

Ported from the library-authority probe (b7_04, section B), the way the desktop
GUI drives it: ``inspect`` with the Library inventory as references, then
``review_identity``, then ``save(rows)`` with no further arguments. A second,
different text for a work used to become a second active full text that won
reuse, and a document carrying another work's DOI used to rename that work.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from core.app.library import bibliography, catalog
from core.app.library import metadata as library_metadata
from core.app.library.importer import LibraryImporter
from core.fetch.storage import content_store

PACIFIC = "Durvalumab after chemoradiotherapy in stage III lung cancer"
DOI = "10.5555/gb.pacific"
FIRST_BODY = "The first document body has enough readable text to confirm identity. "
OTHER_BODY = "A different extraction of the same paper, with other words in the body. "


@pytest.fixture
def library(tmp_path, monkeypatch):
    def offline(scheme, identifier):
        raise library_metadata.LibraryMetadataError(
            "metadata provider unavailable in tests",
            provenance={"provider": "doi.org", "scheme": scheme, "requested_identifier": identifier})

    monkeypatch.setattr(library_metadata, "lookup_identity", offline)
    env = {content_store.ENV_STATE_DIR: str(tmp_path / "state")}
    run = str(tmp_path / "runs" / "anchor")
    content_store.preflight(run, env)
    return run, env


def _doc(tmp_path, name, title, body, author="Jane Doe"):
    path = tmp_path / name
    path.write_text(f"{title}\n{author}\n2024\nhttps://doi.org/{DOI}\n\n" + body * 12, encoding="utf-8")
    return path


def _import(library, path, **save_options):
    run, env = library
    references = list(catalog.inventory(run, environ=env).get("items") or ())
    (row,) = LibraryImporter(run, env, references=references).inspect([str(path)])
    assert row["status"] == "identified", row
    reviewed = LibraryImporter(run, env).review_identity(row)
    (saved,) = LibraryImporter(run, env).save([reviewed], **save_options)
    return saved


def _state(library):
    run, env = library
    conn = content_store._connect(run, env)
    try:
        return {
            "titles": [row["title"] for row in conn.execute("SELECT title FROM works ORDER BY work_id")],
            "texts": sorted(row["sha256"] for row in conn.execute(
                "SELECT sha256 FROM parsed_texts WHERE active=1 AND tier='fulltext'")),
            "originals": sorted(row["sha256"] for row in conn.execute(
                "SELECT sha256 FROM library_items WHERE active=1")),
        }
    finally:
        conn.close()


def _reused_text(library):
    run, env = library
    found = content_store.find_reusable_parsed_text(
        run, {"title": PACIFIC, "doi": DOI, "year": 2024, "first_author_surname": "Doe"},
        tiers=("fulltext",), environ=env, for_materialization=True)
    assert found is not None
    return found["text"]


def test_the_same_document_imported_twice_is_already_present(tmp_path, library):
    first = _doc(tmp_path, "first.txt", PACIFIC, FIRST_BODY)
    assert _import(library, first)["status"] == "stored"
    before = _state(library)
    again = _import(library, first)
    assert again["status"] == "stored" and again["already_in_library"] is True
    assert _state(library) == before


def test_a_different_text_for_a_work_with_full_text_needs_review_and_changes_nothing(tmp_path, library):
    assert _import(library, _doc(tmp_path, "first.txt", PACIFIC, FIRST_BODY))["status"] == "stored"
    before = _state(library)
    second = _import(library, _doc(tmp_path, "second.txt", PACIFIC, OTHER_BODY))
    assert (second["status"], second["reason_code"]) == ("needs_review", "replacement_required")
    assert _state(library) == before
    assert FIRST_BODY in _reused_text(library)


def test_a_document_with_another_works_doi_is_refused_and_keeps_the_works_title(tmp_path, library):
    assert _import(library, _doc(tmp_path, "first.txt", PACIFIC, FIRST_BODY))["status"] == "stored"
    before = _state(library)
    melanoma = _doc(tmp_path, "third.txt", "Nivolumab plus ipilimumab in advanced melanoma",
                    "This is a different paper that carries the DOI of the first one by mistake. ",
                    author="John Roe")
    refused = _import(library, melanoma)
    assert (refused["status"], refused["reason_code"]) == ("needs_review", "work_identity_conflict")
    assert _state(library) == before == {**before, "titles": [PACIFIC]}


def test_a_document_with_another_works_doi_cannot_rename_a_work_without_text(tmp_path, library):
    run, env = library
    entry = (f"@article{{p, title={{{PACIFIC}}}, author={{Antonia, Scott J.}}, year={{2024}},"
             f" doi={{{DOI}}}}}\n")
    bib = tmp_path / "refs.bib"
    bib.write_text(entry, encoding="utf-8")
    bibliography.import_file(bib, run, environ=env)
    before = _state(library)
    melanoma = _doc(tmp_path, "third.txt", "Nivolumab plus ipilimumab in advanced melanoma",
                    "This is a different paper that carries the DOI of the first one by mistake. ",
                    author="John Roe")
    refused = _import(library, melanoma)
    assert (refused["status"], refused["reason_code"]) == ("needs_review", "work_identity_conflict")
    assert _state(library) == before and before["titles"] == [PACIFIC] and before["texts"] == []


@pytest.mark.parametrize("language, fixes", [
    ("en", {"replacement_required": "delete the work from the Library first",
            "work_identity_conflict": "Correct or remove the identifier"}),
    ("it", {"replacement_required": "elimina prima l'opera dalla Libreria",
            "work_identity_conflict": "Correggi o rimuovi l'identificativo"}),
])
def test_the_review_dialog_says_how_to_resolve_each_refusal(language, fixes):
    import json
    from pathlib import Path

    from core.gui.reviews.library_reasons import library_reason_text

    locales = Path(library_reason_text.__code__.co_filename).resolve().parents[1] / "assets" / "locales"
    text = json.loads((locales / f"{language}.json").read_text(encoding="utf-8"))
    for code, fix in fixes.items():
        reason = library_reason_text(text, code)
        assert reason != text["library_reason_generic"] and fix in reason


def test_reimporting_the_same_file_rebuilds_a_lost_parsed_copy_in_place(tmp_path, library):
    # Protection must not leave the old row pointing at a missing file. The row
    # was stored by the unprotected desktop import of earlier versions, as existing Libraries hold it.
    run, env = library
    first = _doc(tmp_path, "first.txt", PACIFIC, FIRST_BODY)
    assert _import(library, first, protect_existing_fulltext=False)["status"] == "stored"
    conn = content_store._connect(run, env)
    try:
        (row,) = conn.execute("SELECT * FROM parsed_texts WHERE tier='fulltext'").fetchall()
    finally:
        conn.close()
    stored = Path(content_store.storage_root(run, env), *row["stored_relpath"].split("/"))
    stored.unlink()
    assert _import(library, first)["status"] == "stored"
    conn = content_store._connect(run, env)
    try:
        rows = conn.execute("SELECT parsed_text_id, active FROM parsed_texts WHERE tier='fulltext'").fetchall()
    finally:
        conn.close()
    assert [tuple(r) for r in rows] == [(row["parsed_text_id"], 1)] and stored.is_file()


def test_the_identity_check_runs_inside_the_archive_write_transaction(tmp_path, library, monkeypatch):
    # No other writer can add the conflicting work between the check and the write.
    seen = []
    original = catalog.identity_guard

    def recording(ref, error):
        guard = original(ref, error)
        return lambda conn: (seen.append(conn.in_transaction), guard(conn))[1]

    monkeypatch.setattr(catalog, "identity_guard", recording)
    assert _import(library, _doc(tmp_path, "first.txt", PACIFIC, FIRST_BODY))["status"] == "stored"
    assert seen == [True]
