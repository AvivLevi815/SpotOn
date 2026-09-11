from datetime import datetime

import pandas as pd
import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import fx, phases
from src.reports import phase_report as phase_report_module

THAILAND_PHASE_ID = 1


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
        # Superseded row in the phase: must be excluded via import status, not phase filtering.
        _transaction(1, 1, THAILAND_PHASE_ID, "ILS", 50.0, "ILS", 50.0, datetime(2026, 2, 1)),
        # Active ILS row in the phase.
        _transaction(2, 2, THAILAND_PHASE_ID, "THB", 500.0, "ILS", 60.0, datetime(2026, 2, 1)),
        # Active USD row in the phase with a resolvable rate.
        _transaction(3, 2, THAILAND_PHASE_ID, "THB", 100.0, "USD", 10.0, datetime(2026, 2, 1)),
        # Active EUR row in the phase with no rate populated: unresolved.
        _transaction(4, 2, THAILAND_PHASE_ID, "EUR", 20.0, "EUR", 20.0, datetime(2026, 2, 1)),
        # Active row outside the phase: must be excluded via phase filtering.
        _transaction(5, 2, 0, "ILS", 30.0, "ILS", 30.0, datetime(2026, 5, 1)),
    ]
    transactions_df = pd.DataFrame(transactions, columns=TRANSACTION_COLUMNS)

    imports = [
        {
            "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
            "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
            "status": "valid", "error_message": pd.NA, "superseded_by": 2, "deleted_at": pd.NA,
        },
        {
            "import_id": 2, "provider_id": 0, "statement_period": "2026-02",
            "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-02T00:00:00",
            "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
        },
    ]
    imports_df = pd.DataFrame(imports, columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)

    phases.save_phases([
        phases.Phase(
            # Narrow on purpose: transaction_id 5's date (May 2026) must be
            # excluded via genuine date-range mismatch, not merely because
            # its stored phase_id happens to be 0 — apply_overrides()
            # recomputes phase membership from these dates on every load.
            phase_id=THAILAND_PHASE_ID, project_id=1, name="Thailand",
            start_date=datetime(2026, 1, 16).date(), end_date=datetime(2026, 2, 26).date(),
        ),
    ], db_dir)

    return db_dir


def _report(db_dir):
    return phase_report_module.phase_report(db_dir, THAILAND_PHASE_ID)


def test_total_nis_sums_only_resolved_active_phase_transactions(seeded_db):
    report = _report(seeded_db)

    # ILS row (60.0) + USD row (10.0 * 3.7 = 37.0) = 97.0
    assert report["total_nis"] == pytest.approx(97.0)


def test_included_and_excluded_counts(seeded_db):
    report = _report(seeded_db)

    assert report["included_count"] == 2
    assert report["excluded_count"] == 1
    assert report["unresolved_transaction_ids"] == [4]
    # Row 4 is unresolved for lacking a EUR rate, not for being pending.
    assert report["pending_count"] == 0


def test_pending_transaction_counted_distinctly(seeded_db):
    transactions_df, imports_df = storage.load(seeded_db)
    pending_row = _transaction(6, 2, THAILAND_PHASE_ID, "AUD", 40.0, "AUD", float("nan"), datetime(2026, 2, 3))
    transactions_df = pd.concat(
        [transactions_df, pd.DataFrame([pending_row], columns=TRANSACTION_COLUMNS)], ignore_index=True,
    )
    storage.save(transactions_df, imports_df, seeded_db)

    report = _report(seeded_db)

    assert report["pending_count"] == 1
    assert report["excluded_count"] == 2
    assert 6 in report["unresolved_transaction_ids"]


def test_superseded_and_other_phase_rows_are_not_counted(seeded_db):
    report = _report(seeded_db)

    assert report["included_count"] + report["excluded_count"] == 3


def test_currency_breakdowns(seeded_db):
    report = _report(seeded_db)

    assert report["totals_by_original_currency"]["THB"] == {"count": 2, "total": 600.0}
    assert report["totals_by_original_currency"]["EUR"] == {"count": 1, "total": 20.0}
    assert report["totals_by_charged_currency"]["ILS"] == {"count": 1, "total": 60.0}
    assert report["totals_by_charged_currency"]["USD"] == {"count": 1, "total": 10.0}
    assert report["totals_by_charged_currency"]["EUR"] == {"count": 1, "total": 20.0}


def test_override_moves_a_transaction_out_of_the_phase(seeded_db):
    baseline = _report(seeded_db)

    # transaction_id 2 is the active ILS row in the phase (charged_amount 60.0).
    phases.upsert_override(
        seeded_db, provider_id=0, statement_period="2026-02", source_row_number=2,
        project_id=0, phase_id=0,
    )

    report = _report(seeded_db)

    assert report["total_nis"] == pytest.approx(baseline["total_nis"] - 60.0)
    assert report["included_count"] == baseline["included_count"] - 1


def test_cached_rate_resolves_a_previously_unresolved_transaction(seeded_db):
    # transaction_id 4 (EUR, 20.0) is unresolved against the static table.
    # A rate sitting in db/fx_rate_cache.csv — what ensure_rates_cached
    # would have written at ingest time — must resolve it too, not just
    # a rate hardcoded in fx.EXCHANGE_RATES.
    baseline = _report(seeded_db)
    fx._upsert_cache_row(seeded_db, "EUR", datetime(2026, 2, 1).date(), 4.0, datetime(2026, 2, 1).date())

    report = _report(seeded_db)

    assert report["total_nis"] == pytest.approx(baseline["total_nis"] + 20.0 * 4.0)
    assert report["included_count"] == baseline["included_count"] + 1
    assert 4 not in report["unresolved_transaction_ids"]


def test_override_moves_a_transaction_into_the_phase(seeded_db):
    baseline = _report(seeded_db)

    # transaction_id 5 is the active out-of-phase ILS row (charged_amount
    # 30.0). Its import (import_id=2) has statement_period "2026-02" even
    # though the transaction's own date is in May — statement_period comes
    # from the import, not the transaction date.
    phases.upsert_override(
        seeded_db, provider_id=0, statement_period="2026-02", source_row_number=5,
        project_id=1, phase_id=THAILAND_PHASE_ID,
    )

    report = _report(seeded_db)

    assert report["total_nis"] == pytest.approx(baseline["total_nis"] + 30.0)
    assert report["included_count"] == baseline["included_count"] + 1
