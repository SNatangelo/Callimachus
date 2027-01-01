#!/usr/bin/env python3
# core/parse/preprocess.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""
preprocess.py — Preprocessor, deterministic.

Prepares the text the Verifier will see, according to the tier (scope). Records
provenance: removed sections, truncation, sha of the preparation, and for RAG the
retrieved chunks. The model remains confined to its slot: here we choose only WHAT
it sees, and every choice is a recorded fact.

Scope:
  fulltext_complete : text as-is (truncated if it exceeds --max-chars).
  fulltext_trimmed  : removes terminator headings (Supplementary, Funding,
                      Acknowledgements, Conflicts, Data availability, References...),
                      records removed_sections.
  abstract_only     : text as-is (already an abstract).
  rag               : for low-context models. Splits full text into chunks,
                      lexical ranking (tf-idf) against the claim, keeps top-k in
                      original order, records retrieved_chunks. Reads the real source
                      but only in part -> medium reliability (strong positives, weaker
                      negatives: may not have seen the relevant passage).

Final grounding still validates passages against the FULL SOURCE TEXT, not against the
preparation: so a quote from RAG chunks remains verifiable.

Usage:
  python run.py preprocess --text sources/parsed/<n>_fulltext_user.txt --scope rag \
     --claim "<claim sentence>" --out /tmp/<ref_id>.rag.txt
"""
import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter
try:
    from core.parse.word_lists import word_list
except ImportError:  # direct execution fallback
    from word_lists import word_list

TERMINATORS = list(word_list("section_headings", "body_ends"))
# The bibliography itself: whatever follows it, it is never part of the paper.
REFERENCE_HEADINGS = set(word_list("section_headings", "bibliography"))

STOP = set(word_list("manuscript_words", "ignored_words"))

WORD = re.compile(r"[A-Za-zÀ-ÿ0-9]+")


def normalize_sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def tokens(s: str):
    return [w.lower() for w in WORD.findall(s) if w.lower() not in STOP and len(w) > 1]


# Headings of the paper body: a terminator heading followed (later) by one of these
# is not back matter (a structured abstract may carry its own "Funding" line).
BODY_HEADINGS = set(word_list("section_headings", "body"))
_HEADING_DECORATION = re.compile(r"^(?:#+\s*)?(?:\d+(?:\.\d+)*\.?\s+)?")


def _is_body_heading(line: str) -> bool:
    s = _HEADING_DECORATION.sub("", line.strip()).lower().rstrip(":.").strip()
    return s in BODY_HEADINGS


# An entry is entry-shaped: a numbered or bracketed number, or a surname followed by
# initials AND a date ("Smith J. A study. 2019.", "Smith JR, Jones K. Nature, in press.").
# The date may sit on the next one or two non-blank lines (a wrapped entry), but a year
# that closes the line bare ("Appendix A. Survey wave 2019") is a contents line, and so is
# any line opening with a structural word.  A prose line that merely holds a year ("In 2019
# we enrolled adults."), a name with initials and no date ("Appendix A. Questionnaire",
# "Vitamin D, calcium and bone health were studied.", "John A. Smith and Mary K. Jones")
# is no entry.
_NUMBERED_ENTRY_RE = re.compile(r"^\s*(?:\[\d+\]|\d{1,3}[.)])\s")
_AUTHOR_HEAD_RE = re.compile(
    r"^\s*(?!(?i:appendix|annex|supplement|table|figure|section|chapter|part)\b)"
    r"[A-ZÀ-Þ][\w'’-]+(?:\s+[A-ZÀ-Þ][\w'’-]+)?,?\s+[A-ZÀ-Þ]{1,3}[.,]")
_ENTRY_DATE_RE = re.compile(
    r"\b(?:19|20)\d{2}[a-z]?\b(?=[.;,:)\]]|[ \t]+\S)"
    r"|(?i:\bin\s+press\b|\bforthcoming\b)")
_ENTRY_WINDOW_LINES = 3


def _is_entry_at(lines: list[str], at: int) -> bool:
    """Whether ``lines[at]`` opens a reference entry: numbered, or an author head whose
    date stands on the line or on the next non-blank lines (up to three lines in all), the
    window stopping at a body heading or a terminator heading."""
    if _NUMBERED_ENTRY_RE.search(lines[at]):
        return True
    if not _AUTHOR_HEAD_RE.match(lines[at]):
        return False
    window = [lines[at]]
    for line in lines[at + 1:]:
        if not line.strip():
            continue
        if _is_body_heading(line) or line.strip().lower().rstrip(":.") in TERMINATORS:
            break
        window.append(line)
        if len(window) == _ENTRY_WINDOW_LINES:
            break
    return _ENTRY_DATE_RE.search("\n".join(window)) is not None


def _is_stray_bibliography(lines: list[str], at: int) -> bool:
    """True for a bibliography heading that is not followed by entries: a "References"
    line of a contents list, or a stray "Bibliography" line in the body.  Reading on,
    a body heading (Introduction, Methods, ...) reached before any entry line (numbered
    or bracketed, or a surname-and-initials head whose date stands within three lines:
    _is_entry_at) shows that no bibliography follows; a terminator heading or the end of
    the text first leaves the heading standing."""
    for pos in range(at + 1, len(lines)):
        line = lines[pos]
        if not line.strip():
            continue
        if _is_body_heading(line):
            return True
        if line.strip().lower().rstrip(":.") in TERMINATORS or _is_entry_at(lines, pos):
            return False
    return False


def trim(text: str):
    """Cuts everything from the FIRST terminator heading that closes the paper onwards.

    The match requires that the ENTIRE line is the heading (not a word inside a
    sentence), so the risk (the word 'references' mid-sentence) does not apply.
    The first bibliography heading (References, Bibliography, Works Cited,
    Literature Cited) that is followed by entries always cuts (a contents-list or
    stray heading followed by a body heading is skipped; if every one is, the first
    cuts).  Any other terminator heading followed later by a
    body-section heading (Introduction, Background, Methods, Results, Discussion,
    Conclusion[s]) is not back matter (e.g. the "Funding" line of a Lancet-style
    structured abstract), and body headings after the bibliography do not count:
    the cut is the first terminator after the last body heading that precedes the
    bibliography.  Records all terminator headings that fall in the removed tail.
    """
    lines = text.split("\n")
    headings = [line.strip().lower().rstrip(":.") for line in lines]
    # The first real bibliography heading always closes the paper, even when a body
    # heading follows it (Nature layout: References, then Methods, then Data
    # availability) or a wrapped bibliography line reads "results.".
    bibliography = [i for i, s in enumerate(headings) if s in REFERENCE_HEADINGS]
    refs_at = next((i for i in bibliography if not _is_stray_bibliography(lines, i)),
                   bibliography[0] if bibliography else len(lines))
    last_body = max(
        (i for i, line in enumerate(lines[:refs_at]) if _is_body_heading(line)),
        default=-1)
    cut = None
    for i, s in enumerate(headings):
        if s in TERMINATORS and (i > last_body or i == refs_at):
            cut = i
            break
    if cut is None:
        return text, []
    removed = [l.strip() for l in lines[cut:]
               if l.strip().lower().rstrip(":.") in TERMINATORS]
    return "\n".join(lines[:cut]), removed


def chunkify(text: str, target_sentences: int = 4):
    """Splits into chunks: first by paragraphs; long paragraphs into sentence windows."""
    chunks = []
    for para in [p for p in text.split("\n") if p.strip()]:
        sents = re.split(r"(?<=[.!?])\s+", para.strip())
        if len(sents) <= target_sentences:
            chunks.append(para.strip())
        else:
            for i in range(0, len(sents), target_sentences):
                chunks.append(" ".join(sents[i:i + target_sentences]))
    return chunks or ([text.strip()] if text.strip() else [])


def rag_select(text: str, claim: str, topk: int):
    chunks = chunkify(text)
    n = len(chunks)
    if n <= topk:
        return text, [{"index": i, "score": None} for i in range(n)]
    # document frequency per term
    df = Counter()
    chunk_toks = []
    for ch in chunks:
        ts = tokens(ch)
        chunk_toks.append(ts)
        for t in set(ts):
            df[t] += 1
    idf = {t: math.log(1 + n / (1 + df[t])) for t in df}
    q = set(tokens(claim))
    if not q:
        # claim yields no meaningful tokens after stop-word filtering (empty or
        # all stop-words): rank by document order rather than hiding the issue
        # as all-zero scores. Flag in provenance so the orchestrator can see it.
        keep = list(range(min(topk, n)))
        prepared = "\n\n".join(chunks[i] for i in keep)
        retrieved = [{"index": i, "score": None, "note": "empty_query"} for i in keep]
        return prepared, retrieved
    scored = []
    for i, ts in enumerate(chunk_toks):
        tf = Counter(ts)
        score = sum(tf[t] * idf.get(t, 0.0) for t in q)
        scored.append((score, i))
    top = sorted(scored, key=lambda x: (-x[0], x[1]))[:topk]
    keep = sorted(i for _, i in top)
    prepared = "\n\n".join(chunks[i] for i in keep)
    retrieved = [{"index": i, "score": round(next(s for s, j in top if j == i), 3)} for i in keep]
    return prepared, retrieved


def preprocess(text: str, scope: str, claim: str, max_chars: int, topk: int):
    removed = []
    retrieved = None
    if scope == "fulltext_trimmed":
        text, removed = trim(text)
    elif scope == "rag":
        if not claim:
            raise SystemExit("scope=rag requires --claim")
        text, retrieved = rag_select(text, claim, topk)
    # abstract_only / fulltext_complete: text unchanged

    truncated_at = None
    if max_chars and len(text) > max_chars:
        truncated_at = max_chars
        text = text[:max_chars]

    prov = {
        "scope": scope,
        "removed_sections": removed,
        "truncated_at_chars": truncated_at,
        "retrieved_chunks": retrieved,
        "prepared_sha256": normalize_sha(text),
        "char_count": len(text),
    }
    return text, prov


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", required=True, help="source text (sources/parsed/<n>_<tier>_<origin>.txt)")
    ap.add_argument("--scope", required=True,
                    choices=["fulltext_complete", "fulltext_trimmed", "abstract_only", "rag"])
    ap.add_argument("--claim", help="claim sentence (required for scope=rag)")
    ap.add_argument("--max-chars", type=int, default=0, help="0 = no truncation")
    ap.add_argument("--topk", type=int, default=6, help="chunks kept by RAG")
    ap.add_argument("--out", required=True, help="where to write the prepared text")
    args = ap.parse_args()

    text = open(args.text, encoding="utf-8", errors="replace").read()
    prepared, prov = preprocess(text, args.scope, args.claim, args.max_chars, args.topk)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(prepared)
    print(json.dumps({"prepared_text": args.out, "provenance": prov}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
