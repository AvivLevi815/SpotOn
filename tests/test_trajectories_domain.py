import json
from datetime import date, datetime

import pandas as pd
import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import phases, routes, sub_phases, trajectories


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
# trajectory_point_display_date
# ---------------------------------------------------------------------

def test_trajectory_point_display_date_uses_matched_scenarios_own_end_date():
    scenario = _scenario(scenario_id=1, start_date=date(2026, 9, 6), duration_days=10)
    point = _point(scenario_id=1, point_date=date(2026, 9, 6))

    assert trajectories.trajectory_point_display_date(point, {1: scenario}) == date(2026, 9, 16)


def test_trajectory_point_display_date_falls_back_when_scenario_has_no_duration():
    scenario = _scenario(scenario_id=1, type="other", start_date=date(2026, 9, 6), duration_days=None)
    point = _point(scenario_id=1, point_date=date(2026, 9, 6))

    assert trajectories.trajectory_point_display_date(point, {1: scenario}) == date(2026, 9, 6)


def test_trajectory_point_display_date_falls_back_when_no_scenario_matched():
    point = _point(scenario_id=None, point_date=date(2026, 9, 6))

    assert trajectories.trajectory_point_display_date(point, {}) == date(2026, 9, 6)


def test_trajectory_point_display_date_falls_back_when_matched_scenario_no_longer_exists():
    point = _point(scenario_id=99, point_date=date(2026, 9, 6))

    assert trajectories.trajectory_point_display_date(point, {1: _scenario(scenario_id=1)}) == date(2026, 9, 6)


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


# ---------------------------------------------------------------------
# compute_actual_spending — ground-truth cumulative spend, built from the
# Phase/Sub-Phase transaction allocation system rather than from any
# scenario/component link or LLM estimate.
# ---------------------------------------------------------------------

def _transaction_row(transaction_id, source_row_number, txn_date, amount=100.0, currency="ILS", import_id=1):
    return {
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": transaction_id,
        "date": txn_date, "original_amount": amount, "original_currency": currency,
        "charged_amount": amount, "charged_currency": currency, "business_name": f"MERCHANT {transaction_id}",
        "is_cash": False, "import_id": import_id, "credit_card_enum": 0, "source_row_number": source_row_number,
    }


def _seed_actuals_db(db_dir, rows, phases_list, sub_phases_list=(), sub_phase_allocations=()):
    """
    rows: list of _transaction_row(...) dicts. phases_list/sub_phases_list
    are saved as-is. sub_phase_allocations: list of (source_row_number,
    sub_phase_id) to override, all against one synthetic import/statement.
    """

    transactions_df = pd.DataFrame(rows, columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-09",
        "raw_file": "cal/2026/09.xlsx", "imported_at": "2026-01-01T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)
    storage.save(transactions_df, imports_df, db_dir)

    phases.save_phases(phases_list, db_dir)
    if sub_phases_list:
        sub_phases.save_sub_phases(list(sub_phases_list), db_dir)
    for source_row_number, sub_phase_id in sub_phase_allocations:
        sub_phases.upsert_sub_phase_override(
            db_dir, provider_id=0, statement_period="2026-09", source_row_number=source_row_number,
            sub_phase_id=sub_phase_id,
        )


def test_compute_actual_spending_returns_nothing_without_scenarios(tmp_path):
    assert trajectories.compute_actual_spending([], tmp_path) == []


def test_compute_actual_spending_groups_by_sub_phase_once_the_route_has_one(tmp_path):
    scenarios_list = [
        _scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 6), duration_days=10),
        _scenario(scenario_id=2, label="Byron bay", start_date=date(2026, 9, 16), duration_days=5),
    ]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 5), end_date=date(2026, 10, 15))
    thailand = phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26))
    cairns_sp = sub_phases.SubPhase(sub_phase_id=1, phase_id=11, name="Cairns", start_date=date(2026, 9, 6), end_date=date(2026, 9, 16))

    rows = [
        _transaction_row(1, 1, datetime(2026, 9, 7), amount=100.0),  # Cairns
        _transaction_row(2, 2, datetime(2026, 9, 10), amount=200.0),  # Cairns
        _transaction_row(3, 3, datetime(2026, 9, 18), amount=50.0),  # Australia, no sub-phase yet -> dropped
        _transaction_row(4, 4, datetime(2026, 1, 20), amount=1000.0),  # Thailand -> baseline
    ]
    _seed_actuals_db(
        tmp_path, rows, [australia, thailand], [cairns_sp],
        sub_phase_allocations=[(1, 1), (2, 1)],
    )

    points = trajectories.compute_actual_spending(scenarios_list, tmp_path, as_of=date(2026, 9, 18))

    # Once the route has a reached Sub-Phase (Cairns), the graph only
    # ever produces Sub-Phase points — the Sep 18 transaction sitting in
    # Australia but not yet filed into any Sub-Phase simply isn't on the
    # graph at all, not even folded into the baseline (Australia is the
    # *current* Phase, not an earlier, fully-elapsed one).
    assert [p.label for p in points] == ["Cairns"]
    # The Cairns point sits at the sub-phase's own end date (Sep 16),
    # not at any of the transaction dates it actually contains.
    assert points[0].date == date(2026, 9, 16)
    assert points[0].point_spend == 300.0
    # The baseline (1000) is the Jan 20 Thailand transaction — an earlier,
    # fully-elapsed Phase (its start date is before Australia's, the
    # Phase containing the route's first Sub-Phase), counted at Phase
    # granularity even though Thailand itself has no Sub-Phases.
    assert points[0].cumulative_spend == 1300.0


def test_compute_actual_spending_positions_each_sub_phase_point_at_its_own_end_date(tmp_path):
    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 5), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 5), end_date=date(2026, 10, 15))
    # Two sub-phases whose own date ranges overlap (Cairns ends Sep 8,
    # GBR starts Sep 8) — overlapping is fine; transactions are split
    # between them by allocation, not by date range.
    cairns_sp = sub_phases.SubPhase(sub_phase_id=1, phase_id=11, name="Cairns", start_date=date(2026, 9, 5), end_date=date(2026, 9, 8))
    gbr_sp = sub_phases.SubPhase(sub_phase_id=2, phase_id=11, name="GBR", start_date=date(2026, 9, 8), end_date=date(2026, 9, 10))

    rows = [
        _transaction_row(1, 1, datetime(2026, 9, 7), amount=100.0),  # Cairns
        _transaction_row(2, 2, datetime(2026, 9, 8), amount=200.0),  # GBR
    ]
    _seed_actuals_db(
        tmp_path, rows, [australia], [cairns_sp, gbr_sp],
        sub_phase_allocations=[(1, 1), (2, 2)],
    )

    # as_of reaches all the way to GBR's own end date, so neither point
    # needs capping below.
    points = trajectories.compute_actual_spending(scenarios_list, tmp_path, as_of=date(2026, 9, 10))

    assert [(p.label, p.date, p.point_spend) for p in points] == [
        ("Cairns", date(2026, 9, 8), 100.0),
        ("GBR", date(2026, 9, 10), 200.0),
    ]
    assert points[0].cumulative_spend == 100.0
    assert points[1].cumulative_spend == 300.0


def test_compute_actual_spending_caps_a_sub_phase_point_at_as_of_instead_of_its_own_end_date(tmp_path):
    """A Sub-Phase can be "reached" (its start date is <= as_of) without having fully elapsed yet — its point must still never sit past as_of, or the line would draw into the future."""

    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 5), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 5), end_date=date(2026, 10, 15))
    cairns_sp = sub_phases.SubPhase(sub_phase_id=1, phase_id=11, name="Cairns", start_date=date(2026, 9, 5), end_date=date(2026, 9, 13))

    rows = [_transaction_row(1, 1, datetime(2026, 9, 7), amount=100.0)]
    _seed_actuals_db(tmp_path, rows, [australia], [cairns_sp], sub_phase_allocations=[(1, 1)])

    points = trajectories.compute_actual_spending(scenarios_list, tmp_path, as_of=date(2026, 9, 10))

    assert len(points) == 1
    assert points[0].date == date(2026, 9, 10)  # capped, not Cairns's own Sep 13 end date


def test_compute_actual_spending_falls_back_to_latest_transaction_date_without_a_sub_phase_end_date(tmp_path):
    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 5), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 5), end_date=date(2026, 10, 15))
    # No end date set at all — nothing to anchor the point to.
    cairns_sp = sub_phases.SubPhase(sub_phase_id=1, phase_id=11, name="Cairns", start_date=date(2026, 9, 5), end_date=None)

    rows = [
        _transaction_row(1, 1, datetime(2026, 9, 7), amount=100.0),
        _transaction_row(2, 2, datetime(2026, 9, 9), amount=200.0),  # latest of the two
    ]
    _seed_actuals_db(tmp_path, rows, [australia], [cairns_sp], sub_phase_allocations=[(1, 1), (2, 1)])

    points = trajectories.compute_actual_spending(scenarios_list, tmp_path, as_of=date(2026, 9, 9))

    assert len(points) == 1
    assert points[0].date == date(2026, 9, 9)
    assert points[0].point_spend == 300.0


def test_compute_actual_spending_seeds_cumulative_total_with_pre_route_spending(tmp_path):
    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 6), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 1), end_date=date(2026, 10, 15))
    # An earlier, unrelated leg of the same trip — its own date range
    # doesn't overlap this route at all, but its real spending still
    # happened on this trip before this route began.
    thailand = phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26))

    rows = [
        _transaction_row(1, 1, datetime(2026, 1, 20), amount=1000.0),  # real prior-trip spending -> baseline
        _transaction_row(2, 2, datetime(2026, 8, 1), amount=250.0),  # unassigned (no matching phase) -> not baseline
        _transaction_row(3, 3, datetime(2026, 9, 7), amount=50.0),  # in-route spending
    ]
    _seed_actuals_db(tmp_path, rows, [australia, thailand])

    points = trajectories.compute_actual_spending(scenarios_list, tmp_path)

    assert len(points) == 1
    assert points[0].point_spend == 50.0
    # 1000 (Thailand baseline) + 50 (this point's own spend) — the Aug 1
    # transaction never resolves to a real phase (no phase covers that
    # date), so it's correctly left out of the baseline.
    assert points[0].cumulative_spend == 1050.0


def test_compute_actual_spending_excludes_a_phase_not_yet_reached(tmp_path):
    """
    A flight/hotel already paid for a future leg (e.g. New Zealand,
    booked and charged in September for an October start) must not count
    as Actual yet — neither as part of the baseline nor as an in-route
    point — even though the transaction itself is real and its date
    falls in the route's own scope. It only starts counting once that
    leg's own phase has actually started.
    """

    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 6), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 1), end_date=date(2026, 10, 15))
    new_zealand = phases.Phase(phase_id=6, project_id=1, name="New Zealand", start_date=date(2026, 10, 6), end_date=date(2026, 12, 15))
    as_of = date(2026, 9, 10)  # New Zealand (starts Oct 6) hasn't been reached yet as of this cutoff

    rows = [
        _transaction_row(1, 1, datetime(2026, 9, 3), amount=500.0),  # pre-route, but overridden to NZ -> not baseline
        _transaction_row(2, 2, datetime(2026, 9, 7), amount=100.0),  # in-route, resolves to Australia by date -> counted
        _transaction_row(3, 3, datetime(2026, 9, 8), amount=300.0),  # in-route, but overridden to NZ -> excluded
    ]
    _seed_actuals_db(tmp_path, rows, [australia, new_zealand])
    phases.upsert_override(tmp_path, provider_id=0, statement_period="2026-09", source_row_number=1, project_id=1, phase_id=6)
    phases.upsert_override(tmp_path, provider_id=0, statement_period="2026-09", source_row_number=3, project_id=1, phase_id=6)

    points = trajectories.compute_actual_spending(scenarios_list, tmp_path, as_of=as_of)

    assert len(points) == 1
    assert points[0].point_spend == 100.0
    assert points[0].cumulative_spend == 100.0  # no NZ contribution, in baseline or in the point itself


def test_compute_actual_spending_excludes_a_sub_phase_not_yet_reached(tmp_path):
    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 6), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 1), end_date=date(2026, 10, 15))
    # Byron Bay hasn't started yet as of this cutoff even though its
    # parent phase (Australia) already has.
    byron_bay = sub_phases.SubPhase(sub_phase_id=2, phase_id=11, name="Byron Bay", start_date=date(2026, 9, 16), end_date=date(2026, 9, 21))
    as_of = date(2026, 9, 10)

    rows = [
        _transaction_row(1, 1, datetime(2026, 9, 7), amount=100.0),  # allocated to Byron Bay ahead of time
    ]
    _seed_actuals_db(tmp_path, rows, [australia], [byron_bay], sub_phase_allocations=[(1, 2)])

    assert trajectories.compute_actual_spending(scenarios_list, tmp_path, as_of=as_of) == []


def test_compute_actual_spending_excludes_transactions_before_route_start(tmp_path):
    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 6), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 1), end_date=date(2026, 10, 15))
    rows = [_transaction_row(1, 1, datetime(2026, 9, 3), amount=100.0)]  # before the route's own Sep 6 start
    _seed_actuals_db(tmp_path, rows, [australia])

    assert trajectories.compute_actual_spending(scenarios_list, tmp_path) == []


def test_compute_actual_spending_drops_transactions_with_no_resolvable_fx_rate(tmp_path):
    scenarios_list = [_scenario(scenario_id=1, label="Cairns", start_date=date(2026, 9, 6), duration_days=10)]
    australia = phases.Phase(phase_id=11, project_id=1, name="Australia", start_date=date(2026, 9, 1), end_date=date(2026, 10, 15))
    rows = [_transaction_row(1, 1, datetime(2026, 9, 7), amount=100.0, currency="XYZ")]
    _seed_actuals_db(tmp_path, rows, [australia])

    assert trajectories.compute_actual_spending(scenarios_list, tmp_path) == []
