# tests/test_suite_environment_isolation.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The test suite never runs on the developer's own settings.

``tests/conftest.py`` refuses the checkout's ``.env`` files and blanks secrets,
the mailto and the signing key file in the inherited environment.  These
tests prove a dummy checkout ``.env`` with a key is ignored, with and without
CALLIMACHUS_DATA_DIR and in a child process, while a settings file elsewhere
still loads.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import types

import pytest

from core.app import run as app_run
from core.app import runtime_paths
from core.app.settings import credentials
from tests import conftest as suite_conftest

DUMMY_KEYS = {
    "OPENALEX_API_KEY": "dummy-openalex-key",
    "CITATION_VERIFIER_MAILTO": "dummy@example.invalid",
    "CITATION_VERIFIER_SIGNING_KEY_FILE": "dummy-signing.key",
}


def _write(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")


@pytest.fixture
def dummy_checkout(tmp_path, monkeypatch):
    """A source checkout at *tmp_path* whose every dotenv location holds a key.

    The suite's refusal list is fixed at import to the real checkout; these
    files stand in for it (test_the_real_checkout_dotenv_is_refused checks the
    real paths themselves).
    """
    files = set()
    for directory in (tmp_path, tmp_path / "core", tmp_path / "core" / "verify"):
        for name in (".env", ".env.local"):
            _write(directory / name, DUMMY_KEYS)
            files.add((directory / name).resolve())
    monkeypatch.setattr(
        suite_conftest, "_CHECKOUT_DOTENV_FILES", suite_conftest._CHECKOUT_DOTENV_FILES | files,
    )
    monkeypatch.setattr(runtime_paths, "resource_root", lambda: tmp_path)
    monkeypatch.setattr(app_run, "resource_root", lambda: tmp_path)
    monkeypatch.setattr(runtime_paths, "_LOADED_ENV_VALUES", {})
    for key in DUMMY_KEYS:
        monkeypatch.delenv(key, raising=False)
    yield tmp_path
    for key in DUMMY_KEYS:
        os.environ.pop(key, None)


@pytest.mark.parametrize("data_dir", [None, "checkout"])
def test_a_checkout_dotenv_with_a_key_is_ignored(dummy_checkout, monkeypatch, data_dir):
    if data_dir is None:
        monkeypatch.delenv("CALLIMACHUS_DATA_DIR", raising=False)
    else:
        monkeypatch.setenv("CALLIMACHUS_DATA_DIR", str(dummy_checkout))
    app_run._load_dotenv()
    for directory in ("", "core", "core/verify"):
        for name in (".env", ".env.local"):
            runtime_paths.load_environment_file(dummy_checkout / directory / name)
    for key in DUMMY_KEYS:
        assert key not in os.environ
    assert runtime_paths._LOADED_ENV_VALUES == {}


def test_a_settings_file_outside_the_checkout_still_loads(dummy_checkout, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("elsewhere") / "settings.env"
    _write(elsewhere, {"OPENALEX_API_KEY": "dummy-openalex-key"})
    runtime_paths.load_environment_file(elsewhere)
    assert os.environ.get("OPENALEX_API_KEY") == "dummy-openalex-key"


def test_secrets_mailto_and_signing_key_are_blanked_in_the_environment():
    environ = {
        "OPENALEX_API_KEY": "k", "NCBI_API_KEY": "k", "ZENODO_ACCESS_TOKEN": "t",
        "CUSTOM_PROVIDER_API_KEY": "k",
        "CITATION_VERIFIER_MAILTO": "m", "CITATION_VERIFIER_SIGNING_KEY_FILE": "f",
        "CITATION_VERIFIER_ACCURACY": "standard", "PATH": "p",
    }
    suite_conftest._blank_developer_credentials(environ)
    kept = {"CITATION_VERIFIER_ACCURACY": "standard", "PATH": "p"}
    assert {name: value for name, value in environ.items() if name not in kept} == {
        name: "" for name in environ if name not in kept
    }
    assert {name: environ[name] for name in kept} == kept
    template = runtime_paths.settings_template_file()
    assert {"OPENALEX_API_KEY", "NCBI_API_KEY", "CUSTOM_PROVIDER_API_KEY"} <= set(environ)
    assert set(credentials.secret_names_from_template(template)) <= set(environ)


def test_the_suite_process_holds_only_blank_credentials():
    for name in suite_conftest._developer_credential_names(os.environ):
        assert os.environ.get(name) == "", name


_CHILD = """
import json, os, sys
from pathlib import Path
from core.app import runtime_paths
from core.app.settings import credentials
runtime_paths.resource_root = lambda: Path(sys.argv[1])
import core.app.run  # loads the (dummy) checkout dotenv at import
print(json.dumps({key: os.environ.get(key) for key in sys.argv[2:]}))
"""


def _child_sees(checkout, environ):
    completed = subprocess.run(
        [sys.executable, "-c", _CHILD, str(checkout), *DUMMY_KEYS],
        cwd=str(suite_conftest._ROOT), env=environ, capture_output=True, text=True, timeout=120,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_a_child_process_never_loads_the_checkout_dotenv(tmp_path):
    _write(tmp_path / ".env", DUMMY_KEYS)
    environ = {**os.environ, "PYTHONPATH": str(suite_conftest._ROOT)}
    environ.pop("CALLIMACHUS_DATA_DIR", None)
    assert _child_sees(tmp_path, environ) == {key: "" for key in DUMMY_KEYS}
    # Control: without the suite's blanks the same child loads the dummy values.
    for key in DUMMY_KEYS:
        environ.pop(key)
    assert _child_sees(tmp_path, environ) == DUMMY_KEYS


def test_the_real_checkout_dotenv_is_refused(monkeypatch, tmp_path):
    assert app_run.load_environment_file is runtime_paths.load_environment_file
    loaded = []
    monkeypatch.setattr(suite_conftest, "_load_environment_file", loaded.append)
    for directory in ("", "core", "core/verify"):
        for name in (".env", ".env.local"):
            runtime_paths.load_environment_file(suite_conftest._ROOT / directory / name)
    assert loaded == []
    runtime_paths.load_environment_file(tmp_path / "settings.env")
    assert loaded == [tmp_path / "settings.env"]


def test_no_module_kept_the_unguarded_loader(monkeypatch):
    assert suite_conftest._modules_holding_the_unguarded_loader() == []
    early = types.ModuleType("early_importer")
    early.load_environment_file = suite_conftest._load_environment_file
    monkeypatch.setitem(sys.modules, "early_importer", early)
    assert suite_conftest._modules_holding_the_unguarded_loader() == ["early_importer"]


def test_a_default_capture_service_keeps_its_queue_outside_the_checkout(tmp_path_factory):
    from core.app.browser_capture.service import BrowserCaptureService

    state_root = BrowserCaptureService().state_root.resolve()
    assert state_root != runtime_paths.resource_root().resolve()
    assert state_root.is_relative_to(tmp_path_factory.getbasetemp().resolve())


def test_the_context_profile_is_never_blanked(monkeypatch):
    # Verify rejects an empty profile; an unset one takes its "large" default.
    monkeypatch.setenv("CITATION_VERIFIER_CONTEXT_PROFILE", "large")
    assert "CITATION_VERIFIER_CONTEXT_PROFILE" not in suite_conftest._developer_credential_names(os.environ)
    suite_conftest._blank_developer_credentials(os.environ)
    assert os.environ["CITATION_VERIFIER_CONTEXT_PROFILE"] == "large"


def test_a_tree_that_only_stands_in_for_resource_root_still_loads(monkeypatch, tmp_path):
    # Frozen-bundle and temporary-tree tests patch resource_root(); their
    # dotenv is not the checkout's and must load normally.
    _write(tmp_path / ".env", {"OPENALEX_API_KEY": "dummy-openalex-key"})
    monkeypatch.setattr(runtime_paths, "resource_root", lambda: tmp_path)
    monkeypatch.setattr(runtime_paths, "_LOADED_ENV_VALUES", {})
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    runtime_paths.load_environment_file(tmp_path / ".env")
    assert os.environ.get("OPENALEX_API_KEY") == "dummy-openalex-key"
