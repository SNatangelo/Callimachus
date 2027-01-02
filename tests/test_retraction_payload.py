# tests/test_retraction_payload.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Retraction check outcome: a check that did not run is never reported clean."""
import unittest

from core.resolve.decision_trace import _retraction_payload


def _outcome(result, attempts=(), **kwargs):
    payload = _retraction_payload(result, list(attempts), **kwargs)
    return payload["status"], payload["checked_via"]


class RetractionPayloadTest(unittest.TestCase):
    def test_crossref_record_read_is_a_negative_check(self):
        result = {"status": "resolved", "via": "crossref", "retracted": False}
        self.assertEqual(
            _outcome(result, [{"via": "crossref", "status": "resolved", "retracted": False}]),
            ("not_retracted", "authority_metadata"),
        )

    def test_crossref_failure_with_doi_org_fallback_is_unknown(self):
        # Crossref timed out / 429 / 503: the DOI resolved through doi.org only.
        result = {"status": "resolved", "via": "doi.org", "retracted": False}
        attempts = [
            {"via": "doi.org", "status": "resolved", "retracted": False},
            {"via": "crossref", "status": "unresolved", "reason": "network: TimeoutError"},
        ]
        self.assertEqual(_outcome(result, attempts), ("unknown", "none"))

    def test_crossref_validated_identifier_is_a_negative_check(self):
        result = {
            "status": "resolved", "via": "openalex_search", "retracted": False,
            "resolved_identifier": {"type": "doi", "value": "10.1000/x",
                                    "validated_via": "crossref:unique_same_work_correction"},
        }
        self.assertEqual(_outcome(result), ("not_retracted", "authority_metadata"))

    def test_europepmc_needs_a_bound_doi_and_the_registry(self):
        bound = {"status": "resolved", "via": "europepmc", "retracted": False, "doi": "10.1000/x"}
        self.assertEqual(
            _outcome(bound, registry_available=True), ("not_retracted", "authority_metadata"),
        )
        self.assertEqual(_outcome(bound, registry_available=False), ("unknown", "none"))
        unbound = {"status": "resolved", "via": "europepmc", "retracted": False}
        self.assertEqual(_outcome(unbound, registry_available=True), ("unknown", "none"))

    def test_enrichment_or_openalex_negative_is_not_a_check(self):
        result = {"status": "resolved", "via": "openalex_search", "retracted": False}
        attempts = [
            {"via": "openalex_search", "status": "resolved", "retracted": False},
            {"via": "europepmc", "status": "resolved", "retracted": False, "enrichment_only": True},
        ]
        self.assertEqual(_outcome(result, attempts, registry_available=True), ("unknown", "none"))

    def test_unresolved_result_is_unknown(self):
        self.assertEqual(
            _outcome({"status": "unresolved", "via": "crossref", "retracted": False}),
            ("unknown", "none"),
        )

    def test_positive_evidence_attribution(self):
        openalex = {"status": "resolved", "via": "openalex_search", "retracted": True}
        self.assertEqual(
            _outcome(openalex, [{"via": "openalex_search", "status": "resolved", "retracted": True}]),
            ("retracted", "authority_metadata"),
        )
        registry_only = {"status": "resolved", "via": "doi.org", "retracted": True}
        self.assertEqual(
            _outcome(registry_only, [{"via": "doi.org", "status": "resolved", "retracted": False}]),
            ("retracted", "retraction_watch"),
        )

    def test_recovered_identifier_not_flagged_is_unknown(self):
        result = {"status": "resolved", "via": "crossref_metadata", "retracted": False,
                  "identifier_error_recovered": True}
        self.assertEqual(_outcome(result), ("unknown", "none"))

    def test_recovered_identifier_flagged_retracted_keeps_the_positive(self):
        result = {"status": "resolved", "via": "crossref_metadata", "retracted": True,
                  "identifier_error_recovered": True}
        self.assertEqual(
            _outcome(result, [{"via": "crossref_metadata", "status": "resolved", "retracted": True}]),
            ("retracted", "authority_metadata"),
        )
        registry_only = {"status": "resolved", "via": "doi.org", "retracted": True,
                         "identifier_error_recovered": True}
        self.assertEqual(_outcome(registry_only), ("retracted", "retraction_watch"))

    def test_pubmed_flag_is_authority_metadata_but_a_clean_record_is_unknown(self):
        flagged = {"status": "resolved", "via": "pubmed", "retracted": True}
        self.assertEqual(
            _outcome(flagged, [{"via": "pubmed", "status": "resolved", "retracted": True}]),
            ("retracted", "authority_metadata"),
        )
        selected = {"status": "resolved", "via": "doi.org", "retracted": True, "doi": "10.1000/x"}
        self.assertEqual(
            _outcome(selected, [
                {"via": "pubmed", "status": "resolved", "retracted": True, "enrichment_only": True,
                 "doi": "10.1000/x"},
            ]),
            ("retracted", "authority_metadata"),
        )
        clean = {"status": "resolved", "via": "pubmed", "retracted": False}
        self.assertEqual(
            _outcome(clean, [{"via": "pubmed", "status": "resolved", "retracted": False}],
                     registry_available=True),
            ("unknown", "none"),
        )


if __name__ == "__main__":
    unittest.main()
