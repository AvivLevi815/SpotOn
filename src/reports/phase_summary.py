import pandas as pd

from src.domain import fx, phases


def summarize_by_phase(
    effective_df: pd.DataFrame, phases_list: list[phases.Phase], extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> dict:
    """
    Summarizes NIS totals across phase-assigned transactions (phase_id !=
    0) in effective_df, both overall and broken down per phase in
    phases_list. Unassigned ("No phase") transactions are excluded from
    every total here. A transaction with no resolvable exchange rate is
    excluded from sums but counted separately, mirroring
    src/reports/thailand.py. Takes an already override-applied DataFrame
    (see phases.apply_overrides) rather than loading from disk itself, so
    callers that already have it (like the review UI) don't pay for a
    second load. extra_rates is passed straight through to fx.to_nis —
    typically the caller's fx.load_cache(db_dir) result, so a rate
    fetched live at ingest time (see fx.ensure_rates_cached) resolves
    here too, not just fx.EXCHANGE_RATES's static table.
    """

    assigned_df = effective_df[effective_df["phase_id"] != 0].copy()
    assigned_df["nis_value"] = assigned_df.apply(lambda row: fx.to_nis(row, extra_rates), axis=1)
    assigned_df["is_pending"] = assigned_df.apply(fx.is_pending, axis=1)
    resolved_mask = assigned_df["nis_value"].notna()

    per_phase = []
    for phase in phases_list:
        phase_rows = assigned_df[assigned_df["phase_id"] == phase.phase_id]
        phase_resolved = phase_rows["nis_value"].notna()

        per_phase.append({
            "phase_id": phase.phase_id,
            "project_id": phase.project_id,
            "name": phase.name,
            "start_date": phase.start_date,
            "end_date": phase.end_date,
            "total_nis": float(phase_rows.loc[phase_resolved, "nis_value"].sum()),
            "included_count": int(phase_resolved.sum()),
            "excluded_count": int((~phase_resolved).sum()),
            # Subset of excluded_count still awaiting bank settlement
            # (see fx.is_pending) rather than unresolved for some other
            # reason, e.g. a missing exchange rate — distinct messaging.
            "pending_count": int(phase_rows["is_pending"].sum()),
        })

    return {
        "total_nis": float(assigned_df.loc[resolved_mask, "nis_value"].sum()),
        "unresolved_count": int((~resolved_mask).sum()),
        "pending_count": int(assigned_df["is_pending"].sum()),
        "phases": per_phase,
    }
