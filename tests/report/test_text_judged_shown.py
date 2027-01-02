# tests/report/test_text_judged_shown.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The reports and the source page name the text a citation was really judged on."""

import contextlib
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from core.app.desktop import load_run_snapshot, load_source_detail
from core.invocation import run_command, run_prefix, shared_run_prefix
from core.report.ai_summary.prompts import summary_prompts
from core.report.supplier import supplier_name
from core.report.verification_projection import _BASIS_BY_SCOPE, verification_basis
from core.verify import verify_run
from tests._cli_lab import Jury, Lab

ROOT = Path(__file__).resolve().parents[2]
FILLER = "The cohort was followed at regular visits and adverse events were recorded. "
KEY = "Pembrolizumab plus chemotherapy reduced the risk of death by 51 percent at 12 months. "
SUPPLIED = (
    "Pembrolizumab plus Chemotherapy in Metastatic Non-Small-Cell Lung Cancer\n"
    "Gandhi L, Rodriguez-Abreu D, Gadgeel S\n\nIntroduction\n"
    + FILLER * 200 + KEY + FILLER * 200 + "\n"
)
RAG = {"CITATION_VERIFIER_VERIFY_CONTEXT_MODE": "extractive_rag",
       "CITATION_VERIFIER_MAX_SOURCE_CHARS": "6000"}


@pytest.fixture(scope="module", params=["whole", "part"])
def run(request, tmp_path_factory):
    """A run with one long text the user supplied and one abstract."""
    folder = tmp_path_factory.mktemp(request.param)
    lab = Lab(folder, jury=Jury("supports"), env=RAG if request.param == "part" else {})
    lab.start()
    first, second = [row["task_id"] for row in lab.sql(
        "SELECT t.task_id FROM tasks t JOIN operational_references r USING (ref_id) "
        "WHERE t.slot='fetch' ORDER BY r.ref_number")]
    text = folder / "supplied.txt"
    text.write_text(SUPPLIED, encoding="utf-8")
    lab.tasks("answer-fetch", "--run", lab.run_dir, "--task", first, "--text-file", text)
    lab.tasks("answer-fetch", "--run", lab.run_dir, "--task", second, "--not-found")
    assert lab.resume()[0] == 0
    return request.param, lab.run_dir


def _report(run_dir, name):
    return (Path(run_dir) / name).read_text(encoding="utf-8")


def _html_data(run_dir):
    body = _report(run_dir, "report.html").split('<script id="cv-data" type="application/json">', 1)[1]
    return json.loads(body.split("</script>", 1)[0])["projection"]


def test_the_basis_is_the_text_and_how_much_of_it_was_read(run):
    kind, run_dir = run
    expected = {
        "fulltext_complete": "full_text" if kind == "whole" else "full_text_read_in_part",
        # Every sentence of this short abstract was read, whatever the mode.
        "abstract_fallback": "abstract_only",
    }
    pairs = _html_data(run_dir)["pairs"]
    assert {pair["scope"]: pair["verification_basis"] for pair in pairs} == expected
    assert {pair["scope"]: pair["decision"]["verification_basis"] for pair in pairs} == expected
    for pair in load_run_snapshot(run_dir)["verification_pairs"]:
        [shown] = load_source_detail(run_dir, pair["ref_id"])["verification_pairs"]
        assert shown["verification_basis"] == expected[shown["scope"]]


@pytest.mark.parametrize("language", ["en", "it"])
def test_every_basis_has_its_words(language):
    bases = {
        verification_basis(scope, {"cited_source_mode": mode}, partly_read=partly)
        for scope in ("fulltext_complete", "abstract_only", "abstract_fallback", "preview_snippet")
        for mode in ("full_text", "extractive_rag") for partly in (False, True)
    }
    assert len(bases) == 5
    for path, prefix in (("core/gui/assets/locales", "claim_basis_"),
                         ("core/report/human/assets/locales", "status.")):
        text = (ROOT / path / f"{language}.json").read_text(encoding="utf-8")
        assert all(f'"{prefix}{basis}": "' in text for basis in bases)


def test_no_recorded_request_gives_no_basis():
    assert verification_basis("fulltext_complete", None) is None
    assert verification_basis("fulltext_complete", {}) is None


def test_no_report_names_the_windows_account(run):
    _kind, run_dir = run
    with contextlib.closing(sqlite3.connect(Path(run_dir, "run.sqlite"))) as conn:
        [(stored,)] = conn.execute("SELECT supplied_by FROM source_texts WHERE tier='fulltext'")
    # The run database keeps the whole value.
    assert stored.startswith("operator:local-operator-unattested")
    assert ("@windows-sid:S-1-5-" in stored) == (os.name == "nt")
    for path in Path(run_dir).glob("report*.*"):
        text = path.read_text(encoding="utf-8")
        assert "windows-sid" not in text and "local-operator-unattested" not in text, path.name
    assert "; supplied by `user of this computer`" in _report(run_dir, "report.md")
    assert "user of this computer" in {
        entry.get("supplied_by")
        for source in _html_data(run_dir)["sources"] for entry in source["manifest_entries"]
    }


def test_other_suppliers_keep_their_name():
    assert supplier_name("user") == "user"
    assert supplier_name("agent:agent-unattested:codex@windows-sid:S-1-5-21-1-2-3-1001") == (
        "agent:agent-unattested:codex")
    assert supplier_name("operator:local-operator-unattested") == "user of this computer"


def _quoted(placeholder):
    """The placeholder as the shell of this system quotes it in a command."""
    return f'"{placeholder}"' if os.name == "nt" else f"'{placeholder}'"


def test_the_signature_status_does_not_name_the_run_folder(run):
    _kind, run_dir = run
    text = _report(run_dir, "report.signature_status.md")
    [command] = [line for line in text.splitlines() if "--write-status" in line]
    assert "<run folder>" in command
    assert command.split("--run ", 1)[1].startswith(_quoted("<run folder>") + " ")
    assert str(run_dir) not in text
    # Nor does it say where Python is installed.
    assert command == f"python run.py verify --run {_quoted('<run folder>')} --write-status"
    assert verify_run.signature_status(run_dir)["base_gate_ok"] is True


def test_a_failure_in_the_signature_status_names_no_folder_either(tmp_path, monkeypatch):
    failed = verify_run.signature_status(tmp_path)
    assert str(tmp_path) in "".join(failed["base_gate"]["failures"])
    failed["base_gate"]["failures"].append(f"Regenerate with: {run_command('report', '--run', '<run>')}.")
    monkeypatch.setattr(verify_run, "signature_status", lambda *_args, **_options: failed)
    verify_run.write_signature_status(tmp_path)
    text = (tmp_path / "report.signature_status.md").read_text(encoding="utf-8")
    assert f"- Regenerate with: python run.py report --run {_quoted('<run>')}." in text
    assert run_prefix() not in text and sys.executable not in text and str(tmp_path) not in text


@pytest.mark.parametrize("typed", [".", "run", "./run", "parent/run"])
def test_a_relative_run_folder_leaves_the_words_of_the_status_file_alone(tmp_path, monkeypatch, typed):
    folder = tmp_path / typed
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(tmp_path)
    verify_run.write_signature_status(typed)
    text = (folder / "report.signature_status.md").read_text(encoding="utf-8")
    assert "This file is generated by `core.verify.verify_run`, not by the LLM. Re-run:" in text
    assert f"python run.py verify --run {_quoted('<run folder>')} --write-status" in text
    assert str(tmp_path) not in text and "parent/run" not in text


def test_the_packaged_program_is_named_without_its_folder(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(Path("somewhere", "private", "Callimachus.exe").absolute()))
    assert shared_run_prefix() == "Callimachus.exe"


def test_the_markdown_report_says_when_only_a_part_was_read(run):
    kind, run_dir = run
    lines = [line.strip() for line in _report(run_dir, "report.md").splitlines()
             if "Text used for this verification" in line]
    assert lines == ([] if kind == "whole" else [
        "- Text used for this verification: full text, read only in part"])


@pytest.mark.parametrize(("language", "opening", "names"), [
    ("en", "Evidence basis (verification_basis): ", {
        "full_text": "full text,", "abstract_only": "abstract only,", "preview_snippet": "book preview snippet,",
        "read_in_part": "full text or abstract read only in part."}),
    ("it", "Base della prova (verification_basis): ", {
        "full_text": "testo integrale,", "abstract_only": "solo abstract,", "preview_snippet": "anteprima del libro,",
        "read_in_part": "testo integrale o abstract letto solo in parte."}),
])
def test_the_summary_prompt_lists_the_bases_the_program_sends(language, opening, names):
    request = summary_prompts(language)[1]
    listed = request.split(opening, 1)[1].split("\n\n", 1)[0]
    sent = {verification_basis(scope, {"cited_source_mode": "full"}) for scope in _BASIS_BY_SCOPE}
    assert sent == set(names) - {"read_in_part"}
    assert all(name in listed for name in names.values())
    assert "supplied by the user" not in listed and "fornita dall'utente" not in listed
