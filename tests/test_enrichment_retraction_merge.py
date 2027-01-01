# tests/test_enrichment_retraction_merge.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A retraction found by an enrichment record transfers only on DOI/PMID identity."""
import unittest

from core.resolve.metadata_enrichment import _merge_identified_retraction


def _flagged(**ids):
    return {"status": "resolved", "retracted": True, **ids}


class EnrichmentRetractionMergeTest(unittest.TestCase):
    def test_same_doi_transfers(self):
        selected = {"status": "resolved", "retracted": False, "doi": "10.1000/ABC"}
        _merge_identified_retraction(selected, _flagged(doi="https://doi.org/10.1000/abc"))
        self.assertIs(selected["retracted"], True)

    def test_resolved_identifier_and_identifiers_map_count(self):
        selected = {
            "status": "resolved", "retracted": False,
            "resolved_identifier": {"type": "doi", "value": "10.1000/abc"},
        }
        _merge_identified_retraction(selected, _flagged(identifiers={"doi": "10.1000/abc"}))
        self.assertIs(selected["retracted"], True)
        by_pmid = {"status": "resolved", "retracted": False, "identifiers": {"pmid": "123"}}
        _merge_identified_retraction(by_pmid, _flagged(pmid="123"))
        self.assertIs(by_pmid["retracted"], True)

    def test_title_only_or_other_identity_does_not_transfer(self):
        selected = {"status": "resolved", "retracted": False, "doi": "10.1000/abc",
                    "matched_title": "Same title"}
        _merge_identified_retraction(selected, _flagged(matched_title="Same title"))
        _merge_identified_retraction(selected, _flagged(doi="10.1000/other"))
        self.assertIs(selected["retracted"], False)

    def test_never_clears_and_ignores_unresolved(self):
        selected = {"status": "resolved", "retracted": True, "doi": "10.1000/abc"}
        _merge_identified_retraction(
            selected, {"status": "resolved", "retracted": False, "doi": "10.1000/abc"},
        )
        self.assertIs(selected["retracted"], True)
        other = {"status": "resolved", "retracted": False, "doi": "10.1000/abc"}
        _merge_identified_retraction(
            other, {"status": "unresolved", "retracted": True, "doi": "10.1000/abc"},
        )
        self.assertIs(other["retracted"], False)

    def test_result_resolved_from_the_declared_doi_uses_it(self):
        # doi.org (Crossref down) returns no DOI of its own: the declared one is it.
        ref = {"doi": "10.1000/abc"}
        selected = {"status": "resolved", "retracted": False, "via": "doi.org"}
        _merge_identified_retraction(selected, _flagged(doi="10.1000/ABC"), ref)
        self.assertIs(selected["retracted"], True)
        by_pmid = {"status": "resolved", "retracted": False, "via": "pubmed"}
        _merge_identified_retraction(by_pmid, _flagged(pmid="123"), {"pmid": "123"})
        self.assertIs(by_pmid["retracted"], True)

    def test_declared_doi_not_used_for_a_search_match_or_another_doi(self):
        ref = {"doi": "10.1000/abc"}
        search = {"status": "resolved", "retracted": False, "via": "openalex_search"}
        _merge_identified_retraction(search, _flagged(doi="10.1000/abc"), ref)
        self.assertIs(search["retracted"], False)
        own = {"status": "resolved", "retracted": False, "via": "crossref",
               "doi": "10.1000/corrected"}
        _merge_identified_retraction(own, _flagged(doi="10.1000/abc"), ref)
        self.assertIs(own["retracted"], False)


if __name__ == "__main__":
    unittest.main()
