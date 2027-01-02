# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from pathlib import Path
import os


def package_data_root() -> Path | None:
    """Return ``%LOCALAPPDATA%\\Packages\\<family>`` for an MSIX process, else None.

    Package identity without a readable family name yields None: the caller
    keeps the unpackaged behaviour instead of guessing a folder.
    """
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    from core.infra.platforms.support.windows import (
        has_package_identity, package_family_name,
    )

    if not has_package_identity():
        return None
    family = package_family_name()
    if family is None:
        return None
    return Path(local).expanduser() / "Packages" / family


def physical_path(path: Path) -> Path:
    """Return the physical file behind a packaged ``%LOCALAPPDATA%`` path.

    An MSIX process sees its ``%LOCALAPPDATA%`` writes at their virtual paths,
    while programs outside the package (shell, browser, Chrome) only find them
    under ``%LOCALAPPDATA%\\Packages\\<family>\\LocalCache\\Local``. Use this only
    where a path leaves the package. Without identity, outside
    ``%LOCALAPPDATA%``, under ``Packages`` or without an existing physical
    counterpart, the path is returned unchanged.
    """
    target = Path(path)
    package_root = package_data_root()
    if package_root is None:
        return target
    local = Path(os.environ["LOCALAPPDATA"]).expanduser()
    if not target.is_relative_to(local):
        return target
    relative = target.relative_to(local)
    if not relative.parts or relative.parts[0].casefold() == "packages":
        return target
    candidate = package_root / "LocalCache" / "Local" / relative
    return candidate if candidate.exists() else target


def default_base(home: Path) -> Path:
    """Return the folder that holds the ``Callimachus`` data root.

    An MSIX process would have its ``%LOCALAPPDATA%`` writes redirected under
    ``Packages\\<family>\\LocalCache``, whose long physical paths break run
    containment checks and outside access. Packaged builds therefore keep
    their data in the user profile, which is not virtualised.
    """
    if package_data_root() is not None:
        profile = os.environ.get("USERPROFILE")
        return Path(profile).expanduser() if profile else home
    value = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    return Path(value).expanduser() if value else home / "AppData" / "Local"
