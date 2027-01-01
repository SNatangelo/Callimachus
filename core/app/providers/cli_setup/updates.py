"""Opt-out-free, consent-gated checks for newer vendor CLI releases.

For an installed provider CLI the installed version (``<cli> --version``, run
through the scrubbed setup session) is compared with the version the vendor
publishes. The check is a plain GET with no cookies, credentials, account data
or document content. Every failure means "unknown", never "update available":
the caller shows a notice only for a strictly newer, validated version, and an
update only ever starts after a user click.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import platform
import re
import tempfile
import threading
import time
from typing import Any

from core.app.providers.cli_setup import _providers
from core.app.providers.cli_setup._protocol import ProtocolError, decode_object
from core.app.providers.cli_setup._version_probe import (
    InstalledCli, Version, parse_installed_version, probe_version,
)
from core.app.providers.cli_setup import install
from core.fetch.transport.http_headers import request_headers
from core.infra.cli_process import ProcessError

_LOG = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 24 * 60 * 60
SNOOZE_SECONDS = 7 * 24 * 60 * 60
FETCH_TIMEOUT_SECONDS = 10.0
MAX_BODY_BYTES = 64 * 1024
STATE_FILE_NAME = "cli_update_checks.json"
_STATE_VERSION = 1

# Each group is bounded, so a hostile number never reaches ``int()`` (which
# raises above 4300 digits) and an absurd version is simply "unknown".
_STRICT_VERSION = re.compile(
    r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})"
)
_TAG_PREFIXES = ("rust-v", "v")
_PLATFORM_SYSTEMS = {"Windows": "windows", "Linux": "linux", "Darwin": "darwin"}
_PLATFORM_ARCHES = {
    "x86_64": "amd64", "amd64": "amd64", "arm64": "arm64", "aarch64": "arm64",
}


def _strict(text: object) -> Version | None:
    if not isinstance(text, str):
        return None
    match = _STRICT_VERSION.fullmatch(text.strip())
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _json_object(body: bytes) -> dict[str, Any] | None:
    try:
        return decode_object(body.decode("utf-8"))
    except (UnicodeError, ProtocolError, RecursionError):
        return None


def parse_codex(body: bytes) -> Version | None:
    document = _json_object(body)
    tag = document.get("tag_name") if document is not None else None
    if not isinstance(tag, str):
        return None
    tag = tag.strip()
    for prefix in _TAG_PREFIXES:
        if tag.startswith(prefix):
            tag = tag[len(prefix):]
            break
    return _strict(tag)


def parse_claude(body: bytes) -> Version | None:
    try:
        return _strict(body.decode("utf-8"))
    except UnicodeError:
        return None


def parse_antigravity(body: bytes) -> Version | None:
    document = _json_object(body)
    return _strict(document.get("version")) if document is not None else None


def _fixed_url(url: str) -> Callable[[str, str], str | None]:
    return lambda _system, _machine: url


def _antigravity_url(system: str, machine: str) -> str | None:
    os_name = _PLATFORM_SYSTEMS.get(system)
    arch = _PLATFORM_ARCHES.get(machine.casefold())
    if os_name is None or arch is None:
        return None
    return f"https://{_ANTIGRAVITY_HOST}/manifests/{os_name}_{arch}.json"


_ANTIGRAVITY_HOST = "antigravity-cli-auto-updater-974169037036.us-central1.run.app"


@dataclass(frozen=True)
class VersionSource:
    host: str
    url_for: Callable[[str, str], str | None]
    parse: Callable[[bytes], Version | None]


# The single source table: the privacy documents must name every host here.
SOURCES: dict[str, VersionSource] = {
    "codex_cli": VersionSource(
        "releases.openai.com",
        _fixed_url("https://releases.openai.com/codex/channels/latest"),
        parse_codex,
    ),
    "claude_cli": VersionSource(
        "downloads.claude.ai",
        _fixed_url("https://downloads.claude.ai/claude-code-releases/latest"),
        parse_claude,
    ),
    "antigravity_cli": VersionSource(_ANTIGRAVITY_HOST, _antigravity_url, parse_antigravity),
}
VERSION_SOURCE_HOSTS: tuple[str, ...] = tuple(
    source.host for source in SOURCES.values()
)
PROVIDERS: tuple[str, ...] = tuple(SOURCES)


def vendor_user_agent(url: str) -> str:
    """The User-Agent of the app's own release check, resolved the same way.

    The release check (``core.app.release_updates``) builds its headers with
    ``request_headers(profile="api")``; asking for the same headers here keeps
    the one resolution (default ``Callimachus/<version>``, the
    ``CITATION_VERIFIER_USER_AGENT`` override and the active HTTP profile) in one
    place. Only the User-Agent is sent to a vendor, never the other headers.
    """
    return request_headers(url=url, accept="application/json", profile="api")["User-Agent"]


def _default_fetch(*args: Any, **kwargs: Any) -> bytes:
    # Looked up at call time so a test can replace the one vendor-facing GET.
    return install.fetch_bounded(*args, **kwargs)


def latest_version(
    provider: str, *, fetch: Callable[..., bytes] | None = None,
    system: str | None = None, machine: str | None = None,
    cancelled: threading.Event | None = None,
) -> Version | None:
    """The vendor's published version, or ``None`` when it cannot be established."""
    source = SOURCES.get(provider)
    if source is None:
        return None
    url = source.url_for(system or platform.system(), machine or platform.machine())
    if url is None:
        return None
    try:
        body = (fetch or _default_fetch)(
            url, (source.host,), max_bytes=MAX_BODY_BYTES,
            timeout=FETCH_TIMEOUT_SECONDS, user_agent=vendor_user_agent(url),
            cancelled=cancelled,
        )
        # A body that cannot be parsed is "unknown" like any other failure.
        return source.parse(body) if isinstance(body, bytes) else None
    except Exception as exc:
        # Neither the URL nor any body is logged: only the failure class.
        _LOG.debug("CLI version source unavailable: %s", type(exc).__name__)
        return None


def _locate_cli(provider: str, environ: dict[str, str]) -> str | None:
    return _providers._path(provider, environ)


def read_installed(session: Any) -> InstalledCli | None:
    """Locate the provider CLI and read its version.

    ``None`` means the CLI is absent or does not answer. A ``ProcessError`` (a
    timeout, a cancel, the environment guard) is not an answer and propagates;
    every caller treats it as "unknown".
    """
    provider = session.provider
    if provider not in SOURCES:
        return None
    try:
        path = _locate_cli(provider, session.environ)
        if path is None:
            return None
        return probe_version(session, path)
    except (_providers.ProviderFailure, OSError):
        return None


def version_text(version: Version) -> str:
    suffix = getattr(version, "suffix", None)
    return ".".join(str(part) for part in version) + ("" if suffix is None else f"-{suffix}")


class UpdateState:
    """Last-check times and snoozes in one small JSON file, written atomically.

    Every save first reloads the file and merges it under the lock, per
    provider, keeping the newer check time and the newer snooze, so a second
    app instance never resets the first one's throttle or snooze. There is no
    OS-level file lock: two saves at the very same instant can still lose one
    of the two writes.
    """

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.RLock()
        self._providers: dict[str, dict[str, Any]] = {}
        self.last_error: str | None = None  # class name of the last failed save
        self._load()

    @staticmethod
    def default_path() -> Path:
        from core.app.runtime_paths import user_data_root
        return user_data_root() / STATE_FILE_NAME

    def _read_entries(self) -> dict[str, dict[str, Any]] | None:
        """Clean entries on disk: ``{}`` when absent, ``None`` when unusable."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError:
            return None
        document = _json_object(raw) if len(raw) <= MAX_BODY_BYTES else None
        entries = document.get("providers") if document is not None else None
        if (
            document is None or document.get("version") != _STATE_VERSION
            or not isinstance(entries, dict)
        ):
            return None
        return {
            provider: self._clean_entry(entry)
            for provider, entry in entries.items()
            if provider in SOURCES and isinstance(entry, dict)
        }

    def _load(self) -> None:
        entries = self._read_entries()
        if entries is None:
            self._recover()
        else:
            # The same evidence rule as the merge: a time written while the
            # clock was ahead is dropped, so it can neither hide a version nor
            # outrank a time recorded now.
            now = self._clock()
            self._providers = {
                provider: {
                    key: value for key, value in entry.items()
                    if not (key == "checked_at" and value > now)
                    and not (key in ("snoozed_until", "snoozed_version")
                             and entry.get("snoozed_until", now) > now + SNOOZE_SECONDS)
                }
                for provider, entry in entries.items()
            }

    @staticmethod
    def _number(value: object) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value) if value == value and abs(value) < 1e12 else None

    def _clean_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        """The valid fields of one entry; anything bad is dropped, never raised."""
        clean: dict[str, Any] = {}
        try:
            checked = self._number(entry.get("checked_at"))
            if checked is not None:
                clean["checked_at"] = checked
            until = self._number(entry.get("snoozed_until"))
            snoozed = entry.get("snoozed_version")
            if until is not None and _strict(snoozed) is not None:
                clean["snoozed_until"] = until
                clean["snoozed_version"] = snoozed
        except (ValueError, TypeError, OverflowError):
            return {}
        return clean

    def _recover(self) -> None:
        """A corrupt or unreadable file means 'never checked'; rewrite it cleanly."""
        _LOG.debug("CLI update state was unreadable and was reset.")
        self._providers = {}
        self._save()

    def _merge_disk(self) -> None:
        """Fold what another instance saved into memory (caller holds the lock).

        A time later than now is invalid evidence (the clock was ahead when it
        was written) and is ignored, consistent with ``due``: it must never
        outrank a value this instance records now.
        """
        now = self._clock()
        for provider, theirs in (self._read_entries() or {}).items():
            mine = self._providers.setdefault(provider, {})
            checked = theirs.get("checked_at")
            if (
                checked is not None and checked <= now
                and checked > mine.get("checked_at", float("-inf"))
            ):
                mine["checked_at"] = checked
            until = theirs.get("snoozed_until")
            if (
                until is not None and until <= now + SNOOZE_SECONDS
                and until > mine.get("snoozed_until", float("-inf"))
            ):
                mine["snoozed_until"] = until
                mine["snoozed_version"] = theirs["snoozed_version"]

    def _save(self) -> bool:
        """Merge, then write; ``True`` only when the file was replaced."""
        with self._lock:
            self._merge_disk()
            return self._write()

    def _write(self) -> bool:
        """Write the in-memory state atomically, without re-merging the disk."""
        with self._lock:
            document = {"version": _STATE_VERSION, "providers": self._providers}
            temp: str | None = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                handle, temp = tempfile.mkstemp(
                    prefix=".cli-update-", suffix=".tmp", dir=str(self.path.parent),
                )
                with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                    json.dump(document, stream, sort_keys=True)
                os.replace(temp, self.path)
                temp = None
                self.last_error = None
                return True
            except OSError as exc:
                self.last_error = type(exc).__name__
                _LOG.debug("CLI update state could not be saved: %s", self.last_error)
                return False
            finally:
                if temp is not None:
                    try:
                        os.unlink(temp)
                    except OSError:
                        pass

    def persistable(self) -> bool:
        """Whether the state can be written now; also pulls in other instances' saves.

        A check whose time cannot be recorded would escape the 24 h throttle, so
        the caller must not contact a vendor when this is ``False``.
        """
        return self._save()

    def due(self, provider: str) -> bool:
        now = self._clock()
        with self._lock:
            checked = self._providers.get(provider, {}).get("checked_at")
        # A time in the future (clock moved back) never blocks a check.
        return checked is None or not 0 <= now - checked < CHECK_INTERVAL_SECONDS

    def record_check(self, provider: str) -> bool:
        with self._lock:
            # Merge first, then apply this change: what is on disk (an older
            # value, or a stale one) must never override the value just set.
            self._merge_disk()
            self._providers.setdefault(provider, {})["checked_at"] = self._clock()
            return self._write()

    def snooze(self, provider: str, version: Version) -> bool:
        """Hide this version for seven days; held in memory even if the save fails."""
        with self._lock:
            self._merge_disk()
            entry = self._providers.setdefault(provider, {})
            entry["snoozed_version"] = version_text(version)
            entry["snoozed_until"] = self._clock() + SNOOZE_SECONDS
            return self._write()

    def snoozed(self, provider: str, version: Version) -> bool:
        now = self._clock()
        with self._lock:
            entry = self._providers.get(provider, {})
            until = entry.get("snoozed_until")
            return (
                until is not None and _strict(entry.get("snoozed_version")) == version
                and now < until <= now + SNOOZE_SECONDS
            )


@dataclass(frozen=True)
class UpdateNotice:
    provider: str
    installed: Version
    latest: Version
    path: str


def check_provider(
    provider: str, session: Any, state: UpdateState, *, force: bool = False,
    fetch: Callable[..., bytes] | None = None,
    reader: Callable[[Any], InstalledCli | None] | None = None,
    cancelled: threading.Event | None = None,
) -> UpdateNotice | None:
    """One provider's check; ``None`` unless a newer, un-snoozed version exists.

    Only an installed CLI is checked. ``force`` skips the 24 h throttle (a CLI
    that reported it needs an update) but never the snooze. The check time is
    recorded only after the vendor answered, so an offline start retries at the
    next start. A vendor is contacted only when the state can be written: a
    check whose time cannot be recorded would escape the 24 h promise, so it is
    skipped instead.
    """
    if provider not in SOURCES:
        return None
    if not force and not state.due(provider):
        return None
    try:
        installed = (reader or read_installed)(session)
    except ProcessError as exc:
        # A timeout, cancel or env-guard refusal: the version is unknown, which
        # is neither a notice nor a state change.
        _LOG.debug("CLI version probe did not complete: %s", type(exc).__name__)
        return None
    if installed is None:
        return None
    if not state.persistable():
        _LOG.warning(
            "CLI update check skipped: the state file cannot be written (%s).",
            getattr(state, "last_error", None) or "unknown",
        )
        return None
    if not force and not state.due(provider):
        return None  # another instance checked while the state was merged
    latest = latest_version(provider, fetch=fetch, cancelled=cancelled)
    if latest is None:
        return None
    state.record_check(provider)
    if latest <= installed.version or state.snoozed(provider, latest):
        return None
    return UpdateNotice(provider, installed.version, latest, installed.path)


# Hard failures of the update command itself. Used only to word a changed
# version as "changed": whether an update failed is decided by the version.
UPDATE_FAILURE_STATES = frozenset({
    "error", "network_error", "unsupported", "update_required", "missing",
})

def classify_update_outcome(
    before: InstalledCli, result_state: str, after: InstalledCli | None,
    *, completed: bool = False,
) -> str:
    """Judge a finished update from a fresh ``--version``: ``ok``, ``kept``, ``changed`` or ``broken``.

    The version decides, not the reported state, because a failed update can
    come back as rate_limited, login_required, account_denied and so on.
    ``completed`` is the one proof that the update command exited 0 (the setup
    service sets it only on that path); a missing or false flag is "not
    completed", so an ambiguous state never proves success.
    ``broken``: the CLI no longer answers. ``kept``: it answers with the version
    it had and the update did not complete. ``ok``: a newer version, the same
    version after a completed update (nothing to change) unless the CLI still
    reports ``update_required``, or a cancelled run
    that left the CLI working. ``changed``: a hard failure state yet another
    version without that proof, or an older one. No rollback is attempted or implied.
    """
    if after is None:
        return "broken"
    if result_state == "cancelled":
        return "ok"
    if after.version == before.version:
        # A completed update whose CLI still reports update_required did not
        # take: the CLI itself says it is outdated.
        if completed is True and result_state != "update_required":
            return "ok"
        return "kept"
    if after.version > before.version and (
        result_state not in UPDATE_FAILURE_STATES
        # The failure came from the account check that follows a completed update.
        or (completed is True and result_state != "update_required")
    ):
        return "ok"
    return "changed"
