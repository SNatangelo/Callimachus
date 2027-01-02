# tests/test_cache_maintenance.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.app.cache_maintenance import clear_temporary_copies, deactivate_reusable_texts
from core.fetch.storage import content_store
from core.infra.db import RunRepository
from core.infra.integrity import IntegrityGateError


REF = {
    "id": "ref-1",
    "ref_number": 1,
    "raw_entry": "Smith J. Example article. Journal. 2020.",
    "title": "Example article",
    "doi": "10.1000/example",
    "pmid": None,
    "isbn": None,
    "url": None,
    "year": 2020,
    "ay_surname": "smith",
    "ay_year": 2020,
}


def _run(tmp_path: Path) -> str:
    run_dir = tmp_path / "runs" / "run-1"
    repo = RunRepository.create(
        str(run_dir),
        run_id="run-1",
        input_path="paper.pdf",
        input_sha256="a" * 64,
        accuracy="standard",
        style=None,
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint="fixture",
    )
    repo.replace_parse_payload(claims=[], references=[dict(REF)], citations=[])
    repo.close()
    return str(run_dir)


class _Gate:
    def __init__(self) -> None:
        self.calls = []

    def begin_pipeline_transition(self, run_dir, **kwargs):
        self.calls.append(("begin", run_dir, kwargs))
        return "lease"

    def commit_pipeline_transition(self, run_dir, lease):
        self.calls.append(("commit", run_dir, lease))

    def abort_pipeline_transition(self, run_dir, lease, *, reason):
        self.calls.append(("abort", run_dir, lease, reason))


class _CommitFailureGate(_Gate):
    def commit_pipeline_transition(self, run_dir, lease):
        self.calls.append(("commit", run_dir, lease))
        raise IntegrityGateError("checkpoint failed")


def test_selected_cache_removal_disables_reuse_but_preserves_cached_bytes(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    run_dir = _run(tmp_path)
    stored = content_store.record_parsed_text(
        run_dir, dict(REF), "abstract", "crossref", "An abstract."
    )
    assert stored is not None
    stored_path = Path(stored["stored_path"])
    gate = _Gate()

    result = deactivate_reusable_texts(
        run_dir,
        [stored["parsed_text_id"]],
        gate_factory=lambda _run: gate,
    )

    assert result["deactivated"] == 1
    assert result["files_deleted"] == 0
    assert result["user_originals_preserved"] is True
    assert stored_path.is_file()
    assert content_store.find_reusable_parsed_text(
        run_dir, dict(REF), tiers=("abstract",)
    ) is None
    from core.app.desktop import load_cache_inventory
    catalogue = load_cache_inventory(run_dir)["items"]
    assert len(catalogue) == 1 and catalogue[0]["availability"] == "none"
    assert not any(text["reusable"] for text in catalogue[0]["contents"])
    assert [call[0] for call in gate.calls] == ["begin", "commit"]


@pytest.mark.skipif(os.name != "posix", reason="integrity authority requires POSIX")
@pytest.mark.parametrize("same_store", [True, False], ids=["bound-store", "wrong-store"])
def test_library_mutation_requires_the_authoritys_actual_store(tmp_path, monkeypatch, same_store):
    from core.app.cache_maintenance import mutate_library
    from core.infra.integrity import FileAuthority, RunIntegrityGate
    from tests.infra.integrity.test_gate import _DirectClient, owner_gone

    run_dir = _run(tmp_path / "protected")
    protected_env = {"CITATION_VERIFIER_STATE_DIR": str(tmp_path / "protected-state")}
    selected_env = {
        "CITATION_VERIFIER_STATE_DIR": (
            protected_env["CITATION_VERIFIER_STATE_DIR"]
            if same_store else str(tmp_path / "different-state")
        ),
        "CITATION_VERIFIER_INTEGRITY_SOCKET": str(tmp_path / "authority.sock"),
    }
    content_store.record_parsed_text(
        run_dir, dict(REF), "abstract", "crossref", "Existing abstract.",
        environ=protected_env,
    )
    if not same_store:
        content_store.record_parsed_text(
            run_dir, dict(REF), "abstract", "crossref", "Other Library abstract.",
            environ=selected_env,
        )
    authority_root = tmp_path / "authority"
    authority_root.mkdir()
    key_file = authority_root / "key"
    key_file.write_text("k" * 64, encoding="ascii")
    key_file.chmod(0o600)
    gate = RunIntegrityGate(_DirectClient(FileAuthority(
        authority_root=str(authority_root), key_file=str(key_file),
        protected_root=str(tmp_path / "protected"),
        content_store_root=content_store.storage_root(run_dir, protected_env),
        authority_id="test-authority", enforce_permissions=False,
        owner_liveness=owner_gone,
    )))
    gate.client.enroll_content_store()
    gate.enroll(run_dir)
    monkeypatch.setattr(RunIntegrityGate, "from_environment", classmethod(lambda cls, values=None: gate))
    # This direct authority adapter exercises destination binding, not process attestation.
    monkeypatch.setattr(RunIntegrityGate, "activate_worker", lambda self, path: None)
    added = {
        "id": "ref-2", "doi": "10.1000/new-library-paper", "title": "New Library paper",
        "raw_entry": "Other T. New Library paper. 2025.",
        "year": 2025, "ay_surname": "other", "ay_year": 2025,
    }

    def save():
        return content_store.record_parsed_text(
            run_dir, added, "abstract", "crossref", "Newly saved abstract.",
            environ=selected_env,
        )

    if same_store:
        assert mutate_library(run_dir, save, environ=selected_env) is not None
        assert content_store.find_reusable_parsed_text(
            run_dir, added, tiers=("abstract",), environ=selected_env,
        ) is not None
    else:
        with pytest.raises(IntegrityGateError, match="does not protect the selected Library"):
            mutate_library(run_dir, save, environ=selected_env)
        assert content_store.find_reusable_parsed_text(
            run_dir, added, tiers=("abstract",), environ=selected_env,
        ) is None
    assert gate.preflight(run_dir)["status"] == "clean"
    assert gate.preflight_content_store(run_dir)["status"] == "clean"


def test_cache_removal_rejects_an_active_run(tmp_path, monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    run_dir = _run(tmp_path)
    repo = RunRepository.open(run_dir)
    try:
        repo.start_session(pid=123, host="test")
    finally:
        repo.close()

    with pytest.raises(RuntimeError, match="while the selected run is active"):
        deactivate_reusable_texts(run_dir, [])


def test_checkpoint_failure_after_mutation_is_left_for_authority_recovery(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    run_dir = _run(tmp_path)
    stored = content_store.record_parsed_text(
        run_dir, dict(REF), "abstract", "crossref", "An abstract."
    )
    gate = _CommitFailureGate()

    with pytest.raises(IntegrityGateError, match="checkpoint failed"):
        deactivate_reusable_texts(
            run_dir,
            [stored["parsed_text_id"]],
            gate_factory=lambda _run: gate,
        )

    # The abort certifies nothing: the authority only stops counting this
    # application, which stays open, as the holder of the Library.
    assert [call[0] for call in gate.calls] == ["begin", "commit", "abort"]


@pytest.mark.skipif(os.name != "posix", reason="integrity authority requires POSIX")
def test_authority_recovery_restores_cache_after_paired_checkpoint_failure(
    tmp_path, monkeypatch
):
    from core.infra.integrity import (
        AuthorityUnavailable,
        FileAuthority,
        RunIntegrityGate,
    )
    from tests.infra.integrity.test_gate import _DirectClient, owner_gone

    protected_root = tmp_path / "protected"
    authority_root = tmp_path / "authority"
    protected_root.mkdir()
    authority_root.mkdir()
    run_dir = _run(protected_root)
    stored = content_store.record_parsed_text(
        run_dir, dict(REF), "abstract", "crossref", "An abstract."
    )
    original = tmp_path / "user-original.pdf"
    original.write_bytes(b"user original bytes")
    archived = content_store.archive_user_original(
        run_dir,
        str(original),
        ref=dict(REF),
        supplied_via="test",
        move=False,
    )
    assert stored is not None
    assert archived is not None

    key_file = authority_root / "key"
    key_file.write_text("k" * 64, encoding="ascii")
    os.chmod(key_file, 0o600)
    authority = FileAuthority(
        authority_root=str(authority_root),
        key_file=str(key_file),
        protected_root=str(protected_root),
        content_store_root=content_store.storage_root(run_dir),
        authority_id="test-authority",
        enforce_permissions=False,
        owner_liveness=owner_gone,
    )
    gate = RunIntegrityGate(_DirectClient(authority))
    gate.client.enroll_content_store()
    gate.enroll(run_dir)
    gate.preflight(run_dir)
    gate.preflight_content_store(run_dir)
    stored_path = Path(stored["stored_path"])
    archived_path = Path(archived["stored_path"])
    stored_bytes = stored_path.read_bytes()
    archived_bytes = archived_path.read_bytes()

    def fail_store_checkpoint(_run_dir, _lease_id):
        raise AuthorityUnavailable("forced store checkpoint failure")

    monkeypatch.setattr(
        gate.client, "commit_content_store_transition", fail_store_checkpoint
    )
    with pytest.raises(IntegrityGateError, match="content store integrity transition"):
        deactivate_reusable_texts(
            run_dir,
            [stored["parsed_text_id"]],
            gate_factory=lambda _run: gate,
        )
    assert content_store.find_reusable_parsed_text(
        run_dir, dict(REF), tiers=("abstract",)
    ) is None
    assert stored_path.read_bytes() == stored_bytes
    assert archived_path.read_bytes() == archived_bytes

    recovered = gate.recover_pipeline_transition(run_dir)

    assert recovered["status"] == "recovered"
    assert gate.preflight(run_dir)["status"] == "clean"
    assert gate.preflight_content_store(run_dir)["status"] == "clean"
    assert stored_path.read_bytes() == stored_bytes
    assert archived_path.read_bytes() == archived_bytes
    assert content_store.find_reusable_parsed_text(
        run_dir, dict(REF), tiers=("abstract",)
    ) is not None


def test_cache_removal_uses_the_effective_environment_mapping(tmp_path, monkeypatch):
    monkeypatch.delenv("CITATION_VERIFIER_STATE_DIR", raising=False)
    state = tmp_path / "dotenv-state"
    environ = {"CITATION_VERIFIER_STATE_DIR": str(state)}
    run_dir = _run(tmp_path)
    stored = content_store.record_parsed_text(
        run_dir,
        dict(REF),
        "abstract",
        "crossref",
        "An abstract.",
    )
    # Move the fixture into the store selected by the explicit environment,
    # mirroring a STATE_DIR configured only in the desktop's .env file.
    default_store = Path(content_store.storage_root(run_dir))
    configured_store = Path(content_store.storage_root(run_dir, environ))
    configured_store.parent.mkdir(parents=True, exist_ok=True)
    default_store.rename(configured_store)

    result = deactivate_reusable_texts(
        run_dir,
        [stored["parsed_text_id"]],
        environ=environ,
        gate_factory=lambda _run: _Gate(),
    )

    assert result["deactivated"] == 1
    from core.app.desktop import load_cache_inventory
    catalogue = load_cache_inventory(run_dir, environ=environ)["items"]
    assert len(catalogue) == 1 and catalogue[0]["availability"] == "none"
    assert not any(text["reusable"] for text in catalogue[0]["contents"])


def _temporary_copies(run_dir: str) -> tuple[Path, list[Path]]:
    """Fill the shared folder; return it with the files that must survive."""
    storage = Path(content_store.storage_root(run_dir))
    folder = storage / "external_cache"
    texts = folder / "pdf-extractions" / ("k" * 64)
    texts.mkdir(parents=True)
    (texts / f"{'a' * 64}-{'b' * 64}.json").write_bytes(b"x" * 100)
    (folder / "resolve_answers.sqlite").write_bytes(b"x" * 10)
    (folder / "resolve_answers.sqlite-wal").write_bytes(b"x" * 5)
    kept = [
        folder / "retraction_watch.csv",
        storage / "host_backoff.sqlite",
        storage / content_store.PARSED_CACHE_SUBDIR / "text.md",
        Path(run_dir) / ".fetch-response-cache" / "response.json",
    ]
    for path in kept:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"kept")
    return folder, kept


def test_clearing_temporary_copies_leaves_library_and_runs_alone(tmp_path):
    run_dir = _run(tmp_path)
    folder, kept = _temporary_copies(run_dir)

    assert clear_temporary_copies(run_dir) == 115
    assert [path.name for path in folder.iterdir()] == ["retraction_watch.csv"]
    assert all(path.read_bytes() == b"kept" for path in kept)
    assert clear_temporary_copies(run_dir) == 0


def test_clearing_temporary_copies_never_touches_a_benchmark_folder(tmp_path, monkeypatch):
    run_dir = _run(tmp_path)
    fixed = tmp_path / "benchmark" / "resolve_answers.sqlite"
    fixed.parent.mkdir()
    fixed.write_bytes(b"kept")
    monkeypatch.setenv("CITATION_VERIFIER_RESOLVE_ANSWER_CACHE_DIR", str(fixed.parent))

    assert clear_temporary_copies(run_dir) == 0
    assert fixed.read_bytes() == b"kept"


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to delete an open file")
def test_answers_in_use_stop_the_clearing_before_anything_is_deleted(tmp_path):
    run_dir = _run(tmp_path)
    folder, _kept = _temporary_copies(run_dir)

    with open(folder / "resolve_answers.sqlite", "rb"), pytest.raises(PermissionError):
        clear_temporary_copies(run_dir)
    assert len(list((folder / "pdf-extractions").rglob("*.json"))) == 1
    assert (folder / "resolve_answers.sqlite-wal").is_file()
