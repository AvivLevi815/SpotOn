from datetime import datetime
from pathlib import Path

import pandas as pd

from src.db import storage

RAW_DIR = Path("data/raw")


def _row(business_name: str, amount: float = 10.0) -> dict:
    return {
        "project_id": 0,
        "phase_id": 0,
        "phase_confidence": 0.0,
        "date": datetime(2026, 7, 1),
        "original_amount": amount,
        "original_currency": "ILS",
        "charged_amount": amount,
        "charged_currency": "ILS",
        "business_name": business_name,
        "is_cash": False,
        "credit_card_enum": 0,
        "source_row_number": 5,
    }


def _result(period: str, rows=None, error=None, provider_id=0, month="07"):
    return storage.ParsedFileResult(
        file=RAW_DIR / "cal" / period.split("-")[0] / f"{month}.xlsx",
        provider_id=provider_id,
        statement_period=period,
        rows=rows,
        error=error,
    )


def _empty(tmp_path):
    return storage.load(tmp_path / "unused")


def test_first_import_creates_active_transactions(tmp_path):
    existing_tx, existing_imp = _empty(tmp_path)

    transactions_df, imports_df = storage.merge(
        [_result("2026-07", rows=[_row("A"), _row("B")])],
        existing_tx, existing_imp, RAW_DIR,
    )

    assert len(transactions_df) == 2
    assert (transactions_df["import_id"] == 1).all()

    assert len(imports_df) == 1
    assert imports_df.iloc[0]["status"] == "valid"
    assert pd.isna(imports_df.iloc[0]["superseded_by"])


def test_reimporting_same_statement_supersedes(tmp_path):
    existing_tx, existing_imp = _empty(tmp_path)
    transactions_df, imports_df = storage.merge(
        [_result("2026-07", rows=[_row("A")])], existing_tx, existing_imp, RAW_DIR,
    )

    transactions_df, imports_df = storage.merge(
        [_result("2026-07", rows=[_row("A-fixed")])], transactions_df, imports_df, RAW_DIR,
    )

    assert len(transactions_df) == 2
    assert len(imports_df) == 2

    old_import = imports_df.iloc[0]
    new_import = imports_df.iloc[1]

    assert old_import["status"] == "valid"
    assert old_import["superseded_by"] == new_import["import_id"]
    assert pd.isna(new_import["superseded_by"])

    active_rows = transactions_df[transactions_df["import_id"] == new_import["import_id"]]
    assert list(active_rows["business_name"]) == ["A-fixed"]


def test_two_different_periods_both_stay_active(tmp_path):
    existing_tx, existing_imp = _empty(tmp_path)

    transactions_df, imports_df = storage.merge(
        [
            _result("2026-06", rows=[_row("JUNE")], month="06"),
            _result("2026-07", rows=[_row("JULY")], month="07"),
        ],
        existing_tx, existing_imp, RAW_DIR,
    )

    assert len(transactions_df) == 2
    assert len(imports_df) == 2
    assert (imports_df["status"] == "valid").all()
    assert imports_df["superseded_by"].isna().all()


def test_failed_import_does_not_touch_active_dataset(tmp_path):
    existing_tx, existing_imp = _empty(tmp_path)
    transactions_df, imports_df = storage.merge(
        [_result("2026-07", rows=[_row("A")])], existing_tx, existing_imp, RAW_DIR,
    )

    new_transactions_df, new_imports_df = storage.merge(
        [_result("2026-07", rows=None, error="parser exploded")],
        transactions_df, imports_df, RAW_DIR,
    )

    # Prior active transactions/import are byte-for-byte untouched.
    assert len(new_transactions_df) == 1
    assert list(new_transactions_df["business_name"]) == ["A"]
    assert new_imports_df.iloc[0]["status"] == "valid"
    assert pd.isna(new_imports_df.iloc[0]["superseded_by"])

    failed_import = new_imports_df.iloc[1]
    assert failed_import["status"] == "failed"
    assert failed_import["error_message"] == "parser exploded"
    assert pd.isna(failed_import["superseded_by"])


def test_no_duplicate_active_import_per_statement(tmp_path):
    existing_tx, existing_imp = _empty(tmp_path)
    transactions_df, imports_df = storage.merge(
        [_result("2026-07", rows=[_row("A")])], existing_tx, existing_imp, RAW_DIR,
    )
    transactions_df, imports_df = storage.merge(
        [_result("2026-07", rows=[_row("B")])], transactions_df, imports_df, RAW_DIR,
    )
    transactions_df, imports_df = storage.merge(
        [_result("2026-07", rows=[_row("C")])], transactions_df, imports_df, RAW_DIR,
    )

    active = imports_df[
        (imports_df["status"] == "valid") & imports_df["superseded_by"].isna()
    ]
    active_for_statement = active[
        (active["provider_id"] == 0) & (active["statement_period"] == "2026-07")
    ]

    assert len(active_for_statement) == 1
