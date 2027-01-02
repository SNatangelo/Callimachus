# tests/test_browser_capture_page_doi.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""A page with another DOI, accepted once by the user in the browser: from the
confirmation in the panel to the source stored for the report."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import tests.test_provided_fulltext as pf
from core.app.browser_capture import queue_task_capture
from core.app.fetch.answers import _guided_fetch_rejection_error
from core.app.guided_fetch import GuidedFetchController
from core.fetch.admission import identity_warnings as iw
from core.gui.guided.identity_warning_confirm import with_accepted_warnings
from core.gui.guided.labels import _OCR_DEFAULT as GUI_LABELS
from core.gui.guided.preflight_mutation import captured_source_payload
from core.infra.db import RunRepository
from core.infra.db.task_storage import _FETCH_REFERENCE_FIELDS
from tests.test_browser_capture import _message, _service, _upload, work_area  # noqa: F401

REF = pf.ARTICLE_REF
CITED = pf.ARTICLE_DOI
PAGE = pf.OTHER_DOI
BODY = "The study describes deterministic measurements and reproducible analysis. " * 80
NO_DOI = f"{REF['title']}\nJane Doe\n2024\n" + BODY
SHOWS_PAGE_DOI = f"{REF['title']}\nJane Doe\n2024\ndoi:{PAGE}\n" + BODY


@pytest.fixture
def capture(work_area):  # noqa: F811
    """A run waiting for the cited work, and a page captured for it."""
    run_dir = str(work_area / "run")
    repo = RunRepository.create(
        run_dir, run_id="page-doi", input_path="paper.pdf", input_sha256="input",
        accuracy="standard", style=None, model_id=None, http_profile=None,
        challenge_mode=None, fixture_fingerprint="page-doi",
    )
    repo.replace_parse_payload(claims=[], references=[dict(REF)], citations=[])
    repo.upsert_resolve_result(REF["id"], {
        "status": "resolved", "via": "fixture", "matched_title": REF["title"], "attempts": [],
    })
    reference = repo.get_reference(REF["id"])
    task_id = f"fetch:{REF['id']}"
    repo.create_task(task_id=task_id, slot="fetch", ref_id=REF["id"], task_payload={
        "kind": "fetch", "status": "pending", "answer": None,
        "ref_id": REF["id"], "ref_number": 1,
        "reference": {key: getattr(reference, key) for key in _FETCH_REFERENCE_FIELDS},
        "source_identity": {
            "reference_status_tag": None, "fabrication_risk": None, "tag_reason": None,
            "matched_title": REF["title"], "metadata_match": None,
        },
        "instructions": "Supply a source.",
    })
    repo.close()
    service = _service(work_area)
    request = queue_task_capture(run_dir, REF["id"], service=service)

    def send(text=NO_DOI, *, metadata=None, reason="Selected by the user.", tier="fulltext",
             file_name="page.txt", **fields):
        uploaded = _upload(
            service, text.encode(), request_id=request["request_id"], file_name=file_name)
        return service.handle_message(_message(
            "task_confirm", request_id=request["request_id"],
            capture_id=uploaded["capture_id"], source_tier=tier, reason=reason,
            metadata=metadata or {}, **fields,
        ))

    def queued():
        return service.pending_task_captures(run_dir=run_dir)

    return SimpleNamespace(
        run_dir=run_dir, service=service, task_id=task_id, send=send, queued=queued)


class _Window:
    """The desktop window: what the Fetch action recorded, and the user's answer."""

    def __init__(self, *rejected, answer=True, refusal=None):
        message = str(_guided_fetch_rejection_error(refusal, {})) if refusal else (
            f"outcome={iw.REJECTION_OUTCOME}; warnings={','.join(rejected)}; reason=x")
        tasks = [{"last_error": {"stage": "fetch_answer_ingest", "message": message}}]
        entry = {"ref_id": REF["id"], "fetch": {"pending_tasks": tasks if rejected or refusal else []}}
        self._model = SimpleNamespace(entry=lambda _ref: entry)
        self.asked = []
        self._answer = answer

    def _application_modal_question(self, _title, text):
        self.asked.append(text)
        return self._answer


def _payload(queued):
    return captured_source_payload(queued, queued["file_path"], queued["source_tier"])


def _stored(run_dir):
    repo = RunRepository.open_readonly(run_dir)
    try:
        return repo.source_manifest_payload()["entries"]
    finally:
        repo.close()


def _admit(capture, answer):
    """Admit an answer as Fetch does."""
    from core.app.fetch import answers

    return answers._admit_controlled_fetch_answer(
        capture.run_dir, ref_id=REF["id"], answer=answer, origin="user",
        supplied_by="user", supplied_via="controlled_task_answer:guided",
    )


def _proceed(capture, payload):
    """Stage and submit as the window does, then admit the answer."""
    window = _Window()
    payload = with_accepted_warnings(window, GUI_LABELS, REF["id"], payload)
    assert window.asked == []
    controller = GuidedFetchController(capture.run_dir)
    controller.stage_source(REF["id"], payload)
    assert controller.proceed()["proceeded"] is True
    repo = RunRepository.open_readonly(capture.run_dir)
    try:
        answer = repo.task_view(capture.task_id)["answer"]
    finally:
        repo.close()
    return _admit(capture, answer)


def test_the_host_announces_the_confirmation_field(capture):
    reply = capture.service.handle_message(_message("hello"))
    assert reply["result"]["capabilities"]["confirmed_page_doi"] is True


@pytest.mark.parametrize("value", [PAGE, f"https://doi.org/{PAGE.upper()}", f"doi: {PAGE}", f"{PAGE}).,;"])
def test_a_confirmed_page_doi_is_queued_as_accepted(capture, value):
    reply = capture.send(confirmed_page_doi=value, metadata={"note": "Preprint"})
    assert reply["ok"], reply
    queued, = capture.queued()
    assert queued["confirmed_page_doi"] == PAGE
    assert queued["metadata"]["note"] == "Preprint"
    assert queued["operator_reason"].endswith("Selected by the user.")
    assert _payload(queued)["accepted_identity_warnings"] == [iw.FOREIGN_IDENTIFIER]


@pytest.mark.parametrize("value, message", [
    (CITED, "does not differ"),
    (f"https://doi.org/{CITED.upper()}", "does not differ"),
    (f"DOI:{CITED}", "does not differ"),
    (f"{CITED}.", "does not differ"),
    (f"{CITED});", "does not differ"),
    ("not a doi", "not a valid DOI"),
    ("10.1234/with a space", "not a valid DOI"),
    ("", "not a valid DOI"),
    (True, "not a valid DOI"),
    ([PAGE], "not a valid DOI"),
])
def test_an_equal_or_malformed_doi_confirms_nothing(capture, value, message):
    reply = capture.send(confirmed_page_doi=value)
    assert not reply["ok"] and message in str(reply), reply
    assert capture.queued() == []


def test_a_confirmation_that_contradicts_the_metadata_is_refused(capture):
    reply = capture.send(confirmed_page_doi=PAGE, metadata={"doi": "10.1234/third"})
    assert not reply["ok"], reply
    assert capture.queued() == []


def test_a_doi_keeps_the_brackets_that_belong_to_it(capture):
    assert capture.send(confirmed_page_doi="10.1016/S0140-6736(05).")["ok"]
    queued, = capture.queued()
    assert queued["confirmed_page_doi"] == "10.1016/s0140-6736(05)"


@pytest.mark.parametrize("end", [".", ",", ";", ")", ")."])
def test_the_cited_doi_with_trailing_punctuation_is_no_other_doi(capture, end):
    assert capture.send(metadata={"doi": CITED + end})["ok"]
    result = _proceed(capture, _payload(*capture.queued()))
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert not entry.get("accepted_identity_warnings")


def test_the_recorded_reason_cannot_stand_for_the_field(capture):
    reply = capture.send(
        metadata={"doi": PAGE}, reason=f"The user accepted the page DOI {PAGE}. Selected.")
    assert not reply["ok"], reply
    assert capture.queued() == []


def test_a_differing_doi_without_the_confirmation_is_refused_at_staging(capture):
    assert capture.send(metadata={"doi": PAGE})["ok"]
    queued, = capture.queued()
    assert queued["confirmed_page_doi"] is None
    payload = _payload(queued)
    assert "accepted_identity_warnings" not in payload
    with pytest.raises(ValueError, match="doi conflicts"):
        GuidedFetchController(capture.run_dir).stage_source(REF["id"], payload)


def test_a_document_showing_the_page_doi_is_stored_after_the_one_confirmation(capture):
    assert capture.send(SHOWS_PAGE_DOI, confirmed_page_doi=PAGE)["ok"]
    result = _proceed(capture, _payload(*capture.queued()))
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert entry["accepted_identity_warnings"] == iw.FOREIGN_IDENTIFIER


def test_a_document_that_does_not_show_the_page_doi_carries_the_same_caveat(capture):
    assert capture.send(confirmed_page_doi=PAGE, metadata={"note": "Preprint"})["ok"]
    payload = _payload(*capture.queued())
    result = _proceed(capture, payload)
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert entry["accepted_identity_warnings"] == iw.FOREIGN_IDENTIFIER
    assert entry["identity_note"] == iw.identity_note((iw.FOREIGN_IDENTIFIER,))
    # The page describes itself: its DOI never becomes the one of the cited work.
    repo = RunRepository.open_readonly(capture.run_dir)
    try:
        assert repo.get_reference(REF["id"]).doi == CITED
    finally:
        repo.close()


@pytest.mark.parametrize("metadata", [None, {"doi": CITED}])
def test_the_right_document_after_a_yes_on_the_desktop_carries_no_caveat(capture, metadata):
    assert capture.send(metadata=metadata)["ok"]
    window = _Window(iw.FOREIGN_IDENTIFIER)
    payload = with_accepted_warnings(window, GUI_LABELS, REF["id"], _payload(*capture.queued()))
    assert len(window.asked) == 1
    result = _proceed(capture, payload)
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert not entry.get("accepted_identity_warnings")
    assert entry["identity_note"] == iw.identity_note(())


THIRD = "10.5555/third.work"
FOREIGN_FILES = {
    "third identifier": f"{REF['title']}\nJane Doe\n2024\ndoi:{THIRD}\n" + BODY,
    "another work": "Migration of arctic seabirds\nRobert Smith\n2019\n"
                    + "The colonies were counted from the cliffs every summer. " * 80,
}


def _html(doi):
    return (
        f'<html><head><meta name="citation_title" content="{REF["title"]}">'
        f'<meta name="citation_author" content="Jane Doe"><meta name="citation_doi" content="{doi}">'
        f"</head><body><article><h1>{REF['title']}</h1><p>Jane Doe 2024</p>"
        + "".join(f"<h2>{head}</h2><p>{BODY}</p>" for head in ("Introduction", "Methods", "Results"))
        + "</article></body></html>"
    )


@pytest.mark.parametrize("text, file_name", [
    *((text, "page.txt") for text in FOREIGN_FILES.values()), (_html(THIRD), "page.html"),
], ids=[*FOREIGN_FILES, "third identifier in a page"])
def test_the_confirmation_covers_the_page_doi_only(capture, text, file_name):
    """What it does not cover is refused, asked on the desktop and kept with the caveat."""
    assert capture.send(text, confirmed_page_doi=PAGE, file_name=file_name)["ok"]
    payload = _payload(*capture.queued())
    result = _proceed(capture, payload)
    assert result["outcome"] == iw.REJECTION_OUTCOME, result
    assert result["warnings"] == [iw.FOREIGN_IDENTIFIER]
    assert _stored(capture.run_dir) == []

    declined = _Window(refusal=result, answer=False)
    assert with_accepted_warnings(declined, GUI_LABELS, REF["id"], payload) == payload
    assert len(declined.asked) == 1
    accepted = with_accepted_warnings(_Window(refusal=result), GUI_LABELS, REF["id"], payload)
    result = _admit(capture, accepted)
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert entry["accepted_identity_warnings"] == iw.FOREIGN_IDENTIFIER


def test_a_page_that_declares_the_confirmed_doi_asks_nothing_more(capture):
    assert capture.send(_html(PAGE), confirmed_page_doi=PAGE, file_name="page.html")["ok"]
    result = _proceed(capture, _payload(*capture.queued()))
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert entry["accepted_identity_warnings"] == iw.FOREIGN_IDENTIFIER


def test_the_same_document_without_the_confirmation_is_refused(capture):
    assert capture.send(SHOWS_PAGE_DOI)["ok"]
    result = _proceed(capture, _payload(*capture.queued()))
    assert result["outcome"] == iw.REJECTION_OUTCOME, result
    assert result["warnings"] == [iw.FOREIGN_IDENTIFIER]
    assert _stored(capture.run_dir) == []


def test_the_desktop_asks_only_for_the_other_warnings():
    payload = {"identity_attested": True, "accepted_identity_warnings": [iw.FOREIGN_IDENTIFIER]}
    same = _Window(iw.FOREIGN_IDENTIFIER)
    assert with_accepted_warnings(same, GUI_LABELS, "r1", payload) == payload
    assert same.asked == []
    other = _Window(iw.FOREIGN_IDENTIFIER, iw.SUSPECTED_FABRICATED)
    assert with_accepted_warnings(other, GUI_LABELS, "r1", payload)["accepted_identity_warnings"] == [
        iw.FOREIGN_IDENTIFIER, iw.SUSPECTED_FABRICATED]
    asked, = other.asked
    assert GUI_LABELS["guided_fetch_identity_warning_suspected_fabricated"] in asked
    assert GUI_LABELS["guided_fetch_identity_warning_foreign_identifier"] not in asked
    declined = _Window(iw.SUSPECTED_FABRICATED, answer=False)
    assert with_accepted_warnings(declined, GUI_LABELS, "r1", payload) == payload


def _abstract(identifiers, opening=f"{REF['title']}\nJane Doe 2024"):
    return f"{opening}\n{identifiers}\n\nAbstract\n{BODY[:700]}\n"


@pytest.mark.parametrize("text", [
    _abstract(f"doi:{PAGE}"), _abstract(""), _abstract(f"doi:{CITED}"),
    _abstract("", "Migration of arctic seabirds\nRobert Smith 2019"),
], ids=["page doi", "no identifier", "cited doi", "another work, no identifier"])
def test_an_abstract_from_the_accepted_page_is_warned_and_kept_out_of_the_library(capture, text):
    assert capture.send(text, tier="abstract", confirmed_page_doi=PAGE)["ok"]
    result = _proceed(capture, _payload(*capture.queued()))
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert entry["accepted_identity_warnings"] == iw.FOREIGN_IDENTIFIER
    assert entry["identity_note"] == iw.identity_note((iw.FOREIGN_IDENTIFIER,))
    assert entry["library_skip_reason"] == "identity_warning_accepted"


@pytest.mark.parametrize("identifiers", [f"doi:{THIRD}", f"doi:{PAGE} PMID: 123"])
def test_an_abstract_with_another_identifier_is_asked_on_the_desktop(capture, identifiers):
    assert capture.send(_abstract(identifiers), tier="abstract", confirmed_page_doi=PAGE)["ok"]
    payload = _payload(*capture.queued())
    result = _proceed(capture, payload)
    assert result["outcome"] == iw.REJECTION_OUTCOME, result
    assert result["warnings"] == [iw.FOREIGN_IDENTIFIER]
    assert _stored(capture.run_dir) == []

    window = _Window(refusal=result)
    accepted = with_accepted_warnings(window, GUI_LABELS, REF["id"], payload)
    assert len(window.asked) == 1
    result = _admit(capture, accepted)
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert entry["library_skip_reason"] == "identity_warning_accepted"


def test_an_abstract_without_the_confirmation_carries_no_caveat(capture):
    assert capture.send(_abstract(""), tier="abstract")["ok"]
    payload = _payload(*capture.queued())
    assert "accepted_identity_warnings" not in payload and "source_metadata" not in payload
    result = _proceed(capture, payload)
    assert result["status"] == "stored", result
    entry, = _stored(capture.run_dir)
    assert not entry.get("accepted_identity_warnings")
    assert entry.get("library_skip_reason") != "identity_warning_accepted"
