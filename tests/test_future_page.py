import dataclasses
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import routes, trajectories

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
        routes.Route(route_id=1, name="Tasmania to NZ", notes="First cut", num_travelers=2, travel_style=""),
    ], empty_db)
    return empty_db


@pytest.fixture
def seeded_db(empty_db):
    routes.save_routes([
        routes.Route(route_id=1, name="Tasmania to NZ", notes="First cut", num_travelers=2, travel_style=""),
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


def _scenario_label_field(at, scenario_id=1):
    """The Label field's key is suffixed with a generation number that bumps whenever the label is changed programmatically (see _scenario_label_key), so it can't be looked up by a fixed key."""

    return next(ti for ti in at.text_input if ti.key.startswith(f"scn_label_{scenario_id}_"))


def _new_component_name_field(at, scenario_id=1):
    """The "New component name" field's key is suffixed with a generation number that bumps every time a component is added (see new_comp_gen_key), so it can't be looked up by a fixed key."""

    return next(ti for ti in at.text_input if ti.key.startswith(f"new_comp_name_{scenario_id}_"))


def _new_component_price_field(at, scenario_id=1):
    return next(ti for ti in at.text_input if ti.key.startswith(f"new_comp_price_{scenario_id}_"))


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
    assert not any(ti.key and ti.key.startswith("scn_label_1_") for ti in at.text_input)
    assert any(b.key == "node_edit_1" for b in at.button)
    assert any("Cost components" in w.value for w in at.markdown)


def test_scenario_type_uses_destination_label():
    assert routes.SCENARIO_TYPES["daily_travel"] == "Destination"


def test_pencil_button_opens_edit_mode(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert _scenario_label_field(at).value == "Explore North Island"
    assert any(cb.key == "comp_notbooked_1" for cb in at.checkbox)
    assert any(b.key == "node_edit_cancel_1" for b in at.button)
    assert any(b.key == "scn_save_1" for b in at.button)


def test_places_field_is_labeled_notes_optional(two_scenario_db):
    # Notes stays on Flight (and Ferry) — only Destination and Other drop it.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at, scenario_id=2)

    assert not at.exception
    assert at.text_input(key="scn_places_2").label == "notes (optional)"


def test_destination_and_other_have_no_notes_field(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)  # scenario 1 is type daily_travel

    assert not at.exception
    assert not any(ti.key == "scn_places_1" for ti in at.text_input)


def test_destination_label_field_is_renamed_destination_name(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)  # scenario 1 is type daily_travel

    assert not at.exception
    assert _scenario_label_field(at).label == "Destination name"


def test_other_label_field_is_renamed_name(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("other").run()

    assert not at.exception
    assert _scenario_label_field(at, scenario_id=new_scenario.scenario_id).label == "name"
    assert not any(ti.key == f"scn_places_{new_scenario.scenario_id}" for ti in at.text_input)


def test_unchecking_price_unknown_opens_the_price_field_without_a_separate_edit_click(seeded_db):
    # For a Destination (or any multi-component) scenario, booking a
    # component should be as direct as it already is for Flight/Other:
    # unchecking "Price unknown" alone is enough to reveal that
    # component's manual Price field, right there in its own live card,
    # with no extra "✎ Edit" click and no need to visit the form below.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    assert not any(ti.key == "comp_price_1" for ti in at.text_input)

    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()

    assert not at.exception
    assert any(ti.key == "comp_price_1" for ti in at.text_input)


def test_component_price_saves_with_its_own_button_not_the_scenarios(seeded_db):
    # A component's price is its own immediate action (like linking a
    # transaction), with its own "Save price" button — separate from the
    # scenario's Save button below, which only ever commits Label/dates/
    # notes. Name is no longer an editable field anywhere.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert not any(ti.key == "comp_name_1" for ti in at.text_input)
    assert any(b.key == "scn_save_1" for b in at.button)

    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()

    assert any(b.key == "comp_price_save_1" for b in at.button)


def test_scenario_label_can_be_renamed(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _scenario_label_field(at).set_value("Explore Both Islands")
    at.button(key="scn_save_1").click().run()

    assert not at.exception
    updated = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id == 1)
    assert updated.label == "Explore Both Islands"


def test_cancel_exits_edit_mode_without_saving(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _scenario_label_field(at).set_value("Something else entirely")

    cancel_btn = next(b for b in at.button if b.key == "node_edit_cancel_1")
    cancel_btn.click().run()

    assert not at.exception
    assert not any(ti.key and ti.key.startswith("scn_label_1_") for ti in at.text_input)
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
    at.button(key="comp_price_save_1").click().run()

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
    at.button(key="comp_price_save_1").click().run()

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
    at.button(key="comp_price_save_1").click().run()

    assert not at.exception
    accommodation = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == 1)
    food = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == 2)
    assert accommodation.cost_source == "fixed"
    assert food.cost_source == "estimate"

    # 200 (fixed accommodation); Food's estimate doesn't count toward booked.
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Booked / paid total"] == "200 NIS"


def test_add_component_form_asks_for_name_and_optional_price(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert _new_component_name_field(at) is not None
    assert _new_component_price_field(at) is not None
    assert not any(sb.key == "new_comp_unit_1" for sb in at.selectbox)
    assert not any(ti.key == "new_comp_source_1" for ti in at.text_input)
    assert not any("budget / comfort / luxury, per unit" in c.value for c in at.caption)


def test_adding_a_component_with_a_price_makes_it_booked_immediately(seeded_db):
    # No more two-step "add, then uncheck price unknown, then type a price."
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _new_component_name_field(at).set_value("Flight")
    _new_component_price_field(at).set_value("640")

    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    new_component = next(c for c in routes.load_cost_components(seeded_db) if c.name == "Flight")
    assert new_component.cost_source == "fixed"
    assert new_component.manual_price == 640.0


def test_adding_a_component_clears_both_name_and_price_fields(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _new_component_name_field(at).set_value("Flight")
    _new_component_price_field(at).set_value("640")

    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    # A fresh key (see new_comp_gen_key) rather than the same one just
    # blanked out — belt-and-suspenders against the field showing stale
    # text even when the backend value did clear.
    assert _new_component_name_field(at).key != "new_comp_name_1_0"
    assert _new_component_name_field(at).value == ""
    assert _new_component_price_field(at).value == ""


def test_adding_a_component_without_a_price_leaves_it_price_unknown(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _new_component_name_field(at).set_value("Snorkeling gear")

    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    new_component = next(c for c in routes.load_cost_components(seeded_db) if c.name == "Snorkeling gear")
    assert new_component.cost_source == "estimate"


def test_adding_a_component_rejects_a_non_numeric_price(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _new_component_name_field(at).set_value("Flight")
    _new_component_price_field(at).set_value("not a number")

    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    assert any("must be a number" in e.value for e in at.error)
    assert not any(c.name == "Flight" for c in routes.load_cost_components(seeded_db))


def test_component_name_is_not_separately_editable(seeded_db):
    # A component's name is shown (live, on its own card) but never
    # editable from this screen — no Name field, no toggle to rename it.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert not any(ti.key == "comp_name_1" for ti in at.text_input)
    assert not any(b.key == "comp_edit_toggle_1" for b in at.button)
    assert any("Accommodation" in w.value for w in at.markdown)


def test_no_redundant_component_recap_below_the_live_cards(seeded_db):
    # "Component names & prices" used to duplicate what each live
    # component card already shows (name, price) — dropped entirely to
    # keep the edit view compact.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)

    assert not at.exception
    assert not any("Component names & prices" in w.value for w in at.markdown)


def test_component_can_be_added_and_removed(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _new_component_name_field(at).set_value("Activities")

    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    components = routes.load_cost_components(seeded_db)
    new_component = next(c for c in components if c.name == "Activities")
    assert new_component.cost_source == "estimate"

    # Adding a component saves it and stays in edit mode (no need to
    # re-click the pencil), so its delete button is already reachable.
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
    # "Price unknown" starts unchecked, not checked — a fresh scenario's
    # starter component opens straight to its Price field.
    assert new_components[0].cost_source == "fixed"


def test_switching_type_swaps_the_untouched_starter_component(seeded_db):
    # A fresh scenario starts as Destination with an "Accommodation"
    # starter — switching it to Flight before touching that component
    # should swap it for Flight's own starter ("Fare") instead of leaving
    # a stale accommodation line on what's now a flight.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    starter = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)
    assert starter.name == "Accommodation"

    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()

    assert not at.exception
    updated = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)
    assert updated.component_id == starter.component_id
    assert updated.name == "Fare"


def test_switching_type_leaves_a_customized_component_alone(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    starter = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)

    # The user has already made this component their own — a rename
    # (this also works if they'd priced it, or added a second component).
    routes.save_cost_components(
        [dataclasses.replace(starter, name="My custom name") if c.component_id == starter.component_id else c
         for c in routes.load_cost_components(seeded_db)],
        seeded_db,
    )

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    _enter_edit_mode(at, scenario_id=new_scenario.scenario_id)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()

    assert not at.exception
    updated = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)
    assert updated.name == "My custom name"


def test_switching_to_flight_defaults_the_untouched_label_to_fly_to(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    assert new_scenario.label == "New scenario"

    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()

    assert not at.exception
    updated = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id == new_scenario.scenario_id)
    assert updated.label == "fly to "


def test_switching_to_flight_leaves_a_customized_label_alone(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)  # scenario 1 already has its own label, "Explore North Island"
    at.selectbox(key="scn_type_1").select("flight").run()

    assert not at.exception
    updated = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id == 1)
    assert updated.label == "Explore North Island"


def test_flight_scenario_shows_a_simplified_price_field_not_the_component_list(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()

    assert not at.exception
    fare = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)
    assert fare.name == "Fare"

    # The checkbox is there, unchecked by default (so the Price field is
    # already open), but none of the generic per-component UI is: no
    # Name field for the fare, no "Component names & prices" heading, no
    # Add-a-component form.
    assert at.checkbox(key=f"comp_notbooked_{fare.component_id}").value is False
    assert not any(ti.key == f"comp_name_{fare.component_id}" for ti in at.text_input)
    assert not any(ti.key and ti.key.startswith("new_comp_name_") for ti in at.text_input)
    assert not any("Component names & prices" in w.value for w in at.markdown)


def test_flight_scenario_labels_start_date_departure_and_hides_end_date(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()

    assert not at.exception
    date_input = at.date_input(key=f"scn_date_{new_scenario.scenario_id}")
    assert date_input.label == "Departure date"
    assert not any(di.key == f"scn_enddate_{new_scenario.scenario_id}" for di in at.date_input)


def test_flight_scenario_price_field_shown_by_default(seeded_db):
    # "Price unknown" starts unchecked, so the Price field is already
    # open without any extra click.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()
    fare = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)

    assert not at.exception
    assert fare.cost_source == "fixed"
    assert any(ti.key == f"comp_price_{fare.component_id}" for ti in at.text_input)


def test_flight_scenario_checking_price_unknown_hides_the_price_field(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()
    fare = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)

    at.checkbox(key=f"comp_notbooked_{fare.component_id}").set_value(True)
    at.run()

    assert not at.exception
    assert not any(ti.key == f"comp_price_{fare.component_id}" for ti in at.text_input)


def test_flight_scenario_price_saves_correctly(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()
    fare = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)

    at.checkbox(key=f"comp_notbooked_{fare.component_id}").set_value(False)
    at.run()
    at.text_input(key=f"comp_price_{fare.component_id}").set_value("530")
    at.button(key=f"scn_save_{new_scenario.scenario_id}").click().run()

    assert not at.exception
    updated = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == fare.component_id)
    assert updated.cost_source == "fixed"
    assert updated.manual_price == 530.0


def test_flight_scenario_with_multiple_components_falls_back_to_the_list(seeded_db):
    # Rather than hiding data the user already entered under some other
    # type, the simplified single-price UI only kicks in when there's
    # nothing more than the one fare to show.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)

    all_components = routes.load_cost_components(seeded_db)
    extra = routes.CostComponent(
        component_id=max(c.component_id for c in all_components) + 1, scenario_id=new_scenario.scenario_id,
        name="Extra bag", cost_source="estimate", manual_price=0.0,
        budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=None,
    )
    routes.save_cost_components(all_components + [extra], seeded_db)

    at = AppTest.from_file(str(APP_PATH))
    at.run()
    _enter_edit_mode(at, scenario_id=new_scenario.scenario_id)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()

    assert not at.exception
    assert any("Cost components" in w.value for w in at.markdown)
    assert any(ti.key and ti.key.startswith("new_comp_name_") for ti in at.text_input)


def test_other_scenario_shows_a_simplified_price_field_with_a_cost_component(seeded_db):
    # "Other" shares Flight's simple-price UI (see
    # routes.TYPES_WITH_SIMPLE_PRICE_UI), just with a generic "Cost"
    # component instead of "Fare".
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("other").run()

    assert not at.exception
    cost = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)
    assert cost.name == "Cost"
    assert cost.cost_source == "fixed"
    assert any(ti.key == f"comp_price_{cost.component_id}" for ti in at.text_input)
    assert not any(ti.key == f"comp_name_{cost.component_id}" for ti in at.text_input)
    assert not any("Component names & prices" in w.value for w in at.markdown)


def test_other_scenario_labels_start_date_plainly_and_hides_end_date(seeded_db):
    # Unlike Flight, "Other" isn't a departure — the date field keeps its
    # plain "Start date" label — but it still hides End date, same as
    # Flight, since it's a single-day scenario too.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("other").run()

    assert not at.exception
    date_input = at.date_input(key=f"scn_date_{new_scenario.scenario_id}")
    assert date_input.label == "Start date"
    assert not any(di.key == f"scn_enddate_{new_scenario.scenario_id}" for di in at.date_input)


def test_other_scenario_price_saves_correctly(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("other").run()
    cost = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)

    at.checkbox(key=f"comp_notbooked_{cost.component_id}").set_value(False)
    at.run()
    at.text_input(key=f"comp_price_{cost.component_id}").set_value("120")
    at.button(key=f"scn_save_{new_scenario.scenario_id}").click().run()

    assert not at.exception
    updated = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == cost.component_id)
    assert updated.cost_source == "fixed"
    assert updated.manual_price == 120.0


def test_ferry_scenario_shows_a_simplified_price_field_not_the_component_list(seeded_db):
    # Ferry now shares Flight/Other's simple-price UI: one "Fare"
    # component, no "Cost components" list, no "Add a component" form.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("ferry").run()

    assert not at.exception
    fare = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)
    assert fare.name == "Fare"
    assert fare.cost_source == "fixed"
    assert any(ti.key == f"comp_price_{fare.component_id}" for ti in at.text_input)
    assert not any(ti.key == f"comp_name_{fare.component_id}" for ti in at.text_input)
    assert not any(ti.key and ti.key.startswith("new_comp_name_") for ti in at.text_input)
    assert not any("Component names & prices" in w.value for w in at.markdown)


def test_ferry_scenario_hides_end_date(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("ferry").run()

    assert not at.exception
    date_input = at.date_input(key=f"scn_date_{new_scenario.scenario_id}")
    assert date_input.label == "Start date"
    assert not any(di.key == f"scn_enddate_{new_scenario.scenario_id}" for di in at.date_input)


def test_ferry_scenario_price_saves_correctly(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("ferry").run()
    fare = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)

    at.text_input(key=f"comp_price_{fare.component_id}").set_value("85")
    at.button(key=f"scn_save_{new_scenario.scenario_id}").click().run()

    assert not at.exception
    updated = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == fare.component_id)
    assert updated.cost_source == "fixed"
    assert updated.manual_price == 85.0


def test_estimate_prompt_persists_travel_style_and_marks_unpriced_components(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_area(key="route_travel_style_1").set_value("Budget backpacking, mostly home-cooked food")
    at.button(key="estimate_prompt_generate_1").click().run()

    assert not at.exception
    updated_route = next(r for r in routes.load_routes(seeded_db) if r.route_id == 1)
    assert updated_route.travel_style == "Budget backpacking, mostly home-cooked food"

    prompt_text = at.code[0].value
    assert "Explore North Island" in prompt_text
    assert "Accommodation: NOT YET PRICED" in prompt_text
    assert "Food: NOT YET PRICED" in prompt_text
    assert "I need a full trajectory of the cost for this trip. Here is my plan: Budget backpacking, mostly home-cooked food" in prompt_text


def test_estimate_prompt_regenerates_on_every_click_not_just_the_first(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_area(key="route_travel_style_1").set_value("First plan")
    at.button(key="estimate_prompt_generate_1").click().run()

    assert not at.exception
    assert "First plan" in at.code[0].value

    at.text_area(key="route_travel_style_1").set_value("Second, different plan")
    at.button(key="estimate_prompt_generate_1").click().run()

    assert not at.exception
    assert "Second, different plan" in at.code[0].value
    assert "First plan" not in at.code[0].value
    assert routes.load_routes(seeded_db)[0].travel_style == "Second, different plan"


def _trajectory_payload(scenario_id=1, location="Explore North Island", location_cost=1000.0, cumulative_spend=1000.0):
    point = {
        "scenario_id": scenario_id, "date": "2026-09-10", "location": location,
        "location_cost": location_cost, "cumulative_spend": cumulative_spend,
        "est_daily_food_cost": 50.0, "est_daily_accommodation_cost": 100.0,
        "est_entire_location_attraction_cost": 200.0,
        "est_entire_location_transportation_cost": 150.0,
        "est_entire_location_shopping_cost": 80.0,
    }
    return {"basic": [point], "comfort": [point], "luxury": [point]}


def test_live_graph_shows_empty_state_before_any_trajectory_loaded(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("paste the JSON reply back in" in info.value for info in at.info)
    assert trajectories.load_trajectory_points(seeded_db) == []


def test_pasting_valid_trajectory_json_loads_points_and_updates_the_graph(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_area(key="trajectory_paste_1").set_value(json.dumps(_trajectory_payload()))
    at.button(key="trajectory_load_1").click().run()

    assert not at.exception
    points = trajectories.load_trajectory_points(seeded_db)
    assert len(points) == 3  # one per tier
    assert {p.tier for p in points} == {"basic", "comfort", "luxury"}
    assert all(p.scenario_id == 1 for p in points)
    # The empty-state pointer is gone now that a trajectory is loaded.
    assert not any("paste the JSON reply back in" in info.value for info in at.info)
    assert at.radio(key="live_graph_view_1").options == ["Total cumulative spending", "Known vs. predicted"]


def test_pasting_invalid_json_shows_error_and_persists_nothing(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.text_area(key="trajectory_paste_1").set_value("not valid json")
    at.button(key="trajectory_load_1").click().run()

    assert not at.exception
    assert len(at.error) == 1
    assert trajectories.load_trajectory_points(seeded_db) == []


def test_known_vs_predicted_view_offers_a_tier_selector_once_loaded(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()
    at.text_area(key="trajectory_paste_1").set_value(json.dumps(_trajectory_payload()))
    at.button(key="trajectory_load_1").click().run()

    at.radio(key="live_graph_view_1").set_value("Known vs. predicted").run()

    assert not at.exception
    assert at.selectbox(key="live_graph_tier_1").options == [t.capitalize() for t in trajectories.TIERS]


def test_new_scenario_opens_expanded_in_edit_mode_immediately(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()

    assert not at.exception
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    assert any(ti.key and ti.key.startswith(f"scn_label_{new_scenario.scenario_id}_") for ti in at.text_input)


def test_new_scenario_start_date_defaults_to_previous_nodes_end_date(seeded_db):
    # Scenario 1 starts 2026-09-10 with a 10-day duration, so it ends
    # 2026-09-20 — the new scenario inserted right after it should start there.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    at.button(key="add_scenario_btn_1_1_0").click().run()

    assert not at.exception
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    assert new_scenario.start_date == date(2026, 9, 20)


def test_adding_a_component_stays_in_edit_mode(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    _new_component_name_field(at).set_value("Insurance")
    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    assert any(c.name == "Insurance" for c in routes.load_cost_components(seeded_db))
    # Stays open in edit mode — adding a component is a reason to keep
    # editing, not a reason to close the node.
    assert any(ti.key and ti.key.startswith("scn_label_1_") for ti in at.text_input)
    assert any(b.key == "scn_save_1" for b in at.button)
    # The just-added component's own name field is cleared, ready for
    # the next one.
    assert _new_component_name_field(at).value == ""


def test_adding_a_component_does_not_touch_another_components_unsaved_price(seeded_db):
    # Each component's price now saves itself immediately via its own
    # "Save price" button (see _render_component_controls) — typing into
    # one but never clicking that button, then adding a new component
    # elsewhere (its own separate form), leaves the untouched one
    # exactly as it was before.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at)
    at.checkbox(key="comp_notbooked_1").set_value(False)
    at.run()
    at.text_input(key="comp_price_1").set_value("450")
    _new_component_name_field(at).set_value("Insurance")

    submit = next(b for b in at.button if b.label == "Add component")
    submit.click().run()

    assert not at.exception
    assert any(c.name == "Insurance" for c in routes.load_cost_components(seeded_db))
    accommodation = next(c for c in routes.load_cost_components(seeded_db) if c.component_id == 1)
    assert accommodation.manual_price == 0.0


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


def test_editing_scenario_has_nothing_flanking_it_in_the_grid(two_scenario_db):
    # Once scenario 1 is being edited, it's pulled out of the fence-post
    # grid entirely (into its own centered section) — so the grid's only
    # remaining "+" tiles are the ones framing scenario 2 alone, with no
    # "+" (or node) left over where scenario 1 used to sit between them.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at, scenario_id=1)

    assert not at.exception
    plus_keys = {b.key for b in at.button if b.key and b.key.startswith("add_scenario_btn_1_")}
    assert plus_keys == {"add_scenario_btn_1_0_2", "add_scenario_btn_1_2_0"}
    # Scenario 1's own edit form is still rendered (just not in the grid).
    assert any(b.key == "node_edit_cancel_1" for b in at.button)


def test_editing_a_scenario_in_a_later_row_expands_it_in_place(seeded_db):
    # Editing scenario 4 (the first node of the *second* fence-post row,
    # out of 9) must not send it floating up above scenario 1-3's row —
    # that row renders untouched above it, the dedicated section comes
    # next, and only scenarios 5-9 reflow into fresh rows below.
    scenarios = routes.load_scenarios(seeded_db)
    for i in range(2, 10):
        scenarios.append(routes.Scenario(
            scenario_id=i, route_id=1, order_index=float(i), type="flight", label=f"Leg {i}",
            start_date=date(2026, 9, 9 + i), duration_days=None, places=None,
        ))
    routes.save_scenarios(scenarios, seeded_db)

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at, scenario_id=4)

    assert not at.exception
    # Row 1 (scenarios 1-3) is untouched: its own leading "+" and the
    # chain connecting 1->2->3 are all still there, same as if nothing
    # were being edited.
    plus_keys = {b.key for b in at.button if b.key and b.key.startswith("add_scenario_btn_1_")}
    assert {"add_scenario_btn_1_0_1", "add_scenario_btn_1_1_2", "add_scenario_btn_1_2_3"} <= plus_keys
    # The gap scenario 4 left behind connects 3 directly to 5, and 5
    # onward reflows into fresh rows (5,6,7 / 8,9).
    assert {"add_scenario_btn_1_3_5", "add_scenario_btn_1_5_6", "add_scenario_btn_1_6_7", "add_scenario_btn_1_8_9"} <= plus_keys

    # Render order (not just presence): scenarios 1-3 appear before
    # scenario 4's own Cancel button, which appears before scenario 5.
    button_keys = [b.key for b in at.button]
    pos_3 = button_keys.index("node_delete_3")
    pos_4_cancel = button_keys.index("node_edit_cancel_4")
    pos_5 = button_keys.index("node_delete_5")
    assert pos_3 < pos_4_cancel < pos_5


def test_editing_scenario_shrinks_back_and_grid_is_restored_on_cancel(two_scenario_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at, scenario_id=1)
    at.button(key="node_edit_cancel_1").click().run()

    assert not at.exception
    plus_keys = {b.key for b in at.button if b.key and b.key.startswith("add_scenario_btn_1_")}
    assert plus_keys == {"add_scenario_btn_1_0_1", "add_scenario_btn_1_1_2", "add_scenario_btn_1_2_0"}


def test_opening_a_second_edit_closes_the_first(two_scenario_db):
    # Only one scenario is ever meant to be centered in edit mode at a
    # time — clicking ✎ Edit on scenario 2 while scenario 1 is still open
    # should switch the centered slot to scenario 2, not open both.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at, scenario_id=1)
    at.button(key="node_edit_2").click().run()

    assert not at.exception
    assert not any(b.key == "node_edit_cancel_1" for b in at.button)
    assert any(b.key == "node_edit_cancel_2" for b in at.button)
    # Scenario 2 is now the centered one; scenario 1 sits alone in the
    # grid (not flanked by scenario 2, which moved out of it).
    plus_keys = {b.key for b in at.button if b.key and b.key.startswith("add_scenario_btn_1_")}
    assert plus_keys == {"add_scenario_btn_1_0_1", "add_scenario_btn_1_1_0"}


def test_opening_a_second_edit_discards_the_first_ones_unsaved_text(two_scenario_db):
    # Typing into scenario 1's Label, then switching to scenario 2
    # without saving or cancelling, discards that typed text — reopening
    # scenario 1 later shows its real saved label, not the abandoned one.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    _enter_edit_mode(at, scenario_id=1)
    _scenario_label_field(at, scenario_id=1).set_value("Abandoned edit")
    at.button(key="node_edit_2").click().run()
    at.button(key="node_edit_cancel_2").click().run()
    _enter_edit_mode(at, scenario_id=1)

    assert not at.exception
    assert _scenario_label_field(at, scenario_id=1).value == "Explore North Island"


def test_card_total_cost_is_shown_in_green_near_the_delete_button(seeded_db):
    # Both components are still estimates (nothing booked yet), so the
    # card's booked total is 0.
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("#47743E" in w.value and "0 NIS" in w.value for w in at.markdown)


def test_long_node_label_is_truncated_with_full_label_as_tooltip(seeded_db):
    long_label = "Chiang Mai to Cairns and then some more"
    scenarios = routes.load_scenarios(seeded_db)
    routes.save_scenarios(
        [dataclasses.replace(s, label=long_label) if s.scenario_id == 1 else s for s in scenarios], seeded_db,
    )

    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    truncated = long_label[:17] + "..."
    assert any(truncated in w.value and f'title="{long_label}"' in w.value for w in at.markdown)
    assert not any(long_label in w.value and "title=" not in w.value for w in at.markdown)


def test_short_node_label_is_shown_in_full_without_a_tooltip(seeded_db):
    at = AppTest.from_file(str(APP_PATH))
    at.run()

    assert not at.exception
    assert any("Explore North Island" in w.value and "title=" not in w.value for w in at.markdown)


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

    # The live "Cost components" card already reflects the derived
    # total, and the Name/Price form below offers no Price field to type
    # a redundant, contradicting second number into.
    assert any("500.00 NIS" in c.value for c in at.caption)
    assert not any(ti.key == "comp_price_1" for ti in at.text_input)


def test_flight_price_field_hidden_once_a_transaction_is_linked(seeded_db):
    transactions_df = pd.DataFrame([{
        "project_id": 0, "phase_id": 0, "phase_confidence": 0.0, "transaction_id": 1,
        "date": datetime(2026, 9, 15), "original_amount": 300.0, "original_currency": "ILS",
        "charged_amount": 300.0, "charged_currency": "ILS", "business_name": "AirAsia",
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

    at.button(key="add_scenario_btn_1_1_0").click().run()
    new_scenario = next(s for s in routes.load_scenarios(seeded_db) if s.scenario_id != 1)
    at.selectbox(key=f"scn_type_{new_scenario.scenario_id}").select("flight").run()
    fare = next(c for c in routes.load_cost_components(seeded_db) if c.scenario_id == new_scenario.scenario_id)

    at.checkbox(key=f"comp_notbooked_{fare.component_id}").set_value(False)
    at.run()
    assert any(ti.key == f"comp_price_{fare.component_id}" for ti in at.text_input)

    at.text_input(key=f"txn_search_{fare.component_id}").set_value("AirAsia")
    at.run()
    at.multiselect(key=f"txn_matches_{fare.component_id}").set_value([1])
    at.run()
    at.button(key=f"link_btn_{fare.component_id}").click().run()

    assert not at.exception
    assert not any(ti.key == f"comp_price_{fare.component_id}" for ti in at.text_input)
