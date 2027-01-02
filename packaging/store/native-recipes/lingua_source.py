# packaging/store/native-recipes/lingua_source.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Extract and check the verified lingua-rs source archive for the Store Lingua stage.

extract: verify the archive recovered by prepare_sources.py (size, SHA-256, git commit in the
         pax header, single root) and unpack it into a new directory.
verify:  compare an extracted tree with the archive; print every path that differs, is missing
         or was added, so the stage can require that only its pyproject patch differs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
import tarfile


def coordinates(native_root: Path) -> dict:
    config = json.loads((native_root / "release-alignment-inputs.json").read_text(encoding="utf-8"))
    row = config.get("lingua_source")
    keys = ("commit", "filename", "url", "sha256", "size_bytes", "archive_root")
    if not isinstance(row, dict) or any(key not in row for key in keys):
        raise SystemExit("release-alignment-inputs.json has no complete lingua_source row")
    return row


def _members(archive: tarfile.TarFile, root: str):
    for member in archive:
        parts = PurePosixPath(member.name).parts
        if not parts or parts[0] != root or ".." in parts or member.name.startswith(("/", "\\")):
            raise SystemExit(f"unexpected lingua-rs archive member: {member.name}")
        if not (member.isfile() or member.isdir()):
            raise SystemExit(f"lingua-rs archive member is not a regular file or directory: {member.name}")
        yield member, PurePosixPath(*parts[1:]).as_posix() if len(parts) > 1 else ""


def verified_archive(native_root: Path) -> tuple[dict, Path]:
    row = coordinates(native_root)
    archive = native_root / "inputs" / row["filename"]
    if archive.is_symlink() or not archive.is_file():
        raise SystemExit(f"verified lingua-rs archive is missing: {archive}")
    if archive.stat().st_size != row["size_bytes"]:
        raise SystemExit(f"lingua-rs archive has the wrong size: {archive}")
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
            raise SystemExit(f"lingua-rs archive has the wrong SHA-256: {archive}")
    with tarfile.open(archive) as source:
        if source.pax_headers.get("comment") != row["commit"]:
            raise SystemExit("lingua-rs archive does not record the pinned commit in its pax header")
        roots = {PurePosixPath(member.name).parts[0] for member in source}
        if roots != {row["archive_root"]}:
            raise SystemExit(f"lingua-rs archive root is not {row['archive_root']}: {sorted(roots)}")
    return row, archive


def extract(native_root: Path, destination: Path) -> Path:
    row, archive = verified_archive(native_root)
    if destination.exists():
        raise SystemExit(f"refusing to extract over an existing tree: {destination}")
    destination.mkdir(parents=True)
    with tarfile.open(archive) as source:
        list(_members(source, row["archive_root"]))
        source.extractall(destination, filter="data")
    root = destination / row["archive_root"]
    print(f"LINGUA_SOURCE={root} commit={row['commit']} sha256={row['sha256']}")
    return root


def differences(native_root: Path, tree: Path) -> list[str]:
    row, archive = verified_archive(native_root)
    expected: dict[str, bytes] = {}
    with tarfile.open(archive) as source:
        for member, relative in _members(source, row["archive_root"]):
            if member.isfile():
                expected[relative] = source.extractfile(member).read()
    actual = {path.relative_to(tree).as_posix(): path for path in tree.rglob("*") if path.is_file() or path.is_symlink()}
    changed = sorted(name for name in expected if name in actual and (
        actual[name].is_symlink() or actual[name].read_bytes() != expected[name]))
    missing = sorted(name for name in expected if name not in actual)
    added = sorted(name for name in actual if name not in expected)
    return [f"M {name}" for name in changed] + [f"D {name}" for name in missing] + [f"A {name}" for name in added]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("extract", "verify"))
    parser.add_argument("--native-root", type=Path, required=True)
    parser.add_argument("--path", type=Path, required=True, help="extract: new directory; verify: extracted root")
    args = parser.parse_args(argv)
    if args.command == "extract":
        extract(args.native_root, args.path)
        return 0
    for line in differences(args.native_root, args.path):
        print(f"LINGUA_SOURCE_DIFF={line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
