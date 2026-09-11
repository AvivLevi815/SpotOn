from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.domain import amount_overrides, phases, routes

MATCH_KEY_COLUMNS = ["date", "original_amount", "original_currency", "business_name"]


@dataclass(frozen=True)
class MatchResult:
    matched: list[tuple[pd.Series, pd.Series]]
    new_only: list[pd.Series]
    missing: list[pd.Series]


@dataclass(frozen=True)
class SuggestedState:
    project_id: int
    phase_id: int
    is_phase_overridden: bool
    charged_amount: float | None
    charged_currency: str | None
    amount_note: str | None
    is_amount_overridden: bool


@dataclass(frozen=True)
class RowDecision:
    """
    One new row's confirmed outcome from the review window.
    `new_row` supplies the new statement's own date/source_row_number/
    transaction_id (needed to recompute what phase this row would get
    with no override at all, so finalize_replace only pins an override
    when the chosen state actually differs from that natural default).
    `old_transaction_id` is None for a `new_only` row (nothing to
    re-point a cost-component link from). `chosen_charged_amount=None`
    means "no amount correction for this row" — set both amount fields
    together or leave both None, never one without the other.
    """

    new_row: pd.Series
    old_transaction_id: int | None
    chosen_project_id: int
    chosen_phase_id: int
    chosen_charged_amount: float | None = None
    chosen_charged_currency: str | None = None
    chosen_amount_note: str | None = None


def _match_key(row: pd.Series) -> tuple:
    row_date = row["date"]
    if hasattr(row_date, "date"):
        row_date = row_date.date()
    return (row_date, float(row["original_amount"]), row["original_currency"], row["business_name"])


def match_transactions(old_rows: pd.DataFrame, new_rows: pd.DataFrame) -> MatchResult:
    """
    Pairs old and new rows sharing the same (date, original_amount,
    original_currency, business_name) key — original_amount/currency
    rather than charged_amount/currency, since the charged side is
    exactly what can legitimately change between two statements for the
    same statement_period (e.g. a CAL charge settling from unresolved to
    a real value), making it a poor identity key.

    Rows are grouped by that key and paired positionally within each
    group (ordered by source_row_number), so duplicate same-day/
    same-amount/same-merchant charges pair up 1:1 instead of every one
    of them colliding on a single arbitrary match. A leftover old row
    (its key had fewer new rows than old) ends up in `missing`; a
    leftover new row ends up in `new_only`.
    """

    def _grouped(df: pd.DataFrame) -> dict[tuple, list[pd.Series]]:
        groups: dict[tuple, list[pd.Series]] = {}
        for _, row in df.sort_values("source_row_number").iterrows():
            groups.setdefault(_match_key(row), []).append(row)
        return groups

    old_groups = _grouped(old_rows)
    new_groups = _grouped(new_rows)

    matched: list[tuple[pd.Series, pd.Series]] = []
    missing: list[pd.Series] = []
    for key, old_group in old_groups.items():
        new_group = new_groups.get(key, [])
        matched.extend(zip(old_group, new_group))
        missing.extend(old_group[len(new_group):])

    new_only: list[pd.Series] = []
    for key, new_group in new_groups.items():
        old_count = len(old_groups.get(key, []))
        new_only.extend(new_group[old_count:])

    return MatchResult(matched=matched, new_only=new_only, missing=missing)


def suggested_state(
    db_dir: Path,
    provider_id: int,
    statement_period: str,
    old_row: pd.Series,
) -> SuggestedState:
    """
    The old row's effective phase and amount correction — what a user
    would currently see for it on the Home page — used to seed the
    review window's default for its matched new row. `is_phase_overridden`
    / `is_amount_overridden` distinguish an explicit correction (which is
    always worth carrying forward) from a plain date-range match (which
    the new row will very likely reproduce on its own, since it's the
    same transaction on the same date — see finalize_replace).
    """

    phase_config = phases.load_phase_config(db_dir)
    key = (provider_id, statement_period, int(old_row["source_row_number"]))
    is_phase_overridden = key in phase_config.overrides

    project_id, phase_id, _ = phases.assign_phase(
        provider_id, statement_period, dict(old_row), phase_config,
    )

    override = amount_overrides.load_amount_overrides(db_dir).get(key)
    if override is None:
        return SuggestedState(
            project_id=project_id, phase_id=phase_id, is_phase_overridden=is_phase_overridden,
            charged_amount=None, charged_currency=None, amount_note=None, is_amount_overridden=False,
        )

    charged_amount, charged_currency, note = override
    return SuggestedState(
        project_id=project_id, phase_id=phase_id, is_phase_overridden=is_phase_overridden,
        charged_amount=charged_amount, charged_currency=charged_currency, amount_note=note,
        is_amount_overridden=True,
    )


def finalize_replace(
    db_dir: Path,
    provider_id: int,
    statement_period: str,
    decisions: list[RowDecision],
) -> None:
    """
    Applies the review window's confirmed decisions: for each row, a
    phase override is only written when the chosen phase actually
    differs from what plain, override-free assignment would give that
    row — otherwise every replace would permanently pin every row's
    phase, defeating apply_overrides()'s "recompute from phases_list on
    every load" retroactivity (docs/decisions/2026-08-18). An amount
    correction is written whenever chosen_charged_amount is set — there's
    no equivalent "natural" amount to compare against, since a correction
    is inherently an explicit fact the parsed data doesn't have.

    Also re-points any cost-component link that pointed at a matched old
    transaction_id onto its corresponding new transaction_id, so a
    booked cost component doesn't silently lose its linked spend across
    the replace (transaction_id is reassigned on every re-ingestion).
    """

    phases_list = phases.load_phases(db_dir)

    for decision in decisions:
        natural_project_id, natural_phase_id, _ = phases.assign_phase(
            provider_id, statement_period, dict(decision.new_row),
            phases.PhaseConfig(phases=phases_list, overrides={}),
        )
        if (decision.chosen_project_id, decision.chosen_phase_id) != (natural_project_id, natural_phase_id):
            phases.upsert_override(
                db_dir, provider_id, statement_period, int(decision.new_row["source_row_number"]),
                project_id=decision.chosen_project_id, phase_id=decision.chosen_phase_id,
            )

        if decision.chosen_charged_amount is not None:
            amount_overrides.upsert_amount_override(
                db_dir, provider_id, statement_period, int(decision.new_row["source_row_number"]),
                charged_amount=decision.chosen_charged_amount,
                charged_currency=decision.chosen_charged_currency,
                note=decision.chosen_amount_note,
            )

    id_map = {
        int(decision.old_transaction_id): int(decision.new_row["transaction_id"])
        for decision in decisions
        if decision.old_transaction_id is not None
    }
    if id_map:
        links = routes.load_transaction_links(db_dir)
        repointed = [
            routes.TransactionLink(
                link_id=link.link_id,
                component_id=link.component_id,
                transaction_id=id_map.get(link.transaction_id, link.transaction_id),
            )
            for link in links
        ]
        routes.save_transaction_links(repointed, db_dir)
