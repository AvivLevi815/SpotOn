from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import routes

APP_PATH = Path(__file__).resolve().parents[1] / "src" / "ui" / "pages" / "🔮_future.py"


@pytest.fixture
def empty_db(tmp_path, monkeypatch):
    db_dir = tmp_path / "db"
    monkeypatch.setenv("SPOTON_DB_DIR", str(db_dir))
    return db_dir


@pytest.fixture
def route_only_db(empty_db):
    """A route with no scenarios yet, for exercising the empty-state single "+" tile."""

    routes.save_routes([
        routes.Route(route_id=1, name="Tasmania to NZ", notes="First cut", num_travelers=2),
    ], empty_db)
    return empty_db


@pytest.fixture
def seeded_db(empty_db):
    routes.save_routes([
        routes.Route(route_id=1, name="Tasmania to NZ", notes="First cut", num_travelers=2),
    ], empty_db)
    routes.save_scenarios([
        routes.Scenario(
            scenario_id=1, route_id=1, order_index=1.0, type="daily_travel", label="Explore North Island",
            start_date=date(2026, 9, 10), duration_days=10, places="Auckland, Rotorua",
        ),
    ], empty_db)
    routes.save_cost_components([
        routes.CostComponent(
            component_id=1, scenario_id=1, name="Accommodation", cost_source="estimate", manual_price=0.0,
            budget_cost=100.0, comfort_cost=150.0, luxury_cost=300.0, researched_date=None,
        ),
        routes.CostComponent(
            component_id=2, scenario_id=1, name="Food", cost_source="estimate", manual_price=0.0,
            budget_cost=50.0, comfort_cost=70.0, luxury_cost=120.0, researched_date=None,
        ),
    ], empty_db)
    return empty_db


@pytest.fixture
def two_scenario_db(seeded_db):
    scenarios = routes.load_scenarios(seeded_db)
    scenarios.append(routes.Scenario(
        scenario_id=2, route_id=1, order_index=2.0, type="flight", label="Fly to Cairns",
        start_date=date(2026, 9, 15), duration_days=None, places=None,
    ))
    routes.save_scenarios(scenarios, seeded_db)
    return seeded_db


def _enter_edit_mode(at, scenario_id=1):
    """Clicking a card's ✎ button is how edit-mode widgets become reachable — they don't exist in the default read-only view."""

    edit_btn = next(b for b in at.button if b.key == f"node_edit_{scenario_id}")
    edit_btn.click().run()
    return at


def test_page_renders_with_no_routes(empty_db):
    # "Add new route" is the only dropdown option when there are no
    # routes yet, so the add-route form shows immediately.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert at.selectbox(key="future_route_selector").value == 0
    assert any(ti.key == "new_route_name" for ti in at.text_input)


def test_add_route_creates_and_selects_it(empty_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_input(key="new_route_name").set_value("Tasmania to NZ")
    at.number_input(key="new_route_travelers").set_value(2)
    submit = next(b for b in at.button if b.label == "Add route")
    submit.click().run()

    assert not at.exception
    created = routes.load_routes(empty_db)
    assert len(created) == 1
    assert created[0].name == "Tasmania to NZ"
    assert at.selectbox(key="future_route_selector").value == created[0].route_id


def test_add_route_form_hidden_until_selected_from_dropdown(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    # Default selection is the existing route — the add-route form isn't shown.
    assert not at.exception
    assert not any(ti.key == "new_route_name" for ti in at.text_input)

    at.selectbox(key="future_route_selector").select(0).run()

    assert not at.exception
    assert any(ti.key == "new_route_name" for ti in at.text_input)


def test_route_totals_show_zero_when_nothing_is_booked_yet(seeded_db):
    # Both Accommodation and Food are still "price unknown" estimates —
    # nothing actually booked or paid yet, so the total is 0.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Booked / paid total"] == "0 NIS"


def test_card_defaults_to_a_read_only_view(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert not any(cb.key == "comp_notbooked_1" for cb in at.checkbox)
    assert not any(ti.key == "scn_label_1" for ti in at.text_input)
    assert any(b.key == "node_edit_1" for b in at.button)
    assert any("Cost components" in w.value for w in at.markdown)


def test_scenario_type_uses_destination_label():
    assert routes.SCENARIO_TYPES["daily_travel"] == "Destination"


def test_pencil_button_opens_edit_mode(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert at.text_input(key="scn_label_1").value == "Explore North Island"
    assert any(cb.key == "comp_notbooked_1" for cb in at.checkbox)
    assert any(b.key == "node_edit_cancel_1" for b in at.button)
    assert any(b.key == "scn_save_1" for b in at.button)


def test_component_has_no_save_button_of_its_own(seeded_db):
    # Only the node's own bottom Save button commits component edits now.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert not any(b.key == "comp_save_1" for b in at.button)
    assert any(ti.key == "comp_name_1" for ti in at.text_input)
    assert any(b.key == "scn_save_1" for b in at.button)


def test_scenario_label_can_be_renamed(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.text_input(key="scn_label_1").set_value("Explore Both Islands")
    at.button(key="scn_save_1").click().run()

    assert not at.exception
    updated = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id == 1)
    assert updated.label == "Explore Both Islands"


def test_cancel_exits_edit_mode_without_saving(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.text_input(key="scn_label_1").set_value("Something else entirely")

    cancel_btn = next(b for b in at.button if b.key == "node_edit_cancel_1")
    cancel_btn.click().run()

    assert not at.exception
    assert not any(ti.key == "scn_label_1" for ti in at.text_input)
    updated = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id == 1)
    assert updated.label == "Explore North Island"


def test_component_defaults_to_not_booked_with_no_price_field(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert at.checkbox(key="comp_notbooked_1").value is True
    assert not any(ti.key == "comp_price_1" for ti in at.text_input)


def test_unchecking_not_booked_reveals_price_field(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()

    assert not at.exception
    updated = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == 1)
    assert updated.cost_source == "fixed"
    assert any(ti.key == "comp_price_1" for ti in at.text_input)


def test_entering_a_price_updates_route_totals(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()

    at.text_input(key="comp_price_1").set_value("250")
    at.button(key="scn_save_1").click().run()

    assert not at.exception
    updated = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == 1)
    assert updated.cost_source == "fixed"
    assert updated.manual_price == 250.0

    # Accommodation now booked at 250; Food is still just an estimate, so
    # it doesn't count toward the booked total.
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Booked / paid total"] == "250 NIS"


def test_price_must_be_numeric(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()

    at.text_input(key="comp_price_1").set_value("not a number")
    at.button(key="scn_save_1").click().run()

    assert not at.exception
    assert any("must be a number" in e.value for e in at.error)


def test_mixing_fixed_and_estimate_components_on_one_scenario(seeded_db):
    # "I know the hotel cost, not the food cost": Accommodation -> fixed,
    # Food stays an estimate.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()
    at.text_input(key="comp_price_1").set_value("200")
    at.button(key="scn_save_1").click().run()

    assert not at.exception
    accommodation = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == 1)
    food = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == 2)
    assert accommodation.cost_source == "fixed"
    assert food.cost_source == "estimate"

    # 200 (fixed accommodation); Food's estimate doesn't count toward booked.
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Booked / paid total"] == "200 NIS"


def test_add_component_form_only_asks_for_a_name(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert any(ti.key == "new_comp_name_1" for ti in at.text_input)
    assert not any(sb.key == "new_comp_unit_1" for sb in at.selectbox)
    assert not any(ti.key == "new_comp_source_1" for ti in at.text_input)
    assert not any("budget / comfort / luxury, per unit" in c.value for c in at.caption)


def test_component_can_be_added_and_removed(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.text_input(key="new_comp_name_1").set_value("Activities")

    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    components = routes.load_cost_components(seeded_db)
    new_component = next(c for c in components if c.name == "Activities")
    assert new_component.cost_source == "estimate"

    # Adding a component auto-saves and collapses back to the read-only
    # view — re-enter edit mode to reach the new component's delete button.
    _enter_edit_mode(at)
    delete_btn = next(b for b in at.button if b.key == f"comp_delete_{new_component.component_id}")
    delete_btn.click().run()

    assert not at.exception
    assert not any(c.name == "Activities" for c in routes.load_cost_components(seeded_db))


def test_new_scenario_starts_with_exactly_one_component(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()

    assert not at.exception
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    new_components = [c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id]
    assert len(new_components) == 1


def test_new_scenario_opens_expanded_in_edit_mode_immediately(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()

    assert not at.exception
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    assert any(ti.key == f"scn_label_{new_scenario.scenario_id}" for ti in at.text_input)


def test_new_scenario_start_date_defaults_to_previous_nodes_end_date(seeded_db):
    # Scenario 1 starts 2026-09-10 with a 10-day duration, so it ends
    # 2026-09-20 — the new scenario inserted right after it should start there.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()

    assert not at.exception
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    assert new_scenario.start_date == date(2026, 9, 20)


def test_adding_a_component_auto_saves_and_closes_edit_mode(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.text_input(key="new_comp_name_1").set_value("Insurance")
    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    assert any(c.name == "Insurance" for c in routes.load_cost_components(seeded_db))
    # Auto-closed back to the read-only view — no edit-mode widgets left,
    # and the pencil-edit button is available again.
    assert not any(ti.key == "scn_label_1" for ti in at.text_input)
    assert any(b.key == "node_edit_1" for b in at.button)


def test_plus_between_two_nodes_inserts_at_the_midpoint_order_index(two_scenario_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    # Exactly one "+" between scenario 1 and scenario 2.
    between_buttons = [b for b in at.button if b.key == "add_scenario_btn_1_1_2"]
    assert len(between_buttons) == 1

    between_buttons[0].click().run()

    assert not at.exception
    scenarios = routes.load_scenarios(two_scenario_db)
    s1 = next(s for s in scenarios if s.scenario_id == 1)
    s2 = next(s for s in scenarios if s.scenario_id == 2)
    new_scenario = next(s for s in scenarios if s.scenario_id not in (1, 2))
    assert s1.order_index < new_scenario.order_index < s2.order_index


def test_empty_route_shows_a_single_plus_tile(route_only_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    plus_buttons = [b for b in at.button if b.key and b.key.startswith("add_scenario_btn_1_")]
    assert len(plus_buttons) == 1


def test_more_than_three_scenarios_wrap_rows_without_duplicating_a_plus(seeded_db):
    # 4 nodes wrap across two fence-post rows (3 + 1), but the gap between
    # node 3 and node 4 — the row-wrap boundary — must still have exactly
    # one "+", not one trailing the first row and another leading the second.
    scenarios = routes.load_scenarios(seeded_db)
    for i in range(2, 5):
        scenarios.append(routes.Scenario(
            scenario_id=i, route_id=1, order_index=float(i), type="flight", label=f"Leg {i}",
            start_date=date(2026, 9, 9 + i), duration_days=None, places=None,
        ))
    routes.save_scenarios(scenarios, seeded_db)

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    plus_buttons = [b for b in at.button if b.key and b.key.startswith("add_scenario_btn_1_")]
    plus_keys = {b.key for b in plus_buttons}
    # 4 nodes -> 5 gaps (including both ends).
    assert len(plus_buttons) == 5
    assert len(plus_keys) == 5
    assert "add_scenario_btn_1_3_4" in plus_keys


def test_card_total_cost_is_shown_in_green_near_the_delete_button(seeded_db):
    # Both components are still estimates (nothing booked yet), so the
    # card's booked total is 0.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("#2ecc71" in w.value and "0 NIS" in w.value for w in at.markdown)


def test_delete_node_button_opens_a_confirmation_dialog(seeded_db):
    # Only the dialog opening is verified — AppTest re-executes the whole
    # script per .run() rather than simulating a real browser's
    # fragment-scoped dialog reruns, so a click-through Cancel/Delete flow
    # inside the dialog can't be driven reliably through this harness
    # (same limitation already accepted for review_app.py's edit-amount
    # dialog and the Upload page's remove-file confirmation).
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    delete_btn = next(b for b in at.button if b.key == "node_delete_1")
    delete_btn.click().run()

    assert not at.exception
    assert any("Delete" in b.label for b in at.button if b.key == "confirm_delete_scenario_1")
    assert any(b.key == "cancel_delete_scenario_1" for b in at.button)
    assert len(routes.load_scenarios(seeded_db)) == 1


def test_fixed_component_can_link_a_real_transaction(seeded_db):
    transactions_df = pd.DataFrame([{
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
        "date": datetime(2026, 9, 10), "original_amount": 500.0, "original_currency": "ILS",
        "charged_amount": 500.0, "charged_currency": "ILS", "business_name": "Auckland Hostel",
        "is_cash": False, "import_id": 1, "credit_card_enum": 0, "source_row_number": 1,
    }], columns=TRANSACTION_COLUMNS)
    imports_df = pd.DataFrame([{
        "import_id": 1, "provider_id": 0, "statement_period": "2026-09",
        "raw_file": "cal/2026/09.xlsx", "imported_at": "2026-09-10T00:00:00",
        "status": "valid", "error_message": pd.NA, "superseded_by": pd.NA, "deleted_at": pd.NA,
    }], columns=IMPORT_COLUMNS)
    storage.save(transactions_df, imports_df, seeded_db)

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()

    at.text_input(key="txn_search_1").set_value("Auckland")
    at.run()
    at.multiselect(key="txn_matches_1").set_value([1])
    at.run()
    at.button(key="link_btn_1").click().run()

    assert not at.exception
    links = routes.load_transaction_links(seeded_db)
    assert len(links) == 1
    assert links[0].component_id == 1 and links[0].transaction_id == 1

    # Linked 500 + manual_price (still 0) = 500 booked; Food's estimate
    # doesn't count toward booked.
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Booked / paid total"] == "500 NIS"
