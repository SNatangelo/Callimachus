# tests/test_unanswered_crossref_search.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A Crossref search that got no answer never completes an accusation.

The declared DOI does not exist and only the search without the year returns the
cited work. Responses are synthetic; no network is used.
"""
from __future__ import annotations

import io
import json
import urllib.error
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from core.infra.db.repository import RunRepository
from core.parse.reference_builder import _make_reference
from core.resolve import service
from core.resolve.blocked_lookups import blocked_hosts
from core.resolve.identifier_repair import _fallback_evidence_view

_DOI = "10.9999/declared-wrong"
_TITLE = (
    "Artificial intelligence-enabled electrocardiography for identification of patients with low "
    "ejection fraction: a pragmatic study")
_RAW = f"Attia ZI, Kapa S, Lopez-Jimenez F et al. {_TITLE}. Nat Med. 2021;27(1):49-58. doi:{_DOI}"


def _row(title, authors, volume, page, year, **more):
    return {
        "type": "journal-article", "title": [title], "author": [{"family": name} for name in authors],
        "volume": volume, "issue": "1", "page": page, "container-title": ["Nature Medicine"],
        "published-print": {"date-parts": [[year]]}, **more,
    }


_WORK = _row(_TITLE, ["Attia", "Kapa", "Lopez-Jimenez"], "27", "49-58", 2020)
_CORRECTION = _row(f"{_TITLE}. Correction", ["Attia"], "9", "3-9", 2016, DOI="10.9999/r11")
_OTHER = _row("Artificial intelligence and electrocardiography", ["Attia"], "9", "3-9", 2021,
              DOI="10.9999/r30")
_FOUND_DOI = "10.9999/found"
_OPENALEX_WORK = {  # the cited work, without the coordinates OpenAlex often lacks
    "id": "https://openalex.org/W1", "doi": f"https://doi.org/{_FOUND_DOI}", "title": _TITLE,
    "display_name": _TITLE, "publication_year": 2021, "type": "article", "is_retracted": False,
    "ids": {"openalex": "https://openalex.org/W1", "doi": f"https://doi.org/{_FOUND_DOI}"},
    "authorships": [{"author": {"display_name": name}}
                    for name in ("Zachi Attia", "Suraj Kapa", "Francisco Lopez-Jimenez")],
}
_SEARCHES = {"year": [], "no year": [_CORRECTION, _WORK], "whole entry": [_CORRECTION, _OTHER]}


def _resolve(monkeypatch, failure, *, searches=_SEARCHES, openalex=(), registry=None):
    """Resolve the entry while the search without the year ends in ``failure``."""
    def get(url, *_args, **_kwargs):
        parts = urlsplit(str(url))
        host, path, query = parts.hostname, unquote(parts.path), parse_qs(parts.query)
        if host == "doi.org" and _FOUND_DOI in path:
            return 200, json.dumps({"responseCode": 1} if "/api/handles/" in path
                                   else [{"DOI": _FOUND_DOI, "RA": "Crossref"}])
        if host == "doi.org":
            return 200, json.dumps(
                {"responseCode": 100} if "/api/handles/" in path
                else [{"DOI": _DOI, "status": "DOI does not exist"}])
        if host == "api.crossref.org" and path == f"/works/{_FOUND_DOI}":
            return registry or (200, json.dumps({"message": {**_WORK, "DOI": _FOUND_DOI}}))
        if host == "api.crossref.org" and path.startswith("/works/"):
            raise urllib.error.HTTPError(url, 404, "not found", {}, io.BytesIO(b""))
        if host == "api.crossref.org":
            items = []
            if path == "/works":
                whole = query["query.bibliographic"][0].startswith("Attia ZI")
                kind = "whole entry" if whole else "year" if "filter" in query else "no year"
                if kind == "no year" and failure is not None:
                    if isinstance(failure, BaseException):
                        raise failure
                    return failure
                items = searches[kind]
            return 200, json.dumps({"message": {"items": items, "total-results": len(items)}})
        if host == "api.openalex.org":
            return 200, json.dumps({"results": list(openalex), "meta": {"count": len(openalex)}})
        if host == "www.ebi.ac.uk":
            return 200, json.dumps({"hitCount": 0, "resultList": {"result": []}})
        if "ecitmatch" in path:
            return 200, "|".join((query.get("bdata") or [""])[0].split("|")[:6] + ["NOT_FOUND"])
        if "esearch" in path:
            return 200, json.dumps({"esearchresult": {"count": "0", "idlist": []}})
        if path.endswith("/jlist.csv"):
            return 200, (
                "Journal Title,NLM Title Abbreviation (TA),Publisher,ISSN (print),ISSN (online),"
                "NLM Unique ID,Most Recent,Earliest,Release Delay (Embargo),Agreement Status,"
                "Agreement to Deposit,Journal Note,PMC URL\n"
                "Unrelated Journal,Unrelated J,Example,0000-0000,0000-0000,1,,,,,,,\n")
        if host == "export.arxiv.org":
            return 200, '<feed xmlns="http://www.w3.org/2005/Atom" />'
        return 503, "{}"
    monkeypatch.setattr(service, "_get", get)
    monkeypatch.setattr(service._rw, "load", lambda *_args, **_kwargs: set())
    monkeypatch.setattr(service._rw, "is_retracted", lambda *_args, **_kwargs: False)
    return service.resolve({**_make_reference(1, _RAW), "doi": _DOI})


def test_the_work_found_without_the_year_makes_the_doi_an_identifier_error(monkeypatch):
    assert _resolve(monkeypatch, None)["reference_status_tag"] == "identifier_error_weak_metadata"


@pytest.mark.parametrize("failure, asked_again", [
    ((503, "{}"), {"api.crossref.org"}),
    (TimeoutError("timed out"), {"api.crossref.org"}),
    ((200, "<html>maintenance</html>"), set()),
    ((404, "{}"), set()),
], ids=["503", "timeout", "unreadable", "404"])
def test_a_search_without_an_answer_never_makes_it_fabricated(monkeypatch, failure, asked_again):
    result = _resolve(monkeypatch, failure)

    assert result["reference_status_tag"] == "identifier_error_unresolved"
    assert blocked_hosts(result["attempts"]) == asked_again


def _with_openalex_title(title, *authors):
    return {**_OPENALEX_WORK, "title": title, "display_name": title,
            "authorships": [{"author": {"display_name": name}} for name in authors]}


@pytest.mark.parametrize("openalex, tag", [
    (_OPENALEX_WORK, "identifier_error_weak_metadata"),
    # With a nonexistent DOI, everything else has to coincide with the work found.
    (_with_openalex_title(_TITLE, "Maria Rossi"), "suspected_fabricated"),
    # Another paper by the same first author is not the cited work.
    (_with_openalex_title("Artificial intelligence and electrocardiography", "Zachi Attia"),
     "suspected_fabricated"),
    (_with_openalex_title(_TITLE.replace("low ejection fraction", "atrial fibrillation"), "Zachi Attia"),
     "suspected_fabricated"),
    (None, "suspected_fabricated"),
], ids=["the work", "other authors", "other work", "other subject", "nothing"])
def test_crossrefs_nearest_row_never_hides_the_cited_title(monkeypatch, openalex, tag):
    row = _row("Electrocardiography in primary care", ["Moreau"], None, None, 2009, DOI="10.9999/r40")

    result = _resolve(monkeypatch, None, searches=dict.fromkeys(_SEARCHES, [row]),
                      openalex=[openalex] if openalex else [])

    assert result["reference_status_tag"] == tag


@pytest.mark.parametrize("refused", [(), (1,), (2,), (3,), (1, 2)])
@pytest.mark.parametrize("row", [
    {**_row("Orangutans: geographic variation in behavioral ecology and conservation", ["Wich"], None, None,
            2008, DOI="10.9999/o1"), "type": "book"},
    {**_row("The orangutan: biology, ecology and conservation", ["Moreau"], None, None, 2001,
            DOI="10.9999/o2"), "type": "book"},
], ids=["near title", "other authors"])
def test_a_weak_candidate_of_an_incomplete_search_is_stored(monkeypatch, tmp_path, row, refused):
    raw = ("Wich, S. A., & van Schaik, C. P. (2018). The orangutan: biology, ecology and conservation. "
           f"Cambridge University Press. https://doi.org/{_DOI}")
    asked, real = [], service.resolve

    def resolve(ref):
        answer = service._get

        def get(url, *args, **kwargs):
            parts = urlsplit(str(url))
            if (parts.hostname, parts.path) != ("api.crossref.org", "/works"):
                return answer(url, *args, **kwargs)
            asked.append(url)
            if len(asked) in refused:
                raise urllib.error.HTTPError(url, 429, "too many requests", {}, io.BytesIO(b""))
            return 200, json.dumps({"message": {"items": [row], "total-results": 1}})
        monkeypatch.setattr(service, "_get", get)
        return real(ref)
    monkeypatch.setattr(service, "resolve", resolve)
    monkeypatch.setattr(f"{__name__}._RAW", raw)
    result = _resolve(monkeypatch, None)
    if refused:
        assert result["reference_status_tag"] != "suspected_fabricated"

    repo = RunRepository.create(
        str(tmp_path), run_id="r", input_path="in", input_sha256="x", accuracy="standard", style=None,
        model_id=None, http_profile=None, challenge_mode=None, fixture_fingerprint="f")
    try:
        ref = {**_make_reference(1, raw), "doi": _DOI, "id": result["ref_id"]}
        repo.replace_parse_payload(claims=[], references=[ref], citations=[])
        repo.upsert_resolve_result(ref["id"], result)
        stored = repo.resolve_payload_map()[ref["id"]]
    finally:
        repo.close()
    assert stored["reference_status_tag"] == result["reference_status_tag"]
    fallback = result["evidence_profile"]["identifier_fallback"]
    assert stored["evidence_profile"]["identifier_fallback"] == fallback
    if refused:
        assert fallback["status"] == "unresolved"


@pytest.mark.parametrize("status", ["unverified", "unresolved"])
@pytest.mark.parametrize("missing", [("matched_title",), ("metadata_match",), ("matched_title", "metadata_match")])
def test_a_partial_weak_candidate_leaves_only_its_status(status, missing):
    candidate = {
        "status": status, "via": "crossref_metadata", "reason": "weak", "matched_title": _TITLE,
        "metadata_match": {"score": 0.3}, "resolution_basis": "metadata_search", "existence_confidence": "low"}
    kept = {key: value for key, value in candidate.items() if key not in missing}
    assert _fallback_evidence_view(kept) == {"status": status, "via": "crossref_metadata", "reason": "weak"}
    assert _fallback_evidence_view(candidate) == candidate
