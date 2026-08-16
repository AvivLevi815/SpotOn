from datetime import datetime
from pathlib import Path

import pandas as pd

from src.db.schema import IMPORT_FILE_COLUMNS, TRANSACTION_COLUMNS


def build_dataset(
    parsed_by_file: dict[Path, tuple[int, list[dict]]],
    raw_dir: Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Assigns import_file_id per file and transaction_id per row (id
    assignment belongs to the storage layer, not the parsers).
    """

    import_file_rows = []
    transaction_rows = []

    for file_path in sorted(parsed_by_file):
        provider_id, rows = parsed_by_file[file_path]

        import_file_id = len(import_file_rows) + 1

        import_file_rows.append({
            "import_file_id": import_file_id,
            "provider_id": provider_id,
            "file_path": str(file_path.relative_to(raw_dir)),
            "ingested_at": datetime.now().isoformat(),
        })

        for row in rows:
            row = dict(row)
            row["import_file_id"] = import_file_id
            transaction_rows.append(row)

    for transaction_id, row in enumerate(transaction_rows, start=1):
        row["transaction_id"] = transaction_id

    transactions_df = pd.DataFrame(transaction_rows, columns=TRANSACTION_COLUMNS)
    import_files_df = pd.DataFrame(import_file_rows, columns=IMPORT_FILE_COLUMNS)

    return transactions_df, import_files_df


def save(transactions_df: pd.DataFrame, import_files_df: pd.DataFrame, db_dir: Path) -> None:
    db_dir.mkdir(parents=True, exist_ok=True)
    transactions_df.to_csv(db_dir / "transactions.csv", index=False)
    import_files_df.to_csv(db_dir / "import_files.csv", index=False)
