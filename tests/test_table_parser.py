from decimal import Decimal
from pathlib import Path

import fitz

from src.ai_assist import verify_lines
from src.extractor import extract_text
from src.table_parser import parse_invoice_layout

SIZE = 10


def make_pdf(path: Path, texts: list[tuple[str, float, float, bool]]) -> Path:
    """Draw (text, x, y, right_aligned) items on a single page."""
    with fitz.open() as document:
        page = document.new_page()
        for text, x, y, right in texts:
            width = fitz.get_text_length(text, fontname="helv", fontsize=SIZE)
            page.insert_text((x - width if right else x, y), text, fontsize=SIZE, fontname="helv")
        document.save(path)
    return path


def parse(path: Path):
    return parse_invoice_layout(extract_text(path).layouts or [])


def test_quantity_first_with_vat_column_and_two_rates(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "a.pdf", [
        ("Qté", 50, 200, False), ("Désignation", 100, 200, False), ("PU HT", 380, 200, True),
        ("TVA", 440, 200, True), ("Montant HT", 540, 200, True),
        ("2", 50, 220, False), ("Conseil stratégique", 100, 220, False), ("150,00", 380, 220, True),
        ("20 %", 440, 220, True), ("300,00", 540, 220, True),
        ("1", 50, 235, False), ("Licence logicielle", 100, 235, False), ("1 000,00", 380, 235, True),
        ("20 %", 440, 235, True), ("1 000,00", 540, 235, True),
        ("10", 50, 250, False), ("Livre technique", 100, 250, False), ("20,00", 380, 250, True),
        ("5,5 %", 440, 250, True), ("200,00", 540, 250, True),
        ("Total HT", 380, 300, False), ("1 500,00 €", 540, 300, True),
        ("Total TVA", 380, 315, False), ("271,00 €", 540, 315, True),
        ("Total TTC", 380, 330, False), ("1 771,00 €", 540, 330, True),
    ])
    result = parse(pdf)

    assert [(line["designation"], line["quantity"], line["unit_price"], line["amount_ht"], line["vat_rate"])
            for line in result.detail_lines] == [
        ("Conseil stratégique", 2, 150, 300, 20),
        ("Licence logicielle", 1, 1000, 1000, 20),
        ("Livre technique", 10, 20, 200, 5.5),
    ]
    assert result.totals["subtotal_ht"] == 1500.0
    assert result.totals["vat"] == 271.0
    assert result.totals["total_ttc"] == 1771.0


def test_english_invoice(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "b.pdf", [
        ("Description", 50, 200, False), ("Qty", 330, 200, True), ("Unit price", 440, 200, True),
        ("Amount", 540, 200, True),
        ("Website design", 50, 220, False), ("1", 330, 220, True), ("300.00", 440, 220, True), ("300.00", 540, 220, True),
        ("Hosting", 50, 235, False), ("2", 330, 235, True), ("100.00", 440, 235, True), ("200.00", 540, 235, True),
        ("Subtotal", 400, 290, False), ("500.00", 540, 290, True),
        ("VAT (20%)", 400, 305, False), ("100.00", 540, 305, True),
        ("Total", 400, 320, False), ("600.00", 540, 320, True),
    ])
    result = parse(pdf)

    assert [(line["designation"], line["amount_ht"]) for line in result.detail_lines] == [
        ("Website design", 300), ("Hosting", 200),
    ]
    assert result.totals["subtotal_ht"] == 500.0
    assert result.totals["vat"] == 100.0
    assert result.totals["total_ttc"] == 600.0
    assert result.vat_rate == 20.0


def test_wrapped_description_and_group_subtotals(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "c.pdf", [
        ("Désignation", 50, 200, False), ("Quantité", 330, 200, True), ("Prix unitaire", 440, 200, True),
        ("Total H.T.", 540, 200, True),
        ("Prestation au libellé long", 50, 220, False), ("2", 330, 220, True), ("10,00", 440, 220, True),
        ("20,00", 540, 220, True),
        ("suite du libellé", 50, 231, False),
        ("Option", 50, 250, False), ("1", 330, 250, True), ("5,00", 440, 250, True), ("5,00", 540, 250, True),
        ("Sous-total ZONE A - A1 - 01/01/2025 - Pack", 50, 265, False), ("25,00", 540, 265, True),
        ("Abonnement", 50, 285, False), ("1", 330, 285, True), ("15,00", 440, 285, True), ("15,00", 540, 285, True),
        ("Sous-total ZONE B - B2 - 02/02/2025 - Pack", 50, 300, False), ("15,00", 540, 300, True),
        ("Total H.T.", 400, 340, False), ("40,00", 540, 340, True),
        ("Total T.V.A.", 400, 355, False), ("8,00", 540, 355, True),
        ("Total T.T.C.", 400, 370, False), ("48,00", 540, 370, True),
    ])
    result = parse(pdf)

    assert result.detail_lines[0]["designation"] == "Prestation au libellé long suite du libellé"
    assert [group["agency_name"] for group in result.groups] == ["ZONE A", "ZONE B"]
    assert [group["agency_code"] for group in result.groups] == ["A1", "B2"]
    assert result.groups[0]["contract_date"] == "2025-01-01"
    assert [group["subtotal_ht"] for group in result.groups] == [25.0, 15.0]
    assert result.warnings == []
    assert result.totals["total_ttc"] == 48.0


def test_inline_line_items_are_parsed_without_a_table(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "d.pdf", [
        ("Formation locale - Quantité 2 - Prix unitaire HT 500.00 - TVA 20% - Total HT 1000.00", 50, 200, False),
        ("Total HT : 1000.00 EUR", 350, 300, False),
        ("Montant TVA : 200.00 EUR", 350, 315, False),
        ("Total TTC : 1200.00 EUR", 350, 330, False),
    ])
    result = parse(pdf)

    assert [(line["designation"], line["quantity"], line["unit_price"], line["amount_ht"], line["vat_rate"])
            for line in result.detail_lines] == [("Formation locale", 2, 500, 1000, 20)]
    assert (result.totals["subtotal_ht"], result.totals["vat"], result.totals["total_ttc"]) == (1000.0, 200.0, 1200.0)


def test_ai_proposals_are_verified_before_use() -> None:
    printed = "Formation locale 2 500.00 1000.00"
    kept = verify_lines(
        [
            {"description": "Formation", "quantity": 2, "unit_price": 500, "amount_ht": 1000},
            {"description": "Incoherente", "quantity": 2, "unit_price": 500, "amount_ht": 999},
            {"description": "Inventee", "amount_ht": 648},
            {"description": "Total HT", "amount_ht": 1000},
            {"description": None, "amount_ht": 5},
        ],
        source_text=printed,
    )

    assert [line["description"] for line in kept] == ["Formation"]
    assert kept[0]["amount_ht"] == Decimal("1000")
