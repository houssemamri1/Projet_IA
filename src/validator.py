"""Pydantic models for the universal invoice output schema.

The schema is intentionally generic (works for any invoice layout): a
document-level ``invoice``/``supplier``/``customer`` block, a flat list of
``lines``, ``totals``, ``vat_rates`` and ``payment``. Every field accepts
``null`` and defensively discards values a weak local model may hallucinate
(dicts, ``$ref`` artifacts, booleans used as numbers, etc.) instead of
propagating garbage into the final JSON.
"""

from __future__ import annotations

from datetime import date as date_type, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y")


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


def text_or_null(value: Any) -> Any:
    """Keep plain scalars; collapse dicts/lists/refs/empty strings/placeholders to null."""
    if value in (None, ""):
        return None
    if isinstance(value, (dict, list, bool)):
        return None
    text = str(value).strip()
    if not text or re.fullmatch(r"<[^<>]*>", text) or not re.search(r"\w", text, flags=re.UNICODE):
        return None
    return text


def parse_date(value: Any) -> date_type | None:
    if value in (None, "") or isinstance(value, (dict, list, bool)):
        return None
    if isinstance(value, (date_type, datetime)):
        return value.date() if isinstance(value, datetime) else value
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}", text):
        return None
    for pattern in DATE_FORMATS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def parse_decimal(value: Any) -> Decimal | None:
    """Accept numeric JSON values and common European-formatted decimal strings."""
    if value in (None, "") or isinstance(value, (dict, list, bool)):
        return None
    if isinstance(value, Decimal):
        return value
    text = str(value).strip().replace("\u00a0", "").replace(" ", "")
    if not re.fullmatch(r"-?[\d.,]+", text):
        return None
    if "," in text and "." in text:
        text = text.replace("." if text.rfind(",") > text.rfind(".") else ",", "")
        text = text.replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


class ServicePeriod(StrictSchema):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True, populate_by_name=True)

    from_: date_type | None = Field(default=None, alias="from")
    to: date_type | None = None

    @field_validator("from_", "to", mode="before")
    @classmethod
    def _date(cls, value: Any) -> Any:
        return parse_date(value)


class InvoiceMeta(StrictSchema):
    number: str | None = None
    date: date_type | None = None
    due_date: date_type | None = None
    currency: str | None = None
    service_period: ServicePeriod = Field(default_factory=ServicePeriod)
    payment_method: str | None = None

    @field_validator("number", "currency", "payment_method", mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        return text_or_null(value)

    @field_validator("date", "due_date", mode="before")
    @classmethod
    def _parse_date(cls, value: Any) -> Any:
        return parse_date(value)

    @field_validator("service_period", mode="before")
    @classmethod
    def _period(cls, value: Any) -> Any:
        return value if isinstance(value, dict) else {}


class Supplier(StrictSchema):
    name: str | None = None
    legal_name: str | None = None
    address: str | None = None
    phone: str | None = None
    siret: str | None = None
    vat_number: str | None = None
    naf: str | None = None

    @field_validator("name", "legal_name", "address", "phone", "siret", "vat_number", "naf", mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        return text_or_null(value)


class Customer(StrictSchema):
    name: str | None = None
    address: str | None = None
    postal_code: str | None = None
    city: str | None = None
    phone: str | None = None
    siret: str | None = None
    vat_number: str | None = None

    @field_validator("name", "address", "postal_code", "city", "phone", "siret", "vat_number", mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        return text_or_null(value)


class Totals(StrictSchema):
    subtotal_ht: Decimal | None = None
    vat: Decimal | None = None
    total_ttc: Decimal | None = None
    advance_paid: Decimal | None = None
    amount_due: Decimal | None = None

    @field_validator("subtotal_ht", "vat", "total_ttc", "advance_paid", "amount_due", mode="before")
    @classmethod
    def _decimal(cls, value: Any) -> Any:
        return parse_decimal(value)


class VatRateEntry(StrictSchema):
    rate: Decimal | None = None
    base: Decimal | None = None
    amount: Decimal | None = None

    @field_validator("rate", "base", "amount", mode="before")
    @classmethod
    def _decimal(cls, value: Any) -> Any:
        return parse_decimal(value)


class Payment(StrictSchema):
    method: str | None = None
    iban: str | None = None
    bic: str | None = None
    bank: str | None = None
    mandate: str | None = None

    @field_validator("method", "bank", "mandate", mode="before")
    @classmethod
    def _text(cls, value: Any) -> Any:
        return text_or_null(value)

    @field_validator("iban", "bic", mode="before")
    @classmethod
    def _compact(cls, value: Any) -> Any:
        text = text_or_null(value)
        return re.sub(r"\s+", "", text) if text else None


class InvoiceDocument(StrictSchema):
    """Normalized, validated invoice metadata (line items are handled separately)."""

    invoice: InvoiceMeta = Field(default_factory=InvoiceMeta)
    supplier: Supplier = Field(default_factory=Supplier)
    customer: Customer = Field(default_factory=Customer)
    totals: Totals = Field(default_factory=Totals)
    payment: Payment = Field(default_factory=Payment)


def validate_document(payload: dict[str, Any]) -> InvoiceDocument:
    """Validate merged invoice/supplier/customer/totals/payment facts."""
    return InvoiceDocument.model_validate(payload)


def required_missing_fields(document: InvoiceDocument) -> list[str]:
    required: list[tuple[str, Any]] = [
        ("invoice.number", document.invoice.number),
        ("invoice.date", document.invoice.date),
        ("supplier.name", document.supplier.name),
    ]
    return [path for path, value in required if value in (None, "")]


def account_controls(
    document: InvoiceDocument, detail_lines: list[dict[str, Any]], *, tolerance: Decimal = Decimal("0.01")
) -> list[str]:
    """Generic, schema-agnostic sanity checks that apply to any invoice."""
    warnings: list[str] = [f"Missing required field: {field}" for field in required_missing_fields(document)]

    totals = document.totals
    if totals.subtotal_ht is not None and totals.vat is not None and totals.total_ttc is not None:
        expected_ttc = totals.subtotal_ht + totals.vat
        if not close(expected_ttc, totals.total_ttc, tolerance):
            warnings.append("Invoice totals mismatch: subtotal_ht + vat != total_ttc")

    line_totals: list[Decimal] = []
    for index, line in enumerate(detail_lines, start=1):
        prefix = f"Line {index}"
        quantity = parse_decimal(line.get("quantity"))
        unit_price = parse_decimal(line.get("unit_price"))
        amount_ht = parse_decimal(line.get("amount_ht"))
        vat_rate = parse_decimal(line.get("vat_rate"))
        amount_ttc = parse_decimal(line.get("amount_ttc"))
        if amount_ht is not None:
            line_totals.append(amount_ht)
        if quantity is not None and quantity < 0:
            warnings.append(f"{prefix}: quantity is negative")
        if vat_rate is not None and not (Decimal("0") <= vat_rate <= Decimal("100")):
            warnings.append(f"{prefix}: VAT rate is outside 0-100%")
        if quantity is not None and unit_price is not None and amount_ht is not None:
            expected_ht = (quantity * unit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            description = str(line.get("designation") or line.get("description") or "")
            subscription_flat_rate = bool(re.search(r"tarif\s+mensuel|abonnement", description, re.I)) and close(
                unit_price, amount_ht, tolerance
            )
            if not close(expected_ht, amount_ht, tolerance) and not subscription_flat_rate:
                warnings.append(f"{prefix}: quantity * unit_price != amount_ht")
        if amount_ht is not None and vat_rate is not None and amount_ttc is not None:
            expected_ttc = (amount_ht * (Decimal("1") + vat_rate / 100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if not close(expected_ttc, amount_ttc, tolerance):
                warnings.append(f"{prefix}: amount_ht plus VAT rate != amount_ttc")

    if detail_lines and len(line_totals) == len(detail_lines) and totals.subtotal_ht is not None:
        if not close(sum(line_totals, Decimal("0")), totals.subtotal_ht, tolerance):
            warnings.append("subtotal_ht does not equal the sum of line amount_ht values")

    return list(dict.fromkeys(warnings))


def close(left: Decimal, right: Decimal, tolerance: Decimal) -> bool:
    return abs(left - right) <= tolerance
