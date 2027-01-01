# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""POSIX Chrome Store extension registration contracts."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
from types import SimpleNamespace

import pytest

from core.infra.platforms.browser_host import _posix, linux, macos


STORE_ID = "ihplplepapoplfahhebbagdinndnpobk"
UPDATE_URL = "https://clients2.google.com/service/update2/crx"


def _macos_home(monkeypatch, home: Path) -> Path:
    monkeypatch.setattr(macos.sys, "platform", "darwin")
    monkeypatch.setattr(
        macos.Path,
        "home",
        classmethod(lambda _cls: home),
    )
    return home / "Library/Application Support/Google/Chrome/External Extensions"


def _mock_linux_metadata(
    monkeypatch,
    *,
    unsafe_path: Path | None = None,
    unsafe_owner: bool = False,
    writable: bool = False,
) -> None:
    original_lstat = Path.lstat

    def linux_lstat(path: Path, *args, **kwargs):
        metadata = original_lstat(path, *args, **kwargs)
        mode = metadata.st_mode
        if stat.S_ISDIR(mode):
            mode = stat.S_IFDIR | 0o755
        elif stat.S_ISREG(mode):
            mode = stat.S_IFREG | 0o644
        owner = 0
        if path == unsafe_path:
            if unsafe_owner:
                owner = 1000
            if writable:
                mode |= 0o022
        return SimpleNamespace(st_mode=mode, st_uid=owner)

    monkeypatch.setattr(Path, "lstat", linux_lstat)


def _linux_directory(
    monkeypatch,
    directory: Path,
    *,
    uid: int = 1000,
    unsafe_path: Path | None = None,
    unsafe_owner: bool = False,
    writable: bool = False,
) -> Path:
    monkeypatch.setattr(linux.sys, "platform", "linux")
    monkeypatch.setattr(linux, "_STORE_EXTENSION_DIRECTORY", directory)
    monkeypatch.setattr(linux.os, "geteuid", lambda: uid, raising=False)
    _mock_linux_metadata(
        monkeypatch,
        unsafe_path=unsafe_path,
        unsafe_owner=unsafe_owner,
        writable=writable,
    )
    return directory / (STORE_ID + ".json")


def _expected_manifest() -> dict[str, str]:
    return {"external_update_url": UPDATE_URL}


@pytest.mark.skipif(os.name != "posix", reason="POSIX file metadata is required")
def test_macos_store_install_writes_user_scoped_world_readable_manifest(monkeypatch, tmp_path):
    directory = _macos_home(monkeypatch, tmp_path / "home")

    result = macos.request_store_extension_install(STORE_ID)

    manifest = directory / (STORE_ID + ".json")
    assert result == {"requested": True, "reason": "restart_required"}
    assert json.loads(manifest.read_text(encoding="utf-8")) == _expected_manifest()
    if os.name == "posix":
        assert manifest.stat().st_mode & 0o004
        assert directory.stat().st_mode & 0o005 == 0o005


def test_macos_store_install_is_idempotent_for_matching_json(monkeypatch, tmp_path):
    directory = _macos_home(monkeypatch, tmp_path / "home")
    directory.mkdir(parents=True)
    manifest = directory / (STORE_ID + ".json")
    manifest.write_text(json.dumps(_expected_manifest(), indent=2) + "\n", encoding="utf-8")
    if os.name == "posix":
        manifest.chmod(0o644)
    before = manifest.stat()

    result = macos.request_store_extension_install(STORE_ID)

    after = manifest.stat()
    assert result == {"requested": True, "reason": "restart_required"}
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_macos_store_install_leaves_conflicting_registration_intact(monkeypatch, tmp_path):
    directory = _macos_home(monkeypatch, tmp_path / "home")
    directory.mkdir(parents=True)
    manifest = directory / (STORE_ID + ".json")
    original = b'{"external_update_url":"https://example.invalid/update"}\n'
    manifest.write_bytes(original)

    result = macos.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": "failed"}
    assert manifest.read_bytes() == original


def test_macos_store_install_rejects_a_symlink_target(monkeypatch, tmp_path):
    directory = _macos_home(monkeypatch, tmp_path / "home")
    directory.mkdir(parents=True)
    manifest = directory / (STORE_ID + ".json")
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(_expected_manifest()), encoding="utf-8")
    try:
        manifest.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic link creation is unavailable")

    result = macos.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": "failed"}
    assert outside.read_text(encoding="utf-8") == json.dumps(_expected_manifest())
    assert manifest.is_symlink()


def test_macos_store_install_rejects_a_symlink_ancestor(monkeypatch, tmp_path):
    actual_home = tmp_path / "actual-home"
    actual_home.mkdir()
    linked_home = tmp_path / "linked-home"
    try:
        linked_home.symlink_to(actual_home, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic link creation is unavailable")
    directory = _macos_home(monkeypatch, linked_home)

    result = macos.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": "failed"}
    assert not (actual_home / "Library").exists()
    assert not directory.exists()


def test_posix_store_install_rejects_any_other_extension_id(monkeypatch, tmp_path):
    directory = _linux_directory(monkeypatch, tmp_path / "extensions", uid=0)
    monkeypatch.setattr(
        linux.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("invalid ID must not request authorization"),
    )

    result = linux.request_store_extension_install(STORE_ID + "; /bin/sh")

    assert result == {"requested": False, "reason": "invalid_extension_id"}
    assert not directory.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX atomic hard-link creation is required")
def test_linux_store_install_writes_fixed_machine_registration_as_root(monkeypatch, tmp_path):
    manifest = _linux_directory(monkeypatch, tmp_path / "extensions", uid=0)
    monkeypatch.setattr(
        linux.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("root should write directly"),
    )

    result = linux.request_store_extension_install(STORE_ID)

    assert result == {"requested": True, "reason": "automatic_install_pending"}
    assert json.loads(manifest.read_text(encoding="utf-8")) == _expected_manifest()
    if os.name == "posix":
        assert manifest.stat().st_mode & 0o004
        assert manifest.parent.stat().st_mode & 0o005 == 0o005


@pytest.mark.skipif(os.name != "posix", reason="POSIX atomic hard-link creation is required")
def test_linux_store_install_uses_fixed_gui_authorization_and_verifies_result(
    monkeypatch,
    tmp_path,
):
    directory = tmp_path / "extensions"
    manifest = _linux_directory(monkeypatch, directory)
    calls = []

    def run(arguments, **options):
        calls.append((arguments, options))
        _posix.register_store_extension_manifest(directory)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(linux.subprocess, "run", run)

    result = linux.request_store_extension_install(STORE_ID)

    assert result == {"requested": True, "reason": "automatic_install_pending"}
    assert json.loads(manifest.read_text(encoding="utf-8")) == _expected_manifest()
    arguments, options = calls[0]
    assert arguments == [
        "/usr/bin/pkexec",
        "--disable-internal-agent",
        "/bin/sh",
        "-c",
        linux._PKEXEC_STORE_EXTENSION_SCRIPT,
    ]
    assert options == {
        "stdin": linux.subprocess.DEVNULL,
        "stdout": linux.subprocess.DEVNULL,
        "stderr": linux.subprocess.DEVNULL,
        "timeout": linux._PKEXEC_TIMEOUT_SECONDS,
        "check": False,
    }


@pytest.mark.parametrize(
    ("component", "uid", "writable"),
    [
        ("usr", 1000, False),
        ("share", 0, True),
    ],
)
def test_linux_store_install_rejects_untrusted_ancestors_before_install(
    monkeypatch,
    tmp_path,
    component,
    uid,
    writable,
):
    directory = tmp_path / "usr/share/google-chrome/extensions"
    directory.mkdir(parents=True)
    unsafe_path = tmp_path / "usr" if component == "usr" else tmp_path / "usr/share"
    _linux_directory(
        monkeypatch,
        directory,
        uid=uid,
        unsafe_path=unsafe_path,
        unsafe_owner=uid != 0,
        writable=writable,
    )
    monkeypatch.setattr(
        linux.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("unsafe directories must not request authorization"),
    )
    monkeypatch.setattr(
        linux,
        "register_store_extension_manifest",
        lambda *args, **kwargs: pytest.fail("unsafe directories must not be written"),
    )

    result = linux.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": "failed"}
    assert not (directory / (STORE_ID + ".json")).exists()


@pytest.mark.parametrize("unsafe_owner,writable", [(True, False), (False, True)])
def test_linux_store_install_rejects_untrusted_existing_manifest(
    monkeypatch,
    tmp_path,
    unsafe_owner,
    writable,
):
    directory = tmp_path / "extensions"
    directory.mkdir()
    manifest = _linux_directory(
        monkeypatch,
        directory,
        unsafe_path=directory / (STORE_ID + ".json"),
        unsafe_owner=unsafe_owner,
        writable=writable,
    )
    manifest.write_text(json.dumps(_expected_manifest()), encoding="utf-8")
    monkeypatch.setattr(
        linux.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("unsafe manifests must not request authorization"),
    )

    result = linux.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": "failed"}
    assert json.loads(manifest.read_text(encoding="utf-8")) == _expected_manifest()


def test_linux_pkexec_script_is_fixed_and_checks_trust_before_writing():
    script = linux._PKEXEC_STORE_EXTENSION_SCRIPT

    assert "directory='/usr/share/google-chrome/extensions'" in script
    assert "extension_id='" + STORE_ID + "'" in script
    assert (
        "for path in / /usr /usr/share /usr/share/google-chrome "
        "/usr/share/google-chrome/extensions; do"
    ) in script
    assert "/usr/bin/stat -c '%u %a' -- \"$path\"" in script
    assert "$((0$mode & 022))" in script
    assert script.index("for path in ") < script.index("/usr/bin/mktemp")
    assert "/bin/mkdir -m 0755 -- \"$path\"" in script
    assert "/bin/mkdir -p" not in script
    assert "$1" not in script and "$@" not in script


@pytest.mark.parametrize(
    ("exit_code", "reason"),
    [(126, "cancelled"), (127, "authorization_failed")],
)
def test_linux_authorization_failure_preserves_existing_target(
    monkeypatch,
    tmp_path,
    exit_code,
    reason,
):
    manifest = _linux_directory(monkeypatch, tmp_path / "extensions")
    manifest.parent.mkdir(parents=True)
    original = b"preserve existing target"
    manifest.write_bytes(original)
    monkeypatch.setattr(
        linux,
        "store_extension_manifest_registered",
        lambda _directory: (_ for _ in ()).throw(PermissionError()),
    )
    monkeypatch.setattr(
        linux.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=exit_code),
    )

    result = linux.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": reason}
    assert manifest.read_bytes() == original


def test_linux_authorization_unavailable_preserves_existing_target(monkeypatch, tmp_path):
    manifest = _linux_directory(monkeypatch, tmp_path / "extensions")
    manifest.parent.mkdir(parents=True)
    original = b"preserve existing target"
    manifest.write_bytes(original)
    monkeypatch.setattr(
        linux,
        "store_extension_manifest_registered",
        lambda _directory: (_ for _ in ()).throw(PermissionError()),
    )
    monkeypatch.setattr(
        linux.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError()),
    )

    result = linux.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": "authorization_unavailable"}
    assert manifest.read_bytes() == original


def test_linux_success_without_expected_registration_is_failed(monkeypatch, tmp_path):
    manifest = _linux_directory(monkeypatch, tmp_path / "extensions")
    monkeypatch.setattr(
        linux.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0),
    )

    result = linux.request_store_extension_install(STORE_ID)

    assert result == {"requested": False, "reason": "failed"}
    assert not manifest.exists()
