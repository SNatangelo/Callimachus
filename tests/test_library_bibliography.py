from __future__ import annotations

import pytest
from pathlib import Path

from core.app.library import bibliography, catalog
from core.fetch.storage import content_store


def _store(tmp_path, name):
    run = tmp_path / "runs" / name
    run.mkdir(parents=True)
    return str(run), {content_store.ENV_STATE_DIR: str(tmp_path / f"state-{name}")}


def test_bibtex_nested_values_macros_people_and_roundtrip(tmp_path):
    run, environ = _store(tmp_path, "bibtex")
    source = tmp_path / "references.bib"
    source.write_text(
        r"""@string{JTEST = {Journal of Structured Results}}
@article{lovelace2024,
  title = {A {Nested} Study of Escaped \{Values\}},
  author = {Lovelace, Ada and {The Research and Development Group}},
  editor = {Hopper, Grace},
  journal = JTEST,
  year = 2024,
  volume = {12},
  number = {3},
  pages = {31--49},
  doi = {10.5555/nested.1}
}
""",
        encoding="utf-8",
    )

    imported = bibliography.import_file(source, run, environ=environ)
    assert imported == {
        "format": "bibtex", "records": 1, "works_created": 1,
        "works_updated": 0, "works": 1, "errors": 0,
    }
    item = catalog.inventory(run, environ=environ)["items"][0]
    assert item["journal"] == "Journal of Structured Results"
    assert item["authors"][0]["given"] == "Ada"
    assert item["authors"][0]["family"] == "Lovelace"
    assert item["authors"][1]["literal"] == "The Research and Development Group"
    assert item["editors"][0]["family"] == "Hopper"
    assert item["pages"] == "31--49"

    exported = tmp_path / "roundtrip.bib"
    summary = bibliography.export_file(exported, run, environ=environ)
    assert summary["records"] == 1
    roundtrip = bibliography._parse_bibtex(exported.read_text(encoding="utf-8"))
    assert roundtrip[0]["authors"][0]["family"] == "Lovelace"
    assert roundtrip[0]["editors"][0]["family"] == "Hopper"
    assert roundtrip[0]["journal"] == "Journal of Structured Results"


def test_ris_import_maps_book_chapter_fields_and_exports_ris(tmp_path):
    run, environ = _store(tmp_path, "ris")
    source = tmp_path / "chapter.ris"
    source.write_text(
        """TY  - CHAP
TI  - A Chapter About Typed Records
AU  - Hopper, Grace
ED  - Lovelace, Ada
T2  - Collected Systems
PY  - 2021
VL  - 2
IS  - 4
SP  - 20
EP  - 34
SN  - 9780306406157
PB  - Example Press
CY  - London
ER  -
""",
        encoding="utf-8",
    )
    summary = bibliography.import_file(source, run, environ=environ)
    assert summary["works_created"] == 1
    item = catalog.inventory(run, environ=environ)["items"][0]
    assert item["source_kind"] == "chapter"
    assert item["booktitle"] == "Collected Systems"
    assert item["year"] == 2021
    assert item["pages"] == "20-34"
    assert item["isbn"] == "9780306406157"
    assert item["publisher_place"] == "London"

    exported = tmp_path / "roundtrip.ris"
    assert bibliography.export_file(exported, run, environ=environ)["records"] == 1
    text = exported.read_text(encoding="utf-8")
    assert "TY  - CHAP" in text
    assert "ED  - Ada Lovelace" in text
    assert "EP  - 34" in text


def test_import_mutation_callbacks_bracket_only_prevalidated_catalogue_writes(tmp_path):
    run, environ = _store(tmp_path, "callback")
    source = tmp_path / "references.bib"
    source.write_text("@article{valid,title={Valid},doi={10.5555/callback.1}}", encoding="utf-8")
    calls = []

    def before():
        calls.append("before")

    def after():
        calls.append(("after", catalog.inventory(run, environ=environ)["total"]))

    result = bibliography.import_file(
        source, run, environ=environ, before_mutation=before, after_mutation=after,
    )
    assert result["works_created"] == 1
    assert calls == ["before", ("after", 1)]


def test_invalid_bibliography_record_does_not_start_mutation_callback(tmp_path):
    run, environ = _store(tmp_path, "invalid-before-gate")
    source = tmp_path / "invalid.bib"
    source.write_text("@article{bad,title={Bad},year={not-a-year}}", encoding="utf-8")
    calls = []
    with pytest.raises(bibliography.BibliographyError):
        bibliography.import_file(
            source, run, environ=environ,
            before_mutation=lambda: calls.append("before"),
        )
    assert calls == []
    assert catalog.inventory(run, environ=environ)["available"] is False


def test_bibliography_export_cannot_replace_managed_library_content(tmp_path):
    run, environ = _store(tmp_path, "export-boundary")
    target = Path(content_store.storage_root(run, environ)) / "user_library" / "export.bib"
    with pytest.raises(bibliography.BibliographyError, match="inside the content store"):
        bibliography.export_file(target, run, environ=environ)


@pytest.mark.parametrize(
    "suffix,body",
    [
        (".bib", "@article{good,title={Good}}\n@article{broken,title={not closed}"),
        (".bib", "@article{dup,title={One}} @book{dup,title={Two}}"),
        (".ris", "TY  - JOUR\nTI  - Missing terminator\n"),
    ],
)
def test_malformed_import_is_rejected_before_any_catalogue_write(tmp_path, suffix, body):
    run, environ = _store(tmp_path, "malformed")
    source = tmp_path / f"bad{suffix}"
    source.write_text(body, encoding="utf-8")
    with pytest.raises(bibliography.BibliographyError):
        bibliography.import_file(source, run, environ=environ)
    assert catalog.inventory(run, environ=environ)["available"] is False


def test_reimporting_same_bibtex_with_hyphenated_isbn_and_doi_url_is_idempotent(tmp_path):
    run, environ = _store(tmp_path, "reimport")
    source = tmp_path / "references.bib"
    source.write_text(
        """@book{knuth1997,
  title = {The Art of Computer Programming},
  author = {Knuth, Donald},
  year = 1997,
  isbn = {0-201-89683-4},
  doi = {https://doi.org/10.5555/Reimport.1}
}
""",
        encoding="utf-8",
    )

    first = bibliography.import_file(source, run, environ=environ)
    second = bibliography.import_file(source, run, environ=environ)

    assert first["works_created"] == 1
    assert second["works_created"] == 0
    assert second["works"] == 1
    conn = content_store._connect(run, environ)
    try:
        row = conn.execute("SELECT doi, isbn FROM works").fetchone()
    finally:
        conn.close()
    assert row["doi"] == "10.5555/reimport.1"
    assert row["isbn"] == "9780201896831"


@pytest.mark.parametrize("suffix", [".bib", ".ris"])
def test_export_file_with_work_ids_writes_only_the_selected_entries(tmp_path, suffix):
    run, environ = _store(tmp_path, "selection" + suffix.strip("."))
    source = tmp_path / "references.bib"
    source.write_text(
        "@article{a,title={Alpha Study},doi={10.5555/sel.1}}\n"
        "@article{b,title={Beta Study},doi={10.5555/sel.2}}\n"
        "@article{c,title={Gamma Study},doi={10.5555/sel.3}}\n",
        encoding="utf-8",
    )
    bibliography.import_file(source, run, environ=environ)
    items = catalog.inventory(run, environ=environ)["items"]
    chosen = [item["work_id"] for item in items if item["title"] in {"Alpha Study", "Gamma Study"}]
    assert len(chosen) == 2

    exported = tmp_path / ("selection" + suffix)
    summary = bibliography.export_file(exported, run, environ=environ, work_ids=chosen)
    content = exported.read_text(encoding="utf-8")
    assert summary["records"] == 2
    assert "Alpha Study" in content and "Gamma Study" in content
    assert "Beta Study" not in content
    everything = tmp_path / ("everything" + suffix)
    assert bibliography.export_file(everything, run, environ=environ)["records"] == 3


def test_export_file_rejects_an_empty_selection(tmp_path):
    run, environ = _store(tmp_path, "empty-selection")
    target = tmp_path / "none.bib"
    with pytest.raises(bibliography.BibliographyError, match="no works selected"):
        bibliography.export_file(target, run, environ=environ, work_ids=[])
    assert not target.exists()
