# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Installer-location regression fixtures: no real providers or shell profiles."""
from __future__ import annotations

import io
import json
import ntpath
import os
import posixpath
import stat
import struct
import sys
from types import SimpleNamespace

import pytest

from core.infra import _local_executables as local
from core.app.providers import cli_discovery, discovery


_LOCAL_NSSWITCH = "passwd: files systemd\ngroup: files systemd\n"


@pytest.fixture
def filesystem(monkeypatch):
    def setup(platform):
        windows = platform == "win32"
        path = ntpath if windows else posixpath
        home = r"C:\Users\Test User" if windows else "/home/test user"
        values = {"PATH": r"C:\Windows\System32" if windows else "/usr/bin:/bin",
                  "USERPROFILE" if windows else "HOME": home}
        files, unsafe, queries, modes = set(), set(), [], {}
        contents, links, owners, groups = {}, {}, {}, {}

        def which(command, *, path):
            queries.append(command)
            if windows:
                assert ntpath.isabs(command), "Windows lookup must exclude implicit cwd"
                candidates = ([command] if command.lower().endswith((".exe", ".cmd", ".bat", ".com"))
                              else [command + ".exe", command + ".cmd", command + ".bat", command + ".com"])
            else:
                candidates = [posixpath.join(directory, command) for directory in path.split(":")]
            return next((candidate for candidate in candidates if candidate in files), None)

        def metadata(directory):
            name = path.normpath(str(directory))
            return SimpleNamespace(
                st_mode=((stat.S_IFREG if name in files else stat.S_IFDIR)
                         | modes.get(name, 0o777 if name in unsafe else 0o755)),
                st_uid=owners.get(name, 1000),
                st_gid=groups.get(name, 1000),
            )

        class FakePath:
            def __init__(self, value):
                self.value = path.normpath(str(value))

            @property
            def parent(self):
                return FakePath(path.dirname(self.value))

            @property
            def stem(self):
                return path.splitext(path.basename(self.value))[0]

            @property
            def suffix(self):
                return path.splitext(self.value)[1]

            @property
            def name(self):
                return path.basename(self.value)

            @property
            def parts(self):
                return tuple(part for part in self.value.split(path.sep) if part) if self.value != path.sep else (path.sep,)

            @property
            def parents(self):
                result = []
                parent = self.parent
                while str(parent) != str(parent.parent):
                    result.append(parent)
                    parent = parent.parent
                result.append(parent)
                return tuple(result)

            def is_absolute(self):
                return path.isabs(self.value)

            def is_file(self):
                return self.value in files

            def read_bytes(self):
                value = contents.get(self.value, b"")
                return value.encode("utf-8") if isinstance(value, str) else value

            def read_text(self, *args, **kwargs):
                value = contents.get(self.value, "")
                return value.decode("utf-8") if isinstance(value, bytes) else value

            def open(self, mode="r", *args, **kwargs):
                value = self.read_bytes()
                return io.BytesIO(value) if "b" in mode else io.StringIO(value.decode("utf-8"))

            def resolve(self, strict=False):
                return FakePath(links.get(self.value, self.value))

            def is_relative_to(self, other):
                base = path.normpath(str(other))
                try:
                    return path.commonpath([self.value, base]) == base
                except ValueError:
                    return False

            def __truediv__(self, other):
                return FakePath(path.join(self.value, str(other)))

            def __str__(self):
                return self.value

            def __fspath__(self):
                return self.value

            def __eq__(self, other):
                return self.value == path.normpath(str(other))

            def __hash__(self):
                return hash(self.value)

        monkeypatch.setattr(local, "Path", FakePath)
        monkeypatch.setattr(local, "sys", SimpleNamespace(platform=platform))
        monkeypatch.setattr(local, "os", SimpleNamespace(
            environ=values,
            stat=metadata,
            getuid=lambda: 1000,
            getgid=lambda: 1000,
            getgroups=lambda: [1000],
            access=lambda candidate, mode: path.normpath(str(candidate)) in files,
            X_OK=os.X_OK,
            confstr=lambda key: "glibc 2.35",
        ))
        monkeypatch.setattr(local, "shutil", SimpleNamespace(which=which))
        # Hermetic default: the owner's group is shared, so group-write is
        # never trusted unless a test opts into a user-private group.
        _private_posix_group_modules(monkeypatch, shared=True)
        monkeypatch.setattr(local, "_read_nsswitch", lambda: _LOCAL_NSSWITCH)
        return SimpleNamespace(platform=platform, path=path, home=home, env=values,
                               files=files, unsafe=unsafe, queries=queries, modes=modes,
                               contents=contents, links=links, owners=owners, groups=groups,
                               binary=lambda name: name + ".exe" if windows else name)
    return setup


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
@pytest.mark.parametrize("provider,command", [
    ("codex_cli", "codex"), ("claude_cli", "claude"), ("gemini_cli", "gemini"),
    ("antigravity_cli", "agy"), ("opencode_cli", "opencode"),
    ("cursor_cli", "agent"), ("copilot_cli", "copilot"),
    ("ollama", "ollama"), ("freetoken", "ft"),
])
def test_nine_local_provider_install_flags_with_minimal_gui_path(filesystem, monkeypatch, platform, provider, command):
    fs = filesystem(platform)
    expected = fs.path.join(fs.home, ".local", "bin", fs.binary(command))
    fs.files.add(expected)
    monkeypatch.setattr(discovery, "find_cli", local.find_cli)
    assert local.find_cli(command, fs.env) == expected
    assert discovery._installed(provider, fs.env)


@pytest.mark.parametrize("platform,directory", [
    ("darwin", "/opt/homebrew/bin"), ("darwin", "/usr/local/bin"),
    ("darwin", "/opt/local/bin"), ("linux", "/home/linuxbrew/.linuxbrew/bin"),
    ("linux", "/usr/local/bin"),
])
def test_system_package_managers_without_login_shell(filesystem, platform, directory):
    fs = filesystem(platform)
    expected = fs.path.join(directory, "gemini")
    fs.files.add(expected)
    assert local.find_cli("gemini", fs.env) == expected
    assert directory in local.cli_environment("gemini", fs.env)["PATH"].split(":")


def _private_posix_group_modules(monkeypatch, *, gid=1000, members=("test-user",), shared=False):
    group = SimpleNamespace(gr_gid=gid, gr_name="test-user", gr_mem=list(members))
    current = SimpleNamespace(pw_name="test-user", pw_gid=gid, pw_uid=1000)
    accounts = [SimpleNamespace(pw_name="root", pw_gid=0, pw_uid=0), current]
    if shared:
        accounts.append(SimpleNamespace(pw_name="another-user", pw_gid=gid, pw_uid=1001))
    monkeypatch.setitem(sys.modules, "grp", SimpleNamespace(getgrgid=lambda value: group))
    monkeypatch.setitem(sys.modules, "pwd", SimpleNamespace(
        getpwuid=lambda value: current,
        getpwall=lambda: accounts,
    ))


@pytest.mark.parametrize("platform,directory,owner,gid", [
    ("darwin", "/opt/homebrew/bin", 0, 80),
    ("darwin", "/opt/homebrew/bin", 1000, 80),
    ("linux", "/home/linuxbrew/.linuxbrew/bin", 1000, 1000),
])
def test_group_writable_official_brew_locations_are_safe_fallbacks(
    filesystem, monkeypatch, platform, directory, owner, gid,
):
    fs = filesystem(platform)
    expected = fs.path.join(directory, "gemini")
    fs.files.add(expected)
    fs.modes[directory] = 0o775
    fs.owners[directory] = owner
    fs.groups[directory] = gid
    if platform == "linux":
        _private_posix_group_modules(monkeypatch, gid=gid)

    assert local.find_cli("gemini", fs.env) == expected
    assert directory in local.cli_environment("gemini", fs.env)["PATH"].split(":")


@pytest.mark.parametrize("platform,directory,group_case", [
    ("darwin", "/opt/homebrew/bin", "untrusted"),
    ("darwin", "/opt/homebrew/bin", "world-writable"),
    ("linux", "/home/linuxbrew/.linuxbrew/bin", "shared"),
    ("linux", "/home/linuxbrew/.linuxbrew/bin", "world-writable"),
])
def test_group_writable_official_brew_locations_reject_untrusted_or_world_writable(
    filesystem, monkeypatch, platform, directory, group_case,
):
    fs = filesystem(platform)
    executable = fs.path.join(directory, "gemini")
    fs.files.add(executable)
    fs.modes[directory] = 0o777 if group_case == "world-writable" else 0o775
    fs.groups[directory] = 80 if platform == "darwin" else 1000
    if group_case == "untrusted":
        fs.groups[directory] = 81
    if platform == "linux":
        _private_posix_group_modules(monkeypatch, shared=group_case == "shared")

    assert local.find_cli("gemini", fs.env) is None
    assert directory not in local.cli_environment("gemini", fs.env)["PATH"].split(":")


def test_inherited_nvm_bin_precedes_standard_fallback_and_child_path(filesystem):
    fs = filesystem("linux")
    nvm_bin = fs.path.join(fs.home, ".nvm", "versions", "node", "v24.0.0", "bin")
    expected = fs.path.join(nvm_bin, "gemini")
    explicit = "/configured/bin/gemini"
    fs.env["NVM_BIN"] = nvm_bin
    fs.files.update({expected, fs.path.join(nvm_bin, "node"), explicit})

    assert local.find_cli("gemini", {**fs.env, "PATH": "/configured/bin"}) == explicit
    assert local.find_cli("gemini", fs.env) == expected
    assert local.cli_environment("gemini", fs.env, executable=expected)["PATH"].split(":")[0] == nvm_bin


def test_nvm_default_alias_selects_only_its_exact_version_and_child_path(filesystem):
    fs = filesystem("linux")
    nvm_root = fs.path.join(fs.home, ".nvm")
    alias = fs.path.join(nvm_root, "alias", "default")
    selected = fs.path.join(nvm_root, "versions", "node", "v24.0.0", "bin")
    decoy = fs.path.join(nvm_root, "versions", "node", "v20.0.0", "bin")
    expected = fs.path.join(selected, "gemini")
    fs.files.update({
        alias,
        fs.path.join(selected, "node"), expected,
        fs.path.join(decoy, "node"), fs.path.join(decoy, "gemini"),
    })
    fs.contents[alias] = "v24.0.0\n"

    assert local.find_cli("gemini", fs.env) == expected
    assert local.cli_environment("gemini", fs.env, executable=expected)["PATH"].split(":")[0] == selected


def _elf64_x64_fixture(machine=62):
    return b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<HH", 2, machine) + bytes(32)


def _mach_o_arm64_fixture():
    return struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 0, 0, 0, 0)


def _posix_claude_npm_fixture(filesystem, *, platform, layout, defect=None):
    fs = filesystem(platform)
    prefix = "/npm-prefix"
    package = fs.path.join(prefix, "lib", "node_modules", "@anthropic-ai", "claude-code")
    wrapper = fs.path.join(prefix, "bin", "claude")
    launcher = fs.path.join(package, "bin", "claude.exe")
    suffix = "darwin-arm64" if platform == "darwin" else "linux-x64"
    dependency_name = "@anthropic-ai/claude-code-" + suffix
    modules = (fs.path.join(package, "node_modules") if layout == "nested"
               else fs.path.join(prefix, "lib", "node_modules"))
    target = fs.path.join(modules, dependency_name, "claude")
    version = "2.1.328"
    fs.env["NPM_CONFIG_PREFIX"] = prefix
    fs.files.update({wrapper, launcher, fs.path.join(package, "package.json")})
    fs.links[wrapper] = launcher
    fs.contents[launcher] = b"#!/bin/sh\nclaude native binary not installed\n"
    fs.contents[fs.path.join(package, "package.json")] = json.dumps({
        "name": "@anthropic-ai/claude-code",
        "version": version,
        "optionalDependencies": {dependency_name: version},
    })
    if defect != "missing":
        fs.files.update({target, fs.path.join(modules, dependency_name, "package.json")})
        fs.contents[target] = (_mach_o_arm64_fixture() if platform == "darwin"
                               else _elf64_x64_fixture(183 if defect == "architecture" else 62))
        fs.contents[fs.path.join(modules, dependency_name, "package.json")] = json.dumps({
            "name": dependency_name,
            "version": "2.1.327" if defect == "manifest" else version,
        })
        if defect == "unsafe":
            fs.modes[target] = 0o775
    return fs, target


@pytest.mark.parametrize("platform,layout", [
    ("darwin", "nested"), ("darwin", "hoisted"),
    ("linux", "nested"), ("linux", "hoisted"),
])
def test_posix_claude_npm_marker_selects_exact_platform_native_package(
    filesystem, monkeypatch, platform, layout,
):
    fs, expected = _posix_claude_npm_fixture(filesystem, platform=platform, layout=layout)
    monkeypatch.setattr(local.platform, "machine", lambda: "arm64" if platform == "darwin" else "x86_64")

    assert local.find_cli("claude", fs.env) == expected


@pytest.mark.parametrize("defect", ["missing", "manifest", "unsafe", "architecture"])
def test_posix_claude_npm_marker_rejects_invalid_native_dependency_and_continues(
    filesystem, monkeypatch, defect,
):
    fs, target = _posix_claude_npm_fixture(
        filesystem, platform="linux", layout="nested", defect=defect,
    )
    fallback = "/usr/local/bin/claude"
    fs.files.add(fallback)
    monkeypatch.setattr(local.platform, "machine", lambda: "x86_64")

    assert local.find_cli("claude", fs.env) == fallback
    assert target != fallback


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_explicit_path_has_priority_over_standard_install(filesystem, platform):
    fs = filesystem(platform)
    explicit = r"D:\Custom Tools" if platform == "win32" else "/custom tools/bin"
    values = {**fs.env, "PATH": explicit}
    expected = fs.path.join(explicit, fs.binary("codex"))
    fs.files.update({expected, fs.path.join(fs.home, ".local", "bin", fs.binary("codex"))})
    assert local.find_cli("codex", values) == expected


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_empty_relative_and_project_paths_are_not_implicit_fallbacks(filesystem, platform):
    fs = filesystem(platform)
    values = {**fs.env, "PATH": ";.;bin;.." if platform == "win32" else ":.:bin:.."}
    fs.files.update({"codex", "codex.exe", fs.path.join(fs.home, "project", fs.binary("codex"))})
    assert local.find_cli("codex", values) is None
    assert local.find_cli("../codex", values) is None
    child = local.cli_environment("codex", values)
    assert all(fs.path.isabs(entry) for entry in child["PATH"].split(";" if platform == "win32" else ":"))


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("mode", [0o775, 0o777])
def test_other_writable_fallback_directory_is_not_used(filesystem, platform, mode):
    fs = filesystem(platform)
    directory = fs.path.join(fs.home, ".local", "bin")
    fs.files.add(fs.path.join(directory, "codex"))
    fs.modes[directory] = mode
    assert local.find_cli("codex", fs.env) is None
    assert directory not in local.cli_environment("codex", fs.env)["PATH"].split(":")


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_opencode_native_installer_directory(filesystem, platform):
    fs = filesystem(platform)
    expected = fs.path.join(fs.home, ".opencode", "bin", fs.binary("opencode"))
    fs.files.add(expected)
    assert local.find_cli("opencode", fs.env) == expected
    assert local.find_cli("codex", fs.env) is None


def test_mac_ollama_app_resources_are_only_used_for_ollama(filesystem):
    fs = filesystem("darwin")
    expected = "/Applications/Ollama.app/Contents/Resources/ollama"
    fs.files.add(expected)
    assert local.find_cli("ollama", fs.env) == expected
    assert local.find_cli("codex", fs.env) is None


def test_windows_native_codex_antigravity_and_ollama_directories(filesystem):
    fs = filesystem("win32")
    for command, parts in [("codex", ("Programs", "OpenAI", "Codex", "bin")), ("agy", ("agy", "bin")), ("ollama", ("Programs", "Ollama"))]:
        expected = ntpath.join(fs.home, "AppData", "Local", *parts, command + ".exe")
        fs.files.add(expected)
        assert local.find_cli(command, fs.env) == expected


@pytest.mark.parametrize("scope", ["user", "machine"])
def test_windows_winget_antigravity_with_stale_gui_path(filesystem, scope):
    fs = filesystem("win32")
    root = (ntpath.join(fs.home, "AppData", "Local", "Microsoft")
            if scope == "user" else r"C:\Program Files")
    executable = ntpath.join(root, "WinGet", "Links", "agy.exe")
    fs.files.add(executable)

    assert local.find_cli("agy", fs.env) == executable
    assert local.find_cli("gemini", fs.env) is None


def _windows_install_environment(tmp_path):
    return {
        "PATH": str(tmp_path / "empty PATH"),
        "USERPROFILE": str(tmp_path / "profile"),
        "APPDATA": str(tmp_path / "roaming"),
        "LOCALAPPDATA": str(tmp_path / "local"),
        "PROGRAMFILES": str(tmp_path / "program files"),
        "NPM_CONFIG_PREFIX": "",
    }


@pytest.mark.skipif(local.sys.platform != "win32", reason="requires Windows PATH and PATHEXT resolution")
def test_windows_global_npm_gemini_with_stale_gui_path_and_no_cmd_pathext(tmp_path, monkeypatch):
    environment = _windows_install_environment(tmp_path)
    prefix = tmp_path / "roaming" / "npm"
    wrapper = prefix / "gemini.cmd"
    entry = prefix / "node_modules" / "@google" / "gemini-cli" / "dist" / "index.js"
    node = tmp_path / "program files" / "nodejs" / "node.exe"
    entry.parent.mkdir(parents=True)
    entry.touch()
    wrapper.touch()
    node.parent.mkdir(parents=True)
    node.touch()
    monkeypatch.setenv("PATHEXT", ".EXE")

    assert local.find_cli("gemini", environment) == str(wrapper)
    assert local.find_cli("agy", environment) is None
    assert local.cli_argv([str(wrapper), "--version"], environment) == [str(node), str(entry), "--version"]


def test_windows_managed_freetoken_engine_uses_only_native_executable(filesystem, monkeypatch):
    fs = filesystem("win32")
    managed = ntpath.join(fs.home, "AppData", "Local", "FreeToken")
    expected = ntpath.join(managed, "venv", "Scripts", "ft.exe")
    decoy = ntpath.join(managed, "other", "nested", "ft.exe")
    fs.files.update({expected, decoy})
    monkeypatch.setattr(discovery, "find_cli", local.find_cli)

    assert local.find_cli("ft", fs.env) == expected
    assert discovery._installed("freetoken", fs.env)
    canonical_lookup = ntpath.join(managed, "venv", "Scripts", "ft")
    managed_lookups = {query for query in fs.queries if query.startswith(managed + "\\")}
    assert managed_lookups == {canonical_lookup}
    assert decoy not in fs.queries


@pytest.mark.parametrize(
    "name,accepted",
    [
        ("ft.exe", True), ("ft.ExE", True), ("ft.com", False), ("ft.COM", False),
        ("ft.cmd", False), ("ft.BAT", False), ("ft", False),
    ],
)
def test_windows_freetoken_cli_accepts_only_exe_suffix(name, accepted):
    found = ntpath.join(r"D:\Configured Tools", name)

    assert local._compatible_windows_cli(found, {}) == (found if accepted else None)


@pytest.mark.parametrize("extension", [".cmd", ".bat", ".com"])
def test_windows_freetoken_non_exe_only_is_not_installed(filesystem, monkeypatch, extension):
    fs = filesystem("win32")
    search = r"D:\Configured Tools"
    fs.env["PATH"] = search
    fs.files.add(ntpath.join(search, "ft" + extension))
    monkeypatch.setattr(discovery, "find_cli", local.find_cli)

    assert local.find_cli("ft", fs.env) is None
    assert not discovery._installed("freetoken", fs.env)


@pytest.mark.parametrize("extension", [".cmd", ".bat", ".com"])
def test_windows_freetoken_non_exe_path_falls_through_to_managed_engine(filesystem, monkeypatch, extension):
    fs = filesystem("win32")
    search = r"D:\Configured Tools"
    managed = ntpath.join(fs.home, "AppData", "Local", "FreeToken", "venv", "Scripts")
    expected = ntpath.join(managed, "ft.exe")
    fs.env["PATH"] = search
    fs.files.update({ntpath.join(search, "ft" + extension), expected})
    monkeypatch.setattr(discovery, "find_cli", local.find_cli)

    assert local.find_cli("ft", fs.env) == expected
    assert discovery._installed("freetoken", fs.env)


def test_windows_freetoken_native_exe_wins_over_same_path_wrapper_and_managed_engine(filesystem):
    fs = filesystem("win32")
    search = r"D:\Configured Tools"
    explicit = ntpath.join(search, "ft.exe")
    managed = ntpath.join(fs.home, "AppData", "Local", "FreeToken", "venv", "Scripts", "ft.exe")
    fs.env["PATH"] = search
    fs.files.update({explicit, ntpath.join(search, "ft.cmd"), managed})

    assert local.find_cli("ft", fs.env) == explicit


def test_windows_freetoken_batch_does_not_hide_later_native_path(filesystem):
    fs = filesystem("win32")
    first, second = r"D:\Earlier Wrapper", r"D:\Later Native"
    expected = ntpath.join(second, "ft.exe")
    managed = ntpath.join(fs.home, "AppData", "Local", "FreeToken", "venv", "Scripts", "ft.exe")
    fs.env["PATH"] = first + ";" + second
    fs.files.update({ntpath.join(first, "ft.cmd"), expected, managed})

    assert local.find_cli("ft", fs.env) == expected


@pytest.mark.skipif(local.sys.platform != "win32", reason="requires native Windows PATH and PATHEXT resolution")
@pytest.mark.parametrize("extension", [".cmd", ".CMD", ".bat", ".BAT", ".com", ".COM"])
@pytest.mark.parametrize("with_managed_engine", [False, True])
def test_native_windows_synthetic_freetoken_non_exe_is_ignored(
    tmp_path, monkeypatch, extension, with_managed_engine,
):
    search = tmp_path / "configured tools"
    search.mkdir()
    (search / ("ft" + extension)).touch()
    profile = tmp_path / "profile"
    app_data = tmp_path / "local"
    managed = app_data / "FreeToken" / "venv" / "Scripts"
    managed.mkdir(parents=True)
    if with_managed_engine:
        (managed / "ft.exe").touch()
    monkeypatch.setenv("PATHEXT", ".COM;.CMD;.EXE;.BAT")
    environment = {
        "PATH": str(search),
        "USERPROFILE": str(profile),
        "APPDATA": str(tmp_path / "roaming"),
        "LOCALAPPDATA": str(app_data),
        "PROGRAMFILES": str(tmp_path / "program files"),
        "NPM_CONFIG_PREFIX": "",
    }
    expected = str(managed / "ft.exe") if with_managed_engine else None

    actual = local.find_cli("ft", environment)
    if expected is None:
        assert actual is None
    else:
        assert ntpath.normcase(actual) == ntpath.normcase(expected)



@pytest.mark.skipif(local.sys.platform != "win32", reason="requires native Windows PATH and PATHEXT resolution")
@pytest.mark.parametrize("extension", [".cmd", ".CMD", ".bat", ".BAT", ".com", ".COM"])
def test_native_windows_managed_freetoken_requires_ft_exe(tmp_path, monkeypatch, extension):
    search = tmp_path / "empty PATH"
    search.mkdir()
    app_data = tmp_path / "local"
    managed = app_data / "FreeToken" / "venv" / "Scripts"
    managed.mkdir(parents=True)
    (managed / ("ft" + extension)).touch()
    monkeypatch.setenv("PATHEXT", ".COM;.CMD;.EXE;.BAT")
    environment = {
        "PATH": str(search),
        "USERPROFILE": str(tmp_path / "profile"),
        "APPDATA": str(tmp_path / "roaming"),
        "LOCALAPPDATA": str(app_data),
        "PROGRAMFILES": str(tmp_path / "program files"),
        "NPM_CONFIG_PREFIX": "",
    }

    assert local.find_cli("ft", environment) is None
    assert not discovery._installed("freetoken", environment)


@pytest.mark.skipif(local.sys.platform != "win32", reason="requires native Windows PATH and PATHEXT resolution")
@pytest.mark.parametrize(
    "with_batch,with_managed_engine",
    [(False, False), (True, True), (False, True)],
)
def test_native_windows_synthetic_freetoken_exe_precedes_managed_engine(
    tmp_path, monkeypatch, with_batch, with_managed_engine,
):
    search = tmp_path / "configured tools"
    search.mkdir()
    explicit = search / "ft.exe"
    explicit.touch()
    if with_batch:
        (search / "ft.CMD").touch()
    app_data = tmp_path / "local"
    managed = app_data / "FreeToken" / "venv" / "Scripts"
    managed.mkdir(parents=True)
    managed_executable = managed / "ft.exe"
    if with_managed_engine:
        managed_executable.touch()
    monkeypatch.setenv("PATHEXT", ".COM;.CMD;.EXE;.BAT")
    environment = {
        "PATH": str(search),
        "USERPROFILE": str(tmp_path / "profile"),
        "APPDATA": str(tmp_path / "roaming"),
        "LOCALAPPDATA": str(app_data),
        "PROGRAMFILES": str(tmp_path / "program files"),
        "NPM_CONFIG_PREFIX": "",
    }

    # Empty synthetic files exercise native path resolution; no launcher is invoked.
    actual = local.find_cli("ft", environment)
    assert actual is not None
    assert ntpath.normcase(actual) == ntpath.normcase(str(explicit))


def test_windows_explicit_path_key_is_case_insensitive(filesystem):
    fs = filesystem("win32")
    fs.files.add(r"D:\Custom Tools\codex.exe")
    assert local.find_cli("codex", {"Path": r"D:\Custom Tools"}) == r"D:\Custom Tools\codex.exe"


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
@pytest.mark.parametrize("module,command", [
    ("codex_cli", "codex"), ("claude_cli", "claude"), ("gemini_cli", "gemini"),
    ("antigravity_cli", "agy"), ("opencode_cli", "opencode"),
])
def test_catalog_and_execution_use_same_resolved_executable(filesystem, monkeypatch, platform, module, command):
    from importlib import import_module
    backend = import_module("core.verify.backends." + module)
    fs = filesystem(platform)
    expected = fs.path.join(fs.home, ".local", "bin", fs.binary(command))
    fs.files.add(expected)
    monkeypatch.setattr(backend, "find_cli", local.find_cli)
    monkeypatch.setattr(cli_discovery, "find_cli", local.find_cli)
    captured = []
    def catalog(path, environ, result):
        captured.append(path)
        result.update(ok=True, models=["fixture-model"])
    if module in {"codex_cli", "claude_cli"}:
        monkeypatch.setattr(cli_discovery, "_codex" if command == "codex" else "_claude", catalog)
    else:
        target = import_module("core.verify.backends._gemini_cli_runtime") if command == "gemini" else backend
        monkeypatch.setattr(target, "check_catalog", lambda path, environ: captured.append(path) or {"ok": True, "models": ["fixture-model"]})
    result = cli_discovery.cli_catalog(module, fs.env)
    assert result["installed"] and result["ok"]
    assert captured == [expected]
    assert backend._resolve_cli() == expected
    assert backend._available()


@pytest.mark.parametrize("command,entry", [
    ("codex", "@openai/codex/bin/codex.js"),
    ("gemini", "@google/gemini-cli/dist/index.js"),
    ("opencode", "opencode-ai/bin/opencode"),
])
def test_windows_npm_launchers_preserve_spaces_and_metacharacter_arguments(tmp_path, monkeypatch, command, entry):
    monkeypatch.setattr(local, "sys", SimpleNamespace(platform="win32"))
    prefix = tmp_path / "User With Spaces" / "npm"
    target = prefix / "node_modules" / entry
    target.parent.mkdir(parents=True)
    target.write_text("fixture, never executed", encoding="utf-8")
    node = prefix / "node.exe"
    node.write_text("fixture, never executed", encoding="utf-8")
    arguments = ["a path with spaces", "literal & whoami", "$(literal)", 'quoted "value"', "100% literal"]
    result = local.cli_argv([str(prefix / (command + ".cmd")), *arguments], {})
    assert result == [str(node), str(target), *arguments]


def test_windows_unknown_batch_launcher_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(OSError, match="not supported"):
        local.cli_argv([str(tmp_path / "unknown.cmd"), "status"], {})


@pytest.mark.parametrize("installed,reachable", [(False, True), (True, False)])
def test_ollama_binary_presence_and_http_service_are_independent(monkeypatch, installed, reachable):
    monkeypatch.setattr(discovery, "find_cli", lambda *args: "/usr/local/bin/ollama" if installed else None)
    def probe(*args):
        if not reachable:
            raise discovery._DiscoveryError("Ollama service is unavailable.")
        return ["fixture-model"], "ollama_local", "OLLAMA_MODEL", {"host": "http://127.0.0.1:11434"}
    monkeypatch.setattr(discovery, "_probe", probe)
    result = discovery.check_provider("ollama", {})
    assert result["installed"] is installed
    assert result["ok"] is reachable
    assert result["models"] == (["fixture-model"] if reachable else [])


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("mode", [0o775, 0o777])
def test_other_writable_fallback_executable_is_not_used(filesystem, platform, mode):
    fs = filesystem(platform)
    candidate = fs.path.join(fs.home, ".local", "bin", "codex")
    fs.files.add(candidate)
    fs.modes[candidate] = mode
    assert local.find_cli("codex", fs.env) is None


@pytest.mark.parametrize("module", ["codex_cli", "claude_cli", "gemini_cli"])
def test_missing_cli_cannot_fall_back_to_current_directory(monkeypatch, module):
    from importlib import import_module
    from core.verify.backends.errors import ConfigError
    backend = import_module("core.verify.backends." + module)
    monkeypatch.setattr(backend, "find_cli", lambda *args: None)
    with pytest.raises(ConfigError, match="not found"):
        backend._resolve_cli()


@pytest.mark.parametrize("module,command", [("antigravity_cli", "agy"), ("claude_cli", "claude")])
@pytest.mark.parametrize("with_native", [False, True])
def test_windows_unqualified_or_broken_wrapper_matches_catalog_and_execution(
    filesystem, monkeypatch, module, command, with_native,
):
    from importlib import import_module
    from core.verify.backends.errors import ConfigError
    backend = import_module("core.verify.backends." + module)
    fs = filesystem("win32")
    first, second = r"D:\Earlier Wrapper", r"D:\Later Native"
    fs.env["PATH"] = first + ";" + second
    fs.files.add(ntpath.join(first, command + ".cmd"))
    expected = ntpath.join(second, command + ".exe") if with_native else None
    if expected:
        fs.files.add(expected)
    monkeypatch.setattr(backend, "find_cli", local.find_cli)
    monkeypatch.setattr(cli_discovery, "find_cli", local.find_cli)
    captured = []
    if command == "claude":
        def catalog(path, environ, result):
            captured.append(path)
            result.update(ok=True, models=["fixture-model"])
        monkeypatch.setattr(cli_discovery, "_claude", catalog)
    else:
        monkeypatch.setattr(backend, "check_catalog", lambda path, environ: captured.append(path) or {"ok": True, "models": ["fixture-model"]})
    result = cli_discovery.cli_catalog(module, fs.env)
    assert result["installed"] is with_native
    assert result["ok"] is with_native
    assert captured == ([expected] if with_native else [])
    assert backend._available() is with_native
    if with_native or command == "agy":
        assert backend._resolve_cli() == expected
    else:
        with pytest.raises(ConfigError, match="not found"):
            backend._resolve_cli()
    if not with_native:
        assert result["authenticated"] is False and result["models"] == []


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("mode", [0o775, 0o777])
@pytest.mark.parametrize("writable_target", ["directory", "executable"])
def test_unsafe_fallback_reports_not_installed_without_launching(
    filesystem, monkeypatch, platform, mode, writable_target,
):
    fs = filesystem(platform)
    directory = fs.path.join(fs.home, ".local", "bin")
    executable = fs.path.join(directory, "codex")
    fs.files.add(executable)
    fs.modes[directory if writable_target == "directory" else executable] = mode
    monkeypatch.setattr(cli_discovery, "find_cli", local.find_cli)
    monkeypatch.setattr(cli_discovery, "_Session", lambda *args, **kwargs: pytest.fail("untrusted fallback must not launch"))
    result = cli_discovery.cli_catalog("codex_cli", fs.env)
    assert result["installed"] is False and result["authenticated"] is False
    assert result["ok"] is False and result["models"] == []


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("mode", [0o775, 0o777])
def test_explicit_user_path_preserves_other_writable_installation(filesystem, platform, mode):
    fs = filesystem(platform)
    directory = "/explicitly/configured/bin"
    executable = posixpath.join(directory, "codex")
    fs.files.add(executable)
    fs.modes[directory] = fs.modes[executable] = mode
    assert local.find_cli("codex", {**fs.env, "PATH": directory}) == executable



def _write_pe_fixture(path, machine):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Sufficient header for offline format and architecture checks. Never launched.
    dos = b"MZ" + bytes(58) + struct.pack("<I", 64)
    coff = struct.pack("<4sHHIIIHH", b"PE\0\0", machine, 1, 0, 0, 0, 240, 0x22)
    path.write_bytes(dos + coff + struct.pack("<H", 0x20B) + bytes(278))


@pytest.mark.skipif(local.sys.platform != "win32", reason="requires Windows PATH and PATHEXT resolution")
@pytest.mark.parametrize("layout,machine,defect", [
    ("linked", "AMD64", None),
    ("nested", "AMD64", None),
    ("hoisted", "ARM64", None),
    ("nested", "AMD64", "architecture"),
    ("nested", "AMD64", "version"),
    ("nested", "AMD64", "invalid PE"),
])
def test_windows_claude_npm_catalog_and_execution_select_the_same_usable_binary(
    tmp_path, monkeypatch, layout, machine, defect,
):
    from core.verify.backends import claude_cli
    prefix = tmp_path / "First Npm With Spaces"
    later = tmp_path / "Other Native" / "claude.exe"
    env = _windows_install_environment(tmp_path)
    env["PATH"] = str(prefix) + ";" + str(later.parent)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PATHEXT", ".EXE;.CMD")
    monkeypatch.setattr("platform.machine", lambda: machine)
    arch, pe_machine = ("x64", 0x8664) if machine == "AMD64" else ("arm64", 0xAA64)
    _write_pe_fixture(later, pe_machine)
    package = prefix / "node_modules" / "@anthropic-ai" / "claude-code"
    wrapper = prefix / "claude.cmd"
    legacy = package / "bin" / "claude.exe"
    legacy.parent.mkdir(parents=True)
    wrapper.write_text('@"%~dp0\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe" %*\n')
    if layout == "linked":
        target = legacy
        _write_pe_fixture(target, pe_machine)
    else:
        legacy.write_bytes(b"# text placeholder".ljust(500))
        version = "2.1.328"
        dependency_name = f"@anthropic-ai/claude-code-win32-{arch}"
        (package / "package.json").write_text(json.dumps({
            "name": "@anthropic-ai/claude-code", "version": version,
            "optionalDependencies": {dependency_name: version},
        }), encoding="utf-8")
        modules = prefix / "node_modules" if layout == "hoisted" else package / "node_modules"
        target = modules / dependency_name / "claude.exe"
        _write_pe_fixture(target, 0xAA64 if defect == "architecture" else pe_machine)
        if defect == "invalid PE":
            target.write_bytes(b"MZ" + bytes(500))
        (target.parent / "package.json").write_text(json.dumps({
            "name": dependency_name, "version": "2.1.327" if defect == "version" else version,
        }), encoding="utf-8")

    expected = str(later if defect else target)
    captured = []

    def catalog(path, environ, result):
        captured.append(path)
        result.update(ok=True, models=["fixture-model"])

    monkeypatch.setattr(cli_discovery, "_claude", catalog)
    assert cli_discovery.cli_catalog("claude_cli", env)["ok"] is True
    assert [ntpath.normcase(path) for path in captured] == [ntpath.normcase(expected)]
    assert ntpath.normcase(claude_cli._resolve_cli()) == ntpath.normcase(expected)
    if defect:
        with pytest.raises(OSError, match="installed package"):
            local.cli_argv([str(wrapper)], env)
    else:
        arguments = ["a path with spaces", "literal & whoami", "$(literal)", 'quoted "value"', "100% literal"]
        assert local.cli_argv([str(wrapper), *arguments], env) == [expected, *arguments]


@pytest.mark.parametrize("shared", [False, True], ids=["private-group", "shared-group"])
def test_umask_002_home_install_is_trusted_only_with_a_user_private_group(filesystem, monkeypatch, shared):
    # A vendor installer run under umask 002 leaves ~/.local/bin and the CLI 0775.
    fs = filesystem("linux")
    directory = fs.path.join(fs.home, ".local", "bin")
    executable = fs.path.join(directory, "claude")
    fs.files.add(executable)
    fs.modes[directory] = 0o775
    fs.modes[executable] = 0o775
    _private_posix_group_modules(monkeypatch, shared=shared)

    found = local.find_cli("claude", fs.env)

    assert found == (None if shared else executable)
    assert (directory in local.cli_environment("claude", fs.env)["PATH"].split(":")) is not shared


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_group_writable_home_install_owned_by_another_user_stays_untrusted(filesystem, monkeypatch, platform):
    fs = filesystem(platform)
    directory = fs.path.join(fs.home, ".local", "bin")
    executable = fs.path.join(directory, "claude")
    fs.files.add(executable)
    fs.modes[directory] = 0o775
    if platform == "linux":
        fs.owners[directory] = 1001
    _private_posix_group_modules(monkeypatch)

    assert local.find_cli("claude", fs.env) is None


def _node_only_on_the_process_path(fs, npm=r"C:\npm"):
    fs.files.update({
        npm + r"\codex.cmd", npm + r"\node_modules\@openai\codex\bin\codex.js",
        r"C:\nodejs\node.exe",
    })
    fs.env["PATH"] = r"C:\nodejs"  # os.environ only; never in the caller's mapping
    return npm + r"\codex.cmd", {"USERPROFILE": fs.home}


def test_cli_argv_inherit_false_never_reads_the_process_environment(filesystem):
    fs = filesystem("win32")
    launcher, caller = _node_only_on_the_process_path(fs)

    inherited = local.cli_argv([launcher, "login"], caller)
    assert inherited == [
        r"C:\nodejs\node.exe", r"C:\npm\node_modules\@openai\codex\bin\codex.js", "login",
    ]
    with pytest.raises(OSError, match="Node.js"):
        local.cli_argv([launcher, "login"], caller, inherit=False)

    caller["PATH"] = r"C:\nodejs"  # the caller's own mapping may still supply it
    assert local.cli_argv([launcher], caller, inherit=False)[0] == r"C:\nodejs\node.exe"


def test_find_cli_inherit_false_threads_through_windows_launcher_checks(filesystem):
    fs = filesystem("win32")
    launcher, caller = _node_only_on_the_process_path(fs, npm=r"C:\Roaming\npm")
    caller["APPDATA"] = r"C:\Roaming"

    assert local.find_cli("codex", caller) == launcher
    assert local.find_cli("codex", caller, inherit=False) is None


@pytest.mark.parametrize("config, trusted", [
    ("passwd: files\ngroup: files\n", True),
    ("passwd: files systemd\ngroup: files systemd\n", True),
    ("passwd: files [NOTFOUND=return] systemd\ngroup: files\n", True),
    ("# passwd: sss\npasswd:  files # local\ngroup: files\nhosts: dns\n", True),
    ("passwd: files sss\ngroup: files sss\n", False),
    ("passwd: files\ngroup: files sss\n", False),
    ("passwd: files ldap\ngroup: files\n", False),
    ("passwd: compat\ngroup: compat\n", False),
    ("passwd: files nis\ngroup: files nisplus\n", False),
    ("passwd: files winbind\ngroup: files\n", False),
    ("passwd: db files\ngroup: files\n", False),
    ("passwd: files [NOTFOUND=return\ngroup: files\n", False),
    ("passwd: files\n", False),
    ("group: files\n", False),
    ("passwd:\ngroup: files\n", False),
    ("passwd: files\npasswd: sss\ngroup: files\n", False),
    ("", False),
    (None, False),
])
def test_user_private_group_requires_enumerable_local_account_sources(
    filesystem, monkeypatch, config, trusted,
):
    fs = filesystem("linux")
    directory = "/home/linuxbrew/.linuxbrew/bin"
    fs.files.add(directory + "/gemini")
    fs.modes[directory] = 0o775
    _private_posix_group_modules(monkeypatch, gid=1000)
    monkeypatch.setattr(local, "_read_nsswitch", lambda: config)

    found = local.find_cli("gemini", fs.env)

    assert (found == directory + "/gemini") is trusted
    assert (directory in local.cli_environment("gemini", fs.env)["PATH"].split(":")) is trusted


def test_read_nsswitch_missing_or_undecodable_file_is_not_trusted(monkeypatch, tmp_path):
    monkeypatch.setattr(local, "_NSSWITCH_CONF", str(tmp_path / "absent"))
    assert local._read_nsswitch() is None
    broken = tmp_path / "nsswitch.conf"
    broken.write_bytes(b"passwd: files\xff\n")
    monkeypatch.setattr(local, "_NSSWITCH_CONF", str(broken))
    assert local._read_nsswitch() is None
    assert local._enumerable_account_sources(local._read_nsswitch()) is False
    broken.write_text("passwd: files\ngroup: files\n", encoding="utf-8")
    assert local._enumerable_account_sources(local._read_nsswitch()) is True
