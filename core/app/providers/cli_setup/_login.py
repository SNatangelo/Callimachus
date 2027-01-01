"""Interactive CLI login flow for the setup coordinator."""
from __future__ import annotations

from pathlib import Path
import re
import time
from typing import Any
from urllib.parse import urlsplit

from core.app.providers.cli_setup import _providers
from core.app.providers.cli_setup._protocol import _EXIT_GRACE, safe_text
from core.app.providers.cli_setup._providers import ProviderFailure
from core.infra.cli_accounts import (
    AccountRouteError,
    require_antigravity_account_route,
    require_claude_account_route,
)
from core.infra.cli_process import ProcessCancelled, ProcessError, ProcessTimeout
from core.verify.backends.antigravity_cli import _check_hook_guard as _agy_hook_guard


_AUTH_URL = re.compile(r"https://[^\s\"'<>]+", re.IGNORECASE)
_ANSI_CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_CODEX_DEVICE_CODE = re.compile(
    r"(?im)^\s*\d+\.\s*Enter this one-time code \(expires in 15 minutes\)\s*\r?\n"
    r"\s*([A-Za-z0-9][A-Za-z0-9-]{3,63})\s*$"
)
_SETUP_TIMEOUT = 600.0
_PARTIAL_LINE_LIMIT = 8192
# A URL that ends the pending text is accepted once its stream has been quiet this long.
_URL_QUIET_SECONDS = 1.0
_clock = time.monotonic  # replaced in tests so no test ever sleeps


def _is_trusted_auth_url(provider: str, candidate: str) -> bool:
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").casefold().rstrip(".")
        domains = {
            "codex_cli": ("openai.com", "chatgpt.com"),
            "claude_cli": ("anthropic.com", "claude.ai"),
            "antigravity_cli": ("google.com", "googleusercontent.com", "antigravity.google"),
        }[provider]
        trusted = any(host == domain or host.endswith("." + domain) for domain in domains)
        return (
            parts.scheme == "https" and trusted and not parts.username and not parts.password
            and parts.port in (None, 443) and len(candidate) <= 4096
        )
    except ValueError:
        return False


def _capture_auth_url(
    runtime, provider: str, state: dict, line: str, *, open_end: bool = False,
) -> None:
    # open_end: ``line`` is a still-partial line, so a URL that reaches its very
    # end may be truncated and is skipped; any later character proves it complete.
    for match in _AUTH_URL.finditer(line):
        if open_end and match.end() == len(line):
            continue
        candidate = match.group(0).rstrip(".,);]}")
        if _is_trusted_auth_url(provider, candidate):
            state["auth_url"] = candidate
            challenge_id = runtime.begin_auth_challenge()
            state["challenge_id"] = challenge_id
            # Set only when true: the CLI opens this page itself, so the window must not.
            opened = {"opened_by_cli": True} if state.get("cli_opens_browser") else {}
            runtime.emit(
                "auth", auth_url=candidate, code_mode="automatic", challenge_id=challenge_id, **opened,
            )
            return


def _scan_auth_lines(
    runtime, provider: str, state: dict, text: str, stream: str, *, final: bool = False,
) -> None:
    # Newline-terminated lines are scanned whole. The trailing partial line is
    # held back per stream; a trusted URL inside it counts only once at least one
    # more character follows it (a truncated URL always sits at the very end).
    # A partial line over the limit is dropped entirely up to its next newline,
    # so no tail of it is ever scanned. The first trusted URL wins.
    key, discarding = "url_pending_" + stream, "url_discard_" + stream
    if text and not final:
        state["url_seen_" + stream] = _clock()
    pending = state.get(key, "")
    if state.get(discarding):
        _dropped, newline, text = text.partition("\n")
        if not newline:
            return
        state[discarding] = False
        pending = ""
    lines = (pending + text).split("\n")
    partial = lines.pop()
    if final:
        lines.append(partial)
        partial = ""
    if len(partial) > _PARTIAL_LINE_LIMIT:
        partial = ""
        state[discarding] = True
    state[key] = partial
    for line in lines:
        if state.get("auth_url"):
            return
        _capture_auth_url(runtime, provider, state, line)
    if partial and not state.get("auth_url"):
        _capture_auth_url(runtime, provider, state, partial, open_end=True)


def _flush_auth_urls(runtime, provider: str, state: dict) -> None:
    for stream in ("stdout", "stderr"):
        _scan_auth_lines(runtime, provider, state, "", stream, final=True)


def _idle_auth_urls(runtime, provider: str, state: dict) -> None:
    """Accept a URL that ends a partial line once its stream has gone quiet."""
    if state.get("auth_url"):
        return
    now = _clock()
    for stream in ("stdout", "stderr"):
        pending = state.get("url_pending_" + stream, "")
        if pending and now - state.get("url_seen_" + stream, now) >= _URL_QUIET_SECONDS:
            _capture_auth_url(runtime, provider, state, pending)
            if state.get("auth_url"):
                return


def _login_text(
    runtime, provider: str, text: str, history: str, state: dict, stream: str = "stdout",
) -> str:
    combined = (history + text)[-8192:]
    if runtime.code_submitted:
        # A CLI may keep printing a rolling prompt after stdin was answered.
        # Only a prompt that appears in new output can request another code.
        if not state.get("code_submission_seen"):
            state["code_submission_seen"] = True
            state["post_submit_text"] = text[-2048:]
        else:
            state["post_submit_text"] = (state.get("post_submit_text", "") + text)[-2048:]
        prompt_text = state.get("post_submit_text", "")
    else:
        prompt_text = combined
    _scan_auth_lines(runtime, provider, state, text, stream)

    stripped_prompt = _ANSI_CSI.sub("", prompt_text)
    lower = stripped_prompt.casefold()
    input_prompt = any(hint in lower for hint in (
        "paste the code", "paste code", "enter the code", "enter code",
        "authorization code", "code returned by", "code from your browser",
    ))
    browser_code_prompt = provider == "codex_cli" and "code" in lower and any(
        hint in lower for hint in ("browser", "visit", "open this url", "open this link")
    )
    device_code_prompt = (
        provider == "codex_cli" and "enter this one-time code (expires in 15 minutes)" in lower
    )
    if input_prompt and not browser_code_prompt:
        challenge_id = runtime.request_code_input(state.get("challenge_id"))
        if challenge_id:
            state["challenge_id"] = challenge_id
        state["code_submission_seen"] = False
        state["post_submit_text"] = ""
    elif browser_code_prompt or device_code_prompt:
        match = _CODEX_DEVICE_CODE.search(stripped_prompt) if device_code_prompt else None
        if match and match.group(1) != state.get("display_code"):
            code = match.group(1)
            state["display_code"] = code
            challenge_id = state.get("challenge_id") or runtime.begin_auth_challenge()
            state["challenge_id"] = challenge_id
            runtime.emit(
                "auth", code=code, code_mode="display", auth_url=state.get("auth_url"),
                challenge_id=challenge_id,
            )
    return combined


def _run_login(
    runtime, provider: str, path: str, cwd: Path, codex_args: list[str] | None = None,
) -> tuple[int, str]:
    env = _providers._cli_environment(provider, runtime.environ)
    if provider == "codex_cli":
        args = list(codex_args or ["login"])
    elif provider == "claude_cli":
        try:
            require_claude_account_route(cwd, env)
        except AccountRouteError as exc:
            raise _providers._failure_for_route(exc, provider) from None
        args = ["auth", "login"]
    else:
        try:
            require_antigravity_account_route(env)
            _agy_hook_guard(cwd, env)
        except AccountRouteError as exc:
            raise _providers._failure_for_route(exc, provider) from None
        args = ["acp", "--login"]
    argv = _providers._argv(path, provider, args, env)
    runtime.emit("logging_in", code_mode="automatic")
    output = {"stdout": bytearray(), "stderr": bytearray()}
    # `claude auth login` and `codex login` open the sign-in page themselves;
    # Codex's device flow and Antigravity only print its address.
    auth_state: dict[str, Any] = {
        "cli_opens_browser": provider == "claude_cli" or (provider == "codex_cli" and not codex_args),
    }
    history = ""

    def collect(stream: str, chunk: bytes) -> None:
        nonlocal history
        runtime.check_cancelled()
        output[stream].extend(chunk)
        try:
            text = chunk.decode("utf-8", errors="replace")
        except Exception:
            text = ""
        history = _login_text(runtime, provider, text, history, auth_state, stream)

    with runtime.process(
        argv, env=env, cwd=cwd, timeout=_SETUP_TIMEOUT, max_output_bytes=256 * 1024,
        release_on_success=True,
    ) as process:
        # A browser helper may inherit the pipes and outlive a finished login;
        # once the CLI itself exited, its output gets a bounded grace period.
        process.drain(
            collect, exit_grace=_EXIT_GRACE,
            idle=lambda: _idle_auth_urls(runtime, provider, auth_state),
        )
        runtime.check_cancelled()
        _flush_auth_urls(runtime, provider, auth_state)
        code = process.wait()
    return code, safe_text(bytes(output["stderr"]) + bytes(output["stdout"]))


def login(runtime) -> dict:
    if not _providers._supported_runtime():
        raise ProviderFailure("unsupported", "cli_setup_unsupported")
    path = _providers._path(runtime.provider, runtime.environ)
    if path is None:
        return {"state": "missing", "installed": False, "authenticated": False}
    with runtime.workspace("login") as cwd:
        code, output = _run_login(runtime, runtime.provider, path, cwd)
        if runtime.provider == "codex_cli" and code != 0 and any(hint in output for hint in (
            "failed to open browser", "could not open browser", "unable to launch browser",
            "browser could not be launched",
        )):
            # Browser login is the supported primary route. The documented
            # device flow is an opt-in fallback because organizations may
            # disable the beta feature.
            code, output = _run_login(
                runtime, "codex_cli", path, cwd, ["login", "--device-auth"],
            )
        if runtime.cancelled:
            raise ProcessCancelled("The CLI login was cancelled.")
        if code != 0:
            raise _providers._classify(output, login=True)
        if runtime.provider == "codex_cli":
            with runtime.workspace("account") as account_cwd:
                account = _providers._codex_account(runtime, path, account_cwd)
            return {
                "state": "authenticated", "installed": True, "authenticated": True,
                "models": account.get("models", []),
            }
        if runtime.provider == "claude_cli":
            with runtime.workspace("account") as account_cwd:
                _providers._claude_status(runtime, path, account_cwd)
                try:
                    models = _providers._claude_catalog(runtime, path, account_cwd)
                except ProcessCancelled:
                    raise
                except (ProcessTimeout, ProcessError):
                    # The account is confirmed: a missing list is not a failed sign-in.
                    models = []
            result = {"state": "authenticated", "installed": True, "authenticated": True}
            return {**result, "models": models} if models else result
        # ACP --login is the documented auth-only command, but ACP does not
        # expose the cached account mode without starting a real request.
        return {"state": "account_unverified", "installed": True, "authenticated": False}
