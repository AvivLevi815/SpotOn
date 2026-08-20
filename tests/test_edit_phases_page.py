from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import phases

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages" / "edit_phases.py"


@pytest.fixture
def seeded_db(tmp_path, monkeypatch):
    transactions_df = pd.DataFrame([{
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
        "date": datetime(2026, 3, 1), "original_amount": 100.0, "original_currency": "ILS",
        "charged_amount": 100.0, "charged_currency": "ILS", "business_name": "STORE A",
        "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
    }], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-03",
        "raw_file": "cal/2026/03.xlsx", "imported_at": "2026-03-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)
    phases.save_projects([
        phases.Project(project_id=1, name="2026 Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)),
    ], db_dir)
    phases.save_phases([
        phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26)),
    ], db_dir)

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    return db_dir


def test_page_renders_selected_phases_current_values(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.text_input(key="edit_phase_name_1").value == "Thailand"
    assert at.date_input(key="edit_phase_start_1").value == date(2026, 1, 16)
    assert at.date_input(key="edit_phase_end_1").value == date(2026, 2, 26)


def test_saving_updates_the_phase(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="edit_phase_name_1").set_value("Thailand Trip")
    at.date_input(key="edit_phase_end_1").set_value(date(2026, 3, 5))
    submit = next(b for b in at.button if b.label == "Save changes")
    submit.click().run()

    assert not at.exception
    updated = phases.load_phases(seeded_db)[0]
    assert updated.name == "Thailand Trip"
    assert updated.end_date == date(2026, 3, 5)
    # Shown after the rerun that clear-and-refresh triggers, not lost to
    # it — a bare st.success() called right before st.rerun() in the same
    # run never reaches the browser.
    assert any("'Thailand Trip' updated." in s.value for s in at.success)
    assert "phase_edited_message" not in at.session_state


def test_start_after_end_is_rejected(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.date_input(key="edit_phase_start_1").set_value(date(2026, 3, 1))
    at.date_input(key="edit_phase_end_1").set_value(date(2026, 1, 1))
    submit = next(b for b in at.button if b.label == "Save changes")
    submit.click().run()

    assert not at.exception
    assert any("Start date must be on or before end date" in e.value for e in at.error)
    # Nothing was saved: the phase's original (valid) dates are untouched.
    unchanged = phases.load_phases(seeded_db)[0]
    assert unchanged.start_date == date(2026, 1, 16)
    assert unchanged.end_date == date(2026, 2, 26)


def test_widening_the_date_range_reallocates_an_out_of_range_transaction(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    # STORE A's transaction (2026-03-01) is currently outside Thailand's
    # range and unassigned; widening the end date to cover it must
    # reallocate it without a re-ingestion or a manual override.
    at.date_input(key="edit_phase_end_1").set_value(date(2026, 3, 5))
    submit = next(b for b in at.button if b.label == "Save changes")
    submit.click().run()

    assert not at.exception
    assert phases.load_overrides(seeded_db) == {}

    active_df = storage.load_active_transactions(seeded_db)
    _, imports_df = storage.load(seeded_db)
    overrides = phases.load_overrides(seeded_db)
    phases_list = phases.load_phases(seeded_db)
    effective_df = phases.apply_overrides(active_df, imports_df, overrides, phases_list)

    assert effective_df.iloc[0]["phase_id"] == 1


def test_date_change_clears_stale_transaction_row_widget_state(seeded_db):
    # Regression coverage for the same class of bug fixed on the Home
    # page (docs/decisions/2026-08-19): a transaction-row phase
    # selectbox's stale session_state value — left over from the Home
    # page, since session_state is shared across every page in this app
    # — must be cleared whenever a phase's dates change here too, or the
    # Home page would misread the reallocation as a manual user edit and
    # silently overwrite it with an unwanted override.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.session_state["phase_7"] = 0

    at.date_input(key="edit_phase_end_1").set_value(date(2026, 3, 5))
    submit = next(b for b in at.button if b.label == "Save changes")
    submit.click().run()

    assert not at.exception
    assert "phase_7" not in at.session_state
