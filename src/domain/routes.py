from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src.db import storage
from src.db.schema import (
    COMPONENT_TRANSACTION_LINK_COLUMNS,
    COST_COMPONENT_COLUMNS,
    ROUTE_COLUMNS,
    SCENARIO_COLUMNS,
)
from src.domain import amount_overrides, fx, phases

COST_SOURCES = ["estimate", "fixed"]

# Every scenario type this screen understands. A scenario created via a +
# tile always starts as this generic type and can be changed afterward.
SCENARIO_TYPES: dict[str, str] = {
    "flight": "Flight",
    "ferry": "Ferry / sail",
    "daily_travel": "Destination",
    "other": "Other",
}

# What a scenario of each type is pre-populated with: just ONE starter
# component (its first suggestion) rather than a full set — the user adds
# more as needed rather than facing several pre-filled boxes at once. A car
# rental (or a van rental, or hike-specific gear) isn't its own scenario
# type — it's just a component a user can add (by name, via the "Add a
# component" form) to whichever scenario it belongs to.
DEFAULT_COMPONENT_NAMES: dict[str, list[str]] = {
    "flight": ["Fare"],
    "ferry": ["Passenger fare", "Vehicle fare"],
    "daily_travel": ["Accommodation", "Food", "Local transport", "Attractions"],
    "other": ["Cost"],
}

# Types a duration in days is actually meaningful for (a flight has no
# "how many days" question) — purely a UI enable/disable signal now, not
# tied to any cost calculation (components are flat overall amounts).
TYPES_WITH_DURATION: set[str] = {"daily_travel"}

# Types simple enough (a single date, a single cost) that the UI skips
# the generic Name/Cost-components list entirely in favor of one Price
# field + a "Price unknown" checkbox, backed by a single always-present
# cost component — see src/ui/pages/🔮_future.py's
# _render_scenario_type_picker and _render_scenario_edit.
TYPES_WITH_SIMPLE_PRICE_UI: set[str] = {"flight", "other"}

# Gap left between order_index values so there's always room to insert a
# new scenario between two existing ones (midpoint) without running out
# of precision after a handful of inserts in the same gap.
ORDER_INDEX_GAP = 1000.0


@dataclass(frozen=True)
class Route:
    route_id: int
    name: str
    notes: str
    num_travelers: int
    travel_style: str  # free text describing how this trip will differ from past travel (see build_estimate_prompt)


@dataclass(frozen=True)
class Scenario:
    scenario_id: int
    route_id: int
    order_index: float  # sequence position — what "+" insertion targets; independent of start_date
    type: str
    label: str
    start_date: date  # display-only now; doesn't drive ordering
    duration_days: int | None
    places: str | None


@dataclass(frozen=True)
class CostComponent:
    component_id: int
    scenario_id: int
    name: str
    cost_source: str  # one of COST_SOURCES
    manual_price: float  # NIS, only meaningful when cost_source == "fixed" — see component_cost()
    budget_cost: float  # only meaningful when cost_source == "estimate"
    comfort_cost: float
    luxury_cost: float
    researched_date: date | None


@dataclass(frozen=True)
class TransactionLink:
    link_id: int
    component_id: int
    transaction_id: int


# ---------------------------------------------------------------------
# Load / save — same shape as src/domain/phases.py: [] / empty frame if
# the CSV doesn't exist yet, whole-list save (no per-row upsert, since
# these are edited as a full form rather than keyed corrections).
# ---------------------------------------------------------------------

def load_routes(db_dir: Path) -> list[Route]:
    path = db_dir / "routes.csv"
    if not path.exists():
        return []

    # Backfills any column added to the schema after this file was last
    # written (same reasoning as storage.load() for transactions.csv), so
    # an older db/ doesn't crash with an AttributeError on the missing
    # column — it just reads back as NaN, same as an unset optional field.
    df = pd.read_csv(path).reindex(columns=ROUTE_COLUMNS)
    return [
        Route(
            route_id=int(row.route_id), name=row.name, notes="" if pd.isna(row.notes) else row.notes,
            num_travelers=int(row.num_travelers),
            travel_style="" if pd.isna(row.travel_style) else row.travel_style,
        )
        for row in df.itertuples()
    ]


def save_routes(routes: list[Route], db_dir: Path) -> None:
    rows = [
        {
            "route_id": r.route_id, "name": r.name, "notes": r.notes, "num_travelers": r.num_travelers,
            "travel_style": r.travel_style,
        }
        for r in routes
    ]
    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=ROUTE_COLUMNS), db_dir / "routes.csv")


def load_scenarios(db_dir: Path) -> list[Scenario]:
    path = db_dir / "scenarios.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path).reindex(columns=SCENARIO_COLUMNS)
    return [
        Scenario(
            scenario_id=int(row.scenario_id), route_id=int(row.route_id), order_index=float(row.order_index),
            type=row.type, label=row.label, start_date=date.fromisoformat(row.start_date),
            duration_days=None if pd.isna(row.duration_days) else int(row.duration_days),
            places=None if pd.isna(row.places) else row.places,
        )
        for row in df.itertuples()
    ]


def save_scenarios(scenarios: list[Scenario], db_dir: Path) -> None:
    rows = [
        {
            "scenario_id": s.scenario_id, "route_id": s.route_id, "order_index": s.order_index,
            "type": s.type, "label": s.label, "start_date": s.start_date.isoformat(),
            "duration_days": s.duration_days, "places": s.places,
        }
        for s in scenarios
    ]
    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=SCENARIO_COLUMNS), db_dir / "scenarios.csv")


def load_cost_components(db_dir: Path) -> list[CostComponent]:
    path = db_dir / "scenario_cost_components.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path).reindex(columns=COST_COMPONENT_COLUMNS)
    return [
        CostComponent(
            component_id=int(row.component_id), scenario_id=int(row.scenario_id), name=row.name,
            cost_source=row.cost_source, manual_price=float(row.manual_price),
            budget_cost=float(row.budget_cost), comfort_cost=float(row.comfort_cost), luxury_cost=float(row.luxury_cost),
            researched_date=None if pd.isna(row.researched_date) else date.fromisoformat(row.researched_date),
        )
        for row in df.itertuples()
    ]


def save_cost_components(components: list[CostComponent], db_dir: Path) -> None:
    rows = [
        {
            "component_id": c.component_id, "scenario_id": c.scenario_id, "name": c.name,
            "cost_source": c.cost_source, "manual_price": c.manual_price,
            "budget_cost": c.budget_cost, "comfort_cost": c.comfort_cost, "luxury_cost": c.luxury_cost,
            "researched_date": c.researched_date.isoformat() if c.researched_date else None,
        }
        for c in components
    ]
    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=COST_COMPONENT_COLUMNS), db_dir / "scenario_cost_components.csv")


def load_transaction_links(db_dir: Path) -> list[TransactionLink]:
    path = db_dir / "component_transaction_links.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path).reindex(columns=COMPONENT_TRANSACTION_LINK_COLUMNS)
    return [
        TransactionLink(link_id=int(row.link_id), component_id=int(row.component_id), transaction_id=int(row.transaction_id))
        for row in df.itertuples()
    ]


def save_transaction_links(links: list[TransactionLink], db_dir: Path) -> None:
    rows = [
        {"link_id": l.link_id, "component_id": l.component_id, "transaction_id": l.transaction_id}
        for l in links
    ]
    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=COMPONENT_TRANSACTION_LINK_COLUMNS), db_dir / "component_transaction_links.csv")


def load_priceable_transactions(db_dir: Path) -> pd.DataFrame:
    """
    Active transactions (manual amount corrections applied), trimmed to
    the columns useful for searching/linking a component to real spend and
    computing its actual NIS cost. Doesn't need phase data — a component
    can be linked to a transaction regardless of what phase it's assigned
    to.
    """

    active_df = storage.load_active_transactions(db_dir)
    _, imports_df = storage.load(db_dir)

    merged = active_df.merge(
        imports_df[["import_id", "provider_id", "statement_period"]], on="import_id", how="left",
    )
    overrides = amount_overrides.load_amount_overrides(db_dir)
    effective = amount_overrides.apply_amount_overrides(merged, overrides)

    return effective[["transaction_id", "date", "business_name", "charged_amount", "charged_currency"]]


def historical_spending_transactions(db_dir: Path) -> pd.DataFrame:
    """
    Every active transaction assigned to a real trip phase (project_id !=
    0 — the (0, 0) override sentinel means "explicitly unassigned", not a
    trip; see phases.assign_phase), converted to NIS, sorted by date.
    Feeds build_estimate_prompt() with the traveler's own real spending
    history instead of generic travel-guide numbers. Deliberately not
    bucketed into categories (accommodation/food/...) here — an LLM
    reading raw merchant names does that far more reliably than a
    hardcoded keyword list we'd have to maintain across every country and
    provider. A transaction with no resolvable NIS amount (see
    fx.to_nis) is dropped rather than shown with a missing amount.
    """

    active_df = storage.load_active_transactions(db_dir)
    _, imports_df = storage.load(db_dir)
    overrides = phases.load_overrides(db_dir)
    phases_list = phases.load_phases(db_dir)
    extra_rates = fx.load_cache(db_dir)

    effective_df = phases.apply_overrides(active_df, imports_df, overrides, phases_list)
    trip_df = effective_df[effective_df["project_id"] != 0].copy()
    if trip_df.empty:
        return pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"])

    phase_names = {p.phase_id: p.name for p in phases_list}
    trip_df["phase_name"] = trip_df["phase_id"].map(phase_names).fillna("Unknown trip")
    trip_df["amount_nis"] = trip_df.apply(lambda row: fx.to_nis(row, extra_rates), axis=1)
    trip_df = trip_df[trip_df["amount_nis"].notna()]

    return trip_df[["date", "phase_name", "business_name", "amount_nis"]].sort_values("date").reset_index(drop=True)


# ---------------------------------------------------------------------
# Cost computation
# ---------------------------------------------------------------------

def linked_transactions_total_nis(
    transaction_ids: list[int], transactions_df: pd.DataFrame, extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> tuple[float, int]:
    """
    Sums fx.to_nis() over the linked rows found in transactions_df.
    Returns (total_nis, unresolved_count) — a row that's bank-pending or
    has no exchange rate for its date is excluded from the sum but
    counted, so the caller can flag "actual cost is still partial"
    instead of silently under-reporting it as a lower total. extra_rates
    is passed straight through to fx.to_nis — typically the caller's
    fx.load_cache(db_dir) result.
    """

    total = 0.0
    unresolved = 0

    for transaction_id in transaction_ids:
        matches = transactions_df.loc[transactions_df["transaction_id"] == transaction_id]
        if matches.empty:
            continue

        nis = fx.to_nis(matches.iloc[0], extra_rates)
        if nis is None:
            unresolved += 1
        else:
            total += nis

    return total, unresolved


def component_cost(
    component: CostComponent, linked_transaction_ids: list[int], priceable_transactions_df: pd.DataFrame,
    extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> dict:
    """
    Resolves one component's contribution to budget/comfort/luxury, plus
    "booked" — its contribution to what's actually known/paid right now.
    A "fixed" component (booked/known) contributes the same number to all
    four — any linked real transaction(s) plus its own manual_price,
    combined (e.g. a flight already charged, linked, plus a manual price
    for a deposit paid separately). An "estimate" component ("price
    unknown") contributes its own researched budget/comfort/luxury
    numbers, which start at 0 until filled in later by the estimator —
    there's no user-facing entry for these three numbers — but never
    contributes to "booked", since nothing is actually known/paid for it
    yet. The UI only surfaces "booked" today; budget/comfort/luxury are
    kept for when the estimator is wired up.
    """

    if component.cost_source == "fixed":
        transactions_total, unresolved = linked_transactions_total_nis(linked_transaction_ids, priceable_transactions_df, extra_rates)
        total = transactions_total + component.manual_price
        return {"budget": total, "comfort": total, "luxury": total, "booked": total, "unresolved_count": unresolved}

    return {
        "budget": component.budget_cost, "comfort": component.comfort_cost, "luxury": component.luxury_cost,
        "booked": 0.0, "unresolved_count": 0,
    }


def scenario_cost(
    components: list[CostComponent], links_by_component: dict[int, list[int]], priceable_transactions_df: pd.DataFrame,
    extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> dict:
    """A scenario's totals are just the sum of its components' own contributions — no scenario-level cost_source anymore."""

    totals = {"budget": 0.0, "comfort": 0.0, "luxury": 0.0, "booked": 0.0, "unresolved_count": 0}
    for component in components:
        linked_ids = links_by_component.get(component.component_id, [])
        cc = component_cost(component, linked_ids, priceable_transactions_df, extra_rates)
        totals["budget"] += cc["budget"]
        totals["comfort"] += cc["comfort"]
        totals["luxury"] += cc["luxury"]
        totals["booked"] += cc["booked"]
        totals["unresolved_count"] += cc["unresolved_count"]
    return totals


def route_totals(scenario_costs: list[dict]) -> dict[str, float]:
    """Route's totals: a plain sum of every scenario's own budget/comfort/luxury/booked contribution."""

    return {
        "budget": sum(c["budget"] for c in scenario_costs),
        "comfort": sum(c["comfort"] for c in scenario_costs),
        "luxury": sum(c["luxury"] for c in scenario_costs),
        "booked": sum(c["booked"] for c in scenario_costs),
    }


# ---------------------------------------------------------------------
# Estimate prompt — see docs/decisions (Future page cost-estimate prompt)
# ---------------------------------------------------------------------

def _format_scenario_dates(scenario: Scenario) -> str:
    """e.g. "Sep 5" (no duration) or "Sep 6-13 (7 nights)" — avoids the platform-dependent %-d strftime code by using .day directly, same approach as the Future page's own _short_date."""

    if not scenario.duration_days:
        return f"{scenario.start_date:%b} {scenario.start_date.day}"

    end = scenario.start_date + timedelta(days=scenario.duration_days)
    if scenario.start_date.month == end.month:
        date_part = f"{scenario.start_date:%b} {scenario.start_date.day}-{end.day}"
    else:
        date_part = f"{scenario.start_date:%b} {scenario.start_date.day} - {end:%b} {end.day}"
    return f"{date_part} ({scenario.duration_days} nights)"


def _linked_transaction_lines(
    linked_transaction_ids: list[int], priceable_transactions_df: pd.DataFrame,
    extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> list[str]:
    """One "date: merchant — amount NIS" line per linked real transaction that resolves to a NIS amount (see fx.to_nis) — an unresolved one (bank-pending, no exchange rate) is silently skipped, same as it is from any booked total elsewhere in the app."""

    lines = []
    for transaction_id in linked_transaction_ids:
        matches = priceable_transactions_df.loc[priceable_transactions_df["transaction_id"] == transaction_id]
        if matches.empty:
            continue
        row = matches.iloc[0]
        nis = fx.to_nis(row, extra_rates)
        if nis is None:
            continue
        lines.append(f"{row['date']:%Y-%m-%d}: {row['business_name']} — {nis:,.2f} NIS")
    return lines


def build_estimate_prompt(
    route: Route,
    scenarios: list[Scenario],
    components: list[CostComponent],
    links_by_component: dict[int, list[int]],
    priceable_transactions_df: pd.DataFrame,
    historical_df: pd.DataFrame,
    extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> str:
    """
    Assembles a copy-pasteable prompt asking an LLM for a full NIS cost
    estimate of this route, grounded in both the traveler's own real
    historical spending (see historical_spending_transactions) and this
    specific route's own already-known costs — not generic travel-guide
    numbers. Every scenario is listed in full: a "fixed" component's
    known total is broken down into its individual linked real
    transactions plus any manual/cash entry, so the LLM has the
    complete, detailed picture of what's already committed, not just an
    isolated total. Deliberately doesn't enumerate which specific
    components still need a price — the closing instruction just says
    "use KNOWN/BOOKED numbers as-is, infer everything else," and leaves
    the traveler's own free-text plan (route.travel_style) to drive what
    "everything else" actually covers (e.g. it might mention food even
    though no scenario has a Food component at all) rather than the app
    guessing at a fixed list of gaps. Deliberately hands the LLM the raw
    itemized history instead of pre-bucketing it into categories — see
    historical_spending_transactions for why.
    """

    if not scenarios:
        return "This route has no scenarios yet — add one before generating an estimate prompt."

    components_by_scenario: dict[int, list[CostComponent]] = {}
    for component in components:
        components_by_scenario.setdefault(component.scenario_id, []).append(component)

    ordered_scenarios = sorted(scenarios, key=lambda s: s.order_index)

    lines = [
        "You are helping estimate the cost of an upcoming trip, based on this traveler's own real "
        "historical spending and this trip's own already-known costs. All amounts are in NIS (Israeli "
        "new shekel).",
        "",
        "## Historical spending (past trips, itemized)",
        "",
    ]

    if historical_df.empty:
        lines.append(
            "(No historical trip spending recorded yet — estimate using general knowledge of budget "
            "travel in these regions instead.)"
        )
    else:
        lines.append("Date | Trip | Merchant | Amount (NIS)")
        lines.append("---|---|---|---")
        for row in historical_df.itertuples():
            lines.append(f"{row.date:%Y-%m-%d} | {row.phase_name} | {row.business_name} | {row.amount_nis:,.2f}")
        lines.append("")
        lines.append(
            "Use this raw list to infer the traveler's typical spending patterns yourself — e.g. which "
            "merchants are accommodation (booking platforms), groceries/supermarkets, restaurants, local "
            "transport, car rental, attractions, etc. — and what they typically cost. Don't ask the "
            "traveler to categorize it for you."
        )

    lines += [
        "",
        "## This route's full itinerary and current cost breakdown",
        "",
        f'Route "{route.name}" ({route.num_travelers} traveler(s)) — every scenario planned so far, '
        "including what's already booked or known, for full context on the trip as a whole.",
        "",
    ]

    for scenario in ordered_scenarios:
        scenario_components = components_by_scenario.get(scenario.scenario_id, [])
        lines.append(f"### {scenario.label} — {SCENARIO_TYPES[scenario.type]}, {_format_scenario_dates(scenario)}")
        if scenario.places:
            lines.append(f"Notes: {scenario.places}")
        if not scenario_components:
            lines.append("(no cost components yet)")
        for component in scenario_components:
            if component.cost_source == "fixed":
                linked_ids = links_by_component.get(component.component_id, [])
                booked = component_cost(component, linked_ids, priceable_transactions_df, extra_rates)["booked"]
                lines.append(f"- {component.name}: KNOWN/BOOKED — {booked:,.2f} NIS")
                transaction_lines = _linked_transaction_lines(linked_ids, priceable_transactions_df, extra_rates)
                # Only broken out into its contributing parts when there's
                # more than one of them (two+ linked transactions, or a
                # linked transaction plus a manual/cash entry on top) —
                # with just a single part, it already equals the
                # KNOWN/BOOKED total stated above, so listing it again
                # would just repeat the same NIS figure a second time.
                manual_contributes = bool(component.manual_price)
                if len(transaction_lines) + manual_contributes > 1:
                    for transaction_line in transaction_lines:
                        lines.append(f"  - {transaction_line}")
                    if manual_contributes:
                        lines.append(f"  - manual/cash entry: {component.manual_price:,.2f} NIS")
            else:
                lines.append(f"- {component.name}: NOT YET PRICED — needs an estimate")
        lines.append("")

    if route.travel_style:
        request = f'"I need a full estimate of the cost for this trip. Here is my plan: {route.travel_style}"'
    else:
        request = (
            '"I need a full estimate of the cost for this trip." (No further plan details given — infer '
            "typical travel needs from the itinerary and historical spending above.)"
        )

    lines += [
        "## The traveler's request",
        "",
        request,
        "",
        "## What to do",
        "",
        "Give a full total NIS cost estimate for this whole trip, in three tiers — budget / comfort / "
        "luxury. Everything marked KNOWN/BOOKED above is already paid for or confirmed — use those exact "
        "numbers as-is, don't re-estimate or adjust them. For everything marked NOT YET PRICED, and for "
        "anything the traveler's plan implies that isn't itemized above at all (e.g. food, local "
        "transport, attractions), infer a reasonable cost yourself, grounded in the historical spending "
        "shown above and this traveler's own demonstrated spending level — not generic tourist-guide "
        "prices.",
    ]

    return "\n".join(lines)
