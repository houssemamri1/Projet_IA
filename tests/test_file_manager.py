import json
from pathlib import Path

import pytest

from src.file_manager import FileManager, OutputExistsError, invoice_key


def test_writes_json_once(tmp_path: Path) -> None:
    manager = FileManager(tmp_path, tmp_path)
    output = tmp_path / "invoice.json"
    manager.write_invoice(output, {"invoice": {"number": "A-1"}})
    assert json.loads(output.read_text(encoding="utf-8"))["invoice"]["number"] == "A-1"
    with pytest.raises(OutputExistsError):
        manager.write_invoice(output, {"invoice": {"number": "A-2"}})


def test_hash_tracking_and_duplicate_invoice(tmp_path: Path) -> None:
    invoices = tmp_path / "factures"
    output = tmp_path / "output"
    invoices.mkdir()
    output.mkdir()
    pdf = invoices / "a.pdf"
    pdf.write_bytes(b"pdf content")
    manager = FileManager(invoices, output)
    digest = manager.sha256(pdf)
    manager.mark_processed(digest, "a.json")
    assert manager.is_processed(digest)

    manager.write_invoice(
        output / "a.json", {"invoice": {"number": "A-1"}, "supplier": {"name": "ACME"}}
    )
    assert manager.is_duplicate_invoice("A-1", "ACME")
    assert invoice_key({"invoice": {"number": " A-1 "}, "supplier": {"name": "Acme"}}) == (
        "a1",
        "acme",
    )


def test_existing_output_hash_prevents_reprocessing(tmp_path: Path) -> None:
    invoices = tmp_path / "factures"
    output = tmp_path / "output"
    invoices.mkdir()
    output.mkdir()
    pdf = invoices / "a.pdf"
    pdf.write_bytes(b"pdf content")
    manager = FileManager(invoices, output)
    digest = manager.sha256(pdf)
    manager.write_invoice(output / "a.json", {"source": {"sha256": digest}})
    assert manager.is_processed(digest)

