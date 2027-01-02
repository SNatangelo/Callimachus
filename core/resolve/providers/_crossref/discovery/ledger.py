# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The record of the Crossref searches issued for one reference, and of what they withheld."""
from __future__ import annotations

from dataclasses import dataclass, field

from ....found_work_agreement import found_work_contradictions
from .. import provenance as _crossref_provenance
from ..constants import NAME


@dataclass
class SearchLedger:
    """What the searches of one ``discover`` call asked, missed and refused.

    It does no I/O and knows no phase: phase locals never belong here.
    ``failures`` words what the phases report; ``unanswered`` holds every search
    that got no answer, and ``named_records`` the DOIs of the returned records
    that a titleless entry names.
    """

    ref: dict = field(default_factory=dict)
    identifier_fallback: bool = False
    urls: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    unanswered: list[str] = field(default_factory=list)
    named_records: list[str] = field(default_factory=list)
    result_total: dict[str, int | None] = field(default_factory=dict)
    result_complete: dict[str, bool] = field(default_factory=dict)
    registered_used: bool = False
    fallback_complete: bool = True
    malformed_seen: bool = False
    rejections: list[dict] = field(default_factory=list)
    malformed_rejections: list[dict] = field(default_factory=list)
    malformed_keys: set[str] = field(default_factory=set)

    def identity_search(self, outcome: str) -> dict:
        """The provenance of the searches issued so far, as it stands now."""
        return _crossref_provenance.build_identity_search(
            outcome,
            registered_coordinate_search_used=self.registered_used,
            search_urls=self.urls,
            search_failures=self.failures,
            fallback_complete=self.fallback_complete,
        )

    def record_malformed(self, items: list[dict]) -> None:
        """Withhold rows that are not usable records, once for each DOI."""
        if not items:
            return
        self.fallback_complete = False
        self.malformed_seen = True
        for item in items:
            doi_value = item.get("DOI") if isinstance(item, dict) else None
            key = str(doi_value or "").casefold()
            if key in self.malformed_keys:
                continue
            self.malformed_keys.add(key)
            self.malformed_rejections.append(
                _crossref_provenance.malformed_candidate_rejection(
                    doi_value, self.identity_search("inconclusive"), via=NAME,
                )
            )

    def with_rejections(self, result: dict) -> dict:
        all_rejections = self.rejections + self.malformed_rejections
        if all_rejections:
            # The service extracts these into ordinary typed attempts before
            # storing the selected result. Keep them on every post-filter exit.
            result["_candidate_rejections"] = all_rejections
        if self.unanswered and (
            result.get("status") == "unverified"
            or self.identifier_fallback and found_work_contradictions(self.ref, result)
        ):
            # A search that got no answer may be the only one that finds the
            # work: what the others returned does not make Crossref's reply a
            # "not found", and must never complete an accusation.
            result["status"] = "unresolved"
            result["reason"] = "; ".join(filter(None, (
                result.get("reason"),
                "Crossref search without an answer: " + ", ".join(dict.fromkeys(self.unanswered)),
            )))
        elif self.named_records and result.get("status") == "unverified":
            # The entry names a record this search returned, and the answer does
            # not show it: too little to identify the work, too much for "not found".
            result["status"] = "unresolved"
            result["reason"] = "; ".join(filter(None, (
                result.get("reason"),
                "the entry names a Crossref record that could not be certified as the cited work: "
                + ", ".join(dict.fromkeys(self.named_records)),
            )))
        return result

    def refresh_after_registered(self) -> None:
        """Restate the rejections after the registered scopes; any failure decides for all."""
        for rejected in self.rejections + self.malformed_rejections:
            if not isinstance(rejected.get("identity_search"), dict):
                continue
            previous_outcome = rejected["identity_search"].get("outcome")
            rejected["identity_search"] = self.identity_search(
                "inconclusive" if self.failures
                else previous_outcome if isinstance(previous_outcome, str)
                else "candidate_incompatible"
            )

    def refresh_after_ordinary(self) -> None:
        """Restate the rejections after the raw-citation search, each with the outcome it had."""
        for rejected in self.rejections + self.malformed_rejections:
            if isinstance(rejected.get("identity_search"), dict):
                previous_outcome = rejected["identity_search"].get("outcome")
                rejected["identity_search"] = self.identity_search(
                    previous_outcome if isinstance(previous_outcome, str) else "inconclusive"
                )
