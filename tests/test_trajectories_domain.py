import json
from datetime import date, datetime

import pandas as pd
import pytest

from src.domain import routes, trajectories


def _component(component_id=1, scenario_id=1, name="Test component", cost_source="fixed", manual_price=0.0, budget=10.0, comfort=20.0, luxury=40.0):
    return routes.CostComponent(
        component_id=component_id, scenario_id=scenario_id, name=name, cost_source=cost_source,
        manual_price=manual_price, budget_cost=budget, comfort_cost=comfort, luxury_cost=luxury,
        researched_date=None,
    )


def _scenario(scenario_id=1, route_id=1, order_index=1.0, type="daily_travel", label="Explore", duration_days=5, start_date=date(2026, 9, 1)):
    return routes.Scenario(
        scenario_id=scenario_id, route_id=route_id, order_index=order_index, type=type, label=label,
        start_date=start_date, duration_days=duration_days, places="Somewhere",
    )


def _point(tier="comfort", scenario_id=None, seq=0, route_id=1, location="Osaka", point_date=date(2026, 9, 1), location_cost=1000.0, cumulative_spend=1000.0):
    return trajectories.TrajectoryPoint(
        point_id=0, route_id=route_id, tier=tier, seq=seq, scenario_id=scenario_id, date=point_date,
        location=location, location_cost=location_cost, cumulative_spend=cumulative_spend,
        est_daily_food_cost=50.0, est_daily_accommodation_cost=100.0,
        est_entire_location_attraction_cost=200.0, est_entire_location_transportation_cost=300.0,
        est_entire_location_shopping_cost=150.0,
    )


# ---------------------------------------------------------------------
# build_trajectory_prompt
# ---------------------------------------------------------------------

def test_build_trajectory_prompt_tags_scenarios_and_marks_booked_ones_known():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=2, travel_style="Budget, mostly home-cooked food")
    fully_priced = _scenario(scenario_id=1, label="Auckland", start_date=date(2026, 9, 1), duration_days=3)
    needs_pricing = _scenario(scenario_id=2, order_index=2.0, label="Rotorua", start_date=date(2026, 9, 5), duration_days=4)
    hotel = _component(component_id=1, scenario_id=1, name="Hotel", cost_source="fixed", manual_price=500.0)
    already_known = _component(component_id=2, scenario_id=2, name="Accommodation", cost_source="fixed", manual_price=300.0)
    food = _component(component_id=3, scenario_id=2, name="Food", cost_source="estimate")
    historical_df = pd.DataFrame([
        {"date": datetime(2026, 1, 20), "phase_name": "Thailand", "business_name": "Booking.com", "amount_nis": 400.0},
    ])

    prompt = trajectories.build_trajectory_prompt(
        route, [fully_priced, needs_pricing], [hotel, already_known, food],
        links_by_component={}, priceable_transactions_df=pd.DataFrame(), historical_df=historical_df,
    )

    # Every scenario appears, tagged with its scenario_id so the LLM can echo it back.
    assert "[scenario_id=1] Auckland" in prompt
    assert "Hotel: KNOWN/BOOKED — 500.00 NIS" in prompt
    assert "[scenario_id=2] Rotorua" in prompt
    assert "Accommodation: KNOWN/BOOKED — 300.00 NIS" in prompt
    assert "Food: NOT YET PRICED" in prompt
    # The traveler's own plan drives the ask, quoted back verbatim as a request.
    assert '"I need a full trajectory of the cost for this trip. Here is my plan: Budget, mostly home-cooked food"' in prompt
    assert "Booking.com" in prompt
    # The JSON ask names all three tiers.
    assert '"basic", "comfort", and "luxury"' in prompt


def test_build_trajectory_prompt_includes_the_domain_allocation_rules():
    route = routes.Route(route_id=1, name="Trip", notes="", num_travelers=1, travel_style="")
    scenario = _scenario()

    prompt = trajectories.build_trajectory_prompt(
        route, [scenario], [], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "## Domain rules for allocating costs" in prompt
    assert "Transportation INTO a location belongs to that destination" in prompt
    assert "fold its cost into the destination scenario it leads into" in prompt
    assert "Accommodation belongs to the location where the accommodation is physically located" in prompt
    assert "Car/rental insurance belongs to the location where the car is picked up" in prompt
    assert "never replace a known value with your own estimate" in prompt


def test_build_trajectory_prompt_itemizes_linked_transactions_for_booked_components():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")
    scenario = _scenario(label="Auckland")
    component = _component(component_id=1, scenario_id=1, name="Accommodation", manual_price=50.0)
    priceable_df = pd.DataFrame([
        {"transaction_id": 10, "date": datetime(2026, 9, 2), "business_name": "Some Hotel", "charged_amount": 300.0, "charged_currency": "ILS"},
    ])

    prompt = trajectories.build_trajectory_prompt(
        route, [scenario], [component], links_by_component={1: [10]}, priceable_transactions_df=priceable_df,
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "Accommodation: KNOWN/BOOKED — 350.00 NIS" in prompt
    assert "2026-09-02: Some Hotel — 300.00 NIS" in prompt
    assert "manual/cash entry: 50.00 NIS" in prompt


def test_build_trajectory_prompt_does_not_repeat_a_manual_price_with_no_linked_transactions():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")
    scenario = _scenario(label="Byron Bay", start_date=date(2026, 9, 16))
    component = _component(component_id=1, scenario_id=1, name="car rental", manual_price=740.0)

    prompt = trajectories.build_trajectory_prompt(
        route, [scenario], [component], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "car rental: KNOWN/BOOKED — 740.00 NIS" in prompt
    assert "manual/cash entry" not in prompt


def test_build_trajectory_prompt_does_not_repeat_a_single_linked_transaction():
    route = routes.Route(route_id=1, name="Trip", notes="", num_travelers=1, travel_style="")
    scenario = _scenario(type="flight", label="Chiang Mai to Cairns", duration_days=None)
    component = _component(component_id=1, scenario_id=1, name="Fare", manual_price=0.0)
    priceable_df = pd.DataFrame([
        {"transaction_id": 10, "date": datetime(2026, 8, 6), "business_name": "SINGAPORE2479980460", "charged_amount": 4637.09, "charged_currency": "ILS"},
    ])

    prompt = trajectories.build_trajectory_prompt(
        route, [scenario], [component], links_by_component={1: [10]}, priceable_transactions_df=priceable_df,
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "Fare: KNOWN/BOOKED — 4,637.09 NIS" in prompt
    assert "SINGAPORE2479980460" not in prompt


def test_build_trajectory_prompt_prompts_to_add_a_scenario_when_route_is_empty():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")

    prompt = trajectories.build_trajectory_prompt(
        route, [], [], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert prompt == "This route has no scenarios yet — add one before generating a trajectory prompt."


def test_build_trajectory_prompt_notes_missing_historical_data():
    route = routes.Route(route_id=1, name="NZ Trip", notes="", num_travelers=1, travel_style="")
    scenario = _scenario(type="flight", label="fly to Auckland", duration_days=None)
    fare = _component(component_id=1, scenario_id=1, name="Fare", cost_source="estimate")

    prompt = trajectories.build_trajectory_prompt(
        route, [scenario], [fare], links_by_component={}, priceable_transactions_df=pd.DataFrame(),
        historical_df=pd.DataFrame(columns=["date", "phase_name", "business_name", "amount_nis"]),
    )

    assert "No historical trip spending recorded yet" in prompt
    assert "fly to Auckland" in prompt


# ---------------------------------------------------------------------
# parse_trajectory_json
# ---------------------------------------------------------------------

def _payload_with_one_point_per_tier(scenario_id=1):
    point = {
        "scenario_id": scenario_id, "date": "2026-09-01", "location": "Osaka",
        "location_cost": 1000.0, "cumulative_spend": 1000.0,
        "est_daily_food_cost": 50.0, "est_daily_accommodation_cost": 100.0,
        "est_entire_location_attraction_cost": 200.0,
        "est_entire_location_transportation_cost": 300.0,
        "est_entire_location_shopping_cost": 150.0,
    }
    return {"basic": [point], "comfort": [point], "luxury": [point]}


def test_parse_trajectory_json_valid_round_trip():
    payload = _payload_with_one_point_per_tier(scenario_id=7)

    points = trajectories.parse_trajectory_json(json.dumps(payload), route_id=1, valid_scenario_ids={7})

    assert len(points) == 3
    assert {p.tier for p in points} == {"basic", "comfort", "luxury"}
    assert all(p.route_id == 1 and p.scenario_id == 7 and p.location == "Osaka" for p in points)
    assert all(p.date == date(2026, 9, 1) for p in points)


def test_parse_trajectory_json_rejects_invalid_json():
    with pytest.raises(ValueError, match="not valid JSON"):
        trajectories.parse_trajectory_json("not json", route_id=1, valid_scenario_ids=set())


def test_parse_trajectory_json_rejects_missing_top_level_key():
    payload = _payload_with_one_point_per_tier()
    del payload["luxury"]

    with pytest.raises(ValueError, match="basic.*comfort.*luxury"):
        trajectories.parse_trajectory_json(json.dumps(payload), route_id=1, valid_scenario_ids=set())


def test_parse_trajectory_json_rejects_point_missing_field():
    payload = _payload_with_one_point_per_tier()
    del payload["basic"][0]["cumulative_spend"]

    with pytest.raises(ValueError, match="cumulative_spend"):
        trajectories.parse_trajectory_json(json.dumps(payload), route_id=1, valid_scenario_ids=set())


def test_parse_trajectory_json_rejects_bad_date():
    payload = _payload_with_one_point_per_tier()
    payload["basic"][0]["date"] = "not-a-date"

    with pytest.raises(ValueError, match="invalid date"):
        trajectories.parse_trajectory_json(json.dumps(payload), route_id=1, valid_scenario_ids=set())


def test_parse_trajectory_json_drops_unmatched_scenario_id_instead_of_failing():
    payload = _payload_with_one_point_per_tier(scenario_id=999)

    points = trajectories.parse_trajectory_json(json.dumps(payload), route_id=1, valid_scenario_ids={7})

    assert all(p.scenario_id is None for p in points)


# ---------------------------------------------------------------------
# Load / save
# ---------------------------------------------------------------------

def test_save_and_load_trajectory_points_round_trip(tmp_path):
    points = [_point(tier="basic", scenario_id=7), _point(tier="comfort", scenario_id=None)]

    trajectories.save_trajectory_points_for_route(1, points, tmp_path)
    loaded = trajectories.load_trajectory_points(tmp_path)

    assert len(loaded) == 2
    by_tier = {p.tier: p for p in loaded}
    assert by_tier["basic"].scenario_id == 7
    assert by_tier["comfort"].scenario_id is None
    assert by_tier["basic"].location == "Osaka"
    assert by_tier["basic"].date == date(2026, 9, 1)


def test_save_trajectory_points_replaces_only_the_given_route(tmp_path):
    trajectories.save_trajectory_points_for_route(1, [_point(tier="basic", route_id=1, location="Route1 v1")], tmp_path)
    trajectories.save_trajectory_points_for_route(2, [_point(tier="basic", route_id=2, location="Route2")], tmp_path)

    trajectories.save_trajectory_points_for_route(1, [_point(tier="basic", route_id=1, location="Route1 v2")], tmp_path)

    loaded = trajectories.load_trajectory_points(tmp_path)
    by_route = {p.route_id: p.location for p in loaded}
    assert by_route == {1: "Route1 v2", 2: "Route2"}


# ---------------------------------------------------------------------
# known_cost_for_point
# ---------------------------------------------------------------------

def test_known_cost_for_point_is_zero_when_no_scenario_matched():
    point = _point(scenario_id=None)

    known = trajectories.known_cost_for_point(point, [], [], {}, pd.DataFrame())

    assert known == 0.0


def test_known_cost_for_point_sums_matched_scenario_booked_total():
    scenario = _scenario(scenario_id=2)
    component = _component(component_id=1, scenario_id=2, manual_price=500.0)
    point = _point(scenario_id=2)

    known = trajectories.known_cost_for_point(point, [scenario], [component], {}, pd.DataFrame())

    assert known == 500.0


def test_known_cost_for_point_folds_in_a_directly_preceding_flight_scenario():
    flight = _scenario(scenario_id=1, order_index=1.0, type="flight", label="Fly in")
    destination = _scenario(scenario_id=2, order_index=2.0, type="daily_travel", label="Osaka")
    flight_fare = _component(component_id=1, scenario_id=1, name="Fare", manual_price=300.0)
    hotel = _component(component_id=2, scenario_id=2, name="Hotel", manual_price=200.0)
    point = _point(scenario_id=2)

    known = trajectories.known_cost_for_point(point, [flight, destination], [flight_fare, hotel], {}, pd.DataFrame())

    assert known == 500.0


def test_known_cost_for_point_stops_at_the_previous_non_transport_scenario():
    destination_a = _scenario(scenario_id=1, order_index=1.0, type="daily_travel", label="Bangkok")
    flight = _scenario(scenario_id=2, order_index=2.0, type="flight", label="Fly to Osaka")
    destination_b = _scenario(scenario_id=3, order_index=3.0, type="daily_travel", label="Osaka")
    comp_a = _component(component_id=1, scenario_id=1, name="Hotel", manual_price=100.0)
    comp_flight = _component(component_id=2, scenario_id=2, name="Fare", manual_price=50.0)
    comp_b = _component(component_id=3, scenario_id=3, name="Hotel", manual_price=80.0)
    point = _point(scenario_id=3)

    known = trajectories.known_cost_for_point(
        point, [destination_a, flight, destination_b], [comp_a, comp_flight, comp_b], {}, pd.DataFrame(),
    )

    assert known == 130.0  # comp_b (80) + comp_flight (50), not comp_a (100)
