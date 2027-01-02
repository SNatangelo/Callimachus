"""Lifecycle proof for strict identifier-repair cooldown continuations."""

from __future__ import annotations

from collections import Counter
import copy
import hashlib
import io
import json
import time as _real_time
import urllib.error
import urllib.parse

import pytest

from core.infra.db.repository import RunRepository
from core.resolve import http as resolve_http
from core.resolve import pmc_complete_issue
from core.resolve import service as resolve_service
from tests._parse_fixtures import stored_references


_ORIGINAL_DOI = "10.1000/invalid-citation-doi"
_ALTERNATE_DOI = "10.1234/actual-work.2018"
_TITLE = "Treatment effects on clinical outcomes"


@pytest.fixture(autouse=True)
def _offline_retraction_watch(monkeypatch):
    monkeypatch.setattr(resolve_service._rw, "load", lambda *_args, **_kwargs: set())
    pmc_complete_issue.reset_cache()
    yield
    pmc_complete_issue.reset_cache()


class _FakeClock:
    def __init__(self):
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += float(seconds)


class _ClockProxy:
    """Replace only Resolve's monotonic clock while leaving pytest's clock intact."""

    def __init__(self, clock: _FakeClock):
        self._clock = clock

    def monotonic(self) -> float:
        return self._clock.monotonic()

    def sleep(self, seconds: float) -> None:
        self._clock.sleep(seconds)

    def __getattr__(self, name: str):
        return getattr(_real_time, name)


class _CitationTransport:
    """Deterministic transport responses through the real provider modules."""

    def __init__(
        self,
        clock: _FakeClock,
        *,
        openalex_candidate: bool = True,
        openalex_deferrals: int = 0,
        validation_deferrals: int = 0,
        crossref_search_deferrals: int = 0,
        alternate_registration_agency: str = "Crossref",
        alternate_handle_status: str = "resolved",
        crossref_search_items: list[dict] | None = None,
        europepmc_unavailable: bool = False,
        original_authority_mode: str = "unknown_handle_not_found",
        alternate_validation_message: dict | None = None,
        arxiv_atom: str | None = None,
    ):
        self.clock = clock
        self.openalex_candidate = openalex_candidate
        self.openalex_deferrals = openalex_deferrals
        self.validation_deferrals = validation_deferrals
        self.crossref_search_deferrals = crossref_search_deferrals
        self.alternate_registration_agency = alternate_registration_agency
        self.alternate_handle_status = alternate_handle_status
        self.crossref_search_items = list(crossref_search_items or ())
        self.europepmc_unavailable = europepmc_unavailable
        self.original_authority_mode = original_authority_mode
        self.alternate_validation_message = alternate_validation_message
        self.arxiv_atom = arxiv_atom
        self.calls: list[str] = []
        self.crossref_search_urls: list[str] = []
        self.crossref_deferred_urls: list[str] = []
        self.openalex_search_urls: list[str] = []
        self.openalex_deferred_urls: list[str] = []
        self.openalex_completed_urls: list[str] = []
        self.validation_urls: list[str] = []
        self.datacite_validation_urls: list[str] = []
        self.doi_handle_urls: list[str] = []
        self.doi_ra_urls: list[str] = []
        self.arxiv_search_urls: list[str] = []
        self.unhandled_urls: list[str] = []

    @staticmethod
    def _json(value: dict) -> tuple[int, str]:
        return 200, json.dumps(value)

    def _defer(self, provider: str) -> None:
        raise resolve_http.ProviderCooldownDeferred(
            not_before=self.clock.monotonic() + 5,
            provider=provider,
        )

    def __call__(
        self,
        url: str,
        accept: str = "application/json",
        headers_extra: dict[str, str] | None = None,
        **_kwargs,
    ) -> tuple[int, str]:
        del accept, headers_extra
        url = str(url)
        self.calls.append(url)
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").casefold()
        path = urllib.parse.unquote(parsed.path)

        if host == "doi.org" and path.startswith("/api/handles/"):
            self.doi_handle_urls.append(url)
            requested_doi = path.removeprefix("/api/handles/")
            if requested_doi.casefold() == _ORIGINAL_DOI.casefold():
                return self._json({"responseCode": 100, "handle": _ORIGINAL_DOI})
            if requested_doi.casefold() == _ALTERNATE_DOI.casefold():
                if self.alternate_handle_status == "resolved":
                    return self._json({"responseCode": 1, "handle": _ALTERNATE_DOI})
                if self.alternate_handle_status == "not_found":
                    return self._json({"responseCode": 100, "handle": _ALTERNATE_DOI})
                return 503, "{}"
            self.unhandled_urls.append(url)
            return 503, "{}"

        if host == "doi.org" and path.startswith("/doiRA/"):
            self.doi_ra_urls.append(url)
            requested_doi = path.removeprefix("/doiRA/")
            if requested_doi.casefold() == _ORIGINAL_DOI.casefold():
                if self.original_authority_mode == "not_found":
                    return self._json([{
                        "DOI": _ORIGINAL_DOI,
                        "status": "DOI does not exist",
                    }])
                return self._json([{"DOI": _ORIGINAL_DOI, "RA": "Unknown"}])
            if requested_doi.casefold() == _ALTERNATE_DOI.casefold():
                return self._json([{
                    "DOI": _ALTERNATE_DOI,
                    "RA": self.alternate_registration_agency,
                }])
            self.unhandled_urls.append(url)
            return 503, "{}"

        if host == "api.datacite.org" and path.startswith("/dois/"):
            requested_doi = path.removeprefix("/dois/")
            if requested_doi.casefold() == _ALTERNATE_DOI.casefold():
                self.datacite_validation_urls.append(url)
                return self._json({"data": {
                    "id": _ALTERNATE_DOI,
                    "type": "dois",
                    "attributes": {
                        "doi": _ALTERNATE_DOI,
                        "titles": [{"title": _TITLE}],
                        "types": {"resourceTypeGeneral": "Text"},
                        "creators": [{"name": "Alice Smith", "nameType": "Personal",
                                      "familyName": "Smith", "givenName": "Alice"}],
                        "publicationYear": 2018,
                    },
                }})
            self.unhandled_urls.append(url)
            return 404, "{}"

        if host == "api.crossref.org" and path.startswith("/works/"):
            requested_doi = path.removeprefix("/works/")
            if requested_doi.casefold() == _ORIGINAL_DOI.casefold():
                raise urllib.error.HTTPError(
                    url, 404, "not found", {}, io.BytesIO(b""),
                )
            if requested_doi.casefold() == _ALTERNATE_DOI.casefold():
                self.validation_urls.append(url)
                if self.validation_deferrals:
                    self.validation_deferrals -= 1
                    self._defer("crossref_metadata")
                return self._json({"message": self.alternate_validation_message or {
                    "DOI": _ALTERNATE_DOI,
                    "title": [_TITLE],
                    "author": [{"family": "Smith", "given": "Alice"}],
                    "issued": {"date-parts": [[2018]]},
                    "type": "journal-article",
                    "container-title": ["Journal of Clinical Medicine"],
                    "volume": "12",
                    "issue": "3",
                    "page": "10-15",
                }})
            self.unhandled_urls.append(url)
            return 503, "{}"

        if host == "api.crossref.org" and path.rstrip("/") == "/works":
            self.crossref_search_urls.append(url)
            if self.crossref_search_deferrals:
                self.crossref_search_deferrals -= 1
                self.crossref_deferred_urls.append(url)
                self._defer("crossref_metadata")
            return self._json({"message": {
                "items": self.crossref_search_items,
                "total-results": len(self.crossref_search_items),
            }})

        if host == "www.ebi.ac.uk" and path.endswith("/search"):
            if self.europepmc_unavailable:
                return 503, "{}"
            return self._json({"hitCount": 0, "resultList": {"result": []}})

        if host == "eutils.ncbi.nlm.nih.gov" and path.endswith("/ecitmatch.cgi"):
            params = urllib.parse.parse_qs(parsed.query)
            bdata = params.get("bdata", [""])[0]
            fields = bdata.split("|")
            return 200, "|".join(fields[:6] + ["NOT_FOUND"])

        if host == "eutils.ncbi.nlm.nih.gov" and path.endswith("/esearch.fcgi"):
            return self._json({"esearchresult": {"count": "0", "idlist": []}})

        if host == "cdn.ncbi.nlm.nih.gov" and path.endswith("/jlist.csv"):
            return 200, (
                "Journal Title,NLM Title Abbreviation (TA),Publisher,ISSN (print),"
                "ISSN (online),NLM Unique ID,Most Recent,Earliest,"
                "Release Delay (Embargo),Agreement Status,Agreement to Deposit,"
                "Journal Note,PMC URL\n"
                "Unrelated Journal,Unrelated J,Example,0000-0000,0000-0000,"
                "000000,v. 1(1) 2020,v. 1(1) 2010,0 months,Active,Yes,,"
                "https://example.invalid/pmc\n"
            )

        if host == "api.openalex.org" and path.startswith("/works"):
            self.openalex_search_urls.append(url)
            if self.openalex_deferrals:
                self.openalex_deferrals -= 1
                self.openalex_deferred_urls.append(url)
                self._defer("openalex_search")
            records = []
            if self.openalex_candidate:
                records = [{
                    "id": "https://openalex.org/W1234567890",
                    "doi": f"https://doi.org/{_ALTERNATE_DOI}",
                    "title": _TITLE,
                    "publication_year": 2018,
                    "type": "article",
                    "authorships": [{"author": {"display_name": "Alice Smith"}}],
                    "abstract_inverted_index": None,
                    "open_access": {"oa_status": "gold", "oa_url": None},
                    "best_oa_location": None,
                }]
            self.openalex_completed_urls.append(url)
            return self._json({"results": records})

        if host == "export.arxiv.org" and path == "/api/query":
            self.arxiv_search_urls.append(url)
            return 200, self.arxiv_atom or '<feed xmlns="http://www.w3.org/2005/Atom" />'

        if host == "scholar.archive.org" and path == "/search":
            return 200, "<html></html>"

        self.unhandled_urls.append(url)
        return 503, "{}"


def _reference() -> dict:
    raw_entry = (
        "Smith A. Treatment effects on clinical outcomes. Journal of Clinical "
        "Medicine. 2018;12(3):10-15."
    )

    def coordinate(kind: str, value: str) -> dict:
        start = raw_entry.index(value)
        return {
            "kind": kind,
            "raw_value": value,
            "normalized_value": value,
            "rule_id": "lifecycle_fixture",
            "extractor_version": "cited-coordinates/v2",
            "spans": [{"raw_start": start, "raw_end": start + len(value)}],
        }

    return {
        "id": "ref-identifier-repair-lifecycle",
        "ref_number": 17,
        "doi": _ORIGINAL_DOI,
        "pmid": None,
        "isbn": None,
        "title": _TITLE,
        "first_author": "Smith",
        "authors": ["Smith, A."],
        "ay_surname": "Smith",
        "year": 2018,
        "url": None,
        "source_type": "article",
        "source_kind": "article_like",
        "source_type_confidence": "high",
        "source_type_evidence": ["journal_volume_issue_pages"],
        "container_title": "Journal of Clinical Medicine",
        "volume": "12",
        "issue": "3",
        "page_range": "10-15",
        "cited_coordinates": [
            coordinate("container", "Journal of Clinical Medicine"),
            coordinate("volume", "12"),
            coordinate("issue", "3"),
            coordinate("article_page_range", "10-15"),
        ],
        "raw_entry": raw_entry,
    }


def _unique_correction_reference() -> dict:
    title = (
        "Artificial intelligence-enabled electrocardiography for identification "
        "of patients with low ejection fraction: a pragmatic study"
    )
    raw_entry = (
        "Attia ZI, Kapa S, Lopez-Jimenez F et al (2021) "
        f"{title}. Nat Med 27(1):49-58."
    )

    def coordinate(kind: str, value: str) -> dict:
        start = raw_entry.index(value)
        return {
            "kind": kind,
            "raw_value": value,
            "normalized_value": value,
            "rule_id": "lifecycle_fixture",
            "extractor_version": "cited-coordinates/v2",
            "spans": [{"raw_start": start, "raw_end": start + len(value)}],
        }

    return {
        "id": "ref-doi-authority-unique-correction",
        "ref_number": 19,
        "doi": _ORIGINAL_DOI,
        "pmid": None,
        "isbn": None,
        "title": title,
        "first_author": "Attia",
        "ay_surname": "attia",
        "year": 2021,
        "url": None,
        "source_type": "article",
        "source_kind": "article_like",
        "source_type_confidence": "high",
        "container_title": "Nat Med",
        "volume": "27",
        "issue": "1",
        "page_range": "49-58",
        "cited_coordinates": [
            coordinate("container", "Nat Med"),
            coordinate("volume", "27"),
            coordinate("issue", "1"),
            coordinate("article_page_range", "49-58"),
        ],
        "raw_entry": raw_entry,
    }


def _unique_correction_record() -> dict:
    return {
        "DOI": _ALTERNATE_DOI,
        "title": [(
            "Artificial intelligence–enabled electrocardiograms for identification "
            "of patients with low ejection fraction: a pragmatic, randomized clinical trial"
        )],
        "author": [{"family": name} for name in (
            "Yao", "Kapa", "Lopez-Jimenez", "Attia", "Friedman",
        )],
        "published-print": {"date-parts": [[2021]]},
        "container-title": ["Nature Medicine"],
        "volume": "27", "issue": "5", "page": "815-819",
        "type": "journal-article",
    }


def _install_transport(monkeypatch, clock: _FakeClock, transport: _CitationTransport):
    monkeypatch.setattr(resolve_service, "time", _ClockProxy(clock))
    monkeypatch.setattr(resolve_service, "_get", transport)


@pytest.mark.parametrize(("source_form", "original_registered"), [
    ("literal", True), ("wrapped", True), ("truncated", True),
    ("unknown", True), ("multiple", True), ("literal", False), ("truncated", False),
    ("followed_by_prose", True),
    ("bracket_wrapped", True), ("quote_wrapped", True), ("missing_title", True),
])
def test_registered_declared_doi_other_work_cannot_be_saved_by_correct_title_search(
    monkeypatch, source_form, original_registered,
):
    ref = _reference()
    if source_form == "wrapped":
        ref["raw_entry"] += " doi:10.1000/invalid-\ncitation-doi"
    elif source_form == "truncated":
        ref["raw_entry"] += f" doi:{_ORIGINAL_DOI}.longer-source-suffix"
    elif source_form == "multiple":
        ref["raw_entry"] += f" doi:{_ORIGINAL_DOI} doi:10.1234/another-cited-doi"
    elif source_form == "literal":
        ref["raw_entry"] += f" doi:{_ORIGINAL_DOI}"
    elif source_form == "followed_by_prose":
        ref["raw_entry"] += f" doi:{_ORIGINAL_DOI}\nNext annotation."
    elif source_form == "bracket_wrapped":
        ref["raw_entry"] += f" [doi:{_ORIGINAL_DOI}]"
    elif source_form == "quote_wrapped":
        ref["raw_entry"] += f" ‘doi:{_ORIGINAL_DOI}’"
    elif source_form == "missing_title":
        ref["raw_entry"] += f" doi:{_ORIGINAL_DOI}"
        ref["title"] = None
    clock = _FakeClock()
    transport = _CitationTransport(clock)

    def get(url, *args, **kwargs):
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        if original_registered and parsed.hostname == "doi.org" and path == f"/doiRA/{_ORIGINAL_DOI}":
            return transport._json([{"DOI": _ORIGINAL_DOI, "RA": "Crossref"}])
        if original_registered and parsed.hostname == "doi.org" and path == f"/api/handles/{_ORIGINAL_DOI}":
            return transport._json({"responseCode": 1, "handle": _ORIGINAL_DOI})
        if original_registered and parsed.hostname == "api.crossref.org" and path == f"/works/{_ORIGINAL_DOI}":
            return transport._json({"message": {
                "DOI": _ORIGINAL_DOI,
                "title": ["Ocean circulation patterns in polar ecosystems"],
                "author": [{"family": "Jones", "given": "Beatrice"}],
                "issued": {"date-parts": [[2020]]},
                "type": "journal-article",
            }})
        return transport(url, *args, **kwargs)

    _install_transport(monkeypatch, clock, transport)
    monkeypatch.setattr(resolve_service, "_get", get)
    result = resolve_service.resolve(ref)

    verdict = result["evidence_profile"]["bibliographic_adjudication"]
    if source_form == "truncated":
        assert result["status"] == "unresolved"
        assert result["reference_status_tag"] == "unverified"
        assert verdict["refutations"] == []
        assert result.get("identifier_error_recovered") is not True
        assert any(row.get("status") == ("resolved" if original_registered else "not_found")
                   for row in result["attempts"])
        return
    if not original_registered:
        assert verdict["outcome"] == "identified_with_errors"
        assert result["reference_status_tag"] == "verified_with_identifier_error"
        assert result["identifier_error_recovered"] is True
        assert result["matched_title"] == _TITLE
        return
    grounded = source_form in {"literal", "wrapped", "followed_by_prose", "bracket_wrapped", "quote_wrapped"}
    assert verdict["outcome"] == ("refuted" if grounded else "checks_incomplete")
    assert verdict["identity_status"] == "not_identified"
    assert any(row["kind"] == "identifier_targets_other_work" for row in verdict["refutations"]) is grounded
    assert (result["reference_status_tag"] == "suspected_fabricated") is grounded
    assert result.get("identifier_error_recovered") is not True
    assert result.get("fulltext_links") == []


@pytest.mark.parametrize(("variant", "expected_refutation"), [
    ("casefolded_echo", True),
    ("casefolded_alias_control", False),
    ("warn_unlinked_conflict", True),
    ("warn_arxiv_doi_link_control", False),
    ("malformed_echo_control", False),
    ("arxiv_doi_link_control", False),
    ("crossref_relation_warn_control", False),
    ("crossref_relation_sharp_control", False),
    ("crossref_relation_v2_control", False),
    ("crossref_relation_doi_uri_control", False),
    ("crossref_relation_foreign_uri_control", True),
    ("primary_title_with_unrelated_subtitle_control", False),
    ("same_author_control", False),
    ("incomplete_echo_control", False),
])
def test_direct_doi_echo_conflict_keeps_refutation_after_matching_arxiv_work(
    monkeypatch, variant, expected_refutation,
):
    """Direct DOI evidence is identity-bound and independent arXiv evidence is retained."""
    clock = _FakeClock()
    wrong_work = {
        "DOI": _ORIGINAL_DOI,
        "title": ["Ocean circulation patterns in polar ecosystems"],
        "author": [{"family": "Jones", "given": "Beatrice"}],
        "issued": {"date-parts": [[2018]]},
        "type": "journal-article",
    }
    if variant == "casefolded_echo":
        wrong_work["DOI"] = _ORIGINAL_DOI.upper()
    elif variant == "casefolded_alias_control":
        wrong_work["DOI"] = _ORIGINAL_DOI.upper()
        wrong_work["title"] = ["Ocean circulation patterns in polar ecosystems"]
        wrong_work["original-title"] = [_TITLE]
    elif variant == "primary_title_with_unrelated_subtitle_control":
        wrong_work["title"] = [_TITLE]
        wrong_work["subtitle"] = ["A comprehensive framework for marine ecosystems"]
    elif variant in {"warn_unlinked_conflict", "warn_arxiv_doi_link_control",
                     "crossref_relation_warn_control"}:
        wrong_work["title"] = ["Treatment effect among patients"]
    if variant == "malformed_echo_control":
        wrong_work["DOI"] = _ORIGINAL_DOI.upper() + "]"
        wrong_work["original-title"] = [_TITLE]
    if variant in {"arxiv_doi_link_control", "warn_arxiv_doi_link_control"}:
        wrong_work["title"] = (
            ["Treatment effect among patients"]
            if variant == "warn_arxiv_doi_link_control"
            else ["Ocean circulation patterns in polar ecosystems"]
        )
    if variant in {"crossref_relation_warn_control", "crossref_relation_sharp_control",
                   "crossref_relation_v2_control", "crossref_relation_doi_uri_control",
                   "crossref_relation_foreign_uri_control"}:
        wrong_work["relation"] = {"has-preprint": [{
            "id-type": "doi",
            "id": ("10.48550/arXiv.9911.12345v2"
                   if variant == "crossref_relation_v2_control"
                   else "10.48550/arXiv.9911.12345"),
        }]}
        if variant in {"crossref_relation_sharp_control", "crossref_relation_v2_control"}:
            wrong_work["title"] = ["Ocean circulation patterns in polar ecosystems"]
        if variant == "crossref_relation_doi_uri_control":
            wrong_work["relation"]["has-preprint"] = [{
                "id-type": "uri", "id": "https://doi.org/10.48550/arXiv.9911.12345v2",
            }]
        elif variant == "crossref_relation_foreign_uri_control":
            wrong_work["relation"]["has-preprint"] = [{
                "id-type": "uri", "id": "https://example.org/10.48550/arXiv.9911.12345v2",
            }]
    elif variant == "same_author_control":
        wrong_work["author"] = [{"family": "Smith", "given": "Alice"}]
    elif variant == "incomplete_echo_control":
        wrong_work["DOI"] = _ALTERNATE_DOI
    arxiv_doi = (
        f'<arxiv:doi xmlns:arxiv="http://arxiv.org/schemas/atom">{_ORIGINAL_DOI}</arxiv:doi>'
        if variant in {"arxiv_doi_link_control", "warn_arxiv_doi_link_control"}
        else ""
    )
    atom = f'''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>https://arxiv.org/abs/9911.12345v1</id>
        {arxiv_doi}
        <title>Treatment effects on clinical outcomes</title>
        <summary>A matching arXiv work.</summary>
        <published>2018-01-01T00:00:00Z</published>
        <author><name>Alice Smith</name></author>
      </entry>
    </feed>'''
    transport = _CitationTransport(
        clock, openalex_candidate=False, arxiv_atom=atom,
    )

    def get(url, *args, **kwargs):
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        if parsed.hostname == "doi.org" and path == f"/doiRA/{_ORIGINAL_DOI}":
            return transport._json([{"DOI": _ORIGINAL_DOI, "RA": "Crossref"}])
        if parsed.hostname == "doi.org" and path == f"/api/handles/{_ORIGINAL_DOI}":
            return transport._json({"responseCode": 1, "handle": _ORIGINAL_DOI})
        if parsed.hostname == "api.crossref.org" and path == f"/works/{_ORIGINAL_DOI}":
            return transport._json({"message": wrong_work})
        return transport(url, *args, **kwargs)

    _install_transport(monkeypatch, clock, transport)
    monkeypatch.setattr(resolve_service, "_get", get)
    ref = _reference()
    ref["raw_entry"] += f" doi:{_ORIGINAL_DOI}"

    result = resolve_service.resolve(ref)

    _assert_no_unhandled_requests(transport)
    adjudication = result["evidence_profile"]["bibliographic_adjudication"]
    crossref_refutations = [
        item for item in adjudication["refutations"]
        if item.get("kind") == "identifier_targets_other_work"
        and item.get("field") == "doi"
        and item.get("cited_value") == _ORIGINAL_DOI
        and item.get("source") == "crossref"
    ]
    assert bool(crossref_refutations) is expected_refutation, {
        "variant": variant, "adjudication": adjudication,
        "status": result.get("status"), "tag": result.get("reference_status_tag"),
        "attempts": [(a.get("via"), a.get("status"), a.get("matched_title"))
                     for a in result.get("attempts", ())],
    }
    if expected_refutation:
        assert any(item.get("observed_value") == wrong_work["title"][0]
                   for item in crossref_refutations)
        assert adjudication["outcome"] == "refuted"
        assert result["reference_status_tag"] == "suspected_fabricated"
    else:
        assert adjudication["outcome"] != "refuted"
        assert result.get("reference_status_tag") != "suspected_fabricated"
    assert result["matched_title"] == _TITLE
    if variant == "malformed_echo_control":
        assert not any(
            attempt.get("via") == "crossref" and attempt.get("matched_title_aliases")
            for attempt in result["attempts"]
        )
    if expected_refutation:
        assert result["fulltext_links"] == []
    assert any(
        attempt.get("via") == "arxiv_search"
        and attempt.get("matched_title") == _TITLE
        for attempt in result.get("attempts", ())
    )
    if expected_refutation:
        assert any(
            attempt.get("via") == "crossref"
            and attempt.get("matched_title") == wrong_work["title"][0]
            for attempt in result["attempts"]
        )


@pytest.mark.parametrize("difference", [None, "later_author", "author_count", "year", "pages", "title", "publisher", "missing_author_list", "candidate_author_conflict"])
def test_doi_only_recovery_requires_all_supplied_bibliography(monkeypatch, difference):
    ref = _reference()
    second = "Brown" if difference == "later_author" else "Jones"
    ref["authors"] = ["Smith, A.", f"{second}, B."]
    ref["raw_entry"] = ref["raw_entry"].replace("Smith A.", f"Smith A, {second} B.")
    for row in ref["cited_coordinates"]:
        start = ref["raw_entry"].index(row["raw_value"])
        row["spans"] = [{"raw_start": start, "raw_end": start + len(row["raw_value"])}]
    if difference == "publisher":
        ref["publisher"] = "Example Publishing"
        ref["raw_entry"] += " Example Publishing."
    if difference == "missing_author_list":
        ref.pop("authors")
    if difference == "candidate_author_conflict":
        ref["authors"] = ["Smith, Alice", "Jones, Beatrice"]
        ref["raw_entry"] = ref["raw_entry"].replace("Smith A, Jones B.", "Smith, Alice; Jones, Beatrice.")
        for row in ref["cited_coordinates"]:
            start = ref["raw_entry"].index(row["raw_value"])
            row["spans"] = [{"raw_start": start, "raw_end": start + len(row["raw_value"])}]
    record = {
        "DOI": _ALTERNATE_DOI, "title": [_TITLE],
        "author": [{"family": "Smith", "given": "Alice"}, {"family": "Jones", "given": "Beatrice"}],
        "issued": {"date-parts": [[2019 if difference == "year" else 2018]]},
        "type": "journal-article", "container-title": ["Journal of Clinical Medicine"],
        "volume": "12", "issue": "3", "page": "20-25" if difference == "pages" else "10-15",
    }
    if difference == "author_count":
        record["author"].append({"family": "Taylor", "given": "Charles"})
    if difference == "title":
        record["title"] = [_TITLE + ": a randomized pilot investigation"]
    clock = _FakeClock()
    transport = _CitationTransport(
        clock, openalex_candidate=False,
        crossref_search_items=[] if difference == "candidate_author_conflict" else [record],
        alternate_validation_message=record,
    )
    _install_transport(monkeypatch, clock, transport)
    if difference == "candidate_author_conflict":
        validation = resolve_service._call_registry_resolver(
            resolve_service._crossref_resolver_module(), ref,
            mode="identifier_validation", identifier={"type": "doi", "value": _ALTERNATE_DOI},
        )
        candidate = {
            "status": "resolved", "via": "openalex_search", "doi": _ALTERNATE_DOI,
            "matched_title": _TITLE, "matched_authors": ["Alan Smith", "Mystery Unknown"],
            "metadata_match": validation["metadata_match"],
        }
        projected = resolve_service._project_recovered_content(
            {"status": "not_found", "via": "doi.org"}, candidate, ref,
            [{**validation, "via": "identifier_validation:crossref", "identifier_value": _ALTERNATE_DOI}],
        )
        assert projected.get("identifier_error_recovered") is not True
        return
    result = resolve_service.resolve(ref)
    assert (result.get("identifier_error_recovered") is True) is (difference is None)
    assert (result["reference_status_tag"] == "verified_with_identifier_error") is (difference is None)
    # The found work contradicts the cited pages or a cited author: more than the DOI is wrong.
    assert (result["reference_status_tag"] == "suspected_fabricated") is (difference in {"later_author", "pages"})
    assert any(row.get("status") == "resolved" and row.get("via") == "crossref_metadata"
               for row in result["attempts"]) or difference in {"year", "title", "candidate_author_conflict"}


@pytest.mark.parametrize("cited_title", [_TITLE, "Treatment effects on surgical outcomes"])
def test_doi_typo_recovery_reads_retracted_work_title_without_registry_notice(monkeypatch, cited_title):
    ref = _reference()
    ref["title"] = cited_title
    ref["raw_entry"] = ref["raw_entry"].replace(_TITLE, cited_title)
    for row in ref["cited_coordinates"]:
        start = ref["raw_entry"].index(row["raw_value"])
        row["spans"] = [{"raw_start": start, "raw_end": start + len(row["raw_value"])}]
    record = {
        "DOI": _ALTERNATE_DOI, "title": ["RETRACTED: " + _TITLE],
        "author": [{"family": "Smith", "given": "Alice"}],
        "issued": {"date-parts": [[2018]]},
        "type": "journal-article", "container-title": ["Journal of Clinical Medicine"],
        "volume": "12", "issue": "3", "page": "10-15",
    }
    clock = _FakeClock()
    transport = _CitationTransport(
        clock, openalex_candidate=False,
        crossref_search_items=[record], alternate_validation_message=record,
    )
    _install_transport(monkeypatch, clock, transport)

    result = resolve_service.resolve(ref)

    recovered = cited_title == _TITLE
    assert (result.get("identifier_error_recovered") is True) is recovered
    assert (result["reference_status_tag"] == "verified_with_identifier_error") is recovered
    assert (result.get("retracted") is True) is recovered


@pytest.mark.parametrize("title", [
    "REMOVED: " + _TITLE, "Notice of Retraction: " + _TITLE, "[RETRACTED] " + _TITLE,
    _TITLE + " (Retracted Article)", "Retracted and replaced: " + _TITLE,
    "RETRACTED \u2013 " + _TITLE, "<b>RETRACTED:</b> " + _TITLE,
])
def test_retraction_notice_free_title_uses_the_shared_title_marker_rule(title):
    from core.resolve.adjudication_doi import _retraction_notice_free_title
    assert _retraction_notice_free_title({"matched_title": title, "retracted": True}) == _TITLE
    assert _retraction_notice_free_title({"matched_title": title, "retracted": False}) is None
    assert _retraction_notice_free_title({"matched_title": _TITLE, "retracted": True}) is None


def _resolve_until_deferred(ref: dict):
    with pytest.raises(resolve_service.ProviderDeferredWork) as raised:
        resolve_service.resolve(ref)
    work = raised.value
    assert work.kind == "identifier_repair"
    return work


def _assert_no_unhandled_requests(transport: _CitationTransport) -> None:
    assert transport.unhandled_urls == []


def _prefix_without_pending_provider_urls(urls: list[str]) -> Counter:
    def is_pending_url(url: str) -> bool:
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        return (
            (parsed.hostname or "").casefold() == "api.openalex.org"
            or (
                (parsed.hostname or "").casefold() == "api.crossref.org"
                and path.rstrip("/") == f"/works/{_ALTERNATE_DOI}"
            )
        )

    return Counter(url for url in urls if not is_pending_url(url))


@pytest.mark.parametrize(
    "alternate_handle_status", ["resolved", "not_found", "unresolved"],
)
def test_public_resolve_requires_handle_for_unique_same_work_correction_and_roundtrips(
    monkeypatch, tmp_path, alternate_handle_status,
):
    clock = _FakeClock()
    transport = _CitationTransport(
        clock,
        openalex_candidate=False,
        alternate_registration_agency="Unknown",
        alternate_handle_status=alternate_handle_status,
        crossref_search_items=[_unique_correction_record()],
        europepmc_unavailable=True,
    )
    _install_transport(monkeypatch, clock, transport)
    ref = _unique_correction_reference()

    result = resolve_service.resolve(ref)

    _assert_no_unhandled_requests(transport)
    assert transport.crossref_search_urls
    assert transport.doi_handle_urls
    original_whichra = next(
        url for url in transport.doi_ra_urls
        if urllib.parse.unquote(url).casefold().endswith(_ORIGINAL_DOI.casefold())
    )
    assert transport.calls.index(original_whichra) < transport.calls.index(
        transport.doi_handle_urls[0]
    ) < transport.calls.index(transport.crossref_search_urls[0])
    original_attempt = next(
        attempt for attempt in result["attempts"]
        if attempt.get("via") == "doi.org"
        and attempt.get("status") == "not_found"
        and attempt.get("record_id") == transport.doi_handle_urls[0]
        and attempt.get("identifiers", {}).get("doi") == _ORIGINAL_DOI
    )
    assert original_attempt["status"] == "not_found"

    if alternate_handle_status == "resolved":
        # Registration cannot turn contradicted authors/coordinates into a DOI-only error.
        assert result.get("identifier_error_recovered") is not True
        assert result.get("resolved_identifier") is None
        assert result["reference_status_tag"] == "suspected_fabricated"
        # One contradicting record is not enough: the other archives were asked too.
        assert "openalex_search" in {attempt.get("via") for attempt in result["attempts"]}
        assert any(row["status"] == "mismatch" for row in
                   result["identifier_check"]["fallback_metadata_match"]["coordinate_comparisons"])
    else:
        assert result["identifier_check"]["status"] == "not_found"
        assert result.get("resolved_identifier", {}).get("value") != _ALTERNATE_DOI
        assert result.get("doi") != _ALTERNATE_DOI
        assert result.get("identifiers", {}).get("doi") != _ALTERNATE_DOI
        # Contradicted authors and coordinates accuse only once every check has answered.
        assert (result.get("reference_status_tag") == "suspected_fabricated") is (
            alternate_handle_status == "not_found")
        alternate_attempts = [
            attempt for attempt in result["attempts"]
            if attempt.get("provider_via") == "doi.org"
            and attempt.get("identifiers", {}).get("doi") == _ALTERNATE_DOI
            and attempt.get("enrichment_only") is not True
        ]
        assert alternate_attempts, json.dumps({
            "status": result.get("status"),
            "identifier_check": result.get("identifier_check"),
            "identifier_fallback": result.get("identifier_fallback"),
            "attempts": [
                {key: attempt.get(key) for key in (
                    "via", "status", "attempt_kind", "provider_via", "reason",
                    "record_id", "identifiers", "resolved_identifier",
                    "authority_method", "http_status",
                ) if key in attempt}
                for attempt in result["attempts"]
            ],
            "doi_ra_urls": transport.doi_ra_urls,
            "doi_handle_urls": transport.doi_handle_urls,
        }, default=str, sort_keys=True)
        alternate_attempt = alternate_attempts[0]
        assert alternate_attempt["status"] == alternate_handle_status
        adjudication = result["evidence_profile"]["bibliographic_adjudication"]
        assert any(
            item.get("kind") == "identifier_not_found"
            and item.get("field") == "doi"
            and item.get("cited_value") == _ORIGINAL_DOI
            for item in adjudication["refutations"]
        )
        if alternate_handle_status == "unresolved":
            assert adjudication["check_status"] == "incomplete"

    repo = RunRepository.create(
        tmp_path / "run",
        run_id=f"unique-correction-{alternate_handle_status}",
        input_path="citation.pdf",
        input_sha256="d" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint=f"unique-correction-{alternate_handle_status}",
    )
    try:
        repo.replace_parse_payload(claims=[], references=stored_references([ref]), citations=[])
        repo.upsert_resolve_result(ref["id"], result)
        stored = repo.get_resolve_result(ref["id"])
    finally:
        repo.close()
    if alternate_handle_status == "resolved":
        assert stored.resolved_identifier is None
    else:
        assert stored.resolved_identifier is None
        assert stored.reference_status_tag == result["reference_status_tag"]
        assert any(
            attempt.get("via") == "doi.org"
            and attempt.get("identifiers", {}).get("doi") == _ORIGINAL_DOI
            and attempt.get("status") == "not_found"
            for attempt in stored.attempts
        )
    stored_alternate_attempts = [
        attempt for attempt in stored.attempts
        if attempt.get("via") == "identifier_authority:doi.org"
        and attempt.get("identifiers", {}).get("doi") == _ALTERNATE_DOI
    ]
    ra_attempt = next(
        attempt for attempt in stored_alternate_attempts
        if attempt.get("record_id") == transport.doi_ra_urls[1]
    )
    assert ra_attempt.get("status") == "unresolved"
    assert ra_attempt.get("enrichment_only") is True
    assert ra_attempt.get("http_status") == 200
    if alternate_handle_status == "unresolved":
        assert ra_attempt.get("attempt_kind") is None
        assert ra_attempt.get("provider_via") is None
    fallback_attempt = next(
        attempt for attempt in stored_alternate_attempts
        if attempt.get("record_id") == transport.doi_handle_urls[1]
    )
    assert fallback_attempt.get("status") == alternate_handle_status
    assert fallback_attempt.get("enrichment_only") is not True


def test_identifier_repair_resumes_search_then_alternate_doi_validation(
    monkeypatch, tmp_path,
):
    clock = _FakeClock()
    transport = _CitationTransport(
        clock, openalex_deferrals=1, validation_deferrals=1,
    )
    _install_transport(monkeypatch, clock, transport)
    ref = _reference()

    work = _resolve_until_deferred(ref)
    assert work.providers() == ("openalex_search",)
    assert transport.crossref_search_urls
    assert len(transport.validation_urls) == 0
    assert any(
        attempt.get("via") == "pubmed_citation_match"
        and attempt.get("status") == "not_found"
        for attempt in work.state["attempts"]
    )
    first_prefix = _prefix_without_pending_provider_urls(transport.calls)
    completed_openalex_prefix = Counter(transport.openalex_completed_urls)

    clock.sleep(work.not_before - clock.monotonic())
    with pytest.raises(resolve_service.ProviderDeferredWork) as raised:
        resolve_service.resume_semantic_scholar_cooldown(work, "openalex_search")
    work = raised.value

    assert work.providers() == ("crossref_metadata",)
    assert not work.terminal
    assert len(transport.openalex_deferred_urls) == 1
    assert Counter(transport.openalex_completed_urls)[
        transport.openalex_deferred_urls[0]
    ] == 1
    assert all(
        Counter(transport.openalex_completed_urls)[url] == count
        for url, count in completed_openalex_prefix.items()
    )
    assert len(transport.validation_urls) == 1
    assert len(transport.doi_handle_urls) == 1
    assert len(transport.doi_ra_urls) == 2
    assert transport.doi_handle_urls[0].endswith(
        "/api/handles/10.1000/invalid-citation-doi"
    )
    assert urllib.parse.unquote(transport.doi_ra_urls[0]).endswith(
        f"/doiRA/{_ORIGINAL_DOI}"
    )
    assert urllib.parse.unquote(transport.doi_ra_urls[1]).endswith(
        f"/doiRA/{_ALTERNATE_DOI}"
    )
    assert transport.calls.index(transport.doi_handle_urls[0]) < transport.calls.index(
        transport.crossref_search_urls[0]
    )
    assert transport.calls.index(transport.doi_ra_urls[1]) < transport.calls.index(
        transport.validation_urls[0]
    )
    resumed_prefix = _prefix_without_pending_provider_urls(transport.calls)
    assert all(resumed_prefix[url] >= count for url, count in first_prefix.items())
    assert resumed_prefix[transport.doi_ra_urls[1]] == 1
    validation_attempts = [
        attempt for attempt in work.state["attempts"]
        if attempt.get("via") == "identifier_validation:crossref"
        and attempt.get("identifier_value") == _ALTERNATE_DOI
    ]
    assert len(validation_attempts) == 1
    assert validation_attempts[0]["status"] == "unresolved"

    clock.sleep(work.not_before - clock.monotonic())
    result = resolve_service.resume_semantic_scholar_cooldown(
        work, "crossref_metadata",
    )

    _assert_no_unhandled_requests(transport)
    assert work.terminal
    assert result["status"] == "not_found"
    assert result["identifier_check"]["status"] == "not_found"
    assert result["identifier_error_recovered"] is True
    assert result["resolved_identifier"]["value"] == _ALTERNATE_DOI
    assert len(transport.validation_urls) == 2
    assert len(transport.doi_handle_urls) == 1
    assert len(transport.doi_ra_urls) == 2
    assert _prefix_without_pending_provider_urls(transport.calls) == resumed_prefix
    assert ref["doi"] == _ORIGINAL_DOI

    repo = RunRepository.create(
        tmp_path / "run",
        run_id="alternate-doi-authority-roundtrip",
        input_path="citation.pdf",
        input_sha256="b" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint="alternate-doi-authority-roundtrip",
    )
    try:
        repo.replace_parse_payload(claims=[], references=stored_references([ref]), citations=[])
        repo.upsert_resolve_result(ref["id"], result)
        stored = repo.get_resolve_result(ref["id"])
    finally:
        repo.close()
    alternate_authority_attempts = [
        attempt for attempt in stored.attempts
        if attempt.get("via") == "identifier_authority:doi.org"
        and attempt.get("identifiers", {}).get("doi") == _ALTERNATE_DOI
    ]
    assert len(alternate_authority_attempts) == 1, [
        (item.get("status"), item.get("reason"), item.get("identifiers"))
        for item in alternate_authority_attempts
    ]
    registration_attempt = next(
        item for item in alternate_authority_attempts
        if item.get("record_id") == transport.doi_ra_urls[1]
    )
    assert registration_attempt.get("http_status") == 200
    assert registration_attempt.get("status") == "resolved"
    assert registration_attempt.get("attempt_kind") == "identifier_fallback"
    assert registration_attempt.get("provider_via") == "doiRA"
    assert registration_attempt.get("enrichment_only") is not True
    assert not any(
        urllib.parse.unquote(url).casefold().endswith(_ALTERNATE_DOI.casefold())
        for url in transport.doi_handle_urls
    )
    assert stored.status == "not_found"


@pytest.mark.parametrize("supplied_coordinates", [True, False])
def test_identifier_repair_routes_datacite_doi_through_native_record_and_roundtrips(
    monkeypatch, tmp_path, supplied_coordinates,
):
    clock = _FakeClock()
    transport = _CitationTransport(
        clock, alternate_registration_agency="DataCite",
    )
    _install_transport(monkeypatch, clock, transport)
    ref = _reference()
    if not supplied_coordinates:
        for field in ("container_title", "volume", "issue", "page_range"):
            ref.pop(field)
        ref["cited_coordinates"] = []
        ref["authors"] = ["Smith, A."]
        ref["raw_entry"] = f"Smith A. {_TITLE}. 2018. doi:{_ORIGINAL_DOI}"

    result = resolve_service.resolve(ref)

    _assert_no_unhandled_requests(transport)
    assert result["status"] == "not_found"
    assert (result.get("identifier_error_recovered") is True) is (not supplied_coordinates)
    if supplied_coordinates:
        assert result.get("resolved_identifier") is None
    else:
        assert result["resolved_identifier"] == {
            "type": "doi", "value": _ALTERNATE_DOI,
            "validated_via": "datacite:native_doi_metadata",
        }
    assert result["reference_status_tag"] != "suspected_fabricated"
    assert transport.validation_urls == []
    assert len(transport.datacite_validation_urls) == 1
    alternate_whichra = next(
        url for url in transport.doi_ra_urls
        if urllib.parse.unquote(url).casefold().endswith(_ALTERNATE_DOI.casefold())
    )
    assert len([
        url for url in transport.doi_ra_urls
        if urllib.parse.unquote(url).casefold().endswith(_ALTERNATE_DOI.casefold())
    ]) == 1
    assert not any(
        urllib.parse.unquote(url).casefold().endswith(_ALTERNATE_DOI.casefold())
        for url in transport.doi_handle_urls
    )
    assert transport.calls.index(alternate_whichra) < transport.calls.index(
        transport.datacite_validation_urls[0]
    )
    assert ref["doi"] == _ORIGINAL_DOI
    adjudication = result["evidence_profile"]["bibliographic_adjudication"]
    assert any(
        item.get("kind") == "identifier_not_found"
        and item.get("field") == "doi"
        and item.get("cited_value") == _ORIGINAL_DOI
        for item in adjudication["refutations"]
    )
    assert adjudication["identity_status"] == ("not_identified" if supplied_coordinates else "identified_with_errors")

    repo = RunRepository.create(
        tmp_path / "run",
        run_id="alternate-datacite-doi-roundtrip",
        input_path="citation.pdf",
        input_sha256="c" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint="alternate-datacite-doi-roundtrip",
    )
    try:
        repo.replace_parse_payload(claims=[], references=stored_references([ref]), citations=[])
        repo.upsert_resolve_result(ref["id"], result)
        stored = repo.get_resolve_result(ref["id"])
    finally:
        repo.close()

    assert stored.status == "not_found"
    assert stored.resolved_identifier == result.get("resolved_identifier")
    native_attempt = next(
        attempt for attempt in stored.attempts
        if attempt.get("via") == "identifier_validation:datacite"
    )
    proof = native_attempt["_datacite_native_doi_proof"]
    assert proof["requested_doi"] == _ALTERNATE_DOI
    assert json.loads(proof["response_body"])["data"]["id"] == _ALTERNATE_DOI
    assert proof["response_sha256"] == hashlib.sha256(
        proof["response_body"].encode("utf-8")
    ).hexdigest()
    stored_refutations = stored.evidence_profile["bibliographic_adjudication"][
        "refutations"
    ]
    assert any(
        item.get("kind") == "identifier_not_found"
        and item.get("cited_value") == _ORIGINAL_DOI
        for item in stored_refutations
    )


def test_declared_datacite_wrong_work_refutes_when_metadata_search_is_inconclusive(
    monkeypatch,
):
    clock = _FakeClock()
    transport = _CitationTransport(clock)
    _install_transport(monkeypatch, clock, transport)
    ref = _reference()
    ref["raw_entry"] += f" doi:{_ORIGINAL_DOI}"

    def get(url, *args, **kwargs):
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").casefold()
        path = urllib.parse.unquote(parsed.path)
        if host == "doi.org" and path == f"/api/handles/{_ORIGINAL_DOI}":
            transport.calls.append(url)
            return transport._json({"responseCode": 1, "handle": _ORIGINAL_DOI})
        if host == "doi.org" and path == f"/doiRA/{_ORIGINAL_DOI}":
            transport.calls.append(url)
            return transport._json([{"DOI": _ORIGINAL_DOI, "RA": "DataCite"}])
        if host == "api.datacite.org" and path == f"/dois/{_ORIGINAL_DOI}":
            transport.calls.append(url)
            transport.datacite_validation_urls.append(url)
            return transport._json({"data": {
                "id": _ORIGINAL_DOI,
                "type": "dois",
                "attributes": {
                    "doi": _ORIGINAL_DOI,
                    "titles": [{"title": "Ocean circulation patterns in polar ecosystems"}],
                    "types": {"resourceTypeGeneral": "Text"},
                    "creators": [{
                        "name": "Beatrice Jones", "nameType": "Personal",
                        "familyName": "Jones", "givenName": "Beatrice",
                    }],
                    "publicationYear": 2020,
                },
            }})
        return transport(url, *args, **kwargs)

    monkeypatch.setattr(resolve_service, "_get", get)
    result = resolve_service.resolve(ref)

    assert len(transport.datacite_validation_urls) == 1
    assert result["status"] == "unverified"
    proof_attempt = next(
        attempt for attempt in result["attempts"]
        if attempt.get("_datacite_native_doi_proof")
    )
    assert proof_attempt["_datacite_native_doi_proof"]["requested_doi"] == _ORIGINAL_DOI
    verdict = result["evidence_profile"]["bibliographic_adjudication"]
    assert verdict["identity_status"] == "not_identified"
    assert verdict["outcome"] == "refuted"
    assert any(
        item.get("kind") == "identifier_targets_other_work"
        and item.get("field") == "doi"
        and item.get("cited_value") == _ORIGINAL_DOI
        for item in verdict["refutations"]
    )


def test_exhausted_repair_search_persists_incomplete_evidence_and_original_refutation(
    monkeypatch, tmp_path,
):
    clock = _FakeClock()
    transport = _CitationTransport(
        clock,
        openalex_candidate=False,
        crossref_search_deferrals=1,
    )
    _install_transport(monkeypatch, clock, transport)
    ref = _reference()

    work = _resolve_until_deferred(ref)
    assert work.providers() == ("crossref_metadata",)
    deferred_searches = Counter(transport.crossref_search_urls)
    clock.sleep(work.not_before - clock.monotonic())
    result = resolve_service.exhaust_provider_cooldown(
        work,
        "crossref_metadata",
        reason="rate_limit_exhausted: lifecycle fixture",
    )

    assert work.terminal
    _assert_no_unhandled_requests(transport)
    exhausted = next(
        attempt for attempt in result["attempts"]
        if attempt.get("attempt_kind") == "identifier_fallback"
        and attempt.get("error_type") == "rate_limit"
    )
    assert exhausted["status"] == "unverified"
    assert exhausted["retryable"] is False
    assert "rate_limit_exhausted" in exhausted["reason"]
    assert result["status"] == "not_found"
    assert result["identifier_check"]["status"] == "not_found"
    assert result["evidence_profile"]["bibliographic_adjudication"][
        "check_status"
    ] == "incomplete"
    assert result.get("reference_status_tag") != "suspected_fabricated"
    assert Counter(transport.crossref_search_urls) == deferred_searches

    run_dir = tmp_path / "run"
    repo = RunRepository.create(
        run_dir,
        run_id="strict-id-repair-lifecycle",
        input_path="citation.pdf",
        input_sha256="a" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint="strict-id-repair-lifecycle",
    )
    try:
        repo.replace_parse_payload(claims=[], references=stored_references([ref]), citations=[])
        repo.upsert_resolve_result(ref["id"], result)
        stored = repo.get_resolve_result(ref["id"])
    finally:
        repo.close()

    assert stored.status == "not_found"
    assert stored.evidence_profile["identifier_fallback"]
    stored_exhausted = next(
        attempt for attempt in stored.attempts
        if attempt.get("attempt_kind") == "identifier_fallback"
        and attempt.get("error_type") == "rate_limit"
    )
    assert stored_exhausted["retryable"] is False
    assert not any(
        url == f"https://api.crossref.org/works/{_ORIGINAL_DOI}"
        for url in transport.calls
    )
    assert any(
        attempt.get("via") == "doi.org"
        and attempt.get("status") == "not_found"
        and attempt.get("identifiers", {}).get("doi") == _ORIGINAL_DOI
        for attempt in stored.attempts
    )
    assert stored.reference_status_tag != "suspected_fabricated"


def test_declared_doi_refutation_completes_final_check_after_no_alternate_is_found(
    monkeypatch,
):
    clock = _FakeClock()
    transport = _CitationTransport(clock, openalex_candidate=False)
    _install_transport(monkeypatch, clock, transport)
    ref = _reference()
    ref["doi"] = _ORIGINAL_DOI.upper()
    declared_doi = ref["doi"]

    result = resolve_service.resolve(ref)

    _assert_no_unhandled_requests(transport)
    assert result["status"] == "not_found"
    assert result["identifier_check"]["status"] == "not_found"
    assert result["evidence_profile"]["minimum_checks_completed"] is True, {
        "checks": result["evidence_profile"].get("checks_completed"),
        "doi_attempts": [
            (attempt.get("via"), attempt.get("status"),
             attempt.get("attempt_kind"), attempt.get("provider_via"),
             attempt.get("record_id"), attempt.get("identifiers"))
            for attempt in result["attempts"] if attempt.get("via") == "doi.org"
        ],
    }
    adjudication = result["evidence_profile"]["bibliographic_adjudication"]
    assert adjudication["check_status"] == "complete"
    assert adjudication["identity_status"] == "not_identified"
    assert adjudication["outcome"] == "refuted"
    assert any(
        item.get("kind") == "identifier_not_found"
        and item.get("field") == "doi"
        and item.get("cited_value") == declared_doi
        for item in adjudication["refutations"]
    )
    # R-ID ladder: a nonexistent DOI whose complete search found nothing is a
    # fabrication signal for every scheme (an incomplete search never is).
    assert result.get("reference_status_tag") == "suspected_fabricated"
    assert result["fabrication_risk"] == "high"
    assert result.get("identifier_error_recovered") is not True
    assert "resolved_identifier" not in result
    assert any(
        attempt.get("via") == "doi.org"
        and attempt.get("status") == "not_found"
        and str(attempt.get("identifiers", {}).get("doi") or "").casefold()
        == declared_doi.casefold()
        for attempt in result["attempts"]
    )
    assert transport.validation_urls == []
    assert transport.datacite_validation_urls == []


@pytest.mark.parametrize(
    "original_authority_mode",
    ["not_found", "unknown_handle_not_found"],
    ids=["whichra-not-found", "unknown-then-handle-not-found"],
)
def test_declared_doi_refutation_repairs_after_ordinary_arxiv_success(
    monkeypatch, original_authority_mode,
):
    clock = _FakeClock()
    candidate = {
        "DOI": _ALTERNATE_DOI,
        "title": [
            "Synthetic Work Study Method: A Controlled Evaluation of Generic Citation Evidence"
        ],
        "author": [{"family": "Smith", "given": "A. B."}],
        "published-print": {"date-parts": [[2020]]},
        "container-title": ["Journal of Synthetic Methods"],
        "volume": "7",
        "issue": "2",
        "page": "21-28",
        "type": "journal-article",
        "abstract": "A synthetic abstract for lifecycle recovery coverage.",
    }
    atom = '''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>https://arxiv.org/abs/9911.12345v1</id>
        <title>Synthetic Work Study Method</title>
        <summary>A synthetic arXiv title-search result.</summary>
        <published>2020-01-01T00:00:00Z</published>
        <author><name>Alice Smith</name></author>
      </entry>
    </feed>'''
    transport = _CitationTransport(
        clock,
        openalex_candidate=False,
        crossref_search_items=[candidate],
        alternate_validation_message={
            **candidate,
            "title": ["Synthetic Work Study Method"],
        },
        original_authority_mode=original_authority_mode,
        arxiv_atom=atom,
    )
    _install_transport(monkeypatch, clock, transport)
    raw_entry = (
        'Smith AB. "Synthetic Work Study Method". Journal of Synthetic Methods. '
        "2020;7(2):21-28."
    )
    ref = {
        "id": "ref-hard-doi-error-selection",
        "ref_number": 29,
        "doi": _ORIGINAL_DOI,
        "pmid": None,
        "isbn": None,
        "title": "Synthetic Work Study Method",
        "first_author": "Smith",
        "ay_surname": "Smith",
        "year": 2020,
        "url": None,
        "source_type": "article",
        "source_kind": "article_like",
        "source_type_confidence": "high",
        "source_type_evidence": ["journal_volume_issue_pages"],
        "container_title": "Journal of Synthetic Methods",
        "volume": "7",
        "issue": "2",
        "page_range": "21-28",
        "raw_entry": raw_entry,
    }

    result = resolve_service.resolve(ref)

    _assert_no_unhandled_requests(transport)
    assert result["status"] == "not_found", {
        "status": result.get("status"),
        "via": result.get("via"),
        "arxiv_search_urls": transport.arxiv_search_urls,
        "resolved_arxiv_attempts": [
            (attempt.get("via"), attempt.get("status"), attempt.get("matched_title"))
            for attempt in result.get("attempts", ())
            if attempt.get("via") == "arxiv_search"
        ],
        "identifier_check": result.get("identifier_check"),
    }
    assert result["identifier_check"]["status"] == "not_found"
    assert result.get("identifier_error_recovered") is not True
    assert result.get("resolved_identifier") is None
    assert result.get("abstract") is None
    assert result["reference_status_tag"] != "suspected_fabricated"
    adjudication = result["evidence_profile"]["bibliographic_adjudication"]
    assert adjudication["check_status"] == "complete"
    assert adjudication["identity_status"] == "not_identified"
    assert any(
        item.get("kind") == "identifier_not_found"
        and item.get("field") == "doi"
        and item.get("cited_value") == _ORIGINAL_DOI
        for item in adjudication["refutations"]
    )
    original_whichra = [
        url for url in transport.doi_ra_urls
        if urllib.parse.unquote(url).casefold().endswith(_ORIGINAL_DOI.casefold())
    ]
    assert len(original_whichra) == 1
    if original_authority_mode == "not_found":
        assert transport.doi_handle_urls == []
    else:
        assert len(transport.doi_handle_urls) == 1
        assert urllib.parse.unquote(transport.doi_handle_urls[0]).casefold().endswith(
            _ORIGINAL_DOI.casefold()
        )
    fallback_attempt = next(
        attempt for attempt in result["attempts"]
        if attempt.get("attempt_kind") == "identifier_fallback"
        and attempt.get("provider_via") == "crossref_metadata"
        and attempt.get("status") == "resolved"
    )
    assert fallback_attempt.get("matched_title") == candidate["title"][0]
    alternate_validation = next(
        attempt for attempt in result["attempts"]
        if attempt.get("via") == "identifier_validation:crossref"
        and attempt.get("identifier_value") == _ALTERNATE_DOI
    )
    assert alternate_validation.get("status") == "resolved"
    assert len(transport.validation_urls) == 1


def test_identifier_repair_rechecks_and_binds_unique_crossref_correction_certificate(
    monkeypatch,
):
    clock = _FakeClock()
    transport = _CitationTransport(
        clock,
        openalex_candidate=False,
        crossref_search_items=[_unique_correction_record()],
        europepmc_unavailable=True,
    )
    _install_transport(monkeypatch, clock, transport)
    ref = _unique_correction_reference()

    candidate = resolve_service._identifier_fallback_search(ref)

    _assert_no_unhandled_requests(transport)
    assert candidate["status"] == "resolved"
    assert candidate["via"] == "crossref_metadata"
    assert candidate["resolution_basis"] == "metadata_search"
    assert candidate["resolved_identifier"] == {
        "type": "doi",
        "value": _ALTERNATE_DOI,
        "validated_via": "crossref:unique_same_work_correction",
    }
    assert candidate["metadata_match"]["title_overlap"] < 0.90
    assert resolve_service._identifier_repair_candidate_admitted(
        ref, candidate, [], provider="crossref_metadata",
    ) is True

    missing_marker = copy.deepcopy(candidate)
    missing_marker.pop("resolved_identifier")
    forged_marker = copy.deepcopy(candidate)
    forged_marker["resolved_identifier"]["validated_via"] = "crossref:forged"
    wrong_origin = copy.deepcopy(candidate)
    wrong_origin["via"] = "openalex_search"
    unbound_marker = copy.deepcopy(candidate)
    unbound_marker["resolved_identifier"]["value"] = "10.5678/unbound-correction"
    corrupted_authors = copy.deepcopy(candidate)
    corrupted_authors["matched_authors"] = ["Unrelated Person"]

    invalid_candidates = (
        ("missing marker", missing_marker, "crossref_metadata"),
        ("forged marker", forged_marker, "crossref_metadata"),
        ("wrong candidate origin", wrong_origin, "crossref_metadata"),
        ("wrong resolver origin", copy.deepcopy(candidate), "openalex_search"),
        ("unbound marker DOI", unbound_marker, "crossref_metadata"),
        ("corrupted corroborating authors", corrupted_authors, "crossref_metadata"),
    )
    for description, mutated, provider in invalid_candidates:
        assert resolve_service._identifier_repair_candidate_admitted(
            ref, mutated, [], provider=provider,
        ) is False, description


def test_explicit_jstor_identifier_keeps_precedence_over_misparsed_doi(monkeypatch):
    raw_entry = (
        'Smith AB. "Synthetic Archive Record". Journal of Synthetic Methods. '
        "2020;7(2):21-28. https://www.jstor.org/stable/10.2307/synthetic-record-id"
    )
    ref = {
        "id": "ref-explicit-jstor-authority",
        "ref_number": 30,
        "doi": "10.2307/synthetic-record-id",
        "pmid": None,
        "isbn": None,
        "title": "Synthetic Archive Record",
        "first_author": "Smith",
        "ay_surname": "Smith",
        "year": 2020,
        "url": "https://www.jstor.org/stable/10.2307/synthetic-record-id",
        "source_type": "article",
        "source_kind": "article_like",
        "source_type_confidence": "high",
        "source_type_evidence": ["jstor_stable_url"],
        "container_title": "Journal of Synthetic Methods",
        "volume": "7",
        "issue": "2",
        "page_range": "21-28",
        "raw_entry": raw_entry,
    }
    ris = "\n".join((
        "TY  - JOUR",
        "TI  - Synthetic Archive Record",
        "AU  - Smith, Alice",
        "PY  - 2020",
        "T2  - Journal of Synthetic Methods",
        "VL  - 7",
        "IS  - 2",
        "SP  - 21",
        "EP  - 28",
        "UR  - https://www.jstor.org/stable/synthetic-record-id",
        "ER  - ",
    ))
    requests = []

    def get_with_final_url(url, *, accept=None, **_kwargs):
        parsed = urllib.parse.urlsplit(url)
        requests.append((parsed.hostname, parsed.path, accept))
        return 200, ris, url

    def unexpected_get(url, *args, **kwargs):
        parsed = urllib.parse.urlsplit(url)
        requests.append((parsed.hostname, parsed.path, kwargs.get("accept")))
        if url.startswith("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"):
            raise urllib.error.URLError("offline fixture: Europe PMC unreachable")
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(resolve_service, "_get_with_final_url", get_with_final_url)
    monkeypatch.setattr(resolve_service, "_get", unexpected_get)

    result = resolve_service.resolve(ref)

    assert result["status"] == "resolved"
    assert result["resolved_identifier"] == {
        "type": "jstor",
        "value": "synthetic-record-id",
        "validated_via": "jstor",
    }
    assert any(
        attempt.get("record_id") == "synthetic-record-id"
        and attempt.get("via") == "jstor"
        for attempt in result.get("attempts", ())
    )
    assert (
        "www.jstor.org",
        "/citation/ris/10.2307/synthetic-record-id",
        "text/plain",
    ) in requests
    assert not any(host == "doi.org" for host, _path, _accept in requests)


def test_native_unverified_exact_doi_conflict_withholds_metadata_only_candidate(
    monkeypatch,
):
    candidate = {
        "status": "resolved",
        "via": "openalex_search",
        "doi": _ALTERNATE_DOI,
        "resolved_identifier": {
            "type": "doi", "value": _ALTERNATE_DOI,
            "validated_via": "openalex_search",
        },
        "matched_title": _TITLE,
        "metadata_match": {
            "author_match": True,
            "year_match": True,
            "title_overlap": 0.95,
        },
    }

    def get(url, accept="application/json"):
        del accept
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        if parsed.hostname == "doi.org" and path.startswith("/api/handles/"):
            return 200, json.dumps({
                "responseCode": 1,
                "handle": _ALTERNATE_DOI,
            })
        if parsed.hostname == "doi.org" and path.startswith("/doiRA/"):
            return 200, json.dumps([{
                "DOI": _ALTERNATE_DOI,
                "RA": "Crossref",
            }])
        if (
            parsed.hostname == "api.crossref.org"
            and path == f"/works/{_ALTERNATE_DOI}"
        ):
            # An HTTP 200 native record whose DOI echo conflicts with the exact
            # request produces Crossref's typed unverified outcome.
            return 200, json.dumps({"message": {
                "DOI": "10.9999/different-record",
                "title": [_TITLE],
                "author": [{"family": "Smith", "given": "Alice"}],
                "issued": {"date-parts": [[2018]]},
                "type": "journal-article",
            }})
        raise AssertionError(url)

    monkeypatch.setattr(resolve_service, "_get", get)
    state = {
        "ref": _reference(),
        "attempts": [],
        "repair": {
            "modules": [resolve_service._crossref_resolver_module()],
            "validation_candidate": candidate,
            "validation_done": False,
            "admitted": None,
            "incomplete": False,
        },
    }

    resolve_service._execute_identifier_repair_validation(state)

    exact_attempt = next(
        attempt for attempt in state["attempts"]
        if attempt.get("via") == "identifier_validation:crossref"
    )
    assert exact_attempt["status"] == "unverified"
    assert state["repair"]["validation_conflict"] is True
    assert state["repair"]["admitted"] is None


def test_registration_agency_timeout_does_not_block_exact_crossref_adjudication(
    monkeypatch,
):
    ref = _reference()
    calls = []

    def get(url, accept="application/json"):
        del accept
        calls.append(url)
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        if parsed.hostname == "doi.org" and path.startswith("/api/handles/"):
            return 200, json.dumps({
                "responseCode": 1,
                "handle": _ORIGINAL_DOI,
            })
        if parsed.hostname == "doi.org" and path.startswith("/doiRA/"):
            raise urllib.error.HTTPError(
                url, 503, "temporarily unavailable", {}, io.BytesIO(b""),
            )
        if (
            parsed.hostname == "api.crossref.org"
            and path == f"/works/{_ORIGINAL_DOI}"
        ):
            return 200, json.dumps({"message": {
                "DOI": _ORIGINAL_DOI,
                "title": [_TITLE],
                "author": [{"family": "Smith", "given": "Alice"}],
                "issued": {"date-parts": [[2018]]},
                "type": "journal-article",
                "container-title": ["Journal of Clinical Medicine"],
                "volume": "12",
                "issue": "3",
                "page": "10-15",
            }})
        raise AssertionError(url)

    monkeypatch.setattr(resolve_service, "_get", get)
    monkeypatch.setattr(resolve_service._rw, "is_retracted", lambda _doi: False)
    monkeypatch.setattr(
        resolve_service, "_enrich_resolved_metadata",
        lambda _ref, result, _attempts, **_kwargs: result,
    )

    result = resolve_service.resolve(ref)

    assert result["status"] == "resolved"
    assert result["evidence_profile"]["minimum_checks_completed"] is True, {
        "checks": result["evidence_profile"].get("checks_completed"),
        "doi_attempts": [
            (attempt.get("via"), attempt.get("status"),
             attempt.get("attempt_kind"), attempt.get("provider_via"),
             attempt.get("record_id"), attempt.get("identifiers"))
            for attempt in result["attempts"]
            if attempt.get("via") in {"doi.org", "crossref"}
        ],
    }
    assert result["evidence_profile"]["bibliographic_adjudication"][
        "check_status"
    ] == "complete"
    assert calls[0].startswith("https://doi.org/doiRA/")
    assert calls[1].startswith("https://doi.org/api/handles/")
    assert calls[2].startswith("https://api.crossref.org/works/")
    ra_attempt = next(
        attempt for attempt in result["attempts"]
        if attempt.get("via") == "doi.org"
        and attempt.get("record_id") == calls[0]
    )
    assert ra_attempt["status"] == "unresolved"
    assert "WhichRA" in ra_attempt["reason"]


def test_exhausted_search_keeps_validation_handoff_live_until_resume(monkeypatch):
    clock = _FakeClock()
    transport = _CitationTransport(
        clock,
        openalex_deferrals=1,
        validation_deferrals=1,
        crossref_search_deferrals=1,
    )
    _install_transport(monkeypatch, clock, transport)

    work = _resolve_until_deferred(_reference())
    assert set(work.providers()) == {"crossref_metadata", "openalex_search"}

    clock.sleep(work.task("crossref_metadata")["exc"].not_before - clock.monotonic())
    with pytest.raises(resolve_service.ProviderDeferredWork) as raised:
        resolve_service.exhaust_provider_cooldown(
            work,
            "crossref_metadata",
            reason="rate_limit_exhausted: lifecycle fixture",
        )
    work = raised.value

    assert work.providers() == ("openalex_search",)
    assert not work.terminal
    clock.sleep(work.not_before - clock.monotonic())
    with pytest.raises(resolve_service.ProviderDeferredWork) as raised:
        resolve_service.resume_semantic_scholar_cooldown(work, "openalex_search")
    work = raised.value

    assert work.providers() == ("crossref_metadata",)
    assert not work.terminal
    assert len(transport.openalex_deferred_urls) == 1
    assert Counter(transport.openalex_completed_urls)[
        transport.openalex_deferred_urls[0]
    ] == 1
    assert len(transport.validation_urls) == 1
    validation_attempt = next(
        attempt for attempt in work.state["attempts"]
        if attempt.get("via") == "identifier_validation:crossref"
        and attempt.get("identifier_value") == _ALTERNATE_DOI
        and attempt.get("status") == "unresolved"
    )
    assert validation_attempt["status"] == "unresolved"
    assert "rate_limit_deferred" in validation_attempt["reason"]

    clock.sleep(work.not_before - clock.monotonic())
    result = resolve_service.resume_semantic_scholar_cooldown(
        work, "crossref_metadata",
    )

    _assert_no_unhandled_requests(transport)
    assert work.terminal
    assert result["status"] == "not_found"
    assert result["identifier_check"]["status"] == "not_found"
    assert result["identifier_error_recovered"] is True
    assert result["resolved_identifier"]["value"] == _ALTERNATE_DOI
    assert len(transport.validation_urls) == 2


@pytest.mark.parametrize(
    ("handle_status", "keeps_doi_identity", "incomplete"),
    [("resolved", True, False), ("not_found", False, False), ("unresolved", False, True)],
)
def test_pubmed_correction_checks_returned_doi_authority_before_admission(
    monkeypatch, handle_status, keeps_doi_identity, incomplete,
):
    calls = []
    correction = {
        "status": "resolved",
        "via": "pubmed_citation_match",
        "doi": _ALTERNATE_DOI,
        "pmid": "12345678",
        "identifiers": {"doi": _ALTERNATE_DOI, "pmid": "12345678"},
        "resolved_identifier": {
            "type": "doi", "value": _ALTERNATE_DOI,
            "validated_via": "pubmed_citation_match",
        },
        "matched_title": _TITLE,
        "metadata_match": {
            "author_match": True, "year_match": True,
            "title_overlap": 0.95,
        },
        "abstract": "PubMed independently matched the cited work.",
    }

    def correct(*_args, **_kwargs):
        calls.append("pubmed")
        return dict(correction)

    def authority(doi, *, ref_id=None):
        calls.append("doi.org")
        assert doi == _ALTERNATE_DOI
        return {
            "status": handle_status, "via": "doi.org",
            "requested_doi": doi, "authority_method": "handle",
            "request_url": f"https://doi.org/api/handles/{doi}",
            "reason": "synthetic Handle result",
            "_registration_agency_observation": {
                "status": "unresolved", "via": "doi.org",
                "requested_doi": doi, "registration_agency": None,
                "request_url": f"https://doi.org/doiRA/{doi}",
                "reason": "synthetic unknown agency",
            },
        }

    monkeypatch.setattr(
        resolve_service._pubmed_coordinates,
        "pubmed_coordinate_correction_search",
        correct,
    )
    monkeypatch.setattr(resolve_service, "_doi_authority", authority)
    state = {
        "ref": _reference(),
        "attempts": [],
        "repair": {
            "attempted": False, "pubmed_done": False,
            "admitted": None, "fallback": None,
            "incomplete": False,
        },
    }

    resolve_service._execute_identifier_repair_pubmed(state)

    assert calls == ["pubmed", "doi.org"]
    admitted = state["repair"]["admitted"]
    assert admitted is not None
    assert admitted["abstract"] == correction["abstract"]
    assert admitted.get("pmid") == "12345678"
    assert ("resolved_identifier" in admitted) is keeps_doi_identity
    assert state["repair"]["incomplete"] is incomplete
    assert any(
        attempt.get("via") == "identifier_authority:doi.org"
        and attempt.get("status") == handle_status
        and attempt.get("identifiers", {}).get("doi") == _ALTERNATE_DOI
        for attempt in state["attempts"]
    )
    pubmed_attempt = next(
        attempt for attempt in state["attempts"]
        if attempt.get("provider_via") == "pubmed_citation_match"
    )
    assert pubmed_attempt.get("resolved_identifier", {}).get("value") == _ALTERNATE_DOI


@pytest.mark.parametrize(("declared_doi", "year_shift", "recovered"), [
    ("10.1234/actual-work.2019", 0, True),
    ("10.1234/actual-wrok.2018", 0, True),
    ("10.1234/actual-work.2020", 0, False),
    ("10.1235/actual-work.2018", 0, False),
    ("10.1234/actual-work.2019", 1, False),
])
def test_registered_declared_doi_one_typo_from_correction_is_identifier_error(
    monkeypatch, declared_doi, year_shift, recovered,
):
    monkeypatch.setattr(__import__(__name__, fromlist=["x"]), "_ORIGINAL_DOI", declared_doi)
    ref = _reference()
    ref["raw_entry"] += f" doi:{declared_doi}"
    clock = _FakeClock()
    message = None
    if year_shift:
        message = {
            "DOI": _ALTERNATE_DOI, "title": [_TITLE],
            "author": [{"family": "Smith", "given": "Alice"}],
            "issued": {"date-parts": [[2018 + year_shift]]},
            "type": "journal-article",
            "container-title": ["Journal of Clinical Medicine"],
            "volume": "12", "issue": "3", "page": "10-15",
        }
    transport = _CitationTransport(clock, alternate_validation_message=message)

    def get(url, *args, **kwargs):
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.unquote(parsed.path)
        if parsed.hostname == "doi.org" and path == f"/doiRA/{declared_doi}":
            return transport._json([{"DOI": declared_doi, "RA": "Crossref"}])
        if parsed.hostname == "doi.org" and path == f"/api/handles/{declared_doi}":
            return transport._json({"responseCode": 1, "handle": declared_doi})
        if parsed.hostname == "api.crossref.org" and path == f"/works/{declared_doi}":
            return transport._json({"message": {
                "DOI": declared_doi,
                "title": ["Ocean circulation patterns in polar ecosystems"],
                "author": [{"family": "Jones", "given": "Beatrice"}],
                "issued": {"date-parts": [[2020]]},
                "type": "journal-article",
            }})
        return transport(url, *args, **kwargs)

    _install_transport(monkeypatch, clock, transport)
    monkeypatch.setattr(resolve_service, "_get", get)
    result = resolve_service.resolve(ref)

    verdict = result["evidence_profile"]["bibliographic_adjudication"]
    assert any(row["kind"] == "identifier_targets_other_work" for row in verdict["refutations"])
    if recovered:
        assert result["reference_status_tag"] == "verified_with_identifier_error"
        assert result["identifier_error_recovered"] is True
        assert verdict["outcome"] == "identified_with_errors"
        assert result["resolved_identifier"]["value"].casefold() == _ALTERNATE_DOI.casefold()
        assert result["matched_title"] == _TITLE
    else:
        assert result["reference_status_tag"] == "suspected_fabricated"
        assert verdict["outcome"] == "refuted"
        assert result.get("identifier_error_recovered") is not True


def test_doi_within_one_edit_helper():
    from core.resolve.bibliographic_adjudication import _doi_within_one_edit as near

    base = "10.1234/abcd"
    assert near(base, "10.1234/abcde")
    assert near(base, "10.1234/abc")
    assert near(base, "10.1234/abxd")
    assert near(base, "10.1234/abdc")
    assert not near(base, "10.1234/abxy")
    assert not near(base, "10.1234/acbx")
    assert near("10.1234/ABCD", "https://doi.org/10.1234/abdc")
    assert not near(base, base.upper())
    assert not near(base, "10.1235/abcd")
    assert not near(base, "")
    assert not near(None, base)
