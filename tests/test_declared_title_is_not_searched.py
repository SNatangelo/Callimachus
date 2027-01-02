#!/usr/bin/env python3
# tests/test_declared_title_is_not_searched.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A saved page's own title never links it to a reference that carries another one."""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest

from core.app.phases import fetch_needs
from core.fetch.admission import provided_fulltext
from core.infra.db.ingest_setting_storage import normalize_user_source_ingest
from core.resolve import user_sources

_BODY = "Soil erosion was measured in vineyards. " * 60
_PAGE = (
    '<html><head><meta name="citation_title" content="Soil erosion in alpine vineyards">'
    '<meta name="citation_author" content="Rossi, Marco">'
    '<meta name="citation_publication_date" content="2020"></head><body>'
    "<h1>Soil erosion in alpine vineyards</h1><p>Marco Rossi, 2020</p>"
    f"<h2>Abstract</h2><p>{_BODY}</p><h2>Methods</h2><p>{_BODY}</p></body></html>"
)
_OTHER = {"id": "r1", "ref_number": 1, "ay_surname": "Rossi", "year": "2020",
          "title": "Aspirin for the prevention of stroke in older adults"}


def _page(tmp_path: Path) -> Path:
    path = tmp_path / "soil.html"
    path.write_text(_PAGE, encoding="utf-8")
    return path


def _score(tmp_path: Path, ref: dict) -> list:
    parsed = user_sources.read_user_source(str(_page(tmp_path)), tier="abstract")
    return user_sources.scored_refs([ref], parsed)


def test_abstract_page_of_another_work_waits_for_a_person(tmp_path):
    assert _score(tmp_path, _OTHER) == ([], ["needs_manual_confirmation"])


def test_reference_without_a_title_is_not_matched_by_the_page_title(tmp_path):
    ref = {**_OTHER, "title": "", "raw_entry": "Rossi M. Journal of Studies. 2020;1:2-3."}
    assert _score(tmp_path, ref)[0] == []


def test_fulltext_folder_does_not_link_another_work(tmp_path):
    path = _page(tmp_path)
    parsed = provided_fulltext._automatic_read(path)
    match, refusal = provided_fulltext._automatic_match(parsed, path, {"r1": _OTHER}, {})
    assert match is None
    assert refusal["outcome"] == "needs_manual_confirmation"


def test_title_proved_by_resolve_still_links_the_page(tmp_path):
    view = user_sources.identity_view(
        {**_OTHER, "title": "Erosione del suolo nei vigneti alpini"},
        {"status": "resolved", "matched_title": "Soil erosion in alpine vineyards",
         "canonical_doi": "10.1234/soil"})
    candidates, _failures = _score(tmp_path, view)
    assert [(score, signal) for score, signal, _ref in candidates] == [(1.0, "title_author_year")]


def test_file_a_person_gave_to_the_reference_is_still_taken(tmp_path):
    result = user_sources.ingest_file(
        str(tmp_path / "run"), dict(_OTHER), str(_page(tmp_path)), tier="abstract")
    assert result["outcome"] == "accepted_abstract"


def test_file_an_agent_gave_to_the_reference_is_not(tmp_path):
    result = user_sources.ingest_file(
        str(tmp_path / "run"), dict(_OTHER), str(_page(tmp_path)), tier="abstract",
        supplied_by="agent:fetcher")
    assert result["outcome"] == "needs_manual_confirmation"


def _declares(ref: dict, declared: str, *, body: str = _BODY) -> str | None:
    """The refusal for a page declaring ``declared``, or None for an automatic link."""
    meta = {"title": declared, "author": "Rossi, Marco", "year": 2020}
    _signal, score, failure = user_sources.corroborate_user(ref, body, meta)
    return failure if failure or score >= 0.85 else "below_threshold"


_PAPER = "Soil erosion in alpine vineyards"


@pytest.mark.parametrize("ref", [
    {**_OTHER, "title": f"{_PAPER}: a ten-year survey of terraced slopes, rainfall and cover crops"},
    {**_OTHER, "title": "", "raw_entry": f"Rossi M. {_PAPER}. J Stud. 2020;1:2-3."},
])
def test_page_title_held_by_the_reference_counts(ref):
    assert _declares(ref, _PAPER) is None


@pytest.mark.parametrize("ref,declared", [
    ({"title": "Introduction to cancer statistics in northern Europe"}, "Introduction"),
    ({"title": "Cancer statistics in northern Europe, registry data and survival"}, "Cancer statistics"),
    # A journal or series named in an entry that has no title field.
    ({"title": "", "raw_entry": "Rossi M, Conti L, Ferrari P, Bertolini G. Journal of Alpine Soil and Water Conservation. 2020;1:2."},
     "Journal of Alpine Soil and Water Conservation"),
    ({"title": f"Reply to: {_PAPER}"}, _PAPER),
    ({"title": f"{_PAPER} revisited after ten dry summers"}, _PAPER),
    ({"title": f"{_PAPER}: a reply"}, _PAPER),
    ({"title": f"{_PAPER}, part 2"}, _PAPER + " overview, part 1"),
])
def test_page_title_the_reference_does_not_hold_whole_does_not_count(ref, declared):
    assert _declares({**_OTHER, **ref}, declared) is not None


@pytest.mark.parametrize("cited,declared", [
    (_PAPER, f"Comment on: {_PAPER}"),
    (_PAPER, f"{_PAPER}: reply"),
    (_PAPER, f"Correction to {_PAPER}"),
    (f"{_PAPER}, part 1", f"{_PAPER}, part 2"),
])
def test_page_about_the_cited_work_waits_for_a_person(cited, declared):
    ref = {**_OTHER, "title": cited}
    assert _declares(ref, declared, body=f"{declared}. {_BODY}") == "needs_manual_confirmation"


def test_two_titles_of_the_same_author_one_inside_the_other_are_not_chosen_between():
    refs = [{**_OTHER, "title": _PAPER},
            {**_OTHER, "id": "r2", "title": f"{_PAPER}: economic cost for growers"}]
    parsed = {"text": _BODY, "identity": {"title": _PAPER, "author": "Rossi", "year": 2020}}
    candidates, _failures = user_sources.scored_refs(refs, parsed)
    assert user_sources.automatic_ref(candidates, 0.85) is None


_STROKE = "Aspirin for the prevention of stroke in older adults"


@pytest.mark.parametrize("declared", [
    f"{_STROKE}: a dose response analysis",
    f"{_STROKE} as part of routine care",
    f"{_STROKE} | Cancer Letters",
    f"{_STROKE} - The Astrophysical Journal Supplement Series",
    f"{_STROKE} - Transportation Research Part C",
    f"{_STROKE} [letter]",
])
def test_ordinary_page_of_the_cited_work_is_still_linked(declared):
    assert _declares({**_OTHER, "title": _STROKE}, declared, body=_STROKE) is None


@pytest.mark.parametrize("cited,declared", [
    (_STROKE, f"Reply to: {_STROKE}"),
    (_STROKE, f"Response to {_STROKE}"),
    (_STROKE, f"Erratum: {_STROKE}"),
    (_STROKE, f"Re: {_STROKE}"),
    (_STROKE, f"{_STROKE}: authors' reply"),
    (_STROKE, f"{_STROKE} - erratum - PubMed"),
    (f"{_STROKE}, part II", f"{_STROKE}, part I"),
    (_STROKE, f"{_STROKE} - Part 2"),
])
def test_page_that_is_about_the_cited_work_scores_below_every_link(cited, declared):
    meta = {"title": declared, "author": "Rossi", "year": 2020}
    _signal, score, failure = user_sources.corroborate_user({**_OTHER, "title": cited}, declared, meta)
    assert (failure, score) == ("needs_manual_confirmation", 0.5)


@pytest.mark.parametrize("cited", [f"Reply to: {_STROKE}", f"{_STROKE}: a comment", f"{_STROKE}, part 2"])
def test_cited_reply_comment_or_part_takes_its_own_page(cited):
    assert _declares({**_OTHER, "title": cited}, cited, body=cited) is None


def test_titles_resolve_proved_count_only_for_a_page_that_declares_one():
    ref = {**_OTHER, "title": "Titolo tradotto in un'altra lingua", "alternate_titles": [_PAPER]}
    text = f"Rossi 2020. {_PAPER}. {_BODY}"
    assert user_sources.corroborate_user(ref, text, {})[2] == "needs_manual_confirmation"
    assert user_sources.corroborate_user(ref, text, {"title": _PAPER})[2] is None


def test_waiting_page_names_the_reference_of_the_same_author_and_year(tmp_path):
    folder = tmp_path / "abstracts"
    folder.mkdir()
    _page(folder)
    rows = user_sources.ingest_directory(
        str(tmp_path / "run"), {"r1": dict(_OTHER)}, str(folder), tier="abstract")
    assert [(row["outcome"], row["ref_id"], row["ref_number"]) for row in rows] == [
        ("needs_manual_confirmation", "r1", 1)]
    normalize_user_source_ingest({"fulltext": [], "abstract": rows})


def test_page_already_linked_stays_a_duplicate_on_the_next_resume(tmp_path):
    folder, run = tmp_path / "abstracts", str(tmp_path / "run")
    folder.mkdir()
    taken = user_sources.ingest_file(run, dict(_OTHER), str(_page(folder)), tier="abstract")
    assert taken["outcome"] == "accepted_abstract"
    rows = user_sources.ingest_directory(run, {"r1": dict(_OTHER)}, str(folder), tier="abstract")
    assert [(row["outcome"], row["ref_id"]) for row in rows] == [("duplicate", "r1")]
    normalize_user_source_ingest({"fulltext": [], "abstract": rows})


def test_resume_notice_says_what_to_do_with_a_waiting_page(tmp_path):
    page = tmp_path / "soil.html"
    page.write_text(_PAGE.replace("<head>", '<head><meta name="citation_title" content="Soil">'), encoding="utf-8")
    row = {"outcome": "needs_manual_confirmation", "file": str(page),
           "ref_id": "r1", "ref_number": 1, "score": 0.5}
    with mock.patch.object(fetch_needs._user_sources, "ensure_user_source_dirs",
                           return_value={"fulltext": "f", "abstract": "a"}), \
         mock.patch.object(fetch_needs._provided_fulltext, "ingest_directory", return_value=[]), \
         mock.patch.object(fetch_needs._user_sources, "ingest_directory", return_value=[row]), \
         mock.patch.object(fetch_needs, "_phase") as phase:
        fetch_needs._ingest_user_source_directories("run", {}, {})
    lines = [call.args[0] for call in phase.return_value._progress.call_args_list]
    assert lines[-1] == (
        "user source audit: abstract soil.html · needs_manual_confirmation · ref 1 · looks like "
        "reference 1, but the titles do not match; if it is that work, upload this file for "
        "reference 1 in Guided Fetch as Abstract")


@pytest.mark.parametrize("declared", [
    f"Publisher Correction: {_STROKE}",
    f"Retraction notice to {_STROKE}",
    f"Expression of concern: {_STROKE}",
    f"Commentary on {_STROKE}",
    f"Commentary: {_STROKE}",
    f"Editorial: {_STROKE}",
    f"Letter to the editor: {_STROKE}",
    f"In reply: {_STROKE}",
    f"The authors reply. {_STROKE}",
    f"{_STROKE} (Erratum)",
    f"{_STROKE} [Erratum]",
    "Authors' reply",
    "The authors' reply",
    "Reply",
    "Erratum",
    "Correction",
    "Response",
    "Editorial",
    "Authors' reply - PubMed",
])
def test_further_formulas_and_a_bare_formula_wait(declared):
    meta = {"title": declared, "author": "Rossi", "year": 2020}
    ref = {**_OTHER, "title": _STROKE}
    _signal, score, failure = user_sources.corroborate_user(ref, f"{declared}. {_STROKE}. Rossi 2020.", meta)
    assert (failure, score) == ("needs_manual_confirmation", 0.5)
    assert user_sources.corroborate_user(ref, _STROKE + " Rossi 2020", meta, assigned=True)[2] is None


@pytest.mark.parametrize("cited,declared", [
    (_STROKE, f"{_STROKE}: clinical response"),
    ("Editorial", "Editorial"),
    (f"Commentary: {_STROKE}", f"Commentary: {_STROKE}"),
])
def test_narrow_formulas_leave_these_linked(cited, declared):
    assert _declares({**_OTHER, "title": cited}, declared, body=f"{declared} {cited}") is None


def test_folder_reads_the_manifest_once_and_again_after_a_file_is_taken(tmp_path):
    folder, run = tmp_path / "abstracts", str(tmp_path / "run")
    folder.mkdir()
    for name in ("a.html", "b.html", "c.html"):
        (folder / name).write_bytes(_page(tmp_path).read_bytes())
    real = user_sources.sources.load_manifest
    with mock.patch.object(user_sources, "_already_stored", wraps=user_sources._already_stored) as stored, \
         mock.patch.object(user_sources.sources, "load_manifest", wraps=real) as load:
        user_sources.ingest_directory(run, {"r1": dict(_OTHER)}, str(folder), tier="abstract")
    assert stored.call_count == 3 and load.call_count == 1

    for name in ("a.html", "b.html"):  # two copies of a page the reference does take
        path = _page(tmp_path)
        (folder / name).write_text(path.read_text(encoding="utf-8").replace(
            "<head>", f'<head><meta name="citation_title" content="{_OTHER["title"]}">')
            .replace("<h2>Abstract</h2><p>", f"<h2>Abstract</h2><p>{_OTHER['title']}. "), encoding="utf-8")
    rows = user_sources.ingest_directory(run, {"r1": dict(_OTHER)}, str(folder), tier="abstract")
    assert [row["outcome"] for row in rows][:2] == ["accepted_abstract", "duplicate"]


def test_resume_notice_does_not_claim_a_title_the_page_lacks(tmp_path):
    path = tmp_path / "note.txt"
    path.write_text("Marco Rossi 2020. Notes.", encoding="utf-8")
    row = {"outcome": "needs_manual_confirmation", "file": str(path), "ref_id": "r1", "ref_number": 1,
           "score": 0.0}
    with mock.patch.object(fetch_needs._user_sources, "ensure_user_source_dirs",
                           return_value={"fulltext": "f", "abstract": "a"}), \
         mock.patch.object(fetch_needs._provided_fulltext, "ingest_directory", return_value=[]), \
         mock.patch.object(fetch_needs._user_sources, "ingest_directory", return_value=[row]), \
         mock.patch.object(fetch_needs, "_phase") as phase:
        fetch_needs._ingest_user_source_directories("run", {}, {})
    line = phase.return_value._progress.call_args_list[-1].args[0]
    assert "no title was found in the page to confirm it" in line and "titles do not match" not in line


@pytest.mark.parametrize("fields", [
    {"title": [_OTHER["title"]]},
    {"title": "", "raw_entry": [_OTHER["title"]]}, {"alternate_titles": [[_OTHER["title"]]]},
])
def test_a_field_that_is_not_text_is_compared_as_text(fields):
    assert _declares({**_OTHER, **fields}, _OTHER["title"], body=_OTHER["title"]) in (None, "needs_manual_confirmation")
