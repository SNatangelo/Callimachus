"""Isolate the application state directory for the test session.

Without this, tests resolve the developer's real storage folder, so runs can
read or modify live data. The directory is created only when the caller has
not already set CITATION_VERIFIER_STATE_DIR, and only that directory is removed
at session end. It lives under the workspace's ignored .t/ folder, never in the
system temporary directory.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

from tests import _network_guard

# Before any other import, so that no module keeps the real functions.
_network_guard.install()

_CREATED_STATE_DIR = None
_ROOT = Path(__file__).resolve().parents[1]

if "CITATION_VERIFIER_STATE_DIR" not in os.environ:
    _STATE_ROOT = _ROOT / ".t" / "test-state"
    _STATE_ROOT.mkdir(parents=True, exist_ok=True)
    _CREATED_STATE_DIR = tempfile.mkdtemp(prefix="cv-test-state-", dir=_STATE_ROOT)
    os.environ["CITATION_VERIFIER_STATE_DIR"] = _CREATED_STATE_DIR

# Saved archive answers would let one test answer another's requests.
os.environ["CITATION_VERIFIER_RESOLVE_ANSWER_CACHE"] = "0"

# --- The developer's own settings never reach a test ------------------------
# A source checkout loads ``.env`` / ``.env.local`` from the checkout when
# ``core.app.run`` is imported, whatever CALLIMACHUS_DATA_DIR says.  The
# developer's API keys, mailto and signing key would then turn offline tests
# into real provider calls and signed seals.  Exactly those files are refused;
# a test's own temporary settings file still loads.
#
# A child process (``run.py`` started by a test) never sees this conftest and
# loads the checkout's ``.env`` again.  The loader keeps a value already in the
# process environment, so every secret name (from the template, the checkout's
# dotenv files and the inherited environment), the mailto and the signing key
# file are set to the empty value, the template's own "not configured" state.
# Children inherit those blanks and the checkout's values cannot reach them.
from core.app import runtime_paths as _runtime_paths
from core.app.settings.credentials import is_secret_setting as _is_secret_setting
from core.app.settings.credentials import secret_names_from_template as _secret_names_from_template
from core.app.settings.credentials import secret_names_in_file as _secret_names_in_file

_load_environment_file = _runtime_paths.load_environment_file


# Fixed now: a test that points resource_root() elsewhere (a frozen bundle, a
# temporary tree) is not the checkout and keeps its own dotenv behaviour.
_CHECKOUT_DOTENV_FILES = frozenset(
    (root / directory / name).resolve()
    for root in {_ROOT, _runtime_paths.resource_root().resolve()}
    for directory in (".", "core", "core/verify")
    for name in (".env", ".env.local")
)


def _load_environment_file_except_the_checkouts(path):
    if Path(path).resolve() in _CHECKOUT_DOTENV_FILES:
        return
    _load_environment_file(path)


def _developer_credential_names(environ):
    """Names whose developer value must never reach a test or its children."""
    names = {name for name in environ if _is_secret_setting(name)}
    names |= _secret_names_from_template(_runtime_paths.settings_template_file())
    for path in _CHECKOUT_DOTENV_FILES:
        names |= _secret_names_in_file(path)
    return names | {"CITATION_VERIFIER_MAILTO", "CITATION_VERIFIER_SIGNING_KEY_FILE"}


def _blank_developer_credentials(environ):
    for name in _developer_credential_names(environ):
        environ[name] = ""


def _modules_holding_the_unguarded_loader():
    """Modules that imported the loader by name before it was replaced.

    ``core.app.run`` loads the checkout's ``.env`` when it is imported, so a
    module already holding the original loader means the refusal came too late.
    """
    return sorted(
        name for name, module in list(sys.modules.items())
        if module is not _runtime_paths
        and getattr(module, "load_environment_file", None) is _load_environment_file
    )


_too_late = _modules_holding_the_unguarded_loader()
if _too_late:
    raise RuntimeError(
        "tests/conftest.py must replace the dotenv loader before these modules "
        f"import it: {', '.join(_too_late)}"
    )
_runtime_paths.load_environment_file = _load_environment_file_except_the_checkouts
_blank_developer_credentials(os.environ)


# What was asked while no single test can be blamed: during an import, by a
# fixture of a wider scope, by a thread that outlived its test.
_ASKED_OUTSIDE_A_TEST: list[str] = []


def _note_asked_outside_a_test(when):
    _ASKED_OUTSIDE_A_TEST.extend(f"{host} ({when})" for host in _network_guard.take_refused())


def pytest_terminal_summary(terminalreporter):
    if _ASKED_OUTSIDE_A_TEST:
        terminalreporter.section("network requests outside a test")
        for line in _ASKED_OUTSIDE_A_TEST:
            terminalreporter.write_line(f"tried to reach the network: {line}")


def pytest_sessionfinish(session, exitstatus):
    _note_asked_outside_a_test("after the last test")
    if _ASKED_OUTSIDE_A_TEST and exitstatus == 0:
        session.exitstatus = 1
    if _CREATED_STATE_DIR is not None:
        shutil.rmtree(_CREATED_STATE_DIR, ignore_errors=True)
        try:
            Path(_CREATED_STATE_DIR).parent.rmdir()
        except OSError:
            pass  # another session still owns a state folder there


import pytest

from tests._unknown_work import unknown_to_dblp, unknown_work  # noqa: F401 (fixtures for the tests that name them)


@pytest.fixture(autouse=True)
def _no_real_connection(request):
    """A test that asks for a host outside this machine fails, naming it.

    The connection is refused in every test; without this check the code under
    test would report "no answer" and the test would pass by luck.  Give such a
    test the answer it relies on (usually "not found") instead.
    """
    _note_asked_outside_a_test(f"before {request.node.nodeid}")
    yield
    refused = _network_guard.take_refused()
    if refused:
        pytest.fail(f"this test tried to reach the network: {', '.join(refused)}", pytrace=False)


@pytest.fixture(autouse=True)
def _claude_cli_help_supports_permission_prompts():
    """Never run a real ``claude --help`` probe; tests opt in to other outputs.

    This autouse fixture must not request ``monkeypatch``: that would create the
    test's monkeypatch before any fixture such as a sandbox directory, so its
    ``chdir`` restore would run after the sandbox cleanup and keep the directory
    locked on Windows.
    """
    from core.infra import claude_cli_capabilities as capabilities

    original = capabilities._run
    capabilities._cache.clear()

    def supported_help(argv, env, cwd):
        return "Usage: claude [options]\n  --permission-prompts <mode>\n"

    supported_help.real_run = original  # for the test that exercises the real probe runner
    capabilities._run = supported_help
    try:
        yield
    finally:
        capabilities._run = original
        capabilities._cache.clear()


@pytest.fixture(autouse=True)
def _retraction_registry_stays_offline():
    """No test downloads Retraction Watch or inherits another test's copy.

    The first unstubbed lookup would otherwise fetch the real export, leaving
    the registry "available" (in memory and on disk) for every later test.
    Like the fixture above, this must not request ``monkeypatch``.
    """
    from core.resolve import retraction_watch as rw

    def offline(*_args, **_kwargs):
        raise OSError("offline in tests")

    pristine = {
        "open_request": offline, "_loaded_set": None, "_loaded_export": None,
        "_loaded_at": 0.0, "_loaded_data_mtime": None,
    }
    original = {name: getattr(rw, name) for name in pristine}
    for name, value in pristine.items():
        setattr(rw, name, value)
    try:
        yield
    finally:
        for name, value in original.items():
            setattr(rw, name, value)


@pytest.fixture(autouse=True)
def _journal_list_download_stays_offline():
    """A Resolve run without a journal catalog would download NLM's list.

    Tests that exercise the update pass their own opener. Like the fixtures
    above, this must not request ``monkeypatch``.
    """
    from core.app.commands import journal_catalog

    real_update = journal_catalog.update_nlm_catalog

    def refuse(*_args, **_kwargs):
        raise OSError("offline in tests")

    def offline_update(path, *, opener=None, **kwargs):
        return real_update(path, opener=opener or refuse, **kwargs)

    journal_catalog.update_nlm_catalog = offline_update
    try:
        yield
    finally:
        journal_catalog.update_nlm_catalog = real_update


@pytest.fixture(autouse=True)
def _host_limiter_ends_with_its_test():
    """A limiter built during a test keeps the clock and sleep that test faked.

    Left as the shared one, its waits never pass and a later test that fetches
    turns forever. Like the fixtures above, this must not request ``monkeypatch``.
    """
    from core.fetch.transport import host_limiter

    before = host_limiter._SHARED_LIMITER
    try:
        yield
    finally:
        host_limiter.set_shared_limiter(before)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "local_vendor_fetch: the test talks to a local fake server through the real "
        "bounded GET; every other test has the vendor version fetch blocked",
    )


@pytest.fixture(autouse=True)
def _no_vendor_version_contact(request):
    """Block vendor CLI version checks in every test unless it fakes them itself.

    Two seams are closed: the bounded HTTPS GET used by the version checks
    raises instead of connecting (``local_vendor_fetch`` tests, which use a
    local TLS server, keep the real one), and no provider CLI is ever
    "found", so no window built by a test can run a real ``<cli> --version``.
    They are the only two production seams: ``updates`` reaches the network
    only through ``install.fetch_bounded`` and a CLI only through
    ``updates._locate_cli`` (pinned by a source test in test_cli_updates.py).
    The lower-level ``install._fetch`` stays open on purpose: the installer
    download tests drive it against local servers.
    Like the fixture above, this must not request ``monkeypatch``.
    """
    from core.app.providers.cli_setup import install

    try:
        from core.app.providers.cli_setup import updates
        from core.gui.window_shell import cli_updates
    except ModuleNotFoundError as exc:
        # The version checks need core.fetch (third-party modules such as
        # certifi, or PySide6 for the GUI shell). An interpreter that cannot
        # import them cannot run them either, so only the GET below is left to
        # block. A missing module of ours, or any other import error, is a real
        # bug and must fail loudly.
        missing = (exc.name or "").partition(".")[0]
        if missing in {"", "core", "tests"}:
            raise
        updates = cli_updates = None

    real_fetch = install.fetch_bounded

    def blocked_fetch(*_args, **_kwargs):
        raise ConnectionError("vendor version fetch is blocked in tests")

    if request.node.get_closest_marker("local_vendor_fetch") is None:
        install.fetch_bounded = blocked_fetch
    if updates is not None:
        real_locate, real_delay = updates._locate_cli, cli_updates.STARTUP_DELAY_MS
        updates._locate_cli = lambda _provider, _environ: None
        # The startup check borrows the window's session factory; a test that
        # counts or scripts that factory must not see a background caller.
        cli_updates.STARTUP_DELAY_MS = 2**30
    try:
        yield
    finally:
        install.fetch_bounded = real_fetch
        if updates is not None:
            updates._locate_cli = real_locate
            cli_updates.STARTUP_DELAY_MS = real_delay


@pytest.fixture(autouse=True)
def _capture_state_outside_the_checkout(tmp_path_factory):
    """A capture service built without a state root keeps its queue in a temp folder.

    Its default is ``user_data_root()``, which in a source checkout is the
    checkout itself; desktop tests that open the guided fetch window would
    otherwise write ``browser_capture/queue.sqlite3`` there. Like the fixture
    above, this one does not request ``monkeypatch``.
    """
    from core.app.browser_capture import service as capture_service

    original = capture_service.user_data_root
    roots = []

    def test_user_data_root(*_args, **_kwargs):
        if not roots:
            roots.append(tmp_path_factory.mktemp("capture-state"))
        return roots[0]

    capture_service.user_data_root = test_user_data_root
    try:
        yield
    finally:
        capture_service.user_data_root = original


@pytest.fixture(autouse=True)
def _windows_are_deleted_after_each_test():
    """Give back each test's windows, and fail a test that leaves work running.

    Windows that a module fixture shares between tests exist before this one
    and are kept. Like the fixtures above, this must not request ``monkeypatch``.
    """
    from tests._window_cleanup import delete_windows_opened_since, open_windows

    before = open_windows()
    yield
    running = delete_windows_opened_since(before)
    assert not running, f"the test left these running: {', '.join(running)}"
