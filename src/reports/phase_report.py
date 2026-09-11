import sys
from pathlib import Path

import pandas as pd

from src.db import storage
from src.domain import fx, phases
from src.pipelines import ingestAll


def phase_report(db_dir: Path, phase_id: int) -> dict:
    """
    Reads only the active canonical dataset, filters to phase_id, and
    converts each transaction to NIS via fx.to_nis(). Works for any phase
    (not just Thailand) and contains no CAL/Isracard-specific logic — it
    operates purely on canonical transactions.
    """

    active_df = storage.load_active_transactions(db_dir)
    _, imports_df = storage.load(db_dir)
    overrides = phases.load_overrides(db_dir)
    phases_list = phases.load_phases(db_dir)
    extra_rates = fx.load_cache(db_dir)

    effective_df = phases.apply_overrides(active_df, imports_df, overrides, phases_list)
    phase_df = effective_df[effective_df["phase_id"] == phase_id]

    nis_values = phase_df.apply(lambda row: fx.to_nis(row, extra_rates), axis=1)
    resolved_mask = nis_values.notna()
    pending_mask = phase_df.apply(fx.is_pending, axis=1)

    return {
        "total_nis": float(nis_values[resolved_mask].sum()),
        "included_count": int(resolved_mask.sum()),
        "excluded_count": int((~resolved_mask).sum()),
        # Subset of excluded_count still awaiting bank settlement (see
        # fx.is_pending) rather than unresolved for some other reason,
        # e.g. a missing exchange rate — distinct messaging in print_report.
        "pending_count": int(pending_mask.sum()),
        "unresolved_transaction_ids": phase_df.loc[~resolved_mask, "transaction_id"].tolist(),
        "totals_by_original_currency": _currency_breakdown(phase_df, "original_currency", "original_amount"),
        "totals_by_charged_currency": _currency_breakdown(phase_df, "charged_currency", "charged_amount"),
    }


def _currency_breakdown(df: pd.DataFrame, currency_column: str, amount_column: str) -> dict:
    """Per-currency {count, total} for amount_column, raw (not NIS-converted) — for sanity-checking, not the headline total."""

    if df.empty:
        return {}

    grouped = df.groupby(currency_column)[amount_column].agg(["count", "sum"])

    return {
        currency: {"count": int(row["count"]), "total": float(row["sum"])}
        for currency, row in grouped.iterrows()
    }


def print_report(db_dir: Path, phase_id: int) -> None:
    phase_name = next(
        (p.name for p in phases.load_phases(db_dir) if p.phase_id == phase_id),
        f"phase {phase_id}",
    )
    report = phase_report(db_dir, phase_id)

    print(f"=== Total spent: {phase_name} ===")
    print(f"Total: {report['total_nis']:.2f} NIS")
    print(f"Transactions included: {report['included_count']}")
    print(f"Transactions excluded/unresolved: {report['excluded_count']}")
    if report["pending_count"]:
        print(f"  of which processed by the bank (charge not yet settled): {report['pending_count']}")
    if report["unresolved_transaction_ids"]:
        print(f"Unresolved transaction_ids: {report['unresolved_transaction_ids']}")

    print("\nBy original currency:")
    for currency, stats in report["totals_by_original_currency"].items():
        print(f"  {currency}: {stats['count']} txns, {stats['total']:.2f}")

    print("\nBy charged currency:")
    for currency, stats in report["totals_by_charged_currency"].items():
        print(f"  {currency}: {stats['count']} txns, {stats['total']:.2f}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m src.reports.phase_report <phase_id>")

    print_report(ingestAll.DB_DIR, int(sys.argv[1]))
