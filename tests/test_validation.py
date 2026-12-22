from decimal import Decimal

from src.validator import account_controls, validate_document


def valid_payload() -> dict:
    return {
        "invoice": {"number": "INV-1", "date": "07/12/2026"},
        "supplier": {"name": "ACME"},
        "totals": {"subtotal_ht": "100.00", "vat": "20.00", "total_ttc": "120.00"},
    }


def valid_detail_lines() -> list[dict]:
    return [
        {
            "description": "Service",
            "quantity": "2",
            "unit_price": "50.00",
            "vat_rate": "20",
            "amount_ht": "100.00",
            "amount_ttc": "120.00",
        }
    ]


def test_pydantic_normalizes_dates_and_decimals() -> None:
    document = validate_document(valid_payload())
    assert document.invoice.date.isoformat() == "2026-12-07"
    assert document.totals.subtotal_ht == Decimal("100.00")
    warnings = account_controls(document, valid_detail_lines())
    assert warnings == []


def test_accounting_inconsistency_goes_to_warnings() -> None:
    payload = valid_payload()
    payload["totals"]["total_ttc"] = "121.00"
    document = validate_document(payload)
    warnings = account_controls(document, valid_detail_lines())
    assert any("subtotal_ht + vat" in warning for warning in warnings)


def test_unparseable_date_becomes_null() -> None:
    payload = valid_payload()
    payload["invoice"]["date"] = "tomorrow"
    document = validate_document(payload)
    assert document.invoice.date is None


def test_missing_required_fields_are_reported() -> None:
    document = validate_document({})
    warnings = account_controls(document, [])
    assert any("invoice.number" in warning for warning in warnings)
    assert any("invoice.date" in warning for warning in warnings)
    assert any("supplier.name" in warning for warning in warnings)


def test_customer_accepts_company_identifiers() -> None:
    document = validate_document(
        {
            "customer": {
                "name": "Client SAS",
                "phone": "03 00 00 00 00",
                "siret": "123 456 789 00010",
                "vat_number": "FR12 345678901",
            }
        }
    )
    assert document.customer.phone == "03 00 00 00 00"
    assert document.customer.siret == "123 456 789 00010"
    assert document.customer.vat_number == "FR12 345678901"

