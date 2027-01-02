# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded CLI lookup for desktop processes without a login-shell PATH."""
from __future__ import annotations

import json
import ntpath
import os
from pathlib import Path
import platform
import posixpath
import re
import shutil
import stat
import struct
import sys
from collections.abc import Mapping


_CLAUDE_PACKAGE = "@anthropic-ai/claude-code"
_MAX_NPM_MANIFEST_BYTES = 64 * 1024
_CPU_ARCH = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}
_NSSWITCH_CONF = "/etc/nsswitch.conf"
# Sources whose users and groups pwd.getpwall() can enumerate completely.
_ENUMERABLE_ACCOUNT_SOURCES = frozenset({"files", "systemd"})
_HOMEBREW_BINS = {
    "darwin": {"/opt/homebrew/bin", "/usr/local/bin"},
    "linux": {"/home/linuxbrew/.linuxbrew/bin"},
}


def _environment(environ: Mapping[str, str] | None, *, inherit: bool = True) -> dict[str, str]:
    # inherit=False: the caller's mapping is the whole environment (it may have
    # removed names from the process environment on purpose).
    base = os.environ if inherit else {}
    if sys.platform == "win32":
        values = {key.upper(): value for key, value in base.items()}
        if environ is not None:
            values.update({key.upper(): value for key, value in environ.items()})
    else:
        values = dict(base)
        if environ is not None:
            values.update(environ)
    return values


def _nvm_bin(values: Mapping[str, str]) -> str | None:
    active = values.get("NVM_BIN")
    if active:
        return posixpath.normpath(active) if posixpath.isabs(active) and ":" not in active else None

    configured = values.get("NVM_DIR")
    home = values.get("HOME", "")
    if not posixpath.isabs(home):
        home = str(Path.home())
    xdg = values.get("XDG_CONFIG_HOME", "")
    roots = [configured] if configured else [posixpath.join(home, ".nvm")]
    if not configured and posixpath.isabs(xdg):
        roots.insert(0, posixpath.join(xdg, "nvm"))
    for root in roots:
        if not posixpath.isabs(root) or ":" in root:
            continue
        alias = Path(root) / "alias" / "default"
        if not _trusted_posix_file(alias):
            continue
        try:
            with alias.open("rb") as stream:
                version = stream.read(64)
        except OSError:
            return None
        # A desktop launch may not have sourced nvm.sh. Read only a pinned default.
        if len(version) == 64:
            return None
        match = re.fullmatch(rb"v?([0-9]+\.[0-9]+\.[0-9]+)", version.strip())
        if match:
            installed = "v" + match[1].decode("ascii")
            return posixpath.normpath(posixpath.join(root, "versions", "node", installed, "bin"))
        return None
    return None


def _directories(command: str, values: Mapping[str, str]) -> tuple[list[str], list[str]]:
    windows = sys.platform == "win32"
    path = ntpath if windows else posixpath
    separator = ";" if windows else ":"
    explicit = [item for item in values.get("PATH", "").split(separator) if path.isabs(item)]
    raw_home = values.get("USERPROFILE" if windows else "HOME", "")
    home = raw_home if path.isabs(raw_home) else str(Path.home())
    standard = [path.join(home, ".local", "bin"), path.join(home, "bin"),
                path.join(home, ".bun", "bin"), path.join(home, ".npm-global", "bin")]
    if not windows and (nvm := _nvm_bin(values)) is not None:
        standard.append(nvm)
    prefix = values.get("NPM_CONFIG_PREFIX") or values.get("npm_config_prefix")
    if prefix and path.isabs(prefix):
        standard.append(prefix if windows else path.join(prefix, "bin"))
    if windows:
        roaming = values.get("APPDATA") or path.join(home, "AppData", "Roaming")
        local = values.get("LOCALAPPDATA") or path.join(home, "AppData", "Local")
        programs = values.get("PROGRAMFILES") or r"C:\Program Files"
        standard += [path.join(roaming, "npm"), path.join(programs, "nodejs")]
        if command == "codex":
            standard.append(path.join(local, "Programs", "OpenAI", "Codex", "bin"))
        if command == "agy":
            standard.extend([
                path.join(local, "agy", "bin"),
                path.join(local, "Microsoft", "WinGet", "Links"),
                path.join(programs, "WinGet", "Links"),
            ])
        if command == "ollama":
            standard.append(path.join(local, "Programs", "Ollama"))
        if command == "ft":
            # FreeToken Desktop keeps its native engine outside PATH. Resolve only
            # the documented managed venv executable; never search its tree.
            standard.append(path.join(local, "FreeToken", "venv", "Scripts"))
    elif sys.platform == "darwin":
        standard += ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "/usr/bin", "/bin"]
        if command == "ollama":
            standard += ["/Applications/Ollama.app/Contents/Resources",
                         path.join(home, "Applications", "Ollama.app", "Contents", "Resources")]
    else:
        standard += ["/usr/local/bin", "/usr/bin", "/bin", "/snap/bin",
                     "/home/linuxbrew/.linuxbrew/bin", path.join(home, ".linuxbrew", "bin")]
    if command == "opencode":
        standard.append(path.join(home, ".opencode", "bin"))
    # Bounded paths only: never scan project directories or version trees.
    return list(dict.fromkeys(explicit)), [item for item in dict.fromkeys(standard)
                                          if path.isabs(item) and item not in explicit]


def _trusted_directory(directory: str) -> bool:
    if sys.platform == "win32":
        return True  # Windows ACLs and executable checks are enforced by the OS.
    try:
        info = os.stat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & stat.S_IWOTH or info.st_uid not in {0, os.getuid()}:
            return False
        if not info.st_mode & stat.S_IWGRP:
            return True
        if _user_private_group(info):
            # umask 002 (Ubuntu/Fedora default) makes installer-created
            # directories group-writable; a user-private group adds no writer.
            return True
        return (
            directory in _HOMEBREW_BINS.get(sys.platform, ())
            and str(Path(directory).resolve(strict=True)) == directory
            and _trusted_homebrew_group(info)
        )
    except (OSError, RuntimeError):
        return False


def _trusted_homebrew_group(info: os.stat_result) -> bool:
    if sys.platform == "darwin":
        return info.st_gid == 80  # macOS's built-in admin group.
    # Linuxbrew uses the installer's primary group. Allow a private group only.
    return _user_private_group(info)


def _read_nsswitch() -> str | None:
    try:
        with open(_NSSWITCH_CONF, encoding="utf-8") as stream:
            return stream.read(64 * 1024)
    except (OSError, UnicodeError):
        return None


def _enumerable_account_sources(config: str | None) -> bool:
    """True only when passwd and group list nothing but enumerable local sources."""
    if config is None:
        return False
    databases: dict[str, list[list[str]]] = {"passwd": [], "group": []}
    for line in config.splitlines():
        name, separator, value = line.split("#", 1)[0].partition(":")
        if separator and name.strip() in databases:
            # ``[NOTFOUND=return]`` clauses only steer the lookup order.
            databases[name.strip()].append(re.sub(r"\[[^\]]*\]", " ", value).split())
    return all(
        lines and all(sources and set(sources) <= _ENUMERABLE_ACCOUNT_SOURCES for sources in lines)
        for lines in databases.values()
    )


def _user_private_group(info: os.stat_result) -> bool:
    """True when the owner is the current user and the group is theirs alone.

    With user-private groups (one group per user, named after them, with no
    other member) group-write grants nobody else access. macOS shares
    ``staff`` among users, so it never qualifies there. ``pwd.getpwall()`` cannot
    see non-enumerated (LDAP/SSSD) users who share the gid, so the group is
    trusted only when nsswitch.conf lists enumerable local sources alone.
    """
    if sys.platform in {"win32", "darwin"} or info.st_uid != os.getuid():
        return False
    if not _enumerable_account_sources(_read_nsswitch()):
        return False
    try:
        import grp
        import pwd
    except ImportError:
        return False  # No account database: the group cannot be proven private.
    try:
        user = pwd.getpwuid(info.st_uid)
        group = grp.getgrgid(info.st_gid)
        return (
            user.pw_gid == info.st_gid and group.gr_name == user.pw_name
            and set(group.gr_mem) <= {user.pw_name, "root"}
            and {entry.pw_uid for entry in pwd.getpwall() if entry.pw_gid == info.st_gid} - {0} == {info.st_uid}
        )
    except KeyError:
        return False


def _trusted_posix_file(path: str | Path) -> bool:
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & stat.S_IWOTH:
            return False
        if info.st_uid not in {0, os.getuid()}:
            return False
        return not info.st_mode & stat.S_IWGRP or _user_private_group(info)
    except OSError:
        return False


def find_cli(
    command: str, environ: Mapping[str, str] | None = None, *, inherit: bool = True,
) -> str | None:
    """Honor absolute PATH entries before fixed, executable installer locations."""
    if not command or "/" in command or "\\" in command:
        return None
    values = _environment(environ, inherit=inherit)
    explicit, standard = _directories(command.removesuffix(".exe").removesuffix(".cmd"), values)
    for fallback, directories in ((False, explicit), (True, standard)):
        for directory in directories:
            if fallback and not _trusted_directory(directory):
                continue
            if sys.platform == "win32":
                # Absolute commands avoid Windows' implicit current-directory search.
                found = shutil.which(ntpath.join(directory, command), path=directory)
                found = _compatible_windows_cli(found, values, inherit=inherit)
                if found is None and not ntpath.splitext(command)[1]:
                    found = _compatible_windows_cli(
                        shutil.which(ntpath.join(directory, command + ".exe"), path=directory),
                        values, inherit=inherit,
                    )
                if found is None and command in {"claude", "gemini"}:
                    # Known npm launchers can be resolved even when PATHEXT omits .CMD.
                    # Compatibility is decided by their installed package, without invoking cmd.exe.
                    wrapper = Path(directory) / (command + ".cmd")
                    try:
                        if wrapper.is_file():
                            found = _compatible_windows_cli(str(wrapper), values, inherit=inherit)
                    except OSError:
                        continue
            else:
                found = shutil.which(command, path=directory)
                if found and fallback and not _trusted_posix_file(found):
                    continue
                if found and command == "claude" and sys.platform in {"darwin", "linux"}:
                    found = _posix_claude(found)
            if found:
                if command.removesuffix(".exe") == "claude":
                    return _prefer_native_claude(found, values)
                return found
    return None


def npm_claude_modules(path: str) -> Path | None:
    """The ``node_modules`` folder holding this Claude CLI, if npm installed it."""
    try:
        resolved = Path(path).resolve()
        # Outermost first: a nested platform package sits below claude-code's own.
        for folder in reversed((resolved, *resolved.parents)):
            if (folder.name.startswith("claude-code") and folder.parent.name == "@anthropic-ai"
                    and folder.parent.parent.name == "node_modules"):
                return folder.parent.parent
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def _release(text: object) -> tuple[int, ...] | None:
    if not isinstance(text, str) or not re.fullmatch(r"(?:[0-9]{1,6}\.){2}[0-9]{1,6}", text):
        return None
    return tuple(int(part) for part in text.split("."))


def _windows_file_version(path: str) -> tuple[int, ...] | None:
    """The version written in the executable's resources; nothing is run."""
    import ctypes

    try:
        api = ctypes.WinDLL("version")
        size = api.GetFileVersionInfoSizeW(path, None)
        if not 0 < size <= 1024 * 1024:
            return None
        data = ctypes.create_string_buffer(size)
        block, length = ctypes.c_void_p(), ctypes.c_uint()
        if not api.GetFileVersionInfoW(path, 0, size, data) or not api.VerQueryValueW(
            data, "\\", ctypes.byref(block), ctypes.byref(length),
        ) or length.value < 16:
            return None
        signature, _, high, low = struct.unpack("<4I", ctypes.string_at(block, 16))
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return None
    return (high >> 16, high & 0xFFFF, low >> 16) if signature == 0xFEEF04BD else None


def _native_claude(values: Mapping[str, str]) -> tuple[str, tuple[int, ...]] | None:
    """Claude's own installer's copy at its official place, with its version."""
    windows = sys.platform == "win32"
    home = values.get("USERPROFILE" if windows else "HOME", "")
    paths = ntpath if windows else posixpath
    home = home if paths.isabs(home) else str(Path.home())
    directory = paths.join(home, ".local", "bin")
    path = paths.join(directory, "claude.exe" if windows else "claude")
    if not Path(path).is_file() or not _trusted_directory(directory):
        return None
    if windows:
        version = _windows_file_version(path)
    else:
        try:
            target = Path(path).resolve(strict=True)
        except (OSError, RuntimeError):
            return None
        if (target.parts[-3:-1] != ("claude", "versions")
                or not _trusted_posix_file(target) or not os.access(target, os.X_OK)):
            return None
        version = _release(target.name)
    return None if version is None else (path, version)


def _prefer_native_claude(found: str, values: Mapping[str, str]) -> str:
    """An npm copy first on PATH must not hide a native copy that is not older.

    npm copies often cannot update themselves. Both versions are read from
    files; anything unreadable keeps the copy PATH chose.
    """
    modules = npm_claude_modules(found)
    if modules is None:
        return found
    manifest = _npm_manifest(modules / _CLAUDE_PACKAGE / "package.json", modules)
    installed = _release(manifest.get("version"))
    if manifest.get("name") != _CLAUDE_PACKAGE or installed is None:
        return found
    native = _native_claude(values)
    return native[0] if native is not None and native[1] >= installed else found


def _compatible_windows_cli(
    found: str | None, values: Mapping[str, str], *, inherit: bool = True,
) -> str | None:
    if found is None:
        return None
    command = ntpath.splitext(ntpath.basename(found))[0].casefold()
    if command == "ft":
        return found if found.lower().endswith(".exe") else None
    if not found.lower().endswith((".cmd", ".bat")):
        return found
    if command not in {"agy", "claude", "codex", "gemini", "opencode"}:
        return found  # Other providers expose installation state only.
    try:
        argv = cli_argv([found], values, inherit=inherit)
    except OSError:
        return None
    return argv[0] if command == "claude" else found


def cli_environment(
    command: str, environ: Mapping[str, str] | None = None, *, executable: str | None = None,
    inherit: bool = True,
) -> dict[str, str]:
    """Use the same paths for CLI launchers and their Node/runtime children."""
    values = _environment(environ, inherit=inherit)
    explicit, standard = _directories(command, values)
    separator = ";" if sys.platform == "win32" else ":"
    paths = explicit + [item for item in standard if _trusted_directory(item)]
    if sys.platform == "win32":
        values["NoDefaultCurrentDirectoryInExePath"] = "1"
    elif executable and command in {"gemini", "codex", "opencode"}:
        nvm = _nvm_bin(values)
        if nvm in paths and posixpath.dirname(executable) == nvm and _trusted_directory(nvm):
            node = shutil.which("node", path=nvm)
            if node and _trusted_posix_file(node):
                paths.remove(nvm)
                paths.insert(0, nvm)
    values["PATH"] = separator.join(paths)
    return values


def _anchored_npm_file(path: Path, modules: Path) -> bool:
    try:
        return path.is_file() and path.resolve(strict=True).is_relative_to(
            modules.parent.resolve(strict=True) / modules.name,
        )
    except (OSError, RuntimeError):
        return False


def _npm_manifest(path: Path, modules: Path) -> dict:
    if not _anchored_npm_file(path, modules):
        return {}
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_NPM_MANIFEST_BYTES + 1)
        if len(raw) > _MAX_NPM_MANIFEST_BYTES:
            return {}
        manifest = json.loads(raw)
        return manifest if isinstance(manifest, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _pe_machine(path: Path, modules: Path) -> int | None:
    if not _anchored_npm_file(path, modules):
        return None
    try:
        with path.open("rb") as stream:
            dos = stream.read(64)
            if len(dos) != 64 or not dos.startswith(b"MZ"):
                return None
            offset = struct.unpack_from("<I", dos, 60)[0]
            if offset < 64:
                return None
            stream.seek(offset)
            header = stream.read(26)
            if len(header) != 26:
                return None
            signature, machine, sections, _, _, _, optional_size, flags, magic = struct.unpack(
                "<4sHHIIIHHH", header,
            )
            # Require a 64-bit executable image and enough data for its declared headers.
            if (signature != b"PE\0\0" or magic != 0x20B or sections == 0 or optional_size < 112
                    or not flags & 0x0002 or flags & 0x2000):
                return None
            stream.seek(offset + 24 + optional_size + 40 * sections - 1)
            return machine if stream.read(1) else None
    except OSError:
        return None


def _claude_npm_executable(prefix: Path) -> Path | None:
    modules = prefix / "node_modules"
    package = modules / _CLAUDE_PACKAGE
    linked = package / "bin" / "claude.exe"
    package_manifest = package / "package.json"
    linked_machine = _pe_machine(linked, modules)
    if linked_machine is None and not package_manifest.is_file():
        return None
    architecture = _CPU_ARCH.get(platform.machine().casefold())
    if architecture is None:
        return None
    compatible = [("x64", 0x8664)]
    if architecture == "arm64":
        compatible = [("arm64", 0xAA64)]
        if sys.getwindowsversion().build >= 22000:
            compatible.append(("x64", 0x8664))
    if any(linked_machine == machine for _, machine in compatible):
        return linked
    manifest = _npm_manifest(package_manifest, modules)
    dependencies = manifest.get("optionalDependencies")
    if manifest.get("name") != _CLAUDE_PACKAGE or not isinstance(dependencies, dict):
        return None
    # The postinstall link may still be the text placeholder. Inspect only the
    # exact Windows package declared by this install, nested or hoisted by npm.
    for arch, machine in compatible:
        name = f"{_CLAUDE_PACKAGE}-win32-{arch}"
        version = dependencies.get(name)
        if not isinstance(version, str) or not version:
            continue
        for directory in (package / "node_modules", modules):
            dependency = directory / name
            target = dependency / "claude.exe"
            if _pe_machine(target, modules) != machine:
                continue
            installed = _npm_manifest(dependency / "package.json", modules)
            if installed.get("name") == name and installed.get("version") == version:
                return target
    return None


def _posix_claude(found: str) -> str | None:
    """Recover the exact native dependency behind Claude's known npm placeholder."""
    try:
        launcher = Path(found).resolve(strict=True)
        if launcher.parts[-6:] != ("lib", "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe"):
            return found
        if not _trusted_posix_file(launcher):
            return None
        with launcher.open("rb") as stream:
            if b"claude native binary not installed" not in stream.read(1024):
                return found
    except (OSError, RuntimeError):
        return None

    architecture = _CPU_ARCH.get(platform.machine().casefold())
    if architecture is None:
        return None
    # The Linux desktop runtime is glibc-based.
    name = f"{_CLAUDE_PACKAGE}-{sys.platform}-{architecture}"
    package = launcher.parents[1]
    modules = launcher.parents[3]
    metadata = package / "package.json"
    if not _trusted_posix_file(metadata):
        return None
    manifest = _npm_manifest(metadata, modules)
    dependencies = manifest.get("optionalDependencies")
    if manifest.get("name") != _CLAUDE_PACKAGE or not isinstance(dependencies, dict):
        return None
    version = dependencies.get(name)
    if not isinstance(version, str) or not version:
        return None
    for directory in (package / "node_modules", modules):
        dependency = directory / name
        metadata = dependency / "package.json"
        native = dependency / "claude"
        if not _trusted_posix_file(metadata) or not _trusted_posix_file(native) or not os.access(native, os.X_OK):
            continue
        installed = _npm_manifest(metadata, modules)
        if installed.get("name") == name and installed.get("version") == version:
            if _posix_native_claude(native, modules, architecture):
                return str(native)
    return None


def _posix_native_claude(path: Path, modules: Path, architecture: str) -> bool:
    if not _anchored_npm_file(path, modules):
        return False
    try:
        if path.resolve(strict=True) != path:
            return False
        with path.open("rb") as stream:
            header = stream.read(32)
    except (OSError, RuntimeError):
        return False
    if len(header) < 32:
        return False
    if sys.platform == "darwin":
        machine = 0x01000007 if architecture == "x64" else 0x0100000C
        return (header.startswith(b"\xcf\xfa\xed\xfe") and struct.unpack_from("<I", header, 4)[0] == machine
                and struct.unpack_from("<I", header, 12)[0] == 2)
    image, machine = struct.unpack_from("<HH", header, 16)
    return (header.startswith(b"\x7fELF\x02\x01\x01") and image in {2, 3}
            and machine == (62 if architecture == "x64" else 183))


def cli_argv(
    argv: list[str], environ: Mapping[str, str] | None = None, *, inherit: bool = True,
) -> list[str]:
    """Launch known Windows npm packages directly, preserving argument boundaries.

    inherit=False: ``environ`` is the whole environment; os.environ is never read.
    """
    if sys.platform != "win32" or not argv or not argv[0].lower().endswith((".cmd", ".bat")):
        return list(argv)
    executable = Path(argv[0])
    if not executable.is_absolute():
        raise OSError("The CLI batch launcher requires an absolute installation path.")
    command = executable.stem.casefold()
    if command == "claude":
        target = _claude_npm_executable(executable.parent)
        if target is None:
            raise OSError("The Claude CLI batch launcher's installed package has no usable native executable.")
        return [str(target), *argv[1:]]
    entries = {
        "codex": "@openai/codex/bin/codex.js",
        "gemini": "@google/gemini-cli/dist/index.js",
        "opencode": "opencode-ai/bin/opencode",
    }
    entry = entries.get(command)
    if entry is None:
        raise OSError("The CLI batch launcher is not supported.")
    target = executable.parent / "node_modules" / entry
    if not target.is_file():
        raise OSError("The CLI batch launcher's installed package is missing.")
    adjacent_node = executable.parent / "node.exe"
    node = str(adjacent_node) if adjacent_node.is_file() else find_cli("node.exe", environ, inherit=inherit)
    if node is None:
        raise OSError("The CLI requires a Node.js executable.")
    return [node, str(target), *argv[1:]]
