"""Process-local account-route guards shared by setup and Verify CLIs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import plistlib
import re
import stat
import sys
from collections.abc import Mapping
from urllib.parse import urlsplit


# Seconds a descendant may keep the status pipes open after the status command
# exited. The command prints one small JSON document before exiting, so its
# output is complete at exit; 2 s only absorbs scheduling delay on a busy
# machine, well inside the 12 s status deadline.
_STATUS_EXIT_GRACE = 2.0
CODEX_NATIVE_PROVIDER = "openai"
CODEX_NATIVE_CHATGPT_BASE_URL = "https://chatgpt.com/backend-api/"
_CODEX_APP_SERVER_OVERRIDES = (
    ("model_provider", '"openai"'),
    ("openai_base_url", '""'),
    ("chatgpt_base_url", f'"{CODEX_NATIVE_CHATGPT_BASE_URL}"'),
    ("sandbox_mode", '"read-only"'),
    ("approval_policy", '"never"'),
)


def codex_app_server_cli_args(*, startup_config: bool = False) -> list[str]:
    args = ["app-server", "--strict-config"]
    if startup_config:
        args.append("--print-startup-config")
    for key, value in _CODEX_APP_SERVER_OVERRIDES:
        args.extend(("-c", f"{key}={value}"))
    return args


def codex_app_server_args(path: str, environ: Mapping[str, str], *, startup_config: bool = False) -> list[str]:
    """Build the pinned native-account app-server invocation supported by Codex 0.164+."""
    from core.infra._local_executables import cli_argv

    return cli_argv([path, *codex_app_server_cli_args(startup_config=startup_config)], environ)


def _official_chatgpt_base_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == "chatgpt.com"
        and parts.port in (None, 443)
        and not parts.username and not parts.password
        and parts.path.rstrip("/") == "/backend-api"
        and not parts.query and not parts.fragment
    )


def _validate_codex_requirements(value: object) -> None:
    if value is None:
        return
    if not isinstance(value, dict):
        raise AccountRouteError("Codex returned invalid account-route requirements.")
    provider = value.get("modelProvider")
    if provider is not None and provider != CODEX_NATIVE_PROVIDER:
        raise AccountRouteError("Managed Codex settings require a non-native provider route.")
    base_url = value.get("chatgptBaseUrl")
    if base_url is not None and not _official_chatgpt_base_url(base_url):
        raise AccountRouteError("Managed Codex settings require a non-native ChatGPT route.")
    methods = value.get("allowedLoginMethods")
    if not isinstance(methods, list) or any(not isinstance(item, str) for item in methods):
        raise AccountRouteError("Codex did not attest the allowed account login methods.")
    if "chatgpt" not in methods:
        raise AccountRouteError("Managed Codex settings do not permit ChatGPT account login.")


def validate_codex_startup_config(value: object) -> None:
    """Fail closed unless the v0.164 startup snapshot permits native ChatGPT routing."""
    if not isinstance(value, dict) or not isinstance(value.get("appServerVersion"), str):
        raise AccountRouteError("Codex returned an invalid startup-configuration response.")
    version = value["appServerVersion"]
    match = re.fullmatch(r"(?:codex-cli )?(\d+)\.(\d+)\.(\d+)(?:[-+][0-9A-Za-z.-]+)?", version)
    if match is None:
        raise AccountRouteError("Codex startup version could not be validated safely.")
    if tuple(int(part) for part in match.groups()) < (0, 164, 0):
        raise CodexCliUpdateRequired("The installed Codex CLI is too old for native account checks.")
    if "configRequirements" not in value:
        raise AccountRouteError("Codex omitted its startup account-route requirements.")
    response = value["configRequirements"]
    if not isinstance(response, dict) or "requirements" not in response:
        raise AccountRouteError("Codex returned invalid startup account-route requirements.")
    _validate_codex_requirements(response["requirements"])


def validate_codex_live_config(config_response: object, requirements_response: object) -> None:
    """Check effective app-server config and managed requirements before account/catalog reads."""
    if not isinstance(config_response, dict):
        raise AccountRouteError("Codex returned invalid effective account-route configuration.")
    config = config_response.get("config")
    # ConfigReadResponse exposes the serialized Config fields as snake_case;
    # ConfigRequirementsReadResponse uses camelCase for its protocol fields.
    if not isinstance(config, dict) or config.get("model_provider") != CODEX_NATIVE_PROVIDER:
        raise AccountRouteError("Effective Codex configuration does not select the native provider.")
    if "openai_base_url" in config and config["openai_base_url"] not in (None, ""):
        raise AccountRouteError("Effective Codex configuration selects a custom OpenAI route.")
    if "chatgpt_base_url" in config and not _official_chatgpt_base_url(config["chatgpt_base_url"]):
        raise AccountRouteError("Effective Codex configuration selects a non-native ChatGPT route.")
    if not isinstance(requirements_response, dict) or "requirements" not in requirements_response:
        raise AccountRouteError("Codex did not attest effective managed account-route requirements.")
    _validate_codex_requirements(requirements_response["requirements"])


class AccountRouteError(ValueError):
    """A CLI's effective settings could select a non-native account route."""


class CodexCliUpdateRequired(AccountRouteError):
    """Installed Codex lacks a required, non-generative account-probe capability."""


class CodexCliNetworkError(AccountRouteError):
    """Codex could not retrieve startup policy because its network request failed."""


class CodexCliInvalidConfig(AccountRouteError):
    """An unsupported field identified by the CLI's strict startup check."""

    def __init__(self, field: str, line: int):
        super().__init__("Codex rejected an unknown field in config.toml.")
        self.field = field
        self.line = line


def _codex_invalid_config(output: bytes) -> CodexCliInvalidConfig | None:
    try:
        payload = json.loads(output.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError):
        return None
    error = payload.get("error") if isinstance(payload, dict) else None
    detail = error.get("data") if isinstance(error, dict) else None
    if not isinstance(detail, dict):
        return None
    line = detail.get("line")
    message = detail.get("detail")
    if type(line) is not int or not 1 <= line <= 1_000_000 or not isinstance(message, str):
        return None
    match = re.search(
        r"\bunknown configuration field\s+[`'\x22 ]{0,8}"
        r"([A-Za-z_][A-Za-z0-9_.-]{0,63})(?=[`'\x22\s]|$)",
        message,
        re.I,
    )
    return CodexCliInvalidConfig(match[1], line) if match else None


def _codex_startup_config(path: str, env: Mapping[str, str], cwd: str | os.PathLike[str]) -> None:
    from core.infra.cli_process import OwnedProcess

    try:
        process = OwnedProcess(
            codex_app_server_args(path, env, startup_config=True),
            env=env, cwd=cwd, timeout=12.0, max_output_bytes=512 * 1024,
        )
    except Exception:
        raise AccountRouteError("Codex startup configuration could not be checked safely.") from None
    try:
        with process:
            read_codex_startup_config(process)
    except AccountRouteError:
        raise
    except Exception:
        raise AccountRouteError("Codex startup configuration could not be checked safely.") from None


def read_codex_startup_config(process) -> None:
    """Read the non-generative startup snapshot from an already-owned process."""
    stdout = bytearray()
    stderr = bytearray()
    done = False
    try:
        if process.process.stdin is not None:
            process.close_stdin()
        process.drain(
            lambda stream, chunk: (stdout if stream == "stdout" else stderr).extend(chunk),
            exit_grace=_STATUS_EXIT_GRACE,
        )
        code = process.wait()
        done = True
        diagnostic = bytes(stderr).decode("utf-8", errors="replace").casefold()
        if code != 0:
            argument_rejection = any(phrase in diagnostic for phrase in (
                "unexpected argument", "unknown argument", "unrecognized argument",
                "unknown option", "unrecognized option", "unsupported option",
            ))
            required_option = any(flag in diagnostic for flag in (
                "--print-startup-config", "--strict-config", "'-c'", '"-c"', "`-c`",
            ))
            if argument_rejection and required_option:
                raise CodexCliUpdateRequired("The installed Codex CLI lacks a required account-check option.")
            invalid_config = _codex_invalid_config(bytes(stdout))
            if invalid_config is not None:
                raise invalid_config
            if any(hint in diagnostic for hint in (
                "could not resolve", "failed to fetch", "network error", "connection refused",
                "connection reset", "timed out", "tls error", "certificate error",
            )):
                raise CodexCliNetworkError("Codex could not retrieve startup account-route policy.")
            raise AccountRouteError("Codex startup configuration could not be attested safely.")
        try:
            payload = json.loads(bytes(stdout).decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeError, ValueError):
            raise AccountRouteError("Codex returned invalid startup configuration JSON.") from None
        validate_codex_startup_config(payload)
    except AccountRouteError:
        raise
    except Exception:
        raise AccountRouteError("Codex startup configuration could not be checked safely.") from None
    finally:
        if not done:
            process.cancel()
            try:
                process.wait()
            except Exception:
                pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON property.")
        result[key] = value
    return result


def codex_account_type(path: str, environ: Mapping[str, str], cwd: str | os.PathLike[str]) -> str | None:
    """Read Codex account mode with the same profile used by account-only exec."""
    from core.infra.cli_process import OwnedProcess

    require_absolute_account_root("codex_cli", environ)
    env = account_environment("codex_cli", environ)
    _codex_startup_config(path, env, cwd)
    try:
        process = OwnedProcess(
            codex_app_server_args(path, env),
            env=env, cwd=cwd, timeout=12.0, max_output_bytes=512 * 1024,
        )
    except Exception:
        raise AccountRouteError("Codex account mode could not be checked safely.") from None
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    eof: set[str] = set()
    diagnostics = []
    done = False

    def send(value: dict) -> None:
        payload = json.dumps(value, separators=(",", ":"), ensure_ascii=True) + "\n"
        process.write(payload.encode("utf-8"))

    def frame_for(request_id: int) -> dict:
        notifications = 0
        while notifications <= 128:
            record = _take_codex_line(buffers, eof)
            if record is None:
                if eof == {"stdout", "stderr"}:
                    raise AccountRouteError("Codex closed before returning its account mode.")
                item = process.read_chunk(0.2)
                if item is None:
                    continue
                name, chunk = item
                if not chunk:
                    eof.add(name)
                else:
                    buffers[name].extend(chunk)
                    if len(buffers[name]) > 65536:
                        raise AccountRouteError("Codex account protocol exceeded its safe size limit.")
                    if name == "stderr" and len(diagnostics) < 64:
                        diagnostics.append(chunk[:1024].decode("utf-8", errors="replace"))
                continue
            stream, line = record
            if stream == "stderr":
                if len(diagnostics) < 64:
                    diagnostics.append(line[:1024])
                continue
            try:
                value = json.loads(line, object_pairs_hook=_unique_object)
            except (UnicodeError, ValueError):
                raise AccountRouteError("Codex account protocol returned invalid JSON.") from None
            if not isinstance(value, dict):
                raise AccountRouteError("Codex account protocol returned an invalid response.")
            if value.get("id") == request_id:
                if "error" in value:
                    raise AccountRouteError("Codex rejected its native account-mode check.")
                result = value.get("result")
                if not isinstance(result, dict):
                    raise AccountRouteError("Codex returned an invalid account-mode response.")
                return result
            if "id" in value or "method" not in value:
                raise AccountRouteError("Codex returned an unexpected account-mode response.")
            notifications += 1
        raise AccountRouteError("Codex sent too many account-mode notifications.")

    try:
        send({"id": 0, "method": "initialize", "params": {
            "clientInfo": {"name": "callimachus", "title": "Callimachus", "version": "3.0.0"},
            "capabilities": {"experimentalApi": True},
        }})
        initialized = frame_for(0)
        if initialized.get("serverInfo") is not None and not isinstance(initialized.get("serverInfo"), dict):
            raise AccountRouteError("Codex returned invalid account-mode server information.")
        send({"method": "initialized", "params": {}})
        send({"id": 1, "method": "config/read", "params": {"includeLayers": False}})
        effective_config = frame_for(1)
        send({"id": 2, "method": "configRequirements/read", "params": {}})
        effective_requirements = frame_for(2)
        validate_codex_live_config(effective_config, effective_requirements)
        send({"id": 3, "method": "account/read", "params": {"refreshToken": False}})
        account_result = frame_for(3)
        if process.process.stdin is not None:
            process.close_stdin()
        trailing = False
        while eof != {"stdout", "stderr"}:
            record = _take_codex_line(buffers, eof)
            if record is not None:
                stream, line = record
                if stream == "stdout" and line.strip():
                    trailing = True
                continue
            item = process.read_chunk(0.2)
            if item is None:
                continue
            name, chunk = item
            if not chunk:
                eof.add(name)
            else:
                if name == "stdout" and chunk.strip():
                    trailing = True
                buffers[name].extend(chunk)
        code = process.wait()
        done = True
        if trailing or code != 0:
            raise AccountRouteError("Codex account-mode protocol did not close cleanly.")
        account = account_result.get("account")
        if isinstance(account, dict) and isinstance(account.get("type"), str):
            return account["type"]
        if account_result.get("requiresOpenaiAuth") is True:
            return "none"
        return None
    except AccountRouteError:
        raise
    except Exception:
        raise AccountRouteError("Codex account mode could not be checked safely.") from None
    finally:
        if not done:
            process.cancel()
            try:
                process.wait()
            except Exception:
                pass


def _take_codex_line(buffers: dict[str, bytearray], eof: set[str]) -> tuple[str, str] | None:
    for name in ("stdout", "stderr"):
        buffer = buffers[name]
        index = buffer.find(b"\n")
        if index >= 0:
            raw = bytes(buffer[:index]).rstrip(b"\r")
            del buffer[:index + 1]
            try:
                return name, raw.decode("utf-8")
            except UnicodeError:
                raise AccountRouteError("Codex account protocol returned invalid text.") from None
        if name in eof and buffer:
            raw = bytes(buffer)
            buffer.clear()
            try:
                return name, raw.decode("utf-8")
            except UnicodeError:
                raise AccountRouteError("Codex account protocol returned invalid text.") from None
    return None


def claude_auth_status(
    argv: list[str], environ: Mapping[str, str], cwd: str | os.PathLike[str],
) -> tuple[dict, int]:
    """Read bounded JSON from the official status command without a generation."""
    from core.infra.cli_process import OwnedProcess

    try:
        process = OwnedProcess(
            argv, env=environ, cwd=cwd, timeout=12.0, max_output_bytes=256 * 1024,
        )
    except Exception:
        raise AccountRouteError("Claude Code account mode could not be checked safely.") from None
    stdout = bytearray()
    stderr = bytearray()
    done = False
    try:
        if process.process.stdin is not None:
            process.close_stdin()
        process.drain(
            lambda stream, chunk: (stdout if stream == "stdout" else stderr).extend(chunk),
            exit_grace=_STATUS_EXIT_GRACE,
        )
        code = process.wait()
        done = True
        try:
            status = json.loads(bytes(stdout).decode("utf-8"), object_pairs_hook=_unique_object)
        except (UnicodeError, ValueError):
            raise AccountRouteError("Claude Code returned invalid account-status JSON.") from None
        if not isinstance(status, dict):
            raise AccountRouteError("Claude Code returned an invalid account status.")
        return status, code
    except AccountRouteError:
        raise
    except Exception:
        raise AccountRouteError("Claude Code account mode could not be checked safely.") from None
    finally:
        if not done:
            process.cancel()
            try:
                process.wait()
            except Exception:
                pass


_BLOCKED_ENV = {
    "codex_cli": frozenset({
        "OPENAI_API_KEY", "OPENAI_AUTH_TOKEN", "OPENAI_BASE_URL", "OPENAI_API_BASE",
        "CODEX_API_KEY", "CODEX_BASE_URL", "AZURE_OPENAI_API_KEY",
    }),
    "claude_cli": frozenset({
        "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
        "ANTHROPIC_VERTEX_PROJECT_ID", "ANTHROPIC_VERTEX_REGION",
        "ANTHROPIC_BEDROCK_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN", "AWS_BEARER_TOKEN_BEDROCK", "AWS_PROFILE",
        "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_OAUTH_ACCESS_TOKEN",
        "CLOUDSDK_AUTH_ACCESS_TOKEN", "CLOUDSDK_CORE_PROJECT",
        "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_REGION",
    }),
    "antigravity_cli": frozenset({
        "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GEMINI_BASE_URL",
        "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_VERTEX_AI",
        "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_REGION",
        "GOOGLE_CLOUD_QUOTA_PROJECT", "GOOGLE_APPLICATION_CREDENTIALS",
        "GCLOUD_PROJECT", "CLOUDSDK_CORE_PROJECT", "CLOUDSDK_AUTH_ACCESS_TOKEN",
        "GOOGLE_OAUTH_ACCESS_TOKEN", "AGY_ADC_AUTH",
    }),
}


def account_environment(provider: str, environ: Mapping[str, str]) -> dict[str, str]:
    """Copy an effective environment while blanking API/cloud route selectors."""
    blocked = _BLOCKED_ENV.get(provider)
    if blocked is None:
        raise AccountRouteError("Unsupported CLI account provider.")
    normalized = {name.casefold() for name in blocked}
    result = {
        str(key): ("" if str(key).casefold() in normalized else str(value))
        for key, value in environ.items()
    }
    for name in blocked:
        result.setdefault(name, "")
    return result


def require_absolute_account_root(provider: str, environ: Mapping[str, str]) -> None:
    """Reject relative profile roots whose active auth cache is ambiguous."""
    key = {"codex_cli": "CODEX_HOME", "claude_cli": "CLAUDE_CONFIG_DIR"}.get(provider)
    if key is None:
        return
    value = environ.get(key, "")
    if not isinstance(value, str) or not value.strip():
        return
    try:
        if not Path(value).expanduser().is_absolute():
            raise AccountRouteError("The CLI account profile path must be absolute.")
    except (OSError, RuntimeError):
        raise AccountRouteError("The CLI account profile path could not be validated.") from None


def _read_json(path: Path) -> dict | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise AccountRouteError("A CLI account settings file could not be checked safely.") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_size > 256 * 1024:
        raise AccountRouteError("A CLI account settings file is ambiguous or oversized.")
    try:
        with path.open("rb") as source:
            raw = source.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise AccountRouteError("A CLI account settings file is oversized.")
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except AccountRouteError:
        raise
    except (OSError, UnicodeError, ValueError):
        raise AccountRouteError("A CLI account settings file is malformed or unreadable.") from None
    if not isinstance(value, dict):
        raise AccountRouteError("A CLI account settings file has an unknown shape.")
    return value


_CLAUDE_ROUTE_FIELDS = frozenset({
    "apikeyhelper", "apikey", "anthropicapikey", "anthropicauthtoken",
    "claudecodeoauthtoken", "anthropicbaseurl", "baseurl", "apiurl",
    "provider", "modelprovider", "usebedrock", "usevertex", "usefoundry",
    "awsregion", "vertexprojectid", "vertexregion", "bedrockbaseurl",
})
_CLAUDE_ROUTE_ENV = _BLOCKED_ENV["claude_cli"]


def _contains_claude_route(value: object, depth: int = 0) -> bool:
    if depth > 32:
        raise AccountRouteError("Claude account settings are too deeply nested to validate.")
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = str(key).casefold().replace("_", "").replace("-", "")
            if lowered in _CLAUDE_ROUTE_FIELDS:
                return True
            if lowered == "env" and isinstance(child, dict):
                if any(str(env_key).casefold() in {name.casefold() for name in _CLAUDE_ROUTE_ENV}
                       for env_key in child):
                    return True
            if _contains_claude_route(child, depth + 1):
                return True
    elif isinstance(value, list):
        return any(_contains_claude_route(item, depth + 1) for item in value)
    return False


def _contains_claude_managed_hooks(value: object, depth: int = 0) -> bool:
    if depth > 32:
        raise AccountRouteError("Claude managed settings are too deeply nested to validate.")
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = str(key).casefold().replace("_", "").replace("-", "")
            if lowered in {"hooks", "statusline", "filesuggestion"} and child not in ({}, [], "", None, False):
                return True
            if _contains_claude_managed_hooks(child, depth + 1):
                return True
    elif isinstance(value, list):
        return any(_contains_claude_managed_hooks(item, depth + 1) for item in value)
    return False


def _managed_settings_directory(environ: Mapping[str, str]) -> Path | None:
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    if sys.platform == "win32":
        program_files = environ.get("ProgramFiles") or environ.get("PROGRAMFILES") or r"C:\Program Files"
        return Path(program_files) / "ClaudeCode"
    if sys.platform.startswith("linux"):
        return Path("/etc/claude-code")
    return None


def _claude_managed_settings(environ: Mapping[str, str]) -> list[dict]:
    values: list[dict] = []
    directory = _managed_settings_directory(environ)
    if directory is not None:
        base = _read_json(directory / "managed-settings.json")
        if base is not None:
            values.append(base)
        fragments = directory / "managed-settings.d"
        try:
            info = fragments.lstat()
        except FileNotFoundError:
            info = None
        except OSError:
            raise AccountRouteError("Claude managed settings could not be checked safely.") from None
        if info is not None:
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise AccountRouteError("Claude managed settings directory is ambiguous.")
            try:
                with os.scandir(fragments) as entries:
                    files = sorted(
                        (Path(item.path) for item in entries if item.name.casefold().endswith(".json")),
                        key=lambda path: path.name.casefold(),
                    )
            except OSError:
                raise AccountRouteError("Claude managed settings could not be checked safely.") from None
            if len(files) > 256:
                raise AccountRouteError("Claude managed settings contain too many fragments.")
            for path in files:
                value = _read_json(path)
                if value is not None:
                    values.append(value)

    if sys.platform == "darwin":
        managed_preferences = Path("/Library/Managed Preferences/com.anthropic.claudecode.plist")
        try:
            info = managed_preferences.lstat()
        except FileNotFoundError:
            info = None
        except OSError:
            raise AccountRouteError("Claude managed preferences could not be checked safely.") from None
        if info is not None:
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_size > 256 * 1024:
                raise AccountRouteError("Claude managed preferences are ambiguous or oversized.")
            try:
                with managed_preferences.open("rb") as stream:
                    raw = stream.read(256 * 1024 + 1)
                settings = plistlib.loads(raw)
            except (OSError, ValueError, plistlib.InvalidFileException):
                raise AccountRouteError("Claude managed preferences could not be checked safely.") from None
            if not isinstance(settings, dict):
                raise AccountRouteError("Claude managed preferences have an unknown shape.")
            nested = settings.get("Settings")
            values.append(nested if isinstance(nested, dict) else settings)

    if sys.platform == "win32":
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, r"SOFTWARE\Policies\ClaudeCode") as key:
                        raw, _kind = winreg.QueryValueEx(key, "Settings")
                except FileNotFoundError:
                    continue
                except OSError:
                    raise AccountRouteError("Claude managed registry settings could not be checked safely.") from None
                if not isinstance(raw, str) or len(raw.encode("utf-8")) > 256 * 1024:
                    raise AccountRouteError("Claude managed registry settings are ambiguous or oversized.")
                try:
                    value = json.loads(raw, object_pairs_hook=_unique_object)
                except ValueError:
                    raise AccountRouteError("Claude managed registry settings are malformed.") from None
                if not isinstance(value, dict):
                    raise AccountRouteError("Claude managed registry settings have an unknown shape.")
                values.append(value)
        except ImportError:
            raise AccountRouteError("Claude managed registry settings could not be checked safely.") from None
    return values


def _home(environ: Mapping[str, str]) -> Path:
    raw = (environ.get("USERPROFILE") if os.name == "nt" else environ.get("HOME"))
    raw = raw or environ.get("HOME") or environ.get("USERPROFILE")
    try:
        return Path(raw).expanduser() if raw else Path.home()
    except (OSError, RuntimeError):
        raise AccountRouteError("The CLI account home could not be resolved safely.") from None


def require_claude_account_route(cwd: str | os.PathLike[str], environ: Mapping[str, str]) -> None:
    """Reject API helpers and provider overrides in active Claude settings."""
    require_absolute_account_root("claude_cli", environ)
    home = _home(environ)
    config_dir = environ.get("CLAUDE_CONFIG_DIR")
    config_root = Path(config_dir).expanduser() if isinstance(config_dir, str) and config_dir.strip() else home / ".claude"
    candidates = [
        config_root / "settings.json",
        config_root / "managed-settings.json",
    ]
    try:
        current = Path(cwd).resolve()
    except OSError:
        raise AccountRouteError("The Claude workspace path could not be validated.") from None
    for _ in range(64):
        project = current / ".claude"
        candidates.extend((project / "settings.json", project / "settings.local.json"))
        parent = current.parent
        if parent == current:
            break
        current = parent
    else:
        raise AccountRouteError("The Claude workspace path is too deep to validate.")
    seen = set()
    for path in candidates:
        # Different spellings may resolve to the same active file.
        identity = os.path.normcase(os.path.abspath(path))
        if identity in seen:
            continue
        seen.add(identity)
        settings = _read_json(path)
        if settings is not None and _contains_claude_route(settings):
            raise AccountRouteError("Claude settings select an API helper or a non-account provider route.")
    for settings in _claude_managed_settings(environ):
        if _contains_claude_route(settings):
            raise AccountRouteError("Claude managed settings select an API helper or a non-account provider route.")
        if _contains_claude_managed_hooks(settings):
            raise AccountRouteError("Claude managed hooks or status commands are not allowed for this verification.")


def require_antigravity_account_route(environ: Mapping[str, str]) -> None:
    """Reject explicit Antigravity API/provider/ADC selectors in active settings."""
    home = _home(environ)
    settings = _read_json(home / ".gemini" / "antigravity-cli" / "settings.json")
    shared = _read_json(home / ".gemini" / "config" / "config.json")
    blocked = {
        "modelprovider", "modelproviders", "apikey", "apikeyfile", "baseurl",
        "endpoint", "vertex", "vertexai", "adc", "credentials",
    }
    pending = [(settings, 0), (shared, 0)]
    visited = 0
    while pending:
        value, depth = pending.pop()
        if value is None:
            continue
        visited += 1
        if visited > 4096 or depth > 32:
            raise AccountRouteError("Antigravity account settings are too large to validate safely.")
        if isinstance(value, dict):
            for key, child in value.items():
                normalized = str(key).casefold().replace("_", "").replace("-", "")
                if normalized in blocked:
                    raise AccountRouteError("Antigravity settings select an API, ADC, or custom provider route.")
                if normalized == "enableadc" and child is True:
                    raise AccountRouteError("Antigravity ADC authentication is not a native account route.")
                if normalized in {"authtype", "authenticationtype"} and isinstance(child, str):
                    if child.casefold() not in {"oauth-personal", "oauth-business"}:
                        raise AccountRouteError("Antigravity settings select a non-account authentication route.")
                if normalized == "auth" and isinstance(child, dict):
                    auth_type = child.get("type")
                    if isinstance(auth_type, str) and auth_type.casefold() not in {"oauth-personal", "oauth-business"}:
                        raise AccountRouteError("Antigravity settings select a non-account authentication route.")
                pending.append((child, depth + 1))
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
