from datetime import date, datetime

import pandas as pd
import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import amount_overrides, fx, phases, routes


def _component(component_id=1, scenario_id=1, name="Test component", cost_source="estimate", manual_price=0.0, budget=10.0, comfort=20.0, luxury=40.0):
    return routes.CostComponent(
        component_id=component_id, scenario_id=scenario_id, name=name, cost_source=cost_source,
        manual_price=manual_price, budget_cost=budget, comfort_cost=comfort, luxury_cost=luxury,
        researched_date=None,
    )


def _scenario(scenario_id=1, route_id=1, order_index=1.0, duration_days=5, start_date=date(2026, 9, 1)):
    return routes.Scenario(
        scenario_id=scenario_id, route_id=route_id, order_index=order_index, type="daily_travel", label="Explore",
        start_date=start_date, duration_days=duration_days, places="Somewhere",
    )


def test_rental_and_hike_are_not_scenario_types():
    # A car/van rental (or hike-specific gear) is a component a user can
    # add to any scenario (by name, via the "Add a component" form), not
    # its own scenario type.
    for excluded in ("car_rental", "van_rental", "multi_day_hike"):
        assert excluded not in routes.SCENARIO_TYPES
        assert excluded not in routes.TYPES_WITH_DURATION
        assert excluded not in routes.DEFAULT_COMPONENT_NAMES


# ---------------------------------------------------------------------
# component_cost
# ---------------------------------------------------------------------

def test_component_cost_estimate_uses_its_own_three_tier_numbers():
    component = _component(cost_source="estimate", budget=100.0, comfort=200.0, luxury=400.0)

    cost = routes.component_cost(component, linked_transaction_ids=[], priceable_transactions_df=pd.DataFrame())

    assert cost == {"budget": 100.0, "comfort": 200.0, "luxury": 400.0, "booked": 0.0, "unresolved_count": 0}


def test_component_cost_fixed_uses_manual_price_across_all_three():
    component = _component(cost_source="fixed", manual_price=1234.0)

    cost = routes.component_cost(component, linked_transaction_ids=[], priceable_transactions_df=pd.DataFrame())

    assert cost["budget"] == cost["comfort"] == cost["luxury"] == cost["booked"] == 1234.0


def test_component_cost_fixed_sums_linked_transactions_in_nis():
    component = _component(cost_source="fixed", manual_price=0.0)
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "date": datetime(2026, 2, 4), "business_name": "Hotel", "charged_amount": 100.0, "charged_currency": "ILS"},
        {"transaction_id": 2, "date": datetime(2026, 2, 4), "business_name": "Tour", "charged_amount": 10.0, "charged_currency": "USD"},
    ])

    cost = routes.component_cost(component, linked_transaction_ids=[1, 2], priceable_transactions_df=transactions_df)

    # USD/ILS rate on 2026-02-04 is 3.0861 (src/domain/fx.py)
    assert cost["budget"] == cost["comfort"] == cost["luxury"] == cost["booked"] == pytest.approx(100.0 + 10.0 * 3.0861)
    assert cost["unresolved_count"] == 0


def test_component_cost_fixed_combines_linked_transaction_and_manual_price():
    # e.g. a flight already charged (linked) plus a deposit paid separately (manual_price).
    component = _component(cost_source="fixed", manual_price=200.0)
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "date": datetime(2026, 2, 4), "business_name": "Flight", "charged_amount": 800.0, "charged_currency": "ILS"},
    ])

    cost = routes.component_cost(component, linked_transaction_ids=[1], priceable_transactions_df=transactions_df)

    assert cost["budget"] == cost["comfort"] == cost["luxury"] == cost["booked"] == 1000.0


def test_component_cost_fixed_excludes_unresolved_transactions_from_the_sum():
    component = _component(cost_source="fixed")
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "date": datetime(2026, 2, 4), "business_name": "Hotel", "charged_amount": 100.0, "charged_currency": "ILS"},
        # No rate exists for THB, so this one is unresolved rather than
        # silently contributing 0 to the total.
        {"transaction_id": 2, "date": datetime(2026, 2, 4), "business_name": "Tour", "charged_amount": 500.0, "charged_currency": "THB"},
    ])

    cost = routes.component_cost(component, linked_transaction_ids=[1, 2], priceable_transactions_df=transactions_df)

    assert cost["budget"] == 100.0
    assert cost["unresolved_count"] == 1


def test_component_cost_resolves_via_extra_rates():
    # Same THB row as the unresolved test above, but with a cache-provided
    # rate supplied via extra_rates (what fx.load_cache(db_dir) would
    # return after ensure_rates_cached fetched it at ingest time) — must
    # resolve and contribute to the total, not just fx.EXCHANGE_RATES.
    component = _component(cost_source="fixed")
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "date": datetime(2026, 2, 4), "business_name": "Tour", "charged_amount": 500.0, "charged_currency": "THB"},
    ])
    extra_rates = (fx.ExchangeRate(currency="THB", rate_date=date(2026, 2, 4), rate_to_ils=0.09),)

    cost = routes.component_cost(component, linked_transaction_ids=[1], priceable_transactions_df=transactions_df, extra_rates=extra_rates)

    assert cost["booked"] == pytest.approx(500.0 * 0.09)
    assert cost["unresolved_count"] == 0


def test_linked_transactions_total_nis_resolves_via_extra_rates():
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "date": datetime(2026, 2, 4), "business_name": "Tour", "charged_amount": 500.0, "charged_currency": "THB"},
    ])
    extra_rates = (fx.ExchangeRate(currency="THB", rate_date=date(2026, 2, 4), rate_to_ils=0.09),)

    total, unresolved = routes.linked_transactions_total_nis([1], transactions_df, extra_rates)

    assert total == pytest.approx(500.0 * 0.09)
    assert unresolved == 0


# ---------------------------------------------------------------------
# scenario_cost — mixing fixed and estimate components on one scenario
# ---------------------------------------------------------------------

def test_scenario_cost_sums_a_mix_of_fixed_and_estimate_components():
    # "I know the hotel cost, not the food cost."
    hotel = _component(component_id=1, name="Hotel", cost_source="fixed", manual_price=500.0)
    food = _component(component_id=2, name="Food", cost_source="estimate", budget=100.0, comfort=150.0, luxury=300.0)

    cost = routes.scenario_cost([hotel, food], links_by_component={}, priceable_transactions_df=pd.DataFrame())

    assert cost["budget"] == 600.0
    assert cost["comfort"] == 650.0
    assert cost["luxury"] == 800.0
    # Only the fixed Hotel component is actually known/paid — Food's
    # estimate numbers don't count toward "booked" yet.
    assert cost["booked"] == 500.0


def test_scenario_cost_of_no_components_is_zero():
    cost = routes.scenario_cost([], links_by_component={}, priceable_transactions_df=pd.DataFrame())

    assert cost == {"budget": 0.0, "comfort": 0.0, "luxury": 0.0, "booked": 0.0, "unresolved_count": 0}


def test_scenario_cost_looks_up_links_by_component_id():
    component = _component(component_id=5, cost_source="fixed", manual_price=0.0)
    transactions_df = pd.DataFrame([
        {"transaction_id": 1, "date": datetime(2026, 2, 4), "business_name": "Hotel", "charged_amount": 300.0, "charged_currency": "ILS"},
    ])

    cost = routes.scenario_cost([component], links_by_component={5: [1]}, priceable_transactions_df=transactions_df)

    assert cost["budget"] == 300.0


# ---------------------------------------------------------------------
# route_totals
# ---------------------------------------------------------------------

def test_route_totals_sums_scenarios():
    scenario_costs = [
        {"budget": 100.0, "comfort": 200.0, "luxury": 400.0, "booked": 80.0, "unresolved_count": 0},
        {"budget": 50.0, "comfort": 50.0, "luxury": 50.0, "booked": 50.0, "unresolved_count": 0},
    ]

    totals = routes.route_totals(scenario_costs)

    assert totals == {"budget": 150.0, "comfort": 250.0, "luxury": 450.0, "booked": 130.0}


def test_route_totals_of_no_scenarios_is_zero():
    assert routes.route_totals([]) == {"budget": 0.0, "comfort": 0.0, "luxury": 0.0, "booked": 0.0}


# ---------------------------------------------------------------------
# Load/save roundtrips
# ---------------------------------------------------------------------

def test_load_routes_returns_empty_list_when_missing(tmp_path):
    assert routes.load_routes(tmp_path) == []


def test_save_and_load_routes_roundtrip(tmp_path):
    route = routes.Route(route_id=1, name="Tasmania to NZ", notes="First cut", num_travelers=2, travel_style="Budget backpacking")
    routes.save_routes([route], tmp_path)

    assert routes.load_routes(tmp_path) == [route]


def test_save_and_load_scenarios_roundtrip(tmp_path):
    scenario = _scenario(order_index=1.5)
    routes.save_scenarios([scenario], tmp_path)

    assert routes.load_scenarios(tmp_path) == [scenario]


def test_save_and_load_cost_components_roundtrip(tmp_path):
    component = routes.CostComponent(
        component_id=1, scenario_id=1, name="Fuel", cost_source="fixed", manual_price=10.0,
        budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=date(2026, 8, 24),
    )
    routes.save_cost_components([component], tmp_path)

    assert routes.load_cost_components(tmp_path) == [component]


def test_save_and_load_transaction_links_roundtrip(tmp_path):
    link = routes.TransactionLink(link_id=1, component_id=1, transaction_id=42)
    routes.save_transaction_links([link], tmp_path)

    assert routes.load_transaction_links(tmp_path) == [link]


def test_load_priceable_transactions_applies_amount_overrides(tmp_path):
    transactions_df = pd.DataFrame([{
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
        "date": datetime(2026, 3, 1), "original_amount": 100.0, "original_currency": "ILS",
        "charged_amount": 100.0, "charged_currency": "ILS", "business_name": "STORE A",
        "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
    }], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-03",
        "raw_file": "cal/2026/03.xlsx", "imported_at": "2026-03-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)
    storage.save(transactions_df, imports_df, tmp_path)
    amount_overrides.upsert_amount_override(tmp_path, provider_id=0, statement_period="2026-03", source_row_number=1, charged_amount=150.0, charged_currency="ILS")

    priceable_df = routes.load_priceable_transactions(tmp_path)

    assert priceable_df.iloc[0]["charged_amount"] == 150.0


# ---------------------------------------------------------------------
# Estimate prompt
# ---------------------------------------------------------------------

def test_historical_spending_transactions_excludes_unassigned_and_converts_to_nis(tmp_path):
    transactions_df = pd.DataFrame([
        {  # falls inside the Thailand phase's date range -> trip-tagged
            "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
            "date": datetime(2026, 2, 4), "original_amount": 100.0, "original_currency": "ILS",
            "charged_amount": 100.0, "charged_currency": "ILS", "business_name": "Booking.com",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
        },
        {  # outside any phase's date range -> stays unassigned, excluded from history
            "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 2,
            "date": datetime(2026, 5, 1), "original_amount": 50.0, "original_currency": "ILS",
            "charged_amount": 50.0, "charged_currency": "ILS", "business_name": "Local supermarket",
            "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 2,
        },
    ], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-02",
        "raw_file": "cal/2026/02.xlsx", "imported_at": "2026-02-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)
    storage.save(transactions_df, imports_df, tmp_path)
    phases.save_phases([
        phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26)),
    ], tmp_path)

    historical_df = routes.historical_spending_transactions(tmp_path)

    assert list(historical_df["business_name"]) == ["Booking.com"]
    assert historical_df.iloc[0]["phase_name"] == "Thailand"
    assert historical_df.iloc[0]["amount_nis"] == 100.0


def test_build_estimate_prompt_lists_every_scenario_marking_booked_ones_known():
    # Every scenario in the route appears in the itinerary section,
    # whether or not it still needs pricing — a fully-booked scenario
    # gives the LLM context (e.g. what a flight actually cost) instead of
    # vanishing from the prompt. The closing ask doesn't enumerate which
    # components are unpriced — it just says use KNOWN/BOOKED numbers
    # as-is and infer everything else, leaving the traveler's own plan
    # (travel_style) to drive what "everything else" means.
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=2, travel_style="Budget, mostly home-cooked food")
    fully_priced = routes.Scenario(
        scenario_id=1, route_id=1, order_index=1.0, type="daily_travel", label="Auckland",
        start_date=date(2026, 9, 1), duration_days=3, places=None,
    )
    needs_pricing = routes.Scenario(
        scenario_id=2, route_id=1, order_index=2.0, type="daily_travel", label="Rotorua",
        start_date=date(2026, 9, 5), duration_days=4, places=None,
    )
    hotel = _component(component_id=1, scenario_id=1, name="Hotel", cost_source="fixed", manual_price=500.0)
    already_known = _component(component_id=2, scenario_id=2, name="Accommodation", cost_source="fixed", manual_price=300.0)
    food = _component(component_id=3, scenario_id=2, name="Food", cost_source="estimate")
    historical_df = pd.DataFrame([
        {"date": datetime(2026, 1, 20), "phase_name": "Thailand", "business_name": "Booking.com", "amount_nis": 400.0},
    ])

    prompt = routes.build_estimate_prompt(
        route, [fully_priced, needs_pricing], [hotel, already_known, food],
        links_by_component={}, priceable_transactions_df=pd.DataFrame(), historical_df=historical_df,
    )

    # The fully-booked scenario still appears, marked as known.
    assert "Auckland" in prompt
    assert "Hotel: KNOWN/BOOKED — 500.00 NIS" in prompt
    # So does the scenario needing a price, with its already-known
    # component marked the same way and its unpriced one flagged.
    assert "Rotorua" in prompt
    assert "Accommodation: KNOWN/BOOKED — 300.00 NIS" in prompt
    assert "Food: NOT YET PRICED" in prompt
    # The traveler's own plan drives the ask, quoted back verbatim as a request.
    assert '"I need a full estimate of the cost for this trip. Here is my plan: Budget, mostly home-cooked food"' in prompt
    assert "Booking.com" in prompt
    # No app-computed enumeration of which components need a price.
    assert "Needs prices for" not in prompt
    assert "- Rotorua: Food" not in prompt


def test_build_estimate_prompt_itemizes_linked_transactions_for_booked_components():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")
    scenario = routes.Scenario(
        scenario_id=1, route_id=1, order_index=1.0, type="daily_travel", label="Auckland",
        start_date=date(2026, 9, 1), duration_days=3, places=None,
    )
    component = _component(component_id=1, scenario_id=1, name="Accommodation", cost_source="fixed", manual_price=50.0)
    priceable_df = pd.DataFrame([
        {"transaction_id": 10, "date": datetime(2026, 9, 2), "business_name": "Some Hotel", "charged_amount": 300.0, "charged_currency": "ILS"},
    ])

    prompt = routes.build_estimate_prompt(
        route, [scenario], [component], links_by_component={1: [10]}, priceable_transactions_df=priceable_df,
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "Accommodation: KNOWN/BOOKED — 350.00 NIS" in prompt
    assert "2026-09-02: Some Hotel — 300.00 NIS" in prompt
    assert "manual/cash entry: 50.00 NIS" in prompt


def test_build_estimate_prompt_does_not_repeat_a_manual_price_with_no_linked_transactions():
    # With nothing linked, manual_price alone already equals the
    # KNOWN/BOOKED total stated above it — a "manual/cash entry" line
    # would just restate the same number a second time.
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")
    scenario = routes.Scenario(
        scenario_id=1, route_id=1, order_index=1.0, type="daily_travel", label="Byron Bay",
        start_date=date(2026, 9, 16), duration_days=5, places=None,
    )
    component = _component(component_id=1, scenario_id=1, name="car rental", cost_source="fixed", manual_price=740.0)

    prompt = routes.build_estimate_prompt(
        route, [scenario], [component], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "car rental: KNOWN/BOOKED — 740.00 NIS" in prompt
    assert "manual/cash entry" not in prompt


def test_build_estimate_prompt_does_not_repeat_a_single_linked_transaction():
    # A single linked transaction and no manual price on top is the same
    # single "part" as the KNOWN/BOOKED total above it — listing it
    # again would just repeat the same NIS figure a second time. The
    # breakdown only earns its place once there's more than one part
    # (another transaction, or a manual/cash entry) to actually add up.
    route = routes.Route(route_id=1, name="Trip", notes="", num_travelers=1, travel_style="")
    scenario = routes.Scenario(
        scenario_id=1, route_id=1, order_index=1.0, type="flight", label="Chiang Mai to Cairns",
        start_date=date(2026, 9, 5), duration_days=None, places=None,
    )
    component = _component(component_id=1, scenario_id=1, name="Fare", cost_source="fixed", manual_price=0.0)
    priceable_df = pd.DataFrame([
        {"transaction_id": 10, "date": datetime(2026, 8, 6), "business_name": "SINGAPORE2479980460", "charged_amount": 4637.09, "charged_currency": "ILS"},
    ])

    prompt = routes.build_estimate_prompt(
        route, [scenario], [component], links_by_component={1: [10]}, priceable_transactions_df=priceable_df,
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "Fare: KNOWN/BOOKED — 4,637.09 NIS" in prompt
    assert "SINGAPORE2479980460" not in prompt


def test_build_estimate_prompt_asks_for_a_full_estimate_even_when_fully_priced():
    # Even with nothing marked NOT YET PRICED, the closing ask is still
    # generic ("infer everything else") rather than special-cased —
    # e.g. the traveler's plan might mention something (food) that isn't
    # itemized as its own component anywhere.
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=2, travel_style="")
    scenario = routes.Scenario(
        scenario_id=1, route_id=1, order_index=1.0, type="daily_travel", label="Auckland",
        start_date=date(2026, 9, 1), duration_days=3, places=None,
    )
    hotel = _component(component_id=1, scenario_id=1, name="Hotel", cost_source="fixed", manual_price=500.0)

    prompt = routes.build_estimate_prompt(
        route, [scenario], [hotel], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "Hotel: KNOWN/BOOKED — 500.00 NIS" in prompt
    assert "## What to do" in prompt
    assert "No further plan details given" in prompt


def test_build_estimate_prompt_prompts_to_add_a_scenario_when_route_is_empty():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")

    prompt = routes.build_estimate_prompt(
        route, [], [], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert prompt == "This route has no scenarios yet — add one before generating an estimate prompt."


def test_build_estimate_prompt_notes_missing_historical_data():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")
    scenario = routes.Scenario(
        scenario_id=1, route_id=1, order_index=1.0, type="flight", label="fly to Auckland",
        start_date=date(2026, 9, 1), duration_days=None, places=None,
    )
    fare = _component(component_id=1, scenario_id=1, name="Fare", cost_source="estimate")

    prompt = routes.build_estimate_prompt(
        route, [scenario], [fare], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "No historical trip spending recorded yet" in prompt
    assert "fly to Auckland" in prompt
