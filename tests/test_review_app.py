from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import amount_overrides, phases, sub_phases

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "review_app.py"


@pytest.fixture
def seeded_db(tmp_path):
    # Three different months across two different years, so both the
    # month-button row and the year «/» navigation have something real to
    # exercise.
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
        {
            "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 3,
            "date": datetime(2025, 11, 1), "original_amount": 30.0, "original_currency": "ILS",
            "charged_amount": 30.0, "charged_currency": "ILS", "business_name": "STORE C",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 3,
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
            # Narrow on purpose: STORE B (May 2026) and STORE C (Nov 2025)
            # must be excluded via genuine date-range mismatch, not merely
            # because their stored phase_id happens to be 0 —
            # apply_overrides() recomputes phase membership from these
            # dates on every load.
            phase_id=1, project_id=1, name="Thailand",
            start_date=datetime(2026, 1, 16).date(), end_date=datetime(2026, 2, 26).date(),
        ),
    ], db_dir)

    return db_dir


def _row_selectbox_keys(at):
    return [sb.key for sb in at.selectbox if sb.key.startswith("phase_")]


def test_default_view_shows_the_latest_year_and_month(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception

    # Defaults to the latest year (2026) and its latest month (May) —
    # only STORE B's row.
    assert _row_selectbox_keys(at) == ["phase_2"]
    assert any("1 transaction(s) in May 2026" in c.value for c in at.caption)

    # Already at the most recent year: next-year is disabled.
    assert at.button(key="next_year").disabled
    assert not at.button(key="prev_year").disabled


def test_clicking_a_month_button_switches_within_the_year(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="monthpick_2026_2").click().run()

    assert not at.exception
    assert _row_selectbox_keys(at) == ["phase_1"]
    assert any("1 transaction(s) in February 2026" in c.value for c in at.caption)


def test_prev_year_button_switches_year_and_defaults_to_its_latest_month(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="prev_year").click().run()

    assert not at.exception
    assert _row_selectbox_keys(at) == ["phase_3"]
    assert any("1 transaction(s) in November 2025" in c.value for c in at.caption)

    # Now at the earliest year: prev-year is disabled, next-year is not.
    assert at.button(key="prev_year").disabled
    assert not at.button(key="next_year").disabled


def test_phase_filter_disables_months_with_no_data_for_that_phase(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.selectbox(key="review_phase_filter").set_value(1)  # Thailand
    at.run()

    assert not at.exception
    # STORE A (Feb 2026) is the only Thailand-phase transaction.
    assert not at.button(key="monthpick_2026_2").disabled
    # Default view (May 2026, latest month) has no Thailand data.
    assert at.button(key="monthpick_2026_5").disabled


def test_phase_filter_does_not_move_the_current_month(seeded_db, monkeypatch):
    # "The existing view persists": switching the filter must not jump
    # the calendar to wherever the new filter's data happens to be — it
    # only disables/dims months, leaving navigation untouched.
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    assert any("May 2026" in c.value for c in at.caption)

    at.selectbox(key="review_phase_filter").set_value(1)  # Thailand: no May 2026 data
    at.run()

    assert not at.exception
    assert any("May 2026" in c.value for c in at.caption)
    # Filtered to Thailand, May 2026 (STORE B, unassigned) has none.
    assert any("0 transaction(s) in May 2026" in c.value for c in at.caption)


def test_no_phase_filter_shows_only_unassigned_transactions(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.selectbox(key="review_phase_filter").set_value(0)  # No phase
    at.run()

    assert not at.exception
    assert any("1 transaction(s) in May 2026" in c.value for c in at.caption)
    # Feb 2026 (STORE A, assigned to Thailand) has no unassigned rows.
    assert at.button(key="monthpick_2026_2").disabled


def test_phase_filter_disables_year_navigation_into_an_empty_year(seeded_db, monkeypatch):
    # 2025 (STORE C, Nov) has no Thailand-phase data at all — the «
    # arrow that would navigate there must be disabled too, not just
    # the month buttons within a year that's already displayed.
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.selectbox(key="review_phase_filter").set_value(1)  # Thailand
    at.run()

    assert not at.exception
    assert at.button(key="prev_year").disabled


def test_all_phases_filter_leaves_every_month_enabled(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert at.selectbox(key="review_phase_filter").value == "all"
    assert not at.button(key="monthpick_2026_2").disabled
    assert not at.button(key="monthpick_2026_5").disabled


def test_summary_metric_stays_global_regardless_of_selected_month(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    # Only STORE A (transaction_id=1, phase_id=1) is phase-assigned;
    # neither STORE B nor STORE C (phase_id=0) should contribute — and
    # this must hold even though the picker currently shows May 2026.
    assert at.metric[0].value == "10.00 NIS"


def test_by_phase_section_sorted_newest_start_date_first(tmp_path, monkeypatch):
    transactions_df = pd.DataFrame([{
        "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 1,
        "date": datetime(2026, 2, 1), "original_amount": 10.0, "original_currency": "ILS",
        "charged_amount": 10.0, "charged_currency": "ILS", "business_name": "STORE A",
        "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
    }], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
        "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)
    phases.save_projects([
        phases.Project(project_id=1, name="2026 Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)),
    ], db_dir)
    # Saved in chronological (oldest-first) order, same as the "Add
    # phase" form naturally produces — the render order must not just
    # mirror storage order.
    phases.save_phases([
        phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26)),
        phases.Phase(phase_id=2, project_id=1, name="Vietnam", start_date=date(2026, 2, 27), end_date=date(2026, 3, 27)),
        phases.Phase(phase_id=3, project_id=1, name="Japan", start_date=date(2026, 3, 28), end_date=date(2026, 5, 6)),
    ], db_dir)

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    names_in_order = [m.value for m in at.markdown if m.value in ("Thailand", "Vietnam", "Japan")]
    assert names_in_order == ["Japan", "Vietnam", "Thailand"]


def test_phase_row_flags_unresolved_transactions(tmp_path, monkeypatch):
    # A phase whose total looks artificially low because of unresolvable
    # exchange rates must show that inline on its own row, not just as
    # an aggregate caption above the whole table — this is what let a
    # real Japan-phase gap (255 of 272 transactions silently excluded)
    # go unnoticed until someone asked why the total looked wrong.
    transactions_df = pd.DataFrame([
        {
            "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 1,
            "date": datetime(2026, 2, 1), "original_amount": 10.0, "original_currency": "EUR",
            "charged_amount": 10.0, "charged_currency": "EUR", "business_name": "STORE A",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
        },
    ], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
        "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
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

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("1 unresolved" in w.value for w in at.markdown)


def test_phase_row_flags_pending_transactions_distinctly(tmp_path, monkeypatch):
    # A NaN charged_amount (see fx.is_pending / src/parsers/cal.py) means
    # the bank hasn't settled the charge yet — a different reason than a
    # missing exchange rate, and must say so distinctly rather than
    # lumping both under the generic "unresolved" label.
    transactions_df = pd.DataFrame([
        {
            "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 1,
            "date": datetime(2026, 2, 1), "original_amount": 10.0, "original_currency": "AUD",
            "charged_amount": float("nan"), "charged_currency": "AUD", "business_name": "PENDING STORE",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
        },
    ], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
        "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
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

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("1 processed by the bank" in w.value for w in at.markdown)
    assert not any("1 unresolved" in w.value for w in at.markdown)
    assert any("processed by the bank" in c.value for c in at.caption)


@pytest.fixture
def pending_transaction_db(tmp_path):
    # A bank-pending transaction (NaN charged_amount, see fx.is_pending)
    # is exactly the motivating case for manual amount correction: the
    # bank settles it days later, and the true charged amount needs to
    # be entered by hand until the statement is re-ingested.
    transactions_df = pd.DataFrame([{
        "project_id": 1, "phase_id": 1, "phase_confidence": 1.0, "transaction_id": 1,
        "date": datetime(2026, 9, 5), "original_amount": 66.96, "original_currency": "AUD",
        "charged_amount": float("nan"), "charged_currency": "AUD", "business_name": "FLIXBUS AUSTRALIA",
        "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 6,
    }], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-09",
        "raw_file": "cal/2026/09.xlsx", "imported_at": "2026-09-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)

    db_dir = tmp_path / "db"
    storage.save(transactions_df, imports_df, db_dir)
    phases.save_projects([
        phases.Project(project_id=1, name="2026 Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)),
    ], db_dir)
    phases.save_phases([
        phases.Phase(phase_id=1, project_id=1, name="Australia", start_date=date(2026, 9, 1), end_date=date(2026, 10, 15)),
    ], db_dir)

    return db_dir


def test_edit_amount_dialog_opens_with_the_current_value(pending_transaction_db, monkeypatch):
    # Only the dialog opening + its pre-filled defaults are checked here.
    # AppTest re-executes the whole script on every .run() rather than
    # simulating a real browser's fragment-scoped dialog reruns, so a
    # click-through Save/Revert flow inside the dialog can't be driven
    # reliably through this harness — the same limitation already
    # accepted for the Upload page's "remove file" confirmation dialog.
    # The underlying save/revert logic itself is covered directly in
    # tests/test_amount_overrides.py, and its effect on the loaded page
    # is covered by the two tests below (which apply the override
    # directly rather than via simulated clicks).
    monkeypatch.setenv("SPOTON_DB_DIR", str(pending_transaction_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    edit_btn = next(b for b in at.button if b.key == "edit_amount_btn_1")
    edit_btn.click().run()

    assert not at.exception
    # NaN isn't a usable number_input default; starts at 0 instead.
    assert at.number_input(key="edit_amount_value_1").value == 0.0
    assert at.selectbox(key="edit_amount_currency_1").value == "AUD"
    # Not yet overridden, so there is nothing to revert to.
    assert not any(b.label == "Revert to original value" for b in at.button)


def test_edit_amount_dialog_shows_the_original_value_when_overridden(pending_transaction_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(pending_transaction_db))
    amount_overrides.upsert_amount_override(
        pending_transaction_db, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=200.0, charged_currency="ILS",
    )

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    edit_btn = next(b for b in at.button if b.key == "edit_amount_btn_1")
    edit_btn.click().run()

    assert not at.exception
    assert any(b.label == "Revert to original value" for b in at.button)
    # The parsed value (NaN charged_amount, pending) is what "original"
    # means here, not the 200.0 ILS correction currently in effect.
    assert any("nan AUD" in c.value for c in at.caption)


def test_saved_amount_override_is_reflected_on_the_page(pending_transaction_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(pending_transaction_db))
    amount_overrides.upsert_amount_override(
        pending_transaction_db, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=200.0, charged_currency="ILS", note="bank confirmed",
    )

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.metric[0].value == "200.00 NIS"
    assert any("bank confirmed" in c.value for c in at.caption)
    assert any("✎" in w.value for w in at.markdown)


def test_reverted_amount_override_falls_back_to_the_parsed_value(pending_transaction_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(pending_transaction_db))
    amount_overrides.upsert_amount_override(
        pending_transaction_db, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=200.0, charged_currency="ILS",
    )
    amount_overrides.delete_amount_override(
        pending_transaction_db, provider_id=0, statement_period="2026-09", source_row_number=6,
    )

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    # Back to bank-pending: transactions.csv's own charged_amount (NaN)
    # was never touched by the override, so reverting needs nothing more
    # than deleting the correction row.
    assert at.metric[0].value == "0.00 NIS"
    assert any("processed by the bank" in c.value for c in at.caption)


def test_add_phase_form_persists_and_triggers_confirmation(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_phase_name").set_value("Vietnam")
    at.selectbox(key="new_phase_project_id").set_value(1)
    at.date_input(key="new_phase_start").set_value(date(2026, 2, 27))
    at.date_input(key="new_phase_end").set_value(date(2026, 3, 10))

    submit = next(b for b in at.button if b.label == "Add phase")
    submit.click().run()

    assert not at.exception
    assert any(p.name == "Vietnam" for p in phases.load_phases(seeded_db))
    # The dialog-trigger flag is set then popped within the same rerun
    # cascade st.rerun() causes after a successful submit — confirms the
    # confirmation dialog's code path runs without error. AppTest has no
    # real frontend, so the modal's on-screen appearance, its
    # click-outside-to-close behavior, and the form's clear_on_submit
    # field reset (implemented frontend-side) aren't verifiable here.
    assert "phase_added_details" not in at.session_state


def test_add_phase_form_rejects_start_after_end(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_phase_name").set_value("Bad Phase")
    at.selectbox(key="new_phase_project_id").set_value(1)
    at.date_input(key="new_phase_start").set_value(date(2026, 3, 1))
    at.date_input(key="new_phase_end").set_value(date(2026, 1, 1))

    submit = next(b for b in at.button if b.label == "Add phase")
    submit.click().run()

    assert not at.exception
    assert any("Start date must be on or before end date" in e.value for e in at.error)
    assert not any(p.name == "Bad Phase" for p in phases.load_phases(seeded_db))


def test_adding_a_phase_reflects_immediately_without_a_page_reload(tmp_path, monkeypatch):
    # Regression test: adding a phase used to leave a covered but
    # already-rendered transaction row's phase selectbox holding its old
    # (pre-phase) session_state value. On the next render its stale value
    # no longer matched the freshly recomputed phase_id, which
    # _render_transaction_rows misread as the user manually clearing the
    # phase — silently writing a (0, 0) "unassigned" override onto the
    # very row the new phase was meant to cover, and requiring a full
    # browser reload (which wipes session_state) to see the real state.
    transactions_df = pd.DataFrame([{
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
        "date": datetime(2026, 3, 10), "original_amount": 100.0, "original_currency": "ILS",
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
    phases.save_phases([], db_dir)

    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    # STORE A's row selectbox renders once here, unassigned, before
    # Vietnam exists — this is what seeds the stale widget state.
    assert not at.exception

    at.text_input(key="new_phase_name").set_value("Vietnam")
    at.selectbox(key="new_phase_project_id").set_value(1)
    at.date_input(key="new_phase_start").set_value(date(2026, 3, 1))
    at.date_input(key="new_phase_end").set_value(date(2026, 3, 20))

    submit = next(b for b in at.button if b.label == "Add phase")
    submit.click().run()

    assert not at.exception
    # No phantom override was written for STORE A.
    assert phases.load_overrides(db_dir) == {}
    # The transaction shows as Vietnam-assigned immediately, in the same
    # rerun that added the phase — no extra interaction or reload needed.
    assert at.metric[0].value == "100.00 NIS"


# -- sub-phase column ------------------------------------------------------

def test_sub_phase_selectbox_hidden_for_unassigned_and_shown_once_phase_assigned(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))
    sub_phases.save_sub_phases([
        sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None),
    ], seeded_db)

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    # Default view (May 2026, STORE B) is unassigned — no sub-phase
    # selectbox is rendered at all, just a static "—".
    assert not at.exception
    assert [sb.key for sb in at.selectbox if sb.key.startswith("subphase_")] == []

    # February 2026 (STORE A) is assigned to Thailand — its sub-phase
    # selectbox, scoped to Thailand's own sub-phases, now appears.
    at.button(key="monthpick_2026_2").click().run()

    assert not at.exception
    assert [sb.key for sb in at.selectbox if sb.key.startswith("subphase_")] == ["subphase_1"]


def test_unset_sub_phase_is_labelled(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))
    at = AppTest.from_file(str(APP_PATH)).run()
    next(b for b in at.button if b.label == "Feb").click()
    at.run()

    assert at.selectbox(key="subphase_1").options[0] == "No sub-phase"


def test_selecting_a_sub_phase_writes_an_override_reflected_after_rerun(seeded_db, monkeypatch):
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))
    sub_phases.save_sub_phases([
        sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None),
    ], seeded_db)

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    at.button(key="monthpick_2026_2").click().run()

    at.selectbox(key="subphase_1").set_value(1)
    at.run()

    assert not at.exception
    assert sub_phases.load_sub_phase_overrides(seeded_db) == {(0, "2026-02", 1): 1}
    assert at.selectbox(key="subphase_1").value == 1


def test_changing_phase_away_leaves_sub_phase_override_row_but_displays_unassigned(seeded_db, monkeypatch):
    # Referential integrity, non-destructively: moving a transaction out
    # of the sub-phase's parent phase must not delete the sub-phase
    # override row (it's still there, untouched) but must stop it from
    # applying — apply_sub_phase_overrides() falls back to "no sub-phase"
    # on the phase_id mismatch.
    monkeypatch.setenv("SPOTON_DB_DIR", str(seeded_db))
    sub_phases.save_sub_phases([
        sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None),
    ], seeded_db)
    sub_phases.upsert_sub_phase_override(
        seeded_db, provider_id=0, statement_period="2026-02", source_row_number=1, sub_phase_id=1,
    )

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    at.button(key="monthpick_2026_2").click().run()
    assert at.selectbox(key="subphase_1").value == 1

    # Move STORE A off Thailand entirely.
    at.selectbox(key="phase_1").set_value(0)
    at.run()

    assert not at.exception
    assert phases.load_overrides(seeded_db) == {(0, "2026-02", 1): (0, 0)}
    # The sub-phase override row is left exactly as it was — non-destructive —
    # even though it no longer applies to this now-unassigned transaction.
    assert sub_phases.load_sub_phase_overrides(seeded_db) == {(0, "2026-02", 1): 1}
    # No sub-phase selectbox is rendered anymore — the row shows the
    # static "—" now that it has no phase at all.
    assert [sb.key for sb in at.selectbox if sb.key.startswith("subphase_")] == []
