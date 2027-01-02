from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.gui.sources.summary_html import _source_summary_html

LOCALES = Path(__file__).resolve().parents[1] / "core" / "gui" / "assets" / "locales"
TEXT = json.loads((LOCALES / "it.json").read_text(encoding="utf-8"))

REASON = "La fonte conferma esattamente la misura dichiarata."
QUOTE = "Il campione includeva 120 partecipanti."
EXPLANATION = "Spiegazione registrata dalla prima giuria."


def _pair(**overrides):
    pair = {
        "claim_id": "c1", "ref_id": "r1", "scope": "", "status": "accepted",
        "claim_text": "Lo studio ha coinvolto 120 persone.",
        "citation_marker": "[3]",
        "jury1_outcome": "supports",
        "terminal_cause": "jury2_accepted",
        "winner_call_id": "call-1",
        "jury1_record": {
            "outcome": "supports", "supported_content": REASON,
            "explanation": EXPLANATION,
            "evidence": [{"quotation": QUOTE, "source_text": QUOTE}],
        },
        "jury2_record": {"result": "accepted"},
    }
    pair.update(overrides)
    return pair


def _html(pair, *, expanded=False, dark=False):
    row = {
        "ref_id": "r1",
        "details": {
            "parsed": {"ref_id": "r1", "title": "Una fonte", "year": 2021},
            "resolved": {"status": "resolved"}, "fetch": {"tier": "fulltext"},
            "verification_pairs": [pair], "parse_review": [],
        },
    }
    if expanded:
        row["_summary_expanded_verification_pairs"] = {("c1", "r1", "")}
    return _source_summary_html(row, TEXT, dark=dark)


def _claim_markup(html):
    start = html.index("<div class='verdict-pair'>")
    return html[start:html.index("<div class='card'>", start)]


@pytest.mark.parametrize("dark", [False, True])
def test_outcome_row_comes_first_with_icon_label_and_jury2_line(dark):
    markup = _claim_markup(_html(_pair(), dark=dark))

    label_at = markup.index(TEXT["source_outcome_supports"])
    assert markup.index("<img") < label_at < markup.index("Affermazione")
    assert TEXT["summary_jury2_accepted"] in markup
    assert markup.count("<img") >= 3  # outcome, shield, quote


@pytest.mark.parametrize("dark", [False, True])
@pytest.mark.parametrize("outcome", ["supports", "partial", "contradicts"])
@pytest.mark.parametrize(("result", "cause"), [
    ("unchecked", "jury2_technical"), ("uncertain", "jury2_provider_uncertain")])
def test_a_verdict_jury2_did_not_settle_is_a_proposal_in_the_uncertain_colour(
    result, cause, outcome, dark,
):
    from core.gui.sources.outcomes import outcome_color

    def markup(result, cause):
        record = {**_pair()["jury1_record"], "outcome": outcome}
        return _claim_markup(_html(_pair(
            status="uncertain", jury1_outcome=None, terminal_cause=cause,
            jury1_record=record, jury2_record={"result": result}), dark=dark))

    label = TEXT[f"source_outcome_{outcome}"]
    unsettled = markup(result, cause)
    assert TEXT["claim_unconfirmed_outcome"].format(outcome=label) in unsettled
    assert TEXT[f"summary_jury2_{result}"] in unsettled
    assert outcome_color("uncertain", dark=dark) in unsettled
    assert outcome_color(outcome, dark=dark) not in unsettled
    # A contested verdict keeps the look it had.
    contested = markup("rejected", "jury2_rejected_nonbinding")
    assert outcome_color(outcome, dark=dark) in contested
    assert TEXT["claim_unconfirmed_outcome"].format(outcome=label) not in contested


def test_the_claims_list_names_a_verdict_jury2_did_not_settle_a_proposal():
    from core.gui.sources.claims import _sourcesclaimscontroller_class

    controller = _sourcesclaimscontroller_class(None, None)(None, text=TEXT)
    label = TEXT["atlas_outcome_supports"]
    for result, expected in (
        ("unchecked", TEXT["claim_unconfirmed_outcome"].format(outcome=label)),
        ("uncertain", TEXT["claim_unconfirmed_outcome"].format(outcome=label)),
        ("rejected", label), ("accepted", label),
    ):
        pair = _pair(jury1_outcome=None, jury2_record={"result": result})
        assert controller._claim_outcome_label(pair) == expected


@pytest.mark.parametrize(("pair", "expected"), [
    ({"status": "accepted"}, "claim_status_accepted"),
    ({"status": "uncertain", "accepted_despite_refusal": True}, "claim_status_accepted"),
    ({"status": "uncertain", "accepted_despite_refusal": False}, "claim_status_uncertain"),
])
def test_the_claims_list_calls_a_verdict_accepted_despite_the_refusal_completed(pair, expected):
    from core.gui.sources.claims import _sourcesclaimscontroller_class

    controller = _sourcesclaimscontroller_class(None, None)(None, text=TEXT)
    assert controller._claim_operational_label(pair) == TEXT[expected]


def test_claim_row_carries_label_with_marker():
    markup = _claim_markup(_html(_pair()))

    assert TEXT["done_claim_label"].format(marker="[3]") in markup
    assert "Lo studio ha coinvolto 120 persone." in markup


def test_collapsed_by_default_hides_reasoning_and_evidence():
    html = _html(_pair())
    markup = _claim_markup(html)

    assert "callimachus://source-verdict/0" in markup
    assert TEXT["done_reasoning_toggle"] in markup and "&#9656;" in markup
    assert 'aria-expanded=\'false\'' in markup
    assert REASON not in html and QUOTE not in html and EXPLANATION not in html


def test_expanded_shows_reasoning_and_evidence():
    markup = _claim_markup(_html(_pair(), expanded=True))

    assert "&#9662;" in markup and "aria-expanded='true'" in markup
    assert REASON in markup and EXPLANATION in markup
    assert f"<i>&laquo;{QUOTE}&raquo;</i>" in markup


def test_toggle_hidden_without_any_reasoning_content():
    pair = _pair(
        status="uncertain", jury1_outcome=None, jury1_record={},
        terminal_cause="isolated_uncertain", jury2_record={},
    )

    assert "source-verdict/0" not in _html(pair, expanded=True)


def test_completed_claim_markup_is_flat():
    markup = _claim_markup(_html(_pair(), expanded=True))

    for forbidden in ("border-left", "claim-card", "verdict-control", "<blockquote",
                      "bordercolor", "border='1'", "background"):
        assert forbidden not in markup


@pytest.mark.parametrize(("cause", "key"), [
    ("invalid_outcome", "done_cause_mechanical"),
    ("provider_failure", "done_cause_infrastructure"),
    ("isolated_uncertain", "done_cause_semantic"),
    ("structural_claim_contamination", "done_cause_guard"),
    ("jury1_technical", "done_cause_technical"),
    ("jury2_technical_timeout", "done_cause_technical"),
])
def test_unverified_pair_shows_not_verified_and_translated_cause(cause, key):
    pair = _pair(
        status="uncertain", jury1_outcome=None, jury1_record={},
        terminal_cause=cause, jury2_record={},
    )
    markup = _claim_markup(_html(pair))

    assert TEXT["source_outcome_none"] == "Non verificata"
    assert "Non verificata" in markup
    assert TEXT[key] in markup
    assert TEXT["summary_jury2_pending"] not in markup


def test_unknown_cause_is_shown_raw():
    pair = _pair(
        status="uncertain", jury1_outcome=None, jury1_record={},
        terminal_cause="brand_new_cause", jury2_record={},
    )
    markup = _claim_markup(_html(pair))

    assert "Non verificata" in markup and "brand_new_cause" in markup


def test_raw_terminal_cause_stays_in_technical_details():
    pair = _pair(
        status="uncertain", jury1_outcome=None, jury1_record={},
        terminal_cause="invalid_outcome", jury2_record={},
    )
    row = {
        "ref_id": "r1", "_summary_technical_details_expanded": True,
        "details": {
            "parsed": {"title": "Una fonte"}, "resolved": {"status": "resolved"},
            "fetch": {"tier": "fulltext"}, "verification_pairs": [pair],
            "parse_review": [],
        },
    }

    assert "invalid outcome" in _source_summary_html(row, TEXT, dark=False)


def test_completed_run_has_no_progress_intro():
    html = _html(_pair())

    assert "Elaborata fino a" not in html
    assert "class=\"intro\"" not in html


def test_completed_panel_lists_type_and_origin_of_the_retrieved_text():
    row = {
        "ref_id": "r1",
        "details": {
            "parsed": {"ref_id": "r1", "title": "Una fonte"},
            "resolved": {"status": "resolved"},
            "fetch": {
                "tier": "fulltext",
                "best_source": {"url": "https://example.invalid/studi/1"},
            },
            "verification_pairs": [_pair()], "parse_review": [],
        },
    }

    html = _source_summary_html(row, TEXT, dark=False)

    heading_at = html.index(TEXT["summary_fetch_heading"])
    assert heading_at < html.index(TEXT["summary_identity"])
    section = html[heading_at:html.index(TEXT["summary_identity"])]
    assert TEXT["summary_fetch_type"] in section and TEXT["fulltext"] in section
    assert "https://example.invalid/studi/1" in section


def test_completed_panel_omits_the_retrieved_text_section_without_text():
    row = {
        "ref_id": "r1",
        "details": {
            "parsed": {"ref_id": "r1", "title": "Una fonte"},
            "resolved": {"status": "resolved"}, "fetch": {"tier": "none"},
            "verification_pairs": [_pair()], "parse_review": [],
        },
    }

    assert TEXT["summary_fetch_heading"] not in _source_summary_html(
        row, TEXT, dark=False
    )


@pytest.mark.parametrize(("overclaim", "shown", "absent"), [
    (True, "claim_outcome_overclaim", "source_outcome_partial"),
    (False, "source_outcome_partial", "claim_outcome_overclaim"),
])
def test_a_partial_is_named_overclaim_only_when_recorded(overclaim, shown, absent):
    record = {**_pair()["jury1_record"], "outcome": "partial", "overclaim": overclaim}
    pair = _pair(jury1_outcome="partial", jury1_record=record, jury2_record={"result": "accepted"})
    html = _source_summary_html(
        {"ref_id": "r1", "details": {"verification_pairs": [pair]}}, TEXT, dark=False)
    assert f">{TEXT[shown]}</span>" in html
    assert f">{TEXT[absent]}</span>" not in html
