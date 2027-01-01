# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""LLM backend hardening: cut replies, content parts, base URL, encoding, redirects."""
from __future__ import annotations

import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from core.verify.backends import _chat_transport as chat
from core.verify.backends import (
    anthropic, deepseek, freetoken, gemini, host, ollama, openai, openai_compat,
    openrouter,
)
from core.verify.backends._registry import get as get_spec
from core.verify.backends.errors import BackendError, ConfigError

_CHAT_BACKENDS = ("deepseek", "openai_compatible", "openrouter", "freetoken", "mistral")


def _chat_reply(content, finish="stop"):
    return {"choices": [{"message": {"content": content}, "finish_reason": finish}]}


def _call(backend: str, monkeypatch, reply: dict) -> str:
    """Call one backend with its HTTP layer replaced by ``reply``."""
    monkeypatch.setattr(chat, "_json_post", lambda *a, **k: reply)
    for name in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY",
                 "MISTRAL_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "k-test")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://llm.example.test/v1")
    monkeypatch.setenv("FREETOKEN_HOST", "http://127.0.0.1:1919")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    if backend == "ollama":
        monkeypatch.setattr(ollama, "_require_supported_loopback_version", lambda *a: None)
        return ollama._call_ollama_local("s", "u", "m", 100)
    if backend == "openai":
        monkeypatch.delenv("OPENAI_BASE_URL")
        return openai._call_openai_api("s", "u", "m", 100)
    fn = {
        "anthropic": anthropic._call_api,
        "gemini": gemini._call_gemini_api,
        "deepseek": deepseek._call_deepseek_api,
        "openai_compatible": openai_compat._call_openai_compatible,
        "openrouter": openrouter._call_openrouter_api,
        "freetoken": freetoken._call_freetoken,
    }.get(backend)
    if fn is None:
        spec = get_spec(backend)
        return spec.call("s", "u", "m", 100)
    return fn("s", "u", "m", 100)


# --- D1: cut / filtered replies are technical failures ----------------------

_CUT = [
    ("anthropic", {"content": [{"type": "text", "text": "{partial"}], "stop_reason": "max_tokens"}),
    ("anthropic", {"content": [{"type": "text", "text": "no"}], "stop_reason": "refusal"}),
    ("openai", {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "cut"}]}]}),
    ("openai", {"status": "incomplete", "incomplete_details": {"reason": "content_filter"},
                "output_text": "x"}),
    ("gemini", {"candidates": [{"finishReason": "MAX_TOKENS",
                                "content": {"parts": [{"text": "cut"}]}}]}),
    ("gemini", {"candidates": [{"finishReason": "SAFETY",
                                "content": {"parts": [{"text": "cut"}]}}]}),
    ("gemini", {"candidates": [{"finishReason": "RECITATION"}]}),
    ("gemini", {"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}),
    ("ollama", {"message": {"content": "cut"}, "done_reason": "length", "done": True}),
    *[(b, _chat_reply("cut", "length")) for b in _CHAT_BACKENDS],
    *[(b, _chat_reply("cut", "content_filter")) for b in _CHAT_BACKENDS],
]


@pytest.mark.parametrize("backend,reply", _CUT)
def test_cut_or_filtered_reply_is_a_technical_failure(backend, reply, monkeypatch):
    with pytest.raises(BackendError) as info:
        _call(backend, monkeypatch, reply)
    assert not isinstance(info.value, ConfigError)
    assert info.value.retryable is False
    assert info.value.backend == backend


_NORMAL = [
    ("anthropic", {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}),
    ("anthropic", {"content": [{"type": "text", "text": "ok"}], "stop_reason": "stop_sequence"}),
    ("anthropic", {"content": [{"type": "text", "text": "ok"}]}),
    ("openai", {"status": "completed", "incomplete_details": None,
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]}),
    ("openai", {"output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]}),
    ("gemini", {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "ok"}]}}]}),
    ("gemini", {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}),
    ("ollama", {"message": {"content": "ok"}, "done_reason": "stop", "done": True}),
    ("ollama", {"message": {"content": "ok"}, "done": True}),
    *[(b, _chat_reply("ok", "stop")) for b in _CHAT_BACKENDS],
    *[(b, _chat_reply("ok", None)) for b in _CHAT_BACKENDS],
]


@pytest.mark.parametrize("backend,reply", _NORMAL)
def test_normal_stops_still_return_the_text(backend, reply, monkeypatch):
    text = _call(backend, monkeypatch, reply)
    # The Responses collector (unchanged) also gathers the "type" strings.
    assert text == "ok" or (backend == "openai" and "ok" in text.split("\n"))


# --- D6: Chat Completions content as a list of parts -------------------------

@pytest.mark.parametrize("backend", _CHAT_BACKENDS)
def test_content_parts_join_text_parts_and_ignore_the_rest(backend, monkeypatch):
    parts = [
        {"type": "thinking", "thinking": "private"},
        {"type": "text", "text": "he"},
        {"type": "image_url", "image_url": {"url": "x"}},
        {"type": "text", "text": "llo"},
        "stray",
    ]
    assert _call(backend, monkeypatch, _chat_reply(parts)) == "hello"


@pytest.mark.parametrize("backend", _CHAT_BACKENDS)
def test_content_parts_without_text_stay_empty(backend, monkeypatch):
    assert _call(backend, monkeypatch, _chat_reply([{"type": "thinking", "thinking": "t"}])) == ""
    assert _call(backend, monkeypatch, _chat_reply(None)) == ""


# --- D5: `openai` never sends its key to a foreign OPENAI_BASE_URL -----------

def test_openai_backend_refuses_foreign_base_url_without_a_request(monkeypatch):
    sent = []
    monkeypatch.setattr(chat, "_json_post", lambda *a, **k: sent.append(a) or {})
    monkeypatch.setenv("OPENAI_API_KEY", "sk-other-provider")
    for base in ("https://llm.example.test/v1", "http://api.openai.com/v1",
                 "https://api.openai.com.evil.test/v1", "https://evil.test/api.openai.com"):
        monkeypatch.setenv("OPENAI_BASE_URL", base)
        assert openai._available() is False
        with pytest.raises(ConfigError) as info:
            openai._call_openai_api("s", "u", "m", 100)
        assert "OPENAI_BASE_URL" in str(info.value)
        assert "openai_compatible" in str(info.value)
        assert "sk-other-provider" not in str(info.value)
    assert sent == []


@pytest.mark.parametrize("base", ["", "https://api.openai.com", "https://api.openai.com/v1/"])
def test_openai_backend_accepts_official_or_unset_base_url(base, monkeypatch):
    seen = []
    monkeypatch.setattr(
        chat, "_json_post", lambda url, *a, **k: seen.append(url) or {"output_text": "ok"}
    )
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("OPENAI_BASE_URL", base)
    assert openai._available() is True
    assert openai._call_openai_api("s", "u", "m", 100) == "ok"
    assert seen == ["https://api.openai.com/v1/responses"]


# --- D9: host backend I/O is strict UTF-8 -----------------------------------

def test_host_backend_uses_strict_utf8_for_subprocess_io(monkeypatch):
    captured = {}

    def fake_run(args, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(args, 0, stdout='{"text": "caf\u00e9"}', stderr="")

    monkeypatch.setenv(host.ENV_HOST_COMMAND, "helper")
    monkeypatch.setattr(host.subprocess, "run", fake_run)
    assert host._call_host_command("s", "caf\u00e9 \u4e2d", "m") == "caf\u00e9"
    assert captured["encoding"] == "utf-8"
    assert captured["errors"] == "strict"


# --- S-03: LLM POSTs never follow a redirect ---------------------------------

class _Recorder(BaseHTTPRequestHandler):
    hits: list = []
    location = ""

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).hits.append(self.headers.get("Authorization"))
        if type(self).location:
            self.send_response(307)
            self.send_header("Location", type(self).location)
            self.end_headers()
            return
        body = b'{"choices": [{"message": {"content": "leaked"}}]}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _serve(location=""):
    handler = type("H", (_Recorder,), {"hits": [], "location": location})
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, handler


def test_redirect_is_a_technical_failure_and_never_resends_the_key():
    target, target_handler = _serve()
    origin, origin_handler = _serve(
        f"http://127.0.0.1:{target.server_address[1]}/capture"
    )
    try:
        with pytest.raises(BackendError) as info:
            chat._json_post(
                f"http://127.0.0.1:{origin.server_address[1]}/chat/completions",
                {"model": "m"},
                {"Authorization": "Bearer SECRET"},
                timeout=5,
            )
    finally:
        origin.shutdown()
        target.shutdown()
        origin.server_close()
        target.server_close()
    assert info.value.retryable is False
    assert "redirect" in str(info.value)
    assert "SECRET" not in str(info.value)
    assert origin_handler.hits == ["Bearer SECRET"]  # one attempt, no retry
    assert target_handler.hits == []  # the key never reached the redirect target


def test_plain_http_loopback_endpoint_still_works():
    server, handler = _serve()
    try:
        data = chat._json_post(
            f"http://127.0.0.1:{server.server_address[1]}/chat/completions",
            {"model": "m"}, {}, timeout=5,
        )
    finally:
        server.shutdown()
        server.server_close()
    assert data["choices"][0]["message"]["content"] == "leaked"
