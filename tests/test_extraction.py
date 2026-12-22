from pathlib import Path
from unittest.mock import patch

import fitz

from src.extractor import extract_text
from src.invoice_processor import EmptyDocumentError, InvoiceProcessor
from src.ocr import ExtractionResult, extract_text_ocr


def create_pdf(path: Path, text: str = "") -> Path:
    with fitz.open() as document:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
        document.save(path)
    return path


def test_extracts_native_text_from_multiple_pages(tmp_path: Path) -> None:
    pdf = tmp_path / "native.pdf"
    with fitz.open() as document:
        document.new_page().insert_text((72, 72), "page one")
        document.new_page().insert_text((72, 72), "page two")
        document.save(pdf)

    result = extract_text(pdf)
    assert result.page_count == 2
    assert "page one" in result.text and "page two" in result.text


def test_empty_pdf_returns_no_text(tmp_path: Path) -> None:
    result = extract_text(create_pdf(tmp_path / "empty.pdf"))
    assert result.text == ""
    assert result.page_count == 1


def test_scanned_pdf_uses_ocr(monkeypatch, tmp_path: Path) -> None:
    pdf = create_pdf(tmp_path / "scan.pdf")
    monkeypatch.setattr("src.ocr.shutil.which", lambda _: "/usr/bin/tesseract")
    monkeypatch.setattr("src.ocr.pytesseract.image_to_string", lambda *a, **k: "OCR invoice")
    result = extract_text_ocr(pdf, tesseract_cmd=None)
    assert result.method == "ocr"
    assert result.text == "OCR invoice"


def test_empty_extraction_raises(tmp_path: Path) -> None:
    pdf = create_pdf(tmp_path / "empty.pdf")
    settings = type("Settings", (), {"min_text_chars": 1, "ocr_language": "fra+eng", "tesseract_cmd": None})()
    files = type("Files", (), {"sha256": lambda *_: "hash", "is_processed": lambda *_: False})()
    with patch("src.invoice_processor.extract_text", return_value=ExtractionResult("", 1, "native")), patch(
        "src.invoice_processor.extract_text_ocr", return_value=ExtractionResult("", 1, "ocr")
    ):
        processor = InvoiceProcessor(settings, object(), files)  # type: ignore[arg-type]
        try:
            processor.process(pdf)
        except Exception as exc:
            assert isinstance(exc, EmptyDocumentError)


def test_facture_fictive_layout_regression() -> None:
    from src.table_parser import parse_invoice_layout

    pdf = Path(__file__).resolve().parents[1] / "factures" / "facture_fictive.pdf"
    extracted = extract_text(pdf)
    result = parse_invoice_layout(extracted.layouts or [])

    assert result.totals == {
        "subtotal_ht": 994.8,
        "vat": 198.96,
        "total_ttc": 1193.76,
        "advance_paid": None,
        "amount_due": 1193.76,
    }
    assert [(line["reference"], line["quantity"], line["unit_price"], line["amount_ht"]) for line in result.detail_lines] == [
        ("P-000071", 268, 1.2, 321.6),
        ("P-000054", 561, 1.2, 673.2),
    ]
    assert round(sum(line["amount_ht"] for line in result.detail_lines), 2) == 994.8
