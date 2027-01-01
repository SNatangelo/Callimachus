# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Synthetic public phase-3 checks for selected-Resolve title language evidence.

The citation, DOI, and fixed provider responses are synthetic; no real case was
located.  References pass through the real structural parser and resolver.
"""

from __future__ import annotations

from copy import deepcopy
import json
from urllib.parse import unquote, urlsplit

import pytest

from core.parse.parsing_common import _make_reference
from core.resolve import service


_DOI_PREFIX = "10.5555/phase3.title-language"
_PMID = "76543210"
_JOURNAL = "Journal of Useful Results"
_YEAR = 2020
_ENGLISH_TITLE = "A global survey of bicycle helmet regulations in 2020"
_GERMAN_TITLE = "Eine weltweite Erhebung zu Vorschriften für Fahrradhelme im Jahr 2020"
_FRENCH_TITLE = "Une enquête mondiale sur les règles du casque à vélo en 2020"
_SPANISH_TITLE = "Un estudio mundial sobre las normas del casco de bicicleta en 2020"
_ITALIAN_TITLE = "Un'indagine mondiale sulle regole del casco da bicicletta nel 2020"
_PORTUGUESE_TITLE = "Um estudo mundial sobre as regras do capacete de bicicleta em 2020"
_DUTCH_TITLE = "Een wereldwijd onderzoek naar regels voor fietshelmen in 2020"


def _reference(title: str, *, doi: str | None, pmid: str | None = None) -> dict:
    identifiers = "" if doi is None else f" doi:{doi}"
    if pmid is not None:
        identifiers += f" PMID:{pmid}"
    raw = (
        f"Mueller, A. ({_YEAR}). {title}. {_JOURNAL}, 12(3), 101-110."
        f"{identifiers}"
    )
    reference = _make_reference(1, raw)
    reference["id"] = "synthetic-phase3-title-language"
    assert reference["bibliographic_parse"]["status"] == "parsed"
    assert reference["title"] == title
    if doi is not None:
        assert reference["doi"] == doi
    if pmid is not None:
        assert reference["pmid"] == pmid
    return reference


def _crossref_message(
    doi: str,
    title: str,
    *,
    original_titles: list[str] | None = None,
) -> dict:
    message = {
        "DOI": doi,
        "type": "journal-article",
        "title": [title],
        "author": [{"given": "Ada", "family": "Mueller"}],
        "published-print": {"date-parts": [[_YEAR]]},
        "container-title": [_JOURNAL],
        "volume": "12",
        "issue": "3",
        "page": "101-110",
        "abstract": "Synthetic fixed provider response for a Resolve regression.",
    }
    if original_titles is not None:
        message["original-title"] = original_titles
    return message


def _pubmed_xml(
    *,
    doi: str,
    pmid: str,
    article_title: str,
    vernacular_title: str,
    language: str,
) -> str:
    return f"""<PubmedArticleSet><PubmedArticle>
      <MedlineCitation><PMID Version="1">{pmid}</PMID><Article>
        <Journal><JournalIssue><PubDate><Year>{_YEAR}</Year></PubDate>
        </JournalIssue></Journal>
        <ArticleTitle>{article_title}</ArticleTitle>
        <VernacularTitle>{vernacular_title}</VernacularTitle>
        <Language>{language}</Language>
        <Abstract><AbstractText>A synthetic abstract for a title language test.
        </AbstractText></Abstract>
        <AuthorList><Author><LastName>Mueller</LastName>
        <ForeName>Ada</ForeName></Author></AuthorList>
      </Article></MedlineCitation><PubmedData><ArticleIdList>
        <ArticleId IdType="pubmed">{pmid}</ArticleId>
        <ArticleId IdType="doi">{doi}</ArticleId>
      </ArticleIdList></PubmedData>
    </PubmedArticle></PubmedArticleSet>"""


def _install_provider_http(
    monkeypatch,
    *,
    direct_messages: dict[str, dict],
    search_items: list[dict] | None = None,
    pubmed_xml: str | None = None,
) -> None:
    def get(url: str, *_args, **_kwargs):
        parsed = urlsplit(url)
        if parsed.hostname == "api.crossref.org":
            if parsed.path.startswith("/works/"):
                requested = unquote(parsed.path[len("/works/"):])
                message = direct_messages.get(requested)
                if message is None:
                    return 404, json.dumps({"message": {}})
                return 200, json.dumps({"message": deepcopy(message)})
            if parsed.path == "/works":
                items = deepcopy(search_items or [])
                return 200, json.dumps({
                    "message": {"items": items, "total-results": len(items)},
                })
        if "efetch.fcgi" in url and pubmed_xml is not None:
            return 200, pubmed_xml
        if "idconv" in url:
            return 200, json.dumps({"records": []})
        return 404, "{}"

    monkeypatch.setattr(service, "_get", get)
    monkeypatch.setattr(service._rw, "load", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service._rw, "is_retracted", lambda *_args, **_kwargs: False)


def _resolve_direct(
    monkeypatch,
    *,
    cited_title: str,
    record_title: str,
    doi: str,
    original_titles: list[str] | None = None,
    pmid: str | None = None,
    pubmed_xml: str | None = None,
) -> dict:
    _install_provider_http(
        monkeypatch,
        direct_messages={doi: _crossref_message(
            doi, record_title, original_titles=original_titles,
        )},
        pubmed_xml=pubmed_xml,
    )
    return service.resolve(_reference(cited_title, doi=doi, pmid=pmid))


_CLEAR_LANGUAGE_CASES = [
    ("en", _ENGLISH_TITLE, _GERMAN_TITLE, "de"),
    ("de", _GERMAN_TITLE, _ENGLISH_TITLE, "en"),
    ("fr", _FRENCH_TITLE, _ENGLISH_TITLE, "en"),
    ("es", _SPANISH_TITLE, _ENGLISH_TITLE, "en"),
    ("it", _ITALIAN_TITLE, _ENGLISH_TITLE, "en"),
    ("pt", _PORTUGUESE_TITLE, _ENGLISH_TITLE, "en"),
    ("nl", _DUTCH_TITLE, _ENGLISH_TITLE, "en"),
]


@pytest.mark.parametrize(
    ("case", "cited_title", "record_title", "record_language"),
    _CLEAR_LANGUAGE_CASES,
    ids=[case[0] for case in _CLEAR_LANGUAGE_CASES],
)
def test_public_resolve_attaches_real_high_accuracy_title_language_evidence(
    monkeypatch, case, cited_title, record_title, record_language,
):
    doi = f"{_DOI_PREFIX}.{case}"
    result = _resolve_direct(
        monkeypatch,
        cited_title=cited_title,
        record_title=record_title,
        doi=doi,
    )

    # These pre-existing identity gates establish the selected work before the
    # advisory is examined; language evidence must never create that identity.
    assert result["status"] == "resolved", result
    assert result["identity"]["is_strong"] is True
    assert result["evidence_profile"]["bibliographic_adjudication"][
        "identity_status"
    ] in {"identified", "identified_with_errors"}
    assert result["title_flag"] in {"warn", "mismatch"}

    advisory = result["title_discrepancy"]
    assert set(advisory) == {
        "version", "kind", "reason", "input_sha256", "method", "cited", "records",
    }
    assert advisory["version"] == 1
    assert advisory["kind"] == "probable_translation"
    assert advisory["reason"] == "different_title_languages"
    assert len(advisory["input_sha256"]) == 64
    assert advisory["method"] == {
        "engine": "lingua-language-detector",
        "version": "2.2.0",
        "policy": "title-language/v1",
        "accuracy": "high",
        "languages": ["en", "de", "fr", "es", "it", "pt", "nl"],
        "min_relative_distance": 0.2,
        "min_confidence": 0.65,
        "min_margin": 0.2,
        "min_letters": 8,
    }

    cited = advisory["cited"]
    assert set(cited) == {
        "title", "language", "candidate_language", "confidence",
        "runner_up_confidence", "reason",
    }
    assert cited["title"] == cited_title
    assert cited["language"] == case
    assert cited["candidate_language"] == case
    assert cited["reason"] == "detected"
    assert cited["confidence"] >= 0.65
    assert cited["confidence"] - cited["runner_up_confidence"] >= 0.2

    assert len(advisory["records"]) == 1
    record = advisory["records"][0]
    assert set(record) == {
        "title", "language", "candidate_language", "confidence",
        "runner_up_confidence", "reason", "origin", "provider",
        "provider_record_id", "source_field",
    }
    assert record["title"] == record_title
    assert record["language"] == record_language
    assert record["origin"] == "canonical"
    assert record["provider"] is None
    assert record["provider_record_id"] is None
    assert record["source_field"] is None


def test_public_resolve_does_not_add_advisory_when_bound_alias_matches_citation(
    monkeypatch,
):
    doi = f"{_DOI_PREFIX}.alias-match"
    result = _resolve_direct(
        monkeypatch,
        cited_title=_FRENCH_TITLE,
        record_title=_ENGLISH_TITLE,
        doi=doi,
        original_titles=[_FRENCH_TITLE],
    )

    assert result["status"] == "resolved", result
    assert result["matched_title"] == _ENGLISH_TITLE
    assert result["title_flag"] is None
    assert result["matched_title_aliases"] == [{
        "title": _FRENCH_TITLE,
        "provider": "crossref",
        "provider_record_id": doi,
        "identifier": {"scheme": "doi", "value": doi},
        "source_field": "original-title[0]",
    }]
    assert result.get("title_discrepancy") is None


def test_public_resolve_marks_same_language_record_without_claiming_identity_conflict(
    monkeypatch,
):
    cited = "Une étude mondiale des règles du casque pour les cyclistes"
    record = "La réglementation internationale des protections à bicyclette"
    doi = f"{_DOI_PREFIX}.same-language"
    result = _resolve_direct(
        monkeypatch,
        cited_title=cited,
        record_title=record,
        doi=doi,
    )

    assert result["status"] == "resolved", result
    assert result["identity"]["is_strong"] is True
    assert result["title_flag"] in {"warn", "mismatch"}
    advisory = result["title_discrepancy"]
    assert advisory["kind"] == "same_language_discrepancy"
    assert advisory["reason"] == "record_title_in_cited_language"
    assert advisory["cited"]["language"] == "fr"
    assert advisory["records"][0]["language"] == "fr"


def test_short_cited_title_abstains_from_language_classification(monkeypatch):
    doi = f"{_DOI_PREFIX}.short-cited"
    result = _resolve_direct(
        monkeypatch,
        cited_title="A plan",
        record_title="A comprehensive study of regional bicycle helmet legislation",
        doi=doi,
    )

    assert result["status"] == "resolved", result
    assert result["identity"]["is_strong"] is True
    assert result["title_flag"] in {"warn", "mismatch"}
    advisory = result["title_discrepancy"]
    assert advisory["kind"] == "language_undetermined"
    assert advisory["reason"] == "language_uncertain"
    assert advisory["cited"]["language"] is None
    assert advisory["cited"]["candidate_language"] is None
    assert advisory["cited"]["confidence"] is None
    assert advisory["cited"]["runner_up_confidence"] is None
    assert advisory["cited"]["reason"] == "too_short"


@pytest.mark.parametrize(
    ("alias_title", "estimate_reason", "candidate", "confidence", "runner_up"),
    [
        ("A Study", "too_short", None, None, None),
        ("Information", "ambiguous", "fr", 0.429, 0.283),
        ("研究情報の国際比較", "no_signal", None, 0.0, 0.0),
    ],
    ids=("short", "ambiguous", "no-signal"),
)
def test_unknown_attested_record_title_prevents_probable_translation_claim(
    monkeypatch, alias_title, estimate_reason, candidate, confidence, runner_up,
):
    doi = f"{_DOI_PREFIX}.unknown-{estimate_reason}"
    result = _resolve_direct(
        monkeypatch,
        cited_title=_SPANISH_TITLE,
        record_title=_ENGLISH_TITLE,
        doi=doi,
        original_titles=[alias_title],
    )

    assert result["status"] == "resolved", result
    assert result["identity"]["is_strong"] is True
    assert result["title_flag"] in {"warn", "mismatch"}
    advisory = result["title_discrepancy"]
    assert advisory["kind"] == "language_undetermined"
    assert advisory["reason"] == "language_uncertain"
    assert advisory["cited"]["language"] == "es"
    assert [row["title"] for row in advisory["records"]] == [
        _ENGLISH_TITLE, alias_title,
    ]
    unknown_alias = advisory["records"][1]
    assert unknown_alias["language"] is None
    assert unknown_alias["candidate_language"] == candidate
    assert unknown_alias["reason"] == estimate_reason
    if confidence is None:
        assert unknown_alias["confidence"] is None
        assert unknown_alias["runner_up_confidence"] is None
    else:
        assert unknown_alias["confidence"] == pytest.approx(confidence, abs=0.001)
        assert unknown_alias["runner_up_confidence"] == pytest.approx(
            runner_up, abs=0.001,
        )
    assert unknown_alias["origin"] == "alias"
    assert unknown_alias["provider"] == "crossref"
    assert unknown_alias["provider_record_id"] == doi
    assert unknown_alias["source_field"] == "original-title[0]"
    assert result["matched_title_aliases"] == [{
        "title": alias_title,
        "provider": "crossref",
        "provider_record_id": doi,
        "identifier": {"scheme": "doi", "value": doi},
        "source_field": "original-title[0]",
    }]


def test_pubmed_article_language_does_not_replace_detected_title_languages(monkeypatch):
    doi = f"{_DOI_PREFIX}.article-language"
    cited = "A global investigation of bicycle protection legislation for urban cyclists"
    record = _ENGLISH_TITLE
    xml = _pubmed_xml(
        doi=doi,
        pmid=_PMID,
        article_title=record,
        vernacular_title=_GERMAN_TITLE,
        language="ger",
    )
    result = _resolve_direct(
        monkeypatch,
        cited_title=cited,
        record_title=record,
        doi=doi,
        pmid=_PMID,
        pubmed_xml=xml,
    )

    assert result["status"] == "resolved", result
    assert result["identity"]["is_strong"] is True
    assert result["title_flag"] in {"warn", "mismatch"}
    advisory = result["title_discrepancy"]
    assert advisory["kind"] == "same_language_discrepancy"
    assert advisory["cited"]["language"] == "en"
    record_languages = {
        row["title"]: row["language"] for row in advisory["records"]
    }
    assert record_languages == {_ENGLISH_TITLE: "en", _GERMAN_TITLE: "de"}
    assert "ger" not in record_languages.values()


def test_title_language_evidence_does_not_promote_a_search_candidate_to_identity(
    monkeypatch,
):
    doi = f"{_DOI_PREFIX}.weak-candidate"
    reference = _reference(_GERMAN_TITLE, doi=None)
    candidate = _crossref_message(doi, _ENGLISH_TITLE)
    _install_provider_http(
        monkeypatch,
        direct_messages={},
        search_items=[candidate],
    )

    result = service.resolve(reference)

    assert result["identity"]["is_strong"] is False
    adjudication = result.get("evidence_profile", {}).get(
        "bibliographic_adjudication", {},
    )
    assert adjudication.get("identity_status") not in {
        "identified", "identified_with_errors",
    }
    assert result.get("title_discrepancy") is None
