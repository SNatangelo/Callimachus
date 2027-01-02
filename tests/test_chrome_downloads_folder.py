# tests/test_chrome_downloads_folder.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A PDF Chrome saved in the system's downloads folder is accepted, whatever its name."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

from core.app.browser_capture import install
from core.infra.platforms.browser_host import linux, macos


@pytest.fixture
def linux_home(monkeypatch, tmp_path):
    home = tmp_path / "home"
    (home / ".config").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(install, "_native_platform", lambda: linux)
    return home


def _user_dirs(home: Path, line: str) -> None:
    (home / ".config/user-dirs.dirs").write_text(
        '# comment\nXDG_DESKTOP_DIR="$HOME/Scrivania"\n' + line + "\n", encoding="utf-8")


def test_the_translated_linux_folder_is_accepted(linux_home):
    downloads = linux_home / "Scaricati"
    downloads.mkdir()
    _user_dirs(linux_home, 'XDG_DOWNLOAD_DIR="$HOME/Scaricati"')

    assert install.allowed_download_roots() == (downloads.resolve(),)


@pytest.mark.parametrize("line,expected", [
    ('XDG_DOWNLOAD_DIR="$HOME/T\u00e9l\u00e9chargements"', "T\u00e9l\u00e9chargements"),
    (r'XDG_DOWNLOAD_DIR="$HOME/My \"new\" files"', 'My "new" files'),
    ('XDG_DOWNLOAD_DIR="$HOME/Old"\nXDG_DOWNLOAD_DIR="$HOME/New"', "New"),
])
def test_linux_folder_names_are_read_as_written(linux_home, line, expected):
    _user_dirs(linux_home, line)

    assert linux.downloads_folder() == linux_home / expected


def test_a_linux_folder_outside_the_home_is_read(linux_home):
    _user_dirs(linux_home, 'XDG_DOWNLOAD_DIR="/data/downloads"')

    assert linux.downloads_folder() == Path("/data/downloads")


@pytest.mark.parametrize("line", [
    'XDG_DOWNLOAD_DIR="$HOME"', 'XDG_DOWNLOAD_DIR="$HOME/"', 'XDG_DOWNLOAD_DIR="Scaricati"',
    '#XDG_DOWNLOAD_DIR="$HOME/Scaricati"', "",
])
def test_the_home_itself_is_never_opened_to_chrome(linux_home, line):
    (linux_home / "Downloads").mkdir()
    _user_dirs(linux_home, line)

    assert linux.downloads_folder() is None
    assert install.allowed_download_roots() == ((linux_home / "Downloads").resolve(),)


@pytest.mark.parametrize("value", ["$HOME/Downloads/..", "$HOME/..", "$HOME/../..", "/"])
def test_a_folder_holding_the_home_is_never_opened_to_chrome(linux_home, monkeypatch, value):
    monkeypatch.chdir(linux_home)  # on Windows "/" is the root of the current drive
    (linux_home / "Downloads").mkdir()
    _user_dirs(linux_home, f'XDG_DOWNLOAD_DIR="{value}"')

    assert install.allowed_download_roots() == ((linux_home / "Downloads").resolve(),)


def test_a_system_that_cannot_name_its_folder_leaves_the_usual_one(linux_home, monkeypatch):
    def unavailable():
        raise OSError("no answer")

    (linux_home / "Downloads").mkdir()
    monkeypatch.setattr(linux, "downloads_folder", unavailable)

    assert install.allowed_download_roots() == ((linux_home / "Downloads").resolve(),)


def test_a_missing_linux_setting_leaves_the_usual_folder(linux_home):
    (linux_home / "Downloads").mkdir()

    assert install.allowed_download_roots() == ((linux_home / "Downloads").resolve(),)


def test_the_folder_chosen_in_chrome_is_still_accepted(linux_home):
    chosen, translated = linux_home / "Papers", linux_home / "Scaricati"
    profile = linux_home / ".config/google-chrome/Default"
    for folder in (chosen, translated, profile):
        folder.mkdir(parents=True)
    _user_dirs(linux_home, 'XDG_DOWNLOAD_DIR="$HOME/Scaricati"')
    (profile / "Preferences").write_text(
        json.dumps({"download": {"default_directory": str(chosen)}}), encoding="utf-8")

    assert set(install.allowed_download_roots()) == {chosen.resolve(), translated.resolve()}


def test_the_mac_folder_keeps_its_name_on_disk(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)

    assert macos.downloads_folder() == tmp_path / "Downloads"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows known folders")
def test_windows_names_its_own_downloads_folder():
    from core.infra.platforms.browser_host import windows

    folder = windows.downloads_folder()

    assert folder is not None and folder.is_absolute() and folder != Path.home()


def test_a_moved_windows_folder_is_accepted(monkeypatch, tmp_path):
    from core.infra.platforms.browser_host import windows

    moved = tmp_path / "D" / "Downloads"
    moved.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(windows, "profile_base", lambda: tmp_path / "chrome")
    monkeypatch.setattr(windows, "downloads_folder", lambda: moved)
    monkeypatch.setattr(install, "_native_platform", lambda: windows)

    assert install.allowed_download_roots() == (moved.resolve(),)
