import pytest
from openpyxl import Workbook

CAL_HEADER = [
    "תאריך\nעסקה",
    "שם בית עסק",
    "סכום\nעסקה",
    "סכום\nחיוב",
    "סוג\nעסקה",
    "ענף",
    "הערות",
]

ISRACARD_HEADER = [
    "תאריך רכישה",
    "שם בית עסק",
    "סכום עסקה",
    "מטבע עסקה",
    "סכום חיוב",
    "מטבע חיוב",
    "מס' שובר",
    "פירוט נוסף",
]


def _write_row(ws, row_idx, values):
    for col_idx, value in enumerate(values, start=1):
        ws.cell(row=row_idx, column=col_idx, value=value)


def _set_format(ws, row_idx, col_idx, number_format):
    ws.cell(row=row_idx, column=col_idx).number_format = number_format


@pytest.fixture
def make_cal_workbook(tmp_path):
    """
    Builds a synthetic CAL-shaped workbook from a list of sections, each
    optionally preceded by a foreign-currency section title (mirroring
    "עסקאות שחויבו בדולר"), followed by a repeated header row and data
    rows. A trailing legal-disclaimer footer row is always appended.
    """

    def _make(sections, filename="cal.xlsx"):
        wb = Workbook()
        ws = wb.active
        ws.title = "הפועלים 286-39672"

        row_idx = 1
        for section in sections:
            if section.get("section_title"):
                _write_row(ws, row_idx, [section["section_title"]])
                row_idx += 1
                _write_row(ws, row_idx, ["עסקאות לחיוב ב-01/01/2026: 0"])
                row_idx += 1

            _write_row(ws, row_idx, CAL_HEADER)
            row_idx += 1

            for row in section["rows"]:
                _write_row(ws, row_idx, [
                    row["date"],
                    row["business_name"],
                    row["original_amount"],
                    row.get("charged_amount"),
                    row.get("transaction_type", "רגילה"),
                    row.get("category"),
                    row.get("note"),
                ])
                _set_format(ws, row_idx, 3, row["original_format"])
                if row.get("charged_amount") is not None:
                    _set_format(ws, row_idx, 4, row["charged_format"])
                row_idx += 1

            row_idx += 1

        _write_row(ws, row_idx, [
            "את המידע המלא על כל עסקה אפשר למצוא באתר ובאפליקציית כאל"
        ])

        path = tmp_path / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(path)
        return path

    return _make


@pytest.fixture
def make_isracard_workbook(tmp_path):
    """
    Builds a synthetic Isracard-shaped workbook: metadata rows, a header
    row at a non-zero offset, data rows, a totals row, and a trailing
    legal-disclaimer footer row.
    """

    def _make(rows, filename="isracard.xlsx"):
        wb = Workbook()
        ws = wb.active
        ws.title = "פירוט עסקאות"

        _write_row(ws, 2, ["פירוט עסקאות", None, "ינואר 2026"])
        _write_row(ws, 5, ["פלטינה מסטרקארד - 0000"])
        _write_row(ws, 9, ["עסקאות למועד חיוב"])
        _write_row(ws, 10, ISRACARD_HEADER)

        row_idx = 11
        for row in rows:
            _write_row(ws, row_idx, [
                row["date"],
                row["business_name"],
                row["original_amount"],
                row["original_currency"],
                row["charged_amount"],
                row["charged_currency"],
                row.get("voucher"),
                row.get("extra"),
            ])
            row_idx += 1

        _write_row(ws, row_idx, [
            None, 'סה"כ לחיוב החודש בכרטיס בש"ח', None, None, 0, "₪"
        ])
        row_idx += 2
        _write_row(ws, row_idx, [
            'תנאים משפטיים\nהנתונים במסך זה אינם סופיים'
        ])

        path = tmp_path / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(path)
        return path

    return _make
