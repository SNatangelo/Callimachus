# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Windows local-file opening and ordered Edge fallback."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from core.infra.platforms.paths.windows import physical_path


def _edge_candidates() -> tuple[Path, ...]:
    roots = (
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("ProgramFiles"),
        os.environ.get("LOCALAPPDATA"),
    )
    return tuple(
        Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        for root in roots if root
    )


def open_path(target: Path) -> bool:
    """Use the Windows association first, then Edge for local HTML reports."""
    # Both handlers run outside an MSIX package and need the physical file.
    target = physical_path(target)
    try:
        os.startfile(str(target))
        return True
    except OSError:
        pass
    if target.suffix.lower() in {".htm", ".html"}:
        for browser in _edge_candidates():
            if not browser.is_file():
                continue
            try:
                subprocess.Popen([str(browser), target.resolve().as_uri()])
                return True
            except OSError:
                continue
    return False
