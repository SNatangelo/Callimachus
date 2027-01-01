"""Whether the exact record of a declared DOI is the cited work.

Its title printed in the entry, or its metadata closing a titleless entry,
names it; parsed authors or cited coordinates that contradict it do not.
"""

from __future__ import annotations

import json
import urllib.parse

import pytest

from core.parse.parsing_common import _make_reference, default_parse_references
from core.resolve import pmc_complete_issue
from core.resolve import service as resolve_service
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
from core.resolve.bibliographic_verdict import bibliographic_verdict
from core.resolve.adjudication_doi import (
    _declared_doi_record_contradicts_citation, _registered_title_printed_in_entry,
)
from core.resolve.adjudication_declared_title import (
    declared_article_doi_cited_as_book, declared_short_title_uncorroborated,
)
from core.resolve.matching.entry_closure import entry_closed_by_record


_HIGGS_DOI = "10.1103/PhysRevLett.13.508"
_HIGGS_RECORD = {
    "DOI": _HIGGS_DOI.lower(),
    "type": "journal-article",
    "title": ["Broken Symmetries and the Masses of Gauge Bosons"],
    "author": [{"given": "Peter W.", "family": "Higgs", "sequence": "first"}],
    "issued": {"date-parts": [[1964, 10, 19]]},
    "published-print": {"date-parts": [[1964, 10, 19]]},
    "container-title": ["Physical Review Letters"],
    "short-container-title": ["Phys. Rev. Lett."],
    "volume": "13",
    "issue": "16",
    "page": "508-509",
    "publisher": "American Physical Society (APS)",
}
_OTHER_HIGGS_DOI = "10.1016/0031-9163(64)91136-9"
_OTHER_HIGGS_RECORD = {
    "DOI": _OTHER_HIGGS_DOI,
    "type": "journal-article",
    "title": ["Broken symmetries, massless particles and gauge fields"],
    "author": [{"given": "P.W.", "family": "Higgs", "sequence": "first"}],
    "issued": {"date-parts": [[1964, 9]]},
    "container-title": ["Physics Letters"],
    "short-container-title": ["Physics Letters"],
    "volume": "12",
    "issue": "2",
    "page": "132-133",
    "publisher": "Elsevier BV",
}
_ALPHAFOLD_DOI = "10.1038/s41586-021-03819-2"
_ALPHAFOLD_RECORD = {
    "DOI": _ALPHAFOLD_DOI,
    "type": "journal-article",
    "title": ["Highly accurate protein structure prediction with AlphaFold"],
    "author": [
        {"given": "John", "family": "Jumper", "sequence": "first"},
        {"given": "Richard", "family": "Evans", "sequence": "additional"},
        {"given": "Alexander", "family": "Pritzel", "sequence": "additional"},
        {"given": "Demis", "family": "Hassabis", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2021, 7, 15]]},
    "container-title": ["Nature"],
    "short-container-title": ["Nature"],
    "volume": "596",
    "issue": "7873",
    "page": "583-589",
    "publisher": "Springer Science and Business Media LLC",
}
_RECK_DOI = "10.1056/NEJMoa1606774"
_RECK_RECORD = {
    "DOI": _RECK_DOI.lower(),
    "type": "journal-article",
    "title": ["Pembrolizumab versus Chemotherapy for PD-L1–Positive Non–Small-Cell Lung Cancer"],
    "author": [
        {"given": "Martin", "family": "Reck", "sequence": "first"},
        {"given": "Delvys", "family": "Rodríguez-Abreu", "sequence": "additional"},
        {"given": "Andrew G.", "family": "Robinson", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2016, 11, 10]]},
    "container-title": ["New England Journal of Medicine"],
    "short-container-title": ["N Engl J Med"],
    "volume": "375",
    "issue": "19",
    "page": "1823-1833",
    "publisher": "Massachusetts Medical Society",
}
_GANDHI_DOI = "10.1056/NEJMoa1801005"
_GANDHI_RECORD = {
    "DOI": _GANDHI_DOI.lower(),
    "type": "journal-article",
    "title": ["Pembrolizumab plus Chemotherapy in Metastatic Non–Small-Cell Lung Cancer"],
    "author": [
        {"given": "Leena", "family": "Gandhi", "sequence": "first"},
        {"given": "Delvys", "family": "Rodríguez-Abreu", "sequence": "additional"},
        {"given": "Shirish", "family": "Gadgeel", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2018, 5, 31]]},
    "container-title": ["New England Journal of Medicine"],
    "short-container-title": ["N Engl J Med"],
    "volume": "378",
    "issue": "22",
    "page": "2078-2092",
    "publisher": "Massachusetts Medical Society",
}
_LECUN_DOI = "10.1038/nature14539"
_LECUN_RECORD = {
    "DOI": _LECUN_DOI,
    "type": "journal-article",
    "title": ["Deep learning"],
    "author": [
        {"given": "Yann", "family": "LeCun", "sequence": "first"},
        {"given": "Yoshua", "family": "Bengio", "sequence": "additional"},
        {"given": "Geoffrey", "family": "Hinton", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2015, 5, 27]]},
    "container-title": ["Nature"],
    "short-container-title": ["Nature"],
    "volume": "521",
    "issue": "7553",
    "page": "436-444",
    "publisher": "Springer Science and Business Media LLC",
}
_RECORDS = {
    _LECUN_DOI: _LECUN_RECORD,
    _RECK_DOI.casefold(): _RECK_RECORD,
    _GANDHI_DOI.casefold(): _GANDHI_RECORD,
    _HIGGS_DOI.casefold(): _HIGGS_RECORD,
    _OTHER_HIGGS_DOI.casefold(): _OTHER_HIGGS_RECORD,
    _ALPHAFOLD_DOI.casefold(): _ALPHAFOLD_RECORD,
}


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(resolve_service._rw, "load", lambda *_args, **_kwargs: set())
    pmc_complete_issue.reset_cache()

    def get(url, *args, **kwargs):
        del args, kwargs
        parsed = urllib.parse.urlsplit(str(url))
        host = (parsed.hostname or "").casefold()
        path = urllib.parse.unquote(parsed.path)
        if host == "doi.org" and path.startswith("/doiRA/"):
            doi = path.removeprefix("/doiRA/")
            if doi.casefold() in _RECORDS:
                return 200, json.dumps([{"DOI": doi, "RA": "Crossref"}])
        if host == "doi.org" and path.startswith("/api/handles/"):
            doi = path.removeprefix("/api/handles/")
            if doi.casefold() in _RECORDS:
                return 200, json.dumps({"responseCode": 1, "handle": doi})
            return 200, json.dumps({"responseCode": 100, "handle": doi})
        if host == "api.crossref.org" and path.startswith("/works/"):
            record = _RECORDS.get(path.removeprefix("/works/").casefold())
            if record is not None:
                return 200, json.dumps({"status": "ok", "message": record})
        if host == "api.crossref.org" and path == "/works":
            # Discovery: a Crossref bibliographic search finds a chapter's own record by its title.
            query = (urllib.parse.parse_qs(parsed.query).get("query.bibliographic") or [""])[0].casefold()
            items = [record for phrase, record in _DISCOVERABLE_CHAPTERS.items() if query and phrase in query]
            if items:
                return 200, json.dumps({"status": "ok", "message": {"items": items, "total-results": len(items)}})
        return 404, "{}"

    monkeypatch.setattr(resolve_service, "_get", get)
    yield
    pmc_complete_issue.reset_cache()


def _resolve(raw: str) -> dict:
    refs = default_parse_references(raw)
    ref = refs[0] if len(refs) == 1 else _make_reference(1, raw)
    return resolve_service.resolve(ref)


def _accused(result: dict) -> bool:
    verdict = (result.get("evidence_profile") or {}).get("bibliographic_adjudication") or {}
    return any(row.get("kind") == "identifier_targets_other_work"
               for row in verdict.get("refutations") or ())


def test_titleless_citation_closed_by_its_declared_record_is_verified():
    result = _resolve(f"P. W. Higgs, Phys. Rev. Lett. 13, 508 (1964). doi:{_HIGGS_DOI}")

    assert result["status"] == "resolved"
    assert not _accused(result)
    assert result["reference_status_tag"] == "verified"


@pytest.mark.parametrize("raw", [
    # Coordinates of one Higgs paper with the DOI of his other 1964 paper.
    f"P. W. Higgs, Phys. Rev. Lett. 13, 508 (1964). doi:{_OTHER_HIGGS_DOI}",
    # Another first author is not the record's.
    f"J. Smith, Phys. Rev. Lett. 13, 508 (1964). doi:{_HIGGS_DOI}",
])
def test_entry_not_closed_by_the_declared_record_is_not_verified(raw):
    result = _resolve(raw)

    assert result["reference_status_tag"] != "verified"


def test_garbled_title_with_the_registered_title_printed_is_not_another_work():
    result = _resolve(
        "Jumper, J., Evans, R., Pritzel, A., . . . Hassabis, D. (2021). Highly accurate "
        "protein structure prediction with AlphaFold. Nature, 596(7873), 583–589. "
        f"https://doi.org/{_ALPHAFOLD_DOI}"
    )

    assert not _accused(result)
    assert result["reference_status_tag"] != "suspected_fabricated"


def test_unrelated_printed_title_with_a_real_doi_stays_another_work():
    result = _resolve(
        "Okafor, N., & Lindqvist, P. (2021). Deep learning of enzyme turnover numbers "
        "in bacterial cultures. Nature, 597(7874), 112–118. "
        f"https://doi.org/{_ALPHAFOLD_DOI}"
    )

    assert _accused(result)
    assert result["reference_status_tag"] == "suspected_fabricated"


def test_real_doi_of_another_work_only_linked_from_the_entry_is_never_accused():
    """The grounding rule every DOI accusation follows (arXiv DOIs included,
    A9 N6): a DOI the entry's text does not print, such as one carried only by
    a link, is never accused, and never verifies the cited work either."""
    raw = (
        "Okafor, N., & Lindqvist, P. (2021). Deep learning of enzyme turnover numbers "
        "in bacterial cultures. Nature, 597(7874), 112–118."
    )
    refs = default_parse_references(raw)
    ref = refs[0] if len(refs) == 1 else _make_reference(1, raw)
    ref["doi"] = _ALPHAFOLD_DOI
    ref["url"] = f"https://doi.org/{_ALPHAFOLD_DOI}"

    result = resolve_service.resolve(ref)

    assert result["status"] == "identifier_mismatch"
    assert not _accused(result)
    assert result["reference_status_tag"] == "identifier_error_unresolved"


@pytest.mark.parametrize(("work_type", "title", "printed"), [
    ("journal-article", "Highly accurate protein structure prediction with AlphaFold", True),
    # A book's title is printed as the container of a cited chapter.
    ("book", "Highly accurate protein structure prediction with AlphaFold", False),
    ("proceedings", "Highly accurate protein structure prediction with AlphaFold", False),
    # Too few distinctive tokens to rule out a chance occurrence.
    ("journal-article", "AlphaFold", False),
    (None, "Highly accurate protein structure prediction with AlphaFold", False),
])
def test_registered_title_printed_in_entry_is_limited_to_distinctive_part_titles(
    work_type, title, printed,
):
    raw = ("Smith, A. (2021). Some chapter. In Highly accurate protein structure "
           "prediction with AlphaFold (pp. 1-9). AlphaFold Press.")

    assert _registered_title_printed_in_entry(raw, [title], work_type) is printed


_CLOSURE_RECORD = {
    "authors": [{"family": "Reck", "given": "Martin"},
                {"family": "Rodríguez-Abreu", "given": "Delvys"}],
    "year": 2016,
    "containers": ["New England Journal of Medicine", "N Engl J Med"],
    "volume": "375",
    "issue": "19",
    "page": "1823-1833",
}


@pytest.mark.parametrize(("raw", "closed"), [
    ("Reck M, Rodríguez-Abreu D, et al. N Engl J Med. 2016;375(19):1823-33. "
     "doi:10.1056/NEJMoa1606774", True),
    ("Reck M, Rodriguez-Abreu D. N Engl J Med 2016;375:1823. https://doi.org/10.1056/x", True),
    # A wrong volume, an invented co-author, a reordered first author, a missing page.
    ("Reck M. N Engl J Med. 2016;376(19):1823-33.", False),
    ("Reck M, Doe J. N Engl J Med. 2016;375(19):1823-33.", False),
    ("Rodríguez-Abreu D, Reck M. N Engl J Med. 2016;375(19):1823-33.", False),
    ("Reck M. N Engl J Med. 2016;375(19).", False),
    ("", False),
])
def test_entry_closure_admits_only_the_records_own_metadata(raw, closed):
    assert entry_closed_by_record(raw, _CLOSURE_RECORD) is closed


_RECK_APA = ("Reck, M., Rodríguez-Abreu, D., & Robinson, A. G. ({year}). {title}. "
             "New England Journal of Medicine, {volume}(19), 1823–1833. https://doi.org/{doi}")
_RECK_TITLE = "Pembrolizumab versus chemotherapy for PD-L1-positive non-small-cell lung cancer"


@pytest.mark.parametrize("raw", [
    # A real work cited with the DOI of a related paper sharing title words.
    _RECK_APA.format(year=2016, title=_RECK_TITLE, volume=375, doi=_GANDHI_DOI),
    # An invented work: invented authors and title on the record's coordinates.
    "Marchetti, L., Thompson, R. K., & Okafor, N. (2016). Sequential durvalumab after "
    "chemoradiotherapy in limited-stage small-cell lung cancer. New England Journal of "
    f"Medicine, 375(19), 1823–1833. https://doi.org/{_RECK_DOI}",
])
def test_declared_doi_record_contradicted_by_authors_or_coordinates_is_another_work(raw):
    result = _resolve(raw)

    assert result["status"] == "identifier_mismatch"
    assert _accused(result)
    assert result["reference_status_tag"] == "suspected_fabricated"


@pytest.mark.parametrize("raw", [
    # The cited title is the record's: a volume typo and a year off by one are slips.
    _RECK_APA.format(year=2017, title=_RECK_TITLE, volume=357, doi=_RECK_DOI),
    # A shortened title with every coordinate right.
    _RECK_APA.format(year=2016, title="Pembrolizumab in PD-L1-positive lung cancer",
                     volume=375, doi=_RECK_DOI),
])
def test_declared_doi_record_with_single_slips_is_not_accused(raw):
    result = _resolve(raw)

    assert not _accused(result)
    assert result["reference_status_tag"] != "suspected_fabricated"


def _contradiction_target(**overrides) -> dict:
    target = {
        "status": "resolved",
        "via": "crossref",
        "matched_title": "Planck 2018 results. VI. Cosmological parameters",
        "matched_year": 2020,
        "matched_venue": "Astronomy & Astrophysics",
        "matched_journal_abbrev": "A&A",
        "matched_volume": "641",
        "matched_page": "A6",
        "_selected_crossref_title_context": {
            "provider": "crossref",
            "record_id": "10.1051/0004-6361/201833910",
            "primary_title": "Planck 2018 results. VI. Cosmological parameters",
            "scoring_message": {"author": [
                {"name": "Planck Collaboration"},
                {"given": "N.", "family": "Aghanim"},
            ]},
        },
    }
    target.update(overrides)
    return target


@pytest.mark.parametrize(("authors", "title", "contradicted"), [
    # A consortium registered by name is the cited group author.
    (["Planck Collaboration"], "Cosmological parameters from Planck", False),
    # Without parsed authors there is nothing to contradict.
    ([], "Cosmological parameters from Planck", False),
    (["Marchetti, L."], "Dust emission from nearby spiral galaxies", True),
    # but not under a title made of the record's own words.
    (["Marchetti, L."], "Cosmological parameters from Planck", False),
    # The record's own title cannot be contradicted by its authors alone.
    (["Marchetti, L."], "Planck 2018 results. VI. Cosmological parameters", False),
])
def test_declared_doi_record_author_contradiction_uses_parsed_names_only(
    authors, title, contradicted,
):
    doi = "10.1051/0004-6361/201833910"
    ref = {
        "doi": doi,
        "raw_entry": f"{', '.join(authors)} (2020). {title}. A&A, 641, A6. doi:{doi}",
        "authors": authors,
        "title": title,
        "year": "2020",
    }

    assert _declared_doi_record_contradicts_citation(ref, _contradiction_target()) is contradicted


def test_declared_doi_record_contradiction_needs_the_exact_crossref_binding():
    doi = "10.1051/0004-6361/201833910"
    ref = {"doi": doi, "raw_entry": f"Marchetti, L. (2020). Some title. A&A, 641, A6. doi:{doi}",
           "authors": ["Marchetti, L."], "title": "Some title", "year": "2020"}

    assert _declared_doi_record_contradicts_citation(ref, _contradiction_target()) is True
    assert _declared_doi_record_contradicts_citation(
        ref, _contradiction_target(via="openalex_search")) is False
    assert _declared_doi_record_contradicts_citation(
        {**ref, "raw_entry": "Marchetti, L. (2020). Some title. A&A, 641, A6."},
        _contradiction_target()) is False


_ESL_BOOK_DOI = "10.1007/978-0-387-84858-7"
_ESL_BOOK_RECORD = {
    "DOI": _ESL_BOOK_DOI,
    "type": "book",
    "title": ["The Elements of Statistical Learning"],
    "subtitle": ["Data Mining, Inference, and Prediction"],
    "author": [
        {"given": "Trevor", "family": "Hastie", "sequence": "first"},
        {"given": "Robert", "family": "Tibshirani", "sequence": "additional"},
        {"given": "Jerome", "family": "Friedman", "sequence": "additional"},
    ],
    "issued": {"date-parts": [[2009]]},
    "publisher": "Springer New York",
    "ISBN": ["9780387848570", "9780387848587"],
}
_RECORDS[_ESL_BOOK_DOI.casefold()] = _ESL_BOOK_RECORD
_ESL_BOOSTING_CHAPTER = {
    "DOI": f"{_ESL_BOOK_DOI}_10", "type": "book-chapter", "title": ["Boosting and Additive Trees"],
    "container-title": ["The Elements of Statistical Learning"], "page": "337-387",
    "author": _ESL_BOOK_RECORD["author"], "issued": {"date-parts": [[2009]]},
    "ISBN": list(_ESL_BOOK_RECORD["ISBN"]),
}
# Chapters' own records found by a bibliographic search naming their title (casefolded);
# a test adds one with monkeypatch, never at import.
_DISCOVERABLE_CHAPTERS: dict[str, dict] = {
    "boosting and additive trees": {**_ESL_BOOSTING_CHAPTER, "publisher": "Springer New York", "score": 90.0},
}


@pytest.mark.parametrize(("publisher", "expected_tag"), [
    # "Springer" and the registered "Springer New York" are listed as one
    # publisher: membership is proven, yellow.
    ("Springer. ", "verified_with_identifier_error"),
    # The book's authors and title alone are not membership: no publisher, no ISBN.
    ("", None),
])
def test_chapter_cited_with_its_own_books_doi_by_the_books_authors_needs_membership_proof(
    publisher, expected_tag,
):
    result = _resolve(
        "Hastie, T., Tibshirani, R., & Friedman, J. (2009). Boosting and additive trees. "
        f"In The elements of statistical learning (pp. 337-387). {publisher}"
        f"https://doi.org/{_ESL_BOOK_DOI}"
    )

    assert not _accused(result)
    if expected_tag is not None:
        assert result["reference_status_tag"] == expected_tag
        return
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] not in {
        "verified", "verified_with_identifier_error", "suspected_fabricated",
    }


def test_invented_chapter_in_a_real_book_is_not_accused_but_not_verified():
    result = _resolve(
        "Marchetti, L., & Okafor, N. (2009). Adaptive triage with boosted trees. "
        "In The elements of statistical learning (pp. 401-433). Springer. "
        f"https://doi.org/{_ESL_BOOK_DOI}"
    )

    assert not _accused(result)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] not in {"verified", "suspected_fabricated"}


def test_book_doi_is_not_a_container_when_its_title_is_absent_from_the_entry():
    result = _resolve(
        "Hastie, T., Tibshirani, R., & Friedman, J. (2009). Boosting and additive trees. "
        f"Springer. https://doi.org/{_ESL_BOOK_DOI}"
    )

    assert result["reference_status_tag"] != "verified"


@pytest.mark.parametrize("raw, expected", [
    ("Hastie, T., Tibshirani, R., & Friedman, J. (2009). Boosting and additive trees. In X.", True),
    ("Hastie, T., & Smith, J. (2009). Boosting and additive trees. In X.", False),
    ("Boosting and additive trees. In X.", False),
    # Connectives or given names alone name no registered author.
    ("et al. Boosting and additive trees. In X.", False),
    ("[3] Trevor and Robert. Boosting and additive trees. In X.", False),
])
def test_entry_head_names_only_record_authors(raw, expected):
    from core.resolve.adjudication_doi import _entry_head_names_only_record_authors

    assert _entry_head_names_only_record_authors(
        raw, "Boosting and additive trees", _ESL_BOOK_RECORD["author"],
    ) is expected


@pytest.mark.parametrize("authors, expected", [
    (["Reck M", "Rodríguez-Abreu D"], ["reck", "rodriguezabreu"]),
    (["Reck, M.", "Robinson, A. G."], ["reck", "robinson"]),
    (["Yann LeCun", "Geoffrey E. Hinton"], ["lecun", "hinton"]),
])
def test_parsed_author_families_never_read_initials_as_the_family(authors, expected):
    from core.resolve.adjudication_doi import _parsed_author_families

    assert _parsed_author_families({"authors": authors}) == expected


@pytest.mark.parametrize("name, family", [
    ("Y. LI", "li"), ("W LI", "li"), ("King ML III", "king"), ("Smith J Jr", "smith"),
    ("Reck M", "reck"), ("Robinson AG", "robinson"),
    # A short all-caps family before its initials stays the family.
    ("DU Y", "du"), ("WU J", "wu"), ("LI XY", "li"),
])
def test_name_family_reads_leading_initials_and_suffixes(name, family):
    from core.resolve.matching.authors import _name_family

    assert _name_family(name) == family


@pytest.mark.parametrize("name, expected", [
    # The printing order is unknown: any word of the name may be the family.
    ("Zhang Wei", True), ("Wei LI", True), ("Li, N.", True),
    ("Marchetti, L.", False), ("Wei Marchetti", False),
    # With a comma the family is known: a given name is never compared.
    ("Marchetti, Zhang", False), ("Martin, Thomas J.", False),
])
def test_name_may_be_registered(name, expected):
    from core.resolve.matching.authors import _name_may_be_registered

    assert _name_may_be_registered(name, ["zhang", "li", "thomas"]) is expected


_MICCAI_BOOK_DOI = "10.1007/978-3-030-00928-1"
_RECORDS[_MICCAI_BOOK_DOI.casefold()] = {
    "DOI": _MICCAI_BOOK_DOI,
    "type": "book",
    "title": ["Medical Image Computing and Computer Assisted Intervention – MICCAI 2018"],
    "editor": [{"given": "Alejandro F.", "family": "Frangi"}],
    "issued": {"date-parts": [[2018]]},
    "publisher": "Springer International Publishing",
}


@pytest.mark.parametrize("head", ["et al. ", "Marchetti, L., & Okafor, N. (2018). ", ""])
def test_invented_chapter_in_an_editor_only_book_is_not_verified(head):
    # Counterexample C10: a book with editors only has no author to corroborate.
    result = _resolve(
        f"{head}Adaptive triage of tumour margins with boosted trees. In: Medical Image "
        "Computing and Computer Assisted Intervention – MICCAI 2018. Springer; 2018. "
        f"p. 401-433. https://doi.org/{_MICCAI_BOOK_DOI}"
    )

    assert not _accused(result)
    assert result["reference_status_tag"] != "verified"


_RECOVERY_DOI = "10.1056/NEJMoa2021436"
_RECORDS[_RECOVERY_DOI.casefold()] = {
    "DOI": _RECOVERY_DOI.lower(),
    "type": "journal-article",
    "title": ["Dexamethasone in Hospitalized Patients with Covid-19"],
    "author": [{"name": "The RECOVERY Collaborative Group", "sequence": "first"}],
    "issued": {"date-parts": [[2021, 2, 25]]},
    "container-title": ["New England Journal of Medicine"],
    "short-container-title": ["N Engl J Med"],
    "volume": "384", "issue": "8", "page": "693-704",
    "publisher": "Massachusetts Medical Society",
}


@pytest.mark.parametrize("title", [
    "Dexamethasone in hospitalised patients with COVID-19: the RECOVERY trial",
    # The registered title printed, then a subtitle: never contradicted (rule A).
    "Dexamethasone in hospitalized patients with Covid-19 — preliminary report",
])
def test_record_registered_under_its_group_cannot_exclude_the_cited_persons(title):
    result = _resolve(
        f"Horby, P., Lim, W. S., & Emberson, J. R. (2021). {title}. New England Journal "
        f"of Medicine, 384(8), 693–704. https://doi.org/{_RECOVERY_DOI}"
    )

    assert not _accused(result)
    assert result["status"] == "resolved"


@pytest.mark.parametrize("title", [
    "Highly accurate protein structure prediction with AlphaFold in bacterial enzyme turnover",
    "A critical reappraisal of highly accurate protein structure prediction with AlphaFold",
])
def test_registered_title_inside_an_invented_citation_does_not_shield_it(title):
    # The record's title printed in the entry is no identity when the parsed
    # authors and the cited coordinates both exclude the record.
    result = _resolve(
        f"Okafor, N., & Lindqvist, P. (2021). {title}. Nature, 597(7874), 112–118. "
        f"https://doi.org/{_ALPHAFOLD_DOI}"
    )

    assert result["status"] == "identifier_mismatch"
    assert _accused(result)


def test_short_registered_title_does_not_confirm_a_different_cited_title():
    # Token overlap is undefined under four tokens; silence is not agreement.
    result = _resolve(
        "LeCun, Y., Bengio, Y., & Hinton, G. (2015). Convolutional representations for "
        "adaptive oncology triage. Nature, 521(7553), 436–444. "
        f"https://doi.org/{_LECUN_DOI}"
    )

    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] != "verified"


def test_short_registered_title_cited_exactly_stays_verified():
    result = _resolve(
        "LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature, 521(7553), "
        f"436–444. https://doi.org/{_LECUN_DOI}"
    )

    assert result["status"] == "resolved"
    assert result["reference_status_tag"] == "verified"


def test_exact_title_yields_when_authors_and_two_coordinates_contradict():
    result = _resolve(
        "Marchetti, L., & Thompson, R. K. (2019). "
        f"{_RECK_TITLE}. New England Journal of Medicine, 380(19), 1823–1833. "
        f"https://doi.org/{_RECK_DOI}"
    )

    assert _accused(result)
    assert result["reference_status_tag"] == "suspected_fabricated"


def test_exact_title_with_wrong_authors_alone_is_not_accused():
    result = _resolve(
        "Marchetti, L., & Thompson, R. K. (2016). "
        f"{_RECK_TITLE}. New England Journal of Medicine, 375(19), 1823–1833. "
        f"https://doi.org/{_RECK_DOI}"
    )

    assert not _accused(result)
    assert result["reference_status_tag"] != "suspected_fabricated"


def test_titleless_entry_with_the_full_journal_name_is_verified():
    result = _resolve(
        "Reck, M., & Rodríguez-Abreu, D. (2016). New England Journal of Medicine, "
        f"375(19), 1823–1833. https://doi.org/{_RECK_DOI}"
    )

    assert not _accused(result)
    assert result["reference_status_tag"] == "verified"


def test_short_title_of_the_records_own_words_is_not_accused_on_authors():
    result = _resolve(
        "Marchetti, L., & Thompson, R. K. (2016). Chemotherapy for lung cancer. "
        f"New England Journal of Medicine, 375(19), 1823–1833. https://doi.org/{_RECK_DOI}"
    )

    assert not _accused(result)
    assert result["reference_status_tag"] != "suspected_fabricated"


@pytest.mark.parametrize("coordinates", [
    "", " New England Journal of Medicine, 375(19), 1823–1833.",
])
def test_generic_words_of_the_field_do_not_make_the_record_the_cited_work(coordinates):
    result = _resolve(
        f"Marchetti, L., & Thompson, R. K. (2016). Lung cancer.{coordinates} "
        f"https://doi.org/{_RECK_DOI}"
    )

    assert _accused(result)
    assert result["reference_status_tag"] == "suspected_fabricated"


@pytest.mark.parametrize(("entry", "accused"), [
    ("New England Journal of Medicine, 375(19), 1823–1833", False),
    # One slipped number is still an error of the same citation.
    ("New England Journal of Medicine, 357(19), 1823–1833", False),
    # An invented title still makes it another work.
    ("Dormant niches. New England Journal of Medicine, 375(19), 1823–1833", True),
    # Without a printed title, other coordinates leave an unconfirmed identifier.
    ("New England Journal of Medicine, 212(4), 77–81", False),
])
def test_titleless_entry_under_other_authors_needs_more_to_be_another_work(entry, accused):
    result = _resolve(
        f"Marchetti, L., & Thompson, R. K. (2016). {entry}. https://doi.org/{_RECK_DOI}"
    )

    assert _accused(result) is accused
    assert result["reference_status_tag"] == (
        "suspected_fabricated" if accused else "identifier_error_unresolved")


@pytest.mark.parametrize(("title", "accused"), [
    # Truncated, one letter off, one word off: the wrong authors are an error.
    ("Pembrolizumab versus chemotherapy for PD-L1-positive non-small-cell", False),
    (_RECK_TITLE.replace("chemotherapy", "chemoterapy"), False),
    (_RECK_TITLE.replace("chemotherapy", "docetaxel"), False),
    # Another title under other authors is another work.
    ("Pembrolizumab plus radiotherapy for resectable squamous oesophageal cancer", True),
])
def test_wrong_authors_alone_never_accuse_a_variant_of_the_registered_title(title, accused):
    raw = (
        f"Marchetti, L., & Thompson, R. K. (2016). {title}. "
        f"New England Journal of Medicine, 375(19), 1823–1833. https://doi.org/{_RECK_DOI}"
    )
    result = _resolve(raw)

    assert _accused(result) is accused
    adjudication = result["evidence_profile"]["bibliographic_adjudication"]
    if accused:
        assert result["reference_status_tag"] == "suspected_fabricated"
    else:
        assert adjudication["outcome"] == "identified_with_errors"
        assert [row["kind"] for row in adjudication["refutations"]] == ["author_mismatch"]
        assert bibliographic_verdict(
            {**result, "bibliographic_integrity": reconcile_bibliographic_metadata(
                default_parse_references(raw)[0], result)},
            reference=default_parse_references(raw)[0],
        )["level"] == 3


def test_short_registered_book_title_opening_a_subtitled_cited_title_is_not_unconfirmed():
    doi = "10.1007/978-0-387-84858-7"
    target = {
        "status": "resolved", "via": "crossref", "work_type": "book",
        "matched_title": "The Elements of Statistical Learning",
        "_selected_crossref_title_context": {
            "provider": "crossref", "record_id": doi,
            "primary_title": "The Elements of Statistical Learning",
            "scoring_message": {"author": [{"given": "Trevor", "family": "Hastie"}]},
        },
    }

    def ref(title):
        return {"doi": doi, "title": title, "year": "2009",
                "raw_entry": f"Hastie, T. (2009). {title}. Springer. https://doi.org/{doi}"}

    subtitled = "The elements of statistical learning: Data mining, inference, and prediction"
    assert declared_short_title_uncorroborated(ref(subtitled), target) is False
    assert declared_short_title_uncorroborated(ref("Statistical methods for oncology"), target) is True
    target["work_type"] = "journal-article"
    assert declared_short_title_uncorroborated(ref(subtitled), target) is True


def test_short_registered_title_quoted_in_the_entry_is_the_cited_title():
    target = {
        "status": "resolved", "via": "crossref", "work_type": "journal-article",
        "matched_title": "Deep learning",
        "_selected_crossref_title_context": {
            "provider": "crossref", "record_id": _LECUN_DOI, "primary_title": "Deep learning",
            "scoring_message": {"author": _LECUN_RECORD["author"]},
        },
    }
    garbled = 'Yann, Yoshua Bengio, and Geoffrey Hinton. "Deep Learning." Nature 521, no. 7553'

    def ref(raw, title=garbled):
        return {"doi": _LECUN_DOI, "title": title, "year": "2015", "raw_entry": raw}

    quoted = ('LeCun, Yann, Yoshua Bengio, and Geoffrey Hinton. "Deep Learning." Nature 521, '
              f'no. 7553 (2015): 436-44. https://doi.org/{_LECUN_DOI}.')
    assert declared_short_title_uncorroborated(ref(quoted), target) is False
    # The registered words inside a longer, unquoted title are not the title.
    unquoted = (f"LeCun, Y. (2015). Deep learning for adaptive oncology triage. Nature. "
                f"https://doi.org/{_LECUN_DOI}")
    assert declared_short_title_uncorroborated(
        ref(unquoted, "Deep learning for adaptive oncology triage"), target) is True


def _short_title_target(title="Deep learning", work_type="journal-article", doi=_LECUN_DOI):
    return {
        "status": "resolved", "via": "crossref", "work_type": work_type,
        "matched_title": title, "matched_venue": "Nature",
        "_selected_crossref_title_context": {
            "provider": "crossref", "record_id": doi, "primary_title": title,
            "scoring_message": {"author": _LECUN_RECORD["author"]},
        },
    }


def _short_title_ref(title, raw=None, doi=_LECUN_DOI, **fields):
    raw = raw or f"LeCun, Y. (2015). {title}. Nature. https://doi.org/{doi}"
    return {"doi": doi, "title": title, "year": "2015", "raw_entry": raw, **fields}


@pytest.mark.parametrize("raw", [
    'LeCun, Y. (2015). "Convolutional Representations for Adaptive Oncology Triage." '
    'Special issue "Deep Learning," Nature 521, 436-44. https://doi.org/10.1038/nature14539',
    'LeCun, Y. (2015). Comment: A reply to "Deep learning". Nature, 521(7553), 436-444. '
    'https://doi.org/10.1038/nature14539',
])
def test_a_quotation_outside_the_title_position_is_not_the_cited_title(raw):
    title = raw.split("(2015). ", 1)[1].split(" Nature", 1)[0].strip(' ."')
    assert declared_short_title_uncorroborated(
        _short_title_ref(title, raw), _short_title_target()) is True


@pytest.mark.parametrize("raw", [
    'LeCun, Yann, Yoshua Bengio, and Geoffrey Hinton. "Deep Learning." Nature 521, '
    f'no. 7553 (2015): 436-44. https://doi.org/{_LECUN_DOI}.',
    'LeCun, Yann, et al. \u201cDeep Learning.\u201d Nature, vol. 521, no. 7553, 2015, '
    f'pp. 436-44. https://doi.org/{_LECUN_DOI}.',
    'Y. LeCun, Y. Bengio, and G. Hinton, "Deep learning," Nature, vol. 521, no. 7553, '
    f'pp. 436\u2013444, 2015, doi: {_LECUN_DOI}.',
])
def test_quoted_registered_title_in_chicago_mla_and_ieee_stays_verified(raw):
    result = _resolve(raw)

    assert result["status"] == "resolved", result
    assert result["reference_status_tag"] == "verified"


def test_quoted_registered_title_under_another_byline_reports_the_authors():
    result = _resolve(
        'Marchetti, Luca, and Rita Thompson. "Deep Learning." Nature 521, no. 7553 '
        f'(2015): 436-44. https://doi.org/{_LECUN_DOI}.'
    )

    # The DOI's own title, journal and pages: the work is found, its authors are wrong.
    assert result["status"] == "resolved", result
    verdict = result["evidence_profile"]["bibliographic_adjudication"]
    assert verdict["outcome"] == "identified_with_errors"
    assert [row["kind"] for row in verdict["refutations"]] == ["author_mismatch"]


@pytest.mark.parametrize("quoted", [
    "\u201eDeep learning\u201c", "\u00ab Deep learning \u00bb", "\u2018Deep learning\u2019",
    "``Deep learning''",
])
def test_registered_title_in_any_quotation_pair_is_the_cited_title(quoted):
    raw = (f"LeCun, Yann, Yoshua Bengio, and Geoffrey Hinton. {quoted}. Nature 521 (2015). "
           f"https://doi.org/{_LECUN_DOI}")
    garbled = raw.split(" Nature", 1)[0]
    assert declared_short_title_uncorroborated(
        _short_title_ref(garbled, raw), _short_title_target()) is False


@pytest.mark.parametrize(("cited", "registered", "work_type", "expected"), [
    ("Selfish gene", "The Selfish Gene", "book", False),
    ("The deep learning", "Deep learning", "journal-article", False),
    ("An introduction", "A introduction", "book", False),
    ("Deep learning [Review]", "Deep learning", "journal-article", False),
    ("Deep lerning", "Deep learning", "journal-article", False),
    ("Deep yearning methods", "Deep learning", "journal-article", True),
    ("Learning deep", "Deep learning", "journal-article", True),
    ("Introduction: The politics of memory", "Introduction", "book-chapter", False),
    ("Introduction: The politics of memory", "Introduction", "journal-article", True),
    ("Selfish gene: Updated edition", "Selfish Gene", " Book ", False),
])
def test_short_registered_title_tolerates_only_citation_slips(cited, registered, work_type, expected):
    assert declared_short_title_uncorroborated(
        _short_title_ref(cited), _short_title_target(registered, work_type)) is expected


def test_book_citation_declaring_a_journal_articles_doi_is_suspected_fabricated():
    result = _resolve(
        "Goodfellow, I., Bengio, Y., & Courville, A. (2016). Deep learning. MIT Press. "
        f"https://doi.org/{_LECUN_DOI}"
    )

    # Policy 2B: a declared DOI registered to another work is suspected_fabricated.
    assert result["status"] == "identifier_mismatch", result
    assert result["reference_status_tag"] == "suspected_fabricated"
    assert _accused(result)


def test_book_form_needs_a_publisher_no_journal_and_a_journal_article_record():
    raw = f"Goodfellow, I. (2016). Deep learning. MIT Press. https://doi.org/{_LECUN_DOI}"
    book = _short_title_ref("Deep learning", raw, source_type_evidence=["publisher_name"])
    assert declared_article_doi_cited_as_book(book, _short_title_target()) is True
    assert declared_article_doi_cited_as_book(book, _short_title_target(work_type="book")) is False
    no_publisher = _short_title_ref("Deep learning", raw, source_type_evidence=[])
    assert declared_article_doi_cited_as_book(no_publisher, _short_title_target()) is False
    with_journal = _short_title_ref(
        "Deep learning", raw.replace("MIT Press", "Nature. Springer"),
        source_type_evidence=["publisher_name"])
    assert declared_article_doi_cited_as_book(with_journal, _short_title_target()) is False
    with_volume = dict(book, volume="521")
    assert declared_article_doi_cited_as_book(with_volume, _short_title_target()) is False


def _crossref_record(doi, title, authors, year, container, *, work_type="journal-article",
                     volume=None, issue=None, page=None, publisher="X"):
    record = {
        "DOI": doi.lower(), "type": work_type, "title": [title], "publisher": publisher,
        "author": [{"given": given, "family": family,
                    "sequence": "first" if index == 0 else "additional"}
                   for index, (given, family) in enumerate(authors)],
        "issued": {"date-parts": [[year]]},
        "container-title": [container] if container else [], "short-container-title": [],
    }
    record.update({key: value for key, value in
                   (("volume", volume), ("issue", issue), ("page", page)) if value})
    return record


_REVIEW_RECORDS = [
    _crossref_record("10.1177/1745691610393524",
                     "Building a Better America—One Wealth Quintile at a Time",
                     [("Michael I.", "Norton"), ("Dan", "Ariely")], 2011,
                     "Perspectives on Psychological Science", volume="6", issue="1", page="9-12",
                     publisher="SAGE Publications"),
    _crossref_record("10.1016/S0047-2727(01)00186-4", "A free press is bad news for corruption",
                     [("Aymo", "Brunetti"), ("Beatrice", "Weder")], 2003,
                     "Journal of Public Economics", volume="87", issue="7-8", page="1801-1824"),
    _crossref_record("10.1145/882262.882269", "Poisson image editing",
                     [("Patrick", "Pérez"), ("Michel", "Gangnet"), ("Andrew", "Blake")], 2003,
                     "ACM Transactions on Graphics", volume="22", issue="3", page="313-318"),
    _crossref_record("10.1007/s10710-017-9314-z",
                     "Ian Goodfellow, Yoshua Bengio, and Aaron Courville: Deep learning",
                     [("Jeff", "Heaton")], 2018, "Genetic Programming and Evolvable Machines",
                     volume="19", issue="1-2", page="305-307"),
    _crossref_record("10.2307/1166059", "Strategies of Knowledge Acquisition",
                     [("Deanna", "Kuhn"), ("Merce", "Garcia-Mila"), ("Anat", "Zohar"),
                      ("Christopher", "Andersen")], 1995,
                     "Monographs of the Society for Research in Child Development",
                     volume="60", issue="4", page="i"),
    _crossref_record("10.1016/S0140-6736(14)60220-8", "Hepatitis B",
                     [("Christian", "Trépo"), ("Henry L Y", "Chan"), ("Anna", "Lok")], 2014,
                     "The Lancet", volume="384", issue="9959", page="2053-2063"),
    _crossref_record("10.3322/caac.21654", "Cancer Statistics, 2021",
                     [("Rebecca L.", "Siegel"), ("Kimberly D.", "Miller"), ("Hannah E.", "Fuchs"),
                      ("Ahmedin", "Jemal")], 2021, "CA: A Cancer Journal for Clinicians",
                     volume="71", issue="1", page="7-33"),
    _crossref_record("10.1017/CBO9780511000000.002", "Introduction", [("Jane", "Roe")], 2018,
                     "Memory Politics in Europe", work_type="book-chapter", page="1-20"),
]
for _record in _REVIEW_RECORDS:
    _RECORDS[_record["DOI"]] = _record
_CHAPTER_DOI = "10.1017/CBO9780511000000.002"
# Journal articles whose DOI suffix spells the journal ("j.cell", "science", "bmj").
_CELL_DOI = "10.1016/j.cell.2011.02.013"
_SCIENCE_DOI = "10.1126/science.185.4157.1124"
_BMJ_DOI = "10.1136/bmj.n71"
for _record in (
    _crossref_record(_CELL_DOI, "Hallmarks of Cancer: The Next Generation",
                     [("Douglas", "Hanahan"), ("Robert A.", "Weinberg")], 2011, "Cell",
                     volume="144", issue="5", page="646-674", publisher="Elsevier BV"),
    _crossref_record(_SCIENCE_DOI, "Judgment under Uncertainty: Heuristics and Biases",
                     [("Amos", "Tversky"), ("Daniel", "Kahneman")], 1974, "Science",
                     volume="185", issue="4157", page="1124-1131",
                     publisher="American Association for the Advancement of Science (AAAS)"),
    _crossref_record(_BMJ_DOI, "The PRISMA 2020 statement: an updated guideline for reporting "
                     "systematic reviews", [("Matthew J", "Page"), ("Joanne E", "McKenzie")],
                     2021, "BMJ", page="n71", publisher="BMJ"),
):
    # These journals register their own name as the short container title too.
    _record["short-container-title"] = list(_record["container-title"])
    _RECORDS[_record["DOI"]] = _record


@pytest.mark.parametrize("raw", [
    "Marchetti, L. (2018). Hallmarks of cancer: The next generation. Oxford University Press. "
    f"https://doi.org/{_CELL_DOI}",
    "Marchetti, L. (2018). Hallmarks of cancer: The next generation. Oxford University Press. "
    f"doi:{_CELL_DOI}",
    "Marchetti, L. (2018). Judgment under uncertainty: Heuristics and biases. Cambridge "
    f"University Press. https://doi.org/{_SCIENCE_DOI}",
    "Marchetti, L. (2018). The PRISMA 2020 statement: An updated guideline for reporting "
    f"systematic reviews. Oxford University Press. https://doi.org/{_BMJ_DOI}",
])
def test_doi_suffix_spelling_the_journal_does_not_name_the_journal_in_a_book_entry(raw):
    result = _resolve(raw)

    assert result["status"] == "identifier_mismatch", result
    assert result["reference_status_tag"] == "suspected_fabricated"


def test_book_entry_naming_the_journal_outside_the_doi_is_not_cited_as_a_book():
    def entry(journal: str) -> dict:
        raw = (f"Marchetti, L. (2018). Hallmarks of cancer. {journal}Oxford University Press. "
               f"https://doi.org/{_CELL_DOI}")
        return _short_title_ref("Hallmarks of cancer", raw, doi=_CELL_DOI,
                                source_type_evidence=["publisher_name"])

    target = _short_title_target("Hallmarks of Cancer: The Next Generation", doi=_CELL_DOI)
    target["matched_venue"] = "Cell"
    target["matched_year"] = "2011"
    assert declared_article_doi_cited_as_book(entry(""), target) is True
    assert declared_article_doi_cited_as_book(entry("Cell. "), target) is False


_HANAHAN_BOOK_FORM = (
    "Hanahan, D., & Weinberg, R. A. (2011). Hallmarks of cancer: The next generation. "
    f"Academic Press. https://doi.org/{_CELL_DOI}"
)


def _cell_record_with_authors(authors):
    record = dict(_RECORDS[_CELL_DOI])
    if authors is None:
        record.pop("author")
    else:
        record["author"] = authors
    return record


@pytest.mark.parametrize(("authors", "raw"), [
    (None, _HANAHAN_BOOK_FORM),
    ([{"name": "Cancer Hallmarks Consortium", "sequence": "first"}], _HANAHAN_BOOK_FORM),
    ([{"given": "Douglas", "family": "Hanahan", "sequence": "first"},
      {"given": "Robert A.", "family": "Weinberg", "sequence": "additional"}],
     "Cancer Hallmarks Collaboration. (2011). Hallmarks of cancer: The next generation. "
     f"Academic Press. https://doi.org/{_CELL_DOI}"),
    ([{"given": "Douglas", "family": "Hanahan", "sequence": "first"},
      {"given": "Robert A.", "family": "Weinberg", "sequence": "additional"}],
     _HANAHAN_BOOK_FORM),
], ids=["no-record-author", "group-only-record", "cited-group-byline", "own-byline"])
def test_book_form_without_a_positive_byline_disagreement_is_not_accused(
    monkeypatch, authors, raw,
):
    monkeypatch.setitem(_RECORDS, _CELL_DOI, _cell_record_with_authors(authors))

    result = _resolve(raw)

    assert result["reference_status_tag"] != "suspected_fabricated", result
    assert not _accused(result)


@pytest.mark.parametrize("raw", [
    "LeCun Y, Bengio Y, Hinton G. Convolutional representations for adaptive oncology triage. "
    f'"Deep learning". Nature. 2015;521(7553):436-444. doi:{_LECUN_DOI}',
    "LeCun, Y., Bengio, Y., & Hinton, G. (2015). Convolutional representations for adaptive "
    'oncology triage, "Deep learning". Nature, 521(7553), 436–444. '
    f"https://doi.org/{_LECUN_DOI}",
    # A trailing bracket of arbitrary words is wording, not an annotation.
    "LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning [for adaptive oncology triage "
    f"in rural clinics]. Nature. https://doi.org/{_LECUN_DOI}",
    # A different letter or number is another work, not a typo.
    "Trépo, C., Chan, H. L. Y., & Lok, A. (2014). Hepatitis C. The Lancet, 384(9959), "
    "2053–2063. https://doi.org/10.1016/S0140-6736(14)60220-8",
    "Siegel, R. L., Miller, K. D., Fuchs, H. E., & Jemal, A. (2021). Cancer statistics, 2020. "
    "CA: A Cancer Journal for Clinicians, 71(1), 7–33. https://doi.org/10.3322/caac.21654",
    # A chapter's generic title opening another work's title is not a subtitle.
    f"Alpaydin, E. (2014). Introduction to machine learning. MIT Press. https://doi.org/{_CHAPTER_DOI}",
    "Marchetti, L. (2019). Introduction to adaptive oncology triage. In R. Thompson (Ed.), "
    "Fabricated handbook (pp. 1-20). Cambridge University Press. "
    f"https://doi.org/{_CHAPTER_DOI}",
])
def test_registered_short_title_inside_another_citation_is_an_identifier_error(raw):
    result = _resolve(raw)

    assert result["status"] == "identifier_mismatch", result
    assert result["reference_status_tag"] != "verified"


@pytest.mark.parametrize("raw", [
    "Norton, M. I., & Ariely, D. (2011). Building a better America—One wealth quintile at "
    "a time. https://doi.org/10.1177/1745691610393524",
    "Brunetti, A., & Weder, B. (2003). A free press is bad news for corruption. "
    "https://doi.org/10.1016/S0047-2727(01)00186-4",
    "Pérez, P., Gangnet, M., & Blake, A. (2003). Poisson image editing. In Proceedings of "
    "SIGGRAPH 2003. ACM Press. https://doi.org/10.1145/882262.882269",
    "Jumper, J., Evans, R., & Hassabis, D. (2021). Highly accurate protein structure prediction "
    f"with AlphaFold. Springer Science and Business Media LLC. https://doi.org/{_ALPHAFOLD_DOI}",
    "Heaton, J. (2018). Ian Goodfellow, Yoshua Bengio, and Aaron Courville: Deep learning. "
    "The MIT Press, 2016. https://doi.org/10.1007/s10710-017-9314-z",
    "Kuhn, D., Garcia-Mila, M., Zohar, A., & Andersen, C. (1995). Strategies of knowledge "
    "acquisition. Wiley. https://doi.org/10.2307/1166059",
    "Roe, J. (2019). Introduction: The politics of memory. In J. Roe (Ed.), Memory politics in "
    f"Europe (pp. 1-20). Cambridge University Press. https://doi.org/{_CHAPTER_DOI}",
])
def test_record_cited_by_its_own_authors_without_a_journal_stays_verified(raw):
    result = _resolve(raw)

    assert result["status"] == "resolved", result
    assert result["reference_status_tag"] == "verified"


@pytest.mark.parametrize(("cited", "registered"), [
    ("Hepatitis C", "Hepatitis B"), ("Cancer statistics, 2020", "Cancer statistics, 2021"),
    ("Type 1 diabetes", "Type 2 diabetes"), ("Vitamin D", "Vitamin K"),
    ("Part I", "Part II"), ("Mind", "Wind"),
])
def test_one_edit_on_a_letter_number_numeral_or_short_word_is_another_title(cited, registered):
    assert declared_short_title_uncorroborated(
        _short_title_ref(cited), _short_title_target(registered)) is True


@pytest.mark.parametrize("cited", [
    "Deep leraning", "Deep lerning", "Deep learning [Review]", "Deep learning [in French]",
])
def test_one_letter_typo_or_closed_annotation_stays_the_registered_title(cited):
    assert declared_short_title_uncorroborated(
        _short_title_ref(cited), _short_title_target()) is False


_MENTAL_DOI, _MARITAL_DOI, _CAUSAL_DOI = "10.1000/mh.2019.1", "10.1000/mc.2019.1", "10.1000/ci.2010.1"
_DL_BOOK_DOI = "10.7551/mitpress/0000.001.0001"
for _record in [
    _crossref_record(_MENTAL_DOI, "Mental health", [("Jane", "Roe"), ("John", "Smith")], 2019,
                     "The Lancet Psychiatry", volume="6", issue="3", page="100-110"),
    _crossref_record(_MARITAL_DOI, "Marital conflict", [("Jane", "Roe"), ("John", "Smith")], 2019,
                     "Journal of Family Psychology", volume="33", issue="3", page="100-110"),
    _crossref_record(_CAUSAL_DOI, "Causal inference", [("Judea", "Pearl")], 2010,
                     "The International Journal of Biostatistics", volume="6", issue="2",
                     page="1-62"),
    _crossref_record(_DL_BOOK_DOI, "Deep Learning",
                     [("Ian", "Goodfellow"), ("Yoshua", "Bengio"), ("Aaron", "Courville")], 2016,
                     "", work_type="book", publisher="The MIT Press"),
]:
    _RECORDS[_record["DOI"]] = _record


@pytest.mark.parametrize("raw", [
    # One edit or swap that makes another real word is another work under another byline.
    f"Marchetti, L. (2019). Martial conflict. https://doi.org/{_MARITAL_DOI}",
    f"Marchetti, L. (2019). Dental health. https://doi.org/{_MENTAL_DOI}",
])
def test_one_word_typo_under_another_byline_is_an_identifier_error(raw):
    result = _resolve(raw)

    assert result["status"] == "identifier_mismatch", result
    assert result["reference_status_tag"] != "verified"


def test_one_word_typo_is_tolerated_only_under_the_records_own_byline():
    foreign = f"Marchetti, L. (2015). Deep leraning. Nature. https://doi.org/{_LECUN_DOI}"
    assert declared_short_title_uncorroborated(
        _short_title_ref("Deep leraning", foreign), _short_title_target()) is True
    assert declared_short_title_uncorroborated(
        _short_title_ref("Deep learning", foreign.replace("leraning", "learning")),
        _short_title_target()) is False


@pytest.mark.parametrize("raw", [
    # A genuine typo under the record's own byline.
    "LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep leraning. Nature, 521(7553), 436–444. "
    f"https://doi.org/{_LECUN_DOI}",
    "Pearl, J. (2010). Casual inference. The International Journal of Biostatistics, 6(2), "
    f"1–62. https://doi.org/{_CAUSAL_DOI}",
    # A book's title extended by a comma: edition, volume or publisher.
    "Goodfellow, I., Bengio, Y. and Courville, A. (2016) Deep learning, 2nd edn. Cambridge, MA: "
    f"MIT Press. https://doi.org/{_DL_BOOK_DOI}",
    "Goodfellow, I., Bengio, Y. and Courville, A. (2016) Deep Learning, MIT Press, Cambridge, MA. "
    f"https://doi.org/{_DL_BOOK_DOI}",
    "Goodfellow I, Bengio Y, Courville A. Deep learning, volume 1. Cambridge: MIT Press; 2016. "
    f"doi:{_DL_BOOK_DOI}",
    # A year one apart or a date note in the byline is no book-form disagreement.
    "Norton, M. I., & Ariely, D. (2010). Building a better America—One wealth quintile at a "
    "time. https://doi.org/10.1177/1745691610393524",
    "Norton, M. I., & Ariely, D. (2011, January). Building a better America—One wealth quintile "
    "at a time. https://doi.org/10.1177/1745691610393524",
    "Norton, M. I., & Ariely, D. (in press). Building a better America—One wealth quintile at a "
    "time. https://doi.org/10.1177/1745691610393524",
    "Brunetti, A., & Weder, B. (2002). A free press is bad news for corruption. "
    "https://doi.org/10.1016/S0047-2727(01)00186-4",
    "Kuhn, D., Garcia-Mila, M., Zohar, A., & Andersen, C. (1996). Strategies of knowledge "
    "acquisition. Wiley. https://doi.org/10.2307/1166059",
    "Roe, J. (2018, May). Introduction: The politics of memory. In J. Roe (Ed.), Memory politics "
    f"in Europe (pp. 1-20). Cambridge University Press. https://doi.org/{_CHAPTER_DOI}",
])
def test_legitimate_slips_on_a_declared_doi_record_stay_verified(raw):
    result = _resolve(raw)

    assert result["status"] == "resolved", result
    assert result["reference_status_tag"] == "verified"


@pytest.mark.parametrize("raw, expected", [
    ("Hastie, T., & Tibshirani, R. (2009, January). Boosting and additive trees. In X.", True),
    ("Hastie, T. (in press). Boosting and additive trees. In X.", True),
    ("Hastie, T. (n.d.). Boosting and additive trees. In X.", True),
    ("(2009, May). Boosting and additive trees. In X.", False),
])
def test_entry_head_allows_a_date_note_but_still_needs_a_record_author(raw, expected):
    from core.resolve.adjudication_doi import _entry_head_names_only_record_authors

    assert _entry_head_names_only_record_authors(
        raw, "Boosting and additive trees", _ESL_BOOK_RECORD["author"],
    ) is expected


_SELYE_DOI = "10.1037/h0050390"


def _selye_target() -> dict:
    return {
        "status": "resolved", "via": "crossref", "work_type": "book",
        "matched_title": "Stress",
        "_selected_crossref_title_context": {
            "provider": "crossref", "record_id": _SELYE_DOI, "primary_title": "Stress",
            "scoring_message": {"author": [{"given": "Hans", "family": "Selye"}]},
        },
    }


@pytest.mark.parametrize("raw, authors", [
    # A byline naming another author besides the record's.
    ("Selye, H., & Folkman, S. (1984). Stress, appraisal, and coping. Springer. "
     f"https://doi.org/{_SELYE_DOI}", ["Selye, H.", "Folkman, S."]),
    # No parsed authors and a foreign entry head.
    ("Lazarus, R. S., & Folkman, S. (1984). Stress, appraisal, and coping. Springer. "
     f"https://doi.org/{_SELYE_DOI}", []),
])
def test_comma_extends_a_short_book_title_only_under_the_records_own_byline(raw, authors):
    ref = {"doi": _SELYE_DOI, "title": "Stress, appraisal, and coping", "year": "1984",
           "raw_entry": raw, "authors": authors}

    assert declared_short_title_uncorroborated(ref, _selye_target()) is True
    # Under the record's own byline the comma still closes the registered title.
    own = {**ref, "authors": ["Selye, H."], "title": "Stress, 2nd edn",
           "raw_entry": f"Selye, H. (1984). Stress, 2nd edn. Springer. https://doi.org/{_SELYE_DOI}"}
    assert declared_short_title_uncorroborated(own, _selye_target()) is False


@pytest.mark.parametrize("raw, expected", [
    # A surname that is also a month or "press" is a name before the year note.
    ("March, J. G., & Hastie, T. (2009). Boosting and additive trees. In X.", False),
    ("May, R., & Hastie, T. (2009). Boosting and additive trees. In X.", False),
    ("Press, W. H., & Hastie, T. (2009). Boosting and additive trees. In X.", False),
    ("Smith, W. H., & Hastie, T. (2009). Boosting and additive trees. In X.", False),
    # Date words inside the year's parentheses remain a date note.
    ("Hastie, T., & Tibshirani, R. (2009, March). Boosting and additive trees. In X.", True),
    ("Hastie, T. (in press). Boosting and additive trees. In X.", True),
])
def test_entry_head_date_words_are_admitted_only_in_the_year_note(raw, expected):
    from core.resolve.adjudication_doi import _entry_head_names_only_record_authors

    assert _entry_head_names_only_record_authors(
        raw, "Boosting and additive trees", _ESL_BOOK_RECORD["author"],
    ) is expected


def test_march_and_olsen_byline_is_not_the_olsen_record_head():
    from core.resolve.adjudication_doi import _entry_head_names_only_record_authors

    raw = ("March, J. G., & Olsen, J. P. (1989). Rediscovering institutions. In X.")
    assert _entry_head_names_only_record_authors(
        raw, "Rediscovering institutions", [{"given": "Johan P.", "family": "Olsen"}],
    ) is False


def test_entry_head_with_sharp_s_is_sliced_at_the_raw_title_offset():
    from core.resolve.adjudication_doi import _entry_head_names_only_record_authors

    # casefold() turns each "ß" into "ss": the head must still end at the title.
    raw = "Strauß, A., & Weiß, B. (2011). Cited title. In Edited book."
    authors = [
        {"given": "Anna", "family": "Strauß"},
        {"given": "Berta", "family": "Weiß"},
    ]
    assert _entry_head_names_only_record_authors(raw, "Cited title", authors) is True
