# tests/infra/test_source_identity_attestation_repository.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Repository lifecycle tests for source-identity operator attestations."""

from __future__ import annotations

import hashlib

import pytest

from core.infra.db.repository import RunRepository


def _repo_with_attestation(
    tmp_path, *, task_id="identity-review", slot="verify",
    with_title_alias=False,
    reference_overrides=None, source_text=None, source_ref=None,
    arxiv_version=None,
):
    run_dir = tmp_path / "run"
    source_text = source_text or (
        "A cited study\nSmith\nSource text inspected by the operator."
    )
    source_bytes = source_text.encode("utf-8")
    source_path = run_dir / "sources" / "source.txt"
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(source_bytes)
    repo = RunRepository.create(
        str(run_dir),
        run_id="identity",
        input_path="paper.pdf",
        input_sha256="a" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile=None,
        challenge_mode=None,
        fixture_fingerprint="identity-attestation",
    )
    repo.replace_parse_payload(
        claims=[{"claim_id": "c1", "sentence": "Claim"}],
        references=[{
            "ref_id": "r1",
            "ref_number": 1,
            "raw_entry": "Smith. A cited study. 2020.",
            "title": "A cited study",
            "year": 2020,
            **(reference_overrides or {}),
        }],
        citations=[{"claim_id": "c1", "ref_id": "r1", "ref_number": 1}],
    )
    repo.store_source_text(
        source_text_id="source-1",
        ref_id="r1",
        identity_key="source:r1",
        tier="fulltext",
        origin="user",
        stored_path="sources/source.txt",
        sha256=hashlib.sha256(source_bytes).hexdigest(),
        char_count=len(source_text),
        mapping="user_manifest",
        match_signal="title",
        match_score=0.5,
        identity_status="unverified",
        identity_note="needs review",
        content_version="version_of_record",
        source_ref=source_ref,
        arxiv_version=arxiv_version,
        supplied_by="user",
        supplied_via="user_manifest",
    )
    resolve_result = {
        "ref_id": "r1",
        "status": "unverified",
        "reason": "inconclusive",
        "matched_title": "A cited study",
        "reference_status_tag": "unverified",
        "fabrication_risk": "low",
    }
    if with_title_alias:
        resolve_result.update(
            status="resolved",
            via="crossref+doi.org",
            resolved_identifier={
                "type": "doi", "value": "10.5555/identity.1",
                "validated_via": "crossref",
            },
            identifiers={
                "doi": "10.5555/identity.1", "pmid": "12345678",
            },
            matched_title_aliases=[{
                "title": "Eine zitierte Studie",
                "provider": "pubmed",
                "provider_record_id": "12345678",
                "identifier": {
                    "scheme": "doi", "value": "10.5555/identity.1",
                },
                "source_field": "VernacularTitle",
            }],
        )
    repo.upsert_resolve_result("r1", resolve_result)
    repo.create_source_identity_attestation(
        task_id=task_id,
        ref_id="r1",
        source_text_id="source-1",
        slot=slot,
        instructions="Attest this exact source identity or keep it unverified.",
    )
    target_sha256 = repo.get_task(task_id).task_payload["target_sha256"]
    return repo, source_path, target_sha256


def _answer(
    repo,
    target_sha256,
    *,
    task_id="identity-review",
    action="attest_identity",
    authority_id="local-unattested",
    producer_class="operator",
):
    answer_id = repo.submit_task_answer(
        task_id=task_id,
        actor_type="user",
        raw_payload={
            "action": action,
            "target_sha256": target_sha256,
            "reason": "I inspected this exact source and reference.",
        },
    )
    repo.append_task_answer_provenance({
        "answer_id": answer_id,
        "producer_class": producer_class,
        "producer_identity": "local-operator",
        "authenticated_uid": 1000,
        "ingress_kind": "controlled_metadata",
        "admitted_at": "2026-09-06T12:00:00+00:00",
        "file_count": 0,
        "authority_id": authority_id,
    }, [])
    return answer_id


def test_local_operator_attestation_applies_and_projects_provenance(tmp_path):
    repo, _source_path, target = _repo_with_attestation(tmp_path)
    try:
        answer_id = _answer(repo, target)
        repo.apply_source_identity_attestation("identity-review")

        decision = repo.source_identity_attestation_for("source-1")
        assert repo.get_task("identity-review").status == "applied"
        assert decision == {
            "task_id": "identity-review",
            "answer_id": answer_id,
            "ref_id": "r1",
            "source_text_id": "source-1",
            "action": "attest_identity",
            "target_sha256": target,
            "reason": "I inspected this exact source and reference.",
            "applied_at": decision["applied_at"],
            "submitted_at": decision["submitted_at"],
            "provenance": {
                "producer_class": "operator",
                "producer_identity": "local-operator",
                "authenticated_uid": 1000,
                "ingress_kind": "controlled_metadata",
                "authority_id": "local-unattested",
                "classification": "local_operator_unattested",
            },
        }
    finally:
        repo.close()


def test_authenticated_operator_is_projected_distinctly(tmp_path):
    repo, _source_path, target = _repo_with_attestation(tmp_path)
    try:
        _answer(repo, target, authority_id="authority-1")
        repo.apply_source_identity_attestation("identity-review")
        decision = repo.source_identity_attestation_for("source-1")
        assert decision["provenance"]["classification"] == (
            "authority_authenticated_operator"
        )
        assert decision["provenance"]["authority_id"] == "authority-1"
    finally:
        repo.close()


def test_attestation_application_requires_operator_provenance(tmp_path):
    repo, _source_path, target = _repo_with_attestation(tmp_path)
    try:
        repo.submit_task_answer(
            task_id="identity-review",
            actor_type="user",
            raw_payload={
                "action": "attest_identity",
                "target_sha256": target,
                "reason": "Unprovenanced answer.",
            },
        )
        with pytest.raises(ValueError, match="operator provenance"):
            repo.apply_source_identity_attestation("identity-review")
    finally:
        repo.close()


def test_attestation_submission_rejects_non_user_actor(tmp_path):
    repo, _source_path, target = _repo_with_attestation(tmp_path)
    try:
        with pytest.raises(ValueError, match="requires a user answer"):
            repo.submit_task_answer(
                task_id="identity-review",
                actor_type="agent",
                raw_payload={
                    "action": "attest_identity",
                    "target_sha256": target,
                    "reason": "Agent answer.",
                },
            )
    finally:
        repo.close()


@pytest.mark.parametrize("stale_kind", ["source_bytes", "resolve_snapshot"])
def test_attestation_application_rejects_changed_target(
    tmp_path, stale_kind,
):
    repo, source_path, target = _repo_with_attestation(tmp_path)
    try:
        _answer(repo, target)
        if stale_kind == "source_bytes":
            source_path.write_text("Changed source bytes.", encoding="utf-8")
        else:
            repo._conn.execute(
                "UPDATE resolve_results SET status='resolved' WHERE ref_id='r1'"
            )
        with pytest.raises(
            (RuntimeError, ValueError), match="(changed|mismatch|inconsistent)",
        ):
            repo.apply_source_identity_attestation("identity-review")
    finally:
        repo.close()


def test_attestation_target_hash_changes_when_only_title_alias_changes(tmp_path):
    repo, _source_path, target = _repo_with_attestation(
        tmp_path, with_title_alias=True,
    )
    try:
        payload = repo.get_task("identity-review").task_payload
        assert payload["resolve_identity"]["matched_title_aliases"] == [{
            "title": "Eine zitierte Studie",
            "provider": "pubmed",
            "provider_record_id": "12345678",
            "identifier": {
                "scheme": "doi", "value": "10.5555/identity.1",
            },
            "source_field": "VernacularTitle",
        }]
        assert payload["resolve_identity"]["identifiers"] == {
            "doi": "10.5555/identity.1", "pmid": "12345678",
        }
        assert payload["resolve_identity"]["resolve_result_identifier_rows"] == [
            {"ordinal": 0, "scheme": "doi", "value": "10.5555/identity.1"},
            {"ordinal": 1, "scheme": "pmid", "value": "12345678"},
        ]
        _answer(repo, target)
        repo._conn.execute(
            "UPDATE resolve_title_aliases SET title=? WHERE ref_id='r1' AND ordinal=0",
            ("Eine andere Studie",),
        )
        with pytest.raises(
            (RuntimeError, ValueError), match="(changed|stale|mismatch|inconsistent)",
        ):
            repo.apply_source_identity_attestation("identity-review")
    finally:
        repo.close()


@pytest.mark.parametrize(("candidate_version", "should_apply"), [(1, True), (2, False)])
def test_arxiv_revision_attestation_uses_source_row_without_changing_snapshot_schema(
    tmp_path, candidate_version, should_apply,
):
    arxiv_id = "2501.12345"
    versioned_source_ref = (
        f"https://arxiv.org/pdf/{arxiv_id}v{candidate_version}.pdf"
    )
    source_text = (
        f"arXiv:{arxiv_id}v{candidate_version}\nA cited study\nSmith\n"
        "Source text inspected by the operator."
    )
    repo, _source_path, target = _repo_with_attestation(
        tmp_path,
        reference_overrides={
            "raw_entry": f"Smith. A cited study. arXiv:{arxiv_id}v1.",
            "doi": f"10.48550/arXiv.{arxiv_id}v1",
            "source_type": "preprint",
        },
        source_text=source_text,
        source_ref=versioned_source_ref,
        arxiv_version={
            "arxiv_id": arxiv_id,
            "version": candidate_version,
            "versioned_url": f"https://arxiv.org/pdf/{arxiv_id}v{candidate_version}",
            "version_evidence": "versioned_source_url",
        },
    )
    try:
        task = repo.get_task("identity-review")
        assert "source_ref" not in task.task_payload["source_identity"]
        assert "arxiv_version" not in task.task_payload["source_identity"]
        _answer(repo, target)
        if should_apply:
            repo.apply_source_identity_attestation("identity-review")
            assert repo.get_task("identity-review").status == "applied"
        else:
            with pytest.raises(ValueError, match="hard-ineligible"):
                repo.apply_source_identity_attestation("identity-review")
            assert repo.get_task("identity-review").status == "answered"
            assert repo.source_identity_attestation_for("source-1") is None
    finally:
        repo.close()


def test_attestation_cannot_override_hard_identity_conflict(tmp_path):
    repo, _source_path, target = _repo_with_attestation(tmp_path)
    try:
        _answer(repo, target)
        repo._conn.execute(
            "UPDATE resolve_results SET status='identifier_mismatch' WHERE ref_id='r1'"
        )
        # Rebind the task to the now-current facts to prove the hard gate is
        # independent of stale-target rejection.
        from core.infra.db.task_storage import (
            _source_identity_attestation_sha,
            _source_identity_attestation_snapshot,
        )

        snapshot = _source_identity_attestation_snapshot(
            repo._conn, "r1", "source-1",
        )
        rebound = _source_identity_attestation_sha(snapshot)
        repo._conn.execute(
            "UPDATE task_source_identity_attestation_details "
            "SET target_sha256=? WHERE task_id='identity-review'",
            (rebound,),
        )
        repo._conn.execute(
            "UPDATE task_source_identity_attestation_answers "
            "SET target_sha256=? WHERE answer_id=(SELECT answer_id FROM "
            "task_answers WHERE task_id='identity-review')",
            (rebound,),
        )
        with pytest.raises(ValueError, match="hard-ineligible"):
            repo.apply_source_identity_attestation("identity-review")
    finally:
        repo.close()


def test_keep_unverified_is_applied_but_never_becomes_an_attestation(tmp_path):
    repo, _source_path, target = _repo_with_attestation(tmp_path)
    try:
        _answer(repo, target, action="keep_unverified")
        repo.apply_source_identity_attestation("identity-review")
        decision = repo.source_identity_attestation_for("source-1")
        assert decision["action"] == "keep_unverified"
        with pytest.raises(ValueError, match="awaiting application"):
            repo.apply_source_identity_attestation("identity-review")
    finally:
        repo.close()


def test_second_decision_for_the_same_source_is_rejected(tmp_path):
    repo, _source_path, target = _repo_with_attestation(tmp_path)
    try:
        _answer(repo, target)
        repo.apply_source_identity_attestation("identity-review")
        repo.create_source_identity_attestation(
            task_id="identity-review-2",
            ref_id="r1",
            source_text_id="source-1",
            instructions="Review again.",
        )
        second_target = repo.get_task("identity-review-2").task_payload[
            "target_sha256"
        ]
        _answer(repo, second_target, task_id="identity-review-2")
        with pytest.raises(ValueError, match="already applied"):
            repo.apply_source_identity_attestation("identity-review-2")
    finally:
        repo.close()
