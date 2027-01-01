# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Private capabilities supporting the registered Europe PMC adapter."""

from importlib import import_module


def facade():
    """Return the public provider module so call-time lookups honour monkeypatching."""
    return import_module("core.resolve.providers.europepmc")
