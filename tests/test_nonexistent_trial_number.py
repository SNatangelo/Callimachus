# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A trial number its registry declares nonexistent is an identifier error of an article citation."""

import urllib.error

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve import service as R
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.providers import clinical_trials as CT

TITLE = "Vitamin D supplementation and fractures in older adults"
RAW = f"Smith J, Jones K. {TITLE}. Lancet. 2016;387:1823-33. NCT99999999."
REF = {
    "id": "r", "raw_entry": RAW, "title": TITLE, "authors": ["Smith J", "Jones K"], "year": 2016,
    "journal": "Lancet", "volume": "387", "pages": "1823-33",
    "source_type": "article", "source_kind": "article_like",
}
ARTICLE = {
    "status": "resolved", "via": "europepmc", "matched_title": TITLE, "matched_year": 2016,
    "matched_authors": ["Smith J", "Jones K"], "pmid": "31234567", "identifiers": {"pmid": "31234567"},
    "resolution_basis": "title", "existence_confidence": "high", "retracted": False,
    "fulltext_exists": "unknown", "oa_status": "unknown", "work_type": "journal article",
    "fulltext_links": [],
}
CROSSREF_EMPTY = '{"status": "ok", "message": {"items": [], "total-results": 0}}'


def _resolve(monkeypatch, ref=REF, *, registry=404, crossref=(200, CROSSREF_EMPTY), article=None):
    def get(url, accept=None, **_):
        if "clinicaltrials.gov" in url:
            if registry == "timeout":
                raise TimeoutError("timed out")
            raise urllib.error.HTTPError(url, registry, "", None, None)
        if "crossref.org" in url:
            return crossref
        return (200, "<html></html>") if "scholar.archive.org" in url else (404, "")

    monkeypatch.setattr(R, "_get", get)
    monkeypatch.setattr(R._http, "_post_json", lambda url, payload, accept=None: (404, ""))
    monkeypatch.setattr(R, "_europepmc", lambda *a, **k: dict(article) if article else {
        "status": "unverified", "via": "europepmc", "reason": "no match"})
    out = R.resolve(dict(ref))
    return out, bibliographic_verdict(out, reference=ref)


def _trial_findings(verdict):
    return [f["params"]["cited"] for f in verdict["findings"]
            if f["code"] == "identifier_not_found" and f["params"]["field"] == "trial"]


def test_the_cited_work_is_found_the_number_is_an_identifier_error(monkeypatch):
    out, verdict = _resolve(monkeypatch, article=ARTICLE)

    assert (out["status"], out["reference_status_tag"]) == ("resolved", "verified_with_identifier_error")
    assert verdict["code"] == "identifier_error_work_found"
    assert _trial_findings(verdict) == ["NCT99999999"]


def test_neither_the_number_nor_the_work_exists(monkeypatch):
    out, verdict = _resolve(monkeypatch)

    assert out["evidence_profile"]["bibliographic_adjudication"]["check_status"] == "complete", out["attempts"]
    assert (out["status"], out["reference_status_tag"]) == ("unverified", "suspected_fabricated")
    assert verdict["level"] == 5 and _trial_findings(verdict) == ["NCT99999999"]


@pytest.mark.parametrize(("entry", "article"), [
    (RAW, True),
    (f"Smith J, Jones K. {TITLE}. ClinicalTrials.gov. 2016. NCT99999999.", False),
    (f"Smith, J. (2016). {TITLE} (NCT99999999). ClinicalTrials.gov.", False),
    (f"Pfizer. {TITLE}. NCT99999999. ClinicalTrials.gov; 2016 [cited 2020 Jan 3].", False),
])
def test_only_an_entry_the_parser_reads_as_a_full_article_can_be_not_found(entry, article):
    ref, = default_parse_references(entry)

    assert CT.cited_article_not_found(ref, []) is article


@pytest.mark.parametrize("registry", [503, 429, "timeout"])
def test_a_registry_that_does_not_answer_says_nothing(monkeypatch, registry):
    out, verdict = _resolve(monkeypatch, registry=registry)

    assert out["reference_status_tag"] != "suspected_fabricated"
    assert verdict["level"] == 0 and not _trial_findings(verdict)


def test_an_unfinished_article_search_accuses_nobody(monkeypatch):
    out, verdict = _resolve(monkeypatch, crossref=(503, ""))

    assert out["reference_status_tag"] == "unverified"
    assert verdict["level"] == 0


@pytest.mark.parametrize("change", [
    {"year": None, "raw_entry": f"Smith J, Jones K. {TITLE}. Lancet. NCT99999999."},
    # Parts the parser did not read, although the entry begins with a word.
    {"authors": None, "raw_entry": f"{TITLE}. Lancet. 2016;387:1823-33. NCT99999999."},
    {"title": None},
    {"journal": None},
    # The registry as the journal, without its address.
    {"journal": "ClinicalTrials.gov", "volume": None, "pages": None,
     "raw_entry": f"Smith J, Jones K. {TITLE}. ClinicalTrials.gov. 2016. NCT99999999."},
    # The registry entry itself, and a page that is no article.
    {"journal": None, "volume": None, "pages": None, "source_type": "webpage", "source_kind": "webpage_like",
     "url": "https://clinicaltrials.gov/study/NCT99999999",
     "raw_entry": f"Smith J. {TITLE}. ClinicalTrials.gov; 2016. https://clinicaltrials.gov/study/NCT99999999"},
    {"journal": None, "volume": None, "pages": None, "source_type": "webpage", "source_kind": "webpage_like",
     "url": "https://example.org/news", "raw_entry": f"Smith J. {TITLE}. 2016. NCT99999999. https://example.org/news"},
])
def test_other_citations_are_not_accused(monkeypatch, change):
    out, verdict = _resolve(monkeypatch, {**REF, **change})

    assert out["reference_status_tag"] != "suspected_fabricated"
    assert verdict["level"] == 0


def test_only_a_citation_whose_every_number_is_absent_has_a_nonexistent_number(monkeypatch):
    def fetch(trial_id):
        if trial_id == "NCT99999999":
            raise CT.NoSuchTrial(trial_id)
        return known.get(trial_id)

    monkeypatch.setattr(CT, "_registries", lambda: [registry])
    registry = type("Registry", (), {
        "find_ids": staticmethod(lambda text: [t for t in ("NCT99999999", "NCT11111111") if t in text]),
        "fetch": staticmethod(fetch),
    })
    known = {"NCT11111111": {"trial_id": "NCT11111111", "registry": "X", "title": "Another trial"}}
    both = {**REF, "raw_entry": RAW.replace("NCT99999999", "NCT99999999, NCT11111111")}

    assert CT.nonexistent_trial_number(REF, [CT.discover(REF)]) == "NCT99999999"
    assert CT.nonexistent_trial_number(both, [CT.discover(both)]) is None
    known.clear()  # The second number gets no usable answer.
    assert CT.nonexistent_trial_number(both, [CT.discover(both)]) is None


@pytest.mark.parametrize("change", [
    {"matched_authors": ["Brown T", "Green P"]}, {"matched_year": 2014},
    {"matched_title": TITLE.replace("older", "elderly"), "matched_authors": ["Brown T"]},
    # A translated title: the byline and year, or the alias, still name the work.
    {"matched_title": "Vitamin-D-Gabe und Knochenbrüche bei älteren Menschen"},
    {"matched_title": "Vitamin-D-Gabe und Knochenbrüche bei älteren Menschen", "matched_authors": ["Brown T"],
     "matched_title_aliases": [{
         "title": TITLE, "provider": "europepmc", "provider_record_id": "31234567", "source_field": "original-title",
         "identifier": {"scheme": "pmid", "value": "31234567"}}]},
])
def test_a_record_with_the_cited_title_set_aside_accuses_nobody(monkeypatch, change):
    out, verdict = _resolve(monkeypatch, article={**ARTICLE, **change})

    assert out["reference_status_tag"] != "suspected_fabricated"
    assert verdict["level"] == 0


def test_a_record_with_another_title_does_not_stand_for_the_cited_article(monkeypatch):
    _out, verdict = _resolve(monkeypatch, article={
        **ARTICLE, "matched_title": "Soil bacteria of alpine meadows", "matched_authors": ["Brown T"]})

    assert verdict["level"] == 5


def test_isrctn_never_declares_a_number_nonexistent(monkeypatch):
    """The form of its answer about an unknown number has not been verified."""
    from core.resolve.providers.clinical_trials import isrctn

    for body in ("", '<allTrials totalCount="0"/>', '<allTrials totalCount="1"></allTrials>'):
        monkeypatch.setattr(R, "_get", lambda url, accept=None, body=body: (200, body))
        assert isrctn.fetch("ISRCTN99999999") is None


def test_a_registry_that_declares_a_number_nonexistent_is_asked_once_per_reference(monkeypatch):
    calls = []

    def get(url, accept=None):
        calls.append(url)
        raise urllib.error.HTTPError(url, 404, "", None, None)

    monkeypatch.setattr(R, "_get", get)
    with R.bind_doi_authority_session(R.DoiAuthoritySession()):
        first, again = CT.discover(REF), CT.discover(REF)
        CT.discover(dict(REF, id="other"))
    assert first == again and first["status"] == "not_found"
    assert len(calls) == 2  # this reference, the other one
