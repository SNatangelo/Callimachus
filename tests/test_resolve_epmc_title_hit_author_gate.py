"""A title-only Europe PMC hit is not the cited work when the authors differ.

Cause 6 of the misclassification report: a real article title cited under
invented authors was verified, because a title-only Europe PMC hit was
admitted on title overlap and year alone.
"""

from __future__ import annotations

import pytest

from core.parse.parsing_common import default_parse_references
from core.resolve import service
from core.resolve.matching.authors import _title_hit_contradicts_parsed_authors

_RECK_TITLE = "Pembrolizumab versus Chemotherapy for PD-L1-Positive Non-Small-Cell Lung Cancer."


def _reck_hit(title: str = _RECK_TITLE) -> dict:
    return {
        "status": "resolved", "via": "europepmc", "resolution_basis": "metadata_search",
        "existence_confidence": "medium", "matched_title": title, "matched_year": 2016,
        "matched_authors": ["Reck M", "Rodríguez-Abreu D", "Robinson AG"],
        "metadata_match": {"title_overlap": 1.0, "matched_year": 2016},
    }


@pytest.fixture()
def offline(monkeypatch):
    monkeypatch.setattr("core.resolve.service._get", lambda _url: (404, ""))
    calls = []

    def europepmc(pmid, doi, title, year):
        calls.append((pmid, doi, title, year))
        return _reck_hit()

    monkeypatch.setattr(service, "_europepmc", europepmc)
    return calls


def _resolve(raw: str) -> dict:
    return service.resolve(default_parse_references(raw)[0])


def test_real_title_under_invented_authors_is_not_admitted_from_europepmc(offline):
    result = _resolve(
        "Marchetti, L., Thompson, R. K., & Okafor, N. (2016). Pembrolizumab versus "
        "chemotherapy for PD-L1-positive non-small-cell lung cancer. New England "
        "Journal of Medicine, 375(19), 1823-1833."
    )

    assert offline, "the Europe PMC title search must have run"
    assert result.get("via") != "europepmc"
    assert result.get("reference_status_tag") != "verified"


def test_real_title_under_its_own_authors_is_admitted_from_europepmc(offline):
    result = _resolve(
        "Reck, M., Rodríguez-Abreu, D., & Robinson, A. G. (2016). Pembrolizumab versus "
        "chemotherapy for PD-L1-positive non-small-cell lung cancer. New England "
        "Journal of Medicine, 375(19), 1823-1833."
    )

    assert result.get("via") == "europepmc"
    assert result["status"] == "resolved"


@pytest.mark.parametrize("ref, hit, expected", [
    ({"authors": ["Marchetti, L.", "Okafor, N."]}, _reck_hit(), True),
    ({"authors": ["Robinson, A. G."]}, _reck_hit(), False),
    ({"first_author": "Reck"}, _reck_hit(), False),
    # No parsed author field: a word from the entry head refutes nothing.
    ({"authors": None, "raw_entry": "Marchetti L. Pembrolizumab ..."}, _reck_hit(), False),
    ({"authors": ["Marchetti, L."]}, {**_reck_hit(), "matched_authors": []}, False),
    # Structured records are read before the display names.
    ({"authors": ["Reck, M."]},
     {**_reck_hit(), "matched_authors": ["M Reck"],
      "matched_author_records": [{"family": "Reck", "given": "Martin"}]}, False),
])
def test_title_hit_author_contradiction(ref, hit, expected):
    assert _title_hit_contradicts_parsed_authors(ref, hit) is expected
