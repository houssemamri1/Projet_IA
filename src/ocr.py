"""OCR fallbacks for image-only PDF pages."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

import fitz
import numpy as np
import pytesseract
from PIL import Image

from .extractor import ExtractionResult, PdfExtractionError

LOGGER = logging.getLogger(__name__)


class OcrError(RuntimeError):
    """Raised when OCR is unavailable or cannot process a PDF."""


def _ordered_paddle_lines(result: Any) -> str:
    """Normalize PaddleOCR old/new result formats and retain reading order."""
    detected: list[tuple[float, float, str]] = []
    if not result:
        return ""

    for page_result in result:
        # PaddleOCR 3.x exposes OCRResult mappings with rec_texts/rec_boxes.
        if isinstance(page_result, dict):
            texts = page_result.get("rec_texts", []) or page_result.get("rec_text", [])
            boxes = page_result.get("rec_boxes", []) or page_result.get("dt_polys", [])
            for index, text in enumerate(texts):
                box = boxes[index] if index < len(boxes) else [[0, 0]] * 4
                points = list(box) if len(box) else [[0, 0]]
                xs = [float(point[0]) for point in points]
                ys = [float(point[1]) for point in points]
                detected.append((min(ys), min(xs), str(text).strip()))
            continue

        # PaddleOCR 2.x returns [[(box, (text, confidence)), ...]].
        for line in page_result or []:
            if len(line) < 2 or not isinstance(line[1], (list, tuple)):
                continue
            points, text_info = line[0], line[1]
            text = str(text_info[0]).strip()
            xs = [float(point[0]) for point in points]
            ys = [float(point[1]) for point in points]
            detected.append((min(ys), min(xs), text))

    detected.sort(key=lambda item: (round(item[0] / 12), item[1]))
    return "\n".join(text for _, _, text in detected if text)


def extract_text_paddleocr(
    pdf_path: Path,
    *,
    language: str = "fr",
    dpi: int = 300,
) -> ExtractionResult:
    """Render pages and recognize spatially ordered text with PaddleOCR."""
    try:
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise OcrError("PaddleOCR is unavailable. Install paddleocr and paddlepaddle.") from exc

    paddle_language = {"fra": "fr", "fre": "fr", "eng": "en", "fra+eng": "fr"}.get(language, language)
    try:
        engine = PaddleOCR(lang=paddle_language, show_log=False, enable_mkldnn=False)
        texts: list[str] = []
        with fitz.open(pdf_path) as document:
            page_count = document.page_count
            for page in document:
                pixmap = page.get_pixmap(dpi=dpi, alpha=False)
                image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                result = engine.ocr(np.asarray(image), cls=True)
                texts.append(_ordered_paddle_lines(result).strip())
    except (fitz.FileDataError, RuntimeError, OSError, TypeError, ValueError, AssertionError) as exc:
        raise OcrError(f"PaddleOCR failed for '{pdf_path}': {exc}") from exc

    return ExtractionResult(
        text="\n\n".join(text for text in texts if text),
        page_count=page_count,
        method="paddleocr",
        pages=texts,
    )


def extract_text_ocr(
    pdf_path: Path,
    *,
    language: str = "fra+eng",
    tesseract_cmd: str | None = None,
    dpi: int = 300,
) -> ExtractionResult:
    """Render each PDF page and recognize text with Tesseract."""
    executable = tesseract_cmd or shutil.which("tesseract")
    if not executable:
        raise OcrError("Tesseract was not found. Install it or set TESSERACT_CMD.")
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    texts: list[str] = []
    try:
        with fitz.open(pdf_path) as document:
            page_count = document.page_count
            for page in document:
                pixmap = page.get_pixmap(dpi=dpi, alpha=False)
                image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                texts.append(pytesseract.image_to_string(image, lang=language).strip())
    except (fitz.FileDataError, RuntimeError, OSError) as exc:
        raise PdfExtractionError(f"Unable to render PDF '{pdf_path}': {exc}") from exc
    except (pytesseract.TesseractError, pytesseract.TesseractNotFoundError) as exc:
        raise OcrError(f"Tesseract failed for '{pdf_path}': {exc}") from exc

    return ExtractionResult(
        text="\n\n".join(text for text in texts if text),
        page_count=page_count,
        method="ocr",
        pages=texts,
    )
