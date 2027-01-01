# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""CLI setup scratch workspaces never live inside the code tree."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.app import runtime_paths
from core.app.providers import cli_discovery
from core.app.providers.cli_setup import _providers, create_session, install, service
from core.verify.backends import claude_cli


def _installer_staging(monkeypatch, tmp_path) -> Path:
    staged = []
    source = install.Installer(
        "https://chatgpt.com/codex/install.ps1",
        ("chatgpt.com", "releases.openai.com"), "ps1",
    )
    monkeypatch.setattr(service, "installer_for", lambda _provider: source)
    monkeypatch.setattr(_providers, "_path", lambda *_args: None)
    monkeypatch.setattr(service, "download_installer", lambda *_a, **_k: (b"x", "d"))

    def execute(*_args, staging_root, **_kwargs):
        staged.append(staging_root)
        return 1

    monkeypatch.setattr(service, "execute_installer", execute)
    session = create_session("codex_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })
    session.perform("install")
    return staged[0]


def _writer_roots(monkeypatch, tmp_path) -> list[Path]:
    roots: list[Path] = []
    work = claude_cli._verification_workspace()
    roots.append(Path(work.name).parent)
    work.cleanup()
    with cli_discovery._claude_catalog_workspace() as cwd:
        roots.append(cwd.parent)
    session = create_session("codex_cli", None, environ={
        "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
    })
    with session.workspace("inspect") as cwd:
        roots.append(cwd.parent)
    roots.append(_installer_staging(monkeypatch, tmp_path))
    return [path.resolve() for path in roots]


def test_private_work_root_uses_override_in_source_process(monkeypatch, tmp_path):
    override = tmp_path / "private data"
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: False)
    monkeypatch.setenv("CALLIMACHUS_DATA_DIR", str(override))

    assert runtime_paths.private_work_root() == override.resolve()
    assert runtime_paths.user_data_root() == runtime_paths.resource_root()


def test_private_work_root_defaults_to_per_user_directory(monkeypatch, tmp_path):
    local = tmp_path / "Local"
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: False)
    monkeypatch.setattr(runtime_paths.platform, "system", lambda: "Windows")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("CALLIMACHUS_DATA_DIR", raising=False)

    assert runtime_paths.private_work_root() == (local / "Callimachus").resolve()


def test_cli_writers_use_override_and_leave_code_root_untouched(monkeypatch, tmp_path):
    override = tmp_path / "private data"
    code_root = runtime_paths.resource_root()
    before = (code_root / ".cli-setup").exists(), (code_root / ".cli-setup-install").exists()
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: False)
    monkeypatch.setenv("CALLIMACHUS_DATA_DIR", str(override))

    roots = _writer_roots(monkeypatch, tmp_path)

    assert roots[:3] == [(override / ".cli-setup").resolve()] * 3
    assert roots[3] == (override / ".cli-setup-install").resolve()
    after = (code_root / ".cli-setup").exists(), (code_root / ".cli-setup-install").exists()
    assert after == before
    assert not any(code_root in (root, *root.parents) for root in roots)


def test_cli_writers_use_per_user_directory_without_override(monkeypatch, tmp_path):
    local = tmp_path / "Local"
    monkeypatch.setattr(runtime_paths, "is_frozen", lambda: False)
    monkeypatch.setattr(runtime_paths.platform, "system", lambda: "Windows")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.delenv("CALLIMACHUS_DATA_DIR", raising=False)

    roots = _writer_roots(monkeypatch, tmp_path)

    base = (local / "Callimachus").resolve()
    assert roots == [base / ".cli-setup"] * 3 + [base / ".cli-setup-install"]
