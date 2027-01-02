#!/usr/bin/env python3
# core/report/markdown/cells.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Markdown cell helpers: escaping, bibliographic integrity text, edition links and signature line."""

from __future__ import annotations

from urllib.parse import quote
from urllib.parse import urlsplit
import html
import re

from core.infra.integrity import signing as _signing


_CORRECTION_STATUS_TEXT = {
    "left_unresolved": "attribution left unresolved by the operator",
    "needs_confirmation": "attribution not recorded in the correction",
}

DEBUG_REPORT_BANNER = (
    "> **DEBUG RUN — NOT RELIABLE FOR CITATION VERIFICATION**\n"
    "> This run was executed in debug mode. Its outputs are diagnostic only and\n"
    "> must not be treated as reliable citation-verification results."
)
UNPROTECTED_AGENT_REPORT_BANNER = (
    "> **UNPROTECTED AGENT RUN — NOT RELIABLE FOR CITATION VERIFICATION**\n"
    "> The human user chose to continue after agent-resistant integrity controls failed.\n"
    "> This report is diagnostic only and is never audit-ready."
)


def _safe_report_text(value) -> str:
    """Text outside a code span: inside one the entities would be printed (``_code_text``)."""
    return (
        html.escape(str(value), quote=True)
        .replace("`", "&#96;")
        .replace("|", "&#124;")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )


_SUPERSCRIPT_SENTINEL_RE = re.compile(r"⟦SUP:([\d,\-–—]+)⟧")
# "~" strikes a word through and "$" opens maths in some viewers.
_EVIDENCE_MARKDOWN_ESCAPE_RE = re.compile(r"([\\`*_\[\]{}()#+\-.!|~$])")
_EVIDENCE_EXCERPT_LIMIT = 160


def _bibliographic_markdown_cell(value) -> str:
    # Markdown first: escaping the "#" of "&#x27;" would print the entity itself.
    text = _EVIDENCE_MARKDOWN_ESCAPE_RE.sub(r"\\\1", str(value))
    return html.escape(text, quote=True).replace("\r", "\\r").replace("\n", "\\n")


def _prose_markdown(value) -> str:
    """One line of manuscript or model text: it reads as written and is never report structure."""
    text = _bibliographic_markdown_cell(" ".join(str(value).split()))
    # A bare address is a link too, and would show the escapes inside it.
    return text.replace("://", "&#58;//")


def _code_text(value) -> str:
    """Text for a code span: only a backtick or a line break could end it."""
    return " ".join(str(value).split()).replace("`", "'")


_BIBLIOGRAPHIC_REASON_EN = {
    "year_in_future": (
        "The cited year is at least two years after this run. It may be a wrong year, "
        "a number that is not the publication date, or a year in another calendar."
    ),
    "registered_doi_publication_year_differs": (
        "The selected DOI record reports a different publication year. "
        "The cited edition remains unverified; a preprint date alone does not establish an error."
    ),
    "title_differs_in_confirmed_edition": "The cited title differs from the record for the cited edition.",
    "title_registered_for_published_edition": (
        "The proceedings publish this work under the cited title; "
        "the preprint record of the DOI has a different title."
    ),
    "authors_middle_initial_omission_match": (
        "The declared author lists agree in order once a missing middle initial is allowed."
    ),
    "authors_declared_lists_match": (
        "The cited and source-declared author lists agree in order. This does not "
        "establish that the source list includes every publication author."
    ),
    "authors_order_attested_by_other_record": (
        "Another record of the same work and year lists the authors in the cited order."
    ),
    "authors_order_unconfirmed": (
        "The record found lists the same authors in a different order, but it does not say whether "
        "that is the order of the conference paper, and it could not be settled on OpenReview."
    ),
    "authors_order_mismatch": (
        "The cited and source-declared lists contain the same authors, but in a different order."
    ),
    "semantic_scholar_byline_discrepancy_unconfirmed": (
        "Semantic Scholar's indexed author list is not publisher-confirmed; "
        "the apparent discrepancy remains unverified."
    ),
    "author_list_scope_unqualified": (
        "The available data do not establish a lossless, ordered comparison of "
        "the declared author lists; the comparison remains unverified."
    ),
    "authors_possible_single_character_typo": (
        "A single-character difference in one author name may be a typo. "
        "Author equivalence remains unverified; check the publication."
    ),
    "author_projection_receipt_stale": (
        "The selected-record receipt no longer matches the current author values "
        "or record identity."
    ),
    "author_projection_lossy": (
        "Some entries in the source author array were not retained in the structured author list."
    ),
    "author_projection_order_unpreserved": (
        "The structured author list does not preserve the source order."
    ),
    "author_list_open": "The citation lists only its first authors, followed by ‘et al.’.",
    "author_list_partial": "An explicit ‘et al.’ placeholder means the author list is partial.",
    "authors_internal_omission": "The citation omits authors between the first and last authors of the selected proceedings record.",
    "authors_internal_omission_pmlr_companion": "The citation omits authors between the first and last authors in the PMLR proceedings record.",
    "authors_internal_omission_corroborated_edition": (
        "The cited list omits one or more authors from an official publication-edition byline corroborated against the resolved work."
    ),
    "authors_disjoint_on_declared_doi": "The cited authors and the authors recorded for the DOI do not match.",
    "author_list_shorter_than_corroborated_edition": (
        "The citation lists fewer authors than the official edition. "
        "Compare the two bylines for possible omissions and name variants."
    ),
    "author_list_count_difference": (
        "The declared author lists have different lengths; length alone does not "
        "establish a complete-list discrepancy."
    ),
    "venue_alias_unattested": (
        "There is no selected-record receipt tying this venue alias to the provider record."
    ),
    "venue_variant_receipt_stale": (
        "The venue variant receipt no longer matches the selected record or projected value."
    ),
    "venue_attested_alias_match": (
        "The cited venue matches a variant recorded in the selected provider record."
    ),
    "venue_alias_unverified": (
        "The cited venue does not match an attested provider variant closely enough to compare."
    ),
    "venue_dblp_confirmed": "DBLP lists this work in the cited venue edition.",
    "authors_dblp_full_list_match": "DBLP lists the same full author list, in the same order, for this work.",
    "year_one_year_apart": "The registered year is one year from the cited one; title and first author are identical.",
    "year_of_another_edition": "The registered record is another edition of the cited book.",
    "year_dblp_edition_match": "DBLP lists this work in the edition of the cited year.",
    "venue_dblp_other_edition": "DBLP lists this work in a different edition of the cited venue.",
    "venue_dblp_other_venue": "DBLP lists this work in a different venue.",
    "venue_dblp_sibling_track": "DBLP lists this work in a different track or volume of the cited venue year.",
    "venue_dblp_corr_only": "DBLP lists this work only as a CoRR preprint, not in the cited venue.",
    "venue_dblp_absent_from_complete_index": "The cited venue edition has a complete DBLP index, and this work does not appear in it.",
    "venue_registered_series_match": "The cited venue and the registered venue name the same conference series.",
    "venue_registered_series_differs": "The cited venue and the registered venue name different conference series.",
    "registered_doi_venue_name_differs": (
        "The DOI record lists a different venue. The cited venue remains unverified."
    ),
}


def _bibliographic_integrity_markdown(lines: list[str], value) -> None:
    if type(value) is not dict:
        lines.append("- bibliographic integrity: **NOT_ASSESSED**")
        return
    status = value.get("status") or "NOT_ASSESSED"
    complete = "yes" if value.get("complete") is True else "no"
    lines.append(
        f"- bibliographic integrity: **{_safe_report_text(status)}** · complete **{complete}**"
    )
    identity = value.get("source_identity")
    identity_state = value.get("source_identity_state")
    basis = value.get("resolution_basis")
    lines.append(
        "  - source identity: `{}` · state `{}` · resolution basis `{}`".format(
            _code_text(identity) if type(identity) is str else "not recorded",
            _code_text(identity_state) if type(identity_state) is str else "not recorded",
            _code_text(basis) if type(basis) is str else "not recorded",
        )
    )
    fields = value.get("fields")
    if type(fields) is not dict or not fields:
        return
    lines.extend([
        "",
        "| Field | Cited | Observed | Status | Reason | Provenance |",
        "|---|---|---|---|---|---|",
    ])
    for name, item in fields.items():
        if type(item) is not dict:
            continue
        provenance = item.get("provenance")
        provenance_text = "; ".join(
            f"{key}={provenance[key]}"
            for key in ("provider", "record_scheme", "record_value", "metadata_field")
            if type(provenance) is dict and type(provenance.get(key)) is str
        )
        cells = (
            name, item.get("cited"), item.get("observed"), item.get("status"),
            _BIBLIOGRAPHIC_REASON_EN.get(item.get("reason"), item.get("reason")),
            provenance_text or None,
        )
        lines.append("| " + " | ".join(
            _bibliographic_markdown_cell(cell)
            if cell is not None else "—"
            for cell in cells
        ) + " |")
    authors = fields.get("authors")
    link = _corroborated_edition_link(authors)
    if link is not None:
        label, url = link
        lines.extend([
            "",
            f"- Corroborating publication edition: [{_bibliographic_markdown_cell(label)}]({url})",
        ])


def _corroborated_edition_link(field) -> tuple[str, str] | None:
    """Build a canonical link only for an approved corroborated-edition witness."""
    if type(field) is not dict:
        return None
    finding = field.get("status"), field.get("reason")
    shorter = finding == ("unverified", "author_list_shorter_than_corroborated_edition")
    disjoint = finding == ("mismatch", "authors_disjoint_on_declared_doi")
    terminal = finding == ("mismatch", "authors_terminal_omission_corroborated_edition")
    omission = finding in {
        ("mismatch", "authors_internal_omission_corroborated_edition"),
        ("mismatch", "authors_terminal_omission_corroborated_edition"),
    }
    if not shorter and not disjoint and not omission:
        return None
    provenance = field.get("provenance")
    if type(provenance) is not dict:
        return None
    provider = provenance.get("provider")
    scheme = provenance.get("record_scheme")
    metadata_field = provenance.get("metadata_field")
    record_value = provenance.get("record_value")
    if terminal and (provider, scheme, metadata_field) != ("neurips_search", "url", "citation_author"):
        return None
    if shorter and (provider != "neurips_search" or metadata_field != "citation_author"):
        return None
    if type(record_value) is not str or not record_value or record_value != record_value.strip():
        return None
    if (
        provider == "crossref" and scheme == "doi" and metadata_field == "author"
    ):
        match = re.fullmatch(r"(10\.\d{4,9})/(.+)", record_value, flags=re.IGNORECASE)
        if match is None:
            return None
        suffix_parts = match.group(2).split("/")
        if any(
            not part or part in {".", ".."}
            or any(ord(char) < 33 or ord(char) == 127 for char in part)
            for part in suffix_parts
        ):
            return None
        path = "/".join(quote(part, safe="-._~") for part in (match.group(1), *suffix_parts))
        return "Crossref DOI record", f"https://doi.org/{path}"
    if disjoint:
        return None
    if (
        provider == "openreview_search" and scheme == "openreview_id"
        and metadata_field == "content.authors"
        and re.fullmatch(r"[A-Za-z0-9_-]+", record_value, flags=re.ASCII)
    ):
        return "Accepted OpenReview conference record", f"https://openreview.net/forum?id={record_value}"
    if (
        provider == "neurips_search" and scheme == "url"
        and metadata_field in {"paper-authors", "citation_author"}
    ):
        try:
            parsed = urlsplit(record_value)
            port = parsed.port
        except ValueError:
            return None
        landing_path = (
            r"/paper_files/paper/\d{4}/hash/[0-9a-f]{32}-Abstract(?:-Conference)?\.html"
            if metadata_field == "citation_author"
            else r"/(?:paper|paper_files/paper)/\d{4}/hash/[0-9a-f]{32}-Abstract(?:-Conference)?\.html"
        )
        if (
            parsed.scheme != "https"
            or parsed.netloc != "proceedings.neurips.cc"
            or parsed.hostname != "proceedings.neurips.cc"
            or parsed.username is not None
            or parsed.password is not None
            or port is not None
            or parsed.query
            or parsed.fragment
            or record_value != f"https://proceedings.neurips.cc{parsed.path}"
            or re.fullmatch(
                landing_path,
                parsed.path,
                flags=re.IGNORECASE,
            ) is None
        ):
            return None
        return "Official NeurIPS proceedings record", f"https://proceedings.neurips.cc{parsed.path}"
    return None


def _display_evidence_excerpt(value) -> str:
    """Render persisted evidence safely without changing the stored text."""
    text = _SUPERSCRIPT_SENTINEL_RE.sub(r"[\1]", str(value))
    text = " ".join(text.split())
    if len(text) > _EVIDENCE_EXCERPT_LIMIT:
        truncated = text[: _EVIDENCE_EXCERPT_LIMIT + 1].rsplit(None, 1)[0]
        text = (truncated or text[:_EVIDENCE_EXCERPT_LIMIT]).rstrip() + "…"
    return _prose_markdown(text)


def _report_signature_line(seal_alg: str | None = None) -> str:
    """Render the signature algorithm of the seal this report carries.

    The writer and the gate pass the seal's algorithm so the body is a pure function of
    the run state; without it, the algorithm this process would sign with is shown.
    """
    if seal_alg is None:
        seal_alg = "hmac-sha256" if _signing.key_present() else "sha256"
    if seal_alg == "hmac-sha256":
        return "- Report signature: **HMAC-signed**"
    return ("- Report signature: **content seal only — NOT signed by the trusted signer** "
            "(integrity: sha256 match only)")
