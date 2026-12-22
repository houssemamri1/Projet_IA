"""Single-invoice orchestration: native text first (keeps layout), OCR fallback, local AI always consulted.

The output schema is generic and applies to any invoice layout. Lines and totals come
from the positioned layout (table headers, column geometry, arithmetic checks); the
local model is always consulted alongside the rules, and its line items are accepted
only when their printed numbers are consistent.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .ai_assist import extract_lines_with_ai, page_text, verify_lines
from .config import Settings
from .extractor import extract_text
from .file_manager import FileManager
from .ocr import extract_text_ocr, extract_text_paddleocr, OcrError
from .ollama_client import OllamaClient, OllamaClientError
from .prompts import SYSTEM_PROMPT, build_invoice_prompt
from .table_parser import parse_invoice_layout
from .validator import InvoiceDocument, account_controls, parse_decimal, text_or_null, validate_document

LOGGER = logging.getLogger(__name__)


class EmptyDocumentError(ValueError):
    """Neither native extraction nor OCR produced usable text."""


@dataclass(frozen=True, slots=True)
class ProcessingResult:
    status: str
    source: Path
    output: Path | None = None
    message: str = ""


class InvoiceProcessor:
    """Process one PDF while keeping each stage independently replaceable."""

    def __init__(
        self,
        settings: Settings,
        client: OllamaClient,
        files: FileManager,
    ) -> None:
        self.settings = settings
        self.client = client
        self.files = files

    def process(self, pdf_path: Path) -> ProcessingResult:
        file_hash = self.files.sha256(pdf_path)
        if self.files.is_processed(file_hash):
            return ProcessingResult("skipped", pdf_path, message="already processed (content hash)")

        native = extract_text(pdf_path)
        if len(native.text.strip()) >= self.settings.min_text_chars:
            extracted = native
        else:
            LOGGER.info("Native text is insufficient for %s; running OCR", pdf_path.name)
            try:
                extracted = extract_text_paddleocr(pdf_path, language=self.settings.ocr_language)
            except OcrError as exc:
                LOGGER.warning("PaddleOCR unavailable; falling back to Tesseract: %s", exc)
                extracted = extract_text_ocr(
                    pdf_path,
                    language=self.settings.ocr_language,
                    tesseract_cmd=self.settings.tesseract_cmd,
                )
        if len(extracted.text.strip()) < self.settings.min_text_chars:
            raise EmptyDocumentError(f"No exploitable text found in '{pdf_path.name}'")

        pages = extracted.pages or [extracted.text]
        layouts = extracted.layouts or []
        deterministic = extract_generic_facts(pages)
        layout = parse_invoice_layout(layouts) if layouts else None

        model_flat = self._model_facts(pdf_path, pages, deterministic)
        merged_meta = merge_direct_facts(model_flat, deterministic)
        document = validate_document(merged_meta)

        try:
            tolerance = Decimal(self.settings.decimal_tolerance)
        except InvalidOperation as exc:
            raise ValueError("DECIMAL_TOLERANCE must be a valid decimal") from exc

        lines_method = "layout"
        if layout and layout.groups:
            groups, detail_lines = layout.groups, layout.detail_lines
        else:
            groups, detail_lines = deterministic["groups"], deterministic["detail_lines"]
            lines_method = "text"
        if not groups and layouts:
            proposals = extract_lines_with_ai(self.client, layouts)
            printed = "\n".join(page_text(page_layout) for page_layout in layouts)
            groups, detail_lines = fallback_lines_from_model(verify_lines(proposals, source_text=printed, tolerance=tolerance))
            lines_method = "ai"
        if not groups:
            reliable_lines = verify_lines(model_flat.get("lines", []), source_text="\n".join(pages), tolerance=tolerance)
            groups, detail_lines = fallback_lines_from_model(reliable_lines)
            lines_method = "model"
        if not groups:
            lines_method = "none"

        layout_totals = layout.totals if layout else {}
        direct_totals = {
            key: layout_totals.get(key) if layout_totals.get(key) is not None else deterministic["totals"].get(key)
            for key in ("subtotal_ht", "vat", "total_ttc", "advance_paid", "amount_due")
        }
        vat_rates = compute_vat_rates(detail_lines)
        totals = merge_totals(document.totals, direct_totals, detail_lines, vat_rates)
        payment = merge_payment(document.payment, deterministic["payment"])

        control_document = validate_document({
            "invoice": merged_meta.get("invoice", {}),
            "supplier": merged_meta.get("supplier", {}),
            "customer": merged_meta.get("customer", {}),
            "totals": totals,
            "payment": payment,
        })
        warnings = [*(layout.warnings if layout else []), *account_controls(control_document, detail_lines, tolerance=tolerance)]
        if self.files.is_duplicate_invoice(control_document.invoice.number, control_document.supplier.name):
            warnings = list(
                dict.fromkeys([*warnings, "Potential duplicate invoice: same invoice number and supplier already exist"])
            )

        output_path = self.files.output_path_for(pdf_path)
        payload = build_output(
            pdf_path=pdf_path,
            file_hash=file_hash,
            extraction_method=extracted.method,
            page_count=extracted.page_count,
            profile=deterministic["profile"],
            document=document,
            groups=groups,
            detail_lines=detail_lines,
            totals=totals,
            payment=payment,
            warnings=warnings,
            model=self.settings.ollama_model,
            lines_method=lines_method,
        )
        self.files.write_invoice(output_path, payload)
        self.files.mark_processed(file_hash, output_path.name)
        return ProcessingResult("processed", pdf_path, output_path)

    def _model_facts(self, pdf_path: Path, pages: list[str], deterministic: dict[str, Any]) -> dict[str, Any]:
        """Always consult the local model, regardless of what the rules already found."""
        LOGGER.info("Consulting %s for %s", self.settings.ollama_model, pdf_path.name)
        payloads: list[dict[str, Any]] = []
        for number in dict.fromkeys((0, len(pages) - 1)):
            if not pages[number].strip():
                continue
            prompt = build_invoice_prompt(
                pages[number],
                filename=f"{pdf_path.name} (page {number + 1}/{len(pages)})",
                max_chars=self.settings.max_prompt_chars,
            )
            try:
                payloads.append(self.client.extract_invoice(prompt, system=SYSTEM_PROMPT))
            except OllamaClientError as exc:
                LOGGER.warning("Model consultation failed for %s page %s: %s", pdf_path.name, number + 1, exc)
        return merge_model_payloads(payloads)


def _first(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.I | re.M)
    return " ".join(match.group(1).split()) if match else None


def _iso_date(value: str | None) -> str | None:
    if not value:
        return None
    match = re.fullmatch(r"(\d{2})[-/.](\d{2})[-/.](\d{4})", value.strip())
    if match:
        day, month, year = match.groups()
        return f"{year}-{month}-{day}"
    return None


def _decimal_number(value: str) -> float:
    normalized = value.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    normalized = normalized.replace("€", "").replace("?", "").replace("h", "")
    return float(normalized)


def _compact_number(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return re.sub(r"\s+", "", str(value))


def _to_number(value: Decimal | None) -> float | int | None:
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def _sum_or_none(values: list[float | int | None]) -> float | None:
    usable = [value for value in values if value is not None]
    return round(sum(usable), 2) if usable else None


def _text_blocks(page_text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in page_text.splitlines():
        if line.strip():
            current.append(line.strip())
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _letterhead_blocks(first_page: str) -> tuple[list[str], list[str]]:
    blocks = _text_blocks(first_page)
    address_blocks = [
        block for block in blocks
        if any(re.search(r"\b\d{5}\s+[^\d]+", line) for line in block)
        and not any(re.search(r"IBAN|Banque|Bank details|Account holder|Code Guichet|Domiciliation", line, re.I) for line in block)
        and not any("Service Abonnement" in line for line in block)
    ]
    if len(address_blocks) >= 3:
        return address_blocks[0], address_blocks[-1]
    if len(address_blocks) >= 2:
        return address_blocks[0], address_blocks[1]
    if not blocks:
        return [], []
    return blocks[0], blocks[1] if len(blocks) > 1 else []


def _parse_party_block(lines: list[str]) -> dict[str, str | None]:
    if not lines:
        return {"name": None, "address": None, "postal_code": None, "city": None, "phone": None, "siret": None, "vat_number": None}
    address_lines = [line for line in lines[1:] if not re.match(r"T[ée]l\.?\s*:", line, re.I)]
    address_lines = [
        line for line in address_lines
        if not re.search(r"Email\s*:|SIRET\s*:|(?:N[°o]\s*)?TVA\s*:|\bRCS\s*:?", line, re.I)
        and not re.search(r"(?:SAS|SARL|SA|EURL|SASU)\s+au\s+capital", line, re.I)
    ]
    postal_code = city = None
    for line in address_lines:
        match = re.match(r"(\d{5})\s+(.+)", line)
        if match:
            postal_code, city = match.group(1), match.group(2).strip()
            break
    block_text = "\n".join(lines)
    return {
        "name": text_or_null(lines[0]),
        "address": text_or_null(", ".join(address_lines)),
        "postal_code": postal_code,
        "city": city,
        "phone": _first(r"T[ée]l\.?\s*:?\s*([+\d][+\d().\s]{7,})", block_text),
        "siret": _compact_number(_first(r"SIRET\s*:?\s*([\d\s]{14,25})", block_text)),
        "vat_number": _compact_number(_first(r"(?:N[°o]\s*)?TVA(?:\s+Intracommunautaire)?\s*:?\s*([A-Z]{2}[\d\s]{10,})", block_text)),
    }


def _extract_supplier_party(page_text: str) -> dict[str, str | None]:
    cutoff = re.search(r"Adresse\s+de\s+livraison|D[ée]signation\s{2,}|R[ée]f[ée]rence\s{2,}", page_text, re.I)
    header = page_text[:cutoff.start()] if cutoff else page_text[:3000]
    lines = [line.strip() for line in header.splitlines() if line.strip()]
    postal_index = next((i for i, line in enumerate(lines) if re.search(r"\b\d{5}\s+[^\d]{2,}", line)), None)
    if postal_index is None:
        return {"name": None, "address": None, "postal_code": None, "city": None}
    candidates = [line for line in lines[:postal_index] if not re.search(
        r"facture|\bdate\b|compte\s+client|\b\d{2}[-/.]\d{2}[-/.]\d{4}\b|^\d+$", line, re.I
    ) and not re.fullmatch(r"[\d\s,.\-]+", line)]
    return {
        "name": text_or_null(candidates[-1] if candidates else None),
        "address": text_or_null(", ".join(lines[max(0, postal_index - 1):postal_index + 1])),
        "postal_code": None,
        "city": None,
    }


def _extract_customer_party(page_text: str) -> dict[str, str | None]:
    marker = re.search(r"Adresse\s+de\s+livraison\s+Adresse\s+de\s+facturation", page_text, re.I)
    if not marker:
        return {"name": None, "address": None, "postal_code": None, "city": None}
    right: list[str] = []
    for raw in page_text[marker.end():].splitlines():
        if re.match(r"\s*D[ée]lai\s+de\s+r[èe]glement", raw, re.I):
            break
        if not raw.strip():
            if right:
                break
            continue
        right.append(re.split(r"\s{4,}", raw.strip())[-1].strip())
    clean = [line for line in right if line and not re.match(r"RCS\s*:", line, re.I)]
    postal_index = next((i for i, line in enumerate(clean) if re.match(r"\d{5}\s+", line)), None)
    postal_match = re.match(r"(\d{5})\s+(.+)", clean[postal_index]) if postal_index is not None else None
    return {
        "name": " ".join(clean[:2]) if len(clean) >= 2 else (clean[0] if clean else None),
        "address": text_or_null(", ".join(clean)),
        "postal_code": postal_match.group(1) if postal_match else None,
        "city": postal_match.group(2).strip() if postal_match else None,
    }


def _labelled_amount(text: str, labels: str) -> float | None:
    match = re.search(rf"(?:{labels})[^\n\d]{{0,30}}(?:\n\s*)?(?:EUR\s*)?([\d\s]+[,.]\d{{2}})", text, re.I)
    return _decimal_number(match.group(1)) if match else None


def _extract_standard_totals(text: str) -> dict[str, float | None]:
    return {
        "subtotal_ht": _labelled_amount(text, r"Total\s+H[.]?T[.]?|Sous-total\s+H[.]?T[.]?"),
        "vat": _labelled_amount(text, r"(?:Total\s+)?T[.]?V[.]?A[.]?(?:\s*\(?\d{1,2}(?:[,.]\d+)?\s*%\)?)?"),
        "total_ttc": _labelled_amount(text, r"Total\s+T[.]?T[.]?C[.]?"),
        "advance_paid": _labelled_amount(text, r"Acompte\s+vers[ée]"),
        "amount_due": _labelled_amount(text, r"Net\s+[àa]\s+payer|Total\s+[àa]\s+payer|Montant\s+d[uû]"),
    }


def _extract_bank_details(text: str) -> dict[str, str | None]:
    return {
        "iban": _compact_number(_first(r"IBAN[^:]*:\s*([A-Z]{2}[A-Z0-9 ]{14,40})", text)),
        "bic": _first(r"BIC[^:]*:\s*([A-Z0-9]{8,11})", text),
        "bank": _first(r"Domiciliation[^\n]*\n[^\n]*?\s{2,}([A-ZÀ-Ü][A-ZÀ-Ü0-9 '&-]{5,})\s*$", text),
        "mandate": None,
        "method": None,
    }


def _parse_visual_party(lines: list[str]) -> dict[str, str | None]:
    empty = {"name": None, "address": None, "postal_code": None, "city": None, "phone": None, "siret": None, "vat_number": None}
    if not lines:
        return empty
    identifier = re.compile(r"T[ée]l\.?\s*:|Email|@|SIRET|(?:N[°o]\s*)?TVA\b|\bRCS\b|\bcapital\b|IBAN", re.I)
    address_lines = [line for line in lines[1:] if not identifier.search(line)]
    postal_code = city = None
    for line in address_lines:
        match = re.search(r"\b(\d{5})\s+([^\d,]+)$", line)
        if match:
            postal_code, city = match.group(1), match.group(2).strip()
            break
    block_text = "\n".join(lines)
    return {
        "name": text_or_null(lines[0]),
        "address": text_or_null(", ".join(address_lines)),
        "postal_code": postal_code,
        "city": text_or_null(city),
        "phone": _first(r"T[ée]l\.?\s*:?\s*([+\d][+\d().\s]{7,})", block_text),
        "siret": _compact_number(_first(r"SIRET\s*:?\s*([\d\s]{14,25})", block_text)),
        "vat_number": _compact_number(_first(r"(?:N[°o]\s*)?TVA(?:\s+Intracommunautaire)?\s*:?\s*([A-Z]{2}[\d\s]{10,})", block_text)),
    }


_SUPPLIER_HEADING = r"^[ \t]*(?:fournisseur|[ée]metteur|vendeur|exp[ée]diteur|seller|supplier|from)[ \t]*:?[ \t]*$"
_CUSTOMER_HEADING = (
    r"^[ \t]*(?:client|factur[ée][ \t]+[àa]|destinataire|acheteur|bill(?:ed)?[ \t]+to|buyer|customer|sold[ \t]+to)[ \t]*:?[ \t]*$"
)
_SECTION_END = r"^[ \t]*(?:d[ée]signation|lignes?|d[ée]tails?|prestations?|articles?|description|items?|totaux|r[ée]f[ée]rence)\b"


def _party_section(page_text: str, start_label: str, end_label: str | None) -> list[str]:
    start = re.search(start_label, page_text, re.I | re.M)
    if not start:
        return []
    remainder = page_text[start.end():]
    if end_label:
        end = re.search(end_label, remainder, re.I | re.M)
        if end:
            remainder = remainder[:end.start()]
    return [line.strip() for line in remainder.splitlines() if line.strip()]


def _parse_standard_rows(pages: list[str], vat_rate: float | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    row_re = re.compile(
        r"^\s*(?:(\S{2,30})\s+)?(.+?)\s{2,}([\d\s]+[,.]\d{2})\s{2,}"
        r"([\d\s]+[,.]\d{2,4})\s{2,}([\d\s]+[,.]\d{2})\s*$"
    )
    items: list[dict[str, Any]] = []
    for page in pages:
        for raw in page.splitlines():
            match = row_re.match(raw)
            if not match:
                continue
            reference, designation, quantity_text, unit_text, amount_text = match.groups()
            label = " ".join(part.strip() for part in (reference, designation) if part and part.strip())
            if re.search(r"total\s+(?:ht|tva|ttc)|acompte|net\s+[àa]\s+payer", label, re.I):
                continue
            quantity = _decimal_number(quantity_text)
            amount_ht = _decimal_number(amount_text)
            vat_amount = round(amount_ht * vat_rate / 100, 2) if vat_rate is not None else None
            items.append({
                "item_number": len(items) + 1,
                "designation": label,
                "quantity": int(quantity) if quantity.is_integer() else quantity,
                "unit_price": _decimal_number(unit_text),
                "amount_ht": amount_ht,
                "vat_rate": vat_rate,
                "vat_amount": vat_amount,
                "amount_ttc": round(amount_ht + vat_amount, 2) if vat_amount is not None else None,
            })
    if not items:
        return [], []
    details = [{
        "line_number": index,
        "group_number": 1,
        "agency_code": None,
        "agency_name": None,
        "contract_date": None,
        "pricing_mode": None,
        **{key: value for key, value in item.items() if key != "item_number"},
    } for index, item in enumerate(items, start=1)]
    subtotal = _sum_or_none([item["amount_ht"] for item in items])
    return [{
        "description": "Lignes de facture",
        "agency_code": None,
        "agency_name": None,
        "contract_date": None,
        "pricing_mode": None,
        "subtotal_ht": subtotal,
        "amount_ht": subtotal,
        "vat_rate": vat_rate,
        "items": items,
        "item_count": len(items),
    }], details


def extract_generic_facts(pages: list[str]) -> dict[str, Any]:
    """Extract facts using vendor-neutral labels, tables and fallback heuristics."""
    text = "\n".join(pages)
    first = pages[0] if pages else ""
    last = pages[-1] if pages else ""

    invoice_match = re.search(r"Facture\s*n[°ºo]?\s*:?\s*([A-Z0-9][A-Z0-9./_-]*)", first, re.I)
    invoice_number = invoice_match.group(1) if invoice_match else None
    if not invoice_number:
        visual_number = _first(r"N[°º]\s*([A-Z0-9][A-Z0-9./_-]+)", first)
        invoice_number = visual_number
    date_after_invoice = _first(r"Facture[^\n]*du\s+(\d{2}[-/.]\d{2}[-/.]\d{4})", first)
    labelled_date = _first(r"(?:Date|Date\s+de\s+facture|DATE\s+D['’][ÉE]MISSION)\s*:?\s*\n?\s*(\d{2}[-/.]\d{2}[-/.]\d{4})", first)
    nearby_date = _first(r"\n\s*(\d{2}-\d{2}-\d{4})\s+\d+", first)
    invoice_date = _iso_date(date_after_invoice or labelled_date or nearby_date)

    period_match = re.search(r"(\d{2}-\d{2}-\d{4})\s+-\s+(\d{2}-\d{2}-\d{4})", text)
    if not period_match:
        period_match = re.search(r"p[ée]riode\s+du\s+(\d{2}/\d{2}/\d{4})\s+au\s+(\d{2}/\d{2}/\d{4})", text, re.I)
    period = {
        "from": _iso_date(period_match.group(1)) if period_match else None,
        "to": _iso_date(period_match.group(2)) if period_match else None,
    }
    due_value = _first(r"Date\s+d['’][ée]ch[ée]ance[^\n]*\n[^\n]*?(\d{2}[-/.]\d{2}[-/.]\d{4})", text)
    if not due_value:
        due_value = _first(r"[ÉE]ch[ée]ance\s*:?\s*\n?\s*(\d{2}[-/.]\d{2}[-/.]\d{4})", last)
    if not due_value:
        due_value = _first(r"Date\s+d['’][ée]ch[ée]ance[^\n]*(?:\n[^\n]*){0,6}?\n\s*(\d{2}[-/.]\d{2}[-/.]\d{4})", first)
    if not due_value:
        labelled = re.search(r"Date\s+d['’][ée]ch[ée]ance", first, re.I)
        if labelled:
            candidates = re.findall(r"\b(\d{2}[-/.]\d{2}[-/.]\d{4})\b", first[labelled.end():labelled.end() + 300])
            due_value = candidates[0] if candidates else None
    due_date = _iso_date(due_value)

    phone = _first(r"T[ée]l\.?\s*:?\s*([+\d][+\d().\s]{7,})", first)
    siret = _compact_number(_first(r"SIRET\s*:?\s*([\d\s]{14,25})", text))
    vat_number = _compact_number(_first(r"N[°o]\s*TVA\s*(?:Intracommunautaire)?\s*:?\s*([A-Z]{2}[\d\s]+)", text))
    if not vat_number:
        vat_number = _compact_number(_first(r"TVA\s*(?:Intracommunautaire)?\s*:?\s*([A-Z]{2}[\d\s]+)", text))
    naf = _first(r"NAF\s*:\s*([A-Z0-9]+)", text)
    legal_match = re.search(r"((?:SAS|SARL|SA|SASU|EURL)\s+au\s+capital[^\n]+)", text, re.I)
    legal_name = legal_match.group(1).strip() if legal_match else None

    model_supplier = _extract_supplier_party(first)
    model_customer = _extract_customer_party(first)
    supplier_section = _parse_visual_party(_party_section(first, _SUPPLIER_HEADING, f"{_CUSTOMER_HEADING}|{_SECTION_END}"))
    customer_section = _parse_visual_party(_party_section(first, _CUSTOMER_HEADING, f"{_SUPPLIER_HEADING}|{_SECTION_END}"))
    supplier_block, customer_block = _letterhead_blocks(first)
    supplier_block_party = _parse_party_block(supplier_block)
    customer_block_party = _parse_party_block(customer_block)
    supplier_party = {
        key: supplier_section.get(key) or supplier_block_party.get(key) or model_supplier.get(key)
        for key in ("name", "address", "postal_code", "city")
    }
    customer_party = {
        key: customer_section.get(key) or customer_block_party.get(key) or model_customer.get(key)
        for key in ("name", "address", "postal_code", "city", "phone", "siret", "vat_number")
    }
    client_vat = _first(r"N[°o]?\s*TVA\s+Client[^\n]*(?:\n[^\n]*){0,4}\n\s*([A-Z]{2}[\d ]{9,20})(?![A-Z])", first)
    if client_vat:
        customer_party["vat_number"] = _compact_number(client_vat)

    payment_match = re.search(r"(pr[ée]l[èe]vement(?:\s+automatique)?\*?|virement\*?|ch[èe]que\*?|carte\s+bancaire\*?)", text, re.I)
    payment_method = payment_match.group(1) if payment_match else None
    bank_details = _extract_bank_details(text)
    if not bank_details["iban"] or not bank_details["bic"]:
        iban_match = re.search(r"compte\s+([A-Z]{2}[0-9 ]{12,32})\s+([A-Z0-9]{8,11})\s*\(([^)]+)\)", last, re.I)
        if iban_match:
            bank_details.update({
                "iban": _compact_number(iban_match.group(1)),
                "bic": iban_match.group(2),
                "bank": iban_match.group(3).strip(),
            })
        else:
            footer_bank = re.search(r"Banque\s*:\s*([^\s]+)\s+([A-Z]{2}[0-9 ]{20,40})\s+([A-Z0-9]{8,11})", last, re.I)
            if footer_bank:
                bank_details.update({
                    "bank": footer_bank.group(1),
                    "iban": _compact_number(footer_bank.group(2)),
                    "bic": footer_bank.group(3),
                })

    vat_match = re.search(r"Total\s+T[.]?V[.]?A[.]?\s*(\d{1,2}(?:[,.]\d+)?)\s*%|\((\d{1,2}(?:[,.]\d+)?)\s*%\)", text, re.I)
    vat_rate = _decimal_number(next(group for group in vat_match.groups() if group)) if vat_match else None
    grouped, detail_lines = _parse_standard_rows(pages, vat_rate)
    totals = _extract_standard_totals(text)
    return {
        "profile": "generic",
        "invoice": {
            "number": invoice_number,
            "date": invoice_date,
            "due_date": due_date,
            "currency": "EUR" if re.search(r"\bEUR\b|€", text) else None,
            "service_period": period,
            "payment_method": payment_method,
        },
        "supplier": {
            "name": supplier_party.get("name"),
            "legal_name": legal_name,
            "address": supplier_party.get("address"),
            "phone": phone,
            "siret": siret,
            "vat_number": vat_number,
            "naf": naf,
        },
        "customer": {
            "name": customer_party.get("name"),
            "address": customer_party.get("address"),
            "postal_code": customer_party.get("postal_code"),
            "city": customer_party.get("city"),
            "phone": customer_party.get("phone"),
            "siret": customer_party.get("siret"),
            "vat_number": customer_party.get("vat_number"),
        },
        "totals": totals,
        "payment": bank_details,
        "groups": grouped,
        "detail_lines": detail_lines,
    }


def merge_model_payloads(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge per-page model extractions without allowing uncertain values to dominate direct facts."""
    if not payloads:
        return {}
    merged: dict[str, Any] = {"invoice": {}, "supplier": {}, "customer": {}, "lines": [], "totals": {}, "payment": {}}

    def pick(objects: list[Any], field: str) -> Any:
        return next((obj.get(field) for obj in objects if isinstance(obj, dict) and obj.get(field) not in (None, "")), None)

    for field in ("number", "date", "due_date", "currency", "payment_method"):
        merged["invoice"][field] = pick([payload.get("invoice") for payload in payloads], field)
    merged["invoice"]["service_period"] = pick(
        [payload.get("invoice") for payload in payloads], "service_period"
    ) or {}
    for section, fields in (
        ("supplier", ("name", "legal_name", "address", "phone", "siret", "vat_number", "naf")),
        ("customer", ("name", "address", "postal_code", "city", "phone", "siret", "vat_number")),
    ):
        merged[section] = {
            field: pick([payload.get(section) for payload in payloads], field) for field in fields
        }
    merged["lines"] = [
        line for payload in payloads for line in payload.get("lines", []) if isinstance(line, dict)
    ]
    for field in ("subtotal_ht", "vat", "total_ttc", "advance_paid", "amount_due"):
        merged["totals"][field] = pick([payload.get("totals") for payload in reversed(payloads)], field)
    for field in ("method", "iban", "bic", "bank", "mandate"):
        merged["payment"][field] = pick([payload.get("payment") for payload in payloads], field)
    return merged


def merge_direct_facts(model: dict[str, Any], direct: dict[str, Any]) -> dict[str, Any]:
    """Overlay deterministic facts on model output while retaining valid model fallbacks."""
    merged: dict[str, Any] = {
        "invoice": dict(model.get("invoice", {})),
        "supplier": dict(model.get("supplier", {})),
        "customer": dict(model.get("customer", {})),
        "totals": dict(model.get("totals", {})),
        "payment": dict(model.get("payment", {})),
    }
    for field, value in direct.get("invoice", {}).items():
        if field == "service_period":
            if isinstance(value, dict) and (value.get("from") or value.get("to")):
                merged["invoice"][field] = value
        elif value not in (None, ""):
            merged["invoice"][field] = value
    for section in ("supplier", "customer"):
        for field, value in direct.get(section, {}).items():
            if value not in (None, ""):
                merged[section][field] = value
    return merged


def fallback_lines_from_model(model_lines: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    items: list[dict[str, Any]] = []
    for raw in model_lines:
        if not isinstance(raw, dict):
            continue
        amount_ht = parse_decimal(raw.get("amount_ht"))
        if amount_ht is None or text_or_null(raw.get("description")) is None:
            continue
        vat_rate = parse_decimal(raw.get("vat_rate"))
        amount_ttc = parse_decimal(raw.get("amount_ttc"))
        vat_amount = amount_ht * vat_rate / 100 if vat_rate is not None else None
        items.append({"item_number": len(items) + 1, "designation": text_or_null(raw.get("description")), "quantity": _to_number(parse_decimal(raw.get("quantity"))), "unit_price": _to_number(parse_decimal(raw.get("unit_price"))), "amount_ht": _to_number(amount_ht), "vat_rate": _to_number(vat_rate), "vat_amount": _to_number(vat_amount), "amount_ttc": _to_number(amount_ttc)})
    if not items:
        return [], []
    details = [{"line_number": index, "group_number": 1, "agency_code": None, "agency_name": None, "contract_date": None, "pricing_mode": None, **{key: value for key, value in item.items() if key != "item_number"}} for index, item in enumerate(items, 1)]
    subtotal = _sum_or_none([item["amount_ht"] for item in items])
    return [{"description": "Lignes de facture", "agency_code": None, "agency_name": None, "contract_date": None, "pricing_mode": None, "subtotal_ht": subtotal, "amount_ht": subtotal, "vat_rate": next((item["vat_rate"] for item in items if item["vat_rate"] is not None), None), "items": items, "item_count": len(items)}], details


def compute_vat_rates(detail_lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[float, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for line in detail_lines:
        rate, amount_ht = line.get("vat_rate"), line.get("amount_ht")
        if rate is None or amount_ht is None:
            continue
        amount_vat = line.get("vat_amount")
        if amount_vat is None:
            amount_vat = round(amount_ht * rate / 100, 2)
        buckets[rate][0] = round(buckets[rate][0] + amount_ht, 2)
        buckets[rate][1] = round(buckets[rate][1] + amount_vat, 2)
    return [{"rate": rate, "base": base, "amount": amount} for rate, (base, amount) in sorted(buckets.items())]


def merge_totals(document_totals: Any, deterministic_totals: dict[str, float | None], detail_lines: list[dict[str, Any]], vat_rates: list[dict[str, Any]]) -> dict[str, float | None]:
    totals = {field: deterministic_totals.get(field) if deterministic_totals.get(field) is not None else _to_number(getattr(document_totals, field)) for field in ("subtotal_ht", "vat", "total_ttc", "advance_paid", "amount_due")}
    if totals["subtotal_ht"] is None and detail_lines:
        totals["subtotal_ht"] = _sum_or_none([line.get("amount_ht") for line in detail_lines])
    if totals["vat"] is None and vat_rates:
        totals["vat"] = _sum_or_none([entry["amount"] for entry in vat_rates])
    if totals["total_ttc"] is None and totals["subtotal_ht"] is not None and totals["vat"] is not None:
        totals["total_ttc"] = round(totals["subtotal_ht"] + totals["vat"], 2)
    if totals["amount_due"] is None:
        totals["amount_due"] = totals["total_ttc"]
    return totals


def merge_payment(document_payment: Any, deterministic_payment: dict[str, str | None]) -> dict[str, str | None]:
    return {field: deterministic_payment.get(field) or getattr(document_payment, field) for field in ("method", "iban", "bic", "bank", "mandate")}


def build_output(*, pdf_path: Path, file_hash: str, extraction_method: str, page_count: int, profile: str, document: InvoiceDocument, groups: list[dict[str, Any]], detail_lines: list[dict[str, Any]], totals: dict[str, float | None], payment: dict[str, str | None], warnings: list[str], model: str, lines_method: str = "layout") -> dict[str, Any]:
    return {"schema_version": 1, "source": {"filename": pdf_path.name, "format": pdf_path.suffix.lower().lstrip("."), "profile": profile, "sha256": file_hash, "page_count": page_count, "extraction_method": extraction_method, "processed_at": datetime.now(timezone.utc).isoformat(), "model": model}, "invoice": document.invoice.model_dump(mode="json", by_alias=True), "supplier": document.supplier.model_dump(mode="json"), "customer": document.customer.model_dump(mode="json"), "lines": groups, "totals": totals, "payment": payment, "quality": {"extraction_complete": bool(document.invoice.number) and not warnings, "lines_method": lines_method, "line_count": len(groups), "detail_line_count": len(detail_lines), "warnings": list(dict.fromkeys(warnings))}}

