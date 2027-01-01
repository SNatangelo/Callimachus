# tests/test_own_record_identifier_precedence.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""An identifier of the work's own record outranks one copied by title match.

Europe PMC enrichment may match the selected work by title alone and copy its
DOI, marked as copied (``ENRICHMENT_COPIED_IDENTIFIERS``), so the registry check
never reads it.  When the work's own record (e.g. its PubMed record, sharing
its PMID) then names a DOI, that DOI is the work's own: it replaces the copied
value, loses the mark and is checked against Retraction Watch.  A DOI only ever
copied by title match, or repeated only by another work's record, stays marked
and is never checked.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import pytest

from core.resolve import http as _http
from core.resolve import providers, service
from core.resolve.identifier_repair import ProviderDeferredWork
from core.resolve.metadata_alias_merge import (
    ENRICHMENT_COPIED_IDENTIFIERS,
    _copy_verified_identifiers,
    selected_work_identity,
)
from core.resolve.metadata_enrichment import _enrich_resolved_body, _enrich_resolved_metadata
from core.resolve.retraction_signals import (
    RETRACTION_BASIS_RETRACTION_WATCH,
    RETRACTION_BASIS_STRUCTURED,
)

COPIED = "10.1000/copied"
OWN = "10.1000/own"


def _record(**fields):
    return {"status": "resolved", "retracted": False, **fields}


def test_the_own_record_repeating_a_copied_doi_unmarks_it():
    target = _record(pmid="7")
    _copy_verified_identifiers(target, _record(pmid="8", doi=COPIED))
    assert target[ENRICHMENT_COPIED_IDENTIFIERS] == {"pmid": "8", "doi": COPIED}
    _copy_verified_identifiers(
        target, _record(pmid="7", article_ids={"pubmed": "7", "doi": COPIED}), same_work=True,
    )
    assert target["identifiers"] == {"pmid": "7", "doi": COPIED}
    assert ENRICHMENT_COPIED_IDENTIFIERS not in target
    assert selected_work_identity(target)["identifiers"] == {"pmid": "7", "doi": COPIED}


def test_the_own_records_doi_replaces_a_different_copied_doi():
    target = _record(pmid="7")
    _copy_verified_identifiers(target, _record(doi=COPIED))
    _copy_verified_identifiers(target, _record(pmid="7", doi=OWN), same_work=True)
    assert target["identifiers"] == {"doi": OWN, "pmid": "7"}
    assert ENRICHMENT_COPIED_IDENTIFIERS not in target


def test_another_works_record_repeating_a_copied_doi_keeps_the_mark():
    target = _record(pmid="7")
    _copy_verified_identifiers(target, _record(pmid="8", doi=COPIED))
    _copy_verified_identifiers(target, _record(pmid="9", doi=COPIED))
    assert target[ENRICHMENT_COPIED_IDENTIFIERS] == {"pmid": "8", "doi": COPIED}
    assert "doi" not in selected_work_identity(target)["identifiers"]


def test_the_own_record_replaces_only_the_value_its_mark_names():
    # The mark names a value the work no longer has: that value is the work's
    # own, so the own record does not replace it (value equality, as in
    # ``selected_work_identity``).
    target = _record(identifiers={"doi": OWN}, **{ENRICHMENT_COPIED_IDENTIFIERS: {"doi": COPIED}})
    _copy_verified_identifiers(target, _record(doi="10.1000/third"), same_work=True)
    assert target["identifiers"] == {"doi": OWN}
    assert selected_work_identity(target)["identifiers"] == {"doi": OWN}


def test_the_own_record_never_replaces_an_identifier_that_was_not_copied():
    target = _record(identifiers={"doi": OWN})
    _copy_verified_identifiers(target, _record(doi="10.1000/other"), same_work=True)
    assert target["identifiers"] == {"doi": OWN}
    assert ENRICHMENT_COPIED_IDENTIFIERS not in target


def _enrich(europepmc, pubmed):
    """Enrich a work selected through PubMed (PMID 7, no DOI of its own)."""
    ref = {"pmid": "7", "title": "A study", "id": "r1"}
    result = _record(
        via="pubmed", pmid="7", matched_title="A study", abstract="text",
        fulltext_links=[{"url": "https://x.test/a.pdf", "content_type": "application/pdf"}],
    )
    with mock.patch.object(
        service._rw, "is_retracted", side_effect=lambda doi: str(doi).casefold() == COPIED,
    ) as lookup, mock.patch.object(service, "_europepmc", return_value=europepmc), \
            mock.patch.object(service, "_pubmed_enrich", return_value=pubmed):
        out = _enrich_resolved_metadata(ref, result, [])
    return out, [call.args[0].casefold() for call in lookup.call_args_list]


_TITLE_MATCH = _record(via="europepmc", pmid="8", doi=COPIED, matched_title="A study")


def test_a_title_copied_doi_that_the_own_pubmed_record_repeats_is_checked():
    # Europe PMC copies DOI X by title match, then the
    # work's own PubMed record (same PMID) lists X: X is checked and listed.
    own = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7", "doi": COPIED})
    out, checked = _enrich(_TITLE_MATCH, own)
    assert COPIED in checked
    assert out["retracted"] is True
    assert out["retraction_basis"] == RETRACTION_BASIS_RETRACTION_WATCH
    assert out["identifiers"] == {"pmid": "7", "doi": COPIED}
    assert ENRICHMENT_COPIED_IDENTIFIERS not in out


def test_a_doi_only_copied_by_title_match_is_never_checked():
    own_without_doi = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7"})
    out, checked = _enrich(_TITLE_MATCH, own_without_doi)
    assert COPIED not in checked
    assert out["retracted"] is False
    assert out[ENRICHMENT_COPIED_IDENTIFIERS]["doi"] == COPIED


def test_another_works_pubmed_record_does_not_make_a_copied_doi_own():
    other = _record(via="pubmed", pmid="8", article_ids={"pubmed": "8", "doi": COPIED})
    out, checked = _enrich(_TITLE_MATCH, other)
    assert COPIED not in checked
    assert out["retracted"] is False
    assert out[ENRICHMENT_COPIED_IDENTIFIERS]["doi"] == COPIED


# --- A flag of a title-matched record, kept once the own record names its DOI --

_FLAGGED_TITLE_MATCH = _record(
    via="europepmc", doi=COPIED, matched_title="A study",
    retracted=True, retraction_basis=RETRACTION_BASIS_STRUCTURED,
)


def _enrich_without_registry(europepmc, pubmed, *, enrichers=(), abstract="text"):
    """As ``_enrich``, with no DOI listed by Retraction Watch: a flag comes from a record."""
    ref = {"pmid": "7", "title": "A study", "id": "r1"}
    result = _record(
        via="pubmed", pmid="7", matched_title="A study", abstract=abstract,
        fulltext_links=[{"url": "https://x.test/a.pdf", "content_type": "application/pdf"}],
    )
    attempts = []
    with mock.patch.object(service._rw, "is_retracted", return_value=False), \
            mock.patch.object(service, "_europepmc", return_value=europepmc), \
            mock.patch.object(service, "_pubmed_enrich", return_value=pubmed), \
            mock.patch.object(providers, "resolve_enrichers", return_value=list(enrichers)):
        out = _enrich_resolved_metadata(ref, result, attempts)
    return out, attempts


def test_a_europepmc_flag_on_a_doi_the_own_record_names_is_kept():
    # Europe PMC matched by title, so its DOI was copied marked and its
    # structured flag held back; the work's own PubMed record then names that
    # DOI, which makes it the work's own: the flag is merged again and kept.
    own = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7", "doi": COPIED})
    out, attempts = _enrich_without_registry(_FLAGGED_TITLE_MATCH, own)
    assert out["retracted"] is True
    assert out["retraction_basis"] == RETRACTION_BASIS_STRUCTURED
    assert out["identifiers"] == {"pmid": "7", "doi": COPIED}
    assert [row["via"] for row in attempts if row.get("retracted") is True] == ["europepmc"]


def test_a_europepmc_flag_stays_out_when_the_own_record_names_another_doi():
    own = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7", "doi": OWN})
    out, _attempts = _enrich_without_registry(_FLAGGED_TITLE_MATCH, own)
    assert out["retracted"] is False
    assert out["identifiers"] == {"pmid": "7", "doi": OWN}


def test_a_europepmc_flag_stays_out_when_another_works_record_names_the_doi():
    other = _record(via="pubmed", pmid="8", article_ids={"pubmed": "8", "doi": COPIED})
    out, _attempts = _enrich_without_registry(_FLAGGED_TITLE_MATCH, other)
    assert out["retracted"] is False
    assert out[ENRICHMENT_COPIED_IDENTIFIERS]["doi"] == COPIED


def test_a_europepmc_flag_stays_out_when_the_own_record_names_no_doi():
    own_without_doi = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7"})
    out, _attempts = _enrich_without_registry(_FLAGGED_TITLE_MATCH, own_without_doi)
    assert out["retracted"] is False


def test_a_registry_enricher_flag_on_a_doi_the_own_record_names_is_kept():
    # A registry enricher's identifiers are never copied; its flag on DOI X is
    # held back until the own PubMed record names X.
    flagged = _record(
        doi=COPIED, matched_title="A study",
        retracted=True, retraction_basis=RETRACTION_BASIS_STRUCTURED,
    )
    enricher = SimpleNamespace(NAME="fake_registry", enrich=lambda _ref: dict(flagged))
    own = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7", "doi": COPIED})
    not_found = {"status": "not_found", "via": "europepmc", "reason": "no record"}
    out, _attempts = _enrich_without_registry(not_found, own, enrichers=[enricher], abstract=None)
    assert out["retracted"] is True
    assert out["retraction_basis"] == RETRACTION_BASIS_STRUCTURED


def _resume_deferred_enricher(epmc, own, flagged):
    """Run enrichment with the registry enricher in cooldown, then resume it as
    production does (``ProviderDeferredWork`` → ``resume_semantic_scholar_cooldown``),
    after the PubMed step.  Returns the enriched work handed to finalisation."""
    calls = []

    def enrich(_ref):
        calls.append(1)
        if len(calls) == 1:
            raise _http.ProviderCooldownDeferred(not_before=1.0, provider="fake_registry")
        return dict(flagged)

    enricher = SimpleNamespace(NAME="fake_registry", enrich=enrich)
    ref = {"pmid": "7", "title": "A study", "id": "r1"}
    result = _record(via="pubmed", pmid="7", matched_title="A study")
    captured = {}

    def finalize(_ref, _result, _attempts, *, enrichment_continuation=None):
        captured["enriched"] = enrichment_continuation["enriched"]
        return {}

    with mock.patch.object(service._rw, "is_retracted", return_value=False), \
            mock.patch.object(service, "_europepmc", return_value=epmc), \
            mock.patch.object(service, "_pubmed_enrich", return_value=own), \
            mock.patch.object(providers, "resolve_enrichers", return_value=[enricher]), \
            mock.patch.object(service, "_finalize_resolution", finalize):
        with pytest.raises(ProviderDeferredWork) as deferred:
            _enrich_resolved_body(ref, result, [])
        assert deferred.value.kind == "enrichment_provider"
        service.resume_semantic_scholar_cooldown(deferred.value, "fake_registry")
    assert len(calls) == 2
    return captured["enriched"]


_NO_EPMC_RECORD = {"status": "not_found", "via": "europepmc", "reason": "no record"}


def test_a_deferred_enricher_reads_the_identity_the_own_record_named():
    # Resumed after the PubMed step: its record transfers a flag on a DOI that
    # the own record made the work's own.
    flagged = _record(
        doi=COPIED, matched_title="A study",
        retracted=True, retraction_basis=RETRACTION_BASIS_STRUCTURED,
    )
    own = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7", "doi": COPIED})
    out = _resume_deferred_enricher(_NO_EPMC_RECORD, own, flagged)
    assert out["retracted"] is True
    assert out["retraction_basis"] == RETRACTION_BASIS_STRUCTURED


def test_a_deferred_enricher_never_reads_a_copied_doi():
    # Europe PMC matched by title alone copied the DOI (marked); the own record
    # names no DOI, so the resumed enricher's flag on it never transfers.
    flagged = _record(
        doi=COPIED, matched_title="A study",
        retracted=True, retraction_basis=RETRACTION_BASIS_STRUCTURED,
    )
    epmc = _record(via="europepmc", pmid="8", doi=COPIED, matched_title="A study")
    own = _record(via="pubmed", pmid="7", article_ids={"pubmed": "7"})
    out = _resume_deferred_enricher(epmc, own, flagged)
    assert out[ENRICHMENT_COPIED_IDENTIFIERS]["doi"] == COPIED
    assert out["retracted"] is False


def test_an_enricher_reads_a_doi_an_earlier_own_record_named():
    # Europe PMC, matched by the work's PMID, is its own record and names the
    # DOI; a registry enricher then flags that DOI.  PubMed repeating the DOI
    # adds nothing, so the flag must transfer when the enricher answers.
    flagged = _record(
        doi=COPIED, matched_title="A study",
        retracted=True, retraction_basis=RETRACTION_BASIS_STRUCTURED,
    )
    enricher = SimpleNamespace(NAME="fake_registry", enrich=lambda _ref: dict(flagged))
    epmc = _record(via="europepmc", pmid="7", doi=COPIED, matched_title="A study")
    for own in (_record(via="pubmed", pmid="7", article_ids={"pubmed": "7", "doi": COPIED}), None):
        ref = {"pmid": "7", "title": "A study", "id": "r1"}
        result = _record(via="pubmed", pmid="7", matched_title="A study")
        with mock.patch.object(service._rw, "is_retracted", return_value=False), \
                mock.patch.object(service, "_europepmc", return_value=epmc), \
                mock.patch.object(service, "_pubmed_enrich", return_value=own), \
                mock.patch.object(providers, "resolve_enrichers", return_value=[enricher]):
            out = _enrich_resolved_metadata(ref, result, [])
        assert selected_work_identity(out)["identifiers"].get("doi") == COPIED
        assert out["retracted"] is True
        assert out["retraction_basis"] == RETRACTION_BASIS_STRUCTURED


def test_a_mark_on_a_value_no_longer_held_never_captures_the_own_value():
    target = _record(pmid="7", identifiers={"pmid": "7"}, **{ENRICHMENT_COPIED_IDENTIFIERS: {"doi": COPIED}})
    _copy_verified_identifiers(
        target, _record(pmid="7", article_ids={"pubmed": "7", "doi": COPIED}), same_work=True,
    )
    assert target["identifiers"] == {"pmid": "7", "doi": COPIED}
    assert ENRICHMENT_COPIED_IDENTIFIERS not in target
