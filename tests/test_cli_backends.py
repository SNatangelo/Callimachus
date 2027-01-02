#!/usr/bin/env python3
# tests/test_cli_backends.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the codex_cli, gemini_cli and claude_cli subprocess LLM backends."""
from tests._bootstrap import *  # noqa: F401,F403

import json
from unittest import mock

import pytest

from core.verify.backends import claude_cli, codex_cli, gemini_cli
from core.verify.backends._chat_transport import structured_output_schema
from core.verify.claim_evidence.contracts.jury1_flow import (
    JURY1_GATE_OUTPUT_SCHEMAS,
    parse_support_gate_response,
)
from core.verify.claim_evidence.contracts.schema import ContractError


class TestCodexCliBackend(unittest.TestCase):
    def test_available_true_when_codex_on_path(self):
        with mock.patch.object(codex_cli, "find_cli", return_value="/usr/bin/codex"):
            self.assertTrue(codex_cli._available())

    def test_available_false_when_codex_missing(self):
        with mock.patch.object(codex_cli, "find_cli", return_value=None):
            self.assertFalse(codex_cli._available())

    def test_call_writes_prompt_via_stdin_and_reads_output_file(self):
        captured = {}

        def fake_run(cmd, input=None, **kwargs):
            captured["cmd"] = cmd
            captured["input"] = input
            # Simulate codex writing its final message to --output-last-message.
            out_path = cmd[cmd.index("--output-last-message") + 1]
            with open(out_path, "w", encoding="utf-8") as fh:
                fh.write("the answer")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(codex_cli.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(codex_cli, "find_cli", return_value="/usr/bin/codex"), \
             mock.patch.object(codex_cli, "codex_account_type", return_value="chatgpt"):
            out = codex_cli._call_codex_cli("sys-prompt", "user-prompt", "gpt-5-codex")

        self.assertEqual(out, "the answer")
        cmd = captured["cmd"]
        self.assertIn("exec", cmd)
        self.assertIn("--model", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "gpt-5-codex")
        self.assertEqual(captured["input"], "sys-prompt\n\nuser-prompt")

    def test_call_without_model_omits_model_flag(self):
        def fake_run(cmd, input=None, **kwargs):
            out_path = cmd[cmd.index("--output-last-message") + 1]
            with open(out_path, "w", encoding="utf-8") as fh:
                fh.write("ok")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(codex_cli.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(codex_cli, "find_cli", return_value="/usr/bin/codex"), \
             mock.patch.object(codex_cli, "codex_account_type", return_value="chatgpt"):
            out = codex_cli._call_codex_cli("sys", "usr", None)
        self.assertEqual(out, "ok")

    def test_call_raises_on_nonzero_returncode(self):
        with mock.patch.object(codex_cli.subprocess, "run",
                               return_value=mock.Mock(returncode=1, stdout="", stderr="boom")), \
             mock.patch.object(codex_cli, "find_cli", return_value="/usr/bin/codex"), \
             mock.patch.object(codex_cli, "codex_account_type", return_value="chatgpt"):
            with self.assertRaises(RuntimeError):
                codex_cli._call_codex_cli("sys", "usr", None)

    def test_api_key_codex_profile_is_blocked_before_paid_exec(self):
        paid_exec = mock.Mock()
        with mock.patch.object(codex_cli.subprocess, "run", paid_exec), \
             mock.patch.object(codex_cli, "find_cli", return_value="/usr/bin/codex"), \
             mock.patch.object(codex_cli, "codex_account_type", return_value="apiKey"):
            with self.assertRaises(codex_cli.ConfigError):
                codex_cli._call_codex_cli("sys", "private evidence", "gpt-6.1-codex")
        paid_exec.assert_not_called()


class TestGeminiCliBackend(unittest.TestCase):
    def test_available_true_when_gemini_on_path(self):
        with mock.patch.object(gemini_cli, "find_cli", return_value="/usr/bin/gemini"):
            self.assertTrue(gemini_cli._available())

    def test_available_false_when_gemini_missing(self):
        with mock.patch.object(gemini_cli, "find_cli", return_value=None):
            self.assertFalse(gemini_cli._available())

    def test_backend_requires_and_forwards_exact_pinned_model(self):
        captured = {}

        def fake_prompt(path, system, user, model, **kwargs):
            captured.update(path=path, system=system, user=user, model=model, kwargs=kwargs)
            return "verified answer"

        with mock.patch.object(gemini_cli, "run_gemini_prompt", side_effect=fake_prompt), \
             mock.patch.object(gemini_cli, "_resolve_cli", return_value="/usr/bin/gemini"), \
             mock.patch.object(gemini_cli, "llm_timeout", return_value=17), \
             mock.patch.object(gemini_cli, "os") as mocked_os:
            mocked_os.environ = {"GEMINI_CLI_MODEL": "gemini-2.5-pro"}
            out = gemini_cli._call_gemini_cli("system", "user", "gemini-2.5-pro")

        self.assertEqual(out, "verified answer")
        self.assertEqual(captured["path"], "/usr/bin/gemini")
        self.assertEqual((captured["system"], captured["user"]), ("system", "user"))
        self.assertEqual(captured["model"], "gemini-2.5-pro")
        self.assertEqual(captured["kwargs"]["timeout"], 17)
        self.assertEqual(gemini_cli.ENV_GEMINI_CLI_MODEL, "GEMINI_CLI_MODEL")

    def test_backend_rejects_missing_and_automatic_model_aliases(self):
        for model in (None, "", "auto", "default", "gemini-2.5-pro-latest"):
            with self.subTest(model=model), self.assertRaises(gemini_cli.ConfigError):
                gemini_cli._validate_model(model)


# Verbatim shape of a Haiku support_gate reply from run 20261208 that the
# strict parser rejected as json_wrapper_competing.
_HAIKU_FENCED_WITH_PROSE = (
    '```json\n{\n  "source_supports_any": true\n}\n```\n\n'
    "Span S4 directly supports the assigned role at marker [1]."
)


class TestClaudeCliBackend(unittest.TestCase):
    def _run(self, payload, *, schema=None):
        captured = {}

        def fake_run(cmd, input=None, **kwargs):
            captured["cmd"] = cmd
            captured["input"] = input
            return mock.Mock(returncode=0, stdout=json.dumps(payload), stderr="")

        with (
            mock.patch.object(claude_cli.subprocess, "run", side_effect=fake_run),
            mock.patch.object(claude_cli, "find_cli", return_value="/usr/bin/claude"),
            mock.patch.object(claude_cli, "cli_environment", return_value={}),
            mock.patch.object(
                claude_cli, "account_environment", side_effect=lambda _backend, env: env,
            ),
            mock.patch.object(claude_cli, "_require_native_account"),
        ):
            with structured_output_schema(schema):
                out = claude_cli._call_cli("sys", "usr", "haiku", 4000)
        return out, captured["cmd"]

    def test_without_schema_keeps_single_turn_text_result(self):
        out, cmd = self._run({"type": "result", "result": "plain"})
        self.assertEqual(out, "plain")
        self.assertNotIn("--json-schema", cmd)
        self.assertEqual(cmd[cmd.index("--max-turns") + 1], "1")

    def test_gate_schema_is_enforced_and_structured_output_is_returned(self):
        schema = JURY1_GATE_OUTPUT_SCHEMAS["support_gate"]
        out, cmd = self._run(
            {
                "type": "result",
                "subtype": "success",
                "result": _HAIKU_FENCED_WITH_PROSE,
                "structured_output": {"source_supports_any": True},
            },
            schema=schema,
        )
        self.assertEqual(json.loads(cmd[cmd.index("--json-schema") + 1]), schema)
        self.assertEqual(cmd[cmd.index("--max-turns") + 1], "2")
        self.assertEqual(out, '{"source_supports_any":true}')
        self.assertTrue(parse_support_gate_response(out).source_supports_any)

    def test_missing_structured_output_stays_fail_closed(self):
        out, _cmd = self._run(
            {"type": "result", "result": _HAIKU_FENCED_WITH_PROSE},
            schema=JURY1_GATE_OUTPUT_SCHEMAS["support_gate"],
        )
        self.assertEqual(out, _HAIKU_FENCED_WITH_PROSE)
        with self.assertRaises(ContractError) as caught:
            parse_support_gate_response(out)
        self.assertEqual(caught.exception.code, "json_wrapper_competing")

    def test_structured_output_with_extra_field_is_still_rejected(self):
        out, _cmd = self._run(
            {"type": "result", "result": "",
             "structured_output": {"source_supports_any": True, "why": "x"}},
            schema=JURY1_GATE_OUTPUT_SCHEMAS["support_gate"],
        )
        with self.assertRaises(ContractError) as caught:
            parse_support_gate_response(out)
        self.assertEqual(caught.exception.code, "response_fields_invalid")


def test_claude_cli_duplicate_key_in_raw_structured_output_is_rejected(
    monkeypatch, tmp_path,
):
    raw_stdout = (
        '{"type":"result","result":"","structured_output":'
        '{"source_supports_any":true,"source_supports_any":false}}'
    )

    def fake_run(cmd, input=None, **kwargs):
        return mock.Mock(returncode=0, stdout=raw_stdout, stderr="")

    monkeypatch.setattr(claude_cli.subprocess, "run", fake_run)
    monkeypatch.setattr(claude_cli, "find_cli", lambda _name: "/usr/bin/claude")
    monkeypatch.setattr(claude_cli, "cli_environment", lambda _backend: {})
    monkeypatch.setattr(
        claude_cli, "account_environment", lambda _backend, env: env,
    )
    monkeypatch.setattr(claude_cli, "_require_native_account", lambda *a, **k: None)
    monkeypatch.setattr(claude_cli, "private_work_root", lambda: tmp_path)

    schema = JURY1_GATE_OUTPUT_SCHEMAS["support_gate"]
    with structured_output_schema(schema):
        out = claude_cli._call_cli("sys", "usr", "haiku", 4000)
    with pytest.raises(ContractError) as caught:
        parse_support_gate_response(out)
    assert caught.value.code == "json_duplicate_keys"


if __name__ == "__main__":
    unittest.main()
