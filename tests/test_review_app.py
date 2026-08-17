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
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA,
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


def test_app_runs_and_renders_active_transactions(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception

    row_selectboxes = [sb for sb in at.selectbox if sb.key.startswith("phase_")]
    assert len(row_selectboxes) == 2  # one phase dropdown per active transaction

    assert any("2 active transactions" in caption.value for caption in at.caption)

    # Only STORE A (transaction_id=1, phase_id=1) is phase-assigned;
    # STORE B (phase_id=0) must not contribute to the total.
    assert at.metric[0].value == "10.00 NIS"
