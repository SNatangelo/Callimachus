# tests/test_answer_withdrawal_library.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The Library never brings a withdrawn text back into the run that withdrew it."""
from __future__ import annotations

from pathlib import Path
import shutil
import socket

import pytest

from core.app import pipeline
from core.app import run as driver
from core.app.commands import tasks_withdraw
from core.app.guided_fetch import GuidedFetchController, source_payload
from core.app.library import catalog
from core.fetch.admission import provided_fulltext
from core.fetch.storage import content_store
from tests._cli_lab import (
    ANTONIA, SORIA, Jury, Lab, MERGED_MANUSCRIPT, drug_outcome, drug_resolver,
)
from tests.test_answer_withdrawal import (
    _answer, _fetch_run, _open, _resume_fetch, _sources, _task, _text_file,
)


def _refuse_connection(*_args, **_kwargs):
    raise OSError("network disabled in this test")


@pytest.fixture(autouse=True)
def _own_library_and_no_network(tmp_path, monkeypatch):
    monkeypatch.setenv("CITATION_VERIFIER_STATE_DIR", str(tmp_path / "state"))
    # Fetch entered for real goes on to look for the source online.
    monkeypatch.setattr(socket, "getaddrinfo", _refuse_connection)
    monkeypatch.setattr(socket, "create_connection", _refuse_connection)
    monkeypatch.setattr(socket.socket, "connect", _refuse_connection)


@pytest.fixture()
def run(tmp_path):
    return _fetch_run(tmp_path / "run")


def _apply(run, path):
    _answer(run, source_payload(file_path=path))
    _resume_fetch(run)
    return _sources(run)[0].sha256


def _reference(run):
    with _open(run) as repo:
        return repo.parse_payload()["references"][0], repo.resolve_payload_map()["r1"]


def _enter_fetch(run):
    """Fetch as the driver enters it after a source correction: not paused."""
    return driver.phase_fetch({"run_dir": run, "accuracy": "standard", "fetch_paused": False})


def test_fetch_entered_again_asks_for_the_withdrawn_source(run, tmp_path):
    _apply(run, _text_file(tmp_path))
    tasks_withdraw.withdraw_answer(run, "fetch:r1")

    assert _enter_fetch(run) == driver.ACTION_REQUIRED

    assert _sources(run) == []
    assert (_task(run).status, _task(run).generation) == ("pending", 1)
    # The Library itself keeps the text: other runs may use it.
    assert len(catalog.inventory(run)["items"]) == 1


def test_guided_fetch_does_not_take_the_withdrawn_source_from_the_library(run, tmp_path):
    _apply(run, _text_file(tmp_path))
    controller = GuidedFetchController(run)
    controller.withdraw_answer("fetch:r1", expected_task_generation=0)
    assert controller.refresh_library_sources() == []
    assert _sources(run) == []
    assert _task(run).status == "pending"


def test_every_other_lookup_skips_the_withdrawn_text(run, tmp_path):
    sha256 = _apply(run, _text_file(tmp_path))
    reference, resolution = _reference(run)
    resolution = {**resolution, "status": "resolved", "fulltext_exists": True}
    entry = provided_fulltext._ManifestEntry(
        line_number=1, path=tmp_path / "article.txt", relative_name="article.txt",
        scheme="doi", value="10.5555/cited.1",
    )
    tasks_withdraw.withdraw_answer(run, "fetch:r1")
    # The text is there for anyone else asking for the same work.
    assert content_store.find_reusable_parsed_text(
        run, {**reference, "id": "r9"}, for_materialization=True,
    )["sha256"] == sha256

    assert pipeline._cache_gate(run, reference, resolution) is None
    assert provided_fulltext._reuse_catalogued_fulltext(run, reference, entry) is None
    assert _sources(run) == []


def test_another_library_text_of_the_same_work_is_still_used(run, tmp_path):
    other = _fetch_run(tmp_path / "other")
    right = _apply(other, _text_file(tmp_path, "right.txt", "An appendix."))
    wrong = _apply(run, _text_file(tmp_path))
    reference, _resolution = _reference(run)
    assert content_store.find_reusable_parsed_text(
        run, reference, for_materialization=True,
    )["sha256"] == wrong
    tasks_withdraw.withdraw_answer(run, "fetch:r1")

    _enter_fetch(run)

    assert [source.sha256 for source in _sources(run)] == [right]


def test_the_same_file_given_again_is_accepted(run, tmp_path):
    path = _text_file(tmp_path)
    sha256 = _apply(run, path)
    controller = GuidedFetchController(run)
    controller.withdraw_answer("fetch:r1", expected_task_generation=0)
    controller.stage_source("r1", source_payload(file_path=path))
    controller.proceed()
    _resume_fetch(run)
    assert [source.sha256 for source in _sources(run)] == [sha256]
    # The user chose it again: the Library may offer it again.
    reference, _resolution = _reference(run)
    assert content_store.find_reusable_parsed_text(
        run, reference, for_materialization=True,
    )["sha256"] == sha256
    # Until it is withdrawn again.
    tasks_withdraw.withdraw_answer(run, "fetch:r1")
    assert content_store.find_reusable_parsed_text(
        run, reference, for_materialization=True,
    ) is None


def test_a_refused_answer_is_not_a_withdrawn_one(run, tmp_path):
    sha256 = _apply(run, _text_file(tmp_path))
    with _open(run) as repo:
        # What Fetch does when another item of the same group answer is refused.
        repo._conn.execute(
            "UPDATE tasks SET status='pending', generation=generation+1, "
            "last_error_stage='fetch', last_error_type='ValueError', "
            "last_error_message='refused', last_error_traceback='' WHERE task_id='fetch:r1'"
        )
        repo._conn.commit()
    reference, _resolution = _reference(run)
    assert content_store.find_reusable_parsed_text(
        run, reference, for_materialization=True,
    )["sha256"] == sha256
    # The next answer replaces a text that was in use, so it cannot be undone.
    _apply(run, _text_file(tmp_path, "right.txt", "An appendix."))
    assert _sources(run)[0].sha256 != sha256
    with pytest.raises(ValueError, match="earlier text that cannot be put back"):
        tasks_withdraw.withdraw_answer(run, "fetch:r1")


def _drug_text(folder, title, ending="") -> str:
    path = Path(folder) / f"{len(ending)}-article.txt"
    path.write_text(
        f"{title}\nAntonia SJ, Villegas A, Daniel D\nN Engl J Med 2017\n"
        "doi:10.1056/NEJMoa1709937\n" + (
            "Durvalumab was compared with placebo as consolidation therapy in patients "
            "with stage III disease after chemoradiotherapy in this randomised trial. "
        ) * 60 + ending,
        encoding="utf-8",
    )
    return str(path)


def _paused_lab(tmp_path):
    """A run waiting for its second source, and the file with that source."""
    lab = Lab(tmp_path, manuscript=MERGED_MANUSCRIPT, resolver=drug_resolver, jury=Jury(drug_outcome))
    rc, output = lab.start()
    assert rc == 10, output[-2000:]
    ref_id = next(row["ref_id"] for row in lab.sql(
        "SELECT ref_id FROM reference_entries WHERE ref_number=2"))
    [task] = lab.sql("SELECT task_id FROM tasks WHERE ref_id=? AND status='pending'", (ref_id,))
    path = _drug_text(
        tmp_path, "Durvalumab after Chemoradiotherapy in Stage III Non-Small-Cell Lung Cancer")
    return lab, ref_id, task["task_id"], path


def _correction_lab(tmp_path):
    """A paused run whose second source was supplied, used and withdrawn."""
    lab, ref_id, task_id, path = _paused_lab(tmp_path)
    supplied = _supply_and_withdraw(lab, task_id, path)
    return lab, ref_id, path, supplied


def _supply_and_withdraw(lab, task_id, path):
    _lab_answer(lab, task_id, path)
    rc, output = lab.resume()
    assert rc == 10, output[-2000:]
    [supplied] = _fulltexts(lab)
    rc, output = lab.tasks("withdraw-answer", "--run", lab.run_dir, "--task", task_id)
    assert rc == 0, output[-2000:]
    assert _fulltexts(lab) == []
    return supplied


def _lab_answer(lab, task_id, path):
    rc, output = lab.tasks("answer-fetch", "--run", lab.run_dir, "--task", task_id, "--file", path)
    assert rc == 0, output[-2000:]


def _fulltexts(lab, run_dir=None):
    return [row["sha256"] for row in lab.sql(
        "SELECT sha256 FROM source_texts WHERE tier='fulltext'", run_dir=run_dir)]


@pytest.mark.parametrize("corrected", ["another reference", "the same reference"])
def test_a_source_correction_after_a_withdrawal_asks_again(tmp_path, corrected):
    """Answer, resume, withdraw, correct a source, resume: the real commands."""
    lab, ref_id, path, supplied = _correction_lab(tmp_path)
    if corrected == "another reference":
        target, request = lab.split_request()
    else:
        # The half that keeps the withdrawn work gets a new reference id.
        target = lab.correction_target(ref_id)
        request = lab.correction_request(
            ref_id, target, [f"{ANTONIA} doi:10.1056/NEJMoa1709937", SORIA],
            [{"occurrence_id": item["occurrence_id"], "child_orders": [0]}
             for item in target["occurrences"]])
    rc, output = lab.correct_live(target, request)
    assert rc == 10, output[-2000:]
    assert _fulltexts(lab) == []
    rc, output = lab.resume()
    assert rc == 10, output[-2000:]
    assert _fulltexts(lab) == []

    if corrected == "the same reference":
        [child] = lab.sql(
            "SELECT child_ref_id FROM source_correction_children WHERE child_order=0")
        ref_id = child["child_ref_id"]
    [again] = lab.sql(
        "SELECT task_id FROM tasks WHERE status='pending' AND ref_id=?", (ref_id,))
    _lab_answer(lab, again["task_id"], path)
    rc, output = lab.resume()
    assert _fulltexts(lab) == [supplied], output[-2000:]


def test_a_correction_of_the_completed_run_does_not_bring_it_back(tmp_path):
    lab, _ref_id, _path, _supplied = _correction_lab(tmp_path)
    lab.tasks("skip-fetch", "--run", lab.run_dir)
    rc, output = lab.resume()
    assert rc == 0, output[-2000:]
    assert lab.verdicts() == {
        ("Pembrolizumab", "Gandhi"): "supports",
        ("Osimertinib", "Gandhi"): "off_topic",
        ("Durvalumab", "Antonia"): "supports",
    }
    child = lab.child("child")
    target, request = lab.split_request()
    rc, output = lab.correct_completed(child, target, request)
    assert rc == 10, output[-2000:]
    assert _fulltexts(lab, child) == []


@pytest.mark.parametrize("withdrawn", [False, True], ids=["no withdrawal", "after a withdrawal"])
@pytest.mark.parametrize("listed", [False, True], ids=["folder", "index"])
def test_the_same_file_put_in_the_intake_folder_is_a_new_supply(tmp_path, listed, withdrawn):
    """Without a withdrawal the case shows that the intake recognises the file."""
    lab, ref_id, task_id, path = _paused_lab(tmp_path)
    if withdrawn:
        _supply_and_withdraw(lab, task_id, path)
    folder = Path(lab.run_dir) / "user_sources" / "fulltexts"
    shutil.copy(path, folder / "again.txt")
    if listed:
        with (folder / provided_fulltext.INDEX_FILENAME).open("a", encoding="utf-8") as index:
            index.write("again.txt = doi:10.1056/NEJMoa1709937\n")

    for _ in range(2):  # and it stays when the folder is read again
        rc, output = lab.resume()
        assert rc == 10, output[-2000:]  # the first source is still missing
        [text] = lab.sql(
            "SELECT ref_id, supplied_by, supplied_via, library_reused FROM source_texts "
            "WHERE tier='fulltext'")
        assert text == {
            "ref_id": ref_id, "supplied_by": "user", "library_reused": 0,
            "supplied_via": "user_manifest" if listed else "user_fulltext",
        }
        [task] = lab.sql("SELECT status FROM tasks WHERE task_id=?", (task_id,))
        assert task["status"] == "applied"


def test_supplying_it_again_without_success_keeps_it_withdrawn(run, tmp_path):
    sha256 = _apply(run, _text_file(tmp_path))
    tasks_withdraw.withdraw_answer(run, "fetch:r1")
    with _open(run) as repo:
        # The same text was on its way in again and its file never arrived.
        intent = repo.prepare_source_text_materialization(
            source_text_id="again", ref_id="r1", identity_key="doi:10.5555/cited.1",
            tier="fulltext", origin="user_provided", stored_path="sources/again.txt",
            sha256=sha256, char_count=1, supplied_by="user", supplied_via="user_upload",
        )
        assert repo.finalize_source_text_materialization(intent) == "file_missing"
    reference, _resolution = _reference(run)
    assert content_store.find_reusable_parsed_text(
        run, reference, for_materialization=True,
    ) is None
