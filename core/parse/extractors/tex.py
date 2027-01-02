#!/usr/bin/env python3
# core/parse/extractors/tex.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""LaTeX manuscript extractor."""

from __future__ import annotations

import glob
import os
import re
import unicodedata
import urllib.parse

try:
    from core.parse.extractors.tex_accents import decode_tex_accents
    from core.parse.extractors.tex_bib import parse_bib
    from core.parse.extractors.tex_biblatex_bbl import (
        biblatex_bbl_entries, has_biblatex_entries,
    )
    from core.parse.extractors.tex_disabled import drop_disabled_text
    from core.parse.extractors.tex_typed_citations import read_typed_citations
    from core.parse.extractors.tex_typed_items import number_items
    from core.parse.extractors.tex_typed_keys import (
        refuse_numbers_beyond_999, typed_key_numbers, typed_references,
    )
    from core.parse.extractors.text_decode import declared_tex_codec, read_tex_source
    from core.parse.word_lists import word_list
except ImportError:  # pragma: no cover - standalone execution
    from tex_accents import decode_tex_accents
    from tex_bib import parse_bib
    from tex_biblatex_bbl import biblatex_bbl_entries, has_biblatex_entries
    from tex_disabled import drop_disabled_text
    from tex_typed_citations import read_typed_citations
    from tex_typed_items import number_items
    from tex_typed_keys import refuse_numbers_beyond_999, typed_key_numbers, typed_references
    from text_decode import declared_tex_codec, read_tex_source
    from word_lists import word_list


EXTENSIONS = (".tex",)
# One key list: \cite{k1,k2}.  \citeauthor, \citetitle and \nocite print no
# citation marker of their own and stay out.  Each also exists capitalised.
_SINGLE_CITE_NAMES = word_list("latex_typed_citations", "one_list_citations")
# biblatex multicites: \cites(pre)(post)[pre][post]{k1}[pre][post]{k2}...
_MULTI_CITE_NAMES = word_list("latex_typed_citations", "many_lists_citations")


def _with_capitals(names: tuple[str, ...]) -> tuple[str, ...]:
    return names + tuple(n[0].upper() + n[1:] for n in names)


_BASE_CITE_NAMES = _with_capitals(_SINGLE_CITE_NAMES)
_BASE_MULTI_CITE_NAMES = _with_capitals(_MULTI_CITE_NAMES)
CITE_CMDS = r"(?:" + "|".join(_BASE_CITE_NAMES) + r")"
_BASE_CITE_RE = (
    r"\\(?:" + "|".join(_BASE_CITE_NAMES + _BASE_MULTI_CITE_NAMES) + r")\b"
)
_MULTI_CITE_RE = re.compile(
    r"\\(?:" + "|".join(_BASE_MULTI_CITE_NAMES) + r")\*?"
    r"((?:(?:\[[^\]]*\]|\([^()]*\))*\{[^{}]*\})+)"
)
_MULTI_CITE_OPTIONAL_RE = re.compile(r"\[[^\]]*\]|\([^()]*\)")
# Brackets that read as a numbered citation: LaTeX cites with a command (tex_typed_citations
# reads the numbers typed by hand in a project that has none).
_NUMBER_BRACKETS_RE = re.compile(r"\[(\s*\d[\d\s,;\u2013\u2014-]*)\]")
_MARK_OPEN, _MARK_CLOSE = "\ue000", "\ue001"


def _brace_group(text: str, start: int) -> str:
    """Content of the balanced {...} group whose opening brace is at ``start``."""
    depth, i = 0, start
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
        i += 1
    return ""


def _macro_defs(src: str):
    """Yield ``(name, nargs, body)`` for each macro defined in ``src`` via
    ``\\newcommand`` / ``\\renewcommand`` / ``\\providecommand`` / ``\\def``."""
    def _skip_ws(pos: int) -> int:
        while pos < len(src) and src[pos] in " \t":
            pos += 1
        return pos

    for m in re.finditer(r"\\(?:new|renew|provide)command\*?\s*\{?\\([A-Za-z@]+)\}?", src):
        j = _skip_ws(m.end())
        nargs = 0
        if j < len(src) and src[j] == "[":            # [nargs]
            k = src.find("]", j)
            if k > 0:
                inner = src[j + 1:k].strip()
                nargs = int(inner) if inner.isdigit() else 0
                j = _skip_ws(k + 1)
        if j < len(src) and src[j] == "[":            # [default value for #1]
            k = src.find("]", j)
            if k > 0:
                j = _skip_ws(k + 1)
        body = _brace_group(src, j) if j < len(src) and src[j] == "{" else ""
        yield m.group(1), nargs, body

    for m in re.finditer(r"\\def\s*\\([A-Za-z@]+)\s*((?:#\d)*)", src):
        j = _skip_ws(m.end())
        body = _brace_group(src, j) if j < len(src) and src[j] == "{" else ""
        yield m.group(1), len(re.findall(r"#\d", m.group(2))), body


def _custom_cite_aliases(src: str) -> set[str]:
    """Names of macros the preamble (or a .sty/.cls) defines as citation commands.

    Conference styles routinely alias natbib, e.g. ``\\newcommand\\newcite{\\citet}``
    (ACL/NAACL) or ``\\def\\shortcite{\\citeyearpar}``.  Such a macro's marker is
    invisible to a fixed \\cite list, so we treat any macro whose definition body
    invokes a base citation command as a citation command too."""
    return {name for name, _nargs, body in _macro_defs(src)
            if re.search(_BASE_CITE_RE, body)}


def _gobble_macros(src: str) -> set[str]:
    """Macros that discard their argument, e.g. ``\\newcommand{\\eat}[1]{\\ignorespaces}``
    used to comment a block out.  A one-argument macro whose body never
    references ``#1`` never renders its argument, so ``\\name{...}`` is dropped."""
    return {name for name, nargs, body in _macro_defs(src)
            if nargs >= 1 and "#" not in body}


def _strip_macro_calls(body: str, names: set[str]) -> str:
    """Remove ``\\name{...}`` (balanced braces) for every macro in ``names``."""
    if not names:
        return body
    pat = re.compile(r"\\(?:" + "|".join(re.escape(n) for n in names) + r")\b[ \t]*")
    out, i = [], 0
    while True:
        m = pat.search(body, i)
        if not m:
            out.append(body[i:])
            break
        out.append(body[i:m.start()])
        j = m.end()
        if j < len(body) and body[j] == "{":
            depth, k = 0, j
            while k < len(body):
                if body[k] == "{":
                    depth += 1
                elif body[k] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            i = k + 1
        else:
            i = j
    return "".join(out)






_THEBIBLIOGRAPHY_RE = re.compile(
    r"\\begin\{thebibliography\}\{[^}]*\}(.*?)\\end\{thebibliography\}", re.DOTALL)


def _bibitem_links(entry: str) -> str:
    """Unwrap the link macros bibliography styles print: ``\\doi{10.x/y}``,
    ``\\url{...}``, ``\\href{url}{text}``.  Left wrapped, the DOI kept its
    closing brace ("10.3322/caac.21763}") and could not be resolved."""
    entry = re.sub(r"\\penalty-?\d+\s*", "", entry)
    entry = re.sub(r"\\doi\s*\{([^{}]*)\}", r"doi:\1", entry)
    entry = re.sub(r"\\(?:url|path|natexlab)\s*\{([^{}]*)\}", r"\1", entry)
    entry = re.sub(
        r"\\href\s*\{([^{}]*)\}\s*\{([^{}]*)\}",
        lambda m: m[2] if m[1] in m[2] else f"{m[2]} {m[1]}", entry)
    return entry.replace("\\&", "&").replace("{", "").replace("}", "")


def _bibitems(block: str) -> list[tuple[str, str]]:
    """Return (key, entry) for each bibitem of a thebibliography body."""
    entries = []
    items = re.split(r"\\bibitem(?:\[[^\]]*\])?\{([^}]+)\}", block)
    for i in range(1, len(items) - 1, 2):
        entry = " ".join(decode_tex_accents(items[i + 1]).replace("~", " ").split())
        entry = re.sub(r"\\newblock\s*", "", entry)
        entry = re.sub(r"\\em\s*", "", entry)
        entry = re.sub(r"\\(?:textbf|textit|emph|texttt)\{([^{}]*)\}", r"\1", entry)
        entries.append((items[i].strip(), _bibitem_links(entry)))
    return entries


def _bbl_entries(bbl_p: str, codec: str | None = None) -> list[tuple[str, str]]:
    """Entries of a .bbl: BibTeX's thebibliography or biblatex's \\entry records.
    A .bbl in neither form is refused, never read as an empty list."""
    text = read_tex_source(bbl_p, codec)
    name = os.path.basename(bbl_p)
    tb = _THEBIBLIOGRAPHY_RE.search(text)
    if tb:
        return _bibitems(tb.group(1))
    if has_biblatex_entries(text):
        return biblatex_bbl_entries(text, name)
    raise ValueError(
        f"the bibliography file {name} cannot be read: it holds neither a BibTeX "
        f"thebibliography list nor biblatex \\entry records.  Run BibTeX or biber "
        f"again, or supply the .bib file beside the source, and parse again.")


_DOI_IN_ENTRY_RE = re.compile(r"\b10\.\d{4,9}/[^\s,;<>\"']+", re.IGNORECASE)


def _entry_dois(text: str) -> set[str]:
    text = urllib.parse.unquote(text.replace("\\_", "_"))
    dois = set()
    for doi in _DOI_IN_ENTRY_RE.findall(text):
        doi = doi.lower()
        while doi and (doi[-1] in ".]}" or (doi[-1] == ")" and doi.count(")") > doi.count("("))):
            doi = doi[:-1]
        dois.add(doi)
    return dois


def _entry_words_and_numbers(text: str) -> tuple[set[str], set[str]]:
    text = re.sub(r"\\[`'^\"~=.]\s*\\?", "", text)
    text = "".join(c for c in unicodedata.normalize("NFKD", text)
                   if not unicodedata.combining(c)).lower()
    return (set(re.findall(r"[^\W\d_]{4,}", text)),
            set(re.findall(r"\d+", re.sub(r"10\.\d{4,9}/\S+", " ", text))))


def _same_entry(first: str, second: str) -> bool:
    """One work under one key, in two forms: a .bib rendered here and the
    bibitem a style printed from it (a pasted .bbl) differ in layout, and the
    style may drop the DOI.  The same when the text matches up to markup; else,
    when both carry DOIs, when one DOI matches; else when the numbers of one
    (volume, issue, pages, year) are all in the other and most of the shorter
    one's words are shared."""
    norm = [re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", t).lower()) for t in (first, second)]
    if norm[0] == norm[1]:
        return True
    dois = _entry_dois(first), _entry_dois(second)
    if dois[0] and dois[1]:
        return any(x == y or x.startswith(y + "/") or y.startswith(x + "/")
                   for x in dois[0] for y in dois[1])
    (words1, numbers1), (words2, numbers2) = (_entry_words_and_numbers(first),
                                              _entry_words_and_numbers(second))
    if not numbers1 or not numbers2 or not (numbers1 <= numbers2 or numbers2 <= numbers1):
        return False
    shorter = min(words1, words2, key=len)
    return len(shorter) >= 3 and len(words1 & words2) / len(shorter) >= 0.6


def _merge_bibliographies(lists: list[tuple[str, list]]) -> list:
    """Join the document's bibliography lists, in document order, by citation key.

    A document can print more than one list: \\bibliography{refs} for the
    paper, then a thebibliography for its supplement.  Only the bibitems were
    read, so every citation of the .bib list was lost.  \\cite keys are not
    numbers, so the lists join without ambiguity; a key in two lists is one
    entry when both are the same work (the printed bibitem's text kept, as a
    pasted .bbl beside its .bib was read before), and refuses the document when
    they are not: which one a \\cite{key} means cannot be known.
    """
    merged, seen = [], {}
    for name, entries in lists:
        for entry in entries:
            key, text = entry[0], entry[1]
            if key in seen and seen[key][0] != name:
                other_name, other_text, at = seen[key]
                if _same_entry(other_text, text):
                    if (name.startswith("thebibliography")
                            and not other_name.startswith("thebibliography")):
                        merged[at] = entry
                    continue
                raise ValueError(
                    f"the citation key {key!r} names two different works, one in "
                    f"{other_name} and one in {name}, so \\cite{{{key}}} cannot be "
                    f"matched to either.  Rename one of the two keys, or remove the "
                    f"duplicate entry, and parse again.")
            seen.setdefault(key, (name, text, len(merged)))
            merged.append(entry)
    return merged


# \\input{name}, \\include{name}, and TeX's \\input name (ended by whitespace).
_INPUT_RE = re.compile(
    r"\\(?:input|include)\s*\{([^}]+)\}|\\input\s+([^\s{}\\%]+)")


def _resolve_inputs(body: str, tex_dir: str, depth: int = 0,
                    codec: str | None = None,
                    missing: list[str] | None = None) -> str:
    """Inline every \\input/\\include.  A file that does not exist leaves its
    text out; its name, as typed, is appended once to ``missing`` so the run can say
    what it could not read."""
    if depth > 10:
        return body

    document_root = os.path.realpath(tex_dir)

    def _replace(m: re.Match) -> str:
        typed = (m.group(1) or m.group(2)).strip()
        # TeX reads "<name>.tex" first, then the name as typed: an arXiv source
        # pulls its bibliography in with \input{main.bbl}.
        names = [typed] if typed.endswith(".tex") else [typed + ".tex", typed]
        for name in names:
            sub_path = os.path.join(tex_dir, name)
            resolved_path = os.path.realpath(sub_path)
            try:
                common_path = os.path.commonpath((document_root, resolved_path))
            except ValueError as exc:
                raise ValueError(
                    f"LaTeX include escapes document directory: {name!r}"
                ) from exc
            if os.path.normcase(common_path) != os.path.normcase(document_root):
                raise ValueError(f"LaTeX include escapes document directory: {name!r}")

            if os.path.isfile(resolved_path):
                sub = read_tex_source(resolved_path, codec)
                sub = drop_disabled_text(re.sub(r"(?<!\\)%.*", "", sub))
                sub = re.sub(r"\\(?:begin|end)\{document\}", "", sub)
                return _resolve_inputs(sub, tex_dir, depth + 1, codec, missing)
        if missing is not None and typed not in missing:
            missing.append(typed)
        return ""

    return _INPUT_RE.sub(_replace, body)


def _split_keys(text: str) -> list[str]:
    return [k.strip() for k in text.split(",") if k.strip()]


def _multicite_keys(args: str) -> list[str]:
    """Keys of every ``{k1}`` group of a multicite's arguments."""
    groups = re.findall(r"\{([^{}]*)\}", _MULTI_CITE_OPTIONAL_RE.sub("", args))
    return [k for group in groups for k in _split_keys(group)]


def _cited_keys(body: str, cite_re: re.Pattern) -> tuple[set[str], set[str]]:
    """Keys the body cites with a cite command, and keys of its \\nocite."""
    cited = {k for m in cite_re.finditer(body) for k in _split_keys(m.group(1))}
    cited.update(k for m in _MULTI_CITE_RE.finditer(body)
                 for k in _multicite_keys(m.group(1)))
    nocited = {k for m in re.finditer(r"\\nocite\{([^}]*)\}", body)
               for k in _split_keys(m.group(1))}
    return cited, nocited


def _printed_bib_entries(entries: list, body: str, cite_re: re.Pattern) -> list:
    """The .bib entries BibTeX prints: the cited keys and the \\nocite keys
    (\\nocite{*} is all of them).  A key that appears in the body beside a
    command this reader does not know stays, so that it surfaces as an entry
    nothing cites rather than vanishing."""
    cited, nocited = _cited_keys(body, cite_re)
    if "*" in nocited:
        return entries
    mentioned = set(re.split(r"[\s{},\[\]()=#\\]+", body))
    return [e for e in entries if e[0] in cited | nocited | mentioned]


def _plain_text(body: str, cite_re: re.Pattern, number_of) -> str:
    """The body as text: ``number_of(key)`` in brackets for each citation, no commands."""
    def cite_repl(mm, keys=None):
        nums = [number_of(k) for k in (_split_keys(mm.group(1)) if keys is None else keys)]
        marker = _MARK_OPEN + ",".join(map(str, nums)) + _MARK_CLOSE
        # "PD-1\cite{x}", "\textbf{PD-1}\cite{x}": a bracket glued to a digit reads as
        # an index ("x1[2]"), and the citation was lost.  The \cite says it is one.
        if mm.string[:mm.start()].rstrip("}")[-1:].isdigit():
            marker = " " + marker
        return marker

    body = _MULTI_CITE_RE.sub(lambda mm: cite_repl(mm, _multicite_keys(mm.group(1))), body)
    body = cite_re.sub(cite_repl, body)
    # LaTeX cites only with a command: a number in brackets that is not one
    # (x \in [1,2], $[4, 6]$ mg) must not read as a citation marker later.
    body = _NUMBER_BRACKETS_RE.sub("\u27e6\\1\u27e7", body)
    body = body.replace(_MARK_OPEN, "[").replace(_MARK_CLOSE, "]")

    body = re.sub(r"\\(?:begin|end)\{[^}]*\}", "\n", body)
    body = re.sub(r"\\(?:sub)*section\*?\{([^}]*)\}", r"\n\1\n", body)
    body = re.sub(r"\\(?:textbf|textit|emph|underline|texttt|textsc|mbox)\{([^{}]*)\}", r"\1", body)
    body = re.sub(r"\\label\{[^}]*\}", "", body)
    body = body.replace("\\%", "%")
    body = re.sub(r"\\(?:ref|eqref|autoref)\{[^}]*\}", "REF", body)
    body = re.sub(r"\\[\[\]()]", " ", body)
    body = re.sub(r"\\[a-zA-Z]+\*?(?:\[[^\]]*\])?", " ", body)
    body = body.replace("{", " ").replace("}", " ").replace("~", " ")
    return re.sub(r"[ \t]+", " ", body)


def _tex_text(path: str) -> tuple[str, dict]:
    with open(path, "rb") as f:
        # TeX reads the document and every file it inputs in the declared encoding.
        codec = declared_tex_codec(f.read())
    raw_src = read_tex_source(path, codec)
    src = drop_disabled_text(re.sub(r"(?<!\\)%.*", "", raw_src))
    m = re.search(r"\\begin\{document\}(.*)\\end\{document\}", src, re.DOTALL)
    body = m.group(1) if m else src
    tex_dir = os.path.dirname(os.path.abspath(path))
    missing_inputs: list[str] = []
    body = _resolve_inputs(body, tex_dir, codec=codec, missing=missing_inputs)
    meta = {"bib_source": None, "unknown_cite_keys": {}}
    if missing_inputs:
        meta["missing_inputs"] = missing_inputs

    # Custom citation macros (\newcommand\newcite{\citet}, ...) live in the
    # preamble or the loaded .sty/.cls, not the document body.  Scan them so the
    # marker regex below also catches these aliases.
    alias_src = src
    for style_path in glob.glob(os.path.join(tex_dir, "*.sty")) + \
            glob.glob(os.path.join(tex_dir, "*.cls")):
        try:
            alias_src += "\n" + re.sub(r"(?<!\\)%.*", "", read_tex_source(style_path, codec))
        except OSError:
            continue
    cite_names = list(_BASE_CITE_NAMES) + sorted(
        _custom_cite_aliases(alias_src) - set(_BASE_CITE_NAMES)
    )
    cite_cmds = r"(?:" + "|".join(re.escape(n) for n in cite_names) + r")"
    cite_re = re.compile(r"\\" + cite_cmds + r"\*?(?:\[[^\]]*\])*\{([^}]+)\}")

    # Drop argument-gobbling macros (\eat{...}) so a block commented out in the
    # source doesn't leak text — or duplicate citations — into the parse.
    body = _strip_macro_calls(body, _gobble_macros(alias_src))

    # Every list the document prints: each thebibliography environment, and
    # the BibTeX/biblatex one.  A split list (cited works, then further
    # reading) lost its later entries; a .bib list beside a supplementary
    # thebibliography lost the .bib list.  Joined by key in document order.
    lists: list[tuple[int, str, list]] = []
    sources: list[str] = []
    tbs = list(_THEBIBLIOGRAPHY_RE.finditer(body))
    for n, tb in enumerate(tbs, 1):
        lists.append((tb.start(), f"thebibliography {n}" if len(tbs) > 1 else "thebibliography",
                      [(key, text, None) for key, text in _bibitems(tb.group(1))]))
    if tbs:
        sources.append("thebibliography")
    # BibTeX names its files in \bibliography{refs,more}; biblatex in
    # \addbibresource{refs.bib} (preamble) with \printbibliography.
    bm = re.search(r"\\bibliography\{([^}]+)\}", body)
    pm = None if bm else re.search(r"\\printbibliography\b", body)
    if bm:
        names = bm.group(1).split(",")
    elif pm:
        # biblatex names its files in the preamble, \bibliography{refs} (the old
        # form) or \addbibresource{refs.bib}, and prints them in the body.
        names = re.findall(r"\\addbibresource(?:\[[^\]]*\])?\{([^}]+)\}", src)
        names += [n for group in re.findall(r"\\bibliography\{([^}]+)\}", src)
                  for n in group.split(",")]
    else:
        names = []
    if bm or names:
        embedded = dict(re.findall(
            r"\\begin\{filecontents\*?\}(?:\[[^\]]*\])?\{([^}]+)\}(.*?)\\end\{filecontents\*?\}",
            raw_src, re.DOTALL))
        found = []
        bib_list = []
        for name in names:
            stem = re.sub(r"\.bib$", "", name.strip())
            bib_p = os.path.join(tex_dir, stem + ".bib")
            # A filecontents block is the .bib LaTeX writes on first run.
            bib_txt = embedded.get(stem + ".bib", embedded.get(stem))
            if os.path.exists(bib_p) or bib_txt is not None:
                for key, rendered_entry, explicit_year, explicit_title, literal_transport in _printed_bib_entries(
                        parse_bib(bib_p, None if os.path.exists(bib_p) else bib_txt, codec=codec),
                        body, cite_re):
                    literal = None
                    if (
                        explicit_year is not None or explicit_title is not None
                        or literal_transport is not None
                    ):
                        literal = (rendered_entry, explicit_year, explicit_title, literal_transport)
                    bib_list.append((key, rendered_entry, literal))
                found.append(os.path.basename(bib_p))
                continue
            # BibTeX-generated .bbl fallback: parse the \bibitem entries
            bbl_p = os.path.join(tex_dir, stem + ".bbl")
            if os.path.exists(bbl_p):
                bib_list.extend((key, text, None) for key, text in _bbl_entries(bbl_p, codec))
                found.append(os.path.basename(bbl_p))
        # BibTeX writes one .bbl named after the job (main.tex -> main.bbl),
        # whatever the .bib files are called.  An inline thebibliography is
        # that .bbl already pasted in.
        job_bbl = os.path.splitext(os.path.abspath(path))[0] + ".bbl"
        job_entries = (_bbl_entries(job_bbl, codec)
                       if not found and not tbs and os.path.exists(job_bbl) else [])
        if job_entries:
            bib_list.extend((key, text, None) for key, text in job_entries)
            found.append(os.path.basename(job_bbl))
        if found:
            lists.append(((bm or pm).start(),
                          ", ".join(found), bib_list))
        if found or not tbs:
            sources.append(",".join(found) if found else "bib NOT found")
    if tbs:
        body = _THEBIBLIOGRAPHY_RE.sub("", body)
    if bm:
        body = body.replace(bm.group(0), "")
    if sources:
        meta["bib_source"] = ",".join(sources)
    else:
        body = number_items(body, src, {
            int(key) for key in _cited_keys(body, cite_re)[0] if re.fullmatch("[0-9]{1,4}", key)})

    lists.sort(key=lambda item: item[0])
    merged = _merge_bibliographies([(name, entries) for _pos, name, entries in lists])
    bib_entries: list[tuple[str, str]] = [(key, text) for key, text, _lit in merged]
    bibtex_literal_entries = {
        i: literal for i, (_key, _text, literal) in enumerate(merged, 1) if literal is not None
    }

    if bibtex_literal_entries:
        meta["_bibtex_literal_entries"] = bibtex_literal_entries

    key2num = {k: i + 1 for i, (k, _) in enumerate(bib_entries)}
    unknown = meta["unknown_cite_keys"]
    cited: dict[str, int] = {}

    def number_of(key):
        cited[key] = key2num.get(key) or unknown.setdefault(key, len(bib_entries) + len(unknown) + 1)
        return cited[key]

    out = _plain_text(body, cite_re, number_of)
    if meta["bib_source"] is None and unknown:
        # Nothing defines the keys: a list typed by hand may print the numbers they hold.
        numbers, meta["unknown_cite_keys"] = typed_key_numbers(
            lambda number: _plain_text(body, cite_re, number), unknown)
        if numbers != unknown:
            out = _plain_text(body, cite_re, numbers.__getitem__)
            cited = numbers
    if not cited and not missing_inputs:
        out = read_typed_citations(
            out, body, render=lambda text: _plain_text(text, cite_re, number_of),
            project=lambda: _resolve_inputs(src, tex_dir, codec=codec),
            macros=list(_macro_defs(alias_src)), bib_source=meta["bib_source"],
            blocks=[tb.group(1) for tb in tbs], entries=len(bib_entries), meta=meta)
    if max(cited.values(), default=0) > 999:
        refuse_numbers_beyond_999(
            cited, range(1, len(bib_entries) + 1) or typed_references(out, meta["bib_source"]))

    if bib_entries:
        out += "\n\nReferences\n"
        out += "\n".join(f"[{i}] {t}" for i, (_k, t) in enumerate(bib_entries, 1))
    return out, meta


def extract(path: str, *, ocr_lang: str, ocr_notice, manuscript_ocr: bool):
    del ocr_lang, ocr_notice, manuscript_ocr
    text, meta = _tex_text(path)
    # LaTeX never conveys a citation typographically: it writes \cite{key}, which we
    # expand into a numbered marker above.  Whether a digit is raised is a question
    # about the OUTPUT, and never one we have to ask of the source.
    meta.setdefault("superscript_source", "cite-commands")
    return text, "latex", meta
