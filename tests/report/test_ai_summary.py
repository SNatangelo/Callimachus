# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from contextlib import redirect_stdout
import copy
import hashlib
from io import StringIO
import json
from pathlib import Path
import sys
from unittest import mock

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.infra.integrity import signing
from core.report.ai_summary import config as summary_config
from core.report.ai_summary import embedded, engine
from core.report.ai_summary import publish as summary_publish
from core.report.publication import POINTER_NAME, current as current_publication
from core.verify.backends.errors import BackendError, TransientError


def test_summary_configuration_is_strict_frozen_and_defaults_disabled(tmp_path, monkeypatch):
    assert summary_config.summary_config_from_environment({}) == summary_config.DEFAULT_CONFIG
    enabled = {
        "enabled": True,
        "backend": "codex_cli",
        "model": "fixture-model",
        "language": "en",
    }
    assert summary_config.summary_config_from_environment({
        summary_config.ENV_CONFIG: json.dumps(enabled),
    }) == enabled
    with pytest.raises(summary_config.SummaryConfigError, match="duplicate"):
        summary_config.summary_config_from_environment({
            summary_config.ENV_CONFIG:
                '{"enabled":false,"backend":null,"model":null,"language":"it","enabled":true}',
        })

    run = tmp_path / "run"
    run.mkdir()
    summary_config.write_run_summary_config(run, enabled)
    monkeypatch.setenv(summary_config.ENV_CONFIG, json.dumps(summary_config.DEFAULT_CONFIG))
    assert summary_config.load_run_summary_config(run) == enabled
    with pytest.raises(summary_config.SummaryConfigError, match="already frozen"):
        summary_config.write_run_summary_config(run, summary_config.DEFAULT_CONFIG)


def test_disabled_summary_never_calls_provider(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    summary_config.write_run_summary_config(run, summary_config.DEFAULT_CONFIG)
    monkeypatch.setattr(engine, "_call_provider", lambda *args: pytest.fail("provider called"))
    assert summary_publish.generate_summary(run) is None


def test_summary_cli_retries_with_only_requested_language(tmp_path, monkeypatch, capsys):
    from core.app import run as app_run
    from core.report import ai_summary

    run = tmp_path / "run"
    run.mkdir()
    frozen = {
        "enabled": True,
        "backend": "codex_cli",
        "model": "frozen-model",
        "language": "it",
    }
    captured = {}
    monkeypatch.setattr(ai_summary, "load_run_summary_config", lambda _run: dict(frozen))

    def generate(_run, *, config, regenerate):
        captured.update(config=config, regenerate=regenerate)
        return {"summary": {}, "metadata": {}, "html_path": "report.html"}

    monkeypatch.setattr(ai_summary, "generate_summary", generate)
    with mock.patch.object(sys, "argv", [
        "run.py", "--run", str(run), "--ai-summary", "--ai-summary-regenerate",
        "--ai-summary-language", "en",
    ]):
        with pytest.raises(SystemExit) as exit_info:
            app_run._main()
    assert exit_info.value.code == 0
    assert captured == {
        "config": {**frozen, "language": "en"},
        "regenerate": True,
    }
    assert "AI summary ready" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("message", "expected", "error_type"),
    [
        (
            "API Error: Can't reach API server...DNS (ENOTFOUND) credential=private-summary-secret",
            "ENOTFOUND",
            BackendError,
        ),
        ("provider returned an unavailable response private-summary-secret", None, BackendError),
        (
            "FileNotFoundError: local module file missing sentinel",
            None,
            BackendError,
        ),
        (
            "ModuleNotFoundError: optional local module missing sentinel",
            None,
            TransientError,
        ),
    ],
)
def test_call_provider_sanitizes_transport_failures(monkeypatch, message, expected, error_type):
    from core.verify.backends import transport

    calls = []
    monkeypatch.setattr(
        engine,
        "_provider_secret",
        lambda *_args: "private-summary-secret",
    )

    def fail_provider(*_args, **_kwargs):
        calls.append("called")
        raise error_type(message, backend="codex_cli")

    monkeypatch.setattr(transport, "call_registered_provider", fail_provider)
    with pytest.raises(engine.SummaryGenerationError) as raised:
        engine._call_provider({"suggested_words": [50]}, "codex_cli", "fixture", "en")

    rendered = str(raised.value)
    assert calls == ["called"]
    assert "private-summary-secret" not in rendered
    if expected is None:
        assert f"call failed ({error_type.__name__})" in rendered
        assert "ENOTFOUND" not in rendered
    else:
        assert "ENOTFOUND" in rendered
        assert "call failed" not in rendered


def test_call_provider_failure_names_class_and_http_status_only(monkeypatch):
    from core.verify.backends import transport
    from core.verify.backends.errors import BackendError

    monkeypatch.setattr(
        engine,
        "_provider_secret",
        lambda *_args: "private-summary-secret",
    )

    def reject(*_args, **_kwargs):
        raise BackendError(
            "HTTP Error 400: Bad Request private-summary-secret", backend="deepseek",
        )

    monkeypatch.setattr(transport, "call_registered_provider", reject)
    with pytest.raises(engine.SummaryGenerationError) as raised:
        engine._call_provider({"suggested_words": [50]}, "deepseek", "fixture", "en")

    rendered = str(raised.value)
    assert rendered == "the selected summary provider call failed (BackendError, HTTP 400)"


def test_summary_refuses_incomplete_or_pending_publication_before_provider(
    tmp_path, monkeypatch,
):
    from core.infra.db.repository import RunRepository
    from core.report import publication

    run_path = tmp_path / "run"
    run_path.mkdir()
    run = Path(_build_run_with_html(run_path))
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en",
    })
    calls = []
    monkeypatch.setattr(engine, "_call_provider", lambda *_args: calls.append("called"))

    repo = RunRepository.open(str(run))
    try:
        repo.update_run_phase("report")
        repo.update_run_status("active")
    finally:
        repo.close()
    with pytest.raises(engine.SummaryGenerationError, match="completed run"):
        summary_publish.generate_summary(run)
    assert calls == []

    repo = RunRepository.open(str(run))
    try:
        repo.update_run_phase("done")
        repo.update_run_status("completed")
    finally:
        repo.close()
    current = publication.current
    settled = current(str(run), capture_files=True)
    monkeypatch.setattr(
        publication,
        "current",
        lambda *_args, **_kwargs: {**settled, "pending": True},
    )
    with pytest.raises(engine.SummaryGenerationError, match="not settled"):
        summary_publish.generate_summary(run)
    assert calls == []


def test_summary_credential_resolution_ignores_unrelated_verify_policy(monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_VERIFY_BACKENDS", "invalid-unrelated-backend")
    monkeypatch.setenv("CITATION_VERIFIER_VERIFY_CONTEXT_MODE", "invalid-unrelated-mode")
    assert engine._provider_secret("codex_cli", "fixture-model") is None


def test_config_rejects_sha_downgrade_when_key_is_present(tmp_path, monkeypatch):
    monkeypatch.setattr(signing, "key_present", lambda: True)
    monkeypatch.setattr(
        signing,
        "sign",
        lambda value: {"alg": "sha256", "sig": hashlib.sha256(value).hexdigest()},
    )
    run = tmp_path / "run"
    run.mkdir()
    summary_config.write_run_summary_config(run, summary_config.DEFAULT_CONFIG)
    with pytest.raises(summary_config.SummaryConfigError, match="seal"):
        summary_config.load_run_summary_config(run)


def _build_run_with_html(run: Path, *, manuscript_text: str | None = None) -> str:
    from core.infra.db.repository import RunRepository
    from core.report.human import cli as html_cli
    from tests.test_run_report import TestVerifyRunGate

    fixture = TestVerifyRunGate()
    if manuscript_text is None:
        fixture._build_run(str(run), with_verdict=True)
    else:
        fixture._build_claim_evidence_run(str(run), [{
            "claim_id": "c1", "ref_id": "r1",
            "source_text": "The sky appears blue because of Rayleigh scattering.",
            "outcome": "supports", "pair_status": "accepted",
            "terminal_outcome": "supports", "terminal_cause": "jury2_accepted",
            "terminal_resolution": "jury2_accepted", "terminal_assurance": "passed",
            "evidence": ["blue because of Rayleigh scattering"],
            "grounded": [{"span_id": "span-1", "text": "blue because of Rayleigh scattering"}],
        }])
    repo = RunRepository.open(str(run))
    try:
        if manuscript_text is not None:
            parse = repo.parse_payload()
            repo.replace_parse_payload(
                manuscript_text=manuscript_text,
                claims=parse["claims"],
                references=parse["references"],
                citations=parse["citations"],
            )
        repo.update_run_settings({"references_only": False})
        repo.update_run_phase("done")
        repo.update_run_status("completed")
    finally:
        repo.close()
    fixture._write_report(str(run), sign=True)
    with mock.patch.object(sys, "argv", ["report-html", "--run", str(run)]), redirect_stdout(StringIO()):
        assert html_cli.main() == 0
    return str(run)


def test_each_summary_makes_one_new_report_and_leaves_the_results_and_earlier_reports_alone(
    tmp_path, monkeypatch,
):
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection
    from core.verify.backends import _chat_transport, transport

    run_path = tmp_path / "run"
    run_path.mkdir()
    manuscript_text = (
        "The sky appears blue because of Rayleigh scattering [1].\n\n"
        "UNCITED_CONTEXT: The paper's broader discussion compares observations with a "
        "meteorological explanation and uses the source as context for its argument."
    )
    run = Path(_build_run_with_html(run_path, manuscript_text=manuscript_text))
    projection = build_human_report_projection(load_run_projection(str(run))).as_dict()
    ref_id = projection["sources"][0]["reference"]["id"]
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en",
    })
    canonical_html = (run / "report.html").read_bytes()
    canonical_markdown = (run / "report.md").read_bytes()
    database = run / "run.sqlite"
    database_before = database.read_bytes()
    monkeypatch.setattr(
        engine,
        "_provider_secret",
        lambda *_args: None,
    )
    calls = []
    packets = []

    def fake_provider(backend, system, user, model, secret, **kwargs):
        calls.append((backend, model, secret, kwargs["max_tokens"]))
        packet = json.loads(user.split("INPUT_JSON:\n", 1)[1])
        packets.append(packet)
        assert packet["language"] == "en"
        _chat_transport._emit_raw_attempt({"outcome": "response", "provider": backend})
        return json.dumps({
            "language": "en",
            "observations": [{
                "text": "The recorded source finding is summarized.",
                "evidence": [{"kind": "source", "ref_id": ref_id}],
            }],
        })

    monkeypatch.setattr(transport, "call_registered_provider", fake_provider)
    _chat_transport.configure_debug_trace(str(run), True)
    try:
        first = summary_publish.generate_summary(run)
        second = summary_publish.generate_summary(run, regenerate=True)
    finally:
        _chat_transport.configure_debug_trace(None, False)

    assert len(calls) == 2
    assert calls[0][0:3] == ("codex_cli", "fixture-model", None)
    assert calls[0][3] >= 2048
    assert len(packets) == 2
    assert (run / "report.md").read_bytes() == canonical_markdown
    from core.report.ai_summary.packet import drop_work_logs
    from core.report.human.redaction import prune_pair_transport

    expected_projection = copy.deepcopy(projection)
    for pair in expected_projection["pairs"]:
        prune_pair_transport(pair)
    drop_work_logs(expected_projection)
    expected_report = embedded._canonical_json(expected_projection).decode("utf-8")
    assert {"configuration", "diagnostics"}.issubset(projection)
    for packet in packets:
        assert packet["manuscript_text"] == manuscript_text
        assert "UNCITED_CONTEXT" in packet["manuscript_text"]
        assert packet["report_text"] == expected_report
        assert packet["report_format"] == "callimachus-human-report-projection-json.v1"
        sent_report = json.loads(packet["report_text"])
        assert sent_report == expected_projection
        assert sent_report["configuration"] == projection["configuration"]
        assert sent_report["diagnostics"] == projection["diagnostics"]
        assert packet["manuscript_text_sha256"] == hashlib.sha256(manuscript_text.encode("utf-8")).hexdigest()
        assert packet["report_text_sha256"] == hashlib.sha256(expected_report.encode("utf-8")).hexdigest()
        assert packet["schema"] == "callimachus.ai-summary-input.v2"
    assert database.read_bytes() == database_before
    assert (run / "report.html").read_bytes() == canonical_html
    pages = [Path(item["html_path"]) for item in (first, second)]
    assert len({*pages, run / "report.html"}) == 3  # earlier reports are kept
    assert current_publication(str(run))["directory"] == str(pages[1].parent)
    for page, item in zip(pages, (first, second)):
        assert embedded.page_summary(page.read_text("utf-8")) == (item["summary"], item["metadata"])
        assert page.with_name("report.md").read_bytes() == canonical_markdown
        assert sorted(path.name for path in page.parent.glob("*.html")) == ["report.html"]
    assert not (run / "ai-summary").exists()
    assert summary_publish.generate_summary(run)["metadata"] == second["metadata"]
    assert len(calls) == 2  # the current report already has a summary


def test_a_changed_summary_does_not_pass_the_check_of_its_report(tmp_path, monkeypatch):
    from core.report.human import sealing

    run, made = _run_with_summary(tmp_path, monkeypatch, signed=False)
    assert sealing.verify_html_artifact(str(run), require_signature=False)[0]["ok"]
    path = Path(made["html_path"])
    page = path.read_text("utf-8")
    changed = page.replace("The recorded source finding is summarized.",
                           "The recorded source finding was rewritten.")
    assert changed != page
    path.write_text(changed, encoding="utf-8", newline="")
    result, artifact = sealing.verify_html_artifact(str(run), require_signature=False)
    assert not result["ok"] and artifact is None


def _inflated_inputs(run: Path, inflate) -> dict:
    """The inputs of a summary for a report whose projection ``inflate`` enlarged."""
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection

    projection = load_run_projection(str(run))
    value = build_human_report_projection(projection).as_dict()
    inflate(value)

    class Inflated:
        def as_dict(self):
            return copy.deepcopy(value)

    return embedded.summary_inputs(projection, Inflated(), (run / "report.md").read_bytes())


def test_summary_report_text_omits_verifier_transport_payloads(tmp_path):
    from core.report.ai_summary import packet as packet_module
    from core.report.ai_summary.packet import MAX_PACKET_BYTES

    run_path = tmp_path / "run"
    run_path.mkdir()
    run = Path(_build_run_with_html(
        run_path, manuscript_text="The sky appears blue because of Rayleigh scattering [1].",
    ))
    spans = [{"span_id": f"s{index}", "text": "passage " * 2_000} for index in range(80)]

    def inflate_transport(value):
        pair = value["pairs"][0]
        pair["logical_requests"] = [{"request_id": "q1", "payload": {"source_spans": spans}}]
        pair["candidate_events"] = [{"payload": {"source_spans": spans[:1]}}]
        value["sources"][0]["resolve"] = {
            "status": "verified", "attempts": [{"note": "lookup " * 200_000}],
        }
        value["sources"][0]["fetch_attempts"] = [{"note": "download"}]

    snapshot = _inflated_inputs(run, inflate_transport)
    assert len(embedded._canonical_json(snapshot["projection"])) > MAX_PACKET_BYTES
    assert "source_spans" in embedded._canonical_json(snapshot["projection"]).decode("utf-8")
    packet, digest = embedded.summary_packet(snapshot, "en")
    assert len(embedded._canonical_json(packet)) <= MAX_PACKET_BYTES
    assert "source_spans" not in packet["report_text"]
    sent, full = json.loads(packet["report_text"]), snapshot["projection"]
    for key in packet_module._PAIR_LOGS:
        assert key not in sent["pairs"][0]
    assert sent["pairs"][0]["decision"] == full["pairs"][0]["decision"]
    assert sent["pairs"][0]["verification"] == full["pairs"][0]["verification"]
    assert "attempts" not in sent["sources"][0]["resolve"]
    assert "fetch_attempts" not in sent["sources"][0]
    assert sent["sources"][0]["resolve"]["status"] == full["sources"][0]["resolve"]["status"]
    assert snapshot["results_sha256"] == hashlib.sha256(
        embedded._canonical_json(snapshot["projection"])
    ).hexdigest()
    assert digest == hashlib.sha256(embedded._canonical_json(packet)).hexdigest()


def test_summary_still_fails_closed_when_retained_projection_is_oversized(tmp_path):
    run_path = tmp_path / "run"
    run_path.mkdir()
    run = Path(_build_run_with_html(
        run_path, manuscript_text="The sky appears blue because of Rayleigh scattering [1].",
    ))

    def inflate_retained(value):
        value["diagnostics"] = {"retained_notes": ["note " * 2_000] * 220}

    snapshot = _inflated_inputs(run, inflate_retained)
    with pytest.raises(engine.SummaryGenerationError, match="complete-input limit"):
        embedded.summary_packet(snapshot, "en")


def test_summary_refuses_changed_persisted_manuscript_binding(tmp_path, monkeypatch):
    from core.report import io

    run_path = tmp_path / "run"
    run_path.mkdir()
    run = Path(_build_run_with_html(run_path))
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en",
    })
    baseline = summary_publish._finished_report(run)
    expected_digest = hashlib.sha256(baseline["manuscript_text"].encode("utf-8")).hexdigest()
    assert baseline["binding"]["manuscript_text_sha256"] == expected_digest
    load = io.load_run_projection

    def answer(*_args):
        # The persisted manuscript changes while the model is answering.
        def changed(root):
            projection = load(root)
            projection["manuscript_text"] += " Updated persisted manuscript context."
            return projection

        monkeypatch.setattr(io, "load_run_projection", changed)
        return {"language": "en", "observations": []}

    monkeypatch.setattr(engine, "_call_provider", answer)

    with pytest.raises(engine.SummaryGenerationError, match="canonical report changed during summary generation"):
        summary_publish.generate_summary(run)

    assert not (run / POINTER_NAME).exists()


def test_summary_retries_syntax_invalid_json_once_and_preserves_frozen_inputs(
    tmp_path, monkeypatch, capsys,
):
    from core.verify.backends import transport

    run_path = tmp_path / "run"
    run_path.mkdir()
    run = Path(_build_run_with_html(run_path))
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en",
    })
    database = run / "run.sqlite"
    database_before = database.read_bytes()
    canonical_html = (run / "report.html").read_bytes()
    credential_calls = []
    secret = "fixture-summary-secret"

    def resolve_secret(backend, model):
        credential_calls.append((backend, model))
        return secret

    monkeypatch.setattr(engine, "_provider_secret", resolve_secret)
    calls = []

    def fake_provider(backend, system, user, model, selected_secret, **kwargs):
        packet_text = user.split("INPUT_JSON:\n", 1)[1]
        packet = json.loads(packet_text)
        calls.append({
            "backend": backend, "system": system, "user": user,
            "packet_text": packet_text, "packet": packet, "model": model,
            "secret": selected_secret, "kwargs": dict(kwargs),
        })
        if len(calls) == 1:
            return "this response is not JSON"
        return json.dumps({
            "language": packet["language"],
            "observations": [{
                "text": "The recorded source finding is summarized.",
                "evidence": [{"kind": "source", "ref_id": packet["sources"][0]["ref_id"]}],
            }],
        })

    monkeypatch.setattr(transport, "call_registered_provider", fake_provider)

    generated = summary_publish.generate_summary(run)

    assert current_publication(str(run))["directory"] == str(Path(generated["html_path"]).parent)
    assert database.read_bytes() == database_before
    assert (run / "report.html").read_bytes() == canonical_html
    assert len(calls) == 2
    assert credential_calls == [("codex_cli", "fixture-model")]
    first, second = calls
    assert first["packet_text"] == second["packet_text"]
    assert first["packet"] == second["packet"]
    assert first["packet"]["language"] == second["packet"]["language"] == "en"
    for key in ("backend", "system", "model", "secret", "kwargs"):
        assert first[key] == second[key]
    assert "this response is not JSON" not in second["user"]
    assert "valid JSON object" in second["user"]
    assert "retrying optional summary once" in capsys.readouterr().err


def test_summary_stops_after_second_invalid_json_and_keeps_the_previous_report(
    tmp_path, monkeypatch, capsys,
):
    from core.verify.backends import transport

    run_path = tmp_path / "run"
    run_path.mkdir()
    run = Path(_build_run_with_html(run_path))
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en",
    })
    monkeypatch.setattr(engine, "_provider_secret", lambda *_args: None)
    calls = []

    def fake_provider(_backend, _system, user, _model, _secret, **_kwargs):
        packet = json.loads(user.split("INPUT_JSON:\n", 1)[1])
        calls.append(user)
        if len(calls) == 1:
            return json.dumps({
                "language": packet["language"],
                "observations": [{
                    "text": "The first revision remains available.",
                    "evidence": [{"kind": "source", "ref_id": packet["sources"][0]["ref_id"]}],
                }],
            })
        return f"invalid response {len(calls)}"

    monkeypatch.setattr(transport, "call_registered_provider", fake_provider)
    first = summary_publish.generate_summary(run)
    pointer = (run / POINTER_NAME).read_bytes()
    page = Path(first["html_path"]).read_bytes()

    with pytest.raises(engine.SummaryGenerationError, match="summary validation"):
        summary_publish.generate_summary(run, regenerate=True)

    assert len(calls) == 3
    assert calls[1].split("INPUT_JSON:\n", 1)[1] == calls[2].split("INPUT_JSON:\n", 1)[1]
    assert "invalid response 2" not in calls[2]
    assert "invalid response 3" not in calls[2]
    assert (run / POINTER_NAME).read_bytes() == pointer
    assert Path(first["html_path"]).read_bytes() == page
    assert [path.name for path in Path(first["html_path"]).parent.parent.iterdir()] == [
        Path(first["html_path"]).parent.name]
    assert capsys.readouterr().err.count("retrying optional summary once") == 1


@pytest.mark.parametrize(
    "response",
    [
        pytest.param("{}", id="schema"),
        pytest.param(
            '{"language":"en","language":"en","observations":[]}',
            id="duplicate-key",
        ),
        pytest.param('{"language":"en","observations":[],"value":NaN}', id="non-finite"),
        pytest.param("x" * (engine._MAX_RESPONSE_BYTES + 1), id="oversized"),
        pytest.param(None, id="non-text"),
    ],
)
def test_call_provider_does_not_retry_non_syntax_validation_failures(
    monkeypatch, response,
):
    from core.verify.backends import transport

    calls = []
    monkeypatch.setattr(
        engine,
        "_provider_secret",
        lambda *_args: "fixture-secret",
    )

    def fake_provider(*_args, **_kwargs):
        calls.append("called")
        return response

    monkeypatch.setattr(transport, "call_registered_provider", fake_provider)
    packet = {
        "language": "en", "suggested_words": [50],
        "claims": [], "sources": [], "pairs": [],
    }
    with pytest.raises(engine.SummaryGenerationError):
        engine._call_provider(packet, "codex_cli", "fixture-model", "en")
    assert calls == ["called"]


@pytest.mark.parametrize("answers", [["s1", "s1"], ["missing"]], ids=["repeated", "unknown"])
@pytest.mark.parametrize("corrected", [True, False])
def test_call_provider_asks_once_more_after_a_wrong_evidence_reference(
    monkeypatch, capsys, answers, corrected,
):
    from core.verify.backends import transport

    monkeypatch.setattr(engine, "_provider_secret", lambda *_args: "fixture-secret")
    prompts = []

    def fake_provider(_backend, _system, user, *_args, **_kwargs):
        prompts.append(user)
        refs = ["s1"] if corrected and len(prompts) == 2 else answers
        return json.dumps({"language": "en", "observations": [{
            "text": "ok", "evidence": [{"kind": "source", "ref_id": ref} for ref in refs],
        }]})

    monkeypatch.setattr(transport, "call_registered_provider", fake_provider)
    packet = {
        "language": "en", "suggested_words": [50], "claims": [],
        "sources": [{"ref_id": "s1"}], "pairs": [],
        "overview": {"assessment": {"state": "yellow"}},
    }
    if corrected:
        summary = engine._call_provider(packet, "codex_cli", "fixture-model", "en")
        assert summary["observations"][0]["evidence"] == [{"kind": "source", "ref_id": "s1"}]
    else:
        with pytest.raises(engine.SummaryGenerationError, match="mismatched evidence reference"):
            engine._call_provider(packet, "codex_cli", "fixture-model", "en")
    assert len(prompts) == 2
    assert "REFERENCE_REMINDER" not in prompts[0] and "REFERENCE_REMINDER" in prompts[1]
    assert "Invalid evidence reference; retrying optional summary once" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        pytest.param(
            json.dumps({"language": "en", "observations": [{
                "text": " ".join(["word"] * 251),
                "evidence": [{"kind": "source", "ref_id": "s1"}],
            }]}),
            "AI summary observations exceed the 250-word total limit",
            id="word-limit",
        ),
        pytest.param(
            json.dumps({"language": "en", "observations": [{
                "text": "ok", "evidence": [{"kind": "source", "ref_id": "missing"}],
            }]}),
            "unknown, duplicate or mismatched evidence reference",
            id="reference",
        ),
    ],
)
def test_call_provider_failure_reports_specific_validation_reason(
    monkeypatch, response, expected,
):
    from core.verify.backends import transport

    monkeypatch.setattr(engine, "_provider_secret", lambda *_args: "fixture-secret")
    monkeypatch.setattr(transport, "call_registered_provider", lambda *_a, **_k: response)
    packet = {
        "language": "en", "suggested_words": [50], "claims": [],
        "sources": [{"ref_id": "s1"}], "pairs": [],
    }
    with pytest.raises(engine.SummaryGenerationError) as raised:
        engine._call_provider(packet, "codex_cli", "fixture-model", "en")
    message = str(raised.value)
    assert message.startswith("provider output failed summary validation: ")
    assert expected in message


def test_call_provider_generic_validation_exception_exposes_only_type_name(monkeypatch):
    from core.verify.backends import transport
    from core.report.ai_summary import packet as summary_packet

    monkeypatch.setattr(engine, "_provider_secret", lambda *_args: "fixture-secret")
    monkeypatch.setattr(transport, "call_registered_provider", lambda *_a, **_k: "{}")

    def explode(_raw, _packet):
        raise KeyError("private-provider-detail /secret/path")

    monkeypatch.setattr(summary_packet, "validate_summary_output", explode)
    packet = {"language": "en", "suggested_words": [50], "claims": [], "sources": [], "pairs": []}
    with pytest.raises(engine.SummaryGenerationError) as raised:
        engine._call_provider(packet, "codex_cli", "fixture-model", "en")
    assert str(raised.value) == "provider output failed summary validation: KeyError"


@pytest.mark.parametrize("stage", ["write_html_report", "stage_manifest", "stage_pointer"])
@pytest.mark.parametrize("with_previous", [False, True])
def test_a_new_report_that_cannot_be_written_leaves_the_current_one(
    tmp_path, monkeypatch, stage, with_previous,
):
    from core.report import publication
    from core.report.human import sealing

    run, first = _run_with_summary(tmp_path, monkeypatch, generate=with_previous)
    before = current_publication(str(run))["directory"]
    folders = _revision_folders(run)
    owner = sealing if stage == "write_html_report" else publication
    real = getattr(owner, stage)

    failed = []

    def fail_after(*args, **kwargs):
        real(*args, **kwargs)
        if not failed:  # undoing uses the same function
            failed.append(stage)
            raise OSError("injected publication failure")

    with monkeypatch.context() as broken:
        broken.setattr(owner, stage, fail_after)
        with pytest.raises(engine.SummaryGenerationError, match="could not be written"):
            summary_publish.generate_summary(run, regenerate=True)
    assert current_publication(str(run))["directory"] == before
    assert _revision_folders(run) == folders
    if with_previous:
        assert summary_publish.generate_summary(run)["metadata"] == first["metadata"]


def _revision_folders(run: Path) -> set[Path]:
    return {path.parent for path in run.rglob("report.html") if path.parent != run}


@pytest.mark.parametrize(
    ("language", "schema_sentence"),
    [
        ("it", 'Restituisci esattamente questo schema JSON: {"language":"it","observations":'),
        ("en", 'Return exactly this JSON shape: {"language":"en","observations":'),
    ],
)
def test_summary_prompts_carry_glossary_and_unchanged_json_schema(language, schema_sentence):
    from core.report.ai_summary.prompts import summary_prompts

    system, request = summary_prompts(language)

    assert "Callimachus" in system
    for key in ("contested", "non_decidable", "confirmed_by_user_source", "jury2_passed",
                "pertinence_unchecked", "pertinence_uncertain"):
        assert key in request
    assert schema_sentence in request
    assert "span_id" in request and "INPUT_JSON" not in request
    # Jury2 checks passage relevance; it never re-judges the verdict.
    if language == "it":
        assert "non pertinente" in request and "Proposta non confermata" in request
        assert "non concordano" not in system + request
    else:
        assert "not pertinent" in request and "Unconfirmed proposal" in request
        assert "disagree" not in system + request


def _run_with_summary(
    tmp_path, monkeypatch, *, signed: bool = True, generate: bool = True,
) -> tuple[Path, dict | None]:
    from core.verify.backends import transport

    monkeypatch.delenv(signing.ENV_KEY_FILE, raising=False)
    if signed:
        monkeypatch.setenv(signing.ENV_KEY, "fixture-open-check-key-" + "7" * 40)
    else:
        monkeypatch.delenv(signing.ENV_KEY, raising=False)
    run_path = tmp_path / "run"
    run_path.mkdir()
    run = Path(_build_run_with_html(run_path))
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en",
    })
    monkeypatch.setattr(engine, "_provider_secret", lambda backend, model: "fixture-secret")

    def fake_provider(backend, system, user, model, selected_secret, **kwargs):
        packet = json.loads(user.split("INPUT_JSON:\n", 1)[1])
        return json.dumps({
            "language": packet["language"],
            "observations": [{
                "text": "The recorded source finding is summarized.",
                "evidence": [{"kind": "source", "ref_id": packet["sources"][0]["ref_id"]}],
            }],
        })

    monkeypatch.setattr(transport, "call_registered_provider", fake_provider)
    return run, summary_publish.generate_summary(run) if generate else None


@pytest.mark.parametrize("tag, still_valid", [("verified", True), ("weak_metadata_match", False)])
def test_a_summary_saved_before_the_confirmation_rule_is_stale_only_where_the_count_changes(
    tmp_path, monkeypatch, tag, still_valid,
):
    from core.infra.db.repository import RunRepository
    from core.report.human import projection as human
    from core.report.human.sealing import verify_html_artifact
    from core.report.io import load_run_projection
    from core.verify.backends import _chat_transport, transport

    run_path = tmp_path / "run"
    run_path.mkdir()
    from tests.test_run_report import TestVerifyRunGate
    original = TestVerifyRunGate._write_report

    def write_report(self, run_dir, **kwargs):
        repo = RunRepository.open(run_dir)
        try:
            repo.upsert_resolve_result("r1", {
                "status": "resolved", "via": "crossref", "reference_status_tag": tag})
        finally:
            repo.close()
        return original(self, run_dir, **kwargs)

    monkeypatch.setattr(TestVerifyRunGate, "_write_report", write_report)

    def card(run_dir):
        projection = human.build_human_report_projection(load_run_projection(str(run_dir)))
        return projection.as_dict()["overview"]["sources_identity_confirmed"]

    def provider(backend, system, user, model, secret, **kwargs):
        ref_id = json.loads(user.split("INPUT_JSON:\n", 1)[1])["sources"][0]["ref_id"]
        _chat_transport._emit_raw_attempt({"outcome": "response", "provider": backend})
        return json.dumps({"language": "en", "observations": [{
            "text": "The recorded source finding is summarized.",
            "evidence": [{"kind": "source", "ref_id": ref_id}]}]})

    monkeypatch.setattr(transport, "call_registered_provider", provider)
    monkeypatch.setattr(engine, "_provider_secret", lambda *_args: (
        None, {"credential_alias": "codex_cli:credentialless", "credential_fingerprint": None}))
    # As the projection was before: no confirmation is ever withdrawn.
    with monkeypatch.context() as before:
        before.setattr(human, "identity_confirmation_withdrawn", lambda *_args: False)
        run = Path(_build_run_with_html(run_path, manuscript_text="The sky is blue [1]."))
        summary_config.write_run_summary_config(run, {
            "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en"})
        _chat_transport.configure_debug_trace(str(run), True)
        try:
            made = summary_publish.generate_summary(run)
        finally:
            _chat_transport.configure_debug_trace(None, False)
        assert card(run) == 1

    assert card(run) == (1 if still_valid else 0)
    result, _artifact = verify_html_artifact(str(run), require_signature=signing.key_present())
    assert result["ok"] is still_valid
    assert made["html_path"] == str(Path(current_publication(str(run))["directory"], "report.html"))
