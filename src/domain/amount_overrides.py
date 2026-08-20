from datetime import datetime
from pathlib import Path

import pandas as pd

from src.db import storage
from src.db.schema import AMOUNT_OVERRIDE_COLUMNS

MAX_NOTE_LENGTH = 15


def _load_df(db_dir: Path) -> pd.DataFrame:
    path = db_dir / "amount_overrides.csv"
    if not path.exists():
        return pd.DataFrame(columns=AMOUNT_OVERRIDE_COLUMNS)

    return pd.read_csv(path)


def load_amount_overrides(db_dir: Path) -> dict[tuple[int, str, int], tuple[float, str, str | None]]:
    """Maps (provider_id, statement_period, source_row_number) -> (charged_amount, charged_currency, note) for every stored manual correction."""

    df = _load_df(db_dir)

    return {
        (int(row.provider_id), row.statement_period, int(row.source_row_number)):
            (float(row.charged_amount), row.charged_currency, None if pd.isna(row.note) else row.note)
        for row in df.itertuples()
    }


def upsert_amount_override(
    db_dir: Path,
    provider_id: int,
    statement_period: str,
    source_row_number: int,
    charged_amount: float,
    charged_currency: str,
    note: str | None = None,
) -> None:
    """
    Overwrites any existing correction for this (provider_id,
    statement_period, source_row_number) key rather than keeping history —
    one row per key, last write wins. The row this overlays never
    modifies transactions.csv itself, so re-editing always starts from
    the same untouched parsed value, and reverting (delete_amount_override)
    is just removing this row — there is no separate "original value" to
    track, since the parsed value was never overwritten in the first place.
    """

    if note is not None and len(note) > MAX_NOTE_LENGTH:
        raise ValueError(f"note must be at most {MAX_NOTE_LENGTH} characters, got {len(note)!r}")

    df = _load_df(db_dir)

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
        "charged_amount": charged_amount,
        "charged_currency": charged_currency,
        "note": note,
        "created_at": datetime.now().isoformat(),
    }
    df = pd.concat([df, pd.DataFrame([new_row], columns=AMOUNT_OVERRIDE_COLUMNS)], ignore_index=True)

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, db_dir / "amount_overrides.csv")


def delete_amount_override(db_dir: Path, provider_id: int, statement_period: str, source_row_number: int) -> None:
    """Reverts a transaction to its parsed value by dropping its correction row entirely. A no-op if none exists."""

    df = _load_df(db_dir)

    is_same_key = (
        (df["provider_id"] == provider_id)
        & (df["statement_period"] == statement_period)
        & (df["source_row_number"] == source_row_number)
    )
    df = df[~is_same_key]

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, db_dir / "amount_overrides.csv")


def apply_amount_overrides(
    effective_df: pd.DataFrame,
    amount_overrides: dict[tuple[int, str, int], tuple[float, str, str | None]],
) -> pd.DataFrame:
    """
    Overlays charged_amount/charged_currency with any matching manual
    correction, adding is_amount_overridden and amount_override_note
    columns. Also keeps the pre-overlay values under
    parsed_charged_amount/parsed_charged_currency — transactions.csv is
    never modified by a correction, so these are always the true
    original, useful for showing what a correction changed (e.g. the
    revert control) without a second read of transactions.csv.
    effective_df must already carry provider_id and statement_period
    (e.g. from phases.apply_overrides's merge).
    """

    RESULT_COLUMNS = [
        "charged_amount", "charged_currency", "is_amount_overridden",
        "amount_override_note", "parsed_charged_amount", "parsed_charged_currency",
    ]

    if effective_df.empty:
        effective_df = effective_df.copy()
        effective_df["is_amount_overridden"] = pd.Series(dtype=bool)
        effective_df["amount_override_note"] = pd.Series(dtype=object)
        effective_df["parsed_charged_amount"] = pd.Series(dtype=float)
        effective_df["parsed_charged_currency"] = pd.Series(dtype=object)
        return effective_df

    def _resolve(row) -> pd.Series:
        key = (row["provider_id"], row["statement_period"], row["source_row_number"])
        override = amount_overrides.get(key)
        parsed_amount = row["charged_amount"]
        parsed_currency = row["charged_currency"]

        if override is None:
            return pd.Series({
                "charged_amount": parsed_amount,
                "charged_currency": parsed_currency,
                "is_amount_overridden": False,
                "amount_override_note": None,
                "parsed_charged_amount": parsed_amount,
                "parsed_charged_currency": parsed_currency,
            })

        charged_amount, charged_currency, note = override
        return pd.Series({
            "charged_amount": charged_amount,
            "charged_currency": charged_currency,
            "is_amount_overridden": True,
            "amount_override_note": note,
            "parsed_charged_amount": parsed_amount,
            "parsed_charged_currency": parsed_currency,
        })

    resolved = effective_df.apply(_resolve, axis=1)
    effective_df = effective_df.copy()
    effective_df[RESULT_COLUMNS] = resolved

    return effective_df
