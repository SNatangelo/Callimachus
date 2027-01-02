# tests/test_crossref_partial_results.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A missing candidate title is partial evidence, not a failed transport."""
import json

import pytest

from core.resolve import service
from core.resolve.providers import crossref_metadata
from core.resolve.providers._crossref import responses as crossref_responses


def _reference():
    return {
        "title": "A controlled experiment on learning from visual examples",
        "raw_entry": "Smith J. A controlled experiment on learning from visual examples. Learning Research 2021;27:49-58.",
        "year": 2021,
        "source_type": "article",
        "source_kind": "article_like",
    }


def _record():
    return {
        "DOI": "10.9999/supported-work",
        "title": [_reference()["title"]],
        "author": [{"family": "Smith"}],
        "published-print": {"date-parts": [[2021]]},
        "container-title": ["Learning Research"],
        "volume": "27", "page": "49-58", "type": "journal-article",
    }


def _respond(monkeypatch, payload):
    monkeypatch.setattr(service, "_get", lambda *_args, **_kwargs: (200, json.dumps(payload)))
    monkeypatch.setattr(service._rw, "is_retracted", lambda *_args: False)


@pytest.mark.parametrize("malformed", [{"DOI": "10.9999/unknown-work"}, {"title": []}, {"title": [""]}, None])
def test_partial_batch_evaluates_independently_supported_record(monkeypatch, malformed):
    _respond(monkeypatch, {"message": {"items": [_record(), malformed]}})
    result = crossref_metadata.discover(_reference())

    assert result["status"] == "resolved", result
    assert service._result_doi(result) == "10.9999/supported-work"
    assert result["identity_search"]["completion"] == "incomplete"
    assert "malformed" in result["reason"].lower()
    assert "unique" not in result["reason"].lower()


def test_all_invalid_records_are_inconclusive_and_not_negative_absence(monkeypatch):
    _respond(monkeypatch, {"message": {"items": [{"DOI": "10.9999/unknown-work"}]}})
    result = crossref_metadata.discover(_reference())

    assert result["status"] == "unresolved", result
    assert not service._result_doi(result)
    assert result["identity_search"]["completion"] == "incomplete"
    assert result["identity_search"]["outcome"] == "inconclusive"
    assert "malformed" in result["reason"].lower()
    assert not result["reason"].startswith("network:")


@pytest.mark.parametrize("payload", [{"message": {"items": {}}}, {"message": []}, [], {"unexpected": "shape"}])
def test_invalid_envelope_has_a_response_diagnostic(monkeypatch, payload):
    _respond(monkeypatch, payload)
    result = crossref_metadata.discover(_reference())

    assert result["status"] == "unresolved", result
    assert not service._result_doi(result)
    assert result["identity_search"]["completion"] == "incomplete"
    assert result["identity_search"]["outcome"] == "inconclusive"
    assert "malformed" in result["reason"].lower()
    assert not result["reason"].startswith("network:")


def test_non_success_status_does_not_replace_the_json_decode_exception(monkeypatch):
    original_loads = json.loads
    decoded_errors = []

    def capture_json_error(body):
        try:
            return original_loads(body)
        except (TypeError, ValueError) as exc:
            decoded_errors.append(exc)
            raise

    monkeypatch.setattr(crossref_responses.json, "loads", capture_json_error)
    with pytest.raises(json.JSONDecodeError) as raised:
        crossref_responses.read_search_envelope(
            "not-json", 503, "https://api.crossref.org/works?rows=5",
        )

    assert len(decoded_errors) == 1
    assert raised.value is decoded_errors[0]


def test_unknown_record_prevents_unique_same_work_correction(monkeypatch):
    ref = {
        "title": "Artificial intelligence-enabled electrocardiography for identification of patients with low ejection fraction: a pragmatic study",
        "raw_entry": "Attia ZI, Kapa S, Lopez-Jimenez F et al (2021) Artificial intelligence-enabled electrocardiography for identification of patients with low ejection fraction: a pragmatic study. Nat Med 27(1):49–58",
        "year": 2021, "source_type": "article", "source_kind": "article_like",
        "cited_coordinates": [
            {"kind": "container", "normalized_value": "Nat Med"},
            {"kind": "volume", "normalized_value": "27"},
            {"kind": "issue", "normalized_value": "1"},
            {"kind": "article_page_range", "normalized_value": "49-58"},
        ],
    }
    record = {
        "DOI": "10.9999/correction",
        "title": ["Artificial intelligence–enabled electrocardiograms for identification of patients with low ejection fraction: a pragmatic, randomized clinical trial"],
        "author": [{"family": name} for name in ("Yao", "Kapa", "Lopez-Jimenez", "Attia", "Friedman")],
        "published-print": {"date-parts": [[2021]]},
        "container-title": ["Nature Medicine"], "volume": "27", "issue": "5", "page": "815-819", "type": "journal-article",
    }
    _respond(monkeypatch, {"message": {"items": [record, {"DOI": "10.9999/unevaluated"}]}})
    result = crossref_metadata.discover(ref)

    assert result["status"] != "resolved", result
    assert not result.get("resolved_identifier")
    assert not service._result_doi(result)
    assert result["identity_search"]["completion"] == "incomplete"
    assert result["identity_search"]["outcome"] == "inconclusive"
