# core/fetch/admission/accepted_page.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""What the user's acceptance of one page DOI, given in the browser, covers.

It covers that DOI, declared by the page or printed by the file, and nothing
else: another identifier, or a file that opens as another work, is asked again.
"""
from __future__ import annotations

from core.fetch.admission.identity_warnings import FOREIGN_IDENTIFIER
from core.fetch.extraction import fetch_html

# In the refusal, so that the window asks what the browser did not.
NOT_COVERED = "not_covered_by_the_accepted_page_doi"


def forms(page_doi: str | None) -> set[str]:
    """The accepted DOI, also as the readers that drop a final bracket print it."""
    return {page_doi, page_doi.rstrip(".,;)")} if page_doi else set()


def rest_of_metadata(meta: dict[str, list[str]], accepted: set[str]) -> dict[str, list[str]]:
    """The page's metadata without its DOIs when the accepted one is among them."""
    if not accepted & fetch_html._identifier_values(meta, "doi"):
        return meta
    return {key: [value for value in values if fetch_html._normalize_doi(value) is None]
            for key, values in meta.items()}


def without_foreign_identifier(codes: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(code for code in codes if code != FOREIGN_IDENTIFIER)


def for_abstract(
    page_doi: str | None, identity: dict, foreign: bool, accepted: tuple[str, ...],
) -> tuple[bool, tuple[str, ...], dict]:
    """Whether an abstract is foreign, what stays accepted, and what a refusal adds.

    One taken from the accepted page is always warned. If it names another work
    by anything but that DOI, the user is asked again.
    """
    if not page_doi:
        return foreign, accepted, {}
    if foreign and not (identity.get("doi") in forms(page_doi) and not identity.get("pmid")):
        return True, without_foreign_identifier(accepted), {"reason_code": NOT_COVERED}
    return True, accepted, {}
