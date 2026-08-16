from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from src.parsers.currency import currency_from_symbol

_DATE_FORMAT = "%d.%m.%y"


def parse(file_path: Path) -> list[dict]:
    workbook = load_workbook(file_path, data_only=True)
    sheet = workbook[workbook.sheetnames[0]]

    rows = list(sheet.iter_rows())

    records = []
    i = 0
    while i < len(rows):
        if _is_header_row(rows[i]):
            i += 1
            while i < len(rows) and _parse_date(rows[i][0].value) is not None:
                records.append(_parse_data_row(rows[i]))
                i += 1
        else:
            i += 1

    return records


def _cell_text(cell) -> str:
    return "" if cell.value is None else str(cell.value)


def _is_header_row(row) -> bool:
    return (
        len(row) >= 2
        and "תאריך" in _cell_text(row[0])
        and "בית עסק" in _cell_text(row[1])
    )


def _parse_date(value):
    if not isinstance(value, str):
        return None

    try:
        return datetime.strptime(value.strip(), _DATE_FORMAT)
    except ValueError:
        return None


def _parse_data_row(row) -> dict:
    date_cell, business_cell = row[0], row[1]
    original_amount_cell, original_currency_cell = row[2], row[3]
    charged_amount_cell, charged_currency_cell = row[4], row[5]

    return {
        "date": _parse_date(date_cell.value),
        "business_name": _cell_text(business_cell).strip(),
        "original_amount": float(original_amount_cell.value),
        "original_currency": currency_from_symbol(original_currency_cell.value),
        "charged_amount": float(charged_amount_cell.value),
        "charged_currency": currency_from_symbol(charged_currency_cell.value),
        "is_cash": False,
        "source_row_number": date_cell.row,
    }
