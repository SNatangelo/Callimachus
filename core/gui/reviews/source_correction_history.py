# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Find saved report artifacts without claiming they are current."""
from __future__ import annotations

import os
from pathlib import Path

from core.report.publication import _bytes, _directory


def stored_reports(run_dir: str) -> list[dict[str, str]]:
    root = Path(os.path.abspath(run_dir))
    _directory(root)
    output = []

    def add(path: Path, kind: str, identity: str = "") -> None:
        if path.is_file():
            _bytes(path)
            output.append({"kind": kind, "identity": identity, "path": str(path)})

    add(root / "report.html", "original")
    for folder, kind in (("report-revisions", "revision"), ("source-revisions", "parent")):
        directory = root / folder
        if not directory.exists():
            continue
        _directory(directory)
        for revision in sorted(directory.iterdir(), key=lambda item: item.name):
            if not revision.is_dir():
                continue
            _directory(revision)
            if (revision / "report.html").is_file():
                add(revision / "report.html", kind, revision.name)
            else:
                add(revision / "report.md", kind, revision.name)
    return output
