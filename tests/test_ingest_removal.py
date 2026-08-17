from datetime import datetime as real_datetime

import pandas as pd
import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.pipelines import ingestAll


class _FrozenDatetime:
    @staticmethod
    def now():
        return real_datetime(2026, 1, 1, 12, 0, 0)


def _transaction(transaction_id: int, import_id: int) -> dict:
    return {
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0,
        "transaction_id": transaction_id, "date": "2026-02-01",
        "original_amount": 10.0, "original_currency": "ILS",
        "charged_amount": 10.0, "charged_currency": "ILS",
        "business_name": "TEST", "is_cash": False,
        "import_id": import_id, "credit_card_enum": 0, "source_row_number": transaction_id,
    }


def _import_row(import_id: int, raw_file: str, superseded_by=None) -> dict:
    return {
        "import_id": import_id, "provider_id": 0, "statement_period": "2026-02",
        "raw_file": raw_file, "imported_at": "2026-02-01T00:00:00",
        "status": "valid", "error_message": pd.NA,
        "superseded_by": superseded_by if superseded_by is not None else pd.NA,
        "deleted_at": pd.NA,
    }


def test_archive_raw_file_moves_and_renames(tmp_path):
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    archive_dir = tmp_path / "archive"

    file = raw_dir / "03.xlsx"
    file.write_text("dummy content")

    archived_path = ingestAll.archive_raw_file(file, archive_dir)

    assert not file.exists()
    assert archived_path.exists()
    assert archived_path.parent == archive_dir
    assert archived_path.name.startswith("03_deleted_")
    assert archived_path.suffix == ".xlsx"


def test_archive_raw_file_avoids_collisions(tmp_path, monkeypatch):
    monkeypatch.setattr(ingestAll, "datetime", _FrozenDatetime)

    archive_dir = tmp_path / "archive"
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()

    file1 = raw_dir / "03.xlsx"
    file1.write_text("first")
    archived1 = ingestAll.archive_raw_file(file1, archive_dir)

    file2 = raw_dir / "03.xlsx"
    file2.write_text("second")
    archived2 = ingestAll.archive_raw_file(file2, archive_dir)

    assert archived1 != archived2
    assert archived1.name == "03_deleted_20260101_120000_001.xlsx"
    assert archived2.name == "03_deleted_20260101_120000_002.xlsx"


def test_remove_import_archives_the_active_file(tmp_path):
    raw_dir = tmp_path / "raw"
    (raw_dir / "cal" / "2026").mkdir(parents=True)
    archive_dir = tmp_path / "archive"
    db_dir = tmp_path / "db"

    raw_file = raw_dir / "cal" / "2026" / "02.xlsx"
    raw_file.write_text("content")

    transactions_df = pd.DataFrame([_transaction(1, 1)], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([_import_row(1, "cal/2026/02.xlsx")], columns=IMPORT_COLUMNS)
    storage.save(transactions_df, imports_df, db_dir)

    ingestAll.remove_import(db_dir, raw_dir, archive_dir, import_id=1)

    assert not raw_file.exists()
    assert len(list(archive_dir.glob("02_deleted_*"))) == 1

    transactions_df, imports_df = storage.load(db_dir)
    assert transactions_df.empty
    assert imports_df.iloc[0]["status"] == "deleted"


def test_remove_import_does_not_archive_a_superseded_entry(tmp_path):
    raw_dir = tmp_path / "raw"
    (raw_dir / "cal" / "2026").mkdir(parents=True)
    archive_dir = tmp_path / "archive"
    db_dir = tmp_path / "db"

    # The current file on disk belongs to the ACTIVE import (id=2); the
    # historical import (id=1) shares the same raw_file path, but its
    # original bytes were already overwritten by the reupload.
    raw_file = raw_dir / "cal" / "2026" / "02.xlsx"
    raw_file.write_text("newer content")

    transactions_df = pd.DataFrame([_transaction(1, 1), _transaction(2, 2)], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([
        _import_row(1, "cal/2026/02.xlsx", superseded_by=2),
        _import_row(2, "cal/2026/02.xlsx"),
    ], columns=IMPORT_COLUMNS)
    storage.save(transactions_df, imports_df, db_dir)

    ingestAll.remove_import(db_dir, raw_dir, archive_dir, import_id=1)

    # The still-active import's file must be untouched, nothing archived.
    assert raw_file.exists()
    assert not archive_dir.exists() or not list(archive_dir.glob("*"))

    transactions_df, imports_df = storage.load(db_dir)
    assert sorted(transactions_df["transaction_id"]) == [2]
    assert imports_df.loc[imports_df["import_id"] == 1].iloc[0]["status"] == "deleted"
    assert imports_df.loc[imports_df["import_id"] == 2].iloc[0]["status"] == "valid"


def test_remove_import_active_but_file_already_missing_does_not_crash(tmp_path):
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    archive_dir = tmp_path / "archive"
    db_dir = tmp_path / "db"

    transactions_df = pd.DataFrame([_transaction(1, 1)], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([_import_row(1, "cal/2026/02.xlsx")], columns=IMPORT_COLUMNS)
    storage.save(transactions_df, imports_df, db_dir)

    ingestAll.remove_import(db_dir, raw_dir, archive_dir, import_id=1)

    transactions_df, imports_df = storage.load(db_dir)
    assert transactions_df.empty
    assert imports_df.iloc[0]["status"] == "deleted"
