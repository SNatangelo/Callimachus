# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""B7-03: a BibTeX/RIS entry carrying another work's identifier is refused, not merged.

Ported from the library-authority probe (b7_04, sections A1, A1b and A2): an
entry with FLAURA's DOI but Mok's title, authors and year used to rewrite the
existing work; two entries sharing a DOI used to leave only the last one.
"""

from __future__ import annotations

import pytest

from core.app.library import bibliography, catalog
from core.fetch.storage import content_store

FLAURA = {
    "title": "Osimertinib in untreated EGFR-mutated advanced non-small-cell lung cancer",
    "doi": "10.5555/gb.flaura", "year": 2018, "first_author_surname": "Soria",
    "authors": "Soria JC, Ohe Y",
}
FLAURA_TEXT = FLAURA["title"] + "\nSoria JC, Ohe Y\n" + "FLAURA text supplied by the user. " * 50
MOK_WITH_FLAURA_DOI = (
    "@article{mok2017, title={Osimertinib or platinum-pemetrexed in EGFR T790M-positive lung cancer},"
    " author={Mok, Tony S. and Wu, Yi-Long}, year={2017}, journal={N Engl J Med},"
    " doi={10.5555/gb.flaura}}\n"
)


def _library(tmp_path):
    env = {content_store.ENV_STATE_DIR: str(tmp_path / "state")}
    run = str(tmp_path / "runs" / "anchor")
    content_store.preflight(run, env)
    return run, env


def _bib(tmp_path, text, name="refs.bib"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _snapshot(run, env):
    conn = content_store._connect(run, env)
    try:
        return {
            "works": [dict(row) for row in conn.execute("SELECT * FROM works ORDER BY work_id")],
            "aliases": sorted(tuple(row) for row in conn.execute("SELECT work_id, alias_key FROM work_aliases")),
            "authors": sorted(tuple(row) for row in conn.execute("SELECT * FROM work_authors")),
        }
    finally:
        conn.close()


def _with_flaura(tmp_path, *, reviewed):
    run, env = _library(tmp_path)
    if reviewed:
        catalog.record_work(
            run, FLAURA, metadata={"title": FLAURA["title"], "year": 2018,
                                   "authors": [{"name": "Soria JC", "family": "Soria"}],
                                   "journal": "N Engl J Med"},
            provenance={"kind": "user_library_review"}, environ=env)
    content_store.record_parsed_text(
        run, FLAURA, "fulltext", "user", FLAURA_TEXT,
        supplied_by="user", supplied_via="upload", file_format="pdf", environ=env)
    return run, env


@pytest.mark.parametrize("reviewed", [False, True], ids=["pipeline-work", "reviewed-work"])
def test_an_entry_with_another_works_doi_is_refused_and_changes_nothing(tmp_path, reviewed):
    run, env = _with_flaura(tmp_path, reviewed=reviewed)
    before = _snapshot(run, env)
    with pytest.raises(bibliography.BibliographyError) as refused:
        bibliography.import_file(_bib(tmp_path, MOK_WITH_FLAURA_DOI), run, environ=env)
    assert refused.value.reason_code == "bibliography_identity_conflict"
    assert refused.value.reason_params == {"record": 1, "field": "DOI", "value": "10.5555/gb.flaura"}
    assert _snapshot(run, env) == before


def test_two_entries_sharing_a_doi_with_different_works_are_refused(tmp_path):
    run, env = _library(tmp_path)
    text = (
        "@article{a, title={First title for the shared DOI}, author={Alfa, A.}, year={2020},"
        " journal={J One}, doi={10.5555/gb.dup}}\n"
        "@article{b, title={A completely different second title}, author={Beta, B.}, year={2021},"
        " journal={J Two}, doi={10.5555/gb.dup}}\n"
    )
    with pytest.raises(bibliography.BibliographyError) as refused:
        bibliography.import_file(_bib(tmp_path, text), run, environ=env)
    assert refused.value.reason_params == {"record": 2, "field": "DOI", "value": "10.5555/gb.dup"}
    assert _snapshot(run, env)["works"] == []


def test_a_later_entry_cannot_slip_past_through_a_conflict_with_an_earlier_one(tmp_path):
    run, env = _with_flaura(tmp_path, reviewed=False)
    text = (
        "@article{ok, title={A valid unrelated entry}, author={Gamma, G.}, year={2019},"
        " doi={10.5555/gb.ok}}\n" + MOK_WITH_FLAURA_DOI
    )
    before = _snapshot(run, env)
    with pytest.raises(bibliography.BibliographyError, match="record 2"):
        bibliography.import_file(_bib(tmp_path, text), run, environ=env)
    assert _snapshot(run, env) == before


@pytest.mark.parametrize("entry", [
    # The same work, with the catalogue's title.
    "@article{s, title={Osimertinib in untreated EGFR-mutated advanced non-small-cell lung cancer},"
    " author={Soria, Jean-Charles and Ohe, Yuichiro}, year={2018}, journal={N Engl J Med},"
    " doi={10.5555/gb.flaura}}\n",
    # The same work, with a subtitle the catalogue does not carry.
    "@article{s, title={Osimertinib in untreated EGFR-mutated advanced non-small-cell lung cancer:"
    " a randomized phase 3 trial}, author={Soria, Jean-Charles}, year={2018},"
    " doi={10.5555/gb.flaura}}\n",
], ids=["same-title", "with-subtitle"])
def test_the_same_work_under_its_own_doi_is_still_imported(tmp_path, entry):
    run, env = _with_flaura(tmp_path, reviewed=False)
    summary = bibliography.import_file(_bib(tmp_path, entry), run, environ=env)
    assert (summary["works_created"], summary["works_updated"]) == (0, 1)


def test_a_repeated_import_of_the_same_file_and_its_ris_twin_still_merge(tmp_path):
    run, env = _library(tmp_path)
    bib_text = ("@article{x, title={Repeated import should not duplicate}, author={Zeta, Zed},"
                " year={2022}, journal={A journal}, doi={10.5555/gb.rep}}\n")
    ris_text = ("TY  - JOUR\nTI  - Repeated import should not duplicate\nAU  - Zeta, Zed\n"
                "PY  - 2022\nJO  - Another journal name\nDO  - 10.5555/gb.rep\nER  - \n")
    assert bibliography.import_file(_bib(tmp_path, bib_text), run, environ=env)["works_created"] == 1
    assert bibliography.import_file(_bib(tmp_path, bib_text), run, environ=env)["works_updated"] == 1
    assert bibliography.import_file(_bib(tmp_path, ris_text, "refs.ris"), run, environ=env)["works_updated"] == 1
    assert len(_snapshot(run, env)["works"]) == 1


def _conf(tag, doi, title):
    return (f"TY  - CONF\nTI  - {title}\nAU  - {tag}, Ann\nPY  - 2019\nT2  - Proceedings of the GB Conference\n"
            f"SN  - 9781450367080\nDO  - {doi}\nER  - \n")


def test_papers_of_one_proceedings_volume_share_its_isbn_and_stay_separate_works(tmp_path):
    # The proceedings ISBN is not the identity of either paper.
    run, env = _library(tmp_path)
    first = _conf("Alpha", "10.5555/gb.conf.1", "A first paper in the proceedings")
    second = _conf("Beta", "10.5555/gb.conf.2", "Another paper of the same volume")
    assert bibliography.import_file(_bib(tmp_path, first + second, "both.ris"), run, environ=env)["works_created"] == 2
    third = _conf("Gamma", "10.5555/gb.conf.3", "A third paper imported later")
    assert bibliography.import_file(_bib(tmp_path, third, "later.ris"), run, environ=env)["works_created"] == 1
    assert len(_snapshot(run, env)["works"]) == 3


@pytest.mark.parametrize("entry", [
    # Online-first year 2018 in the Library, issue year 2020 in the file.
    "@article{s, title={Osimertinib in untreated EGFR-mutated advanced non-small-cell lung cancer},"
    " author={Soria, Jean-Charles}, year={2020}, doi={10.5555/gb.flaura}}\n",
], ids=["year-two-apart"])
def test_the_same_identifier_and_title_is_the_same_work_whatever_the_year_or_author(tmp_path, entry):
    # With both titles known, only a title disagreement means another work.
    run, env = _with_flaura(tmp_path, reviewed=False)
    assert bibliography.import_file(_bib(tmp_path, entry), run, environ=env)["works_updated"] == 1


def test_without_a_stored_title_year_and_author_still_tell_works_apart(tmp_path):
    run, env = _library(tmp_path)
    conn = content_store._connect(run, env)
    try:
        with conn:
            content_store._upsert_work(conn, {"doi": "10.5555/gb.untitled", "year": 2001,
                                              "first_author_surname": "Older"})
    finally:
        conn.close()
    entry = ("@article{u, title={A recent study under that DOI}, author={Newer, N.}, year={2021},"
             " doi={10.5555/gb.untitled}}\n")
    with pytest.raises(bibliography.BibliographyError, match="record 1"):
        bibliography.import_file(_bib(tmp_path, entry), run, environ=env)


def test_the_refusal_names_the_identifier_that_differs(tmp_path):
    # The DOI matches, the PMID is another work's.
    run, env = _library(tmp_path)
    same = ("@article{p, title={Pemetrexed maintenance in advanced lung cancer}, author={Paz, L.},"
            " year={2012}, doi={10.5555/gb.pmid}, pmid={11111111}}\n")
    bibliography.import_file(_bib(tmp_path, same), run, environ=env)
    before = _snapshot(run, env)
    with pytest.raises(bibliography.BibliographyError) as refused:
        bibliography.import_file(_bib(tmp_path, same.replace("11111111", "22222222"), "b.bib"), run, environ=env)
    assert refused.value.reason_params == {"record": 1, "field": "PMID", "value": "22222222"}
    assert _snapshot(run, env) == before


def test_a_particle_surname_stored_from_provider_metadata_is_the_same_author(tmp_path):
    # The provider keeps "van Dijk" as the family name; the BibTeX parser splits off "van".
    run, env = _library(tmp_path)
    title = "Discourse and the denial of racism"
    catalog.record_work(
        run, {"title": title, "doi": "10.5555/gb.vandijk", "year": 1992},
        metadata={"title": title, "year": 1992, "authors": [{"name": "Teun A. van Dijk", "family": "van Dijk"}]},
        provenance={"kind": "user_library_review"}, environ=env)
    entry = (f"@article{{d, title={{{title}}}, author={{van Dijk, Teun A.}}, year={{1992}},"
             " doi={10.5555/gb.vandijk}}\n")
    assert bibliography.import_file(_bib(tmp_path, entry), run, environ=env)["works_updated"] == 1


def _two_works(tmp_path):
    run, env = _library(tmp_path)
    bibliography.import_file(_bib(tmp_path, (
        "@article{a, title={Alpha study of pulmonary nodules}, author={Rossi, Anna}, year={2020},"
        " doi={10.5555/gb.alpha}, pmid={11111111}}\n"
        "@article{b, title={Beta trial of inhaled steroids}, author={Bianchi, Marco}, year={2021},"
        " doi={10.5555/gb.beta}}\n"), name="seed.bib"), run, environ=env)
    return run, env


@pytest.mark.parametrize("entry", [
    "@article{b, title={Beta trial of inhaled steroids}, author={Bianchi, Marco}, year={2021},"
    " doi={10.5555/gb.beta}, pmid={11111111}}\n",
    "@article{c, title={Gamma cohort of asthma exacerbations}, author={Verdi, Luca}, year={2022},"
    " doi={10.5555/gb.gamma}, pmid={11111111}}\n",
], ids=["onto-another-work", "new-work"])
def test_a_pmid_of_another_work_is_refused_even_when_the_doi_decides_the_target(tmp_path, entry):
    # The PMID is written onto the target, so it must not belong elsewhere.
    run, env = _two_works(tmp_path)
    before = _snapshot(run, env)
    with pytest.raises(bibliography.BibliographyError) as refused:
        bibliography.import_file(_bib(tmp_path, entry), run, environ=env)
    assert refused.value.reason_params == {"record": 1, "field": "PMID", "value": "11111111"}
    assert _snapshot(run, env) == before


def test_two_entries_of_one_file_sharing_a_pmid_are_refused(tmp_path):
    run, env = _library(tmp_path)
    with pytest.raises(bibliography.BibliographyError) as refused:
        bibliography.import_file(_bib(tmp_path, (
            "@article{a, title={Alpha study of pulmonary nodules}, year={2020}, doi={10.5555/gb.alpha}, pmid={11111111}}\n"
            "@article{c, title={Gamma cohort of asthma exacerbations}, year={2022}, doi={10.5555/gb.gamma}, pmid={11111111}}\n")),
            run, environ=env)
    assert refused.value.reason_params == {"record": 2, "field": "PMID", "value": "11111111"}
    assert _snapshot(run, env)["works"] == []


def test_a_journal_version_carrying_its_preprints_arxiv_id_is_still_imported(tmp_path):
    run, env = _library(tmp_path)
    bibliography.import_file(_bib(tmp_path, (
        "@misc{pre, title={Sparse attention for long documents}, year={2023},"
        " doi={10.48550/arXiv.2301.00001}, eprint={2301.00001}, archivePrefix={arXiv}}\n"), name="pre.bib"),
        run, environ=env)
    result = bibliography.import_file(_bib(tmp_path, (
        "@article{pub, title={Sparse attention for long documents}, year={2024},"
        " doi={10.5555/gb.sparse}, eprint={2301.00001}, archivePrefix={arXiv}}\n")), run, environ=env)
    assert result["works_created"] == 1


def test_the_desktop_guard_refuses_a_target_of_another_edition(tmp_path):
    # The desktop write compares no edition, so the guard must not let it steer the target.
    run, env = _library(tmp_path)
    book = {"title": "Principles of pulmonary medicine", "isbn": "9780306406157", "source_kind": "book"}
    conn = content_store._connect(run, env)
    try:
        conn.execute("BEGIN IMMEDIATE")
        work_id, _key = content_store._upsert_work(conn, book)
        conn.execute("UPDATE works SET edition='2' WHERE work_id=?", (work_id,))
        conn.commit()
        incoming = dict(book, doi="10.5555/gb.pulm3", edition="3")
        assert catalog.conflicting_identifier(conn, incoming, write_ignores_edition=True) is not None
        with pytest.raises(LookupError):
            catalog.identity_guard(incoming, LookupError)(conn)
    finally:
        conn.close()


URL_WORK = ("@misc{w, title={Guidelines for home oxygen therapy}, author={Neri, Paola}, year={2019},"
            " url={https://www.example.org/oxygen-guidelines/}}\n")


@pytest.mark.parametrize("title, refused", [
    ("Guidelines for home oxygen therapy", False),
    ("Outcomes of lung transplantation", True),
], ids=["same-work", "another-work"])
def test_an_entry_reaching_a_work_through_its_url_must_be_that_work(tmp_path, title, refused):
    # A shared URL let another entry rename a DOI-less work.
    run, env = _library(tmp_path)
    bibliography.import_file(_bib(tmp_path, URL_WORK, name="seed.bib"), run, environ=env)
    before = _snapshot(run, env)
    entry = (f"@article{{x, title={{{title}}}, author={{Neri, Paola}}, year={{2019}},"
             " doi={10.5555/gb.oxygen}, url={https://www.example.org/oxygen-guidelines/}}\n")
    if not refused:
        assert bibliography.import_file(_bib(tmp_path, entry), run, environ=env)["works_updated"] == 1
        return
    with pytest.raises(bibliography.BibliographyError) as refusal:
        bibliography.import_file(_bib(tmp_path, entry), run, environ=env)
    assert refusal.value.reason_params == {
        "record": 1, "field": "URL", "value": "https://www.example.org/oxygen-guidelines/"}
    assert _snapshot(run, env) == before
