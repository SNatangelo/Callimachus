# core/verify/backends/claude_cli.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Claude CLI backend — subprocess via the ``claude`` CLI tool."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from core.app.runtime_paths import private_work_root
from core.infra._local_executables import cli_argv, cli_environment, find_cli
from core.infra.claude_cli_capabilities import (
    ClaudeCliCapabilityError,
    require_permission_prompts_support,
)
from core.infra.cli_accounts import (
    AccountRouteError,
    account_environment,
    claude_auth_status,
    require_claude_account_route,
)
from core.shared.child_window import child_window_flags
from core.verify.backends._chat_transport import llm_timeout, structured_output_schema_value
from core.verify.backends._registry import BackendSpec, register
from core.verify.backends.errors import AuthError, ConfigError, cli_failure_error, cli_timeout_error


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON property.")
        result[key] = value
    return result


def _resolve_cli() -> str:
    exe = find_cli("claude")
    if exe is None:
        raise ConfigError("Claude CLI was not found in supported installation locations.", backend="claude_cli")
    return exe


def _available() -> bool:
    return find_cli("claude") is not None


def _require_native_account(
    path: str, child_env: dict[str, str], cwd: Path | None = None,
) -> None:
    """Require the active Claude profile to be a claude.ai account route."""
    cwd = Path(cwd) if cwd is not None else Path.cwd()
    try:
        require_claude_account_route(cwd, child_env)
        payload, code = claude_auth_status(
            cli_argv([path, "auth", "status"], child_env), child_env, cwd,
        )
    except AccountRouteError:
        raise ConfigError("Claude Code settings select an API helper or non-account provider route.", backend="claude_cli") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ConfigError("Claude Code account mode could not be verified safely.", backend="claude_cli") from None
    if payload.get("loggedIn") is False or payload.get("authMethod") == "none":
        raise AuthError("Claude Code is not signed in with a claude.ai account.", backend="claude_cli")
    if code != 0:
        raise ConfigError("Claude Code account mode could not be verified.", backend="claude_cli")
    if payload.get("loggedIn") is True and payload.get("authMethod") == "claude.ai":
        return
    if payload.get("authMethod") in {"api_key", "api_key_helper", "third_party"}:
        raise ConfigError("Claude Code is using an API or third-party provider; sign in with claude.ai.", backend="claude_cli")
    raise ConfigError("Claude Code account mode could not be verified.", backend="claude_cli")


def _verification_workspace():
    root = private_work_root() / ".cli-setup"
    try:
        root.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            root.chmod(0o700)
        return tempfile.TemporaryDirectory(prefix="verification-", dir=str(root))
    except OSError:
        raise ConfigError(
            "A private Claude verification workspace could not be created.", backend="claude_cli",
        ) from None


def _call_cli(system: str, user: str, model: str | None, max_tokens: int = 1500) -> str:
    # A requested JSON Schema is enforced by the CLI through its own
    # structured-output tool call, which needs one extra turn to complete.
    schema = structured_output_schema_value()
    cmd = [_resolve_cli(), "-p"]
    if model:
        cmd += ["--model", model]
    cmd += [
        "--append-system-prompt", system,
        "--output-format", "json",
        "--max-turns", "1" if schema is None else "2",
        "--safe-mode",
        "--tools", "",
        "--strict-mcp-config",
        "--mcp-config", '{"mcpServers":{}}',
        "--no-session-persistence",
        "--permission-prompts", "none",
    ]
    if schema is not None:
        cmd += ["--json-schema", schema]
    timeout = llm_timeout()
    try:
        child_env = account_environment("claude_cli", cli_environment("claude"))
        with _verification_workspace() as workspace_name:
            cwd = Path(workspace_name).resolve()
            try:
                require_permission_prompts_support(cmd[0], child_env, cwd)
            except ClaudeCliCapabilityError as exc:
                raise ConfigError(str(exc), backend="claude_cli") from None
            _require_native_account(cmd[0], child_env, cwd=cwd)
            p = subprocess.run(
                cli_argv(cmd, child_env), input=user, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout,
                env=child_env, cwd=cwd,
                creationflags=child_window_flags(),
            )
    except subprocess.TimeoutExpired:
        raise cli_timeout_error("claude_cli", timeout)
    if p.returncode != 0:
        raise cli_failure_error("claude_cli", p.returncode, p.stderr, stdout=p.stdout)
    try:
        obj = json.loads(
            p.stdout,
            object_pairs_hook=_unique_json_object if schema is not None else None,
        )
    except ValueError:
        return p.stdout
    if not isinstance(obj, dict):
        return str(obj)
    if schema is not None and "structured_output" in obj:
        # The schema-validated object is the answer; the caller re-validates
        # exactly this serialization.
        return json.dumps(obj["structured_output"], ensure_ascii=False, separators=(",", ":"))
    return obj.get("result", "")


register(BackendSpec(
    name="claude_cli",
    env_key="",  # no API key — relies on claude CLI login
    env_model="CLAUDE_CLI_MODEL",
    available=_available,
    call=_call_cli,
    requires_model=False,
    supports_tools=True,
    auto_priority=70,
    codex_priority=90,
    claude_code_priority=20,
    antigravity_priority=70,
))
