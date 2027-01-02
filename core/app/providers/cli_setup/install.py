"""Bounded download and execution of vendor-published CLI installers."""
from __future__ import annotations

from dataclasses import dataclass
import ctypes
import functools
import hashlib
import json
import http.client
import os
from pathlib import Path
import platform
import posixpath
import queue
import socket
import ssl
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

import certifi

from core.app.providers.cli_setup import _workspace
from core.infra.cli_process import OwnedProcess, ProcessCancelled, ProcessError, ProcessTimeout


_MAX_INSTALLER_BYTES = 2 * 1024 * 1024
# Installer output is discarded as it is read; the cap only stops a runaway
# script, so it stays well above what a verbose installer prints.
_MAX_INSTALL_OUTPUT = 32 * 1024 * 1024
_INSTALL_TIMEOUT = 900.0
# Seconds the pipes may stay open after the installer script itself exited.
_INSTALL_EXIT_GRACE = 10.0
_INSTALLER_USER_AGENT = "Callimachus-CLI-Setup/2.1"
_SUPPORTED_SYSTEMS = frozenset({"Windows", "Darwin", "Linux"})
_SUPPORTED_ARCHES = frozenset({"x86_64", "amd64", "arm64", "aarch64"})


@dataclass(frozen=True)
class Installer:
    url: str
    hosts: tuple[str, ...]
    extension: str


def installer_for(
    provider: str, system: str | None = None, machine: str | None = None,
) -> Installer | None:
    system = system or platform.system()
    machine = (machine or platform.machine()).casefold()
    if system not in _SUPPORTED_SYSTEMS or machine not in _SUPPORTED_ARCHES:
        return None
    shell = system != "Windows"
    ext = "sh" if shell else "ps1"
    sources = {
        "codex_cli": (
            ("chatgpt.com", "releases.openai.com"),
            f"https://chatgpt.com/codex/install.{ext}",
        ),
        "claude_cli": (
            ("claude.ai", "downloads.claude.ai"), f"https://claude.ai/install.{ext}",
        ),
        "antigravity_cli": (
            ("antigravity.google",), f"https://antigravity.google/cli/install.{ext}"
        ),
    }
    source = sources.get(provider)
    return Installer(source[1], source[0], ext) if source else None


def _https_url(url: str, hosts: tuple[str, ...]) -> bool:
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme == "https" and parsed.hostname in hosts
            and parsed.port in (None, 443) and not parsed.username and not parsed.password
        )
    except ValueError:
        return False


@dataclass(frozen=True)
class _Fetch:
    """What one guarded GET may accept: where from, how much, and how it may redirect."""
    url: str
    hosts: tuple[str, ...]
    max_bytes: int
    user_agent: str
    follow_redirects: bool
    reject_json: bool
    exact_status: bool


class _RefuseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise URLError("The response redirected; redirects are not followed.")


class _SameHostRedirect(HTTPRedirectHandler):
    def __init__(self, hosts: tuple[str, ...]):
        super().__init__()
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _https_url(newurl, self.hosts):
            raise URLError("Installer redirect left the official HTTPS host.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _DownloadGuard:
    """The sockets of one download, interruptible from another thread but never closed by it.

    Only the worker that owns a socket closes it. The guard keeps its own
    duplicate of every registered socket and interrupt() shuts the connection
    down through that duplicate (the base-class call, so an SSLSocket keeps its
    TLS object). The duplicate keeps the descriptor number reserved, so a
    socket the worker or ``http.client`` has already closed (the normal path
    closes it inside ``read1()``) can never leave a stale number behind for the
    shutdown to hit after the number was reused.

    Every duplicate is closed by the guard itself, under the lock, in detach()
    and detach_all(); the worker calls those on every path.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._socks: list[tuple[object, socket.socket]] = []  # (original, own duplicate)
        self._interrupted = threading.Event()

    @property
    def interrupted(self) -> bool:
        return self._interrupted.is_set()

    @staticmethod
    def _duplicate(sock) -> socket.socket:
        return socket.fromfd(sock.fileno(), sock.family, sock.type, sock.proto)

    def attach(self, sock):
        """Register a socket; refuse it once the download has been interrupted."""
        with self._lock:
            if self._interrupted.is_set():
                raise InterruptedError("Installer download cancelled.")
            # A socket that cannot be duplicated raises: nothing is registered
            # and no descriptor is left open.
            self._socks.append((sock, self._duplicate(sock)))
        return sock

    def detach(self, sock) -> None:
        """Unregister a socket and close its duplicate; the worker calls this before closing it."""
        with self._lock:
            kept = []
            for known, duplicate in self._socks:
                if known is sock:
                    self._close(duplicate)
                else:
                    kept.append((known, duplicate))
            self._socks = kept

    def detach_all(self) -> None:
        with self._lock:
            entries, self._socks = self._socks, []
            for _known, duplicate in entries:
                self._close(duplicate)

    @staticmethod
    def _close(duplicate) -> None:
        try:
            duplicate.close()
        except OSError:
            pass  # the descriptor is released either way

    def interrupt(self) -> None:
        """Make every registered connection's blocked read fail (POSIX: at once)."""
        with self._lock:
            self._interrupted.set()
            for _known, duplicate in self._socks:
                try:
                    socket.socket.shutdown(duplicate, socket.SHUT_RDWR)
                except OSError:
                    pass  # never connected or already shut down: nothing left to wake


class _GuardedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection that hands every socket it opens to a download guard."""

    def __init__(self, *args, guard: _DownloadGuard, **kwargs):
        super().__init__(*args, **kwargs)
        self._guard = guard
        create = self._create_connection
        self._create_connection = lambda *a, **k: self._attach(create(*a, **k))

    def _attach(self, sock):
        try:
            return self._guard.attach(sock)
        except BaseException:
            self._guard.detach(sock)
            sock.close()  # still the owning thread: close the socket we refused
            raise

    def close(self) -> None:
        sock = self.sock
        if sock is not None:
            self._guard.detach(sock)  # before the base class closes it
        super().close()

    def connect(self) -> None:
        # Plain TCP connect (and proxy tunnel) first, then the TLS handshake with
        # the TLS socket already guarded, so a silent peer cannot hold it.
        super(http.client.HTTPSConnection, self).connect()
        raw = self.sock
        try:
            tls = self._context.wrap_socket(
                raw, server_hostname=self._tunnel_host or self.host,
                do_handshake_on_connect=False,
            )
        finally:
            self._guard.detach(raw)  # wrapping hands its descriptor to the TLS socket
        self.sock = self._attach(tls)
        tls.do_handshake()


class _GuardedHTTPSHandler(HTTPSHandler):
    def __init__(self, context: ssl.SSLContext, guard: _DownloadGuard):
        super().__init__(context=context)
        self._guard = guard

    def https_open(self, req):
        return self.do_open(
            functools.partial(_GuardedHTTPSConnection, guard=self._guard),
            req, context=self._context,
        )


def download_installer(
    source: Installer, *, cancelled: threading.Event | None = None,
    timeout: float = 120.0,
) -> tuple[bytes, str]:
    if not _https_url(source.url, source.hosts):
        raise ValueError("The official installer URL is invalid.")
    raw = _fetch_installer(source, cancelled, timeout)
    _check_installer_script(source, raw)
    return raw, hashlib.sha256(raw).hexdigest()


def _fetch_installer(source: Installer, cancelled, timeout: float) -> bytes:
    return _fetch(
        _Fetch(
            source.url, source.hosts, _MAX_INSTALLER_BYTES, _INSTALLER_USER_AGENT,
            follow_redirects=True, reject_json=True, exact_status=False,
        ),
        cancelled, timeout,
    )


def fetch_bounded(
    url: str, hosts: tuple[str, ...], *, max_bytes: int, timeout: float,
    user_agent: str, cancelled: threading.Event | None = None,
) -> bytes:
    """GET one small public document over HTTPS with the installer's guarantees.

    The host must be one of ``hosts``; redirects are refused, only status 200
    with a verifiable length is accepted, the body is capped at ``max_bytes``
    and one global deadline applies. Raises ``ValueError`` for an invalid
    URL or response, ``InterruptedError`` on cancel, ``ConnectionError`` for
    any network or HTTP failure.
    """
    if (
        not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1
        or not _https_url(url, hosts)
    ):
        raise ValueError("The document URL is invalid.")
    return _fetch(
        _Fetch(
            url, hosts, max_bytes, user_agent,
            follow_redirects=False, reject_json=False, exact_status=True,
        ),
        cancelled, timeout,
    )


def _fetch(source: _Fetch, cancelled, timeout: float) -> bytes:
    """Download one document within one global deadline, cancellable throughout.

    A daemon worker owns the connection: it alone opens, reads and closes the
    socket and the response, so no other thread ever frees a handle that a
    blocked read still holds (no handle-reuse race). This thread only waits.
    On cancel or deadline it shuts the sockets down and returns within a
    fraction of a second without waiting for the worker. Where a read stays
    blocked after shutdown (Windows), the worker can outlive the call by at
    most its read timeout (header phase: <= 5 s; body: the deadline's rest),
    then discards its result and closes everything itself.
    """
    deadline = time.monotonic() + timeout
    guard = _DownloadGuard()
    results: queue.Queue = queue.Queue()
    threading.Thread(
        target=_download_worker, daemon=True, name="installer-download",
        args=(source, cancelled, timeout, deadline, guard, results),
    ).start()
    try:
        status, value = _await_outcome(results, guard, cancelled, deadline)
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError("Installer download cancelled.")
        if status == "error":
            raise value
        if time.monotonic() >= deadline:
            raise TimeoutError("Installer download timed out.")
    except InterruptedError:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, http.client.HTTPException):
        raise ConnectionError("The official installer could not be downloaded securely.") from None
    return value


def _await_outcome(results: queue.Queue, guard: _DownloadGuard, cancelled, deadline: float):
    """Wait for the worker; on cancel or deadline interrupt it and give up quickly."""
    while True:
        try:
            return results.get(timeout=0.05)
        except queue.Empty:
            pass
        if cancelled is not None and cancelled.is_set():
            reason: Exception = InterruptedError("Installer download cancelled.")
        elif time.monotonic() >= deadline:
            reason = TimeoutError("Installer download timed out.")
        else:
            continue
        guard.interrupt()
        try:
            results.get(timeout=0.2)  # let a responsive worker finish; never wait longer
        except queue.Empty:
            pass
        raise reason


def _download_worker(source: _Fetch, cancelled, timeout: float, deadline: float,
                     guard: _DownloadGuard, results: queue.Queue) -> None:
    """Connect, read and close in this one thread; report the outcome unless abandoned."""
    try:
        # A fresh Windows store may lack a root that CryptoAPI would fetch on demand
        # (OpenSSL never triggers that fetch), so add certifi's roots as the provider
        # catalog does. Verification stays strict: CERT_REQUIRED and hostname checks.
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=certifi.where())
        redirects = (
            _SameHostRedirect(source.hosts) if source.follow_redirects
            else _RefuseRedirect()
        )
        opener = build_opener(redirects, _GuardedHTTPSHandler(context, guard))
        request = Request(source.url, headers={"User-Agent": source.user_agent})
        with opener.open(request, timeout=min(5.0, timeout)) as response:
            try:
                outcome = ("ok", _read_response(response, source, guard, cancelled, deadline))
            finally:
                guard.detach_all()  # before leaving the with block closes the response
    except Exception as exc:
        outcome = ("error", exc)
    finally:
        guard.detach_all()  # every path: the guard's duplicates are never left open
    if not guard.interrupted:  # an abandoned call never receives a result
        results.put(outcome)


def _read_response(response, source: _Fetch, guard: _DownloadGuard, cancelled, deadline: float) -> bytes:
    """Validate the response headers, then read its body."""
    expected_length = _declared_length(response, source)
    sock = guard.attach(_response_socket(response))
    return _read_body(
        response, sock, cancelled, deadline, expected_length, source.max_bytes,
    )


def _declared_length(response, source: _Fetch) -> int | None:
    """Check origin, framing and type of a response; return the declared body length."""
    if not _https_url(response.geturl(), source.hosts):
        raise ValueError("The installer response came from an untrusted host.")
    if source.exact_status and getattr(response, "status", None) != 200:
        raise ValueError("The response status is not 200.")
    content_length = response.headers.get("Content-Length")
    expected_length = None
    if content_length is not None:
        try:
            expected_length = int(content_length)
        except ValueError:
            raise ValueError("The official installer has an invalid size.") from None
        if not 1 <= expected_length <= source.max_bytes:
            raise ValueError("The official installer has an invalid size.")
    if response.chunked:
        # http.client ignores Content-Length for a chunked body.
        expected_length = None
    elif expected_length is None:
        # Without a declared length or chunk framing the body ends wherever
        # the connection drops, so a truncated script could not be told apart.
        raise ConnectionError("The official installer response has no verifiable length.")
    content_type = response.headers.get_content_type().casefold()
    if content_type in {"text/html", "application/xhtml+xml"}:
        raise ValueError("The official installer URL returned a web page.")
    if source.reject_json and content_type == "application/json":
        raise ValueError("The official installer URL returned JSON data.")
    return expected_length


def _check_installer_script(source: Installer, raw: bytes) -> None:
    """Reject a body that is not a script of the expected shell flavour."""
    if not raw.strip() or b"\x00" in raw or b"<!doctype html" in raw[:1024].lower() or b"<html" in raw[:1024].lower():
        raise ValueError("The official installer response is not a script.")
    try:
        decoded = raw.decode("utf-8-sig")
    except UnicodeError:
        raise ValueError("The official installer is not valid UTF-8 text.") from None
    if source.extension == "sh":
        if not _is_shell_shebang(raw):
            raise ValueError("The official shell installer has an unexpected format.")
    elif (decoded.lstrip()[:1] == "<" and decoded.lstrip()[:2] != "<#") or _is_json_document(decoded):
        # A PowerShell script may open with an attribute such as [CmdletBinding()]
        # or a <# ... #> help block, so only markup or a complete JSON document
        # is rejected here.
        raise ValueError("The official installer response is not a script.")


def _is_json_document(text: str) -> bool:
    """True when the whole body is JSON data (an API error), not a script."""
    try:
        json.loads(text)
    except RecursionError:
        return True  # Nesting too deep to parse is data, never a script.
    except ValueError:
        return False
    return True


def _is_shell_shebang(raw: bytes) -> bool:
    """True when the script starts, with no BOM or blank prefix, with a sh/bash shebang."""
    if not raw.startswith(b"#!"):
        return False
    words = raw[2:].split(b"\n", 1)[0].decode("utf-8", "replace").split()
    if not words or not words[0].startswith("/"):
        return False
    program = posixpath.basename(words[0])
    if program == "env":
        program = words[1] if len(words) > 1 else ""
    return program in {"sh", "bash"}


def _response_socket(response):
    """The live TLS socket behind a urllib response; fail closed if unreachable."""
    try:
        return response.fp.raw._sock
    except AttributeError:
        # urllib's standard HTTPS response exposes this socket on supported
        # CPython versions. If it does not, fail closed instead of permitting
        # an unbounded read from a drip-fed response.
        raise ConnectionError("The installer connection could not be bounded safely.") from None


def _set_response_timeout(sock, seconds: float) -> None:
    """Bound one network read by the time left before the global deadline."""
    try:
        sock.settimeout(max(0.05, seconds))
    except (AttributeError, OSError):
        raise ConnectionError("The installer connection could not be bounded safely.") from None


def _read_body(
    response, sock, cancelled, deadline: float, expected_length: int | None,
    max_bytes: int,
) -> bytes:
    body = bytearray()
    while True:
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError("Installer download cancelled.")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Installer download timed out.")
        # A final nonempty read can close an HTTP response at its declared length.
        if response.isclosed():
            break
        # A quiet server is tolerated until the global deadline. The socket is
        # never given a shorter timeout: after one timeout CPython's socket file
        # refuses every later read.
        _set_response_timeout(sock, remaining)
        chunk = getattr(response, "read1", response.read)(16 * 1024)
        if not chunk:
            break
        body.extend(chunk)
        if len(body) > max_bytes:
            raise ValueError("The official installer is oversized.")
    if expected_length is not None and len(body) != expected_length:
        raise ConnectionError("The official installer download was incomplete.")
    return bytes(body)


def _trusted_installer_shell(extension: str) -> str:
    if extension == "ps1":
        if os.name != "nt":
            raise FileNotFoundError("Windows PowerShell is unavailable.")
        buffer = ctypes.create_unicode_buffer(32768)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        size = kernel32.GetWindowsDirectoryW(buffer, len(buffer))
        if not size or size >= len(buffer):
            raise OSError("Windows system directory could not be resolved.")
        executable = Path(buffer.value) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    else:
        if os.name == "nt":
            raise FileNotFoundError("Bash is unavailable.")
        executable = next(
            (path for path in (Path("/bin/bash"), Path("/usr/bin/bash")) if path.is_file() and os.access(path, os.X_OK)),
            None,
        )
        if executable is None:
            raise FileNotFoundError("Bash is unavailable.")
    if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise FileNotFoundError("The trusted installer shell is unavailable.")
    return str(executable)


def execute_installer(
    provider: str, source: Installer, raw: bytes, *, environ: dict[str, str],
    staging_root: Path, process_factory, process_callback,
) -> int:
    """Stage a verified script in app data and run it with bounded pipes."""
    staging_root.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            staging_root.chmod(0o700)
        except OSError:
            raise OSError("The CLI installer staging directory is not private.") from None
    # The installer may leave a helper running (released on success) whose cwd
    # is this directory: its removal is best-effort, never a failed install,
    # and a later session sweeps what is left (see _workspace.sweep_stale).
    scratch = _workspace.create_scratch(staging_root, "cli-setup-", tolerant=True)
    try:
        root = Path(scratch.name)
        script = root / ("installer.ps1" if source.extension == "ps1" else "installer.sh")
        if source.extension == "ps1" and not raw.startswith(b"\xef\xbb\xbf"):
            # Windows PowerShell 5.1 reads a BOM-less file in the ANSI code page;
            # the documented `irm | iex` route runs the same text as UTF-8.
            raw = b"\xef\xbb\xbf" + raw
        script.write_bytes(raw)
        if os.name != "nt":
            script.chmod(0o600)
        if source.extension == "ps1":
            executable = _trusted_installer_shell("ps1")
            argv = [executable, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        else:
            executable = _trusted_installer_shell("sh")
            argv = [executable, "--noprofile", "--norc", str(script)]
        child = process_factory(
            argv, env=environ, cwd=root, timeout=_INSTALL_TIMEOUT,
            max_output_bytes=_MAX_INSTALL_OUTPUT,
        )
        try:
            with child:
                process_callback(child)
                # The script is non-interactive: a prompt must fail, not wait.
                child.close_stdin()
                child.drain(exit_grace=_INSTALL_EXIT_GRACE)
                return child.wait()
        finally:
            try:
                process_callback(None)
            except Exception:
                # A UI callback must not suppress process cleanup or the
                # installer result; the owner has already been closed here.
                pass
    finally:
        _workspace.cleanup_scratch(scratch, tolerant=True)
