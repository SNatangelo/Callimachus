# core/resolve/matching/titles_markup.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Markup-aware title comparison text: MathML, inline styles, face markup and scientific tokens."""

import html
import html.entities
import re
import unicodedata
import xml.etree.ElementTree as ET

try:
    from .. import sources as _sources
except ImportError:  # direct execution
    from resolve import sources as _sources



_MATHML_FRAGMENT_RE = re.compile(
    r"(?P<open><(?P<prefix>[A-Za-z_][\w.-]*:|)math\b[^>]*>)"
    r"(?P<body>.*?)"
    r"(?P<close></(?P=prefix)math\s*>)",
    re.IGNORECASE | re.DOTALL,
)


_MATHML_NAMESPACE = "http://www.w3.org/1998/Math/MathML"


_FACE_MARKUP_FRAGMENT_RE = re.compile(
    r"<(?P<tag>sub|sup)>(?P<body>[^<>]+)</(?P=tag)\s*>"
)


_INLINE_STYLE_MARKUP_FRAGMENT_RE = re.compile(
    r"<(?P<tag>i|em|b|strong)>(?P<body>[^<>]+)</(?P=tag)\s*>"
)


_CROSSREF_ITALIC_EMPH_MARKUP_FRAGMENT_RE = re.compile(
    r"<EMPH\s+TYPE\s*=\s*(?P<quote>['\"])ITAL(?P=quote)\s*>"
    r"(?P<body>.*?)</EMPH\s*>",
    re.DOTALL,
)


_CROSSREF_LT_DELIMITER = r"(?:<|&lt;|&LT;|&#0*60;|&#[xX]0*3[cC];)"


_CROSSREF_GT_DELIMITER = r"(?:>|&gt;|&GT;|&#0*62;|&#[xX]0*3[eE];)"


_CROSSREF_EMPH_FRAME_RE = re.compile(
    rf"(?P<open>(?P<open_lt>{_CROSSREF_LT_DELIMITER})EMPH\b"
    rf"(?:(?!{_CROSSREF_GT_DELIMITER}).)*(?P<open_gt>{_CROSSREF_GT_DELIMITER}))"
    r"(?P<body>.*?)"
    rf"(?P<close>(?P<close_lt>{_CROSSREF_LT_DELIMITER})/EMPH\s*"
    rf"(?P<close_gt>{_CROSSREF_GT_DELIMITER}))",
    re.DOTALL,
)


_CROSSREF_ITALIC_EMPH_OPEN_RE = re.compile(
    rf"{_CROSSREF_LT_DELIMITER}EMPH\s+TYPE\s*=\s*"
    r"(?P<quote>\"|'|&quot;|&apos;|&#34;|&#39;|&#[xX]22;|&#[xX]27;)"
    rf"ITAL(?P=quote)\s*{_CROSSREF_GT_DELIMITER}"
)


_VISIBLE_XMLISH_TAG_RE = re.compile(
    r"</?[A-Za-z_][\w:.-]*(?:\s+[^<>]*?)?\s*/?>"
)


_QUALIFIED_RELATION_TAIL_RE = re.compile(
    r"\s*(?P<operator>≠|≤|≥|≈|=|<|>)\s*"
    r"(?P<number>\d+(?:\.\d+)?)(?![\w.])"
)


_PLAIN_QUALIFIED_RELATION_RE = re.compile(
    r"(?<![\w])(?P<context>[^\W\d_]{2,})\s+"
    r"(?P<variable>[^\W\d_])\s*"
    r"(?P<operator>≠|≤|≥|≈|=|<|>)\s*"
    r"(?P<number>\d+(?:\.\d+)?)(?![\w.])",
    re.UNICODE,
)


_XMLISH_CONTEXT_TAG_RE = re.compile(
    r"<(?P<closing>/)?(?P<name>[A-Za-z_][\w:.-]*)[^<>]*>"
)


_COMPLETE_ENTITY_RE = re.compile(r"&(?:#[xX][0-9A-Fa-f]+|#\d+|[A-Za-z][A-Za-z0-9]+);")


_ENTITY_DECODED_EMPH_TAG_RE = re.compile(r"</?EMPH\b", re.IGNORECASE)


_MATHML_MINUS = "−"


def _decode_complete_entities(text: str) -> str:
    """Decode only complete, known HTML5 entities and valid Unicode scalars."""
    def replace(match: re.Match[str]) -> str:
        entity = match.group(0)[1:-1]
        if entity.startswith("#"):
            try:
                codepoint = int(entity[2:], 16) if entity[1:2].casefold() == "x" else int(entity[1:])
            except ValueError:
                return match.group(0)
            if codepoint <= 0 or codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                return match.group(0)
            return chr(codepoint)
        return html.entities.html5.get(entity + ";", match.group(0))

    return _COMPLETE_ENTITY_RE.sub(replace, text)


def _decode_unframed_entities(text: str) -> str:
    """Avoid activating EMPH markup synthesized from ordinary text entities."""
    decoded = _decode_complete_entities(text)
    if _ENTITY_DECODED_EMPH_TAG_RE.search(decoded):
        return text
    return decoded


def _mathml_visible_text(root: ET.Element) -> str:
    """Extract visible MathML text while preserving unary-context minus operators."""
    parts: list[str] = []

    def visit(node: ET.Element) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            local_name = child.tag.rsplit("}", 1)[-1].casefold()
            operator = (child.text or "").strip()
            if local_name == "mo" and operator in _SCIENTIFIC_DASHES:
                parts.append(f" {_MATHML_MINUS} ")
            else:
                visit(child)
            if child.tail:
                parts.append(child.tail)

    visit(root)
    return " ".join(" ".join(parts).split())


def _comparison_text_with_mathml(text: str | None) -> tuple[str, bool]:
    """Expose complete markup for comparison, decoding XML entities only once."""
    original = str(text or "")
    found_valid = False

    markup = [(match, "math") for match in _MATHML_FRAGMENT_RE.finditer(original)]
    # Preserve valid and malformed face fragments verbatim until their own
    # XML-aware comparison parser consumes them; decoding inside them here
    # would turn `&amp;amp;` into `&` twice.
    markup.extend((match, "face") for match in _FACE_MARKUP_FRAGMENT_RE.finditer(original))
    markup.extend((match, "style") for match in _INLINE_STYLE_MARKUP_FRAGMENT_RE.finditer(original))
    markup.extend(
        (match, "style")
        for match in _CROSSREF_ITALIC_EMPH_MARKUP_FRAGMENT_RE.finditer(original)
    )
    markup.extend(
        (match, "emph-frame")
        for match in _CROSSREF_EMPH_FRAME_RE.finditer(original)
    )
    markup.sort(key=lambda item: item[0].start())
    parts: list[str] = []
    cursor = 0
    for match, kind in markup:
        if match.start() < cursor:
            continue
        parts.append(_decode_unframed_entities(original[cursor:match.start()]))
        fragment = match.group(0)
        if kind == "math":
            try:
                root = ET.fromstring(fragment)
            except ET.ParseError:
                parts.append(fragment)
            else:
                if root.tag.startswith("{"):
                    namespace, local_name = root.tag[1:].split("}", 1)
                else:
                    namespace, local_name = "", root.tag
                if local_name.casefold() == "math" and namespace in {"", _MATHML_NAMESPACE}:
                    visible_text = _mathml_visible_text(root)
                    if _ENTITY_DECODED_EMPH_TAG_RE.search(visible_text):
                        parts.append(fragment)
                    else:
                        found_valid = True
                        parts.append(f" {visible_text} ")
                else:
                    parts.append(fragment)
        elif kind == "emph-frame":
            escaped_emph = match
            # Decode only the wrapper delimiters; the XML-aware style parser
            # consumes the inner entities once.
            escaped_open = escaped_emph.group("open")
            if _CROSSREF_ITALIC_EMPH_OPEN_RE.fullmatch(escaped_open):
                opening = _decode_complete_entities(escaped_open)
            else:
                open_lt = escaped_emph.group("open_lt")
                open_gt = escaped_emph.group("open_gt")
                opening = "<" + escaped_open[len(open_lt):-len(open_gt)] + ">"
            escaped_close = escaped_emph.group("close")
            close_lt = escaped_emph.group("close_lt")
            close_gt = escaped_emph.group("close_gt")
            closing = (
                "<" + escaped_close[len(close_lt):-len(close_gt)] + ">"
            )
            parts.append(opening + escaped_emph.group("body") + closing)
        else:
            parts.append(fragment)
        cursor = match.end()
    parts.append(_decode_unframed_entities(original[cursor:]))
    return "".join(parts), found_valid


def _valid_face_markup_fragment(fragment: str) -> tuple[str, str] | None:
    """Return script kind and text for a complete, plain-text face element."""
    try:
        root = ET.fromstring(fragment)
    except ET.ParseError:
        return None
    if (
        root.tag not in {"sub", "sup"}
        or root.attrib
        or len(root)
        or root.text is None
    ):
        return None
    return root.tag, root.text


def _valid_inline_style_markup_fragment(fragment: str) -> tuple[str, str] | None:
    """Return visible text for a complete, supported text-only style element."""
    try:
        root = ET.fromstring(fragment)
    except ET.ParseError:
        return None
    if root.tag == "EMPH":
        if (
            root.attrib != {"TYPE": "ITAL"}
            or len(root)
            or root.text is None
            or not root.text.strip()
            or _VISIBLE_XMLISH_TAG_RE.search(root.text)
        ):
            return None
        return "emph", root.text
    if (
        root.tag not in {"i", "em", "b", "strong"}
        or root.attrib
        or len(root)
        or root.text is None
        or _ENTITY_DECODED_EMPH_TAG_RE.search(root.text)
        # A numeric-only style wrapper is ambiguous with an incorrectly typed
        # sub/superscript. Keep it opaque unless the source supplies the
        # explicit semantic script tag.
        or root.text.strip().isdigit()
    ):
        return None
    return root.tag, root.text


def _qualified_italic_variable_relation(
    text: str, counterpart: str | None = None,
) -> tuple[str, tuple[tuple[object, ...], ...]]:
    """Boundary a bare italic variable only when the peer spells its equation."""
    original = str(text or "")
    if counterpart is None:
        return original, ()

    def plain_relations(source: str) -> set[tuple[str, ...]]:
        return {
            (
                match.group("context").casefold(),
                match.group("variable").casefold(),
                match.group("operator"),
                match.group("number"),
            )
            for match in _PLAIN_QUALIFIED_RELATION_RE.finditer(source)
        }

    def italic_relations(
        source: str,
    ) -> list[tuple[tuple[str, ...], int, int, bool]]:
        found: list[tuple[tuple[str, ...], int, int, bool]] = []
        for candidate in _INLINE_STYLE_MARKUP_FRAGMENT_RE.finditer(source):
            if _inside_markup_element(source, candidate.start()):
                continue
            parsed = _valid_inline_style_markup_fragment(candidate.group(0))
            if parsed is None or parsed[0] != "i":
                continue
            variable = parsed[1].strip()
            if len(variable) != 1 or not unicodedata.category(variable).startswith("L"):
                continue
            tail = _QUALIFIED_RELATION_TAIL_RE.match(source, candidate.end())
            if tail is None:
                continue
            prefix = source[:candidate.start()]
            preceding_word = re.search(
                r"(?<!\w)([^\W\d_]{2,})$", prefix.rstrip(), re.UNICODE,
            )
            if preceding_word is None or not (
                prefix[-1:].isalnum() or prefix[-1:].isspace()
            ):
                continue
            relation = (
                preceding_word.group(1).casefold(),
                variable.casefold(),
                tail.group("operator"),
                tail.group("number"),
            )
            found.append((relation, candidate.start(), candidate.end(), prefix[-1:].isalnum()))
        return found

    peer_plain = plain_relations(str(counterpart))
    own_plain = plain_relations(original)
    own_italic = italic_relations(original)
    peer_italic = italic_relations(str(counterpart))
    # Pair on the closed prose/variable/operator structure, while retaining
    # each complete numeric literal in its signature so changed values differ.
    matches = [entry for entry in own_italic if entry[0][:3] in {r[:3] for r in peer_plain}]
    matched_relations = {entry[0] for entry in matches}
    signatures = [
        ("italic-variable-relation", *relation)
        for relation in sorted(matched_relations)
    ]
    # The plain side receives the same comparison-only signature only when the
    # other title supplies the corresponding valid italic-variable expression.
    signatures.extend(
        ("italic-variable-relation", *relation)
        for relation in sorted(
            relation for relation in own_plain
            if relation[:3] in {entry[0][:3] for entry in peer_italic}
        )
    )
    if not matches:
        return original, tuple(signatures)

    parts: list[str] = []
    cursor = 0
    matched_spans = {(start, end): adjacent for _, start, end, adjacent in matches}
    for candidate in _INLINE_STYLE_MARKUP_FRAGMENT_RE.finditer(original):
        adjacent = matched_spans.get((candidate.start(), candidate.end()))
        if adjacent is None:
            continue
        parts.append(original[cursor:candidate.start()])
        if adjacent:
            parts.append(" ")
        parts.append(candidate.group(0))
        cursor = candidate.end()
    parts.append(original[cursor:])
    return "".join(parts), tuple(signatures)


def _comparison_inline_markup_matches(text: str) -> list[re.Match[str]]:
    matches = list(_FACE_MARKUP_FRAGMENT_RE.finditer(text))
    matches.extend(_INLINE_STYLE_MARKUP_FRAGMENT_RE.finditer(text))
    matches.extend(_CROSSREF_ITALIC_EMPH_MARKUP_FRAGMENT_RE.finditer(text))
    return sorted(matches, key=lambda match: match.start())


def _valid_comparison_inline_markup_fragment(
    fragment: str,
) -> tuple[str, str] | None:
    return (
        _valid_face_markup_fragment(fragment)
        or _valid_inline_style_markup_fragment(fragment)
    )


def _inside_markup_element(text: str, position: int) -> bool:
    """Fail closed when a candidate fragment is nested in another markup tag."""
    stack: list[str] = []
    for match in _XMLISH_CONTEXT_TAG_RE.finditer(text, 0, position):
        fragment = match.group(0)
        name = match.group("name").casefold()
        if match.group("closing"):
            if not stack or stack[-1] != name:
                return True
            stack.pop()
        elif not fragment.rstrip().endswith("/>"):
            stack.append(name)
    return bool(stack)


def _comparison_text_with_valid_inline_markup(
    text: str | None,
) -> tuple[str, bool]:
    """Render only complete plain-text style and script fragments for comparison."""
    original = str(text or "")
    parts: list[str] = []
    cursor = 0
    found_valid = False
    for match in _comparison_inline_markup_matches(original):
        if _inside_markup_element(original, match.start()):
            continue
        parsed = _valid_comparison_inline_markup_fragment(match.group(0))
        if parsed is None:
            continue
        tag, visible_text = parsed
        preceding = original[cursor:match.start()]
        if tag in {"sub", "sup"}:
            # Providers sometimes pretty-print a script element onto its own
            # indented line. That whitespace is formatting around the script,
            # so attach it to the preceding base before comparing operators.
            preceding = preceding.rstrip()
            visible_text = visible_text.strip()
        parts.append(preceding)
        parts.append(visible_text)
        cursor = match.end()
        found_valid = True
    parts.append(original[cursor:])
    rendered = "".join(parts)
    if _ENTITY_DECODED_EMPH_TAG_RE.search(rendered):
        return original, False
    return rendered, found_valid


def _comparison_text_with_valid_inline_styles(
    text: str | None,
) -> tuple[str, bool]:
    """Render only complete supported styling tags without changing token semantics."""
    original = str(text or "")
    parts: list[str] = []
    cursor = 0
    found_valid = False
    style_matches = list(_INLINE_STYLE_MARKUP_FRAGMENT_RE.finditer(original))
    style_matches.extend(
        _CROSSREF_ITALIC_EMPH_MARKUP_FRAGMENT_RE.finditer(original)
    )
    for match in sorted(style_matches, key=lambda item: item.start()):
        if match.start() < cursor or _inside_markup_element(original, match.start()):
            continue
        parsed = _valid_inline_style_markup_fragment(match.group(0))
        if parsed is None:
            continue
        _tag, visible_text = parsed
        parts.append(original[cursor:match.start()])
        parts.append(visible_text)
        cursor = match.end()
        found_valid = True
    parts.append(original[cursor:])
    rendered = "".join(parts)
    if _ENTITY_DECODED_EMPH_TAG_RE.search(rendered):
        return original, False
    return rendered, found_valid


def _inline_script_signature_tokens(
    text: str, *, drop_stopwords: bool,
) -> list[tuple[object, ...]]:
    """Record script kind, visible value, and the operand it follows."""
    signatures: list[tuple[object, ...]] = []
    for match in _FACE_MARKUP_FRAGMENT_RE.finditer(text):
        parsed = _valid_face_markup_fragment(match.group(0))
        if parsed is None:
            continue
        tag, visible_text = parsed
        prefix, _ = _comparison_text_with_valid_inline_markup(text[:match.start()])
        base_tokens = _face_markup_comparison_tokens(prefix, drop_stopwords=drop_stopwords)
        value_tokens = _face_markup_comparison_tokens(
            visible_text.strip(), drop_stopwords=drop_stopwords,
        )
        signatures.append((
            "face-script",
            tag,
            base_tokens[-1] if base_tokens else None,
            tuple(value_tokens),
        ))
    return signatures


def _comparison_text_with_face_markup(text: str | None) -> tuple[str, bool]:
    """Expose text in valid bare sub/sup fragments only for comparisons."""
    original = str(text or "")
    found_valid = False

    def replace(match: re.Match[str]) -> str:
        nonlocal found_valid
        parsed = _valid_face_markup_fragment(match.group(0))
        if parsed is None:
            return match.group(0)
        found_valid = True
        return parsed[1]

    normalized = _FACE_MARKUP_FRAGMENT_RE.sub(replace, original)
    return normalized, found_valid


def _unicode_comparison_tokens(
    text: str | None, *, drop_stopwords: bool,
) -> list[str]:
    normalized = _sources._norm(str(text or ""))
    normalized = re.sub(
        r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])",
        " ",
        normalized,
    )
    tokens = [
        token.casefold()
        for token in re.findall(r"[^\W_]+", normalized, re.UNICODE)
    ]
    if drop_stopwords:
        tokens = [token for token in tokens if token not in _sources._STOP]
    return tokens


_SCIENTIFIC_OPERATOR_ASCII_PUNCTUATION = frozenset("/%^&*!")


_SCIENTIFIC_DASHES = frozenset("-‐‑‒–—−")


def _scientific_comparison_tokens(
    text: str | None, *, drop_stopwords: bool,
) -> list[str]:
    """Tokenize scientific comparison text without discarding its symbols."""
    normalized = str(text or "")
    # A dash between single-letter operands is a mathematical minus; longer
    # hyphenated words keep the existing lexical-join behavior.
    normalized = re.sub(
        r"(?<!\w)([^\W\d_])\s*[-‐‑‒–—−]\s*([^\W\d_])(?!\w)",
        rf"\1 {_MATHML_MINUS} \2",
        normalized,
    )
    normalized = _sources._norm(normalized)
    normalized = re.sub(
        r"(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])",
        " ",
        normalized,
    )
    tokens: list[str] = []
    word: list[str] = []

    def flush_word() -> None:
        if not word:
            return
        token = "".join(word).casefold()
        if not drop_stopwords or token not in _sources._STOP:
            tokens.append(token)
        word.clear()

    for index, char in enumerate(normalized):
        category = unicodedata.category(char)
        if category[0] in {"L", "N", "M"}:
            word.append(char)
            continue

        flush_word()
        if category.startswith("S") or char in _SCIENTIFIC_OPERATOR_ASCII_PUNCTUATION:
            tokens.append("-" if char == "−" else char.casefold())
            continue
        if category == "Pd" and char in _SCIENTIFIC_DASHES:
            previous = normalized[index - 1] if index else ""
            following = normalized[index + 1] if index + 1 < len(normalized) else ""
            if previous.isdigit() and (
                following.isdigit() or not following or not following.isalnum()
            ):
                tokens.append("-")

    flush_word()
    return tokens


def _face_markup_comparison_tokens(
    text: str | None, *, drop_stopwords: bool,
) -> list[str]:
    """Keep visible operators when a title pair uses valid face markup."""
    return _scientific_comparison_tokens(text, drop_stopwords=drop_stopwords)


def _face_markup_token_sequence(
    text: str | None, *, include_script: bool, drop_stopwords: bool,
) -> tuple[list[str | tuple[object, ...]], bool]:
    original = str(text or "")
    visible_text, found_valid = _comparison_text_with_valid_inline_markup(original)
    tokens: list[str | tuple[object, ...]] = _face_markup_comparison_tokens(
        visible_text, drop_stopwords=drop_stopwords,
    )
    if include_script:
        tokens.extend(_inline_script_signature_tokens(
            original, drop_stopwords=drop_stopwords,
        ))
    return tokens, found_valid


def _has_valid_inline_script(text: str | None) -> bool:
    return bool(_inline_script_signature_tokens(str(text or ""), drop_stopwords=False))


def _scientific_operator_signature(
    text: str | None, counterpart: str | None = None,
) -> tuple[tuple[object, ...], ...]:
    relation_text, relation_signatures = _qualified_italic_variable_relation(
        str(text or ""), counterpart,
    )
    visible_text, _ = _comparison_text_with_mathml(relation_text)
    visible_text, _ = _comparison_text_with_valid_inline_markup(visible_text)
    visible_text, _ = _comparison_text_with_valid_inline_styles(visible_text)
    tokens = _scientific_comparison_tokens(visible_text, drop_stopwords=False)
    operator_signatures = tuple(
        (
            tokens[index - 1] if index else None,
            token,
            tokens[index + 1] if index + 1 < len(tokens) else None,
        )
        for index, token in enumerate(tokens)
        if len(token) == 1 and (
            unicodedata.category(token).startswith("S")
            or token in _SCIENTIFIC_OPERATOR_ASCII_PUNCTUATION
            or token == "-"
        )
    )
    return operator_signatures + relation_signatures
