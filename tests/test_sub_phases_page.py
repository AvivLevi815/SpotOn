from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import phases, sub_phases

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages" / "sub_phases.py"


@pytest.fixture
def seeded_db(tmp_path, monkeypatch):
    transactions_df = pd.DataFrame([
        {
            "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 1,
            "date": datetime(2026, 1, 18), "original_amount": 50.0, "original_currency": "ILS",
            "charged_amount": 50.0, "charged_currency": "ILS", "business_name": "STORE A",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
        },
        {
            "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 2,
            "date": datetime(2026, 1, 19), "original_amount": 30.0, "original_currency": "ILS",
            "charged_amount": 30.0, "charged_currency": "ILS", "business_name": "STORE B",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 2,
        },
    ], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-01",
        "raw_file": "cal/2026/01.xlsx", "imported_at": "2026-01-01T00:00:00",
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

    # A pre-existing sub-phase already allocated to STORE B — the
    # transition-day precedent: a later, wider-range sub-phase must not
    # steal an already-allocated transaction.
    sub_phases.save_sub_phases([
        sub_phases.SubPhase(sub_phase_id=2, phase_id=1, name="Chiang Mai", start_date=None, end_date=None),
    ], db_dir)
    sub_phases.upsert_sub_phase_override(
        db_dir, provider_id=0, statement_period="2026-01", source_row_number=2, sub_phase_id=2,
    )

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    return db_dir


def test_page_renders_phase_and_existing_sub_phase(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.selectbox(key="manage_subphases_phase_selector").value == 1
    assert at.selectbox(key="edit_subphase_selector").value == 2
    assert at.text_input(key="edit_subphase_name_2").value == "Chiang Mai"
    assert at.date_input(key="edit_subphase_start_2").value is None
    assert at.date_input(key="edit_subphase_end_2").value is None

    markdown_values = " ".join(m.value for m in at.markdown)
    assert "Chiang Mai" in markdown_values


def test_sub_phase_list_and_selector_are_sorted_newest_first(seeded_db):
    sub_phases.save_sub_phases([
        sub_phases.SubPhase(sub_phase_id=2, phase_id=1, name="Chiang Mai", start_date=None, end_date=None),
        sub_phases.SubPhase(sub_phase_id=3, phase_id=1, name="Older", start_date=date(2026, 1, 10), end_date=None),
        sub_phases.SubPhase(sub_phase_id=4, phase_id=1, name="Newer", start_date=date(2026, 1, 20), end_date=None),
    ], seeded_db)

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    # Newest start date first, oldest just above the undated one, which
    # sorts last since there's no date to rank it by.
    names_in_order = [m.value for m in at.markdown if m.value in ("Chiang Mai", "Older", "Newer")]
    assert names_in_order == ["Newer", "Older", "Chiang Mai"]

    edit_options = at.selectbox(key="edit_subphase_selector").options
    assert edit_options == ["Newer", "Older", "Chiang Mai"]


def test_add_form_with_only_start_date_creates_sub_phase_without_auto_assigning(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_subphase_name").set_value("Bangkok")
    at.date_input(key="new_subphase_start").set_value(date(2026, 1, 16))
    submit = next(b for b in at.button if b.label == "Add sub-phase")
    submit.click().run()

    assert not at.exception
    saved = sub_phases.load_sub_phases(seeded_db)
    bangkok = next(sp for sp in saved if sp.name == "Bangkok")
    assert bangkok.start_date == date(2026, 1, 16)
    assert bangkok.end_date is None

    # Only one date was set, so nothing was bulk-assigned to it.
    overrides = sub_phases.load_sub_phase_overrides(seeded_db)
    assert (0, "2026-01", 1) not in overrides


def test_add_form_with_both_dates_auto_assigns_unassigned_transactions_only(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_subphase_name").set_value("Bangkok")
    at.date_input(key="new_subphase_start").set_value(date(2026, 1, 16))
    at.date_input(key="new_subphase_end").set_value(date(2026, 1, 20))
    submit = next(b for b in at.button if b.label == "Add sub-phase")
    submit.click().run()

    assert not at.exception
    new_sub_phase = next(sp for sp in sub_phases.load_sub_phases(seeded_db) if sp.name == "Bangkok")

    overrides = sub_phases.load_sub_phase_overrides(seeded_db)
    # STORE A (unassigned, in range) was auto-assigned to the new sub-phase.
    assert overrides[(0, "2026-01", 1)] == new_sub_phase.sub_phase_id
    # STORE B (already allocated to Chiang Mai, also in range) was left alone.
    assert overrides[(0, "2026-01", 2)] == 2

    success_messages = " ".join(s.value for s in at.success)
    assert "1 transaction(s)" in success_messages
    assert "transition" in success_messages.lower()


def test_add_form_rejects_start_before_parent_start(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_subphase_name").set_value("Too Early")
    at.date_input(key="new_subphase_start").set_value(date(2026, 1, 1))
    submit = next(b for b in at.button if b.label == "Add sub-phase")
    submit.click().run()

    assert not at.exception
    assert any("start date" in e.value.lower() for e in at.error)
    assert [sp.name for sp in sub_phases.load_sub_phases(seeded_db)] == ["Chiang Mai"]


def test_add_form_rejects_end_after_parent_end(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_subphase_name").set_value("Too Late")
    at.date_input(key="new_subphase_end").set_value(date(2026, 3, 1))
    submit = next(b for b in at.button if b.label == "Add sub-phase")
    submit.click().run()

    assert not at.exception
    assert any("end date" in e.value.lower() for e in at.error)
    assert [sp.name for sp in sub_phases.load_sub_phases(seeded_db)] == ["Chiang Mai"]


def test_add_form_rejects_start_after_end(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_subphase_name").set_value("Backwards")
    at.date_input(key="new_subphase_start").set_value(date(2026, 2, 1))
    at.date_input(key="new_subphase_end").set_value(date(2026, 1, 20))
    submit = next(b for b in at.button if b.label == "Add sub-phase")
    submit.click().run()

    assert not at.exception
    assert len(at.error) >= 1
    assert [sp.name for sp in sub_phases.load_sub_phases(seeded_db)] == ["Chiang Mai"]


def test_edit_form_updates_name_and_dates(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="edit_subphase_name_2").set_value("Chiang Mai Old Town")
    at.date_input(key="edit_subphase_start_2").set_value(date(2026, 1, 17))
    at.date_input(key="edit_subphase_end_2").set_value(date(2026, 1, 22))
    submit = next(b for b in at.button if b.label == "Save changes")
    submit.click().run()

    assert not at.exception
    updated = next(sp for sp in sub_phases.load_sub_phases(seeded_db) if sp.sub_phase_id == 2)
    assert updated.name == "Chiang Mai Old Town"
    assert updated.start_date == date(2026, 1, 17)
    assert updated.end_date == date(2026, 1, 22)
    # Editing an existing sub-phase's dates never re-triggers auto-assignment
    # — STORE B's existing allocation is exactly what it was before.
    assert sub_phases.load_sub_phase_overrides(seeded_db) == {(0, "2026-01", 2): 2}


def test_edit_form_rejects_start_after_end(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.date_input(key="edit_subphase_start_2").set_value(date(2026, 2, 1))
    at.date_input(key="edit_subphase_end_2").set_value(date(2026, 1, 1))
    submit = next(b for b in at.button if b.label == "Save changes")
    submit.click().run()

    assert not at.exception
    assert len(at.error) >= 1
    unchanged = next(sp for sp in sub_phases.load_sub_phases(seeded_db) if sp.sub_phase_id == 2)
    assert unchanged.start_date is None
    assert unchanged.end_date is None


def test_delete_button_opens_confirmation_dialog_without_deleting(seeded_db):
    # Only the dialog opening is verified — AppTest re-executes the whole
    # script per .run() rather than simulating a real browser's
    # fragment-scoped dialog reruns, so a click-through Cancel/Delete flow
    # inside the dialog can't be driven reliably through this harness
    # (same accepted limitation as the Home page's edit-amount dialog, the
    # Upload/Files pages' remove-file confirmation, and the future-plans
    # page's delete-node confirmation). The underlying delete_sub_phase()
    # domain function is covered directly in tests/test_sub_phases.py.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    delete_btn = next(b for b in at.button if b.key == "delete_subphase_2")
    delete_btn.click().run()

    assert not at.exception
    assert any(b.key == "confirm_delete_subphase_2" for b in at.button)
    assert any(b.key == "cancel_delete_subphase_2" for b in at.button)
    assert len(sub_phases.load_sub_phases(seeded_db)) == 1


def test_creating_sub_phase_with_auto_assign_clears_stale_subphase_widget_state(seeded_db):
    # Regression coverage for the same class of bug fixed for phases
    # (docs/decisions/2026-08-19), on the new auto-assignment write path:
    # a stale f"subphase_{transaction_id}" value cached in session_state
    # from an earlier, unrelated render — session_state is shared across
    # every page in this app — must not stick around. 0 stays a valid
    # selectbox option before and after auto-assignment, so Streamlit
    # would otherwise keep showing the stale cached 0 indefinitely rather
    # than self-healing on its own; clearing it is what lets this same
    # rerun's "Allocate transactions" section re-render the row with the
    # freshly auto-assigned value instead.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.session_state["subphase_1"] = 0

    at.text_input(key="new_subphase_name").set_value("Bangkok")
    at.date_input(key="new_subphase_start").set_value(date(2026, 1, 16))
    at.date_input(key="new_subphase_end").set_value(date(2026, 1, 20))
    submit = next(b for b in at.button if b.label == "Add sub-phase")
    submit.click().run()

    assert not at.exception
    new_sub_phase = next(sp for sp in sub_phases.load_sub_phases(seeded_db) if sp.name == "Bangkok")
    assert at.session_state["subphase_1"] == new_sub_phase.sub_phase_id


def test_no_phases_yet_shows_info_message(tmp_path, monkeypatch):
    # ensure_seeded() always creates a default phase on a *missing*
    # phases.csv, so an empty phases_list can only arise from an
    # existing-but-empty file — the only way to reach this guard today,
    # since there's no delete_phase() to empty a previously-seeded file.
    db_dir = tmp_path / "db"
    phases.save_projects([], db_dir)
    phases.save_phases([], db_dir)
    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("add one from the Home page" in i.value for i in at.info)


def test_phase_dropdown_defaults_to_the_latest_start_date_not_csv_order(tmp_path, monkeypatch):
    # phases.csv isn't stored in start_date order (a phase added later can
    # still have an earlier start_date than one added before it) — the
    # dropdown must sort by start_date itself rather than trusting file
    # order, and default to the phase furthest in the future, not
    # whichever happened to be first on disk.
    db_dir = tmp_path / "db"
    phases.save_projects([
        phases.Project(project_id=1, name="2026 Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)),
    ], db_dir)
    phases.save_phases([
        phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26)),
        phases.Phase(phase_id=2, project_id=1, name="Pre Trip", start_date=date(2025, 12, 1), end_date=date(2026, 1, 15)),
        phases.Phase(phase_id=3, project_id=1, name="New Zealand", start_date=date(2026, 10, 6), end_date=date(2026, 12, 9)),
    ], db_dir)
    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    phase_selector = at.selectbox(key="manage_subphases_phase_selector")
    assert phase_selector.value == 3
    assert phase_selector.options == ["New Zealand", "Thailand", "Pre Trip"]
    assert any("Sub-phases in New Zealand" in w.value for w in at.subheader)
