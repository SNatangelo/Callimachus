# core/app/commands/hook_install_check.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What configure says about the Stop hook it prepares, before the hook first runs.

The Stop hook is the authority: it re-checks its installation on every turn and blocks when
the agent's user could change it. This only warns early, from the cheap cases configure can
see: native Windows, and an installation or interpreter this user owns or may write. Run as
root, configure cannot see the agent's user, so it asks instead whether they are root's alone.
"""
from __future__ import annotations

import os
import stat
import sys

KEYED = ("  signing key path is present only in trusted Hook/CI instructions, not in .env; "
         "the Stop hook signs only from an install the agent cannot write "
         "(never on native Windows)")
KEYLESS = ("  ⚠ no signing key selected — the Stop hook cannot sign, so it releases no turn "
           "on a run. Generate a key for the Stop hook, or gate in CI only.")
WINDOWS = ("  ⚠ this native Windows Stop hook will block every turn while the key is set: "
           "use the windows-wsl target with a root-owned install inside WSL.")
AS_ROOT = ("  ⚠ configure ran as root, but the Stop hook runs as the agent's OS user. If "
           "that is another user, it cannot read a key file only root can read (as one "
           "generated here is): give the Stop command its own copy of the key, readable by "
           "that user, with the agent's tools denied that path, or gate in CI only. If the "
           "agent runs as root, its Stop hook blocks every turn, because root owns the "
           "installation: run the agent as an unprivileged user, or gate in CI only.")
WINDOWS_KEYLESS = ("  ⚠ on native Windows a keyed Stop hook blocks too: use the windows-wsl "
                   "target with a root-owned install inside WSL, or gate in CI only.")


def _changeable(path, euid):
    """``path`` or an ancestor is owned by ``euid`` or writable by this process; one that
    cannot be read cannot be shown otherwise, so it counts too."""
    path = os.path.realpath(path)
    while True:
        try:
            if os.stat(path).st_uid == euid or os.access(path, os.W_OK):
                return path
        except OSError:
            return path
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent


def _not_root_alone(path, stat_of=os.stat):
    """``path`` or an ancestor that root does not hold alone: owned by another user, or
    writable by group or others (a sticky folder over a root-owned entry excepted). One that
    cannot be read cannot be shown root's alone, so it counts too."""
    path, child = os.path.realpath(path), None
    while True:
        try:
            st = stat_of(path)
        except OSError:
            return path
        sticky = stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX
        if st.st_uid != 0 or (st.st_mode & 0o022 and not (sticky and child)):
            return path
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path, child = parent, path


def key_log_line(pkg, key_file, target, *, executable=None, platform_name=None, euid=None):
    """The log line for the prepared Stop hook: keyless, or keyed with any early warning."""
    platform_name = os.name if platform_name is None else platform_name
    if not key_file:
        return KEYLESS + (WINDOWS_KEYLESS if platform_name == "nt" and target == "native"
                          else "")
    if platform_name == "nt":
        return KEYED + (WINDOWS if target == "native" else "")
    euid = os.geteuid() if euid is None else euid
    if euid == 0:
        for path in (pkg, executable or sys.executable):
            shared = _not_root_alone(path)
            if shared is not None:
                return KEYED + AS_ROOT + (
                    f"  ⚠ {shared} is not root's alone, so the agent's user may own or "
                    "write it and a keyed Stop hook will block every turn: install the "
                    "verifier and its interpreter owned by root (for example under /opt).")
        return KEYED + AS_ROOT
    for path in (pkg, executable or sys.executable):
        changeable = _changeable(path, euid)
        if changeable is not None:
            return KEYED + (f"  ⚠ {changeable} is owned or writable by this user, so this "
                            "keyed Stop hook will block every turn: install the verifier and "
                            "its interpreter owned by root (for example under /opt) and run "
                            "configure from there.")
    return KEYED
