#!/usr/bin/env python3
# core/resolve/providers/clinical_trials/__init__.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Clinical-trial registry resolver (plug-and-play sub-providers).

A citation to a registered trial names it by a strong registry id (NCT, ISRCTN,
EudraCT/CTIS). The cited page is usually a JavaScript single-page app that serves
an empty shell to non-browser clients, so the trial is resolved from the
registry's structured API instead.

Each registry is a self-contained sub-provider module in this package. Drop a new
`<registry>.py` exposing the contract below and it is auto-registered — no wiring:

    REGISTRY: str                      # human-readable registry name
    def find_ids(text: str) -> list[str]     # this registry's ids found in text
    def fetch(trial_id: str) -> dict | None  # {trial_id, registry, title,
                                             #  titles, status, summary,
                                             #  url} or None; titles: every
                                             #  title the record files.
                                             #  Raises NoSuchTrial only when
                                             #  the registry answers that it
                                             #  has no such id

A fetched record is the registered trial, but an article reporting the trial
prints the same id under its own title. So the record resolves the reference
only when the citation names the registry entry itself and its title, if any,
does not contradict the record. Otherwise the
record neither verifies nor accuses: it stays in the attempts and the normal
article search decides. A resolved record's summary becomes the abstract.

A number its registry declares nonexistent is an error of an article citation,
as a nonexistent DOI is: ``nonexistent_trial_number``
hands it to the adjudication, which decides after the article search.
"""

from __future__ import annotations

import importlib
import pkgutil
from types import ModuleType

from ...identifiers import _doi_authority_session
from ...matching.authors import _title_hit_shares_parsed_author
from ...provider_attempts import _attempt_year
from ._binding import (
    cited_title_verdict, cites_article_in_full, cites_registry_record, closest_record_title,
    may_name_the_record,
)
from ._ids import NoSuchTrial

NAME = "clinical_trials_search"
MANIFEST = {}

_CONTRACT = ("find_ids", "fetch")
_NO_SUCH_TRIAL = object()


def _registries() -> list[ModuleType]:
    mods: list[ModuleType] = []
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        if all(callable(getattr(module, attr, None)) for attr in _CONTRACT):
            mods.append(module)
    mods.sort(key=lambda m: getattr(m, "REGISTRY", m.__name__))
    return mods


def _search_text(ref: dict) -> str:
    return " ".join(str(ref.get(key) or "") for key in ("raw_entry", "url", "title", "doi"))


def supports(ref: dict) -> bool:
    text = _search_text(ref)
    return any(registry.find_ids(text) for registry in _registries())


def _resolved(rec: dict, ref: dict) -> dict:
    summary = (rec.get("summary") or "").strip()
    out = {
        "status": "resolved",
        "via": NAME,
        "matched_title": closest_record_title(ref, _record_titles(rec)),
        "reason": f"{rec['registry']} registry record {rec['trial_id']}",
        "resolution_basis": "identifier",
        "existence_confidence": "high",
        "retracted": False,
        "fulltext_exists": False,
        "oa_status": "open",
        "work_type": "clinical trial",
        "fulltext_links": [],
        "trial_registration": {
            "registry": rec["registry"],
            "id": rec["trial_id"],
            "status": rec.get("status"),
            "url": rec.get("url"),
        },
    }
    if summary:
        out["abstract"] = summary
        out["abstract_via"] = NAME
    return out


def _record_titles(rec: dict) -> list:
    titles = rec.get("titles") if isinstance(rec.get("titles"), list) else []
    return titles or [rec.get("title")]


def _not_bound(rec: dict, why: str) -> dict:
    return {"status": "unverified", "via": NAME,
            "reason": f"{rec['registry']} registry record {rec['trial_id']} {why}"}


def _record(registry: ModuleType, trial_id: str, ref: dict) -> dict | None:
    """The registry's record, requested once per reference and session.

    The resolver fallback rounds ask this provider again for the same
    reference. A record is kept, and so is the registry's answer that the number
    does not exist; a failed or empty fetch is asked again.
    """
    session = _doi_authority_session.get()
    if session is None:
        return registry.fetch(trial_id)
    key = (ref.get("id"), registry.__name__, trial_id)
    record = session.registry_records.get(key)
    if record is _NO_SUCH_TRIAL:
        raise NoSuchTrial(trial_id)
    if record is None:
        try:
            record = registry.fetch(trial_id)
        except NoSuchTrial:
            session.registry_records[key] = _NO_SUCH_TRIAL
            raise
        if record and record.get("title"):
            session.registry_records[key] = record
    return record


def discover(ref: dict) -> dict | None:
    text = _search_text(ref)
    network_error = False
    unbound = None
    absent: list[str] = []
    every_id_absent = True
    registry_cited = cites_registry_record(ref)
    for registry in _registries():
        for trial_id in registry.find_ids(text):
            try:
                rec = _record(registry, trial_id, ref)
            except NoSuchTrial:
                absent.append(trial_id)
                continue
            except Exception:
                network_error = True
                continue
            every_id_absent = False
            if not (rec and rec.get("title")):
                continue
            if not registry_cited:
                unbound = unbound or _not_bound(
                    rec, "is the trial's registration, not the cited article")
            elif (
                cited_title_verdict(ref, _record_titles(rec)) == "contradicts"
                or not may_name_the_record(ref, _record_titles(rec))
            ):
                unbound = unbound or _not_bound(
                    rec, "does not carry the cited title")
            else:
                return _resolved(rec, ref)
    # A registry citation whose registry could not be reached may still name
    # the record that would bind: a transient gap, not a finding. An article
    # citation binds no record, so an outage changes nothing for it.
    if network_error and (registry_cited or unbound is None):
        return {"status": "unresolved", "via": NAME,
                "reason": "trial registry unreachable"}
    if unbound is not None:
        return unbound
    if absent and every_id_absent:
        return {"status": "not_found", "via": NAME, "identifiers": {"trial": ", ".join(absent)},
                "reason": "trial id not found in any registry"}
    return {"status": "unverified", "via": NAME,
            "reason": "trial id not found in any registry"}


def nonexistent_trial_number(ref: dict, attempts: list[dict] | None) -> str | None:
    """The trial number of an article citation that its registry declared nonexistent.

    A citation of the registry entry itself is left out: no search but the
    registry's own can tell a mistyped number from an invented entry.
    """
    if cites_registry_record(ref):
        return None
    return next((
        str(attempt["identifiers"]["trial"]) for attempt in attempts or ()
        if isinstance(attempt, dict)
        and attempt.get("via") == NAME and attempt.get("status") == "not_found"
        and isinstance(attempt.get("identifiers"), dict) and attempt["identifiers"].get("trial")
    ), None)


def cited_article_not_found(ref: dict, attempts: list[dict] | None) -> bool:
    """Whether no archive returned a record that may be the fully read article cited.

    A record with the cited title, even one set aside for another year or other
    authors, may be the cited work, and so may one of the cited year with a
    cited author, whose title may be a translation: then the wrong number
    accuses nobody.
    """
    return cites_article_in_full(ref) and not any(
        _may_be_cited_article(ref, attempt)
        for attempt in attempts or ()
        if isinstance(attempt, dict) and attempt.get("matched_title")
    )


def _may_be_cited_article(ref: dict, record: dict) -> bool:
    titles = [record["matched_title"], *(
        alias.get("title") for alias in record.get("matched_title_aliases") or ()
        if isinstance(alias, dict)
    )]
    year = _attempt_year(ref)
    return cited_title_verdict(ref, titles) != "contradicts" or bool(
        year is not None and year == _attempt_year(record)
        and _title_hit_shares_parsed_author(ref, record)
    )
