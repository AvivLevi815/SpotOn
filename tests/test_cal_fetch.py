from datetime import date, datetime

import pandas as pd
import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.db.validation import TransactionValidationError
from src.domain import phases
from src.pipelines import cal_fetch
from src.pipelines.ingestAll import CAL_SCRAPE_PROVIDER_ID


def _scraped_row(
    business_name: str, day: int, amount: float = 10.0,
    month: int = 7, year: int = 2026, currency: str = "ILS",
) -> dict:
    return {
        "date": datetime(year, month, day),
        "business_name": business_name,
        "original_amount": amount,
        "original_currency": currency,
        "charged_amount": amount,
        "charged_currency": currency,
        "is_cash": False,
    }


def _seed_phase(tmp_path):
    phases.save_projects(
        [phases.Project(project_id=1, name="Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))],
        tmp_path,
    )
    phases.save_phases(
        [phases.Phase(phase_id=1, project_id=1, name="Australia", start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))],
        tmp_path,
    )


def _seed_active_transaction(tmp_path, provider_id, statement_period, **overrides):
    row = {
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
        "date": datetime(2026, 7, 1), "original_amount": 10.0, "original_currency": "ILS",
        "charged_amount": 10.0, "charged_currency": "ILS", "business_name": "EXISTING STORE",
        "is_cash": False, "import_id": 1, "credit_card_enum": provider_id, "source_row_number": 1,
    }
    row.update(overrides)
    import_row = {
        "import_id": 1, "provider_id": provider_id, "statement_period": statement_period,
        "raw_file": "seed", "imported_at": "2026-07-01T00:00:00", "status": "valid",
        "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }
    storage.save(
        pd.DataFrame([row], columns=TRANSACTION_COLUMNS),
        pd.DataFrame([import_row], columns=IMPORT_COLUMNS),
        tmp_path,
    )


# -- inserting new rows ---------------------------------------------------

def test_inserts_new_row_with_date_matched_phase(tmp_path):
    _seed_phase(tmp_path)

    result = cal_fetch.fetch_and_ingest(
        "2026-07", [_scraped_row("NEW STORE", day=15)], db_dir=tmp_path,
    )

    assert result.inserted_count == 1
    assert result.skipped_existing_count == 0

    active = storage.load_active_transactions(tmp_path)
    assert len(active) == 1
    row = active.iloc[0]
    assert row["business_name"] == "NEW STORE"
    assert row["project_id"] == 1
    assert row["phase_id"] == 1
    assert row["credit_card_enum"] == CAL_SCRAPE_PROVIDER_ID


def test_row_with_no_matching_phase_is_unassigned(tmp_path):
    _seed_phase(tmp_path)

    result = cal_fetch.fetch_and_ingest(
        "2026-09", [_scraped_row("OFF TRIP STORE", day=1, month=9)], db_dir=tmp_path,
    )

    assert result.inserted_count == 1
    active = storage.load_active_transactions(tmp_path)
    row = active.iloc[0]
    assert row["project_id"] == 0
    assert row["phase_id"] == 0


# -- dedup against already-active transactions -----------------------------

def test_row_matching_existing_active_transaction_is_skipped_not_inserted(tmp_path):
    _seed_phase(tmp_path)
    _seed_active_transaction(
        tmp_path, provider_id=0, statement_period="2026-07",
        date=datetime(2026, 7, 15), business_name="ALREADY THERE", charged_amount=25.0,
    )

    result = cal_fetch.fetch_and_ingest(
        "2026-07", [_scraped_row("ALREADY THERE", day=15, amount=25.0)], db_dir=tmp_path,
    )

    assert result.inserted_count == 0
    assert result.skipped_existing_count == 1
    assert result.import_id is None

    active = storage.load_active_transactions(tmp_path)
    assert len(active) == 1  # only the pre-existing row


def test_dedup_matches_regardless_of_which_provider_inserted_the_existing_row(tmp_path):
    # A transaction already covered by a real CAL statement upload
    # (provider_id=0) must be recognized just as well as one from an
    # earlier scrape run.
    _seed_phase(tmp_path)
    _seed_active_transaction(
        tmp_path, provider_id=0, statement_period="2026-07",
        date=datetime(2026, 7, 4), business_name="STATEMENT STORE", charged_amount=40.0,
    )

    result = cal_fetch.fetch_and_ingest(
        "2026-07", [_scraped_row("STATEMENT STORE", day=4, amount=40.0)], db_dir=tmp_path,
    )

    assert result.inserted_count == 0
    assert result.skipped_existing_count == 1


def test_existing_row_is_never_mutated(tmp_path):
    _seed_phase(tmp_path)
    _seed_active_transaction(
        tmp_path, provider_id=0, statement_period="2026-07",
        date=datetime(2026, 7, 1), business_name="EXISTING STORE", project_id=1, phase_id=1,
    )
    before, _ = storage.load(tmp_path)

    cal_fetch.fetch_and_ingest(
        "2026-07", [_scraped_row("SOMETHING NEW", day=20)], db_dir=tmp_path,
    )

    after, _ = storage.load(tmp_path)
    existing_after = after[after["business_name"] == "EXISTING STORE"].iloc[0]
    existing_before = before.iloc[0]
    for column in TRANSACTION_COLUMNS:
        assert existing_after[column] == existing_before[column] or (
            pd.isna(existing_after[column]) and pd.isna(existing_before[column])
        )


# -- import row reuse across runs ------------------------------------------

def test_second_fetch_same_period_reuses_the_import_row(tmp_path):
    _seed_phase(tmp_path)

    first = cal_fetch.fetch_and_ingest("2026-07", [_scraped_row("STORE A", day=1)], db_dir=tmp_path)
    second = cal_fetch.fetch_and_ingest("2026-07", [_scraped_row("STORE B", day=2)], db_dir=tmp_path)

    assert first.import_id == second.import_id

    _, imports_df = storage.load(tmp_path)
    cal_scrape_imports = imports_df[imports_df["provider_id"] == CAL_SCRAPE_PROVIDER_ID]
    assert len(cal_scrape_imports) == 1

    active = storage.load_active_transactions(tmp_path)
    assert sorted(active["business_name"]) == ["STORE A", "STORE B"]


def test_fetch_for_a_different_period_creates_a_new_import(tmp_path):
    _seed_phase(tmp_path)

    july = cal_fetch.fetch_and_ingest("2026-07", [_scraped_row("JULY STORE", day=1)], db_dir=tmp_path)
    august = cal_fetch.fetch_and_ingest(
        "2026-08", [_scraped_row("AUGUST STORE", day=1, month=8)], db_dir=tmp_path,
    )

    assert july.import_id != august.import_id


def test_source_row_numbers_are_unique_within_a_period_across_runs(tmp_path):
    _seed_phase(tmp_path)

    cal_fetch.fetch_and_ingest("2026-07", [_scraped_row("STORE A", day=1)], db_dir=tmp_path)
    cal_fetch.fetch_and_ingest("2026-07", [_scraped_row("STORE B", day=2)], db_dir=tmp_path)

    active = storage.load_active_transactions(tmp_path)
    assert sorted(active["source_row_number"]) == [1, 2]


# -- validation ---------------------------------------------------------

def test_malformed_scraped_row_raises_validation_error(tmp_path):
    _seed_phase(tmp_path)
    bad_row = _scraped_row("BAD ROW", day=1)
    bad_row["business_name"] = ""

    with pytest.raises(TransactionValidationError):
        cal_fetch.fetch_and_ingest("2026-07", [bad_row], db_dir=tmp_path)


# -- locking --------------------------------------------------------------

def test_concurrent_fetch_raises_fetch_in_progress_error(tmp_path):
    _seed_phase(tmp_path)
    lock_path = tmp_path / cal_fetch.LOCK_FILE_NAME
    tmp_path.mkdir(parents=True, exist_ok=True)
    lock_path.touch()

    with pytest.raises(cal_fetch.FetchInProgressError):
        cal_fetch.fetch_and_ingest("2026-07", [_scraped_row("STORE", day=1)], db_dir=tmp_path)


def test_lock_is_released_after_a_successful_fetch(tmp_path):
    _seed_phase(tmp_path)
    cal_fetch.fetch_and_ingest("2026-07", [_scraped_row("STORE", day=1)], db_dir=tmp_path)

    assert not (tmp_path / cal_fetch.LOCK_FILE_NAME).exists()
