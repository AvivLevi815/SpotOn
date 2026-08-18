from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

from src.parsers.currency import currency_from_number_format


def parse(file_path: Path) -> list[dict]:
    """
    Scans the sheet for every repeated header row (a CAL statement can
    have one table per settlement currency, e.g. an ILS table plus a
    "charged in dollars" table) and reads data rows under each until the
    date column stops holding a real date. Returns canonical dict rows
    with no ids/project/phase fields — those are added later by the
    orchestrator, not the parser.
    """

    workbook = load_workbook(file_path, data_only=True)
    sheet = workbook[workbook.sheetnames[0]]

    rows = list(sheet.iter_rows())

    records = []
    i = 0
    while i < len(rows):
        if _is_header_row(rows[i]):
            i += 1
            while i < len(rows) and _is_data_row(rows[i]):
                records.append(_parse_data_row(rows[i]))
                i += 1
        else:
            i += 1

    return records


def _cell_text(cell) -> str:
    return "" if cell.value is None else str(cell.value)


def _is_header_row(row) -> bool:
    # Matches on "תאריך" (date) + "בית עסק" (merchant) rather than the full
    # header text, since CAL wraps the header cell text with embedded
    # newlines that vary slightly between files.
    return (
        len(row) >= 2
        and "תאריך" in _cell_text(row[0])
        and "בית עסק" in _cell_text(row[1])
    )


def _is_data_row(row) -> bool:
    # A row belongs to a table only if it has a real transaction date;
    # blank separators, section titles/totals, and the trailing legal
    # disclaimer all fail this check and end the table.
    return len(row) > 0 and isinstance(row[0].value, datetime)


def _parse_data_row(row) -> dict:
    date_cell, business_cell, original_cell, charged_cell = row[0], row[1], row[2], row[3]
    note_cell = row[6] if len(row) > 6 else None

    original_amount = float(original_cell.value)
    original_currency = currency_from_number_format(original_cell.number_format)

    if charged_cell.value is not None:
        charged_amount = float(charged_cell.value)
        charged_currency = currency_from_number_format(charged_cell.number_format)
    elif note_cell is not None and note_cell.value:
        # CAL leaves the charged-amount cell blank for a transaction it
        # hasn't finished settling yet — its own remarks column says so
        # (e.g. "עסקה בקליטה" / "הסכום לא סופי", "transaction in
        # processing" / "amount not final"), confirmed on real foreign-
        # currency purchases (FLIXBUS/JETSTAR AUSTRALIA, cal/2026/09.xlsx)
        # whose final ILS charge depends on a conversion CAL hasn't
        # locked in yet. The true charged amount is genuinely unknown,
        # not zero — NaN flows through fx.to_nis() as unresolved, the
        # same as a missing exchange rate, instead of silently
        # contributing 0 to every total this transaction is part of.
        charged_amount = float("nan")
        charged_currency = original_currency
    else:
        # A blank charged-amount cell with no remarks — confirmed on a
        # real recurring Bank Hapoalim card-fee row (דמי כרטיס), always
        # ILS, never accompanied by a note — means CAL charged exactly
        # the original amount with no separate conversion step worth
        # showing, not a zero charge.
        charged_amount = original_amount
        charged_currency = original_currency

    return {
        "date": date_cell.value,
        "business_name": _cell_text(business_cell).strip(),
        "original_amount": original_amount,
        "original_currency": original_currency,
        "charged_amount": charged_amount,
        "charged_currency": charged_currency,
        "is_cash": False,
        "source_row_number": date_cell.row,
    }
