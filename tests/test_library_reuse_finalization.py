"""A Library-reused resolution carries the same finalized fields as a fresh one."""

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core.app.library import catalog
from core.app.phases import resolve as phase, resolve_library as phase_library
from core.resolve import retraction_watch
from core.resolve.bibliographic_reconciliation import reconcile_bibliographic_metadata

_FIXTURE = Path(__file__).parent / "fixtures" / "library_reuse_declared_doi_candidate.json"


@pytest.fixture
def cached():
    # A real `work_resolution_cache` hit (declared DOI, Crossref) as returned by
    # catalog.lookup_resolution; the fresh Resolve of the same entry produced
    # verified / low / high with an assessed bibliographic integrity.
    data = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    # Checked today: the reuse window is counted from the provider check.
    return data["ref"], {**data["cand"], "checked_at": datetime.now(timezone.utc).isoformat()}


def _reuse(monkeypatch, ref, candidate):
    monkeypatch.setattr(
        catalog, "lookup_resolution", lambda _run, _ref: copy.deepcopy(candidate),
    )
    return phase._library_resolutions_for_refs("unused-run", [ref])


def test_library_reuse_carries_finalized_status_and_assessed_integrity(monkeypatch, cached):
    ref, candidate = cached
    reused = _reuse(monkeypatch, ref, candidate)[ref["id"]]

    assert reused["reference_status_tag"] == "verified"
    assert reused["fabrication_risk"] == "low"
    assert reused["existence_confidence"] == "high"
    assert reused["tag_reason"]
    # Library provenance is preserved.
    assert reused["work_id"] == candidate["work_id"]
    assert reused["match_basis"] == candidate["match_basis"]

    integrity = reconcile_bibliographic_metadata(ref, reused)
    assert integrity["status"] != "NOT_ASSESSED"
    assert integrity["source_identity"] == "identified"
    assert all(
        row["reason"] != "no_selected_metadata" for row in integrity["fields"].values()
    )
    assert integrity["fields"]["title"]["status"] == "match"
    assert integrity["fields"]["doi"]["status"] == "match"


def test_a_work_retracted_since_it_was_checked_is_resolved_again(monkeypatch, cached):
    ref, candidate = cached
    doi = candidate["identity"]["value"]
    asked = []
    monkeypatch.setattr(
        retraction_watch, "is_retracted", lambda value: asked.append(value) or value == doi)
    assert _reuse(monkeypatch, ref, candidate) == {}
    assert asked

    # The Library already says so: nothing new to record.
    known = {**candidate, "retracted": True}
    assert not phase_library._retracted_since_checked(known)


def test_library_reuse_does_not_depend_on_the_registry_being_reachable(monkeypatch, cached):
    ref, candidate = cached
    # The registry is offline and empty in tests: the recorded check still counts.
    assert retraction_watch.status()["available"] is False
    assert ref["id"] in _reuse(monkeypatch, ref, candidate)


def test_library_reuse_without_finalization_inputs_is_refused(monkeypatch, cached):
    ref, candidate = cached
    # The cached record still binds the declared DOI, but the cited year no
    # longer matches it, so the Library cannot re-adjudicate the evidence.
    ref = {**ref, "year": 2018, "ay_year": 2018}
    assert phase._library_resolution_compatible(ref, copy.deepcopy(candidate))

    assert _reuse(monkeypatch, ref, candidate) == {}


@pytest.mark.parametrize("conflict", ["metadata_conflict", "ordinal_conflict"])
def test_library_reuse_without_identified_verified_outcome_is_refused(
    monkeypatch, cached, conflict,
):
    ref, candidate = cached
    # The cached record still binds the declared DOI and its exact metadata,
    # but carries a provider conflict: the re-adjudicated identity is not
    # "identified" and the tag falls to weak_metadata_match. A fresh Resolve
    # would withhold the identity, so the reuse is refused and the reference
    # goes to the external Resolve instead.
    candidate = {**candidate, conflict: True}
    assert phase._library_resolution_compatible(ref, copy.deepcopy(candidate))
    evidence = phase._library_resolution_evidence(ref, copy.deepcopy(candidate))
    assert evidence["bibliographic_adjudication"]["identity_status"] != "identified"

    assert _reuse(monkeypatch, ref, candidate) == {}
