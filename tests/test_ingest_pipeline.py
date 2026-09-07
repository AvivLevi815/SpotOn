from datetime import date, datetime

import pandas as pd

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import phases
from src.pipelines import ingestAll


def _cal_section(business_name: str, date: datetime, amount: float = 10.0) -> dict:
    return {
        "rows": [
            {
                "date": date,
                "business_name": business_name,
                "original_amount": amount,
                "original_format": "[$₪] #,##0.00",
                "charged_amount": amount,
                "charged_format": "[$₪] #,##0.00",
            },
        ]
    }


def test_reingesting_same_files_creates_no_duplicate_active_transactions(
    tmp_path, make_cal_workbook, make_isracard_workbook,
):
    db_dir = tmp_path / "db"

    cal_path = make_cal_workbook(
        [_cal_section("CAL STORE", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )
    isracard_path = make_isracard_workbook(
        [{
            "date": "01.07.26",
            "business_name": "ISRACARD STORE",
            "original_amount": 20.0,
            "original_currency": "₪",
            "charged_amount": 20.0,
            "charged_currency": "₪",
        }],
        filename="isracard/2026/07.xlsx",
    )
    files = [cal_path, isracard_path]

    results_first = ingestAll.ingest(files=files, db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results_first)

    results_second = ingestAll.ingest(files=files, db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results_second)

    all_transactions, imports_df = storage.load(db_dir)
    active = storage.load_active_transactions(db_dir)

    assert len(all_transactions) == 4
    assert len(active) == 2
    assert len(imports_df) == 4
    assert (imports_df["status"] == "valid").all()


def test_reprocessing_one_statement_preserves_others(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"

    june_path = make_cal_workbook(
        [_cal_section("JUNE STORE", datetime(2026, 6, 15))],
        filename="cal/2026/06.xlsx",
    )
    july_path = make_cal_workbook(
        [_cal_section("JULY STORE V1", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )

    ingestAll.ingest(files=[june_path, july_path], db_dir=db_dir, raw_dir=tmp_path)

    # Re-write the July statement with different content, at the same path.
    make_cal_workbook(
        [_cal_section("JULY STORE V2", datetime(2026, 7, 2))],
        filename="cal/2026/07.xlsx",
    )

    results = ingestAll.ingest(files=[july_path], db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results)

    active = storage.load_active_transactions(db_dir)
    active_names = sorted(active["business_name"])

    assert active_names == ["JULY STORE V2", "JUNE STORE"]


def test_statement_row_matching_a_different_source_is_forced_unassigned(
    tmp_path, make_cal_workbook,
):
    # Simulates the CAL auto-scraper (a different provider_id/statement_period,
    # in practice CAL_SCRAPE_PROVIDER_ID) having already recorded this exact
    # transaction before the real statement gets uploaded.
    db_dir = tmp_path / "db"
    phases.save_projects(
        [phases.Project(project_id=1, name="Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))],
        db_dir,
    )
    phases.save_phases(
        [phases.Phase(phase_id=1, project_id=1, name="Australia", start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))],
        db_dir,
    )

    scraped_row = {
        "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 1,
        "date": datetime(2026, 7, 1), "original_amount": 10.0, "original_currency": "ILS",
        "charged_amount": 10.0, "charged_currency": "ILS", "business_name": "CAL STORE",
        "is_cash": False, "import_id": 1, "credit_card_enum": 3, "source_row_number": 1,
    }
    scraped_import = {
        "import_id": 1, "provider_id": 3, "statement_period": "2026-07",
        "raw_file": "cal-scrape-2026-07", "imported_at": "2026-07-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }
    storage.save(
        pd.DataFrame([scraped_row], columns=TRANSACTION_COLUMNS),
        pd.DataFrame([scraped_import], columns=IMPORT_COLUMNS),
        db_dir,
    )

    july_path = make_cal_workbook(
        [_cal_section("CAL STORE", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )
    results = ingestAll.ingest(files=[july_path], db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results)

    active = storage.load_active_transactions(db_dir)
    statement_row = active[active["import_id"] == 2].iloc[0]

    assert statement_row["project_id"] == 0
    assert statement_row["phase_id"] == 0
    # The original scraped row is untouched and keeps its own phase.
    scraped_active = active[active["import_id"] == 1].iloc[0]
    assert scraped_active["project_id"] == 1
    assert scraped_active["phase_id"] == 1


def test_reuploading_same_statement_is_not_treated_as_a_cross_source_duplicate(
    tmp_path, make_cal_workbook,
):
    db_dir = tmp_path / "db"
    phases.save_projects(
        [phases.Project(project_id=1, name="Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))],
        db_dir,
    )
    phases.save_phases(
        [phases.Phase(phase_id=1, project_id=1, name="Australia", start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))],
        db_dir,
    )

    july_path = make_cal_workbook(
        [_cal_section("CAL STORE", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )
    ingestAll.ingest(files=[july_path], db_dir=db_dir, raw_dir=tmp_path)

    # Re-upload the identical statement content — same provider_id/statement_period
    # as its own predecessor, which this ingest is about to supersede. Must
    # NOT be treated as a cross-source duplicate of itself.
    results = ingestAll.ingest(files=[july_path], db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results)

    active = storage.load_active_transactions(db_dir)
    assert len(active) == 1
    assert active.iloc[0]["project_id"] == 1
    assert active.iloc[0]["phase_id"] == 1


def test_failed_import_leaves_prior_active_dataset_intact(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"

    july_path = make_cal_workbook(
        [_cal_section("JULY STORE V1", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )
    ingestAll.ingest(files=[july_path], db_dir=db_dir, raw_dir=tmp_path)

    bad_path = make_cal_workbook(
        [{
            "rows": [
                {
                    "date": datetime(2026, 7, 2),
                    "business_name": "BROKEN ROW",
                    "original_amount": 10.0,
                    "original_format": "[$XXX] #,##0.00",
                    "charged_amount": 10.0,
                    "charged_format": "[$XXX] #,##0.00",
                },
            ]
        }],
        filename="cal/2026/07.xlsx",
    )

    results = ingestAll.ingest(files=[bad_path], db_dir=db_dir, raw_dir=tmp_path)

    assert len(results) == 1
    assert results[0].error is not None

    active = storage.load_active_transactions(db_dir)
    assert list(active["business_name"]) == ["JULY STORE V1"]

    _, imports_df = storage.load(db_dir)
    assert list(imports_df["status"]) == ["valid", "failed"]
    assert imports_df.iloc[1]["error_message"] is not None
