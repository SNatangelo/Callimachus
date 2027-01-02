# core/report/ai_summary/consistency.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic check that a summary does not contradict the report it summarises.

The check reads only the packet the model received. It refuses a summary
that names another overall judgement, gives a total or count the report does
not have, or declares everything clear on a run that is not green. It cannot
prove prose true; it stops the contradictions a reader would act on.
"""
from __future__ import annotations

import os
import re
from typing import Any

from core.report.ai_summary.packet import SummaryPacketError
from core.report.markdown.existence_labels import record_not_accepted
from core.report.verification_projection import is_unconfirmed


class SummaryContradictionError(SummaryPacketError):
    """The summary states a verdict, count or judgement the report does not have."""

    def __init__(self, reason: str, summary: dict) -> None:
        super().__init__(f"AI summary contradicts the report: {reason}")
        self.reason = reason
        self.summary = summary


# The report's own judgement labels, as the prompt glossary gives them.
_LABELS = {
    "green": ("citation support is acceptable", "il supporto delle citazioni è accettabile"),
    "yellow": ("citation findings to review", "citazioni da rivedere"),
    "red": ("serious citation problems found", "rilevati gravi problemi nelle citazioni"),
    "grey": ("too little could be judged", "troppo poco è stato valutato"),
}
_COLOUR_WORDS = {
    "green": "green|verde|verdi", "yellow": "yellow|giallo|gialla|gialli|gialle",
    "red": "red|rosso|rossa|rossi|rosse", "grey": "grey|gray|grigio|grigia|grigi|grigie",
}
_COLOUR = "|".join(_COLOUR_WORDS.values())
# A colour counts only when it is bound to a judgement noun ("the assessment
# is yellow", "giudizio giallo", "a green rating"): surnames such as Rossi or
# Green and idioms such as "red flag" are not judgements.
_JUDGE_NOUN = (
    r"assessment|judge?ment|verdict|rating|result|outcome|status|state|light|traffic light"
    r"|valutazione|giudizio|esito|verdetto|risultato|stato|semaforo|classificazione"
)
_BOUND_COLOUR = (
    re.compile(rf"\b(?:{_JUDGE_NOUN})\b(?P<filler>(?:\s+[\w']+){{0,4}}?)\s*(?:\b(?:is|was|remains|è|era|resta|rimane)\b|:|=)"
               rf"\s*(?:(?:the|a|an|il|lo|la|un|una|di)\s+)?(?:(?:colour|color|colore)\s+)?(?P<colour>{_COLOUR})\b"),
    re.compile(rf"\b(?:{_JUDGE_NOUN})(?P<filler>(?:\s+(?:complessiv[aeio]|general[ei]|finale|overall))?)\s+(?P<colour>{_COLOUR})\b"),
    re.compile(rf"\b(?:rated|classificat[aeio]|giudicat[aeio])(?P<filler>)\s+(?:as\s+|come\s+)?(?P<colour>{_COLOUR})\b"),
    re.compile(rf"(?P<filler>)\b(?P<colour>{_COLOUR})\s+(?:overall\s+)?(?:assessment|rating|verdict|judge?ment|result|status|light)\b"),
)
_NEGATION = re.compile(r"\b(?:not|never|no|none|cannot|neither|nor|without|non|mai|nessun[aeo]?|né)\b|n't\b")
_MARKER = re.compile(r"\[\s*\d")
_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "un": 1, "uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6,
    "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "undici": 11, "dodici": 12,
}
_NUMBER = r"(?:\d+|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + r")"
_NOUNS = {
    "claims": r"claims?|affermazion[ei]",
    "references": (r"references?|sources?|works?|papers?|entries|entry|articles?|titles?|riferiment[oi]|font[ei]"
                   r"|referenz[ae]|oper[ae]|voc[ei]|articol[oi]|titol[oi]"),
    "pairs": r"pairs?|coppi[ae]",
    "citations": r"citations?|citazion[ei]",
}
_NOUN = "|".join(_NOUNS.values())
_FOUND_VERB = (r"found|identified|confirmed|resolved|located|retrieved|trovat[aeio]|identificat[aeio]"
               r"|confermat[aeio]|risolt[aeio]|reperit[aeio]")
_SUPPORTED_VERB = r"supported|sostenut[aeio]|supportat[aeio]"
_OTHER_VERB = r"verified|correct|accurate|valid|verificat[aeio]|corrett[aeio]|accurat[aeio]|valid[aeio]"
_POSITIVE = rf"(?P<verb>{_FOUND_VERB}|{_SUPPORTED_VERB}|{_OTHER_VERB})"
# "source passage", "testo della fonte": the noun is not the run's sources.
_NOT_COMPOUND = r"(?!'|\s+(?:passages?|text|excerpts?|quotes?|quotations?|pass[oi]|passaggi?o?|testo|estratt[oi]))"
_QUANTIFIER = r"(?:all|every|each|tutt[aeio]|ogni|ciascun[oa]?)"
_ARTICLE = r"(?:the|these|its|le|i|gli|la|il|l'|queste|questi)"
# "all [of] [the] [12] [cited bibliographic] references … found"; matched at
# each quantifier, so one sentence can make several claims.
_ALL_POSITIVE = re.compile(
    rf"{_QUANTIFIER}\b(?:\s+(?:one|single|uno|una))?(?:\s+(?:of|di|dei|delle|degli))?"
    rf"(?:\s+{_ARTICLE}\b|\s*l')?(?:\s+{_NUMBER}\b)?"
    rf"(?:(?P<mods>(?:\s+(?!(?:{_NOUN})\b(?!'))[\w']+){{0,2}}?)\s+(?P<noun>{_NOUN})\b{_NOT_COMPOUND})?"
    rf"(?P<tail>[^.;!?]{{0,80}}?)\b{_POSITIVE}\b"
)
_QUANTIFIER_AT = re.compile(rf"\b{_QUANTIFIER}\b")
_QUALIFIED = re.compile(r"\b(?:partial\w*|partly|parzial\w*|in parte)\b")
_DEMONSTRATIVE = re.compile(r"\b(?:these|those|such|queste|questi|quelle|quelli|tali)\b")
_FULLY = re.compile(
    rf"(?:^|\b{_ARTICLE}\s+|\bl')(?P<noun>citations|references|sources|claims|citazioni|riferimenti|fonti|affermazioni)"
    rf"\s+(?:are|were|sono|risultano|appaiono)(?:\s+(?:all|tutte|tutti))?(?:\s+stat[ei])?"
    rf"\s+(?:fully|completely|entirely|pienamente|interamente|completamente)\s+{_POSITIVE}\b"
)
# "almost all", "most of the", "quasi tutte": not an absolute.
_APPROXIMATE = re.compile(
    r"\b(?:almost|nearly|virtually|practically|mostly|most|many|some|quasi|pressoché|praticamente|maggior parte"
    r"|gran parte|molt[ei]|alcun[ei])\b(?:\W+[\w']+){0,2}\W*$"
)
# "the remaining citations are all supported": the rest after named exceptions.
_NARROW = re.compile(r"\b(?:remaining|other|others|rest|further|altr[aeio]|restanti|rimanenti|resto|ulterior[ei])\b")
_EVERYTHING = re.compile(
    rf"\b(?:everything|tutto)\b(?P<tail>[^.;!?]{{0,40}}?)\b(?:{_FOUND_VERB}|{_SUPPORTED_VERB}|{_OTHER_VERB}"
    r"|fine|in order|clear|a posto|in regola|in ordine)\b"
)
_NO_PROBLEMS_FORM = (
    r"(?:\bno\b|\bnessun[aeo]?\b|\bnone of\b[^.;!?]{{0,30}}?\b(?:has|have|shows?|contains?|presenta(?:no)?|ha(?:nno)?)\b"
    r"|\bwithout any\b|\bnon (?:ci sono|presenta(?:no)?|ha(?:nno)?|emergono|risultano|sono emersi)\b)"
    r"(?P<tail>[^.;!?]{{0,{window}}}?)\b(?:problems?|issues?|findings?|errors?|concerns?|flags?|problem[ia]|rilievi"
    r"|rilievo|error[ei]|criticità|anomali[ae])\b"
)
# The long window serves a sources subject only; any other claim is read within 30 characters.
_NO_PROBLEMS = re.compile(_NO_PROBLEMS_FORM.format(window=60))
_NO_PROBLEMS_SHORT = re.compile(_NO_PROBLEMS_FORM.format(window=30))
# Only an unqualified "no problems" claims the whole run: "no fabrication
# concerns" or "nessun errore bibliografico" speak of one kind of finding.
_GENERIC_QUALIFIER = re.compile(
    r"(?:\s*(?:any|alcun[ao]?|significant|particular|real|actual|apparent|evident|obvious|particolari|significativ[aeio]"
    r"|evident[ei]|apparent[ei])\b)*\s*"
)
# "nessun errore bibliografico": an Italian qualifier follows the noun.
_KIND_AFTER = re.compile(
    r"^\s*(?:bibliografic[aoie]|bibliografich[ei]|formal[ei]|stilistic[aoie]|stilistich[ei]|tipografic[aoie]"
    r"|tipografich[ei]|editorial[ei]|di (?:stile|formattazione|fabbricazione|identità|ritrattazione|citazione))\b"
)
_SOURCES_OBJECT = re.compile(
    r"^\s*(?:with|in|for|about|con|nelle|nei|negli|per|riguardo)\s+(?:(?:the|le|i|gli)\s+)?"
    r"(?:sources|references|fonti|riferimenti)\b(?!\s+(?:cited|citat[ei])\s+(?:in|for|per|nel|nella))"
)
_SERIOUS = re.compile(r"\b(?:serious|major|critical|severe|grav[ei]|seri[aio]?|maggiori|critic(?:[aeio]|he))\b")
# "serie" is also a noun ("una serie di citazioni", "in questa serie"): it is
# the adjective only beside the problem noun ("serie criticità", "criticità serie").
_SERIOUS_BEFORE = re.compile(r"\bserie\s*$")
_SERIOUS_AFTER = re.compile(r"\s*(?:" + _SERIOUS.pattern + r"|\bserie\b(?!\s+di\b))")
# "Nothing serious to correct": the serious word right after "nothing"; in
# "nulla nell'edizione critica da rivedere" it names the edition.
_NOTHING_SERIOUS_HEAD = re.compile(
    r"^\w+\s+(?:di\s+)?(?:(?:at all|all that|too|really|truly|very|particularly|especially|overly|that|so"
    r"|affatto|troppo|davvero|veramente|realmente|proprio|molto|particolarmente|eccessivamente|così|poi così)"
    r"\s+){0,2}" + _SERIOUS.pattern
)
# "Nessuna citazione ha problemi": the subject is every citation, not one kind of finding.
_ALL_SOURCES_SUBJECT = re.compile(
    r"\s*(?:(?:of the|delle|dei|degli|tra le|fra le|tra i|fra i)\s+)?(?:\d+\s+)?(?:cited\s+)?"
    r"(?:citations?|sources?|references?|citazion[ei]|font[ei]|riferiment[oi])"
    r"(?:\s+(?:cited|citat[aeio]|bibliografic[aio]|bibliografich[ei]))?"
    r"(?:\s+(?:has|have|had|shows?|showed|shown|contains?|contained|presents?|presented|ha|hanno|aveva(?:no)?"
    r"|presenta(?:no)?|presentava(?:no)?|presentat[aeio]|mostra(?:no)?|mostrat[aeio]|contiene|contengono)){1,2}"
    r"(?:\s+(?:any|alcun[ao]?|dei|degli|delle))?\s*"
)
# The noun "serie" counts the sources, it does not narrow the problems:
# "nessuna serie presenta problemi", "nessuna serie di problemi".
_SERIES_NOUN = re.compile(r"\bserie\b(?!\s*$)")
_NOTHING_TO_REVIEW = re.compile(
    r"\b(?:nothing|nulla|niente)\b[^.;:!?]{0,30}?\b(?:review|reviewed|check|checked|correct|corrected|fix|fixed"
    r"|rivedere|controllare|correggere|segnalare)\b"
)
_NOTHING_SERIOUS = re.compile(
    r"\b(?:nothing serious|no serious|no major|no critical|niente di grave|nulla di grave|niente di serio"
    r"|nulla di serio"
    r"|nessun problema grave|nessun rilievo grave|nessuna criticità grave)\b"
)
# An exception only qualifies an absolute when it names what is excepted: a
# marker, or a counted subject ("but three citations", "except one").
_STRICT_EXCEPTION = r"except|apart from|other than|besides|tranne|eccett[aeio]|salvo|a parte|ad eccezione"
_EXCEPTION = re.compile(
    rf"\b(?P<word>{_STRICT_EXCEPTION}|but|however|although|though|while|whereas|ma|tuttavia|però|sebbene|benché"
    r"|anche se|mentre)\b"
)
_EXCEPTED_COUNT = re.compile(
    r"^\W*(?:(?:the|a|an|only|just|solo|soltanto|for|per|di|il|la|le|i|gli|un|una|that|che)\s+)*"
    rf"(?P<count>{_NUMBER}|some|several|few|a few|alcun[aeio]|diverse|diversi|qualche|poche|pochi)\b"
    rf"(?P<noun>\s+(?:[\w']+\s+)?(?:{_NOUN}|of them|di esse|di essi|di loro)\b)?"
)
_PARTICIPLE = (r"cited|listed|mentioned|checked|reviewed|examined|referenced|quoted|used|included|bibliographic"
               r"|citat[aeio]|elencat[aeio]|utilizzat[aeio]|usat[aeio]|inclus[aeio]"
               r"|menzionat[aeio]|riportat[aeio]|presenti|contenut[aeio]|controllat[aeio]|esaminat[aeio]"
               r"|bibliografic[aeio]|bibliografich[ei]")
_PREPOSITION = re.compile(
    r"^\s*(?:in|of|for|from|by|with|within|on|about|at|among|that|which|who|citing|per|di|del|dello|della|dell'"
    r"|dei|degli|delle|nel|nello|nella|nei|negli|nelle|da|dal|dalla|dai|dalle|con|su|sul|sulla|tra|fra|che)\b"
)
_GLOBAL_OBJECT = re.compile(
    r"^\s*(?:(?:the|this|these|its|their|our|your|il|lo|la|l'|i|gli|le|questo|questa|questi|queste|suo|sua|suoi"
    r"|sue|tuo|tua|vostro|vostra|all|whole|entire|submitted|present|intero|intera|tutt[aeio]|presente)\s*)*"
    r"(?:manuscript|paper|article|text|document|bibliography|study|work|reference list|report|list|citations"
    r"|references|sources|claims|manoscritto|articolo|testo|documento|bibliografia|elenco|lista|studio|lavoro"
    r"|rapporto|referto|citazioni|riferimenti|fonti|affermazioni)\b"
)
_AUXILIARY = (r"are|is|were|was|have|has|had|been|being|sono|è|e|stati|state|stato|stata|risultano|risulta"
              r"|vengono|viene|appaiono|appare")
# An Italian adjective after the noun narrows it: "le affermazioni centrali".
_ADJECTIVE_AFTER = re.compile(
    rf"^\s+(?!(?:{_AUXILIARY}|stat[aeio]|also|now|indeed|anche|ora|both|entrambe|entrambi|tutt[aeio]"
    r"|[a-z]+ly|[a-zà-ù]+mente)\b)[a-zà-ù']+\b(?!\s*\[)"
)
_AUXILIARIES_ONLY = re.compile(
    rf"(?:\s*(?:{_AUXILIARY}|of them|di esse|di essi|di loro|them|now|also|anche|ora|stat[aeio])\b)*\s*"
)
_PROBLEM_VERBS = re.compile(
    rf"^\s*(?:(?:{_AUXILIARY}|stat[aeio]|found|detected|identified|emerged|reported|noted|rilevat[aeio]"
    r"|riscontrat[aeio]|emers[aeio]|trovat[aeio]|segnalat[aeio])\b\s*)+"
)
# "were found to be pertinent" uses "found" as a copula, not as identification.
_COPULA = re.compile(r"^\s*(?:to|that)\b(?!\s+(?:exist|be\s+(?:real|genuine|authentic|the ones)))")
_COUNT = re.compile(
    rf"\b(?P<part>{_NUMBER})\s+(?:of|out of|su|dei|delle|degli)\s+(?:the\s+)?(?P<total>{_NUMBER})\s+"
    r"(?P<noun>" + "|".join(f"(?P<{key}>{pattern})" for key, pattern in _NOUNS.items()) + r")\b"
    r"(?=(?P<rest>[^.;!?]*))"  # A lookahead: one sentence can hold several counts.
)
_COUNT_VERB = re.compile(
    rf"^\s*(?P<neg1>non\s+)?(?:(?:{_AUXILIARY})\s+)*(?P<neg2>(?:not|non)\s+)?"
    rf"(?:(?:fully|correctly|successfully|automatically|all|pienamente|correttamente|automaticamente|tutt[aeio])\s+)?"
    rf"(?P<verb>{_FOUND_VERB}|{_SUPPORTED_VERB})\b(?P<after>[^.;!?]*)"
)
_PARTIAL = re.compile(r"^\s*(?:with errors|con errori|in part|in parte|solo in parte|partially|parzialmente|only in part)\b")


def _overlapping(pattern: re.Pattern[str], text: str):
    """Each match of ``pattern``, including those that start inside an earlier one."""
    pos = 0
    while (match := pattern.search(text, pos)) is not None:
        yield match
        pos = match.start() + 1

def _number(text: str) -> int:
    return int(text) if text.isdigit() else _NUMBERS[text]


def _sentences(text: str) -> list[str]:
    normal = text.replace("’", "'").replace("«", "").replace("»", "").replace("“", "").replace("”", "")
    normal = re.sub(r"\s+", " ", normal).lower()
    # "not only all … are supported" affirms; it is not a negation.
    normal = re.sub(r"\b(?:not only|non solo|non soltanto)\b", "also", normal)
    # Emphasis is not a negation: "all citations, without exception, are supported".
    normal = re.sub(r",?\s*\b(?:without (?:any )?exceptions?|with no exceptions?|none excluded|no exceptions?"
                    r"|senza (?:alcuna )?eccezion[ei]|nessun[ao] esclus[ao]|there is no doubt that|no doubt"
                    r"|without (?:a )?doubt|senza dubbio|non c'è dubbio che)\b,?", "", normal)
    # "([1]–[9])" lists the markers of the noun before it.
    normal = re.sub(r"\(\s*(\[[^()]*)\)", r"\1", normal)
    return [part.strip() for part in re.split(r"(?<=[.!?;])\s+", normal) if part.strip()]


def _marker_ids(text: str) -> set[str]:
    """The source numbers that ``[n]``, ``[n, m]``, ``[n-m]`` and ``[n]–[m]`` name."""
    ids: set[int] = set()
    for match in re.finditer(r"\[([^\]]*)\](?:\s*[-–—]\s*\[\s*(\d+)\s*\])?", text):
        numbers: list[int] = []
        for token in match.group(1).split(","):
            bounds = [int(part) for part in re.findall(r"\d+", token)]
            if len(bounds) == 2 and re.search(r"[-–—]", token) and 0 < bounds[1] - bounds[0] <= 1000:
                numbers.extend(range(bounds[0], bounds[1] + 1))
            else:
                numbers.extend(bounds)
        if match.group(2) and numbers and 0 < int(match.group(2)) - numbers[-1] <= 1000:
            numbers.extend(range(numbers[-1], int(match.group(2)) + 1))
        ids.update(numbers)
    return {str(number) for number in ids}


def _markers(text: str) -> str:
    return ", ".join(f"[{number}]" for number in sorted(_marker_ids(text), key=int)) or "named"


def _facts(packet: dict) -> dict[str, Any]:
    overview = packet.get("overview") or {}
    assessment = overview.get("assessment") or {}
    pairs = packet.get("pairs") or []
    not_found = sum((source.get("identity") or {}).get("status") == "not_found" for source in packet.get("sources") or [])
    references = overview.get("references_total")
    by_display = {}
    for source in packet.get("sources") or []:
        display = re.sub(r"[\[\]\s]", "", str(source.get("display_id") or ""))
        if display:
            by_display[display] = source
    return {
        "state": assessment.get("state"),
        "totals": {
            "claims": {overview.get("claims_total")},
            "references": {references},
            "pairs": {overview.get("pairs_total")},
            # The prompt calls the numbered sources "citations" too.
            "citations": {overview.get("pairs_total"), references,
                          sum(len(claim.get("citations") or []) for claim in packet.get("claims") or [])},
        },
        "found": (overview.get("sources_identity_confirmed"),
                  references - not_found if type(references) is int else None),
        "not_found": (not_found, references - overview.get("sources_identity_confirmed")
                      if type(references) is int and type(overview.get("sources_identity_confirmed")) is int else None),
        "supported": _supported_bounds(packet, with_proposals=False),
        "supported_or_proposed": _supported_bounds(packet, with_proposals=True),
        "hard_findings": assessment.get("hard_findings"),
        "pair_totals": {overview.get("pairs_total"),
                        sum(len(claim.get("citations") or []) for claim in packet.get("claims") or [])},
        "sources": by_display,
        "all_sources": list(packet.get("sources") or []),
        "pairs": pairs,
        "pairs_total": overview.get("pairs_total"),
        "identity_confirmed": overview.get("sources_identity_confirmed"),
        "references_total": references,
    }


def _supported_bounds(packet: dict, *, with_proposals: bool) -> dict[str, tuple[int, int]]:
    """The fewest and most supports a sentence may count; only one that says so counts proposals."""
    supports = [pair for pair in packet.get("pairs") or []
                if (pair.get("verification") or {}).get("semantic_outcome") == "supports"]
    crediting = [pair for pair in supports if _pair_supported(pair)]
    if not with_proposals:
        # The report counts a support nobody confirmed apart from the supports.
        supports = [pair for pair in supports
                    if not is_unconfirmed("supports", pair["verification"].get("assurance"))]
    pairs = (len(crediting), len(supports))
    return {
        "pairs": pairs, "citations": pairs,
        "claims": (len({pair["claim_id"] for pair in crediting}), len({pair["claim_id"] for pair in supports})),
        "sources": (
            sum(_source_supported(source, packet.get("pairs") or [], required=True)
                for source in packet.get("sources") or []),
            len({pair.get("ref_id") for pair in supports}),
        ),
    }


def _within(value: int, bounds: tuple[Any, Any]) -> bool:
    low, high = bounds
    return type(low) is int and type(high) is int and low <= value <= high


def _affirmed(sentence: str, start: int) -> bool:
    return not _NEGATION.search(sentence[max(0, start - 16):start])


def _source_found(source: dict) -> bool:
    # The same rule as the report's sources_identity_confirmed count.
    if record_not_accepted(source.get("identity") or {}, source.get("reference")):
        return False
    identity_status = (source.get("adjudication") or {}).get("identity_status")
    if identity_status is not None:
        return identity_status in {"identified", "identified_with_errors"}
    return (source.get("identity") or {}).get("status") == "resolved"


def _pair_supported(pair: dict) -> bool:
    # A «supports» that is only an unconfirmed proposal is not support.
    verification = pair.get("verification") or {}
    return verification.get("semantic_outcome") == "supports" and verification.get("crediting") is True


def _source_supported(source: dict, pairs: list, *, required: bool) -> bool:
    rows = [pair for pair in pairs if pair.get("ref_id") == source.get("ref_id")]
    return (bool(rows) or not required) and all(_pair_supported(pair) for pair in rows)


def _sources_clear(sources: list, verb: str | None, facts: dict[str, Any], *, named: bool = True) -> bool:
    """True when every source is clear for ``verb`` (``None``: no problem at all).

    A source named as supported needs a supporting pair; among the sources a
    sentence leaves implicit ("the others"), one never cited is not a finding.
    """
    found, supported = _verb_needs(verb)
    required = verb is not None and named
    return all((not found or _source_found(source))
               and (not supported or _source_supported(source, facts["pairs"], required=required))
               for source in sources)


def _named_sources_clear(text: str, verb: str | None, facts: dict[str, Any]) -> bool:
    """True when every source the markers in ``text`` name is clear for ``verb``."""
    sources = [facts["sources"].get(number) for number in _marker_ids(text)]
    if not sources or any(source is None for source in sources):
        return False
    return _sources_clear(sources, verb, facts)


def _verb_needs(verb: str | None) -> tuple[bool, bool]:
    """(identity found, support) that ``verb`` claims; ``None`` claims both."""
    found = verb is None or not re.fullmatch(_SUPPORTED_VERB, verb)
    supported = verb is None or not re.fullmatch(_FOUND_VERB, verb)
    return found, supported


def _run_clear(verb: str | None, facts: dict[str, Any]) -> bool:
    """True when the report itself records the whole run as ``verb``."""
    found, supported = _verb_needs(verb)
    if found and not (type(facts["identity_confirmed"]) is int
                      and facts["identity_confirmed"] == facts["references_total"]):
        return False
    pairs = facts["pairs"]
    return not supported or (
        bool(pairs) and len(pairs) == facts["pairs_total"]
        and all(_pair_supported(pair) for pair in pairs)
    )


def _scope(text: str) -> str:
    """``scoped`` when ``text`` narrows the noun before it to a subset, else ``global``.

    A bare participle ("all cited references were found") does not narrow; a
    preposition does, unless its object is the manuscript or its citations.
    """
    text = re.sub(rf"^(?:\s*(?:{_PARTICIPLE})\b)+", "", text)
    if re.match(r"^\s*\[", text):
        return "scoped"
    match = _PREPOSITION.match(text)
    if match is None:
        return "global"
    obj = text[match.end():]
    if re.match(r"^\s*\[", obj):
        return "scoped"
    if re.fullmatch(r"\s*(?:that|which|che)", match.group(0)):
        # "all references that were cited were found": the clause narrows nothing.
        bare = re.sub(rf"^(?:\s*(?:{_AUXILIARY}|stat[aeio])\b)*(?:\s*(?:{_PARTICIPLE})\b)+", "", obj)
        if bare != obj and _scope(bare) == "global":
            return "global"
    return "global" if _GLOBAL_OBJECT.match(obj) else "scoped"


def _exception(text: str, verb: str | None, facts: dict[str, Any]) -> bool | None:
    """Whether the exception in ``text`` leaves the claim true; ``None`` without one.

    "All references were found except [3]" claims every other source: it
    holds only when the sources it does not name are all clear. "Except
    one" holds only when at most one source falls short.
    """
    match = _EXCEPTION.search(text)
    if match is None:
        return None
    named = text[match.end():]
    markers = _marker_ids(named)
    if markers:
        rest = [source for display, source in facts["sources"].items() if display not in markers]
        return _sources_clear(rest, verb, facts, named=False)
    counted = _EXCEPTED_COUNT.match(named)
    strict = re.fullmatch(_STRICT_EXCEPTION, match.group("word")) is not None
    if counted is None or (counted.group("noun") is None and not strict):
        return None
    if not re.fullmatch(_NUMBER, counted.group("count")):
        # "but some citations": holds when some source does fall short.
        return any(not _sources_clear([source], verb, facts, named=False) for source in facts["all_sources"])
    short = sum(not _sources_clear([source], verb, facts, named=False) for source in facts["all_sources"])
    return 0 < short <= _number(counted.group("count"))


def _excepted(after: str, verb: str | None, facts: dict[str, Any]) -> bool:
    return _exception(after, verb, facts) is True

def _narrowed_rest_clear(context: str, verb: str | None, facts: dict[str, Any]) -> bool:
    """"The remaining citations": the sources not named earlier must be clear."""
    markers = _marker_ids(context)
    if not markers:
        return True  # The excepted ones were described without markers.
    rest = [source for display, source in facts["sources"].items() if display not in markers]
    return _sources_clear(rest, verb, facts, named=False)

def _judgement_reason(sentences: list[str], state: str) -> str | None:
    for sentence in sentences:
        for other, labels in _LABELS.items():
            if other == state or (state in ("red", "grey") and other == "yellow"):
                continue  # A red or grey run also has citations to review.
            for label in labels:
                start = sentence.find(label)
                if start < 0 or not _affirmed(sentence, start):
                    continue
                after = sentence[start + len(label):]
                if other == "yellow" and re.match(r"^\s*[:,]?\s*(?:none|nessun[aeo]?|nothing|nulla|niente)\b", after):
                    continue
                if other == "green" and re.match(
                        r"^\s*(?:for|per|in|nel|nella|di|del|della|with|con|on|su)\b[^.;!?]{0,30}?\[", after):
                    continue  # Support acceptable for the sources named, not the run.
                return f"it uses the {other} judgement label on a {state} report"
        for pattern in _BOUND_COLOUR:
            for match in pattern.finditer(sentence):
                if "[" in match.group("filler") or not _affirmed(sentence, match.start("colour")):
                    continue
                colour = next(key for key, words in _COLOUR_WORDS.items()
                              if re.fullmatch(words, match.group("colour")))
                if colour != state:
                    return f"it calls the overall judgement {colour} on a {state} report"
    return None


def _serious(facts: dict[str, Any]) -> bool:
    """True unless the report records no serious finding (fails closed)."""
    hard = facts["hard_findings"]
    return facts["state"] == "red" or type(hard) is not int or hard > 0


def _all_positive_reason(sentence: str, context: list[str], state: str, facts: dict[str, Any]) -> str | None:
    for quantifier in _QUANTIFIER_AT.finditer(sentence):
        match = _ALL_POSITIVE.match(sentence, quantifier.start())
        if match is None:
            continue
        verb, tail, after = match.group("verb"), match.group("tail"), sentence[match.end():]
        before = sentence[:match.start()]
        if (_NEGATION.search(tail) or not _affirmed(sentence, match.start()) or _APPROXIMATE.search(before)
                or _QUALIFIED.search(tail) or _PARTIAL.match(after)
                or (re.fullmatch(_FOUND_VERB, verb) and _COPULA.match(after))):
            continue
        previous = context[-1] if context else ""
        noun_end = match.end("noun") if match.group("noun") else match.start("verb")
        if _MARKER.search(previous) and _DEMONSTRATIVE.search(sentence[quantifier.end():noun_end]):
            # "Each of these citations is supported": the ones the previous sentence named.
            if _named_sources_clear(previous, verb, facts):
                continue
            return f"it says the sources {_markers(previous)} are {verb} on a {state} report"
        # "All citations except [2] are supported", "all but one reference was found".
        held = _exception(sentence[quantifier.end():match.start("verb")], verb, facts)
        if held is None:
            held = _exception(after, verb, facts)
        if held is not None:
            if held or _run_clear(verb, facts):
                continue
            return f"it says every source it does not except is {verb}, which the report does not record"
        if match.group("noun") is None:
            if not _AUXILIARIES_ONLY.fullmatch(tail):
                continue  # The quantifier is not about the run's citations.
            clause = before[before.rfind(",") + 1:]
            nouns = list(re.finditer(rf"\b(?:{_NOUN})\b", clause))
            if nouns and not _MARKER.search(clause) and _scope(clause[nouns[-1].end():]) == "scoped":
                continue  # "the claims in the introduction are all supported".
            if _NARROW.search(clause):
                # "[2] is partial, while the others are all supported".
                if _narrowed_rest_clear(" ".join(context) + " " + before, verb, facts):
                    continue
                return f"it says the sources not named are {verb} on a {state} report"
            if _MARKER.search(before):
                # "the two claims citing [1]: each was supported" is about [1].
                if _named_sources_clear(before, verb, facts):
                    continue
                return f"it says the sources {_markers(before)} are {verb} on a {state} report"
        else:
            if _MARKER.search(tail):
                if _named_sources_clear(tail, verb, facts):
                    continue
                return f"it says the sources {_markers(tail)} are {verb} on a {state} report"
            mods = re.sub(rf"\b(?:{_PARTICIPLE})\b", "", match.group("mods") or "")
            if _NARROW.search(mods):
                if _narrowed_rest_clear(" ".join(context) + " " + before, verb, facts):
                    continue
                return f"it says the sources not named are {verb} on a {state} report"
            bare = re.sub(rf"^(?:\s*(?:{_PARTICIPLE})\b)+", "", tail)
            if mods.strip() or (_ADJECTIVE_AFTER.match(bare) and not _PREPOSITION.match(bare)):
                continue  # "all the central claims", "le affermazioni centrali": a subset.
            if _scope(tail) == "scoped":
                continue
        if not _run_clear(verb, facts):
            return f"it says every {match.group('noun') or 'one'} is {verb}, which the report does not record"
    return None

def _absolute_reason(sentences: list[tuple[str, list[str]]], state: str, facts: dict[str, Any]) -> str | None:
    clear = f"it says everything is clear on a {state} report"
    for sentence, context in sentences:
        reason = _all_positive_reason(sentence, context, state, facts)
        if reason is not None:
            return reason
        for match in _FULLY.finditer(sentence):
            verb, after = match.group("verb"), sentence[match.end():]
            if (_affirmed(sentence, match.start("noun")) and not _APPROXIMATE.search(sentence[:match.start("noun")])
                    and not _excepted(after, verb, facts) and not _run_clear(verb, facts)):
                return f"it says the {match.group('noun')} are fully {verb}, which the report does not record"
        for match in _EVERYTHING.finditer(sentence):
            # Only "everything is …": "everything else" or "tutto il testo" narrow it.
            if (_AUXILIARIES_ONLY.fullmatch(match.group("tail")) and _affirmed(sentence, match.start())
                    and not _excepted(sentence[match.end():], None, facts)):
                return clear
        # Every negation opens its own claim: "No retraction …, and no problems" is two.
        for match in _overlapping(_NO_PROBLEMS, sentence):
            tail = match.group("tail")
            if len(tail) > 30 and not _ALL_SOURCES_SUBJECT.fullmatch(tail):
                # Only a sources subject ("nessuno dei riferimenti bibliografici") reaches that far.
                match = _NO_PROBLEMS_SHORT.match(sentence, match.start())
                if match is None:
                    continue
                tail = match.group("tail")
            # "No serious problems", or the Italian "nessun problema serio".
            if _SERIOUS.search(tail) or _SERIOUS_BEFORE.search(tail) or _SERIOUS_AFTER.match(sentence, match.end()):
                if not _serious(facts):
                    continue  # The report records no serious finding.
            elif not _SERIES_NOUN.search(tail) and (
                    (not _GENERIC_QUALIFIER.fullmatch(_NARROW.sub("", tail)) and not _ALL_SOURCES_SUBJECT.fullmatch(tail))
                    or _KIND_AFTER.match(sentence[match.end():])):
                continue  # One kind of finding, not the whole run.
            if _excepted(sentence[match.end():], None, facts):
                continue
            if _NARROW.search(tail):
                # "No other problems were found": the ones not named earlier.
                if _narrowed_rest_clear(" ".join(context) + " " + sentence[:match.start()], None, facts):
                    continue
                return f"it says the sources not named have no problems on a {state} report"
            after = _PROBLEM_VERBS.sub("", sentence[match.end():], count=1)
            if _SOURCES_OBJECT.match(after):
                # "No problems with the sources": their identity, not the support.
                if _sources_clear(facts["all_sources"], "found", facts):
                    continue
                return f"it says the sources have no problems on a {state} report"
            if _MARKER.search(after):
                if _named_sources_clear(after, None, facts):
                    continue
                return f"it says the sources {_markers(after)} have no problems on a {state} report"
            if _scope(after) == "scoped":
                continue
            return f"it says there are no problems on a {state} report"
        for match in _NOTHING_TO_REVIEW.finditer(sentence):
            if _SERIOUS.search(match.group(0)):
                if _serious(facts):
                    return f"it says nothing serious was found on a {state} report with serious findings"
                if _NOTHING_SERIOUS_HEAD.search(match.group(0)):
                    continue  # "Nothing serious to correct", and the report has no hard finding.
            if _EXCEPTION.search(match.group(0)):
                if _serious(facts):
                    # "Nulla …, ma da rivedere" is no reassurance on a report with serious findings.
                    return f"it says nothing needs review on a {state} report with serious findings"
                continue  # "nothing …, but a few points to review".
            return clear
        if _serious(facts) and _NOTHING_SERIOUS.search(sentence):
            return f"it says nothing serious was found on a {state} report with serious findings"
    return None


_PROPOSED = re.compile(
    r"\b(?:unconfirmed|not (?:been |yet )?confirmed|propos(?:ed|als?)|non (?:\w+ ){0,2}confermat[aeio]|"
    r"propost[aeio])\b", re.IGNORECASE)


def _count_reason(sentences: list[str], facts: dict[str, Any]) -> str | None:
    for sentence in sentences:
        for match in _COUNT.finditer(sentence):
            rest = match.group("rest")
            if _scope(rest) == "scoped":
                continue  # A count within some claims or sources, not the run's totals.
            noun = next(key for key in _NOUNS if match.group(key))
            part, total = _number(match.group("part")), _number(match.group("total"))
            rest = re.sub(rf"^(?:\s*(?:{_PARTICIPLE})\b)+", "", rest)
            verb = _COUNT_VERB.match(rest)
            if verb is None and _PREPOSITION.match(rest):
                # "N of M citations in the manuscript are …": read the verb after the scope.
                verb_start = re.search(rf"\s(?=(?:non\s+)?(?:{_AUXILIARY})\b)", rest)
                verb = _COUNT_VERB.match(rest[verb_start.start():]) if verb_start else None
            # Only a found/supported count speaks of the run's totals.
            if (verb is None or _PARTIAL.match(verb.group("after"))
                    or (re.fullmatch(_FOUND_VERB, verb.group("verb")) and _COPULA.match(verb.group("after")))):
                continue
            if total not in facts["totals"][noun]:
                return f"it counts {total} {noun}, which the report does not have"
            negated = bool(verb.group("neg1") or verb.group("neg2"))
            # "13 of the 14 citations": numbered sources when 14 is the reference count.
            per_source = noun == "references" or (noun == "citations" and total == facts["references_total"])
            if re.fullmatch(_FOUND_VERB, verb.group("verb")):
                # "N of M citations were confirmed" may mean support when M is also a
                # pair total; "found", "located", "trovate" always speak of identity.
                if not per_source or (noun == "citations" and total in facts["pair_totals"]
                                      and re.fullmatch(r"confirmed|confermat[aeio]", verb.group("verb"))):
                    continue
                if not _within(part, facts["not_found" if negated else "found"]):
                    return f"it says {part} of {total} {noun} were {'not ' if negated else ''}found"
            elif noun != "references" and not negated:
                supported = facts["supported_or_proposed" if _PROPOSED.search(sentence) else "supported"]
                bounds = [supported[noun]] if noun != "citations" or total in facts["pair_totals"] else []
                if per_source:
                    bounds.append(supported["sources"])
                if not any(_within(part, bound) for bound in bounds):
                    return f"it says {part} of {total} {noun} are supported"
    return None


def check_summary_consistency(summary: dict, packet: dict) -> None:
    """Raise SummaryContradictionError when the summary contradicts the report."""
    facts = _facts(packet)
    state = facts["state"]
    if state not in _LABELS:
        raise SummaryContradictionError("the report has no overall judgement to compare", summary)
    # Each sentence keeps the summary's earlier text: "the remaining
    # citations" are the ones it has not named yet.
    placed: list[tuple[str, Any]] = []
    for observation in summary["observations"]:
        placed.extend((sentence, "") for sentence in _sentences(observation["text"]))
    placed = [(sentence, [earlier for earlier, _ in placed[:index]])
              for index, (sentence, _) in enumerate(placed)]
    sentences = [sentence for sentence, _context in placed]
    reason = (_judgement_reason(sentences, state)
              or (None if state == "green" else _absolute_reason(placed, state, facts))
              or _count_reason(sentences, facts))
    if reason is not None:
        raise SummaryContradictionError(reason, summary)

REFUSAL_SCHEMA = "callimachus.ai-summary-refusal.v1"
_REFUSALS_KEPT = 20


def record_summary_refusal(summary_root, config: dict, snapshot: dict, input_sha256: str,
                           error: SummaryContradictionError) -> str:
    """Write one refusal record beside the revisions; nothing is sealed or opened from it."""
    from datetime import datetime, timezone

    from core.report.ai_summary.artifact_io import _canonical_json, _directory, _sha256

    created_at = datetime.now(timezone.utc)
    record = {
        "schema": REFUSAL_SCHEMA,
        "created_at": created_at.isoformat(),
        "backend": config["backend"], "model": config["model"], "language": config["language"],
        "results_sha256": snapshot["results_sha256"], "input_sha256": input_sha256,
        "reason": error.reason, "summary": error.summary,
    }
    data = _canonical_json(record) + b"\n"
    refusals = summary_root / "refusals"
    _directory(summary_root, create=True)
    _directory(refusals, create=True)
    path = refusals / f"{created_at.strftime('%Y%m%dT%H%M%S%fZ')}-{_sha256(data)[:12]}.json"
    # Keep the newest records only, each holding a whole refused summary.
    # Pruning first means any error here leaves the new record unwritten.
    for old in sorted(refusals.glob("*.json"))[:-(_REFUSALS_KEPT - 1)]:
        old.unlink()
    with open(path, "xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    return str(path)
