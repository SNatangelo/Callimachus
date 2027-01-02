"""Author-count rules: a refuted first author without an authors row, and closed bylines with extra or missing names."""

from __future__ import annotations

import copy

import pytest

from core.infra.db.bibliographic_integrity_storage import validate
from core.parse.reference_builder import _make_reference
from core.parse.reference_readers import reset_for_tests
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata

DOI = "10.1234/example"
PUBLISHED = ["William White", "Robert Evans", "Elena Stone", "Maya Ortiz"]
FOREIGN = "Tariq Garcia"


@pytest.fixture(autouse=True)
def _readers():
    reset_for_tests()


def _records(names=PUBLISHED):
    return [{"name": name, "given": name.split()[0], "family": name.split()[1]} for name in names]


def _resolution(records=None, *, refutations=None, identity="identified"):
    records = _records() if records is None else records
    return {
        "status": "resolved", "via": "crossref", "resolution_basis": "doi",
        "identity": {"scheme": "doi", "value": DOI, "is_strong": True, "class_": "global"},
        "identity_state": "resolved_strong_declared",
        "evidence_profile": {"bibliographic_adjudication": {
            "identity_status": identity, "refutations": [] if refutations is None else refutations,
        }},
        "matched_title": "Example Study",
        "matched_author_records": records,
        "selected_metadata_receipt": {
            "version": 1, "provider": "crossref",
            "record_identity": {"scheme": "doi", "value": DOI},
            "selected_title": "Example Study",
            "selected_identifiers": [{"scheme": "doi", "value": DOI}],
            "author_projection": {
                "source_field": "author", "source_array_present": True,
                "source_item_count": len(records), "retained_source_indexes": list(range(len(records))),
                "projection_lossless": True, "order_preserved": True,
                "records": records,
            },
            "venue_variants": [],
        },
    }


def _reference(names) -> dict:
    byline = ", ".join(names[:-1]) + ", and " + names[-1]
    ref = _make_reference(1, f"{byline}. Example Study. In Example Conference, 2025. https://doi.org/{DOI}")
    assert ref["bibliographic_parse"]["reader"] == "closed-byline"
    return ref


def _authors(ref, resolution=None):
    return reconcile_bibliographic_metadata(ref, resolution or _resolution())["fields"]["authors"]


def _insert(index):
    return [*PUBLISHED[:index], FOREIGN, *PUBLISHED[index:]]


@pytest.mark.parametrize("names", [
    [PUBLISHED[0], PUBLISHED[2], PUBLISHED[3]],  # internal author omitted
    PUBLISHED[:3],  # terminal author omitted
    PUBLISHED[1:],  # first author omitted
    [PUBLISHED[0], PUBLISHED[2]],  # two of four, sharing the first author
    PUBLISHED[:2],  # truncation to the first authors without et al.
], ids=[
    "internal-omitted", "terminal-omitted", "first-omitted", "two-of-four", "truncated",
])
def test_closed_byline_with_missing_authors_is_a_mismatch(names):
    field = _authors(_reference(names))
    assert (field["status"], field["reason"]) == ("mismatch", "authors_mismatch")
    assert field["provenance"]["provider"] == "crossref"


def test_closed_bibtex_byline_with_an_extra_author_stays_unverified():
    # The record may be a partial Crossref deposit: without corroboration it is no accusation.
    names = _insert(4)
    ref = {
        "id": "r1", "title": "Example Study", "authors": names, "first_author": names[0],
        "year": 2025, "doi": DOI,
        "raw_entry": (
            "@inproceedings{k, title={Example Study}, "
            f"author={{{' and '.join(names)}}}, year={{2025}}, booktitle={{Example Conference}}, "
            f"doi={{{DOI}}}}}"
        ),
    }
    _assert_stays_unverified(ref)


def _assert_stays_unverified(ref, resolution=None):
    field = _authors(ref, resolution)
    assert (field["status"], field["reason"]) != ("mismatch", "authors_mismatch")
    assert field["status"] == "unverified"


def test_et_al_on_the_cited_side_stays_unverified():
    ref = _make_reference(1, f"William White, Robert Evans, et al. Example Study. In Example Conference, 2025. https://doi.org/{DOI}")
    _assert_stays_unverified(ref)


def test_et_al_on_the_record_side_stays_unverified():
    records = [*_records(PUBLISHED[:3]), {"name": "et al."}]
    _assert_stays_unverified(_reference(PUBLISHED[:2]), _resolution(records))


def test_reader_without_closure_proof_stays_unverified():
    ref = _reference(_insert(4))
    ref.pop("bibliographic_parse")
    _assert_stays_unverified(ref)


def test_collective_author_on_the_record_stays_unverified():
    records = [*_records(PUBLISHED[:3]), {"name": "The ATLAS Collaboration"}]
    _assert_stays_unverified(_reference(PUBLISHED[:2]), _resolution(records))


@pytest.mark.parametrize("flag", ["projection_lossless", "order_preserved"])
def test_lossy_or_unordered_projection_stays_unverified(flag):
    resolution = _resolution()
    resolution["selected_metadata_receipt"]["author_projection"][flag] = False
    _assert_stays_unverified(_reference(_insert(4)), resolution)


def test_source_item_count_beyond_the_records_stays_unverified():
    resolution = _resolution()
    resolution["selected_metadata_receipt"]["author_projection"]["source_item_count"] += 1
    _assert_stays_unverified(_reference(_insert(4)), resolution)


def test_undetermined_name_comparison_stays_unverified():
    # "Ann Lee" against a record given "Lee" / family "Ann" is undetermined, not different.
    records = [*_records(PUBLISHED[:2]), {"name": "Lee Ann", "given": "Lee", "family": "Ann"}]
    ref = _reference([PUBLISHED[0], PUBLISHED[1], "Ann Lee", FOREIGN])
    resolution = _resolution(records)
    _assert_stays_unverified(ref, resolution)


def test_non_crossref_provider_stays_unverified():
    resolution = _resolution()
    resolution["via"] = "openalex_search"
    resolution["selected_metadata_receipt"]["provider"] = "openalex"
    resolution["selected_metadata_receipt"]["author_projection"]["source_field"] = "authorships"
    _assert_stays_unverified(_reference(_insert(4)), resolution)


@pytest.mark.parametrize("identity", ["not_identified", "identified_with_errors"])
def test_identity_not_identified_stays_unverified(identity):
    resolution = _resolution(identity=identity)
    field = reconcile_bibliographic_metadata(_reference(_insert(4)), resolution)["fields"].get("authors")
    assert field is None or field["status"] != "mismatch"


def test_name_shared_with_the_extra_author_stays_unverified():
    # The extra cited name could be a spelling of a listed author.
    ref = _reference([*PUBLISHED, "E. Stone"])
    _assert_stays_unverified(ref)


# A refuted first author without an authors row (c09: "Ricci, A., et al.").

C09 = f"Ricci, A., et al. (2017). Example Study. Statistics in Medicine, 36(5), 800-812. https://doi.org/{DOI}"
REFUTATION = {
    "kind": "author_mismatch", "field": "author", "cited_value": "ricci",
    "observed_value": "white", "source": "crossref", "basis": "test",
}


def _c09_reference() -> dict:
    # The authors are cleared so the case does not depend on how Parse reads this style.
    return {**_make_reference(1, C09), "authors": None, "first_author": None}


def _c09_resolution(refutations):
    return _resolution(refutations=refutations, identity="identified_with_errors")


def test_refuted_first_author_without_authors_row_is_unverified_not_consistent():
    ref = _c09_reference()
    report = reconcile_bibliographic_metadata(ref, _c09_resolution([REFUTATION]))
    field = report["fields"]["authors"]
    assert (field["cited"], field["observed"]) == ("ricci", "white")
    assert (field["status"], field["reason"]) == ("unverified", "author_list_scope_unqualified")
    assert field["provenance"]["provider"] == "crossref"
    assert report["status"] == "UNVERIFIED"
    assert report["complete"] is False
    assert validate(copy.deepcopy(report)) == report


def test_refuted_first_author_without_observed_value_keeps_the_row():
    refutation = {**REFUTATION, "observed_value": None}
    field = reconcile_bibliographic_metadata(
        _c09_reference(), _c09_resolution([refutation]),
    )["fields"]["authors"]
    assert (field["cited"], field["observed"]) == ("ricci", None)


def test_no_refutation_leaves_the_report_without_an_authors_row():
    report = reconcile_bibliographic_metadata(_c09_reference(), _c09_resolution([]))
    assert "authors" not in report["fields"]


def test_refutation_without_cited_value_adds_no_row():
    refutation = {**REFUTATION, "cited_value": " "}
    report = reconcile_bibliographic_metadata(_c09_reference(), _c09_resolution([refutation]))
    assert "authors" not in report["fields"]


# A cited byline that lists authors the record lacks is not accused (review finding 2).

@pytest.mark.parametrize("index", [4, 2, 0], ids=["end", "middle", "first"])
def test_cited_authors_the_record_lacks_stay_unverified_without_corroboration(index):
    field = _authors(_reference(_insert(index)))
    assert (field["status"], field["reason"]) == ("unverified", "author_list_count_difference")


def test_partial_crossref_deposit_is_not_accused():
    resolution = _resolution(_records(PUBLISHED[:1]))
    field = _authors(_reference(PUBLISHED), resolution)
    assert (field["status"], field["reason"]) == ("unverified", "author_list_count_difference")


def test_misread_trailing_token_is_not_accused():
    ref = _reference([*PUBLISHED, "PhD Student"])
    field = _authors(ref)
    assert (field["status"], field["reason"]) == ("unverified", "author_list_count_difference")


def test_a_single_record_author_never_supports_a_count_accusation():
    resolution = _resolution(_records(PUBLISHED[:1]))
    _assert_stays_unverified(_reference(PUBLISHED[:1] + [FOREIGN, "Ana Pires"]), resolution)


def test_an_empty_cited_list_embeds_nowhere():
    from core.resolve.biblio_author_count_rules import _ordered_unique_embedding

    assert _ordered_unique_embedding([], PUBLISHED) is False
    assert _ordered_unique_embedding(PUBLISHED[:2], PUBLISHED) is True
