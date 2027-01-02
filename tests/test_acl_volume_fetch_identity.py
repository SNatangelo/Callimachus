# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The parsed ACL article route must not admit a volume index as its text."""

from __future__ import annotations

from pathlib import Path
import urllib.request

import pytest

from core.fetch import service as fetch_service
from core.fetch.storage import fetch_store
from core.parse.parse_manuscript import parse
from core.resolve.sources import document_identity_probe
from core.verify.identity_gate import bibliographic_identity_admitted


_TITLE = (
    "Evaluating evaluation metrics: A framework for analyzing NLG evaluation "
    "metrics using measurement theory"
)
_ARTICLE_URL = "https://aclanthology.org/2023.emnlp-main.676/"
_VOLUME_URL = "https://aclanthology.org/volumes/2023.emnlp-main/"
_RAW_ENTRY = (
    "Z. Xiao, S. Zhang, V. Lai, and Q. V. Liao, “Evaluating evaluation metrics: "
    "A framework for analyzing NLG evaluation metrics using measurement theory,” "
    "in Proceedings of the 2023 Conference on Empirical Methods in Natural "
    "Language Processing, 2023, pp. 10 967– 10 982. [Online]. Available: "
    "https://aclanthology.org/2023.emnlp-main. 676/"
)


def _parsed_reference(tmp_path: Path) -> dict:
    manuscript = tmp_path / "acl-manuscript.txt"
    manuscript.write_text(
        "A manuscript claim uses the target publication [1].\n\n"
        f"References\n[1] {_RAW_ENTRY}\n",
        encoding="utf-8",
    )
    parsed, _ = parse(str(manuscript), window=1, citations_mode="numeric")
    references = parsed.get("references") or []
    assert len(references) == 1
    return references[0]


def _fetch_fixture(
    monkeypatch, reference: dict, run_dir: Path, response: dict, resolve: dict,
) -> dict:
    calls = []

    def unexpected_http_request(*_args, **_kwargs):
        raise AssertionError("unexpected unmocked HTTP request")

    monkeypatch.setattr(urllib.request, "urlopen", unexpected_http_request)

    def fetch_url(url, accept="*/*", timeout=12, **kwargs):
        calls.append(url)
        assert url == reference["url"]
        return {
            "status": 200,
            "body": response["html"].encode("utf-8"),
            "content_type": "text/html; charset=utf-8",
            "url": response["final_url"],
        }

    monkeypatch.setattr(
        fetch_service._provider_registry,
        "candidate_items",
        lambda ref, **_kwargs: [
            {"method": "reference_url", "url": ref["url"], "kind": "landing"}
        ],
    )
    monkeypatch.setattr(fetch_service, "_fetch_url", fetch_url)
    result = fetch_service.fetch_fulltext(reference, str(run_dir), resolve)
    assert calls
    assert set(calls) == {reference["url"]}
    return result


def _gate_task(reference: dict, entry: dict, resolve: dict) -> dict:
    return {
        "source_tier": entry.get("tier"),
        "reference": reference,
        "source_identity_evidence": {
            "identity_status": entry.get("identity_status"),
            "match_signal": entry.get("match_signal"),
            "match_score": entry.get("match_score"),
            "resolve": resolve,
            "origin": entry.get("origin"),
            "mapping": entry.get("mapping"),
            "supplied_by": entry.get("supplied_by"),
            "supplied_via": entry.get("supplied_via"),
        },
    }


def test_real_parse_and_fetch_do_not_admit_acl_volume_page_as_article(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    reference = _parsed_reference(tmp_path)
    assert reference["title"] == _TITLE
    assert reference["url"] == _ARTICLE_URL
    assert reference["source_type"] == "article"
    resolve = {"status": "unverified", "fulltext_exists": "unknown"}

    volume_entries = "".join(
        f"<p>Different paper {index}: a separate study of unrelated methods, "
        "measurements, and results from another research group.</p>"
        for index in range(20)
    )
    volume_html = (
        "<html><head><title>2023 EMNLP volume index</title></head><body>"
        "<main><h1>2023 EMNLP volume index</h1>"
        f"{volume_entries}</main></body></html>"
    )
    wrong_run = tmp_path / "wrong-volume-run"
    _fetch_fixture(
        monkeypatch,
        reference,
        wrong_run,
        {"html": volume_html, "final_url": _VOLUME_URL},
        resolve,
    )
    wrong_entries = [
        entry for entry in fetch_store._sources.load_manifest(str(wrong_run)).get("entries", [])
        if entry.get("tier") == "fulltext"
    ]
    assert wrong_entries == []

    uncertain_paragraph = (
        "Z. Xiao, S. Zhang, V. Lai, and Q. V. Liao. In Proceedings of the 2023 "
        "Conference on Empirical Methods in Natural Language Processing, pages "
        "10 967 to 10 982. This evaluating framework measures metrics and "
        "measurement methods across several studies. "
    )
    uncertain_html = (
        "<html><head><title>Coastal ecology observations</title></head><body><article>"
        f"<p>{uncertain_paragraph * 30}</p>"
        f"<h2>Methods</h2><p>{uncertain_paragraph * 20}</p>"
        f"<h2>Results</h2><p>{uncertain_paragraph * 20}</p>"
        "</article></body></html>"
    )
    uncertain_run = tmp_path / "unconfirmed-article-run"
    uncertain = _fetch_fixture(
        monkeypatch,
        reference,
        uncertain_run,
        {"html": uncertain_html, "final_url": _ARTICLE_URL},
        resolve,
    )
    uncertain_entries = [
        entry for entry in fetch_store._sources.load_manifest(str(uncertain_run)).get("entries", [])
        if entry.get("tier") == "fulltext"
    ]
    assert uncertain.get("identity_status") == "exact_acl_id_confirmed"
    assert len(uncertain_entries) == 1
    uncertain_entry = uncertain_entries[0]
    assert uncertain_entry.get("match_signal") == "acl_id"
    assert uncertain_entry.get("match_score") == 1.0
    uncertain_text = (uncertain_run / "sources" / uncertain_entry["stored_as"]).read_text(encoding="utf-8")
    assert document_identity_probe(reference, uncertain_text, resolve).get("decision") == "inconclusive"
    assert bibliographic_identity_admitted(
        _gate_task(reference, uncertain_entry, resolve), uncertain_text,
    )

    article_paragraph = (
        "The paper evaluates language generation metrics using a controlled "
        "measurement framework. The analysis compares the properties of each "
        "metric and reports how its scores reflect human judgments. "
    )
    article_html = (
        "<html><head>"
        f'<meta name="citation_title" content="{_TITLE}">'
        '<meta name="citation_author" content="Z. Xiao">'
        '<meta name="citation_publication_date" content="2023">'
        f"<title>{_TITLE}</title></head><body><article>"
        f"<h1>{_TITLE}</h1><p>Z. Xiao, S. Zhang, V. Lai, and Q. V. Liao · 2023</p>"
        f"<h2>Abstract</h2><p>{article_paragraph * 8}</p>"
        f"<h2>Introduction</h2><p>{article_paragraph * 8}</p>"
        f"<h2>Methods</h2><p>{article_paragraph * 8}</p>"
        f"<h2>Results</h2><p>{article_paragraph * 8}</p>"
        "</article></body></html>"
    )
    correct_run = tmp_path / "correct-article-run"
    correct = _fetch_fixture(
        monkeypatch,
        reference,
        correct_run,
        {"html": article_html, "final_url": _ARTICLE_URL},
        resolve,
    )
    assert correct.get("status") == "stored"
    correct_entries = [
        entry for entry in fetch_store._sources.load_manifest(str(correct_run)).get("entries", [])
        if entry.get("tier") == "fulltext"
    ]
    assert len(correct_entries) == 1
    entry = correct_entries[0]
    assert entry.get("source_ref") == _ARTICLE_URL
    assert entry.get("identity_status") == "exact_acl_id_confirmed"
    assert entry.get("match_signal") == "acl_id"
    assert entry.get("match_score") == 1.0
    assert correct.get("corroborate_signal") == "acl_id"
    assert correct.get("corroborate_score") == 1.0
    assert correct.get("corroborate_branch") is not None
    source_text = (correct_run / "sources" / entry["stored_as"]).read_text(encoding="utf-8")
    probe = document_identity_probe(reference, source_text, resolve)
    assert probe.get("decision") == "confirmed"
    assert bibliographic_identity_admitted(_gate_task(reference, entry, resolve), source_text)



@pytest.mark.usefixtures("unknown_work")
def test_direct_acl_url_keeps_exact_identifier_fallback_after_route_change(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    reference = {
        "id": "ref-legacy-acl-route",
        "ref_number": 1,
        "raw_entry": (
            "Jane Doe and Bob Smith, A Distinctive ACL Article for Parser Testing. "
            "Proceedings of the 2018 Conference on Empirical Methods in Natural "
            "Language Processing. doi:10.18653/v1/P18-1001."
        ),
        "doi": "10.18653/v1/P18-1001",
        "url": "https://aclweb.org/anthology/P18-1001/",
        "title": "A Distinctive ACL Article for Parser Testing",
        "source_type": "article",
    }
    resolve = {"status": "unverified", "fulltext_exists": "unknown"}
    article_paragraph = (
        "This article presents a reproducible method and reports measurements from "
        "a controlled evaluation. The results compare the proposed method with "
        "previous approaches and discuss limitations. "
    )
    html = (
        "<html><head><title>A Distinctive ACL Article for Parser Testing</title>"
        "</head><body><article>"
        "<h1>A Distinctive ACL Article for Parser Testing</h1>"
        "<p>Jane Doe, Bob Smith · 2018</p>"
        f"<h2>Abstract</h2><p>{article_paragraph * 8}</p>"
        f"<h2>Introduction</h2><p>{article_paragraph * 8}</p>"
        f"<h2>Methods</h2><p>{article_paragraph * 8}</p>"
        f"<h2>Results</h2><p>{article_paragraph * 8}</p>"
        "</article></body></html>"
    )
    run_dir = tmp_path / "acl-route-variant-run"
    result = _fetch_fixture(
        monkeypatch,
        reference,
        run_dir,
        {"html": html, "final_url": "https://aclanthology.org/P18-1001.pdf"},
        resolve,
    )
    assert result.get("status") == "stored"
    entries = [
        entry for entry in fetch_store._sources.load_manifest(str(run_dir)).get("entries", [])
        if entry.get("tier") == "fulltext"
    ]
    assert len(entries) == 1
    entry = entries[0]
    assert entry.get("identity_status") == "exact_acl_id_confirmed"
    assert entry.get("match_signal") == "acl_id"
    source_text = (run_dir / "sources" / entry["stored_as"]).read_text(encoding="utf-8")
    assert document_identity_probe(reference, source_text, resolve).get("decision") == "confirmed"
    assert bibliographic_identity_admitted(_gate_task(reference, entry, resolve), source_text)

    hard_deny_variants = (
        {"retracted": True},
        {"status": "fabricated"},
        {"status": "identifier_mismatch"},
        {"fabrication_risk": "high"},
        {"identity_context_conflict": True},
    )
    for hard_deny in hard_deny_variants:
        conflicted_resolve = {**resolve, **hard_deny}
        assert not bibliographic_identity_admitted(
            _gate_task(reference, entry, conflicted_resolve), source_text,
        ), f"exact ACL receipt bypassed Resolve hard deny: {hard_deny}"



def test_titleless_article_receipt_is_not_promoted_from_token_overlap(tmp_path, monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    reference = {
        "id": "ref-titleless-acl-route",
        "ref_number": 1,
        "raw_entry": (
            "Z. Xiao, S. Zhang, V. Lai, and Q. V. Liao. 2023. Proceedings of the "
            "2023 Conference on Empirical Methods in Natural Language Processing. "
            "Pages 10967 10982."
        ),
        "url": "https://example.org/papers/weak-evidence",
        "title": None,
        "source_type": "article",
    }
    resolve = {"status": "unverified", "fulltext_exists": "unknown"}
    paragraph = (
        "Z. Xiao S. Zhang V. Lai Q. V. Liao 2023 proceedings conference empirical "
        "methods natural language processing pages 10967 10982. This article "
        "reports a method, evaluation, and results for a research study. "
    )
    html = f"<html><body><article><p>{paragraph * 45}</p></article></body></html>"
    run_dir = tmp_path / "titleless-article-run"
    result = _fetch_fixture(
        monkeypatch,
        reference,
        run_dir,
        {"html": html, "final_url": "https://example.org/papers/weak-evidence"},
        resolve,
    )
    assert result.get("status") == "stored"
    assert result.get("identity_status") == "cited_url_unconfirmed"
    entries = [
        entry for entry in fetch_store._sources.load_manifest(str(run_dir)).get("entries", [])
        if entry.get("tier") == "fulltext"
    ]
    assert len(entries) == 1
    entry = entries[0]
    assert entry.get("match_signal") == "tokens"
    assert entry.get("match_score", 0) >= 0.60
    source_text = (run_dir / "sources" / entry["stored_as"]).read_text(encoding="utf-8")
    probe = document_identity_probe(reference, source_text, resolve)
    assert probe.get("decision") == "inconclusive"
    assert not bibliographic_identity_admitted(_gate_task(reference, entry, resolve), source_text)
