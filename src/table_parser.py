"""Vendor-neutral invoice table and totals extraction from page layouts.

Tables are located through column-header synonyms and rows are assigned to columns
by horizontal position; totals are located through label synonyms and paired with
their value by position, then reconciled arithmetically. No supplier-specific rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .layout import Cell, PageLayout, Row, parse_number, parse_quantity

NUMERIC_ROLES = ("quantity", "unit_price", "vat_rate", "amount", "amount_ttc")
_CUR = r"(?:\s*\(?(?:eur|€)\)?)?"

ROLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (role, re.compile(pattern, re.I))
    for role, pattern in (
        ("amount_ttc", rf"(?:montant|total|prix)\s*t\.?t\.?c\.?{_CUR}|t\.?t\.?c\.?{_CUR}"),
        (
            "unit_price",
            rf"(?:p\.?\s?u\.?|prix|tarif|unit\s*price|price)(?:\s+(?:unitaire|unit\.?))?(?:\s*(?:h\.?t\.?|net))?{_CUR}",
        ),
        ("vat_rate", r"t\.?v\.?a\.?(?:\s*%)?|taux(?:\s+t\.?v\.?a\.?)?|%\s*t\.?v\.?a\.?"),
        ("quantity", r"quantit[ée]s?|qt[ée]s?\.?|qty|quantity|nb\.?|nombre|volume|unit[ée]s?"),
        (
            "description",
            r"d[ée]signation|description|libell[ée]|articles?|produits?|prestations?|intitul[ée]|d[ée]tails?|nature",
        ),
        ("reference", r"r[ée]f(?:[ée]rence)?\.?|code(?:\s+article)?|n[°o]\s*article|sku"),
        (
            "amount",
            rf"(?:montant|total|amount|net)(?:\s+(?:de\s+la\s+ligne|ligne))?(?:\s*(?:h\.?t\.?|hors\s+taxes?))?{_CUR}|h\.?t\.?",
        ),
    )
)

TOTAL_LABELS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (key, re.compile(pattern, re.I))
    for key, pattern in (
        (
            "amount_due",
            rf"(?:net|total|montant|reste)\s*(?:[àa]\s*payer|d[ûu])(?:\s*ttc)?{_CUR}|(?:amount|balance|total)\s+due|solde(?:\s+[àa]\s+payer)?",
        ),
        ("advance_paid", r"(?:acompte|avance)s?(?:\s+vers[ée]e?s?)?|d[ée]j[àa]\s+(?:pay[ée]|r[ée]gl[ée])|(?:amount\s+)?paid|deposit"),
        (
            "total_ttc",
            rf"(?:total|montant)\s*(?:t\.?t\.?c\.?|toutes\s+taxes(?:\s+comprises)?){_CUR}"
            rf"|(?:grand\s+total|total\s+amount|invoice\s+total|total\s+incl(?:uding|\.)?\s*(?:vat|tax)|total)",
        ),
        (
            "vat",
            rf"(?:(?:total|montant)\s+)?t\.?v\.?a\.?(?:\s*(?:\(\s*)?\d{{1,2}}(?:[.,]\d+)?\s*%\s*\)?)?{_CUR}"
            rf"|(?:vat|sales\s+tax|tax)(?:\s*(?:\(\s*)?\d{{1,2}}(?:[.,]\d+)?\s*%\s*\)?)?{_CUR}",
        ),
        (
            "subtotal_ht",
            rf"(?:sous[- ]?total|total|montant)\s*(?:net\s*)?(?:h\.?t\.?|hors\s+taxes?){_CUR}"
            rf"|sub[- ]?total(?:\s+excl(?:uding|\.)?\s*(?:vat|tax))?|net\s+total|total\s+excl(?:uding|\.)?\s*(?:vat|tax)",
        ),
    )
)

_STOP_TEXT = re.compile(
    r"(?:conditions\s+g[ée]n[ée]rales|total\s+g[ée]n[ée]ral|r[èe]glement\s*:|aucun\s+escompte)", re.I
)
_GROUP_SUBTOTAL = re.compile(r"sous[- ]?total\b(?!\s*(?:h\.?t\.?|ttc|hors)(?![A-Za-z0-9]))", re.I)
_RATE = re.compile(r"(\d{1,2}(?:[.,]\d+)?)\s*%")
_DATE = re.compile(r"\d{2}/\d{2}/\d{4}")
_STANDARD_RATES = (0.0, 2.1, 5.5, 10.0, 20.0)


@dataclass(frozen=True, slots=True)
class Column:
    role: str
    x0: float
    x1: float


@dataclass(slots=True)
class LayoutResult:
    groups: list[dict[str, Any]] = field(default_factory=list)
    detail_lines: list[dict[str, Any]] = field(default_factory=list)
    totals: dict[str, float | None] = field(default_factory=dict)
    vat_rate: float | None = None
    warnings: list[str] = field(default_factory=list)


def _norm(text: str) -> str:
    return text.strip().strip(":*").strip()


def _role_of(label: str) -> str | None:
    for role, pattern in ROLE_PATTERNS:
        if pattern.fullmatch(label):
            return role
    return None


def _split_header_cell(cell: Cell) -> list[Column]:
    """Recover headers that were merged into one cell because their columns are close."""
    tokens = cell.text.split()
    width = (cell.x1 - cell.x0) / max(len(cell.text), 1)
    columns: list[Column] = []
    index = 0
    while index < len(tokens):
        match = None
        for end in range(len(tokens), index, -1):
            role = _role_of(_norm(" ".join(tokens[index:end])))
            if role:
                match = (role, end)
                break
        if not match:
            index += 1
            continue
        role, end = match
        start_char = len(" ".join(tokens[:index])) + (1 if index else 0)
        end_char = len(" ".join(tokens[:end]))
        columns.append(Column(role, cell.x0 + start_char * width, cell.x0 + end_char * width))
        index = end
    return columns


def classify_header(row: Row) -> list[Column] | None:
    columns: dict[str, Column] = {}
    for cell in row.cells:
        role = _role_of(_norm(cell.text))
        found = [Column(role, cell.x0, cell.x1)] if role else _split_header_cell(cell)
        for column in found:
            columns.setdefault(column.role, column)
    if "description" in columns and any(role in columns for role in NUMERIC_ROLES):
        return sorted(columns.values(), key=lambda column: column.x0)
    return None


def _distance(cell: Cell, column: Column) -> float:
    return max(0.0, max(column.x0, cell.x0) - min(column.x1, cell.x1))


def _is_numeric(cell: Cell, *, allow_percent: bool = False) -> bool:
    if "%" in cell.text and not allow_percent:
        return False
    return parse_number(cell.text) is not None or parse_quantity(cell.text) is not None


@dataclass(slots=True)
class ParsedRow:
    text: dict[str, str]
    numbers: dict[str, float]

    @property
    def description(self) -> str:
        return self.text.get("description", "")


def parse_row(row: Row, columns: list[Column]) -> ParsedRow:
    numeric_columns = [column for column in columns if column.role in NUMERIC_ROLES]
    text_columns = [column for column in columns if column.role in ("description", "reference")]
    numeric_cells: list[Cell] = []
    text_cells: list[Cell] = []
    for cell in row.cells:
        close = any(_distance(cell, column) <= 40 for column in numeric_columns)
        (numeric_cells if close and _is_numeric(cell, allow_percent=True) else text_cells).append(cell)

    pairs = sorted(
        ((_distance(cell, column), abs(cell.xc - (column.x0 + column.x1) / 2), i, column)
         for i, cell in enumerate(numeric_cells) for column in numeric_columns),
        key=lambda item: (item[0], item[1]),
    )
    numbers: dict[str, float] = {}
    used_cells: set[int] = set()
    for _, _, index, column in pairs:
        if index in used_cells or column.role in numbers:
            continue
        cell = numeric_cells[index]
        value = parse_quantity(cell.text) if column.role == "quantity" else parse_number(cell.text)
        if value is None:
            continue
        numbers[column.role] = value
        used_cells.add(index)

    parts: dict[str, list[str]] = {}
    for cell in text_cells:
        target = min(text_columns, key=lambda column: _distance(cell, column)) if text_columns else None
        parts.setdefault(target.role if target else "description", []).append(cell.text)
    return ParsedRow({role: " ".join(values) for role, values in parts.items()}, numbers)


def _is_stop_row(row: Row) -> bool:
    for cell in _explode_inline(row).cells:
        label = _norm(cell.text)
        if any(pattern.fullmatch(label) for _, pattern in TOTAL_LABELS) or _STOP_TEXT.search(label):
            if not _GROUP_SUBTOTAL.match(label):
                return True
    return False


def _group_fields(label: str) -> dict[str, Any]:
    text = re.sub(r"^sous[- ]?total\s*", "", label, flags=re.I).strip(" -:")
    parts = [part.strip() for part in re.split(r"\s+-\s+", text) if part.strip()]
    date_index = next((i for i, part in enumerate(parts) if _DATE.fullmatch(part)), None)
    name = parts[0] if parts else (text or None)
    code = parts[1] if date_index is not None and date_index >= 2 else None
    contract_date = None
    mode = None
    if date_index is not None:
        day, month, year = parts[date_index].split("/")
        contract_date = f"{year}-{month}-{day}"
        mode = parts[date_index + 1] if len(parts) > date_index + 1 else None
    return {"description": name, "agency_code": code, "agency_name": name, "contract_date": contract_date, "pricing_mode": mode}


def _make_item(parsed: ParsedRow, description: str) -> dict[str, Any] | None:
    numbers = parsed.numbers
    quantity, unit_price = numbers.get("quantity"), numbers.get("unit_price")
    amount = numbers.get("amount")
    if amount is None and quantity is not None and unit_price is not None:
        amount = round(quantity * unit_price, 2)
    if amount is None or not description.strip():
        return None
    return {
        "reference": parsed.text.get("reference") or None,
        "designation": " ".join(description.split()),
        "quantity": quantity,
        "unit_price": unit_price,
        "amount_ht": amount,
        "vat_rate": numbers.get("vat_rate"),
        "vat_amount": None,
        "amount_ttc": numbers.get("amount_ttc"),
    }


def _number(value: float | None) -> float | int | None:
    if value is None:
        return None
    return int(value) if float(value).is_integer() else round(value, 6)


def parse_tables(layouts: list[PageLayout]) -> tuple[list[dict[str, Any]], list[str]]:
    """Return groups of raw items found in every table, across pages."""
    columns: list[Column] | None = None
    groups: list[dict[str, Any]] = []
    current: list[dict[str, Any]] = []
    warnings: list[str] = []

    def close_group(label: str, subtotal: float | None) -> None:
        nonlocal current
        if not current:
            return
        info = _group_fields(label)
        groups.append({**info, "subtotal_ht": subtotal, "items": current})
        if subtotal is not None:
            total = round(sum(item["amount_ht"] for item in current), 2)
            if abs(total - subtotal) > 0.02:
                warnings.append(f"Group '{info['description']}': items sum {total} != subtotal {subtotal}")
        current = []

    for layout in layouts:
        rows = layout.rows
        in_table = columns is not None
        last_item: dict[str, Any] | None = None
        lead: list[str] = []
        for index, row in enumerate(rows):
            header = classify_header(row)
            if header:
                columns, in_table, last_item, lead = header, True, None, []
                continue
            if not in_table or columns is None:
                continue
            if _is_stop_row(row):
                break
            parsed = parse_row(row, columns)
            previous = rows[index - 1] if index else None
            close = previous is not None and -3 <= row.y0 - previous.y1 <= max(row.height, 4.0)

            first_text = row.cells[0].text if row.cells else ""
            if _GROUP_SUBTOTAL.match(_norm(first_text)):
                subtotal = parsed.numbers.get("amount")
                if subtotal is None:
                    values = [parse_number(cell.text) for cell in row.cells[1:]]
                    subtotal = next((value for value in reversed(values) if value is not None), None)
                close_group(first_text, subtotal)
                last_item, lead = None, []
                continue

            has_amount = "amount" in parsed.numbers or ("quantity" in parsed.numbers and "unit_price" in parsed.numbers)
            if has_amount:
                description = parsed.description or " ".join(lead)
                item = _make_item(parsed, description)
                lead = []
                if item:
                    current.append(item)
                    last_item = item
                continue

            text = " ".join(parsed.text.values()).strip()
            if not text:
                continue
            following = rows[index + 1] if index + 1 < len(rows) else None
            leads_numbers = False
            if following is not None and not _is_stop_row(following):
                next_parsed = parse_row(following, columns)
                leads_numbers = (
                    not next_parsed.description
                    and "amount" in next_parsed.numbers
                    and -3 <= following.y0 - row.y1 <= max(row.height, 4.0)
                )
            if leads_numbers:
                lead.append(text)
            elif last_item is not None and close:
                last_item["designation"] = f"{last_item['designation']} {text}".strip()
            else:
                last_item = None
                lead = []

    if current:
        groups.append({
            "description": "Lignes de facture", "agency_code": None, "agency_name": None,
            "contract_date": None, "pricing_mode": None, "subtotal_ht": None, "items": current,
        })
    return groups, warnings


def _total_key(text: str) -> str | None:
    label = _norm(text)
    for key, pattern in TOTAL_LABELS:
        if pattern.fullmatch(label):
            return key
    return None


_INLINE_VALUE = re.compile(
    r"(?P<label>.*?\D)[\s:]+(?P<value>(?:EUR|€)?\s*-?\d[\d\s.,]*(?:\s*(?:€|EUR))?)", re.I
)


def _explode_inline(row: Row) -> Row:
    """Split 'Total HT : 1000.00 EUR' written in one cell into a label cell and a value cell."""
    cells: list[Cell] = []
    for cell in row.cells:
        match = _INLINE_VALUE.fullmatch(cell.text.strip())
        if (
            match
            and _total_key(cell.text) is None
            and _total_key(match.group("label"))
            and parse_number(match.group("value")) is not None
        ):
            label, value = match.group("label"), match.group("value")
            split = cell.x0 + (cell.x1 - cell.x0) * len(label) / max(len(cell.text), 1)
            cells.append(Cell(label.strip(), cell.x0, cell.y0, split, cell.y1))
            cells.append(Cell(value.strip(), split, cell.y0, cell.x1, cell.y1))
        else:
            cells.append(cell)
    return Row(tuple(cells))


def _amount_cells(row: Row) -> list[Cell]:
    return [cell for cell in row.cells if _is_numeric(cell) and parse_number(cell.text) is not None]


def find_totals(layouts: list[PageLayout]) -> tuple[dict[str, float | None], float | None, list[float]]:
    totals: dict[str, float | None] = {
        "subtotal_ht": None, "vat": None, "total_ttc": None, "advance_paid": None, "amount_due": None,
    }
    rate: float | None = None
    zone: list[float] = []
    for layout in reversed(layouts):
        rows = tuple(_explode_inline(row) for row in layout.rows)
        labelled = False
        for index, row in enumerate(rows):
            if classify_header(row):
                continue
            labels = [(cell, key) for cell in row.cells if (key := _total_key(cell.text))]
            if not labels:
                continue
            labelled = True
            same_row = _amount_cells(row)
            unresolved: list[tuple[Cell, str]] = []
            claimed: set[int] = set()
            for position, (label, key) in enumerate(labels):
                limit = labels[position + 1][0].x0 if position + 1 < len(labels) else float("inf")
                value_cell = next(
                    (c for c in same_row if c.x0 >= label.x1 - 2 and c.x0 < limit and id(c) not in claimed), None
                )
                if value_cell is not None:
                    claimed.add(id(value_cell))
                    if totals[key] is None:
                        totals[key] = parse_number(value_cell.text)
                else:
                    unresolved.append((label, key))
            if unresolved:
                for follow in rows[index + 1:index + 3]:
                    candidates = [c for c in _amount_cells(follow) if id(c) not in claimed]
                    if not candidates:
                        continue
                    scored = sorted(
                        (
                            (-min(label.x1, c.x1) + max(label.x0, c.x0) if min(label.x1, c.x1) > max(label.x0, c.x0)
                             else abs(label.xc - c.xc) + 1000, i, j)
                            for i, (label, _) in enumerate(unresolved) for j, c in enumerate(candidates)
                        )
                    )
                    taken_labels: set[int] = set()
                    taken_cells: set[int] = set()
                    for score, i, j in scored:
                        if i in taken_labels or j in taken_cells or score > 1060:
                            continue
                        taken_labels.add(i)
                        taken_cells.add(j)
                        key = unresolved[i][1]
                        if totals[key] is None:
                            totals[key] = parse_number(candidates[j].text)
                        claimed.add(id(candidates[j]))
                    break
            if rate is None:
                neighbours = row.cells + (rows[index + 1].cells if index + 1 < len(rows) else ())
                for cell in neighbours:
                    match = _RATE.search(cell.text)
                    if match and (_total_key(cell.text) == "vat" or re.fullmatch(r"\(?\s*[\d.,]+\s*%\s*\)?", cell.text.strip())):
                        rate = parse_number(match.group(1))
                        break
            zone.extend(v for c in _amount_cells(row) if (v := parse_number(c.text)) is not None)
            for follow in rows[index + 1:index + 3]:
                zone.extend(v for c in _amount_cells(follow) if (v := parse_number(c.text)) is not None)
        if labelled:
            break
    return totals, rate, zone


def _plausible_rate(ht: float, vat: float) -> bool:
    if ht <= 0:
        return False
    percent = vat / ht * 100
    return any(abs(percent - standard) <= 0.35 for standard in _STANDARD_RATES)


def reconcile_totals(
    totals: dict[str, float | None], line_sum: float | None, zone: list[float]
) -> dict[str, float | None]:
    ht, vat, ttc = totals.get("subtotal_ht"), totals.get("vat"), totals.get("total_ttc")
    if ht is not None and vat is not None and ttc is not None and abs(ht + vat - ttc) <= 0.02:
        return totals
    values = sorted({round(value, 2) for value in zone if value > 0})
    best: tuple[float, float, float] | None = None
    best_key: tuple[float, float] | None = None
    for candidate_ht in values:
        for candidate_vat in values:
            candidate_ttc = round(candidate_ht + candidate_vat, 2)
            if candidate_ttc not in values or not _plausible_rate(candidate_ht, candidate_vat):
                continue
            anchor = abs(candidate_ht - line_sum) if line_sum is not None else 0.0
            key = (anchor, -candidate_ttc)
            if best_key is None or key < best_key:
                best, best_key = (candidate_ht, candidate_vat, candidate_ttc), key
    if best:
        totals = {**totals, "subtotal_ht": best[0], "vat": best[1], "total_ttc": best[2]}
    return totals


_NUMBER = r"(-?\d[\d\s.,]*\d|\d)"
_INLINE_ROLES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (role, re.compile(pattern, re.I))
    for role, pattern in (
        ("quantity", rf"(?:quantit[ée]s?|qt[ée]\.?|qty|quantity)\s*[:=]?\s*{_NUMBER}"),
        ("unit_price", rf"(?:prix\s+unitaire(?:\s+h\.?t\.?)?|p\.?\s?u\.?(?:\s*h\.?t\.?)?|unit\s+price)\s*[:=]?\s*{_NUMBER}"),
        ("vat_rate", rf"t\.?v\.?a\.?\s*[:=]?\s*{_NUMBER}\s*%"),
        ("amount_ttc", rf"(?:total\s+)?t\.?t\.?c\.?\s*[:=]?\s*{_NUMBER}"),
        ("amount", rf"(?:total\s+h\.?t\.?|montant\s+h\.?t\.?|amount)\s*[:=]?\s*{_NUMBER}"),
    )
)


def parse_inline_items(layouts: list[PageLayout]) -> list[dict[str, Any]]:
    """Lines written as 'Description - Quantité 2 - Prix unitaire 500.00 - Total HT 1000.00'."""
    items: list[dict[str, Any]] = []
    for layout in layouts:
        for row in layout.rows:
            text = " ".join(cell.text for cell in row.cells)
            found = {role: pattern.search(text) for role, pattern in _INLINE_ROLES}
            found = {role: match for role, match in found.items() if match}
            if "quantity" not in found or not ({"unit_price", "amount"} & set(found)):
                continue
            description = text[: min(match.start() for match in found.values())].strip(" -–:|")
            values = {role: parse_number(match.group(1)) for role, match in found.items()}
            quantity, unit_price, amount = values.get("quantity"), values.get("unit_price"), values.get("amount")
            if amount is None and quantity is not None and unit_price is not None:
                amount = round(quantity * unit_price, 2)
            if not description or amount is None:
                continue
            items.append({
                "reference": None, "designation": description, "quantity": quantity, "unit_price": unit_price,
                "amount_ht": amount, "vat_rate": values.get("vat_rate"), "vat_amount": None,
                "amount_ttc": values.get("amount_ttc"),
            })
    return items


def parse_invoice_layout(layouts: list[PageLayout]) -> LayoutResult:
    groups, warnings = parse_tables(layouts)
    if not groups:
        inline = parse_inline_items(layouts)
        if inline:
            groups = [{
                "description": "Lignes de facture", "agency_code": None, "agency_name": None,
                "contract_date": None, "pricing_mode": None, "subtotal_ht": None, "items": inline,
            }]
    totals, rate, zone = find_totals(layouts)
    line_sum = round(sum(item["amount_ht"] for group in groups for item in group["items"]), 2) if groups else None
    totals = reconcile_totals(totals, line_sum, zone)
    if rate is None and totals.get("subtotal_ht") and totals.get("vat") is not None:
        percent = totals["vat"] / totals["subtotal_ht"] * 100
        rate = next((standard for standard in _STANDARD_RATES if abs(percent - standard) <= 0.35), None)

    detail_lines: list[dict[str, Any]] = []
    output_groups: list[dict[str, Any]] = []
    for group_number, group in enumerate(groups, start=1):
        items: list[dict[str, Any]] = []
        for number, raw in enumerate(group["items"], start=1):
            item_rate = raw["vat_rate"] if raw["vat_rate"] is not None else rate
            vat_amount = round(raw["amount_ht"] * item_rate / 100, 2) if item_rate is not None else None
            ttc = raw["amount_ttc"]
            if ttc is None and vat_amount is not None:
                ttc = round(raw["amount_ht"] + vat_amount, 2)
            item = {
                "item_number": number,
                "reference": raw["reference"],
                "designation": raw["designation"],
                "quantity": _number(raw["quantity"]),
                "unit_price": _number(raw["unit_price"]),
                "amount_ht": _number(raw["amount_ht"]),
                "vat_rate": _number(item_rate),
                "vat_amount": _number(vat_amount),
                "amount_ttc": _number(ttc),
            }
            items.append(item)
            detail_lines.append({
                "line_number": len(detail_lines) + 1,
                "group_number": group_number,
                "agency_code": group["agency_code"],
                "agency_name": group["agency_name"],
                "contract_date": group["contract_date"],
                "pricing_mode": group["pricing_mode"],
                **{key: value for key, value in item.items() if key != "item_number"},
            })
        subtotal = group["subtotal_ht"]
        if subtotal is None:
            subtotal = round(sum(item["amount_ht"] for item in items), 2)
        output_groups.append({
            "description": group["description"],
            "agency_code": group["agency_code"],
            "agency_name": group["agency_name"],
            "contract_date": group["contract_date"],
            "pricing_mode": group["pricing_mode"],
            "subtotal_ht": subtotal,
            "amount_ht": subtotal,
            "vat_rate": _number(rate),
            "items": items,
            "item_count": len(items),
        })
    return LayoutResult(output_groups, detail_lines, totals, rate, warnings)
