# core/resolve/blocked_lookups.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Archives that could have identified the cited work but gave no answer.

An archive that refuses the request (rate limit, open cooldown), fails or times
out says nothing about the citation: the search is unfinished, which is not the
same as "searched and not found".  Resolve asks these archives once more at the
end of the phase, and the report names those that never answered.

Only the registries and catalogues that decide an identity count.  The optional
indexes (Semantic Scholar, OpenAlex, CORE, ...) are often unavailable and one of
them missing does not make the search unfinished.  OpenAlex counts only where the
user decides whether to ask again (``optional``): its daily quota ends at once for
all the remaining citations, and it comes back at a known time.

The other indexes (``silent_archives``) are named only to the reader of a
citation that stayed unverified: a work they hold may have been missed.
"""
from __future__ import annotations

import re
from collections.abc import Mapping

_ARCHIVES = (
    (re.compile(r"crossref"), "Crossref", "api.crossref.org"),
    (re.compile(r"^doi\.org"), "DOI.org", "doi.org"),
    (re.compile(r"^pubmed"), "PubMed", "eutils.ncbi.nlm.nih.gov"),
    (re.compile(r"^europepmc"), "Europe PMC", "www.ebi.ac.uk"),
    (re.compile(r"^acl_search"), "ACL Anthology", "api.github.com"),  # its index is on GitHub
    (re.compile(r"openlibrary|googlebooks"), "Open Library / Google Books", "openlibrary.org"),
)
_OPTIONAL_ARCHIVES = ((re.compile(r"^openalex"), "OpenAlex", "api.openalex.org"),)
_SECONDARY_ARCHIVES = (
    (re.compile(r"^semantic_scholar"), "Semantic Scholar", "api.semanticscholar.org"),
    (re.compile(r"^dblp"), "DBLP", "dblp.org"),
    (re.compile(r"^arxiv"), "arXiv", "export.arxiv.org"),
    (re.compile(r"^core_search"), "CORE", "api.core.ac.uk"),
    (re.compile(r"^datacite"), "DataCite", "api.datacite.org"),
    (re.compile(r"^lens"), "Lens", "api.lens.org"),
)
# The failures Resolve records for a request that got no usable answer.  A
# definite answer (HTTP 404) or an unreadable one is not repaired by asking again.
_NO_ANSWER = re.compile(
    r"HostCooldownExceeded|host cooldown|rate_limit|HTTP (?:429|5\d\d)\b|\(transient\)"
    r"|TimeoutError|timed out|network: (?!HTTPError)\w+"
)


def unanswered_archives(attempts: object, *, optional: bool = False) -> dict[str, str]:
    """``{archive name: host}`` of every archive whose last word was no answer."""
    return _unanswered(attempts, _ARCHIVES + _OPTIONAL_ARCHIVES if optional else _ARCHIVES)


def _unanswered(attempts: object, archives: tuple) -> dict[str, str]:
    last: dict[str, Mapping] = {}
    for attempt in attempts if isinstance(attempts, (list, tuple)) else ():
        if isinstance(attempt, Mapping) and attempt.get("enrichment_only") is not True:
            last[str(attempt.get("via") or "")] = attempt
    blocked = {}
    for via, attempt in last.items():
        if attempt.get("status") != "unresolved" or not _NO_ANSWER.search(str(attempt.get("reason") or "")):
            continue
        blocked.update((name, host) for pattern, name, host in archives if pattern.search(via))
    return dict(sorted(blocked.items()))


def blocked_archives(attempts: object) -> list[str]:
    """Names of the archives that gave no answer, for the reader of the report."""
    return list(unanswered_archives(attempts))


def silent_archives(attempts: object) -> list[str]:
    """Names of every archive and index that gave no answer, the secondary ones included."""
    return list(_unanswered(attempts, _ARCHIVES + _OPTIONAL_ARCHIVES + _SECONDARY_ARCHIVES))


def blocked_hosts(attempts: object, *, optional: bool = False) -> set[str]:
    """Hosts of the archives that gave no answer."""
    return set(unanswered_archives(attempts, optional=optional).values())
