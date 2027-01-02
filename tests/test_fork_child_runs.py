# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fork commands end to end through the real CLI (offline doubles only)."""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.app.runtime.child_run_options import refuse_rerun_without_keys
from core.infra.db import RunRepository
from core.verify.backends.mistral import ENV_MISTRAL_KEY
from tests._cli_lab import (
    ABSTRACT_1, Jury, Lab, MERGED_MANUSCRIPT, drug_outcome, drug_resolver,
)

_RESOLVE_SIDE_TABLES = (
    "resolve_bibliographic_integrity",
    "resolve_bibliographic_integrity_fields",
    "resolve_evidence_profiles",
)


def _count(lab: Lab, table: str, run_dir: str | None = None, where: str = "") -> int:
    return lab.sql(f"SELECT COUNT(*) AS n FROM {table} {where}", run_dir=run_dir)[0]["n"]


@pytest.fixture(scope="module")
def completed(tmp_path_factory) -> Lab:
    lab = Lab(tmp_path_factory.mktemp("completed"))
    lab.completed_parent()
    return lab


def test_completed_verify_fork_keeps_resolve_side_tables_and_fetch_conclusions(completed):
    child = completed.child("verify-child")
    asked = len(completed.jury.asked("explanation_evidence"))
    rc, output = completed.cli("--run", child, "--fork-completed-verify", completed.run_dir, "--proceed")
    assert rc == 0, output[-2000:]
    assert completed.run_row(child) == {"phase": "done", "status": "completed"}
    # The child judges every pair again instead of keeping the parent's verdicts.
    assert len(completed.jury.asked("explanation_evidence")) == asked + 2
    assert completed.verdicts(child) == {
        ("Pembrolizumab", "Gandhi"): "supports", ("Osimertinib", "Soria"): "supports"}
    for table in _RESOLVE_SIDE_TABLES:
        assert _count(completed, table) > 0
        assert _count(completed, table, child) == _count(completed, table), table
    fetch_auto = "SELECT unit_id, payload_json FROM integrity_unit_completions WHERE unit_group='fetch_auto' ORDER BY unit_id"
    assert completed.sql(fetch_auto)
    assert completed.sql(fetch_auto, run_dir=child) == completed.sql(fetch_auto)
    other_groups = "WHERE unit_group<>'fetch_auto'"
    assert _count(completed, "integrity_unit_completions", child, other_groups) == 0


def test_frozen_fork_refuses_a_references_only_parent(tmp_path):
    lab = Lab(tmp_path)
    rc, output = lab.start("--references-only")
    assert rc == 0, output[-2000:]
    child = lab.child("frozen-child")
    rc, output = lab.cli("--run", child, "--fork-frozen-fetch-verify", lab.run_dir, "--proceed")
    assert rc == 2
    assert "never completed Fetch" in output
    assert not os.path.exists(child)


@pytest.mark.parametrize("flag, extra, refused", [
    ("--fork-completed-verify", ("--style", "apa7"), "--style"),
    ("--fork-completed-verify", ("--references-only",), "--references-only"),
    ("--fork-completed-verify", ("--no-fetch",), "--no-fetch"),
    ("--fork-completed-verify", ("--accuracy", "maximum"), "--accuracy"),
    ("--fork-frozen-fetch-verify", ("--mailto", "someone@example.org"), "--mailto"),
    ("--fork-completed-verify", ("--manual-review",), "--manual-review"),
    ("--fork-completed-verify", ("--manual-review-ref-number", "1"), "--manual-review-ref-number"),
    ("--fork-completed-verify", ("--verify-table-citations",), "--verify-table-citations"),
    ("--fork-reference-only-fetch", ("--model", "other-model"), "--model"),
    # Given at its default value, an option is still given.
    ("--fork-completed-verify", ("--max-retries", "2"), "--max-retries"),
])
def test_fork_policy_options_are_refused_before_the_child_exists(completed, flag, extra, refused):
    child = completed.child(f"refused-{refused.strip('-')}-{flag.strip('-')}")
    rc, output = completed.cli("--run", child, flag, completed.run_dir, *extra, "--proceed")
    assert rc == 2
    assert refused in output.split("cannot be combined with", 1)[1].splitlines()[0].strip().split(", ")
    assert not os.path.exists(child)


@pytest.mark.parametrize("extra, refused", [
    (("--references-only",), "--references-only"),
    (("--accur", "maximum"), "--accuracy"),
    (("--no-fe",), "--no-fetch"),
    (("--autonomous",), "--autonomous"),
    # Given at its default value, an option is still given.
    (("--max-retries", "2"), "--max-retries"),
])
def test_remediation_accepts_only_its_documented_options(completed, extra, refused):
    child = completed.child(f"remediation-{refused.strip('-')}")
    rc, output = completed.cli("--remediate-completed", completed.run_dir, "--run", child, *extra)
    assert rc == 2
    assert f"refused: {refused}" in output
    assert not os.path.exists(child)


def test_fork_that_exits_inside_child_creation_removes_the_child(completed):
    child = completed.child("bad-config-child")
    completed.environ["CITATION_VERIFIER_CONTEXT_PROFILE"] = "huge"
    try:
        rc, output = completed.cli("--run", child, "--fork-completed-verify", completed.run_dir, "--proceed")
    finally:
        completed.environ.pop("CITATION_VERIFIER_CONTEXT_PROFILE")
    assert rc == 2, output[-2000:]
    assert not os.path.exists(child)
    rc, output = completed.cli("--run", child, "--fork-completed-verify", completed.run_dir, "--proceed")
    assert rc == 0, output[-2000:]


def test_fork_refused_by_a_bare_exit_code_explains_itself(completed):
    from unittest import mock

    from core.app import run as driver

    child = completed.child("bare-exit-child")
    with mock.patch.object(driver, "_fork_completed_verify", side_effect=SystemExit(3)):
        rc, output = completed.cli("--run", child, "--fork-completed-verify", completed.run_dir, "--proceed")
    assert rc == 2, output[-2000:]
    assert "the child run could not be created" in output, output[-2000:]
    assert "error: 3" not in output


def test_reference_only_fetch_fork_of_a_parent_that_ran_fetch_reaches_fetch_tasks(tmp_path):
    lab = Lab(tmp_path)
    rc, output = lab.start()
    assert rc == 10, output[-2000:]
    rc, output = lab.resume("--references-only")
    assert rc == 0, output[-2000:]
    assert _count(lab, "fetch_candidate_plans") > 0
    child = lab.child("fetch-child")
    rc, output = lab.cli("--run", child, "--fork-reference-only-fetch", lab.run_dir, "--proceed")
    assert rc == 10, output[-2000:]
    assert lab.run_row(child) == {"phase": "fetch", "status": "paused"}
    assert lab.sql("SELECT status FROM tasks WHERE slot='fetch'", run_dir=child)
    lab.tasks("skip-fetch", "--run", child)
    rc, output = lab.resume(run_dir=child)
    assert rc == 0, output[-2000:]
    assert lab.run_row(child) == {"phase": "done", "status": "completed"}


def _fetch_task_id(lab: Lab, ref_number: int, run_dir: str | None = None) -> str:
    return next(row["task_id"] for row in lab.sql(
        "SELECT t.task_id FROM tasks t JOIN reference_entries r ON r.ref_id=t.ref_id "
        "WHERE t.slot='fetch' AND t.task_kind='fetch' AND r.ref_number=?", (ref_number,),
        run_dir=run_dir))


def _supplied_source(tmp_path: Path) -> Path:
    supplied = tmp_path / "supplied.txt"
    supplied.write_text(
        "Pembrolizumab plus Chemotherapy in Metastatic Non-Small-Cell Lung Cancer. Gandhi L, "
        "Rodriguez-Abreu D, Gadgeel S. N Engl J Med 2018;378:2078-2092. doi:10.1056/NEJMoa1801005. "
        + ABSTRACT_1 + " " + " ".join(["The trial enrolled patients with metastatic disease."] * 40),
        encoding="utf-8",
    )
    return supplied


def test_reference_only_fetch_fork_carries_the_parents_fetch_answers(tmp_path):
    lab = Lab(tmp_path)
    rc, output = lab.start()
    assert rc == 10, output[-2000:]
    rc, output = lab.tasks("answer-fetch", "--run", lab.run_dir, "--task", _fetch_task_id(lab, 2),
                           "--not-found")
    assert rc == 0, output[-2000:]
    rc, output = lab.resume()
    assert rc == 10, output[-2000:]
    rc, output = lab.tasks("answer-fetch", "--run", lab.run_dir, "--task", _fetch_task_id(lab, 1),
                           "--guided-fetch", "--file-path", _supplied_source(tmp_path))
    assert rc == 0, output[-2000:]
    rc, output = lab.resume("--references-only")
    assert rc == 0, output[-2000:]
    statuses = "SELECT task_id, status FROM tasks WHERE slot='fetch' AND task_kind='fetch' ORDER BY task_id"
    assert sorted(row["status"] for row in lab.sql(statuses)) == ["answered", "applied"]
    parent_answers = lab.sql("SELECT answer_id, task_id FROM task_answers ORDER BY answer_id")

    child = lab.child("fetch-child")
    rc, output = lab.cli("--run", child, "--fork-reference-only-fetch", lab.run_dir, "--proceed")
    assert rc == 0, output[-2000:]
    assert lab.run_row(child) == {"phase": "done", "status": "completed"}
    # No operator decision was asked again: the parent's answers were applied.
    assert lab.sql("SELECT answer_id, task_id FROM task_answers ORDER BY answer_id",
                   run_dir=child) == parent_answers
    assert [row["status"] for row in lab.sql(statuses, run_dir=child)] == ["applied", "applied"]
    file_answer = lab.sql(
        "SELECT f.answer_id, f.source_value FROM task_fetch_answers f WHERE f.source_kind='file_path'",
        run_dir=child)
    assert len(file_answer) == 1
    assert os.path.realpath(file_answer[0]["source_value"]).startswith(os.path.realpath(child))
    assert lab.sql("SELECT COUNT(*) AS n FROM source_texts WHERE supplied_via=?",
                   ("controlled_task_answer:" + file_answer[0]["answer_id"],), run_dir=child)[0]["n"] == 1


def test_operator_supplied_source_crosses_a_verify_fork_with_its_answer(tmp_path):
    from core.report.io import load_run_projection

    lab = Lab(tmp_path)
    rc, output = lab.start()
    assert rc == 10, output[-2000:]
    task_id = next(row["task_id"] for row in lab.sql(
        "SELECT t.task_id FROM tasks t JOIN reference_entries r ON r.ref_id=t.ref_id "
        "WHERE t.slot='fetch' AND r.ref_number=1"))
    supplied = tmp_path / "supplied.txt"
    supplied.write_text(
        "Pembrolizumab plus Chemotherapy in Metastatic Non-Small-Cell Lung Cancer. Gandhi L, "
        "Rodriguez-Abreu D, Gadgeel S. N Engl J Med 2018;378:2078-2092. doi:10.1056/NEJMoa1801005. "
        + ABSTRACT_1 + " " + " ".join(["The trial enrolled patients with metastatic disease."] * 40),
        encoding="utf-8",
    )
    rc, output = lab.tasks("answer-fetch", "--run", lab.run_dir, "--task", task_id,
                           "--guided-fetch", "--text-file", supplied)
    assert rc == 0, output[-2000:]
    lab.tasks("skip-fetch", "--run", lab.run_dir)
    rc, output = lab.resume()
    assert rc == 0, output[-2000:]
    answer_query = (
        "SELECT a.answer_id, f.guided_fetch, f.identity_attested, f.disposition "
        "FROM task_answers a JOIN task_fetch_answers f ON f.answer_id=a.answer_id "
        "JOIN source_texts s ON s.supplied_via='controlled_task_answer:' || a.answer_id")
    parent_answers = lab.sql(answer_query)
    assert parent_answers and parent_answers[0]["identity_attested"] == 1

    child = lab.child("verify-child")
    rc, output = lab.cli("--run", child, "--fork-completed-verify", lab.run_dir, "--proceed")
    assert rc == 0, output[-2000:]
    assert lab.sql(answer_query, run_dir=child) == parent_answers
    provenance = "SELECT answer_id, producer_class, authority_id FROM task_answer_provenance"
    child_provenance = lab.sql(provenance, run_dir=child)
    assert child_provenance
    assert all(row in lab.sql(provenance) for row in child_provenance)
    # Only the answer that admitted a copied source crosses: no skip-fetch record.
    assert _count(lab, "task_answers", child) == len(parent_answers)
    parent_remediation = load_run_projection(lab.run_dir)["remediation"]
    assert parent_remediation
    assert load_run_projection(child)["remediation"] == parent_remediation


def test_source_correction_fork_of_a_fetched_parent_continues_in_fetch(tmp_path):
    lab = Lab(tmp_path, manuscript=MERGED_MANUSCRIPT, resolver=drug_resolver, jury=Jury(drug_outcome))
    lab.completed_parent()
    assert lab.verdicts() == {
        ("Pembrolizumab", "Gandhi"): "supports",
        ("Osimertinib", "Gandhi"): "off_topic",
        ("Durvalumab", "Antonia"): "supports",
    }
    target, request = lab.split_request()
    child = lab.child("corrected")
    rc, output = lab.correct_completed(child, target, request)
    assert rc == 10, output[-3000:]
    assert lab.sql("SELECT status, error FROM source_correction_requests", run_dir=child) == [
        {"status": "applied", "error": None}]
    untouched = lab.sql("SELECT ref_id FROM reference_entries WHERE ref_number=2")[0]["ref_id"]
    assert _count(lab, "fetch_attempts", child, f"WHERE ref_id='{untouched}'") == _count(
        lab, "fetch_attempts", where=f"WHERE ref_id='{untouched}'")
    for table in _RESOLVE_SIDE_TABLES:
        where = f"WHERE ref_id='{untouched}'"
        assert _count(lab, table, child, where) == _count(lab, table, where=where), table
    lab.tasks("skip-fetch", "--run", child)
    rc, output = lab.resume(run_dir=child)
    assert rc == 0, output[-3000:]
    assert lab.run_row(child) == {"phase": "done", "status": "completed"}
    # Each claim is judged against its own half of the split source.
    assert lab.verdicts(child) == {
        ("Pembrolizumab", "Gandhi"): "supports",
        ("Osimertinib", "Soria"): "supports",
        ("Durvalumab", "Antonia"): "supports",
    }


def test_remediation_identity_correction_reaches_the_fetch_pause(completed):
    from core.infra.db import RunRepository

    corrected_title = (
        "Pembrolizumab plus Chemotherapy in Metastatic Non-Small-Cell Lung Cancer (KEYNOTE-189)"
    )
    child = completed.child("identity-remediation")
    rc, output = completed.cli("--remediate-completed", completed.run_dir, "--run", child,
                               "--manual-review-ref-number", "1")
    assert rc == 10, output[-2000:]
    repo = RunRepository.open_readonly(child)
    try:
        task = next(t for t in repo.list_tasks() if t.task_kind == "manual_parse_review")
        target = repo.task_view(task.task_id)["target_sha256"]
    finally:
        repo.close()
    rc, output = completed.tasks("answer-review", "--run", child, "--task", task.task_id,
                                 "--target-sha256", target, "--reason", "identity fix",
                                 "--action", "correct-identity", "--title", corrected_title,
                                 "--doi", "10.1056/NEJMoa1801005")
    assert rc == 0, output[-2000:]
    rc, output = completed.resume(run_dir=child)
    assert rc == 10, output[-2000:]
    assert completed.run_row(child) == {"phase": "fetch", "status": "paused"}
    repo = RunRepository.open_readonly(child)
    try:
        fetch_titles = [
            repo.task_view(t.task_id)["reference"]["title"] for t in repo.list_tasks()
            if t.task_kind == "fetch" and repo.task_view(t.task_id)["ref_number"] == 1
        ]
    finally:
        repo.close()
    assert fetch_titles == [corrected_title]
    # A second resume replays the same stored task instead of failing on it.
    rc, output = completed.resume(run_dir=child)
    assert rc == 10, output[-2000:]


@pytest.mark.parametrize("flag", ["--fork-completed-verify", "--fork-reference-only-fetch"])
def test_verify_again_without_the_web_search_key_creates_no_child(tmp_path, flag):
    lab = Lab(tmp_path, env={"TAVILY_API_KEY": "scripted-key", "MOJEEK_API_KEY": ""})
    extra = ("--references-only",) if flag == "--fork-reference-only-fetch" else ()
    lab.completed_parent("--accuracy", "standard_web", *extra)
    lab.environ["TAVILY_API_KEY"] = ""
    child = lab.child("no-web-key")
    rc, output = lab.cli("--run", child, flag, lab.run_dir, "--proceed")
    assert rc == 2
    assert "Tavily or Mojeek" in output
    assert not os.path.exists(child)


@pytest.mark.parametrize("stored", [False, True])
def test_verify_again_without_the_backend_key_creates_no_child(completed, monkeypatch, stored):
    """The backend may also be the one the parent keeps, when the environment names none."""
    child = completed.child("no-backend-key")
    saved = dict(completed.environ)
    completed.environ.update(
        CITATION_VERIFIER_VERIFY_BACKENDS="" if stored else "mistral", **{ENV_MISTRAL_KEY: ""})
    if stored:
        read = RunRepository.get_run_setting
        monkeypatch.setattr(RunRepository, "get_run_setting", lambda repo, key, *default: (
            "mistral" if key == "verify_backends" else read(repo, key, *default)))
    try:
        rc, output = completed.cli(
            "--run", child, "--fork-completed-verify", completed.run_dir, "--proceed")
    finally:
        completed.environ.clear()
        completed.environ.update(saved)
    assert rc == f"invalid Verify configuration: {ENV_MISTRAL_KEY} must be non-empty unique CSV"
    assert not os.path.exists(child)


@pytest.mark.parametrize("missing", ["pair states", "settings"])
def test_verify_again_of_a_parent_that_judged_nothing_asks_for_no_backend_key(
    monkeypatch, completed, missing,
):
    """The web step alone also freezes the settings, and a pair closed for want of the
    full text has a state: neither child needs a key."""
    if missing == "pair states":
        monkeypatch.setattr(RunRepository, "current_verification_pair_states", lambda _repo: [])
    else:
        read = RunRepository.get_run_setting
        monkeypatch.setattr(RunRepository, "get_run_setting", lambda repo, key, *default: (
            None if key == "verify_claim_evidence_config" else read(repo, key, *default)))
    monkeypatch.setenv("CITATION_VERIFIER_VERIFY_BACKENDS", "mistral")
    monkeypatch.setenv(ENV_MISTRAL_KEY, "")
    refuse_rerun_without_keys(SimpleNamespace(
        fork_completed_verify=completed.run_dir, fork_reference_only_fetch=None))
