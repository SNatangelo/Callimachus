"""Ask an installed provider CLI for its version through the scrubbed setup session."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from core.app.providers.cli_setup import _providers
from core.app.providers.cli_setup._protocol import run_to_eof
from core.infra.cli_process import ProcessStartError

Version = tuple[int, int, int]

_PROBE_TIMEOUT = 15.0
_PROBE_MAX_OUTPUT = 64 * 1024
# Only these suffixes mean "before the release": another one (a platform, a
# build) leaves the numbers as they are.
_PLATFORM = (
    r"(?:win32|win64|windows|linux|darwin|macos|freebsd|x64|x86_64|x86|amd64|arm64"
    r"|aarch64|armv7|ia32|musl|gnu|msvc)(?![A-Za-z\d])"
)
_INSTALLED_VERSION = re.compile(
    r"(?<![\d.])(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?![\d])"
    r"(?:-("
    # A stage with a number, alone or before a platform.
    r"(?:alpha|beta|rc|preview|pre)\d{0,6}(?:\.\d{1,6})*(?=-" + _PLATFORM + r"|(?![\w.-]))"
    # A nightly or development build, whatever its date or commit.
    r"|(?:nightly|dev|canary)(?![A-Za-z_])\d{0,14}(?:[.-](?!" + _PLATFORM + r")[0-9A-Za-z]{1,40})*"
    r"))?"
)


def _rank(version: tuple) -> tuple:
    suffix = getattr(version, "suffix", None)
    parts = () if suffix is None else tuple(  # "rc10" is after "rc2"
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in re.findall(r"\d+|[^\W\d_]+", suffix)
    )
    return tuple(version), suffix is None, parts


class PreliminaryVersion(tuple):
    """The numbers of a release that is not out yet: before it, never equal to it."""

    def __new__(cls, numbers: tuple[int, int, int], suffix: str) -> "PreliminaryVersion":
        version = super().__new__(cls, numbers)
        version.suffix = suffix
        return version

    def __getnewargs__(self):
        return tuple(self), self.suffix

    def __eq__(self, other):
        return isinstance(other, tuple) and _rank(self) == _rank(other)

    def __ne__(self, other):
        return not self == other

    def __lt__(self, other):
        return _rank(self) < _rank(other)

    def __le__(self, other):
        return _rank(self) <= _rank(other)

    def __gt__(self, other):
        return _rank(self) > _rank(other)

    def __ge__(self, other):
        return _rank(self) >= _rank(other)

    def __hash__(self):
        return hash(_rank(self))


@dataclass(frozen=True)
class InstalledCli:
    path: str
    version: Version


def parse_installed_version(text: str) -> Version | None:
    match = _INSTALLED_VERSION.search(text)
    if match is None:
        return None
    numbers = int(match.group(1)), int(match.group(2)), int(match.group(3))
    return numbers if match.group(4) is None else PreliminaryVersion(numbers, match.group(4))


def probe_version(session: Any, path: str) -> InstalledCli | None:
    """Run ``<path> --version``; ``None`` unless it exits 0 with a parsable version.

    Uses the session's scrubbed environment, argv builder and owned process, so
    no managed setting or saved secret reaches the child. ``None`` means only
    "the CLI does not answer": a binary the OS cannot start (``ProcessStartError``:
    empty, truncated or wrong-format file, no permission), a nonzero exit or
    unparsable output. Every other ``ProcessError`` (a timeout, a cancel, an
    escaped process tree, the environment guard's refusal) propagates: those
    say nothing about the CLI, so a caller must treat them as "unknown", never
    as "broken".
    """
    provider = session.provider
    try:
        env = _providers._cli_environment(provider, session.environ)
        argv = _providers._argv(path, provider, ["--version"], env)
        with session.workspace("inspect") as cwd:
            with session.process(
                argv, env=env, cwd=cwd, timeout=_PROBE_TIMEOUT,
                max_output_bytes=_PROBE_MAX_OUTPUT,
            ) as process:
                if process.process.stdin is not None:
                    process.close_stdin()
                stdout, _stderr, code = run_to_eof(process)
    except (_providers.ProviderFailure, OSError, ProcessStartError):
        return None
    if code != 0:
        return None
    version = parse_installed_version(stdout.decode("utf-8", errors="replace"))
    return InstalledCli(path, version) if version is not None else None
