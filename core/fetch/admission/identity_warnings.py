# core/fetch/admission/identity_warnings.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Identity warnings a user must accept before a supplied source is stored.

A Guided Fetch file is the user's identity confirmation, but not a silent one
when something speaks against it.  Each case below is shown to the user, and the
source is stored only when the answer explicitly accepts every warning it
raises; the accepted codes stay on the stored text and in the report.
"""

from __future__ import annotations

import re

FOREIGN_IDENTIFIER = "foreign_identifier"
REPLACES_MATCHED_TEXT = "replaces_matched_text"
RESOLVE_IDENTITY_CONFLICT = "resolve_identity_conflict"
SUSPECTED_FABRICATED = "suspected_fabricated"

# Closed set, in display order.
CODES = (
    FOREIGN_IDENTIFIER, REPLACES_MATCHED_TEXT, RESOLVE_IDENTITY_CONFLICT,
    SUSPECTED_FABRICATED,
)

# What the user is told before accepting; the report repeats it as accepted.
WARNINGS = {
    # Also a file that opens as another work (opening_identity): the code
    # predates that case and the run database accepts only the closed codes.
    FOREIGN_IDENTIFIER:
        "the file may be another work: it shows neither the cited title nor the "
        "first author, or its DOI or other identifier differs from the cited one",
    REPLACES_MATCHED_TEXT:
        "it replaces a text the program had already matched to the cited work",
    RESOLVE_IDENTITY_CONFLICT:
        "the program found a conflict between the citation and the work's record",
    SUSPECTED_FABRICATED:
        "the program did not find the cited work",
}

REJECTION_OUTCOME = "identity_warning"
_RESOLVE_CONFLICT_STATUSES = frozenset({"identifier_mismatch"})
_FABRICATION_STATUSES = frozenset({"fabricated"})


def validated(value: object) -> tuple[str, ...]:
    """Return accepted codes in canonical order; reject anything but a closed list."""
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or any(
        not isinstance(code, str) or code not in CODES for code in value
    ) or len(set(value)) != len(value):
        raise ValueError(
            "accepted_identity_warnings must be a list of distinct codes from "
            + ", ".join(CODES)
        )
    return tuple(code for code in CODES if code in value)


def resolve_warnings(resolve_result: dict | None) -> set[str]:
    """Warnings Resolve's finding raises against any supplied text."""
    from core.verify.identity_gate import _resolve_has_hard_identity_conflict

    resolve = resolve_result if isinstance(resolve_result, dict) else {}
    status = str(resolve.get("status") or "").strip().lower()
    found: set[str] = set()
    # The Verify snapshot flags a context conflict on the record, the Resolve
    # export on its full-text links: either one raises the warning.
    context_conflict = resolve.get("identity_context_conflict") or any(
        isinstance(link, dict) and link.get("identity_context_conflict")
        for link in resolve.get("fulltext_links") or ()
    )
    if (
        status in _RESOLVE_CONFLICT_STATUSES
        or context_conflict
        or _resolve_has_hard_identity_conflict(resolve)
    ):
        found.add(RESOLVE_IDENTITY_CONFLICT)
    if (
        status in _FABRICATION_STATUSES
        or str(resolve.get("reference_status_tag") or "").strip().lower()
        == SUSPECTED_FABRICATED
        or str(resolve.get("fabrication_risk") or "").strip().lower() == "high"
    ):
        found.add(SUSPECTED_FABRICATED)
    return found


def unaccepted(raised: set[str], accepted: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(code for code in CODES if code in raised and code not in accepted)


def rejection(raised: set[str], accepted: tuple[str, ...], *, detail: dict | None = None) -> dict | None:
    """The admission result for warnings the answer did not accept, else None."""
    missing = unaccepted(raised, accepted)
    if not missing:
        return None
    return {
        **(detail or {}),
        "outcome": REJECTION_OUTCOME,
        "warnings": list(missing),
        "reason": "the user must accept: " + "; ".join(WARNINGS[c] for c in missing),
    }


def stored(raised: set[str]) -> tuple[str, ...]:
    """The warnings recorded on a stored text, in canonical order."""
    return tuple(code for code in CODES if code in raised)


def identity_note(accepted: tuple[str, ...]) -> str:
    """Report note for a text the user supplied, naming every accepted warning."""
    if not accepted:
        return "text supplied by the user"
    return "text supplied by the user; " + "; ".join(
        f"{WARNINGS[code]}, accepted by the user" for code in accepted
    )


_WARNINGS_FIELD = re.compile(r"(?:^|;\s*)warnings=([a-z_,]+)(?:;|$)")
_REF_ID_FIELD = re.compile(r"(?:^|;\s*)ref_id=([^;\s]+)(?:;|$)")


def message_safe_ref_id(ref_id: object) -> bool:
    """Whether a reference id can be named in a rejection message and read back."""
    return isinstance(ref_id, str) and bool(re.fullmatch(r"[^;\s]+", ref_id))


def ref_id_in_message(message: object) -> str | None:
    """The reference a rejection message names, if any."""
    match = _REF_ID_FIELD.search(str(message or ""))
    return match.group(1) if match else None


def warnings_in_message(message: object) -> tuple[str, ...]:
    """Warnings named by a reopened guided answer's rejection message."""
    match = _WARNINGS_FIELD.search(str(message or ""))
    if not match:
        return ()
    codes = [code for code in match.group(1).split(",") if code]
    try:
        return validated(codes)
    except ValueError:
        return ()


def accepted_on_text(value: object) -> tuple[str, ...] | None:
    """Warnings recorded on a stored text; None when the record is malformed."""
    if value is None:
        return ()
    if not isinstance(value, str) or not value:
        return None
    try:
        codes = validated(value.split(","))
    except ValueError:
        return None
    return codes if ",".join(codes) == value else None


def resolve_warnings_accepted(evidence: dict, resolve: dict | None) -> bool:
    """Whether a user-attested text accepted every warning Resolve raises now.

    Resolve can change after the text was stored, and texts stored before
    warnings were recorded carry none: either way the text is not admitted
    until the user accepts the warning.
    """
    accepted = accepted_on_text(evidence.get("accepted_identity_warnings"))
    return accepted is not None and not unaccepted(resolve_warnings(resolve), accepted)


def raised_for_user_text(
    run_dir: str, ref: dict, resolve_result: dict | None, *, tier: str, foreign: bool,
) -> set[str]:
    """Every warning a user-attested text of ``tier`` raises for ``ref``."""
    from core.resolve import user_sources

    raised = resolve_warnings(resolve_result)
    if foreign:
        raised.add(FOREIGN_IDENTIFIER)
    if user_sources.holds_program_text(run_dir, ref, tier=tier):
        raised.add(REPLACES_MATCHED_TEXT)
    return raised


def refusal_no_acceptance_lifts(ref: dict, source_ref: str, text: str, fmt: str) -> dict | None:
    """The store's refusal of an attested text, known before anything is asked.

    Accepting a warning lifts none of these: an unusable text, another revision,
    a text that is a review or other document about the work.  The supplement
    relation is not one of them for a user's source.
    """
    from core.fetch.storage import fetch_store
    from core.parse import source_text

    revision = (
        fetch_store._explicit_preprint_revision_rejection(
            ref, source_ref, identity_attested=True)
        or fetch_store._explicit_arxiv_revision_rejection(ref, source_ref, text)
    )
    if revision is not None:
        return revision
    prepared, _preparation = source_text.prepare_for_verify(text, format_hint=fmt)
    if not prepared:
        return {"status": "quality_error", "reason_code": "empty_prepared_source",
                "reason": "source body was empty after canonical preparation"}
    relation = fetch_store.document_relation_probe(ref, text)
    if relation["decision"] == "incompatible" and (
            relation["reason_code"] != "supplementary_information_not_cited_work"):
        return {"status": "identity_mismatch", "reason": relation["reason"],
                "reason_code": relation["reason_code"], "document_relation": relation}
    if not fetch_store._prepared_text_quality(prepared):
        return {"status": "quality_error", "reason_code": "source_below_quality_threshold",
                "reason": "source text did not pass the full-text quality gate"}
    return None


def check_user_text(
    run_dir: str, ref: dict, resolve_result: dict | None, *, tier: str, foreign: bool,
    attested: bool, accepted: tuple[str, ...], detail: dict,
) -> tuple[tuple[str, ...], dict | None]:
    """The warnings to store on a user-attested text, and the refusal when the
    answer did not accept every one of them; nothing for an unattested text."""
    if not attested:
        return (), None
    raised = raised_for_user_text(run_dir, ref, resolve_result, tier=tier, foreign=foreign)
    return stored(raised), rejection(raised, accepted, detail=detail)
