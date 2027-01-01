# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Closed advisory evidence describing the language of selected work titles."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import version as distribution_version
import json
import math
import re
import threading
import unicodedata
from typing import Any

from ..matching.titles import _titles_exactly_match
from .title_records import (
    _TITLE_FIELD_RULES,
    _valid_native_record_id,
    selected_title_aliases,
)
from ..word_lists import any_of, word_list


_METHOD = {
    "engine": "lingua-language-detector",
    "version": "2.2.0",
    "policy": "title-language/v1",
    "accuracy": "high",
    "languages": ["en", "de", "fr", "es", "it", "pt", "nl"],
    "min_relative_distance": 0.2,
    "min_confidence": 0.65,
    "min_margin": 0.2,
    "min_letters": 8,
}
_TOP_FIELDS = frozenset({
    "version", "kind", "reason", "input_sha256", "method", "cited", "records",
})
_ESTIMATE_FIELDS = frozenset({
    "title", "language", "candidate_language", "confidence",
    "runner_up_confidence", "reason",
})
_RECORD_FIELDS = _ESTIMATE_FIELDS | frozenset({
    "origin", "provider", "provider_record_id", "source_field",
})
_IDENTIFIED_STATUSES = frozenset({"identified", "identified_with_errors"})
_STRONG_IDENTITY_STATES = (
    "resolved_strong_declared", "resolved_strong_discovered",
)
_LANGUAGES = frozenset(_METHOD["languages"])
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_DETECTOR: Any | None = None
_DETECTOR_LOCK = threading.Lock()

# Telling English from every other language written in Latin letters, romanised
# Russian or Chinese included: which of them it is does not matter. Latin is left
# out, or the names of species and diseases would pass English titles off as Latin.
# With these limits 1 of 1,480 English titles reads as not English.
_ENGLISH_OR_OTHER_LANGUAGES = (
    "ENGLISH", "GERMAN", "FRENCH", "SPANISH", "ITALIAN", "PORTUGUESE", "DUTCH", "POLISH",
    "CZECH", "SLOVAK", "SLOVENE", "CROATIAN", "HUNGARIAN", "ROMANIAN", "TURKISH", "SWEDISH",
    "DANISH", "BOKMAL", "FINNISH", "INDONESIAN", "CATALAN",
)
_ENGLISH_ONLY_WORD = re.compile(rf"\b(?:{any_of(word_list('title_words', 'english_only_words'))})\b", re.IGNORECASE)
_ENGLISH = 0.2
_NOT_ENGLISH = 0.05
_NOT_ENGLISH_WORDS = 4  # "Carcinoma in situ" and "Kernel QuantTree" look foreign and are not
_WORD = re.compile(r"[^\W\d_]{2,}")


def _policy() -> dict[str, Any]:
    return {**_METHOD, "languages": list(_METHOD["languages"])}


def _get_detector() -> Any:
    """Create the one high-accuracy detector on first eligible title only."""
    global _DETECTOR
    if _DETECTOR is not None:
        return _DETECTOR
    with _DETECTOR_LOCK:
        if _DETECTOR is not None:
            return _DETECTOR
        installed = distribution_version("lingua-language-detector")
        if installed != _METHOD["version"]:
            raise RuntimeError(
                "lingua-language-detector version does not match title-language/v1"
            )
        from lingua import Language, LanguageDetectorBuilder

        detector_languages = (
            Language.ENGLISH,
            Language.GERMAN,
            Language.FRENCH,
            Language.SPANISH,
            Language.ITALIAN,
            Language.PORTUGUESE,
            Language.DUTCH,
        )
        # Lingua defaults to high accuracy. Do not enable low-accuracy mode or
        # preload models outside the seven languages named by this policy.
        _DETECTOR = (
            LanguageDetectorBuilder.from_languages(*detector_languages)
            .with_minimum_relative_distance(_METHOD["min_relative_distance"])
            .build()
        )
    return _DETECTOR


@lru_cache(maxsize=1)
def _english_or_other_detector() -> Any:
    from lingua import Language, LanguageDetectorBuilder

    return LanguageDetectorBuilder.from_languages(
        *(getattr(Language, name) for name in _ENGLISH_OR_OTHER_LANGUAGES)
    ).build()


def _is_latin_script(title: str) -> bool | None:
    """Whether the title is written in Latin letters; None when it mixes scripts."""
    letters = [character for character in title if character.isalpha()]
    latin = sum(unicodedata.name(character, "").startswith("LATIN") for character in letters)
    if not letters or 0.2 * len(letters) < latin < 0.8 * len(letters):
        return None
    return latin > len(letters) / 2


def _is_english(title: str) -> bool | None:
    """Whether a title in Latin letters is English; None when that cannot be told."""
    if _letter_count(title) < _METHOD["min_letters"]:
        return None
    from lingua import Language

    english = _english_or_other_detector().compute_language_confidence(title, Language.ENGLISH)
    if english >= _ENGLISH:
        return True
    if _ENGLISH_ONLY_WORD.search(title) or len(_WORD.findall(title)) < _NOT_ENGLISH_WORDS:
        return None
    return False if english < _NOT_ENGLISH else None


def written_in_another_script(entry: object, titles: list, cited_year: object, year: object) -> bool:
    """Whether a citation and a record of nearly the same year have no letters in common.

    "Иванов А.А. ЖЭТФ. 2014;145:77" cites the article that the English edition prints as
    Ivanov, JETP 118, 69: names, titles and places tell nothing. A translation follows
    within a year, so years further apart still do.
    """
    script = _is_latin_script(entry) if isinstance(entry, str) else None
    if script is None or {_is_latin_script(title) for title in titles} != {not script}:
        return False
    years = str(cited_year or ""), str(year or "")
    return not all(value.isdecimal() for value in years) or abs(int(years[0]) - int(years[1])) <= 1


def _titles_differ_in_script_or_english(cited: str, registered: str) -> bool:
    """Whether one title is in Latin letters and the other is not, or only one is English."""
    scripts = _is_latin_script(cited), _is_latin_script(registered)
    if None in scripts:
        return False
    if scripts[0] != scripts[1]:
        return True
    return scripts == (True, True) and {_is_english(cited), _is_english(registered)} == {True, False}


def _language_code(language: Any) -> str:
    code = language.iso_code_639_1.name.casefold()
    if code not in _LANGUAGES:
        raise RuntimeError("Lingua returned a language outside title-language/v1")
    return code


def _letter_count(title: str) -> int:
    return sum(unicodedata.category(character).startswith("L") for character in title)


def _estimate(title: str) -> dict[str, Any]:
    letters = _letter_count(title)
    if letters < _METHOD["min_letters"]:
        return {
            "title": title,
            "language": None,
            "candidate_language": None,
            "confidence": None,
            "runner_up_confidence": None,
            "reason": "too_short",
        }

    detector = _get_detector()
    values = detector.compute_language_confidence_values(title)
    if not isinstance(values, list):
        raise RuntimeError("Lingua returned an invalid confidence-value collection")

    ranked: list[tuple[str, float]] = []
    seen_languages: set[str] = set()
    for value in values:
        code = _language_code(value.language)
        if code in seen_languages:
            raise RuntimeError("Lingua returned duplicate language confidence values")
        seen_languages.add(code)
        score = value.value
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise RuntimeError("Lingua returned a non-numeric confidence value")
        score = float(score)
        if not math.isfinite(score) or score < 0.0 or score > 1.0:
            raise RuntimeError("Lingua returned an out-of-range confidence value")
        ranked.append((code, score))

    if not ranked:
        return {
            "title": title,
            "language": None,
            "candidate_language": None,
            "confidence": None,
            "runner_up_confidence": None,
            "reason": "no_signal",
        }

    ranked.sort(key=lambda item: (-item[1], item[0]))
    candidate, confidence_raw = ranked[0]
    runner_up_raw = ranked[1][1] if len(ranked) > 1 else 0.0
    if confidence_raw == 0.0 and runner_up_raw == 0.0:
        return {
            "title": title,
            "language": None,
            "candidate_language": None,
            "confidence": 0.0,
            "runner_up_confidence": 0.0,
            "reason": "no_signal",
        }

    detected = detector.detect_language_of(title)
    detected_code = None if detected is None else _language_code(detected)
    if detected_code is not None and detected_code != candidate:
        raise RuntimeError("Lingua detection and confidence ranking disagree")

    confidence = round(confidence_raw, 6)
    runner_up = round(runner_up_raw, 6)
    accepted = (
        detected_code is not None
        and confidence >= _METHOD["min_confidence"]
        and round(confidence - runner_up, 6) >= _METHOD["min_margin"]
    )
    return {
        "title": title,
        "language": candidate if accepted else None,
        "candidate_language": candidate,
        "confidence": confidence,
        "runner_up_confidence": runner_up,
        "reason": "detected" if accepted else "ambiguous",
    }


def _literal_title_key(title: str) -> str:
    return _display_title(title).casefold()


def _display_title(title: str) -> str:
    """Match the persisted display projection without rewriting native evidence."""
    return unicodedata.normalize("NFC", " ".join(title.split()))


def _record_input(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": record["title"],
        "origin": record["origin"],
        "provider": record["provider"],
        "provider_record_id": record["provider_record_id"],
        "source_field": record["source_field"],
    }


def _input_sha256(
    method: dict[str, Any], cited_title: str, records: list[dict[str, Any]],
) -> str:
    payload = {
        "method": method,
        "cited_title": cited_title,
        "records": [_record_input(record) for record in records],
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return sha256(canonical).hexdigest()


def _selected_record_inputs(
    reference: dict[str, Any], result: dict[str, Any],
) -> list[dict[str, Any]] | None:
    canonical_value = result.get("matched_title")
    if not isinstance(canonical_value, str):
        return None
    canonical = _display_title(canonical_value)
    if not canonical.strip():
        return None

    records = [{
        "title": canonical,
        "origin": "canonical",
        "provider": None,
        "provider_record_id": None,
        "source_field": None,
    }]
    seen = {_literal_title_key(canonical)}
    for alias in selected_title_aliases(reference, result):
        title = _display_title(alias["title"])
        key = _literal_title_key(title)
        if key in seen:
            continue
        seen.add(key)
        records.append({
            "title": title,
            "origin": "alias",
            "provider": alias["provider"],
            "provider_record_id": alias["provider_record_id"],
            "source_field": alias["source_field"],
        })
    return records


def _adjudications(result: dict[str, Any]) -> list[Any]:
    evidence = result.get("evidence_profile")
    adjudications = []
    if isinstance(evidence, dict) and "bibliographic_adjudication" in evidence:
        adjudications.append(evidence.get("bibliographic_adjudication"))
    if "bibliographic_adjudication" in result:
        adjudications.append(result.get("bibliographic_adjudication"))
    return adjudications


def _adjudication_is_adverse(result: dict[str, Any]) -> bool:
    for adjudication in _adjudications(result):
        if adjudication is None:
            continue
        if not isinstance(adjudication, dict):
            return True
        status = adjudication.get("identity_status")
        if status is not None and (
            not isinstance(status, str) or status not in _IDENTIFIED_STATUSES
        ):
            return True
    return False


def _generation_is_eligible(reference: Any, result: Any) -> bool:
    if not isinstance(reference, dict) or not isinstance(result, dict):
        return False
    if result.get("status") != "resolved":
        return False
    if result.get("title_flag") not in ("warn", "mismatch"):
        return False
    identity = result.get("identity")
    if not isinstance(identity, dict) or identity.get("is_strong") is not True:
        return False
    if identity.get("scheme") in (None, "", "none"):
        return False
    if not isinstance(identity.get("value"), str) or not identity["value"].strip():
        return False
    if identity.get("class_") in (None, "", "none"):
        return False
    if result.get("identity_state") not in _STRONG_IDENTITY_STATES:
        return False
    for adjudication in _adjudications(result):
        if (
            not isinstance(adjudication, dict)
            or not isinstance(adjudication.get("identity_status"), str)
            or adjudication.get("identity_status") not in _IDENTIFIED_STATUSES
        ):
            return False
    if _adjudication_is_adverse(result):
        return False
    return True


def _same_language_kind(cited_language: str | None, records: list[dict[str, Any]]):
    if cited_language is None:
        return "language_undetermined", "language_uncertain"
    record_languages = [record["language"] for record in records]
    if any(language == cited_language for language in record_languages):
        return "same_language_discrepancy", "record_title_in_cited_language"
    if all(language is not None for language in record_languages):
        return "probable_translation", "different_title_languages"
    return "language_undetermined", "language_uncertain"


def title_discordance_is_same_language(
    reference: dict[str, Any], result: dict[str, Any],
) -> bool:
    """Whether a registered title is positively detected in the cited title's language.

    Only a positive same-language detection counts: an undetermined language on
    either side, or a probable translation, is not a same-language discordance.
    """
    cited_value = reference.get("title")
    if not isinstance(cited_value, str) or not cited_value.strip():
        return False
    record_inputs = _selected_record_inputs(reference, result)
    if not record_inputs:
        return False
    cited = _estimate(_display_title(cited_value))
    records = [_estimate(record["title"]) for record in record_inputs]
    kind, _reason = _same_language_kind(cited["language"], records)
    return kind == "same_language_discrepancy"


def title_is_probable_translation(
    reference: dict[str, Any], result: dict[str, Any],
) -> bool:
    """Whether cited and registered titles are positively detected in different languages.

    A title registered for the same work by another archive needs no detection: PubMed
    names "Boswelliasäuren als wirksame Prinzipien ..." by the English title cited.
    An undetermined language claims nothing: technical titles are often guessed wrong.
    Where the languages of the report cannot name both, it is enough that the titles
    are in different scripts, or that exactly one of them is English.
    """
    cited_value = reference.get("title")
    if not isinstance(cited_value, str) or not cited_value.strip():
        return False
    record_inputs = _selected_record_inputs(reference, result)
    cited_title = _display_title(cited_value)
    if not record_inputs or _titles_exactly_match(cited_title, record_inputs[0]["title"]):
        return False
    if any(_titles_exactly_match(cited_title, alias["title"]) for alias in record_inputs[1:]):
        return True
    records = [_estimate(record["title"]) for record in record_inputs]
    kind, _reason = _same_language_kind(_estimate(cited_title)["language"], records)
    if kind == "language_undetermined":
        return all(_titles_differ_in_script_or_english(cited_title, record["title"])
                   for record in record_inputs)
    return kind == "probable_translation"


def build_title_discrepancy(
    reference: dict[str, Any], result: dict[str, Any],
) -> dict[str, Any] | None:
    """Build advisory language evidence for one already-selected Resolve result."""
    if not _generation_is_eligible(reference, result):
        return None
    cited_title_value = reference.get("title")
    if cited_title_value is not None and not isinstance(cited_title_value, str):
        return None
    cited_title = _display_title(cited_title_value or "")
    record_inputs = _selected_record_inputs(reference, result)
    if not record_inputs:
        return None
    if any(
        _titles_exactly_match(cited_title, record["title"])
        for record in record_inputs
    ):
        return None

    method = _policy()
    cited = _estimate(cited_title)
    records = []
    for record in record_inputs:
        records.append({**record, **_estimate(record["title"])})
    kind, reason = _same_language_kind(cited["language"], records)
    value = {
        "version": 1,
        "kind": kind,
        "reason": reason,
        "input_sha256": _input_sha256(method, cited_title, records),
        "method": method,
        "cited": cited,
        "records": records,
    }
    return normalize_title_discrepancy(value)


def _validate_method(value: Any) -> None:
    if type(value) is not dict or set(value) != set(_METHOD):
        raise ValueError("title_discrepancy method is malformed")
    for key, expected in _METHOD.items():
        if type(value[key]) is not type(expected) or value[key] != expected:
            raise ValueError("title_discrepancy method does not match title-language/v1")


def _validate_confidence_pair(row: dict[str, Any]) -> tuple[float, float] | None:
    confidence = row["confidence"]
    runner_up = row["runner_up_confidence"]
    if confidence is None and runner_up is None:
        return None
    if type(confidence) is not float or type(runner_up) is not float:
        raise ValueError("title_discrepancy confidences must be paired floats")
    if (
        not math.isfinite(confidence) or not math.isfinite(runner_up)
        or not 0.0 <= runner_up <= confidence <= 1.0
        or round(confidence, 6) != confidence
        or round(runner_up, 6) != runner_up
    ):
        raise ValueError("title_discrepancy confidence is outside its closed range")
    return confidence, runner_up


def _validate_estimate(row: dict[str, Any], *, allow_empty_title: bool) -> None:
    title = row["title"]
    if type(title) is not str or "\x00" in title:
        raise ValueError("title_discrepancy title must be text")
    if _display_title(title) != title:
        raise ValueError("title_discrepancy title is not canonically displayed")
    if not allow_empty_title and not title.strip():
        raise ValueError("title_discrepancy record title must be nonempty")
    language = row["language"]
    candidate = row["candidate_language"]
    if language is not None and (
        type(language) is not str or language not in _LANGUAGES
    ):
        raise ValueError("title_discrepancy language is unsupported")
    if candidate is not None and (
        type(candidate) is not str or candidate not in _LANGUAGES
    ):
        raise ValueError("title_discrepancy candidate language is unsupported")
    pair = _validate_confidence_pair(row)
    reason = row["reason"]
    letters = _letter_count(title)
    if reason == "too_short":
        if (
            letters >= _METHOD["min_letters"] or language is not None
            or candidate is not None or pair is not None
        ):
            raise ValueError("title_discrepancy too-short estimate is inconsistent")
        return
    if letters < _METHOD["min_letters"]:
        raise ValueError("title_discrepancy evaluated a too-short title")
    if reason == "no_signal":
        if language is not None or candidate is not None:
            raise ValueError("title_discrepancy no-signal estimate has a language")
        if pair is not None and pair != (0.0, 0.0):
            raise ValueError("title_discrepancy no-signal confidence is inconsistent")
        return
    if reason == "ambiguous":
        if language is not None or candidate is None or pair is None or pair[0] <= 0.0:
            raise ValueError("title_discrepancy ambiguous estimate is inconsistent")
        return
    if reason == "detected":
        if (
            language is None or candidate != language or pair is None
            or pair[0] < _METHOD["min_confidence"]
            or round(pair[0] - pair[1], 6) < _METHOD["min_margin"]
        ):
            raise ValueError("title_discrepancy detected estimate is inconsistent")
        return
    raise ValueError("title_discrepancy estimate reason is unsupported")


def _validate_provenance(records: list[Any]) -> None:
    canonical_count = 0
    seen: set[str] = set()
    for index, row in enumerate(records):
        if type(row) is not dict or set(row) != _RECORD_FIELDS:
            raise ValueError("title_discrepancy record is malformed")
        _validate_estimate(row, allow_empty_title=False)
        key = _literal_title_key(row["title"])
        if key in seen:
            raise ValueError("title_discrepancy records contain duplicate titles")
        seen.add(key)
        if row["origin"] == "canonical":
            canonical_count += 1
            if (
                index != 0 or row["provider"] is not None
                or row["provider_record_id"] is not None
                or row["source_field"] is not None
            ):
                raise ValueError("title_discrepancy canonical provenance is invalid")
            continue
        if row["origin"] != "alias":
            raise ValueError("title_discrepancy record origin is unsupported")
        provider = row["provider"]
        record_id = row["provider_record_id"]
        source_field = row["source_field"]
        if (
            type(provider) is not str or provider not in _TITLE_FIELD_RULES
            or type(record_id) is not str or not record_id or record_id.strip() != record_id
            or "\x00" in record_id
            or not _valid_native_record_id(provider, record_id)
            or type(source_field) is not str
            or _TITLE_FIELD_RULES[provider].fullmatch(source_field) is None
        ):
            raise ValueError("title_discrepancy alias provenance is invalid")
    if canonical_count != 1 or not records or records[0]["origin"] != "canonical":
        raise ValueError("title_discrepancy requires one canonical record first")


def normalize_title_discrepancy(value: Any) -> dict[str, Any]:
    """Validate and copy the closed selected-Resolve advisory DTO."""
    if type(value) is not dict or set(value) != _TOP_FIELDS:
        raise ValueError("title_discrepancy has an unexpected shape")
    if type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("title_discrepancy version is unsupported")
    _validate_method(value["method"])
    if type(value["cited"]) is not dict or set(value["cited"]) != _ESTIMATE_FIELDS:
        raise ValueError("title_discrepancy cited estimate is malformed")
    _validate_estimate(value["cited"], allow_empty_title=True)
    records = value["records"]
    if type(records) is not list or not records:
        raise ValueError("title_discrepancy records must be a nonempty list")
    _validate_provenance(records)
    if any(
        _titles_exactly_match(value["cited"]["title"], record["title"])
        for record in records
    ):
        raise ValueError("title_discrepancy conflicts with an exact selected title")
    expected_kind, expected_reason = _same_language_kind(
        value["cited"]["language"], records,
    )
    if value["kind"] != expected_kind or value["reason"] != expected_reason:
        raise ValueError("title_discrepancy kind or reason is inconsistent")
    digest = value["input_sha256"]
    if type(digest) is not str or _DIGEST_RE.fullmatch(digest) is None:
        raise ValueError("title_discrepancy input digest is malformed")
    if digest != _input_sha256(value["method"], value["cited"]["title"], records):
        raise ValueError("title_discrepancy input digest does not match its titles")
    return deepcopy(value)


def title_discrepancy_matches(
    value: Any,
    reference: dict[str, Any],
    result: dict[str, Any],
) -> bool:
    """Check advisory freshness against current selected titles without detection."""
    try:
        normalized = normalize_title_discrepancy(value)
        if not isinstance(reference, dict) or not isinstance(result, dict):
            return False
        if result.get("status") != "resolved":
            return False
        if _adjudication_is_adverse(result):
            return False
        cited_value = reference.get("title")
        if cited_value is not None and not isinstance(cited_value, str):
            return False
        cited_title = _display_title(cited_value or "")
        record_inputs = _selected_record_inputs(reference, result)
        if not record_inputs:
            return False
        if _literal_title_key(normalized["cited"]["title"]) != _literal_title_key(
            cited_title,
        ):
            return False
        current_records = [_record_input(record) for record in record_inputs]
        stored_records = [_record_input(record) for record in normalized["records"]]
        if current_records != stored_records:
            return False
        if any(
            _titles_exactly_match(cited_title, record["title"])
            for record in record_inputs
        ):
            return False
        return normalized["input_sha256"] == _input_sha256(
            normalized["method"], cited_title, record_inputs,
        )
    except (KeyError, TypeError, ValueError):
        return False
