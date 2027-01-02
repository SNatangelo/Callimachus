"""Published edition documentation must preserve the cited edition and native result."""

from copy import deepcopy
from hashlib import sha256
import json

import pytest

from core.resolve.evidence import published_edition as edition
from core.shared.typed_canonical import encode as typed_canonical_encode
from core.selected_metadata_receipt import build_selected_metadata_receipt
from tests._bootstrap import offline_doi_authority


TITLE = "Adaptive particle smoothing with parameter learning"
AUTHORS = ["Ada North", "Bea West"]
ABSTRACT = (
    "We introduce adaptive particle smoothing that updates latent states using a linear time recurrence. "
    "Our analysis proves convergence under bounded incremental weights and finite variance assumptions "
    "for every model in the stated class."
)
DOI = "10.48550/arxiv.2301.00900"
ARXIV_ID = "2301.00900"
URL = "https://proceedings.mlr.press/v202/unit23a.html"
REG_URL = "https://api.datacite.org/dois/10.48550/arxiv.2301.00900"
OPENREVIEW_ID = "abc123"
OPENREVIEW_API_URL = f"https://api.openreview.net/notes?id={OPENREVIEW_ID}"
OPENREVIEW_URL = f"https://openreview.net/forum?id={OPENREVIEW_ID}"
ICLR_VENUE = "International Conference on Learning Representations"
ICLR_VENUE_ID = "ICLR.cc/2022/Conference"
ICLR_CONTENT_VENUE = "ICLR 2022 Poster"


def _reference(year=2023, venue="International Conference on Machine Learning", title=TITLE):
    raw = "\n".join((
        "@inproceedings{adaptive,", f" author = {{{' and '.join(AUTHORS)}}},",
        f" title = {{{title}}},", f" booktitle = {{{venue}}},", f" year = {{{year}}},",
        f" doi = {{{DOI}}},", "}",
    ))
    return {"id": "adaptive", "raw_entry": raw, "title": title, "authors": AUTHORS,
            "year": year, "venue": venue, "booktitle": venue, "doi": DOI}


def _resolution(title=TITLE):
    records = [{"name": name, "literal": name} for name in AUTHORS]
    identity = {"scheme": "doi", "value": DOI}
    return {
        "status": "resolved", "via": "openalex_search", "retracted": False,
        "matched_title": title, "matched_year": 2023, "matched_authors": AUTHORS,
        "matched_author_records": records,
        "identity": None,
        "identity_state": "unverified", "doi": DOI,
        "resolved_identifier": {"type": "doi", "value": DOI, "validated_via": "datacite:native_doi_metadata"},
        "evidence_profile": {"has_identifier": True, "has_searchable_title": True, "has_author": True,
            "has_year": True, "has_venue": False, "source_kind": "article_like",
            "source_type_confidence": "high", "source_type_evidence": [], "indexability": "high",
            "checks_completed": ["openalex"], "minimum_checks_completed": True, "best_candidate": None,
            "resolution_basis": "metadata_search", "existence_confidence": "high", "title_overlap": 1.0,
            "metadata_match": None, "identifier_fallback": None,
            "synthetic_reference_risk": {"score": 1, "band": "low", "signals": []}},
        "selected_metadata_receipt": build_selected_metadata_receipt(
            provider="openalex", record_identity=identity, selected_title=title,
            selected_identifiers=[identity], author_source_field="authorships",
            author_source_array_present=True, author_source_item_count=len(records),
            retained_source_indexes=[0, 1], matched_author_records=records, venue_variants=[]),
    }


def _registration(title=TITLE, **changes):
    data = {"type": "dois", "id": DOI, "attributes": {
        "doi": DOI, "publisher": "arXiv", "identifiers": [{"identifierType": "arXiv", "identifier": ARXIV_ID}],
        "titles": [{"title": title}], "descriptions": [{"descriptionType": "Abstract", "description": ABSTRACT}],
        "creators": [{"givenName": "Ada", "familyName": "North"}, {"givenName": "Bea", "familyName": "West"}],
    }, "relationships": {"client": {"data": {"id": "arxiv.content"}}}}
    data.update(changes)
    return json.dumps({"data": data}).encode()


def _publisher(*, url=URL, publisher="PMLR", year=2023, date="2023/07/01",
               venue="International Conference on Machine Learning", volume=202, visible=None,
               abstract=ABSTRACT, byline_meta=None, first_page="1", last_page="10",
               inbook="International Conference on Machine Learning", visible_title=TITLE, pages="1–10"):
    visible = visible or AUTHORS
    meta = [("citation_publisher", publisher), ("citation_abstract_html_url", url),
            ("citation_publication_date", date), ("citation_conference_title", venue),
            ("citation_title", TITLE), ("citation_firstpage", first_page),
            ("citation_lastpage", last_page), ("citation_inbook_title", inbook)]
    meta.extend(("citation_author", name) for name in (byline_meta or AUTHORS))
    head = "".join(f'<meta name="{k}" content="{v}">' for k, v in meta)
    body = ("<html><head>" + head + "</head><body><h1>" + visible_title + "</h1><div class='authors'>" + ", ".join(visible) +
            f"</div><div id='info'>Proceedings of the 40th {venue}, PMLR {volume}:{pages}, {year}.</div>"
            f"<div id='abstract'>{abstract}</div></body></html>")
    return body.encode()


def _capture(url, body, *, final_url=None, status=200, complete=True, digest=None):
    return {"request_url": url, "final_url": url if final_url is None and url != REG_URL else final_url,
            "http_status": status, "complete": complete, "body": body,
            "body_sha256": digest or sha256(body).hexdigest()}


def _openreview_body(*, note_id=OPENREVIEW_ID, venue_id=ICLR_VENUE_ID, venue_name=ICLR_CONTENT_VENUE,
                     title=TITLE, bibtex_title=None, authors=None, abstract=ABSTRACT, signatures=None,
                     readers=None, invitation=None, pdate=1650000000000, bibtex_year=2022,
                     bibtex_venue=ICLR_VENUE, forum=None, replyto=None, ddate=None,
                     withdrawn=False):
    authors = list(AUTHORS if authors is None else authors)
    signatures = [venue_id] if signatures is None else signatures
    readers = ["everyone"] if readers is None else readers
    invitation = f"{venue_id}/-/Blind_Submission" if invitation is None else invitation
    bibtex_title = title if bibtex_title is None else bibtex_title
    bibtex = ("@inproceedings{openreview,\n"
              f" title={{{bibtex_title}}},\n author={{{' and '.join(authors)}}},\n"
              f" booktitle={{{bibtex_venue}}},\n year={{{bibtex_year}}}\n}}")
    authorids = ["~Ada_North1", "~Bea_West1"] if authors == AUTHORS else [f"~Author_{i}" for i, _ in enumerate(authors)]
    content = {"title": title, "authors": authors, "authorids": authorids, "abstract": abstract, "venue": venue_name,
               "venueid": venue_id, "_bibtex": bibtex, "pdf": f"/pdf/{note_id}.pdf"}
    if withdrawn:
        content["withdrawn"] = True
    note = {"id": note_id, "forum": forum or note_id, "content": content,
            "signatures": signatures, "readers": readers, "invitation": invitation, "pdate": pdate}
    if replyto is not None:
        note["replyto"] = replyto
    if ddate is not None:
        note["ddate"] = ddate
    return json.dumps({"notes": [note]}).encode()


def _openreview_capture(body=None, *, request_url=OPENREVIEW_API_URL, final_url=None):
    capture = _capture(request_url, body or _openreview_body(), final_url=final_url)
    capture["final_url"] = final_url
    return capture


def _qualify(reference=None, resolution=None, registration=None, publisher=None):
    return edition.qualify_published_edition(
        reference or _reference(), resolution or _resolution(),
        registration or _capture(REG_URL, _registration()),
        publisher if publisher is not None else [_capture(URL, _publisher())])


def _hyphenated_given_name_case():
    cited_authors = ["Mina Lake", "RaeMin Stone", "Nia Park", "Ari Chen"]
    selected_authors = ["Mina Lake", "Rae-Min Stone", "Nia Park", "Ari Chen"]
    reference = _reference()
    reference["authors"] = cited_authors
    reference["raw_entry"] = reference["raw_entry"].replace(
        " and ".join(AUTHORS), " and ".join(cited_authors),
    )

    resolution = _resolution()
    records = [
        {"name": name, "given": name.split()[0], "family": name.split()[-1], "literal": name}
        for name in selected_authors
    ]
    resolution["matched_authors"] = selected_authors
    resolution["matched_author_records"] = records
    resolution["selected_metadata_receipt"] = build_selected_metadata_receipt(
        provider="openalex", record_identity={"scheme": "doi", "value": DOI},
        selected_title=TITLE, selected_identifiers=[{"scheme": "doi", "value": DOI}],
        author_source_field="authorships", author_source_array_present=True,
        author_source_item_count=len(records), retained_source_indexes=list(range(len(records))),
        matched_author_records=records, venue_variants=[],
    )
    resolution["fulltext_links"] = [{"url": URL, "content_type": "html", "content_version": "published"}]

    payload = json.loads(_registration())
    payload["data"]["attributes"]["creators"] = [
        {"nameType": "Personal", "givenName": name.split()[0], "familyName": name.split()[-1]}
        for name in cited_authors
    ]
    registration = json.dumps(payload).encode()
    publisher = _publisher(visible=cited_authors, byline_meta=cited_authors)
    return reference, resolution, registration, publisher


def test_documents_publisher_year_without_accusing_cited_edition_or_changing_native_result():
    ref, result = _reference(year=2021, venue="International Conference on Learning Representations"), _resolution()
    before = deepcopy((ref, result))
    observed = _qualify(ref, result)
    assert observed["status"] == "published_edition_documented"
    assert observed["cited"]["year"] == 2021
    assert observed["cited"]["venue"] == "International Conference on Learning Representations"
    assert observed["publication"]["year"] == 2023
    assert observed["publication"]["venue"] == "International Conference on Machine Learning"
    assert (ref, result) == before


def test_producer_documents_hyphenated_given_name_spelling_without_mutating_identity_or_sources():
    reference, resolution, registration_body, publisher_body = _hyphenated_given_name_case()
    before = deepcopy((reference, resolution))
    bodies = {REG_URL: registration_body, URL: publisher_body}
    calls = []

    def get(url, *, accept):
        calls.append(url)
        if url not in bodies:
            raise AssertionError(f"unexpected request: {url}")
        return 200, bodies[url], url

    notice = edition.published_edition_notice(reference, resolution, get)

    assert notice["published_edition_observation"]["status"] == "published_edition_documented"
    assert notice["published_edition_observation"]["publication"]["venue"] == "International Conference on Machine Learning"
    assert "venue_notice" not in notice
    assert edition.validate_bound_observation(
        reference, resolution, notice["published_edition_observation"], notice["published_edition_payloads"],
    )
    assert calls == [REG_URL, URL]
    assert (reference, resolution) == before


def test_producer_rejects_hyphen_fallback_when_selected_structured_name_boundaries_disagree():
    reference, resolution, registration_body, publisher_body = _hyphenated_given_name_case()
    records = deepcopy(resolution["matched_author_records"])
    records[1]["given"] = "Rae"
    records[1]["family"] = "Min Stone"
    resolution["matched_author_records"] = records
    resolution["selected_metadata_receipt"] = build_selected_metadata_receipt(
        provider="openalex", record_identity={"scheme": "doi", "value": DOI},
        selected_title=TITLE, selected_identifiers=[{"scheme": "doi", "value": DOI}],
        author_source_field="authorships", author_source_array_present=True,
        author_source_item_count=len(records), retained_source_indexes=list(range(len(records))),
        matched_author_records=records, venue_variants=[],
    )
    bodies = {REG_URL: registration_body, URL: publisher_body}

    def get(url, *, accept):
        if url not in bodies:
            raise AssertionError(f"unexpected request: {url}")
        return 200, bodies[url], url

    notice = edition.published_edition_notice(reference, resolution, get)

    assert "published_edition_observation" not in notice


@pytest.mark.parametrize("structured_conflict", [
    "datacite_partial_family",
    "selected_comma_components",
    "datacite_comma_components",
    "datacite_encoded_comma_component",
    "datacite_fullwidth_comma_component",
])
def test_producer_rejects_given_name_fallback_when_structured_components_conflict(structured_conflict):
    reference, resolution, registration_body, publisher_body = _hyphenated_given_name_case()

    if structured_conflict == "selected_comma_components":
        records = deepcopy(resolution["matched_author_records"])
        records[1]["given"] = "Stone,"
        records[1]["family"] = "Rae-Min"
        resolution["matched_author_records"] = records
        resolution["selected_metadata_receipt"] = build_selected_metadata_receipt(
            provider="openalex", record_identity={"scheme": "doi", "value": DOI},
            selected_title=TITLE, selected_identifiers=[{"scheme": "doi", "value": DOI}],
            author_source_field="authorships", author_source_array_present=True,
            author_source_item_count=len(records), retained_source_indexes=list(range(len(records))),
            matched_author_records=records, venue_variants=[],
        )
    else:
        payload = json.loads(registration_body)
        creator = payload["data"]["attributes"]["creators"][1]
        creator.clear()
        creator["name"] = "RaeMin Stone"
        if structured_conflict == "datacite_partial_family":
            creator["familyName"] = "Min Stone"
        else:
            creator["givenName"] = {
                "datacite_comma_components": "Stone,",
                "datacite_encoded_comma_component": "Stone&#44;",
                "datacite_fullwidth_comma_component": "Stone，",
            }[structured_conflict]
            creator["familyName"] = "RaeMin"
        registration_body = json.dumps(payload).encode()

    bodies = {REG_URL: registration_body, URL: publisher_body}
    calls = []

    def get(url, *, accept):
        calls.append(url)
        if url not in bodies:
            raise AssertionError(f"unexpected request: {url}")
        return 200, bodies[url], url

    notice = edition.published_edition_notice(reference, resolution, get)

    assert "published_edition_observation" not in notice
    assert calls == [REG_URL, URL]


def test_edition_byline_fallback_preserves_family_given_comma_boundary():
    assert edition._edition_byline_lists_compatible(
        ["Stone, Rae-Min"], ["RaeMin Stone"],
    )


def test_edition_byline_fallback_preserves_previously_compatible_canonical_duplicates():
    byline = ["Rae-Min Stone", "RaeMin Stone"]
    assert edition._edition_byline_lists_compatible(byline, byline)


@pytest.mark.parametrize(("left", "right"), [
    (["Rae-Min Stone"], ["Ree-Min Stone"]),
    (["Rae-Min Stone"], ["RaeMin Snow"]),
    (["Ada North-Smith"], ["Ada NorthSmith"]),
    (["Ada Marie North"], ["AdaMarie North"]),
    (["North Smith, Ada-Marie"], ["Ada-Marie NorthSmith"]),
    (["Marie North, Ada"], ["Ada-Marie North"]),
    (["Rae-Min Stone", "Bea West"], ["Bea West", "RaeMin Stone"]),
    (["Rae-Min Stone", "Bea West"], ["Rae-Min Stone"]),
    (["Rae-Min Stone", "RaeMin Stone"], ["RaeMin Stone", "Rae-Min Stone"]),
    (["A-Hong"], ["AHong"]),
])
def test_edition_byline_fallback_rejects_nonhyphen_or_ambiguous_differences(left, right):
    assert not edition._edition_byline_lists_compatible(left, right)


def test_documents_openreview_iclr_edition_without_accusing_cited_edition_or_changing_native_result():
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    result = _resolution()
    before = deepcopy((ref, result))
    observed = edition.qualify_published_edition(
        ref, result, _capture(REG_URL, _registration()), [_openreview_capture()])
    assert observed["status"] == "published_edition_documented"
    assert observed["cited"]["year"] == 2023
    assert observed["cited"]["venue"] == "International Conference on Artificial Intelligence and Statistics"
    assert observed["publication"] == {
        "url": OPENREVIEW_URL, "title": TITLE, "authors": AUTHORS,
        "venue": ICLR_VENUE, "year": 2022, "volume": None, "pages": None,
    }
    source = observed["sources"][1]
    assert source["request_url"] == OPENREVIEW_API_URL
    assert source["final_url"] is None
    assert (ref, result) == before


@pytest.mark.parametrize("change", [
    {"signatures": ["user123"]},
    {"readers": ["user123"]},
    {"venue_id": "ICLR.cc/2023/Conference"},
    {"venue_name": "NeurIPS 2022", "bibtex_venue": "NeurIPS 2022"},
    {"bibtex_year": 2021},
    {"forum": "another-note"},
    {"replyto": "parent-note"},
    {"ddate": 1650000000000},
    {"withdrawn": True},
    {"title": "Different selected work"},
    {"authors": ["Ada North", "Someone Else"]},
    {"authors": ["Anonymous", "Bea West"]},
    {"abstract": "A wholly unrelated scientific problem without shared methods or findings."},
])
def test_rejects_openreview_note_without_accepted_root_same_work_evidence(change):
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    body = _openreview_body(**change)
    assert edition.qualify_published_edition(
        ref, _resolution(), _capture(REG_URL, _registration()), [_openreview_capture(body)]) is None


def test_rejects_openreview_capture_with_conflicting_note_id_query_or_foreign_final_url():
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    registration = _capture(REG_URL, _registration())
    wrong_query = _openreview_capture(request_url="https://api.openreview.net/notes?id=other")
    foreign_final = _openreview_capture(final_url="https://api.openreview.net/notes?id=other")
    assert edition.qualify_published_edition(ref, _resolution(), registration, [wrong_query]) is None
    assert edition.qualify_published_edition(ref, _resolution(), registration, [foreign_final]) is None


def test_rejects_malformed_openreview_json():
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    capture = _openreview_capture(b"{not-json")
    assert edition.qualify_published_edition(
        ref, _resolution(), _capture(REG_URL, _registration()), [capture]) is None


def test_multiple_qualifying_openreview_notes_are_reported_as_ambiguous():
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    first_id, second_id = "abc123", "def456"
    captures = [
        _openreview_capture(_openreview_body(note_id=first_id), request_url=f"https://api.openreview.net/notes?id={first_id}"),
        _openreview_capture(_openreview_body(note_id=second_id), request_url=f"https://api.openreview.net/notes?id={second_id}"),
    ]
    result = edition.qualify_published_edition(ref, _resolution(), _capture(REG_URL, _registration()), captures)
    assert result == {"version": 2, "status": "ambiguous_published_edition"}


@pytest.mark.parametrize("query", ["term=&source=forum", "term=++&source=forum", "term=one&term=two&source=forum"])
def test_openreview_search_proof_requires_a_single_nonempty_query_term(query):
    capture = _openreview_capture(request_url="https://api.openreview.net/notes/search?" + query)
    assert edition.qualify_published_edition(
        _reference(), _resolution(), _capture(REG_URL, _registration()), [capture]) is None


def test_conflicting_duplicate_openreview_note_id_is_not_qualified():
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    body = json.loads(_openreview_body())
    conflict = json.loads(json.dumps(body["notes"][0]))
    conflict["content"]["venueid"] = "ICLR.cc/2023/Conference"
    body["notes"].append(conflict)
    capture = _openreview_capture(json.dumps(body).encode())
    assert edition.qualify_published_edition(
        ref, _resolution(), _capture(REG_URL, _registration()), [capture]) is None


def test_conflicting_accepted_and_withdrawn_snapshots_cannot_document_the_same_note():
    ref = _reference()
    accepted = _openreview_capture()
    withdrawn = _openreview_capture(
        _openreview_body(withdrawn=True),
        request_url="https://api.openreview.net/notes/search?term=historical-query&source=forum",
    )
    for captures in ([accepted, withdrawn], [withdrawn, accepted]):
        assert edition.qualify_published_edition(
            ref, _resolution(), _capture(REG_URL, _registration()), captures) is None


def test_identical_editorial_note_in_different_search_captures_is_one_documentary_record():
    ref = _reference()
    first = _openreview_capture(
        request_url="https://api.openreview.net/notes/search?term=one-query&source=forum")
    second_body = json.loads(_openreview_body())
    second_body["count"] = 10000
    second = _openreview_capture(
        json.dumps(second_body).encode(),
        request_url="https://api.openreview.net/notes/search?term=another-query&source=forum")
    registration = _capture(REG_URL, _registration())
    observed = edition.qualify_published_edition(ref, _resolution(), registration, [first, second])
    reordered = edition.qualify_published_edition(ref, _resolution(), registration, [second, first])
    assert observed["status"] == "published_edition_documented"
    assert observed["publication"]["url"] == OPENREVIEW_URL
    # Reordering the same evidence cannot change a deterministic observation.
    assert reordered == observed
    chosen = next(c for c in (first, second) if c["body_sha256"] == observed["sources"][1]["body_sha256"])
    assert observed["sources"][1]["request_url"] == chosen["request_url"]
    payloads = {c["body_sha256"]: c["body"] for c in (registration, chosen)}
    assert edition.validate_bound_observation(ref, _resolution(), observed, payloads)


def test_documentary_binding_cannot_depend_on_a_second_unstored_snapshot():
    shared = json.loads(_openreview_body())
    other_note = json.loads(_openreview_body(note_id="second-accepted-note"))["notes"][0]
    shared["notes"].append(other_note)
    first = _openreview_capture(
        json.dumps(shared).encode(),
        request_url="https://api.openreview.net/notes/search?term=two-notes&source=forum")
    later = _openreview_capture(
        _openreview_body(note_id="second-accepted-note", withdrawn=True),
        request_url="https://api.openreview.net/notes/search?term=later-snapshot&source=forum")
    # Removing the second note using later evidence would leave an ambiguous
    # stored first response; that single body cannot reproduce the receipt.
    assert edition.qualify_published_edition(
        _reference(), _resolution(), _capture(REG_URL, _registration()), [first, later]) is None


def test_search_response_qualifies_one_whole_target_note_without_borrowing_foreign_fields():
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    body = json.loads(_openreview_body())
    unrelated = json.loads(json.dumps(body["notes"][0]))
    unrelated.update({"id": "foreign-note", "forum": "foreign-note"})
    unrelated["content"].update({"title": "Unrelated paper", "authors": ["Other Person"],
                                 "abstract": "A different topic without shared content.",
                                 "venue": "NeurIPS 2022", "venueid": "NeurIPS.cc/2022/Conference"})
    unrelated["content"]["_bibtex"] = "@misc{foreign, title={Unrelated paper}, author={Other Person}, year={2022}}"
    body["notes"] = [unrelated, *body["notes"]]
    search_url = "https://api.openreview.net/notes/search?term=bounded-query&type=terms&source=forum"
    capture = _openreview_capture(json.dumps(body).encode(), request_url=search_url)
    result = edition.qualify_published_edition(
        ref, _resolution(), _capture(REG_URL, _registration()), [capture])
    assert result["status"] == "published_edition_documented"
    assert result["publication"]["url"] == OPENREVIEW_URL
    assert result["publication"]["title"] == TITLE
    assert result["publication"]["authors"] == AUTHORS
    assert result["publication"]["venue"] == ICLR_VENUE
    assert result["sources"][1]["request_url"] == search_url


def test_openreview_producer_normalizes_and_deduplicates_selected_forum_and_pdf_leads():
    ref = _reference(year=2023, venue="International Conference on Artificial Intelligence and Statistics")
    result = _resolution()
    result["fulltext_links"] = [
        {"url": f"https://openreview.net/forum?id={OPENREVIEW_ID}"},
        {"url": f"https://openreview.net/pdf?id={OPENREVIEW_ID}"},
    ]
    result["auxiliary_fulltext_links"] = [{"url": f"http://openreview.net/forum?id={OPENREVIEW_ID}"}]
    before = deepcopy(result)
    bodies = {REG_URL: _registration(), OPENREVIEW_API_URL: _openreview_body()}
    calls = []
    def get(url, *, accept):
        calls.append((url, accept))
        return 200, bodies[url], None if url == OPENREVIEW_API_URL else url
    notice = edition.published_edition_notice(ref, result, get)
    assert notice["published_edition_observation"]["publication"]["url"] == OPENREVIEW_URL
    assert calls == [(REG_URL, "application/vnd.api+json"), (OPENREVIEW_API_URL, "application/json")]
    assert result == before


@pytest.mark.parametrize("bibtex_title", [
    "{RIVER} Adaptive particle smoothing a/b with x<y and X_1",
    r"{\{}RIVER{\}} Adaptive particle smoothing a/b with x<y and X_1",
])
def test_openreview_bibtex_case_protection_matches_exact_forward_encoding(bibtex_title):
    title = "RIVER Adaptive particle smoothing a/b with x<y and X_1"
    reference, selected = _reference(year=2023, venue="AISTATS", title=title), _resolution(title)
    registration = _capture(REG_URL, _registration(title))
    publisher = _openreview_capture(_openreview_body(title=title, bibtex_title=bibtex_title))
    observed = edition.qualify_published_edition(reference, selected, registration, [publisher])
    assert observed["status"] == "published_edition_documented"
    assert observed["publication"]["title"] == title


@pytest.mark.parametrize("bibtex_title", [
    "{RIVER} Adaptive particle smoothing ab with x<y and X_1",
    "{RIVER} Adaptive particle smoothing a/b with x>y and X_1",
    "{RIVER} Adaptive particle smoothing a/b with x<y and X_2",
    "{RIVER} Adaptive particle smoothing a/b with x<y and {X_1}",
])
def test_openreview_bibtex_title_encoding_does_not_erase_other_literal_content(bibtex_title):
    title = "RIVER Adaptive particle smoothing a/b with x<y and X_1"
    reference, selected = _reference(year=2023, venue="AISTATS", title=title), _resolution(title)
    registration = _capture(REG_URL, _registration(title))
    publisher = _openreview_capture(_openreview_body(title=title, bibtex_title=bibtex_title))
    assert edition.qualify_published_edition(reference, selected, registration, [publisher]) is None


def test_openreview_auxiliary_candidate_alone_does_not_trigger_a_publication_lookup():
    result = _resolution()
    result["auxiliary_fulltext_links"] = [{"url": OPENREVIEW_URL}]

    def unexpected_request(*args, **kwargs):
        raise AssertionError("A complementary candidate is not a selected publication lead")

    assert edition.published_edition_notice(_reference(), result, unexpected_request) == {}


_NEURIPS_DOI = "10.48550/arXiv.2301.00900"
_NEURIPS_REG_URL = f"https://api.datacite.org/dois/{_NEURIPS_DOI}"
_NEURIPS_HASH = "0123456789abcdef0123456789abcdef"
_NEURIPS_URL = (
    "https://proceedings.neurips.cc/paper/2018/hash/"
    f"{_NEURIPS_HASH}-Abstract.html"
)


def _native_datacite_resolution(*, proof=None):
    body = _registration()
    proof = proof or {
        "version": 1,
        "requested_doi": _NEURIPS_DOI,
        "request_url": _NEURIPS_REG_URL,
        "http_status": 200,
        "response_body": body.decode("utf-8"),
        "response_sha256": sha256(body).hexdigest(),
    }
    result = _resolution()
    result.update({
        "status": "resolved",
        "via": "datacite",
        "resolution_basis": "doi",
        "identity": {"class_": "global", "is_strong": True,
                      "scheme": "doi", "value": _NEURIPS_DOI},
        "doi": _NEURIPS_DOI,
        "resolved_identifier": {
            "type": "doi", "validated_via": "datacite:native_doi_metadata",
            "value": _NEURIPS_DOI,
        },
        "selected_metadata_receipt": None,
        "attempts": [{
            "via": "identifier_validation:datacite", "status": "resolved",
            "identifier_type": "doi", "identifier_value": _NEURIPS_DOI,
            "_datacite_native_doi_proof": proof,
        }],
    })
    result["evidence_profile"]["resolution_basis"] = "doi"
    return result, body


def _neurips_publisher(*, paper_hash=_NEURIPS_HASH, archive_year=2018,
                       title=TITLE, authors=AUTHORS, abstract=ABSTRACT,
                       metadata_year=2020, visible_year=2020,
                       first_page="18661", last_page="18673",
                       citation_pdf_url=None, visible_pdf_url=None,
                       include_pdf_anchor=True, duplicate_pdf_anchor=False,
                       route_prefix="paper", extra_pdf_urls=()):
    url = (f"https://proceedings.neurips.cc/{route_prefix}/{archive_year}/hash/"
           f"{paper_hash}-Abstract.html")
    pdf_url = (f"https://proceedings.neurips.cc/{route_prefix}/{archive_year}/file/"
               f"{paper_hash}-Paper.pdf")
    citation_pdf_url = pdf_url if citation_pdf_url is None else citation_pdf_url
    visible_pdf_url = pdf_url if visible_pdf_url is None else visible_pdf_url
    meta = [
        ("citation_title", title),
        ("citation_author", "North, Ada"),
        ("citation_author", "West, Bea"),
        ("citation_journal_title", "Advances in Neural Information Processing Systems"),
        ("citation_volume", "33"),
        ("citation_firstpage", first_page),
        ("citation_lastpage", last_page),
        ("citation_publication_date", str(metadata_year)),
        ("citation_pdf_url", citation_pdf_url),
    ]
    head = "".join(f'<meta name="{key}" content="{value}">' for key, value in meta)
    visible_anchor = (
        f'<a href="{visible_pdf_url}">Paper</a>'
        + (f'<a href="{visible_pdf_url}">Paper</a>' if duplicate_pdf_anchor else "")
        + "".join(f'<a href="{href}">Paper</a>' for href in extra_pdf_urls)
        if include_pdf_anchor else ""
    )
    body = (
        "<html><head>" + head + "</head><body>"
        f'<h1 class="paper-title">{title}</h1>'
        f'<p class="paper-authors">{", ".join(authors)}</p>'
        '<p class="paper-meta">Advances in Neural Information Processing Systems '
        f'33 (NeurIPS {visible_year})</p>'
        f'<p class="paper-abstract">{abstract}</p>'
        + visible_anchor
        + "</body></html>"
    )
    return url, body.encode("utf-8")


def _neurips_catalog_body(entries, *, archive_year=2020, route_prefix="paper"):
    rows = []
    for paper_hash, title, authors in entries:
        rows.append(
            f'<a title="paper title" href="/{route_prefix}/{archive_year}/hash/{paper_hash}-Abstract.html">'
            f"{title}</a><span class=\"paper-authors\">{authors}</span>"
        )
    return "<html><body>" + "".join(rows) + "</body></html>"


def _qualify_native_neurips(*, result=None, proof_body=None, publisher=None):
    result = result or _native_datacite_resolution()[0]
    proof_body = proof_body or _registration()
    url, body = publisher or _neurips_publisher()
    reference = _reference(year=2023, venue="NeurIPS")
    registration = _capture(_NEURIPS_REG_URL, proof_body)
    publication = _capture(url, body)
    return reference, result, registration, publication


def test_native_datacite_proof_qualifies_matching_neurips_page_and_binds_payloads():
    reference, result, registration, publication = _qualify_native_neurips()
    before = deepcopy((reference, result))
    observed = edition.qualify_published_edition(reference, result, registration, [publication])

    assert observed is not None
    assert observed["status"] == "published_edition_documented"
    assert observed["publication"]["title"] == TITLE
    assert observed["publication"]["authors"] == ["North, Ada", "West, Bea"]
    assert observed["publication"]["venue"] == "Advances in Neural Information Processing Systems"
    assert observed["publication"]["year"] == 2020
    assert observed["publication"]["volume"] == 33
    assert observed["publication"]["pages"] == "18661-18673"
    assert observed["cited"]["year"] == 2023
    assert observed["cited"]["venue"] == "NeurIPS"
    assert observed["selected_receipt_sha256"] == sha256(typed_canonical_encode(None)).hexdigest()
    assert observed["sources"][0]["request_url"] == _NEURIPS_REG_URL
    assert observed["sources"][0]["body_sha256"] == registration["body_sha256"]
    assert (reference, result) == before

    payloads = {
        registration["body_sha256"]: registration["body"],
        publication["body_sha256"]: publication["body"],
    }
    assert edition.validate_bound_observation(reference, result, observed, payloads)
    assert edition.observation_matches_context(reference, result, observed)


@pytest.mark.parametrize("legacy_lead", [URL, OPENREVIEW_URL])
def test_native_datacite_notice_uses_cached_neurips_index_without_registration_get(legacy_lead):
    reference, result, registration, _publication = _qualify_native_neurips()
    publication_url, publication_body = _neurips_publisher(archive_year=2020)
    publication = _capture(publication_url, publication_body)
    catalog_url = "https://proceedings.neurips.cc/paper/2020"
    catalog_body = _neurips_catalog_body([(_NEURIPS_HASH, TITLE, ", ".join(AUTHORS))])
    catalogs = [{
        "request_url": catalog_url, "http_status": 200, "body": catalog_body,
        "operation_id": None,
    }]
    calls = []

    def get(url, *, accept):
        calls.append((url, accept))
        if url == publication["request_url"]:
            return 200, publication["body"], publication["final_url"]
        raise AssertionError(f"unexpected request, especially no DataCite lookup: {url}")

    before = deepcopy(result)
    result["fulltext_links"] = [{"url": legacy_lead}]
    notice = edition.published_edition_notice(
        reference, result, get, neurips_catalogs=catalogs,
    )

    observed = notice["published_edition_observation"]
    assert observed["status"] == "published_edition_documented"
    assert observed["publication"]["url"] == publication["request_url"]
    assert observed["sources"][0]["request_url"] == _NEURIPS_REG_URL
    assert notice["published_edition_payloads"][registration["body_sha256"]] == registration["body"]
    assert notice["published_edition_payloads"][publication["body_sha256"]] == publication["body"]
    assert [url for url, _accept in calls] == [publication["request_url"]]
    assert "application/vnd.api+json" not in calls[0][1]
    assert result["fulltext_links"] == [{"url": legacy_lead}]
    before["fulltext_links"] = [{"url": legacy_lead}]
    assert result == before


def test_native_datacite_notice_fetches_observed_paper_files_catalog_url_verbatim():
    reference, result, _registration, _publication = _qualify_native_neurips()
    publication_url, publication_body = _neurips_publisher(
        archive_year=2020, route_prefix="paper_files/paper",
    )
    catalog_url = "https://proceedings.neurips.cc/paper/2020"
    catalog_body = _neurips_catalog_body(
        [(_NEURIPS_HASH, TITLE, ", ".join(AUTHORS))],
        archive_year=2020, route_prefix="paper_files/paper",
    )
    catalogs = [{
        "request_url": catalog_url, "http_status": 200,
        "body": catalog_body, "operation_id": None,
    }]
    calls = []

    def get(url, *, accept):
        calls.append(url)
        if url == publication_url:
            return 200, publication_body, publication_url
        raise AssertionError(f"catalog href was rewritten before fetching: {url}")

    notice = edition.published_edition_notice(
        reference, result, get, neurips_catalogs=catalogs,
    )

    assert notice["published_edition_observation"]["publication"]["url"] == publication_url
    assert calls == [publication_url]


@pytest.mark.parametrize("legacy_lead", [URL, OPENREVIEW_URL])
def test_native_datacite_without_neurips_catalog_does_not_follow_pmlr_or_openreview_leads(legacy_lead):
    reference, result, _registration_capture, _publication = _qualify_native_neurips()
    result["fulltext_links"] = [{"url": legacy_lead}]
    calls = []

    def get(url, *, accept):
        calls.append((url, accept))
        return 404, b"", None

    assert edition.published_edition_notice(reference, result, get) == {}
    assert calls == []


@pytest.mark.parametrize("catalogs", [
    [
        {"request_url": "https://proceedings.neurips.cc/paper/2020", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, TITLE, ", ".join(AUTHORS)),
                                        (_NEURIPS_HASH, "Conflicting work", "Other Person, Second Person")]),
         "operation_id": None},
    ],
    [
        {"request_url": "https://proceedings.neurips.cc/paper/2020", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, "Conflicting work", "Other Person, Second Person"),
                                        (_NEURIPS_HASH, TITLE, ", ".join(AUTHORS))]),
         "operation_id": None},
    ],
    [
        {"request_url": "https://proceedings.neurips.cc/paper/2020", "http_status": 200,
         "body": _neurips_catalog_body([("fedcba9876543210fedcba9876543210", "Conflicting work", "Other Person, Second Person")]),
         "operation_id": None},
        {"request_url": "https://proceedings.neurips.cc/paper/2021", "http_status": 200,
         "body": _neurips_catalog_body([("fedcba9876543210fedcba9876543210", TITLE, ", ".join(AUTHORS))]),
         "operation_id": None},
    ],
    [
        {"request_url": "https://proceedings.neurips.cc/paper/2021", "http_status": 200,
         "body": _neurips_catalog_body([("fedcba9876543210fedcba9876543210", TITLE, ", ".join(AUTHORS))]),
         "operation_id": None},
        {"request_url": "https://proceedings.neurips.cc/paper/2020", "http_status": 200,
         "body": _neurips_catalog_body([("fedcba9876543210fedcba9876543210", "Conflicting work", "Other Person, Second Person")]),
         "operation_id": None},
    ],
    [
        {"request_url": "https://proceedings.neurips.cc/paper/2020", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, "A. North, Bea West title", "A. North, Bea West")]),
         "operation_id": None},
        {"request_url": "https://proceedings.neurips.cc/paper/2021", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, "Ada North, Bea West title", "Ada North, Bea West")]),
         "operation_id": None},
        {"request_url": "https://proceedings.neurips.cc/paper/2022", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, "Alice North, Bea West title", "Alice North, Bea West")]),
         "operation_id": None},
    ],
    [
        {"request_url": "https://proceedings.neurips.cc/paper/2022", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, "Alice North, Bea West title", "Alice North, Bea West")]),
         "operation_id": None},
        {"request_url": "https://proceedings.neurips.cc/paper/2021", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, "Ada North, Bea West title", "Ada North, Bea West")]),
         "operation_id": None},
        {"request_url": "https://proceedings.neurips.cc/paper/2020", "http_status": 200,
         "body": _neurips_catalog_body([(_NEURIPS_HASH, "A. North, Bea West title", "A. North, Bea West")]),
         "operation_id": None},
    ],
])
def test_native_datacite_neurips_duplicate_href_conflict_never_produces_a_lead(catalogs):
    reference, result, _registration_capture, _publication = _qualify_native_neurips()
    calls = []

    def get(url, *, accept):
        calls.append((url, accept))
        return 200, b"", url

    assert edition.published_edition_notice(
        reference, result, get, neurips_catalogs=catalogs,
    ) == {}
    assert calls == []


@pytest.mark.parametrize("damage", ["missing_visible_anchor", "wrong_visible_anchor", "wrong_metadata_pdf_url"])
def test_native_datacite_neurips_requires_matching_visible_and_declared_pdf_url(damage):
    publisher_args = {}
    wrong_pdf_url = (
        "https://proceedings.neurips.cc/paper/2018/file/"
        "ffffffffffffffffffffffffffffffff-Paper.pdf"
    )
    if damage == "missing_visible_anchor":
        publisher_args["include_pdf_anchor"] = False
    elif damage == "wrong_visible_anchor":
        publisher_args["visible_pdf_url"] = wrong_pdf_url
    else:
        publisher_args["citation_pdf_url"] = wrong_pdf_url
    reference, result, registration, _publication = _qualify_native_neurips()
    url, body = _neurips_publisher(**publisher_args)

    assert edition.qualify_published_edition(
        reference, result, registration, [_capture(url, body)],
    ) is None


def test_native_datacite_neurips_accepts_repeated_identical_paper_and_pdf_anchors():
    reference, result, registration, _publication = _qualify_native_neurips()
    url, body = _neurips_publisher(duplicate_pdf_anchor=True)

    observation = edition.qualify_published_edition(
        reference, result, registration, [_capture(url, body)],
    )

    assert observation["status"] == "published_edition_documented"


@pytest.mark.parametrize("order", ["conflict_first", "matching_first"])
def test_native_datacite_neurips_rejects_conflicting_visible_paper_buttons_in_either_order(order):
    wrong_pdf = (
        "https://proceedings.neurips.cc/paper/2018/file/"
        "fedcba9876543210fedcba9876543210-Paper.pdf"
    )
    matching = _neurips_publisher()[0].replace("-Abstract.html", "-Paper.pdf")
    extra_pdf_urls = [wrong_pdf, matching] if order == "conflict_first" else [matching, wrong_pdf]
    reference, result, registration, _publication = _qualify_native_neurips()
    url, body = _neurips_publisher(extra_pdf_urls=extra_pdf_urls)

    assert edition.qualify_published_edition(
        reference, result, registration, [_capture(url, body)],
    ) is None


def test_native_datacite_qualifier_does_not_reinterpret_a_pmlr_page_as_neurips():
    reference, result, registration, _publication = _qualify_native_neurips()

    assert edition.qualify_published_edition(
        reference, result, registration, [_capture(URL, _publisher())],
    ) is None


def test_native_datacite_observation_context_rejects_replaced_proof_and_changed_selection():
    reference, result, registration, publication = _qualify_native_neurips()
    observation = edition.qualify_published_edition(reference, result, registration, [publication])
    proof_field = "_datacite_native_doi_proof"

    changed_title = deepcopy(result)
    changed_title["matched_title"] = "A different selected title"
    assert not edition.observation_matches_context(reference, changed_title, observation)

    changed_authors = deepcopy(result)
    changed_authors["matched_authors"] = ["A Different Person"]
    assert not edition.observation_matches_context(reference, changed_authors, observation)

    changed_proof = deepcopy(result)
    proof = changed_proof["attempts"][0][proof_field]
    proof["response_body"] += " "
    proof["response_sha256"] = sha256(proof["response_body"].encode("utf-8")).hexdigest()
    assert not edition.observation_matches_context(reference, changed_proof, observation)


@pytest.mark.parametrize("damage", [
    "proof_absent", "proof_in_unselected_attempt", "proof_body_incomplete",
    "proof_hash_changed", "proof_url_rewritten", "selected_doi_changed",
    "native_marker_removed", "resolver_via_changed", "selection_unresolved",
])
def test_native_datacite_neurips_profile_fails_closed_when_binding_is_damaged(damage):
    result, body = _native_datacite_resolution()
    attempt = result["attempts"][0]
    if damage == "proof_absent":
        attempt.pop("_datacite_native_doi_proof")
    elif damage == "proof_in_unselected_attempt":
        result["via"] = "openalex_search"
    elif damage == "proof_body_incomplete":
        attempt["_datacite_native_doi_proof"].pop("response_body")
    elif damage == "proof_hash_changed":
        attempt["_datacite_native_doi_proof"]["response_sha256"] = "0" * 64
    elif damage == "proof_url_rewritten":
        attempt["_datacite_native_doi_proof"]["request_url"] = _NEURIPS_REG_URL.lower()
    elif damage == "selected_doi_changed":
        result["resolved_identifier"]["value"] = "10.48550/arxiv.2301.00901"
    elif damage == "native_marker_removed":
        result["resolved_identifier"]["validated_via"] = "other"
    elif damage == "resolver_via_changed":
        result["via"] = "openalex_search"
    elif damage == "selection_unresolved":
        result["status"] = "unresolved"

    reference, result, registration, publication = _qualify_native_neurips(
        result=result, proof_body=body,
    )
    assert edition.qualify_published_edition(reference, result, registration, [publication]) is None


def test_native_datacite_neurips_identical_proof_duplicate_is_deduplicated():
    result, _body = _native_datacite_resolution()
    result["attempts"].append(deepcopy(result["attempts"][0]))
    reference, result, registration, publication = _qualify_native_neurips(result=result)

    observed = edition.qualify_published_edition(reference, result, registration, [publication])

    assert observed["status"] == "published_edition_documented"
    assert len(observed["sources"]) == 2


def test_native_datacite_neurips_distinct_proofs_fail_closed():
    result, _body = _native_datacite_resolution()
    proof = deepcopy(result["attempts"][0]["_datacite_native_doi_proof"])
    proof["response_body"] = json.dumps(json.loads(proof["response_body"]), indent=2)
    proof["response_sha256"] = sha256(proof["response_body"].encode("utf-8")).hexdigest()
    result["attempts"].append({
        "via": "identifier_validation:datacite", "status": "resolved",
        "identifier_type": "doi", "identifier_value": _NEURIPS_DOI,
        "_datacite_native_doi_proof": proof,
    })
    reference, result, registration, publication = _qualify_native_neurips(result=result)

    assert edition.qualify_published_edition(reference, result, registration, [publication]) is None


def test_native_datacite_neurips_two_distinct_matching_catalog_pages_are_ambiguous():
    reference, result, registration, publication = _qualify_native_neurips()
    second_url, second_body = _neurips_publisher(paper_hash="fedcba9876543210fedcba9876543210")
    second = _capture(second_url, second_body)

    observed = edition.qualify_published_edition(reference, result, registration, [publication, second])

    assert observed == {"version": 2, "status": "ambiguous_published_edition"}


@pytest.mark.parametrize("locale", ["en", "it"])
def test_openreview_source_card_labels_same_year_venue_contrast_with_two_links(locale):
    from pathlib import Path
    from core.gui.sources.summary_html import _published_edition_html

    text = json.loads((Path(__file__).parents[1] / f"core/gui/assets/locales/{locale}.json").read_text(encoding="utf-8"))
    reference = _reference(year=2022, venue="International Conference on Artificial Intelligence and Statistics")
    selected = _resolution()
    selected["published_edition_observation"] = edition.qualify_published_edition(
        reference, selected, _capture(REG_URL, _registration()), [_openreview_capture()])
    selected_before_render = deepcopy(selected)
    rendered = _published_edition_html(reference, selected, text)
    observation = selected["published_edition_observation"]
    assert edition.edition_data_differ(observation) is True
    assert text["summary_published_edition_contrast"] in rendered
    assert text["summary_published_edition_contrast_scope"] in rendered
    assert OPENREVIEW_URL in rendered and REG_URL in rendered
    assert "International Conference on Artificial Intelligence and Statistics" in rendered
    assert ICLR_VENUE in rendered and "2022" in rendered
    assert "PMLR None:None" not in rendered
    assert "mismatch" not in rendered and "no_match" not in rendered
    assert selected == selected_before_render


@pytest.mark.parametrize("locale", ["en", "it"])
def test_native_datacite_neurips_source_card_labels_year_contrast_with_both_links(locale):
    from pathlib import Path
    from core.gui.sources.summary_html import _published_edition_html

    text = json.loads((Path(__file__).parents[1] / f"core/gui/assets/locales/{locale}.json").read_text(encoding="utf-8"))
    reference, result, registration, publication = _qualify_native_neurips()
    selected = deepcopy(result)
    selected["published_edition_observation"] = edition.qualify_published_edition(
        reference, selected, registration, [publication],
    )

    rendered = _published_edition_html(reference, selected, text)

    assert text["summary_published_edition_contrast"] in rendered
    assert text["summary_published_edition_contrast_scope"] in rendered
    assert _NEURIPS_URL in rendered and _NEURIPS_REG_URL in rendered
    assert "Advances in Neural Information Processing Systems" in rendered
    assert "2020" in rendered and "NeurIPS 33:18661-18673" in rendered
    assert "PMLR" not in rendered
    assert selected["status"] == "resolved"
    assert selected.get("bibliographic_integrity") is None

    alias_reference = _reference(year=2020, venue="NeurIPS")
    alias_observation = edition.qualify_published_edition(
        alias_reference, selected, registration, [publication],
    )
    assert edition.edition_data_differ(alias_observation) is False
    alias_selected = {**selected, "published_edition_observation": alias_observation}
    alias_rendered = _published_edition_html(alias_reference, alias_selected, text)
    assert text["summary_published_edition"] in alias_rendered
    assert text["summary_published_edition_contrast"] not in alias_rendered


@pytest.mark.parametrize("field,value", [
    ("identity", {"class_": "strong", "is_strong": True, "scheme": "doi", "value": "10.1/foreign"}),
    ("resolved_identifier", {"type": "doi", "value": "10.1/foreign", "validated_via": "datacite:native_doi_metadata"}),
    ("status", "unresolved"),
    ("matched_title", "Different selected work"),
    ("identifiers", {"doi": "10.48550/arxiv.2301.00901"}),
    ("identifiers", {"arxiv_id": "2301.00901"}),
    ("matched_authors", ["Other Person"]),
])
def test_rejects_resolution_not_bound_to_the_selected_native_work(field, value):
    result = _resolution()
    result[field] = value
    assert _qualify(resolution=result) is None


@pytest.mark.parametrize("change", [
    {"id": "10.48550/arxiv.2301.00901"},
    {"attributes": {"doi": "10.48550/arxiv.2301.00901"}},
    {"attributes": {"publisher": "Other"}},
    {"relationships": {"client": {"data": {"id": "other.client"}}}},
    {"attributes": {"identifiers": [{"identifierType": "arXiv", "identifier": "2301.00901"}]}},
    {"attributes": {"titles": [{"title": TITLE}, {"title": TITLE}]}},
    {"attributes": {"descriptions": []}},
    {"attributes": {"creators": []}},
    {"attributes": {"alternateIdentifiers": [{"alternateIdentifierType": "arXiv", "alternateIdentifier": "2301.00901"}]}},
    {"attributes": {"creators": [{"name": "West, Bea", "givenName": "Ada", "familyName": "North"}, {"givenName": "Bea", "familyName": "West"}]}},
])
def test_rejects_unqualified_arxiv_registration(change):
    payload = json.loads(_registration())
    for key, value in change.items():
        if key == "attributes":
            payload["data"][key].update(value)
        else:
            payload["data"][key] = value
    capture = _capture(REG_URL, json.dumps(payload).encode())
    assert _qualify(registration=capture) is None


@pytest.mark.parametrize("change", [
    {"url": "https://proceedings.mlr.press/v201/unit23a.html"},
    {"publisher": "Another Press"}, {"date": "2022/07/01"}, {"year": 2022},
    {"volume": 201}, {"visible": ["Ada North", "Bea Zed West"]},
    {"abstract": "Unrelated work studies an entirely different scientific problem."},
    {"first_page": "200", "last_page": "210"},
    {"pages": "10–1", "first_page": "10", "last_page": "1"},
    {"inbook": "Another Conference"}, {"visible_title": "Another paper"},
])
def test_rejects_publisher_record_without_matching_identity_content_and_byline(change):
    assert _qualify(publisher=[_capture(URL, _publisher(**change))]) is None


def test_registration_may_have_unknown_final_url_but_other_capture_binding_is_strict():
    reg = _capture(REG_URL, _registration(), final_url=None)
    assert _qualify(registration=reg)["status"] == "published_edition_documented"
    bad = _capture(REG_URL, _registration(), final_url="https://elsewhere.test/record")
    assert _qualify(registration=bad) is None


def test_accepts_actual_datacite_alternate_identifier_keys_and_comma_name_order():
    payload = json.loads(_registration())
    attrs = payload["data"]["attributes"]
    attrs.pop("identifiers")
    attrs["alternateIdentifiers"] = [{"alternateIdentifierType": "arXiv", "alternateIdentifier": ARXIV_ID}]
    attrs["creators"][0]["name"] = "North, Ada"
    assert _qualify(registration=_capture(REG_URL, json.dumps(payload).encode()))["status"] == "published_edition_documented"


def test_distinct_qualifying_publications_are_ambiguous_and_identical_duplicate_is_deduplicated():
    second_url = "https://proceedings.mlr.press/v203/unit23a.html"
    distinct = _qualify(publisher=[_capture(URL, _publisher()), _capture(second_url, _publisher(url=second_url, volume=203))])
    assert distinct == {"version": 2, "status": "ambiguous_published_edition"}
    duplicate = _qualify(publisher=[_capture(URL, _publisher()), _capture(URL, _publisher())])
    assert duplicate["status"] == "published_edition_documented"


def test_bound_storage_observation_rejects_changed_body_reference_and_selected_receipt():
    ref, result = _reference(), _resolution()
    reg, pub = _capture(REG_URL, _registration()), _capture(URL, _publisher())
    observation = edition.qualify_published_edition(ref, result, reg, [pub])
    payloads = {reg["body_sha256"]: reg["body"], pub["body_sha256"]: pub["body"]}
    assert edition.validate_observation(observation) == observation
    assert edition.validate_bound_observation(ref, result, observation, payloads)
    for edited_ref, edited_result, edited_payloads in [
        (_reference(year=2022), result, payloads),
        (ref, {**result, "matched_title": "Another work"}, payloads),
        (ref, result, {**payloads, pub["body_sha256"]: b"changed"}),
    ]:
        assert not edition.validate_bound_observation(edited_ref, edited_result, observation, edited_payloads)


def test_provider_notice_uses_only_pmlr_leads_and_returns_captured_bytes_without_mutation():
    ref, result = _reference(), _resolution()
    result["fulltext_links"] = [{"url": URL}, {"url": URL}]
    result["auxiliary_fulltext_links"] = [{"url": URL}]
    before = deepcopy(result)
    calls = []
    bodies = {REG_URL: _registration(), URL: _publisher()}
    def get(url, *, accept):
        calls.append((url, accept))
        return 200, bodies[url], url
    notice = edition.published_edition_notice(ref, result, get)
    assert notice["published_edition_observation"]["status"] == "published_edition_documented"
    assert calls == [(REG_URL, "application/vnd.api+json"), (URL, "text/html,application/xhtml+xml")]
    assert set(notice["published_edition_payloads"].values()) == set(bodies.values())
    assert result == before


def test_provider_notice_skips_when_no_qualifying_lead_exists():
    calls = []
    result = _resolution()
    result["fulltext_links"] = [{"url": "https://example.test/paper"}]
    assert edition.published_edition_notice(_reference(), result, lambda *a, **k: calls.append(a)) == {}
    assert calls == []


def test_human_report_projection_drops_observation_after_same_doi_citation_year_swap():
    from core.report.human.projection import build_human_report_projection
    from tests.test_report_html_projection import TestHumanReportProjection

    source = TestHumanReportProjection()._run_projection()
    reference = {**_reference(), "id": "r1", "ref_number": 1}
    resolution = _resolution()
    resolution["published_edition_observation"] = _qualify(reference, resolution)
    resolution_before_projection = deepcopy(resolution)
    source["parse_effective"]["references"][1] = reference
    source["resolve_map"]["r1"] = resolution

    projected = build_human_report_projection(source).as_dict()
    projected_source = next(item for item in projected["sources"]
                            if item["reference"]["id"] == "r1")
    projected_resolution = projected_source["resolve"]
    assert projected_resolution["published_edition_observation"]["publication"]["year"] == 2023
    assert projected_source["published_edition_data_contrast"] is False
    assert resolution == resolution_before_projection

    swapped = {**_reference(year=2022), "id": "r1", "ref_number": 1}
    source["parse_effective"]["references"][1] = swapped
    projected_after_swap = build_human_report_projection(source).as_dict()
    swapped_source = next(item for item in projected_after_swap["sources"]
                          if item["reference"]["id"] == "r1")
    swapped_resolution = swapped_source["resolve"]
    assert "published_edition_observation" not in swapped_resolution
    assert swapped_source["published_edition_data_contrast"] is False

    contrast_reference = {
        **_reference(year=2022, venue="International Conference on Artificial Intelligence and Statistics"),
        "id": "r1", "ref_number": 1,
    }
    contrast_resolution = _resolution()
    contrast_resolution["published_edition_observation"] = _qualify(contrast_reference, contrast_resolution)
    contrast_resolution_before_projection = deepcopy(contrast_resolution)
    source["parse_effective"]["references"][1] = contrast_reference
    source["resolve_map"]["r1"] = contrast_resolution
    projected_contrast = build_human_report_projection(source).as_dict()
    contrast_source = next(item for item in projected_contrast["sources"]
                           if item["reference"]["id"] == "r1")
    assert contrast_source["published_edition_data_contrast"] is True
    assert contrast_source["resolve"]["published_edition_observation"] == contrast_resolution["published_edition_observation"]
    assert contrast_resolution == contrast_resolution_before_projection

    byline_swap = {**contrast_reference, "authors": ["Different Person"]}
    source["parse_effective"]["references"][1] = byline_swap
    projected_after_byline_swap = build_human_report_projection(source).as_dict()
    byline_source = next(item for item in projected_after_byline_swap["sources"]
                         if item["reference"]["id"] == "r1")
    assert "published_edition_observation" not in byline_source["resolve"]
    assert byline_source["published_edition_data_contrast"] is False
    assert contrast_resolution == contrast_resolution_before_projection


@pytest.mark.parametrize("failure", ["not_found", "incomplete", "cooldown", "oversize"])
def test_dead_publisher_lead_does_not_discard_the_next_qualified_record(failure):
    from http.client import IncompleteRead
    from urllib.error import HTTPError
    from core.resolve.http import ProviderCooldownDeferred
    from core.shared.http_body_limits import HTTPBodyLimitError

    dead = "https://proceedings.mlr.press/v202/dead23a.html"
    selected = _resolution()
    selected["fulltext_links"] = [{"url": dead}, {"url": URL}]
    def get(url, *, accept):
        if url == dead:
            if failure == "incomplete":
                raise IncompleteRead(b"partial")
            if failure == "cooldown":
                raise ProviderCooldownDeferred(not_before=1, provider="pmlr")
            if failure == "oversize":
                raise HTTPBodyLimitError(64, observed_bytes=65)
            raise HTTPError(url, 404, "not found", {}, None)
        return 200, _registration() if url == REG_URL else _publisher(), url
    result = edition.published_edition_notice(_reference(), selected, get)
    assert result["published_edition_observation"]["publication"]["url"] == URL


@pytest.mark.parametrize("marker", [None, "crossref"])
def test_transient_strong_identity_cannot_replace_durable_native_validation(marker):
    selected = _resolution()
    selected["identity"] = {"class_": "global", "is_strong": True, "scheme": "doi", "value": DOI}
    selected["resolved_identifier"]["validated_via"] = marker
    assert _qualify(resolution=selected) is None


def test_conflicting_projected_cited_venue_is_not_treated_as_the_attested_literal():
    reference, selected = _reference(venue="ICML"), _resolution()
    observation = _qualify(reference, selected)
    changed = {**reference, "venue": "International Conference on Learning Representations"}
    assert _qualify(reference=changed) is None
    assert not edition.observation_matches_context(changed, selected, observation)


@pytest.mark.parametrize("locale", ["en", "it"])
def test_source_card_shows_neutral_two_link_observation_only_for_its_current_context(locale):
    from pathlib import Path
    from core.gui.sources.summary_html import _published_edition_html

    text = json.loads((Path(__file__).parents[1] / f"core/gui/assets/locales/{locale}.json").read_text(encoding="utf-8"))
    reference, selected = _reference(), _resolution()
    selected["published_edition_observation"] = _qualify(reference, selected)
    selected_before_render = deepcopy(selected)
    rendered = _published_edition_html(reference, selected, text)
    assert edition.edition_data_differ(selected["published_edition_observation"]) is False
    assert text["summary_published_edition"] in rendered
    assert text["summary_published_edition_contrast"] not in rendered
    assert URL in rendered and REG_URL in rendered
    assert "2023" in rendered and "PMLR 202:1–10" in rendered
    assert "mismatch" not in rendered and "no_match" not in rendered
    assert _published_edition_html(_reference(year=2022), selected, text) == ""
    assert _published_edition_html(reference, {**selected, "matched_title": "Another work"}, text) == ""
    byline_swap = {**reference, "authors": ["Different Person"]}
    assert _published_edition_html(byline_swap, selected, text) == ""
    assert edition.edition_data_differ({"version": 1, "status": "ambiguous_published_edition"}) is False
    assert selected == selected_before_render


def test_native_datacite_candidate_creator_receipt_still_qualifies_neurips_edition(monkeypatch):
    from core.resolve import service

    monkeypatch.setattr(service, "_get", offline_doi_authority(_NEURIPS_DOI))

    attributes = json.loads(_registration())["data"]["attributes"]
    attributes["creators"] = [
        {"nameType": "Personal", "name": "North, Ada", "givenName": "Ada", "familyName": "North"},
        {"nameType": "Personal", "name": "West, Bea", "givenName": "Bea", "familyName": "West"},
    ]
    attributes["types"] = {"resourceTypeGeneral": "Preprint"}
    body = _registration(attributes=attributes)
    proof = {
        "version": 1, "requested_doi": _NEURIPS_DOI, "request_url": _NEURIPS_REG_URL,
        "http_status": 200, "response_body": body.decode("utf-8"),
        "response_sha256": sha256(body).hexdigest(),
    }
    reference = _reference(year=2023, venue="NeurIPS")
    candidate = service._datacite_validation_candidate(reference, _NEURIPS_DOI, {
        "status": "resolved", "via": "identifier_validation:datacite", "doi": _NEURIPS_DOI,
        "_datacite_native_doi_proof": proof,
    }, [])
    assert candidate is not None
    assert candidate["selected_metadata_receipt"]["provider"] == "datacite"
    result = _native_datacite_resolution(proof=proof)[0]
    result.pop("matched_authors")
    for key in ("matched_title", "matched_author_records", "selected_metadata_receipt"):
        result[key] = candidate[key]
    _reference_, result, registration, publication = _qualify_native_neurips(
        result=result, proof_body=body,
    )

    observed = edition.qualify_published_edition(reference, result, registration, [publication])

    assert observed is not None
    assert observed["status"] == "published_edition_documented"
    payloads = {
        registration["body_sha256"]: registration["body"],
        publication["body_sha256"]: publication["body"],
    }
    assert edition.validate_bound_observation(reference, result, observed, payloads)
    assert edition.observation_matches_context(reference, result, observed)

    foreign = deepcopy(result)
    foreign["selected_metadata_receipt"]["record_identity"]["value"] = "10.48550/arXiv.2301.00901"
    assert edition.qualify_published_edition(reference, foreign, registration, [publication]) is None
