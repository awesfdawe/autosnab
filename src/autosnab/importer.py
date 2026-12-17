import csv
import io
import re
from decimal import Decimal
from typing import Any

from openpyxl import load_workbook

from autosnab.models import (
    BaseUnit,
    ExportLine,
    ImportedRow,
    ImportParseResponse,
    Number,
)
from autosnab.selector import clean_number

_QTY_UNIT_INLINE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(кг|гр?|грамм\w*|мл|миллилитр\w*|л|литр\w*|шт\w*|дес\w*|уп\w*|пач\w*|короб\w*|ящик\w*|лот\w*|меш\w*)\b",
    re.IGNORECASE,
)
_NUMBER_ONLY_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*$")
_PACKAGING_UNITS = {
    "уп",
    "упаковка",
    "упаковки",
    "упаковок",
    "пачка",
    "пачки",
    "пачек",
    "короб",
    "коробка",
    "коробки",
    "коробок",
    "ящик",
    "ящика",
    "ящиков",
    "лоток",
    "лотка",
    "лотков",
    "мешок",
    "мешка",
    "мешков",
}
_HEADER_KEYWORDS = {
    "товар",
    "наименование",
    "позиция",
    "продукт",
    "название",
    "запрос",
    "текст",
    "name",
    "product",
    "item",
    "text",
    "кол-во",
    "количество",
    "qty",
    "quantity",
    "ед",
    "единица",
    "unit",
    "комментарий",
    "примечание",
    "замена",
    "notes",
}


def _decode_text_bytes(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _normalize_unit_token(raw_unit: str) -> tuple[BaseUnit | None, Decimal, str | None]:
    token = raw_unit.strip().lower().rstrip(".")
    if not token:
        return None, Decimal("1"), "Пропущена единица измерения."
    if token in {"г", "гр", "грамм", "грамма", "граммов", "g"}:
        return "kg", Decimal("0.001"), None
    if token in {"кг", "килограмм", "килограмма", "килограммов", "kg"}:
        return "kg", Decimal("1"), None
    if token in {"мл", "миллилитр", "миллилитра", "миллилитров", "ml"}:
        return "l", Decimal("0.001"), None
    if token in {"л", "литр", "литра", "литров", "l"}:
        return "l", Decimal("1"), None
    if token in {"шт", "штук", "штуки", "штука", "pcs"}:
        return "pcs", Decimal("1"), None
    if token in {"дес", "десяток", "десятка", "десятков"}:
        return "pcs", Decimal("10"), None
    if token in _PACKAGING_UNITS or any(
        token.startswith(prefix)
        for prefix in ("уп", "пач", "короб", "ящ", "лот", "меш")
    ):
        return (
            None,
            Decimal("1"),
            f"Неуказанный размер упаковки («{raw_unit.strip()}»); замените на кг, л или шт.",
        )
    return None, Decimal("1"), f"Неизвестная единица измерения: «{raw_unit.strip()}»."


def _parse_positive_decimal(raw_qty: str) -> Decimal | None:
    cleaned = raw_qty.strip().replace(" ", "").replace(",", ".")
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except Exception:
        return None
    if not value.is_finite() or value <= 0:
        return None
    return value


def _looks_like_header(cells: list[str]) -> bool:
    if not cells:
        return False
    hits = 0
    for cell in cells:
        norm = cell.strip().lower().rstrip(".")
        if any(keyword in norm for keyword in _HEADER_KEYWORDS):
            hits += 1
    return hits >= 1 and not any(_NUMBER_ONLY_RE.match(c) for c in cells)


def _detect_columns(header: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, col in enumerate(header):
        norm = col.strip().lower()
        if "product" not in mapping and any(
            k in norm
            for k in (
                "товар",
                "наименование",
                "позиция",
                "продукт",
                "название",
                "запрос",
                "name",
                "product",
                "item",
                "text",
            )
        ):
            mapping["product"] = idx
        elif "qty" not in mapping and any(
            k in norm for k in ("кол", "qty", "quantity", "объем", "вес", "amount")
        ):
            mapping["qty"] = idx
        elif "unit" not in mapping and any(k in norm for k in ("ед", "unit", "изм")):
            mapping["unit"] = idx
        elif "notes" not in mapping and any(
            k in norm for k in ("коммент", "примеч", "замен", "note", "attr", "характ")
        ):
            mapping["notes"] = idx
    return mapping


def _build_row(
    row_number: int,
    cells: list[str],
    col_map: dict[str, int] | None,
) -> ImportedRow:
    cleaned_cells = [cell.strip() for cell in cells]
    raw_text = " | ".join(c for c in cleaned_cells if c)

    product_text = ""
    quantity_raw = ""
    unit_raw = ""
    notes_text = ""

    if col_map:
        if "product" in col_map and col_map["product"] < len(cleaned_cells):
            product_text = cleaned_cells[col_map["product"]]
        if "qty" in col_map and col_map["qty"] < len(cleaned_cells):
            quantity_raw = cleaned_cells[col_map["qty"]]
        if "unit" in col_map and col_map["unit"] < len(cleaned_cells):
            unit_raw = cleaned_cells[col_map["unit"]]
        if "notes" in col_map and col_map["notes"] < len(cleaned_cells):
            notes_text = cleaned_cells[col_map["notes"]]
    else:
        non_empty = [c for c in cleaned_cells if c]
        if len(non_empty) == 1:
            line = non_empty[0]
            matches = list(_QTY_UNIT_INLINE_RE.finditer(line))
            if matches:
                last_match = matches[-1]
                quantity_raw = last_match.group(1)
                unit_raw = last_match.group(2)
                product_text = (
                    line[: last_match.start()] + " " + line[last_match.end() :]
                ).strip(" ,;-")
            else:
                product_text = line
        elif len(non_empty) == 2:
            product_text = non_empty[0]
            m = _QTY_UNIT_INLINE_RE.search(non_empty[1])
            if m:
                quantity_raw = m.group(1)
                unit_raw = m.group(2)
            else:
                quantity_raw = non_empty[1]
        elif len(non_empty) >= 3:
            product_text = non_empty[0]
            quantity_raw = non_empty[1]
            unit_raw = non_empty[2]
            notes_text = " ".join(non_empty[3:])

    if quantity_raw and not unit_raw:
        inline = _QTY_UNIT_INLINE_RE.search(quantity_raw)
        if inline:
            quantity_raw = inline.group(1)
            unit_raw = inline.group(2)

    issues: list[str] = []
    if not product_text:
        issues.append("Пропущено название товара.")

    qty_decimal: Decimal | None = None
    if not quantity_raw:
        issues.append("Пропущено количество.")
    else:
        qty_decimal = _parse_positive_decimal(quantity_raw)
        if qty_decimal is None:
            issues.append(f"Некорректное количество: «{quantity_raw}».")

    unit_base, multiplier, unit_issue = _normalize_unit_token(unit_raw)
    if unit_issue:
        issues.append(unit_issue)

    normalized_quantity: Number | None = None
    if qty_decimal is not None and unit_base is not None:
        normalized_quantity = clean_number(qty_decimal * multiplier)

    parts = [
        part for part in (product_text, quantity_raw, unit_raw, notes_text) if part
    ]
    query_text = " ".join(parts).strip()

    return ImportedRow(
        row_number=row_number,
        raw_text=raw_text,
        product_text=product_text,
        quantity_raw=quantity_raw,
        unit_raw=unit_raw,
        normalized_quantity=normalized_quantity,
        normalized_unit=unit_base,
        query_text=query_text,
        issues=issues,
        is_valid=len(issues) == 0,
    )


def _rows_to_response(
    source_name: str,
    raw_rows: list[list[str]],
) -> ImportParseResponse:
    filtered = [row for row in raw_rows if any(cell.strip() for cell in row)]
    if not filtered:
        return ImportParseResponse(
            source_name=source_name,
            total_rows=0,
            valid_rows=0,
            invalid_rows=0,
            rows=[],
        )

    col_map: dict[str, int] | None = None
    start_idx = 0
    if _looks_like_header(filtered[0]):
        col_map = _detect_columns(filtered[0])
        start_idx = 1

    parsed_rows: list[ImportedRow] = []
    for offset, cells in enumerate(filtered[start_idx:], start=start_idx + 1):
        parsed_rows.append(_build_row(offset, cells, col_map))

    valid_count = sum(1 for row in parsed_rows if row.is_valid)
    return ImportParseResponse(
        source_name=source_name,
        total_rows=len(parsed_rows),
        valid_rows=valid_count,
        invalid_rows=len(parsed_rows) - valid_count,
        rows=parsed_rows,
    )


def _split_text_to_grid(text: str) -> list[list[str]]:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    sample = "\n".join(lines[:10])
    delimiter = None
    if "\t" in sample:
        delimiter = "\t"
    elif ";" in sample:
        delimiter = ";"
    elif "," in sample:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = None

    if delimiter is None:
        return [[line.strip()] for line in lines]

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    return [[cell.strip() for cell in row] for row in reader]


def parse_tabular_text(
    text: str, source_name: str = "вставленный текст"
) -> ImportParseResponse:
    return _rows_to_response(source_name, _split_text_to_grid(text))


def parse_uploaded_file(filename: str, content: bytes) -> ImportParseResponse:
    lower_name = filename.lower()
    if lower_name.endswith((".xlsx", ".xlsm")):
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        try:
            sheet = workbook.active
            if sheet is None:
                return ImportParseResponse(
                    source_name=filename,
                    total_rows=0,
                    valid_rows=0,
                    invalid_rows=0,
                    rows=[],
                )
            raw_rows: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                raw_rows.append(
                    ["" if cell is None else _format_excel_cell(cell) for cell in row]
                )
            return _rows_to_response(filename, raw_rows)
        finally:
            workbook.close()

    decoded = _decode_text_bytes(content)
    return parse_tabular_text(decoded, source_name=filename)


def _format_excel_cell(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def build_export_csv(lines: list[ExportLine]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=",", lineterminator="\n")
    writer.writerow(
        ["offer_id", "packs", "supplier_id", "name", "quantity", "unit", "total_rub"]
    )
    for line in lines:
        writer.writerow(
            [
                line.offer_id,
                line.packs,
                line.supplier_id or "",
                line.name or "",
                "" if line.quantity is None else line.quantity,
                line.unit or "",
                "" if line.total_rub is None else line.total_rub,
            ]
        )
    return buf.getvalue().encode("utf-8-sig")
