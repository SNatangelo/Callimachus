# tests/verify/claim_evidence/adapters/llm/test_typesafe.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
import json

import pytest

from core.verify.backends import typesafe as backend
from core.verify.claim_evidence.adapters.llm.typesafe import decode
from core.verify.claim_evidence.contracts.schema import ContractError


def _choice(confidence=0.9):
    return json.dumps({
        "model": "jev-1.13.0",
        "answers": {
            "decision": {
                "type": "choice",
                "choice": "true",
                "probabilities": {"true": 0.9, "false": 0.1},
                "confidence": confidence,
            }
        },
    })


JURY2_PAYLOAD = json.dumps({
    "claim": "Claim [4].", "citation_marker": "[4]",
    "passages": [{"id": "p1", "text": "A"}, {"id": "p2", "text": "B"}],
}).encode()


def _passages(first=(True, 0.9), second=(False, 0.85), ids=("p1", "p2")):
    def one(value, confidence):
        true = 0.9 if value else 0.1
        return {
            "type": "choice", "choice": "true" if value else "false",
            "probabilities": {"true": true, "false": round(1 - true, 10)},
            "confidence": confidence,
        }
    return json.dumps({
        "model": "jev-1.13.0",
        "answers": {ids[0]: one(*first), ids[1]: one(*second)},
    })


def test_jury2_choice_per_passage_is_probability_only_and_independent():
    result = decode("jury2", _passages(), JURY2_PAYLOAD, 0.8, "jev-1.13.0")

    assert [(p.id, p.fits_claim, p.reason, p.provider_confidence) for p in result.passages] == [
        ("p1", True, None, 0.9), ("p2", False, None, 0.85),
    ]
    assert result.provider_uncertain is False


def test_jury2_any_passage_below_the_minimum_makes_the_candidate_uncertain():
    result = decode(
        "jury2", _passages(second=(False, 0.7)), JURY2_PAYLOAD, 0.8, "jev-1.13.0",
    )

    assert result.provider_uncertain is True
    assert [p.provider_confidence for p in result.passages] == [0.9, 0.7]


def _three(*verdicts):
    answers = {}
    for index, (value, confidence) in enumerate(verdicts, start=1):
        true = 0.9 if value else 0.1
        answers[f"p{index}"] = {
            "type": "choice", "choice": "true" if value else "false",
            "probabilities": {"true": true, "false": round(1 - true, 10)},
            "confidence": confidence,
        }
    payload = json.dumps({
        "claim": "Claim [4].", "citation_marker": "[4]",
        "passages": [{"id": f"p{i}", "text": "T"} for i in (1, 2, 3)],
    }).encode()
    return json.dumps({"model": "jev-1.13.0", "answers": answers}), payload


def test_jury2_confident_false_wins_over_another_passage_below_the_minimum():
    body, payload = _three((True, 0.95), (False, 0.99), (True, 0.40))

    result = decode("jury2", body, payload, 0.8, "jev-1.13.0")

    assert result.provider_uncertain is False
    assert [(p.id, p.fits_claim) for p in result.passages] == [
        ("p1", True), ("p2", False), ("p3", True),
    ]


def test_jury2_false_below_the_minimum_stays_uncertain_even_with_other_confident_passages():
    body, payload = _three((True, 0.95), (False, 0.50), (True, 0.99))

    assert decode("jury2", body, payload, 0.8, "jev-1.13.0").provider_uncertain is True


@pytest.mark.parametrize("answers", [
    lambda body: body["answers"].pop("p2"),
    lambda body: body["answers"].update(p3=body["answers"]["p1"]),
    lambda body: body["answers"].update(decision=body["answers"].pop("p2")),
    lambda body: body["answers"]["p1"].update(choice="false"),
])
def test_jury2_answer_set_and_choice_shape_are_exact(answers):
    body = json.loads(_passages())
    answers(body)

    with pytest.raises(ContractError):
        decode("jury2", json.dumps(body), JURY2_PAYLOAD, 0.8, "jev-1.13.0")


def test_backend_builds_one_choice_question_per_jury2_passage(monkeypatch):
    sent = {}
    monkeypatch.setattr(backend, "credential_value", lambda _: "secret")
    monkeypatch.setattr(
        backend,
        "get_json_post",
        lambda: lambda url, body, headers, timeout: sent.update(body=body)
        or {"model": "jev-1.13.0", "answers": {}},
    )
    backend._call("system", JURY2_PAYLOAD.decode(), "jev-1.13.0", None)

    questions = sent["body"]["questions"]
    assert set(questions) == {"p1", "p2"}
    assert all(q["type"] == "choice" for q in questions.values())
    assert "passage p2" in questions["p2"]["instructions"]


def test_jury1_requests_are_refused_by_the_decoder_and_the_backend(monkeypatch):
    payload = json.dumps({
        "source_spans": [{"span_id": "a", "text": "A"}],
    }).encode()
    with pytest.raises(ContractError) as caught:
        decode("explanation_evidence", _choice(), payload, 0.8, "jev-1.13.0")
    assert caught.value.code == "response_fields_invalid"
    monkeypatch.setattr(backend, "credential_value", lambda _: "secret")
    with pytest.raises(backend.ConfigError, match="Jury2 pertinence"):
        backend._call("system", payload.decode(), "jev-1.13.0", None)


def test_backend_uses_pinned_systemone_wire_contract(monkeypatch):
    sent = {}
    monkeypatch.setattr(backend, "credential_value", lambda _: "secret")
    monkeypatch.setattr(backend, "llm_timeout", lambda: 17)
    monkeypatch.setattr(
        backend,
        "get_json_post",
        lambda: lambda url, body, headers, timeout: sent.update(
            url=url, body=body, headers=headers, timeout=timeout
        ) or {"model": "jev-1.13.0", "answers": {}},
    )
    payload = {"claim": "C", "citation_marker": "[1]",
               "passages": [{"id": "p1", "text": "T"}]}
    result = json.loads(
        backend._call("state", json.dumps(payload), "jev-1.13.0", None)
    )
    assert result == {"model": "jev-1.13.0", "answers": {}}
    assert sent["url"] == "https://api.typesafe.ai/v1/systemone"
    assert sent["body"]["state"] == payload
    assert set(sent["body"]["questions"]["p1"]) == {
        "type", "instructions", "criteria",
    }


def _code(raw, payload=b"{}", stage="jury2", model="jev-1.13.0"):
    with pytest.raises(ContractError) as caught:
        decode(stage, raw, payload, 0.8, model)
    return caught.value.code


def test_not_json_reply_carries_the_json_protocol_code():
    assert _code("not json at all") == "json_object_missing"


def test_response_shape_errors_carry_response_fields_invalid_not_contract_invalid():
    wrong_model = _code(_choice(), model="other-model")
    bad_choice = json.loads(_choice())
    bad_choice["answers"]["decision"]["choice"] = "yes"
    assert wrong_model == "response_fields_invalid"
    assert _code(json.dumps(bad_choice)) == "response_fields_invalid"
    assert _code(json.dumps([1])) == "response_fields_invalid"
    assert _code(json.dumps({"model": "jev-1.13.0"})) == "response_fields_invalid"


def test_own_request_payload_failure_keeps_contract_invalid():
    assert _code(_choice(), payload=b"\xff", stage="jury2") == "contract_invalid"
