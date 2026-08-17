from pathlib import Path
import pandas as pd
import warnings
from openpyxl import load_workbook

warnings.filterwarnings(

    "ignore",

    message="Workbook contains no default style"

)

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "data" / "raw"


def inspect_cell_formats(path):
    """Dumps openpyxl's cell.number_format for every numeric cell — CAL's currency is only visible here, not in the raw value."""

    wb = load_workbook(path)

    for sheet in wb.sheetnames:

        ws = wb[sheet]

        print("\nCurrency formats:")

        for row in ws.iter_rows():

            for cell in row:

                if isinstance(cell.value, (int, float)):
                    print(
                        cell.coordinate,
                        cell.value,
                        cell.number_format
                    )
def inspect_excel(path: Path):
    """Prints sheet names/shapes, the first 20 rows, and any row matching a financial-keyword — for exploring a new/unfamiliar statement layout."""

    print("=" * 80)
    print(f"FILE: {path}")
    print("=" * 80)
    inspect_cell_formats(path)
    excel = pd.ExcelFile(path)

    print("\nSheets:")
    for sheet in excel.sheet_names:
        print(f" - {sheet}")

        df = pd.read_excel(
            path,
            sheet_name=sheet,
            header=None
        )

        print("\nShape:")
        print(df.shape)

        print("\nFirst 20 rows:")
        print(df.head(20).to_string())

        print("\nRows containing keywords:")

        keywords = [
            "עסקאות",
            "חיוב",
            "דולר",
            "תאריך",
            "סכום",
            "בית עסק",
        ]

        for idx, row in df.iterrows():
            row_text = " ".join(
                str(x) for x in row.values
            )

            if any(k in row_text for k in keywords):
                print(
                    f"Row {idx}: {row_text}"
                )

        print("\n" + "-" * 80)


def find_provider_file(provider):
    files = list(
        (RAW_DIR / provider).rglob("*")
    )

    files = [
        f for f in files
        if f.suffix.lower() in [
            ".xlsx",
            ".xls"
        ]
    ]

    if not files:
        raise RuntimeError(
            f"No files found for {provider}"
        )

    return files[0]

def main():

    cal_file = find_provider_file("cal")
    isracard_file = find_provider_file("isracard")

    inspect_excel(cal_file)
    inspect_excel(isracard_file)


if __name__ == "__main__":
    main()