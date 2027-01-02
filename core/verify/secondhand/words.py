# core/verify/secondhand/words.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""The words that tell what a sentence is about."""

from __future__ import annotations

import re

from core.verify.claim_evidence.evidence.grounding import normalize_for_matching

_STEM_CHARS = 5
# Thai, Lao, Burmese, Khmer, Japanese and Chinese print no space between words.
UNSPACED = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")
# Words of five letters or more that say nothing about the subject of a sentence.
_EMPTY_WORDS = frozenset("""
about above after again against almost along already although always among another
because become before being below between beyond could does doing during either every
found further given great having however indeed itself known large least might moreover
often other others particular possible rather recent results several shall should
shown since small still study studies suggest suggested suggests their
theirs there therefore these thing think those though through throughout under until using various where whether which while
whose within without would
alcune alcuni altre altri anche ancora aveva avere come cosa della delle dello degli
dalla dalle dallo dopo dove durante essere hanno inoltre molto molti molte nella nelle
nello negli nostro ogni parte perche pero possono prima quale quali quando quella
quelle quelli quello questa queste questi questo risultati sempre senza sono stata
state stati stato studi studio sulla sulle sullo tutte tutti tutto verso
""".split())


def stems(text: str) -> set[str]:
    words = re.findall(r"[^\W\d_]{5,}", normalize_for_matching(text).lower())
    return {word[:_STEM_CHARS] for word in words if word not in _EMPTY_WORDS}
