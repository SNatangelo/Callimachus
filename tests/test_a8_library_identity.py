# Library write/reuse identity regressions (A8 D1, D2, D4)
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import copy
import logging
import os

import pytest

from core.app.library import catalog
from core.app.phases import resolve as resolve_phase
from core.fetch.storage import content_store, fetch_library, fetch_store
from core.fetch.storage.content_store_library import LibraryIdentityConflict
from core.infra.db.repository import RunRepository

DOI = "10.5555/a8.work"
WRONG_PMID = "11111111"
RIGHT_PMID = "22222222"
TITLE = "A deterministic Library identity study"


def _ref(**extra):
    return {
        "id": "r1", "ref_number": 1, "title": TITLE, "year": 2024,
        "raw_entry": f"Example J. {TITLE}. 2024.", "source_type": "article",
        **extra,
    }


def _resolution(identifiers=None, scheme="doi", value=DOI):
    return {
        "status": "resolved",
        "identity_state": "resolved_strong_declared",
        "identity": {"scheme": scheme, "value": value, "is_strong": True, "class_": "global"},
        "resolved_identifier": {"type": scheme, "value": value, "validated_via": "crossref"},
        "resolution_basis": "doi",
        "via": "crossref",
        "matched_title": TITLE,
        "matched_authors": [{"name": "Example", "family": "Example"}],
        "matched_year": 2024,
        "identifiers": dict(identifiers or {"doi": DOI}),
        "evidence_payload": {
            "fulltext_links": [], "auxiliary_fulltext_links": [],
            "oa_status": "unknown", "fulltext_exists": "unknown",
            "matched_title": TITLE, "via": "crossref",
        },
    }


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setenv(content_store.ENV_STATE_DIR, str(tmp_path / "state"))
    run_dir = str(tmp_path / "run")
    repo = RunRepository.create(
        run_dir, run_id="a8-library-identity", input_path="C:\\paper.pdf",
        input_sha256="fixture-sha256", accuracy="standard", style="vancouver",
        model_id=None, http_profile="default", challenge_mode="off",
        fixture_fingerprint="a8-library-identity",
    )
    repo.replace_parse_payload(claims=[], references=[_ref()], citations=[])
    repo.close()
    return run_dir


def _tables(run_dir):
    return content_store.debug_snapshot(run_dir)["tables"]


def _preexisting_conflicting_work(run_dir):
    """A Library work with the same DOI but a different verified PMID."""
    catalog.record_work(run_dir, _ref(doi=DOI, pmid=RIGHT_PMID), metadata={})
    works = _tables(run_dir)["works"]
    assert [(w["doi"], w["pmid"]) for w in works] == [(DOI.casefold(), RIGHT_PMID)]


def _store_fulltext(run_dir, ref, resolution):
    return fetch_store._store_prepared_fulltext(
        run_dir, ref, "webfetch", "accepted verifier text", preparation={},
        extraction_flags=None, extraction_method="html", resolve_result=resolution,
        source_ref="https://publisher.example/a8",
        storage_provenance={"mapping": "auto", "supplied_by": "script",
                            "supplied_via": "fetch:webfetch", "file_format": "html"},
    )


# D2 -----------------------------------------------------------------------

def test_library_ref_drops_unverified_declared_identifiers_without_mutating_caller():
    ref = _ref(doi=DOI, pmid=WRONG_PMID)
    original = copy.deepcopy(ref)

    library_ref = fetch_library._library_ref_for_resolution(ref, _resolution())

    assert library_ref["doi"] == DOI
    assert "pmid" not in library_ref
    assert ref == original


def test_library_ref_keeps_declared_identifier_confirmed_by_provider_observation():
    ref = _ref(doi=DOI, pmid=RIGHT_PMID)
    resolution = _resolution({"doi": DOI, "pmid": RIGHT_PMID})

    assert fetch_library._library_ref_for_resolution(ref, resolution)["pmid"] == RIGHT_PMID


def test_library_ref_replaces_conflicting_declared_identity_scheme_value():
    ref = _ref(doi="10.5555/typo.work")

    assert fetch_library._library_ref_for_resolution(ref, _resolution())["doi"] == DOI


def test_unresolved_ref_loses_declared_strong_identifiers_but_keeps_the_rest():
    ref = _ref(doi=DOI, pmid=WRONG_PMID)

    library_ref = fetch_library._library_ref_for_resolution(ref, {"status": "unverified"})

    assert library_ref == {k: v for k, v in ref.items() if k not in {"doi", "pmid"}}


def test_resolve_record_does_not_store_unverified_declared_pmid(run):
    ref = _ref(doi=DOI, pmid=WRONG_PMID)

    resolve_phase._record_library_resolution(
        run, ref, _resolution(), method="resolver_finalized")

    works = _tables(run)["works"]
    assert [(w["doi"], w["pmid"]) for w in works] == [(DOI.casefold(), None)]
    assert not any(WRONG_PMID in str(alias) for alias in _tables(run)["work_aliases"])
    assert ref["pmid"] == WRONG_PMID


def test_fetch_record_does_not_store_unverified_declared_pmid(run):
    ref = _ref(doi=DOI, pmid=WRONG_PMID)

    _store_fulltext(run, ref, _resolution())

    works = _tables(run)["works"]
    assert [(w["doi"], w["pmid"]) for w in works] == [(DOI.casefold(), None)]
    assert not any(WRONG_PMID in str(alias) for alias in _tables(run)["work_aliases"])


# D1 -----------------------------------------------------------------------

def test_conflict_is_a_typed_value_error(run):
    _preexisting_conflicting_work(run)

    with pytest.raises(LibraryIdentityConflict, match="strong identity conflicts"):
        catalog.record_work(run, _ref(doi=DOI, pmid=WRONG_PMID), metadata={})


def test_resolve_record_survives_identity_conflict_and_logs(run, caplog):
    _preexisting_conflicting_work(run)
    resolution = _resolution({"doi": DOI, "pmid": WRONG_PMID})

    with caplog.at_level(logging.WARNING):
        resolve_phase._record_library_resolution(
            run, _ref(doi=DOI), resolution, method="resolver_finalized")

    assert any(
        "r1" in record.getMessage() and "identity conflict" in record.getMessage()
        for record in caplog.records
    )
    works = _tables(run)["works"]
    assert [(w["doi"], w["pmid"]) for w in works] == [(DOI.casefold(), RIGHT_PMID)]


def test_resolve_record_still_raises_other_value_errors(run, monkeypatch):
    def broken(*_args, **_kwargs):
        raise ValueError("unrelated failure")

    monkeypatch.setattr(catalog, "record_work", broken)

    with pytest.raises(ValueError, match="unrelated failure"):
        resolve_phase._record_library_resolution(
            run, _ref(doi=DOI), _resolution(), method="resolver_finalized")


def test_fetch_keeps_run_text_when_library_write_is_refused(run, caplog):
    _preexisting_conflicting_work(run)
    resolution = _resolution({"doi": DOI, "pmid": WRONG_PMID})

    with caplog.at_level(logging.WARNING):
        entry = _store_fulltext(run, _ref(doi=DOI), resolution)

    assert any(
        "r1" in record.getMessage() and "Library write refused" in record.getMessage()
        for record in caplog.records
    )
    stored = os.path.join(run, "sources", entry["stored_as"])
    with open(stored, encoding="utf-8") as handle:
        assert handle.read() == "accepted verifier text"
    tables = _tables(run)
    assert tables["parsed_texts"] == []
    assert [(w["doi"], w["pmid"]) for w in tables["works"]] == [(DOI.casefold(), RIGHT_PMID)]


# D4 -----------------------------------------------------------------------

def _cached_candidate(state="resolved_strong_discovered"):
    candidate = _resolution()
    candidate["identity_state"] = state
    return candidate


@pytest.mark.parametrize("state", ["resolved_strong_declared", "resolved_strong_discovered"])
def test_library_resolution_is_not_reused_without_a_declared_identifier(state):
    ref = _ref()  # real title, no identifier

    assert not resolve_phase._library_resolution_compatible(ref, _cached_candidate(state))


def test_library_resolution_is_reused_for_matching_declared_doi():
    ref = _ref(doi=DOI.upper())

    assert resolve_phase._library_resolution_compatible(ref, _cached_candidate())
    assert resolve_phase._library_resolution_compatible(
        ref, _cached_candidate("resolved_strong_declared"))


def test_library_resolution_is_not_reused_for_a_different_declared_doi():
    assert not resolve_phase._library_resolution_compatible(
        _ref(doi="10.5555/other.work"), _cached_candidate())


# D2 follow-ups (weak resolutions, publisher PDF, arXiv versions) ----------

def _weak_resolution(identifiers=None):
    resolution = _resolution(identifiers)
    resolution["identity_state"] = "resolved_weak"
    resolution["identity"] = {
        "scheme": "url", "value": "https://publisher.example/a8",
        "is_strong": False, "class_": "authority_local",
    }
    resolution["resolved_identifier"] = None
    return resolution


def test_library_ref_filters_declared_identifiers_for_a_weak_resolution():
    ref = _ref(doi=DOI, pmid=WRONG_PMID, url="https://publisher.example/a8")

    library_ref = fetch_library._library_ref_for_resolution(ref, _weak_resolution())

    assert library_ref["doi"] == DOI
    assert "pmid" not in library_ref
    # A declared URL is not a strong identity: it is never filtered nor
    # replaced for a weak resolution, otherwise the ref could lose its identity.
    assert library_ref["url"] == "https://publisher.example/a8"


def test_library_ref_adds_no_identity_value_for_a_weak_resolution():
    library_ref = fetch_library._library_ref_for_resolution(_ref(), _weak_resolution())

    assert "url" not in library_ref


def test_publisher_pdf_relation_record_does_not_store_unverified_declared_pmid(run):
    ref = _ref(doi=DOI, pmid=WRONG_PMID)
    resolution = _resolution()
    resolution["resolved_identifier"] = {
        "type": "doi", "value": "10.48550/arxiv.2401.00001",
        "validated_via": "datacite:publisher_linked_pdf_relation",
    }

    resolve_phase._record_library_resolution(
        run, ref, resolution, method="resolver_finalized")

    works = _tables(run)["works"]
    assert [(w["doi"], w["pmid"]) for w in works] == [(DOI.casefold(), None)]
    assert _tables(run).get("work_resolution_cache", []) == []


def test_library_ref_keeps_declared_arxiv_version_for_a_versionless_identity():
    ref = _ref(arxiv_id="2101.00001v2")
    resolution = _resolution({"arxiv_id": "2101.00001"}, scheme="arxiv_id", value="2101.00001")

    assert fetch_library._library_ref_for_resolution(ref, resolution)["arxiv_id"] == "2101.00001v2"


def test_library_ref_keeps_declared_arxiv_version_for_a_versioned_identity():
    ref = _ref(arxiv_id="2101.00001v2")
    resolution = _resolution({}, scheme="arxiv_id", value="2101.00001v3")

    assert fetch_library._library_ref_for_resolution(ref, resolution)["arxiv_id"] == "2101.00001v2"


def test_library_ref_drops_a_declared_arxiv_id_of_another_paper():
    ref = _ref(arxiv_id="2101.99999v1")
    resolution = _resolution({}, scheme="arxiv_id", value="2101.00001")

    assert fetch_library._library_ref_for_resolution(ref, resolution)["arxiv_id"] == "2101.00001"


# D1 follow-ups (other store_text callers, canonical identity owner) --------

def test_store_text_keeps_run_entry_when_library_conflicts(run, caplog):
    from core.resolve import sources

    _preexisting_conflicting_work(run)

    with caplog.at_level(logging.WARNING):
        stored_ref = _ref(doi=DOI, pmid=WRONG_PMID)
        entry = sources.store_text(
            run, stored_ref, "abstract", "crossref",
            "an abstract of the cited work", source_ref="resolve:crossref",
            library_ref=stored_ref,
        )

    assert any(
        "r1" in record.getMessage() and "Library write refused" in record.getMessage()
        for record in caplog.records
    )
    with open(os.path.join(run, "sources", entry["stored_as"]), encoding="utf-8") as handle:
        assert handle.read() == "an abstract of the cited work"
    tables = _tables(run)
    assert tables["parsed_texts"] == []
    assert [(w["doi"], w["pmid"]) for w in tables["works"]] == [(DOI.casefold(), RIGHT_PMID)]


def test_store_text_still_raises_other_value_errors(run, monkeypatch):
    from core.resolve import sources

    def broken(*_args, **_kwargs):
        raise ValueError("unrelated failure")

    monkeypatch.setattr(content_store, "record_parsed_text", broken)

    with pytest.raises(ValueError, match="unrelated failure"):
        stored_ref = _ref(doi=DOI)
        sources.store_text(
            run, stored_ref, "abstract", "crossref", "an abstract",
            source_ref="resolve:crossref",
            library_ref=stored_ref,
        )


def test_resolve_abstract_store_does_not_store_unverified_declared_pmid(run):
    from core.app.runtime import sources as runtime_sources

    ref = _ref(doi=DOI, pmid=WRONG_PMID)
    resolution = _resolution()
    resolution["abstract"] = "an abstract of the cited work"

    stored = runtime_sources._store_resolve_abstract_if_needed(run, ref, resolution)

    assert stored[0] is True
    works = _tables(run)["works"]
    assert [(w["doi"], w["pmid"]) for w in works] == [(DOI.casefold(), None)]


def test_canonical_identity_owned_by_another_work_is_a_typed_conflict(run):
    catalog.record_work(run, _ref(doi=DOI), metadata={})
    catalog.record_work(run, _ref(
        pmid=RIGHT_PMID, title="Another study entirely", year=2019,
        raw_entry="Other K. Another study entirely. 2019."), metadata={})
    conn = content_store._connect(run)
    try:
        # Simulate a canonical key whose alias row is missing.
        conn.execute("DELETE FROM work_aliases WHERE alias_key = ?", (f"doi:{DOI.casefold()}",))
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(LibraryIdentityConflict, match="already assigned to another work"):
        catalog.record_work(run, _ref(doi=DOI, pmid=RIGHT_PMID), metadata={})


# D4 follow-up -------------------------------------------------------------

def test_library_resolution_is_not_reused_for_a_url_match_alone():
    url = "https://publisher.example/a8"
    candidate = _cached_candidate()
    candidate["identifiers"] = {"doi": DOI, "url": url}

    assert not resolve_phase._library_resolution_compatible(_ref(url=url), candidate)
    assert resolve_phase._library_resolution_compatible(_ref(url=url, doi=DOI), candidate)
    assert not resolve_phase._library_resolution_compatible(
        _ref(url="https://other.example/x"), candidate)


# a refused original -------------------------------------------------------

def _conflicting_original(run_dir):
    """The file's reference and a PMID holder that the metadata's DOI sets apart."""
    catalog.record_work(run_dir, _ref(pmid=RIGHT_PMID, pmcid="PMC1"), metadata={})
    return _ref(pmid=RIGHT_PMID, pmcid="PMC2")


def test_refused_original_leaves_no_empty_work_behind(run, tmp_path):
    ref = _conflicting_original(run)
    original = tmp_path / "paper.txt"
    original.write_text("The original.", encoding="utf-8")
    with pytest.raises(LibraryIdentityConflict):
        fetch_library._record_fulltext_in_library(
            run, ref, None, source_metadata={"doi": DOI, "title": TITLE}, origin="webfetch",
            source_ref="https://publisher.example/a8", original_source_path=str(original),
            original_source_bytes=None, file_format="txt",
            storage_provenance={"supplied_by": "script", "supplied_via": "fetch:webfetch"})
    assert [work["pmcid"] for work in _tables(run)["works"]] == ["PMC1"]


@pytest.mark.parametrize("command", ["map", "ingest"])
def test_supplied_file_is_kept_in_the_run_when_the_library_refuses_it(
        run, tmp_path, monkeypatch, capsys, command):
    import argparse
    from core.resolve import provide, sources

    _preexisting_conflicting_work(run)
    monkeypatch.setattr(
        provide, "_library_ref_for_resolution", lambda *_a: _ref(doi=DOI, pmid=WRONG_PMID))
    folder = tmp_path / "files"
    folder.mkdir()
    original = folder / "paper.txt"
    original.write_text(f"{TITLE}\nExample J.\n2024\n" + "Body of the work. " * 40, encoding="utf-8")
    if command == "map":
        provide.cmd_map(argparse.Namespace(
            run=run, refs=None, ref="r1", file=str(original), tier="fulltext",
            origin="user", force=True))
    else:
        provide.cmd_ingest(argparse.Namespace(
            run=run, dir=str(folder), tier="fulltext", auto_threshold=0.0))

    row, = sources.load_manifest(run)["entries"]
    assert row["library_skip_reason"] == "identity_conflict"
    assert "used in this run only" in capsys.readouterr().err
    assert original.exists()
    assert len(_tables(run)["works"]) == 1
