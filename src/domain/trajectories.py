import dataclasses
import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src.db import storage
from src.db.schema import TRAJECTORY_POINT_COLUMNS
from src.domain import amount_overrides, fx, phases, routes, sub_phases

TIERS = ["basic", "comfort", "luxury"]

# Types whose cost gets folded into the destination scenario they lead
# into (see build_trajectory_prompt's domain-rules section and
# known_cost_for_point) rather than getting their own graph point.
TRANSPORT_SCENARIO_TYPES = {"flight", "ferry"}

REQUIRED_POINT_FIELDS = {
    "date",
    "location",
    "location_cost",
    "cumulative_spend",
    "est_daily_food_cost",
    "est_daily_accommodation_cost",
    "est_entire_location_attraction_cost",
    "est_entire_location_transportation_cost",
    "est_entire_location_shopping_cost",
}

_NUMERIC_FIELDS = REQUIRED_POINT_FIELDS - {"date", "location"}

# Shared by both Live Graph views for hover text — see
# src/ui/pages/🔮_future.py's _render_live_graph_section. "known"/
# "predicted" are computed, not part of the LLM's JSON.
FRIENDLY_FIELD_NAMES = {
    "date": "Start date",
    "location": "Location",
    "location_cost": "Cost for this location",
    "cumulative_spend": "Cumulative spend",
    "est_daily_food_cost": "Est. daily food cost",
    "est_daily_accommodation_cost": "Est. daily accommodation cost",
    "est_entire_location_attraction_cost": "Attractions (total)",
    "est_entire_location_transportation_cost": "Transportation (total)",
    "est_entire_location_shopping_cost": "Shopping / misc (total)",
    "known": "Known (booked)",
    "predicted": "Predicted (estimated)",
}


@dataclass(frozen=True)
class TrajectoryPoint:
    point_id: int  # placeholder from parse_trajectory_json — renumbered by save_trajectory_points_for_route
    route_id: int
    tier: str  # one of TIERS
    seq: int  # position in the LLM's array, for stable ordering when dates tie
    scenario_id: int | None  # links back to routes.Scenario for the known/predicted split; None if unmatched
    date: date
    location: str
    location_cost: float
    cumulative_spend: float
    est_daily_food_cost: float
    est_daily_accommodation_cost: float
    est_entire_location_attraction_cost: float
    est_entire_location_transportation_cost: float
    est_entire_location_shopping_cost: float


_MONEY_FIELDS = [
    "location_cost",
    "cumulative_spend",
    "est_daily_food_cost",
    "est_daily_accommodation_cost",
    "est_entire_location_attraction_cost",
    "est_entire_location_transportation_cost",
    "est_entire_location_shopping_cost",
]


def format_hover_text(point: TrajectoryPoint, extra: dict[str, float] | None = None) -> str:
    """
    Every field of one trajectory point, friendly-named, as an HTML-ish
    multi-line string (Plotly hovertemplate accepts basic tags like
    <br>/<b>) — shared by both Live Graph views (src/ui/pages/🔮_future.py)
    so the "hover shows the raw JSON values" behavior stays identical
    whichever view is on screen. extra lets the known/predicted view add
    its own computed fields (keys must be in FRIENDLY_FIELD_NAMES) on top
    of the point's own.
    """

    lines = [f"<b>{point.location}</b>", f"{FRIENDLY_FIELD_NAMES['date']}: {point.date:%Y-%m-%d}"]
    for field in _MONEY_FIELDS:
        lines.append(f"{FRIENDLY_FIELD_NAMES[field]}: {getattr(point, field):,.0f} NIS")
    for key, value in (extra or {}).items():
        lines.append(f"{FRIENDLY_FIELD_NAMES[key]}: {value:,.0f} NIS")
    return "<br>".join(lines)


def trajectory_point_display_date(point: TrajectoryPoint, scenario_by_id: dict[int, routes.Scenario]) -> date:
    """
    Where a trajectory point sits on the Live Graph's x-axis: its matched
    scenario's own end date (start_date + duration_days) when one can be
    derived, so a point reads as "this leg is done" the same way
    compute_actual_spending positions an Actual point at its Sub-Phase's
    end date — rather than "this leg started," which is what the LLM's
    own point.date already means (see build_trajectory_prompt's schema:
    "date: the destination scenario's start date"). Falls back to
    point.date when the point has no matched scenario (unmatched by the
    LLM, or since deleted) or that scenario has no duration to derive an
    end date from (e.g. a simple-price "Other" scenario). Purely a
    display concern — never touches location_cost, cumulative_spend, or
    any other forecast value, so this can't be mistaken for "modifying
    the forecast."
    """

    scenario = scenario_by_id.get(point.scenario_id) if point.scenario_id is not None else None
    if scenario is not None and scenario.duration_days:
        return scenario.start_date + timedelta(days=scenario.duration_days)
    return point.date


# ---------------------------------------------------------------------
# Load / save — same "whole-list save, no per-row upsert" shape as
# src/domain/routes.py, but scoped to one route at a time: loading a new
# trajectory for a route replaces that route's old points outright ("last
# write wins, no history" — same as phase_overrides/amount_overrides).
# ---------------------------------------------------------------------

def load_trajectory_points(db_dir: Path) -> list[TrajectoryPoint]:
    path = db_dir / "trajectory_points.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path).reindex(columns=TRAJECTORY_POINT_COLUMNS)
    return [
        TrajectoryPoint(
            point_id=int(row.point_id), route_id=int(row.route_id), tier=row.tier, seq=int(row.seq),
            scenario_id=None if pd.isna(row.scenario_id) else int(row.scenario_id),
            date=date.fromisoformat(row.date), location=row.location,
            location_cost=float(row.location_cost), cumulative_spend=float(row.cumulative_spend),
            est_daily_food_cost=float(row.est_daily_food_cost),
            est_daily_accommodation_cost=float(row.est_daily_accommodation_cost),
            est_entire_location_attraction_cost=float(row.est_entire_location_attraction_cost),
            est_entire_location_transportation_cost=float(row.est_entire_location_transportation_cost),
            est_entire_location_shopping_cost=float(row.est_entire_location_shopping_cost),
        )
        for row in df.itertuples()
    ]


def save_trajectory_points_for_route(route_id: int, points: list[TrajectoryPoint], db_dir: Path) -> None:
    existing = [p for p in load_trajectory_points(db_dir) if p.route_id != route_id]

    next_id = max((p.point_id for p in existing), default=0) + 1
    renumbered = []
    for point in points:
        renumbered.append(dataclasses.replace(point, point_id=next_id))
        next_id += 1

    all_points = existing + renumbered
    rows = [
        {
            "point_id": p.point_id, "route_id": p.route_id, "tier": p.tier, "seq": p.seq,
            "scenario_id": p.scenario_id, "date": p.date.isoformat(), "location": p.location,
            "location_cost": p.location_cost, "cumulative_spend": p.cumulative_spend,
            "est_daily_food_cost": p.est_daily_food_cost,
            "est_daily_accommodation_cost": p.est_daily_accommodation_cost,
            "est_entire_location_attraction_cost": p.est_entire_location_attraction_cost,
            "est_entire_location_transportation_cost": p.est_entire_location_transportation_cost,
            "est_entire_location_shopping_cost": p.est_entire_location_shopping_cost,
        }
        for p in all_points
    ]
    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(pd.DataFrame(rows, columns=TRAJECTORY_POINT_COLUMNS), db_dir / "trajectory_points.csv")


# ---------------------------------------------------------------------
# Parsing the LLM's pasted-back JSON
# ---------------------------------------------------------------------

def parse_trajectory_json(raw_text: str, route_id: int, valid_scenario_ids: set[int]) -> list[TrajectoryPoint]:
    """
    Parses the JSON object the LLM was asked to produce (see
    build_trajectory_prompt): exactly the keys in TIERS, each a list of
    point objects. Raises ValueError with a message meant to be shown to
    the user as-is on any structural problem, so a malformed paste never
    partially persists. A point's scenario_id is optional and silently
    dropped to None if it doesn't match a real scenario on this route —
    that point just won't contribute to the known/predicted split rather
    than failing the whole paste.
    """

    try:
        payload = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"That's not valid JSON: {exc}") from exc

    if not isinstance(payload, dict) or set(payload.keys()) != set(TIERS):
        got = sorted(payload.keys()) if isinstance(payload, dict) else type(payload).__name__
        raise ValueError(f"Expected a JSON object with exactly the keys {sorted(TIERS)}, got {got}.")

    points: list[TrajectoryPoint] = []
    for tier in TIERS:
        entries = payload[tier]
        if not isinstance(entries, list):
            raise ValueError(f'"{tier}" must be a list of points.')

        for seq, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise ValueError(f'"{tier}"[{seq}] must be an object.')

            missing = REQUIRED_POINT_FIELDS - entry.keys()
            if missing:
                raise ValueError(f'"{tier}"[{seq}] is missing field(s): {", ".join(sorted(missing))}.')

            try:
                point_date = date.fromisoformat(str(entry["date"]))
            except ValueError as exc:
                raise ValueError(f'"{tier}"[{seq}] has an invalid date: {entry["date"]!r}') from exc

            try:
                numeric = {field: float(entry[field]) for field in _NUMERIC_FIELDS}
            except (TypeError, ValueError) as exc:
                raise ValueError(f'"{tier}"[{seq}] has a non-numeric cost field.') from exc

            scenario_id = None
            raw_scenario_id = entry.get("scenario_id")
            if raw_scenario_id is not None:
                try:
                    candidate = int(raw_scenario_id)
                except (TypeError, ValueError):
                    candidate = None
                if candidate in valid_scenario_ids:
                    scenario_id = candidate

            points.append(TrajectoryPoint(
                point_id=0, route_id=route_id, tier=tier, seq=seq, scenario_id=scenario_id,
                date=point_date, location=str(entry["location"]),
                location_cost=numeric["location_cost"], cumulative_spend=numeric["cumulative_spend"],
                est_daily_food_cost=numeric["est_daily_food_cost"],
                est_daily_accommodation_cost=numeric["est_daily_accommodation_cost"],
                est_entire_location_attraction_cost=numeric["est_entire_location_attraction_cost"],
                est_entire_location_transportation_cost=numeric["est_entire_location_transportation_cost"],
                est_entire_location_shopping_cost=numeric["est_entire_location_shopping_cost"],
            ))

    return points


# ---------------------------------------------------------------------
# Known vs. predicted — computed from the app's own booked data, never
# trusted from the LLM (see build_trajectory_prompt's domain rules).
# ---------------------------------------------------------------------

def known_cost_for_point(
    point: TrajectoryPoint,
    ordered_scenarios: list[routes.Scenario],
    components_all: list[routes.CostComponent],
    links_by_component: dict[int, list[int]],
    priceable_transactions_df: pd.DataFrame,
    extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> float:
    """
    The known (booked) portion of one point's location_cost: the matched
    scenario's own booked total, plus the booked total of any
    flight/ferry scenario(s) immediately preceding it in route order —
    mirroring "transportation INTO a location belongs to that
    destination" with the app's own trusted data rather than the LLM's.
    A point with no matched scenario contributes 0 (counts entirely as
    predicted).
    """

    if point.scenario_id is None:
        return 0.0

    index_by_id = {s.scenario_id: i for i, s in enumerate(ordered_scenarios)}
    idx = index_by_id.get(point.scenario_id)
    if idx is None:
        return 0.0

    def _booked(scenario_id: int) -> float:
        comps = [c for c in components_all if c.scenario_id == scenario_id]
        return routes.scenario_cost(comps, links_by_component, priceable_transactions_df, extra_rates)["booked"]

    total = _booked(point.scenario_id)
    i = idx - 1
    while i >= 0 and ordered_scenarios[i].type in TRANSPORT_SCENARIO_TYPES:
        total += _booked(ordered_scenarios[i].scenario_id)
        i -= 1
    return total


# ---------------------------------------------------------------------
# Actual spending — a fourth, ground-truth line alongside the LLM-derived
# basic/comfort/luxury trajectories (see build_trajectory_prompt): "how
# much of the trip have I actually spent so far," never an estimate.
# Deliberately independent of the routes/scenarios' own component ->
# transaction linking (routes.TransactionLink, used for the known/
# predicted split above) — that requires a traveler to manually link
# each transaction to a component. This instead reuses the app's
# whole-trip transaction allocation system (Project/Phase/Sub-Phase —
# src/domain/phases.py, src/domain/sub_phases.py), the same
# automatic/override-driven categorization the Review App and phase
# reports already rely on, so every actual transaction counts without
# needing to be linked to this route by hand.
# ---------------------------------------------------------------------

@dataclass(frozen=True)
class ActualSpendPoint:
    date: date  # the latest actual transaction date contributing to this point
    label: str  # the sub-phase name this point summarizes, or "Unallocated" for a bare-date point
    point_spend: float  # actual NIS spent at just this point
    cumulative_spend: float


def _relevant_phase_ids(scenarios_list: list[routes.Scenario], phases_list: list[phases.Phase]) -> set[int]:
    """
    A phase counts as part of "this trip" for actual-spending purposes if
    its own date range overlaps the route's own scenario span — the only
    link between the routes/scenarios system and the Project/Phase/
    Sub-Phase system, since nothing ties a Route to a Phase directly.
    Scoping by date overlap (rather than "every phase in the project")
    keeps a route's Actual line to just the phases it's actually about
    (e.g. "Australia" + "New Zealand" for an Australia/NZ route),
    excluding unrelated earlier or later legs of the same trip.
    """

    if not scenarios_list:
        return set()

    route_start = min(s.start_date for s in scenarios_list)
    route_end = max(s.start_date + timedelta(days=s.duration_days or 0) for s in scenarios_list)

    return {
        p.phase_id for p in phases_list
        if p.start_date <= route_end and p.end_date >= route_start
    }


def _not_in_the_future(
    df: pd.DataFrame, phases_list: list[phases.Phase], sub_phases_list: list[sub_phases.SubPhase], as_of: date,
) -> pd.Series:
    """
    True for rows whose resolved Phase (and Sub-Phase, if allocated to
    one) has already started on or before `as_of` — false for a
    transaction pre-paid for a leg of the trip that hasn't begun yet,
    even though the transaction itself is already real, past, and
    charged (e.g. a flight or hotel paid for in September but booked for
    a December leg, or for a Sub-Phase whose own date range hasn't been
    reached by any real spending yet). Money already spent on a future
    leg isn't "actual" for the trip-so-far yet — it becomes actual once
    that leg's own start date arrives — so it must be excluded from both
    the baseline and any in-route point, not just the ones whose own
    transaction date happens to be in the future (which, for real
    transaction data, never happens: only what's already been paid for
    can appear here at all). A transaction whose phase is unresolved
    (phase_id == 0, "unassigned") is never "reached" either, matching
    every other actual-spend filter in this function.

    `as_of` is deliberately not wall-clock "today": see
    compute_actual_spending's own default for why it's instead the
    latest date among this trip's own resolved transactions — a
    Sub-Phase "starting" a few days before the most recent transaction
    that's actually posted yet is still meaningfully in the future from
    the data's own point of view, even if today's calendar date has
    technically already passed that Sub-Phase's start date.
    """

    phase_start_by_id = {p.phase_id: p.start_date for p in phases_list}
    sub_phase_start_by_id = {sp.sub_phase_id: sp.start_date for sp in sub_phases_list}

    def _row_reached(row) -> bool:
        phase_start = phase_start_by_id.get(row["phase_id"])
        if phase_start is None or phase_start > as_of:
            return False

        sub_phase_id = int(row["sub_phase_id"])
        if sub_phase_id:
            sub_phase_start = sub_phase_start_by_id.get(sub_phase_id)
            if sub_phase_start is not None and sub_phase_start > as_of:
                return False

        return True

    if df.empty:
        return pd.Series(dtype=bool)

    return df.apply(_row_reached, axis=1)


def _load_effective_transactions_for_actuals(db_dir: Path) -> pd.DataFrame:
    """
    Active transactions with phase, sub-phase, and amount overrides all
    applied — the same "effective" view of the data the Review App and
    Manage Sub-Phases page show, computed independently here since pages/
    domain modules in this codebase don't share loader helpers across
    files (see src/ui/pages/sub_phases.py's own _load_effective_transactions).
    Amount overrides are applied (unlike sub_phases.py's own loader) since
    getting the actual amount right matters here in a way it doesn't for
    that page's allocation UI.
    """

    active_df = storage.load_active_transactions(db_dir)
    _, imports_df = storage.load(db_dir)

    phases_list = phases.load_phases(db_dir)
    phase_overrides = phases.load_overrides(db_dir)
    effective_df = phases.apply_overrides(active_df, imports_df, phase_overrides, phases_list)
    effective_df = effective_df.merge(
        imports_df[["import_id", "provider_id", "statement_period"]], on="import_id", how="left",
    )

    sub_phases_list = sub_phases.load_sub_phases(db_dir)
    sub_phase_overrides = sub_phases.load_sub_phase_overrides(db_dir)
    effective_df = sub_phases.apply_sub_phase_overrides(effective_df, sub_phase_overrides, sub_phases_list)

    amount_overrides_map = amount_overrides.load_amount_overrides(db_dir)
    return amount_overrides.apply_amount_overrides(effective_df, amount_overrides_map)


def compute_actual_spending(
    scenarios_list: list[routes.Scenario], db_dir: Path, extra_rates: tuple[fx.ExchangeRate, ...] = (),
    as_of: date | None = None,
) -> list[ActualSpendPoint]:
    """
    The Actual line: cumulative real spending for this route, built
    purely from booked transaction data via the app's existing Phase/
    Sub-Phase allocation — never from an LLM estimate, and never from
    routes.py's own component-linking. Only transactions belonging to a
    phase relevant to this route (see _relevant_phase_ids), dated on or
    after the route's own start, AND whose resolved Phase/Sub-Phase has
    already started on or before `as_of` (see _not_in_the_future) are
    counted as points, so this never reaches back into an earlier,
    unrelated leg of the trip, and never counts a leg that hasn't begun
    yet just because it was already paid for in advance.

    `as_of` defaults to the latest date among this trip's own resolved
    transactions (project_id != 0) — deliberately not wall-clock
    date.today(): a Sub-Phase whose start date is technically already in
    the past by the calendar, but still after the most recent transaction
    that's actually posted, hasn't been "reached" by any real spending
    yet, and must stay off the graph until it has (overridable for
    tests).

    The graph itself starts at this route's first Sub-Phase (chronologically
    earliest, among Sub-Phases of a relevant, already-reached Phase) — not
    at the route's own start date. Everything before that Sub-Phase begins
    stays off the graph entirely, folded into a baseline instead of shown
    as its own point (see below): the point of the Sub-Phase system is
    that it's the traveler's own deliberate breakdown of a Phase into
    legs, so once a route has one, an unallocated transaction sitting in
    the *current* (first-Sub-Phase-containing) Phase is just not-yet-
    filed-in spend, not a leg of its own — unlike a whole earlier Phase,
    which still counts in full even with no Sub-Phase breakdown at all
    (see the baseline paragraph below). From the first Sub-Phase onward,
    points are grouped one per Sub-Phase (never a bare date) for every
    transaction whose Phase is relevant to this route. Each point sits at
    its Sub-Phase's own end date (capped at `as_of` — see below) rather
    than at whichever transaction date happens to fall inside it, so it
    reads as "this leg is done" the same way the basic/comfort/luxury
    trajectories place a point once a leg is reached, instead of
    drifting to wherever spending happened to land within it. A
    Sub-Phase with no end date set (or a bare-date bucket, which has no
    Sub-Phase to anchor to) falls back to the latest transaction date it
    contains. Points are then ordered by that date and turned into a
    running cumulative total.

    That running total is seeded with a baseline — every real,
    already-reached transaction (project_id != 0, same "belongs to an
    actual trip phase" filter as routes.historical_spending_transactions)
    whose own Phase started before the Phase containing the first
    Sub-Phase above (i.e. every earlier, already-fully-elapsed leg of the
    trip, counted at Phase granularity regardless of whether *it* has any
    Sub-Phases of its own) — never the current or a later Phase. Without
    this, Actual would start near 0 while the basic/comfort/luxury
    trajectories (whose own cumulative_spend already carries an
    equivalent baseline, per the LLM's "cumulative_spend must run
    correctly through the whole trip" instruction — see
    build_trajectory_prompt) float far above it, even though both are
    meant to read as the same "cumulative trip spend" quantity. The
    baseline is computed independently here rather than reused from the
    trajectory points themselves, for the same reason the rest of this
    function never touches the LLM's own numbers: it must stay real data,
    not an estimate.

    If this route has no reached Sub-Phase yet at all (nothing to anchor
    the graph's start to), this falls back to the coarser Phase/bare-date
    behavior across the route's own date span instead of producing
    nothing — Sub-Phase is always optional. Returns [] if the route has
    no scenarios yet (nothing to scope "the trip" to) or no qualifying
    transactions resolve to a NIS amount.
    """

    if not scenarios_list:
        return []

    route_start = min(s.start_date for s in scenarios_list)
    phases_list = phases.load_phases(db_dir)
    phase_by_id = {p.phase_id: p for p in phases_list}
    relevant_phase_ids = _relevant_phase_ids(scenarios_list, phases_list)
    if not relevant_phase_ids:
        return []

    effective_df = _load_effective_transactions_for_actuals(db_dir)
    if effective_df.empty:
        return []

    effective_df = effective_df.copy()
    effective_df["amount_nis"] = effective_df.apply(lambda row: fx.to_nis(row, extra_rates), axis=1)
    resolved_df = effective_df[effective_df["amount_nis"].notna()]
    if resolved_df.empty:
        return []

    if as_of is None:
        trip_dates = resolved_df.loc[resolved_df["phase_id"] != 0, "date"]
        if trip_dates.empty:
            return []
        as_of = trip_dates.max().date()

    sub_phases_list = sub_phases.load_sub_phases(db_dir)
    resolved_df = resolved_df[_not_in_the_future(resolved_df, phases_list, sub_phases_list, as_of)]
    if resolved_df.empty:
        return []

    reached_relevant_sub_phases = [
        sp for sp in sub_phases_list
        if sp.phase_id in relevant_phase_ids and sp.start_date is not None and sp.start_date <= as_of
    ]

    if reached_relevant_sub_phases:
        first_sub_phase = min(reached_relevant_sub_phases, key=lambda sp: sp.start_date)
        anchor_start = phase_by_id[first_sub_phase.phase_id].start_date

        phase_start = resolved_df["phase_id"].map(lambda pid: phase_by_id[pid].start_date if pid in phase_by_id else None)
        baseline = resolved_df.loc[phase_start.notna() & (phase_start < anchor_start), "amount_nis"].sum()

        scoped = resolved_df[(resolved_df["sub_phase_id"] != 0) & resolved_df["phase_id"].isin(relevant_phase_ids)]
    else:
        row_dates = resolved_df["date"].dt.date
        baseline = resolved_df.loc[
            (resolved_df["project_id"] != 0) & (row_dates < route_start), "amount_nis",
        ].sum()
        scoped = resolved_df[resolved_df["phase_id"].isin(relevant_phase_ids) & (row_dates >= route_start)]

    if scoped.empty:
        return []

    sub_phase_by_id = {sp.sub_phase_id: sp for sp in sub_phases_list}

    buckets: dict[tuple[str, int | date], dict] = {}
    for row in scoped.itertuples():
        row_date = row.date.date()
        sub_phase_id = int(row.sub_phase_id)
        if sub_phase_id:
            key = ("sub_phase", sub_phase_id)
            label = sub_phase_by_id[sub_phase_id].name
        else:
            key = ("date", row_date)
            label = "Unallocated"

        bucket = buckets.setdefault(key, {"max_date": row_date, "label": label, "spend": 0.0})
        bucket["max_date"] = max(bucket["max_date"], row_date)
        bucket["spend"] += row.amount_nis

    # A Sub-Phase's point sits at its own end date — not at whichever
    # transaction date happens to fall inside it — capped at `as_of` so a
    # Sub-Phase that's been reached (see _not_in_the_future, which only
    # requires its *start* date to be <= as_of) but hasn't fully elapsed
    # yet still can't draw the line past the latest transaction that
    # actually qualifies as Actual spending. A Sub-Phase with no end date
    # set (or a bare-date bucket, which has no Sub-Phase to anchor to at
    # all) falls back to the latest transaction date it contains instead.
    for key, bucket in buckets.items():
        sub_phase = sub_phase_by_id.get(key[1]) if key[0] == "sub_phase" else None
        if sub_phase and sub_phase.end_date:
            bucket["date"] = min(sub_phase.end_date, as_of)
        else:
            bucket["date"] = bucket["max_date"]

    ordered = sorted(buckets.values(), key=lambda b: b["date"])

    points = []
    running = float(baseline)
    for bucket in ordered:
        running += bucket["spend"]
        points.append(ActualSpendPoint(
            date=bucket["date"], label=bucket["label"], point_spend=bucket["spend"], cumulative_spend=running,
        ))

    return points


# ---------------------------------------------------------------------
# Estimate prompt — see docs/decisions (Future page cost-estimate
# prompt). Supersedes the old single-total prompt: now asks for a full
# per-location trajectory in three tiers instead of one aggregate number.
# ---------------------------------------------------------------------

def _format_scenario_dates(scenario: routes.Scenario) -> str:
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


def build_trajectory_prompt(
    route: routes.Route,
    scenarios: list[routes.Scenario],
    components: list[routes.CostComponent],
    links_by_component: dict[int, list[int]],
    priceable_transactions_df: pd.DataFrame,
    historical_df: pd.DataFrame,
    extra_rates: tuple[fx.ExchangeRate, ...] = (),
) -> str:
    """
    Assembles a copy-pasteable prompt asking an LLM for a full per-location
    cumulative-spending trajectory for this route, in three tiers (basic /
    comfort / luxury), grounded in both the traveler's own real historical
    spending (see routes.historical_spending_transactions) and this
    route's own already-known costs — not generic travel-guide numbers.
    Every scenario is listed in full, tagged with its scenario_id so the
    LLM can echo it back per trajectory point (see known_cost_for_point,
    which uses that tag to compute the known/predicted split from the
    app's own data, independent of the LLM). A "fixed" component's known
    total is broken down into its individual linked real transactions plus
    any manual/cash entry, so the LLM has the complete, detailed picture
    of what's already committed, not just an isolated total. Deliberately
    doesn't enumerate which specific components still need a price — the
    domain-rules/closing instructions just say "use KNOWN/BOOKED numbers
    as-is, infer everything else," and leave the traveler's own free-text
    plan (route.travel_style) to drive what "everything else" actually
    covers (e.g. it might mention food even though no scenario has a Food
    component at all) rather than the app guessing at a fixed list of
    gaps. Deliberately hands the LLM the raw itemized history instead of
    pre-bucketing it into categories — see historical_spending_transactions
    for why.
    """

    if not scenarios:
        return "This route has no scenarios yet — add one before generating a trajectory prompt."

    components_by_scenario: dict[int, list[routes.CostComponent]] = {}
    for component in components:
        components_by_scenario.setdefault(component.scenario_id, []).append(component)

    ordered_scenarios = sorted(scenarios, key=lambda s: s.order_index)

    lines = [
        "You are helping project how this traveler's cumulative trip spending will evolve over time, "
        "based on this traveler's own real historical spending and this trip's own already-known costs. "
        "All amounts are in NIS (Israeli new shekel).",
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
        "including what's already booked or known, for full context on the trip as a whole. Each scenario "
        "is tagged with its scenario_id — echo the relevant one back on each trajectory point you produce "
        "(see below).",
        "",
    ]

    for scenario in ordered_scenarios:
        scenario_components = components_by_scenario.get(scenario.scenario_id, [])
        lines.append(
            f"### [scenario_id={scenario.scenario_id}] {scenario.label} — "
            f"{routes.SCENARIO_TYPES[scenario.type]}, {_format_scenario_dates(scenario)}"
        )
        if scenario.places:
            lines.append(f"Notes: {scenario.places}")
        if not scenario_components:
            lines.append("(no cost components yet)")
        for component in scenario_components:
            if component.cost_source == "fixed":
                linked_ids = links_by_component.get(component.component_id, [])
                booked = routes.component_cost(component, linked_ids, priceable_transactions_df, extra_rates)["booked"]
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
        request = f'"I need a full trajectory of the cost for this trip. Here is my plan: {route.travel_style}"'
    else:
        request = (
            '"I need a full trajectory of the cost for this trip." (No further plan details given — infer '
            "typical travel needs from the itinerary and historical spending above.)"
        )

    lines += [
        "## The traveler's request",
        "",
        request,
        "",
        "## Domain rules for allocating costs",
        "",
        "- Transportation INTO a location belongs to that destination; transportation OUT of a location "
        "belongs to the *next* destination. Example: a Vietnam → Osaka flight belongs to Osaka. A "
        "flight/ferry scenario above is never its own trajectory point — fold its cost into the "
        "destination scenario it leads into (the very next non-transportation scenario in the itinerary).",
        "- Accommodation belongs to the location where the accommodation is physically located — the date "
        "it was booked or paid is irrelevant.",
        "- Food, shopping, and other purchases belong to the location where they were actually purchased "
        "or consumed.",
        "- Car/rental insurance belongs to the location where the car is picked up.",
        "- Every cost category above marked KNOWN/BOOKED is a fact, not an estimate: if a category is "
        "completely known, use that known value as-is. If it's only partially known (e.g. booked "
        "attractions of 600 NIS plus your own estimate of 400 NIS more in spontaneous attractions), "
        "combine known + your estimated unknown portion — never replace a known value with your own "
        "estimate.",
        "",
        "## What to do",
        "",
        "Produce a single JSON object — and nothing else, no surrounding prose — with exactly three keys: "
        '"basic", "comfort", and "luxury". Each is an array of points, one per destination in this '
        "itinerary (i.e. one per non-transportation scenario above, in date order), each shaped like:",
        "",
        "```",
        "{",
        '  "scenario_id": <the destination scenario\'s id from above>,',
        '  "date": "YYYY-MM-DD",              // the destination scenario\'s start date',
        '  "location": "...",                 // the destination',
        '  "location_cost": 0,                // total spending assigned to this location, per the domain rules above',
        '  "cumulative_spend": 0,             // running total through this location, inclusive of location_cost',
        '  "est_daily_food_cost": 0,',
        '  "est_daily_accommodation_cost": 0,',
        '  "est_entire_location_attraction_cost": 0,',
        '  "est_entire_location_transportation_cost": 0,   // includes any folded-in transportation INTO this location',
        '  "est_entire_location_shopping_cost": 0',
        "}",
        "```",
        "",
        "Everything marked KNOWN/BOOKED above is already paid for or confirmed — use those exact numbers "
        "as-is, don't re-estimate or adjust them, and combine them with your own estimate rather than "
        "discarding them wherever a category is only partially known. For everything marked NOT YET "
        "PRICED, and for anything the traveler's plan implies that isn't itemized above at all (e.g. food, "
        "local transport, attractions), infer a reasonable cost yourself, grounded in the historical "
        "spending shown above and this traveler's own demonstrated spending level — not generic "
        "tourist-guide prices. cumulative_spend must run correctly through the whole trip within each tier.",
    ]

    return "\n".join(lines)
