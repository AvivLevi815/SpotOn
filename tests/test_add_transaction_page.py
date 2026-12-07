from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.domain import phases

# Archived (not a live nav page — see docs/decisions/2026-12-07): moved out
# of src/ui/pages/ so Streamlit's page-directory glob no longer picks it up,
# but still exercised here so it doesn't bit-rot while unused. Restoring it
# is a single `git mv` back into src/ui/pages/.
APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages_archived" / "add_transaction.py"


@pytest.fixture
def seeded_db(tmp_path, monkeypatch):
    db_dir = tmp_path / "db"
    phases.save_projects([
        phases.Project(project_id=1, name="2026 Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)),
    ], db_dir)
    phases.save_phases([
        phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26)),
    ], db_dir)

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    return db_dir


def test_page_renders_with_expected_defaults(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.selectbox(key="new_txn_currency").value == "ILS"
    assert at.checkbox(key="new_txn_is_cash").value is True
    assert at.selectbox(key="new_txn_phase").options == ["No phase", "2026 Trip — Thailand"]


def test_submitting_adds_the_transaction(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.date_input(key="new_txn_date").set_value(date(2026, 2, 5))
    at.text_input(key="new_txn_business_name").set_value("Street food cash")
    at.number_input(key="new_txn_amount").set_value(150.0)
    at.selectbox(key="new_txn_currency").set_value("THB")
    at.selectbox(key="new_txn_phase").set_value((1, 1))

    submit = next(b for b in at.button if b.label == "Add transaction")
    submit.click().run()

    assert not at.exception
    assert any("Street food cash" in s.value for s in at.success)

    active_df = storage.load_active_transactions(seeded_db)
    assert len(active_df) == 1
    row = active_df.iloc[0]
    assert row["business_name"] == "Street food cash"
    assert row["original_amount"] == 150.0
    assert row["original_currency"] == "THB"
    assert row["charged_amount"] == 150.0
    assert row["charged_currency"] == "THB"
    assert bool(row["is_cash"]) is True
    assert row["project_id"] == 1
    assert row["phase_id"] == 1


def test_defaults_to_no_phase(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_txn_business_name").set_value("Random purchase")
    at.number_input(key="new_txn_amount").set_value(50.0)

    submit = next(b for b in at.button if b.label == "Add transaction")
    submit.click().run()

    assert not at.exception
    active_df = storage.load_active_transactions(seeded_db)
    row = active_df.iloc[0]
    assert row["project_id"] == 0
    assert row["phase_id"] == 0


def test_empty_business_name_is_rejected(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.number_input(key="new_txn_amount").set_value(50.0)

    submit = next(b for b in at.button if b.label == "Add transaction")
    submit.click().run()

    assert not at.exception
    assert any("Business name can't be empty" in e.value for e in at.error)
    assert storage.load_active_transactions(seeded_db).empty


def test_zero_amount_is_rejected(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_txn_business_name").set_value("Something")

    submit = next(b for b in at.button if b.label == "Add transaction")
    submit.click().run()

    assert not at.exception
    assert any("Amount must be greater than 0" in e.value for e in at.error)
    assert storage.load_active_transactions(seeded_db).empty
