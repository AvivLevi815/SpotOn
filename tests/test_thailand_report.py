from datetime import datetime

import pandas as pd
import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import fx
from src.reports import thailand


def _transaction(transaction_id, import_id, phase_id, original_currency, original_amount,
                  charged_currency, charged_amount, date_):
    return {
        "project_id": 1 if phase_id else 0,
        "phase_id": phase_id,
        "phase_confidence": 1.0 if phase_id else 0.0,
        "transaction_id": transaction_id,
        "date": date_,
        "original_amount": original_amount,
        "original_currency": original_currency,
        "charged_amount": charged_amount,
        "charged_currency": charged_currency,
        "business_name": "TEST",
        "is_cash": False,
        "import_id": import_id,
        "credit_card_enum": 0,
        "source_row_number": transaction_id,
    }


@pytest.fixture
def seeded_db(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [
        fx.ExchangeRate(currency="USD", rate_date=datetime(2026, 2, 1).date(), rate_to_ils=3.7),
    ])

    transactions = [
        # Superseded Thailand row: must be excluded via import status, not phase filtering.
        _transaction(1, 1, 1, "ILS", 50.0, "ILS", 50.0, datetime(2026, 2, 1)),
        # Active ILS Thailand row.
        _transaction(2, 2, 1, "THB", 500.0, "ILS", 60.0, datetime(2026, 2, 1)),
        # Active USD Thailand row with a resolvable rate.
        _transaction(3, 2, 1, "THB", 100.0, "USD", 10.0, datetime(2026, 2, 1)),
        # Active EUR Thailand row with no rate populated: unresolved.
        _transaction(4, 2, 1, "EUR", 20.0, "EUR", 20.0, datetime(2026, 2, 1)),
        # Active non-Thailand row: must be excluded via phase filtering.
        _transaction(5, 2, 0, "ILS", 30.0, "ILS", 30.0, datetime(2026, 5, 1)),
    ]
    transactions_df = pd.DataFrame(transactions, columns=TRANSACTION_COLUMNS)

    imports = [
        {
            "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
            "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
            "status": "valid", "error_message": pd.NA, "superseded_by": 2,
        },
        {
            "import_id": 2, "provider_id": 0, "statement_period": "2026-02",
            "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-02T00:00:00",
            "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA,
        },
    ]
    imports_df = pd.DataFrame(imports, columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)

    return db_dir


def test_total_nis_sums_only_resolved_active_thailand_transactions(seeded_db):
    report = thailand.thailand_report(seeded_db)

    # ILS row (60.0) + USD row (10.0 * 3.7 = 37.0) = 97.0
    assert report["total_nis"] == pytest.approx(97.0)


def test_included_and_excluded_counts(seeded_db):
    report = thailand.thailand_report(seeded_db)

    assert report["included_count"] == 2
    assert report["excluded_count"] == 1
    assert report["unresolved_transaction_ids"] == [4]


def test_superseded_and_non_thailand_rows_are_not_counted(seeded_db):
    report = thailand.thailand_report(seeded_db)

    assert report["included_count"] + report["excluded_count"] == 3


def test_currency_breakdowns(seeded_db):
    report = thailand.thailand_report(seeded_db)

    assert report["totals_by_original_currency"]["THB"] == {"count": 2, "total": 600.0}
    assert report["totals_by_original_currency"]["EUR"] == {"count": 1, "total": 20.0}
    assert report["totals_by_charged_currency"]["ILS"] == {"count": 1, "total": 60.0}
    assert report["totals_by_charged_currency"]["USD"] == {"count": 1, "total": 10.0}
    assert report["totals_by_charged_currency"]["EUR"] == {"count": 1, "total": 20.0}
