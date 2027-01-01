# tests/test_source_text.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
from core.parse import source_text


def test_prepare_for_verify_removes_terminal_bibliography():
    text = """Introduction
The model attends to every token.

References
[1] A cited work.
[2] Another cited work.
"""
    prepared, meta = source_text.prepare_for_verify(text)

    assert prepared == "Introduction\nThe model attends to every token."
    assert meta["bibliography_removed"] is True
    assert meta["prepared_char_count"] < meta["original_char_count"]


def test_prepare_for_verify_keeps_appendix_after_bibliography():
    text = """Body evidence.

References
[1] A cited work.

Appendix A
Additional experiment details.
"""
    prepared, meta = source_text.prepare_for_verify(text)

    assert "A cited work" not in prepared
    assert "Body evidence" in prepared
    assert "Additional experiment details" in prepared
    assert meta["bibliography_removed"] is True


def test_prepare_for_verify_does_not_remove_a_word_in_prose():
    text = "This section references earlier work but remains evidence."
    prepared, meta = source_text.prepare_for_verify(text)

    assert prepared == text
    assert meta["bibliography_removed"] is False


def test_prepare_for_verify_ignores_an_early_navigation_heading():
    body = "\n".join(f"Evidence line {index} with stable extracted prose." for index in range(900))
    text = "Navigation\nReferences\nindex\nlinks\n" + body

    prepared, meta = source_text.prepare_for_verify(text)

    assert len(prepared) > 10_000
    assert "Evidence line 899" in prepared
    assert meta["bibliography_removed"] is False
    assert meta["preparation_flags"] == []
    assert meta["preparation_version"] == source_text.PREPARATION_VERSION


def test_prepare_for_verify_reverts_catastrophic_bibliography_cut():
    entries = "\n".join(
        f"[{index}] Author{index} A, Writer B. A cited work. J Things. 2015;{index}:1-9."
        for index in range(1, 200)
    )
    text = "A short note.\nReferences\n" + entries

    prepared, meta = source_text.prepare_for_verify(text)

    assert "Author199" in prepared
    assert meta["bibliography_removed"] is False
    assert "catastrophic_bibliography_truncation" in meta["preparation_flags"]
    assert "bibliography_removal_reverted" in meta["preparation_flags"]


def test_prepare_for_verify_keeps_genuine_trailing_bibliography_removal():
    body = "\n".join(f"Body paragraph {index} contains source evidence." for index in range(150))
    text = body + "\n\nReferences\n[1] First source.\n[2] Second source.\n"

    prepared, meta = source_text.prepare_for_verify(text)

    assert "First source" not in prepared
    assert "Body paragraph 149" in prepared
    assert meta["bibliography_removed"] is True
    assert meta["preparation_flags"] == []


def test_prepare_for_verify_reverts_catastrophic_boilerplate_cleanup(monkeypatch):
    text = "\n".join(
        f"Extracted evidence line {index} remains part of the source."
        for index in range(500)
    )
    monkeypatch.setattr(
        source_text.boilerplate, "boilerplate_lines", lambda _text: {"header"}
    )
    monkeypatch.setattr(
        source_text.boilerplate, "strip_page_breaks",
        lambda _text, _furniture: "tiny fragment",
    )

    prepared, meta = source_text.prepare_for_verify(text)

    assert prepared == text
    assert "catastrophic_boilerplate_truncation" in meta["preparation_flags"]
    assert "boilerplate_removal_reverted" in meta["preparation_flags"]
    assert meta["boilerplate_lines_detected"] == 1
    assert meta["boilerplate_lines_removed"] == 0


def test_prepare_for_verify_reverts_catastrophic_pdf_postprocess(monkeypatch):
    from core.parse.extractors import pdf as pdf_extractor

    text = "\n".join(
        f"Extracted PDF evidence line {index} remains part of the source."
        for index in range(500)
    )
    monkeypatch.setattr(
        pdf_extractor,
        "postprocess",
        lambda _text, _meta, **_kwargs: "tiny fragment",
    )

    prepared, meta = source_text.prepare_for_verify(
        text, format_hint="pymupdf"
    )

    assert prepared == text
    assert "catastrophic_pdf_postprocess_truncation" in meta["preparation_flags"]
    assert "pdf_postprocess_reverted" in meta["preparation_flags"]
    assert meta["pdf_postprocess_applied"] is False


def test_fetch_rechecks_quality_after_preparation(monkeypatch, tmp_path):
    from core.fetch.storage import fetch_store

    monkeypatch.setattr(
        fetch_store._source_text,
        "prepare_for_verify",
        lambda _text, format_hint=None: (
            "tiny prepared fragment",
            {
                "preparation_version": "test",
                "prepared_char_count": 22,
                "preparation_flags": [],
            },
        ),
    )
    monkeypatch.setattr(
        fetch_store,
        "_prepared_text_quality",
        lambda text: text.startswith("healthy native"),
    )
    result = fetch_store.try_store_fulltext(
        str(tmp_path),
        {"id": "r1", "ref_number": 1, "title": "A source"},
        {},
        "healthy native extraction",
        method="openalex",
        source_ref="https://example.org/source",
    )
    assert result["status"] == "quality_error"
    assert result["reason_code"] == "prepared_source_below_quality_threshold"
    assert result["preparation"]["native_quality_ok"] is True
    assert result["preparation"]["prepared_quality_ok"] is False


def test_fetch_never_stores_fulltext_when_prepared_quality_is_false(
    monkeypatch, tmp_path
):
    from core.fetch.storage import fetch_store

    stored = []
    identity_probes = []
    monkeypatch.setattr(fetch_store, "_prepared_text_quality", lambda _text: False)
    monkeypatch.setattr(
        fetch_store,
        "_store_prepared_fulltext",
        lambda *args, **kwargs: stored.append((args, kwargs)),
    )
    monkeypatch.setattr(
        fetch_store._sources,
        "corroborate",
        lambda ref, text, resolve=None, **_kwargs: ("doi", 1.0),
    )
    monkeypatch.setattr(
        fetch_store._sources,
        "document_identity_probe",
        lambda *args, **kwargs: (
            identity_probes.append((args, kwargs))
            or {
                "ok": True,
                "decision": "confirmed",
                "reason": "identity confirmed",
                "expected_title_source": "citation",
                "author_ok": None,
            }
        ),
    )

    result = fetch_store.try_store_fulltext(
        str(tmp_path),
        {"id": "r1", "ref_number": 1, "title": "A source"},
        {},
        "tiny",
        method="openalex",
        source_ref="https://example.org/source",
    )

    assert result["status"] == "quality_error"
    assert result["reason_code"] == "source_below_quality_threshold"
    assert result["identity_probe"]["decision"] == "confirmed"
    assert len(identity_probes) == 1
    assert stored == []
