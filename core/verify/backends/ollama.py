# core/verify/backends/ollama.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Ollama backend — local and cloud chat."""
import http.client
import ipaddress
import json
import os
import re
import threading
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit

from core.verify.backends._registry import BackendSpec, register
from core.verify.backends._chat_transport import (
    ENV_LLM_TIMEOUT, _http_error_to_backend_error, _read_timeout_env,
    credential_value, get_json_post, incomplete_reply_error,
    largest_prompt_bytes_value, structured_output_schema_value,
)
from core.verify.backends.context_fit import ContextLimits, fit_context
from core.verify.backends.errors import ContextWindowExceededError


def _ollama_timeout() -> int:
    """Verification timeout for Ollama, defaulting high because a local model is slow.

    Still overridable by ``CITATION_VERIFIER_LLM_TIMEOUT`` (the shared knob), but its
    floor is 900s rather than the 300s the cloud backends default to: codex found a
    local model routinely needs the longer wall for a single verification call."""
    return _read_timeout_env(ENV_LLM_TIMEOUT, 900)

ENV_OLLAMA_HOST = "OLLAMA_HOST"
ENV_OLLAMA_API_KEY = "OLLAMA_API_KEY"
ENV_OLLAMA_MODEL = "OLLAMA_MODEL"
ENV_LLM_SEED = "CITATION_VERIFIER_LLM_SEED"
_DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
_DEFAULT_OLLAMA_CLOUD_HOST = "https://ollama.com"
_LOCAL_OLLAMA_MIN_VERSION = (0, 34, 1)
_LOCAL_OLLAMA_VERSION_MAX_BYTES = 4096
_LOCAL_OLLAMA_VERSION_TIMEOUT = 10
_STABLE_OLLAMA_VERSION = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
)
_LOCAL_OLLAMA_SHOW_MAX_BYTES = 1 << 20
_PINNED_NUM_CTX = re.compile(r"^num_ctx\s+(\d+)\s*$", re.MULTILINE)
# Largest num_ctx sent so far per (host, model). Ollama reloads a model whenever
# num_ctx changes, so the window only grows, bounding reloads by the ladder length.
_NUM_CTX_HIGH_WATER: dict[tuple[str, str], int] = {}
_NUM_CTX_LOCK = threading.Lock()
# Complete /api/show answers per (host, model), kept for this process only. A stale
# one cannot cut a prompt: every loopback chat sends truncate=False and shift=False.
_CONTEXT_LIMITS: dict[tuple[str, str], ContextLimits] = {}


def normalize_ollama_host(host: str) -> str:
    """Interpret Ollama's native bare/bind host as a client endpoint."""
    if not isinstance(host, str) or not host.strip() or any(char.isspace() or ord(char) < 32 for char in host):
        raise ValueError("Invalid Ollama host")
    bare = "://" not in host
    parsed = urlsplit("http://" + host if bare else host)
    hostname, port = parsed.hostname, parsed.port
    if parsed.scheme not in {"http", "https"} or not hostname or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        raise ValueError("Invalid Ollama host")
    hostname = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(hostname, hostname)
    if bare and port is None:
        port = 11434
    authority = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        authority += f":{port}"
    return urlunsplit((parsed.scheme, authority, parsed.path.rstrip("/"), "", ""))


def _sampling_options(max_tokens: int) -> dict:
    """Deterministic sampling options shared by /api/chat and /api/generate."""
    options = {"num_predict": max_tokens, "temperature": 0}
    seed = (os.environ.get(ENV_LLM_SEED) or "").strip()
    if seed:
        try:
            options["seed"] = int(seed)
        except ValueError:
            pass  # non-numeric seed: skip rather than fail the whole call
    return options


def _available() -> bool:
    return bool((os.environ.get(ENV_OLLAMA_HOST) or "").strip()
                or (os.environ.get(ENV_OLLAMA_API_KEY) or "").strip())


def _is_loopback_host(host: str) -> bool:
    try:
        parsed = urlsplit(normalize_ollama_host(host))
        if parsed.scheme != "http" or parsed.username or parsed.password or not parsed.hostname:
            return False
        return parsed.hostname.lower() == "localhost" or ipaddress.ip_address(parsed.hostname).is_loopback
    except ValueError:
        return False


def _require_supported_loopback_version(host: str, headers: dict[str, str]) -> None:
    from core.verify.backends.errors import (
        BackendTimeoutError,
        ConfigError,
        TransientError,
    )

    parsed = urlsplit(host)
    version_path = f"{parsed.path.rstrip('/')}/api/version"
    version_url = host + "/api/version"
    connection = http.client.HTTPConnection(
        parsed.hostname,
        port=parsed.port if parsed.port is not None else 80,
        timeout=min(_ollama_timeout(), _LOCAL_OLLAMA_VERSION_TIMEOUT),
    )
    try:
        connection.request("GET", version_path, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            if 300 <= response.status < 500 and response.status not in {401, 403, 429}:
                raise ConfigError(
                    "The loopback Ollama server did not provide supported version evidence.",
                    backend="ollama",
                )
            error = HTTPError(
                version_url,
                response.status,
                response.reason,
                response.headers,
                None,
            )
            raise _http_error_to_backend_error(error, backend="ollama") from error
        body = response.read(_LOCAL_OLLAMA_VERSION_MAX_BYTES + 1)
    except TimeoutError as exc:
        raise BackendTimeoutError(
            f"backend request timed out: {type(exc).__name__}", backend="ollama"
        ) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise TransientError(
            f"network error calling backend: {type(exc).__name__}", backend="ollama"
        ) from exc
    finally:
        connection.close()

    if len(body) > _LOCAL_OLLAMA_VERSION_MAX_BYTES:
        raise ConfigError(
            "The loopback Ollama server returned oversized version evidence.",
            backend="ollama",
        )
    try:
        document = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ConfigError(
            "The loopback Ollama server returned malformed version evidence.",
            backend="ollama",
        ) from None
    version = document.get("version") if isinstance(document, dict) else None
    match = _STABLE_OLLAMA_VERSION.fullmatch(version) if isinstance(version, str) else None
    if match is None or tuple(map(int, match.groups())) < _LOCAL_OLLAMA_MIN_VERSION:
        raise ConfigError(
            "ollama_local requires a stable Ollama version of at least 0.34.1.",
            backend="ollama",
        )


def _loopback_context_limits(
    host: str, model_name: str, headers: dict[str, str],
) -> ContextLimits | None:
    """Read a loopback model's context limits from ``/api/show``.

    A ``num_ctx`` pinned in the Modelfile is the operator's choice and is
    treated as fixed. Otherwise the model's trained ``<arch>.context_length``
    is the adjustable maximum. A server-wide ``OLLAMA_CONTEXT_LENGTH`` cannot be
    seen here, and the ``num_ctx`` sent per request overrides it. Any failure
    returns ``None`` (limits unknown: behaviour as before).
    """
    parsed = urlsplit(host)
    connection = http.client.HTTPConnection(
        parsed.hostname,
        port=parsed.port if parsed.port is not None else 80,
        timeout=min(_ollama_timeout(), _LOCAL_OLLAMA_VERSION_TIMEOUT),
    )
    try:
        connection.request(
            "POST",
            f"{parsed.path.rstrip('/')}/api/show",
            body=json.dumps({"model": model_name}).encode("utf-8"),
            headers=headers,
        )
        response = connection.getresponse()
        if response.status != 200:
            return None
        body = response.read(_LOCAL_OLLAMA_SHOW_MAX_BYTES + 1)
        if len(body) > _LOCAL_OLLAMA_SHOW_MAX_BYTES:
            return None
        document = json.loads(body.decode("utf-8"))
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        connection.close()
    return _context_limits_from_show(document)


def _context_limits_from_show(document: object) -> ContextLimits | None:
    if not isinstance(document, dict):
        return None
    parameters = document.get("parameters")
    pinned = _PINNED_NUM_CTX.search(parameters) if isinstance(parameters, str) else None
    if pinned is not None and int(pinned.group(1)) > 0:
        return ContextLimits(int(pinned.group(1)), adjustable=False)
    info = document.get("model_info")
    if not isinstance(info, dict):
        return None
    architecture = info.get("general.architecture")
    maximum = info.get(f"{architecture}.context_length") if isinstance(architecture, str) else None
    if maximum is None:
        lengths = [value for key, value in info.items()
                   if isinstance(key, str) and key.endswith(".context_length")]
        maximum = lengths[0] if len(lengths) == 1 else None
    if type(maximum) is not int or maximum <= 0:
        return None
    return ContextLimits(maximum, adjustable=True)


def _forget_context_limits(key: tuple[str, str]) -> None:
    with _NUM_CTX_LOCK:
        _CONTEXT_LIMITS.pop(key, None)


def _loopback_num_ctx(
    host: str, model_name: str, headers: dict[str, str],
    system: str, user: str, max_tokens: int,
) -> int | None:
    """The ``num_ctx`` to send, ``None`` to send none, or raise before sending."""
    key = (host, model_name)

    def fit(limits: ContextLimits | None) -> int | None:
        return fit_context(
            limits, system, user, max_tokens, backend="ollama", model=model_name,
            largest_user_bytes=largest_prompt_bytes_value(),
        )

    with _NUM_CTX_LOCK:
        limits = _CONTEXT_LIMITS.get(key)
    if limits is not None:
        try:
            num_ctx = fit(limits)
        except ContextWindowExceededError:
            # Never refuse on memory: the model may now have a larger window.
            _forget_context_limits(key)
            limits = None
    if limits is None:
        limits = _loopback_context_limits(host, model_name, headers)
        if limits is not None:
            with _NUM_CTX_LOCK:
                _CONTEXT_LIMITS[key] = limits
        num_ctx = fit(limits)
    if num_ctx is None:
        return None
    with _NUM_CTX_LOCK:
        num_ctx = min(max(num_ctx, _NUM_CTX_HIGH_WATER.get(key, 0)), limits.window)
        _NUM_CTX_HIGH_WATER[key] = num_ctx
    return num_ctx


def _call_ollama_api(system: str, user: str, model: str, max_tokens: int = 3000) -> str:
    return _call_ollama(system, user, model, max_tokens, allow_api_key=True)


def _call_ollama_local(system: str, user: str, model: str, max_tokens: int = 3000) -> str:
    if (credential_value(ENV_OLLAMA_API_KEY) or "").strip():
        from core.verify.backends.errors import ConfigError
        raise ConfigError("ollama_local does not accept an API key")
    host = (os.environ.get(ENV_OLLAMA_HOST) or _DEFAULT_OLLAMA_HOST).strip()
    if not _is_loopback_host(host):
        from core.verify.backends.errors import ConfigError
        raise ConfigError("ollama_local requires a loopback host")
    return _call_ollama(system, user, model, max_tokens, allow_api_key=False)


def _reject_cut_reply(data: dict) -> None:
    """``done_reason == "length"`` means the output limit cut the reply."""
    if data.get("done_reason") == "length":
        raise incomplete_reply_error("ollama", "length")


def _answer_format(node):
    """The offered schema with every yes/no field after the other fields.

    The server makes the model write the fields in the declared order, and a
    decision has to follow the reason that the prompt asks for before it.
    """
    if isinstance(node, list):
        return [_answer_format(item) for item in node]
    if not isinstance(node, dict):
        return node
    ordered = {key: _answer_format(value) for key, value in node.items()}
    if isinstance(ordered.get("properties"), dict):
        ordered["properties"] = dict(sorted(
            ordered["properties"].items(),
            key=lambda field: field[1].get("type") == "boolean",
        ))
    return ordered


def _call_ollama(system: str, user: str, model: str, max_tokens: int, *, allow_api_key: bool) -> str:
    api_key = (credential_value(ENV_OLLAMA_API_KEY) or "").strip() if allow_api_key else ""
    host = (os.environ.get(ENV_OLLAMA_HOST) or "").strip()
    if not host:
        host = _DEFAULT_OLLAMA_CLOUD_HOST if api_key else _DEFAULT_OLLAMA_HOST
    try:
        host = normalize_ollama_host(host)
    except ValueError:
        from core.verify.backends.errors import ConfigError
        raise ConfigError("The configured Ollama host is invalid.", backend="ollama") from None
    direct_cloud = bool(api_key and host.lower().startswith(_DEFAULT_OLLAMA_CLOUD_HOST))
    model_name = model
    if direct_cloud and model_name:
        if model_name.endswith("-cloud"):
            model_name = model_name[:-6]
        elif model_name.endswith(":cloud"):
            model_name = model_name[:-6]
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    loopback = _is_loopback_host(host)
    options = _sampling_options(max_tokens)
    if loopback:
        _require_supported_loopback_version(host, headers)
        num_ctx = _loopback_num_ctx(host, model_name, headers, system, user, max_tokens)
        if num_ctx is not None:
            options["num_ctx"] = num_ctx
    _jp = get_json_post()
    if direct_cloud:
        data = _jp(
            host + "/api/chat",
            {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "stream": False,
                "options": options,
            },
            headers,
            timeout=_ollama_timeout(),
        )
        _reject_cut_reply(data)
        message = data.get("message") or {}
        return (message.get("content") or data.get("response") or "").strip()
    body = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": False,
        "think": False,
        "options": options,
    }
    if loopback:
        body.update({"truncate": False, "shift": False})
    # An Ollama server enforces the schema while it generates. ollama.com does
    # not support it, so neither the direct cloud request above nor a cloud
    # model reached through a server carries one.
    schema = structured_output_schema_value()
    if schema is not None and not model_name.endswith(("-cloud", ":cloud")):
        body["format"] = _answer_format(json.loads(schema))
    try:
        data = _jp(host + "/api/chat", body, headers, timeout=_ollama_timeout())
        _reject_cut_reply(data)
    except Exception:
        # The model may have been changed under us: read its limits again next time.
        _forget_context_limits((host, model_name))
        raise
    message = data.get("message") or {}
    return (message.get("content") or "").strip()


register(BackendSpec(
    name="ollama",
    env_key=ENV_OLLAMA_API_KEY,
    env_model=ENV_OLLAMA_MODEL,
    available=_available,
    call=_call_ollama_api,
    auto_priority=60,
    codex_priority=40,
    claude_code_priority=60,
    antigravity_priority=50,
))


register(BackendSpec(
    name="ollama_local",
    env_key="",
    env_model=ENV_OLLAMA_MODEL,
    available=lambda: (
        not (os.environ.get(ENV_OLLAMA_API_KEY) or "").strip()
        and bool((os.environ.get(ENV_OLLAMA_HOST) or "").strip()
                 or (os.environ.get(ENV_OLLAMA_MODEL) or "").strip())
        and _is_loopback_host((os.environ.get(ENV_OLLAMA_HOST) or _DEFAULT_OLLAMA_HOST).strip())
    ),
    call=_call_ollama_local,
    auto_priority=60,
    codex_priority=45,
    claude_code_priority=65,
    antigravity_priority=55,
))
