# tests/test_auto_reverify.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused tests for the deterministic resolve-repair trigger."""

import unittest

from core.app.phases.resolve import _resolve_repair_trigger


class TestResolveRepairTrigger(unittest.TestCase):
    """Unit tests for _resolve_repair_trigger — the gate that decides whether
    a weak resolution should enter the repair phase. Strong resolutions must
    never trigger repair."""

    def test_none_input_returns_none(self):
        """Non-dict / None input never triggers repair."""
        self.assertIsNone(_resolve_repair_trigger(None))
        self.assertIsNone(_resolve_repair_trigger([]))
        self.assertIsNone(_resolve_repair_trigger("not-a-dict"))

    def test_unresolved_status_triggers(self):
        """A genuinely weak unresolved result can enter repair."""
        self.assertEqual(
            _resolve_repair_trigger({"status": "unresolved", "via": "crossref"}),
            "status=unresolved",
        )

    def test_unresolved_status_with_strong_basis_is_blocked(self):
        """A contradictory unresolved wrapper must not weaken a strong identity."""
        self.assertIsNone(
            _resolve_repair_trigger({
                "status": "unresolved",
                "via": "crossref",
                "resolution_basis": "doi",
            })
        )

    def test_unresolved_status_with_hard_metadata_conflicts_is_blocked(self):
        """Repair must not erase explicit conflicts against the citation."""
        self.assertIsNone(
            _resolve_repair_trigger({
                "status": "unresolved",
                "via": "crossref_metadata",
                "evidence_profile": {
                    "minimum_checks_completed": False,
                    "metadata_match": {
                        "metadata_conflict": True,
                        "hard_conflicts": ["author", "year"],
                    },
                },
            })
        )

    def test_suspected_fabricated_blocked(self):
        """suspected_fabricated never triggers repair."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "crossref_metadata",
            "reference_status_tag": "suspected_fabricated",
        }))

    def test_fetch_repair_via_blocked(self):
        """fetch_repair: via path never re-enters repair."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "fetch_repair:direct_text",
        }))

    def test_crossref_metadata_without_strong_signals_triggers(self):
        """Weak crossref_metadata resolution with no strong identifiers triggers repair."""
        self.assertEqual(
            _resolve_repair_trigger({
                "status": "resolved",
                "via": "crossref_metadata",
                "reference_status_tag": "uncertain",
                "existence_confidence": "medium",
                "evidence_profile": {"minimum_checks_completed": True},
            }),
            "via=crossref_metadata",
        )

    def test_crossref_metadata_with_incomplete_checks_is_blocked(self):
        """A weak metadata candidate is not repairable before minimum checks finish."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "unverified",
            "via": "crossref_metadata",
            "evidence_profile": {"minimum_checks_completed": False},
        }))

    def test_crossref_metadata_with_hard_conflicts_is_blocked(self):
        """The V12 UNHCR shape must stay unresolved rather than change identity."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "unverified",
            "via": "crossref_metadata",
            "evidence_profile": {
                "minimum_checks_completed": False,
                "metadata_match": {
                    "author_conflict": True,
                    "year_conflict": True,
                    "metadata_conflict": True,
                    "hard_conflicts": ["author", "year"],
                },
            },
        }))

    def test_doi_resolution_basis_blocks_repair(self):
        """When resolution_basis is a strong identifier like doi, no repair."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "crossref_metadata",
            "resolution_basis": "doi",
            "resolved_identifier": {"type": "doi", "value": "10.1234/example"},
            "reference_status_tag": "verified",
        }))

    def test_all_strong_bases_block_repair(self):
        """Every strong resolution_basis blocks repair regardless of via."""
        for basis in ("doi", "pmid", "isbn", "pubmed", "arxiv"):
            with self.subTest(basis=basis):
                self.assertIsNone(_resolve_repair_trigger({
                    "status": "resolved",
                    "via": "crossref_metadata",
                    "resolution_basis": basis,
                }), f"strong basis '{basis}' must block repair")

    def test_verified_tag_blocks_repair(self):
        """reference_status_tag=verified blocks repair even without a strong basis."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "crossref_metadata",
            "reference_status_tag": "verified",
        }))

    def test_high_confidence_with_resolved_identifier_blocks_repair(self):
        """existence_confidence=high + resolved_identifier blocks repair."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "crossref_metadata",
            "existence_confidence": "high",
            "resolved_identifier": {"type": "doi", "value": "10.1234/example"},
        }))

    def test_high_confidence_without_resolved_identifier_triggers(self):
        """existence_confidence=high without resolved_identifier can still trigger."""
        self.assertEqual(
            _resolve_repair_trigger({
                "status": "resolved",
                "via": "crossref_metadata",
                "existence_confidence": "high",
                "evidence_profile": {"minimum_checks_completed": True},
            }),
            "via=crossref_metadata",
        )

    def test_high_confidence_empty_resolved_identifier_triggers(self):
        """existence_confidence=high with empty resolved_identifier dict still triggers."""
        self.assertEqual(
            _resolve_repair_trigger({
                "status": "resolved",
                "via": "crossref_metadata",
                "existence_confidence": "high",
                "resolved_identifier": {},
                "evidence_profile": {"minimum_checks_completed": True},
            }),
            "via=crossref_metadata",
        )

    def test_ref13_shape_doi_verified_no_trigger(self):
        """ref-13 shape: DOI-verified resolution with high confidence must NOT trigger repair."""
        # This is the critical regression test for WS2.
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "crossref_metadata",
            "resolution_basis": "doi",
            "reference_status_tag": "verified",
            "existence_confidence": "high",
            "resolved_identifier": {"type": "doi", "value": "10.1234/example.ref13"},
        }))

    def test_crossref_metadata_is_only_weak_trigger(self):
        """Only via=crossref_metadata triggers the weak path; other vias do not."""
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "arxiv_search",
            "existence_confidence": "medium",
        }))
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "semantic_scholar_search",
            "existence_confidence": "medium",
        }))
        self.assertIsNone(_resolve_repair_trigger({
            "status": "resolved",
            "via": "openalex",
            "existence_confidence": "medium",
        }))


if __name__ == "__main__":
    unittest.main()
