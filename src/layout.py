"""Geometry-first page layout: positioned words become rows of cells.

Nothing here is vendor specific. Every extractor (native PDF, PaddleOCR) only has
to supply positioned text boxes; the table and totals logic works on this model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True, slots=True)
class Cell:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass(frozen=True, slots=True)
class Row:
    cells: tuple[Cell, ...]

    @property
    def y0(self) -> float:
        return min(cell.y0 for cell in self.cells)

    @property
    def y1(self) -> float:
        return max(cell.y1 for cell in self.cells)

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def text(self) -> str:
        return " | ".join(cell.text for cell in self.cells)


@dataclass(frozen=True, slots=True)
class PageLayout:
    rows: tuple[Row, ...]
    width: float
    height: float


def build_rows(boxes: Iterable[Cell], *, min_gap: float = 7.0) -> tuple[Row, ...]:
    """Cluster positioned boxes into visual rows, then merge near boxes into cells."""
    ordered = sorted((box for box in boxes if box.text.strip()), key=lambda box: (box.yc, box.x0))
    clusters: list[list[Cell]] = []
    bounds: list[tuple[float, float]] = []
    for box in ordered:
        if bounds:
            top, bottom = bounds[-1]
            overlap = min(bottom, box.y1) - max(top, box.y0)
            if overlap >= 0.5 * min(bottom - top, box.height):
                clusters[-1].append(box)
                bounds[-1] = (min(top, box.y0), max(bottom, box.y1))
                continue
        clusters.append([box])
        bounds.append((box.y0, box.y1))

    rows: list[Row] = []
    for cluster in clusters:
        cluster.sort(key=lambda box: box.x0)
        gap = max(min_gap, 0.75 * max(box.height for box in cluster))
        merged: list[Cell] = [cluster[0]]
        for box in cluster[1:]:
            previous = merged[-1]
            if box.x0 - previous.x1 <= gap:
                merged[-1] = Cell(
                    f"{previous.text} {box.text}",
                    previous.x0,
                    min(previous.y0, box.y0),
                    max(previous.x1, box.x1),
                    max(previous.y1, box.y1),
                )
            else:
                merged.append(box)
        rows.append(Row(tuple(merged)))
    return tuple(rows)


_CURRENCY_WORDS = re.compile(r"(?:EUR|USD|GBP|CHF)", re.I)
_SYMBOLS = re.compile(r"[^\w\s.,+\-()]")


def parse_number(text: str) -> float | None:
    """Parse European or English formatted amounts; None when the text is not a number."""
    cleaned = _SYMBOLS.sub("", _CURRENCY_WORDS.sub("", text)).replace("\u00a0", "").replace(" ", "").strip()
    cleaned = cleaned.strip("()")
    if not re.fullmatch(r"[-+]?\d[\d.,]*", cleaned):
        return None
    sign = -1.0 if cleaned.startswith("-") else 1.0
    digits = cleaned.lstrip("+-")
    has_comma, has_dot = "," in digits, "." in digits
    if has_comma and has_dot:
        decimal = "," if digits.rfind(",") > digits.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        digits = digits.replace(thousands, "").replace(decimal, ".")
    elif has_comma:
        digits = digits.replace(",", ".") if digits.count(",") == 1 else digits.replace(",", "")
    elif has_dot and digits.count(".") > 1:
        digits = digits.replace(".", "")
    try:
        return sign * float(digits)
    except ValueError:
        return None


_QUANTITY = re.compile(r"([-+]?\d+(?:[.,]\d+)?)\s*([A-Za-zéèÉ.²³/]{1,8})?")


def parse_quantity(text: str) -> float | None:
    """A quantity may carry a unit (4 h, 2 jours); the numeric part is returned."""
    plain = parse_number(text)
    if plain is not None:
        return plain
    match = _QUANTITY.fullmatch(text.strip())
    return parse_number(match.group(1)) if match else None
