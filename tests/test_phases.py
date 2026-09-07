from datetime import date, datetime

import pandas as pd
import pytest

from src.domain import phases


def _phase_config(overrides=None) -> phases.PhaseConfig:
    phase = phases.Phase(
        phase_id=1,
        project_id=1,
        name="Thailand",
        start_date=date(2026, 1, 16),
        end_date=date(2026, 2, 26),
    )
    return phases.PhaseConfig(phases=[phase], overrides=overrides or {})


def _row(year: int, month: int, day: int, source_row_number: int = 1) -> dict:
    return {
        "date": datetime(year, month, day),
        "source_row_number": source_row_number,
    }


# -- assign_phase: date-range matching --------------------------------

def test_in_range_date_is_assigned():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 1), _phase_config())
    assert result == (1, 1, 1.0)


def test_out_of_range_date_is_unassigned():
    result = phases.assign_phase(0, "2026-03", _row(2026, 3, 1), _phase_config())
    assert result == phases.UNASSIGNED


def test_start_boundary_is_inclusive():
    result = phases.assign_phase(0, "2026-01", _row(2026, 1, 16), _phase_config())
    assert result == (1, 1, 1.0)


def test_end_boundary_is_inclusive():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 26), _phase_config())
    assert result == (1, 1, 1.0)


def test_day_after_end_boundary_is_unassigned():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 27), _phase_config())
    assert result == phases.UNASSIGNED


# -- assign_phase: overlapping phases -----------------------------------

def _overlapping_phases_config() -> phases.PhaseConfig:
    thailand = phases.Phase(
        phase_id=1, project_id=1, name="Thailand",
        start_date=date(2026, 1, 16), end_date=date(2026, 2, 26),
    )
    # Deliberately overlaps Thailand for Feb 20-26.
    vietnam = phases.Phase(
        phase_id=2, project_id=1, name="Vietnam",
        start_date=date(2026, 2, 20), end_date=date(2026, 3, 10),
    )
    return phases.PhaseConfig(phases=[thailand, vietnam], overrides={})


def test_date_matching_two_phases_is_unassigned_not_first_match():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 22), _overlapping_phases_config())
    assert result == phases.UNASSIGNED


def test_date_matching_only_one_of_two_overlapping_phases_is_assigned():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 1), _overlapping_phases_config())
    assert result == (1, 1, 1.0)

    result = phases.assign_phase(0, "2026-03", _row(2026, 3, 5), _overlapping_phases_config())
    assert result == (1, 2, 1.0)


# -- assign_phase: override precedence ---------------------------------

def test_override_assigns_despite_out_of_range_date():
    overrides = {(0, "2025-12", 5): (1, 1)}
    config = _phase_config(overrides)

    result = phases.assign_phase(0, "2025-12", _row(2025, 12, 1, source_row_number=5), config)
    assert result == (1, 1, 1.0)


def test_override_unassigns_despite_in_range_date():
    overrides = {(0, "2026-02", 5): (0, 0)}
    config = _phase_config(overrides)

    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 1, source_row_number=5), config)
    assert result == phases.UNASSIGNED


# -- apply_overrides: display-time overlay ------------------------------

def test_apply_overrides_handles_no_transactions():
    # A fresh install has phases (ensure_seeded creates a default one)
    # before any statement has ever been uploaded, so this must not
    # crash on an empty transactions_df — pandas' .apply(axis=1) can't
    # infer a return shape from zero rows.
    transactions_df = pd.DataFrame(columns=["transaction_id", "import_id", "source_row_number", "project_id", "phase_id", "date"])
    imports_df = pd.DataFrame(columns=["import_id", "provider_id", "statement_period"])
    phases_list = [_phase_config().phases[0]]

    result = phases.apply_overrides(transactions_df, imports_df, overrides={}, phases_list=phases_list)

    assert result.empty
    assert "is_overridden" in result.columns


def test_apply_overrides_prefers_override_over_recomputed_date_match():
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "import_id": 1, "source_row_number": 5, "project_id": 1, "phase_id": 1, "date": datetime(2026, 2, 1)},
    ])
    imports_df = pd.DataFrame([
        {"import_id": 1, "provider_id": 0, "statement_period": "2026-02"},
    ])
    # The row's date falls inside Thailand's range, but an explicit
    # override to unassigned must still win.
    overrides = {(0, "2026-02", 5): (0, 0)}
    phases_list = [_phase_config().phases[0]]

    result = phases.apply_overrides(transactions_df, imports_df, overrides, phases_list)

    row1 = result.loc[result["transaction_id"] == 1].iloc[0]
    assert row1["phase_id"] == 0
    assert bool(row1["is_overridden"]) is True


def test_apply_overrides_recomputes_phase_from_current_phases_list_not_stored_value():
    # Simulates a phase added AFTER this transaction was already ingested:
    # the stored phase_id is still 0 (unassigned at ingestion time,
    # because no such phase existed yet), and no override was ever
    # created. The date now falls inside a newly-added phase's range, so
    # the effective phase must reflect that immediately, without
    # re-ingesting the statement or manually overriding every row.
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "import_id": 1, "source_row_number": 6, "project_id": 0, "phase_id": 0, "date": datetime(2026, 3, 10)},
    ])
    imports_df = pd.DataFrame([
        {"import_id": 1, "provider_id": 0, "statement_period": "2026-03"},
    ])
    vietnam = phases.Phase(
        phase_id=2, project_id=1, name="Vietnam",
        start_date=date(2026, 3, 1), end_date=date(2026, 3, 20),
    )

    result = phases.apply_overrides(transactions_df, imports_df, overrides={}, phases_list=[vietnam])

    row1 = result.iloc[0]
    assert row1["project_id"] == 1
    assert row1["phase_id"] == 2
    assert bool(row1["is_overridden"]) is False


def test_apply_overrides_leaves_out_of_range_rows_unassigned():
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "import_id": 1, "source_row_number": 6, "project_id": 1, "phase_id": 1, "date": datetime(2026, 4, 1)},
    ])
    imports_df = pd.DataFrame([
        {"import_id": 1, "provider_id": 0, "statement_period": "2026-04"},
    ])
    phases_list = [_phase_config().phases[0]]

    result = phases.apply_overrides(transactions_df, imports_df, overrides={}, phases_list=phases_list)

    row1 = result.iloc[0]
    assert row1["project_id"] == 0
    assert row1["phase_id"] == 0


def test_apply_overrides_unassigns_rows_landing_in_an_overlap():
    # Same overlap-detection rule as assign_phase(), recomputed fresh on
    # every load rather than trusting whatever project_id/phase_id happens
    # to be stamped on the row already.
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "import_id": 1, "source_row_number": 6, "project_id": 1, "phase_id": 1, "date": datetime(2026, 2, 22)},
    ])
    imports_df = pd.DataFrame([
        {"import_id": 1, "provider_id": 0, "statement_period": "2026-02"},
    ])
    phases_list = _overlapping_phases_config().phases

    result = phases.apply_overrides(transactions_df, imports_df, overrides={}, phases_list=phases_list)

    row1 = result.iloc[0]
    assert row1["project_id"] == 0
    assert row1["phase_id"] == 0
    assert bool(row1["is_overridden"]) is False


# -- projects/phases save+load round trip -------------------------------

def test_load_projects_returns_empty_list_when_file_missing(tmp_path):
    assert phases.load_projects(tmp_path) == []


def test_load_phases_returns_empty_list_when_file_missing(tmp_path):
    assert phases.load_phases(tmp_path) == []


def test_save_and_load_projects_round_trip(tmp_path):
    project = phases.Project(project_id=2, name="Ski Trip", start_date=date(2027, 1, 1), end_date=date(2027, 1, 10))
    phases.save_projects([project], tmp_path)

    assert phases.load_projects(tmp_path) == [project]


def test_save_and_load_phases_round_trip(tmp_path):
    phase = phases.Phase(phase_id=2, project_id=2, name="Powder", start_date=date(2027, 1, 1), end_date=date(2027, 1, 10))
    phases.save_phases([phase], tmp_path)

    assert phases.load_phases(tmp_path) == [phase]


# -- ensure_seeded --------------------------------------------------------

def test_ensure_seeded_creates_files_when_missing(tmp_path):
    phases.ensure_seeded(tmp_path)

    assert (tmp_path / "projects.csv").exists()
    assert (tmp_path / "phases.csv").exists()
    assert phases.load_projects(tmp_path) == [phases.DEFAULT_PROJECT]
    assert phases.load_phases(tmp_path) == [phases.DEFAULT_PHASE]


def test_ensure_seeded_does_not_overwrite_existing_files(tmp_path):
    custom_project = phases.Project(project_id=99, name="Custom", start_date=date(2020, 1, 1), end_date=date(2020, 1, 2))
    phases.save_projects([custom_project], tmp_path)

    custom_phase = phases.Phase(phase_id=99, project_id=99, name="Custom Phase", start_date=date(2020, 1, 1), end_date=date(2020, 1, 2))
    phases.save_phases([custom_phase], tmp_path)

    phases.ensure_seeded(tmp_path)

    assert phases.load_projects(tmp_path) == [custom_project]
    assert phases.load_phases(tmp_path) == [custom_phase]


# -- overrides: overwrite, not history -----------------------------------

def test_upsert_override_overwrites_existing_row_for_same_key(tmp_path):
    phases.upsert_override(
        tmp_path, provider_id=0, statement_period="2026-02", source_row_number=5,
        project_id=1, phase_id=1, note="first",
    )
    phases.upsert_override(
        tmp_path, provider_id=0, statement_period="2026-02", source_row_number=5,
        project_id=0, phase_id=0, note="corrected",
    )

    overrides = phases.load_overrides(tmp_path)
    assert overrides == {(0, "2026-02", 5): (0, 0)}

    df = pd.read_csv(tmp_path / "phase_overrides.csv")
    assert len(df) == 1
    assert df.iloc[0]["note"] == "corrected"


def test_upsert_override_keeps_rows_for_different_keys(tmp_path):
    phases.upsert_override(
        tmp_path, provider_id=0, statement_period="2026-02", source_row_number=5,
        project_id=1, phase_id=1,
    )
    phases.upsert_override(
        tmp_path, provider_id=0, statement_period="2026-02", source_row_number=6,
        project_id=0, phase_id=0,
    )

    overrides = phases.load_overrides(tmp_path)
    assert overrides == {
        (0, "2026-02", 5): (1, 1),
        (0, "2026-02", 6): (0, 0),
    }
