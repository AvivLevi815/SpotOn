import dataclasses
import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src.db import storage
from src.db.schema import TRAJECTORY_POINT_COLUMNS
from src.domain import fx, routes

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
