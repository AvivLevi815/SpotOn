from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from src.parsers.currency import currency_from_symbol, resolve_yen_symbol

_DATE_FORMAT = "%d.%m.%y"


def parse(file_path: Path) -> list[dict]:
    """
    Finds the single header row and reads data rows under it until a row's
    date column stops parsing as a DD.MM.YY date (the totals row and the
    trailing legal-disclaimer text both fail this check). Returns
    canonical dict rows with no ids/project/phase fields — those are
    added later by the orchestrator, not the parser.
    """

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
    # Matches on "תאריך" (date) + "בית עסק" (merchant) column text rather
    # than the exact header string, for the same robustness reason as
    # src/parsers/cal.py.
    return (
        len(row) >= 2
        and "תאריך" in _cell_text(row[0])
        and "בית עסק" in _cell_text(row[1])
    )


def _parse_date(value):
    """Returns None (not a raised error) for anything that isn't a DD.MM.YY string — used as the data-row/table-end check."""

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

    original_amount = float(original_amount_cell.value)
    charged_amount = float(charged_amount_cell.value)
    charged_currency = currency_from_symbol(charged_currency_cell.value)

    # "¥" is genuinely ambiguous between JPY and CNY (real statements have
    # used it for both) and can't be resolved by a static symbol lookup —
    # it's disambiguated per-row from the issuer's own implied rate instead.
    original_symbol = _cell_text(original_currency_cell).strip()
    if original_symbol == "¥":
        original_currency = resolve_yen_symbol(original_amount, charged_amount, charged_currency)
    else:
        original_currency = currency_from_symbol(original_symbol)

    return {
        "date": _parse_date(date_cell.value),
        "business_name": _cell_text(business_cell).strip(),
        "original_amount": original_amount,
        "original_currency": original_currency,
        "charged_amount": charged_amount,
        "charged_currency": charged_currency,
        "is_cash": False,
        "source_row_number": date_cell.row,
    }
