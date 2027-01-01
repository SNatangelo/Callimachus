# tests/test_source_materialization.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression tests for crash-safe source text materialization."""
from tests._bootstrap import *  # noqa: F401,F403

import hashlib
import ntpath
from types import SimpleNamespace
from unittest import mock

import pytest

from core.infra.db import RunRepository
from core.infra.db import repository as db_repository
from core.infra.db.fetch.source_text_store import dropped_source_texts
from core.resolve import sources


REF = {
    "id": "ref-materialization", "ref_number": 1,
    "raw_entry": "Materialization source.", "title": "Materialization source",
}


def _repo(run):
    repo = RunRepository.create(
        run, run_id="materialization-run", input_path="input", input_sha256="sha",
        accuracy="standard", style=None, model_id=None, http_profile="default",
        challenge_mode="off", fixture_fingerprint="fixture",
    )
    return repo


def _pending_store(run, text="body", *, flags=None):
    with mock.patch.object(sources, "_after_materialization_replace", side_effect=RuntimeError("stop")):
        with pytest.raises(RuntimeError, match="stop"):
            sources.store_text(run, REF, "abstract", "crossref", text, source_ref="doi:10/x", extraction_flags=flags, library_ref=REF)


@pytest.mark.parametrize(
    ("run_dir", "real_target", "escapes"),
    [
        (r"C:\runs\materialization-run", r"\\?\C:\runs\materialization-run\sources\parsed\article.txt", False),
        (r"\\server\share\materialization-run", r"\\?\UNC\server\share\materialization-run\sources\parsed\article.txt", False),
        (r"C:\runs\materialization-run", r"C:\outside\article.txt", True),
        (r"C:\runs\materialization-run", r"\\?\C:\outside\article.txt", True),
    ],
)
def test_materialization_path_handles_equivalent_windows_spelling_and_contains_targets(
    tmp_path, monkeypatch, run_dir, real_target, escapes,
):
    repo = _repo(str(tmp_path))

    class WindowsPaths:
        join = staticmethod(ntpath.join)
        commonpath = staticmethod(ntpath.commonpath)
        normcase = staticmethod(ntpath.normcase)
        normpath = staticmethod(ntpath.normpath)

        @staticmethod
        def realpath(path):
            return run_dir if path == run_dir else real_target

    monkeypatch.setattr(db_repository, "os", SimpleNamespace(name="nt", path=WindowsPaths))
    monkeypatch.setattr(repo, "_run_dir", run_dir)
    try:
        stored_path = "sources/parsed/article.txt"
        if escapes:
            with pytest.raises(RuntimeError, match="escapes run directory"):
                repo._materialization_path(stored_path)
        else:
            assert repo._materialization_path(stored_path) == (stored_path, real_target)
    finally:
        repo.close()


def test_reconcile_registers_exact_prepared_intent_after_publish_failure(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    _pending_store(run, "body", flags=["fragmented_lines"])

    repo = RunRepository.open(run)
    try:
        assert repo.list_source_texts() == []
        assert repo._conn.execute("SELECT COUNT(*) FROM source_text_materialization_intents").fetchone()[0] == 1
        assert repo._conn.execute("SELECT COUNT(*) FROM source_text_materialization_outcomes").fetchone()[0] == 0
    finally:
        repo.close()

    assert sources.reconcile_materialized_texts(run) == 1
    repo = RunRepository.open(run)
    try:
        row = repo.list_source_texts()[0]
        assert (row.origin, row.source_ref, row.sha256, row.char_count, row.extraction_flags) == (
            "crossref", "doi:10/x", hashlib.sha256(b"body").hexdigest(), 4, ["fragmented_lines"]
        )
        assert repo._conn.execute("SELECT outcome FROM source_text_materialization_outcomes").fetchone()[0] == "registered"
    finally:
        repo.close()


def test_tampered_or_filename_only_asset_never_becomes_source_text(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    _pending_store(run, "body")
    path = tmp_path / "sources" / "parsed" / "1_abstract_crossref.txt"
    path.write_text("tampered", encoding="utf-8")
    assert sources.reconcile_materialized_texts(run) == 1

    orphan = tmp_path / "sources" / "parsed" / "99_fulltext_user.txt"
    orphan.write_text("unprovenanced", encoding="utf-8")
    assert sources.reconcile_materialized_texts(run) == 0
    repo = RunRepository.open(run)
    try:
        assert repo.list_source_texts() == []
        assert not repo.source_text_exists(REF["id"], tier="fulltext")
        assert repo._conn.execute("SELECT outcome FROM source_text_materialization_outcomes").fetchone()[0] == "file_hash_mismatch"
    finally:
        repo.close()


def test_missing_asset_is_terminal_and_never_registers_source_text(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    _pending_store(run, "body")
    (tmp_path / "sources" / "parsed" / "1_abstract_crossref.txt").unlink()
    assert sources.reconcile_materialized_texts(run) == 1
    repo = RunRepository.open(run)
    try:
        assert repo.list_source_texts() == []
        assert repo._conn.execute(
            "SELECT outcome FROM source_text_materialization_outcomes"
        ).fetchone()[0] == "file_missing"
    finally:
        repo.close()


def test_arxiv_document_version_survives_materialization_and_manifest_roundtrip(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    lines = ["JudgeSense title"] * 10
    lines.append("Abstract")
    lines.extend(["Abstract text"] * 14)
    lines.append("1 Introduction")
    lines.extend(["First-page body text"] * 16)
    lines.append("arXiv:2604.23478v3  [cs.CL]  18 Sep 2026")
    lines.extend(["Body continues."] * 8)
    lines.extend(["References", "arXiv:2604.23478v1 [cs.CL] 1 Jan 2025"])
    text = "\n".join(lines)
    expected = {
        "arxiv_id": "2604.23478",
        "version": 3,
        "version_date": "2026-09-18",
        "versioned_url": "https://arxiv.org/pdf/2604.23478v3",
        "version_evidence": "document_header",
    }

    with mock.patch.object(sources, "_after_materialization_replace", side_effect=RuntimeError("stop")):
        with pytest.raises(RuntimeError, match="stop"):
            sources.store_text(
                run, REF, "fulltext", "arxiv", text,
                source_ref="https://arxiv.org/pdf/2604.23478",
                library_ref=REF,
            )

    repo = RunRepository.open(run)
    try:
        assert repo.list_source_texts() == []
        intent = repo._conn.execute(
            "SELECT arxiv_version_json FROM source_text_materialization_intents"
        ).fetchone()
        assert intent["arxiv_version_json"] == db_repository._arxiv_version_json(expected)
    finally:
        repo.close()

    assert sources.reconcile_materialized_texts(run) == 1
    manifest = sources.load_manifest(run)
    assert manifest["entries"][0]["arxiv_version"] == expected
    sources.save_manifest(run, manifest)

    repo = RunRepository.open(run)
    try:
        source = repo.list_source_texts()[0]
        assert source.arxiv_version == expected
        assert source.sha256 == hashlib.sha256(text.encode("utf-8")).hexdigest()
        assert repo.export_report_inputs()["source_texts"][0]["arxiv_version"] == expected
    finally:
        repo.close()


def test_arxiv_version_url_and_identity_gates_fail_closed():
    header = "arXiv:2604.23478v3 [cs.CL] 18 Sep 2026\nAbstract\nBody"
    for route in ("pdf", "abs", "html"):
        assert sources._arxiv_version_for_source(
            REF, f"https://arxiv.org/{route}/2604.23478v3", "No version header."
        ) == {
            "arxiv_id": "2604.23478",
            "version": 3,
            "version_date": None,
            "versioned_url": "https://arxiv.org/pdf/2604.23478v3",
            "version_evidence": "versioned_source_url",
        }
    assert sources._arxiv_version_for_source(
        REF, "https://example.org/paper.pdf", header
    ) is None
    assert sources._arxiv_version_for_source(
        REF, "https://arxiv.org/pdf/2604.23478", "References\n" + header
    ) is None
    assert sources._arxiv_version_for_source(
        REF,
        "https://arxiv.org/pdf/2604.23478",
        "arXiv:2604.23479v3 [cs.CL] 18 Sep 2026\nAbstract\nBody",
    ) is None
    assert sources._arxiv_version_for_source(
        REF,
        "https://arxiv.org/pdf/2604.23478v2",
        "arXiv:2604.23478v3 [cs.CL] 18 Sep 2026\nAbstract\nBody",
    ) is None
    assert sources._arxiv_version_for_source(
        REF,
        "https://arxiv.org/pdf/2604.23478",
        "x" * sources.DOCUMENT_IDENTITY_HEAD_CHARS
        + "\narXiv:2604.23478v3 [cs.CL] 18 Sep 2026",
    ) is None


def test_arxiv_latest_version_requires_exact_unversioned_id_list_observation(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    text = "arXiv:2604.23478v3 [cs.CL] 18 Sep 2026\nAbstract\nBody"
    observation = {
        "request_url": "https://export.arxiv.org/api/query?id_list=2604.23478",
        "response_sha256": "a" * 64,
    }
    entry = sources.store_text(
        run, REF, "fulltext", "arxiv", text,
        source_ref="https://arxiv.org/pdf/2604.23478",
        arxiv_latest_version=4,
        arxiv_latest_observation=observation,
        library_ref=REF,
    )
    assert entry["arxiv_version"]["latest_version"] == 4
    assert entry["arxiv_version"]["latest_observation"] == observation
    assert sources.load_manifest(run)["entries"][0]["arxiv_version"] == entry["arxiv_version"]

    with pytest.raises(ValueError, match="unversioned arXiv id_list query"):
        db_repository._arxiv_version_json({
            **entry["arxiv_version"],
            "latest_observation": {
                **observation,
                "request_url": "https://export.arxiv.org/api/query?id_list=2604.23478v3",
            },
        })


def test_intent_uses_existing_empty_flag_normalization(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    sources.store_text(run, REF, "abstract", "crossref", "seed", library_ref=REF)
    for source_id, path, flags in (
        ("src-null", "sources/parsed/null.txt", None),
        ("src-empty", "sources/parsed/empty.txt", []),
    ):
        asset = tmp_path / path
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_text("body", encoding="utf-8")
        repo = RunRepository.open(run)
        try:
            intent_id = repo.prepare_source_text_materialization(
                source_text_id=source_id, ref_id=REF["id"], identity_key=f"path:{path}",
                tier="abstract", origin="crossref", stored_path=path,
                sha256=hashlib.sha256(b"body").hexdigest(), char_count=4,
                extraction_flags=flags,
            )
            assert repo.finalize_source_text_materialization(intent_id) == "registered"
            state = repo._conn.execute(
                "SELECT is_null,flag_count FROM source_text_materialization_intent_flag_states WHERE intent_id=?",
                (intent_id,),
            ).fetchone()
            assert (state["is_null"], state["flag_count"]) == (1, 0)
        finally:
            repo.close()


def test_store_text_raises_when_its_own_intent_is_not_registered(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    path = tmp_path / "sources" / "parsed" / "1_abstract_crossref.txt"

    def tamper_after_publish():
        path.write_text("tampered", encoding="utf-8")

    with mock.patch.object(sources, "_after_materialization_replace", tamper_after_publish):
        with pytest.raises(RuntimeError, match="file_hash_mismatch"):
            sources.store_text(run, REF, "abstract", "crossref", "body", library_ref=REF)
    repo = RunRepository.open(run)
    try:
        assert repo.list_source_texts() == []
        assert repo._conn.execute(
            "SELECT outcome FROM source_text_materialization_outcomes"
        ).fetchone()[0] == "file_hash_mismatch"
    finally:
        repo.close()


def test_normal_same_tier_origin_replacement_remains_last_write_wins(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    sources.store_text(run, REF, "abstract", "crossref", "first", library_ref=REF)
    sources.store_text(run, REF, "abstract", "crossref", "second", library_ref=REF)
    repo = RunRepository.open(run)
    try:
        rows = repo.list_source_texts()
        assert len(rows) == 1
        assert rows[0].sha256 == hashlib.sha256(b"second").hexdigest()
    finally:
        repo.close()


def test_replace_parse_payload_clears_materialization_history_before_references(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    sources.store_text(run, REF, "abstract", "crossref", "body", library_ref=REF)
    repo = RunRepository.open(run)
    try:
        repo.replace_parse_payload(claims=[], references=[REF], citations=[])
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM source_text_materialization_intents"
        ).fetchone()[0] == 0
        assert repo.list_source_texts() == []
    finally:
        repo.close()


def test_restart_clears_pending_intent_so_reconcile_cannot_restore_it(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    _pending_store(run, "body")
    repo = RunRepository.open(run)
    try:
        repo.restart_in_place(reason="test")
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM source_text_materialization_intents"
        ).fetchone()[0] == 0
    finally:
        repo.close()
    assert sources.reconcile_materialized_texts(run) == 0
    repo = RunRepository.open(run)
    try:
        assert repo.list_source_texts() == []
    finally:
        repo.close()


@pytest.mark.parametrize("replacement", [None, "tampered"])
def test_reconcile_invalidates_missing_or_tampered_registered_source_once(tmp_path, replacement):
    run = str(tmp_path)
    _repo(run).close()
    sources.store_text(run, REF, "abstract", "crossref", "body", library_ref=REF)
    path = tmp_path / "sources" / "parsed" / "1_abstract_crossref.txt"
    if replacement is None:
        path.unlink()
        expected = "file_missing"
    else:
        path.write_text(replacement, encoding="utf-8")
        expected = "file_hash_mismatch"
    assert sources.reconcile_materialized_texts(run) == 0
    assert sources.reconcile_materialized_texts(run) == 0
    repo = RunRepository.open(run)
    try:
        assert not repo.source_text_exists(REF["id"], tier="abstract")
        rows = repo._conn.execute(
            "SELECT reason FROM source_text_materialization_invalidations"
        ).fetchall()
        assert [row["reason"] for row in rows] == [expected]
    finally:
        repo.close()


@pytest.mark.parametrize(("damage", "reason"), [
    (None, "file_missing"), ("tampered", "file_hash_mismatch"),
])
def test_a_text_dropped_on_resume_is_reported_until_it_is_replaced(tmp_path, damage, reason):
    run = str(tmp_path)
    _repo(run).close()
    path = tmp_path / "sources" / "parsed" / "1_abstract_crossref.txt"
    sources.store_text(run, REF, "abstract", "crossref", "body", library_ref=REF)
    path.unlink() if damage is None else path.write_text(damage, encoding="utf-8")
    sources.reconcile_materialized_texts(run)
    repo = RunRepository.open(run)
    try:
        assert dropped_source_texts(repo) == {REF["id"]: {"tier": "abstract", "reason": reason}}
    finally:
        repo.close()
    sources.store_text(run, REF, "abstract", "crossref", "fetched again", library_ref=REF)
    repo = RunRepository.open(run)
    try:
        assert dropped_source_texts(repo) == {}
    finally:
        repo.close()


def test_a_dropped_full_text_is_reported_although_the_abstract_remains(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    sources.store_text(run, REF, "abstract", "crossref", "body", library_ref=REF)
    sources.store_text(run, REF, "fulltext", "unpaywall", "whole text", library_ref=REF)
    next((tmp_path / "sources" / "parsed").glob("*fulltext*")).unlink()
    sources.reconcile_materialized_texts(run)
    repo = RunRepository.open(run)
    try:
        assert dropped_source_texts(repo)[REF["id"]]["tier"] == "fulltext"
    finally:
        repo.close()


def test_reconcile_keeps_valid_current_source_and_ignores_replaced_history(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    sources.store_text(run, REF, "abstract", "crossref", "first", library_ref=REF)
    sources.store_text(run, REF, "abstract", "crossref", "second", library_ref=REF)
    assert sources.reconcile_materialized_texts(run) == 0
    repo = RunRepository.open(run)
    try:
        rows = repo.list_source_texts()
        assert len(rows) == 1
        assert rows[0].sha256 == hashlib.sha256(b"second").hexdigest()
        assert repo._conn.execute(
            "SELECT COUNT(*) FROM source_text_materialization_invalidations"
        ).fetchone()[0] == 0
    finally:
        repo.close()


def test_failed_new_intent_preserves_matching_existing_source_and_is_idempotent(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    sources.store_text(run, REF, "abstract", "crossref", "first", library_ref=REF)
    repo = RunRepository.open(run)
    try:
        original = repo.list_source_texts()[0]
        repo.prepare_source_text_materialization(
            source_text_id="src-replacement", ref_id=REF["id"], identity_key="path:parsed/1_abstract_crossref.txt",
            tier="abstract", origin="crossref", stored_path="sources/parsed/1_abstract_crossref.txt",
            sha256=hashlib.sha256(b"different").hexdigest(), char_count=len("different"),
        )
    finally:
        repo.close()
    assert sources.reconcile_materialized_texts(run) == 1
    assert sources.reconcile_materialized_texts(run) == 0
    repo = RunRepository.open(run)
    try:
        assert repo.list_source_texts()[0].source_text_id == original.source_text_id
        assert repo._conn.execute("SELECT COUNT(*) FROM source_text_materialization_outcomes").fetchone()[0] == 2
    finally:
        repo.close()


def test_two_separate_registered_source_losses_append_two_invalidations(tmp_path):
    run = str(tmp_path)
    _repo(run).close()
    path = tmp_path / "sources" / "parsed" / "1_abstract_crossref.txt"
    for text in ("body", "body"):
        sources.store_text(run, REF, "abstract", "crossref", text, library_ref=REF)
        path.unlink()
        assert sources.reconcile_materialized_texts(run) == 0
        assert sources.reconcile_materialized_texts(run) == 0
    repo = RunRepository.open(run)
    try:
        rows = repo._conn.execute(
            "SELECT reason FROM source_text_materialization_invalidations ORDER BY invalidation_id"
        ).fetchall()
        assert [row["reason"] for row in rows] == ["file_missing", "file_missing"]
    finally:
        repo.close()
