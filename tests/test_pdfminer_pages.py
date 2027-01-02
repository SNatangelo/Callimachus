# SPDX-License-Identifier: AGPL-3.0-only
"""pdfminer's box grouping is skipped only on pages with too many boxes."""
from __future__ import annotations

import pytest

pytest.importorskip("pdfminer")
pymupdf = pytest.importorskip("pymupdf")

from pdfminer import high_level  # noqa: E402
from pdfminer.layout import LTLayoutContainer, LTTextBox  # noqa: E402

from core.fetch.extraction import pdf, pdf_extent, pdfminer_pages  # noqa: E402


def _write(path, boxes: int) -> None:
    """One page of separate labels, drawn column by column from the right, so
    that the drawing order differs from the order pdfminer's grouping gives."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)
    for n in range(boxes):
        column, row = divmod(n, 30)
        page.insert_text((540 - column * 45, 40 + row * 24), f"w{n}", fontsize=6)
    doc.save(path)


def _boxes(pages):
    return [[e.get_text() for e in page if isinstance(e, LTTextBox)] for page in pages]


@pytest.fixture
def grouped(monkeypatch):
    """The box counts of the pages pdfminer's grouping was run on."""
    calls = []
    original = LTLayoutContainer.group_textboxes

    def spy(self, laparams, boxes):
        calls.append(len(boxes))
        return original(self, laparams, boxes)

    monkeypatch.setattr(LTLayoutContainer, "group_textboxes", spy)
    return calls


def test_a_normal_page_keeps_pdfminers_order(tmp_path, grouped):
    path = str(tmp_path / "normal.pdf")
    _write(path, 90)
    assert _boxes(pdfminer_pages.extract_pages(path)) == _boxes(high_level.extract_pages(path))
    assert pdfminer_pages.extract_text(path) == high_level.extract_text(path)
    assert grouped == [90, 90, 90, 90]
    # The order compared above is the grouping's work, not the drawing order.
    assert _boxes(pdfminer_pages.extract_pages(path))[0] != [f"w{n}\n" for n in range(90)]


def test_a_page_with_too_many_boxes_is_not_grouped(tmp_path, grouped):
    path = str(tmp_path / "dense.pdf")
    count = pdfminer_pages.MAX_GROUPED_BOXES + 1
    _write(path, count)
    text = pdf._pdfminer_extract(path)
    counted = pdf_extent._pdfminer_page_counts(path)
    assert grouped == []
    assert sorted(text.split()) == sorted(f"w{n}" for n in range(count))
    assert len(counted.pages) == 1 and counted.pages[0].letters == count
    # The boxes keep the order pdfminer built them in: the drawing order.
    assert _boxes(pdfminer_pages.extract_pages(path))[0] == [f"w{n}\n" for n in range(count)]
