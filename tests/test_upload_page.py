from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages" / "upload.py"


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


def test_fetch_cal_now_button_is_present(seeded_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any(b.label == "Fetch CAL now" for b in at.button)


def test_fetch_cal_now_without_saved_credentials_shows_error_status(seeded_env, monkeypatch):
    from src.domain import cal_credentials

    monkeypatch.setattr(cal_credentials, "get_credentials", lambda: None)

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    at.button(key="fetch_cal_now_button").click().run()

    assert not at.exception
    assert any("No CAL credentials saved" in s.label for s in at.status)
