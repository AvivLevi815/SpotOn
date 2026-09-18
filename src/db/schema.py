TRANSACTION_COLUMNS = [
    "project_id",
    "phase_id",
    "phase_confidence",
    "transaction_id",
    "date",
    "original_amount",
    "original_currency",
    "charged_amount",
    "charged_currency",
    "business_name",
    "is_cash",
    "import_id",
    "credit_card_enum",
    "source_row_number",
]

IMPORT_COLUMNS = [
    "import_id",
    "provider_id",
    "statement_period",
    "raw_file",
    "imported_at",
    "status",
    "error_message",
    "superseded_by",
    "deleted_at",
]

PROJECT_COLUMNS = [
    "project_id",
    "name",
    "start_date",
    "end_date",
]

PHASE_COLUMNS = [
    "phase_id",
    "project_id",
    "name",
    "start_date",
    "end_date",
]

OVERRIDE_COLUMNS = [
    "provider_id",
    "statement_period",
    "source_row_number",
    "project_id",
    "phase_id",
    "created_at",
    "note",
]

AMOUNT_OVERRIDE_COLUMNS = [
    "provider_id",
    "statement_period",
    "source_row_number",
    "charged_amount",
    "charged_currency",
    "note",
    "created_at",
]

SUB_PHASE_COLUMNS = [
    "sub_phase_id",
    "phase_id",
    "name",
    "start_date",
    "end_date",
]

SUB_PHASE_OVERRIDE_COLUMNS = [
    "provider_id",
    "statement_period",
    "source_row_number",
    "sub_phase_id",
    "created_at",
    "note",
]

FX_RATE_CACHE_COLUMNS = [
    "currency",
    "rate_date",
    "rate_to_ils",
    # The date frankfurter.dev actually priced (e.g. a Friday for a
    # Saturday request) — same info the hand-written weekend comments in
    # fx.EXCHANGE_RATES carry, captured automatically here instead.
    "source_date",
    "fetched_at",
]

ROUTE_COLUMNS = [
    "route_id",
    "name",
    "notes",
    "num_travelers",
    "travel_style",
]

SCENARIO_COLUMNS = [
    "scenario_id",
    "route_id",
    "order_index",
    "type",
    "label",
    "start_date",
    "duration_days",
    "places",
]

# cost_source lives per component now, not per scenario — a scenario is
# just a container; "I know the hotel cost, not the food cost" means two
# components on the same scenario disagreeing on cost_source. manual_price
# is the component's own known/paid amount (only meaningful when
# cost_source == "fixed"); budget_cost/comfort_cost/luxury_cost are the
# researched three-tier estimate (only meaningful when cost_source ==
# "estimate" — i.e. the component is flagged "not booked yet"). There's no
# "unit" anymore — every component is one flat overall amount, never
# multiplied by duration or traveler count.
COST_COMPONENT_COLUMNS = [
    "component_id",
    "scenario_id",
    "name",
    "cost_source",
    "manual_price",
    "budget_cost",
    "comfort_cost",
    "luxury_cost",
    "researched_date",
]

COMPONENT_TRANSACTION_LINK_COLUMNS = [
    "link_id",
    "component_id",
    "transaction_id",
]

# One point per (route, tier, location) on the Live Graph — see
# src/domain/trajectories.py. seq preserves the LLM's array order (for
# ties on date); scenario_id is nullable and links back to routes.Scenario
# so the known/predicted split can be computed from the app's own booked
# data rather than trusted from the LLM.
TRAJECTORY_POINT_COLUMNS = [
    "point_id",
    "route_id",
    "tier",
    "seq",
    "scenario_id",
    "date",
    "location",
    "location_cost",
    "cumulative_spend",
    "est_daily_food_cost",
    "est_daily_accommodation_cost",
    "est_entire_location_attraction_cost",
    "est_entire_location_transportation_cost",
    "est_entire_location_shopping_cost",
]
