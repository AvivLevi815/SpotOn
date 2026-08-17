from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import phases

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "review_app.py"


@pytest.fixture
def seeded_db(tmp_path):
    # STORE A (February) and STORE B (May) are in different months, so the
    # month slider actually has something to switch between.
    transactions = [
        {
            "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 1,
            "date": datetime(2026, 2, 1), "original_amount": 10.0, "original_currency": "ILS",
            "charged_amount": 10.0, "charged_currency": "ILS", "business_name": "STORE A",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
        },
        {
            "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 2,
            "date": datetime(2026, 5, 1), "original_amount": 20.0, "original_currency": "ILS",
            "charged_amount": 20.0, "charged_currency": "ILS", "business_name": "STORE B",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 2,
        },
    ]
    transactions_df = pd.DataFrame(transactions, columns=TRANSACTION_COLUMNS)

    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
        "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)

    phases.save_projects([
        phases.Project(
            project_id=1, name="2026 Trip",
            start_date=datetime(2026, 1, 1).date(), end_date=datetime(2026, 12, 31).date(),
        ),
    ], db_dir)
    phases.save_phases([
        phases.Phase(
            phase_id=1, project_id=1, name="Thailand",
            start_date=datetime(2026, 1, 1).date(), end_date=datetime(2026, 12, 31).date(),
        ),
    ], db_dir)

    return db_dir


def _row_selectbox_keys(at):
    return [sb.key for sb in at.selectbox if sb.key.startswith("phase_")]


def test_default_view_shows_only_the_latest_month(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception

    # Defaults to the most recent month (May) — only STORE B's row, not STORE A's.
    assert _row_selectbox_keys(at) == ["phase_2"]
    assert any("1 transaction(s) in May 2026" in c.value for c in at.caption)


def test_moving_the_slider_switches_the_visible_month(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.select_slider[0].set_value("2026-02")
    at.run()

    assert not at.exception
    assert _row_selectbox_keys(at) == ["phase_1"]
    assert any("1 transaction(s) in February 2026" in c.value for c in at.caption)


def test_summary_metric_stays_global_regardless_of_selected_month(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    # Only STORE A (transaction_id=1, phase_id=1) is phase-assigned; STORE
    # B (phase_id=0) must not contribute — and this must hold even though
    # the slider currently defaults to May (STORE B's month).
    assert at.metric[0].value == "10.00 NIS"
