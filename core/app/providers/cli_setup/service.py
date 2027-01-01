"""Application coordinator for installing, signing in to, and verifying CLIs."""
from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType
import functools
import os
import re
import threading
import uuid
from typing import Any

from core.app.providers.cli_setup import (
    _environment, _login, _providers, _version_probe, _workspace,
)
from core.app.providers.cli_setup._protocol import run_to_eof
from core.app.providers.cli_setup._providers import ProviderFailure
from core.app.providers.cli_setup.install import (
    download_installer,
    execute_installer,
    installer_for,
)
from core.app.providers.cli_setup.update_failure import (
    NPM_UPDATE_FAILED, shown_output, update_failure,
)
from core.infra.cli_accounts import AccountRouteError
from core.infra.cli_process import (
    OwnedProcess,
    ProcessCancelled,
    ProcessError,
    ProcessTimeout,
)
from core.app.runtime_paths import loaded_environment_names, private_work_root
from core.infra._local_executables import npm_claude_modules


_ALIASES = {"antigravity": "antigravity_cli"}
_MODEL_KEYS = {
    "codex_cli": "CODEX_CLI_MODEL",
    "claude_cli": "CLAUDE_CLI_MODEL",
    "antigravity_cli": "ANTIGRAVITY_CLI_MODEL",
}
_VALID_PROVIDERS = frozenset(_MODEL_KEYS)
_WORKSPACE_PURPOSES = ("inspect", "login", "account", "update", "verify")
# Purposes whose process may be released alive (release_on_success): its cwd
# can still be in use at cleanup, so the cleanup is best-effort and swept later.
_RELEASING_PURPOSES = frozenset({"login", "update"})
_INSTALL_STAGE_PREFIX = "cli-setup-"
_CODE = re.compile(r"[\x20-\x7e]{1,256}\Z")
_CODEX_CONFIG_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}\Z")
_ALLOWED_STATES = frozenset({
    "missing", "login_required", "authenticated", "verified", "cancelled",
    "unsupported", "error", "quota_exhausted", "rate_limited",
    "model_unavailable", "account_denied", "account_unverified", "network_error",
    "account_route_blocked",
    "update_required", "installing", "updating", "logging_in", "verifying",
    "checking", "auth", "model_required",
})


def _with_installer_sha256(result: dict[str, Any], digest: object) -> dict[str, Any]:
    """Record the digest of an installer script that was executed."""
    if isinstance(digest, str) and _SHA256_HEX.fullmatch(digest):
        return {**result, "installer_sha256": digest}
    return result


class CliSetupSession:
    """One provider/model snapshot with cancellable blocking actions."""

    def __init__(
        self, provider: str, model: str | None, updates: Mapping[str, str] | None,
        *, environ: Mapping[str, str] | None = None,
    ) -> None:
        provider = _ALIASES.get(provider, provider) if isinstance(provider, str) else ""
        self.provider = provider
        self.model = model.strip() if isinstance(model, str) and model.strip() else None
        merged = {str(key): str(value) for key, value in os.environ.items()}
        if environ is not None:
            merged.update({str(key): str(value) for key, value in environ.items()})
        # Children never inherit Callimachus-managed settings or saved secrets.
        # If the template is unreadable the session holds no environment at all
        # and every action fails closed before a child can start.
        # Names this process loaded itself (dotenv, vault) are dropped whatever
        # their current value or shape, including when they return via ``environ``.
        self._environment_blocked = False
        self._scrubbed_names: frozenset[str] = frozenset()
        try:
            self._scrubbed_names = (
                _environment.managed_setting_names() | loaded_environment_names()
            )
            self._environ = _environment.scrub_managed_settings(
                merged, self._scrubbed_names,
            )
        except _environment.ManagedSettingsUnavailable:
            self._environ = {}
            self._environment_blocked = True
        self._lock = threading.RLock()
        self._code_lock = threading.RLock()
        self._cancelled = threading.Event()
        self._active_process: OwnedProcess | None = None
        self._busy = False
        self._awaiting_code = False
        self._code_used = False
        self._code_challenge_id: str | None = None
        self._state = "start"
        self._last_result: dict[str, Any] = {}

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def snapshot(self) -> Mapping[str, Any]:
        with self._lock:
            value = {
                "provider": self.provider,
                "model": self.model,
                "state": self._state,
                "busy": self._busy,
                "cancelled": self._cancelled.is_set(),
                "result": dict(self._last_result),
            }
        return MappingProxyType(value)

    @property
    def environ(self) -> dict[str, str]:
        return dict(self._environ)

    def _emit(self, emit: Callable[[dict], None] | None, state: str, **fields: Any) -> None:
        if state not in _ALLOWED_STATES:
            state = "error"
        with self._lock:
            self._state = state
        event = {"state": state}
        message_key = fields.pop("message_key", None)
        if isinstance(message_key, str) and re.fullmatch(r"[a-z0-9_]{1,80}", message_key):
            event["message_key"] = message_key
        for key in (
            "installed", "authenticated", "auth_url", "code", "code_mode",
            "code_length", "challenge_id", "models", "opened_by_cli",
        ):
            if key not in fields:
                continue
            value = fields[key]
            if key in {"installed", "authenticated"} and type(value) is not bool:
                continue
            if key == "opened_by_cli" and value is not True:
                continue
            if key in {"auth_url", "code", "code_mode"} and not isinstance(value, str):
                continue
            if key == "challenge_id" and (
                not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value)
            ):
                continue
            if key == "code_length" and (type(value) is not int or not 1 <= value <= 256):
                continue
            if key == "models" and not isinstance(value, list):
                continue
            event[key] = value
        if emit is not None:
            emit(event)

    def emit(self, state: str, **fields: Any) -> None:
        """Emit a fixed provider progress/auth event through the active worker."""
        self._emit(self._current_emit, state, **fields)

    def _result(
        self, state: str, *, installed: bool | None = None,
        authenticated: bool | None = None, message_key: str | None = None,
        models: list[str] | None = None, config_field: str | None = None,
        config_line: int | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "state": state,
            "provider": self.provider,
            "model": self.model,
        }
        if installed is not None:
            result["installed"] = installed
        if authenticated is not None:
            result["authenticated"] = authenticated
        if message_key:
            result["message_key"] = message_key
        if models is not None:
            result["models"] = list(models)
        if (
            self.provider == "codex_cli"
            and state == "account_route_blocked"
            and message_key == "cli_setup_codex_config_rejected"
            and isinstance(config_field, str)
            and _CODEX_CONFIG_FIELD.fullmatch(config_field)
            and type(config_line) is int
            and 1 <= config_line <= 1_000_000
        ):
            result["config_field"] = config_field
            result["config_line"] = config_line
        return result

    def _provider_failure_result(
        self, exc: ProviderFailure, *, installed: bool | None,
        authenticated: bool | None, message_key: str | None = None,
    ) -> dict[str, Any]:
        return self._result(
            exc.state, installed=installed, authenticated=authenticated,
            message_key=message_key or exc.message_key,
            config_field=exc.config_field, config_line=exc.config_line,
        )

    def _publish_result(self, result: dict[str, Any], emit: Callable[[dict], None] | None) -> dict:
        kept = {key: value for key, value in result.items() if key != "cli_output"}
        with self._lock:
            self._state = result["state"]
            self._last_result = dict(kept)
        event = {key: value for key, value in kept.items() if key not in {"provider", "model"}}
        if emit is not None and result["state"] not in {"cancelled"}:
            emit(event)
        return result

    @contextmanager
    def workspace(self, purpose: str):
        if purpose not in _WORKSPACE_PURPOSES:
            raise ProcessError("Invalid CLI setup workspace purpose.")
        tolerant = purpose in _RELEASING_PURPOSES
        try:
            root = private_work_root() / ".cli-setup"
            root.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                root.chmod(0o700)
            scratch = _workspace.create_scratch(root, f"{purpose}-", tolerant=tolerant)
            cwd = Path(scratch.name).resolve()
        except OSError:
            raise ProcessError("A private CLI setup workspace could not be created.") from None
        try:
            try:
                yield cwd
            except OSError:
                raise ProcessError("A private CLI setup workspace could not be created.") from None
        finally:
            try:
                _workspace.cleanup_scratch(scratch, tolerant=tolerant)
            except OSError:
                raise ProcessError("A private CLI setup workspace could not be removed.") from None

    def _sweep_stale_workspaces(self) -> None:
        """Remove leftovers of released helpers from earlier sessions; never raises."""
        try:
            base = private_work_root()
            _workspace.sweep_stale(
                base / ".cli-setup", [f"{purpose}-" for purpose in _WORKSPACE_PURPOSES],
            )
            _workspace.sweep_stale(base / ".cli-setup-install", [_INSTALL_STAGE_PREFIX])
        except Exception:
            pass

    def require_scrubbed_environment(self, env: Mapping[str, str]) -> None:
        """Single choke point: no child starts with a managed or secret value."""
        if self._environment_blocked or _environment.scrubbed_names_with_values(
            env, self._scrubbed_names,
        ):
            raise ProcessError("The CLI child environment is not clean.")

    @contextmanager
    def process(
        self, argv: list[str], *, env: Mapping[str, str], cwd: Path,
        timeout: float, max_output_bytes: int = 1024 * 1024,
        release_on_success: bool = False,
    ):
        self.check_cancelled()
        self.require_scrubbed_environment(env)
        # Only the setup actions that may leave a helper running pass True.
        options = {"release_on_success": True} if release_on_success else {}
        try:
            process = OwnedProcess(
                argv, env=env, cwd=cwd, timeout=timeout,
                max_output_bytes=max_output_bytes, **options,
            )
        except ProcessError:
            raise
        try:
            with process:
                with self._lock:
                    if self._cancelled.is_set():
                        process.cancel()
                        raise ProcessCancelled("The CLI setup was cancelled.")
                    if self._active_process is not None:
                        process.cancel()
                        raise ProcessError("Another CLI setup process is still active.")
                    self._active_process = process
                yield process
        finally:
            with self._lock:
                if self._active_process is process:
                    self._active_process = None
            with self._code_lock:
                self._awaiting_code = False
                self._code_used = False

    def check_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise ProcessCancelled("The CLI setup was cancelled.")

    def begin_auth_challenge(self) -> str:
        with self._code_lock:
            if self._code_challenge_id is not None and not self._code_used:
                return self._code_challenge_id
            self._code_challenge_id = uuid.uuid4().hex
            return self._code_challenge_id

    def request_code_input(self, challenge_id: str | None = None) -> str:
        with self._code_lock:
            if self._awaiting_code:
                return self._code_challenge_id or ""
            if challenge_id is not None and challenge_id != self._code_challenge_id:
                self._code_challenge_id = challenge_id
            if self._code_challenge_id is None or self._code_used:
                self._code_challenge_id = uuid.uuid4().hex
            self._awaiting_code = True
            self._code_used = False
            challenge_id = self._code_challenge_id
        # Emission occurs after the lock is released so a UI callback can
        # synchronously submit the value without deadlocking the worker.
        event = {
            "state": "auth", "code_mode": "input", "challenge_id": challenge_id,
        }
        callback = self._current_emit
        if callback is not None:
            callback(event)
        return challenge_id

    @property
    def _current_emit(self):
        return getattr(self, "_emit_callback", None)

    @property
    def code_submitted(self) -> bool:
        with self._code_lock:
            return self._code_used

    def submit_code(self, code: str) -> bool:
        if not isinstance(code, str):
            return False
        value = code.strip()
        if not value or not _CODE.fullmatch(value):
            return False
        with self._code_lock:
            process = self._active_process
            if not self._awaiting_code or self._code_used or process is None or self._cancelled.is_set():
                return False
            self._awaiting_code = False
            self._code_used = True
        try:
            process.write((value + "\n").encode("ascii"))
            return True
        except (UnicodeError, ProcessCancelled, ProcessError):
            return False

    def cancel(self) -> None:
        with self._lock:
            self._cancelled.set()
            process = self._active_process
        with self._code_lock:
            self._awaiting_code = False
        if process is not None:
            process.cancel()

    def _install(
        self, emit: Callable[[dict], None] | None, *, replace_npm: bool = False,
    ) -> dict:
        """``replace_npm``: the user asked to leave a Claude copy installed by npm."""
        if replace_npm and self.provider != "claude_cli":
            return self._result("unsupported", message_key="cli_setup_unsupported")
        env = _environment.installer_environment(
            _providers._cli_environment(self.provider, self._environ),
        )
        try:
            source = installer_for(self.provider)
        except AccountRouteError:
            return self._result("unsupported", installed=False, authenticated=False,
                                message_key="cli_setup_unsupported")
        if source is None:
            return self._result("unsupported", installed=False, authenticated=False,
                                message_key="cli_setup_unsupported")
        existing = _providers._path(self.provider, self._environ)
        before = None
        if replace_npm:
            # The one install beside a CLI that answers, and only beside npm's.
            if existing is not None:
                if npm_claude_modules(existing) is None:
                    return self._inspect_after_package_action(emit)
                before = _version_probe.probe_version(self, existing)
        elif existing is not None:
            try:
                probed = _version_probe.probe_version(self, existing)
            except ProcessCancelled:
                raise
            except ProcessTimeout:
                # A CLI that merely timed out is not known to be broken.
                return self._result("network_error", installed=True, authenticated=False,
                                    message_key="cli_setup_timeout")
            except ProcessError:
                # The probe could not be run safely (for example the child
                # environment guard refused it): never install over the CLI.
                return self._result("error", installed=True, authenticated=False,
                                    message_key="cli_setup_process_error")
            if probed is not None:
                return self._inspect_after_package_action(emit)
            # The binary is there but does not answer ``--version`` (a failed
            # update can leave it so): run the verified installer over it.
        # A switch that fails leaves the npm copy where it was.
        kept = replace_npm and existing is not None
        self._emit(emit, "installing")
        try:
            try:
                raw, installer_sha256 = download_installer(source, cancelled=self._cancelled)
            except ConnectionError:
                return self._result("network_error", installed=kept, authenticated=False,
                                    message_key="cli_setup_download_failed")
            self.check_cancelled()
            self.require_scrubbed_environment(env)
            stage = private_work_root() / ".cli-setup-install"
            code = execute_installer(
                self.provider, source, raw, environ=env, staging_root=stage,
                process_factory=functools.partial(OwnedProcess, release_on_success=True),
                process_callback=self._set_active_process,
            )
        except InterruptedError:
            raise ProcessCancelled("The CLI installation was cancelled.") from None
        except (ValueError, OSError, ProviderFailure):
            return self._result("error", installed=kept, authenticated=False,
                                message_key="cli_setup_install_failed")
        self.check_cancelled()
        if code != 0:
            installed = _providers._path(self.provider, self._environ) is not None
            return _with_installer_sha256(
                self._result("error", installed=installed, authenticated=False,
                             message_key="cli_setup_install_failed"),
                installer_sha256,
            )
        if replace_npm:
            return _with_installer_sha256(
                self._judge_switch(emit, before), installer_sha256,
            )
        result = self._inspect_after_package_action(emit)
        if result.get("state") == "missing":
            result = self._result("error", installed=False, authenticated=False,
                                  message_key="cli_setup_install_failed")
        return _with_installer_sha256(result, installer_sha256)

    def _judge_switch(
        self, emit: Callable[[dict], None] | None,
        before: _version_probe.InstalledCli | None,
    ) -> dict:
        """A switch counts only when the app now finds a copy outside npm, by version."""
        path = _providers._path(self.provider, self._environ)
        key = "cli_setup_switch_not_used"
        if path is not None and npm_claude_modules(path) is None:
            after = _version_probe.probe_version(self, path)
            if after is None:
                key = "cli_setup_install_failed"
            elif before is None or after.version >= before.version:
                # Part of an update: it stops here too, without a sign-in.
                return self._inspect_after_package_action(emit, sign_in=False)
        return self._result("error", installed=path is not None, authenticated=False,
                            message_key=key)

    def _inspect_after_package_action(
        self, emit: Callable[[dict], None] | None, *, sign_in: bool = True,
    ) -> dict:
        try:
            result = _providers.inspect(self)
        except ProviderFailure as exc:
            if exc.state != "login_required" or not sign_in:
                return self._provider_failure_result(
                    exc, installed=True, authenticated=False,
                )
            result = None
        if result is not None and not (
            sign_in and self.provider == "antigravity_cli"
            and result.get("state") == "account_unverified"
        ):
            return result
        self._emit(emit, "logging_in")
        try:
            return _login.login(self)
        except ProviderFailure as exc:
            return self._provider_failure_result(
                exc, installed=_providers._path(self.provider, self._environ) is not None,
                authenticated=False,
            )

    def _update(self, emit: Callable[[dict], None] | None) -> dict:
        env = _providers._cli_environment(self.provider, self._environ)
        path = _providers._path(self.provider, self._environ)
        if path is None:
            return self._result("missing", installed=False, authenticated=False,
                                message_key="cli_setup_missing")
        argv = _providers._argv(path, self.provider, ["update"], env)
        self._emit(emit, "updating")
        with self.workspace("update") as cwd:
            try:
                with self.process(
                    argv, env=env, cwd=cwd, timeout=900.0,
                    max_output_bytes=1024 * 1024, release_on_success=True,
                ) as process:
                    if process.process.stdin is not None:
                        process.close_stdin()
                    stdout, stderr, code = run_to_eof(process)
            except ProcessCancelled:
                raise
            except ProcessTimeout:
                return self._result("network_error", installed=True, authenticated=False,
                                    message_key="cli_setup_timeout")
            except ProcessError:
                return self._result("error", installed=True, authenticated=False,
                                    message_key="cli_setup_process_error")
        if code != 0:
            failure = update_failure(stdout, stderr, npm_copy=(
                self.provider == "claude_cli" and npm_claude_modules(path) is not None
                and installer_for(self.provider) is not None
            ))
            result = self._result(
                failure.state, installed=_providers._path(self.provider, self._environ) is not None,
                authenticated=False, message_key=failure.message_key,
            )
            if failure.message_key == NPM_UPDATE_FAILED:
                result["switch_available"] = True
            # For the open window only: ``_publish_result`` keeps it out of the
            # events and of the session snapshot.
            return {**result, "cli_output": shown_output(stdout, stderr, self._environ)}
        # An update never starts a sign-in: the user asked only for the update.
        try:
            result = self._inspect_after_package_action(emit, sign_in=False)
        except ProcessTimeout:
            if self._cancelled.is_set():
                raise
            # The account check was too slow; the update itself is done.
            result = self._result("network_error", installed=True, authenticated=False,
                                  message_key="cli_setup_timeout")
        if result.get("state") == "missing":
            return self._result("missing", installed=False, authenticated=False,
                                message_key="cli_setup_missing")
        # ``<cli> update`` exited 0: the one proof that the update itself ran
        # through. Every failure path above lacks this key (fail closed).
        return {**result, "update_completed": True}

    def _set_active_process(self, process: OwnedProcess | None) -> None:
        with self._lock:
            if process is not None and self._cancelled.is_set():
                process.cancel()
            self._active_process = process

    def _installed_now(self) -> bool | None:
        try:
            return _providers._path(self.provider, self._environ) is not None
        except Exception:
            return None

    def perform(self, action: str, emit: Callable[[dict], None] | None = None) -> dict:
        if action not in {"inspect", "install", "switch_npm", "update", "login", "verify"}:
            return self._result("unsupported", message_key="cli_setup_unsupported")
        with self._lock:
            if self._busy:
                return self._result("error", message_key="cli_setup_busy")
            self._busy = True
        self._emit_callback = emit
        self._sweep_stale_workspaces()
        try:
            if self.provider not in _VALID_PROVIDERS:
                result = self._result("unsupported", message_key="cli_setup_unsupported")
            elif self._environment_blocked:
                result = self._result("error", message_key="cli_setup_error")
            elif self._cancelled.is_set():
                result = self._result("cancelled")
            elif action == "inspect":
                self._emit(emit, "checking")
                result = _providers.inspect(self)
            elif action in {"install", "switch_npm"}:
                result = self._install(emit, replace_npm=action == "switch_npm")
            elif action == "update":
                result = self._update(emit)
            elif action == "login":
                self._emit(emit, "logging_in")
                result = _login.login(self)
            else:
                if not self.model:
                    result = self._result("model_required", installed=None, authenticated=None,
                                           message_key="cli_setup_choose_model")
                else:
                    self._emit(emit, "verifying")
                    result = _providers.verify(self)
        except ProviderFailure as exc:
            installed = self._installed_now()
            result = self._provider_failure_result(
                exc, installed=installed,
                authenticated=False if installed is not None else None,
            )
        except ProcessCancelled:
            result = self._result("cancelled")
        except ProcessTimeout:
            if self._cancelled.is_set():
                result = self._result("cancelled")
            else:
                installed = self._installed_now() if action in {"install", "switch_npm", "update"} else None
                result = self._result(
                    "network_error", installed=installed,
                    authenticated=False if installed is not None else None,
                    message_key="cli_setup_timeout",
                )
        except ProcessError:
            if self._cancelled.is_set():
                result = self._result("cancelled")
            else:
                installed = self._installed_now() if action in {"install", "switch_npm", "update"} else None
                result = self._result(
                    "error", installed=installed,
                    authenticated=False if installed is not None else None,
                    message_key="cli_setup_process_error",
                )
        except AccountRouteError:
            installed = self._installed_now()
            result = self._result(
                "account_unverified", installed=installed,
                authenticated=False if installed is not None else None,
                message_key="cli_setup_account_route_blocked",
            )
        except Exception:
            if self._cancelled.is_set():
                result = self._result("cancelled")
            else:
                installed = self._installed_now() if action in {"install", "switch_npm", "update"} else None
                result = self._result(
                    "error", installed=installed,
                    authenticated=False if installed is not None else None,
                    message_key="cli_setup_error",
                )
        finally:
            with self._lock:
                self._busy = False
                self._active_process = None
            with self._code_lock:
                self._awaiting_code = False
                self._code_used = False
            self._emit_callback = None
        if self._cancelled.is_set():
            result = self._result("cancelled")
        return self._publish_result(result, emit)


def create_session(
    provider: str,
    model: str | None,
    updates: Mapping[str, str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> CliSetupSession:
    """Create a new immutable provider/model setup snapshot."""
    return CliSetupSession(provider, model, updates, environ=environ)
