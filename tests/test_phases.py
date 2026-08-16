from datetime import date, datetime

from src.domain import phases


def _row(year: int, month: int, day: int, source_row_number: int = 1) -> dict:
    return {
        "date": datetime(year, month, day),
        "source_row_number": source_row_number,
    }


def test_in_range_date_is_assigned():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 1))
    assert result == (1, 1, 1.0)


def test_out_of_range_date_is_unassigned():
    result = phases.assign_phase(0, "2026-03", _row(2026, 3, 1))
    assert result == phases.UNASSIGNED


def test_start_boundary_is_inclusive():
    result = phases.assign_phase(0, "2026-01", _row(2026, 1, 16))
    assert result == (1, 1, 1.0)


def test_end_boundary_is_inclusive():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 26))
    assert result == (1, 1, 1.0)


def test_day_after_end_boundary_is_unassigned():
    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 27))
    assert result == phases.UNASSIGNED


def test_include_override_assigns_despite_out_of_range_date(monkeypatch):
    custom_phase = phases.Phase(
        phase_id=1,
        project_id=1,
        name="Thailand",
        start_date=date(2026, 1, 16),
        end_date=date(2026, 2, 26),
        include=frozenset({(0, "2025-12", 5)}),
    )
    monkeypatch.setattr(phases, "PHASES", [custom_phase])

    result = phases.assign_phase(0, "2025-12", _row(2025, 12, 1, source_row_number=5))
    assert result == (1, 1, 1.0)


def test_exclude_override_withholds_assignment_despite_in_range_date(monkeypatch):
    custom_phase = phases.Phase(
        phase_id=1,
        project_id=1,
        name="Thailand",
        start_date=date(2026, 1, 16),
        end_date=date(2026, 2, 26),
        exclude=frozenset({(0, "2026-02", 5)}),
    )
    monkeypatch.setattr(phases, "PHASES", [custom_phase])

    result = phases.assign_phase(0, "2026-02", _row(2026, 2, 1, source_row_number=5))
    assert result == phases.UNASSIGNED
