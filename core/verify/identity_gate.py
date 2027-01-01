# core/verify/identity_gate.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic bibliographic-identity guard for verifier outcomes."""

from __future__ import annotations

import html
import re
import unicodedata
from urllib.parse import urlsplit

from core.resolve.evidence.front_matter_binding import (
    normalised_doi as _normalised_doi,
    validated_resolved_doi_in_front_matter as _validated_resolved_doi_in_front_matter,
)
from core.fetch.admission import identity_warnings as _identity_warnings
from core.resolve import sources as _sources
from core.resolve.evidence.title_records import selected_title_aliases
from core.resolve.retraction_signals import retraction_unverifiable
from core.resolve.matching import _title_match_score
from core.resolve.providers.crossref_metadata import _titles_exactly_equivalent
from core.shared.url_text import split_url, without_unreadable_url


_IDENTITY_ENTRY_SIGNALS = frozenset({"doi", "pmid", "title", "identifier"})
_IDENTITY_CONFIRMED_STATUSES = frozenset({
    "exact_identifier",
    "corroborated_bibliography",
    "exact_arxiv_id_confirmed",
    "exact_acl_id_confirmed",
    "exact_author_copy_confirmed",
    "exact_official_curated_document_confirmed",
    "externally_corroborated_text",
})
_EXACT_FULLTEXT_ADMISSION_STATUSES = frozenset({
    "doi_anchored_resolved_candidate_confirmed",
    "exact_arxiv_id_confirmed",
    "exact_acl_id_confirmed",
    "exact_author_copy_confirmed",
    "exact_official_curated_document_confirmed",
    "trusted_springer_jats_front_confirmed",
})


def _coordinate_proof_admissible_for_verify(
    reference: dict, resolve: dict, evidence: dict | None = None,
) -> bool:
    proof_state, _proof = _sources._coordinate_identity_proof_state(
        reference, resolve,
    )
    if proof_state != "valid" or _resolve_has_hard_identity_conflict(resolve):
        return False
    if resolve.get("identity_context_conflict") is True:
        return False
    relation = (evidence or {}).get("provenance_relation")
    allowed_relation = getattr(
        _sources, "OFFICIALLY_SURFACED_COPY", "officially_surfaced_copy",
    )
    return relation in (None, allowed_relation)


def _validated_resolved_doi_identity_admitted(
    reference: dict, source_text: str, resolve: dict,
    evidence: dict | None = None,
) -> bool:
    """Admit a resolved DOI only when independent citation evidence confirms it."""
    if not _validated_resolved_doi_in_front_matter(resolve, source_text):
        return False
    try:
        probe = _sources.document_identity_probe(reference, source_text, resolve)
    except (AttributeError, TypeError, ValueError):
        return False
    if not isinstance(probe, dict):
        return False
    if (
        str(probe.get("decision") or "").strip().lower() == "confirmed"
        and probe.get("author_ok") is True
    ):
        source = str(probe.get("expected_title_source") or "")
        if source.startswith("citation"):
            return True
        return (
            _coordinate_proof_admissible_for_verify(
                reference, resolve, evidence,
            )
            and source in {"coordinate_record", "attested_title_alias"}
        )
    return False


def _citation_owned_expected_title_matches_resolve(
    reference: dict, resolve: dict, resolved_title: str, *,
    require_usable: bool = False,
) -> bool:
    """Match Resolve only when the existing selector finds that title in the citation."""
    selector = getattr(_sources, "_expected_probe_title_info", None)
    if not callable(selector):
        return False
    try:
        citation_title, title_source = selector(reference, resolve)
    except (AttributeError, TypeError, ValueError):
        return False
    if title_source not in {"citation", "citation_raw_entry", "citation_quoted"}:
        return False
    citation_title = str(citation_title or "").strip()
    resolved_title = str(resolved_title or "").strip()
    if not citation_title or not resolved_title:
        return False
    if require_usable:
        usable = getattr(_sources, "probe_title_is_usable", None)
        if not callable(usable) or not usable(citation_title):
            return False
    aliases = _bound_title_aliases(reference, resolve)
    if any(_titles_exactly_equivalent(citation_title, alias["title"]) for alias in aliases):
        return True
    title_key = getattr(_sources, "_title_key", None)
    if callable(title_key):
        return (
            title_key(citation_title) == title_key(resolved_title)
            or _titles_exactly_equivalent(citation_title, resolved_title)
        )
    return _titles_exactly_equivalent(citation_title, resolved_title)


def _bibliographic_identity_corroborated(
    task: dict,
    source_text: str,
    *,
    allow_citation_owned_title_alignment: bool = False,
) -> bool:
    """Return true only when three independent identity observations agree.

    The source entry, resolver metadata, and document front matter must all
    identify the cited work. Missing or conflicting fields fail closed.
    Identity never implies semantic support for the manuscript proposition.
    """
    ref = task.get("reference") or {}
    evidence = task.get("source_identity_evidence") or {}
    if not _explicit_arxiv_revision_admitted(task, source_text):
        return False
    resolve = evidence.get("resolve") or {}
    if not isinstance(resolve, dict):
        return False

    entry_status = str(evidence.get("identity_status") or "").strip().lower()
    entry_signal = str(evidence.get("match_signal") or "").strip().lower()
    try:
        entry_score = float(evidence.get("match_score"))
    except (TypeError, ValueError):
        entry_score = 0.0
    entry_ok = (
        entry_status in _IDENTITY_CONFIRMED_STATUSES
        or entry_signal in _IDENTITY_ENTRY_SIGNALS and entry_score >= 0.95
    )
    if not entry_ok:
        return False

    reference_title = str(ref.get("title") or "").strip()
    resolved_title = str(resolve.get("matched_title") or "").strip()
    if (
        not reference_title
        or not resolved_title
        or str(resolve.get("status") or "").strip().lower() != "resolved"
    ):
        return False
    metadata_ok = _citation_title_exactly_matches_resolve(
        ref, resolved_title, resolve,
    )
    if (
        not metadata_ok
        and allow_citation_owned_title_alignment
        and _citation_owned_expected_title_matches_resolve(
            ref, resolve, resolved_title,
        )
    ):
        metadata_ok = True
    coordinate_proof_admitted = _coordinate_proof_admissible_for_verify(
        ref, resolve, evidence,
    )
    if not metadata_ok and not coordinate_proof_admitted:
        return False

    try:
        probe = _sources.document_identity_probe(ref, source_text, resolve)
    except (AttributeError, TypeError, ValueError):
        return False
    if not isinstance(probe, dict) or probe.get("decision") != "confirmed":
        return False
    # A one-token title is not an independent document-identity observation:
    # ``document_identity_probe`` deliberately returns a compatibility result
    # for it because there is no meaningful title phrase to locate.  It must
    # never be enough to corroborate an identity-only off_topic downgrade.
    if probe.get("reason_code") == "identity_confirmed_no_expected_title":
        return False
    if not metadata_ok:
        return (
            coordinate_proof_admitted
            and probe.get("author_ok") is True
            and (
                probe.get("expected_title_source")
                in {"coordinate_record", "attested_title_alias"}
                or (
                    str(probe.get("expected_title_source") or "").startswith("citation")
                    and _validated_resolved_doi_in_front_matter(resolve, source_text)
                )
            )
        )
    return True


def bibliographic_identity_corroborated(task: dict, source_text: str) -> bool:
    """Return the strict three-way identity proof used for off-topic gating."""
    return _bibliographic_identity_corroborated(task, source_text)


def _explicit_cited_http_url(reference: dict) -> bool:
    """Return whether the citation contains an explicit non-DOI web URL."""
    value = reference.get("url")
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urlsplit(value.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        # Accessing .port validates malformed bracketed hosts and ports.
        parsed.port
    except ValueError:
        return False
    return bool(
        parsed.scheme.lower() in {"http", "https"}
        and host
        and host not in {"doi.org", "dx.doi.org"}
    )


def _cited_url_identity_admitted(task: dict, source_text: str) -> bool:
    """Admit only Fetch-persisted evidence for the exact explicitly cited URL."""
    reference = task.get("reference")
    evidence = task.get("source_identity_evidence")
    if not isinstance(reference, dict) or not isinstance(evidence, dict):
        return False
    if (
        str(evidence.get("mapping") or "").strip() != "cited_url"
        or str(evidence.get("match_signal") or "").strip() != "url"
        or not _explicit_cited_http_url(reference)
    ):
        return False
    try:
        score = float(evidence.get("match_score"))
    except (TypeError, ValueError):
        return False
    if score != 1.0:
        return False
    return source_identity_attestation_block_reason(task, source_text) is None


def _resolve_has_hard_identity_conflict(resolve: dict) -> bool:
    """Return whether Resolve recorded an identity conflict Fetch treats as fatal."""
    profiles = [resolve.get("metadata_match") or {}]
    evidence = resolve.get("evidence_profile") or {}
    profiles += [
        evidence.get("metadata_match") or {},
        (evidence.get("best_candidate") or {}).get("metadata_match") or {},
    ]
    for profile in profiles:
        flags = {str(x).lower() for x in (profile.get("hard_conflicts") or [])}
        explicit = any(
            profile.get(key)
            for key in (
                "metadata_conflict", "author_conflict", "venue_conflict",
            )
        )
        dimensions = {
            name for name in ("author", "year", "venue")
            if name in flags or profile.get(f"{name}_conflict")
        }
        if (
            explicit
            or flags.intersection({"author", "venue"})
            or len(dimensions) >= 2
        ):
            return True
    return bool(resolve.get("identity_conflict") or resolve.get("metadata_conflict"))


def _explicit_arxiv_revision_admitted(task: dict, source_text: str) -> bool:
    """Require persisted Fetch evidence for an explicitly cited arXiv revision."""
    reference = task.get("reference") if isinstance(task, dict) else None
    if not isinstance(reference, dict):
        return True
    reference = without_unreadable_url(reference)
    revisions = _sources._explicit_arxiv_citation_revisions(reference)
    if not revisions:
        return True
    if len(revisions) != 1:
        return False
    cited_id, cited_version = next(iter(revisions))
    evidence = task.get("source_identity_evidence")
    if not isinstance(evidence, dict):
        return False
    stored = evidence.get("arxiv_version")
    if not isinstance(stored, dict):
        return False
    if (
        not isinstance(stored.get("arxiv_id"), str)
        or stored["arxiv_id"].casefold() != cited_id.casefold()
        or type(stored.get("version")) is not int
        or stored["version"] <= 0
        or stored.get("version_evidence") not in {
            "document_header", "versioned_source_url",
        }
    ):
        return False
    analyzer = getattr(_sources, "_arxiv_version_for_source", None)
    if not callable(analyzer):
        return False
    try:
        observed = analyzer(reference, evidence.get("source_ref"), source_text)
    except (TypeError, ValueError):
        return False
    source_ref = evidence.get("source_ref")
    source_identifier = (
        _sources._arxiv_identifier_from_url(source_ref)
        if split_url(source_ref).netloc else None
    )
    source_identifier = source_identifier or _sources._arxiv_identifier(source_ref)
    source_identifier = source_identifier or _sources._arxiv_identifier_from_doi(source_ref)
    if source_identifier is not None and (
        source_identifier[0] != cited_id
        or source_identifier[1] is not None
        and source_identifier[1] != cited_version
    ):
        return False
    ref_ids = {
        arxiv_id
        for arxiv_id, _version in _sources._arxiv_ref_identifiers(reference)
    }
    if ref_ids and ref_ids != {cited_id}:
        return False
    header_area = _sources._bounded_arxiv_header_area(source_text)
    header_prefixes = list(re.finditer(r"(?im)^\s*arxiv\s*:", header_area))
    headers = list(_sources._ARXIV_HEADER_RE.finditer(header_area))
    if len(header_prefixes) != len(headers):
        return False
    if headers:
        header_revisions = {
            (
                match.group(1).casefold(),
                int(match.group(2)) if match.group(2) else None,
            )
            for match in headers
        }
        if header_revisions != {(cited_id, cited_version)}:
            return False
    if isinstance(observed, dict):
        return bool(
            observed.get("arxiv_id") == stored.get("arxiv_id")
            and observed.get("version") == stored.get("version")
            and observed.get("version_evidence") in {
                "document_header", "versioned_source_url",
            }
            and observed.get("arxiv_id") == cited_id
            and observed.get("version") == cited_version
        )
    # A prepared source may drop a document header that Fetch already recorded.
    # Keep that persisted proof only when the source route carries no version
    # that could contradict it; a numbered route/header conflict stays closed.
    return bool(
        not headers
        and stored.get("version_evidence") == "document_header"
        and (source_identifier is None or source_identifier[1] is None)
        and stored.get("version") == cited_version
    )


_IDENTITY_CONFLICT_BLOCK_REASONS = frozenset({
    "identifier_or_fabrication_conflict",
    "retraction_unverifiable",
    "fabrication_risk",
    "identity_conflict",
    "identity_context_conflict",
    "identifier_conflict",
    "document_identity_conflict",
})


def attestation_block_terminal_cause(block_reason: str) -> str:
    """Return the Verify terminal cause recorded for a hard-denied attestation.

    A retracted source or a recorded identity conflict is a known fact, not a
    missing corroboration: the cause names it so the report and remediation do
    not offer an identity attestation that the gate would refuse anyway.
    """
    if block_reason == "retracted_source":
        return "retracted_source"
    if block_reason in _IDENTITY_CONFLICT_BLOCK_REASONS:
        return "identity_conflict_blocked"
    return "bibliographic_identity_not_corroborated"


def _source_relation_supported(evidence: dict) -> bool:
    relation = evidence.get("provenance_relation")
    allowed_relation = getattr(
        _sources, "OFFICIALLY_SURFACED_COPY", "officially_surfaced_copy",
    )
    return relation in (None, allowed_relation)


def source_identity_attestation_block_reason(task: dict, source_text: str) -> str | None:
    """Return a stable hard-deny reason for an operator identity attestation."""
    if not isinstance(task, dict) or not isinstance(task.get("reference"), dict):
        return "invalid_attestation_target"
    evidence = task.get("source_identity_evidence")
    if not isinstance(evidence, dict) or not isinstance(evidence.get("resolve"), dict):
        return "missing_resolve_identity"
    if not _explicit_arxiv_revision_admitted(task, source_text):
        return "explicit_arxiv_revision_unproven_or_mismatched"
    resolve = evidence["resolve"]
    status = str(resolve.get("status") or "").strip().lower()
    if status in {"identifier_mismatch", "fabricated"}:
        return "identifier_or_fabrication_conflict"
    if resolve.get("retracted"):
        return "retracted_source"
    if retraction_unverifiable(resolve):
        # A record not admitted as the cited work is flagged retracted: the
        # cited work may be retracted, so no attestation may admit it.
        return "retraction_unverifiable"
    status_tag = str(resolve.get("reference_status_tag") or "").strip().lower()
    fabrication_risk = str(resolve.get("fabrication_risk") or "").strip().lower()
    if status_tag == "suspected_fabricated" or fabrication_risk == "high":
        return "fabrication_risk"
    if _resolve_has_hard_identity_conflict(resolve):
        return "identity_conflict"
    if resolve.get("identity_context_conflict"):
        return "identity_context_conflict"
    if not _source_relation_supported(evidence):
        return "unsupported_source_relation"
    # Resolve abstracts have no document front matter.  Their independent
    # bibliographic proof is checked by the tier-specific admission predicate;
    # retaining this common hard-denial check keeps operator attestations from
    # overriding conflicts, retractions, or suspect provenance.
    if task.get("source_tier") == "abstract":
        _, identifier_conflict = _resolved_abstract_identifier_matches_reference(
            task["reference"], resolve,
        )
        if identifier_conflict:
            return "identifier_conflict"
        return None
    try:
        probe = _sources.document_identity_probe(task["reference"], source_text, resolve)
    except (AttributeError, TypeError, ValueError):
        return "document_identity_probe_invalid"
    if (
        not isinstance(probe, dict)
        or str(probe.get("decision") or "").strip().lower()
        not in {"confirmed", "inconclusive"}
    ):
        return "document_identity_conflict"
    return None


def _normalised_pmid(value: object) -> str | None:
    text = re.sub(r"(?i)^pmid\s*:\s*", "", str(value or "").strip())
    if not re.fullmatch(r"\d+", text):
        return None
    try:
        number = int(text)
    except ValueError:
        return None
    return str(number) if number > 0 else None


def _normalised_abstract_doi(value: object) -> str | None:
    normalized = _normalised_doi(value)
    if normalized and re.fullmatch(r"10\.\d{4,9}/\S+", normalized):
        return normalized


def _bound_title_aliases(reference: dict, resolve: dict) -> list[dict]:
    """Return only selected-record aliases with validated native-record binding."""
    try:
        return selected_title_aliases(reference, resolve)
    except (TypeError, ValueError):
        return []


def _resolved_abstract_identifier_matches_reference(
    reference: dict, resolve: dict,
) -> tuple[bool, bool]:
    """Return (corroborated, conflicting) for current resolver identifiers."""
    identifier = resolve.get("resolved_identifier")
    corroborated = False
    conflicting = False
    if isinstance(identifier, dict):
        kind = str(identifier.get("type") or "").strip().lower()
        validated = bool(str(identifier.get("validated_via") or "").strip())
        if kind == "doi":
            resolved = _normalised_abstract_doi(identifier.get("value"))
            declared = _normalised_abstract_doi(reference.get("doi"))
            if resolved and declared:
                conflicting = resolved != declared
                corroborated = resolved == declared and validated
        elif kind == "pmid":
            resolved = _normalised_pmid(identifier.get("value"))
            declared = _normalised_pmid(reference.get("pmid"))
            if resolved and declared:
                conflicting = resolved != declared
                corroborated = resolved == declared and validated

    for kind, resolve_key, reference_key, normalise in (
        ("doi", "doi", "doi", _normalised_abstract_doi),
        ("pmid", "pmid", "pmid", _normalised_pmid),
    ):
        resolved = normalise(resolve.get(resolve_key))
        declared = normalise(reference.get(reference_key))
        if resolved and declared and resolved != declared:
            conflicting = True
    return corroborated, conflicting


def _citation_title_exactly_matches_resolve(
    reference: dict, resolved_title: str, resolve: dict | None = None,
) -> bool:
    """Require the parsed citation title itself to match Resolve exactly."""
    citation_title = str(reference.get("title") or "").strip()
    resolved_title = str(resolved_title or "").strip()
    if not citation_title or not resolved_title:
        return False
    usable = getattr(_sources, "probe_title_is_usable", None)
    if not callable(usable) or not usable(citation_title):
        return False
    # Word-only keys discard scientific operators (CD4+ versus CD4-).
    # Keep Resolve's symbol-aware rejection before allowing typography aliases.
    def exact(candidate: str) -> bool:
        if _title_match_score(
            _sources._identity_normalized_text(citation_title),
            _sources._identity_normalized_text(candidate),
        ) == 0.0:
            return False
        title_key = getattr(_sources, "_title_key", None)
        if callable(title_key):
            return (
                title_key(citation_title) == title_key(candidate)
                or _titles_exactly_equivalent(citation_title, candidate)
            )
        return _titles_exactly_equivalent(citation_title, candidate)

    if exact(resolved_title):
        return True
    return bool(
        isinstance(resolve, dict)
        and any(exact(alias["title"]) for alias in _bound_title_aliases(reference, resolve))
    )


# Block reasons a user-supplied text can override by accepting the warning
# (core.fetch.admission.identity_warnings.resolve_warnings raises one for each).
_WARNING_BLOCK_REASONS = frozenset({
    None, "identifier_or_fabrication_conflict", "fabrication_risk",
    "identity_conflict", "identity_context_conflict",
})


def _user_attested_text(evidence: dict) -> bool:
    """A text the user supplied through a guided answer and attested as the cited work."""
    try:
        score = float(evidence.get("match_score"))
    except (TypeError, ValueError):
        return False
    return (
        str(evidence.get("identity_status") or "").strip().lower() == "operator_attested"
        and str(evidence.get("mapping") or "").strip() == "operator_attested"
        and str(evidence.get("match_signal") or "").strip() == "operator_confirmation"
        and score == 1.0
        and evidence.get("supplied_by") == "user"
        and str(evidence.get("supplied_via") or "").startswith("controlled_task_answer:")
    )


def user_text_admitted_on_resolve(task: dict) -> bool:
    """Verify's admission of a user-attested text, as far as it rests on the
    cited reference and on Resolve as they stand now.

    Both tier gates decide a user text with it, and the report re-checks a text
    Verify admitted with it: the text itself is bound by its hash, so its arXiv
    revision proof is not repeated. An abstract also needs Resolve's identifiers
    to agree with the reference, no retraction and a supported source relation:
    accepting a warning lifts none of those.
    """
    if not isinstance(task, dict):
        return False
    evidence = task.get("source_identity_evidence")
    reference = task.get("reference")
    if not isinstance(evidence, dict) or not isinstance(reference, dict):
        return False
    resolve = evidence.get("resolve")
    if not isinstance(resolve, dict) or not _user_attested_text(evidence):
        return False
    if task.get("source_tier") == "abstract":
        _, identifier_conflict = _resolved_abstract_identifier_matches_reference(
            reference, resolve,
        )
        if (
            identifier_conflict
            or resolve.get("retracted")
            or not _source_relation_supported(evidence)
        ):
            return False
    return _identity_warnings.resolve_warnings_accepted(evidence, resolve)


_MARKUP_TAG_RE = re.compile(r"</?[A-Za-z][\w:-]*(?:\s[^<>]*)?/?>")


def _abstract_wording(text: str) -> str:
    plain = unicodedata.normalize("NFKC", html.unescape(_MARKUP_TAG_RE.sub(" ", text)))
    return "".join(char for char in plain.casefold() if char.isalnum()).removeprefix("abstract")


def _same_abstract(first: str, second: str) -> bool:
    """Whether two copies carry the same letters and digits in the same order.

    One archive keeps "<h4>Purpose</h4>", another prints "Purpose:"; quotes,
    dashes and spaces differ too. A missing or different sentence still differs.
    """
    wording = _abstract_wording(first)
    return bool(wording) and wording == _abstract_wording(second)


def bibliographic_abstract_identity_admitted(
    task: dict, source_text: str, *, identity_attested: bool = False,
) -> bool:
    """Admit abstract text only on independent identity proof or review."""
    if not isinstance(task, dict) or task.get("source_tier") != "abstract":
        return False
    evidence = task.get("source_identity_evidence")
    reference = task.get("reference")
    if not isinstance(evidence, dict) or not isinstance(reference, dict):
        return False
    if not _explicit_arxiv_revision_admitted(task, source_text):
        return False
    resolve = evidence.get("resolve")
    if not isinstance(resolve, dict):
        return False
    identifier_match, identifier_conflict = (
        _resolved_abstract_identifier_matches_reference(reference, resolve)
    )
    if identifier_conflict:
        return False
    block_reason = source_identity_attestation_block_reason(task, source_text)
    if _user_attested_text(evidence):
        # The user supplied this text: Resolve's warnings bind only once accepted.
        # The first block reason can hide a deny no acceptance lifts: the shared
        # predicate checks those too.
        return block_reason in _WARNING_BLOCK_REASONS and user_text_admitted_on_resolve(task)
    if block_reason is not None:
        return False
    if identity_attested:
        # Callers can set this only after re-reading and validating the
        # hash-bound operator decision against the current repository target.
        return True

    if (
        str(evidence.get("identity_status") or "").strip().lower()
        == "cited_url_reachable"
    ):
        return _cited_url_identity_admitted(task, source_text)

    if str(resolve.get("status") or "").strip().lower() != "resolved":
        return False
    abstract = resolve.get("abstract")
    if not isinstance(abstract, str) or not abstract or not _same_abstract(source_text, abstract):
        return False

    if identifier_match:
        return True

    resolved_title = str(resolve.get("matched_title") or "").strip()
    return _citation_title_exactly_matches_resolve(reference, resolved_title, resolve)


def _document_identity_shortcut_accepted(
    reference: dict, source_text: str, resolve: dict
) -> bool:
    """Return whether a document probe permits the exact-route shortcut."""
    try:
        probe = _sources.document_identity_probe(reference, source_text, resolve)
    except (AttributeError, TypeError, ValueError):
        return False
    if not isinstance(probe, dict):
        return False
    proof_state, _proof = _sources._coordinate_identity_proof_state(
        reference, resolve,
    )
    if proof_state != "absent":
        return (
            proof_state == "valid"
            and str(probe.get("decision") or "").lower() == "confirmed"
            and probe.get("author_ok") is True
        )
    return str(probe.get("decision") or "").lower() in {"confirmed", "inconclusive"}


def bibliographic_identity_admitted(
    task: dict, source_text: str, *, identity_attested: bool = False,
) -> bool:
    """Admit full text when corroborated or Fetch authenticated its exact route.

    This deliberately differs from :func:`bibliographic_identity_corroborated`.
    The latter remains the stricter three-observation predicate used to guard a
    semantic ``off_topic`` correction.  Full-text verification may also use an
    exact Fetch identity route, unless Resolve or the document probe rejects it.
    """
    if not isinstance(task, dict):
        return False
    evidence = task.get("source_identity_evidence")
    reference = task.get("reference")
    if not isinstance(evidence, dict) or not isinstance(reference, dict):
        return False
    resolve = evidence.get("resolve")
    if not isinstance(resolve, dict):
        return False
    if not _explicit_arxiv_revision_admitted(task, source_text):
        return False
    if _user_attested_text(evidence):
        # The user supplied this text: Resolve's warnings bind only once accepted.
        return user_text_admitted_on_resolve(dict(task, source_tier="fulltext"))
    if _resolve_has_hard_identity_conflict(resolve):
        return False
    if identity_attested:
        return source_identity_attestation_block_reason(task, source_text) is None
    proof_state, _proof = _sources._coordinate_identity_proof_state(
        reference, resolve,
    )
    if proof_state != "absent" and not _coordinate_proof_admissible_for_verify(
        reference, resolve, evidence,
    ):
        return False
    entry_status = str(evidence.get("identity_status") or "").strip().lower()
    if entry_status == "cited_url_reachable":
        return _cited_url_identity_admitted(task, source_text)
    if str(evidence.get("mapping") or "").strip() == "cited_url":
        if source_identity_attestation_block_reason(task, source_text) is not None:
            return False
    if _bibliographic_identity_corroborated(
        task,
        source_text,
        allow_citation_owned_title_alignment=True,
    ):
        return True
    if _validated_resolved_doi_identity_admitted(
        reference, source_text, resolve, evidence,
    ):
        return True

    entry_signal = str(evidence.get("match_signal") or "").strip().lower()
    try:
        entry_score = float(evidence.get("match_score"))
    except (TypeError, ValueError):
        entry_score = 0.0
    exact_route = entry_status in _EXACT_FULLTEXT_ADMISSION_STATUSES or (
        entry_status == "exact_identifier"
        and entry_signal in {"doi", "pmid"}
        and entry_score >= 0.95
    )
    if not exact_route:
        return False
    return _document_identity_shortcut_accepted(reference, source_text, resolve)


def apply_off_topic_gate(
    enriched: dict,
    task: dict,
    outcome: str | None,
    source_text: str,
) -> bool:
    """Withhold identity-only ``off_topic``; return whether the gate fired."""
    if not enriched.get("accepted") or outcome != "off_topic":
        return False
    if not bibliographic_identity_corroborated(task, source_text):
        return False
    enriched["accepted"] = False
    enriched["outcome"] = "uncertain"
    enriched["guard_code"] = "identity_corroborated_off_topic"
    enriched["guard_reason"] = (
        "off_topic withheld: entry, resolver metadata, and document front matter "
        "corroborate the cited bibliographic identity; semantic relevance remains uncertain"
    )
    enriched["terminal_cause"] = "identity_corroborated_off_topic"
    task["terminal_cause"] = "identity_corroborated_off_topic"
    return True
