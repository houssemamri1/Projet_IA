"""Native PDF extraction with PyMuPDF while retaining visual block order."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from typing import Any

import fitz

from .layout import Cell, PageLayout, build_rows


class PdfExtractionError(RuntimeError):
    """Raised when a PDF cannot be read reliably."""


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """Text and provenance collected from a PDF."""

    text: str
    page_count: int
    method: str
    pages: list[str] | None = None
    layouts: list[PageLayout] | None = None


def _ordered_page_text(page: fitz.Page) -> str:
    """Serialize text blocks without mixing left and right invoice columns."""
    blocks = sorted(page.get_text("blocks"), key=lambda block: (round(block[1], 1), block[0]))
    split_blocks: list[Any] = []
    header_columns = [block for block in blocks if 180 <= block[1] < 330]
    if len(header_columns) >= 4:
        handled = {id(block) for block in header_columns}
        midpoint = page.rect.width / 2
        left = sorted((block for block in header_columns if block[0] < midpoint), key=lambda block: (block[1], block[0]))
        right = sorted((block for block in header_columns if block[0] >= midpoint), key=lambda block: (block[1], block[0]))
        insertion = min(range(len(blocks)), key=lambda i: blocks[i][1] if blocks[i] in header_columns else float("inf"))
        split_blocks.extend(blocks[:insertion])
        split_blocks.extend(left)
        split_blocks.extend(right)
        split_blocks.extend(block for block in blocks[insertion:] if id(block) not in handled)
    else:
        split_blocks = blocks
    return "\n\n".join(str(block[4]).strip() for block in split_blocks if str(block[4]).strip())


def _page_layout(page: fitz.Page) -> PageLayout:
    boxes = [Cell(str(w[4]), w[0], w[1], w[2], w[3]) for w in page.get_text("words")]
    return PageLayout(build_rows(boxes), page.rect.width, page.rect.height)


def extract_text(pdf_path: Path) -> ExtractionResult:
    """Extract native text and word geometry from every page."""
    try:
        with fitz.open(pdf_path) as document:
            page_count = document.page_count
            pages = [_ordered_page_text(page) for page in document]
            layouts = [_page_layout(page) for page in document]
    except (fitz.FileDataError, RuntimeError, OSError) as exc:
        raise PdfExtractionError(f"Unable to open PDF '{pdf_path}': {exc}") from exc

    return ExtractionResult(
        text="\n\n".join(text for text in pages if text),
        page_count=page_count,
        method="native",
        pages=pages,
        layouts=layouts,
    )
