# core/parse/pdf_links.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""PDF hyperlink-layer citation resolver (read-only PoC).

Many PDFs produced by LaTeX ``hyperref`` (and several publisher toolchains)
embed *named* internal link annotations that connect each in-text citation to
its entry in the reference list.  When present, this layer is ground truth: it
resolves ``citation -> reference`` without any surname/year or numeric text
matching, and it marks exact reference boundaries.

The naming scheme varies by producer but the structure is universal:

  * ViT / arXiv LaTeX : ``cite.vaswani2017``      (BibTeX key in the name)
  * Nature            : ``bm_CR45``               (numbered citation reference)
  * Emerald / others  : ``ref051``                (numbered anchor)

An in-text link and its target share the *same* name, so the citation->reference
map is simply a group-by on the link name; coordinates are only needed to slice
the reference entry text out of the bibliography.

This module is intentionally side-effect free and pipeline-independent: it reads
a PDF and returns a :class:`LinkLayer`, or ``None`` when the PDF carries no
usable citation link layer.  Wiring it into the parse pipeline is a separate
step; nothing here imports the parser.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import bisect
import json
import os
import re

# Named-destination patterns that denote a reference anchor, loaded from an
# external JSON (editable without touching code).  Besides these, a destination
# that lands in the bibliography region counts when its name still reads like a
# reference anchor (see _ref_anchor_names and _REGION_REF_NAME_RE).
_ANCHORS_JSON = os.path.join(
    os.path.dirname(__file__), "config", "link_anchors.json")


@lru_cache(maxsize=1)
def _ref_name_res() -> tuple[re.Pattern, ...]:
    pats: list[re.Pattern] = []
    try:
        with open(_ANCHORS_JSON, encoding="utf-8") as f:
            raw = json.load(f).get("ref_name_patterns", [])
    except (OSError, ValueError):
        raw = []
    for p in raw:
        try:
            pats.append(re.compile(r"^(?:" + p + r")$", re.IGNORECASE))
        except re.error:
            continue
    return tuple(pats)


def _name_looks_like_ref(name: str) -> bool:
    return any(r.match(name) for r in _ref_name_res())


try:
    from core.parse import parser_text as _parser_text
    from core.parse.extractors.pdf_biblio_cleanup import page_debris, page_debris_line
except ImportError:  # pragma: no cover - direct-execution import path
    import parser_text as _parser_text
    from pdf_biblio_cleanup import page_debris, page_debris_line
_BIB_HEADING_RE = _parser_text.bibliography_heading_re()

# Past the heading, a destination is a reference anchor only if its name reads like
# one (cite.key, bib12, ref3, b7, CR14).  Figure, table, section and appendix
# destinations also land after the heading and are not entries.
_REGION_REF_NAME_RE = re.compile(
    r"^(?:(?:cite|bibr?|ref|reference)(?:[._:\-]\S+|\d\S*)?|b[._:\-]?\d+|(?:bm_)?cr[._:\-]?\d+)$",
    re.IGNORECASE,
)


@dataclass
class Citation:
    """One in-text citation hotspot backed by a link annotation."""

    page: int
    rect: tuple[float, float, float, float]
    text: str          # the in-text text under the link rect (may be a fragment)
    target: str        # destination name it points to (== a Reference.name)
    years: set = field(default_factory=set)  # year(s) carried by / adjacent to it
    through: str = ""  # for a number: the text of its line up to the end of the link


@dataclass
class Reference:
    """One reference-list entry located via a named destination."""

    name: str          # destination name, e.g. "cite.vaswani2017" / "ref051"
    page: int
    y: float           # top-down y of the entry start on its page
    text: str = ""     # entry text, sliced between consecutive anchors
    key: str | None = None   # citation key parsed from the name, when encoded
    col: int = 0       # reading-order column of the anchor on its page
    x: float = 0.0     # left edge of the anchor


@dataclass
class LinkLayer:
    references: dict[str, Reference] = field(default_factory=dict)
    citations: list[Citation] = field(default_factory=list)
    # Why the last-resort reference recovery declined to use this layer, if it did.
    recovery_refusal: str | None = None

    def resolved(self) -> list[tuple[Citation, Reference]]:
        """Citations whose target is a known reference anchor."""
        return [(c, self.references[c.target])
                for c in self.citations if c.target in self.references]

    def __bool__(self) -> bool:  # truthy only when it actually links things
        return bool(self.references) and bool(self.citations)


def extract_external_links(path: str) -> list[dict]:
    """Return visible text attached to external HTTP(S) annotations.

    Bibliographies often hide a source URL behind the printed title.  Text
    extraction cannot see that URL, but the annotation rectangle still carries
    both the URI and the exact visible title.  Rectangles sharing a URI on one
    page are joined in reading order so wrapped titles remain matchable.
    """
    try:
        import pymupdf as fitz  # PyMuPDF
        doc = fitz.open(path)
    except Exception:
        return []
    grouped: dict[tuple[int, str], list[tuple[tuple[float, ...], str]]] = {}
    try:
        for pno, page in enumerate(doc):
            for link in page.get_links():
                uri = str(link.get("uri") or "").strip()
                if not re.match(r"^https?://", uri, re.I):
                    continue
                rect = link.get("from")
                if rect is None:
                    continue
                try:
                    text = page.get_textbox(rect).replace("\n", " ").strip()
                    coords = (float(rect.y0), float(rect.x0), float(rect.y1), float(rect.x1))
                except Exception:
                    continue
                if text:
                    grouped.setdefault((pno, uri), []).append((coords, text))
    finally:
        doc.close()
    out = []
    for (page, url), fragments in grouped.items():
        text = " ".join(fragment for _coords, fragment in sorted(fragments)).strip()
        if text:
            out.append({"page": page, "url": url, "text": text})
    return out



def _blocks_reader(doc):
    """How to read this PDF's blocks, phantom spaces repaired when it has them.

    The reference text this module slices out of the page is what the resolver
    then tries to identify, so reading it raw from a producer that breaks its own
    words is what turns an entry into "coho rt Oto mo rpha" - matching no work,
    and dragging a correct DOI down with it.  Falls back to the plain reader when
    the fetch module is unavailable.
    """
    try:
        from core.fetch.extraction.pdf import page_blocks_reader
    except ImportError:  # pragma: no cover - direct-execution import path
        try:
            from fetch.pdf import page_blocks_reader
        except ImportError:
            return lambda page: page.get_text("blocks")
    return page_blocks_reader(doc)

def _key_from_name(name: str) -> str | None:
    """Extract a citation key from a destination name when one is encoded.

    ``cite.vaswani2017`` -> ``vaswani2017``; numbered anchors (``ref051``,
    ``bm_CR45``) carry no semantic key -> ``None``.
    """
    if name.lower().startswith("cite."):
        return name[5:]
    return None


def _name_order(name: str) -> tuple:
    """Bibliography order of a destination name: ``bib9`` before ``bib10``.

    A tie-break, and it has to be a TOTAL one.  Two anchors can resolve to the very
    same point — a producer that anchors an entry on the line where the previous one
    ends leaves "bib39" and "bib56" at the identical (page, column, y) — and a stable
    sort cannot separate them: whichever the caller happened to append first stays
    first.  That caller iterated a SET, so the winner changed with the process's hash
    seed, and with it which reference got the text and which came out empty: the same
    PDF parsed twice reported a different bibliography.  Ordering by the number in the
    name settles it the way the bibliography itself does.
    """
    return tuple((0, int(part)) if part.isdigit() else (1, part)
                 for part in re.split(r"(\d+)", name) if part)


def _dest_point(dest: dict) -> tuple[float, float] | None:
    """(x, y) of a resolved destination in raw PDF (bottom-up) coordinates.

    PyMuPDF returns either ``{'to': Point(x, y), ...}`` (``/XYZ`` form) or a raw
    ``{'dest': '/FitR x0 y0 x1 y1'}`` string.  Both carry bottom-up PDF y; the
    caller flips to top-down with the page height.  Returns ``None`` when no
    usable point can be read.
    """
    to = dest.get("to")
    if to is not None:
        try:
            return float(to[0]), float(to[1])
        except (TypeError, IndexError):
            try:
                return float(to.x), float(to.y)
            except Exception:
                return None
    nums = re.findall(r"[-\d.]+", dest.get("dest") or "")
    if len(nums) >= 2:
        return float(nums[0]), float(nums[1])
    return None


_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
_YEAR_TOKEN_RE = re.compile(r"^\(?(?:19|20)\d{2}[a-z]?\)?[;,.]?$")


def _augment_citations(doc, citations: list["Citation"]) -> list["Citation"]:
    """Merge adjacent same-target rects and tag each citation with its year(s).

    Two publisher conventions place the year differently: some anchor the link on
    the whole ``(Author, 2020)`` (year inside the rect), others only on the author
    name with the year just to the right on the same line.  We read both: years
    found inside the rect text, plus the first year token immediately to its right
    (stopping at the next citation's ``;``/``(``).  Adjacent rects that share a
    target — a citation split across two link boxes, e.g. ``Stone-Johnson and`` +
    ``Wright, 2020`` — are merged first so the year is not orphaned from the name.
    """
    if not citations:
        return citations
    ordered = sorted(citations, key=lambda c: (c.page, round(c.rect[1], 1), c.rect[0]))
    merged: list[Citation] = []
    for c in ordered:
        if merged:
            m = merged[-1]
            if m.target == c.target and m.page == c.page:
                dy = c.rect[1] - m.rect[1]
                same_line = abs(dy) < 4.0 and 0 <= (c.rect[0] - m.rect[2]) < 12.0
                # A citation that wrapped across a line break: the head fragment
                # carries no year yet, and the tail starts on the next line.
                next_line = 4.0 <= dy < 16.0 and not _YEAR_RE.search(m.text or "")
                if same_line or next_line:
                    m.rect = (min(m.rect[0], c.rect[0]), min(m.rect[1], c.rect[1]),
                              max(m.rect[2], c.rect[2]), max(m.rect[3], c.rect[3]))
                    m.text = (m.text + " " + c.text).strip()
                    continue
        merged.append(Citation(page=c.page, rect=c.rect, text=c.text, target=c.target,
                               through=c.through))

    words_by_page: dict[int, list] = {}
    for c in merged:
        years = {int(y) for y in _YEAR_RE.findall(c.text or "")}
        # Only look to the right when the box carries no year of its own; a box
        # that already holds its year must not borrow a neighbour's (which would
        # make two distinct works look like one ambiguous (surname, year)).
        if not years:
            x1, yc = c.rect[2], (c.rect[1] + c.rect[3]) / 2.0
            words = words_by_page.get(c.page)
            if words is None:
                try:
                    words = doc[c.page].get_text("words")
                except Exception:
                    words = []
                words_by_page[c.page] = words
            right = sorted((t for t in words
                            if abs((t[1] + t[3]) / 2.0 - yc) < 4.0 and x1 - 1 <= t[0] < x1 + 45),
                           key=lambda t: t[0])
            for t in right:
                tok = t[4]
                if _YEAR_TOKEN_RE.match(tok):
                    years.add(int(_YEAR_RE.search(tok).group(0)))
                    break
                if tok[:1] in (";", "("):
                    break  # next citation begins — do not borrow its year
        c.years = years
    return merged


def _column_starts(xs, page_width: float) -> list[float]:
    """Left edges of a page's text columns: its block x-starts, clustered.

    Starts closer than 15% of the page width are one column (indents, wrapped
    lines); any number of columns is found, not just two.
    """
    gap = page_width * 0.15
    starts: list[float] = []
    last = None
    for x in sorted(float(v) for v in xs):
        if last is None or x - last > gap:
            starts.append(x)
        last = x
    return starts


def _column(x_left: float, starts: list[float]) -> int:
    """Reading-order column index from a block's LEFT edge.

    Keyed on the left edge, not the centre: a full-width single-column entry and
    its short continuation lines all start at the left margin, while a genuine
    right-column entry starts at the next column start.
    """
    return max(0, bisect.bisect_right(starts, x_left) - 1)


def _bibliography_region(doc) -> tuple[int, float] | None:
    """(page, top-down y) of the References/Bibliography heading, or None.

    Any named destination at or after this point is a reference anchor,
    whatever its name — so a publisher scheme we have never seen still works."""
    read_blocks = _blocks_reader(doc)
    for pno in range(doc.page_count):
        try:
            blocks = read_blocks(doc[pno])
        except Exception:
            continue
        for b in blocks:
            for ln in (b[4] or "").splitlines():
                if _BIB_HEADING_RE.match(ln):
                    return (pno, b[1])
    return None


def _ref_anchor_names(doc, dests: dict) -> set[str]:
    """Destination names that denote a reference anchor: either the name matches
    a known pattern (fast path), or the destination lands in the bibliography
    region under a name that reads like a reference anchor."""
    region = _bibliography_region(doc)
    names: set[str] = set()
    for name, dest in dests.items():
        if _name_looks_like_ref(name):
            names.add(name)
            continue
        if region is None or not _REGION_REF_NAME_RE.match(name):
            continue
        page_no = dest.get("page")
        pt = _dest_point(dest)
        if page_no is None or pt is None:
            continue
        try:
            y_top = doc[page_no].rect.height - pt[1]
        except Exception:
            continue
        if (page_no, y_top) >= region:  # at or after the References heading
            names.add(name)
    return names


def _is_debris(text: str, shapes: set, notes: set) -> bool:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return bool(lines) and all(page_debris_line(ln, shapes, notes) for ln in lines)


def _block_pieces(block, anchor_ys: list[float]) -> list[tuple[float, str]]:
    """(y, text) pieces of one block: the block whole, or its lines when an anchor
    falls inside it (two entries in one block are split at the second anchor)."""
    x0, y0, _x1, y1, text = block[:5]
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    height = (y1 - y0) / len(lines) if lines else 0.0
    inside = any(y0 + 0.9 * height < ay < y1 - 0.1 * height for ay in anchor_ys)
    if len(lines) < 2 or not inside:
        return [(y0, (text or "").replace("\n", " ").strip())]
    return [(y0 + (i + 0.5) * height, line) for i, line in enumerate(lines)]


def _slice_entry_texts(anchors, blocks_by_page, widths):
    """Entry text of each anchor, and its column, from the page text blocks.

    Each block (or line, where one block holds two entries) goes to the latest
    anchor at or before it in column-aware reading order, so an entry collects its
    own blocks across line wraps, column breaks and page breaks without absorbing
    a neighbour.  Page furniture and page-bottom notes between the last entry of a
    page and the next page are not entry text.
    """
    starts = {
        pno: _column_starts(
            [b[0] for b in blocks_by_page.get(pno, ())]
            + [a["x"] for a in anchors if a["page"] == pno], widths[pno])
        for pno in widths
    }
    placed = sorted(
        (((a["page"], _column(a["x"], starts[a["page"]]), a["y"] - 3.0), a) for a in anchors),
        key=lambda item: (item[0], _name_order(item[1]["name"])),
    )
    positions = [pos for pos, _a in placed]
    names = [a["name"] for _pos, a in placed]
    buckets: dict[str, list[tuple]] = {name: [] for name in names}
    for pno, blocks in blocks_by_page.items():
        for b in blocks:
            if not (b[4] or "").strip():
                continue
            col = _column(b[0], starts[pno])
            ys = [p[2] for p in positions if p[0] == pno and p[1] == col]
            for y, piece in _block_pieces(b, ys):
                pos = (pno, col, y)
                i = bisect.bisect_right(positions, pos) - 1
                if i >= 0:  # a block before the first anchor is the heading
                    buckets[names[i]].append((pos, piece))

    page_text = "\f".join(
        "\n".join(t for _pos, t in sorted(
            (((_column(b[0], starts[pno]), b[1]), b[4].strip()) for b in blocks_by_page[pno]
             if (b[4] or "").strip()), key=lambda item: item[0]))
        for pno in sorted(blocks_by_page))
    shapes, notes = page_debris(page_text) if page_text else (set(), set())
    texts: dict[str, str] = {}
    for index, name in enumerate(names):
        own_page = positions[index][0]
        last_on_page = index + 1 == len(names) or positions[index + 1][0] != own_page
        kept = [
            (pos, t) for pos, t in sorted(buckets[name], key=lambda item: item[0])
            if not ((last_on_page or pos[0] != own_page) and _is_debris(t, shapes, notes))
        ]
        texts[name] = " ".join(t.replace("\n", " ").strip() for _pos, t in kept).strip()
    return texts, {name: positions[i][1] for i, name in enumerate(names)}


def _page_lines(page) -> list[list]:
    """Every text line of *page* as ``(character, box)`` pairs."""
    return [
        [(char["c"], char["bbox"]) for span in line["spans"] for char in span["chars"]]
        for block in page.get_text("rawdict")["blocks"]
        for line in block.get("lines", ())
    ]


def _text_through(lines: list[list], rect) -> str:
    """The text of a line up to the last character under *rect*."""
    for chars in lines:
        under = [index for index, (_char, box) in enumerate(chars)
                 if rect.x0 <= (box[0] + box[2]) / 2 <= rect.x1
                 and rect.y0 <= (box[1] + box[3]) / 2 <= rect.y1]
        if under:
            return "".join(char for char, _box in chars[max(0, under[-1] - 30):under[-1] + 1])
    return ""


def extract_link_layer(path: str) -> LinkLayer | None:
    """Build the citation link layer for *path*, or ``None`` if unusable.

    Returns ``None`` (rather than an empty layer) when the PDF has no named
    citation links, so callers can cleanly fall back to the text pipeline.
    """
    try:
        import pymupdf as fitz  # PyMuPDF
    except Exception:
        return None
    try:
        doc = fitz.open(path)
    except Exception:
        return None

    try:
        dests = doc.resolve_names() if hasattr(doc, "resolve_names") else {}
        # Names that are reference anchors: known naming pattern OR a
        # reference-like name landing in the bibliography region.
        anchor_names = _ref_anchor_names(doc, dests)

        # 1) Collect in-text citation hotspots (named links to ref anchors).
        citations: list[Citation] = []
        ref_names: set[str] = set()
        for pno, page in enumerate(doc):
            lines = None
            for l in page.get_links():
                if l.get("kind") != fitz.LINK_NAMED:
                    continue
                name = l.get("name") or l.get("nameddest") or ""
                if name not in anchor_names:
                    continue
                rect = l["from"]
                try:
                    text = page.get_textbox(rect).replace("\n", " ").strip()
                except Exception:
                    text = ""
                through = ""
                if any(char.isdigit() for char in text):
                    lines = _page_lines(page) if lines is None else lines
                    through = _text_through(lines, rect)
                citations.append(Citation(
                    through=through,
                    page=pno,
                    rect=(rect.x0, rect.y0, rect.x1, rect.y1),
                    text=text,
                    target=name,
                ))
                ref_names.add(name)

        if not citations:
            return None

        # 2) Resolve each reference anchor to a position (page, x, top-down y).
        # PDF destination y is bottom-up; flip it to top-down with the page height.
        anchors: list[dict] = []
        for name in sorted(ref_names, key=_name_order):
            dest = dests.get(name)
            if not dest:
                continue
            page_no = dest.get("page")
            if page_no is None:
                continue
            pt = _dest_point(dest)
            if pt is None:
                continue
            anchors.append({
                "name": name, "page": page_no, "x": pt[0],
                "y": doc[page_no].rect.height - pt[1],
            })

        if not anchors:
            return None

        # 3) Assemble each reference from the text blocks of its anchor.
        read_blocks = _blocks_reader(doc)
        blocks_by_page: dict[int, list] = {}
        widths: dict[int, float] = {}
        for pno in sorted({a["page"] for a in anchors}):
            widths[pno] = doc[pno].rect.width
            try:
                blocks_by_page[pno] = list(read_blocks(doc[pno]))
            except Exception:
                blocks_by_page[pno] = []
        texts, columns = _slice_entry_texts(anchors, blocks_by_page, widths)
        references = {
            a["name"]: Reference(
                name=a["name"], page=a["page"], y=a["y"], text=texts[a["name"]],
                key=_key_from_name(a["name"]), col=columns[a["name"]], x=a["x"],
            )
            for a in anchors
        }

        # Merge split citation boxes and tag each with the year(s) it carries,
        # so an orphan (surname, year) can be paired to the exact link target.
        citations = _augment_citations(doc, citations)

        layer = LinkLayer(references=references, citations=citations)
        return layer or None
    finally:
        doc.close()
