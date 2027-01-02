"""Fail-closed extraction of publisher PDF front matter for edition proof."""

from __future__ import annotations

import re
import unicodedata


def _normalized_text(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    for char in value:
        category = unicodedata.category(char)
        if char == "\ufffd" or category in {"Cf", "Cs", "Co", "Cn"}:
            return None
        if category == "Cc" and not char.isspace():
            return None
    return " ".join(unicodedata.normalize("NFC", value).split())


# A footnote or affiliation mark set as a superscript: digits, equal-
# contribution asterisks and the usual footnote symbols.
_MARK_TEXT = re.compile(r"[\d,\u2217*\u2020\u2021\u00a7\u00b6\s]*[\d\u2217*\u2020\u2021\u00a7\u00b6][\d,\u2217*\u2020\u2021\u00a7\u00b6\s]*")
_EMAIL = r"(?:[\w.+-]+|\{[\w.+-]+(?:\s*[,|;]\s*[\w.+-]+)*\})@[\w-]+(?:\.[\w-]+)+"
_EMAIL_LINE = re.compile(rf"{_EMAIL}(?:\s*[,;]?\s*{_EMAIL})*")
_PAGE_NUMBER = re.compile(r"\s*\d{1,4}\s*")


def _is_mark_span(span: dict[str, object], text_size: float, superscript_flag: int) -> bool:
    """A mark is flagged superscript, or smaller than the text it follows."""
    text = str(span.get("text", ""))
    if _MARK_TEXT.fullmatch(text) is None:
        return False
    return bool(int(span.get("flags", 0)) & superscript_flag) or (
        float(span.get("size", 0.0)) < text_size
    )


def _line_text(line: list[dict[str, object]], text_size: float, superscript_flag: int) -> str:
    return "".join(
        str(span.get("text", "")) for span in line
        if not _is_mark_span(span, text_size, superscript_flag)
    )


def _is_email_block(block: dict[str, object]) -> bool:
    lines = [
        "".join(str(span.get("text", "")) for span in line).strip()
        for line in block["lines"]
    ]
    lines = [line for line in lines if line]
    return bool(lines) and all(_EMAIL_LINE.fullmatch(line) for line in lines)


def _author_card_names(
    blocks: list[dict[str, object]], superscript_flag: int,
) -> list[str] | None:
    """Names from one block per author: name, affiliation lines, e-mail.

    The trailing e-mail line is what makes a multi-line block an author
    card; without it the block could be a wrapped byline and is refused.
    """
    cards = []
    for block in blocks:
        lines = [line for line in block["lines"] if "".join(
            str(span.get("text", "")) for span in line).strip()]
        if len(lines) < 2 or not _is_email_block({"lines": [lines[-1]]}):
            return None
        text_size = max((float(span.get("size", 0.0)) for span in lines[0]), default=0.0)
        name = _normalized_text(_line_text(lines[0], text_size, superscript_flag))
        if (name is None or re.search(r"[\d,@;]", name)
                or not all(_normalized_text("".join(
                    str(span.get("text", "")) for span in line)) for line in lines[1:])):
            return None
        cards.append((float(block["bbox"][1]), float(block["bbox"][0]), name))
    if not cards:
        return None
    # Cards of one row share a top edge up to layout jitter; read rows top
    # to bottom and each row left to right.
    rows: list[list[tuple[float, float, str]]] = []
    for card in sorted(cards):
        if rows and card[0] - rows[-1][0][0] <= 3.0:
            rows[-1].append(card)
        else:
            rows.append([card])
    return [card[2] for row in rows for card in sorted(row, key=lambda item: item[1])]


def _split_visible_byline(value: object) -> list[str] | None:
    text = _normalized_text(value)
    if not text:
        return None
    names = [part.strip() for part in re.sub(
        r",\s+and\s+", ",", text, flags=re.IGNORECASE,
    ).split(",")]
    return names if names and all(names) else None


def _is_affiliation_block(
    block: dict[str, object],
    byline_references: set[int],
) -> bool:
    if not byline_references:
        return False
    lines = [
        [span for span in line if str(span.get("text", "")).strip()]
        for line in block["lines"]
    ]
    lines = [line for line in lines if line]
    if not lines:
        return False

    marker_numbers: list[int] = []
    marker_sizes: list[float] = []
    text_sizes: list[float] = []
    labels: list[str] = []
    for line in lines:
        line_markers = 0
        current_label: list[str] = []
        for span in line:
            text = str(span.get("text", "")).strip()
            if re.fullmatch(r"\d+", text):
                if line_markers and not current_label:
                    return False
                if current_label:
                    labels.append(" ".join(current_label))
                    current_label = []
                marker_numbers.append(int(text))
                marker_sizes.append(float(span.get("size", 0.0)))
                line_markers += 1
            else:
                if not line_markers:
                    # Every physical continuation line needs its own leading
                    # affiliation marker; otherwise it may hide another author.
                    return False
                current_label.append(text)
                text_sizes.append(float(span.get("size", 0.0)))
        if not line_markers or not current_label:
            return False
        labels.append(" ".join(current_label))
        if not labels[-1]:
            return False

    if (
        not marker_numbers
        or len(set(marker_numbers)) != len(marker_numbers)
        or set(marker_numbers) != byline_references
        or len(labels) != len(marker_numbers)
        or not text_sizes
        or max(marker_sizes, default=0.0) >= min(text_sizes)
    ):
        return False
    label_text = " ".join(labels)
    # Every label line opens with its own marker, so a comma inside a label
    # is an address ("University Alpha, Milan"), not a hidden byline.
    return bool(
        all(_normalized_text(label) is not None for label in labels)
        and not re.search(r"\band\b", label_text, flags=re.IGNORECASE)
        and any(char.isalpha() for char in label_text)
    )


def _extract_pdf_footer(
    blocks: list[dict[str, object]],
) -> tuple[str, int, str | None]:
    if not blocks:
        raise ValueError("PDF first page has no text blocks.")
    # A bare page number may sit below the edition footer.
    candidates = [
        block for block in blocks
        if _PAGE_NUMBER.fullmatch(str(block["text"])) is None
    ]
    if not candidates:
        raise ValueError("PDF first page has no footer candidate.")
    bottom = max(float(block["bbox"][3]) for block in candidates)
    footer_blocks = [
        block for block in candidates if float(block["bbox"][3]) == bottom
    ]
    if len(footer_blocks) != 1:
        raise ValueError("PDF has no unique bottommost footer block.")
    footer = _normalized_text(str(footer_blocks[0]["text"]))
    match = re.fullmatch(
        r"(?:(?P<ordinal>\d+[A-Za-z]*)\s+)?"
        r"(?P<venue>Conference on Neural Information Processing Systems)"
        r"\s+\(NeurIPS\s+(?P<year>\d{4})\)"
        r"(?:\s+Track on Datasets and Benchmarks)?"
        r"(?:,\s+[^\W\d_][^.()]*)?\.?",
        footer or "",
    )
    if match is None:
        raise ValueError("PDF bottommost block is not a dedicated NeurIPS edition footer.")
    return match.group("venue"), int(match.group("year")), match.group("ordinal")


def _byline_authors(
    byline_block: dict[str, object],
    continuations: list[dict[str, object]],
    superscript_flag: int,
) -> list[str]:
    """Authors of one byline block, then at most one affiliation block and e-mail blocks."""
    text_size = max(
        (float(span.get("size", 0.0)) for span in byline_block["spans"]), default=0.0,
    )
    lines = [line for line in byline_block["lines"] if "".join(
        str(span.get("text", "")) for span in line).strip()]
    # An e-mail line set inside the byline block is contact data, not names.
    while len(lines) > 1 and _is_email_block({"lines": [lines[-1]]}):
        lines.pop()
    byline_references: set[int] = set()
    line_texts: list[str] = []
    for line in lines:
        # A smaller line in the byline block (an unmarked affiliation) is not a
        # wrapped name line, and nothing binds it to an author: fail closed.
        if max((float(span.get("size", 0.0)) for span in line
                if not _is_mark_span(span, text_size, superscript_flag)
                and str(span.get("text", "")).strip()), default=0.0) < text_size - 0.5:
            raise ValueError("PDF contains an unresolved front-matter block after the byline.")
        for span in line:
            if _is_mark_span(span, text_size, superscript_flag):
                byline_references.update(
                    int(marker) for marker in re.findall(r"\d+", str(span.get("text", "")))
                )
        line_texts.append(_line_text(line, text_size, superscript_flag))
    # A byline wrapped over two lines is one byline; the line break separates words.
    byline_text = " ".join(line_texts)
    if _normalized_text(byline_text) is None:
        raise ValueError("PDF byline contains an unknown or malformed character.")
    authors = _split_visible_byline(byline_text)
    if authors is None:
        raise ValueError("PDF byline is incomplete or ambiguous.")

    affiliation_block_seen = email_block_seen = False
    for continuation in continuations:
        if _is_email_block(continuation):
            email_block_seen = True
            continue
        if (affiliation_block_seen or email_block_seen
                or not _is_affiliation_block(continuation, byline_references)):
            raise ValueError("PDF contains an unresolved front-matter block after the byline.")
        affiliation_block_seen = True
    return authors


def _extract_pdf_frontmatter(
    pdf_bytes: bytes,
) -> tuple[str, list[str], str, int, str | None]:
    """Return heading, complete ordered byline, and dedicated first-page footer.

    Ambiguous, malformed, encrypted, or image-only PDFs raise ``ValueError``;
    callers must treat that as unassessed evidence.
    """
    if type(pdf_bytes) is not bytes or not pdf_bytes:
        raise ValueError("publisher PDF body must be nonempty bytes.")
    try:
        import pymupdf
    except ImportError as exc:
        raise ValueError("PyMuPDF is unavailable for publisher PDF qualification.") from exc

    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as document:
            if document.is_encrypted or document.needs_pass:
                raise ValueError("publisher PDF is encrypted.")
            if len(document) < 1:
                raise ValueError("publisher PDF has no first page.")
            page = document[0]
            extracted = page.get_text("dict")
            blocks: list[dict[str, object]] = []
            for block in extracted.get("blocks", []):
                if block.get("type") != 0:
                    continue
                lines = block.get("lines", [])
                spans = [span for line in lines for span in line.get("spans", [])]
                line_spans = [
                    line.get("spans", []) for line in lines
                ]
                # Preserve line boundaries so a wrapped heading remains a title.
                text = " ".join(
                    "".join(span.get("text", "") for span in line.get("spans", []))
                    for line in lines
                )
                if text.strip():
                    blocks.append({
                        "text": text,
                        "spans": spans,
                        "lines": line_spans,
                        "bbox": tuple(float(value) for value in block["bbox"]),
                    })
            blocks.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))

            abstract_indices = [
                index for index, block in enumerate(blocks)
                if re.fullmatch(r"\s*Abstract\s*", str(block["text"]), flags=re.IGNORECASE)
            ]
            if len(abstract_indices) != 1:
                raise ValueError("PDF first page has no unique Abstract boundary.")
            abstract_index = abstract_indices[0]
            before_abstract = blocks[:abstract_index]
            if not before_abstract:
                raise ValueError("PDF first page has no title/byline blocks.")

            superscript_flag = getattr(pymupdf, "TEXT_FONT_SUPERSCRIPT", 1)
            block_sizes = [
                max((float(span.get("size", 0.0)) for span in block["spans"]), default=0.0)
                for block in before_abstract
            ]
            max_size = max(block_sizes, default=0.0)
            title_indices = [
                index for index, size in enumerate(block_sizes)
                if max_size > 0 and size == max_size
            ]
            if not title_indices or title_indices != list(range(len(title_indices))):
                raise ValueError("PDF heading is not a unique initial maximum-font block sequence.")
            title_blocks = before_abstract[:len(title_indices)]
            # A footnote mark on the heading is not part of the title.
            if not all(
                all(
                    float(span.get("size", 0.0)) == max_size
                    or _is_mark_span(span, max_size, superscript_flag)
                    for span in block["spans"]
                )
                for block in title_blocks
            ):
                raise ValueError("PDF heading contains ambiguous mixed-font spans.")
            title = " ".join(
                _line_text(line, max_size, superscript_flag)
                for block in title_blocks for line in block["lines"]
            )
            if _normalized_text(title) is None:
                raise ValueError("PDF heading contains an unknown or malformed character.")

            byline_index = len(title_indices)
            if byline_index >= abstract_index:
                raise ValueError("PDF has no source-adjacent byline before Abstract.")
            card_names = _author_card_names(before_abstract[byline_index:], superscript_flag)
            if card_names is not None:
                authors = card_names
            else:
                authors = _byline_authors(
                    before_abstract[byline_index], before_abstract[byline_index + 1:],
                    superscript_flag,
                )

            footer_venue, footer_year, footer_ordinal = _extract_pdf_footer(blocks)
            return (
                _normalized_text(title) or "",
                authors,
                footer_venue,
                footer_year,
                footer_ordinal,
            )
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("publisher PDF front matter could not be qualified.") from exc
