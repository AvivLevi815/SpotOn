from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages" / "files.py"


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
