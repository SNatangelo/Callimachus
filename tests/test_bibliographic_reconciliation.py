from __future__ import annotations

import copy
from hashlib import sha256
import json

import pytest

from core.parse.parse_manuscript import parse
from core.parse.reference_readers import validate_parse
from core.resolve.bibliographic_reconciliation import (
    _author_name_equivalent,
    reconcile_bibliographic_metadata,
)
from core.resolve.evidence import title_language
from core.resolve import service
from core.resolve.providers import crossref_metadata, semantic_scholar
from core.resolve import result_metadata
from core.selected_metadata_receipt import (
    selected_metadata_receipt_matches,
    validate_selected_metadata_receipt,
)


def _resolution(**values):
    result = {
        "status": "resolved",
        "via": "crossref",
        "resolution_basis": "doi",
        "identity": {
            "scheme": "doi", "value": "10.1234/example",
            "is_strong": True, "class_": "global",
        },
        "identity_state": "resolved_strong_declared",
        "evidence_profile": {
            "bibliographic_adjudication": {
                "identity_status": "identified", "refutations": [],
            },
        },
        "matched_title": "Example Study",
    }
    result.update(values)
    return result


def _selected_metadata_receipt(
    *,
    author_records,
    source_count,
    retained_indexes,
    venue_variants=(),
    selected_title="Example Study",
):
    """Literal public-in-test shape; intentionally independent of production helpers."""
    return {
        "version": 1,
        "provider": "crossref",
        "record_identity": {"scheme": "doi", "value": "10.1234/example"},
        "selected_title": selected_title,
        "selected_identifiers": [
            {"scheme": "doi", "value": "10.1234/example"},
        ],
        "author_projection": {
            "source_field": "author",
            "source_array_present": True,
            "source_item_count": source_count,
            "retained_source_indexes": list(retained_indexes),
            "projection_lossless": (
                len(retained_indexes) == source_count
                and sorted(retained_indexes) == list(range(source_count))
            ),
            "order_preserved": list(retained_indexes) == sorted(retained_indexes),
            "records": list(author_records),
        },
        "venue_variants": list(venue_variants),
    }


def _openalex_resolution_with_datacite_proof(doi, author_records, *, creator_names=None):
    from core.resolve.providers.datacite import _native_doi_request_url

    receipt = _selected_metadata_receipt(
        author_records=author_records,
        source_count=len(author_records),
        retained_indexes=list(range(len(author_records))),
    )
    receipt.update(
        provider="openalex", record_identity={"scheme": "doi", "value": doi},
        selected_identifiers=[{"scheme": "doi", "value": doi}],
    )
    receipt["author_projection"]["source_field"] = "authorships"
    creators = []
    for index, author in enumerate(author_records):
        name = author["name"]
        given, family = name.split(" ", 1)
        display_name = (
            creator_names[index]
            if creator_names is not None
            else f"{family}, {given}"
        )
        creators.append({
            "name": display_name, "givenName": given,
            "familyName": family, "nameType": "Personal",
        })
    body = json.dumps({"data": {
        "id": doi,
        "type": "dois",
        "attributes": {
            "doi": doi,
            "publisher": "arXiv",
            "url": "https://arxiv.org/abs/2501.01234",
            "types": {"resourceTypeGeneral": "Preprint"},
            "titles": [{"title": "Example Study"}],
            "creators": creators,
        },
    }})
    return _resolution(
        via="openalex_search", resolution_basis="metadata_search",
        identity={"scheme": "doi", "value": doi, "is_strong": True, "class_": "global"},
        identity_state="resolved_strong_discovered",
        matched_author_records=author_records,
        selected_metadata_receipt=receipt,
        attempts=[{
            "via": "identifier_validation:datacite", "status": "resolved",
            "identifier_type": "doi", "identifier_value": doi,
            "_datacite_native_doi_proof": {
                "version": 1, "requested_doi": doi,
                "request_url": _native_doi_request_url(doi),
                "http_status": 200, "response_body": body,
                "response_sha256": sha256(body.encode("utf-8")).hexdigest(),
            },
        }],
    )


def _selected_arxiv_resolution(author_names):
    identity = {"scheme": "arxiv_id", "value": "2102.01234"}
    records = [{"name": name} for name in author_names]
    receipt = _selected_metadata_receipt(
        author_records=records, source_count=len(records),
        retained_indexes=range(len(records)),
    )
    receipt.update(
        provider="arxiv", record_identity=identity,
        selected_identifiers=[
            identity, {"scheme": "url", "value": "https://arxiv.org/abs/2102.01234v2"},
        ],
    )
    receipt["author_projection"]["source_field"] = "atom:author"
    return _resolution(
        via="arxiv_search", resolution_basis="metadata_search",
        identity={**identity, "is_strong": True, "class_": "global"},
        matched_year=2021,
        matched_author_records=records, selected_metadata_receipt=receipt,
    )


def _semantic_scholar_discovery_resolution(monkeypatch, reference, indexed_author):
    doi = "10.1000/semantic-scholar-receipt-example"
    record = {
        "title": reference["title"],
        "year": reference["year"],
        "authors": [{"name": indexed_author}],
        "externalIds": {"DOI": doi},
    }
    monkeypatch.setattr(semantic_scholar, "_headers", lambda _resolve_mod: {"x-api-key": "test"})
    monkeypatch.setattr(service, "_get", lambda *_args, **_kwargs: (200, json.dumps({"data": [record]})))

    discovered = semantic_scholar.discover(reference)
    assert discovered is not None
    assert discovered["status"] == "resolved"
    return {
        **discovered,
        "identity": {
            "scheme": "doi", "value": doi, "is_strong": True, "class_": "global",
        },
        "identity_state": "resolved_strong_discovered",
        "evidence_profile": {
            "bibliographic_adjudication": {
                "identity_status": "identified", "refutations": [],
            },
        },
    }


@pytest.mark.parametrize(
    ("indexed_author", "expected_status", "expected_reason"),
    [
        ("Sungroh Yoon", "match", "authors_declared_lists_match"),
        (
            "Sung-Hoon Yoon",
            "unverified",
            "semantic_scholar_byline_discrepancy_unconfirmed",
        ),
    ],
)
def test_semantic_scholar_discovery_receipt_reaches_author_reconciliation(
    monkeypatch, indexed_author, expected_status, expected_reason,
):
    title = "Synthetic Conference Paper"
    reference = {
        "title": title,
        "authors": ["Sungroh Yoon"],
        "year": 2022,
        "raw_entry": (
            "@inproceedings{fixture, title={Synthetic Conference Paper}, "
            "author={Sungroh Yoon}, year={2022}, "
            "doi={10.1000/semantic-scholar-receipt-example}}"
        ),
        "source_type": "article",
    }
    resolution = _semantic_scholar_discovery_resolution(
        monkeypatch, reference, indexed_author,
    )

    receipt = resolution["selected_metadata_receipt"]
    assert resolution["via"] == "semantic_scholar_search"
    assert receipt["provider"] == "semantic_scholar"
    assert selected_metadata_receipt_matches(resolution) == receipt
    assert selected_metadata_receipt_matches({
        **resolution, "via": "semantic_scholar_search_unrelated",
    }) is None

    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["fields"]["title"]["status"] == "match"
    author_field = result["fields"]["authors"]
    assert author_field["status"] == expected_status
    assert author_field["reason"] == expected_reason
    assert author_field["provenance"]["provider"] == "semantic_scholar"
    repaired_resolution = {
        **resolution,
        "via": "fetch_repair:ss-fixture",
        "evidence_profile": {
            **resolution["evidence_profile"],
            "fetch_repair": {"original_via": "semantic_scholar_search"},
        },
    }
    assert selected_metadata_receipt_matches(repaired_resolution) == receipt
    repaired_author_field = reconcile_bibliographic_metadata(
        reference, repaired_resolution,
    )["fields"]["authors"]
    assert repaired_author_field["status"] == expected_status
    assert repaired_author_field["reason"] == expected_reason


def test_semantic_scholar_doi_enrichment_keeps_existing_byline_mismatch_assessment():
    doi = "10.1000/semantic-scholar-receipt-example"
    title = "Synthetic Conference Paper"
    reference = {
        "title": title,
        "authors": ["Sungroh Yoon"],
        "year": 2022,
        "raw_entry": (
            "@inproceedings{fixture, title={Synthetic Conference Paper}, "
            "author={Sungroh Yoon}, year={2022}, "
            "doi={10.1000/semantic-scholar-receipt-example}}"
        ),
        "source_type": "article",
    }
    enriched = semantic_scholar._enrichment_result(service, {
        "title": title,
        "year": 2022,
        "authors": [{"name": "Sung-Hoon Yoon"}],
        "externalIds": {"DOI": doi},
    })
    resolution = {
        **enriched,
        "identity": {
            "scheme": "doi", "value": doi, "is_strong": True, "class_": "global",
        },
        "identity_state": "resolved_strong_declared",
        "evidence_profile": {
            "bibliographic_adjudication": {
                "identity_status": "identified", "refutations": [],
            },
        },
    }

    assert resolution["via"] == "semantic_scholar"
    assert selected_metadata_receipt_matches(resolution) == resolution["selected_metadata_receipt"]
    author_field = reconcile_bibliographic_metadata(reference, resolution)["fields"]["authors"]
    assert author_field["status"] == "mismatch"
    assert author_field["reason"] == "authors_mismatch"


def _conference_citation(names, year, venue="ICLR"):
    return {
        "title": "Example Study", "venue": venue, "year": year, "authors": names,
        "raw_entry": (
            f"@inproceedings{{fixture, title={{Example Study}}, booktitle={{{venue}}}, "
            f"year={{{year}}}, author={{{' and '.join(names)}}}}}"
        ),
    }


def test_arxiv_byline_discrepancy_requires_full_disjoint_source_lists():
    selected = _selected_arxiv_resolution(["Dana Stone", "Thomas Nguyen", "Emma Blake"])
    citation = _conference_citation(["Carol Bishop", "Annette V. Shaw", "Gwendolyn Moss"], 2022)
    result = reconcile_bibliographic_metadata(citation, selected)
    assert result["source_identity"] == "identified"
    field = result["fields"]["authors"]
    assert field["status"] == "mismatch"
    assert field["provenance"]["provider"] == "arxiv"
    assert field["provenance"]["record_value"] == "2102.01234"

    for alternate in (
        _conference_citation(["Dana Stone", "Annette Shaw", "Gwendolyn Moss"], 2022),
        _conference_citation(["Annette V. Shaw", "Gwendolyn Moss"], 2022),
        _conference_citation(["Carol Bishop", "Annette Shaw V.", "Gwendolyn Moss"], 2022),
        {**citation, "arxiv": "2102.01234v1"},
        {
            **citation,
            "raw_entry": citation["raw_entry"].replace(
                "booktitle={ICLR}", "journal={arXiv preprint arXiv:2102.01234v1}",
            ),
        },
        {**citation, "authors": ["Unreliable Parse", "Conflicting Parse"]},
    ):
        assert reconcile_bibliographic_metadata(alternate, selected)["fields"]["authors"]["status"] == "unverified"
    stale = copy.deepcopy(selected)
    stale["selected_metadata_receipt"]["record_identity"]["value"] = "2102.00001"
    assert reconcile_bibliographic_metadata(citation, stale)["fields"]["authors"]["status"] == "unverified"
    for incomplete in (
        ["Dana Stone et al.", "Thomas Nguyen", "Emma Blake"],
        ["Anonymous Authors", "Thomas Nguyen", "Emma Blake"],
    ):
        resolution = _selected_arxiv_resolution(incomplete)
        assert reconcile_bibliographic_metadata(citation, resolution)["fields"]["authors"]["status"] == "unverified"


def _official_iclr_note(names, *, note_id="forum_ABCDE", year=2022):
    return {
        "via": "openreview_search", "status": "resolved",
        "matched_title": "Example Study",
        "metadata_match": {"matched_year": year, "matched_venue": f"ICLR {year} Poster"},
        "fulltext_links": [{
            "url": f"https://openreview.net/forum?id={note_id}",
            "identity_context": {
                "provider": "openreview_search", "canonical_host": True, "year": year,
                "title": "Example Study", "authors": names,
                "identifiers": {"openreview_id": note_id},
                "official_document_relation": "official_accepted_conference_edition",
                "canonical_url": f"https://openreview.net/forum?id={note_id}",
            },
        }],
    }


def test_iclr_edition_year_is_compared_with_the_cited_conference_year():
    names = ["Dana Stone", "Thomas Nguyen", "Emma Blake"]
    selected = _selected_arxiv_resolution(names)
    selected["attempts"] = [_official_iclr_note(names)]
    citation = _conference_citation(names, 2034, "International Conference on Learning Representations")
    result = reconcile_bibliographic_metadata(citation, selected)
    assert result["source_identity"] == "identified"
    assert result["fields"]["year"] == {
        "status": "mismatch", "cited": "2034", "observed": "2022",
        "reason": "qualified_year_mismatch",
        "provenance": {
            "provider": "openreview_search", "record_scheme": "openreview_id",
            "record_value": "forum_ABCDE", "metadata_field": "official_accepted_conference_edition",
        },
    }
    assert selected["matched_year"] == 2021
    genuine = reconcile_bibliographic_metadata(_conference_citation(names, 2022), selected)
    assert genuine["fields"]["year"]["status"] == "match"
    for alternate in (
        _conference_citation(names, 2034, "ICLR Workshop"),
        _conference_citation(names[:-1], 2034),
        _conference_citation(["D. Stone", "T. Nguyen", "E. Blake"], 2034),
        {**citation, "year": 2033},
    ):
        assert reconcile_bibliographic_metadata(alternate, selected)["fields"]["year"]["status"] == "unverified"


@pytest.mark.parametrize("scenario", ["edition_year", "disjoint_byline", "partial_byline"])
def test_proceedings_warnings_survive_native_bibtex_rendering(tmp_path, scenario):
    names = ["Dana Stone", "Thomas Nguyen", "Emma Blake"]
    cited = {
        "edition_year": names,
        "disjoint_byline": ["Carol Bishop", "Annette V. Shaw", "Gwendolyn Moss"],
        "partial_byline": ["Carol Bishop", "Annette V. Shaw", "et al."],
    }[scenario]
    original = _conference_citation(cited, 2034)
    tex = tmp_path / "fixture.tex"
    tex.write_text(
        "\\begin{document}\nAn example \\cite{fixture}.\n"
        "\\bibliography{fixture}\n\\end{document}\n", encoding="utf-8",
    )
    tex.with_suffix(".bib").write_text(original["raw_entry"], encoding="utf-8")
    parsed, _ = parse(str(tex), window=1, citations_mode="numeric")
    ref, = parsed["references"]
    assert ref["authors"] == cited
    assert not ref["raw_entry"].startswith("@")

    selected = _selected_arxiv_resolution(names)
    if scenario == "partial_byline":
        field = reconcile_bibliographic_metadata(ref, selected)["fields"]["authors"]
        assert field["status"] == "unverified"
        assert field["reason"] == "author_list_partial"
        return
    if scenario == "edition_year":
        selected["attempts"] = [_official_iclr_note(names)]
        field, provider, reason = "year", "openreview_search", "qualified_year_mismatch"
    else:
        field, provider, reason = "authors", "arxiv", "authors_mismatch"
    result = reconcile_bibliographic_metadata(ref, selected)
    assert result["source_identity"] == "identified"
    assert result["fields"][field]["status"] == "mismatch"
    assert result["fields"][field]["reason"] == reason
    assert result["fields"][field]["provenance"]["provider"] == provider

    unproved = {key: value for key, value in ref.items() if key != "bibliographic_parse"}
    assert reconcile_bibliographic_metadata(unproved, selected)["fields"][field]["status"] == "unverified"


@pytest.mark.parametrize("failure", [
    "no_certificate", "other_id", "other_byline", "ambiguous_edition",
    "other_attempt_title", "other_attempt_year", "conflicting_sibling",
])
def test_iclr_edition_year_requires_bound_unambiguous_same_work(failure):
    names = ["Dana Stone", "Thomas Nguyen", "Emma Blake"]
    selected = _selected_arxiv_resolution(names)
    note = _official_iclr_note(names)
    selected["attempts"] = [note]
    link = note["fulltext_links"][0]
    if failure == "no_certificate":
        del link["identity_context"]["official_document_relation"]
    elif failure == "other_id":
        link["url"] = "https://openreview.net/forum?id=other"
    elif failure == "other_byline":
        link["identity_context"]["authors"] = names[:-1]
    elif failure == "ambiguous_edition":
        selected["attempts"].append(_official_iclr_note(names, note_id="other", year=2023))
    elif failure == "other_attempt_title":
        note["matched_title"] = "Another Study"
    elif failure == "other_attempt_year":
        note["metadata_match"]["matched_year"] = 2034
    else:
        sibling = copy.deepcopy(link)
        sibling["url"] = sibling["url"].replace("/forum?", "/pdf?")
        sibling["identity_context"]["canonical_url"] = sibling["url"]
        sibling["identity_context"]["year"] = 2023
        note["fulltext_links"].append(sibling)
    result = reconcile_bibliographic_metadata(_conference_citation(names, 2034), selected)
    assert result["fields"]["year"]["status"] == "unverified"


def _validated_translation_assessment(cited_title, selected_title):
    method = title_language._policy()
    cited = {
        "title": cited_title, "language": "en", "candidate_language": "en",
        "confidence": 0.99, "runner_up_confidence": 0.01, "reason": "detected",
    }
    records = [{
        "title": selected_title, "language": "es", "candidate_language": "es",
        "confidence": 0.99, "runner_up_confidence": 0.01, "reason": "detected",
        "origin": "canonical", "provider": None,
        "provider_record_id": None, "source_field": None,
    }]
    value = {
        "version": 1,
        "kind": "probable_translation",
        "reason": "different_title_languages",
        "input_sha256": title_language._input_sha256(method, cited_title, records),
        "method": method,
        "cited": cited,
        "records": records,
    }
    return title_language.normalize_title_discrepancy(value)


@pytest.mark.parametrize("provider", ["crossref", "openalex"])
def test_complete_disjoint_bibtex_byline_warns_without_changing_identity(provider):
    doi = "10.1234/example" if provider == "crossref" else "10.48550/arxiv.2501.01234"
    cited = ["Kara White", "Ramon Diaz"]
    published = ["William White", "Robert Evans", "Elena Stone"]
    records = [{"name": name} for name in published]

    def cite(names, *, title="Example Study"):
        doi_field = f", doi={{{doi}}}" if provider == "crossref" else ""
        return {
            "authors": names,
            "title": title,
            "raw_entry": (
                f"@inproceedings{{fixture, title={{{title}}}, booktitle={{Example Conference}}, "
                f"year={{2025}}, author={{{' and '.join(names)}}}{doi_field}}}"
            ),
            **({"doi": doi} if provider == "crossref" else {}),
        }

    receipt = _selected_metadata_receipt(
        author_records=records, source_count=len(records), retained_indexes=[0, 1, 2],
    )
    resolution = _resolution(
        matched_author_records=records,
        selected_metadata_receipt=receipt,
    )
    if provider == "openalex":
        resolution = _openalex_resolution_with_datacite_proof(doi, records)

    reference = cite(cited)
    original = copy.deepcopy(resolution)
    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["source_identity"] == "identified"
    assert result["status"] == "METADATA_DISCREPANCY"
    assert result["fields"]["authors"]["status"] == "mismatch"
    assert result["fields"]["authors"]["reason"] == "authors_mismatch"
    assert result["fields"]["authors"]["provenance"]["provider"] == provider
    assert result["fields"]["authors"]["provenance"]["record_value"] == doi
    assert resolution == original

    for alternate in (
        cite(["William White", "Robert Evans"]),
        cite(["Bill White", "Bob Evans"]),
        cite(["W. White", "Ramon Diaz"]),
        cite(["White William", "Ramon Diaz"]),
        cite(["Kara White", "et al."]),
        cite(cited, title="A Different Study"),
        {**reference, "authors": ["Mistaken Parser", "Other Person"]},
    ):
        assert reconcile_bibliographic_metadata(alternate, resolution)["fields"]["authors"]["status"] == "unverified"

    if provider == "crossref":
        unbound = {
            **reference,
            "raw_entry": reference["raw_entry"].replace(doi, "10.1234/other"),
        }
        assert reconcile_bibliographic_metadata(unbound, resolution)["fields"]["authors"]["status"] == "unverified"
        erratum = {
            **reference,
            "raw_entry": reference["raw_entry"].replace(
                f"doi={{{doi}}}", f"note={{Erratum of DOI {doi}}}",
            ),
        }
        assert reconcile_bibliographic_metadata(erratum, resolution)["fields"]["authors"]["status"] == "unverified"
    else:
        no_proof = {**resolution, "attempts": []}
        assert reconcile_bibliographic_metadata(reference, no_proof)["fields"]["authors"]["status"] == "unverified"
        stale = copy.deepcopy(resolution)
        stale["attempts"][0]["_datacite_native_doi_proof"]["response_sha256"] = "0" * 64
        assert reconcile_bibliographic_metadata(reference, stale)["fields"]["authors"]["status"] == "unverified"
        versioned = {
            **reference,
            "raw_entry": reference["raw_entry"][:-1] + ", version={1}}",
        }
        assert reconcile_bibliographic_metadata(versioned, resolution)["fields"]["authors"]["status"] == "unverified"


@pytest.mark.parametrize(
    ("cited_authors", "selected_authors"),
    [
        (["William White", "Robert Evans"], ["W. White Jr.", "R. Evans Jr.", "Elena Stone"]),
        (["William White", "Robert Evans"], ["William White Jr.", "Robert Evans Jr.", "Elena Stone"]),
        (["William White", "Robert Evans"], ["William White II", "Robert Evans II", "Elena Stone"]),
        (["William White", "Robert Evans"], ["W. White", "R. Evans", "Elena Stone"]),
        (["Bill DeMarco", "Bob Evans"], ["William De Marco", "Robert Evans", "Elena Stone"]),
        (["Bill V. Blake", "Mary Sanchez"], ["William Victor Blake", "Dana Stone", "Paul Holmes"]),
        (["De Marco, Bill", "Bob Evans"], ["William DeMarco", "Robert Evans", "Elena Stone"]),
        (["Binh Nguyen", "Ramon Diaz"], ["Nguyen Thanh B.", "Robert Evans", "Elena Stone"]),
    ],
)
def test_plausible_author_name_variants_remain_unverified(cited_authors, selected_authors):
    doi = "10.1234/example"
    records = [{"name": name} for name in selected_authors]
    resolution = _resolution(
        matched_author_records=records,
        selected_metadata_receipt=_selected_metadata_receipt(
            author_records=records, source_count=len(records), retained_indexes=[0, 1, 2],
        ),
    )
    reference = {
        "title": "Example Study",
        "authors": cited_authors,
        "doi": doi,
        "raw_entry": (
            "@inproceedings{fixture, title={Example Study}, booktitle={Example Conference}, "
            f"year={{2025}}, author={{{' and '.join(cited_authors)}}}, doi={{{doi}}}}}"
        ),
    }

    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_count_difference"


def test_datacite_creator_display_name_must_match_structured_name():
    doi = "10.48550/arxiv.2501.01234"
    records = [{"name": name} for name in ("William White", "Robert Evans", "Elena Stone")]
    resolution = _openalex_resolution_with_datacite_proof(
        doi, records, creator_names=["Diaz, Ramon", "Evans, Robert", "Stone, Elena"],
    )
    reference = {
        "title": "Example Study",
        "authors": ["Kara White", "Ramon Diaz"],
        "raw_entry": (
            "@inproceedings{fixture, title={Example Study}, booktitle={Example Conference}, "
            "year={2025}, author={Kara White and Ramon Diaz}}"
        ),
    }

    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_count_difference"


def test_coherent_selected_metadata_compares_normalized_fields_and_preserves_display():
    reference = {
        "title": "Example Study",
        "authors": ["J. García", "Anne M. Doe"],
        "year": 2021,
        "doi": "https://doi.org/10.1234/Example",
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Journal of Examples"},
            {"kind": "volume", "normalized_value": "9"},
            {"kind": "issue", "normalized_value": "2"},
            {"kind": "article_page_range", "normalized_value": "11-18"},
        ],
    }
    resolution = _resolution(
        matched_author_records=[{"name": "J Garcia"}, {"name": "Anne M Doe"}],
        selected_metadata_receipt=_selected_metadata_receipt(
            author_records=[{"name": "J Garcia"}, {"name": "Anne M Doe"}],
            source_count=2,
            retained_indexes=[0, 1],
        ),
        matched_year="2021", matched_venue="Journal of Examples",
        matched_volume="9", matched_issue="2", matched_page="11-18",
    )

    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["status"] == "CONSISTENT"
    assert result["complete"] is True
    assert result["fields"]["authors"]["cited"] == "J. García; Anne M. Doe"
    assert result["fields"]["authors"]["observed"] == "J Garcia; Anne M Doe"
    assert result["fields"]["doi"]["status"] == "match"
    assert result["fields"]["pages"]["status"] == "match"
    assert result["source_identity"] == "identified"
    assert result["source_identity_state"] == "resolved_strong_declared"
    assert result["resolution_basis"] == "doi"
    assert result["fields"]["authors"]["provenance"]["metadata_field"] == "author"
    assert result["fields"]["doi"]["provenance"]["metadata_field"] == "identity.value"
    assert set(result) == {
        "version", "status", "source_identity", "source_identity_state",
        "resolution_basis", "complete", "fields",
    }
    assert set(result["fields"]["title"]) == {
        "cited", "observed", "status", "reason", "provenance",
    }
    assert set(result["fields"]["title"]["provenance"]) == {
        "provider", "record_scheme", "record_value", "metadata_field",
    }


@pytest.mark.parametrize(("cited", "observed", "expected"), [
    ("Timothy M. Hospedales", "Timothy Hospedales", True),
    ("Timothy Hospedales", "Timothy M Hospedales", True),
    ("Hospedales, Timothy M.", {"given": "Timothy", "family": "Hospedales"}, True),
    ("Timothy M. van Dijk", "Timothy van Dijk", True),
    ("Timothy M. P. Hospedales", "Timothy P. Hospedales", True),
    ("Timothy M. P. Hospedales", "Timothy M. Hospedales", True),
    ("Timothy M. P. Hospedales", "Timothy R. Hospedales", False),
    ("Timothy M. Hospedales", "Timothy P. Hospedales", False),
    ("Timothy Michael Hospedales", "Timothy Hospedales", None),
    ("Timothy M. P. Hospedales", "Timothy Hospedales", None),
    ("T. M. Hospedales", "T. Hospedales", None),
    ("Timothy M2 Hospedales", "Timothy Hospedales", None),
    ({"given": "Timothy M.", "family": "Hospedales", "suffix": "Jr"}, "Timothy Hospedales", None),
])
def test_individual_middle_initial_omission_comparison(cited, observed, expected):
    assert _author_name_equivalent(cited, observed) is expected


@pytest.mark.parametrize(("cited", "observed", "expected"), [
    (["Timothy M. Hospedales", "Ana Mora"], ["Timothy Hospedales", "Ana Mora"], "match"),
    (["Timothy M. Hospedales", "Ana Mora"], ["Timothy Hospedales", "Bea Mora"], "mismatch"),
    (["Timothy M. van Dijk"], ["Timothy van Dijk"], "match"),
    (["Timothy M. Hospedales", "Timothy P. Hospedales"], ["Timothy Hospedales"] * 2, "unverified"),
])
def test_middle_initial_omission_keeps_author_and_other_metadata_comparisons_independent(
    cited, observed, expected,
):
    records = [{"name": name} for name in observed]
    receipt = _selected_metadata_receipt(
        author_records=records, source_count=len(records), retained_indexes=list(range(len(records))),
    )
    native = _resolution(matched_year=2024, matched_author_records=records, selected_metadata_receipt=receipt)
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": cited, "year": 2023}, native,
    )

    assert result["fields"]["authors"]["status"] == expected
    year = result["fields"]["year"]
    assert (year["cited"], year["observed"]) == ("2023", "2024")
    assert year["status"] != "match"


def _parsed_bibtex_reference(tmp_path, author_field):
    tex = tmp_path / "citation.tex"
    tex.write_text(
        "\\begin{document}\nSee \\cite{study}.\n\\bibliography{citation}\n\\end{document}\n",
        encoding="utf-8",
    )
    tex.with_suffix(".bib").write_text(
        f"@inproceedings{{study, author={{{author_field}}}, title={{Example Study}}, "
        "booktitle={ConfX}, year={2023}, doi={10.1234/example}}",
        encoding="utf-8",
    )
    parsed, _ = parse(str(tex), window=1, citations_mode="numeric")
    reference, = parsed["references"]
    assert not reference.get("authors")
    reference["first_author"] = author_field.split(" and ", maxsplit=1)[0]
    return reference


@pytest.mark.parametrize(("author_field", "observed", "status", "reason"), [
    (
        "Ada M. Sol and Bora Iman", ["Ada Sol", "Bora Iman"],
        "match", "authors_middle_initial_omission_match",
    ),
    (
        "Ada M. Sol and Bora Iman", ["Ada Sol", "Nia Rao"],
        "mismatch", "authors_mismatch",
    ),
    (
        "Amelia Noor Patel and Bora Iman", ["Noor Patel", "Bora Iman"],
        "unverified", "author_name_comparison_unavailable",
    ),
])
def test_valid_literal_cited_byline_supplies_full_author_scope(
    tmp_path, author_field, observed, status, reason,
):
    reference = _parsed_bibtex_reference(tmp_path, author_field)
    records = [{"name": name} for name in observed]
    result = reconcile_bibliographic_metadata(
        reference,
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=len(records),
                retained_indexes=list(range(len(records))),
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == status
    assert result["fields"]["authors"]["reason"] == reason


@pytest.mark.parametrize("invalid_proof", [
    "malformed_field_span", "conflict", "prefix_short", "prefix_long",
    "raw_entry_changed", "et_al",
])
def test_unvalidated_literal_cited_byline_stays_first_author_only(tmp_path, invalid_proof):
    author_field = (
        "Ada Sol and others" if invalid_proof == "et_al"
        else "Ada M. Sol and Bora Iman" if invalid_proof in {"prefix_short", "prefix_long"}
        else "Ada Sol and Bora Iman"
    )
    reference = _parsed_bibtex_reference(tmp_path, author_field)
    if invalid_proof == "malformed_field_span":
        reference["bibliographic_parse"]["fields"]["title"]["spans"][0]["raw_value"] = "Different Study"
    elif invalid_proof == "conflict":
        reference["bibliographic_parse"]["conflicts"] = [{"field": "authors", "reason": "ambiguous"}]
    elif invalid_proof in {"prefix_short", "prefix_long"}:
        raw = reference["raw_entry"]
        cited_byline = reference["bibliographic_parse"]["cited_byline"]
        end = (
            raw.index(". ") if invalid_proof == "prefix_short"
            else raw.index(". ", cited_byline["end"] + 2)
        )
        cited_byline["end"] = end
        cited_byline["value"] = raw[:end]
        assert validate_parse(reference["bibliographic_parse"], raw)
    elif invalid_proof == "raw_entry_changed":
        reference["raw_entry"] = reference["raw_entry"].replace("Ada Sol", "Ava Sol", 1)
    records = [{"name": "Ada Sol"}, {"name": "Bora Iman"}]
    result = reconcile_bibliographic_metadata(
        reference,
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records, source_count=2, retained_indexes=[0, 1],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_scope_unqualified"


@pytest.mark.parametrize(("cited_author", "observed_author"), [
    ("Amelia Noor Patel", {"name": "Noor Patel"}),
    ("Noor Patel", {"name": "Amelia Noor Patel"}),
    ("Lin Wei", {"name": "Wei Lin", "given": "Wei", "family": "Lin"}),
    ("Wei Lin", {"name": "Lin Wei", "given": "Lin", "family": "Wei"}),
])
def test_plausible_full_name_variants_remain_unverified(cited_author, observed_author):
    records = [observed_author]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": [cited_author]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records, source_count=1, retained_indexes=[0],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_name_comparison_unavailable"


@pytest.mark.parametrize("cited, observed", [
    (["Amelia Noor Patel", "Jane Doe"], ["Noor Patel", "Jill Roe"]),
    (["Mira Noor Patel"], ["Eli Noor Patel"]),
    (["Jane Smith"], ["John Smith"]),
    (
        [{
            "name": "Amelia Noor Patel Jr",
            "given": "Amelia Noor",
            "family": "Patel",
            "suffix": "Jr",
        }],
        ["Noor Patel"],
    ),
    (["Franz Weiß"], ["Franz Wei"]),
])
def test_definite_author_difference_is_not_hidden_by_name_variants(cited, observed):
    records = [{"name": name} for name in observed]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": cited},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=len(records),
                retained_indexes=list(range(len(records))),
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "mismatch"
    assert result["fields"]["authors"]["reason"] == "authors_mismatch"


def _single_character_author_typo_case(
    cited_parts,
    observed_parts,
    *,
    profile_year="2023",
    profile_year_match=True,
    cited_year="2023",
    matched_year=None,
    title="Example Study",
    matched_title="Example Study",
    citation_doi="10.1234/example",
    selected_doi="10.1234/example",
    work_type="proceedings-article",
    identity_status="identified",
    refutations=(),
    check_status="complete",
    source_count=None,
    retained_indexes=None,
    version=None,
):
    def record(parts):
        if isinstance(parts, dict):
            return parts
        given, family = parts
        return {"name": f"{given} {family}", "given": given, "family": family}

    cited = [record(parts) for parts in cited_parts]
    observed = [record(parts) for parts in observed_parts]
    resolution_fields = {
        "matched_author_records": observed,
        "matched_title": matched_title,
        "work_type": work_type,
        "identity": {
            "scheme": "doi", "value": selected_doi,
            "is_strong": True, "class_": "global",
        },
        "evidence_profile": {
            "bibliographic_adjudication": {
                "identity_status": identity_status,
                "refutations": list(refutations),
                "outcome": identity_status,
                "check_status": check_status,
            },
            "metadata_match": {
                "matched_year": profile_year,
                "year_match": profile_year_match,
            },
        },
    }
    if matched_year is not None:
        resolution_fields["matched_year"] = matched_year
    total = len(observed) if source_count is None else source_count
    indexes = list(range(len(observed))) if retained_indexes is None else retained_indexes
    receipt = _selected_metadata_receipt(
        author_records=observed, source_count=total, retained_indexes=indexes,
        selected_title=matched_title,
    )
    resolution_fields["selected_metadata_receipt"] = receipt
    reference = {"title": title, "authors": cited, "year": cited_year, "doi": citation_doi}
    if version is not None:
        reference["version"] = version
    return reference, _resolution(**resolution_fields)


@pytest.mark.parametrize(
    ("cited_first", "observed_first"),
    [
        (("Kui", "Ren"), ("Kui", "Rent")),
        (("Kui", "Rent"), ("Kui", "Ren")),
        (("Kui", "Lee"), ("Kui", "Leh")),
        (("Kue", "Ren"), ("Kui", "Ren")),
        (("Kuii", "Ren"), ("Kui", "Ren")),
    ],
)
def test_one_character_author_name_difference_stays_unverified_with_visible_values(
    cited_first, observed_first,
):
    coauthor = ("Alice", "Cooper")
    reference, resolution = _single_character_author_typo_case(
        [cited_first, coauthor], [observed_first, coauthor],
    )

    field = reconcile_bibliographic_metadata(reference, resolution)["fields"]["authors"]

    assert field["status"] == "unverified"
    assert field["reason"] == "authors_possible_single_character_typo"
    assert field["cited"] == f"{cited_first[0]} {cited_first[1]}; Alice Cooper"
    assert field["observed"] == f"{observed_first[0]} {observed_first[1]}; Alice Cooper"


@pytest.mark.parametrize(
    ("case_overrides", "expected_status", "expected_reason"),
    [
        ({"observed_parts": [("Kui", "Reent"), ("Alice", "Stone")]}, "mismatch", "authors_mismatch"),
        ({"observed_parts": [("Alice", "Stone"), ("Kui", "Rent")]}, "mismatch", "authors_mismatch"),
        ({"profile_year": None, "profile_year_match": None}, "mismatch", "authors_mismatch"),
        ({"profile_year": "2022", "profile_year_match": False}, "mismatch", "authors_mismatch"),
        ({"matched_year": "2022"}, "mismatch", "authors_mismatch"),
        ({"title": "Different Study", "matched_title": "Example Study"}, "unverified", "selected_work_not_independently_confirmed"),
        ({"citation_doi": "10.1234/other"}, "mismatch", "authors_mismatch"),
        ({"identity_status": "not_identified"}, "not_assessed", "no_selected_metadata"),
        ({"check_status": "incomplete"}, "mismatch", "authors_mismatch"),
        ({"refutations": [{"kind": "year_mismatch"}]}, "mismatch", "authors_mismatch"),
        ({"source_count": 3, "retained_indexes": [0, 1]}, "unverified", "author_projection_lossy"),
        ({"version": "1"}, "mismatch", "authors_mismatch"),
    ],
)
def test_single_character_author_rule_preserves_existing_gates(
    case_overrides, expected_status, expected_reason,
):
    cited_parts = [("Kui", "Ren"), ("Alice", "Stone")]
    observed_parts = [("Kui", "Rent"), ("Alice", "Stone")]
    cited_parts = case_overrides.get("cited_parts", cited_parts)
    observed_parts = case_overrides.get("observed_parts", observed_parts)
    options = {key: value for key, value in case_overrides.items() if key not in {"cited_parts", "observed_parts"}}
    reference, resolution = _single_character_author_typo_case(
        cited_parts, observed_parts, **options,
    )

    result = reconcile_bibliographic_metadata(reference, resolution)
    field = result["fields"]["authors"]

    assert field["status"] == expected_status
    assert field["reason"] == expected_reason
    if "Different Study" in reference["title"]:
        assert result["fields"]["title"]["status"] == "identity_conflict"


def test_single_character_author_rule_rejects_ambiguous_homonym_pairing():
    reference, resolution = _single_character_author_typo_case(
        [("Jone", "Roe"), ("Jane", "Roe")],
        [("Jane", "Roe"), ("Jane", "Roe")],
    )

    field = reconcile_bibliographic_metadata(reference, resolution)["fields"]["authors"]

    assert field["status"] == "mismatch"
    assert field["reason"] == "authors_mismatch"


def test_single_character_author_rule_rejects_initial_to_fullname_peer_pairing():
    cited_peer = {"name": "A. Smith", "given": "A", "family": "Smith"}
    observed_peer = {"name": "Alice Smith", "given": "Alice", "family": "Smith"}
    reference, resolution = _single_character_author_typo_case(
        [("Kui", "Ren"), cited_peer], [("Kui", "Rent"), observed_peer],
    )

    field = reconcile_bibliographic_metadata(reference, resolution)["fields"]["authors"]

    assert field["status"] == "mismatch"
    assert field["reason"] == "authors_mismatch"


def test_single_character_author_rule_rejects_single_letter_family_names():
    coauthor = ("Alice", "Cooper")
    reference, resolution = _single_character_author_typo_case(
        [("Kui", "R"), coauthor], [("Kui", "S"), coauthor],
    )

    field = reconcile_bibliographic_metadata(reference, resolution)["fields"]["authors"]

    assert field["status"] == "mismatch"
    assert field["reason"] == "authors_mismatch"


@pytest.mark.parametrize(
    ("cited_first", "observed_first", "expected_status"),
    [
        (
            {"name": "K Ren", "given": "K", "family": "Ren"},
            {"name": "M Ren", "given": "M", "family": "Ren"},
            "mismatch",
        ),
        (
            {"name": "Ku-i Ren", "given": "Ku-i", "family": "Ren"},
            {"name": "Kue Ren", "given": "Kue", "family": "Ren"},
            "mismatch",
        ),
        (
            {"name": "Kui Ren Jr", "given": "Kui", "family": "Ren", "suffix": "Jr"},
            {"name": "Kui Rent", "given": "Kui", "family": "Rent"},
            "mismatch",
        ),
        (
            {"name": "Kui de Ren", "given": "Kui", "particle": "de", "family": "Ren"},
            {"name": "Kui de Rent", "given": "Kui", "particle": "de", "family": "Rent"},
            "mismatch",
        ),
    ],
)
def test_single_character_author_rule_does_not_expand_initials_punctuation_or_name_parts(
    cited_first, observed_first, expected_status,
):
    coauthor = ("Alice", "Cooper")
    reference, resolution = _single_character_author_typo_case(
        [cited_first, coauthor], [observed_first, coauthor],
    )

    field = reconcile_bibliographic_metadata(reference, resolution)["fields"]["authors"]

    assert field["status"] == expected_status
    assert field["reason"] != "authors_possible_single_character_typo"


def test_single_character_author_rule_rejects_a_stale_author_receipt():
    reference, resolution = _single_character_author_typo_case(
        [("Kui", "Ren"), ("Alice", "Cooper")],
        [("Kui", "Rent"), ("Alice", "Cooper")],
    )
    resolution["selected_metadata_receipt"]["record_identity"]["value"] = "10.1234/stale"

    field = reconcile_bibliographic_metadata(reference, resolution)["fields"]["authors"]

    assert field["status"] == "unverified"
    assert field["reason"] == "author_projection_receipt_stale"


def test_single_character_author_rule_preserves_first_author_only_scope():
    coauthor = {"name": "Alice Cooper", "given": "Alice", "family": "Cooper"}
    records = [
        {"name": "Kui Rent", "given": "Kui", "family": "Rent"},
        coauthor,
    ]
    resolution = _resolution(
        matched_author_records=records,
        selected_metadata_receipt=_selected_metadata_receipt(
            author_records=records, source_count=2, retained_indexes=[0, 1],
        ),
    )
    resolution["work_type"] = "proceedings-article"
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "first_author": "Kui Ren", "year": "2023", "doi": "10.1234/example"},
        resolution,
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_scope_unqualified"


def test_receipt_provenance_does_not_replace_doi_or_year_origin():
    records = [{"name": "Jane Doe", "given": "Jane", "family": "Doe"}]
    receipt = _selected_metadata_receipt(
        author_records=records,
        source_count=1,
        retained_indexes=[0],
    )
    receipt["provider"] = "europepmc"
    receipt["record_identity"] = {"scheme": "pmid", "value": "12345678"}
    receipt["selected_identifiers"] = [
        {"scheme": "pmid", "value": "12345678"},
        {"scheme": "doi", "value": "10.1234/example"},
    ]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "year": 2021, "doi": "10.1234/example"},
        _resolution(
            via="europepmc",
            matched_author_records=records,
            matched_year="2021",
            selected_metadata_receipt=receipt,
        ),
    )

    expected_identity = {
        "provider": "europepmc",
        "record_scheme": "doi",
        "record_value": "10.1234/example",
    }
    assert {
        key: result["fields"]["year"]["provenance"][key]
        for key in expected_identity
    } == expected_identity
    assert result["fields"]["year"]["provenance"]["metadata_field"] == "matched_year"
    assert {
        key: result["fields"]["doi"]["provenance"][key]
        for key in expected_identity
    } == expected_identity
    assert result["fields"]["doi"]["provenance"]["metadata_field"] == "identity.value"


def test_cited_field_missing_from_selected_record_is_unverified():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe"]},
        _resolution(),
    )

    assert result["status"] == "UNVERIFIED"
    assert result["complete"] is False
    assert result["fields"]["authors"]["observed"] is None
    assert result["fields"]["authors"]["status"] == "unverified"


def test_first_author_only_metadata_cannot_match_a_cited_full_list():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe", "John Roe"]},
        _resolution(matched_authors=["Doe"]),
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_scope_unqualified"


@pytest.mark.parametrize("authors", [None, []])
def test_first_author_only_citation_input_stays_unverified(authors):
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": authors, "first_author": "Jane Doe"},
        _resolution(
            matched_author_records=[{"name": "Jane Doe", "given": "Jane", "family": "Doe"}],
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=[{"name": "Jane Doe", "given": "Jane", "family": "Doe"}],
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_scope_unqualified"


@pytest.mark.parametrize(
    ("cited_name", "observed_name"),
    [
        ("John Smith", "John Smithson"),
        ("Li", "Williams"),
    ],
)
def test_author_name_comparison_requires_matching_family_boundaries(cited_name, observed_name):
    records = [{"name": observed_name}]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": [cited_name]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "mismatch"
    assert result["fields"]["authors"]["reason"] == "authors_mismatch"


def test_unsupported_author_names_remain_unverified():
    records = [{"name": "王伟"}]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["李明"]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_name_comparison_unavailable"


@pytest.mark.parametrize(
    ("cited_name", "observed_record"),
    [
        ("J. Smith", {"name": "John Smith", "given": "John", "family": "Smith"}),
        ("Müller, Jane", {"name": "Jane Muller", "given": "Jane", "family": "Muller"}),
        ("Franz Weiß", {"name": "Franz Weiss", "given": "Franz", "family": "Weiss"}),
        ("Anna GROẞ", {"name": "Anna Gross", "given": "Anna", "family": "Gross"}),
        ("Smith, J.", {"name": "J. Smith", "given": "J.", "family": "Smith"}),
    ],
)
def test_qualified_author_name_variants_remain_comparable(cited_name, observed_record):
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": [cited_name]},
        _resolution(
            matched_author_records=[observed_record],
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=[observed_record],
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "match"
    assert result["fields"]["authors"]["reason"] == "authors_declared_lists_match"


@pytest.mark.parametrize(
    ("cited_name", "observed_record", "expected_status", "expected_reason"),
    [
        ("Jane Doe", {"name": "J. Doe"}, "unverified", "author_name_comparison_unavailable"),
        (
            "J. Doe", {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
            "match", "authors_declared_lists_match",
        ),
        (
            "Jane Doe", {"name": "John Doe", "given": "John", "family": "Doe"},
            "mismatch", "authors_mismatch",
        ),
        (
            "Prashanth L. A.",
            {"name": "L. A. Prashanth", "given": "L. A.", "family": "Prashanth"},
            "unverified", "author_name_comparison_unavailable",
        ),
        (
            "Garcia A. B.",
            {"name": "A. B. Garcia", "given": "A. B.", "family": "Garcia"},
            "unverified", "author_name_comparison_unavailable",
        ),
        (
            "Smith John", {"name": "John Smith", "given": "John", "family": "Smith"},
            "unverified", "author_name_comparison_unavailable",
        ),
        (
            "Prashanth L. B.",
            {"name": "L. A. Prashanth", "given": "L. A.", "family": "Prashanth"},
            "mismatch", "authors_mismatch",
        ),
        (
            "Other L. A.",
            {"name": "L. A. Prashanth", "given": "L. A.", "family": "Prashanth"},
            "mismatch", "authors_mismatch",
        ),
        (
            "Prashanth L.A.",
            {"name": "L. A. Prashanth", "given": "L. A.", "family": "Prashanth"},
            "mismatch", "authors_mismatch",
        ),
        (
            "Prashanth L- A.",
            {"name": "L. A. Prashanth", "given": "L. A.", "family": "Prashanth"},
            "mismatch", "authors_mismatch",
        ),
        (
            "Prashanth L. A.",
            {
                "name": "Prashanth L. A.", "given": "L. A.",
                "family": "Prashanth", "literal": "Prashanth L. A.",
            },
            "mismatch", "authors_mismatch",
        ),
        (
            {"name": "Prashanth L. A.", "role": "editor"},
            {
                "name": "L. A. Prashanth", "given": "L. A.", "family": "Prashanth",
            },
            "mismatch", "authors_mismatch",
        ),
        (
            "Prashanth L. A.",
            {
                "name": "L. A. Prashanth Jr", "given": "L. A.",
                "family": "Prashanth", "suffix": "Jr",
            },
            "mismatch", "authors_mismatch",
        ),
    ],
)
def test_cited_given_name_specificity_is_not_overstated(
    cited_name, observed_record, expected_status, expected_reason,
):
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": [cited_name]},
        _resolution(
            matched_author_records=[observed_record],
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=[observed_record],
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == expected_status
    assert result["fields"]["authors"]["reason"] == expected_reason


def test_first_author_only_native_projection_does_not_confirm_single_cited_author():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["John Smith"]},
        _resolution(
            via="crossref_metadata",
            resolution_basis="metadata_search",
            matched_authors=["Smith"],
            matched_year=2021,
        ),
    )

    author_field = result["fields"]["authors"]
    assert author_field["status"] == "unverified"
    assert author_field["reason"] == "author_list_scope_unqualified"
    assert author_field["provenance"]["provider"] == "crossref_metadata"
    assert author_field["provenance"]["metadata_field"] == "matched_authors"


def test_native_full_author_records_support_full_list_comparison():
    authors = [
        {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
        {"name": "John Roe", "given": "John", "family": "Roe"},
    ]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe", "John Roe"]},
        _resolution(
            via="crossref",
            matched_author_records=authors,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=authors,
                source_count=2,
                retained_indexes=[0, 1],
            ),
        ),
    )

    author_field = result["fields"]["authors"]
    assert author_field["status"] == "match"
    assert author_field["reason"] == "authors_declared_lists_match"
    assert author_field["provenance"]["provider"] == "crossref"
    assert author_field["provenance"]["metadata_field"] == "author"


def test_reordered_declared_author_lists_report_order_discrepancy():
    records = [
        {"name": "John Roe", "given": "John", "family": "Roe"},
        {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
    ]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe", "John Roe"]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=2,
                retained_indexes=[0, 1],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "mismatch"
    assert result["fields"]["authors"]["reason"] == "authors_order_mismatch"


@pytest.mark.parametrize(
    ("changes", "year", "status"),
    [
        ({}, 2021, "match"),
        # The proceedings print the order of the preprint, or yet another one.
        ({"matched_authors": ["Ann Poe", "John Roe", "Jane Doe"]}, 2021, "mismatch"),
        ({"matched_authors": ["John Roe", "Jane Doe", "Ann Poe"]}, 2021, "mismatch"),
        ({"matched_authors": ["Jane Doe", "John Roe"]}, 2021, "mismatch"),
        # Not shown to be the cited work, or its cited edition.
        ({"matched_title": "Example Study Revisited"}, 2021, "mismatch"),
        ({"metadata_match": {"matched_year": 2023}}, 2021, "mismatch"),
        ({"metadata_match": None}, 2021, "mismatch"),
        ({"status": "unverified"}, 2021, "mismatch"),
        ({}, None, "mismatch"),
    ],
)
def test_author_order_printed_by_another_record_is_not_an_error(changes, year, status, **cited):
    records = [{"name": f"{given} {family}", "given": given, "family": family}
               for given, family in (("Jane", "Doe"), ("Ann", "Poe"), ("John", "Roe"))]
    proceedings = {
        "via": "pmlr_search", "status": "resolved", "matched_title": "Example Study",
        "matched_authors": ["Jane Doe", "John Roe", "Ann Poe"], "metadata_match": {"matched_year": 2021},
        "fulltext_links": [{"url": "https://proceedings.mlr.press/v139/doe21a.html"}],
    }
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe", "John Roe", "Ann Poe"], "year": year, **cited},
        _resolution(
            matched_author_records=records, matched_year=2021,
            attempts=[{**proceedings, **changes}],
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records, source_count=3, retained_indexes=[0, 1, 2],
            ),
        ),
    )

    field = result["fields"]["authors"]
    assert field["status"] == status
    if status == "match":
        assert field["reason"] == "authors_order_attested_by_other_record"
        assert field["provenance"]["provider"] == "pmlr_search"
        assert field["provenance"]["record_value"] == "https://proceedings.mlr.press/v139/doe21a.html"
    else:
        assert field["reason"] == "authors_order_mismatch"


@pytest.mark.parametrize("cited", [
    {"doi": "10.1000/example"}, {"raw_entry": "Doe, J. et al. Example Study. arXiv:2101.00001, 2021."},
])
def test_a_cited_identifier_keeps_the_author_order_of_its_own_record(cited):
    test_author_order_printed_by_another_record_is_not_an_error({}, 2021, "mismatch", **cited)


@pytest.mark.parametrize(
    ("cited", "registered", "reason"),
    [
        # Registered alphabetically, with a middle initial the citation omits.
        (["Beck, B. B.", "Unwin, S.", "Travis, D."],
         [("Benjamin B.", "Beck"), ("Dominic A.", "Travis"), ("Steve", "Unwin")], "authors_order_mismatch"),
        # "Travis, D." fits two registered people.
        (["Beck, B. B.", "Travis, D.", "Travis, M."],
         [("Dominic A.", "Travis"), ("Benjamin B.", "Beck"), ("Daniel", "Travis")], "authors_mismatch"),
        # Two cited names fit one registered person.
        (["Travis, D.", "Beck, B. B.", "Travis, D. A."],
         [("Benjamin B.", "Beck"), ("Dominic A.", "Travis"), ("Steve", "Unwin")], "authors_mismatch"),
        (["Beck, B. B.", "Unwin, S.", "Travis, M."],
         [("Benjamin B.", "Beck"), ("Dominic A.", "Travis"), ("Steve", "Unwin")], "authors_mismatch"),
        # No name is confirmed: "the same authors" would say too much.
        (["Travis", "Unwin", "Beck"],
         [("Benjamin B.", "Beck"), ("Dominic A.", "Travis"), ("Steve", "Unwin")], "authors_mismatch"),
        (["Beck, B. B.", "Unwin, S.", "Travers, D."],
         [("Benjamin B.", "Beck"), ("Dominic A.", "Travis"), ("Steve", "Unwin")], "authors_mismatch"),
    ],
)
def test_reordered_authors_with_an_omitted_initial(cited, registered, reason):
    records = [{"name": f"{given} {family}", "given": given, "family": family} for given, family in registered]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": cited},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records, source_count=3, retained_indexes=[0, 1, 2],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "mismatch"
    assert result["fields"]["authors"]["reason"] == reason


def test_different_people_keep_generic_author_mismatch_reason():
    records = [
        {"name": "Jane Smith", "given": "Jane", "family": "Smith"},
        {"name": "John Roe", "given": "John", "family": "Roe"},
    ]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe", "John Roe"]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=2,
                retained_indexes=[0, 1],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "mismatch"
    assert result["fields"]["authors"]["reason"] == "authors_mismatch"


@pytest.mark.parametrize(
    ("records", "source_count", "retained_indexes"),
    [
        ([{"name": "Jane Doe", "given": "Jane", "family": "Doe"}], 2, [1]),
        ([], 1, []),
    ],
)
def test_dropped_source_author_cannot_confirm_the_projected_shorter_list(
    records, source_count, retained_indexes,
):
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe"]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=source_count,
                retained_indexes=retained_indexes,
            ),
        ),
    )

    author_field = result["fields"]["authors"]
    assert author_field["status"] == "unverified"
    assert author_field["reason"] == "author_projection_lossy"


def test_reordered_projection_cannot_confirm_ordered_author_agreement():
    records = [
        {"name": "John Roe", "given": "John", "family": "Roe"},
        {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
    ]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe", "John Roe"]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=2,
                retained_indexes=[1, 0],
            ),
        ),
    )

    author_field = result["fields"]["authors"]
    assert author_field["status"] == "unverified"
    assert author_field["reason"] == "author_projection_order_unpreserved"


def test_same_record_identity_does_not_authorize_changed_author_snapshot():
    receipt_records = [
        {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
    ]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe"]},
        _resolution(
            matched_author_records=[
                {"name": "Jane Roe", "given": "Jane", "family": "Roe"},
            ],
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=receipt_records,
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    author_field = result["fields"]["authors"]
    assert author_field["status"] == "unverified"


@pytest.mark.parametrize(
    "overrides",
    [
        {
            "identity": {
                "scheme": "doi", "value": "10.1234/other",
                "is_strong": True, "class_": "global",
            },
            "identifiers": {"doi": "10.1234/example"},
        },
        {
            "identity": {
                "scheme": "arxiv_id", "value": "2401.00001v2",
                "is_strong": True, "class_": "global",
            },
            "identifiers": {"doi": "10.1234/example"},
        },
        {
            "identity": None,
            "resolved_identifier": None,
            "identifiers": {"doi": "10.1234/example"},
        },
        {
            "via": "googlebooks",
            "selected_metadata_provider": "crossref",
        },
    ],
)
def test_receipt_rejects_unbound_or_conflicting_selected_identity(overrides):
    records = [{"name": "Jane Doe", "given": "Jane", "family": "Doe"}]
    resolution = _resolution(
        matched_author_records=records,
        selected_metadata_receipt=_selected_metadata_receipt(
            author_records=records,
            source_count=1,
            retained_indexes=[0],
        ),
    )
    resolution.update(overrides)

    assert selected_metadata_receipt_matches(resolution) is None


def test_receipt_derived_author_quality_separates_losslessness_from_order():
    records = [
        {"name": "John Roe", "given": "John", "family": "Roe"},
        {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
    ]
    receipt = _selected_metadata_receipt(
        author_records=records,
        source_count=2,
        retained_indexes=[1, 0],
    )

    projection = validate_selected_metadata_receipt(receipt)["author_projection"]
    assert projection["projection_lossless"] is True
    assert projection["order_preserved"] is False

    receipt["author_projection"]["order_preserved"] = True
    with pytest.raises(ValueError, match="quality contradicts retained indexes"):
        validate_selected_metadata_receipt(receipt)


def test_attested_selected_journal_abbreviation_can_match_primary_venue():
    authors = []
    result = reconcile_bibliographic_metadata(
        {
            "title": "Example Study",
            "journal": "J. Example Studies",
        },
        _resolution(
            matched_venue="Journal of Example Studies",
            matched_journal_abbrev="J. Example Studies",
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=authors,
                source_count=0,
                retained_indexes=[],
                venue_variants=[
                    {
                        "metadata_field": "matched_venue",
                        "source_field": "container-title[0]",
                        "value": "Journal of Example Studies",
                    },
                    {
                        "metadata_field": "matched_journal_abbrev",
                        "source_field": "short-container-title[0]",
                        "value": "J. Example Studies",
                    },
                ],
            ),
        ),
    )

    assert result["fields"]["venue"]["status"] == "match"
    assert result["fields"]["venue"]["observed"] == "J. Example Studies"
    assert result["fields"]["venue"]["provenance"]["metadata_field"] == "short-container-title[0]"


@pytest.mark.parametrize(
    ("citation", "variant_field"),
    [
        ({"journal": "J. Example Studies"}, "matched_booktitle"),
        ({"booktitle": "J. Example Studies"}, "matched_journal_abbrev"),
    ],
)
def test_typed_venue_alias_cannot_cross_between_journal_and_booktitle(citation, variant_field):
    authors = []
    source_field = (
        "short-container-title[0]"
        if variant_field == "matched_journal_abbrev"
        else "event.name"
    )
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", **citation},
        _resolution(
            **{variant_field: "J. Example Studies"},
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=authors,
                source_count=0,
                retained_indexes=[],
                venue_variants=[{
                    "metadata_field": variant_field,
                    "source_field": source_field,
                    "value": "J. Example Studies",
                }],
            ),
        ),
    )

    assert result["fields"]["venue"]["status"] == "unverified"
    assert result["fields"]["venue"]["reason"] == "venue_variant_receipt_stale"


def test_attested_alias_does_not_hide_conflicting_container_coordinate():
    authors = []
    result = reconcile_bibliographic_metadata(
        {
            "title": "Example Study",
            "journal": "J. Example Studies",
            "cited_coordinates": [{
                "kind": "container",
                "normalized_value": "Different Journal",
            }],
        },
        _resolution(
            matched_venue="Journal of Example Studies",
            matched_journal_abbrev="J. Example Studies",
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=authors,
                source_count=0,
                retained_indexes=[],
                venue_variants=[
                    {
                        "metadata_field": "matched_venue",
                        "source_field": "container-title[0]",
                        "value": "Journal of Example Studies",
                    },
                    {
                        "metadata_field": "matched_journal_abbrev",
                        "source_field": "short-container-title[0]",
                        "value": "J. Example Studies",
                    },
                ],
            ),
        ),
    )

    assert result["fields"]["venue"]["status"] == "mismatch"
    assert result["fields"]["venue"]["reason"] == "coordinates_mismatch"


def test_attested_alias_accepts_canonical_and_abbreviated_container_evidence():
    authors = []
    result = reconcile_bibliographic_metadata(
        {
            "title": "Example Study",
            "journal": "J. Example Studies",
            "cited_coordinates": [{
                "kind": "container",
                "normalized_value": "Journal of Example Studies",
            }],
        },
        _resolution(
            matched_venue="Journal of Example Studies",
            matched_journal_abbrev="J. Example Studies",
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=authors,
                source_count=0,
                retained_indexes=[],
                venue_variants=[
                    {
                        "metadata_field": "matched_venue",
                        "source_field": "container-title[0]",
                        "value": "Journal of Example Studies",
                    },
                    {
                        "metadata_field": "matched_journal_abbrev",
                        "source_field": "short-container-title[0]",
                        "value": "J. Example Studies",
                    },
                ],
            ),
        ),
    )

    assert result["fields"]["venue"]["status"] == "match"


def test_standalone_et_al_author_literal_stays_unverified():
    selected = {
        "via": "crossref",
        "matched_title": "Example Study",
        **crossref_metadata._fulltext_meta({
            "DOI": "10.1234/example",
            "title": ["Example Study"],
            "author": [{"literal": "et al."}],
        }),
    }
    meta = result_metadata._meta_subset(selected)
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["et al."]},
        _resolution(
            via=selected["via"],
            matched_author_records=meta["matched_author_records"],
            selected_metadata_receipt=meta["selected_metadata_receipt"],
        ),
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_partial"


@pytest.mark.parametrize(
    ("cited_authors", "selected_authors"),
    [
        (
            ["Jane Doe", "et al."],
            [
                {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
                {"name": "John Roe", "given": "John", "family": "Roe"},
            ],
        ),
        (
            ["Jane Doe", {"name": "et al."}],
            [
                {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
                {"name": "John Roe", "given": "John", "family": "Roe"},
            ],
        ),
        (
            ["Jane Doe", {"name": "The Citation Group", "literal": "et al."}],
            [
                {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
                {"name": "John Roe", "given": "John", "family": "Roe"},
            ],
        ),
        (
            ["Jane Doe", "John Roe"],
            [
                {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
                {"name": "et al."},
            ],
        ),
        (
            ["Jane Doe", "John Roe"],
            [
                {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
                {"name": "The Citation Group", "literal": "et al."},
            ],
        ),
    ],
    ids=("cited-string", "cited-name", "cited-literal", "selected-name", "selected-literal"),
)
def test_et_al_marker_on_either_equal_length_author_list_stays_partial(
    cited_authors, selected_authors,
):
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": cited_authors},
        _resolution(
            matched_author_records=selected_authors,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=selected_authors,
                source_count=2,
                retained_indexes=[0, 1],
            ),
        ),
    )

    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "author_list_partial"


def test_unattested_journal_abbreviation_cannot_match_as_selected_alias():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "journal": "J. Example Studies"},
        _resolution(matched_journal_abbrev="J. Example Studies"),
    )

    assert result["fields"]["venue"]["status"] == "unverified"


def test_unattested_native_author_records_do_not_confirm_a_full_list():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe", "John Roe"]},
        _resolution(matched_author_records=[
            {"name": "Jane Doe", "given": "Jane", "family": "Doe"},
            {"name": "John Roe", "given": "John", "family": "Roe"},
        ]),
    )

    author_field = result["fields"]["authors"]
    assert author_field["status"] == "unverified"
    assert author_field["reason"] == "author_list_scope_unqualified"


@pytest.mark.parametrize(
    ("cited_name", "observed_record"),
    [
        (
            "de Luca, M.",
            {"name": "Mario de Luca", "given": "Mario", "family": "de Luca"},
        ),
        (
            "García Márquez, G.",
            {
                "name": "Gabriel García Márquez",
                "given": "Gabriel",
                "family": "García Márquez",
            },
        ),
    ],
)
def test_compound_native_family_records_match_qualified_cited_names(cited_name, observed_record):
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": [cited_name]},
        _resolution(
            matched_author_records=[observed_record],
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=[observed_record],
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["status"] == "CONSISTENT"
    assert result["fields"]["authors"]["status"] == "match"
    assert result["fields"]["authors"]["reason"] == "authors_declared_lists_match"


def test_assessed_metadata_without_provider_provenance_is_unverified():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study"},
        _resolution(via=None),
    )

    assert result["fields"]["title"]["status"] == "unverified"
    assert result["fields"]["title"]["reason"] == "metadata_provenance_unavailable"












def test_unasserted_author_metadata_does_not_create_a_mismatch():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study"},
        _resolution(matched_authors=["Different Author"]),
    )

    assert result["status"] == "CONSISTENT"
    assert "authors" not in result["fields"]


def test_exact_title_allows_an_author_discrepancy_assessment():
    records = [{"name": "John Roe"}]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe"]},
        _resolution(
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["status"] == "METADATA_DISCREPANCY"
    assert result["fields"]["title"]["status"] == "match"
    assert result["fields"]["authors"]["status"] == "mismatch"


def test_metadata_mismatch_without_independent_title_coherence_is_unverified():
    records = [{"name": "John Roe"}]
    result = reconcile_bibliographic_metadata(
        {"title": "Cited title", "authors": ["Jane Doe"]},
        _resolution(
            matched_title=None,
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=1,
                retained_indexes=[0],
                selected_title=None,
            ),
        ),
    )

    assert result["status"] == "UNVERIFIED"
    assert result["fields"]["title"]["status"] == "unverified"
    assert result["fields"]["authors"]["status"] == "unverified"
    assert result["fields"]["authors"]["reason"] == "selected_work_not_independently_confirmed"


def test_bare_doi_without_selected_metadata_is_not_assessed():
    result = reconcile_bibliographic_metadata(
        {"doi": "10.1234/example"},
        _resolution(matched_title=None),
    )

    assert result["status"] == "NOT_ASSESSED"
    assert result["complete"] is False
    assert result["fields"]["doi"]["status"] == "not_assessed"
    assert result["fields"]["doi"]["observed"] is None


def test_unrelated_title_bound_to_selected_doi_is_identity_conflict():
    result = reconcile_bibliographic_metadata(
        {"title": "A completely unrelated paper", "doi": "10.1234/example"},
        _resolution(matched_title="Different work with a distinct title"),
    )

    assert result["status"] == "IDENTITY_CONFLICT"
    assert result["fields"]["title"]["status"] == "identity_conflict"


def test_fresh_native_title_language_assessment_is_reused_conservatively():
    reference = {
        "title": "A comprehensive analysis of ocean temperature measurements across modern coastal regions",
    }
    resolution = _resolution(
        title_flag="warn",
        matched_title="Un análisis exhaustivo de mediciones de temperatura oceánica en regiones costeras modernas",
    )
    resolution["title_discrepancy"] = _validated_translation_assessment(
        reference["title"], resolution["matched_title"],
    )

    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["fields"]["title"]["status"] == "unverified"
    assert result["fields"]["title"]["reason"] == "title_translation_possible"


def test_foreign_best_candidate_is_ignored_and_inputs_are_not_mutated():
    reference = {"title": "Example Study"}
    resolution = _resolution(best_candidate={"matched_title": "Different work"})
    before = copy.deepcopy((reference, resolution))

    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["status"] == "CONSISTENT"
    assert (reference, resolution) == before


def test_plausible_year_gap_without_native_refutation_stays_unverified():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "year": 2020},
        _resolution(matched_year="2021"),
    )

    assert result["status"] == "UNVERIFIED"
    assert result["fields"]["year"]["status"] == "unverified"
    assert result["fields"]["year"]["reason"] == "year_relation_unverified"


def test_current_native_year_refutation_qualifies_same_work_year_mismatch():
    evidence = {
        "bibliographic_adjudication": {
            "identity_status": "identified_with_errors",
            "refutations": [{
                "kind": "year_mismatch", "field": "year",
                "cited_value": "2019", "observed_value": "2021",
                "source": "crossref",
                "basis": "locked candidate metadata contradicts the cited publication year",
            }],
        },
    }
    resolution = _resolution(
        matched_year="2021", publication_date="2021-04-02",
        evidence_profile=evidence,
    )
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "year": 2019}, resolution,
    )

    assert result["status"] == "METADATA_DISCREPANCY"
    assert result["fields"]["year"]["status"] == "mismatch"
    assert result["fields"]["year"]["reason"] == "qualified_year_mismatch"


def test_stale_year_refutation_does_not_override_current_selected_year():
    evidence = {
        "bibliographic_adjudication": {
            "identity_status": "identified_with_errors",
            "refutations": [{
                "kind": "year_mismatch", "field": "year",
                "cited_value": "2019", "observed_value": "2019",
                "source": "crossref",
                "basis": "locked candidate metadata contradicts the cited publication year",
            }],
        },
    }
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "year": 2019},
        _resolution(matched_year="2021", evidence_profile=evidence),
    )

    assert result["fields"]["year"]["status"] == "unverified"
    assert result["fields"]["year"]["reason"] == "year_relation_unverified"


def test_openreview_year_copy_is_not_independent_confirmation():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "year": 2021},
        _resolution(via="openreview", matched_year="2021"),
    )

    assert result["status"] == "UNVERIFIED"
    assert result["fields"]["year"]["reason"] == "year_not_independent"


def test_explicit_arxiv_versions_report_only_the_supported_version_difference():
    reference = {"title": "Example Study", "arxiv": "2401.0001v1", "year": 2019}
    resolution = _resolution(
        via="arxiv_search",
        identity={
            "scheme": "arxiv_id", "value": "2401.0001v2",
            "is_strong": True, "class_": "global",
        },
        matched_year="2021",
    )

    result = reconcile_bibliographic_metadata(reference, resolution)

    assert result["status"] == "UNVERIFIED"
    assert result["fields"]["arxiv"]["status"] == "version_difference"
    assert result["fields"]["year"]["status"] == "unverified"


def test_explicit_arxiv_version_difference_is_reported_when_it_is_the_only_claim():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "arxiv": "2401.0001v1"},
        _resolution(
            via="arxiv_search",
            identity={
                "scheme": "arxiv_id", "value": "2401.0001v2",
                "is_strong": True, "class_": "global",
            },
        ),
    )

    assert result["status"] == "VERSION_DIFFERENCE"
    assert result["complete"] is True
    assert result["fields"]["arxiv"]["status"] == "version_difference"


def test_unversioned_arxiv_identifier_does_not_prove_a_version_difference():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "arxiv": "2401.0001"},
        _resolution(
            via="arxiv_search",
            identity={
                "scheme": "arxiv_id", "value": "2401.0001v1",
                "is_strong": True, "class_": "global",
            },
        ),
    )

    assert result["fields"]["arxiv"]["status"] == "unverified"
    assert result["fields"]["arxiv"]["reason"] == "arxiv_version_relation_unverified"


def test_qualified_year_error_outweighs_an_arxiv_version_difference():
    evidence = {
        "bibliographic_adjudication": {
            "identity_status": "identified_with_errors",
            "refutations": [{
                "kind": "year_mismatch", "field": "year",
                "cited_value": "2019", "observed_value": "2021",
                "source": "arxiv_search",
                "basis": "locked candidate metadata contradicts the cited publication year",
            }],
        },
    }
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "year": 2019, "arxiv": "2401.0001v1"},
        _resolution(
            via="arxiv_search", matched_year="2021",
            identity={
                "scheme": "arxiv_id", "value": "2401.0001v2",
                "is_strong": True, "class_": "global",
            },
            evidence_profile=evidence,
        ),
    )

    assert result["status"] == "METADATA_DISCREPANCY"
    assert result["fields"]["year"]["status"] == "mismatch"
    assert result["fields"]["arxiv"]["status"] == "version_difference"


def test_uncertain_venue_abbreviation_does_not_create_a_discrepancy():
    result = reconcile_bibliographic_metadata(
        {
            "title": "Example Study",
            "cited_coordinates": [{"kind": "container", "normalized_value": "J Test"}],
        },
        _resolution(matched_venue="Journal of Tests"),
    )

    assert result["status"] == "UNVERIFIED"
    assert result["fields"]["venue"]["status"] == "unverified"


def test_identifier_error_recovery_can_assess_the_selected_corrected_work():
    records = [{"name": "John Roe"}]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe"]},
        _resolution(
            status="identifier_mismatch",
            reference_status_tag="verified_with_identifier_error",
            evidence_profile={
                "bibliographic_adjudication": {
                    "identity_status": "identified_with_errors", "refutations": [],
                },
            },
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["status"] == "METADATA_DISCREPANCY"
    assert result["fields"]["authors"]["status"] == "mismatch"


def test_strong_identifier_alone_does_not_admit_metadata_or_claim_correctness():
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["Jane Doe"]},
        {
            "status": "resolved",
            "identity": {
                "scheme": "doi", "value": "10.1234/example",
                "is_strong": True, "class_": "global",
            },
            "matched_author_records": [{"name": "John Roe"}],
        },
    )

    assert result["source_identity"] is None
    assert result["status"] == "NOT_ASSESSED"
    assert result["fields"]["authors"]["status"] == "not_assessed"

def test_particle_family_record_matches_cited_author():
    records = [
        {
            "name": "Mario de Luca",
            "given": "Mario",
            "particle": "de",
            "family": "Luca",
        },
    ]
    result = reconcile_bibliographic_metadata(
        {"title": "Example Study", "authors": ["M. de Luca"]},
        _resolution(
            via="crossref",
            matched_title="Example Study",
            matched_author_records=records,
            selected_metadata_receipt=_selected_metadata_receipt(
                author_records=records,
                source_count=1,
                retained_indexes=[0],
            ),
        ),
    )

    assert result["status"] == "CONSISTENT"
    assert result["fields"]["authors"]["status"] == "match"
