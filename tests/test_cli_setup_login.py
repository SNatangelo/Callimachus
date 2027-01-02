from __future__ import annotations

from contextlib import contextmanager
import os
import sys
from types import SimpleNamespace
import time

from core.app.providers.cli_setup import _login, _providers
from core.app.providers.cli_setup._login import (
    _flush_auth_urls, _idle_auth_urls, _login_text,
)
from core.infra.cli_process import OwnedProcess


_URL = "https://auth.openai.com/oauth/authorize?client_id=app_1&state=abc123"
_OTHER = "https://auth.openai.com/oauth/authorize?client_id=app_2&state=zzz999"


class _Runtime:
    code_submitted = False

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.challenges = 0

    def begin_auth_challenge(self) -> str:
        self.challenges += 1
        return f"{self.challenges:032x}"

    def request_code_input(self, _challenge_id=None):
        raise AssertionError("no code prompt in this output")

    def emit(self, state, **fields) -> None:
        self.events.append({"state": state, **fields})

    def urls(self) -> list[str]:
        return [event["auth_url"] for event in self.events if event["state"] == "auth"]


def _feed(runtime: _Runtime, state: dict, *chunks: str, provider: str = "codex_cli") -> None:
    history = ""
    for chunk in chunks:
        history = _login_text(runtime, provider, chunk, history, state)


def test_url_split_across_chunks_is_captured_whole() -> None:
    runtime, state = _Runtime(), {}
    cut = len(_URL) // 2

    _feed(runtime, state, "Open this URL:\n" + _URL[:cut], _URL[cut:] + "\n")

    assert runtime.urls() == [_URL]
    assert state["auth_url"] == _URL


def test_partial_line_without_newline_is_not_emitted_until_completed() -> None:
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "Visit " + _URL)
    assert runtime.urls() == []

    _feed(runtime, state, "\n")
    assert runtime.urls() == [_URL]


def test_final_remainder_is_scanned_at_eof() -> None:
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "Visit " + _URL)
    assert runtime.urls() == []
    _flush_auth_urls(runtime, "codex_cli", state)

    assert runtime.urls() == [_URL]


def test_first_trusted_url_wins_and_later_urls_never_replace_it() -> None:
    runtime, state = _Runtime(), {}

    _feed(runtime, state, _URL + "\n", _OTHER + "\n", "again " + _OTHER + "\n")
    _feed(runtime, state, _OTHER)
    _flush_auth_urls(runtime, "codex_cli", state)

    assert runtime.urls() == [_URL]
    assert state["auth_url"] == _URL
    assert runtime.challenges == 1


def test_untrusted_url_is_skipped_and_first_trusted_url_still_wins() -> None:
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "https://evil.example/login\n", _URL + "\n", _OTHER + "\n")

    assert runtime.urls() == [_URL]


def test_partial_lines_of_different_streams_are_not_mixed() -> None:
    runtime, state = _Runtime(), {}
    cut = len(_URL) // 2

    _login_text(runtime, "codex_cli", "Visit " + _URL[:cut], "", state, "stdout")
    _login_text(runtime, "codex_cli", "warning: slow\n", "", state, "stderr")
    assert runtime.urls() == []
    _login_text(runtime, "codex_cli", _URL[cut:] + "\n", "", state, "stdout")

    assert runtime.urls() == [_URL]


def test_oversize_partial_line_is_discarded_whole_not_tail_scanned() -> None:
    runtime, state = _Runtime(), {}
    # A trusted URL embedded as a parameter of a longer untrusted URL: scanning
    # only the last 8192 characters would promote it to the first match.
    long_line = "https://evil.example/" + "a" * 9000 + "?next=" + _URL + "&z=1"

    _feed(runtime, state, long_line[:5000], long_line[5000:])
    assert state["url_pending_stdout"] == ""
    _feed(runtime, state, "tail of the same line " + _OTHER)
    _feed(runtime, state, "\n")
    assert runtime.urls() == []

    _feed(runtime, state, _URL + "\n")
    assert runtime.urls() == [_URL]


def test_discarded_partial_line_resumes_scanning_after_its_newline_in_one_chunk() -> None:
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "x" * 9000)
    _feed(runtime, state, "rest of the long line\nVisit " + _URL + "\n")

    assert runtime.urls() == [_URL]


def test_url_followed_by_more_text_in_a_partial_line_is_complete() -> None:
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "Visit " + _URL + " (")
    assert runtime.urls() == [_URL]
    _feed(runtime, state, "copy it)\n" + _OTHER + "\n")
    assert runtime.urls() == [_URL]


def test_url_at_the_end_of_a_partial_line_is_not_complete() -> None:
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "Visit " + _URL)

    assert runtime.urls() == []


def _clocked(monkeypatch) -> list[float]:
    now = [0.0]
    monkeypatch.setattr(_login, "_clock", lambda: now[0])
    return now


def test_partial_url_with_more_bytes_after_a_short_pause_is_captured_whole(monkeypatch) -> None:
    now = _clocked(monkeypatch)
    runtime, state = _Runtime(), {}
    cut = len(_URL) // 2

    _feed(runtime, state, "Visit " + _URL[:cut])
    now[0] = 0.9
    _idle_auth_urls(runtime, "codex_cli", state)
    assert runtime.urls() == []
    _feed(runtime, state, _URL[cut:] + "\n")
    now[0] = 30.0
    _idle_auth_urls(runtime, "codex_cli", state)

    assert runtime.urls() == [_URL]


def test_partial_url_quiet_for_a_second_is_captured(monkeypatch) -> None:
    now = _clocked(monkeypatch)
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "Visit " + _URL)
    now[0] = 0.99
    _idle_auth_urls(runtime, "codex_cli", state)
    assert runtime.urls() == []
    now[0] = 1.0
    _idle_auth_urls(runtime, "codex_cli", state)
    assert runtime.urls() == [_URL]
    assert state["auth_url"] == _URL

    # The first trusted URL still wins afterwards.
    _feed(runtime, state, "\n" + _OTHER + "\n")
    now[0] = 9.0
    _idle_auth_urls(runtime, "codex_cli", state)
    assert runtime.urls() == [_URL]


def test_new_bytes_restart_the_quiet_period_of_that_stream(monkeypatch) -> None:
    now = _clocked(monkeypatch)
    runtime, state = _Runtime(), {}
    cut = len(_URL) // 2

    _login_text(runtime, "codex_cli", "Visit " + _URL[:cut], "", state, "stdout")
    now[0] = 0.8
    _login_text(runtime, "codex_cli", _URL[cut:], "", state, "stdout")
    now[0] = 1.5  # 0.7 s after the last stdout bytes
    _login_text(runtime, "codex_cli", "noise", "", state, "stderr")
    _idle_auth_urls(runtime, "codex_cli", state)
    assert runtime.urls() == []
    now[0] = 1.8
    _idle_auth_urls(runtime, "codex_cli", state)

    assert runtime.urls() == [_URL]


def test_untrusted_url_at_the_end_is_never_accepted_when_quiet(monkeypatch) -> None:
    now = _clocked(monkeypatch)
    runtime, state = _Runtime(), {}

    _feed(runtime, state, "Visit https://evil.example/login")
    now[0] = 60.0
    _idle_auth_urls(runtime, "codex_cli", state)

    assert runtime.urls() == []
    assert "auth_url" not in state


def test_drain_calls_idle_only_when_no_chunk_arrived() -> None:
    process = object.__new__(OwnedProcess)
    process._eof = set()
    process._owner = SimpleNamespace(has_exited=lambda _process: False)
    process.process = None
    items = iter([None, ("stdout", b"a"), None, ("stdout", b""), ("stderr", b"")])

    def read_chunk(_timeout=None):
        item = next(items)
        if item is not None and not item[1]:
            process._eof.add(item[0])
        return item

    process.read_chunk = read_chunk
    calls: list[str] = []

    process.drain(
        lambda stream, chunk: calls.append(f"sink:{stream}"), exit_grace=1.0,
        idle=lambda: calls.append("idle"),
    )

    assert calls == ["idle", "sink:stdout", "idle"]


class _ProcessRuntime(_Runtime):
    environ = dict(os.environ)

    def check_cancelled(self) -> None:
        pass

    @contextmanager
    def process(self, argv, **kwargs):
        with OwnedProcess(argv, **kwargs) as process:
            yield process


def test_login_returns_when_a_browser_helper_keeps_the_pipes_open(monkeypatch, tmp_path):
    # The CLI prints its URL, starts a long-lived helper that inherits stdout
    # and exits 0: the login must finish after the grace, not at the deadline.
    monkeypatch.setattr(_login, "_EXIT_GRACE", 1.0)
    monkeypatch.setattr(_providers, "_cli_environment", lambda _p, env: dict(env))
    code = (
        "import subprocess, sys\n"
        f"print({_URL!r}, flush=True)\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    )
    monkeypatch.setattr(_providers, "_argv", lambda *_a: [sys.executable, "-c", code])
    runtime = _ProcessRuntime()

    started = time.monotonic()
    exit_code, _output = _login._run_login(runtime, "codex_cli", sys.executable, tmp_path)

    assert exit_code == 0
    assert time.monotonic() - started < 20
    assert runtime.urls() == [_URL]


def test_only_a_cli_that_opens_the_page_itself_marks_its_address(monkeypatch, tmp_path) -> None:
    addresses = {
        "codex_cli": _URL,
        "claude_cli": "https://claude.ai/oauth/authorize?x=1",
        "antigravity_cli": "https://accounts.google.com/o/oauth2/auth?x=1",
    }
    monkeypatch.setattr(_providers, "_cli_environment", lambda _provider, env: dict(env))
    monkeypatch.setattr(_providers, "_argv", lambda _path, _provider, args, _env: list(args))
    for check in ("require_claude_account_route", "require_antigravity_account_route", "_agy_hook_guard"):
        monkeypatch.setattr(_login, check, lambda *_args: None)

    def marked(provider, codex_args=None):
        class Process:
            def drain(self, collect, **_kwargs):
                collect("stdout", f"Visit {addresses[provider]}\n".encode())

            def wait(self):
                return 0

        class Runtime(_Runtime):
            environ: dict = {}
            cancelled = False

            def check_cancelled(self):
                pass

            @contextmanager
            def process(self, _argv, **_kwargs):
                yield Process()

        runtime = Runtime()
        assert _login._run_login(runtime, provider, provider, tmp_path, codex_args)[0] == 0
        [event] = [event for event in runtime.events if event["state"] == "auth"]
        assert event["auth_url"] == addresses[provider]
        return event.get("opened_by_cli", False)

    assert marked("claude_cli") is True
    assert marked("codex_cli") is True
    assert marked("codex_cli", ["login", "--device-auth"]) is False
    assert marked("antigravity_cli") is False
