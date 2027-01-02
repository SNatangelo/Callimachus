# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""macOS credential-store backend construction."""
from __future__ import annotations


def create_backend():
    from keyring.backends.macOS import Keyring

    return Keyring()
