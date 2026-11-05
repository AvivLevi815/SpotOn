from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from src.db import storage
from src.db.schema import SUB_PHASE_COLUMNS, SUB_PHASE_OVERRIDE_COLUMNS
from src.domain.phases import Phase


@dataclass(frozen=True)
class SubPhase:
    sub_phase_id: int
    phase_id: int
    name: str
    start_date: date | None
    end_date: date | None


def load_sub_phases(db_dir: Path) -> list[SubPhase]:
    """Returns [] if sub_phases.csv doesn't exist yet — unlike Project/Phase, sub-phases have no hardcoded default to bridge, so there's nothing to seed."""

    path = db_dir / "sub_phases.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path, parse_dates=["start_date", "end_date"])

    return [
        SubPhase(
            sub_phase_id=int(row.sub_phase_id),
            phase_id=int(row.phase_id),
            name=row.name,
            start_date=None if pd.isna(row.start_date) else row.start_date.date(),
            end_date=None if pd.isna(row.end_date) else row.end_date.date(),
        )
        for row in df.itertuples()
    ]


def save_sub_phases(sub_phases_list: list[SubPhase], db_dir: Path) -> None:
    rows = [
        {
            "sub_phase_id": sp.sub_phase_id,
            "phase_id": sp.phase_id,
            "name": sp.name,
            "start_date": sp.start_date.isoformat() if sp.start_date else "",
            "end_date": sp.end_date.isoformat() if sp.end_date else "",
        }
        for sp in sub_phases_list
    ]

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=SUB_PHASE_COLUMNS), db_dir / "sub_phases.csv")


def validate_dates(parent: Phase, start: date | None, end: date | None) -> str | None:
    """
    Returns an error message if start/end violate the sub-phase date
    rules relative to parent (start on/after parent.start_date, end
    on/before parent.end_date, start on/before end when both are set),
    else None. Every date is optional, so a None on either side simply
    skips the rule it would otherwise be compared against. This never
    reads or writes parent itself — the parent phase's own dates are
    never touched as a side effect of validating or saving a sub-phase.
    """

    if start is not None and start < parent.start_date:
        return f"Start date must be on or after the phase's start date ({parent.start_date.isoformat()})."
    if end is not None and end > parent.end_date:
        return f"End date must be on or before the phase's end date ({parent.end_date.isoformat()})."
    if start is not None and end is not None and start > end:
        return "Start date must be on or before end date."
    return None


def _load_override_df(db_dir: Path) -> pd.DataFrame:
    path = db_dir / "sub_phase_overrides.csv"
    if not path.exists():
        return pd.DataFrame(columns=SUB_PHASE_OVERRIDE_COLUMNS)

    return pd.read_csv(path)


def load_sub_phase_overrides(db_dir: Path) -> dict[tuple[int, str, int], int]:
    """Maps (provider_id, statement_period, source_row_number) -> sub_phase_id for every stored allocation."""

    df = _load_override_df(db_dir)

    return {
        (int(row.provider_id), row.statement_period, int(row.source_row_number)): int(row.sub_phase_id)
        for row in df.itertuples()
    }


def upsert_sub_phase_override(
    db_dir: Path,
    provider_id: int,
    statement_period: str,
    source_row_number: int,
    sub_phase_id: int,
    note: str | None = None,
) -> None:
    """
    Overwrites any existing allocation for this (provider_id,
    statement_period, source_row_number) key rather than keeping
    history — one row per key, last write wins. Never modifies
    transactions.csv — this is purely an overlay applied at display time
    by apply_sub_phase_overrides().
    """

    df = _load_override_df(db_dir)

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
        "sub_phase_id": sub_phase_id,
        "created_at": datetime.now().isoformat(),
        "note": note,
    }
    df = pd.concat([df, pd.DataFrame([new_row], columns=SUB_PHASE_OVERRIDE_COLUMNS)], ignore_index=True)

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, db_dir / "sub_phase_overrides.csv")


def delete_sub_phase_override(db_dir: Path, provider_id: int, statement_period: str, source_row_number: int) -> None:
    """Reverts a transaction to "no sub-phase" by dropping its allocation row entirely. A no-op if none exists."""

    df = _load_override_df(db_dir)

    is_same_key = (
        (df["provider_id"] == provider_id)
        & (df["statement_period"] == statement_period)
        & (df["source_row_number"] == source_row_number)
    )
    df = df[~is_same_key]

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, db_dir / "sub_phase_overrides.csv")


def delete_sub_phase(db_dir: Path, sub_phase_id: int) -> None:
    """
    Removes sub_phase_id from sub_phases.csv and purges every allocation
    row that points at it from sub_phase_overrides.csv. Never touches
    transactions.csv, phases.csv, or any other sub-phase. A transaction
    previously allocated to this sub-phase isn't modified by this
    function at all — it simply has no matching allocation row left to
    resolve to the next time apply_sub_phase_overrides() runs, so it
    displays as "no sub-phase" without anything having been nulled on it
    directly.
    """

    remaining = [sp for sp in load_sub_phases(db_dir) if sp.sub_phase_id != sub_phase_id]
    save_sub_phases(remaining, db_dir)

    df = _load_override_df(db_dir)
    df = df[df["sub_phase_id"] != sub_phase_id]
    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, db_dir / "sub_phase_overrides.csv")


def apply_sub_phase_overrides(
    effective_df: pd.DataFrame,
    sub_phase_overrides: dict[tuple[int, str, int], int],
    sub_phases_list: list[SubPhase],
) -> pd.DataFrame:
    """
    Resolves the effective sub_phase_id for every row (0 = none). Must be
    called after phases.apply_overrides() has already resolved
    effective_df's phase_id column: an allocation only applies when the
    allocated sub-phase's own phase_id still matches the row's current
    effective phase_id. This is what enforces referential integrity (a
    transaction can never display as allocated to a sub-phase of a
    different phase than its own) and what makes deleting a sub-phase, or
    editing its parent phase's dates so the transaction falls out of that
    phase, silently and non-destructively fall back to "no sub-phase"
    without ever rewriting sub_phase_overrides.csv on read. A transaction
    with no phase (phase_id == 0) can never match, since a real
    sub-phase's phase_id is never 0 — no extra branch needed for that
    case.
    """

    if effective_df.empty:
        effective_df = effective_df.copy()
        effective_df["sub_phase_id"] = pd.Series(dtype="int64")
        return effective_df

    phase_id_by_sub_phase_id = {sp.sub_phase_id: sp.phase_id for sp in sub_phases_list}

    def _resolve(row) -> int:
        key = (row["provider_id"], row["statement_period"], row["source_row_number"])
        sub_phase_id = sub_phase_overrides.get(key)
        if sub_phase_id is None:
            return 0

        parent_phase_id = phase_id_by_sub_phase_id.get(sub_phase_id)
        if parent_phase_id is None or parent_phase_id != row["phase_id"]:
            return 0

        return sub_phase_id

    effective_df = effective_df.copy()
    effective_df["sub_phase_id"] = effective_df.apply(_resolve, axis=1)

    return effective_df


def match_sub_phase(phase_id: int, row_date: date, sub_phases_list: list[SubPhase]) -> int:
    """
    Resolves the sub-phase a freshly-ingested row should auto-allocate to
    (0 = none), for auto_assign_sub_phases() below. Returns 0 if the row
    has no phase at all (phase_id == 0), if no sub-phase of that phase
    covers row_date, or if more than one does and they tie on start_date
    — an ambiguous overlap left for the user to resolve by hand via the
    Sub-Phases page rather than guessed at. Among non-tied overlapping
    matches, the one with the earliest start_date wins. A sub-phase with
    either date unset is never a candidate, the same restriction
    auto_assign_transactions_in_range applies.
    """

    if phase_id == 0:
        return 0

    candidates = sorted(
        (
            sp for sp in sub_phases_list
            if sp.phase_id == phase_id
            and sp.start_date is not None and sp.end_date is not None
            and sp.start_date <= row_date <= sp.end_date
        ),
        key=lambda sp: sp.start_date,
    )
    if not candidates:
        return 0
    if len(candidates) > 1 and candidates[0].start_date == candidates[1].start_date:
        return 0

    return candidates[0].sub_phase_id


def auto_assign_sub_phases(
    db_dir: Path,
    results: list[storage.ParsedFileResult],
    sub_phases_list: list[SubPhase],
) -> None:
    """
    Called once per ingestAll.ingest() call (covers both a plain upload
    and the Replace flow, since both route through ingest()), right after
    phase assignment, so a newly uploaded or replaced statement's own
    rows land in the right sub-phase immediately — unlike
    auto_assign_transactions_in_range(), which only sweeps transactions
    that already existed at the moment a sub-phase was created and never
    revisits rows ingested afterward. A row whose (provider_id,
    statement_period, source_row_number) already has a sub-phase
    allocation is left untouched only when that allocation is still
    referentially valid for the row's current phase_id — the same check
    apply_sub_phase_overrides() makes at display time. A stale allocation
    (e.g. a leftover override from when this exact statement_period held
    unrelated content under a different phase) is already invisible to
    the user — it resolves to "no sub-phase" on screen — so it must not
    permanently block this row from ever being auto-assigned; it's
    overwritten instead. Writes every resulting allocation in one pass
    instead of one upsert_sub_phase_override() call per row.
    """

    existing_overrides = load_sub_phase_overrides(db_dir)
    phase_id_by_sub_phase_id = {sp.sub_phase_id: sp.phase_id for sp in sub_phases_list}

    assignments = []
    for result in results:
        if result.error or not result.rows:
            continue

        for row in result.rows:
            key = (result.provider_id, result.statement_period, row["source_row_number"])
            existing_sub_phase_id = existing_overrides.get(key)
            if existing_sub_phase_id is not None and phase_id_by_sub_phase_id.get(existing_sub_phase_id) == row["phase_id"]:
                continue

            row_date = row["date"]
            if isinstance(row_date, datetime):
                row_date = row_date.date()

            sub_phase_id = match_sub_phase(row["phase_id"], row_date, sub_phases_list)
            if sub_phase_id:
                assignments.append((*key, sub_phase_id))

    if not assignments:
        return

    df = _load_override_df(db_dir)
    if not df.empty:
        keys_to_replace = {(provider_id, statement_period, source_row_number) for provider_id, statement_period, source_row_number, _ in assignments}
        is_replaced_key = df.apply(
            lambda r: (r["provider_id"], r["statement_period"], r["source_row_number"]) in keys_to_replace, axis=1,
        )
        df = df[~is_replaced_key]

    now = datetime.now().isoformat()
    new_rows_df = pd.DataFrame(
        [
            {
                "provider_id": provider_id,
                "statement_period": statement_period,
                "source_row_number": source_row_number,
                "sub_phase_id": sub_phase_id,
                "created_at": now,
                "note": None,
            }
            for provider_id, statement_period, source_row_number, sub_phase_id in assignments
        ],
        columns=SUB_PHASE_OVERRIDE_COLUMNS,
    )
    df = pd.concat([df, new_rows_df], ignore_index=True)

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, db_dir / "sub_phase_overrides.csv")


def auto_assign_transactions_in_range(
    db_dir: Path,
    sub_phase: SubPhase,
    effective_df: pd.DataFrame,
) -> int:
    """
    Called once, right after a brand-new sub-phase with both start_date
    and end_date set is saved — never on an edit of an existing
    sub-phase's dates. Writes an allocation for every transaction that
    belongs to sub_phase's parent phase, falls within
    [start_date, end_date] inclusive, and doesn't already have some
    sub-phase allocated. A transaction already allocated elsewhere (e.g.
    a transition day two sub-phases' ranges both cover) is left
    untouched — the user resolves those by hand afterward. effective_df
    must already carry resolved phase_id/sub_phase_id columns (via
    phases.apply_overrides + apply_sub_phase_overrides) plus
    provider_id/statement_period/source_row_number. Returns the count of
    transactions newly allocated, so the caller can tell the user how
    many were auto-assigned.
    """

    if sub_phase.start_date is None or sub_phase.end_date is None:
        return 0

    if effective_df.empty:
        return 0

    row_dates = effective_df["date"].dt.date
    matches = effective_df[
        (effective_df["phase_id"] == sub_phase.phase_id)
        & (effective_df["sub_phase_id"] == 0)
        & (row_dates >= sub_phase.start_date)
        & (row_dates <= sub_phase.end_date)
    ]

    for _, row in matches.iterrows():
        upsert_sub_phase_override(
            db_dir,
            provider_id=int(row["provider_id"]),
            statement_period=row["statement_period"],
            source_row_number=int(row["source_row_number"]),
            sub_phase_id=sub_phase.sub_phase_id,
        )

    return len(matches)
