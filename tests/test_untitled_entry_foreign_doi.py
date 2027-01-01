"""An entry without a title whose DOI is another article's: other authors, volume and pages.

It is accused only when both searches for the cited article answer and find nothing.
"""

import json
import urllib.parse

import pytest

from core.infra.db.resolve_transport_storage import _PROVIDER_OPERATIONS
from core.infra.db.resolve_attempt_validation import validate_resolve_attempts
from core.parse.parsing_common import default_parse_references
from core.resolve import pmc_complete_issue
from core.resolve import service as resolve_service
from core.resolve.adjudication_declared_record import printed_place
from core.resolve.providers._crossref.candidates import titleless_entry_names_record
from core.resolve.providers._openalex.place_search import _may_be_cited_journal

_DOI = "10.1056/NEJMoa1606774"
_REGISTERED = {
    "DOI": _DOI.lower(), "type": "journal-article",
    "title": ["Pembrolizumab versus Chemotherapy for PD-L1-Positive Non-Small-Cell Lung Cancer"],
    "author": [{"given": "Martin", "family": "Reck", "sequence": "first"},
               {"given": "Andrew G.", "family": "Robinson", "sequence": "additional"}],
    "issued": {"date-parts": [[2016, 11, 10]]},
    "container-title": ["New England Journal of Medicine"], "short-container-title": ["N Engl J Med"],
    "volume": "375", "issue": "19", "page": "1823-1833",
}
_CITED = {
    **_REGISTERED, "DOI": "10.1056/nejm.other", "title": ["Another trial about nothing alike whatsoever"],
    "author": [{"given": "Lucia", "family": "Marchetti", "sequence": "first"},
               {"given": "R. K.", "family": "Thompson", "sequence": "additional"}],
    "issued": {"date-parts": [[2014, 7, 3]]}, "volume": "371", "issue": "4", "page": "77-81",
}
_JOURNALS = (
    "Journal Title,NLM Title Abbreviation (TA),Publisher,ISSN (print),ISSN (online),"
    "NLM Unique ID,Most Recent,Earliest,Release Delay (Embargo),Agreement Status,"
    "Agreement to Deposit,Journal Note,PMC URL\n"
    "Unrelated Journal,Unrelated J,Example,0000-0000,0000-0000,1,,,,,,,\n")
_VANCOUVER = "Marchetti L, Thompson RK. N Engl J Med. 2014;371(4):77-81."
_APA = "Marchetti, L., & Thompson, R. K. (2014). New England Journal of Medicine, 371(4), 77–81."
_PHYSICS = "L. Marchetti, N. Engl. J. Med. 371, 77 (2014)."
_ENTRIES = (_VANCOUVER, _APA, _PHYSICS)


def _work(*authors, journal=None):
    return {"id": "https://openalex.org/W1", "title": "Some work",
            "primary_location": {"source": {"display_name": journal} if journal else None},
            "authorships": [{"raw_author_name": name, "author": {"display_name": name}} for name in authors]}


@pytest.fixture
def archives(monkeypatch):
    """The answers of the two searches; None stands for no answer."""
    answers = {"registered": _REGISTERED, "crossref": [], "place": [_work("Bo Zedler")], "count": None,
               "pubmed": "NOT_FOUND"}
    monkeypatch.setattr(resolve_service._rw, "load", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(resolve_service, "_OPENALEX_API_KEY", "test-key")
    monkeypatch.setenv("OPENALEX_API_KEY", "test-key")
    pmc_complete_issue.reset_cache()

    def get(url, *_args, **_kwargs):
        parsed = urllib.parse.urlsplit(str(url))
        host, path = parsed.hostname or "", urllib.parse.unquote(parsed.path)
        query = urllib.parse.parse_qs(parsed.query)
        if host == "doi.org":
            return 200, json.dumps(
                [{"DOI": _DOI, "RA": "Crossref"}] if "/doiRA/" in path else {"responseCode": 1, "handle": _DOI})
        if host == "api.crossref.org" and path.startswith("/works/"):
            return 200, json.dumps({"status": "ok", "message": answers["registered"]})
        if host == "api.crossref.org":
            items = answers["crossref"]
            return (503, "{}") if items is None else (200, json.dumps(
                {"status": "ok", "message": {"items": items, "total-results": len(items)}}))
        if host == "api.openalex.org" and "biblio.volume" in query.get("filter", [""])[0]:
            answers["asked"] = query["filter"][0]
            works = answers["place"]
            if works and answers["count"]:
                works = works * 100 if int(query["page"][0]) * 100 <= answers["count"] else []
            return (503, "{}") if works is None else (200, json.dumps(
                {"results": works, "meta": {"count": answers["count"] or len(works)}}))
        if host == "api.openalex.org":
            return 200, json.dumps({"results": [], "meta": {"count": 0}})
        if path.endswith("/jlist.csv"):
            return 200, _JOURNALS
        if "ecitmatch" in path:
            return 200, "|".join(query["bdata"][0].split("|")[:6] + [answers["pubmed"]])
        if "esearch" in path:
            return 200, json.dumps({"esearchresult": {"count": "0", "idlist": []}})
        if host == "www.ebi.ac.uk":
            return 200, json.dumps({"hitCount": 0, "resultList": {"result": []}})
        return 404, "{}"

    monkeypatch.setattr(resolve_service, "_get", get)
    yield answers
    pmc_complete_issue.reset_cache()


def _tag(entry):
    ref, = default_parse_references(f"{entry} doi:{_DOI}")
    assert not ref.get("title")
    return resolve_service.resolve(ref)["reference_status_tag"]


@pytest.mark.parametrize("entry", _ENTRIES)
def test_another_articles_doi_accuses_an_entry_no_archive_knows(archives, entry):
    assert _tag(entry) == "suspected_fabricated"
    assert archives["asked"] == "biblio.volume:371,biblio.first_page:77,publication_year:2012-2015"


@pytest.mark.parametrize("entry", _ENTRIES)
@pytest.mark.parametrize("answers", [
    {"crossref": [_CITED]}, {"crossref": None},
    {"place": [_work("Bo Zedler"), _work("Lucia Marchetti")]}, {"place": None},
    {"count": 301}, {"count": 250}, {"place": [_work()]},
], ids=["crossref finds it", "crossref down", "openalex finds it", "openalex down", "too many", "pages missing", "unsigned"])
def test_an_article_found_or_an_archive_without_an_answer_never_accuses(archives, entry, answers):
    archives.update(answers)
    assert _tag(entry) == "identifier_error_unresolved"


@pytest.mark.parametrize(("journal", "tag"), [
    ("Foot & Ankle Surgery", "suspected_fabricated"),
    ("New England Journal of Medicine", "identifier_error_unresolved"),
    ("The Journal", "identifier_error_unresolved"),
    ("Medicina Clínica", "identifier_error_unresolved"),
])
def test_an_unsigned_article_counts_only_when_its_journal_may_be_the_cited_one(archives, journal, tag):
    archives["place"] = [_work("Bo Zedler"), _work(journal=journal)]
    assert _tag(_VANCOUVER) == tag


@pytest.mark.parametrize(("authors", "journal", "tag"), [
    (("Bo Zedler",), "New England Journal of Medicine", "suspected_fabricated"),
    (("Bo Zedler",), "Foot & Ankle Surgery", "identifier_error_unresolved"),
    (("А. А. Иванов",), "New England Journal of Medicine", "identifier_error_unresolved"),
    (("Bo Zedler", "А. А. Иванов"), "New England Journal of Medicine", "identifier_error_unresolved"),
    (("L. Markietti",), "New England Journal of Medicine", "identifier_error_unresolved"),
    (("Bo Zedler",), "Journal of Medicine", "identifier_error_unresolved"),
    (("Lucia Marcheti",), "New England Journal of Medicine", "identifier_error_unresolved"),
])
def test_a_journal_that_cannot_be_read_counts_until_the_cited_place_is_taken(archives, authors, journal, tag):
    archives["place"] = [_work(*authors, journal=journal), _work(journal="理学療法学")]
    assert _tag(_APA) == tag


def test_an_umlaut_written_in_full_is_the_same_author(archives):
    archives["place"] = [_work("K. Müller")]
    assert _tag(_APA.replace("Marchetti", "Mueller")) == "identifier_error_unresolved"


def test_no_article_at_an_article_number_says_nothing(archives):
    archives["place"] = []
    assert _tag(_APA) == "suspected_fabricated"
    assert _tag(_APA.replace("77–81", "e012317")) == "identifier_error_unresolved"


def test_the_search_is_a_registered_operation():
    assert ("openalex", "cited_place") in _PROVIDER_OPERATIONS


@pytest.mark.parametrize(("printed", "journal", "same"), [
    ("jama", "Journal of the American Medical Association", True),
    ("pnas", "Proceedings of the National Academy of Sciences", True),
    ("ecol", "Journal of Industrial Ecology", True),
    ("jama", "Foot & Ankle Surgery", False),
])
def test_an_abbreviated_journal_may_be_the_cited_one(printed, journal, same):
    assert _may_be_cited_journal(_work(journal=journal), {printed}) is same


def test_every_page_of_the_cited_place_is_read(archives):
    archives["count"] = 300
    assert _tag(_VANCOUVER) == "suspected_fabricated"


@pytest.mark.parametrize("entry", (_VANCOUVER, _PHYSICS))
def test_a_journal_pubmed_does_not_know_leaves_the_answer_to_the_other_search(archives, entry):
    archives["pubmed"] = "NOT_FOUND;INVALID_JOURNAL"
    assert _tag(entry) == "suspected_fabricated"
    archives["place"] = None
    assert _tag(entry) == "identifier_error_unresolved"


def test_the_attempts_behind_the_accusation_can_be_stored(archives):
    archives["pubmed"] = "NOT_FOUND;INVALID_JOURNAL"
    ref, = default_parse_references(f"{_VANCOUVER} doi:{_DOI}")
    attempts = resolve_service.resolve(ref)["attempts"]
    assert {"openalex_place", "pubmed_citation_match"} <= {row.get("via") for row in attempts}
    assert len(validate_resolve_attempts(attempts)) == len(attempts)


@pytest.mark.parametrize("registered", [
    {"author": [{"given": "R. K.", "family": "Thompson", "sequence": "first"}]},
    {"volume": "371"}, {"page": "77-90"}, {"volume": None}, {"page": None}, {"author": []},
    {"type": "book"},
], ids=["same author", "same volume", "same page", "no volume", "no page", "no authors", "a book"])
def test_a_record_that_shares_or_leaves_out_a_field_never_accuses(archives, registered):
    archives["registered"] = {**_REGISTERED, **registered}
    assert _tag(_VANCOUVER) != "suspected_fabricated"


@pytest.mark.parametrize("entry", [
    "N Engl J Med. 2014;371(4):77-81.",
    "Marchetti L, Thompson RK. N Engl J Med. 2014.",
])
def test_an_entry_without_its_own_authors_or_place_never_accuses(archives, entry):
    ref, = default_parse_references(f"{entry} doi:{_DOI}")
    assert resolve_service.resolve(ref)["reference_status_tag"] != "suspected_fabricated"


@pytest.mark.parametrize(("entry", "place"), [
    (_VANCOUVER, ("371", "77")), (_APA, ("371", "77")), (_PHYSICS, ("371", "77")),
    ("Marchetti L. Nature 2014, 371, 77-81.", ("371", "77")),
    ("Marchetti L. Nature, July 3, 2014.", None),
    ("Marchetti L. Nature 371:77, 372:80 (2014).", None),
    ("R. F. Engle, Econometrica, vol. 50, no. 4, pp. 987-1007, 1982.", None),
    ("R. F. Engle, Econometrica, vol. 50, pp. 987-1007, 1982.", ("50", "987")),
    ("Smith, J.; Jones, K. J. Am. Chem. Soc. 2015, 137, 4, 1572-1580.", None),
    ("Smith, J.; Jones, K. J. Am. Chem. Soc. 2015, 137, 1572-1580.", ("137", "1572")),
    ("Smith J, Phys. Rev. D 91, 4, 043001 (2015)", None),
    ("Smith J, Science 347, 6217, 78-81 (2015)", None),
    ("Smith J, Econometrica 50, 4-5, 987-1007 (1982)", None),
    ("Smith J, Brain 2015, 138, Pt 5, 1234-1245", None),
    ("Smith J, Jones K. Ann Surg 2015 Mar 14, 261: 12-20", None),
    ("Smith J, Jones K. Neurology 84(14 Suppl), P3.123 (2015)", None),
    ("Turing AM. Mind 59.236 (1950): 433-460", None),
    ("Butler J. PMLA 128.1 (2013): 193-200", None),
    ("Chomsky N. Language 35/1, 26-58 (1959)", None),
    ("Rossi M. Rivista di filosofia, vol. 45, fasc. 3, pp. 123-145, 1954", None),
    ("Dupont J. Revue de métaphysique, t. 45, n° 3, p. 123-145, 1938", None),
    ("Garcia P. Revista de Occidente, vol. 12, núm. 3, pp. 45-67 (1975)", None),
    ("Schmidt H. Z. Phys., Bd. 43, Heft 3, 172 (1927)", None),
    ("Smith J. J Foo 12 Is 3, 45 (2015)", None),
    ("[12] J. Smith, Nature 521, 436 (2015)", ("521", "436")),
    ("Smith J. J Foo, v. 34, p. 411, 2015", ("34", "411")),
    ("Smith J, Jones K. Lancet 2015 Mar 14;385(9972):956-68.", ("385", "956")),
    ("Autor D, J. Econ. Perspect. 29, 3-30, 2015.", ("29", "3")),
])
def test_the_volume_and_first_page_printed_in_an_entry(entry, place):
    assert printed_place(entry) == place


@pytest.mark.parametrize(("entry", "named"), [
    (_PHYSICS, True), (_VANCOUVER, True), ("L. Marchetti, N. Engl. J. Med. 371, 77 (2015).", True),
    ("L. Marchetti, N. Engl. J. Med. 371, 77-99 (2014).", False),
    ("L. Marchetti, N. Engl. J. Med. 371, 778 (2014).", False),
    ("L. Marchetti, N. Engl. J. Med. 371, 77 (2009).", False),
])
def test_a_first_page_alone_names_the_record(entry, named):
    assert titleless_entry_names_record(entry, _CITED, titles=_CITED["title"]) is named


@pytest.mark.parametrize(("change", "named"), [
    ({"volume": None, "issue": None, "page": None}, True),
    ({"volume": "371A"}, True), ({"volume": "371-372"}, True), ({"page": "S77-S81"}, True),
    ({"page": None}, True),
    # Another volume, another journal and another author stay another article.
    ({"volume": "370", "page": None}, False),
    ({"page": None, "container-title": ["Foot & Ankle Surgery"], "short-container-title": []}, False),
    ({"page": None, "author": [{"given": "Bo", "family": "Zedler", "sequence": "first"}]}, False),
    ({"page": "S78-S81"}, False),
])
@pytest.mark.parametrize("entry", _ENTRIES)
def test_a_record_without_a_usable_place_is_named_by_author_year_and_journal(entry, change, named):
    assert titleless_entry_names_record(entry, {**_CITED, **change}, titles=_CITED["title"]) is named


def test_the_cited_article_registered_without_volume_or_pages_never_accuses(archives):
    archives["crossref"] = [{key: value for key, value in _CITED.items() if key not in ("volume", "issue", "page")}]
    assert _tag(_VANCOUVER) == "identifier_error_unresolved"


@pytest.mark.parametrize(("place", "tag"), [
    ("2014;32(15_suppl):8007.", "identifier_error_unresolved"),
    ("2014;32 Suppl 3:807-9.", "identifier_error_unresolved"),
    ("2014;5:4077.", "identifier_error_unresolved"),
    ("2014;5:4077-4081.", "suspected_fabricated"),
    ("1994;5:4077.", "suspected_fabricated"),
    ("2014;5:407.", "suspected_fabricated"),
])
def test_a_supplement_or_an_article_number_may_be_missing_from_the_archive(archives, place, tag):
    assert _tag(f"Marchetti L, Thompson RK. N Engl J Med. {place}") == tag


@pytest.mark.parametrize("entry", [
    "Иванов А.А., Петров Б.В. ЖЭТФ. 2014;145(1):77-84.",
    "А. А. Иванов, Б. В. Петров, ЖЭТФ 145, 77 (2014).",
    "Παπαδόπουλος Α. Ιατρική. 2014;105(1):77-84.",
    "张伟, 李娜. 中华肿瘤杂志. 2014;36(1):77-81.",
])
def test_names_in_another_alphabet_are_not_other_names(archives, entry):
    """The English edition prints other names, volume and pages for the same article."""
    archives["registered"] = {**_REGISTERED, "volume": "118", "issue": "1", "page": "69-75",
                              "issued": {"date-parts": [[2014, 1, 10]]}}
    ref, = default_parse_references(f"{entry} doi:{_DOI}")
    assert resolve_service.resolve(ref)["reference_status_tag"] != "suspected_fabricated"
