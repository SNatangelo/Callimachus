"""The retraction status of a record whose identity did not pass admission.

Resolve can keep a metadata-search candidate ``resolved`` while bibliographic
adjudication does not admit it as the cited work (``weak_metadata_match``,
identity ``not_identified``). Its content is already withheld; so is its
retraction status: the check reads ``unknown`` whether or not the record is
flagged, and a flag stays only in the attempts that describe that record (a
registry listing is recorded on the candidate's own attempt). The report then
says "retraction unverifiable" (neither retracted nor clean) and no operator
identity attestation may admit the source. A flag on any other record (a
candidate rejected as another work, a title-only record of another DOI) says
nothing about it. A declared identifier keeps its flag: as the cited work's, or
as another work's (``foreign_record_retracted``), also when a metadata search
found the record it leads to.
"""
import hashlib
import json
from unittest import mock

import pytest

from core.report.markdown.existence_labels import RETRACTION_UNVERIFIABLE, existence_label
from core.report.rollup import (
    cited_work_retracted, foreign_record_retracted, retraction_check_expected,
    retraction_check_missing, retraction_unverifiable,
)
from core.resolve import service as resolve
from core.resolve.providers._pubmed import coordinates as pubmed_coordinates
from core.resolve.retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH
from core.verify.identity_gate import (
    attestation_block_terminal_cause, source_identity_attestation_block_reason,
)


def _ref(**extra):
    return {
        "id": "ref-1", "ref_number": 1,
        "title": "Effects of exercise on bone density in older women",
        "raw_entry": "Smith AB. Effects of exercise on bone density in older women. "
                     "Bone. 2015;17(1):10-20.",
        "ay_surname": "Smith", "first_author": "Smith", "authors": ["Smith"],
        "year": 2015, "source_type": "article", "source_kind": "article_like", **extra,
    }


def _offline(monkeypatch, europepmc=None):
    monkeypatch.setattr(pubmed_coordinates, "pubmed_coordinate_correction_search",
                        lambda _r, **_k: None)
    monkeypatch.setattr(pubmed_coordinates, "pubmed_coordinate_occupancy_search",
                        lambda *_a, **_k: None)
    monkeypatch.setattr(resolve.resolver_modules, "occupy_coordinates", lambda _r: [])
    monkeypatch.setattr(resolve, "_issue_attestation_checks", lambda _r, _s: [])
    monkeypatch.setattr(resolve, "_europepmc",
                        lambda *_a, **_k: dict(europepmc or {"status": "unresolved", "via": "europepmc"}))
    monkeypatch.setattr(resolve, "_pubmed_enrich", lambda *_a, **_k: None)
    monkeypatch.setattr(resolve.resolver_modules, "resolve_enrichers", lambda: [])


def _finalize(monkeypatch, result, ref=None, listed=(), others=(), europepmc=None):
    """Finalize offline; Retraction Watch lists exactly the DOIs in *listed*.

    *others* are attempts of other records, read before the selected one.
    """
    _offline(monkeypatch, europepmc)
    listed = {doi.casefold() for doi in listed}
    attempts = [dict(other) for other in others] + [dict(result)]
    with mock.patch.object(resolve._rw, "is_retracted",
                           side_effect=lambda doi: str(doi).casefold() in listed):
        return resolve._finalize_resolution(ref or _ref(), dict(result), attempts)


def _flagged_candidate(overlap, author_match, year_match):
    year = 2015 if year_match else 2009
    return {
        "status": "resolved", "via": "crossref_metadata", "doi": "10.1000/flagged",
        "matched_title": "Effects of exercise on bone density in older men",
        "matched_authors": ["Smith" if author_match else "Zhang"], "matched_year": year,
        "resolution_basis": "metadata_search", "existence_confidence": "medium",
        "retracted": True, "retraction_basis": "structured",
        # The ordinary metadata profile shape, as stored with the attempts.
        "metadata_match": {"score": overlap, "title_overlap": overlap,
                           "author_match": author_match, "cited_first_author": "Smith",
                           "matched_first_author": "Smith" if author_match else "Zhang",
                           "year_match": year_match, "matched_year": year,
                           "venue_overlap": None, "matched_venue": None},
    }


def _retraction_check(out):
    rows = [row for row in out["trace"] if row.get("stage") == "retraction_check"]
    assert len(rows) == 1
    return rows[0]


def _identity_status(out):
    adjudication = (out.get("evidence_profile") or {}).get("bibliographic_adjudication") or {}
    return adjudication.get("identity_status")


def _unflagged(candidate):
    candidate = dict(candidate, retracted=False)
    candidate.pop("retraction_basis")
    return candidate


def _gate_reason(out, ref=None):
    task = {"reference": ref or _ref(), "source_identity_evidence": {"resolve": out}}
    return source_identity_attestation_block_reason(task, "Effects of exercise on bone density")


def _assert_unverifiable(out):
    """The cited work's retraction is unknown; the flag stays in the attempts."""
    assert out["status"] == "resolved"
    assert out["reference_status_tag"] == "weak_metadata_match"
    assert _identity_status(out) == "not_identified"
    assert out["retracted"] is False
    assert out["retraction"]["status"] == "unknown"
    assert out["retraction"]["checked_via"] == "none"
    # Neither the RETRACTED hard note nor sources_retracted counts it: both
    # read cited_work_retracted.
    assert cited_work_retracted(out) is False
    assert foreign_record_retracted(out) is False
    check = _retraction_check(out)
    assert check["outcome"] == "unknown"
    report_view = {**out, "retraction_checks": [check]}
    assert retraction_check_missing(report_view)
    assert retraction_unverifiable(report_view)
    # Reported as unverifiable, not as a retraction check that did not run.
    assert retraction_check_expected(_ref(doi="10.1000/flagged"), report_view) is False
    assert RETRACTION_UNVERIFIABLE in existence_label(report_view, None, _ref())
    assert _gate_reason(out) == "retraction_unverifiable"
    assert attestation_block_terminal_cause("retraction_unverifiable") == "identity_conflict_blocked"


@pytest.mark.parametrize(("overlap", "author_match", "year_match"), [
    (0.7, True, True),
    (0.95, False, True),
    (0.95, True, False),
    (0.5, True, True),
])
def test_a_flag_on_a_record_not_admitted_as_the_cited_work_is_unverifiable(
    monkeypatch, overlap, author_match, year_match,
):
    out = _finalize(monkeypatch, _flagged_candidate(overlap, author_match, year_match))

    _assert_unverifiable(out)
    assert out["retraction"]["evidence"]["retracted"] is False
    # The flagged record itself is kept as evidence.
    assert any(row.get("via") == "crossref_metadata" and row.get("retracted") is True
               for row in out["attempts"])


def test_a_registry_listing_of_a_record_not_admitted_is_unverifiable(monkeypatch):
    # The central registry check flags the selected result, not its attempt:
    # the listing is recorded on the candidate's own attempt, never lost.
    out = _finalize(monkeypatch, _unflagged(_flagged_candidate(0.7, True, True)),
                    listed={"10.1000/flagged"})

    _assert_unverifiable(out)
    flagged = [row for row in out["attempts"] if row.get("retracted") is True]
    assert [(row.get("via"), row.get("retraction_basis")) for row in flagged] == [
        ("crossref_metadata", RETRACTION_BASIS_RETRACTION_WATCH),
    ]


def test_the_same_records_enrichment_flag_is_unverifiable(monkeypatch):
    # Another provider's read of the same DOI flags the record: that attempt
    # describes the selected record too.
    out = _finalize(monkeypatch, _unflagged(_flagged_candidate(0.7, True, True)), europepmc={
        "status": "resolved", "via": "europepmc", "doi": "10.1000/flagged",
        "matched_title": "Effects of exercise on bone density in older men",
        "retracted": True, "retraction_basis": "structured",
    })

    _assert_unverifiable(out)
    assert any(row.get("via") == "europepmc" and row.get("retracted") is True
               for row in out["attempts"])


_OTHER_RECORD = {
    "status": "resolved", "via": "openalex_search", "doi": "10.1000/third",
    "matched_title": "Effects of exercise on bone density in older men",
    "retracted": True, "retraction_basis": "structured",
}


def _assert_not_unverifiable(out, ref=None):
    check = _retraction_check(out)
    report_view = {**out, "retraction_checks": [check]}
    assert retraction_unverifiable(report_view) is False
    assert RETRACTION_UNVERIFIABLE not in existence_label(report_view, None, ref or _ref())
    assert _gate_reason(out, ref) != "retraction_unverifiable"


@pytest.mark.parametrize("read_as", ["attempt", "enrichment"])
def test_another_records_flag_says_nothing_about_a_record_not_admitted(monkeypatch, read_as):
    # A flagged record of a third DOI (a title-only read) is not the selected
    # record: its flag neither makes the cited work unverifiable nor retracted.
    out = _finalize(
        monkeypatch, _unflagged(_flagged_candidate(0.7, True, True)),
        others=[_OTHER_RECORD] if read_as == "attempt" else (),
        europepmc=dict(_OTHER_RECORD, via="europepmc") if read_as == "enrichment" else None,
    )

    assert _identity_status(out) == "not_identified"
    assert out["retracted"] is False
    assert out["retraction"]["status"] == "unknown"
    _assert_not_unverifiable(out)


def test_a_rejected_candidates_flag_is_not_the_adopted_variants(monkeypatch):
    # A title search first returns a wholly mismatched, flagged record, which
    # Resolve rejects as another work; the title-variant occupant (a) is then
    # adopted.  The rejected record's flag says nothing about the variant.
    from tests import test_a3_title_variant_occupant as variant

    # Offline, but the PubMed coordinate occupancy search runs: it finds the variant.
    monkeypatch.setattr(pubmed_coordinates, "pubmed_coordinate_correction_search",
                        lambda _r, **_k: None)
    monkeypatch.setattr(resolve, "_pubmed_citation_match", lambda **_k: variant._candidate())
    monkeypatch.setattr(resolve.resolver_modules, "occupy_coordinates", lambda _r: [])
    monkeypatch.setattr(resolve, "_issue_attestation_checks", lambda _r, _s: [])
    monkeypatch.setattr(resolve, "_europepmc",
                        lambda *_a, **_k: {"status": "unresolved", "via": "europepmc"})
    monkeypatch.setattr(resolve, "_pubmed_enrich", lambda *_a, **_k: None)
    monkeypatch.setattr(resolve.resolver_modules, "resolve_enrichers", lambda: [])
    rejected = {
        "status": "resolved", "via": "crossref_metadata", "doi": "10.1000/other",
        "matched_title": "Quantum chromodynamics of heavy mesons at finite temperature",
        "matched_authors": ["Zhang"], "matched_year": 1998,
        "resolution_basis": "metadata_search", "existence_confidence": "medium",
        "retracted": True, "retraction_basis": "structured",
        "metadata_match": {"score": 0.1, "title_overlap": 0.0, "author_match": False,
                           "year_match": False, "matched_year": 1998},
    }
    ref = variant._ref(variant._VARIANT)
    with mock.patch.object(resolve._rw, "is_retracted", return_value=False):
        out = resolve._finalize_resolution(ref, dict(rejected), [dict(rejected)])

    assert out["status"] == "resolved"
    assert out["matched_title"] == variant._SSC
    assert out["retracted"] is False
    assert cited_work_retracted(out) is False
    _assert_not_unverifiable(out, ref)


def test_an_unflagged_record_not_admitted_is_not_clean(monkeypatch):
    out = _finalize(monkeypatch, _unflagged(_flagged_candidate(0.7, True, True)))

    assert _identity_status(out) == "not_identified"
    assert out["retracted"] is False
    # Its record says nothing about the cited work: unknown, not not_retracted.
    assert out["retraction"]["status"] == "unknown"
    assert out["retraction"]["checked_via"] == "none"
    check = _retraction_check(out)
    assert check["outcome"] == "unknown"
    report_view = {**out, "retraction_checks": [check]}
    assert retraction_check_missing(report_view)
    # Nothing is flagged, so nothing is unverifiable and attestation is not refused for it.
    assert retraction_unverifiable(report_view) is False
    assert _gate_reason(out) != "retraction_unverifiable"


def test_an_admitted_flagged_record_stays_retracted(monkeypatch):
    result = _flagged_candidate(1.0, True, True)
    result["matched_title"] = "Effects of exercise on bone density in older women"

    out = _finalize(monkeypatch, result)

    assert _identity_status(out) in {"identified", "identified_with_errors"}
    assert out["retracted"] is True
    assert out["retraction"]["status"] == "retracted"
    assert cited_work_retracted(out) is True
    assert retraction_unverifiable(out) is False
    assert _gate_reason(out) == "retracted_source"


@pytest.mark.parametrize("flag", ["provider", "registry"])
@pytest.mark.parametrize("title", [
    "Effects of exercise on bone density in older women",
    "Effects of exercise on bone density in older men",
])
def test_a_declared_doi_keeps_its_flag_without_a_bibliographic_profile(monkeypatch, flag, title):
    # The DOI authority confirms the cited DOI's handle with no metadata match:
    # the work is the cited DOI's own, so its flag stays the cited work's.
    result = {
        "status": "resolved", "via": "doi.org", "doi": "10.1000/flagged",
        "matched_title": title, "matched_authors": ["Smith"], "matched_year": 2015,
        "resolution_basis": "doi", "existence_confidence": "high",
        "retracted": flag == "provider",
    }
    if flag == "provider":
        result["retraction_basis"] = "structured"
    ref = _ref(doi="10.1000/flagged")

    out = _finalize(monkeypatch, result, ref=ref,
                    listed={"10.1000/flagged"} if flag == "registry" else ())

    assert out["status"] == "resolved"
    assert out["resolution_basis"] == "doi"
    assert out["retracted"] is True
    assert out["retraction"]["status"] == "retracted"
    assert cited_work_retracted(out) is True
    assert retraction_unverifiable(out) is False
    assert _gate_reason(out, ref) == "retracted_source"


@pytest.mark.parametrize("title", [
    "Effects of exercise on bone density in older women",
    "Effects of exercise on bone density in older men",
])
def test_a_declared_pmid_keeps_its_flag(monkeypatch, title):
    result = {
        "status": "resolved", "via": "pubmed", "pmid": "12345678",
        "matched_title": title, "matched_authors": ["Smith"], "matched_year": 2015,
        "resolution_basis": "pmid", "existence_confidence": "high",
        "retracted": True, "retraction_basis": "structured",
    }
    ref = _ref(pmid="12345678")

    out = _finalize(monkeypatch, result, ref=ref)

    assert out["status"] == "resolved"
    assert out["resolution_basis"] == "pmid"
    assert out["retracted"] is True
    assert out["retraction"]["status"] == "retracted"
    assert cited_work_retracted(out) is True
    assert retraction_unverifiable(out) is False
    assert _gate_reason(out, ref) == "retracted_source"


@pytest.mark.parametrize("flag", ["provider", "registry"])
def test_a_declared_doi_found_by_metadata_search_keeps_another_works_flag(monkeypatch, flag):
    # A declared arXiv DOI leads to the certified journal unit, found by
    # a Crossref metadata search and read as another work (identifier_mismatch).
    # Its flag stays that work's: foreign_record_retracted, not unverifiable.
    from tests import test_arxiv_published_relation_certificate as arxiv_case

    case = arxiv_case._CASES[-1]
    ref = dict(arxiv_case._reference(case), doi=f"10.48550/arXiv.{case['arxiv_id']}")
    monkeypatch.setattr(resolve, "_get", arxiv_case._get_for(case))
    monkeypatch.setattr(resolve, "_attest_repository_record", lambda _r, result, _a: result)
    monkeypatch.setattr(resolve, "_annotate_primary_fulltext_links", lambda result: result)
    monkeypatch.setattr(resolve, "_identifier_fallback_search", lambda _r: None)
    _offline(monkeypatch)
    if flag == "provider":
        monkeypatch.setattr(resolve, "_enrich_resolved_metadata",
                            lambda _r, result, _a, continuation=None: result)
    result = arxiv_case.arxiv.discover(ref)
    if flag == "provider":
        result = dict(result, retracted=True, retraction_basis="structured")
    listed = {case["doi"].casefold()} if flag == "registry" else set()
    with mock.patch.object(resolve._rw, "is_retracted",
                           side_effect=lambda doi: str(doi).casefold() in listed):
        out = resolve._finalize_resolution(ref, result, [dict(result)])

    assert out["status"] == "identifier_mismatch"
    assert out["resolution_basis"] == "metadata_search"
    assert out["retracted"] is True
    assert out["retraction"]["status"] == "retracted"
    assert foreign_record_retracted(out) is True
    assert cited_work_retracted(out) is False
    report_view = {**out, "retraction_checks": [_retraction_check(out)]}
    assert retraction_unverifiable(report_view) is False
    assert "RETRACTED" in existence_label(report_view, None, ref)


def test_a_declared_doi_of_another_retracted_work_keeps_the_flag_as_that_works(monkeypatch):
    result = {
        "status": "resolved", "via": "doi.org", "doi": "10.1000/flagged",
        "matched_title": "Quantum chromodynamics of heavy mesons", "matched_authors": ["Zhang"],
        "matched_year": 1998, "resolution_basis": "doi", "existence_confidence": "high",
        "retracted": True, "retraction_basis": "structured",
        "metadata_match": {"score": 0.1, "title_overlap": 0.0, "author_match": False,
                           "year_match": False},
    }

    def no_record_found(url, *_args, **_kwargs):
        # The identifier repair searches the cited title; offline, it finds nothing.
        if url.startswith("https://api.crossref.org/works?"):
            return 200, json.dumps({"status": "ok", "message": {"items": []}})
        if url.startswith("https://api.openalex.org/works?"):
            return 200, json.dumps({"results": []})
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(resolve, "_get", no_record_found)
    out = _finalize(monkeypatch, result, ref=_ref(doi="10.1000/flagged"))

    assert out["status"] == "identifier_mismatch"
    assert out["retracted"] is True
    assert out["retraction"]["status"] == "retracted"
    assert foreign_record_retracted(out) is True
    assert cited_work_retracted(out) is False


def test_a_wholly_mismatched_flagged_candidate_stays_unverified(monkeypatch):
    result = {
        "status": "resolved", "via": "crossref_metadata", "doi": "10.1000/other",
        "matched_title": "Quantum chromodynamics of heavy mesons at finite temperature",
        "matched_authors": ["Zhang"], "matched_year": 1998,
        "resolution_basis": "metadata_search", "existence_confidence": "medium",
        "retracted": True, "retraction_basis": "structured",
        "metadata_match": {"score": 0.1, "title_overlap": 0.0, "author_match": False,
                           "year_match": False, "matched_year": 1998},
    }

    out = _finalize(monkeypatch, result)

    assert out["status"] == "unverified"
    assert out["retracted"] is False
    assert out["retraction"]["status"] == "unknown"
    assert cited_work_retracted(out) is False


def _stored_run(tmp_path, out, *, extra_references=()):
    from core.infra.db import RunRepository
    from tests._parse_fixtures import stored_references

    ref = _ref()
    run_dir = tmp_path / "run"
    repo = RunRepository.create(
        str(run_dir), run_id="retraction-unverifiable", input_path="in",
        input_sha256="d" * 64, accuracy="standard", style=None, model_id=None,
        http_profile=None, challenge_mode=None, fixture_fingerprint="retraction-unverifiable",
    )
    try:
        repo.replace_parse_payload(claims=[], citations=[], references=stored_references([{
            key: ref[key] for key in ("id", "ref_number", "raw_entry", "title", "year",
                                      "first_author", "source_type")
        }, *extra_references]))
        repo.upsert_resolve_result(ref["id"], out, trace_state="produced")
    finally:
        repo.close()
    return run_dir


@pytest.mark.parametrize("listed", [(), ("10.1000/flagged",)], ids=["provider", "registry"])
def test_an_unverifiable_retraction_survives_storage_into_the_report(monkeypatch, tmp_path, listed):
    import core.report as report
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection

    candidate = _flagged_candidate(0.7, True, True)
    out = _finalize(monkeypatch, _unflagged(candidate) if listed else candidate, listed=listed)
    run_dir = _stored_run(tmp_path, out)

    projection = load_run_projection(str(run_dir))
    stored = projection["resolve_map"]["ref-1"]
    assert stored["retracted"] is False
    assert [check["outcome"] for check in stored["retraction_checks"]] == ["unknown"]
    assert any(row.get("retracted") is True for row in stored["attempts"])
    assert retraction_unverifiable(stored)

    html = build_human_report_projection(projection).as_dict()
    source = next(item for item in html["sources"] if item["reference"]["id"] == "ref-1")
    assert source["retraction_unverifiable"] is True
    assert source["cited_work_retracted"] is False
    assert source["retraction_check_expected"] is False
    assert html["overview"]["sources_retracted"] == 0
    assert "review.source.retraction_unverifiable" in html["overview"]["assessment"]["reason_codes"]
    assert "hard.source.retracted" not in html["overview"]["assessment"]["reason_codes"]
    assert any(item["entity"] == "source" and item["ref_id"] == "ref-1" for item in html["attention"])

    markdown, _summary = report.render(str(run_dir))
    assert RETRACTION_UNVERIFIABLE in markdown
    assert "RETRACTED" not in markdown


@pytest.mark.parametrize("antecedent", ["provider", "registry", "admitted", "unflagged"])
def test_a_back_reference_inherits_its_antecedents_retraction_treatment(
    monkeypatch, tmp_path, antecedent,
):
    # "Id." copies note 1's stored resolution under its own via and basis
    # (cross_reference): it reports what note 1 reports, never nothing.
    import core.report as report
    from core.app.phases.resolve import _inherit_cross_reference
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection

    candidate = _flagged_candidate(0.7, True, True)
    if antecedent == "admitted":
        candidate = dict(_flagged_candidate(1.0, True, True),
                         matched_title="Effects of exercise on bone density in older women")
    elif antecedent in ("registry", "unflagged"):
        candidate = _unflagged(candidate)
    out = _finalize(monkeypatch, candidate,
                    listed={"10.1000/flagged"} if antecedent == "registry" else ())
    back_reference = {"id": "ref-2", "ref_number": 2, "raw_entry": "Id. at 12."}
    run_dir = _stored_run(tmp_path, out, extra_references=(back_reference,))
    assert _inherit_cross_reference({"run_dir": str(run_dir), "debug_mode": False},
                                    str(run_dir), back_reference, "ref-1", 1)

    projection = load_run_projection(str(run_dir))
    note, back = projection["resolve_map"]["ref-1"], projection["resolve_map"]["ref-2"]
    assert back["resolution_basis"] == "cross_reference"
    assert back["via"] == "cross_reference:note_1"
    html = build_human_report_projection(projection).as_dict()
    sources = {item["reference"]["id"]: item for item in html["sources"]}
    markdown, _summary = report.render(str(run_dir))
    if antecedent == "admitted":
        assert cited_work_retracted(back) is True
        assert retraction_unverifiable(back) is False
        assert html["overview"]["sources_retracted"] == 2
        return
    expected = antecedent != "unflagged"
    assert retraction_unverifiable(note) is expected
    assert retraction_unverifiable(back) is expected
    assert cited_work_retracted(back) is False
    assert sources["ref-2"]["retraction_unverifiable"] is expected
    assert html["overview"]["sources_retracted"] == 0
    assert (RETRACTION_UNVERIFIABLE in existence_label(back, None, back_reference)) is expected
    assert markdown.count(RETRACTION_UNVERIFIABLE) == (2 if expected else 0)
    assert "RETRACTED" not in markdown


def test_a_back_reference_to_a_back_reference_follows_the_chain(monkeypatch, tmp_path):
    from core.app.phases.resolve import _inherit_cross_reference
    from core.report.io import load_run_projection

    out = _finalize(monkeypatch, _flagged_candidate(0.7, True, True))
    chain = (
        {"id": "ref-2", "ref_number": 2, "raw_entry": "Id. at 12."},
        {"id": "ref-3", "ref_number": 3, "raw_entry": "Id. at 14."},
    )
    run_dir = _stored_run(tmp_path, out, extra_references=chain)
    state = {"run_dir": str(run_dir), "debug_mode": False}
    assert _inherit_cross_reference(state, str(run_dir), chain[0], "ref-1", 1)
    assert _inherit_cross_reference(state, str(run_dir), chain[1], "ref-2", 2)

    resolve_map = load_run_projection(str(run_dir))["resolve_map"]
    assert resolve_map["ref-3"]["via"] == "cross_reference:note_2"
    for ref_id in ("ref-1", "ref-2", "ref-3"):
        assert retraction_unverifiable(resolve_map[ref_id]) is True, ref_id
        assert cited_work_retracted(resolve_map[ref_id]) is False, ref_id


def _inline_fetch_repair(monkeypatch, run_dir, out, outcome):
    """Resolve's inline fetch repair of ref-1, its fetch answering *outcome*."""
    from core.app.phases import resolve as phase
    from core.app.phases import resolve_repair

    def fetch(*_args, **_kwargs):
        if outcome == "exception":
            raise RuntimeError("fetch failed")
        if outcome == "failed":
            return {"status": "not_found", "method": "auto", "reason": "no open copy"}
        return {"status": "stored", "method": "unpaywall", "pdf_url": "https://example.org/a.pdf",
                "content_version": "published", "corroborate_signal": "title",
                "corroborate_score": 0.9}

    monkeypatch.setattr(resolve_repair._fetch, "fetch_fulltext", fetch)
    monkeypatch.setattr(phase, "_record_fetch_attempts", lambda *_args, **_kwargs: None)
    assert phase._resolve_repair_trigger(out) == "via=crossref_metadata"
    state = {"run_dir": str(run_dir), "debug_mode": False, "accuracy": "standard"}
    return phase._maybe_inline_resolve_repair(state, _ref(), out, fetch_context=None)


@pytest.mark.parametrize("outcome", ["stored", "exception", "failed"])
@pytest.mark.parametrize("listed", [(), ("10.1000/flagged",)], ids=["provider", "registry"])
def test_an_inline_fetch_repair_keeps_the_retraction_unverifiable(
    monkeypatch, tmp_path, listed, outcome,
):
    # A repair rewrites the row's basis and via (fetch_repair) but keeps the
    # record Resolve selected: its flag stays reported.
    from core.app.phases.resolve import _inherit_cross_reference
    from core.report.io import load_run_projection

    candidate = _flagged_candidate(0.7, True, True)
    out = _finalize(monkeypatch, _unflagged(candidate) if listed else candidate, listed=listed)
    back_reference = {"id": "ref-2", "ref_number": 2, "raw_entry": "Id. at 12."}
    run_dir = _stored_run(tmp_path, out, extra_references=(back_reference,))
    _inline_fetch_repair(monkeypatch, run_dir, out, outcome)
    assert _inherit_cross_reference({"run_dir": str(run_dir), "debug_mode": False},
                                    str(run_dir), back_reference, "ref-1", 1)

    resolve_map = load_run_projection(str(run_dir))["resolve_map"]
    assert resolve_map["ref-1"]["resolution_basis"] == {
        "stored": "fetch_repair", "exception": "metadata_search", "failed": "metadata_search",
    }[outcome]
    for ref_id in ("ref-1", "ref-2"):
        assert retraction_unverifiable(resolve_map[ref_id]) is True, ref_id
        assert cited_work_retracted(resolve_map[ref_id]) is False, ref_id
    identity, reason = _stored_attestation(run_dir)
    assert identity["retraction_flag_withheld"] is True
    assert reason == "retraction_unverifiable"


def test_a_back_reference_to_an_antecedent_repaired_since_reports_the_flag(
    monkeypatch, tmp_path,
):
    # A resumed run repairs note 1 after "Id." copied it: the copy is stale.
    from core.app.phases.resolve import _inherit_cross_reference
    from core.app.phases.resolve_resume import run_owed_repair
    from core.report.io import load_run_projection

    out = _finalize(monkeypatch, _flagged_candidate(0.7, True, True))
    back_reference = {"id": "ref-2", "ref_number": 2, "raw_entry": "Id. at 12."}
    run_dir = _stored_run(tmp_path, out, extra_references=(back_reference,))
    state = {"run_dir": str(run_dir), "debug_mode": False, "accuracy": "standard"}
    assert _inherit_cross_reference(state, str(run_dir), back_reference, "ref-1", 1)
    _inline_fetch_repair(monkeypatch, run_dir, out, "failed")
    resolve_map = load_run_projection(str(run_dir))["resolve_map"]
    assert resolve_map["ref-1"]["attempts"] != resolve_map["ref-2"]["attempts"]
    run_owed_repair(state, str(run_dir), _ref(), resolve_map["ref-1"], None)

    resolve_map = load_run_projection(str(run_dir))["resolve_map"]
    for ref_id in ("ref-1", "ref-2"):
        assert retraction_unverifiable(resolve_map[ref_id]) is True, ref_id


def test_a_repair_of_an_unresolved_reference_carries_no_withheld_flag():
    # Resolve withholds only from a resolved record; a repair that started
    # from an unresolved reference names no record Resolve selected.
    attempt = {"via": "crossref_metadata", "status": "resolved", "retracted": True,
               "matched_title": "Effects of exercise on bone density in older men"}
    repaired = {
        "status": "resolved", "via": "fetch_repair:unpaywall", "resolution_basis": "fetch_repair",
        "retracted": False, "matched_title": attempt["matched_title"], "attempts": [attempt],
        "evidence_profile": {
            "resolution_basis": "metadata_search",
            "fetch_repair": {"original_status": "unresolved", "original_via": "crossref_metadata"},
        },
    }
    assert retraction_unverifiable(repaired) is False
    repaired["evidence_profile"]["fetch_repair"]["original_status"] = "resolved"
    assert retraction_unverifiable(repaired) is True


@pytest.mark.parametrize("listed", [(), ("10.1000/flagged",)], ids=["provider", "registry"])
def test_operator_attestation_is_refused_for_a_stored_unverifiable_retraction(
    monkeypatch, tmp_path, listed,
):
    candidate = _flagged_candidate(0.7, True, True)
    out = _finalize(monkeypatch, _unflagged(candidate) if listed else candidate, listed=listed)
    identity, reason = _stored_attestation(_stored_run(tmp_path, out))

    # The snapshot carries no attempts: the derived fact is stated in it.
    assert identity["retracted"] in (0, False)
    assert identity["retraction_flag_withheld"] is True
    assert reason == "retraction_unverifiable"


def _stored_attestation(run_dir):
    """The stored attestation snapshot of ref-1 and the gate's answer to it."""
    from core.app.phases import verify as verify_phase
    from core.infra.db import RunRepository

    text = "Effects of exercise on bone density in older women\nSmith AB\nBone 2015\n" * 4
    body = text.encode("utf-8")
    (run_dir / "sources").mkdir()
    (run_dir / "sources" / "supplied.txt").write_bytes(body)

    repo = RunRepository.open(str(run_dir))
    try:
        repo.store_source_text(
            source_text_id="supplied-source", ref_id="ref-1", identity_key="source:ref-1",
            tier="fulltext", origin="user", stored_path="sources/supplied.txt",
            sha256=hashlib.sha256(body).hexdigest(), char_count=len(text),
            mapping="user_manifest", match_signal="title", match_score=0.5,
            identity_status="unverified", identity_note="needs review",
            content_version="version_of_record", supplied_by="user",
            supplied_via="user_manifest",
        )
        target = repo.source_identity_attestation_target(
            ref_id="ref-1", source_text_id="supplied-source",
        )
    finally:
        repo.close()
    task = verify_phase._identity_gate_task(target, {"source_ref": None, "arxiv_version": None})
    return target["resolve_identity"], source_identity_attestation_block_reason(task, text)


@pytest.mark.parametrize("others", [(), (_OTHER_RECORD,)], ids=["unflagged", "another_records_flag"])
def test_the_attestation_snapshot_of_an_unflagged_record_is_unchanged(monkeypatch, tmp_path, others):
    from core.infra.db import RunRepository
    from core.report.io import load_run_projection

    out = _finalize(monkeypatch, _unflagged(_flagged_candidate(0.7, True, True)), others=others)
    run_dir = _stored_run(tmp_path, out)
    stored = load_run_projection(str(run_dir))["resolve_map"]["ref-1"]
    assert any(row.get("retracted") is True for row in stored["attempts"]) is bool(others)
    assert retraction_unverifiable(stored) is False
    (run_dir / "sources").mkdir()
    (run_dir / "sources" / "supplied.txt").write_bytes(b"text")
    repo = RunRepository.open(str(run_dir))
    try:
        repo.store_source_text(
            source_text_id="supplied-source", ref_id="ref-1", identity_key="source:ref-1",
            tier="fulltext", origin="user", stored_path="sources/supplied.txt",
            sha256=hashlib.sha256(b"text").hexdigest(), char_count=4,
            supplied_by="user", supplied_via="user_manifest",
        )
        target = repo.source_identity_attestation_target(
            ref_id="ref-1", source_text_id="supplied-source",
        )
    finally:
        repo.close()
    assert "retraction_flag_withheld" not in target["resolve_identity"]
