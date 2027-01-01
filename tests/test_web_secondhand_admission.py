# tests/test_web_secondhand_admission.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Regression coverage for third-party web evidence admission."""

from pathlib import Path

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.app.phases import verify as verify_phase
from core.app.runtime import sources as runtime_sources
from core.fetch.diagnostics import gaps
from core.infra.db import RunRepository
from core.report import write_report
from core.report.source_availability import usable_verification_source_refs
from core.report.verification_projection import select_verification_pair_rows
from core.resolve import sources


def _seed_run(tmp_path, accuracy="standard"):
    run = str(tmp_path)
    os.makedirs(os.path.join(run, "sources"), exist_ok=True)
    repo = RunRepository.create(
        run,
        run_id="web-admission",
        input_path="paper.pdf",
        input_sha256="a" * 64,
        accuracy=accuracy,
        style=None,
        model_id=None,
        http_profile="default",
        challenge_mode="off",
        fixture_fingerprint="fixture",
    )
    reference = {
        "id": "r1", "ref_number": 1, "title": "The cited work",
        "raw_entry": "Author. The cited work. 2020.",
    }
    claim = {
        "id": "c1", "sentence": "The cited claim.",
        "context_window": "The cited claim.", "marker_raw": "[1]",
    }
    try:
        repo.replace_parse_payload(
            claims=[claim], references=[reference],
            citations=[{"claim_id": "c1", "ref_id": "r1"}],
            manuscript_text="The cited claim [1].",
        )
    finally:
        repo.close()
    return run, reference, claim


@pytest.mark.parametrize("accuracy", ("standard", "standard_web"))
def test_generic_web_text_creates_no_verify_pair_and_counts_as_no_text(tmp_path, accuracy):
    run, reference, _claim = _seed_run(tmp_path, accuracy)
    sources.store_text(
        run, reference, "web", "websearch", "Thermometer guidance unrelated to the cited work.",
        source_ref="https://example.test/thermometer",
        library_ref=reference,
    )

    assert verify_phase._verify_pairs(run) == []
    repo = RunRepository.open(run)
    try:
        readiness = repo.verify_run_gate_readiness()
    finally:
        repo.close()
    assert readiness["ok"]
    assert readiness["info"]["pairs_no_text"] == 1
    assert readiness["info"]["pairs_skipped"] == 0
    write_report(run, integrity=None)
    report = (Path(run) / "report.md").read_text(encoding="utf-8")
    assert "**NOT ASSESSABLE**" in report
    assert "**INCOMPLETE**" not in report
    assert "not admissible for citation Verify" in report
    assert "verification text: _none admitted_" in report


_REPO = Path(__file__).resolve().parents[1]


def _locale_values(path, key):
    found = []

    def walk(node):
        if isinstance(node, dict):
            for name, value in node.items():
                if name == key and isinstance(value, str):
                    found.append(value)
                walk(value)

    walk(json.loads(Path(path).read_text(encoding="utf-8")))
    return found


def test_standard_web_is_a_documented_selectable_regime():
    from core.app.commands import configure
    from core.app.runtime import settings as runtime_settings

    assert "standard_web" in configure.ACCURACY_CHOICES
    assert "standard_web" in runtime_settings.ACCURACY_CHOICES
    texts = [configure.ACCURACY_NOTES["standard_web"]]
    for lang in ("en", "it"):
        gui = _REPO / "core/gui/assets/locales" / f"{lang}.json"
        report = _REPO / "core/report/human/assets/locales" / f"{lang}.json"
        texts += _locale_values(gui, "mode_standard_web_tip")
        texts += _locale_values(report, "regime.standard_web")
    assert len(texts) == 5
    for text in texts:
        assert text.strip()
        assert "alias" not in text.casefold()
        assert "old name" not in text.casefold()
        assert "vecchio nome" not in text.casefold()
        assert "vecchia" not in text.casefold()
    # Until the regime gets its own gap rule it shares Standard's ACCURACY row.
    assert gaps.ACCURACY["standard_web"] == gaps.ACCURACY["standard"]


def test_traceable_third_party_url_does_not_grant_source_identity():
    assert runtime_sources._provide_identity_for_origin(
        "websearch", traceable_url=True, forced=False,
    ) == (None, None)


def test_legacy_web_secondhand_tasks_are_cancelled_before_dispatch(tmp_path):
    run, reference, claim = _seed_run(tmp_path)
    source_text = "Third-party discussion only."
    entry = sources.store_text(
        run, reference, "web", "websearch", source_text,
        source_ref="https://example.test/third-party",
        library_ref=reference,
    )
    manifest_entry = runtime_sources._load_manifest_payload(run)["entries"][0]
    task = verify_phase._claim_evidence_task(
        claim, reference, "web_secondhand", source_text,
        source_text_id=manifest_entry["source_text_id"], source_text_sha256=entry["sha256"],
    )
    repo = RunRepository.open(run)
    try:
        repo.create_task(
            task_id="verify:c1:r1:web_secondhand", slot="verify", ref_id="r1",
            claim_id="c1", scope="web_secondhand", task_payload=task,
        )
        # Legacy ClaimEvidence tasks could be persisted as answered by older
        # runners; current contracts intentionally refuse new generic answers.
        with repo._conn:
            repo._conn.execute(
                "UPDATE tasks SET status='answered' WHERE task_id=?",
                ("verify:c1:r1:web_secondhand",),
            )
    finally:
        repo.close()

    verify_phase._retire_web_secondhand_tasks(run)

    repo = RunRepository.open(run)
    try:
        assert repo.get_task("verify:c1:r1:web_secondhand").status == "cancelled"
    finally:
        repo.close()


def test_google_books_preview_remains_verifiable_under_its_own_scope(tmp_path):
    run, reference, _claim = _seed_run(tmp_path)
    sources.store_text(
        run, reference, "web", "googlebooks", "A preview snippet from the cited book.",
        source_ref="googlebooks:The cited work", mapping="tokens", signal="title", score=1.0,
        library_ref=reference,
    )

    pairs = verify_phase._verify_pairs(run)
    assert len(pairs) == 1
    assert pairs[0][2] == "preview_snippet"
    emitted = verify_phase._emit_verify_tasks({"run_dir": run, "model": "model-x"})
    assert emitted["created"] == 1
    repo = RunRepository.open(run)
    try:
        task = repo.get_task("verify:c1:r1:preview_snippet")
        assert task is not None
        assert task.scope == "preview_snippet"
    finally:
        repo.close()
    manifest = runtime_sources._load_manifest_payload(run)
    usable, unavailable = usable_verification_source_refs(run, manifest)
    assert usable == frozenset({"r1"})
    assert unavailable == ()


def test_pair_selector_ignores_web_secondhand_and_keeps_preview():
    def row(scope, outcome="supports"):
        return {
            "claim_id": "c1", "ref_id": "r1", "scope": scope,
            "semantic_outcome": outcome, "result_class": "positive",
            "assurance": "jury2_passed",
        }

    web = row("web_secondhand", "contradicts")
    preview = row("preview_snippet")
    assert select_verification_pair_rows([web]) == []
    assert select_verification_pair_rows([web, preview]) == [preview]


def test_html_source_availability_excludes_generic_web_pages():
    from core.report.human.assets import default_asset_root

    source = (default_asset_root() / "app.js").read_text(encoding="utf-8")
    assert 'entry.tier === "web" && entry.origin === "googlebooks"' in source
    assert "(item.manifest_entries || []).filter(isVerifiableManifestEntry).map" in source
