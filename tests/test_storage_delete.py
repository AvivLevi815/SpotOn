import pandas as pd
import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS


def _transaction(transaction_id: int, import_id: int) -> dict:
    return {
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0,
        "transaction_id": transaction_id, "date": "2026-02-01",
        "original_amount": 10.0, "original_currency": "ILS",
        "charged_amount": 10.0, "charged_currency": "ILS",
        "business_name": "TEST", "is_cash": False,
        "import_id": import_id, "credit_card_enum": 0, "source_row_number": transaction_id,
    }


def _import_row(import_id: int, statement_period: str, superseded_by=None) -> dict:
    return {
        "import_id": import_id, "provider_id": 0, "statement_period": statement_period,
        "raw_file": f"cal/2026/{statement_period[-2:]}.xlsx", "imported_at": "2026-02-01T00:00:00",
        "status": "valid", "error_message": pd.NA,
        "superseded_by": superseded_by if superseded_by is not None else pd.NA,
        "deleted_at": pd.NA,
    }


@pytest.fixture
def seeded_db(tmp_path):
    transactions = [
        _transaction(1, 1),
        _transaction(2, 1),
        _transaction(3, 2),
    ]
    transactions_df = pd.DataFrame(transactions, columns=TRANSACTION_COLUMNS)

    imports = [
        _import_row(1, "2026-02", superseded_by=None),  # active
        _import_row(2, "2026-03", superseded_by=None),  # active, different statement
    ]
    imports_df = pd.DataFrame(imports, columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)
    return db_dir


def test_delete_import_hard_deletes_only_its_transactions(seeded_db):
    storage.delete_import(seeded_db, import_id=1)

    transactions_df, _ = storage.load(seeded_db)

    assert sorted(transactions_df["transaction_id"]) == [3]


def test_delete_import_marks_status_and_timestamp(seeded_db):
    storage.delete_import(seeded_db, import_id=1)

    _, imports_df = storage.load(seeded_db)
    deleted_row = imports_df.loc[imports_df["import_id"] == 1].iloc[0]

    assert deleted_row["status"] == "deleted"
    assert pd.notna(deleted_row["deleted_at"])


def test_delete_import_leaves_other_imports_untouched(seeded_db):
    storage.delete_import(seeded_db, import_id=1)

    _, imports_df = storage.load(seeded_db)
    other_row = imports_df.loc[imports_df["import_id"] == 2].iloc[0]

    assert other_row["status"] == "valid"
    assert pd.isna(other_row["deleted_at"])


def test_delete_import_works_on_a_pre_deleted_at_schema_imports_csv(tmp_path):
    # Simulates a real db/imports.csv written before the deleted_at column
    # existed: storage.load() must backfill it rather than KeyError.
    db_dir = tmp_path / "db"
    db_dir.mkdir()

    pd.DataFrame(
        [_transaction(1, 1)], columns=TRANSACTION_COLUMNS,
    ).to_csv(db_dir / "transactions.csv", index=False)

    legacy_columns = [c for c in IMPORT_COLUMNS if c != "deleted_at"]
    pd.DataFrame(
        [{k: v for k, v in _import_row(1, "2026-02").items() if k != "deleted_at"}],
        columns=legacy_columns,
    ).to_csv(db_dir / "imports.csv", index=False)

    storage.delete_import(db_dir, import_id=1)

    transactions_df, imports_df = storage.load(db_dir)
    assert transactions_df.empty
    assert imports_df.iloc[0]["status"] == "deleted"
    assert pd.notna(imports_df.iloc[0]["deleted_at"])


def test_deleting_a_superseded_import_does_not_touch_the_active_one(tmp_path):
    transactions = [_transaction(1, 1), _transaction(2, 2)]
    transactions_df = pd.DataFrame(transactions, columns=TRANSACTION_COLUMNS)

    imports = [
        _import_row(1, "2026-02", superseded_by=2),  # historical
        _import_row(2, "2026-02", superseded_by=None),  # active replacement
    ]
    imports_df = pd.DataFrame(imports, columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)

    storage.delete_import(db_dir, import_id=1)

    transactions_df, imports_df = storage.load(db_dir)
    assert sorted(transactions_df["transaction_id"]) == [2]

    active_row = imports_df.loc[imports_df["import_id"] == 2].iloc[0]
    assert active_row["status"] == "valid"
    assert pd.isna(active_row["deleted_at"])
