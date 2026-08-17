import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS


@dataclass
class ParsedFileResult:
    file: Path
    provider_id: int
    statement_period: str
    rows: list[dict] | None
    error: str | None


def load(db_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Loads transactions.csv/imports.csv, or empty correctly-typed frames if a db_dir is fresh."""

    transactions_path = db_dir / "transactions.csv"
    imports_path = db_dir / "imports.csv"

    if transactions_path.exists():
        transactions_df = pd.read_csv(
            transactions_path,
            parse_dates=["date"],
            dtype={"import_id": "Int64"},
        )
        # Backfills any column added to the schema after this file was
        # last written (e.g. deleted_at), so an older db/ doesn't break.
        transactions_df = transactions_df.reindex(columns=TRANSACTION_COLUMNS)
    else:
        transactions_df = pd.DataFrame(columns=TRANSACTION_COLUMNS)
        transactions_df["import_id"] = transactions_df["import_id"].astype("Int64")

    if imports_path.exists():
        imports_df = pd.read_csv(
            imports_path,
            dtype={"import_id": "Int64", "superseded_by": "Int64"},
        )
        imports_df = imports_df.reindex(columns=IMPORT_COLUMNS)
    else:
        imports_df = pd.DataFrame(columns=IMPORT_COLUMNS)
        imports_df["import_id"] = imports_df["import_id"].astype("Int64")
        imports_df["superseded_by"] = imports_df["superseded_by"].astype("Int64")

    return transactions_df, imports_df


def merge(
    results: list[ParsedFileResult],
    existing_transactions_df: pd.DataFrame,
    existing_imports_df: pd.DataFrame,
    raw_dir: Path,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Assigns a new import_id per file (valid or failed) and, for valid
    imports, supersedes whatever import was previously active for the
    same (provider_id, statement_period) rather than deleting it —
    existing rows are only ever appended to or have superseded_by set,
    never dropped or otherwise mutated.
    """

    next_import_id = _next_id(existing_imports_df, "import_id")
    next_transaction_id = _next_id(existing_transactions_df, "transaction_id")

    active_by_statement = _active_statement_index(existing_imports_df)

    superseded_updates: dict[int, int] = {}
    new_import_rows = []
    new_transaction_rows = []

    for result in results:
        import_id = next_import_id
        next_import_id += 1

        raw_file = str(result.file.relative_to(raw_dir))
        imported_at = datetime.now().isoformat()

        if result.error is not None:
            new_import_rows.append({
                "import_id": import_id,
                "provider_id": result.provider_id,
                "statement_period": result.statement_period,
                "raw_file": raw_file,
                "imported_at": imported_at,
                "status": "failed",
                "error_message": result.error,
                "superseded_by": pd.NA,
                "deleted_at": pd.NA,
            })
            continue

        key = (result.provider_id, result.statement_period)
        previous_import_id = active_by_statement.get(key)
        if previous_import_id is not None:
            superseded_updates[previous_import_id] = import_id

        active_by_statement[key] = import_id

        new_import_rows.append({
            "import_id": import_id,
            "provider_id": result.provider_id,
            "statement_period": result.statement_period,
            "raw_file": raw_file,
            "imported_at": imported_at,
            "status": "valid",
            "error_message": pd.NA,
            "superseded_by": pd.NA,
            "deleted_at": pd.NA,
        })

        for row in result.rows:
            row = dict(row)
            row["import_id"] = import_id
            new_transaction_rows.append(row)

    for row in new_transaction_rows:
        row["transaction_id"] = next_transaction_id
        next_transaction_id += 1

    imports_df = existing_imports_df.copy()
    for old_import_id, new_import_id in superseded_updates.items():
        imports_df.loc[imports_df["import_id"] == old_import_id, "superseded_by"] = new_import_id

    imports_df = pd.concat(
        [imports_df, pd.DataFrame(new_import_rows, columns=IMPORT_COLUMNS)],
        ignore_index=True,
    )
    transactions_df = pd.concat(
        [existing_transactions_df, pd.DataFrame(new_transaction_rows, columns=TRANSACTION_COLUMNS)],
        ignore_index=True,
    )

    imports_df["import_id"] = imports_df["import_id"].astype("Int64")
    imports_df["superseded_by"] = imports_df["superseded_by"].astype("Int64")
    transactions_df["import_id"] = transactions_df["import_id"].astype("Int64")

    return transactions_df, imports_df


def _next_id(df: pd.DataFrame, column: str) -> int:
    """Next sequential id for column: 1 if df has none yet, else its current max + 1."""

    if df.empty or df[column].isna().all():
        return 1
    return int(df[column].max()) + 1


def _active_statement_index(imports_df: pd.DataFrame) -> dict[tuple[int, str], int]:
    """Maps each (provider_id, statement_period) to its currently-active (valid, non-superseded) import_id."""

    active = imports_df[(imports_df["status"] == "valid") & imports_df["superseded_by"].isna()]

    return {
        (int(row.provider_id), row.statement_period): int(row.import_id)
        for row in active.itertuples()
    }


def save(transactions_df: pd.DataFrame, imports_df: pd.DataFrame, db_dir: Path) -> None:
    db_dir.mkdir(parents=True, exist_ok=True)

    atomic_write_csv(transactions_df, db_dir / "transactions.csv")
    atomic_write_csv(imports_df, db_dir / "imports.csv")


def atomic_write_csv(df: pd.DataFrame, path: Path) -> None:
    """Writes to a .tmp sibling then os.replace()s it onto path, so a crash mid-write never leaves a half-written file."""

    tmp_path = path.with_name(f".{path.name}.tmp")
    df.to_csv(tmp_path, index=False)
    os.replace(tmp_path, path)


def load_active_transactions(db_dir: Path) -> pd.DataFrame:
    """Transactions belonging only to currently-active (valid, non-superseded) imports."""

    transactions_df, imports_df = load(db_dir)

    active_import_ids = imports_df.loc[
        (imports_df["status"] == "valid") & imports_df["superseded_by"].isna(),
        "import_id",
    ]

    return transactions_df[
        transactions_df["import_id"].isin(active_import_ids)
    ].reset_index(drop=True)


def delete_import(db_dir: Path, import_id: int) -> None:
    """
    Hard-deletes every transaction row belonging to import_id and marks
    that import "deleted" with a timestamp, rather than removing the
    import row itself — the only hard-delete in this system, so the
    import log still shows "this statement existed and was removed on X"
    even though its financial data is gone. superseded_by is left as-is:
    deleting the active import for a statement just leaves that statement
    with no active import until something new is ingested for it.
    """

    transactions_df, imports_df = load(db_dir)

    transactions_df = transactions_df[transactions_df["import_id"] != import_id].reset_index(drop=True)

    # A deleted_at column with no deletions yet is read back as float64
    # (all-NaN); cast to object first so a string can be assigned into it.
    imports_df["status"] = imports_df["status"].astype(object)
    imports_df["deleted_at"] = imports_df["deleted_at"].astype(object)

    imports_df.loc[imports_df["import_id"] == import_id, "status"] = "deleted"
    imports_df.loc[imports_df["import_id"] == import_id, "deleted_at"] = datetime.now().isoformat()

    save(transactions_df, imports_df, db_dir)
