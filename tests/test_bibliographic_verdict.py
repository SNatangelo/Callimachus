# tests/test_bibliographic_verdict.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Total mapping of the graded bibliographic verdict projection."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from core.resolve.biblio_reason_class import _TABLE
from core.resolve.bibliographic_verdict import FINDING_CODES, LEVEL_CODES, _future_year_finding, bibliographic_verdict

ROOT = Path(__file__).resolve().parents[1]


def _row(tag, fields=None, **extra):
    row = {"reference_status_tag": tag, "status": "resolved", **extra}
    if fields is not None:
        row["bibliographic_integrity"] = {"status": "X", "fields": fields}
    return row


def _field(status, reason="r", cited="a", observed="b"):
    return {"status": status, "reason": reason, "cited": cited, "observed": observed}


MATCH = {"title": _field("match", "title_match", "T", "T")}


@pytest.mark.parametrize("tag,level,code", [
    ("suspected_fabricated", 5, "suspected_fabricated"),
    ("verified_with_identifier_error", 4, "identifier_error_work_found"),
    ("identifier_error_unresolved", 4, "identifier_error_work_unconfirmed"),
    ("identifier_error_weak_metadata", 4, "identifier_error_work_unconfirmed"),
    ("confirmed_by_user_source", 1, "confirmed_by_user_source"),
    ("verified", 1, "verified"),
    ("weakly_verified", 2, "identified_without_identifier"),
    ("weak_metadata_match", 0, "not_verified"),
    ("unverified", 0, "not_verified"),
    ("unverified_low_indexability", 0, "not_verified"),
    ("some_future_tag", 0, "not_verified"),
    (None, 0, "not_verified"),
])
def test_identity_tags_map_totally(tag, level, code):
    verdict = bibliographic_verdict(_row(tag, MATCH))
    assert (verdict["level"], verdict["code"]) == (level, code)
    assert LEVEL_CODES[code] == level


def _unconfirmed_future_year(tag="weak_metadata_match", cited="2034", title="Cold posteriors",
                             matched_title="Cold Posteriors", reason="year_in_future",
                             raw_entry="Aitchison, L. Cold posteriors. In ICLR, {}.", **match):
    row = _row(tag, {"title": _field("not_assessed", "no_selected_metadata", None, None),
                     "year": _field("unverified", reason, cited, None)},
               matched_title=matched_title, evidence_profile={"metadata_match": {
                   "author_match": True, "year_match": False, "matched_year": 2021, **match}})
    return bibliographic_verdict(row, reference={
        "title": title, "raw_entry": raw_entry and raw_entry.replace("{}", cited)})


@pytest.mark.parametrize("tag", ["weak_metadata_match", "unverified", "unverified_low_indexability"])
def test_a_future_year_contradicted_by_a_record_of_the_same_work_is_a_field_error(tag):
    assert _unconfirmed_future_year(tag) == {"level": 3, "code": "field_error", "findings": [
        {"code": "year_in_future", "params": {"field": "year", "cited": "2034", "registered": "2021"}}]}


@pytest.mark.parametrize("raw_entry", [
    "Aitchison, L. (2034). Cold posteriors. ICLR.",
    "Aitchison, L. (2034a, May). Cold posteriors. ICLR.",
    "Jun Li. 2034. Cold posteriors. In ICLR.",
    "Aitchison L. Cold posteriors. N Engl J Med. 2034;380:1-9.",
    "Aitchison L. Cold posteriors. N Engl J Med. 2034 May 3;380:1-9.",
    'L. Aitchison, "Cold posteriors," in Proc. Learn. (ICLR), 2034, pp. 1-9.',
    'L. Aitchison, "Cold posteriors," Nature, vol. 412, pp. 20-45, 2034.',
    "Aitchison, L. Cold posteriors. Oxford: Press; 2034.",
    "Aitchison, L. Cold posteriors. Nature. 2034.",
    "@article{a, title={Cold posteriors}, author={Aitchison, L.}, year = {2034}}",
    "@article{a, title={Cold posteriors}, author={Aitchison, L.}, YEAR = {2034}}",
    "Aitchison, L. Cold posteriors. In Advances in Neural Information Processing Systems, volume 33, 2034.",
    "Aitchison, L. Cold posteriors. arXiv preprint arXiv:2101.00001, 2034.",
    'L. Aitchison, "Cold posteriors," in Proc. ICLR, Vienna, Austria, 3 May 2034, p. 1.',
    'L. Aitchison, "Cold posteriors," Nature, p. 12, 2034.',
    'L. Aitchison, "Cold posteriors," Nature, vol. 12, no. 3, pp. 1-9, Sep. 2034.',
    'L. Aitchison, "Cold posteriors," in Proc. ICLR, Vienna, Austria, May 2034, pp. 1-9.',
    "Aitchison, L. Cold posteriors. Nature 412, no. 3 (May 2034): 20-45.",
    "Aitchison, L. Cold posteriors. Nature, vol. 412, no. 3, 2034, pp. 20-45.",
    "Aitchison L. Cold posteriors. Brain. 2034 Mar 3.",
    "Aitchison L. Cold posteriors. Lancet 2034; 380: 1-9.",
    "Aitchison L. Cold posteriors. Sci Rep. 2034;9(1):12.",
    "Aitchison, L. Cold posteriors. In ICLR, 2034",
    # Digits inside longer numbers are neither year.
    "Aitchison, L. (2034). Cold posteriors. Nature, e12034, 20345.",
    "Aitchison, L. (2034). Cold posteriors. Nature, e12021, 20215.",
    # The record's year inside a DOI does not say when the entry dates the work.
    "Aitchison, L. Cold posteriors. In CVPR, 2034. https://doi.org/10.1109/CVPR.2021.00751",
])
def test_a_future_year_printed_as_a_date_is_a_field_error(raw_entry):
    assert _unconfirmed_future_year(raw_entry=raw_entry)["level"] == 3


@pytest.mark.parametrize("raw_entry", [
    # A number that names the containing work, a URL or a DOI.
    "Aitchison, L. Cold posteriors. In: Roadmap 2034. Paris: IEA. doi:10.1787/2034-en",
    "Aitchison, L. Cold posteriors. In: Roadmap 2034. Paris: IEA. https://www.iea.org/reports/roadmap-2034",
    "Aitchison, L. Cold posteriors, 2034. In: Roadmap 2034. Paris: IEA.",
    "Aitchison, L. Cold posteriors. In: World Energy Outlook (WEO) 2034. Paris: IEA.",
    "Aitchison, L. Cold posteriors. In: Strategy Kazakhstan-2034. Astana.",
    "Aitchison, L. Cold posteriors. In: «Agenda-2034». New York: UN.",
    "Aitchison, L. Cold posteriors. Paris: OECD (Agenda 2034).",
    "Aitchison, L. Cold posteriors. Paris: OECD (2034 Agenda).",
    "Aitchison, L. Cold posteriors. www.iea.org/2034 (accessed 3 May 2026).",
    # A report, article, issue or page number.
    "Aitchison, L. Cold posteriors. Tech. Rep. 2034, MIT.",
    "Aitchison, L. Cold posteriors. NBER Working Paper No. 2034.",
    "Aitchison, L. Cold posteriors. Working Pap. 2034. Cambridge, MA.",
    "Aitchison, L. Cold posteriors. Bull. 2034, Smithsonian.",
    "Aitchison, L. Cold posteriors. Sci. Rep. 9, Art. no. 2034.",
    "Aitchison, L. Cold posteriors. RFC-2034.",
    "Aitchison, L. Cold posteriors. J. Foo 12(2034), 4-9.",
    "Aitchison, L. Cold posteriors. Phys. Rev. Lett. 77, 2034.",
    "Aitchison, L. Cold posteriors. Nature 412, pp. 2034-2045.",
    "Aitchison, L. Cold posteriors. J. Chem. Phys. 150:2034-2041.",
    "Aitchison, L. Cold posteriors. Blood 110(11), Abstr. 2034.",
    "Aitchison, L. Cold posteriors. U.S. Geol. Surv. Bull. 2034; 45 p.",
    "Aitchison, L. Cold posteriors. Technical Report. 2034. MIT.",
    "Aitchison, L. Cold posteriors. MIT Technical Report (2034).",
    "Aitchison, L. Cold posteriors. In: Energy Roadmap, 2034. Brussels: European Commission.",
    "Aitchison, L. Cold posteriors. ISO Standard, 2034.",
    "Aitchison, L. Cold posteriors. Discussion Paper, 2034.",
    "Aitchison, L. Cold posteriors. Smithsonian Publ. 2034, Washington.",
    # Volume, issue, page of a series; "J. Am. Chem. Soc. 2034, 136, 1234" looks the same.
    "Aitchison, L. Cold posteriors. Proc. SPIE 2034, 123, 130.",
    "Aitchison, L. Cold posteriors. J. Phys.: Conf. Ser. 2034, 1, 012001.",
    "Aitchison, L. Cold posteriors. J. Foo 77 2034;380:1.",
    # A number before the title that is not the date.
    "Aitchison, L. Roadmap 2034. Cold posteriors. ICLR.",
    "Aitchison, L. 2034 members of MIT. Cold posteriors. ICLR.",
    # The entry prints the record's year too, or the one next to it.
    "Aitchison, L. (2034). Cold posteriors. Nature, 2021.",
    "Aitchison, L. (2034). Cold posteriors. Nature, 2020.",
    "Aitchison, L. (2034). Cold posteriors. Nature, 2022.",
])
def test_a_future_number_that_may_not_be_the_date_stays_grey(raw_entry):
    assert _unconfirmed_future_year(raw_entry=raw_entry)["level"] == 0


@pytest.mark.parametrize("registered,level", [(2025, 0), (2026, 0), (2031, 0), (2032, 3)])
def test_a_nepalese_date_with_a_late_record_stays_grey(registered, level):
    raw_entry = "Aitchison, L. ({}). Cold posteriors. Kathmandu: Sajha Prakashan."
    assert _unconfirmed_future_year(cited="2081", matched_year=registered, raw_entry=raw_entry)["level"] == level


@pytest.mark.parametrize("case", [
    {"title": "Europe 2030", "matched_title": "Europe 2030", "cited": "2030"},  # a title number
    {"title": "Blade Runner", "matched_title": "Blade Runner 2049", "cited": "2049"},
    {"title": "Europe", "matched_title": "Europe 2030", "cited": "2030"},  # the title was cut before it
    {"cited": "2081", "matched_year": 2024},  # Bikram Sambat
    {"cited": "2078"},
    {"cited": "2081", "matched_year": 2019},  # Bikram Sambat, a record of an earlier edition
    {"cited": "2050", "raw_entry": "Aitchison, L. Cold posteriors. In: Roadmap {}. Paris: IEA."},
    {"raw_entry": None},
    {"matched_title": None, "author_match": None, "year_match": None, "matched_year": None},  # no record
    {"matched_title": "Warm posteriors"},
    {"author_match": False},
    {"author_match": None},
    {"title": None},
    {"matched_year": 2035},
    {"matched_year": 2034},
    {"year_match": None},
    {"reason": "year_relation_unverified", "cited": "2019"},  # a preprint or edition year
    {"tag": "some_future_tag"},
])
def test_an_unconfirmed_future_year_without_that_proof_stays_grey(case):
    assert _unconfirmed_future_year(**case) == {"level": 0, "code": "not_verified", "findings": []}


@pytest.mark.parametrize("tag,level", [("identifier_error_unresolved", 4), ("suspected_fabricated", 5)])
def test_a_future_year_never_lowers_a_stronger_verdict(tag, level):
    assert _unconfirmed_future_year(tag)["level"] == level


def test_missing_or_malformed_resolve_is_grey():
    for resolve in (None, {}, "x", []):
        assert bibliographic_verdict(resolve) == {"level": 0, "code": "not_verified", "findings": []}


def test_unknown_tag_with_matching_fields_is_never_green():
    verdict = bibliographic_verdict(_row("verified_by_magic", MATCH))
    assert verdict["level"] == 0


def test_retracted_is_red_whatever_the_tag():
    verdict = bibliographic_verdict(_row("verified", MATCH, retracted=True))
    assert (verdict["level"], verdict["code"]) == (5, "retracted")


@pytest.mark.parametrize("field,status,reason,expected", [
    *[(field, "mismatch", reason, 3 if cls == "substantive" else 2)
      for (field, reason), cls in _TABLE.items()],
    ("title", "mismatch", "never_seen_reason", 3),
    ("venue", "mismatch", "venue_dblp_confirmed", 3),
    ("arxiv", "version_difference", "explicit_arxiv_version_difference", 2),
    ("year", "version_difference", "published_version_year", 3),  # unclassified: fail closed
    ("title", "identity_conflict", "bound_doi_title_conflict", 4),
    ("venue", "unverified", "venue_acronym_unrecognised", 2),
    ("year", "not_assessed", "no_selected_metadata", 2),
    ("year", "unverified", "year_in_future", 3),
    ("year", "unverified", "year_relation_unverified", 2),
    ("title", "invented_status", "r", 3),
])
def test_field_status_and_class_on_verified_row(field, status, reason, expected):
    fields = {**MATCH, field: _field(status, reason)} if field != "title" else {field: _field(status, reason)}
    verdict = bibliographic_verdict(_row("verified", fields))
    assert verdict["level"] == expected
    assert verdict["findings"], "every non-match field carries a note"


def test_identity_conflict_is_bound_doi_title_conflict():
    verdict = bibliographic_verdict(_row("verified", {"title": _field("identity_conflict", "bound_doi_title_conflict")}))
    assert verdict["code"] == "bound_doi_title_conflict"
    assert verdict["findings"][0]["code"] == "field_identity_conflict"


def _count_difference(cited, observed):
    return bibliographic_verdict(_row("verified", {**MATCH, "authors": _field(
        "unverified", "author_list_count_difference", cited, observed)}))


def test_leading_authors_with_later_ones_omitted_are_light_green():
    verdict = _count_difference("Smith, A; Jones, B", "Smith, A; Jones, B; Lee, C; Park, D; Kim, E")
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
    assert verdict["findings"] == [{"code": "authors_leading_prefix", "params": {"cited": 2, "registered": 5}}]


@pytest.mark.parametrize("cited,observed", [
    # HALLMARK partial_author_list: a middle author skipped.
    ("David Acuna; Marc T. Law; Sanja Fidler", "David Acuna; Marc T Law; Guojun Zhang; Sanja Fidler"),
    ("Ali Jahanian; Xavier Puig; Phillip Isola", "Ali Jahanian; Xavier Puig; Yonglong Tian; Phillip Isola"),
    ("Jones, B; Smith, A", "Smith, A; Jones, B; Lee, C"),  # reordered
    ("Smith, A; Park, D", "Smith, A; Jones, B; Lee, C"),  # first one right, then a skip
])
def test_skipped_or_reordered_authors_are_a_field_error(cited, observed):
    verdict = _count_difference(cited, observed)
    assert (verdict["level"], verdict["code"]) == (3, "field_error")
    assert verdict["findings"][0]["code"] == "authors_not_leading_prefix"


@pytest.mark.parametrize("cited", [
    "Smith JA; Doe A", "Smith J; Doe A", "Smith J.A.; Doe A.", "Smith J A; Doe A",
])
@pytest.mark.parametrize("observed", [
    "John A. Smith; Alice Doe; Bob Roe", "Smith, John A; Doe, Alice; Roe, Bob",
])
def test_vancouver_leading_authors_are_not_a_field_error(cited, observed):
    verdict = _count_difference(cited, observed)
    assert verdict["level"] == 2
    assert verdict["findings"][0]["code"] in {"authors_leading_prefix", "authors_count_differs"}


@pytest.mark.parametrize("cited", [
    "Smith JA; Roe B",  # Doe skipped
    "Doe A; Smith JA",  # reordered
    "Smith KA; Doe A",  # another given name
    "Brown JA; Doe A",
])
def test_vancouver_skipped_reordered_or_wrong_authors_are_a_field_error(cited):
    verdict = _count_difference(cited, "John A. Smith; Alice Doe; Bob Roe")
    assert verdict["level"] == 3
    assert verdict["findings"][0]["code"] == "authors_not_leading_prefix"


@pytest.mark.parametrize("cited,registered", [
    ("Öztürk Ö", "Öztürk, Ömer"),
    ("Çelik ŞA", "Çelik, Şule A."),
    ("Chang M-W", "Chang, Ming-Wei"),
    ("Lee J-H", "Lee, Jae-Hyun"),
    ("Smith JA Jr", "Smith, John A., Jr."),
    ("Tolkien JRRT", "Tolkien, John R. R. T."),
])
def test_vancouver_initials_with_diacritics_hyphens_or_suffix(cited, registered):
    verdict = _count_difference(f"{cited}; Jones B", f"{registered}; Jones, Bob; Lee, Carl")
    assert (verdict["level"], verdict["findings"][0]["code"]) == (2, "authors_leading_prefix")
    verdict = _count_difference(f"{cited}; Jones B", f"{registered}; Lee, Carl; Jones, Bob")
    assert (verdict["level"], verdict["findings"][0]["code"]) == (3, "authors_not_leading_prefix")


@pytest.mark.parametrize("cited,registered", [
    ("Öztürk A", "Öztürk, Ömer"), ("Smith JA Jr", "Smith, John A., Sr."), ("Tolkien JRRX", "Tolkien, John R. R. T."),
])
def test_vancouver_wrong_initial_or_suffix_stays_a_field_error(cited, registered):
    assert _count_difference(f"{cited}; Jones B", f"{registered}; Jones, Bob; Lee, Carl")["level"] == 3


def test_author_count_difference_without_comparable_names_keeps_the_neutral_note():
    verdict = _count_difference("Smith; Jones", "Smith, A; Jones, B; Lee, C")
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
    assert verdict["findings"] == [{"code": "authors_count_differs", "params": {"cited": 2, "registered": 3}}]


_ONE_LETTER_CASES = [
    # One letter of a given name of four or more: a transliteration or a slip.
    ("Sergei Levine", "Levine, Sergey", 2),
    ("Eric Brynjolfsson", "Erik Brynjolfsson", 2),
    ("Sarah Hooker", "Hooker, Sara", 2),
    ("Phillip S. Yu", "Yu, Philip S.", 2),
    ("Phillip Yu", "Yu, Philip S.", 2),
    # Two transcriptions of one name, more than one letter apart.
    ("Aleksandr Ivanov", "Ivanov, Alexander", 2),
    ("Dmitry Petrov", "Petrov, Dmitrii", 2),
    ("Yuri Burda", "Iurii Burda", 2),
    ("Yulia Burda", "Iuliia Burda", 2),
    ("Maria Burda", "Burda, Mariya", 2),
    ("Sasha Burda", "Burda, Alexander", 3),
    ("Yulia Burda", "Burda, Yana", 3),
    ("Alexey Dosovitskiy", "Dosovitskiy, Aleksei", 2),
    ("Evgenii Orlov", "Orlov, Yevgeny", 2),
    ("Muhammad Ali", "Ali, Mohamed", 2),
    ("Alexey Ivanov", "Ivanov, Alexander", 3),
    # Different names in pinyin.
    ("Youming Li", "Li, Juming", 3),
    ("Yunji Li", "Li, Junyi", 3),
    ("Huai Li", "Li, Huaiyi", 3),
    ("Elena Rossi", "Rossi, Alana", 3),
    ("Jiaxin Li", "Li, Yaxuan", 3),
    # Another middle name, another family, a short name, or two letters.
    ("Phillip S. Yu", "Yu, Philip T.", 3),
    ("Sergei Levine", "Lavine, Sergey", 3),
    ("Fei Zhang", "Zhang, Wei", 3),
    ("Jun Li", "Li, Jin", 3),
    ("Yang Li", "Li, Yan", 3),
    ("Goran Duck", "Duck, Geraint", 3),
    ("Steven Smith", "Smith, Stephen", 3),
]


@pytest.mark.parametrize("cited,registered,level", [
    *_ONE_LETTER_CASES, ("Jon Burda", "Burda, John", 2), ("Volodymyr Burda", "Burda, Vlad", 2)])
def test_one_letter_given_name_variant_in_a_leading_author_is_a_note(cited, registered, level):
    verdict = _count_difference(f"{cited}; Ann Jones", f"{registered}; Jones, Ann; Lee, Carl")
    code = "authors_count_differs" if level == 2 else "authors_not_leading_prefix"
    assert (verdict["level"], verdict["findings"][0]["code"]) == (level, code)


@pytest.mark.parametrize("cited,registered,level", _ONE_LETTER_CASES)
def test_one_letter_given_name_variant_in_a_full_list_is_a_note(cited, registered, level):
    fields = {**MATCH, "authors": _field(
        "mismatch", "authors_mismatch", f"{cited}; A. Jones", f"{registered}; Jones, Ann")}
    verdict = bibliographic_verdict(_row("verified", fields))
    code = "field_difference_innocuous" if level == 2 else "field_mismatch"
    assert (verdict["level"], verdict["findings"][0]["code"]) == (level, code)


@pytest.mark.parametrize("cited,registered", [
    ("Maria Rossi", "Rossi, Mario; Rossi, Maria"),  # the first author skipped
    ("Maria Rossi; Mario Rossi", "Rossi, Mario; Rossi, Maria; Lee, Carl"),  # reordered
    ("Sergei Levine; Bob Roe", "Levine, Sergey; Jones, Ann; Roe, Bob"),  # a variant, then a skip
])
def test_one_letter_variant_never_hides_a_skipped_or_reordered_author(cited, registered):
    verdict = _count_difference(cited, registered)
    assert (verdict["level"], verdict["findings"][0]["code"]) == (3, "authors_not_leading_prefix")


@pytest.mark.parametrize("cited,registered", [
    ("Maria Rossi; Mario Rossi", "Rossi, Mario; Rossi, Maria"),
    ("Jone Roe; Jane Roe", "Roe, Jane; Roe, Jane"),
    ("Sergei Levine; Dana Stone", "Levine, Sergey; Jones, Ann"),
    ("John Smith Jr.", "J. Jones Jr."),  # another family name, no variant at all
    ("Ann Lee; John Smith Jr.", "Ann Lee; J. Jones Jr."),
])
def test_one_letter_variant_in_a_full_list_keeps_other_differences(cited, registered):
    fields = {**MATCH, "authors": _field("mismatch", "authors_mismatch", cited, registered)}
    assert bibliographic_verdict(_row("verified", fields))["level"] == 3


@pytest.mark.parametrize("cited,level", [
    ("J. Hernandez", 2), ("Hernandez, J.", 2), ("M. Hernandez", 3), ("J. Fernandez", 3),
])
def test_half_of_a_double_surname_is_a_note(cited, level):
    verdict = _count_difference(f"{cited}; Ann Jones", "José Hernández-Orallo; Ann Jones; Carl Lee")
    assert verdict["level"] == level


def _verified_future_year(raw_entry, cited, registered, title="Cold posteriors"):
    fields = {**MATCH, "year": _field("unverified", "year_in_future", cited, registered)}
    return bibliographic_verdict(
        _row("verified", fields), reference={"title": title, "raw_entry": raw_entry})


@pytest.mark.parametrize("raw_entry,cited,registered", [
    # The number is a volume and the entry prints the record's year as well.
    ("A. Roe. Cold posteriors. J. Phys.: Conf. Ser. 2090 (2021) 012034.", "2090", "2021"),
    ("A. Roe. Cold posteriors. Journal of Physics: Conference Series 2090, 012034 (2021).", "2090", "2021"),
    ("A. Roe. Cold posteriors. AIP Conf. Proc. 2090, 020001 (2019).", "2090", "2019"),
    # A volume or a report number with no year.
    ("A. Roe. Cold posteriors. Lecture Notes in Computer Science 2045, Springer, pp 495-511.", "2045", "2001"),
    ("A. Roe. Cold posteriors. Proc. SPIE 2034, 123-130.", "2034", "1993"),
    ("A. Roe. Cold posteriors. Technical Report 2031, Department of Statistics.", "2031", "1998"),
    # Nepal's calendar.
    ("Roe, A. (2081). Cold posteriors. Kathmandu: Sajha.", "2081", "2024"),
])
def test_a_number_that_may_not_be_the_year_is_no_error_of_a_verified_work(raw_entry, cited, registered):
    verdict = _verified_future_year(raw_entry, cited, registered)
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
    assert {"code": "field_unverified", "params": {"field": "year"}} in verdict["findings"]


@pytest.mark.parametrize("raw_entry", [
    "Roe, A. (2034). Cold posteriors. ICLR.",
    "A. Roe. Cold posteriors. In ICLR, 2034.",
    "Roe A. Cold posteriors. Lancet 2034;380:1-9.",
])
def test_a_future_date_of_a_verified_work_stays_a_field_error(raw_entry):
    verdict = _verified_future_year(raw_entry, "2034", "2021")
    assert (verdict["level"], verdict["findings"][0]["code"]) == (3, "year_in_future")


@pytest.mark.parametrize("raw_entry,cited,registered", [
    ("Roe, A. (2091). Cold posteriors. ICLR.", "2091", "1991"),  # a century off, no calendar
    ("Roe, A. (2034). Cold posteriors. https://a.org/x. Accessed 3 March 2022.", "2034", "2021"),
    ("Roe, A. (2034). Cold posteriors. Journal of Things, 12, 2020-2031.", "2034", "2021"),
    ("Roe, A. (n.d.). Cold posteriors.", "", "2021"),  # a stored row without a readable year
])
def test_only_a_date_or_a_calendar_excuses_a_future_year(raw_entry, cited, registered):
    assert _verified_future_year(raw_entry, cited, registered)["level"] == (3 if cited else 2)


@pytest.mark.parametrize("entry", [
    "Published 2021-03-04.", "In Highly Cited Papers 2021.", "Accessed 3 March 2022."])
def test_a_second_date_keeps_the_future_year_of_an_unconfirmed_work_undecided(entry):
    raw_entry = f"Roe, A. (2034). Cold posteriors. {entry}"
    assert _verified_future_year(raw_entry, "2034", "2021")["level"] == (3 if "Accessed" in entry else 2)
    # With no work confirmed, any other printed date leaves the number undecided.
    match = {"metadata_match": {"author_match": True, "year_match": False, "matched_year": "2021"}}
    year = {"year": _field("unverified", "year_in_future", "2034", "")}
    resolve = {"bibliographic_integrity": {"fields": year}, "evidence_profile": match, "matched_title": "Cold posteriors"}
    reference = {"title": "Cold posteriors", "raw_entry": raw_entry}
    assert _future_year_finding(resolve, reference) is None
    reference["raw_entry"] = "Roe, A. (2034). Cold posteriors."
    assert _future_year_finding(resolve, reference)


def test_a_long_run_of_digits_is_read_at_once():
    started = time.monotonic()
    _verified_future_year("Roe, A. (2034). Cold posteriors. " + "7" * 60_000, "2034", "2021")
    assert time.monotonic() - started < 5


def test_a_longer_cited_list_is_not_judged_by_prefix():
    verdict = _count_difference("Smith, A; Jones, B; Lee, C", "Smith, A; Jones, B")
    assert verdict["findings"][0]["code"] != "authors_not_leading_prefix"


def test_corroborated_terminal_omission_is_named_a_truncated_list():
    fields = {**MATCH, "authors": _field(
        "mismatch", "authors_terminal_omission_corroborated_edition", "Smith, A; Jones, B",
        "Smith, A; Jones, B; Lee, C",
    )}
    verdict = bibliographic_verdict(_row("verified", fields))
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
    assert verdict["findings"] == [{"code": "authors_truncated", "params": {"cited": 2, "registered": 3}}]


def test_weakly_verified_with_substantive_mismatch_is_yellow():
    fields = {"year": _field("mismatch", "qualified_year_mismatch", "2021", "2022")}
    verdict = bibliographic_verdict(_row("weakly_verified", fields))
    assert (verdict["level"], verdict["code"]) == (3, "field_error")
    assert verdict["findings"] == [{"code": "field_mismatch", "params": {
        "field": "year", "cited": "2021", "registered": "2022",
    }}]


def test_weakly_verified_with_innocuous_difference_stays_light_green():
    fields = {"authors": _field("mismatch", "authors_order_mismatch")}
    verdict = bibliographic_verdict(_row("weakly_verified", fields))
    assert (verdict["level"], verdict["code"]) == (2, "verified_minor_error")


def test_verified_without_field_assessment_is_not_plain_green():
    verdict = bibliographic_verdict(_row("verified"))
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
    assert verdict["findings"] == [{"code": "fields_not_checked", "params": {}}]


def test_red_text_comes_only_from_refutation_kinds():
    plain = bibliographic_verdict(_row("suspected_fabricated", MATCH))
    assert plain["findings"] == []
    refuted = bibliographic_verdict(_row("suspected_fabricated", None, evidence_profile={
        "bibliographic_adjudication": {"refutations": [{
            "kind": "identifier_targets_other_work", "field": "doi",
            "cited_value": "10.1/x", "observed_value": "Other work",
        }]},
    }))
    assert refuted["findings"] == [{"code": "identifier_targets_other_work", "params": {
        "field": "doi", "cited": "10.1/x", "observed": "Other work",
    }}]


def test_not_found_labels_are_grey_notes_not_accusations():
    verdict = bibliographic_verdict(
        _row("unverified", None, status="unverified"),
        concern={"level": "elevated_bibliographic_suspicion", "basis": "completed_search_misses",
                 "providers": ["crossref", "openalex"]},
        review_labels=[{"code": "not_found_after_completed_searches", "providers": ["crossref", "openalex"]}],
    )
    assert (verdict["level"], verdict["code"]) == (0, "not_verified")
    assert [item["code"] for item in verdict["findings"]] == [
        "elevated_bibliographic_suspicion", "not_found_after_completed_searches",
    ]
    assert verdict["findings"][1]["params"] == {"searches": ["crossref", "openalex"]}


def test_informational_note_on_verified_row_keeps_it_light_green():
    verdict = bibliographic_verdict(_row("verified", MATCH), review_labels=[{
        "code": "author_list_discrepancy", "missing_cited_authors": ["Doe"],
    }])
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
    assert verdict["findings"] == [{"code": "authors_missing_from_record", "params": {"authors": ["Doe"]}}]


def test_unknown_refutation_kind_is_a_generic_note():
    verdict = bibliographic_verdict(_row("suspected_fabricated", None, evidence_profile={
        "bibliographic_adjudication": {"refutations": [{"kind": "brand_new_kind"}]},
    }))
    assert verdict["findings"] == [{"code": "refutation_recorded", "params": {"kind": "brand_new_kind"}}]


@pytest.mark.parametrize("path,prefix", [
    ("core/report/human/assets/locales/en.json", "verdict."),
    ("core/report/human/assets/locales/it.json", "verdict."),
    ("core/gui/assets/locales/en.json", "verdict_"),
    ("core/gui/assets/locales/it.json", "verdict_"),
])
def test_every_verdict_and_finding_code_is_localised(path, prefix):
    data = json.loads((ROOT / path).read_text(encoding="utf-8"))
    messages = data.get("messages", data)
    finding = f"{prefix}finding{prefix[-1]}"
    missing = [prefix + code for code in LEVEL_CODES if prefix + code not in messages]
    missing += [finding + code for code in FINDING_CODES if finding + code not in messages]
    assert missing == []


def test_gui_sources_cell_uses_graded_label_colour_and_notes():
    from core.gui.sources.table import VERDICT_COLORS, source_verdict

    text = json.loads((ROOT / "core/gui/assets/locales/it.json").read_text(encoding="utf-8"))
    row = {"resolve_status": "resolved", "bibliographic_verdict": {
        "level": 2, "code": "verified_fields_unchecked", "findings": [
            {"code": "authors_truncated", "params": {"cited": 2, "registered": 5}},
            {"code": "not_found_after_completed_searches", "params": {"searches": ["crossref", "openalex"]}},
        ],
    }}
    assert source_verdict(row, text) == (
        "Verificata, campi da controllare", 2,
        "lista autori abbreviata: 2 citati su 5\n"
        "non trovata dopo ricerche completate (crossref, openalex)",
    )
    assert source_verdict({"resolve_status": None}, text) == ("In coda", None, "")
    for verdict in (None, {"level": 1, "code": "invented"}, {"level": True, "code": "verified"}):
        label, level, _notes = source_verdict({"resolve_status": "resolved", "bibliographic_verdict": verdict}, text)
        assert (label, level) == ("Non verificata", 0)
    assert set(VERDICT_COLORS) == set(range(6))


def _refuted(tag, kind, outcome="identified_with_errors", fields=MATCH):
    return _row(tag, fields, evidence_profile={"bibliographic_adjudication": {
        "outcome": outcome, "refutations": [{"kind": kind, "field": "authors"}],
    }})


@pytest.mark.parametrize("kind", ["author_mismatch", "coordinate_mismatch", "year_mismatch"])
def test_verified_with_a_field_refutation_is_a_field_error(kind):
    verdict = bibliographic_verdict(_refuted("verified", kind))
    assert (verdict["level"], verdict["code"]) == (3, "field_error")


@pytest.mark.parametrize("kind", [
    "identifier_not_found", "identifier_targets_other_work",
    "coordinate_occupied_by_other_work", "absent_from_complete_issue", "unknown_new_kind",
])
@pytest.mark.parametrize("tag", ["verified", "weakly_verified"])
def test_verified_with_an_identity_refutation_is_orange(tag, kind):
    verdict = bibliographic_verdict(_refuted(tag, kind))
    assert (verdict["level"], verdict["code"]) == (4, "refuted_by_evidence")


@pytest.mark.parametrize("tag", ["weak_metadata_match", "unverified"])
def test_refuted_outcome_without_fabrication_tag_is_not_grey(tag):
    verdict = bibliographic_verdict(_refuted(tag, "coordinate_occupied_by_other_work", outcome="refuted"))
    assert (verdict["level"], verdict["code"]) == (4, "refuted_by_evidence")


def test_refuted_outcome_without_refutations_stays_grey():
    row = _row("unverified", evidence_profile={"bibliographic_adjudication": {"outcome": "refuted", "refutations": []}})
    assert bibliographic_verdict(row)["level"] == 0


def test_unclassified_version_difference_fails_closed():
    fields = {**MATCH, "venue": _field("version_difference", "some_new_reason")}
    assert bibliographic_verdict(_row("verified", fields))["level"] == 3


def test_count_difference_with_unknown_status_fails_closed():
    fields = {**MATCH, "authors": _field(
        "strange_status", "author_list_count_difference", "Smith, A", "Smith, A; Jones, B")}
    assert bibliographic_verdict(_row("verified", fields))["level"] == 3


def test_cited_venue_other_than_the_doi_registered_container_is_a_field_error():
    fields = {**MATCH, "venue": _field(
        "unverified", "registered_doi_venue_name_differs", "ICML",
        "Advances in Neural Information Processing Systems")}
    verdict = bibliographic_verdict(_row("verified", fields))
    assert (verdict["level"], verdict["code"]) == (3, "field_error")
    assert verdict["findings"][0]["code"] == "venue_differs_from_doi_record"


def test_unrecognised_venue_alias_stays_light_green():
    fields = {**MATCH, "venue": _field("unverified", "venue_alias_unverified", "NIPS'17", "NeurIPS")}
    assert bibliographic_verdict(_row("verified", fields))["level"] == 2


def test_cited_year_in_the_future_is_a_named_field_error():
    year = {**_field("unverified", "year_in_future", cited="2105", observed=None)}
    verdict = bibliographic_verdict(_row("verified", {**MATCH, "year": year}))
    assert verdict["level"] == 3
    assert [f["code"] for f in verdict["findings"]] == ["year_in_future"]
    assert verdict["findings"][0]["params"]["cited"] == "2105"


def _open_list(cited, registered):
    fields = {**MATCH, "authors": _field("unverified", "author_list_open", cited, registered)}
    return bibliographic_verdict(_row("verified", fields))


def test_authors_listed_before_et_al_must_lead_the_registered_byline():
    registered = "Zhang, Susan; Roller, Stephen; Goyal, Naman; Dewan, Christopher"
    verdict = _open_list("Susan Zhang; Stephen Roller", registered)
    assert verdict["level"] == 2
    assert verdict["findings"] == [{"code": "authors_leading_prefix", "params": {"cited": 2, "registered": 4}}]
    for cited in ("Susan Zhang; Naman Goyal", "Stephen Roller; Susan Zhang", "Susan Zhang; Mona Dewan"):
        verdict = _open_list(cited, registered)
        assert (verdict["level"], verdict["findings"][0]["code"]) == (3, "authors_not_leading_prefix")


def test_an_open_list_longer_than_the_record_is_judged_only_when_a_name_differs():
    assert _open_list("Susan Zhang; Stephen Roller", "Zhang, Susan")["findings"] == [
        {"code": "field_unverified", "params": {"field": "authors"}}]
    assert _open_list("Susan Zhang; Stephen Roller", "Goyal, Naman")["level"] == 3


def test_an_open_list_with_incomparable_names_keeps_the_neutral_note():
    verdict = _open_list("Smith; Jones", "Smith, A; Jones, B; Lee, C")
    assert (verdict["level"], verdict["findings"][0]["code"]) == (2, "authors_count_differs")


_MODEM = "MoDem: Accelerating Visual Model-Based Reinforcement Learning"


@pytest.mark.parametrize("field,reason,cited,observed,extra,code", [
    # A small mistake that can be stated.
    ("title", "title_comparison_inconclusive", "Prompt Tuning for Large Models",
     "Prompt Optimization for Large Models", {}, "verified_minor_error"),
    ("year", "year_relation_unverified", "2023", "2020", {"work_type": "preprint"}, "verified_minor_error"),
    ("volume", "coordinates_mismatch", "12", "13", {}, "verified_minor_error"),
    ("pages", "coordinates_mismatch", "220-228", "220-227", {}, "verified_minor_error"),
    # Nothing can be said, or the difference is acceptable.
    ("title", "title_comparison_inconclusive", _MODEM, _MODEM + " with Demonstrations", {},
     "verified_fields_unchecked"),
    ("title", "title_comparison_inconclusive", "Online Algorithms with $varepsilon$ Predictions",
     "Online Algorithms with e Predictions", {}, "verified_fields_unchecked"),
    ("title", "title_comparison_inconclusive", "Vocal traditions of orangutans in Borneo",
     "Vocal traditions of orang-utans in Borneo", {}, "verified_fields_unchecked"),
    ("title", "title_comparison_inconclusive", "La peste nera", "The Black Death", {}, "verified_fields_unchecked"),
    ("title", "title_comparison_inconclusive", "Modelling colour behaviour in urban birds",
     "Modeling color behavior in urban birds", {}, "verified_fields_unchecked"),
    ("year", "year_relation_unverified", "2021", "2020", {"work_type": "preprint"}, "verified_fields_unchecked"),
    ("year", "year_relation_unverified", "1985", "1974", {"via": "openlibrary"}, "verified_fields_unchecked"),
    ("venue", "venue_alias_unverified", "Mach. Learn.", "Machine Learning", {}, "verified_fields_unchecked"),
])
def test_a_light_green_note_says_whether_it_names_a_minor_error(field, reason, cited, observed, extra, code):
    status = "mismatch" if reason == "coordinates_mismatch" else "unverified"
    fields = {**MATCH, field: _field(status, reason, cited, observed)}
    verdict = bibliographic_verdict(_row("weakly_verified" if code == "verified_minor_error" else "verified",
                                         fields, **extra))
    assert (verdict["level"], verdict["code"]) == (2, code)
    named = {"code": "field_difference_innocuous",
             "params": {"field": field, "cited": cited, "registered": observed}}
    assert (named in verdict["findings"]) is (code == "verified_minor_error")


@pytest.mark.parametrize("field,cited,registered", [
    ("volume", "14", "14 Suppl 1"), ("pages", "610-616", "Suppl:610-6"), ("pages", "1-7", "2053168014536533"),
])
def test_another_way_of_counting_pages_is_no_minor_error(field, cited, registered):
    verdict = bibliographic_verdict(_row("verified", {
        **MATCH, field: _field("mismatch", "coordinates_mismatch", cited, registered)}))
    assert (verdict["level"], verdict["code"]) == (2, "verified_fields_unchecked")
