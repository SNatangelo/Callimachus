# core/infra/db/task_storage_answer.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed task answer normalization, persistence and projection."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote, urlparse

from core.infra.db.task_storage_values import (
    JsonDict,
    _dense,
    _exact,
    _mapping,
    _nonempty_text,
    _nullable_text,
    _sanitize,
)


_OCR_SCAN_SOURCE_REF_RE = re.compile(
    r"^urn:callimachus:ocr-scan:sha256:[0-9a-f]{64}$"
)
_OCR_SCAN_ATTACHMENT_MARKER = "#callimachus-scan-attachment="
_ANSWER_TABLES = (
    "task_fetch_answers",
    "task_browser_answer_states",
    "task_research_answer_states",
    "task_manual_parse_review_answers",
    "task_source_identity_attestation_answers",
)
_SOURCE_METADATA_SCALAR_FIELDS = (
    "type", "entry_type", "source_kind", "title", "subtitle", "journal",
    "journal_abbrev", "volume", "issue", "pages", "page_start", "page_end",
    "article_number", "year", "publication_date", "booktitle", "publisher",
    "publisher_place", "edition", "series", "chapter", "url", "website",
    "site_name", "access_date", "abstract", "language", "note", "raw_entry",
    "doi", "pmid", "pmcid", "arxiv_id", "isbn", "issn",
)
_SOURCE_METADATA_TEXT_FIELDS = tuple(
    field for field in _SOURCE_METADATA_SCALAR_FIELDS if field != "year"
)
_SOURCE_METADATA_INPUT_FIELDS = frozenset({
    *_SOURCE_METADATA_SCALAR_FIELDS, "authors", "author_names", "editors",
    "container_title",
})


def _source_answer(value: JsonDict, label: str, *, ref_id_required: bool) -> JsonDict:
    allowed = {"found", "file_path", "text", "url", "source_tier", "disposition", "guided_fetch", "identity_attested", "ocr_scan_file_path", "source_metadata", "accepted_identity_warnings"} | ({"ref_id"} if ref_id_required else set())
    required = {"found"} | ({"ref_id"} if ref_id_required else set())
    if set(value) - allowed or not required <= set(value):
        raise ValueError(f"{label} has an unsupported shape")
    if type(value["found"]) is not bool:
        raise ValueError(f"{label}.found must be boolean")
    source_fields = [field for field in ("file_path", "text") if field in value]
    source_tier = value.get("source_tier", "fulltext")
    if source_tier not in {"fulltext", "abstract"}:
        raise ValueError(f"{label}.source_tier is invalid")
    disposition = value.get("disposition", "provided" if value["found"] else "not_found")
    if disposition not in {"provided", "not_found", "user_waived"}:
        raise ValueError(f"{label}.disposition is invalid")
    guided_fetch = value.get("guided_fetch", False)
    if type(guided_fetch) is not bool:
        raise ValueError(f"{label}.guided_fetch must be boolean")
    identity_attested = value.get("identity_attested", False)
    if type(identity_attested) is not bool:
        raise ValueError(f"{label}.identity_attested must be boolean")
    unconfirmed_ocr = (
        guided_fetch and value["found"] and not identity_attested
        and "ocr_scan_file_path" in value
    )
    if identity_attested != bool(guided_fetch and value["found"]) and not unconfirmed_ocr:
        raise ValueError(f"{label}.identity_attested requires guided_fetch=true and found=true")
    if disposition == "user_waived" and not guided_fetch:
        raise ValueError(f"{label}.user_waived requires guided_fetch=true")
    if not value["found"] and guided_fetch and disposition != "user_waived":
        raise ValueError(f"{label} guided found=false requires user_waived")
    if value["found"]:
        if len(source_fields) != 1:
            raise ValueError(f"{label} requires exactly one source value")
        if disposition != "provided":
            raise ValueError(f"{label} found=true requires disposition=provided")
    elif source_fields or source_tier != "fulltext" or disposition == "provided":
        raise ValueError(f"{label} found=false has an invalid disposition or source")
    source_kind = "none"
    source_value = None
    if source_fields:
        source_kind = source_fields[0]
        source_value = _nonempty_text(value[source_kind], f"{label}.{source_kind}")
    if source_tier == "abstract" and source_kind != "file_path":
        raise ValueError(f"{label} abstract sources require file_path")
    url_present = "url" in value
    url = None
    if url_present:
        url = _nonempty_text(value["url"], f"{label}.url")
    ocr_scan_file_path = None
    if "ocr_scan_file_path" in value:
        ocr_scan_file_path = _nonempty_text(
            value["ocr_scan_file_path"], f"{label}.ocr_scan_file_path",
        )
        if Path(ocr_scan_file_path).suffix.lower() != ".pdf":
            raise ValueError(f"{label}.ocr_scan_file_path must name a PDF")
        if not guided_fetch or source_tier != "fulltext":
            raise ValueError(
                f"{label}.ocr_scan_file_path requires guided full-text Fetch"
            )
        if value["found"]:
            if (
                source_kind != "file_path"
                or Path(source_value or "").suffix.lower() != ".txt"
                or not _OCR_SCAN_SOURCE_REF_RE.fullmatch(url or "")
            ):
                raise ValueError(
                    f"{label}.ocr_scan_file_path requires hash-bound OCR text"
                )
            scan_digest = _sha256_file(ocr_scan_file_path)
            if scan_digest is None or not url.endswith(scan_digest):
                raise ValueError(
                    f"{label}.ocr_scan_file_path hash does not match its OCR URN"
                )
            url = f"{url}{_OCR_SCAN_ATTACHMENT_MARKER}{quote(ocr_scan_file_path, safe='')}"
            url_present = True
        elif (
            disposition != "user_waived"
            or source_fields
            or url_present
        ):
            raise ValueError(
                f"{label}.ocr_scan_file_path on a waiver requires no source answer"
            )
        else:
            scan_digest = _sha256_file(ocr_scan_file_path)
            if scan_digest is None:
                raise ValueError(f"{label}.ocr_scan_file_path is unavailable")
            url = (
                f"urn:callimachus:guided-ocr-skip:sha256:{scan_digest}"
                f"{_OCR_SCAN_ATTACHMENT_MARKER}{quote(ocr_scan_file_path, safe='')}"
            )
            url_present = True
    out = {
        "found": value["found"], "source_kind": source_kind,
        "source_value": source_value, "url_present": url_present, "url": url,
        "source_tier": source_tier, "disposition": disposition,
        "guided_fetch": guided_fetch,
        "identity_attested": identity_attested,
        "accepted_identity_warnings": _accepted_warnings(value, label, identity_attested),
    }
    if "source_metadata" in value:
        metadata = _normalize_source_metadata(
            value["source_metadata"], label,
            guided_fetch=guided_fetch,
            found=value["found"],
            source_kind=source_kind,
            source_tier=source_tier,
            identity_attested=identity_attested,
        )
        if metadata is not None:
            out["source_metadata"] = metadata
    if ref_id_required:
        out["ref_id"] = _nonempty_text(value["ref_id"], f"{label}.ref_id")
    return out


def _accepted_warnings(value: JsonDict, label: str, identity_attested: bool) -> str | None:
    """The identity warnings an attested answer accepts, as their stored column value."""
    if "accepted_identity_warnings" not in value:
        return None
    from core.fetch.admission import identity_warnings

    try:
        codes = identity_warnings.validated(value["accepted_identity_warnings"])
    except ValueError as exc:
        raise ValueError(f"{label}.{exc}") from None
    if codes and not identity_attested:
        raise ValueError(f"{label}.accepted_identity_warnings requires an attested source")
    return ",".join(codes) or None


def _normalize_source_metadata(
    value: Any, label: str, *, guided_fetch: bool, found: bool,
    source_kind: str, source_tier: str, identity_attested: bool,
) -> JsonDict | None:
    if not isinstance(value, dict):
        raise ValueError(f"{label}.source_metadata must be an object")
    unknown = set(value) - _SOURCE_METADATA_INPUT_FIELDS
    if unknown:
        raise ValueError(
            f"{label}.source_metadata has unsupported bibliographic fields"
        )
    if not (
        guided_fetch and found and source_kind == "file_path"
        # An abstract carries at most the DOI of the page the user accepted.
        and (source_tier == "fulltext" or set(value) <= {"doi"}) and identity_attested
    ):
        raise ValueError(
            f"{label}.source_metadata requires a human-confirmed full-text file"
        )
    for key, raw in value.items():
        if isinstance(raw, str):
            limit = 100_000 if key in {"abstract", "raw_entry"} else 4_000
            if len(raw) > limit or "\x00" in raw:
                raise ValueError(f"{label}.source_metadata.{key} is invalid")
        elif isinstance(raw, (list, tuple)):
            if len(raw) > 500:
                raise ValueError(f"{label}.source_metadata.{key} has too many entries")
            for person in raw:
                if isinstance(person, str) and (len(person) > 512 or "\x00" in person):
                    raise ValueError(f"{label}.source_metadata.{key} contains invalid text")
                if isinstance(person, dict) and any(
                    not isinstance(item, str) or len(item) > 512 or "\x00" in item
                    for item in person.values()
                ):
                    raise ValueError(f"{label}.source_metadata.{key} contains invalid text")
    from core.app.library.catalog_metadata import _normalize_metadata

    try:
        normalized = _normalize_metadata(value, {})
    except (TypeError, ValueError):
        raise ValueError(f"{label}.source_metadata is invalid") from None
    result = {
        field: normalized.get(field)
        for field in _SOURCE_METADATA_SCALAR_FIELDS
        if normalized.get(field) not in (None, "")
    }
    for field in ("authors", "editors"):
        people = normalized.get(field) or []
        if people:
            result[field] = people
    return result or None


def _replace_source_metadata(
    conn: sqlite3.Connection, answer_id: str, item_order: int,
    metadata: Mapping[str, Any] | None,
) -> None:
    if not metadata:
        return
    columns = ("answer_id", "item_order", *_SOURCE_METADATA_SCALAR_FIELDS)
    values = [answer_id, item_order, *(metadata.get(field) for field in _SOURCE_METADATA_SCALAR_FIELDS)]
    conn.execute(
        "INSERT INTO task_fetch_answer_source_metadata("
        + ",".join(f'"{field}"' for field in columns)
        + ") VALUES(" + ",".join("?" for _ in columns) + ")",
        values,
    )
    for role, field in (("author", "authors"), ("editor", "editors")):
        for ordinal, person in enumerate(metadata.get(field) or []):
            conn.execute(
                "INSERT INTO task_fetch_answer_source_metadata_people("
                "answer_id,item_order,role,ordinal,name,given,family,particle,suffix,literal,orcid"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    answer_id, item_order, role, ordinal, person["name"],
                    person.get("given"), person.get("family"),
                    person.get("particle"), person.get("suffix"),
                    person.get("literal"), person.get("orcid"),
                ),
            )


def _read_source_metadata(
    conn: sqlite3.Connection, answer_id: str, item_order: int,
) -> JsonDict | None:
    row = conn.execute(
        "SELECT * FROM task_fetch_answer_source_metadata WHERE answer_id=? AND item_order=?",
        (answer_id, item_order),
    ).fetchone()
    if row is None:
        return None
    metadata = {
        field: row[field]
        for field in _SOURCE_METADATA_SCALAR_FIELDS
        if row[field] is not None
    }
    people = list(conn.execute(
        "SELECT role,ordinal,name,given,family,particle,suffix,literal,orcid "
        "FROM task_fetch_answer_source_metadata_people "
        "WHERE answer_id=? AND item_order=? ORDER BY role,ordinal",
        (answer_id, item_order),
    ))
    for role, field in (("author", "authors"), ("editor", "editors")):
        metadata[field] = [
            {
                key: person[key] for key in (
                    "name", "given", "family", "particle", "suffix", "literal", "orcid",
                ) if person[key] is not None
            }
            for person in people if person["role"] == role
        ]
        if not metadata[field]:
            metadata.pop(field)
    return metadata


def _sha256_file(path: str) -> str | None:
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _finding_claim_ids(item: Any, asked: list[str]) -> list[str]:
    """The claims a finding is about: some of the task's, each named once."""
    claim_ids = item.get("claim_ids") if isinstance(item, Mapping) else None
    if not isinstance(claim_ids, list) or not all(isinstance(value, str) for value in claim_ids):
        raise ValueError("Web Research finding needs claim_ids, a list of the task's claim ids")
    listed = f"(its claims: {', '.join(asked)})"
    if not claim_ids:
        raise ValueError(f"Web Research finding names no claim of this task {listed}")
    for value in claim_ids:
        if value not in asked:
            raise ValueError(f"Web Research finding: {value} is not a claim of this task {listed}")
    if len(set(claim_ids)) != len(claim_ids):
        raise ValueError("Web Research finding names a claim twice")
    return claim_ids


def normalize_task_answer(
    conn: sqlite3.Connection,
    task_row: Mapping[str, Any],
    payload: JsonDict,
    *,
    task_spec: JsonDict | None = None,
) -> JsonDict:
    """Validate a task answer against the task's closed subtype contract."""
    value = _sanitize(_mapping(payload, "task answer"))
    kind = task_row["task_kind"]
    if kind == "source_identity_attestation":
        value = _mapping(payload, "source identity attestation answer")
        detail = conn.execute(
            """
            SELECT target_sha256
            FROM task_source_identity_attestation_details WHERE task_id=?
            """,
            (task_row["task_id"],),
        ).fetchone()
        if (
            detail is None
            or set(value) != {"action", "target_sha256", "reason"}
            or value.get("action") not in {
                "attest_identity", "keep_unverified",
            }
            or value.get("target_sha256") != detail["target_sha256"]
        ):
            raise ValueError("source identity attestation answer is invalid")
        return {
            "kind": kind,
            "action": value["action"],
            "target_sha256": detail["target_sha256"],
            "reason": _nonempty_text(
                value.get("reason"), "source identity attestation reason",
            ),
        }
    if kind == "manual_parse_review":
        value = _mapping(payload, "manual Parse review answer")
        detail = conn.execute("SELECT * FROM task_manual_parse_review_details WHERE task_id=?", (task_row["task_id"],)).fetchone()
        if detail is None:
            raise ValueError("manual Parse review details are unavailable")
        action = value.get("action")
        legal = ({"no_sources", "split_sources", "keep_ambiguous"} if detail["review_kind"] == "footnote_source_review" else {"correct_identity", "keep_ambiguous"} if detail["review_kind"] == "reference_identity_review" else {"select_reference", "keep_unresolved"} if detail["review_kind"] == "citation_reference_review" else {"select_claim", "keep_unresolved"}) | {"skip_review"}
        if action not in legal or value.get("target_sha256") != detail["target_sha256"]:
            raise ValueError("manual Parse review action or target hash is invalid")
        if action == "skip_review":
            expected = {"action", "target_sha256", "reason"}
            if set(value) != expected:
                raise ValueError("skip_review requires an explicit reason and target hash")
            return {
                "kind": kind,
                "action": action,
                "target_sha256": detail["target_sha256"],
                "reason": _nonempty_text(value["reason"], "manual Parse review reason"),
                "sources": [],
                "title": None,
                "doi": None,
                "selected_ref_id": None,
                "selected_claim_id": None,
            }
        raw_reason = value.get("reason", "")
        reason = (
            ""
            if isinstance(raw_reason, str) and not raw_reason.strip()
            else _nonempty_text(raw_reason, "manual Parse review reason")
        )
        if detail["review_kind"] in {"citation_reference_review", "reference_claim_review"}:
            expected = {"action", "target_sha256"} | ({"ref_id"} if action == "select_reference" else {"claim_id"} if action == "select_claim" else set())
            if frozenset(value) not in {frozenset(expected), frozenset(expected | {"reason"})}:
                raise ValueError("citation attribution answer has an unsupported shape")
            selected = value.get("ref_id") or value.get("claim_id")
            if selected is not None:
                column = "candidate_ref_id" if action == "select_reference" else "candidate_claim_id"
                candidates = {x[0] for x in conn.execute(f"SELECT {column} FROM task_manual_parse_review_candidates WHERE task_id=?", (task_row["task_id"],))}
                if selected not in candidates:
                    raise ValueError("citation attribution selection is outside the candidate set")
            return {"kind": kind, "action": action, "target_sha256": detail["target_sha256"], "reason": reason, "sources": [], "title": None, "doi": None, "selected_ref_id": selected if action == "select_reference" else None, "selected_claim_id": selected if action == "select_claim" else None}
        if action == "split_sources":
            expected = {"action", "target_sha256", "source_texts"}
            if frozenset(value) not in {frozenset(expected), frozenset(expected | {"reason"})} or not isinstance(value["source_texts"], list) or len(value["source_texts"]) < 2:
                raise ValueError("split_sources requires at least two source_texts")
            sources = [_nonempty_text(item, "split source", exact=True) for item in value["source_texts"]]
            if len(set(sources)) != len(sources): raise ValueError("split source is duplicated")
            return {"kind": kind, "action": action, "target_sha256": detail["target_sha256"], "reason": reason, "sources": sources, "title": None, "doi": None, "selected_ref_id": None, "selected_claim_id": None}
        if action == "correct_identity":
            expected = {"action", "target_sha256", "title", "doi"}
            if frozenset(value) not in {frozenset(expected), frozenset(expected | {"reason"})}:
                raise ValueError("correct_identity has an unsupported shape")
            title = _nullable_text(value["title"], "identity title")
            doi = _nullable_text(value["doi"], "identity doi")
            if title is None and doi is None: raise ValueError("correct_identity requires title or doi")
            return {"kind": kind, "action": action, "target_sha256": detail["target_sha256"], "reason": reason, "sources": [], "title": title, "doi": doi, "selected_ref_id": None, "selected_claim_id": None}
        expected = {"action", "target_sha256"}
        if frozenset(value) not in {frozenset(expected), frozenset(expected | {"reason"})}: raise ValueError("manual Parse review has an unsupported answer shape")
        return {"kind": kind, "action": action, "target_sha256": detail["target_sha256"], "reason": reason, "sources": [], "title": None, "doi": None, "selected_ref_id": None, "selected_claim_id": None}
    if kind == "claim_evidence":
        raise ValueError("ClaimEvidence does not accept generic task answers")
    if kind == "fetch":
        return {"kind": kind, **_source_answer(value, "Fetch answer", ref_id_required=False)}
    if kind == "browser_challenge":
        answer = _exact(value, {"items"}, "browser challenge answer")
        if not isinstance(answer["items"], list):
            raise ValueError("browser challenge answer items must be a list")
        expected_ref_ids = (
            [item["ref_id"] for item in task_spec["references"]]
            if task_spec is not None
            else [
                item["ref_id"]
                for item in conn.execute(
                    """
                    SELECT ref_id FROM task_browser_challenge_references
                    WHERE task_id=? ORDER BY reference_order
                    """,
                    (task_row["task_id"],),
                )
            ]
        )
        items = [
            _source_answer(_mapping(item, "browser answer item"), "browser answer item", ref_id_required=True)
            for item in answer["items"]
        ]
        if [item["ref_id"] for item in items] != expected_ref_ids:
            raise ValueError("browser challenge answer does not cover declared references in order")
        return {"kind": kind, "items": items}
    if kind != "web_research":
        raise ValueError("task answer kind is unsupported")
    answer = _exact(value, {"found", "findings"}, "Web Research answer")
    if type(answer["found"]) is not bool or not isinstance(answer["findings"], list):
        raise ValueError("Web Research answer has invalid found/findings types")
    if answer["found"] is not bool(answer["findings"]):
        raise ValueError("Web Research found must agree with findings")
    asked = [row[0] for row in conn.execute(
        "SELECT claim_id FROM task_web_research_claim_sentences WHERE task_id=? ORDER BY sentence_order",
        (task_row["task_id"],),
    )]
    findings = []
    for item in answer["findings"]:
        claim_ids = _finding_claim_ids(item, asked)
        finding = _exact(item, {"claim_ids", "url", "stance", "quote"}, "Web Research finding")
        url = _nonempty_text(finding["url"], "Web Research finding URL")
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Web Research finding URL must be http(s)")
        if not url.isprintable() or any(character.isspace() for character in url):
            raise ValueError("Web Research finding URL must not contain spaces or control characters")
        # "https://doi.org@other.example/" would show the reader the wrong site.
        if "@" in parsed.netloc or not parsed.netloc.isascii():
            raise ValueError("Web Research finding URL must name its host plainly")
        if finding["stance"] not in {"supports", "contradicts"}:
            raise ValueError("Web Research finding stance is invalid")
        findings.append({
            "claim_ids": claim_ids, "url": url, "stance": finding["stance"],
            "quote": _nonempty_text(finding["quote"], "Web Research quote"),
        })
    return {"kind": kind, "found": answer["found"], "findings": findings}


def replace_task_answer(conn: sqlite3.Connection, answer_id: str, normalized: JsonDict) -> None:
    conn.execute(
        "DELETE FROM task_fetch_answer_source_metadata WHERE answer_id=?",
        (answer_id,),
    )
    for table in _ANSWER_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE answer_id = ?", (answer_id,))
    kind = normalized["kind"]
    conn.execute(
        "UPDATE task_answers SET answer_kind=? WHERE answer_id=?", (kind, answer_id),
    )
    if kind == "fetch":
        conn.execute(
            """
            INSERT INTO task_fetch_answers(
              answer_id,found,source_kind,source_value,source_tier,disposition,guided_fetch,identity_attested,url_present,url,
              accepted_identity_warnings
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                answer_id, int(normalized["found"]), normalized["source_kind"],
                normalized["source_value"], normalized["source_tier"], normalized["disposition"],
                int(normalized["guided_fetch"]), int(normalized["identity_attested"]), int(normalized["url_present"]), normalized["url"],
                normalized.get("accepted_identity_warnings"),
            ),
        )
        _replace_source_metadata(
            conn, answer_id, -1, normalized.get("source_metadata"),
        )
    elif kind == "browser_challenge":
        conn.execute(
            "INSERT INTO task_browser_answer_states(answer_id,item_count) VALUES(?,?)",
            (answer_id, len(normalized["items"])),
        )
        for order, item in enumerate(normalized["items"]):
            conn.execute(
                """
                INSERT INTO task_browser_answer_items(
                  answer_id,item_order,ref_id,found,source_kind,source_value,source_tier,disposition,guided_fetch,identity_attested,url_present,url,
                  accepted_identity_warnings
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    answer_id, order, item["ref_id"], int(item["found"]),
                    item["source_kind"], item["source_value"], item["source_tier"], item["disposition"],
                    int(item["guided_fetch"]), int(item["identity_attested"]), int(item["url_present"]), item["url"],
                    item.get("accepted_identity_warnings"),
                ),
            )
            _replace_source_metadata(
                conn, answer_id, order, item.get("source_metadata"),
            )
    elif kind == "web_research":
        findings = normalized["findings"]
        conn.execute(
            "INSERT INTO task_research_answer_states(answer_id,found,finding_count) VALUES(?,?,?)",
            (answer_id, int(normalized["found"]), len(findings)),
        )
        for order, item in enumerate(findings):
            conn.execute(
                """
                INSERT INTO task_research_answer_findings(
                  answer_id,finding_order,url,stance,quote
                ) VALUES(?,?,?,?,?)
                """,
                (answer_id, order, item["url"], item["stance"], item["quote"]),
            )
            conn.executemany(
                """
                INSERT INTO task_research_answer_finding_claims(
                  answer_id,finding_order,claim_order,claim_id
                ) VALUES(?,?,?,?)
                """,
                [(answer_id, order, position, claim_id)
                 for position, claim_id in enumerate(item["claim_ids"])],
            )
    elif kind == "source_identity_attestation":
        conn.execute(
            """
            INSERT INTO task_source_identity_attestation_answers(
              answer_id,action,target_sha256,reason
            ) VALUES(?,?,?,?)
            """,
            (
                answer_id,
                normalized["action"],
                normalized["target_sha256"],
                normalized["reason"],
            ),
        )
    else:
        conn.execute("INSERT INTO task_manual_parse_review_answers(answer_id,action,target_sha256,reason,title_present,title,doi_present,doi,selected_ref_id,selected_claim_id) VALUES(?,?,?,?,?,?,?,?,?,?)", (answer_id, normalized["action"], normalized["target_sha256"], normalized["reason"], int(normalized["title"] is not None), normalized["title"], int(normalized["doi"] is not None), normalized["doi"], normalized.get("selected_ref_id"), normalized.get("selected_claim_id")))
        for order, source in enumerate(normalized["sources"]):
            conn.execute("INSERT INTO task_manual_parse_review_split_sources(answer_id,source_order,source_text) VALUES(?,?,?)", (answer_id, order, source))


def _answer_source(row: Mapping[str, Any]) -> JsonDict:
    payload: JsonDict = {"found": bool(row["found"])}
    if row["source_kind"] == "file_path":
        payload["file_path"] = row["source_value"]
    elif row["source_kind"] == "text":
        payload["text"] = row["source_value"]
    elif row["source_kind"] != "none":
        raise RuntimeError("typed task answer source kind is invalid")
    if bool(row["url_present"]):
        if not isinstance(row["url"], str) or not row["url"].strip():
            raise RuntimeError("typed task answer URL is invalid")
        payload["url"] = row["url"]
    elif row["url"] is not None:
        raise RuntimeError("typed task answer URL presence is inconsistent")
    source_tier = row["source_tier"]
    disposition = row["disposition"]
    if source_tier not in {"fulltext", "abstract"} or disposition not in {"provided", "not_found", "user_waived"}:
        raise RuntimeError("typed task answer tier/disposition is invalid")
    if source_tier != "fulltext":
        payload["source_tier"] = source_tier
    if disposition != ("provided" if payload["found"] else "not_found"):
        payload["disposition"] = disposition
    if bool(row["guided_fetch"]):
        payload["guided_fetch"] = True
    if bool(row["identity_attested"]):
        if not payload.get("guided_fetch") or not payload["found"]:
            raise RuntimeError("typed task answer identity attestation is inconsistent")
        payload["identity_attested"] = True
    if row["accepted_identity_warnings"] is not None:
        from core.fetch.admission import identity_warnings

        codes = identity_warnings.accepted_on_text(row["accepted_identity_warnings"])
        if not codes or not payload.get("identity_attested"):
            raise RuntimeError("typed task answer accepted identity warnings are inconsistent")
        payload["accepted_identity_warnings"] = list(codes)
    return payload


def read_task_answer(conn: sqlite3.Connection, row: Mapping[str, Any]) -> JsonDict:
    kind = row["answer_kind"]
    task = conn.execute(
        "SELECT task_kind,generation FROM tasks WHERE task_id=?", (row["task_id"],),
    ).fetchone()
    if (
        task is None
        or task["task_kind"] != kind
        or int(row["generation"]) > int(task["generation"])
    ):
        raise RuntimeError("typed task answer parent/generation is inconsistent")
    hits = {
        table: conn.execute(f"SELECT * FROM {table} WHERE answer_id=?", (row["answer_id"],)).fetchone()
        for table in _ANSWER_TABLES
    }
    expected = {
        "fetch": "task_fetch_answers",
        "browser_challenge": "task_browser_answer_states",
        "web_research": "task_research_answer_states",
        "manual_parse_review": "task_manual_parse_review_answers",
        "source_identity_attestation": "task_source_identity_attestation_answers",
    }.get(kind)
    if expected is None or hits[expected] is None or sum(item is not None for item in hits.values()) != 1:
        raise RuntimeError("typed task answer subtype is missing or ambiguous")
    metadata_orders = {
        int(item["item_order"])
        for item in conn.execute(
            "SELECT item_order FROM task_fetch_answer_source_metadata WHERE answer_id=?",
            (row["answer_id"],),
        )
    }
    if kind == "fetch" and any(order != -1 for order in metadata_orders):
        raise RuntimeError("typed Fetch source metadata item binding is invalid")
    if kind == "browser_challenge":
        state = hits[expected]
        if any(order < 0 or order >= int(state["item_count"]) for order in metadata_orders):
            raise RuntimeError("typed browser source metadata item binding is invalid")
    if kind not in {"fetch", "browser_challenge"} and metadata_orders:
        raise RuntimeError("non-Fetch task contains typed source metadata")
    if kind == "manual_parse_review":
        detail = hits[expected]
        sources = list(conn.execute("SELECT source_text FROM task_manual_parse_review_split_sources WHERE answer_id=? ORDER BY source_order", (row["answer_id"],)))
        payload = {"action": detail["action"], "target_sha256": detail["target_sha256"], "reason": detail["reason"]}
        if detail["action"] == "split_sources": payload["source_texts"] = [item["source_text"] for item in sources]
        if detail["action"] == "correct_identity": payload.update(title=detail["title"] if detail["title_present"] else None, doi=detail["doi"] if detail["doi_present"] else None)
        if detail["selected_ref_id"] is not None:
            payload["ref_id"] = detail["selected_ref_id"]
        if detail["selected_claim_id"] is not None:
            payload["claim_id"] = detail["selected_claim_id"]
        return payload
    if kind == "source_identity_attestation":
        detail = hits[expected]
        return {
            "action": detail["action"],
            "target_sha256": detail["target_sha256"],
            "reason": detail["reason"],
        }
    if kind == "fetch":
        payload = _answer_source(hits[expected])
        metadata = _read_source_metadata(conn, row["answer_id"], -1)
        if metadata is not None:
            payload["source_metadata"] = metadata
        return payload
    if kind == "browser_challenge":
        state = hits[expected]
        items = list(conn.execute(
            "SELECT * FROM task_browser_answer_items WHERE answer_id=? ORDER BY item_order",
            (row["answer_id"],),
        ))
        _dense(items, "item_order", int(state["item_count"]), "typed browser answer items")
        results = []
        for order, item in enumerate(items):
            payload = {"ref_id": item["ref_id"], **_answer_source(item)}
            metadata = _read_source_metadata(conn, row["answer_id"], order)
            if metadata is not None:
                payload["source_metadata"] = metadata
            results.append(payload)
        return {"items": results}
    state = hits[expected]
    findings = list(conn.execute(
        "SELECT * FROM task_research_answer_findings WHERE answer_id=? ORDER BY finding_order",
        (row["answer_id"],),
    ))
    _dense(findings, "finding_order", int(state["finding_count"]), "typed research findings")
    if bool(state["found"]) is not bool(findings):
        raise RuntimeError("typed research found/cardinality is inconsistent")
    return {
        "found": bool(state["found"]),
        "findings": [
            {
                "claim_ids": [claim[0] for claim in conn.execute(
                    "SELECT claim_id FROM task_research_answer_finding_claims "
                    "WHERE answer_id=? AND finding_order=? ORDER BY claim_order",
                    (row["answer_id"], item["finding_order"]),
                )],
                "url": item["url"], "stance": item["stance"], "quote": item["quote"],
            }
            for item in findings
        ],
    }
