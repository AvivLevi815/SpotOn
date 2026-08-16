from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class Project:
    project_id: int
    name: str
    start_date: date
    end_date: date


@dataclass(frozen=True)
class Phase:
    phase_id: int
    project_id: int
    name: str
    start_date: date
    end_date: date
    include: frozenset[tuple[int, str, int]] = field(default_factory=frozenset)
    exclude: frozenset[tuple[int, str, int]] = field(default_factory=frozenset)


PROJECTS = [
    Project(
        project_id=1,
        name="2026 Trip",
        start_date=date(2026, 1, 16),
        end_date=date(2026, 2, 26),
    ),
]

PHASES = [
    Phase(
        phase_id=1,
        project_id=1,
        name="Thailand",
        start_date=date(2026, 1, 16),
        end_date=date(2026, 2, 26),
    ),
]

UNASSIGNED = (0, 0, 0.0)


def assign_phase(provider_id: int, statement_period: str, row: dict) -> tuple[int, int, float]:
    """
    Explicit, centralized assignment rule. A row matches a phase if its
    (provider_id, statement_period, source_row_number) key is in
    phase.include, or its date falls within [start_date, end_date]
    inclusive and that key is not in phase.exclude. The key is keyed on
    statement identity + source_row_number rather than transaction_id,
    since transaction_id is reassigned on every re-ingestion of a
    statement (supersession) and would silently go stale otherwise.

    Phases are assumed non-overlapping for now; first match in PHASES
    order wins. Unmatched rows stay unassigned (project_id=0, phase_id=0,
    phase_confidence=0.0), the same convention used before this rule
    existed.
    """

    row_date = row["date"]
    if isinstance(row_date, datetime):
        row_date = row_date.date()

    key = (provider_id, statement_period, row["source_row_number"])

    for phase in PHASES:
        if key in phase.include:
            return phase.project_id, phase.phase_id, 1.0

        if key in phase.exclude:
            continue

        if phase.start_date <= row_date <= phase.end_date:
            return phase.project_id, phase.phase_id, 1.0

    return UNASSIGNED
