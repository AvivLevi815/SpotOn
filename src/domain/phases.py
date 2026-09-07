from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from src.db import storage
from src.db.schema import OVERRIDE_COLUMNS, PHASE_COLUMNS, PROJECT_COLUMNS

UNASSIGNED = (0, 0, 0.0)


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


@dataclass(frozen=True)
class PhaseConfig:
    phases: list[Phase]
    overrides: dict[tuple[int, str, int], tuple[int, int]]


# The values PROJECTS/PHASES were hardcoded to before this module moved to
# data-backed config. Used only by ensure_seeded() to bridge a db/ that
# predates this change without invalidating already-ingested transactions'
# project_id/phase_id.
DEFAULT_PROJECT = Project(
    project_id=1,
    name="2026 Trip",
    start_date=date(2026, 1, 16),
    end_date=date(2026, 2, 26),
)

DEFAULT_PHASE = Phase(
    phase_id=1,
    project_id=1,
    name="Thailand",
    start_date=date(2026, 1, 16),
    end_date=date(2026, 2, 26),
)


def load_projects(db_dir: Path) -> list[Project]:
    """Returns [] rather than raising if projects.csv doesn't exist yet (e.g. before ensure_seeded has run)."""

    path = db_dir / "projects.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path, parse_dates=["start_date", "end_date"])

    return [
        Project(
            project_id=int(row.project_id),
            name=row.name,
            start_date=row.start_date.date(),
            end_date=row.end_date.date(),
        )
        for row in df.itertuples()
    ]


def load_phases(db_dir: Path) -> list[Phase]:
    """Returns [] rather than raising if phases.csv doesn't exist yet (e.g. before ensure_seeded has run)."""

    path = db_dir / "phases.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path, parse_dates=["start_date", "end_date"])

    return [
        Phase(
            phase_id=int(row.phase_id),
            project_id=int(row.project_id),
            name=row.name,
            start_date=row.start_date.date(),
            end_date=row.end_date.date(),
        )
        for row in df.itertuples()
    ]


def save_projects(projects: list[Project], db_dir: Path) -> None:
    rows = [
        {
            "project_id": p.project_id,
            "name": p.name,
            "start_date": p.start_date.isoformat(),
            "end_date": p.end_date.isoformat(),
        }
        for p in projects
    ]

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=PROJECT_COLUMNS), db_dir / "projects.csv")


def save_phases(phases_list: list[Phase], db_dir: Path) -> None:
    rows = [
        {
            "phase_id": p.phase_id,
            "project_id": p.project_id,
            "name": p.name,
            "start_date": p.start_date.isoformat(),
            "end_date": p.end_date.isoformat(),
        }
        for p in phases_list
    ]

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=PHASE_COLUMNS), db_dir / "phases.csv")


def _load_overrides_df(db_dir: Path) -> pd.DataFrame:
    path = db_dir / "phase_overrides.csv"
    if not path.exists():
        return pd.DataFrame(columns=OVERRIDE_COLUMNS)

    return pd.read_csv(path)


def load_overrides(db_dir: Path) -> dict[tuple[int, str, int], tuple[int, int]]:
    """Maps (provider_id, statement_period, source_row_number) -> (project_id, phase_id) for every stored override."""

    df = _load_overrides_df(db_dir)

    return {
        (int(row.provider_id), row.statement_period, int(row.source_row_number)):
            (int(row.project_id), int(row.phase_id))
        for row in df.itertuples()
    }


def upsert_override(
    db_dir: Path,
    provider_id: int,
    statement_period: str,
    source_row_number: int,
    project_id: int,
    phase_id: int,
    note: str | None = None,
) -> None:
    """
    Overwrites any existing override for this (provider_id,
    statement_period, source_row_number) key rather than keeping history —
    one row per key, last write wins.
    """

    df = _load_overrides_df(db_dir)

    is_same_key = (
        (df["provider_id"] == provider_id)
        & (df["statement_period"] == statement_period)
        & (df["source_row_number"] == source_row_number)
    )
    df = df[~is_same_key]

    new_row = {
        "provider_id": provider_id,
        "statement_period": statement_period,
        "source_row_number": source_row_number,
        "project_id": project_id,
        "phase_id": phase_id,
        "created_at": datetime.now().isoformat(),
        "note": note,
    }
    df = pd.concat([df, pd.DataFrame([new_row], columns=OVERRIDE_COLUMNS)], ignore_index=True)

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, db_dir / "phase_overrides.csv")


def ensure_seeded(db_dir: Path) -> None:
    """
    Writes db/projects.csv and db/phases.csv with the original hardcoded
    2026 Trip / Thailand values, but only if those files don't already
    exist. This is the one-time bridge from code-based to data-based
    config: a fresh db/ (or one that predates this change) keeps working
    identically without a manual migration step, since already-ingested
    transactions have project_id=1/phase_id=1 baked in from the previous
    hardcoded values.
    """

    if not (db_dir / "projects.csv").exists():
        save_projects([DEFAULT_PROJECT], db_dir)

    if not (db_dir / "phases.csv").exists():
        save_phases([DEFAULT_PHASE], db_dir)


def load_phase_config(db_dir: Path) -> PhaseConfig:
    ensure_seeded(db_dir)

    return PhaseConfig(
        phases=load_phases(db_dir),
        overrides=load_overrides(db_dir),
    )


def _match_phase_by_date(row_date: date, phases_list: list[Phase]) -> tuple[int, int] | None:
    """
    The phase whose inclusive date range contains row_date, or None if zero
    phases match — or if more than one does. Phases aren't supposed to
    overlap, but nothing enforces that when they're created/edited, so a
    genuine overlap is treated the same as no match at all (unassigned)
    rather than arbitrarily picking whichever phase happens to be listed
    first — silently picking a phase here would be a guess, not a fact.
    """

    matches = [
        (phase.project_id, phase.phase_id)
        for phase in phases_list
        if phase.start_date <= row_date <= phase.end_date
    ]

    return matches[0] if len(matches) == 1 else None


def assign_phase(
    provider_id: int,
    statement_period: str,
    row: dict,
    phase_config: PhaseConfig,
) -> tuple[int, int, float]:
    """
    Explicit, centralized assignment rule. An override for this row's
    (provider_id, statement_period, source_row_number) key wins outright
    — including a (0, 0) override meaning "explicitly unassigned" — and is
    checked globally, before any phase's date range, so its meaning
    doesn't depend on phase list order. Only when no override exists does
    the row fall through to per-phase date-range matching (inclusive on
    both ends). The key is statement identity + source_row_number rather
    than transaction_id, since transaction_id is reassigned on every
    re-ingestion of a statement (supersession) and would silently go stale
    otherwise.

    Two or more phases whose date ranges both contain the row's date are
    treated as a conflict, not resolved by list order — see
    _match_phase_by_date(). Unmatched (or conflicting) rows stay unassigned
    (project_id=0, phase_id=0, phase_confidence=0.0). This result is
    stamped onto the transaction at ingestion time as a starting point —
    see apply_overrides() for why it isn't the final word for display.
    """

    key = (provider_id, statement_period, row["source_row_number"])

    if key in phase_config.overrides:
        project_id, phase_id = phase_config.overrides[key]
        return (project_id, phase_id, 1.0) if phase_id else UNASSIGNED

    row_date = row["date"]
    if isinstance(row_date, datetime):
        row_date = row_date.date()

    match = _match_phase_by_date(row_date, phase_config.phases)
    if match is None:
        return UNASSIGNED

    project_id, phase_id = match
    return project_id, phase_id, 1.0


def apply_overrides(
    transactions_df: pd.DataFrame,
    imports_df: pd.DataFrame,
    overrides: dict[tuple[int, str, int], tuple[int, int]],
    phases_list: list[Phase],
) -> pd.DataFrame:
    """
    Resolves the effective project_id/phase_id for every row: an override
    wins outright, exactly as in assign_phase(). Otherwise the phase is
    recomputed fresh from phases_list's date ranges rather than trusting
    the project_id/phase_id stamped on the row at ingestion time —
    assign_phase() only runs once, when a statement is first ingested, so
    the stored value would otherwise go stale as soon as a phase is added
    or its date range edited afterward, silently excluding
    already-ingested transactions from a phase that now covers their
    date. Adds an is_overridden column so callers can distinguish
    manually-corrected rows from ones matched by the automatic rule.
    transactions_df doesn't carry provider_id/statement_period directly,
    so those are recovered by joining through import_id against
    imports_df.
    """

    merged = transactions_df.merge(
        imports_df[["import_id", "provider_id", "statement_period"]],
        on="import_id",
        how="left",
    )

    if merged.empty:
        # merged.apply(axis=1) can't infer a return shape from zero rows
        # and raises rather than producing an empty result — hit on a
        # fresh install (ensure_seeded() creates a default phase before
        # any statement has ever been uploaded, so this path runs before
        # any real data exists), not just a hypothetical.
        merged["is_overridden"] = pd.Series(dtype=bool)
        return merged.drop(columns=["provider_id", "statement_period"])

    def _resolve(row) -> pd.Series:
        key = (row["provider_id"], row["statement_period"], row["source_row_number"])
        override = overrides.get(key)

        if override is not None:
            project_id, phase_id = override
            return pd.Series({
                "project_id": project_id,
                "phase_id": phase_id,
                "is_overridden": True,
            })

        row_date = row["date"]
        if isinstance(row_date, datetime):
            row_date = row_date.date()

        match = _match_phase_by_date(row_date, phases_list)
        project_id, phase_id = match if match is not None else UNASSIGNED[:2]

        return pd.Series({
            "project_id": project_id,
            "phase_id": phase_id,
            "is_overridden": False,
        })

    resolved = merged.apply(_resolve, axis=1)
    merged[["project_id", "phase_id", "is_overridden"]] = resolved

    return merged.drop(columns=["provider_id", "statement_period"])
