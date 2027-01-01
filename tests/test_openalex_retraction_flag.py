# tests/test_openalex_retraction_flag.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""OpenAlex ``is_retracted`` is read as positive-only retraction evidence."""
import json
import unittest
from unittest.mock import patch

from core.resolve import service as resolve_service
from core.resolve.providers import openalex
from core.resolve.providers._openalex import work_result

REF = {
    "title": "A Deterministic Study of Citation Caches",
    "year": 2024,
    "ay_surname": "lovelace",
    "source_type": "article",
}


def _record(**extra):
    record = {
        "title": REF["title"],
        "publication_year": 2024,
        "authorships": [{"author": {"display_name": "Ada Lovelace"}}],
        "open_access": {"oa_status": "closed"},
        "abstract_inverted_index": None,
    }
    record.update(extra)
    return record


def _search_result(record):
    return work_result._result_from_records(
        REF, [record], resolve_mod=resolve_service, via="openalex_search",
        year_filter_applied=True, reason="test record",
    )


class OpenAlexSearchRetractionTest(unittest.TestCase):
    def test_flag_true_marks_the_selected_work(self):
        result = _search_result(_record(is_retracted=True))
        self.assertEqual(result["status"], "resolved")
        self.assertIs(result["retracted"], True)

    def test_flag_false_or_missing_is_not_evidence(self):
        for record in (_record(is_retracted=False), _record(), _record(is_retracted="true")):
            with self.subTest(record=record.get("is_retracted")):
                self.assertIs(_search_result(record)["retracted"], False)

    def test_selects_request_the_flag(self):
        self.assertIn("is_retracted", openalex._BATCH_SELECT.split(","))


class OpenAlexEnrichRetractionTest(unittest.TestCase):
    def _enrich(self, record, doi="10.5555/x"):
        body = json.dumps({"results": [record]}).encode()
        seen = []

        def fake_get(url, *args, **kwargs):
            seen.append(url)
            return 200, body

        with patch.object(resolve_service, "_get", side_effect=fake_get), \
             patch.object(openalex, "_BATCH_LOCAL", type("L", (), {})()):
            result = openalex.enrich({"id": None, "title": REF["title"], "doi": doi})
        self.assertIn("is_retracted", seen[0])
        return result

    def test_same_doi_flag_true_is_kept_with_its_doi(self):
        result = self._enrich({"title": REF["title"], "doi": "https://doi.org/10.5555/X",
                               "is_retracted": True})
        self.assertIs(result["retracted"], True)
        self.assertEqual(result["doi"].casefold(), "10.5555/x")

    def test_other_doi_or_false_flag_is_ignored(self):
        other = self._enrich({"title": REF["title"], "doi": "https://doi.org/10.5555/y",
                              "is_retracted": True})
        self.assertNotIn("retracted", other)
        clean = self._enrich({"title": REF["title"], "doi": "https://doi.org/10.5555/x",
                              "is_retracted": False})
        self.assertNotIn("retracted", clean)


if __name__ == "__main__":
    unittest.main()
