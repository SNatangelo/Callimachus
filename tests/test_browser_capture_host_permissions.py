# tests/test_browser_capture_host_permissions.py
"""Chrome must not be pointed at a host that every local user can replace."""
from __future__ import annotations

from pathlib import Path
import stat
from types import SimpleNamespace

import pytest

from core.app.browser_capture import install

HOST = Path("opt-test/callimachus/CallimachusBrowserHost").resolve()


def _modes(monkeypatch, *, posix: bool = True, **changed):
    """Fake POSIX modes: 0755 everywhere except the named path levels."""
    levels = {"host": HOST, "folder": HOST.parent, "above": HOST.parent.parent}
    modes = {levels[name]: mode for name, mode in changed.items()}
    monkeypatch.setattr(install, "_HAS_POSIX_MODES", posix)
    monkeypatch.setattr(
        Path, "stat",
        lambda self, **_kwargs: SimpleNamespace(st_mode=modes.get(self, 0o755)),
    )


@pytest.mark.parametrize("changed,named,remedy", [
    ({"host": 0o757}, HOST, "chmod o-w"),
    ({"folder": 0o777}, HOST.parent, "chmod o-w"),
    ({"above": 0o777}, HOST.parent.parent, "chmod o-w"),
    ({"folder": stat.S_ISVTX | 0o777}, HOST.parent, "Move Callimachus"),
])
def test_world_writable_host_is_refused(monkeypatch, changed, named, remedy):
    _modes(monkeypatch, **changed)

    with pytest.raises(RuntimeError) as refused:
        install._reject_world_writable_host(HOST)

    assert f'"{named}"' in str(refused.value) and remedy in str(refused.value)


@pytest.mark.parametrize("posix,changed", [
    (True, {"host": 0o775, "folder": 0o775, "above": 0o775}),
    (True, {"above": stat.S_ISVTX | 0o777}),
    (False, {"host": 0o777, "folder": 0o777}),
])
def test_group_writable_sticky_parents_and_windows_are_accepted(monkeypatch, posix, changed):
    _modes(monkeypatch, posix=posix, **changed)

    install._reject_world_writable_host(HOST)


def test_registration_refuses_before_writing_anything(monkeypatch, tmp_path):
    _modes(monkeypatch, folder=0o777)
    monkeypatch.setattr(install, "_host_launcher_spec", lambda root: (HOST, None))
    monkeypatch.setattr(install, "_host_launcher", lambda root: pytest.fail("launcher written"))

    with pytest.raises(RuntimeError, match="every user"):
        install._register_host(tmp_path)
