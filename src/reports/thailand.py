from pathlib import Path

import pandas as pd

from src.db import storage
from src.domain import fx, phases
from src.pipelines import ingestAll

THAILAND_PHASE = next(p for p in phases.PHASES if p.name == "Thailand")


def thailand_report(db_dir: Path) -> dict:
    """
    Reads only the active canonical dataset, filters to the Thailand
    phase, and converts each transaction to NIS via fx.to_nis(). Contains
    no CAL/Isracard-specific logic — it operates purely on canonical
    transactions.
    """

    active_df = storage.load_active_transactions(db_dir)
    phase_df = active_df[active_df["phase_id"] == THAILAND_PHASE.phase_id]

    nis_values = phase_df.apply(fx.to_nis, axis=1)
    resolved_mask = nis_values.notna()

    return {
        "total_nis": float(nis_values[resolved_mask].sum()),
        "included_count": int(resolved_mask.sum()),
        "excluded_count": int((~resolved_mask).sum()),
        "unresolved_transaction_ids": phase_df.loc[~resolved_mask, "transaction_id"].tolist(),
        "totals_by_original_currency": _currency_breakdown(phase_df, "original_currency", "original_amount"),
        "totals_by_charged_currency": _currency_breakdown(phase_df, "charged_currency", "charged_amount"),
    }


def _currency_breakdown(df: pd.DataFrame, currency_column: str, amount_column: str) -> dict:
    if df.empty:
        return {}

    grouped = df.groupby(currency_column)[amount_column].agg(["count", "sum"])

    return {
        currency: {"count": int(row["count"]), "total": float(row["sum"])}
        for currency, row in grouped.iterrows()
    }


def print_report(db_dir: Path = ingestAll.DB_DIR) -> None:
    report = thailand_report(db_dir)

    print("=== Total spent in Thailand ===")
    print(f"Total: {report['total_nis']:.2f} NIS")
    print(f"Transactions included: {report['included_count']}")
    print(f"Transactions excluded/unresolved: {report['excluded_count']}")
    if report["unresolved_transaction_ids"]:
        print(f"Unresolved transaction_ids: {report['unresolved_transaction_ids']}")

    print("\nBy original currency:")
    for currency, stats in report["totals_by_original_currency"].items():
        print(f"  {currency}: {stats['count']} txns, {stats['total']:.2f}")

    print("\nBy charged currency:")
    for currency, stats in report["totals_by_charged_currency"].items():
        print(f"  {currency}: {stats['count']} txns, {stats['total']:.2f}")


if __name__ == "__main__":
    print_report()
