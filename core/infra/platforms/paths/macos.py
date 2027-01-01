# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from pathlib import Path


def default_base(home: Path) -> Path:
    return home / "Library" / "Application Support"
