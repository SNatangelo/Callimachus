"""Context-window fit for local LLM backends (pure module + Ollama adapter)."""
import http.client
import json

import pytest

from core.verify.backends import freetoken, ollama
from core.verify.backends.context_fit import (
    CONTEXT_LADDER,
    ContextLimits,
    fit_context,
    required_tokens,
)
from core.verify.backends.errors import (
    BackendError,
    ConfigError,
    ContextWindowExceededError,
)
from core.verify.backends.transport import call_registered_provider


def _fit(limits, user_bytes, max_output=1000):
    return fit_context(limits, "", "a" * user_bytes, max_output, backend="t", model="m")


# --- pure module -----------------------------------------------------------

def test_required_tokens_counts_utf8_bytes_output_and_margin():
    # 25,000 ASCII bytes / 2.5 = 10,000 + 64 overhead + 1,000 output + 512 margin.
    assert required_tokens("", "a" * 25_000, 1000) == 11_576
    # Non-ASCII text is counted by its UTF-8 bytes, never by characters.
    assert required_tokens("", "中" * 1000, None) == required_tokens("", "a" * 3000, None)


def test_unknown_limits_keep_todays_behaviour():
    assert _fit(None, 10_000_000) is None


@pytest.mark.parametrize(
    ("user_bytes", "expected"),
    [(100, 4096), (9_000, 8192), (25_000, 16_384), (70_000, 32_768), (150_000, 65_536)],
)
def test_adjustable_window_picks_the_smallest_ladder_step_that_fits(user_bytes, expected):
    assert _fit(ContextLimits(131_072, adjustable=True), user_bytes) == expected
    assert required_tokens("", "a" * user_bytes, 1000) <= expected


def test_adjustable_window_is_capped_at_the_model_maximum():
    # Sized ~35k tokens: the ladder says 65,536, the model allows 40,960.
    assert _fit(ContextLimits(40_960, adjustable=True), 83_560) == 40_960
    # Beyond the top ladder step the model maximum itself is used.
    assert _fit(ContextLimits(262_144, adjustable=True), 400_000) == 262_144
    assert 400_000 / 2.5 > CONTEXT_LADDER[-1]


def test_borderline_prompt_is_sent_at_the_maximum_not_refused():
    # Sizing bound (2.5 B/token) exceeds 32k; the lenient bound (4 B/token)
    # fits, so the server gets the full window and decides.
    limits = ContextLimits(32_768, adjustable=True)
    assert required_tokens("", "a" * 80_000, 1000) > 32_768
    assert _fit(limits, 80_000) == 32_768


def test_a_later_longer_message_can_refuse_but_never_resizes():
    limits = ContextLimits(32_768, adjustable=True)

    def fit(largest):
        return fit_context(limits, "", "a" * 9_000, 1000, backend="t", model="m",
                           largest_user_bytes=largest)

    assert fit(0) == fit(9_500) == fit(120_000) == 8192
    with pytest.raises(ContextWindowExceededError) as caught:
        fit(200_000)
    assert caught.value.required_tokens == 200_000 // 4 + 64 + 1000 + 512


@pytest.mark.parametrize("adjustable", [True, False])
def test_prompt_that_cannot_fit_raises_before_sending(adjustable):
    with pytest.raises(ContextWindowExceededError) as caught:
        _fit(ContextLimits(32_768, adjustable=adjustable), 200_000)
    error = caught.value
    assert error.retryable is False
    assert not isinstance(error, ConfigError)  # ConfigError would disable the lane
    assert isinstance(error, BackendError)
    assert error.window_tokens == 32_768
    assert error.required_tokens == 200_000 // 4 + 64 + 1000 + 512
    assert error.backend == "t"


def test_fixed_window_that_fits_sends_nothing_extra():
    assert _fit(ContextLimits(32_768, adjustable=False), 25_000) is None


# --- Ollama adapter --------------------------------------------------------

def _granite_show(context_length=131_072, parameters=None):
    document = {"model_info": {
        "general.architecture": "granite",
        "granite.context_length": context_length,
        "granite.embedding_length": 2048,
    }}
    if parameters is not None:
        document["parameters"] = parameters
    return json.dumps(document).encode("utf-8")


def _fake_ollama(monkeypatch, show_body=b"", show_status=200):
    observed = {"show": [], "chat": []}

    class Response:
        headers = {}
        reason = "OK"

        def __init__(self, target):
            self.show = target.endswith("/api/show")
            self.status = show_status if self.show else 200

        def read(self, size):
            return (show_body if self.show else b'{"version":"0.40.23"}')[:size]

    class Connection:
        def __init__(self, host, *, port, timeout):
            self.target = ""

        def request(self, method, target, body=None, *, headers):
            self.target = target
            if target.endswith("/api/show"):
                observed["show"].append((method, json.loads(body)))

        def getresponse(self):
            return Response(self.target)

        def close(self):
            pass

    def fake_post(url, body, headers, *, timeout):
        observed["chat"].append(body)
        return {"message": {"content": "answer"}}

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    monkeypatch.setattr(ollama, "get_json_post", lambda: fake_post)
    monkeypatch.setattr(ollama, "_NUM_CTX_HIGH_WATER", {})
    monkeypatch.setattr(ollama, "_CONTEXT_LIMITS", {}, raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11434")
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    return observed


def _fake_ollama_keeping_memory(monkeypatch, show_body):
    """A changed server answer within the same process."""
    memory, high_water = ollama._CONTEXT_LIMITS, ollama._NUM_CTX_HIGH_WATER
    observed = _fake_ollama(monkeypatch, show_body)
    monkeypatch.setattr(ollama, "_CONTEXT_LIMITS", memory)
    monkeypatch.setattr(ollama, "_NUM_CTX_HIGH_WATER", high_water)
    return observed


@pytest.mark.parametrize("provider", ["ollama", "ollama_local"])
def test_ollama_sets_num_ctx_on_both_loopback_routes(monkeypatch, provider):
    observed = _fake_ollama(monkeypatch, _granite_show())
    user = "a" * 25_000  # ~11.6k tokens with 1,000 output tokens

    assert call_registered_provider(
        provider, "", user, "granite4.2:3b", None, max_tokens=1000
    ) == "answer"

    assert observed["show"] == [("POST", {"model": "granite4.2:3b"})]
    (body,) = observed["chat"]
    assert body["options"]["num_ctx"] == 16_384
    assert body["options"]["num_predict"] == 1000
    assert body["truncate"] is False and body["shift"] is False


def test_ollama_num_ctx_only_grows_per_model_to_avoid_reloads(monkeypatch):
    observed = _fake_ollama(monkeypatch, _granite_show())
    ollama._call_ollama_local("", "a" * 70_000, "granite4.2:3b", 1000)
    ollama._call_ollama_local("", "a" * 100, "granite4.2:3b", 1000)
    assert [body["options"]["num_ctx"] for body in observed["chat"]] == [32_768, 32_768]


def test_ollama_num_ctx_is_capped_at_the_trained_context_length(monkeypatch):
    observed = _fake_ollama(monkeypatch, _granite_show(context_length=40_960))
    ollama._call_ollama_local("", "a" * 83_560, "granite4.2:3b", 1000)
    assert observed["chat"][0]["options"]["num_ctx"] == 40_960


def test_ollama_respects_a_num_ctx_pinned_in_the_modelfile(monkeypatch):
    pinned = 'num_ctx                        32768\nstop                           "<|end_of_text|>"'
    observed = _fake_ollama(monkeypatch, _granite_show(parameters=pinned))
    ollama._call_ollama_local("", "a" * 25_000, "granite-32k", 1000)
    assert "num_ctx" not in observed["chat"][0]["options"]

    with pytest.raises(ContextWindowExceededError):
        ollama._call_ollama_local("", "a" * 200_000, "granite-32k", 1000)
    assert len(observed["chat"]) == 1  # the oversize prompt was never sent


def test_ollama_oversize_prompt_is_refused_before_the_chat_request(monkeypatch):
    observed = _fake_ollama(monkeypatch, _granite_show(context_length=8192))
    with pytest.raises(ContextWindowExceededError) as caught:
        ollama._call_ollama_local("", "a" * 100_000, "granite4.2:3b", 1000)
    assert caught.value.backend == "ollama"
    assert caught.value.window_tokens == 8192
    assert observed["chat"] == []


@pytest.mark.parametrize(
    ("show_status", "show_body"),
    [
        pytest.param(404, b"", id="model-unknown-to-server"),
        pytest.param(500, b"", id="server-error"),
        pytest.param(200, b"not-json", id="malformed"),
        pytest.param(200, b'{"model_info":{}}', id="no-context-length"),
        pytest.param(200, b" " * ((1 << 20) + 1), id="oversized"),
    ],
)
def test_ollama_unknown_limits_keep_todays_request(monkeypatch, show_status, show_body):
    observed = _fake_ollama(monkeypatch, show_body, show_status=show_status)
    assert ollama._call_ollama_local("", "a" * 200_000, "granite4.2:3b", 1000) == "answer"
    assert "num_ctx" not in observed["chat"][0]["options"]


def test_ollama_limits_are_read_once_per_host_and_model(monkeypatch):
    observed = _fake_ollama(monkeypatch, _granite_show())
    for model in ("granite4.2:3b", "granite4.2:3b", "other"):
        ollama._call_ollama_local("", "a" * 25_000, model, 1000)
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11500")
    ollama._call_ollama_local("", "a" * 25_000, "granite4.2:3b", 1000)

    assert [body["model"] for _method, body in observed["show"]] == [
        "granite4.2:3b", "other", "granite4.2:3b"]
    assert [body["options"]["num_ctx"] for body in observed["chat"]] == [16_384] * 4


@pytest.mark.parametrize(
    ("show_status", "show_body"),
    [
        pytest.param(500, b"", id="server-error"),
        pytest.param(200, b'{"model_info":{}}', id="incomplete"),
    ],
)
def test_ollama_unknown_limits_are_asked_again(monkeypatch, show_status, show_body):
    observed = _fake_ollama(monkeypatch, show_body, show_status=show_status)
    for _ in range(2):
        ollama._call_ollama_local("", "a", "granite4.2:3b", 1000)
    assert len(observed["show"]) == 2


def test_ollama_refuses_a_prompt_only_on_a_fresh_answer(monkeypatch):
    _fake_ollama(monkeypatch, _granite_show(context_length=8192))
    ollama._call_ollama_local("", "a", "granite4.2:3b", 1000)
    # The model is re-pulled with a larger window while the run goes on.
    observed = _fake_ollama_keeping_memory(monkeypatch, _granite_show())
    ollama._call_ollama_local("", "a" * 100_000, "granite4.2:3b", 1000)

    assert len(observed["show"]) == 1
    assert observed["chat"][0]["options"]["num_ctx"] == 65_536


def test_ollama_rejected_chat_forgets_the_remembered_limits(monkeypatch):
    observed = _fake_ollama(monkeypatch, _granite_show())
    ollama._call_ollama_local("", "a", "granite4.2:3b", 1000)

    def rejected(*_args, **_kwargs):
        raise BackendError("HTTP 400: prompt exceeds the context", backend="ollama")

    monkeypatch.setattr(ollama, "get_json_post", lambda: rejected)
    with pytest.raises(BackendError):
        ollama._call_ollama_local("", "a", "granite4.2:3b", 1000)
    observed = _fake_ollama_keeping_memory(monkeypatch, _granite_show(context_length=8192))
    with pytest.raises(ContextWindowExceededError):
        ollama._call_ollama_local("", "a" * 100_000, "granite4.2:3b", 1000)
    assert len(observed["show"]) == 1 and observed["chat"] == []


def test_ollama_cloud_reads_no_limits_and_sends_no_num_ctx(monkeypatch):
    observed = _fake_ollama(monkeypatch, _granite_show())
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setenv("OLLAMA_API_KEY", "cloud-key")
    ollama._call_ollama_api("", "a" * 200_000, "glm-5.1:cloud", 1000)
    assert observed["show"] == []
    assert "num_ctx" not in observed["chat"][0]["options"]


# --- FreeToken: limits unknown, request unchanged -------------------------

def test_freetoken_request_is_unchanged_by_context_fit(monkeypatch):
    def no_probe(*_args, **_kwargs):
        raise AssertionError("FreeToken must not probe context limits")

    observed = {}

    def fake_post(url, body, headers, *, timeout):
        observed.update(url=url, body=body)
        return {"choices": [{"message": {"content": "result"}}]}

    monkeypatch.setattr(http.client, "HTTPConnection", no_probe)
    monkeypatch.setattr(freetoken, "get_json_post", lambda: fake_post)
    monkeypatch.delenv("FREETOKEN_HOST", raising=False)
    monkeypatch.delenv("FREETOKEN_API_KEY", raising=False)
    user = "a" * 200_000

    assert freetoken._call_freetoken("system", user, "ft-model", 123) == "result"
    assert observed["url"] == "http://127.0.0.1:1919/v1/chat/completions"
    assert observed["body"] == {
        "model": "ft-model",
        "messages": [
            {"role": "system", "content": "system"},
            {"role": "user", "content": user},
        ],
        "max_tokens": 123,
        "temperature": 0,
        "stream": False,
    }
