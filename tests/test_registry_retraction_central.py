# tests/test_registry_retraction_central.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Retraction Watch registry is applied to the selected work whatever its provider."""
import unittest
from unittest import mock

from core.resolve import service
from core.resolve.decision_trace import _retraction_payload
from core.resolve import metadata_enrichment
from core.resolve.metadata_enrichment import (
    _apply_registry_retraction,
    _enrich_resolved_metadata,
    _merge_identified_retraction,
)
from core.resolve.metadata_alias_merge import ENRICHMENT_COPIED_IDENTIFIERS, _copy_verified_identifiers
from core.resolve.retraction_signals import RETRACTION_BASIS_RETRACTION_WATCH

LISTED = "10.1000/listed"


# Offline: the registry enrichers would otherwise query their providers.
_ENRICHERS = "core.resolve.metadata_enrichment.resolver_modules.resolve_enrichers"


def _listed(doi):
    return str(doi).casefold() == LISTED


def _apply(ref, result):
    with mock.patch.object(service._rw, "is_retracted", side_effect=_listed) as lookup:
        return _apply_registry_retraction(ref, result, result), lookup


class CentralRegistryRetractionTest(unittest.TestCase):
    def test_doi_org_confirmation_of_the_cited_doi_becomes_retracted(self):
        ref = {"doi": "https://doi.org/10.1000/LISTED"}
        result = {"status": "resolved", "via": "doi.org", "retracted": False}
        out, _ = _apply(ref, result)
        self.assertIs(out["retracted"], True)
        self.assertIs(result["retracted"], False)  # input is not mutated
        payload = _retraction_payload(out, [{"via": "doi.org", "status": "resolved", "retracted": False}])
        self.assertEqual((payload["status"], payload["checked_via"]), ("retracted", "retraction_watch"))

    def test_datacite_result_uses_its_own_doi(self):
        ref = {"doi": "10.1000/other"}
        result = {"status": "resolved", "via": "datacite", "retracted": False, "doi": LISTED}
        out, _ = _apply(ref, result)
        self.assertIs(out["retracted"], True)
        payload = _retraction_payload(out, [])
        self.assertEqual((payload["status"], payload["checked_via"]), ("retracted", "retraction_watch"))

    def test_resolved_identifier_and_identifiers_map_count(self):
        for result in (
            {"status": "resolved", "via": "arxiv", "retracted": False,
             "resolved_identifier": {"type": "doi", "value": LISTED}},
            {"status": "resolved", "via": "arxiv", "retracted": False,
             "identifiers": {"doi": LISTED}},
        ):
            self.assertIs(_apply({}, result)[0]["retracted"], True)

    def test_identifier_mismatch_and_other_statuses_are_untouched(self):
        ref = {"doi": LISTED}
        for status in ("identifier_mismatch", "not_found", "unverified", "unresolved"):
            result = {"status": status, "via": "doi.org", "retracted": False, "doi": LISTED}
            out, lookup = _apply(ref, result)
            self.assertIs(out, result)
            self.assertIs(out["retracted"], False)
            lookup.assert_not_called()

    def test_unlisted_doi_stays_false_and_a_flag_is_never_cleared(self):
        ref = {"doi": "10.1000/clean"}
        result = {"status": "resolved", "via": "doi.org", "retracted": False}
        out, _ = _apply(ref, result)
        self.assertIs(out["retracted"], False)
        flagged = {"status": "resolved", "via": "crossref", "retracted": True, "doi": "10.1000/clean"}
        self.assertIs(_apply(ref, flagged)[0]["retracted"], True)

    def test_cited_doi_is_not_used_for_a_result_that_may_be_another_work(self):
        ref = {"doi": LISTED}
        for result in (
            {"status": "resolved", "via": "openalex_search", "retracted": False},
            {"status": "resolved", "via": "crossref_metadata", "retracted": False},
            # own DOI differs from the cited one: the cited DOI is not consulted
            {"status": "resolved", "via": "doi.org", "retracted": False, "doi": "10.1000/clean"},
        ):
            self.assertIs(_apply(ref, result)[0]["retracted"], False)

    def test_every_enrichment_return_path_is_covered(self):
        ref = {"doi": LISTED, "title": "A cited work", "id": "r1"}
        base = {"status": "resolved", "via": "doi.org", "retracted": False}
        complete = {**base, "abstract": "text", "fulltext_links": [{"url": "https://x.test/a.pdf", "content_type": "application/pdf"}]}
        europepmc = mock.Mock(return_value={"status": "unresolved", "via": "europepmc"})
        with mock.patch.object(service._rw, "is_retracted", side_effect=_listed), \
                mock.patch.object(service, "_europepmc", europepmc), \
                mock.patch(_ENRICHERS, return_value=[]), \
                mock.patch.object(service, "_pubmed_enrich", return_value=None):
            early = _enrich_resolved_metadata(ref, dict(base), [])  # no-abstract path
            done = _enrich_resolved_metadata(ref, dict(complete), [])  # abstract + full text
            continued = _enrich_resolved_metadata(
                ref, dict(base), [], continuation={"kind": "enrichment_done", "enriched": dict(base)},
            )
            foreign = _enrich_resolved_metadata(
                ref, {"status": "identifier_mismatch", "via": "doi.org", "retracted": False}, [],
            )
        self.assertIs(early["retracted"], True)
        self.assertIs(done["retracted"], True)
        self.assertIs(continued["retracted"], True)
        self.assertIs(foreign["retracted"], False)


    def test_a_doi_copied_by_title_only_enrichment_is_not_checked(self):
        # A DOI-less selected work gains a DOI from an enrichment record matched
        # by title alone: that DOI is not the selected work's own.
        ref = {"title": "A cited work", "id": "r1"}
        selected = {"status": "resolved", "via": "openreview", "retracted": False}
        enriched = dict(selected)
        _copy_verified_identifiers(enriched, {"status": "resolved", "doi": LISTED})
        with mock.patch.object(service._rw, "is_retracted", side_effect=_listed), \
                mock.patch.object(
                    metadata_enrichment, "_enrich_resolved_body", return_value=enriched,
                ):
            out = _enrich_resolved_metadata(ref, dict(selected), [])
            own = _enrich_resolved_metadata(ref, {**selected, "doi": LISTED}, [])
        self.assertIs(out["retracted"], False)
        self.assertIs(own["retracted"], True)

    def test_pubmed_record_flag_binds_through_its_listed_doi(self):
        target = {"status": "resolved", "via": "doi.org", "doi": "10.1000/work", "retracted": False}
        pubmed = {
            "status": "resolved", "retracted": True, "pmid": "123",
            "article_ids": {"doi": "10.1000/WORK", "pubmed": "123"},
        }
        _merge_identified_retraction(target, pubmed)
        self.assertIs(target["retracted"], True)
        other = {"status": "resolved", "via": "doi.org", "doi": "10.1000/other", "retracted": False}
        _merge_identified_retraction(other, pubmed)
        self.assertIs(other["retracted"], False)

    def test_recovered_work_validated_doi_gets_the_registry_check(self):
        cited = {"title": "Recovered work", "doi": "10.9999/cited-wrong", "authors": [{"family": "Doe"}]}

        def correction(doi):
            return {
                "status": "resolved",
                "via": "crossref_metadata",
                "matched_title": "Recovered work",
                "matched_authors": ["Doe"],
                "metadata_match": {"title_overlap": 1.0, "author_match": True, "coordinate_comparisons": []},
                "resolved_identifier": {
                    "type": "doi", "value": doi, "validated_via": "crossref:unique_same_work_correction",
                },
                "identifiers": {"doi": doi},
                "fulltext_links": [],
            }

        with mock.patch.object(service._rw, "is_retracted", side_effect=_listed):
            listed = service._project_recovered_content(
                {"status": "not_found", "via": "doi.org"}, correction(LISTED), cited, [],
            )
            clean = service._project_recovered_content(
                {"status": "not_found", "via": "doi.org"}, correction("10.1000/clean"), cited, [],
            )
        self.assertTrue(listed["identifier_error_recovered"])
        self.assertIs(listed["retracted"], True)
        self.assertTrue(clean["identifier_error_recovered"])
        self.assertIs(clean["retracted"], False)


class PostEnrichmentRegistryCheckTest(unittest.TestCase):
    """A DOI the selected work gets during or after enrichment is checked too."""

    REF = {"pmid": "1", "title": "A study", "id": "pe"}
    SELECTED = {"status": "resolved", "via": "pubmed", "pmid": "1", "retracted": False}

    def _enrich_with_europepmc(self, epmc_pmid):
        epmc = {"status": "resolved", "via": "europepmc", "pmid": epmc_pmid,
                "retracted": False, "identifiers": {"doi": LISTED}}
        attempts = []
        with mock.patch.object(service._rw, "is_retracted", side_effect=_listed), \
                mock.patch.object(service, "_europepmc", return_value=epmc), \
                mock.patch("core.resolve.metadata_enrichment.resolver_modules.resolve_enrichers",
                           return_value=[]), \
                mock.patch.object(service, "_pubmed_enrich", return_value=None):
            out = _enrich_resolved_metadata(self.REF, dict(self.SELECTED), attempts)
        return out, attempts

    def _assert_registry_hit(self, out, attempts):
        self.assertIs(out["retracted"], True)
        self.assertEqual(out["retraction_basis"], RETRACTION_BASIS_RETRACTION_WATCH)
        # Offline: the reinstatement check would otherwise download the registry.
        with mock.patch.object(service._rw, "is_reinstated", return_value=False):
            payload = _retraction_payload(out, attempts, ref=self.REF, registry_available=True)
        self.assertEqual(
            (payload["status"], payload["checked_via"], payload["evidence"]["attempt_via"]),
            ("retracted", "retraction_watch", None),
        )

    def test_the_doi_of_the_works_own_europepmc_record_is_checked(self):
        out, attempts = self._enrich_with_europepmc("1")
        self.assertNotIn(ENRICHMENT_COPIED_IDENTIFIERS, out)
        self._assert_registry_hit(out, attempts)

    def test_a_copied_foreign_doi_is_not_checked(self):
        out, attempts = self._enrich_with_europepmc("2")
        self.assertEqual(out[ENRICHMENT_COPIED_IDENTIFIERS]["doi"], LISTED)
        self.assertIs(out["retracted"], False)
        self.assertNotIn("retraction_basis", out)

    def _promoted(self, ref, result, attempts):
        return {**result, "resolved_identifier": {
            "type": "doi", "value": LISTED, "validated_via": "crossref"}}

    def test_a_doi_promoted_during_enrichment_is_checked(self):
        with mock.patch.object(service._rw, "is_retracted", side_effect=_listed), \
                mock.patch.object(service, "_is_published_preprint_candidate", return_value=True), \
                mock.patch.object(service, "_promote_validated_identifier", side_effect=self._promoted), \
                mock.patch.object(service, "_europepmc",
                                  return_value={"status": "unresolved", "via": "europepmc"}), \
                mock.patch(_ENRICHERS, return_value=[]), \
                mock.patch.object(service, "_pubmed_enrich", return_value=None):
            out = _enrich_resolved_metadata(self.REF, dict(self.SELECTED), [])
        self._assert_registry_hit(out, [])

    def test_a_doi_promoted_after_enrichment_is_checked(self):
        with mock.patch.object(service._rw, "is_retracted", side_effect=_listed), \
                mock.patch.object(service, "_is_published_preprint_candidate",
                                  side_effect=[False, True]), \
                mock.patch.object(service, "_promote_validated_identifier", side_effect=self._promoted), \
                mock.patch.object(service, "_attest_repository_record",
                                  side_effect=lambda _ref, result, _attempts: result), \
                mock.patch.object(service, "_enrich_resolved_metadata",
                                  side_effect=lambda _ref, result, _attempts, continuation=None: result):
            out = service._finalize_resolution(self.REF, dict(self.SELECTED), [dict(self.SELECTED)])
        self.assertEqual(out["resolved_identifier"]["value"], LISTED)
        self.assertEqual(
            (out["retraction"]["status"], out["retraction"]["checked_via"]),
            ("retracted", "retraction_watch"),
        )


class FinalizeCopiedDoiTest(unittest.TestCase):
    """F1: the check after promotion ignores DOIs copied from a title-only match."""

    REF = {"title": "A study of things", "id": "f1", "year": 2020}
    SELECTED = {"status": "resolved", "via": "arxiv_search", "retracted": False,
                "matched_title": "A study of things",
                "resolved_identifier": {"type": "arxiv", "value": "2001.00001"}}

    def test_a_copied_foreign_doi_is_not_checked_after_promotion(self):
        epmc = {"status": "resolved", "via": "europepmc", "pmid": "2",
                "retracted": False, "identifiers": {"doi": LISTED}}
        with mock.patch.object(service._rw, "is_retracted", side_effect=_listed) as lookup, \
                mock.patch.object(service, "_europepmc", return_value=epmc), \
                mock.patch("core.resolve.metadata_enrichment.resolver_modules.resolve_enrichers",
                           return_value=[]), \
                mock.patch.object(service, "_pubmed_enrich", return_value=None), \
                mock.patch.object(service, "_is_published_preprint_candidate", return_value=True), \
                mock.patch.object(service, "_promote_validated_identifier",
                                  side_effect=lambda _ref, result, _attempts: result), \
                mock.patch.object(service, "_attest_repository_record",
                                  side_effect=lambda _ref, result, _attempts: result):
            out = service._finalize_resolution(dict(self.REF), dict(self.SELECTED), [dict(self.SELECTED)])
        self.assertEqual(out["identifiers"]["doi"], LISTED)
        self.assertIs(out["retracted"], False)
        self.assertNotIn(mock.call(LISTED), lookup.call_args_list)


if __name__ == "__main__":
    unittest.main()
