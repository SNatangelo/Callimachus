"""Official CLI workflows used by the setup coordinator."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import tempfile

from core.app.providers.cli_setup._protocol import (
    ProcessLines,
    ProtocolError,
    decode_object,
    run_to_eof,
    safe_text,
)
from core.app.providers.cli_discovery import _CatalogError, _models
from core.infra.claude_cli_capabilities import (
    ClaudeCliCapabilityError,
    require_permission_prompts_support,
)
from core.infra.cli_accounts import (
    AccountRouteError,
    CodexCliInvalidConfig,
    CodexCliNetworkError,
    CodexCliUpdateRequired,
    account_environment,
    codex_app_server_cli_args,
    read_codex_startup_config,
    require_antigravity_account_route,
    require_claude_account_route,
    require_absolute_account_root,
    validate_codex_live_config,
)
from core.infra.cli_process import (
    OwnedProcess,
    ProcessCancelled,
    ProcessError,
    ProcessTimeout,
)
from core.infra._local_executables import cli_argv, cli_environment, find_cli
from core.verify.backends.antigravity_cli import (
    _AGENT as _AGY_AGENT,
    _check_hook_guard as _agy_hook_guard,
    _clean_cli_environment as _agy_clean_environment,
    _parse_event as _agy_parse_event,
    _result_failure as _agy_result_failure,
    _validate_event_model as _agy_validate_model,
    _validate_init as _agy_validate_init,
    _parse_model_catalog as _agy_parse_models,
)
from core.verify.backends.errors import AuthError, ConfigError, RateLimitError


_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-\[\]()]{0,199}\Z")
_AGY_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z")
# 401/403/429 only count as a standalone number in an HTTP/status context
# (leading word, "(429)", or the canonical reason phrase). Digits, letters and
# dots next to the number (4012, 7c1e4290, 2.1.403) never match.
_HTTP_STATUS = re.compile(
    r"(?:\b(?:https?(?:/\d(?:\.\d)?)?|status(?: ?code)?|code|error|returned|response|failed)\"?(?:\s*[:=]\s*|\s+)\"?"
    r"|\(\s*)(?P<ctx>401|403|429)(?!\w)(?!\.\d)"
    r"|(?<![\w.])(?P<reason>401|403|429)(?!\w)(?!\.\d)\s+(?:unauthorized|forbidden|too many requests)"
)
_CLAUDE_ALIAS_FAMILIES = {
    "sonnet": frozenset({"sonnet"}),
    "opus": frozenset({"opus"}),
    "haiku": frozenset({"haiku"}),
    "fable": frozenset({"fable"}),
    "best": frozenset({"fable", "opus"}),
    "sonnet[1m]": frozenset({"sonnet"}),
    "opus[1m]": frozenset({"opus"}),
}
_CLAUDE_MODEL_FAMILY = re.compile(r"claude-(sonnet|opus|haiku|fable)-[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_CLAUDE_EMPTY_MCP_CONFIG = '{"mcpServers":{}}'
_PROBE_TOKEN = "CALLIMACHUS_CLI_SETUP_OK"
_PROBE_PROMPT = f"Reply with exactly this text and nothing else: {_PROBE_TOKEN}"
_PROBE_TIMEOUT = 90.0
_STATUS_TIMEOUT = 15.0
_RPC_MAX_NOTIFICATIONS = 128
_SUPPORTED_SYSTEMS = frozenset({"Windows", "Darwin", "Linux"})
_SUPPORTED_ARCHES = frozenset({"x86_64", "amd64", "arm64", "aarch64"})


class ProviderFailure(RuntimeError):
    def __init__(
        self, state: str, message_key: str, *,
        config_field: str | None = None, config_line: int | None = None,
    ):
        super().__init__(message_key)
        self.state = state
        self.message_key = message_key
        self.config_field = config_field
        self.config_line = config_line


def _command_name(provider: str) -> str:
    return {"codex_cli": "codex", "claude_cli": "claude", "antigravity_cli": "agy"}[provider]


def _supported_runtime() -> bool:
    return platform.system() in _SUPPORTED_SYSTEMS and platform.machine().casefold() in _SUPPORTED_ARCHES


def _cli_environment(provider: str, environ: dict[str, str]) -> dict[str, str]:
    name = _command_name(provider)
    # The session environment is already scrubbed of managed settings and
    # secrets; re-merging os.environ here would restore them.
    expanded = cli_environment(name, environ, inherit=False)
    filtered = account_environment(provider, expanded)
    if provider == "antigravity_cli":
        filtered = _agy_clean_environment(filtered)
    return filtered


def _path(provider: str, environ: dict[str, str]) -> str | None:
    return find_cli(_command_name(provider), environ, inherit=False)


def _argv(path: str, provider: str, args: list[str], environ: dict[str, str]) -> list[str]:
    try:
        return cli_argv([path, *args], environ, inherit=False)
    except OSError:
        raise ProviderFailure("unsupported", "cli_setup_unsupported") from None


def _status_codes(low: str) -> frozenset[str]:
    return frozenset(m.group("ctx") or m.group("reason") for m in _HTTP_STATUS.finditer(low))


def _classify(text: str, *, login: bool = False) -> ProviderFailure:
    low = text.casefold().replace("_", " ").replace("-", " ")
    codes = _status_codes(low)
    if any(hint in low for hint in ("not a tty", "not a terminal", "requires a terminal", "must be run in a terminal")):
        return ProviderFailure("unsupported", "cli_setup_terminal_required")
    if any(hint in low for hint in ("quota exceeded", "quota exhausted", "account quota")):
        return ProviderFailure("quota_exhausted", "cli_setup_quota_exhausted")
    if "429" in codes or any(hint in low for hint in ("rate limit", "rate limited", "too many requests", "resource exhausted")):
        return ProviderFailure("rate_limited", "cli_setup_rate_limited")
    if any(hint in low for hint in ("model not found", "unknown model", "unsupported model", "invalid model")):
        return ProviderFailure("model_unavailable", "cli_setup_model_unavailable")
    if any(hint in low for hint in ("subscription required", "plan does not include", "not entitled", "account is not eligible")):
        return ProviderFailure("account_denied", "cli_setup_account_denied")
    if "401" in codes or any(hint in low for hint in ("authentication required", "not logged in", "sign in", "login required", "unauthorized")):
        return ProviderFailure("login_required", "cli_setup_login_required")
    if "device authentication is disabled" in low or "device auth is disabled" in low:
        return ProviderFailure("unsupported", "cli_setup_device_auth_unavailable")
    if any(hint in low for hint in (
        "unknown flag", "unknown option", "unrecognized option", "unrecognized argument",
        "unexpected argument", "unsupported option", "unsupported architecture",
    )):
        return ProviderFailure("unsupported", "cli_setup_unsupported")
    if "403" in codes:
        return ProviderFailure("account_unverified", "cli_setup_account_unverified")
    if any(hint in low for hint in ("could not resolve", "network", "connection", "timed out", "tls", "certificate")):
        return ProviderFailure("network_error", "cli_setup_network_error")
    if login and any(hint in low for hint in ("browser", "oauth", "authorization")):
        return ProviderFailure("account_unverified", "cli_setup_account_unverified")
    return ProviderFailure("error", "cli_setup_error")


def _failure_for_route(exc: AccountRouteError, provider: str) -> ProviderFailure:
    return ProviderFailure("account_unverified", "cli_setup_account_route_blocked")


def _parse_auth_status(stdout: bytes, stderr: bytes, code: int) -> dict:
    try:
        payload = decode_object(stdout.decode("utf-8"))
    except (UnicodeError, ProtocolError):
        if code != 0:
            raise _classify(safe_text(stderr + stdout)) from None
        raise ProviderFailure("account_unverified", "cli_setup_account_unverified") from None
    if code != 0:
        if payload.get("loggedIn") is False or payload.get("authMethod") == "none":
            raise ProviderFailure("login_required", "cli_setup_login_required")
        raise _classify(safe_text(stderr + stdout), login=True)
    return payload


def _claude_status(runtime, path: str, cwd: Path) -> dict:
    env = _cli_environment("claude_cli", runtime.environ)
    try:
        require_claude_account_route(cwd, env)
    except AccountRouteError as exc:
        raise _failure_for_route(exc, "claude_cli") from None
    argv = _argv(path, "claude_cli", ["auth", "status"], env)
    with runtime.process(argv, env=env, cwd=cwd, timeout=_STATUS_TIMEOUT) as process:
        if process.process.stdin is not None:
            process.close_stdin()
        stdout, stderr, code = run_to_eof(process)
    payload = _parse_auth_status(stdout, stderr, code)
    if payload.get("loggedIn") is False or payload.get("authMethod") == "none":
        raise ProviderFailure("login_required", "cli_setup_login_required")
    method = payload.get("authMethod")
    if method == "claude.ai" and payload.get("loggedIn") is True:
        return payload
    if method in {"api_key", "api_key_helper", "third_party"}:
        raise ProviderFailure("account_unverified", "cli_setup_account_route_blocked")
    raise ProviderFailure("account_unverified", "cli_setup_account_unverified")


def _claude_catalog(runtime, path: str, cwd: Path) -> list[str]:
    env = _cli_environment("claude_cli", runtime.environ)
    argv = _argv(path, "claude_cli", [
        "--print", "--input-format", "stream-json", "--output-format", "stream-json",
        "--verbose", "--safe-mode", "--tools", "", "--strict-mcp-config", "--mcp-config",
        _CLAUDE_EMPTY_MCP_CONFIG, "--settings", '{"disableAllHooks":true}',
        "--no-session-persistence",
    ], env)
    try:
        with runtime.process(argv, env=env, cwd=cwd, timeout=_STATUS_TIMEOUT) as process:
            process.write((json.dumps({
                "type": "control_request", "request_id": "setup_catalog",
                "request": {"subtype": "initialize", "hooks": None},
            }, separators=(",", ":")) + "\n").encode("utf-8"))
            lines = ProcessLines(process)
            models: list[str] | None = None
            while models is None:
                runtime.check_cancelled()
                item = lines.next_line(0.2)
                if item is None:
                    if lines.eof == {"stdout", "stderr"}:
                        break
                    continue
                stream, line = item
                if stream != "stdout" or not line.strip():
                    continue
                frame = decode_object(line)
                if frame.get("type") != "control_response":
                    if frame.get("type") == "control_request":
                        break
                    continue
                response = frame.get("response")
                if not isinstance(response, dict) or response.get("request_id") != "setup_catalog":
                    break
                result = response.get("response")
                if response.get("subtype") != "success" or not isinstance(result, dict):
                    break
                models = _models(result.get("models"), "value")
            if models is not None:
                # Initialize metadata is complete here; there is no user turn
                # whose print-job exit status should gate the model catalog.
                # Leaving the context cancels and verifies the owned process.
                return models
            if process.process.stdin is not None:
                process.close_stdin()
            trailing, _diagnostic = lines.drain()
            code = process.wait()
            if trailing or code != 0:
                return []
            return models or []
    except (ProcessCancelled, ProcessTimeout, ProcessError):
        raise
    except Exception:
        return []


def _codex_startup_config(runtime, path: str, cwd: Path, env: dict[str, str]) -> None:
    argv = _argv(
        path, "codex_cli", codex_app_server_cli_args(startup_config=True), env,
    )
    try:
        with runtime.process(
            argv, env=env, cwd=cwd, timeout=_STATUS_TIMEOUT,
            max_output_bytes=512 * 1024,
        ) as process:
            read_codex_startup_config(process)
    except CodexCliUpdateRequired:
        raise ProviderFailure("update_required", "cli_setup_update_cli") from None
    except CodexCliNetworkError:
        raise ProviderFailure("network_error", "cli_setup_network_error") from None
    except CodexCliInvalidConfig as exc:
        raise ProviderFailure(
            "account_route_blocked", "cli_setup_codex_config_rejected",
            config_field=exc.field, config_line=exc.line,
        ) from None
    except AccountRouteError:
        raise ProviderFailure("account_unverified", "cli_setup_account_route_blocked") from None


def _codex_account(runtime, path: str, cwd: Path) -> dict:
    env = _cli_environment("codex_cli", runtime.environ)
    try:
        require_absolute_account_root("codex_cli", env)
    except AccountRouteError:
        raise ProviderFailure("account_unverified", "cli_setup_account_route_blocked") from None
    _codex_startup_config(runtime, path, cwd, env)
    argv = _argv(path, "codex_cli", codex_app_server_cli_args(), env)
    with runtime.process(argv, env=env, cwd=cwd, timeout=_STATUS_TIMEOUT) as process:
        lines = ProcessLines(process)

        def send(value: dict) -> None:
            process.write((json.dumps(value, separators=(",", ":")) + "\n").encode("utf-8"))

        def rpc(request_id: int, method: str, params: dict) -> dict:
            send({"id": request_id, "method": method, "params": params})
            notifications = 0
            diagnostics = []
            while notifications <= _RPC_MAX_NOTIFICATIONS:
                item = lines.next_line(0.2)
                if item is None:
                    if lines.eof == {"stdout", "stderr"}:
                        break
                    continue
                stream, line = item
                if stream == "stderr":
                    diagnostics.append(line[:2048])
                    continue
                if not line.strip():
                    continue
                frame = decode_object(line)
                if frame.get("id") == request_id:
                    if "error" in frame:
                        error = frame.get("error")
                        raise _classify(json.dumps(error, default=str), login=True)
                    result = frame.get("result")
                    if not isinstance(result, dict):
                        raise ProtocolError("Codex account returned an invalid response.")
                    return result
                if "id" in frame:
                    raise ProtocolError("Codex returned an unexpected account response.")
                if "method" not in frame:
                    raise ProtocolError("Codex returned an invalid account notification.")
                notifications += 1
            raise _classify(" ".join(diagnostics), login=True)

        initialized = rpc(0, "initialize", {
            "clientInfo": {"name": "callimachus", "title": "Callimachus", "version": "3.0.0"},
            "capabilities": {"experimentalApi": True},
        })
        if initialized.get("serverInfo") is not None and not isinstance(initialized.get("serverInfo"), dict):
            raise ProtocolError("Codex returned invalid server information.")
        send({"method": "initialized", "params": {}})
        effective_config = rpc(1, "config/read", {"includeLayers": False})
        effective_requirements = rpc(2, "configRequirements/read", {})
        try:
            validate_codex_live_config(effective_config, effective_requirements)
        except AccountRouteError:
            raise ProviderFailure("account_unverified", "cli_setup_account_route_blocked") from None
        result = rpc(3, "account/read", {"refreshToken": False})
        account = result.get("account")
        models: list[str] = []
        if isinstance(account, dict) and account.get("type") == "chatgpt":
            cursor = None
            seen_cursors = set()
            try:
                for page in range(5):
                    params = {"limit": 100, "includeHidden": False}
                    if cursor is not None:
                        params["cursor"] = cursor
                    catalog = rpc(page + 4, "model/list", params)
                    rows = catalog.get("data")
                    if rows != []:
                        models.extend(_models(rows, "model"))
                    cursor = catalog.get("nextCursor")
                    if cursor is None:
                        break
                    if not isinstance(cursor, str) or not cursor or len(cursor) > 2048 or cursor in seen_cursors:
                        raise ProtocolError("Codex returned invalid model catalog pagination.")
                    seen_cursors.add(cursor)
                else:
                    raise ProtocolError("Codex model catalog exceeded its page limit.")
            except (ProcessCancelled, ProcessTimeout, ProcessError):
                raise
            except Exception:
                # Catalog discovery is optional and never proves authentication.
                models = []
        if process.process.stdin is not None:
            process.close_stdin()
        trailing, diagnostic = lines.drain()
        code = process.wait()
        if trailing or code != 0:
            raise _classify(diagnostic, login=True)
    account = result.get("account")
    if isinstance(account, dict) and account.get("type") == "chatgpt":
        return {**result, "models": list(dict.fromkeys(models))}
    if isinstance(account, dict) and account.get("type") in {"apiKey", "api_key", "external"}:
        raise ProviderFailure("account_unverified", "cli_setup_account_route_blocked")
    if result.get("requiresOpenaiAuth") is True or (
        isinstance(account, dict) and account.get("type") == "none"
    ):
        raise ProviderFailure("login_required", "cli_setup_login_required")
    raise ProviderFailure("account_unverified", "cli_setup_account_unverified")


def _agy_catalog(runtime, path: str, cwd: Path) -> list[str]:
    env = _cli_environment("antigravity_cli", runtime.environ)
    try:
        require_antigravity_account_route(env)
        _agy_hook_guard(cwd, env)
    except Exception:
        return []
    argv = _argv(path, "antigravity_cli", ["models"], env)
    try:
        with runtime.process(argv, env=env, cwd=cwd, timeout=_STATUS_TIMEOUT) as process:
            if process.process.stdin is not None:
                process.close_stdin()
            stdout, _stderr, code = run_to_eof(process)
        if code != 0:
            return []
        return _agy_parse_models(stdout.decode("utf-8"))
    except (ProcessCancelled, ProcessTimeout, ProcessError):
        raise
    except (OSError, UnicodeError, _CatalogError, ValueError):
        return []


def inspect(runtime) -> dict:
    if not _supported_runtime():
        raise ProviderFailure("unsupported", "cli_setup_unsupported")
    provider = runtime.provider
    env = _cli_environment(provider, runtime.environ)
    path = _path(provider, runtime.environ)
    if path is None:
        return {"state": "missing", "installed": False, "authenticated": False}
    with runtime.workspace("inspect") as cwd:
        if provider == "codex_cli":
            account = _codex_account(runtime, path, cwd)
            return {
                "state": "authenticated", "installed": True, "authenticated": True,
                "models": account.get("models", []),
            }
        elif provider == "claude_cli":
            _claude_status(runtime, path, cwd)
            return {
                "state": "authenticated", "installed": True, "authenticated": True,
                "models": _claude_catalog(runtime, path, cwd),
            }
        else:
            try:
                require_antigravity_account_route(env)
                _agy_hook_guard(cwd, env)
            except AccountRouteError as exc:
                raise _failure_for_route(exc, provider) from None
            except Exception:
                raise ProviderFailure("account_unverified", "cli_setup_account_unverified") from None
            # A catalog is useful for choosing a model but is not account proof.
            models = _agy_catalog(runtime, path, cwd)
            return {
                "state": "account_unverified", "installed": True,
                "authenticated": False, "models": models,
            }
    return {"state": "account_unverified", "installed": True, "authenticated": False}


def _check_model(provider: str, model: str | None) -> str:
    if not isinstance(model, str) or not model.strip():
        raise ProviderFailure("model_required", "cli_setup_choose_model")
    value = model.strip()
    if provider == "antigravity_cli":
        good = bool(_AGY_MODEL.fullmatch(value)) and "-" in value
    else:
        good = bool(_MODEL.fullmatch(value))
    if not good:
        raise ProviderFailure("model_unavailable", "cli_setup_model_unavailable")
    return value


def _verify_codex(runtime, path: str, cwd: Path, model: str) -> None:
    env = _cli_environment("codex_cli", runtime.environ)
    _codex_account(runtime, path, cwd)
    args = [
        "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
        "--sandbox", "read-only", "--model", model, "--json",
        "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
    ]
    for feature in (
        "shell_tool", "unified_exec", "apps", "multi_agent",
        "remote_plugin", "hooks",
    ):
        args.extend(("--disable", feature))
    args.append("-")
    argv = _argv(path, "codex_cli", args, env)
    with runtime.process(argv, env=env, cwd=cwd, timeout=_PROBE_TIMEOUT, max_output_bytes=256 * 1024) as process:
        process.write((_PROBE_PROMPT + "\n").encode("utf-8"))
        process.close_stdin()
        lines = ProcessLines(process)
        assistant_messages = []
        completed = False
        diagnostics = []
        while not (completed and lines.eof == {"stdout", "stderr"}):
            runtime.check_cancelled()
            item = lines.next_line(0.2)
            if item is None:
                if lines.eof == {"stdout", "stderr"}:
                    break
                continue
            stream, line = item
            if stream == "stderr":
                if len(diagnostics) < 64:
                    diagnostics.append(line[:2048])
                continue
            if not line.strip():
                continue
            frame = decode_object(line)
            if frame.get("model") is not None and frame.get("model") != model:
                raise ProviderFailure("model_unavailable", "cli_setup_model_unavailable")
            event = frame.get("type")
            if event in {"thread.started", "turn.started", "item.started", "item.delta"}:
                item_data = frame.get("item")
                item_type = item_data.get("type") if isinstance(item_data, dict) else None
                if item_type is not None and item_type not in {"agent_message", "user_message", "reasoning"}:
                    raise ProviderFailure("error", "cli_setup_model_response_unverified")
                continue
            if event == "item.completed":
                item_data = frame.get("item")
                if not isinstance(item_data, dict):
                    raise ProtocolError("Codex returned an invalid completed item.")
                kind = item_data.get("type")
                if kind in {"user_message", "reasoning"}:
                    continue
                if kind != "agent_message":
                    raise ProviderFailure("error", "cli_setup_model_response_unverified")
                message = item_data.get("text")
                if not isinstance(message, str) or assistant_messages:
                    raise ProtocolError("Codex returned an ambiguous assistant response.")
                assistant_messages.append(message)
                continue
            if event == "turn.completed":
                completed = True
                continue
            if event in {"error", "turn.failed"}:
                raise _classify(json.dumps(frame, default=str))
            raise ProtocolError("Codex returned an unsupported verification event.")
        trailing_stdout, diagnostic = lines.drain()
        code = process.wait()
        if code != 0:
            diagnostics.append(diagnostic)
            raise _classify("\n".join(diagnostics))
        if trailing_stdout or not completed or assistant_messages != [_PROBE_TOKEN]:
            raise ProviderFailure("error", "cli_setup_model_response_unverified")


def _verify_claude(runtime, path: str, cwd: Path, model: str) -> None:
    env = _cli_environment("claude_cli", runtime.environ)
    try:
        require_claude_account_route(cwd, env)
    except AccountRouteError as exc:
        raise _failure_for_route(exc, "claude_cli") from None
    _claude_status(runtime, path, cwd)
    # This capability probe is the one setup spawn that is not an OwnedProcess
    # (a bounded --help/--version run); it is guarded by the session's env check.
    runtime.require_scrubbed_environment(env)
    try:
        require_permission_prompts_support(path, env, cwd, inherit=False)
    except ClaudeCliCapabilityError as exc:
        if exc.update_required:
            raise ProviderFailure("update_required", "cli_setup_update_cli") from None
        raise ProviderFailure("error", "cli_setup_error") from None
    args = [
        "-p", "--model", model, "--output-format", "json", "--max-turns", "1",
        "--safe-mode", "--tools", "", "--strict-mcp-config", "--mcp-config", _CLAUDE_EMPTY_MCP_CONFIG,
        "--no-session-persistence", "--permission-prompts", "none",
    ]
    argv = _argv(path, "claude_cli", args, env)
    with runtime.process(argv, env=env, cwd=cwd, timeout=_PROBE_TIMEOUT, max_output_bytes=256 * 1024) as process:
        process.write((_PROBE_PROMPT + "\n").encode("utf-8"))
        process.close_stdin()
        stdout, stderr, code = run_to_eof(process)
    unverified_response = ProviderFailure("error", "cli_setup_model_response_unverified")
    try:
        response = decode_object(stdout.decode("utf-8"))
    except (UnicodeError, ProtocolError):
        if code != 0:
            raise _classify(safe_text(stderr + stdout)) from None
        raise unverified_response from None
    if code != 0:
        raise _classify(safe_text(stderr + stdout))
    if response.get("is_error") is True or response.get("error") is not None:
        raise _classify(json.dumps(response, default=str))
    if response.get("result") != _PROBE_TOKEN:
        raise unverified_response
    usage = response.get("modelUsage")
    if not isinstance(usage, dict) or len(usage) != 1:
        raise unverified_response
    reported_name, details = next(iter(usage.items()))
    if not isinstance(reported_name, str) or not isinstance(details, dict):
        raise unverified_response
    canonical = details.get("canonicalModel")
    if canonical is not None and (
        not isinstance(canonical, str) or not _MODEL.fullmatch(canonical)
    ):
        raise unverified_response
    provider = details.get("provider")
    if provider is not None and provider != "firstParty":
        raise ProviderFailure("account_unverified", "cli_setup_account_route_blocked")
    output_tokens = details.get("outputTokens")
    if type(output_tokens) is not int or output_tokens < 1:
        raise unverified_response

    actual_model = canonical or reported_name
    if actual_model == model:
        return
    families = _CLAUDE_ALIAS_FAMILIES.get(model.casefold())
    actual = _CLAUDE_MODEL_FAMILY.fullmatch(actual_model)
    if families is None or actual is None or actual.group(1) not in families:
        # Aliases may resolve to a concrete current model. Only the family
        # mappings documented by Claude Code are accepted; unknown aliases
        # and remapped concrete selections remain unverified as mismatches.
        raise ProviderFailure("model_unavailable", "cli_setup_model_unavailable")


def _verify_antigravity(runtime, path: str, cwd: Path, model: str) -> None:
    env = _cli_environment("antigravity_cli", runtime.environ)
    try:
        require_antigravity_account_route(env)
        _agy_hook_guard(cwd, env)
    except AccountRouteError as exc:
        raise _failure_for_route(exc, "antigravity_cli") from None
    except Exception:
        raise ProviderFailure("account_unverified", "cli_setup_account_unverified") from None
    agent_dir = cwd / ".agents" / "agents"
    try:
        agent_dir.mkdir(parents=True, exist_ok=True)
        agent = agent_dir / f"{_AGY_AGENT}.md"
        agent.write_text(
            "---\n"
            f"name: {_AGY_AGENT}\n"
            "description: Callimachus one-turn account verification.\n"
            "mainAgent: true\n"
            "tools: []\n"
            "inheritCustomizations: false\n"
            "excludeDefaultComponents: true\n"
            "---\n"
            "Reply with the exact verification text requested by the user.\n",
            encoding="utf-8", newline="\n",
        )
    except OSError:
        raise ProviderFailure("error", "cli_setup_error") from None
    try:
        _agy_hook_guard(cwd, env)
    except Exception:
        raise ProviderFailure("account_unverified", "cli_setup_account_route_blocked") from None
    argv = _argv(path, "antigravity_cli", [
        "--agent", _AGY_AGENT, "--model", model,
        "--input-format", "stream-json", "--output-format", "stream-json",
        "--print-timeout", "2m",
    ], env)
    with runtime.process(argv, env=env, cwd=cwd, timeout=_PROBE_TIMEOUT, max_output_bytes=256 * 1024) as process:
        lines = ProcessLines(process)
        init = _next_json_line(runtime, lines)
        try:
            _agy_validate_init(init, model=model, cwd=cwd)
        except ConfigError:
            raise ProviderFailure("account_unverified", "cli_setup_account_unverified") from None
        process.write((json.dumps({
            "event": "user", "message": {"content": _PROBE_PROMPT}
        }, separators=(",", ":")) + "\n").encode("utf-8"))
        seen_user = False
        terminal = None
        while terminal is None:
            runtime.check_cancelled()
            event = _next_json_line(runtime, lines)
            try:
                _agy_validate_model(event, model)
            except ConfigError:
                raise ProviderFailure("model_unavailable", "cli_setup_model_unavailable") from None
            if event.get("event") == "step_update":
                step = event.get("step_update")
                if not isinstance(step, dict) or "tool_info" in step or "subagent_info" in step or step.get("step_type") == "tool":
                    raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
                if step.get("step_type") not in {"user_input", "agent_response", "checkpoint"}:
                    raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
                if step.get("step_type") == "user_input":
                    if seen_user or step.get("state") != "DONE":
                        raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
                    seen_user = True
                if "text_delta" in step and not isinstance(step["text_delta"], str):
                    raise ProtocolError("Antigravity returned invalid response text.")
                continue
            if event.get("event") == "result" and isinstance(event.get("result"), dict):
                terminal = event["result"]
                continue
            raise ProtocolError("Antigravity returned an unsupported verification event.")
        process.close_stdin()
        if not seen_user:
            raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
        if terminal.get("status") != "SUCCESS":
            try:
                failure = _agy_result_failure(terminal)
            except Exception:
                raise ProviderFailure("account_unverified", "cli_setup_account_unverified") from None
            if isinstance(failure, AuthError):
                raise ProviderFailure("login_required", "cli_setup_login_required")
            if isinstance(failure, RateLimitError):
                error = terminal.get("error")
                normalized = error.casefold().replace("_", " ").replace("-", " ") if isinstance(error, str) else ""
                explicit_quota = any(
                    hint in normalized for hint in ("quota exceeded", "quota exhausted", "account quota")
                )
                state = "quota_exhausted" if explicit_quota else "rate_limited"
                key = "cli_setup_quota_exhausted" if state == "quota_exhausted" else "cli_setup_rate_limited"
                raise ProviderFailure(state, key)
            if isinstance(failure, ConfigError):
                if str(failure) == "The selected Antigravity model is unavailable.":
                    raise ProviderFailure("model_unavailable", "cli_setup_model_unavailable")
                raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
            raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
        if terminal.get("response") != _PROBE_TOKEN:
            raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
        trailing, diagnostic = lines.drain()
        code = process.wait()
        if trailing or code != 0:
            raise _classify(diagnostic or "Antigravity verification failed.")


def _next_json_line(runtime, lines: ProcessLines) -> dict:
    diagnostics = []
    while True:
        runtime.check_cancelled()
        item = lines.next_line(0.2)
        if item is None:
            if lines.eof == {"stdout", "stderr"}:
                if diagnostics:
                    raise _classify(" ".join(diagnostics))
                raise ProviderFailure("account_unverified", "cli_setup_account_unverified")
            continue
        stream, line = item
        if stream == "stderr":
            if len(diagnostics) < 64:
                diagnostics.append(line[:1024])
            continue
        if not line.strip():
            continue
        try:
            return decode_object(line)
        except ProtocolError:
            if diagnostics:
                raise _classify(" ".join(diagnostics)) from None
            raise


def verify(runtime) -> dict:
    if not _supported_runtime():
        raise ProviderFailure("unsupported", "cli_setup_unsupported")
    model = _check_model(runtime.provider, runtime.model)
    path = _path(runtime.provider, runtime.environ)
    if path is None:
        return {"state": "missing", "installed": False, "authenticated": False}
    with runtime.workspace("verify") as cwd:
        if runtime.provider == "codex_cli":
            _verify_codex(runtime, path, cwd, model)
        elif runtime.provider == "claude_cli":
            _verify_claude(runtime, path, cwd, model)
        else:
            _verify_antigravity(runtime, path, cwd, model)
    return {
        "state": "verified", "installed": True, "authenticated": True,
        "models": [model],
    }
