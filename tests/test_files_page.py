from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages" / "files.py"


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


def _transaction(transaction_id: int, import_id: int) -> dict:
    return {
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": transaction_id,
        "date": "2026-02-01", "original_amount": 10.0, "original_currency": "ILS",
        "charged_amount": 10.0, "charged_currency": "ILS", "business_name": "STORE",
        "is_cash": False, "import_id": import_id, "credit_card_enum": 0, "source_row_number": transaction_id,
    }


def _import_row(import_id: int, provider_id: int, statement_period: str, raw_file: str) -> dict:
    return {
        "import_id": import_id, "provider_id": provider_id, "statement_period": statement_period,
        "raw_file": raw_file, "imported_at": "2026-03-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }


@pytest.fixture
def seeded_env(tmp_path, monkeypatch):
    db_dir = tmp_path / "db"
    raw_dir = tmp_path / "raw"
    archive_dir = tmp_path / "archive"

    transactions_df = pd.DataFrame(
        [_transaction(1, 1), _transaction(2, 2), _transaction(3, 3)], columns=TRANSACTION_COLUMNS,
    )
    imports_df = pd.DataFrame([
        _import_row(1, 0, "2026-02", "cal/2026/02.xlsx"),
        _import_row(2, 0, "2026-03", "cal/2026/03.xlsx"),
        _import_row(3, 1, "2026-03", "isracard/2026/03.xlsx"),
    ], columns=IMPORT_COLUMNS)

    storage.save(transactions_df, imports_df, db_dir)

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    monkeypatch.setenv("SPOTON_RAW_DIR", str(raw_dir))
    monkeypatch.setenv("SPOTON_ARCHIVE_DIR", str(archive_dir))

    return db_dir, raw_dir, archive_dir


def test_files_page_runs_and_shows_provider_sections(seeded_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    caption_values = [c.value for c in at.caption]
    assert "(CAL)" in caption_values
    assert "(Isracard)" in caption_values
    assert len(at.get("image")) >= 2  # one provider logo per section, at minimum


def test_files_page_shows_a_card_per_active_file(seeded_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    remove_buttons = [b for b in at.button if b.label == "✕ Remove"]
    assert len(remove_buttons) == 3

    markdown_values = " ".join(m.value for m in at.markdown)
    assert "February 2026" in markdown_values
    assert "March 2026" in markdown_values


def test_replace_popover_uses_the_smart_replace_flow_not_a_blind_overwrite(seeded_env, make_cal_workbook):
    # Regression test: the Files page used to have its own "Replace"
    # popover that was really just a "Confirm upload" in disguise (same
    # blind-overwrite do_upload() call as the Upload page's plain path,
    # no carry-over/review) — a naming collision with the Upload page's
    # actual smart Replace once that was added. Both pages must now go
    # through the same src.ui.replace_flow machinery.
    db_dir, raw_dir, archive_dir = seeded_env

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    assert not at.exception

    cal_path = make_cal_workbook([_cal_section("STORE", datetime(2026, 2, 1))], filename="upload.xlsx")
    # import_id=1 is the active cal/2026-02 import seeded by seeded_env.
    uploader = next(w for w in at.file_uploader if w.key.startswith("replace_file_1_"))
    uploader.upload("upload.xlsx", cal_path.read_bytes())
    at.run()

    replace_button = next(b for b in at.button if b.key == "replace_confirm_1")
    replace_button.click().run()

    assert not at.exception
    assert any("Review replacement" in h.value for h in at.subheader)
    assert "replace_review" in at.session_state


# -- "+ Add statement" default month ---------------------------------------

@pytest.fixture
def empty_env(tmp_path, monkeypatch):
    db_dir = tmp_path / "db"
    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    monkeypatch.setenv("SPOTON_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setenv("SPOTON_ARCHIVE_DIR", str(tmp_path / "archive"))
    return db_dir


def test_add_month_defaults_to_today_when_provider_has_no_files(empty_env):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    today = date.today()
    assert at.number_input(key="add_month_cal_year").value == today.year
    assert at.selectbox(key="add_month_cal_month").value == today.month


def test_add_month_defaults_to_the_month_after_the_latest_active_file(seeded_env):
    # seeded_env's active cal imports are 2026-02 and 2026-03 — the
    # default should follow the latest one (2026-03), not today's date.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.number_input(key="add_month_cal_year").value == 2026
    assert at.selectbox(key="add_month_cal_month").value == 4


def test_add_month_rolls_over_to_january_after_a_december_file(tmp_path, monkeypatch):
    db_dir = tmp_path / "db"
    imports_df = pd.DataFrame([_import_row(1, 0, "2026-12", "cal/2026/12.xlsx")], columns=IMPORT_COLUMNS)
    transactions_df = pd.DataFrame([_transaction(1, 1)], columns=TRANSACTION_COLUMNS)
    storage.save(transactions_df, imports_df, db_dir)

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    monkeypatch.setenv("SPOTON_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setenv("SPOTON_ARCHIVE_DIR", str(tmp_path / "archive"))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.number_input(key="add_month_cal_year").value == 2027
    assert at.selectbox(key="add_month_cal_month").value == 1


def test_add_month_default_advances_after_uploading_within_the_same_session(empty_env, make_cal_workbook):
    # Regression test: a keyed widget's session_state wins over any later
    # value=/index= once set (see docs/decisions/2026-08-19), so without
    # explicitly clearing add_month_cal_year/_month after a successful
    # upload, this picker would stay pinned on the first month ever shown
    # this session instead of advancing to the month after what was just
    # uploaded.
    at = AppTest.from_file(str(APP_PATH))
    at.run()
    today = date.today()
    assert at.number_input(key="add_month_cal_year").value == today.year
    assert at.selectbox(key="add_month_cal_month").value == today.month

    cal_path = make_cal_workbook([_cal_section("STORE", datetime(today.year, today.month, 1))], filename="upload.xlsx")
    uploader = next(w for w in at.file_uploader if w.key.startswith("add_file_cal_"))
    uploader.upload("upload.xlsx", cal_path.read_bytes())
    at.run()

    confirm_button = next(b for b in at.button if b.key == "add_confirm_cal")
    confirm_button.click().run()

    assert not at.exception
    next_month_date = date(today.year + 1, 1, 1) if today.month == 12 else date(today.year, today.month + 1, 1)
    assert at.number_input(key="add_month_cal_year").value == next_month_date.year
    assert at.selectbox(key="add_month_cal_month").value == next_month_date.month
