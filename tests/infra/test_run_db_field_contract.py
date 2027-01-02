# tests/infra/test_run_db_field_contract.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""B6-01, B6-03..06: the run database keeps what Resolve and Parse produced.

A key the store did not know used to be dropped in silence, so its warning
never reached the report: a partial title match, a book no catalog found, a
recovered one-edit DOI that Fetch must use. The store now keeps every field
its readers need and refuses any key it would not keep.
"""
from __future__ import annotations

import pytest

from core.fetch.refdata import _effective_fetch_ref
from core.infra.db.repository import RunRepository
from core.parse.extractors.pdf_layout import PREHEADING_BLOCK_RELOCATED
from core.report.markdown.existence_labels import existence_label

_REF = {
    "id": "r1", "ref_number": 1,
    "raw_entry": "Rossi A. A study of things. J Things. 2019;3:1-9. doi:10.1000/abd",
    "title": "A study of things", "doi": "10.1000/abd", "year": 2019,
    "source_type": "journal_article", "source_kind": "article_like",
    "source_type_confidence": "high",
    "source_type_evidence": ["journal_volume_issue_pages", "doi_present"],
}


def _repo(tmp_path) -> RunRepository:
    repo = RunRepository.create(
        str(tmp_path), run_id="contract", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )
    repo.replace_parse_payload(claims=[], references=[dict(_REF)], citations=[])
    return repo


def _resolved(**extra) -> dict:
    return {
        "ref_id": "r1", "ref_number": 1, "status": "resolved", "via": "crossref",
        "matched_title": "A study of many things", "retracted": False,
        "fulltext_exists": "unknown", "oa_status": "unknown",
        "resolution_basis": "identifier", "existence_confidence": "high",
        "reason": "doi", "reference_status_tag": "verified", "fabrication_risk": "low",
        "fulltext_links": [], "attempts": [{"status": "resolved", "via": "crossref"}],
        "checked_at": "2026-01-01T00:00:00+00:00", **extra,
    }


def _exported(tmp_path, payload) -> dict:
    repo = _repo(tmp_path)
    try:
        repo.upsert_resolve_result("r1", payload)
    finally:
        repo.close()
    repo = RunRepository.open(str(tmp_path))
    try:
        return repo.resolve_payload_map()["r1"]
    finally:
        repo.close()


def test_title_warning_reaches_the_report_after_storage(tmp_path):
    out = _exported(tmp_path, _resolved(title_overlap=0.62, title_flag="warn"))
    assert out["title_flag"] == "warn"
    assert out["title_overlap"] == pytest.approx(0.62)
    assert "title does not fully match" in existence_label(out, None)


def test_book_not_found_reaches_the_report_after_storage(tmp_path):
    out = _exported(tmp_path, _resolved(
        existence_corroboration="searched_not_found",
        book_availability="unknown", availability_note="no catalog record",
    ))
    assert out["existence_corroboration"] == "searched_not_found"
    assert out["availability_note"] == "no catalog record"
    assert "book NOT found" in existence_label(out, None)


def test_recovered_doi_reaches_fetch_after_storage(tmp_path):
    out = _exported(tmp_path, _resolved(
        identifier_error_recovered=True,
        resolved_identifier={"type": "doi", "value": "10.1000/abc",
                             "validated_via": "crossref"},
    ))
    assert out["identifier_error_recovered"] is True
    assert _effective_fetch_ref(dict(_REF), out)["doi"] == "10.1000/abc"


def test_selected_metadata_and_identifiers_survive_storage(tmp_path):
    out = _exported(tmp_path, _resolved(
        matched_year=2019, matched_venue="J Things", matched_volume="3",
        matched_publisher=None, matched_authors=["Rossi A"],
        identifiers={"doi": "10.1000/abd", "pmid": "123"},
        oa_declared_status="green", oa_license_urls=["https://example.org/l"],
        identifier_check={"status": "ok", "reason": "doi resolves"},
    ))
    assert out["matched_year"] == 2019
    assert out["matched_venue"] == "J Things"
    assert "matched_publisher" not in out
    assert out["matched_authors"] == ["Rossi A"]
    assert out["identifiers"] == {"doi": "10.1000/abd", "pmid": "123"}
    assert out["oa_declared_status"] == "green"
    assert out["identifier_check"] == {"status": "ok", "reason": "doi resolves"}


def test_provider_shaped_identifiers_and_metadata_survive_storage(tmp_path):
    # Providers give a PMID as a number and an ISSN as a list; the store keeps
    # them as given instead of refusing the reference.
    out = _exported(tmp_path, _resolved(
        identifiers={"doi": "10.1000/abd", "pmid": 123},
        matched_issn=["1234-5678", "8765-4321"], matched_volume=12,
    ))
    assert out["identifiers"] == {"doi": "10.1000/abd", "pmid": 123}
    assert out["matched_issn"] == ["1234-5678", "8765-4321"]
    assert out["matched_volume"] == 12


def test_author_objects_of_a_library_reuse_survive_storage(tmp_path):
    authors = [{"name": "Anna Rossi", "family": "Rossi", "given": "Anna"}]
    out = _exported(tmp_path, _resolved(library_reuse=True, matched_authors=authors))
    assert out["matched_authors"] == authors


@pytest.mark.parametrize("payload, message", [
    ({"bogus_field": 1}, "does not store"),
    ({"matched_authors": "Rossi A"}, "matched_authors"),
    ({"matched_authors": [["Rossi"]]}, "matched_authors"),
    ({"identifiers": ["10.1000/x"]}, "identifiers"),
    ({"identifiers": {"pmid": True}}, "identifiers"),
    ({"matched_volume": {"n": 3}}, "matched_volume"),
    ({"identifiers": {"pmid": "  "}}, "identifiers"),
    ({"matched_venue": ["J Things", "J Other"]}, "matched_venue"),
    ({"work_id": "w1"}, "does not store"),
    ({"title_flag": "maybe"}, "title_flag"),
    ({"title_overlap": 1.5}, "title_overlap"),
    ({"existence_corroboration": "probably"}, "existence_corroboration"),
    ({"identifier_error_recovered": "yes"}, "identifier_error_recovered"),
    ({"evidence_payload": {"extra": 1}}, "evidence_payload"),
])
def test_store_refuses_a_key_it_would_not_keep(tmp_path, payload, message):
    repo = _repo(tmp_path)
    try:
        with pytest.raises(ValueError, match=message):
            repo.upsert_resolve_result("r1", _resolved(**payload))
        assert repo.get_resolve_result("r1") is None
    finally:
        repo.close()


def test_library_row_keys_are_accepted_only_for_a_library_reuse(tmp_path):
    out = _exported(tmp_path, _resolved(
        library_reuse=True, work_id="w1", match_basis="doi", metadata={},
        retraction_status=None, retraction_checked_via=None,
    ))
    assert out["library_reuse"] is True
    assert "work_id" not in out


def test_source_type_evidence_survives_storage(tmp_path):
    repo = _repo(tmp_path)
    try:
        (ref,) = repo.parse_payload()["references"]
    finally:
        repo.close()
    assert ref["source_type_evidence"] == ["journal_volume_issue_pages", "doi_present"]


def _parse_with_extraction(tmp_path, extraction, extract):
    repo = RunRepository.create(
        str(tmp_path), run_id="ms", input_path="in.pdf", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )
    try:
        repo.replace_parse_payload(
            claims=[], references=[dict(_REF)], citations=[],
            manuscript_extraction=extraction, parse_extract=extract,
        )
        return repo.parse_payload()
    finally:
        repo.close()


def test_manuscript_extraction_facts_survive_storage(tmp_path):
    parse = _parse_with_extraction(
        tmp_path,
        {"format": "pdf", "citation_mode": "author-year", "parser_version": "cv-parser/0.4",
         "ocr": True, "ocr_method": "ocr:tesseract"},
        {"pdf_method": "ocr:tesseract", "ocr": True,
         "pdf_structure_flags": ["low_alpha_ratio", "whitespace_bloat"]},
    )
    ms = parse["manuscript"]
    assert ms["parser_version"] == "cv-parser/0.4"
    assert ms["citation_mode"] == "author-year"
    assert ms["format"] == "pdf"
    assert ms["ocr"] is True and ms["ocr_method"] == "ocr:tesseract"
    # The report's "Manuscript extraction: suspect" line reads exactly this.
    assert parse["_debug"]["extract"]["pdf_structure_flags"] == [
        "low_alpha_ratio", "whitespace_bloat",
    ]


def test_the_layout_pass_flag_of_a_manuscript_survives_storage(tmp_path):
    # Parse's own layout pass flags a relocated pre-heading bibliography block;
    # the store must keep it, not refuse the manuscript.
    parse = _parse_with_extraction(
        tmp_path,
        {"format": "pdf", "citation_mode": "numeric", "parser_version": "p",
         "ocr": False, "ocr_method": None},
        {"pdf_method": "pymupdf", "pdf_structure_flags": ["repeated_line", PREHEADING_BLOCK_RELOCATED]},
    )
    assert parse["_debug"]["extract"]["pdf_structure_flags"] == [
        "repeated_line", PREHEADING_BLOCK_RELOCATED,
    ]


@pytest.mark.parametrize("extraction, extract", [
    ({"format": "pdf", "citation_mode": "numeric", "parser_version": "p",
      "ocr": False, "ocr_method": "ocr:x"}, {}),
    ({"format": "pdf", "citation_mode": "numeric", "parser_version": "p",
      "ocr": False, "ocr_method": None}, {"pdf_structure_flags": ["made_up"]}),
    ({"format": "pdf", "citation_mode": "numeric", "parser_version": "p",
      "ocr": False, "ocr_method": None, "extra": 1}, {}),
])
def test_manuscript_extraction_refuses_an_inconsistent_record(tmp_path, extraction, extract):
    with pytest.raises(ValueError):
        _parse_with_extraction(tmp_path, extraction, extract)


def _fresh_repo(tmp_path) -> RunRepository:
    return RunRepository.create(
        str(tmp_path), run_id="parse-keys", input_path="in", input_sha256="x",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="f",
    )


@pytest.mark.parametrize("claims, references, message", [
    ([], [{**_REF, "source_type_rationale": "x"}], "reference has keys"),
    ([], [{**_REF, "journal": "J Things"}], "reference journal"),
    ([{"id": "c1", "sentence": "S.", "marker_numbers": [1], "claim_weight": 2}],
     [dict(_REF)], "claim has keys"),
], ids=["unknown-reference-key", "projection-without-parse", "unknown-claim-key"])
def test_parse_store_refuses_a_key_it_would_not_keep(tmp_path, claims, references, message):
    repo = _fresh_repo(tmp_path)
    try:
        with pytest.raises(ValueError, match=message):
            repo.replace_parse_payload(claims=claims, references=references, citations=[])
        assert repo.parse_payload()["references"] == []
    finally:
        repo.close()


def test_parse_only_keys_are_accepted_and_not_kept(tmp_path):
    repo = _fresh_repo(tmp_path)
    try:
        repo.replace_parse_payload(
            claims=[], citations=[],
            references=[{**_REF, "issn": "1234-5678", "manuscript_id": "m1"}],
        )
        (ref,) = repo.parse_payload()["references"]
    finally:
        repo.close()
    assert "issn" not in ref and "manuscript_id" not in ref
