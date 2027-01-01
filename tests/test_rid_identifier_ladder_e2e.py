"""R-ID ladder end to end: arXiv DOI existence and an outage after a nonexistent DOI.

The transport is the one of the identifier-repair lifecycle tests; only the
arXiv DOI routes are added to it.
"""

from __future__ import annotations

import io
import urllib.error
import urllib.parse

import pytest

from core.resolve import pmc_complete_issue
from core.resolve import service as resolve_service
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata
from core.resolve.bibliographic_verdict import bibliographic_verdict
from tests.test_resolve_identifier_repair_lifecycle import (
    _CitationTransport, _FakeClock, _install_transport, _reference,
)

ARXIV_DOI = "10.48550/arXiv.2612.01234"
ARXIV_ENTRY = """<feed xmlns="http://www.w3.org/2005/Atom"
 xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
 <opensearch:totalResults>1</opensearch:totalResults>
 <entry><id>http://arxiv.org/abs/2612.01234v1</id><title>Treatment effects on clinical outcomes</title>
 <summary>S</summary><published>2018-01-01T00:00:00Z</published>
 <author><name>Alice Smith</name></author></entry></feed>"""
ARXIV_EMPTY = """<feed xmlns="http://www.w3.org/2005/Atom"
 xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
 <opensearch:totalResults>0</opensearch:totalResults></feed>"""


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(resolve_service._rw, "load", lambda *_a, **_k: set())
    pmc_complete_issue.reset_cache()
    yield
    pmc_complete_issue.reset_cache()


class _ArxivDoiTransport(_CitationTransport):
    """doi.org does not know the arXiv DOI; ``id_list`` answers as configured."""

    def __init__(self, clock, id_list, **kwargs):
        super().__init__(clock, openalex_candidate=False, **kwargs)
        self.id_list = id_list
        self.id_list_urls: list[str] = []

    def __call__(self, url, accept="application/json", headers_extra=None, **kwargs):
        parsed = urllib.parse.urlsplit(str(url))
        host, path = (parsed.hostname or "").casefold(), urllib.parse.unquote(parsed.path)
        if host == "doi.org" and ARXIV_DOI.casefold() in path.casefold():
            self.calls.append(str(url))
            if path.startswith("/api/handles/"):
                return self._json({"responseCode": 100, "handle": ARXIV_DOI})
            return self._json([{"DOI": ARXIV_DOI, "status": "DOI does not exist"}])
        if host == "export.arxiv.org" and "id_list" in parsed.query:
            self.calls.append(str(url))
            self.id_list_urls.append(str(url))
            if isinstance(self.id_list, Exception):
                raise self.id_list
            return self.id_list
        return super().__call__(url, accept, headers_extra, **kwargs)


def _arxiv_reference() -> dict:
    ref = _reference()
    ref["doi"] = ARXIV_DOI
    return ref


def _resolve(monkeypatch, transport_factory, ref):
    clock = _FakeClock()
    transport = transport_factory(clock)
    _install_transport(monkeypatch, clock, transport)
    return resolve_service.resolve(ref), transport


def _arxiv_attempts(result):
    return [a for a in result["attempts"]
            if a.get("via") == "arxiv" and "id_list" in str(a.get("record_id"))]


def test_arxiv_doi_absent_with_nothing_found_is_suspected_fabricated(monkeypatch):
    result, transport = _resolve(
        monkeypatch, lambda clock: _ArxivDoiTransport(clock, (200, ARXIV_EMPTY)), _arxiv_reference())
    assert len(transport.id_list_urls) >= 1
    attempt, = _arxiv_attempts(result)
    assert attempt["status"] == "not_found"
    assert result["status"] == "not_found"
    assert result["reference_status_tag"] == "suspected_fabricated"


def test_arxiv_doi_unknown_is_unresolved_never_fabricated(monkeypatch):
    for label, answer in (
        ("429", urllib.error.HTTPError("u", 429, "slow", {}, io.BytesIO(b""))),
        ("503", (503, "")),
        ("empty feed without total", (200, '<feed xmlns="http://www.w3.org/2005/Atom" />')),
        ("timeout", TimeoutError("slow")),
    ):
        result, _ = _resolve(
            monkeypatch, lambda clock, a=answer: _ArxivDoiTransport(clock, a), _arxiv_reference())
        attempt = _arxiv_attempts(result)[0]
        assert attempt["status"] == "unresolved", label
        adjudication = result["evidence_profile"]["bibliographic_adjudication"]
        assert adjudication["check_status"] == "incomplete", label
        assert result["reference_status_tag"] == "identifier_error_unresolved", label


def test_arxiv_doi_that_exists_is_not_a_hard_identifier_error(monkeypatch):
    result, _ = _resolve(
        monkeypatch, lambda clock: _ArxivDoiTransport(clock, (200, ARXIV_ENTRY)), _arxiv_reference())
    attempt = _arxiv_attempts(result)[0]
    assert attempt["status"] == "resolved" and attempt["enrichment_only"] is True
    assert result["status"] != "not_found"
    assert result["reference_status_tag"] != "suspected_fabricated"
    assert not any(item.get("kind") == "identifier_not_found"
                   for item in result["evidence_profile"]["bibliographic_adjudication"]["refutations"])


def test_declared_arxiv_doi_not_written_in_the_entry_resolves_to_the_preprint(monkeypatch):
    """An arXiv DOI the citation declares but
    the Vancouver entry does not print (a PDF link may carry it) names the
    preprint, as a written one does: its arXiv record, matched by the title and
    author gates, is the cited identity."""
    result, _ = _resolve(
        monkeypatch, lambda clock: _ArxivDoiTransport(clock, (200, ARXIV_ENTRY)), _arxiv_reference())
    assert result["status"] == "resolved"
    assert result["via"] == "arxiv_search"
    assert result["reference_status_tag"] == "verified"


def test_declared_arxiv_doi_of_another_record_is_never_verified(monkeypatch):
    """The arXiv record must itself match the citation; another title
    there identifies nothing, and nothing is verified."""
    other = ARXIV_ENTRY.replace(
        "Treatment effects on clinical outcomes", "Quartz zebrafish lunar convergence")
    result, _ = _resolve(
        monkeypatch, lambda clock: _ArxivDoiTransport(clock, (200, other)), _arxiv_reference())
    assert result["status"] != "resolved"
    assert result["reference_status_tag"] not in {"verified", "verified_with_identifier_error"}


def test_listed_arxiv_doi_of_another_work_keeps_the_hard_identifier_error(monkeypatch):
    """arXiv listing the id
    does not bind it to the citation.

    DOI.org does not register the declared arXiv DOI, so the nonexistent
    identifier rule applies whether or not the entry
    prints it: the cited work is searched, and the arXiv record names another
    paper, so nothing finds it and the reference stays suspected_fabricated.
    """
    foreign_entry = ARXIV_ENTRY.replace(
        "Treatment effects on clinical outcomes",
        "Mixed precision training of deep convolutional networks",
    ).replace("Alice Smith", "Bruno Keller")
    result, _ = _resolve(
        monkeypatch, lambda clock: _ArxivDoiTransport(clock, (200, foreign_entry)), _arxiv_reference())
    attempt, = _arxiv_attempts(result)
    assert attempt["status"] == "resolved"
    assert result["status"] == "not_found"
    assert result["reference_status_tag"] == "suspected_fabricated"


class _RegisteredArxivDoiTransport(_ArxivDoiTransport):
    """doi.org registers the arXiv DOI at DataCite, whose record has ``title``."""

    def __init__(self, clock, id_list, title, creator=("Smith", "Alice"), **kwargs):
        super().__init__(clock, id_list, **kwargs)
        self.title = title
        self.creator = creator

    def __call__(self, url, accept="application/json", headers_extra=None, **kwargs):
        parsed = urllib.parse.urlsplit(str(url))
        host, path = (parsed.hostname or "").casefold(), urllib.parse.unquote(parsed.path)
        if host == "doi.org" and ARXIV_DOI.casefold() in path.casefold():
            self.calls.append(str(url))
            if path.startswith("/api/handles/"):
                return self._json({"responseCode": 1, "handle": ARXIV_DOI})
            return self._json([{"DOI": ARXIV_DOI, "RA": "DataCite"}])
        if host == "api.datacite.org" and ARXIV_DOI.casefold() in path.casefold():
            self.calls.append(str(url))
            return self._json({"data": {"id": ARXIV_DOI.lower(), "type": "dois", "attributes": {
                "doi": ARXIV_DOI.lower(), "titles": [{"title": self.title}],
                "creators": [{"name": ", ".join(self.creator), "familyName": self.creator[0],
                              "givenName": self.creator[1]}],
                "publicationYear": 2018, "types": {"resourceTypeGeneral": "Preprint"},
                "publisher": "arXiv"}}})
        return super().__call__(url, accept, headers_extra, **kwargs)


@pytest.mark.parametrize("written", [True, False], ids=["written", "not-written"])
def test_registered_arxiv_doi_of_another_work(monkeypatch, written):
    """A declared arXiv DOI registered to
    another work is red when the entry prints it; one the entry does not
    print (a link) accuses nothing and verifies nothing, as for every DOI."""
    title = "Quartz zebrafish lunar convergence"
    ref = _arxiv_reference()
    if written:
        ref["raw_entry"] += f" doi:{ARXIV_DOI}"
    other = ARXIV_ENTRY.replace("Treatment effects on clinical outcomes", title)
    result, _ = _resolve(
        monkeypatch,
        lambda clock: _RegisteredArxivDoiTransport(clock, (200, other), title), ref)
    assert result["status"] != "resolved"
    assert result["reference_status_tag"] == (
        "suspected_fabricated" if written else "unverified")


def test_written_arxiv_doi_of_the_cited_title_by_another_author_is_never_red(monkeypatch):
    """Only the graded title rule makes a
    written arXiv DOI the DOI of another work; a record that fails the author
    gate alone is unverified, never red and never verified."""
    title = "Treatment effects on clinical outcomes"
    ref = _arxiv_reference()
    ref["raw_entry"] += f" doi:{ARXIV_DOI}"
    other = ARXIV_ENTRY.replace("Alice Smith", "Mario Rossi")
    result, _ = _resolve(
        monkeypatch,
        lambda clock: _RegisteredArxivDoiTransport(
            clock, (200, other), title, creator=("Rossi", "Mario")),
        ref)
    assert result["status"] != "resolved"
    assert result["reference_status_tag"] not in {
        "suspected_fabricated", "verified", "verified_with_identifier_error"}


@pytest.mark.parametrize("version", ["", "v2"], ids=["unversioned", "versioned"])
@pytest.mark.parametrize("written", [True, False], ids=["written", "not-written"])
def test_unregistered_arxiv_doi_of_the_cited_title_by_another_author_is_unverified(
        monkeypatch, written, version):
    """DOI.org does not
    register the arXiv DOI, and arXiv lists the cited title under another first
    author. The title rule does not read it as another work, and the author
    gate alone never accuses: the reference is unverified, not red."""
    ref = _arxiv_reference()
    ref["doi"] = ARXIV_DOI + version
    if written:
        ref["raw_entry"] += f" doi:{ARXIV_DOI}{version}"
    other = ARXIV_ENTRY.replace("Alice Smith", "Mario Rossi")
    if version:
        # arXiv answers a versioned id_list lookup with that version's record.
        other = other.replace("2612.01234v1", "2612.01234" + version)
    result, _ = _resolve(
        monkeypatch, lambda clock: _ArxivDoiTransport(clock, (200, other)), ref)
    assert result["status"] != "resolved"
    assert result["reference_status_tag"] == "unverified"


@pytest.mark.parametrize("suffix", [f" doi:{ARXIV_DOI}", " arXiv:2612.01234"])
def test_written_arxiv_identifier_on_a_vancouver_entry_resolves_to_the_preprint(monkeypatch, suffix):
    """A9 decision 9: an arXiv DOI the entry itself carries names the preprint identity."""
    ref = _arxiv_reference()
    ref["raw_entry"] += suffix
    result, _ = _resolve(
        monkeypatch, lambda clock: _ArxivDoiTransport(clock, (200, ARXIV_ENTRY)), ref)
    assert result["status"] == "resolved"
    assert result["via"] == "arxiv_search"
    assert result["reference_status_tag"] == "verified"


class _SearchOutageTransport(_CitationTransport):
    """The Crossref title search answers 503: the search for the cited work is incomplete."""

    def __call__(self, url, accept="application/json", headers_extra=None, **kwargs):
        parsed = urllib.parse.urlsplit(str(url))
        if (parsed.hostname or "").casefold() == "api.crossref.org" and parsed.path.rstrip("/") == "/works":
            self.calls.append(str(url))
            return 503, "{}"
        return super().__call__(url, accept, headers_extra, **kwargs)


def test_nonexistent_doi_then_search_outage_is_identifier_error_unresolved(monkeypatch):
    ref = _reference()
    result, _ = _resolve(
        monkeypatch, lambda clock: _SearchOutageTransport(clock, openalex_candidate=False), ref)
    adjudication = result["evidence_profile"]["bibliographic_adjudication"]
    assert result["status"] == "not_found"
    assert adjudication["check_status"] == "incomplete"
    assert result["reference_status_tag"] == "identifier_error_unresolved"


def test_nonexistent_doi_with_a_complete_empty_search_is_suspected_fabricated(monkeypatch):
    result, _ = _resolve(
        monkeypatch, lambda clock: _CitationTransport(clock, openalex_candidate=False), _reference())
    adjudication = result["evidence_profile"]["bibliographic_adjudication"]
    assert adjudication["check_status"] == "complete" and adjudication["outcome"] == "refuted"
    assert result["reference_status_tag"] == "suspected_fabricated"


# --- finalize wiring: declared-record verdict -> status -> tag --------------------

from core.resolve.providers._pubmed import coordinates as pubmed_coordinates  # noqa: E402
from tests.test_rid_identifier_identity import (  # noqa: E402
    HALLMARKS, RECK, RECK_TITLE, TRANSLATED, _catalog_record, _epmc_record, _isbn_ref,
    _pmid_ref,
)

REAL_DOI = "10.1056/NEJMoa1606774"
ITALIAN_TITLE = "Immunoterapia di prima linea nel carcinoma polmonare avanzato"
# Own byline, a translated title and no volume/pages: the translated-title guard
# (own byline plus two agreeing coordinates) does not fire, the record is contradicted.
ITALIAN = f"Reck M. {ITALIAN_TITLE}. 2016. PMID: 27718847."
LECUN = dict(
    pmid="26017442", matched_title="Deep learning.", matched_year=2015,
    matched_authors=["LeCun Y", "Bengio Y", "Hinton G"],
    matched_author_records=[{"family": "LeCun", "given": "Yann"},
                            {"family": "Bengio", "given": "Yoshua"},
                            {"family": "Hinton", "given": "Geoffrey"}],
    _library_venue="Nature", matched_journal_abbrev="Nature",
    matched_volume="521", matched_issue="7553", matched_page="436-444",
    identifiers={"pmid": "26017442", "doi": "10.1038/nature14539"}, doi="10.1038/nature14539",
)


@pytest.fixture
def _quiet_providers(monkeypatch):
    clock = _FakeClock()
    _install_transport(monkeypatch, clock, _CitationTransport(clock, openalex_candidate=False))
    monkeypatch.setattr(pubmed_coordinates, "pubmed_coordinate_correction_search", lambda *a, **k: None)
    monkeypatch.setattr(pubmed_coordinates, "pubmed_coordinate_occupancy_search", lambda *a, **k: None)
    monkeypatch.setattr(resolve_service.resolver_modules, "occupy_coordinates", lambda _ref: [])
    monkeypatch.setattr(resolve_service.resolver_modules, "resolve_enrichers", lambda: [])


def _finalize(monkeypatch, ref, record, fallback):
    monkeypatch.setattr(resolve_service, "_identifier_fallback_search", lambda _ref: fallback)
    return resolve_service._finalize_discovery(ref, {"result": dict(record), "attempts": [dict(record)]})


UNVERIFIED = {"status": "unverified", "via": "crossref_metadata", "reason": "no compatible candidate"}


def test_contradicted_pmid_record_is_suspected_fabricated(monkeypatch, _quiet_providers):
    ref = _pmid_ref(HALLMARKS + " PMID: 27718847.")
    result = _finalize(monkeypatch, ref, _epmc_record(identifiers={"pmid": "27718847"}), UNVERIFIED)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == "suspected_fabricated"


@pytest.mark.parametrize(("byline", "title", "level"), [
    ("Reck M, Rodriguez-Abreu D", RECK_TITLE, 2),
    # The PMID and the title name the record; wrong authors are an error of
    # the citation, never a fabrication and never a clean confirmation.
    ("Marchetti L, Thompson RK", RECK_TITLE, 3),
    ("Marchetti L, Thompson RK", RECK_TITLE.replace("hemotherapy", "hemoterapy"), 3),
    ("Marchetti L, Thompson RK", RECK_TITLE.rsplit(" ", 2)[0], 3),
    ("Marchetti L, Thompson RK", "Dormant tumour niches in hypoxic marrow", 5),
])
def test_pmid_record_with_other_authors_is_an_author_error(
    monkeypatch, _quiet_providers, byline, title, level,
):
    ref = _pmid_ref(f"{byline}. {title}. N Engl J Med. 2016;375(19):1823-1833. PMID: 27718847.")
    result = _finalize(monkeypatch, ref, _epmc_record(identifiers={"pmid": "27718847"}), UNVERIFIED)
    verdict = bibliographic_verdict(
        {**result, "bibliographic_integrity": reconcile_bibliographic_metadata(ref, result)},
        reference=ref,
    )
    assert verdict["level"] == level
    kinds = [row["kind"] for row in
             result["evidence_profile"]["bibliographic_adjudication"]["refutations"]]
    assert ("author_mismatch" in kinds) is (level == 3)


def test_titleless_citation_with_other_authors_is_unconfirmed_never_fabricated(
    monkeypatch, _quiet_providers,
):
    ref = _pmid_ref("Marchetti L. N Engl J Med. 2016;375(19):1823-1833. PMID: 27718847.")
    ref.update(title=None, authors=["Marchetti L"])
    result = _finalize(monkeypatch, ref, _epmc_record(identifiers={"pmid": "27718847"}), UNVERIFIED)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == "identifier_error_unresolved"


@pytest.mark.parametrize("raw", [
    "GLOBOCAN 2020. PMID: 26017442.",
    "GLOBOCAN 2020 PMID: 26017442",
    "GLOBOCAN 2020; PMID 26017442",
    "Cancer statistics. 2020. PMID: 26017442.",
])
@pytest.mark.parametrize("title_unread", [False, True])
def test_uncorroborated_pmid_record_is_never_fabricated(
    monkeypatch, _quiet_providers, raw, title_unread,
):
    ref = _pmid_ref(raw, "26017442")
    if title_unread:
        ref["title"] = None
    result = _finalize(monkeypatch, ref, _epmc_record(**LECUN), UNVERIFIED)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == "identifier_error_unresolved"


@pytest.mark.parametrize("raw", [
    "LeCun Y, Bengio Y, Hinton G. Nature. 2015;521(7553):436-444. PMID: 26017442.",
    "LeCun Y, et al. Review article. Nature 2015. PMID: 26017442.",
])
def test_titleless_citation_of_a_short_titled_record_stays_its_own(
    monkeypatch, _quiet_providers, raw,
):
    ref = _pmid_ref(raw, "26017442")
    ref["title"] = None
    result = _finalize(monkeypatch, ref, _epmc_record(**LECUN), UNVERIFIED)
    assert result["status"] == "resolved"


def test_uncorroborated_pmid_record_is_recovered_by_a_search_that_found_the_cited_work(
    monkeypatch, _quiet_providers,
):
    ref = _pmid_ref("GLOBOCAN 2020. PMID: 26017442.", "26017442")
    ref["title"] = "GLOBOCAN 2020"
    fallback = {
        "status": "resolved", "via": "crossref_metadata",
        "matched_title": "GLOBOCAN 2020: estimates of cancer incidence and mortality worldwide",
        "matched_authors": ["Sung H"], "matched_year": 2020, "doi": "10.3322/caac.21660",
        "identifiers": {"doi": "10.3322/caac.21660"}, "work_type": "article",
        "metadata_match": {"author_match": True, "year_match": True, "title_overlap": 1.0, "score": 0.95},
    }
    result = _finalize(monkeypatch, ref, _epmc_record(**LECUN), fallback)
    assert result["reference_status_tag"] == "verified_with_identifier_error"
    assert result.get("declared_record_is_correction") is not True


def test_translated_title_with_correct_pmid_found_again_by_search_is_credited(
    monkeypatch, _quiet_providers,
):
    ref = _pmid_ref(ITALIAN)
    ref["title"] = ITALIAN_TITLE
    record = _epmc_record(identifiers={"pmid": "27718847", "doi": REAL_DOI}, doi=REAL_DOI)
    fallback = {
        "status": "resolved", "via": "crossref_metadata", "matched_title": RECK_TITLE,
        "matched_authors": ["Reck M"], "matched_year": 2016, "doi": REAL_DOI,
        "identifiers": {"doi": REAL_DOI}, "work_type": "article",
        "metadata_match": {"author_match": True, "year_match": True, "title_overlap": 0.95,
                           "score": 0.9},
    }
    result = _finalize(monkeypatch, ref, record, fallback)
    assert result["reference_status_tag"] == "verified_with_identifier_error"
    assert result["identifier_error_recovered"] is True


def test_another_works_search_hit_does_not_rescue_a_contradicted_pmid(monkeypatch, _quiet_providers):
    ref = _pmid_ref(HALLMARKS + " PMID: 27718847.")
    record = _epmc_record(identifiers={"pmid": "27718847", "doi": REAL_DOI}, doi=REAL_DOI)
    fallback = {
        "status": "resolved", "via": "crossref_metadata",
        "matched_title": "Hallmarks of cancer: the next generation",
        "matched_authors": ["Hanahan D"], "matched_year": 2011, "doi": "10.1016/j.cell.2011.02.013",
        "identifiers": {"doi": "10.1016/j.cell.2011.02.013"}, "work_type": "article",
        "metadata_match": {"author_match": True, "year_match": True, "title_overlap": 1.0, "score": 0.95},
    }
    result = _finalize(monkeypatch, ref, record, fallback)
    assert result["reference_status_tag"] == "suspected_fabricated"
    assert result.get("identifier_error_recovered") is not True


def _one_digit_off_case():
    """A real article cited with a PMID one digit off, landing on an unrelated record."""
    ref = _pmid_ref(RECK + " PMID: 27718846.", "27718846")
    record = _epmc_record(
        pmid="27718846", matched_title="Unrelated findings in another field", matched_year=2001,
        matched_authors=["Smith J"], matched_author_records=[{"family": "Smith", "given": "John"}],
        matched_volume="9", matched_issue="1", matched_page="1-9", _library_venue="Other Journal",
        matched_journal_abbrev="Other J", identifiers={"pmid": "27718846", "doi": "10.9999/other"},
        doi="10.9999/other",
    )
    fallback = {
        "status": "resolved", "via": "crossref_metadata", "matched_title": RECK_TITLE,
        "matched_authors": ["Reck M"], "matched_year": 2016, "doi": REAL_DOI,
        "identifiers": {"doi": REAL_DOI}, "work_type": "article",
        "metadata_match": {"author_match": True, "year_match": True, "title_overlap": 0.98,
                           "score": 0.95},
    }
    return ref, record, fallback


def test_one_digit_pmid_typo_found_only_by_crossref_is_recovered_through_its_doi(
    monkeypatch, _quiet_providers,
):
    """N3: Crossref carries a DOI and no PMID; Europe PMC maps that DOI to the one-edit PMID."""
    ref, record, fallback = _one_digit_off_case()
    lookups = []

    def europepmc(pmid, doi, title, year=None):
        lookups.append((pmid, doi))
        return {"status": "resolved", "via": "europepmc",
                "identifiers": {"doi": REAL_DOI, "pmid": "27718847"}}

    monkeypatch.setattr(resolve_service, "_europepmc", europepmc)
    result = _finalize(monkeypatch, ref, record, fallback)
    assert lookups == [(None, REAL_DOI)]
    assert result["identifier_error_recovered"] is True
    assert result["reference_status_tag"] == "verified_with_identifier_error"


def test_one_digit_pmid_typo_stays_fabricated_when_the_doi_has_no_registry_pmid(
    monkeypatch, _quiet_providers,
):
    ref, record, fallback = _one_digit_off_case()
    for lookup in (
        {"status": "unresolved", "via": "europepmc", "reason": "network: URLError"},
        {"status": "resolved", "via": "europepmc", "identifiers": {"doi": REAL_DOI}},
        {"status": "resolved", "via": "europepmc",
         "identifiers": {"doi": REAL_DOI, "pmid": "29658856"}},
    ):
        monkeypatch.setattr(resolve_service, "_europepmc", lambda *a, _l=lookup, **k: _l)
        result = _finalize(monkeypatch, ref, record, fallback)
        assert result.get("identifier_error_recovered") is not True
        assert result["reference_status_tag"] == "suspected_fabricated"


@pytest.mark.parametrize(("raw", "author", "level"), [
    # A chapter's author is never among the editors the catalog lists.
    ("Ekman P. Darwin, deception, and facial expression. In: Davidson RJ, Scherer KR, "
     "Goldsmith HH, eds. Handbook of Affective Sciences. Oxford: Oxford University Press; "
     "2003. ISBN 978-0-19-512601-3.", "Ekman P", 2),
    ("Davidson RJ. Handbook of Affective Sciences. Oxford: Oxford University Press; 2003. "
     "ISBN 978-0-19-512601-3.", "Davidson RJ", 2),
    ("Marchetti L. Handbook of Affective Sciences. Oxford: Oxford University Press; 2003. "
     "ISBN 978-0-19-512601-3.", "Marchetti L", 3),
])
def test_isbn_record_with_other_authors_is_an_author_error_unless_a_chapter_is_cited(
    monkeypatch, _quiet_providers, raw, author, level,
):
    ref = _isbn_ref(raw, "9780195126013", (author,))
    editors = ["Richard J. Davidson", "Klaus R. Scherer", "H. Hill Goldsmith"]
    result = _finalize(monkeypatch, ref, _catalog_record(
        matched_title="Handbook of Affective Sciences", matched_year=2003,
        matched_authors=editors,
        matched_author_records=[{"name": name, "literal": name} for name in editors],
    ), UNVERIFIED)
    verdict = bibliographic_verdict(
        {**result, "bibliographic_integrity": reconcile_bibliographic_metadata(ref, result)},
        reference=ref,
    )
    assert verdict["level"] == level


def test_foreign_isbn_with_parsed_authors_is_suspected_fabricated(monkeypatch, _quiet_providers):
    """N2: Kahneman cited with the ESL ISBN is positively another book."""
    ref = _isbn_ref(
        "Kahneman D. Thinking, Fast and Slow. New York: Farrar, Straus and Giroux; 2011. "
        "ISBN 978-0-387-84857-0.", "9780387848570", ("Kahneman D",))
    esl = _catalog_record(
        matched_title="The Elements of Statistical Learning", matched_year=2009,
        matched_authors=["Trevor Hastie", "Robert Tibshirani", "Jerome Friedman"],
        matched_author_records=[{"name": n} for n in
                                ("Trevor Hastie", "Robert Tibshirani", "Jerome Friedman")])
    result = _finalize(monkeypatch, ref, esl, UNVERIFIED)
    assert result["status"] == "identifier_mismatch"
    assert result["reference_status_tag"] == "suspected_fabricated"


def test_the_exact_lookup_id_ignores_the_version_only():
    # An upper-case version too; a list never matches.
    from core.resolve.optional_discovery import _exact_lookup_id
    base = "https://export.arxiv.org/api/query?id_list="
    assert _exact_lookup_id(base + "2612.01234V2") == "2612.01234"
    assert _exact_lookup_id(base + "2612.01234v2") == "2612.01234"
    assert _exact_lookup_id(base + "2612.01234,2612.05678") is None
    assert _exact_lookup_id("https://example.org/api/query?id_list=2612.01234") is None
