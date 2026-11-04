from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import amount_overrides

# Archived (not a live nav page — see docs/decisions/2026-11-04): moved out
# of src/ui/pages/ so Streamlit's page-directory glob no longer picks it up,
# but still exercised here so it doesn't bit-rot while unused. Restoring it
# is a single `git mv` back into src/ui/pages/.
APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages_archived" / "upload.py"


def _cal_section(business_name: str, txn_date: datetime, amount: float = 10.0) -> dict:
    return {
        "rows": [
            {
                "date": txn_date,
                "business_name": business_name,
                "original_amount": amount,
                "original_format": "[$₪] #,##0.00",
                "charged_amount": amount,
                "charged_format": "[$₪] #,##0.00",
            },
        ]
    }


@pytest.fixture
def seeded_env(tmp_path, monkeypatch):
    db_dir = tmp_path / "db"
    raw_dir = tmp_path / "raw"
    archive_dir = tmp_path / "archive"

    transactions_df = pd.DataFrame([{
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
        "date": "2026-02-01", "original_amount": 10.0, "original_currency": "ILS",
        "charged_amount": 10.0, "charged_currency": "ILS", "business_name": "STORE",
        "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
    }], columns=TRANSACTION_COLUMNS)

    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
        "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)

    storage.save(transactions_df, imports_df, db_dir)

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    monkeypatch.setenv("SPOTON_RAW_DIR", str(raw_dir))
    monkeypatch.setenv("SPOTON_ARCHIVE_DIR", str(archive_dir))

    return db_dir, raw_dir, archive_dir


def test_upload_page_runs(seeded_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.selectbox[0].label == "Provider"

    # Confirm upload starts disabled with no file selected.
    confirm_button = next(b for b in at.button if b.label == "Confirm upload")
    assert confirm_button.disabled


def test_year_defaults_to_the_current_year(seeded_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.number_input(key="upload_month_year").value == date.today().year


def test_upload_page_shows_existing_active_file_for_selected_month(seeded_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()
    assert not at.exception

    at.number_input(key="upload_month_year").set_value(2026)
    at.selectbox(key="upload_month_month").set_value(2)
    at.run()

    assert not at.exception
    assert any("Already on file for 2026-02" in h.value for h in at.subheader)
    assert not any("Nothing on file" in c.value for c in at.caption)
    assert any(b.label == "✕" for b in at.button)


def test_upload_page_shows_nothing_for_a_month_with_no_active_file(seeded_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.number_input(key="upload_month_year").set_value(2025)
    at.selectbox(key="upload_month_month").set_value(1)
    at.run()

    assert not at.exception
    assert any("Nothing on file" in c.value for c in at.caption)
    assert not any(b.label == "✕" for b in at.button)


# -- "Replace" flow --------------------------------------------------------

def _goto(at, year: int, month: int):
    at.number_input(key="upload_month_year").set_value(year)
    at.selectbox(key="upload_month_month").set_value(month)
    at.run()


def test_replace_button_not_offered_without_an_existing_active_import(seeded_env, make_cal_workbook):
    # Only one primary action is ever shown: with nothing active for this
    # provider/month, there's nothing to replace, so only "Confirm upload"
    # appears — no "Replace" button sitting next to it as a mis-click trap.
    at = AppTest.from_file(str(APP_PATH))
    at.run()
    _goto(at, 2025, 1)  # a month with nothing on file yet, per seeded_env

    cal_path = make_cal_workbook([_cal_section("STORE", datetime(2025, 1, 1))], filename="upload.xlsx")
    at.file_uploader[0].upload("upload.xlsx", cal_path.read_bytes())
    at.run()

    assert not any(b.label == "Replace" for b in at.button)
    confirm_button = next(b for b in at.button if b.label == "Confirm upload")
    assert not confirm_button.disabled


def test_replace_button_enabled_when_active_import_exists_and_file_uploaded(seeded_env, make_cal_workbook):
    at = AppTest.from_file(str(APP_PATH))
    at.run()
    _goto(at, 2026, 2)  # seeded_env has an active cal import for 2026-02

    cal_path = make_cal_workbook([_cal_section("STORE", datetime(2026, 2, 1))], filename="upload.xlsx")
    at.file_uploader[0].upload("upload.xlsx", cal_path.read_bytes())
    at.run()

    replace_button = next(b for b in at.button if b.label == "Replace")
    assert not replace_button.disabled
    assert not any(b.label == "Confirm upload" for b in at.button)


def test_replace_flow_carries_over_amount_correction_and_flags_new_and_missing_rows(seeded_env, make_cal_workbook):
    db_dir, raw_dir, archive_dir = seeded_env

    # seeded_env's active import has one row, STORE @ 2026-02-01/10 ILS,
    # source_row_number=1. Give it a manual amount correction so the test
    # can prove the correction survives onto the new file's row (a
    # different source_row_number) rather than just happening to still
    # apply by row-position luck. Add a second old row, GONE STORE, with
    # no counterpart in the replacement file, to exercise the "missing"
    # flag.
    amount_overrides.upsert_amount_override(
        db_dir, provider_id=0, statement_period="2026-02", source_row_number=1,
        charged_amount=12.34, charged_currency="ILS", note="corrected",
    )
    transactions_df, imports_df = storage.load(db_dir)
    transactions_df = pd.concat([transactions_df, pd.DataFrame([{
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 2,
        "date": datetime(2026, 2, 3), "original_amount": 5.0, "original_currency": "ILS",
        "charged_amount": 5.0, "charged_currency": "ILS", "business_name": "GONE STORE",
        "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 2,
    }], columns=TRANSACTION_COLUMNS)], ignore_index=True)
    storage.save(transactions_df, imports_df, db_dir)

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    _goto(at, 2026, 2)

    cal_path = make_cal_workbook(
        [_cal_section("STORE", datetime(2026, 2, 1)), _cal_section("NEW STORE", datetime(2026, 2, 5), amount=20.0)],
        filename="upload.xlsx",
    )
    at.file_uploader[0].upload("upload.xlsx", cal_path.read_bytes())
    at.run()

    replace_button = next(b for b in at.button if b.label == "Replace")
    replace_button.click().run()

    assert not at.exception
    assert any("Review replacement" in h.value for h in at.subheader)
    rendered_text = " ".join(m.value for m in at.markdown)
    assert "Matched" in rendered_text
    assert "New" in rendered_text
    assert "No longer present" in rendered_text
    assert "GONE STORE" in rendered_text
    assert "NEW STORE" in rendered_text

    finish_button = next(b for b in at.button if b.label == "Finish review")
    finish_button.click().run()

    assert not at.exception
    assert "replace_review" not in at.session_state

    active = storage.load_active_transactions(db_dir)
    assert set(active["business_name"]) == {"STORE", "NEW STORE"}

    new_import_id = int(active.iloc[0]["import_id"])
    _, imports_df = storage.load(db_dir)
    active_import = imports_df.loc[imports_df["import_id"] == new_import_id].iloc[0]
    new_statement_period = active_import["statement_period"]
    assert new_statement_period == "2026-02"

    new_store_row = active.loc[active["business_name"] == "STORE"].iloc[0]
    new_source_row_number = int(new_store_row["source_row_number"])
    assert new_source_row_number != 1  # a genuinely different row in the new file

    carried_over = amount_overrides.load_amount_overrides(db_dir)
    assert carried_over[(0, "2026-02", new_source_row_number)] == (12.34, "ILS", "corrected")

    # The provider/year/month pickers aren't rendered while the review
    # section is showing (main() returns before reaching them) — confirm
    # they still land back on 2026-02/cal afterward rather than resetting
    # to today's date, which is what an un-seeded widget key would do.
    assert at.selectbox(key="upload_provider").value == "cal"
    assert at.number_input(key="upload_month_year").value == 2026
    assert at.selectbox(key="upload_month_month").value == 2
