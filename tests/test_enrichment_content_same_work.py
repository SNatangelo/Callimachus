# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Europe PMC and PubMed lend abstract and full-text facts only to the same work."""

import pytest

from core.resolve import metadata_enrichment, service

TITLE = "Exercise and depression in older adults"
SHORT = "Gustave Flaubert"
LINK = {"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/pdf/", "content_type": "application/pdf"}


def _enrich(monkeypatch, via, record, **selected):
    row = {
        "status": "resolved", "via": via, "matched_title": TITLE, "abstract": "Lent abstract",
        "fulltext_exists": True, "fulltext_exists_refined_by": "pubmed_pmc", "oa_status": "open",
        "fulltext_links": [dict(LINK)], **record,
    }
    monkeypatch.setattr(metadata_enrichment.resolver_modules, "resolve_enrichers", lambda: [])
    monkeypatch.setattr(service, "_europepmc", lambda *a, **k: (
        row if via == "europepmc" else {"status": "unverified", "via": "europepmc", "reason": "no match"}
    ))
    monkeypatch.setattr(service, "_pubmed_enrich", lambda ref: row if via == "pubmed" else None)
    ref = {
        "title": TITLE, "year": 2015, "source_type": "article", "source_kind": "article_like",
        "raw_entry": f"Rossi A. {TITLE}. J Test. 2015.",
    }
    result = {
        "status": "resolved", "via": "openalex_search", "resolution_basis": "metadata_search",
        "matched_title": TITLE, "matched_authors": ["Anna Rossi"], "matched_year": 2015,
        "fulltext_exists": "unknown", "oa_status": "unknown", "fulltext_links": [], **selected,
    }
    return metadata_enrichment._enrich_resolved_body(ref, result, [])


@pytest.mark.parametrize("via", ["europepmc", "pubmed"])
@pytest.mark.parametrize(("record", "selected"), [
    ({"doi": "10.1000/other", "matched_authors": ["Rossi, Anna"]}, {"doi": "10.1000/own"}),
    ({"pmid": "222", "matched_authors": ["Rossi, Anna"]}, {"pmid": "111"}),
    ({"matched_authors": ["Bianchi, Bruno"], "matched_year": 2015}, {}),
    ({"matched_authors": ["Bianchi, Bruno"]},
     {"matched_authors": None, "metadata_match": {"matched_first_author": "rossi"}}),
    ({"matched_authors": ["Rossi, Anna"], "matched_year": 2009}, {}),
    ({"matched_title": "Exercise and depression in adolescents"}, {}),
    # A short title alone names many works.
    ({"matched_title": SHORT}, {"matched_title": SHORT}),
    ({"matched_title": SHORT, "matched_authors": ["Rossi, Anna"], "matched_year": 2016},
     {"matched_title": SHORT, "matched_authors": None}),
    # An author name that cannot be compared is not an author in common.
    ({"matched_title": SHORT, "matched_authors": ["Bianchi, Bruno"], "matched_year": 2016},
     {"matched_title": SHORT, "matched_authors": ["王伟"]}),
    ({"matched_title": SHORT, "matched_authors": ["王伟"], "matched_year": 2016}, {"matched_title": SHORT}),
])
def test_another_works_record_lends_no_content(monkeypatch, via, record, selected):
    out = _enrich(monkeypatch, via, record, **selected)

    assert not out.get("abstract") and not out.get("abstract_via")
    assert out["fulltext_exists"] == "unknown" and "fulltext_exists_refined_by" not in out
    assert out["oa_status"] == "unknown"
    assert not out.get("auxiliary_fulltext_links")


@pytest.mark.parametrize("via", ["europepmc", "pubmed"])
@pytest.mark.parametrize(("record", "selected"), [
    # The same identifier is enough, whatever the title or byline spelling.
    ({"doi": "10.1000/OWN", "matched_title": "Another wording", "matched_authors": ["Bianchi, B"]},
     {"doi": "10.1000/own"}),
    ({"pmid": "111"}, {"pmid": "111"}),
    # No comparable identifier: identical title, nothing in contrast.
    ({"doi": "10.1000/found", "matched_authors": ["Rossi, Anna"], "matched_year": 2016}, {}),
    ({"pmid": "111", "matched_authors": ["Rossi A"]}, {"doi": "10.1000/own"}),
    ({}, {"matched_authors": None, "matched_year": None}),
    # A short title with the same year or an author in common.
    ({"matched_title": SHORT, "matched_year": 2015}, {"matched_title": SHORT}),
    ({"matched_title": SHORT, "matched_authors": ["Rossi, Anna"]}, {"matched_title": SHORT}),
    ({"matched_title": SHORT, "matched_authors": ["Rossi, Anna"]},
     {"matched_title": SHORT, "matched_authors": None, "metadata_match": {"matched_first_author": "rossi"}}),
])
def test_the_same_works_record_lends_its_content(monkeypatch, via, record, selected):
    out = _enrich(monkeypatch, via, record, **selected)

    assert out["abstract"] == "Lent abstract" and out["abstract_via"] == via
    assert out["fulltext_exists"] is True and out["oa_status"] == "open"
    assert out["auxiliary_fulltext_links"][0]["url"] == LINK["url"]
