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

def test_apply_overrides_overlays_without_recomputing_date_logic():
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "import_id": 1, "source_row_number": 5, "project_id": 1, "phase_id": 1},
        {"transaction_id": 2, "import_id": 1, "source_row_number": 6, "project_id": 0, "phase_id": 0},
    ])
    imports_df = pd.DataFrame([
        {"import_id": 1, "provider_id": 0, "statement_period": "2026-02"},
    ])
    # Row 1's stored phase_id is already 1 (Thailand); the override forces
    # it to unassigned regardless, proving no date/rule logic is re-run.
    overrides = {(0, "2026-02", 5): (0, 0)}

    result = phases.apply_overrides(transactions_df, imports_df, overrides)

    row1 = result.loc[result["transaction_id"] == 1].iloc[0]
    assert row1["phase_id"] == 0
    assert bool(row1["is_overridden"]) is True

    row2 = result.loc[result["transaction_id"] == 2].iloc[0]
    assert row2["phase_id"] == 0
    assert bool(row2["is_overridden"]) is False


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
