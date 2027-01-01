# tests/test_abstract_identity_admission.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Focused admission rules for Resolve-provided abstract text."""

from __future__ import annotations

import pytest

from core.verify import identity_gate


def _abstract_task(*, title="A cited study", doi=None, pmid=None, resolve=None,
                   identity_status="unverified", mapping="tokens",
                   supplied_by=None, supplied_via=None):
    reference = {
        "id": "r1",
        "title": title,
        "raw_entry": f"Smith. {title or ''}. 2020.",
        "doi": doi,
        "pmid": pmid,
    }
    return {
        "source_tier": "abstract",
        "reference": reference,
        "source_identity_evidence": {
            "identity_status": identity_status,
            "mapping": mapping,
            "match_signal": "tokens",
            "match_score": 0.0,
            "origin": "openalex",
            "supplied_by": supplied_by,
            "supplied_via": supplied_via,
            "resolve": resolve or {
                "status": "resolved",
                "matched_title": "A cited study",
                "abstract": "An abstract about an unrelated subject.",
            },
        },
    }


@pytest.mark.parametrize(
    ("citation_doi", "citation_pmid", "identifier_type", "resolved_value"),
    [
        ("https://doi.org/10.1234/example", None, "doi", "10.1234/example"),
        (None, "12345678", "pmid", "12345678"),
    ],
)
def test_resolved_abstract_is_admitted_by_matching_typed_identifier_without_title_in_body(
    citation_doi, citation_pmid, identifier_type, resolved_value
):
    text = "An abstract about a biological mechanism."
    task = _abstract_task(
        doi=citation_doi,
        pmid=citation_pmid,
        resolve={
            "status": "resolved",
            "matched_title": "A cited study",
            "abstract": text,
            "resolved_identifier": {
                "type": identifier_type,
                "value": resolved_value,
                "validated_via": "crossref",
            },
        },
    )

    assert identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_resolved_abstract_is_admitted_by_exact_usable_citation_title():
    text = "Abstract text with no bibliographic front matter."
    task = _abstract_task(resolve={
        "status": "resolved",
        "matched_title": "A cited study",
        "abstract": text,
    })

    assert identity_gate.bibliographic_abstract_identity_admitted(task, text)


@pytest.mark.parametrize(
    ("citation_title", "resolved_title"),
    [
        ("CD4+ lymphocytes in human immunity", "CD4- lymphocytes in human immunity"),
        ("C++ programming for scientific computing", "C programming for scientific computing"),
        ("Positive beta+ decay in nuclei", "Positive beta- decay in nuclei"),
    ],
)
def test_title_only_abstract_admission_preserves_scientific_symbols(
    citation_title, resolved_title,
):
    text = "The provider returned this abstract without a corroborating identifier."
    task = _abstract_task(title=citation_title, resolve={
        "status": "resolved", "matched_title": resolved_title, "abstract": text,
    })

    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)
    task["source_identity_evidence"]["resolve"]["matched_title"] = citation_title
    assert identity_gate.bibliographic_abstract_identity_admitted(task, text)


@pytest.mark.parametrize(
    ("citation_title", "resolved_title"),
    [
        ("Café trials in human immunity", "Cafe trials in human immunity"),
        ("SummaC models in scientific computing", "<scp>SummaC</scp> models in scientific computing"),
        ("NLI-based models for scientific computing", "NLIbased models for scientific computing"),
    ],
)
def test_title_only_abstract_admission_retains_supported_typography(
    citation_title, resolved_title,
):
    text = "An abstract with independently matching title metadata."
    task = _abstract_task(title=citation_title, resolve={
        "status": "resolved", "matched_title": resolved_title, "abstract": text,
    })

    assert identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_unverified_resolver_title_and_zero_score_overlap_do_not_admit():
    text = "Botanical soil observations unrelated to the cited paper."
    task = _abstract_task(
        title="A cited study",
        resolve={
            "status": "unverified",
            "matched_title": "Botanical Soil Observations",
            "abstract": text,
        },
    )

    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_weak_citation_title_does_not_admit_by_title_equality():
    text = "A short abstract without a title."
    task = _abstract_task(
        title="AI",
        resolve={
            "status": "resolved",
            "matched_title": "AI",
            "abstract": text,
        },
    )

    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_resolver_title_found_only_in_raw_entry_does_not_replace_parsed_title():
    text = "An unrelated abstract body."
    task = _abstract_task(
        title="Cancer stat facts: lung and bronchus cancer",
        resolve={
            "status": "resolved",
            "matched_title": "Surveillance, Epidemiology, and End Results Program",
            "abstract": text,
        },
    )
    task["reference"]["raw_entry"] = (
        "Surveillance, Epidemiology, and End Results Program. "
        "Cancer stat facts: lung and bronchus cancer."
    )

    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_metadata_bound_abstract_body_must_be_the_resolve_abstract():
    task = _abstract_task(
        doi="10.1234/example",
        resolve={
            "status": "resolved",
            "matched_title": "A cited study",
            "abstract": "The current resolver abstract.",
            "resolved_identifier": {
                "type": "doi",
                "value": "10.1234/example",
                "validated_via": "crossref",
            },
        },
    )

    assert not identity_gate.bibliographic_abstract_identity_admitted(
        task, "A stale abstract body."
    )


def test_declared_identifier_mismatch_is_a_hard_deny_even_when_title_matches():
    text = "Abstract text."
    task = _abstract_task(
        doi="10.1234/cited",
        resolve={
            "status": "resolved",
            "matched_title": "A cited study",
            "abstract": text,
            "resolved_identifier": {
                "type": "doi",
                "value": "10.1234/different",
                "validated_via": "crossref",
            },
        },
    )

    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)
    assert not identity_gate.bibliographic_abstract_identity_admitted(
        task, text, identity_attested=True,
    )
    assert identity_gate.source_identity_attestation_block_reason(task, text) == (
        "identifier_conflict"
    )
    task["source_identity_evidence"].update({
        "identity_status": "operator_attested",
        "mapping": "operator_attested",
        "match_signal": "operator_confirmation",
        "match_score": 1.0,
        "supplied_by": "user",
        "supplied_via": "controlled_task_answer:attest_identity",
    })
    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_raw_resolver_identifier_mismatch_is_a_hard_deny_without_typed_id():
    text = "Abstract text."
    task = _abstract_task(
        doi="10.1234/cited",
        resolve={
            "status": "resolved",
            "matched_title": "A cited study",
            "abstract": text,
            "doi": "10.1234/different",
        },
    )

    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)
    assert identity_gate.source_identity_attestation_block_reason(task, text) == (
        "identifier_conflict"
    )


def test_malformed_doi_is_not_identifier_admission_evidence():
    text = "Abstract text without a usable title."
    task = _abstract_task(
        title=None,
        doi="10.1/x",
        resolve={
            "status": "resolved",
            "matched_title": "Another title",
            "abstract": text,
            "resolved_identifier": {
                "type": "doi",
                "value": "10.1/x",
                "validated_via": "crossref",
            },
        },
    )

    assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_hard_resolve_denials_block_abstract_identity_routes():
    text = "Abstract text."
    for hard_conflict in (
        {"status": "identifier_mismatch"},
        {"status": "fabricated"},
        {"retracted": True},
        {"identity_conflict": True},
        {"identity_context_conflict": True},
        {"fabrication_risk": "high"},
    ):
        task = _abstract_task(resolve={
            "status": "resolved",
            "matched_title": "A cited study",
            "abstract": text,
            **hard_conflict,
        })
        assert not identity_gate.bibliographic_abstract_identity_admitted(task, text)


def test_exact_cited_url_and_controlled_operator_proof_remain_accepted():
    text = "An abstract without front matter."
    cited_url = _abstract_task(
        resolve={"status": "unverified", "abstract": text},
        identity_status="cited_url_reachable",
        mapping="cited_url",
    )
    cited_url["reference"]["url"] = "https://example.org/paper"
    cited_url["source_identity_evidence"].update({
        "match_signal": "url",
        "match_score": 1.0,
    })
    assert identity_gate.bibliographic_abstract_identity_admitted(cited_url, text)

    operator = _abstract_task(
        resolve={"status": "unverified", "abstract": text},
        identity_status="operator_attested",
        mapping="operator_attested",
        supplied_by="user",
        supplied_via="controlled_task_answer:attest_identity",
    )
    operator["source_identity_evidence"].update({
        "match_signal": "operator_confirmation",
        "match_score": 1.0,
    })
    assert identity_gate.bibliographic_abstract_identity_admitted(operator, text)


_ARCHIVE_COPY = (
    "<h4>Purpose</h4>The\u00a0impact of radiation was analysed in 86 patients (p &lt; 0.05)."
    "<h4>Results</h4>Fistula developed in the patients' group."
)


@pytest.mark.parametrize(("other_copy", "admitted"), [
    ("Purpose:\n\n The impact of radiation was analysed in 86 patients (p < 0.05).\n\n "
     "Results:\n\n Fistula developed in the patients\u2019 group.", True),
    ("Abstract Purpose The impact of radiation was analysed in 86 patients (p < 0.05). "
     "Results Fistula developed in the patients' group.", True),
    ("Purpose: The impact of radiation was analysed in 86 patients (p < 0.05).", False),
    ("Purpose: The impact of radiation was analysed in 68 patients (p < 0.05). "
     "Results: Fistula developed in the patients' group.", False),
    ("Purpose: The impact of radiation was analysed in 86 patients (p < 0.05). "
     "Results: No fistula developed in the patients' group.", False),
    ("...", False),
])
def test_a_copy_that_differs_only_in_markup_and_typography_is_the_same_abstract(
    other_copy, admitted,
):
    task = _abstract_task(doi="10.1234/example", resolve={
        "status": "resolved",
        "matched_title": "A cited study",
        "abstract": _ARCHIVE_COPY,
        "resolved_identifier": {"type": "doi", "value": "10.1234/example", "validated_via": "crossref"},
    })
    assert identity_gate.bibliographic_abstract_identity_admitted(task, other_copy) is admitted


def test_two_copies_without_any_wording_are_not_the_same_abstract():
    assert not identity_gate._same_abstract("...", "<p>\u2014</p>")
