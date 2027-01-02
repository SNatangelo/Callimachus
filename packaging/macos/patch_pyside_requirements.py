#!/usr/bin/env python3
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Create the hash-guarded PySide 6.12 build-requirements overlay.

The overlay changes only the setuptools and wheel pins, which must match
``packaging/release-constraints.txt``, and drops upstream's optional SBOM tool include: SBOM generation is off unless ``setup.py --sbom`` is given, and
the relative include cannot resolve beside the overlay copy. The build venv
installs from ``packaging/macos/pyside-build-lock.txt``, compiled from a committed
copy of this overlay, and the build stops if the rendered overlay differs from it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

SOURCE_SHA256 = "f9a27a5020e3a022ff2aa67d2ca725b9bc4265b85cd4f07a24388f2de4ba1d8a"
REPLACEMENTS = (
    (b"setuptools==78.1.0", b"setuptools==84.2.1"),
    (b"wheel==0.46.3", b"wheel==0.48.0"),
)
SBOM_INCLUDE = b"\n# Requirements for running SBOM related utilities\n-r requirements-sbom.txt\n"


def sha256(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def render_overlay(source: bytes, expected_sha256: str = SOURCE_SHA256) -> bytes:
    actual = sha256(source)
    if actual != expected_sha256:
        raise ValueError(f"unexpected upstream PySide requirements SHA-256: {actual}")
    if source.count(SBOM_INCLUDE) != 1 or not source.endswith(SBOM_INCLUDE):
        raise ValueError("expected exactly one trailing SBOM requirements include")
    build_requirements = source[: -len(SBOM_INCLUDE)]
    lines = build_requirements.splitlines(keepends=True)
    for old, new in REPLACEMENTS:
        matches = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == old]
        if len(matches) != 1:
            raise ValueError(f"expected exactly one {old.decode()} pin, found {len(matches)}")
        index = matches[0]
        line = lines[index]
        ending = b"\r\n" if line.endswith(b"\r\n") else b"\n" if line.endswith(b"\n") else b""
        lines[index] = new + ending
    overlay = b"".join(lines)
    restored = overlay
    for old, new in REPLACEMENTS:
        restored = restored.replace(new, old, 1)
    if restored + SBOM_INCLUDE != source:
        raise ValueError("overlay changed bytes outside the guarded setuptools and wheel pins")
    if (any(overlay.count(new) != 1 or old in overlay for old, new in REPLACEMENTS)
            or b"-r " in overlay):
        raise ValueError("overlay does not contain exactly the release setuptools and wheel pins")
    return overlay


def create_overlay(source_path: Path, output_path: Path, manifest_path: Path) -> dict[str, str]:
    source = source_path.read_bytes()
    overlay = render_overlay(source)
    for path in (output_path, manifest_path):
        if path.exists():
            raise FileExistsError(f"refusing to overwrite existing overlay output: {path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("xb") as stream:
        stream.write(overlay)
    manifest = {
        "source": str(source_path),
        "source_sha256": sha256(source),
        "source_pins": [old.decode() for old, _ in REPLACEMENTS],
        "overlay_sha256": sha256(overlay),
        "overlay_pins": [new.decode() for _, new in REPLACEMENTS],
        "removed_include": "requirements-sbom.txt",
        "other_bytes_unchanged": True,
    }
    with manifest_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, indent=2)
        stream.write("\n")
    return manifest


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        raise SystemExit("usage: patch_pyside_requirements.py SOURCE OUTPUT MANIFEST")
    manifest = create_overlay(Path(argv[1]), Path(argv[2]), Path(argv[3]))
    print(json.dumps(manifest, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
