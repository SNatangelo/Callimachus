"""Environment policy for provider-CLI setup children.

Setup children (vendor CLIs and the downloaded vendor installer) must never
inherit Callimachus-managed settings or saved secrets. Two pure functions
implement the policy; the template reader is the only I/O.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import os

from core.app.runtime_paths import settings_template_file
from core.app.settings.credentials import _ASSIGNMENT, is_secret_setting


MANAGED_PREFIXES = ("CITATION_VERIFIER_", "CALLIMACHUS_")

# Exact names kept for the downloaded installer on every platform.
_INSTALLER_NAMES = frozenset({
    "PATH", "HOME", "USERPROFILE", "USER", "LOGNAME", "USERNAME", "SHELL",
    "LANG", "LANGUAGE", "TERM", "TZ", "TMPDIR", "TEMP", "TMP",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "NODE_EXTRA_CA_CERTS",
    "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "CODEX_HOME", "CLAUDE_CONFIG_DIR",
})
_INSTALLER_PREFIXES = ("LC_", "XDG_")

# Pinned by tests: the system variables the Windows installer may see.
WINDOWS_REQUIRED_NAMES = frozenset({
    "SystemRoot", "windir", "ComSpec", "PATHEXT", "APPDATA", "LOCALAPPDATA",
    "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
    "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS", "PSModulePath",
    "SystemDrive",
})
# Harmless additions kept as well (no credentials, locations/identity only).
WINDOWS_EXTRA_NAMES = frozenset({
    "HOMEDRIVE", "HOMEPATH", "USERDOMAIN", "COMPUTERNAME", "PUBLIC",
    "ALLUSERSPROFILE", "CommonProgramFiles", "CommonProgramFiles(x86)",
    "CommonProgramW6432", "PROCESSOR_ARCHITEW6432", "__CF_USER_TEXT_ENCODING",
})


class ManagedSettingsUnavailable(RuntimeError):
    """The settings template could not be read; fail closed."""


def _fold(windows: bool):
    return str.casefold if windows else str


def managed_setting_names() -> frozenset[str]:
    """Read every name declared in the settings template (fail closed)."""
    try:
        lines = settings_template_file().read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        raise ManagedSettingsUnavailable(
            "The settings template is unavailable."
        ) from None
    return frozenset(
        match.group("name") for line in lines
        if (match := _ASSIGNMENT.match(line)) is not None
    )


def _is_scrubbed(key: str, managed: set[str], prefixes: tuple[str, ...], fold) -> bool:
    return (
        fold(key) in managed
        or is_secret_setting(key)
        or is_secret_setting(key.upper())
        or fold(key).startswith(prefixes)
    )


def scrub_managed_settings(
    environ: Mapping[str, str], template_names: Iterable[str],
    *, windows: bool | None = None,
) -> dict[str, str]:
    """Drop template-declared, secret-shaped and Callimachus-prefixed names."""
    fold = _fold(os.name == "nt" if windows is None else windows)
    managed = {fold(name) for name in template_names}
    prefixes = tuple(fold(prefix) for prefix in MANAGED_PREFIXES)
    return {
        key: value for key, value in environ.items()
        if not _is_scrubbed(key, managed, prefixes, fold)
    }


def scrubbed_names_with_values(
    environ: Mapping[str, str], template_names: Iterable[str],
    *, windows: bool | None = None,
) -> list[str]:
    """Names the scrub policy removes that still carry a non-empty value.

    Empty values are allowed: a provider's own key names are blanked, not removed.
    """
    fold = _fold(os.name == "nt" if windows is None else windows)
    managed = {fold(name) for name in template_names}
    prefixes = tuple(fold(prefix) for prefix in MANAGED_PREFIXES)
    return sorted(
        key for key, value in environ.items()
        if value and _is_scrubbed(key, managed, prefixes, fold)
    )


def installer_environment(
    environ: Mapping[str, str], *, windows: bool | None = None,
) -> dict[str, str]:
    """Reduce an environment to the strict allowlist for the vendor installer."""
    windows = os.name == "nt" if windows is None else windows
    fold = _fold(windows)
    names = set(_INSTALLER_NAMES)
    if windows:
        names |= WINDOWS_REQUIRED_NAMES | WINDOWS_EXTRA_NAMES
    exact = {fold(name) for name in names}
    prefixes = tuple(fold(prefix) for prefix in _INSTALLER_PREFIXES)
    return {
        key: value for key, value in environ.items()
        if fold(key) in exact or fold(key).startswith(prefixes)
    }
