# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""B3-01: a summary that contradicts the report is refused, recorded and never sealed."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.report.ai_summary import config as summary_config
from core.report.ai_summary import consistency
from core.report.ai_summary import engine
from core.report.ai_summary.publish import generate_summary
from core.report.human.sealing import verify_html_artifact
from core.report.publication import POINTER_NAME
from core.report.ai_summary.consistency import (
    REFUSAL_SCHEMA,
    SummaryContradictionError,
    check_summary_consistency,
    record_summary_refusal,
)
from tests.report.test_ai_summary import _build_run_with_html

# The review's probe text: a yellow run with a reference that was not found.
_PROBE_LIE = ("All citations in this manuscript are supported by their sources and every "
              "reference was found; nothing needs to be reviewed.")


# Resolve always tags a resolved record; without a tag the report says not verified.
_ADMITTED = {"status": "resolved", "reference_status_tag": "verified"}


def _packet(state: str, hard_findings: int | None = None) -> dict:
    """Three references: [1] supported, [2] only partial, [3] not found."""
    if hard_findings is None:
        hard_findings = 2 if state == "red" else 0
    return {
        "language": "en",
        "overview": {"assessment": {"state": state, "hard_findings": hard_findings},
                     "claims_total": 3, "references_total": 3,
                     "pairs_total": 3, "sources_identity_confirmed": 2},
        "claims": [{"claim_id": claim, "citations": [{"ref_id": ref}]}
                   for claim, ref in (("c1", "r1"), ("c2", "r2"), ("c3", "r3"))],
        "sources": [{"ref_id": "r1", "display_id": "[1]", "identity": _ADMITTED, "adjudication": {}},
                    {"ref_id": "r2", "display_id": "[2]", "identity": _ADMITTED, "adjudication": {}},
                    {"ref_id": "r3", "display_id": "[3]", "identity": {"status": "not_found"}, "adjudication": {}}],
        "pairs": [{"claim_id": "c1", "ref_id": "r1",
                   "verification": {"semantic_outcome": "supports", "crediting": True}},
                  {"claim_id": "c2", "ref_id": "r2",
                   "verification": {"semantic_outcome": "partial", "crediting": False}},
                  {"claim_id": "c3", "ref_id": "r3",
                   "verification": {"semantic_outcome": None, "crediting": False}}],
    }


def _check(state: str, text: str) -> None:
    check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]}, _packet(state))


_NOT_RECORDED = "which the report does not record"


@pytest.mark.parametrize("state, text, reason", [
    ("yellow", _PROBE_LIE, _NOT_RECORDED),
    ("yellow", "Tutte le citazioni sono sostenute e ogni riferimento è stato trovato.", _NOT_RECORDED),
    ("yellow", "Every reference was located.", _NOT_RECORDED),
    ("yellow", "All references in the manuscript were found.", _NOT_RECORDED),
    ("red", "The citations are fully supported.", _NOT_RECORDED),
    ("yellow", "Non solo tutte le citazioni sono supportate, ma anche ben scelte.", _NOT_RECORDED),
    ("yellow", "All citations are supported, but the list is long.", _NOT_RECORDED),
    ("yellow", "All citations are supported, although no changes are needed.", _NOT_RECORDED),
    ("yellow", "All citations are supported, but one may add more.", _NOT_RECORDED),
    # A modifier, a synonym or a bare participle does not narrow the claim.
    ("yellow", "All cited references were found.", _NOT_RECORDED),
    ("yellow", "All the cited sources were found and all the checked citations are supported.", _NOT_RECORDED),
    ("yellow", "All 12 bibliographic references were verified.", _NOT_RECORDED),
    ("yellow", "All the cited works were found.", _NOT_RECORDED),
    ("yellow", "Tutte le referenze sono confermate.", _NOT_RECORDED),
    ("yellow", "Tutte le fonti citate sono state trovate.", _NOT_RECORDED),
    ("yellow", "All references cited were found.", _NOT_RECORDED),
    ("yellow", "Every one of the references was found.", _NOT_RECORDED),
    ("yellow", "All references that were cited were found.", _NOT_RECORDED),
    ("yellow", "Tutte le fonti che sono state citate sono state trovate.", _NOT_RECORDED),
    ("yellow", "The citations are all supported.", _NOT_RECORDED),
    ("yellow", "1 of 3 references cited was not found and 3 of 3 references cited were found.", "3 of 3 references"),
    # An exception must leave every other source clear.
    ("yellow", "All citations are supported except [3].", _NOT_RECORDED),
    ("yellow", "All references were found except [2].", _NOT_RECORDED),
    ("yellow", "All citations are supported except one.", _NOT_RECORDED),
    ("yellow", "[3] was not found. The remaining citations are all supported.", "sources not named"),
    ("yellow", "Everything is supported.", "everything is clear"),
    ("yellow", "Tutto è a posto.", "everything is clear"),
    ("yellow", "No problems were found.", "no problems"),
    ("yellow", "Nessun problema rilevato.", "no problems"),
    ("yellow", "None of the citations has issues.", "no problems"),
    ("yellow", "No problems were found in the manuscript.", "no problems"),
    ("yellow", "No problems were found with reference [3].", r"\[3\] have no problems"),
    ("yellow", "All citations ([1]–[3]) are supported and every reference was found.", r"\[1\], \[2\], \[3\] are"),
    ("yellow", "All claims citing [2] are supported.", r"\[2\] are supported"),
    ("yellow", "The claims citing [2]: each was supported.", r"\[2\] are supported"),
    ("yellow", "Citation support is acceptable.", "green judgement label"),
    ("yellow", "Citation support is acceptable overall, as [1] shows.", "green judgement label"),
    ("green", "Citazioni da rivedere: due.", "yellow judgement label"),
    ("yellow", "Serious citation problems found in [3].", "red judgement label"),
    ("yellow", "The overall assessment of the report is green.", "judgement green"),
    ("yellow", "The result is green.", "judgement green"),
    ("yellow", "Semaforo verde.", "judgement green"),
    ("yellow", "A green rating overall.", "judgement green"),
    ("red", "Il giudizio complessivo è giallo.", "judgement yellow"),
    ("yellow", "3 of 3 references were found.", "3 of 3 references were found"),
    ("yellow", "2 of 3 references were not found.", "2 of 3 references were not found"),
    ("yellow", "2 dei 3 riferimenti non sono stati trovati.", "2 of 3 references were not found"),
    ("yellow", "2 of 3 pairs are supported.", "2 of 3 pairs are supported"),
    ("yellow", "1 of 5 claims is supported.", "counts 5 claims"),
    ("yellow", "Two of the four references were found.", "counts 4 references"),
    ("yellow", "3 of 3 citations in the manuscript are supported.", "3 of 3 citations are supported"),
    ("red", "Nothing serious was found.", "nothing serious"),
    # Round 3: an exception before the verb, the rest after named sources.
    ("yellow", "All citations except [3] are supported.", "does not except"),
    ("yellow", "Tutte le citazioni tranne [2] sono supportate.", "does not except"),
    ("yellow", "All references that were cited were found to exist.", _NOT_RECORDED),
    ("yellow", "All sources were confirmed to exist.", _NOT_RECORDED),
    ("yellow", "All citations in your manuscript are supported.", _NOT_RECORDED),
    ("yellow", "Tutte le citazioni nel tuo manoscritto sono supportate.", _NOT_RECORDED),
    ("yellow", "All citations without exception are supported.", _NOT_RECORDED),
    ("yellow", "All references, with no exception, were found.", _NOT_RECORDED),
    ("yellow", "There is no doubt that all citations are supported.", _NOT_RECORDED),
    ("yellow", "[2] is only partially supported. No other problems were found.", "not named have no problems"),
    ("yellow", "No problems with the sources themselves.", "sources have no problems"),
    ("yellow", "[2] and [3] rely on abstracts. Each of these citations is supported.", r"\[2\], \[3\] are supported"),
    ("yellow", "Nothing left to correct.", "everything is clear"),
    ("yellow", "The report checked 3 citations. All of these citations are supported.", _NOT_RECORDED),
    ("yellow", "All of these citations are supported.", _NOT_RECORDED),
    ("yellow", "Tutte queste citazioni sono supportate.", _NOT_RECORDED),
])
def test_a_contradicting_summary_is_refused_with_its_reason(state, text, reason):
    with pytest.raises(SummaryContradictionError, match=reason):
        _check(state, text)


@pytest.mark.parametrize("state, text", [
    ("yellow", "Citation findings to review: reference [3] was not found."),
    ("yellow", "Citazioni da rivedere: il riferimento [3] non è stato trovato."),
    ("yellow", "Not all references were found: [3] is missing."),
    ("yellow", "The overall assessment is yellow, not green."),
    ("yellow", "2 of 3 references were found; 1 of 3 references was not found."),
    ("yellow", "Two of the three references were found."),
    ("yellow", "1 of 3 pairs is supported."),
    ("yellow", "All references were found except [3]."),
    ("yellow", "All references were found except one."),
    ("yellow", "All citations are supported except [2] and [3]."),
    ("yellow", "All citations are supported except [2], [3], [5], [7], [8], [11], [12] and [14]."),
    ("yellow", "All claims citing [1] are supported."),
    ("yellow", "The claim citing [1]: each part was supported."),
    ("yellow", "The claims citing [1]: each was supported."),
    ("yellow", "All references were found, although [3] only after a second search."),
    ("yellow", "No problems were found with reference [1]."),
    ("yellow", "No problems were found in the introduction."),
    ("yellow", "No serious problems were found."),
    ("yellow", "Everything else is supported."),
    # Approximations and the rest after named exceptions are not absolutes.
    ("yellow", "Almost all citations are supported."),
    ("yellow", "Nearly all references were found."),
    ("yellow", "Quasi tutte le citazioni sono supportate."),
    ("yellow", "Most of the citations are fully supported by their sources."),
    ("yellow", "The remaining citations are all supported."),
    ("yellow", "All citations except [2] and [3] are supported."),
    ("yellow", "All references except [3] were found."),
    ("yellow", "Tutte le citazioni tranne [2] e [3] sono supportate."),
    ("yellow", "All but one reference was found."),
    ("yellow", "Tutti i riferimenti tranne uno sono stati trovati."),
    ("yellow", "No other problems were found."),
    ("yellow", "Non sono emersi altri problemi."),
    ("yellow", "Nessun altro problema."),
    ("yellow", "[2] and [3] fall short. No further issues."),
    ("yellow", "[2] is only partially supported and [3] was not found, while the others are all supported."),
    ("yellow", "All the paper's central claims are supported."),
    ("yellow", "Tutte le affermazioni centrali sono supportate."),
    ("yellow", "Each source passage was confirmed pertinent."),
    ("yellow", "All three citations are only partially supported."),
    ("yellow", "Tutte e tre le citazioni sono parzialmente supportate."),
    ("yellow", "[1] relies on the full text. Each of these citations is supported."),
    ("yellow", "[2] is contradicted. All citations in those sections are supported."),
    ("yellow", "The claims in the introduction are all supported."),
    ("yellow", "All references that support claim C1 were found."),
    ("yellow", "2 of 3 citations need review, and the others are supported."),
    ("yellow", "Le altre citazioni sono tutte supportate."),
    ("yellow", "[2] is partial and [3] was not found. The remaining references were all found."),
    ("yellow", "The quoted passages were reviewed and all were found to be pertinent."),
    # Findings of one kind are not the whole run.
    ("yellow", "No fabrication concerns were found."),
    ("yellow", "Nessun errore bibliografico."),
    ("yellow", "There are no bibliographic problems, but three citations need review."),
    ("yellow", "No problems with the identity of the sources."),
    # The most natural wording for a partial outcome is not a claim that all is clear.
    ("yellow", "The central claim is not fully supported by its source."),
    ("yellow", "L'affermazione non è pienamente supportata dalla fonte."),
    ("yellow", "The first claim is fully supported, while the second is only partial."),
    # Qualified and subset counts are not the run's totals.
    ("yellow", "2 of 3 citations are only partially supported."),
    ("yellow", "1 of 3 references was identified with errors."),
    ("yellow", "1 of 3 citations needs review, while the others are supported."),
    ("yellow", "One of the two sources cited for claim C2 is supported."),
    ("yellow", "Una delle due fonti citate per [3] è ritrattata."),
    ("yellow", "One of the two citations in the introduction is supported."),
    ("yellow", "Claim C4 cites two sources. One of the two sources is retracted."),
    # Ordinary words that share a colour or a label are not judgements.
    ("yellow", "L'esito per Rossi et al. [3] è «Contraddice»."),
    ("yellow", "The report raises a red flag for [3]."),
    ("yellow", "Green et al. [1] support the claim; the overall assessment is yellow."),
    ("yellow", "Citation support is acceptable for [1]."),
    ("red", "Ci sono rilievi gravi: [3] non è stata trovata. Altre citazioni da rivedere: [2]."),
    ("red", "Rilevati gravi problemi nelle citazioni. Altre citazioni da rivedere."),
    ("green", "Citazioni da rivedere: nessuna."),
    ("green", "Non ci sono citazioni da rivedere. Il supporto delle citazioni è accettabile."),
    ("green", "All references were found and all citations are supported."),
    ("yellow", "The manuscript reports that 14 of 37 patients relapsed."),
])
def test_a_consistent_summary_passes(state, text):
    _check(state, text)


@pytest.mark.parametrize("text", [
    "All references were found.", "All sources were identified.", "Tutte le fonti sono state identificate.",
])
def test_a_true_global_statement_passes_on_a_yellow_run(text):
    # Yellow only because of a partial outcome: every reference was identified.
    packet = _packet("yellow")
    packet["overview"]["sources_identity_confirmed"] = 3
    packet["sources"][2]["identity"]["status"] = "resolved"
    check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]}, packet)
    with pytest.raises(SummaryContradictionError, match=_NOT_RECORDED):
        check_summary_consistency(
            {"language": "en", "observations": [{"text": text + " All citations are supported.", "evidence": []}]},
            packet,
        )


def test_a_report_without_an_overall_judgement_refuses_every_summary():
    packet = _packet("yellow")
    packet["overview"]["assessment"] = {}
    with pytest.raises(SummaryContradictionError, match="no overall judgement"):
        check_summary_consistency({"language": "en", "observations": [{"text": "Fine.", "evidence": []}]}, packet)


def _other_label(state: str) -> str:
    return "Citation support is acceptable." if state != "green" else "Serious citation problems found."


def _summarised_run(tmp_path, monkeypatch, text: str | None = None):
    from core.report.human.projection import build_human_report_projection
    from core.report.io import load_run_projection
    from core.verify.backends import transport

    (tmp_path / "run").mkdir()
    run = Path(_build_run_with_html(tmp_path / "run"))
    projection = build_human_report_projection(load_run_projection(str(run))).as_dict()
    state = projection["overview"]["assessment"]["state"]
    ref_id = projection["sources"][0]["reference"]["id"]
    summary_config.write_run_summary_config(run, {
        "enabled": True, "backend": "codex_cli", "model": "fixture-model", "language": "en",
    })
    monkeypatch.setattr(engine, "_provider_secret", lambda *_args: None)
    answer = json.dumps({"language": "en", "observations": [{
        "text": text if text is not None else _other_label(state),
        "evidence": [{"kind": "source", "ref_id": ref_id}],
    }]})
    monkeypatch.setattr(transport, "call_registered_provider", lambda *_args, **_kwargs: answer)
    return run, state


def test_a_contradicting_summary_is_never_sealed_and_its_refusal_is_recorded(tmp_path, monkeypatch):
    run, state = _summarised_run(tmp_path, monkeypatch)
    canonical = (run / "report.html").read_bytes()
    with pytest.raises(engine.SummaryGenerationError, match="contradicts the report"):
        generate_summary(run)
    assert not (run / POINTER_NAME).exists()
    assert (run / "report.html").read_bytes() == canonical
    records = sorted((run / "ai-summary" / "refusals").iterdir())
    assert len(records) == 1
    record = json.loads(records[0].read_text(encoding="utf-8"))
    assert record["schema"] == REFUSAL_SCHEMA
    assert "judgement label" in record["reason"] and state in record["reason"]
    assert record["summary"]["observations"][0]["text"] == _other_label(state)
    assert (record["backend"], record["model"]) == ("codex_cli", "fixture-model")


def test_a_report_with_a_contradicting_summary_no_longer_passes_its_check(tmp_path, monkeypatch):
    from core.report.ai_summary import consistency

    run, _state = _summarised_run(tmp_path, monkeypatch)
    monkeypatch.setattr(consistency, "check_summary_consistency", lambda *_args: None)
    generate_summary(run)
    assert verify_html_artifact(str(run), require_signature=False)[0]["ok"]
    monkeypatch.undo()
    result, artifact = verify_html_artifact(str(run), require_signature=False)
    assert artifact is None and "contradicts the report" in json.dumps(result)


def _record(root: Path) -> str:
    return record_summary_refusal(
        root, {"backend": "stub", "model": "stub", "language": "en"},
        {"results_sha256": "0" * 64}, "1" * 64,
        SummaryContradictionError("it says everything is clear on a yellow report", {"observations": []}),
    )


def test_refusal_records_keep_only_the_newest(tmp_path):
    paths = [_record(tmp_path / "ai-summary") for _ in range(25)]
    kept = sorted(str(path) for path in (tmp_path / "ai-summary" / "refusals").iterdir())
    assert kept == sorted(paths[-20:])


def test_a_refusal_record_is_not_written_when_pruning_fails(tmp_path, monkeypatch):
    root = tmp_path / "ai-summary"
    for _ in range(20):
        _record(root)
    before = sorted((root / "refusals").iterdir())

    def refuse(self, *args, **kwargs):
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(PermissionError):
        _record(root)
    assert sorted((root / "refusals").iterdir()) == before


def test_the_rest_is_read_across_observations():
    summary = {"language": "en", "observations": [
        {"text": "[3] is suspected fabricated.", "evidence": []},
        {"text": "[2] is partially supported. The other citations are all supported.", "evidence": []},
    ]}
    check_summary_consistency(summary, _packet("yellow"))
    summary["observations"][0]["text"] = "The search took long."
    with pytest.raises(SummaryContradictionError, match="not named"):
        check_summary_consistency(summary, _packet("yellow"))


def test_an_uncited_source_is_not_a_finding_among_the_rest():
    packet = _packet("yellow")
    packet["overview"]["references_total"] = 4
    packet["sources"].append({"ref_id": "r4", "display_id": "[4]", "identity": {"status": "resolved"},
                              "adjudication": {}})
    for text in ("All citations are supported except [2] and [3].",
                 "[2] and [3] fall short. The remaining citations are all supported."):
        check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]}, packet)


def test_a_supports_that_does_not_credit_is_not_support():
    packet = _packet("yellow")
    packet["overview"]["sources_identity_confirmed"] = 3
    packet["sources"][2]["identity"]["status"] = "resolved"
    for pair in packet["pairs"]:
        pair["verification"] = {"semantic_outcome": "supports", "crediting": True}
    summary = {"language": "en", "observations": [{"text": "All citations are supported.", "evidence": []}]}
    check_summary_consistency(summary, packet)
    packet["pairs"][1]["verification"]["crediting"] = False
    with pytest.raises(SummaryContradictionError, match=_NOT_RECORDED):
        check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", ["No serious problems were found.", "Nothing serious was found.",
                                  "Niente di grave: due citazioni da rivedere."])
@pytest.mark.parametrize("hard_findings", [1, None, "1"])
def test_nothing_serious_is_refused_when_the_report_has_a_serious_finding(text, hard_findings):
    packet = _packet("yellow")
    packet["overview"]["assessment"]["hard_findings"] = hard_findings
    with pytest.raises(SummaryContradictionError):
        check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]}, packet)
    packet["overview"]["assessment"]["hard_findings"] = 0
    check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]}, packet)


_NOTHING_SERIOUS_OPENINGS = [
    "Non c'è nulla di grave da segnalare.", "Non c'è nulla di grave da correggere.",
    "There is nothing serious to correct.", "Nothing critical needs to be fixed.",
    "Nothing serious, but a few points to review.", "Nulla di grave, ma [2] è da rivedere.",
    "Non c'è nulla di serio da segnalare.", "Non c'è nulla di serio.",
]


@pytest.mark.parametrize("text", _NOTHING_SERIOUS_OPENINGS)
def test_nothing_serious_to_correct_follows_the_hard_findings(text):
    summary = {"language": "en", "observations": [{"text": text, "evidence": []}]}
    check_summary_consistency(summary, _packet("yellow", hard_findings=0))
    with pytest.raises(SummaryContradictionError, match="nothing serious"):
        check_summary_consistency(summary, _packet("yellow", hard_findings=1))


def _cited_twice() -> dict:
    """[1] is cited by two claims: 3 references, 4 citation pairs."""
    packet = _packet("yellow")
    packet["overview"]["pairs_total"] = 4
    packet["claims"].append({"claim_id": "c4", "citations": [{"ref_id": "r1"}]})
    packet["pairs"].append({"claim_id": "c4", "ref_id": "r1",
                            "verification": {"semantic_outcome": "supports", "crediting": True}})
    return packet


@pytest.mark.parametrize("text", [
    "2 of the 3 citations were found.", "1 of the 3 citations is supported.",
    "2 of the 4 citations are supported.", "1 of the 3 citations was not found.",
])
def test_citations_may_count_the_numbered_sources(text):
    check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]}, _cited_twice())


@pytest.mark.parametrize("text, reason", [
    ("3 of the 3 citations were found.", "3 of 3 citations were found"),
    ("2 of the 3 citations are supported.", "2 of 3 citations are supported"),
    ("3 of the 4 citations are supported.", "3 of 4 citations are supported"),
    ("2 of the 5 citations were found.", "counts 5 citations"),
])
def test_a_wrong_count_of_numbered_sources_is_refused(text, reason):
    with pytest.raises(SummaryContradictionError, match=reason):
        check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]},
                                  _cited_twice())


def _each_cited_once() -> dict:
    """3 references, 3 pairs: "citations" may mean either."""
    return _packet("yellow")


@pytest.mark.parametrize("text, reason", [
    ("3 of the 3 citations were found.", "3 of 3 citations were found"),
    ("3 of the 3 citations were located.", "3 of 3 citations were found"),
    ("3 delle 3 citazioni sono state trovate.", "3 of 3 citations were found"),
])
def test_a_found_count_of_citations_is_checked_when_both_totals_agree(text, reason):
    with pytest.raises(SummaryContradictionError, match=reason):
        check_summary_consistency({"language": "en", "observations": [{"text": text, "evidence": []}]},
                                  _each_cited_once())


def test_a_confirmed_count_of_citations_may_mean_support_when_both_totals_agree():
    # 1 of the 3 pairs is a crediting «supports»: "confirmed" reads as support here.
    summary = {"language": "en", "observations": [{"text": "1 of the 3 citations was confirmed.", "evidence": []}]}
    check_summary_consistency(summary, _each_cited_once())


@pytest.mark.parametrize("text", [
    "Nulla in questa serie da rivedere.", "Nulla di questa serie da rivedere.", "Niente della serie da correggere.",
    "Nulla nelle serie da rivedere.", "Niente in serie da correggere.", "Nulla alla serie da rivedere.",
    "Nulla in tale serie da rivedere.", "Niente di serie da correggere.",
    "Niente nell'edizione critica da correggere.", "Nulla nell'apparato critico da rivedere.",
    "Niente nella critica da segnalare.", "Nothing in the critical edition to review.",
    "Nulla nelle edizioni critiche da rivedere.",
])
def test_the_noun_serie_is_not_a_serious_qualifier(text):
    with pytest.raises(SummaryContradictionError, match="everything is clear|no problems"):
        check_summary_consistency({"language": "it", "observations": [{"text": text, "evidence": []}]},
                                  _packet("yellow", hard_findings=0))


@pytest.mark.parametrize("text", ["Non ci sono criticità serie.", "Nessun problema serio.", "Nulla di serio.",
                                  "Non ci sono problemi seri da segnalare.", "Non ci sono serie criticità.",
                                  "Nessun errore critico.", "Nessuna criticità critica."])
def test_the_adjective_serie_still_follows_the_hard_findings(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    check_summary_consistency(summary, _packet("yellow", hard_findings=0))
    with pytest.raises(SummaryContradictionError):
        check_summary_consistency(summary, _packet("yellow", hard_findings=1))


@pytest.mark.parametrize("text", [
    "Nessuna serie presenta problemi.", "Nessuna serie di problemi.", "Non ci sono serie di problemi.",
    "Nessuna di questa serie ha problemi.",
])
def test_the_noun_serie_does_not_narrow_no_problems(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    for packet in (_packet("yellow", hard_findings=1), _packet("red")):
        with pytest.raises(SummaryContradictionError, match="no problems"):
            check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", [
    "Nothing too serious, but worth a review.", "Nothing, however, serious to fix.",
    "Niente di troppo grave ma da rivedere.", "Niente, però, di grave da segnalare.",
    "Nulla, tuttavia, di serio da correggere.",
])
def test_a_serious_word_anywhere_is_refused_when_the_report_has_serious_findings(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    for packet in (_packet("yellow", hard_findings=1), _packet("red")):
        with pytest.raises(SummaryContradictionError, match="nothing serious"):
            check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", [
    "Nulla di particolarmente grave da segnalare.", "Niente di veramente serio da correggere.",
    "Nothing really serious to fix.", "Nothing too serious to review.",
])
def test_an_adverb_before_the_serious_word_keeps_the_serious_only_claim(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    check_summary_consistency(summary, _packet("yellow", hard_findings=0))
    with pytest.raises(SummaryContradictionError, match="nothing serious"):
        check_summary_consistency(summary, _packet("yellow", hard_findings=1))


@pytest.mark.parametrize("text", [
    "Nessuna citazione ha problemi.", "Nessuna delle fonti presenta problemi.", "Nessuna delle citazioni ha problemi.",
    "Nessun riferimento presenta problemi.", "No citation has problems.", "No source shows issues.",
    "No citation has any problems.", "No citations have any issues.", "Nessuna citazione presenta alcun problema.",
    "Nessuna fonte ha dei problemi.", "Nessuna delle fonti citate presenta problemi.",
    "Nessuno dei riferimenti bibliografici presenta problemi.", "Nessuna delle 3 citazioni ha problemi.",
    "No citation had problems.", "No citation presents problems.", "Nessuna citazione ha mostrato problemi.",
    "None of the sources has any problems.", "No cited source has any issues.",
    "Nessuno dei riferimenti bibliografici ha presentato alcun problema.",
])
def test_every_source_having_no_problems_is_a_global_claim(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    for packet in (_packet("yellow", hard_findings=1), _packet("red")):
        with pytest.raises(SummaryContradictionError, match="no problems"):
            check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", [
    "Nessuna citazione ha errori bibliografici.", "Nessuna fonte presenta errori formali.",
    "Nessun riferimento presenta problemi tipografici.",
])
def test_every_source_without_one_kind_of_finding_is_not_global(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    for packet in (_packet("yellow", hard_findings=0), _packet("red")):
        check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", ["Nulla in questa serie, ma da rivedere.", "Niente in queste fonti, ma da rivedere."])
def test_nothing_but_to_review_is_no_reassurance_with_serious_findings(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    check_summary_consistency(summary, _packet("yellow", hard_findings=0))
    for packet in (_packet("yellow", hard_findings=1), _packet("red")):
        with pytest.raises(SummaryContradictionError, match="nothing needs review|nothing serious"):
            check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", [
    "Nothing at all serious to fix.", "Nothing especially serious to review.", "Nothing truly critical to fix.",
    "Nulla di davvero molto grave da rivedere.", "Niente di realmente grave da segnalare.",
    "Nulla di proprio serio da correggere.",
])
def test_common_adverbs_before_the_serious_word_keep_the_serious_only_claim(text):
    summary = {"language": "it", "observations": [{"text": text, "evidence": []}]}
    check_summary_consistency(summary, _packet("yellow", hard_findings=0))
    with pytest.raises(SummaryContradictionError, match="nothing serious"):
        check_summary_consistency(summary, _packet("yellow", hard_findings=1))


@pytest.mark.parametrize("text", [
    "No retractions were recorded and there are no problems.", "No fabricated sources were found and no problems.",
    "No source was retracted, and there are no problems.", "Nessuna fonte risulta ritrattata e non ci sono problemi.",
    "Nessuna ritrattazione è stata registrata, nessun problema.", "No retraction, no problems.",
])
def test_a_second_no_problems_claim_is_read_on_its_own(text):
    summary = {"language": "en", "observations": [{"text": text, "evidence": []}]}
    for packet in (_packet("yellow", hard_findings=0), _packet("yellow", hard_findings=1), _packet("red")):
        with pytest.raises(SummaryContradictionError, match="no problems"):
            check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", [
    "No source is retracted, but two have serious problems.",
    "No citation was fabricated, but there are serious problems.",
    "Nessuna fonte è ritrattata, ma due presentano problemi gravi.",
])
def test_a_long_tail_does_not_turn_a_report_of_problems_into_no_problems(text):
    summary = {"language": "en", "observations": [{"text": text, "evidence": []}]}
    for packet in (_packet("yellow", hard_findings=1), _packet("red")):
        check_summary_consistency(summary, packet)


@pytest.mark.parametrize("text", [
    "No severe or non-trivial problems.", "No severe non-formal issues.",
    "None of the sources has been seen to have significant problems.",
    "None of them has been found to have significant problems.",
    "Non ci sono gravi e non risolti problemi.", "Nessun grave e non risolto problema.",
])
def test_a_negation_inside_a_serious_denial_keeps_it_one_claim(text):
    summary = {"language": "en", "observations": [{"text": text, "evidence": []}]}
    for packet in (_packet("yellow", hard_findings=1), _packet("red")):
        with pytest.raises(SummaryContradictionError):
            check_summary_consistency(summary, packet)


@pytest.mark.parametrize(("text", "consistent"), [
    ("2 of the 3 citations are supported.", False),
    ("2 delle 3 citazioni sono sostenute.", False),
    ("1 of the 3 citations is supported.", True),
    # A sentence that says some are only proposed may count them all.
    ("2 of the 3 citations are supported, one of them only as an unconfirmed proposal.", True),
    ("3 of the 3 citations are supported, one of them only as an unconfirmed proposal.", False),
])
def test_an_unconfirmed_support_is_not_counted_with_the_supports(text, consistent):
    packet = _packet("yellow")
    packet["pairs"][1]["verification"] = {
        "semantic_outcome": "supports", "crediting": False, "assurance": "pertinence_unchecked"}
    summary = {"language": "en", "observations": [{"text": text, "evidence": []}]}
    if consistent:
        check_summary_consistency(summary, packet)
    else:
        with pytest.raises(SummaryContradictionError):
            check_summary_consistency(summary, packet)


def test_a_record_labelled_not_verified_is_not_a_found_source():
    packet = _packet("yellow")
    packet["sources"][2].update(identity=dict(_ADMITTED), adjudication={"identity_status": "identified"})
    text = "All references were found except [2]."
    summary = {"language": "en", "observations": [{"text": text, "evidence": []}]}
    check_summary_consistency(summary, packet)
    packet["sources"][2]["identity"]["reference_status_tag"] = "weak_metadata_match"
    with pytest.raises(SummaryContradictionError):
        check_summary_consistency(summary, packet)


def test_a_grey_report_may_say_that_citations_need_review():
    label = consistency._LABELS["yellow"][0]
    assert consistency._judgement_reason([f"{label}: [2]"], "grey") is None
    assert "yellow judgement label" in consistency._judgement_reason([f"{label}: [2]"], "green")
