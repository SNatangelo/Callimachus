# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Who supplied a text or an answer, as the reports name it (pure)."""
import re

_ACCOUNT = re.compile(r"@windows-sid:S-[0-9-]+$")
_LOCAL_OPERATOR = {"operator:local-operator-unattested", "local-operator-unattested"}


def supplier_name(value) -> str:
    """The stored supplier without the identifier of the Windows account."""
    name = _ACCOUNT.sub("", str(value))
    return "user of this computer" if name in _LOCAL_OPERATOR else name


def with_supplier_name(entry):
    """A stored source text as a report shows it; the stored row keeps the account."""
    if not entry.get("supplied_by"):
        return entry
    return {**entry, "supplied_by": supplier_name(entry["supplied_by"])}
