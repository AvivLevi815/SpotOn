import dataclasses
import html
import os
import sys
from datetime import date, timedelta
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import streamlit as st

from src.domain import routes
from src.pipelines import ingestAll

# Overridable via SPOTON_DB_DIR so tests can point this at an isolated
# tmp_path instead of the real local db/.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))

DANGER_RED = "#D64545"
MONEY_GREEN = "#2ecc71"

# Column-width ratios for the single fence-post row: +[node]+[node]+... —
# a "+" is always this much narrower than a node, so it reads as a thin
# extension rather than an equally-weighted tile of its own.
NODE_WIDTH = 3.0
PLUS_WIDTH = 0.8

# Scopes styling to specific node cards/buttons via Streamlit's key-based
# container CSS classes (st-key-<key>), the same technique already used
# by review_app.py's MONTH_PICKER_CSS.
#
# Node cards: a gentle theme-aware tint (var(--secondary-background-color),
# not a hardcoded color, so it still reads correctly in both light and
# dark themes) — it's a building block of the route, not a warning. A
# card whose key additionally contains "_justsaved" (set for exactly one
# rerun right after a successful save) gets a brief green flash
# confirming the change landed, then fades back.
#
# Delete ✕ buttons (nodes, cost components): small, plain, red — the one
# thing colored red anywhere here, since deleting is the actually
# destructive action. comp_delete_ is additionally pinned to its card's
# upper-right corner via position:absolute against that card's
# position:relative — the "X on a window" look — which is why comp_card_
# reserves top padding for it to sit above the fields instead of
# overlapping the first one.
#
# The "+" add-scenario tile: "_standalone_" is the big inviting tile used
# only when a route has no scenarios yet (nothing to attach to).
# "_sliver_" is the normal case — riding right alongside its neighboring
# node(s), bigger and brighter than a passive placeholder so it still
# reads as a real, inviting control, and glowing further on hover.
NODE_CARD_CSS = f"""
<style>
div[class*="st-key-node_card_"] {{
    background-color: var(--secondary-background-color);
    border-radius: 12px;
}}
div[class*="st-key-node_card_"][class*="_justsaved"] {{
    animation: future-node-saved-flash 1.2s ease;
}}
@keyframes future-node-saved-flash {{
    0% {{ background-color: #2ecc71; }}
    100% {{ background-color: var(--secondary-background-color); }}
}}
div[class*="st-key-node_delete_"] button,
div[class*="st-key-comp_delete_"] button {{
    color: {DANGER_RED};
    border-color: {DANGER_RED};
    padding: 0.05rem 0.45rem;
    font-size: 0.75rem;
    min-height: 1.6rem;
    line-height: 1.2;
}}
div[class*="st-key-node_delete_"] button:hover,
div[class*="st-key-comp_delete_"] button:hover {{
    background-color: {DANGER_RED};
    color: white;
    border-color: {DANGER_RED};
}}
div[class*="st-key-comp_card_"] {{
    position: relative;
    padding-top: 1.6rem;
}}
div[class*="st-key-comp_delete_"] {{
    position: absolute;
    top: 0.5rem;
    right: 0.6rem;
    z-index: 1;
}}
div[class*="st-key-add_scenario_tile_standalone_"] {{
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 4.5rem;
    border-radius: 12px;
    border-style: dashed !important;
    opacity: 0.55;
    transition: opacity 0.2s ease, box-shadow 0.2s ease;
}}
div[class*="st-key-add_scenario_tile_standalone_"]:hover {{
    opacity: 1;
    box-shadow: 0 0 12px var(--primary-color);
}}
div[class*="st-key-add_scenario_tile_standalone_"] button {{
    font-size: 1.6rem;
    line-height: 1;
    background: transparent;
    border: none;
}}
div[class*="st-key-add_scenario_tile_sliver_"] {{
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 3rem;
    height: 100%;
    border-radius: 10px;
    background-color: var(--secondary-background-color);
    opacity: 0.6;
    transition: opacity 0.2s ease, box-shadow 0.2s ease;
}}
div[class*="st-key-add_scenario_tile_sliver_"]:hover {{
    opacity: 1;
    box-shadow: 0 0 12px var(--primary-color);
}}
div[class*="st-key-add_scenario_tile_sliver_"] button {{
    font-size: 1.8rem;
    font-weight: 700;
    line-height: 1;
    background: transparent;
    border: none;
}}
</style>
"""


def _next_id(items: list, attr: str) -> int:
    return max((getattr(item, attr) for item in items), default=0) + 1


def _cost_label(cost: dict) -> str:
    """
    The booked/paid total only — what's actually known right now (linked
    real transactions plus manual prices on "fixed" components).
    Budget/comfort/luxury estimates aren't surfaced anywhere yet; they'll
    show once the estimator that fills them in is built.
    """

    return f"{cost['booked']:,.0f} NIS"


# A label longer than this gets truncated to TITLE_TRUNCATE_CHARS + "…" so
# every node's title takes the same amount of space regardless of how long
# its label is — the full label is still available as a native hover
# tooltip (see _render_node_title).
TITLE_MAX_CHARS = 20
TITLE_TRUNCATE_CHARS = 17


def _truncated_title(label: str) -> tuple[str, str | None]:
    """Returns (display_text, full_text) — full_text is only set (for a hover tooltip) when label was actually truncated."""

    if len(label) > TITLE_MAX_CHARS:
        return label[:TITLE_TRUNCATE_CHARS] + "...", label
    return label, None


def _short_date(value: date) -> str:
    """e.g. "Sep 5" — what a node shows instead of a bare position number."""

    return f"{value:%b} {value.day}"


def _short_date_range(start: date, end: date) -> str:
    """e.g. "Sep 6-13" (same month), or "Sep 28 – Oct 3" (spanning months)."""

    if start.month == end.month:
        return f"{start:%b} {start.day}-{end.day}"
    return f"{_short_date(start)} – {_short_date(end)}"


def _save_scenario(updated: routes.Scenario) -> None:
    all_scenarios = routes.load_scenarios(DB_DIR)
    new_list = [updated if s.scenario_id == updated.scenario_id else s for s in all_scenarios]
    routes.save_scenarios(new_list, DB_DIR)


def _save_component(updated: routes.CostComponent) -> None:
    all_components = routes.load_cost_components(DB_DIR)
    new_list = [updated if c.component_id == updated.component_id else c for c in all_components]
    routes.save_cost_components(new_list, DB_DIR)


def _save_components(updated: list[routes.CostComponent]) -> None:
    updated_by_id = {c.component_id: c for c in updated}
    all_components = routes.load_cost_components(DB_DIR)
    new_list = [updated_by_id.get(c.component_id, c) for c in all_components]
    routes.save_cost_components(new_list, DB_DIR)


def _delete_scenario(scenario_id: int) -> None:
    all_components = routes.load_cost_components(DB_DIR)
    removed_component_ids = {c.component_id for c in all_components if c.scenario_id == scenario_id}
    routes.save_cost_components([c for c in all_components if c.scenario_id != scenario_id], DB_DIR)
    routes.save_transaction_links(
        [l for l in routes.load_transaction_links(DB_DIR) if l.component_id not in removed_component_ids], DB_DIR,
    )
    routes.save_scenarios([s for s in routes.load_scenarios(DB_DIR) if s.scenario_id != scenario_id], DB_DIR)


def _delete_route(route_id: int) -> None:
    for scenario in [s for s in routes.load_scenarios(DB_DIR) if s.route_id == route_id]:
        _delete_scenario(scenario.scenario_id)
    routes.save_routes([r for r in routes.load_routes(DB_DIR) if r.route_id != route_id], DB_DIR)


def _render_add_route_form() -> None:
    st.subheader("Add a new route")
    with st.form("add_route_form", clear_on_submit=True):
        name = st.text_input("Route name", key="new_route_name")
        notes = st.text_area("Notes", key="new_route_notes")
        num_travelers = st.number_input("Number of travelers", min_value=1, value=1, step=1, key="new_route_travelers")
        submitted = st.form_submit_button("Add route", type="primary")

        if submitted and not name:
            st.error("Route name can't be empty.")
        elif submitted:
            routes_list = routes.load_routes(DB_DIR)
            new_route = routes.Route(
                route_id=_next_id(routes_list, "route_id"), name=name, notes=notes or "",
                num_travelers=int(num_travelers), travel_style="",
            )
            routes.save_routes(routes_list + [new_route], DB_DIR)
            # Selects the new route immediately on the rerun that follows,
            # instead of leaving whatever was previously selected. Can't
            # write straight to "future_route_selector" — that widget has
            # already been instantiated earlier in this same run (it's
            # rendered before this form) — so main() applies this pending
            # selection at the top of the next run, before the selectbox
            # is created again.
            st.session_state["future_pending_route_selection"] = new_route.route_id
            st.rerun()


def _render_edit_route_form(route: routes.Route) -> None:
    with st.expander("Edit route"):
        with st.form(f"edit_route_form_{route.route_id}"):
            name = st.text_input("Route name", value=route.name, key=f"edit_route_name_{route.route_id}")
            notes = st.text_area("Notes", value=route.notes, key=f"edit_route_notes_{route.route_id}")
            num_travelers = st.number_input(
                "Number of travelers", min_value=1, value=route.num_travelers, step=1,
                key=f"edit_route_travelers_{route.route_id}",
            )
            submitted = st.form_submit_button("Save", key=f"edit_route_save_{route.route_id}")

            if submitted and not name:
                st.error("Route name can't be empty.")
            elif submitted:
                updated = dataclasses.replace(route, name=name, notes=notes or "", num_travelers=int(num_travelers))
                all_routes = routes.load_routes(DB_DIR)
                new_list = [updated if r.route_id == route.route_id else r for r in all_routes]
                routes.save_routes(new_list, DB_DIR)
                st.rerun()

        if st.button("Delete route", key=f"delete_route_{route.route_id}"):
            _delete_route(route.route_id)
            if st.session_state.get("future_route_selector") == route.route_id:
                del st.session_state["future_route_selector"]
            st.rerun()


def _render_estimate_prompt_section(
    route: routes.Route, scenarios_list: list[routes.Scenario], components_all: list[routes.CostComponent],
    links_by_component: dict[int, list[int]], priceable_df,
) -> None:
    """
    A "Travel style" note (persisted on the route, like its own Notes
    field) plus a button that assembles a copy-pasteable prompt (see
    routes.build_estimate_prompt) grounding an LLM's cost estimate in this
    traveler's own real historical spending rather than generic
    travel-guide numbers. Computed and displayed in the same run as the
    click — deliberately no st.rerun() here, unlike most other Save
    buttons in this file: nothing else on the page reads route.travel_style,
    so there's nothing elsewhere that needs a fresh run to pick it up, and
    going through a rerun would mean the freshly generated prompt only
    ever appears via a session_state value written on the previous run,
    one extra round-trip a click doesn't need. Still stashed in
    session_state too, so it survives any later rerun triggered by
    something else on the page (same reasoning as the "just saved" flash
    flags elsewhere in this file) until it's regenerated or another route
    is selected.
    """

    with st.expander("Estimate future costs"):
        with st.form(f"estimate_prompt_form_{route.route_id}"):
            travel_style = st.text_area(
                "Travel style — how will this trip differ from past ones?",
                value=route.travel_style, key=f"route_travel_style_{route.route_id}",
                placeholder=(
                    'e.g. "We\'ll stay mostly in double rooms in guesthouses, eat 80% home-cooked food '
                    'from supermarkets, rent a car in Cairns for 2 weeks..."'
                ),
            )
            generate = st.form_submit_button(
                "Save & generate estimate prompt", key=f"estimate_prompt_generate_{route.route_id}", type="primary",
            )

        if generate:
            updated_route = dataclasses.replace(route, travel_style=travel_style)
            all_routes = routes.load_routes(DB_DIR)
            new_list = [updated_route if r.route_id == route.route_id else r for r in all_routes]
            routes.save_routes(new_list, DB_DIR)

            historical_df = routes.historical_spending_transactions(DB_DIR)
            prompt_text = routes.build_estimate_prompt(
                updated_route, scenarios_list, components_all, links_by_component, priceable_df, historical_df,
            )
            st.session_state[f"future_estimate_prompt_{route.route_id}"] = prompt_text

        prompt_text = st.session_state.get(f"future_estimate_prompt_{route.route_id}")
        if prompt_text:
            st.code(prompt_text, language=None)


def _scenario_label_key(scenario_id: int) -> str:
    """
    Suffixed with a generation number, same reasoning as new_comp_gen_key:
    the Label field can be changed programmatically (see
    _render_scenario_type_picker's "fly to " default) while it's already
    mounted on screen, and merely popping session_state for a text_input
    already showing on screen doesn't reliably make the new value appear
    — Streamlit's frontend can keep displaying the old text even though
    the backend value is correct. A fresh key forces a genuinely new
    widget instance, which reliably shows the new value.
    """

    gen = st.session_state.get(f"scn_label_gen_{scenario_id}", 0)
    return f"scn_label_{scenario_id}_{gen}"


def _render_scenario_type_picker(scenario: routes.Scenario, components: list[routes.CostComponent]) -> None:
    """Kept outside any form so switching it reruns immediately and the duration field's enabled/disabled state updates right away."""

    type_ = st.selectbox(
        "Type", options=list(routes.SCENARIO_TYPES.keys()), format_func=lambda t: routes.SCENARIO_TYPES[t],
        index=list(routes.SCENARIO_TYPES.keys()).index(scenario.type), key=f"scn_type_{scenario.scenario_id}",
    )
    if type_ != scenario.type:
        has_duration = type_ in routes.TYPES_WITH_DURATION
        new_duration = (scenario.duration_days or 1) if has_duration else None

        # A scenario that's never been given its own label yet (still the
        # generic "New scenario" from creation) gets a head start when
        # switching to Flight — "fly to " is ready for the destination to
        # be typed right after it, rather than sitting on a generic label.
        new_label = scenario.label
        if type_ == "flight" and scenario.label == DEFAULT_NEW_SCENARIO_LABEL:
            new_label = "fly to "

        _save_scenario(dataclasses.replace(scenario, type=type_, duration_days=new_duration, label=new_label))
        if new_label != scenario.label:
            # Bumps the generation (see _scenario_label_key) rather than
            # popping the plain key — the Label field is still mounted on
            # screen right now, and popping alone doesn't reliably make
            # a value change to an already-visible text_input show up.
            gen_key = f"scn_label_gen_{scenario.scenario_id}"
            st.session_state[gen_key] = st.session_state.get(gen_key, 0) + 1

        # If this scenario still has nothing but its own untouched
        # starter component (matching the old type's own first default,
        # never priced or renamed), swap it for the new type's first
        # default too — e.g. an unrenamed "Accommodation" left over from
        # switching a fresh scenario from Destination to Flight should
        # become "Fare", not linger as an accommodation line on a flight.
        # A component that's been renamed, priced, or joined by others is
        # left alone — this only ever touches the one nobody's used yet.
        old_defaults = routes.DEFAULT_COMPONENT_NAMES.get(scenario.type)
        new_defaults = routes.DEFAULT_COMPONENT_NAMES.get(type_)
        if (
            old_defaults and new_defaults and len(components) == 1
            and components[0].name == old_defaults[0]
            and components[0].cost_source == "estimate"
            and components[0].manual_price == 0.0
            and components[0].researched_date is None
        ):
            _save_component(dataclasses.replace(components[0], name=new_defaults[0]))
        elif type_ in routes.TYPES_WITH_SIMPLE_PRICE_UI and not components:
            # A simple-price scenario's price is always backed by exactly
            # one component (see _render_scenario_edit's simplified Price
            # field, which needs something to bind to) — create a blank
            # one if switching here left none at all, e.g. the starter had
            # already been deleted before switching types.
            all_components = routes.load_cost_components(DB_DIR)
            component = routes.CostComponent(
                component_id=_next_id(all_components, "component_id"), scenario_id=scenario.scenario_id,
                name=routes.DEFAULT_COMPONENT_NAMES[type_][0], cost_source="estimate", manual_price=0.0,
                budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=None,
            )
            routes.save_cost_components(all_components + [component], DB_DIR)

        st.session_state.pop(f"scn_enddate_{scenario.scenario_id}", None)
        st.rerun()


def _clear_scenario_edit_widget_state(scenario_id: int, components: list[routes.CostComponent] = ()) -> None:
    """Drops this scenario's edit-view widget state (its own fields, plus each component's live Name/Price and whether it's toggled into editing) so re-entering edit mode later starts fresh from the saved data, not whatever was typed (and discarded, or already committed) last time — see docs/decisions/2026-08-19."""

    st.session_state.pop(_scenario_label_key(scenario_id), None)
    for key in (f"scn_date_{scenario_id}", f"scn_enddate_{scenario_id}", f"scn_places_{scenario_id}"):
        st.session_state.pop(key, None)
    # Bumps the generation rather than popping a fixed key — see
    # new_comp_gen_key in _render_scenario_edit for why that's the
    # reliable way to guarantee this field shows blank next time.
    st.session_state[f"new_comp_gen_{scenario_id}"] = st.session_state.get(f"new_comp_gen_{scenario_id}", 0) + 1
    for component in components:
        st.session_state.pop(f"comp_name_{component.component_id}", None)
        st.session_state.pop(f"comp_price_{component.component_id}", None)
        st.session_state.pop(f"comp_name_editing_{component.component_id}", None)


def _render_component_transaction_linker(component: routes.CostComponent, linked_ids: list[int], priceable_df, links_all: list[routes.TransactionLink]) -> None:
    st.markdown("**Linked transactions**")

    linked_df = priceable_df[priceable_df["transaction_id"].isin(linked_ids)]
    if linked_df.empty:
        st.caption("No transactions linked yet.")
    else:
        # A single description line + its own button, rather than several
        # side-by-side columns, since this lives inside a component's
        # already-narrow mini-card.
        for _, row in linked_df.iterrows():
            st.write(f"{row['date'].date().isoformat()} — {row['business_name']} — {row['charged_amount']:.2f} {row['charged_currency']}")
            if st.button("Unlink", key=f"unlink_{component.component_id}_{int(row['transaction_id'])}"):
                new_links = [
                    l for l in links_all
                    if not (l.component_id == component.component_id and l.transaction_id == int(row["transaction_id"]))
                ]
                routes.save_transaction_links(new_links, DB_DIR)
                st.rerun()

    query = st.text_input(
        "Search transactions (id, date, name, or amount)", key=f"txn_search_{component.component_id}",
    )
    if not query:
        return

    q = query.strip().lower()

    def _matches(row) -> bool:
        haystack = " ".join([
            str(int(row["transaction_id"])), row["date"].date().isoformat(),
            str(row["business_name"]), f"{row['charged_amount']:.2f}",
        ]).lower()
        return q in haystack

    results = priceable_df[priceable_df.apply(_matches, axis=1)]
    results = results[~results["transaction_id"].isin(linked_ids)].head(20)

    if results.empty:
        st.caption("No matching transactions.")
        return

    option_ids = results["transaction_id"].astype(int).tolist()

    def _format_option(transaction_id: int) -> str:
        row = results[results["transaction_id"] == transaction_id].iloc[0]
        return f"{row['date'].date().isoformat()} — {row['business_name']} — {row['charged_amount']:.2f} {row['charged_currency']}"

    selected = st.multiselect(
        "Matches", options=option_ids, format_func=_format_option, key=f"txn_matches_{component.component_id}",
    )

    if selected and st.button("Link selected", key=f"link_btn_{component.component_id}"):
        all_links = routes.load_transaction_links(DB_DIR)
        next_link_id = _next_id(all_links, "link_id")
        new_links = list(all_links)
        for transaction_id in selected:
            new_links.append(routes.TransactionLink(
                link_id=next_link_id, component_id=component.component_id, transaction_id=transaction_id,
            ))
            next_link_id += 1
        routes.save_transaction_links(new_links, DB_DIR)
        st.rerun()


def _component_not_booked(component: routes.CostComponent) -> bool:
    """A component's current "Price unknown" state — read from session_state (live-updated by its checkbox in _render_component_controls) so callers agree with what's on screen, without needing that checkbox to have been rendered yet this run."""

    return st.session_state.get(f"comp_notbooked_{component.component_id}", component.cost_source == "estimate")


def _render_component_controls(component: routes.CostComponent, linked_ids: list[int], priceable_df, links_all: list[routes.TransactionLink]) -> bool:
    """
    The parts of a component's card that need to react instantly: ✕
    delete, the transaction linker, and the "Price unknown" checkbox —
    toggling it must immediately reveal/hide the Price field in the form
    below (see _render_scenario_edit), and nothing inside an st.form()
    reruns until submit, so none of this can live there. Name and Price
    themselves are edited in that shared form instead, so every field —
    this component's and every other one's, plus the scenario's own —
    commits together, atomically, the moment Save is clicked: a plain
    text_input outside a form only sends its latest value to the backend
    on blur, so clicking Save right after typing, without first clicking
    or tabbing elsewhere, could submit a stale (pre-edit) value — which
    is exactly what was silently dropping component edits before this
    was split into a form. Returns the component's current not_booked
    state, for the form to decide whether to show its Price field.
    """

    with st.container(key=f"comp_card_{component.component_id}", border=True):
        if st.button("✕", key=f"comp_delete_{component.component_id}", help="Remove this component"):
            all_components = routes.load_cost_components(DB_DIR)
            routes.save_cost_components([c for c in all_components if c.component_id != component.component_id], DB_DIR)
            all_links = routes.load_transaction_links(DB_DIR)
            routes.save_transaction_links([l for l in all_links if l.component_id != component.component_id], DB_DIR)
            st.rerun()

        st.markdown(f"**{component.name}**")

        notbooked_key = f"comp_notbooked_{component.component_id}"
        not_booked = _component_not_booked(component)

        if not not_booked:
            _render_component_transaction_linker(component, linked_ids, priceable_df, links_all)
            if not linked_ids:
                st.caption("Or type a price above, in **Component names & prices**.")

        new_not_booked = st.checkbox("Price unknown", value=not_booked, key=notbooked_key)
        new_cost_source = "estimate" if new_not_booked else "fixed"
        if new_cost_source != component.cost_source:
            _save_component(dataclasses.replace(component, cost_source=new_cost_source))
            if new_cost_source == "fixed":
                # Booking it is exactly the moment a manual price becomes
                # enterable (see _render_scenario_edit) — jump straight
                # into that component's editable Name/Price row instead
                # of leaving the user to separately find and click its
                # own ✎ Edit button after scrolling back up.
                st.session_state[f"comp_name_editing_{component.component_id}"] = True
            st.rerun()

        if not_booked:
            if component.researched_date:
                st.caption(f"Estimated {component.budget_cost:,.0f} / {component.comfort_cost:,.0f} / {component.luxury_cost:,.0f} NIS (as of {component.researched_date.isoformat()})")
            else:
                st.caption("To be estimated by Claude.")
        else:
            transactions_total, _ = routes.linked_transactions_total_nis(linked_ids, priceable_df)
            st.caption(f"Linked: {transactions_total:,.2f} NIS + Price: {component.manual_price:,.2f} NIS = **{transactions_total + component.manual_price:,.2f} NIS**")

    return not_booked


def _render_simple_price_live_controls(component: routes.CostComponent, linked_ids: list[int], priceable_df, links_all: list[routes.TransactionLink]) -> bool:
    """
    A simple-price scenario (see routes.TYPES_WITH_SIMPLE_PRICE_UI, e.g.
    Flight or Other) is always backed by exactly one cost component (see
    _render_scenario_type_picker), but none of the generic per-component
    UI applies to it — no Name field, no delete button (there's exactly
    one component, not an optional list), no "Cost components" heading.
    Only the "Price unknown" checkbox and the transaction linker need to
    react live, same reasoning as _render_component_controls; the price
    field itself lives in the form below, right under Label. Returns the
    current not_booked state for the form to use.
    """

    not_booked = _component_not_booked(component)

    if not not_booked:
        _render_component_transaction_linker(component, linked_ids, priceable_df, links_all)

    new_not_booked = st.checkbox("Price unknown", value=not_booked, key=f"comp_notbooked_{component.component_id}")
    new_cost_source = "estimate" if new_not_booked else "fixed"
    if new_cost_source != component.cost_source:
        _save_component(dataclasses.replace(component, cost_source=new_cost_source))
        st.rerun()

    if not_booked:
        if component.researched_date:
            st.caption(f"Estimated {component.budget_cost:,.0f} / {component.comfort_cost:,.0f} / {component.luxury_cost:,.0f} NIS (as of {component.researched_date.isoformat()})")
        else:
            st.caption("To be estimated by Claude.")

    return not_booked


def _render_components_section(scenario: routes.Scenario, components: list[routes.CostComponent], links_by_component: dict[int, list[int]], priceable_df, links_all: list[routes.TransactionLink]) -> None:
    """
    Renders each component's live controls — delete, the transaction
    linker, and the "Price unknown" checkbox. Rendered after the scenario
    edit form (see _render_scenario_edit), which is what keeps the
    Label/Start date/End date/Places panel directly under the Type
    picker: this section can't live in between them, since it needs to
    react instantly and nothing inside an st.form() reruns until submit,
    so it has to be entirely outside that form's block rather than
    sandwiched inside it. Name and Price themselves are edited in that
    form instead — see _component_not_booked for how the form finds out
    each component's current not_booked state without this having run
    yet — so every field commits together, atomically, the moment Save
    is clicked, rather than a separate form only capturing its own.
    """

    st.markdown("**Cost components**")

    for component in sorted(components, key=lambda c: c.component_id):
        linked_ids = links_by_component.get(component.component_id, [])
        _render_component_controls(component, linked_ids, priceable_df, links_all)


@st.dialog("Delete scenario?")
def _confirm_delete_scenario_dialog(scenario: routes.Scenario) -> None:
    st.write(f"Delete **{scenario.label}**? This also removes its cost components and any transaction links. This can't be undone.")
    col_cancel, col_delete = st.columns(2)
    if col_cancel.button("Cancel", key=f"cancel_delete_scenario_{scenario.scenario_id}", use_container_width=True):
        st.rerun()
    if col_delete.button("Delete", key=f"confirm_delete_scenario_{scenario.scenario_id}", type="primary", use_container_width=True):
        _delete_scenario(scenario.scenario_id)
        st.rerun()


def _render_scenario_view(scenario: routes.Scenario, components: list[routes.CostComponent], links_by_component: dict[int, list[int]], priceable_df) -> None:
    """Read-only summary — expanding a card shows this by default; nothing here is editable, see the pencil icon."""

    st.write(f"**Start date:** {scenario.start_date:%B %d, %Y}")
    if scenario.duration_days:
        end_date = scenario.start_date + timedelta(days=scenario.duration_days)
        st.write(f"**End date:** {end_date:%B %d, %Y}")
    st.write(f"**Type:** {routes.SCENARIO_TYPES[scenario.type]}")

    if scenario.places:
        st.caption(scenario.places)

    if not components:
        st.caption("No cost components yet.")
        return

    st.markdown("**Cost components:**")
    for component in sorted(components, key=lambda c: c.component_id):
        if component.cost_source == "fixed":
            linked_ids = links_by_component.get(component.component_id, [])
            transactions_total, _ = routes.linked_transactions_total_nis(linked_ids, priceable_df)
            st.write(f"- {component.name}: {transactions_total + component.manual_price:,.2f} NIS")
        elif component.researched_date:
            st.write(f"- {component.name}: {component.budget_cost:,.0f} / {component.comfort_cost:,.0f} / {component.luxury_cost:,.0f} NIS")
        else:
            st.write(f"- {component.name}: to be estimated by Claude")


def _render_scenario_edit(scenario: routes.Scenario, components: list[routes.CostComponent], links_by_component: dict[int, list[int]], priceable_df, links_all: list[routes.TransactionLink]) -> None:
    _render_scenario_type_picker(scenario, components)

    has_duration = scenario.type in routes.TYPES_WITH_DURATION
    # Suffixed with a generation number that bumps every time a component
    # is added, rather than just popping the plain "new_comp_name_X" key
    # from session_state: popping alone can leave the field showing its
    # just-typed text on screen even though the backend value is cleared
    # (the widget's own client-side state doesn't always follow a popped
    # value on rerun). Bumping the generation gives the field a key
    # Streamlit has never seen, which reliably starts it blank.
    new_comp_gen_key = f"new_comp_gen_{scenario.scenario_id}"
    new_comp_gen = st.session_state.get(new_comp_gen_key, 0)
    new_comp_name_key = f"new_comp_name_{scenario.scenario_id}_{new_comp_gen}"
    new_comp_price_key = f"new_comp_price_{scenario.scenario_id}_{new_comp_gen}"

    # A simple-price scenario (routes.TYPES_WITH_SIMPLE_PRICE_UI — Flight,
    # Other) doesn't need the general "Cost components" list at all — no
    # Name field, no Add-a-component form — just one Price field (right
    # under Label below) backed by a single always-present cost component
    # (see _render_scenario_type_picker, which guarantees one exists).
    # Falls back to the general list if the scenario somehow already has
    # more than one component (e.g. extras added before switching type)
    # rather than hiding data the user already entered.
    show_simple_price_ui = scenario.type in routes.TYPES_WITH_SIMPLE_PRICE_UI and len(components) <= 1
    simple_component = components[0] if (show_simple_price_ui and components) else None

    if show_simple_price_ui:
        simple_not_booked = (
            _render_simple_price_live_controls(
                simple_component, links_by_component.get(simple_component.component_id, []), priceable_df, links_all,
            )
            if simple_component is not None else True
        )
    else:
        # Computed here (not by rendering the live components section,
        # which comes after this whole form — see
        # _render_components_section) so the form below already knows
        # each component's current not_booked state, for deciding
        # whether to show its Price field.
        not_booked_by_component = {c.component_id: _component_not_booked(c) for c in components}

    # The scenario's own fields (right under the Type picker, as
    # requested) and every component's Name/Price live in one shared
    # form. A plain (non-form) text_input only sends its latest value to
    # the backend on blur, so clicking Save right after typing, without
    # first clicking or tabbing elsewhere, could submit a stale value —
    # silently dropping exactly the kind of edit (a just-typed price, a
    # second component's name) this form exists to capture reliably:
    # every field's current value commits together, atomically, the
    # moment Save is clicked.
    with st.form(f"scenario_edit_form_{scenario.scenario_id}"):
        label = st.text_input("Label", value=scenario.label, key=_scenario_label_key(scenario.scenario_id))

        component_fields: dict[int, tuple[str, str | None]] = {}
        if show_simple_price_ui and simple_component is not None:
            # No manual Price field once a real transaction is linked —
            # its NIS total is already derived from that transaction (see
            # component_cost), so there's nothing left for the traveler to
            # type in; showing an editable box next to it would just
            # invite a redundant, easily-contradicting second number.
            simple_linked_ids = links_by_component.get(simple_component.component_id, [])
            simple_price_text = None
            if not simple_not_booked and not simple_linked_ids:
                simple_price_text = st.text_input(
                    "Price (NIS)", value=f"{simple_component.manual_price:g}", key=f"comp_price_{simple_component.component_id}",
                )
            component_fields[simple_component.component_id] = (simple_component.name, simple_price_text)

        start_date = st.date_input(
            "Departure date" if scenario.type == "flight" else "Start date",
            value=scenario.start_date, key=f"scn_date_{scenario.scenario_id}",
        )
        # A flight or Other scenario is a single point in time — no end
        # date to show at all, not even a disabled one (unlike ferry,
        # which still shows one disabled, since it's a less clear-cut
        # case). has_duration stays False for both either way, so
        # duration_days below still comes out None without end_date
        # needing to exist.
        if scenario.type not in routes.TYPES_WITH_SIMPLE_PRICE_UI:
            end_date_default = (
                scenario.start_date + timedelta(days=scenario.duration_days) if scenario.duration_days else scenario.start_date
            )
            end_date = st.date_input(
                "End date", value=end_date_default,
                key=f"scn_enddate_{scenario.scenario_id}", disabled=not has_duration,
                help=(
                    "For your own reference — doesn't affect any cost."
                    if has_duration else f"{routes.SCENARIO_TYPES[scenario.type]} scenarios don't track an end date."
                ),
            )
        places = st.text_input("notes (optional)", value=scenario.places or "", key=f"scn_places_{scenario.scenario_id}")

        # Each existing component shows as plain text by default —
        # editable Name/Price fields would make this list unreadable
        # once there are more than one or two — with a ✎ button (another
        # submit button on this same form, since nothing here can react
        # live until submit) that switches just that one component into
        # an editable row. Clicking it also commits whatever else was
        # pending on this form, same as "Add component" below; that's
        # fine, since nothing here is destructive — a value that was
        # already synced to this widget's own session_state is never
        # lost by an unrelated submit, only left unpersisted until Save.
        # Skipped entirely for a simple-price scenario's Price field above
        # (see show_simple_price_ui) — there's nothing more to list.
        toggled_editing_component_id: int | None = None
        if not show_simple_price_ui and components:
            st.markdown("**Component names & prices**")
            for component in sorted(components, key=lambda c: c.component_id):
                not_booked = not_booked_by_component[component.component_id]
                linked_ids = links_by_component.get(component.component_id, [])
                editing_key = f"comp_name_editing_{component.component_id}"
                editing = st.session_state.get(editing_key, False)

                if editing:
                    comp_name = st.text_input("Name", value=component.name, key=f"comp_name_{component.component_id}")
                    comp_price_text = None
                    # No manual Price field once a real transaction is
                    # linked — see the matching comment on the simple-price
                    # UI above for why.
                    if not not_booked and not linked_ids:
                        comp_price_text = st.text_input(
                            "Price (NIS)", value=f"{component.manual_price:g}", key=f"comp_price_{component.component_id}",
                        )
                    elif not_booked:
                        # Nothing to price yet — uncheck "Price unknown" in
                        # this component's own card, in Cost components
                        # below, to set a price or link a transaction; that
                        # immediately reopens this row with the Price field
                        # showing (see _render_component_controls).
                        st.caption("Uncheck \"Price unknown\" in Cost components below to set a price.")
                    component_fields[component.component_id] = (comp_name, comp_price_text)
                else:
                    if not_booked:
                        price_display = "unknown"
                    else:
                        booked = routes.component_cost(component, linked_ids, priceable_df)["booked"]
                        price_display = f"{booked:,.2f} NIS"
                    st.write(f"Name: {component.name}")
                    st.write(f"Price: {price_display}")
                    if st.form_submit_button("✎ Edit", key=f"comp_edit_toggle_{component.component_id}"):
                        toggled_editing_component_id = component.component_id
                    component_fields[component.component_id] = (
                        component.name, None if (not_booked or linked_ids) else f"{component.manual_price:g}",
                    )

        # "Add a component" is a third submit button on this same form
        # (forms support more than one — Python just checks which one
        # came back True) rather than a form of its own: that way,
        # clicking it commits every other pending edit on this node too
        # (a price just typed for an existing component, a renamed
        # label), instead of leaving them stranded — see
        # _render_components_section for why a separate form can't do that.
        # A price is optional here — leaving it blank adds the component
        # as "price unknown", same as before; typing one skips the
        # separate uncheck-the-box-then-type-a-price step entirely.
        # Skipped for a simple-price scenario's Price field — it has
        # exactly one component, not a list to add more names to.
        new_comp_name = ""
        new_comp_price_text = ""
        added = False
        if not show_simple_price_ui:
            st.divider()
            new_comp_name = st.text_input("New component name", key=new_comp_name_key)
            new_comp_price_text = st.text_input("New component price (optional)", key=new_comp_price_key)
            added = st.form_submit_button("Add component", use_container_width=True)

        st.divider()
        save_col, cancel_col = st.columns(2)
        saved = save_col.form_submit_button(
            "Save", key=f"scn_save_{scenario.scenario_id}", type="primary", use_container_width=True,
        )
        cancelled = cancel_col.form_submit_button(
            "Cancel", key=f"node_edit_cancel_{scenario.scenario_id}", use_container_width=True,
        )

    if toggled_editing_component_id is not None:
        st.session_state[f"comp_name_editing_{toggled_editing_component_id}"] = True
        st.rerun()
    elif added or saved:
        duration_days = (end_date - start_date).days if has_duration else None
        component_updates = []
        new_comp_price: float | None = None

        if not label:
            error = "Label can't be empty."
        elif duration_days is not None and duration_days < 0:
            error = "End date can't be before start date."
        elif added and not new_comp_name:
            error = "New component name can't be empty."
        else:
            error = None
            if added and new_comp_price_text:
                try:
                    new_comp_price = float(new_comp_price_text)
                except ValueError:
                    error = "New component's price must be a number."

        if error is None:
            for component in components:
                comp_name, comp_price_text = component_fields[component.component_id]
                if not comp_name:
                    error = "A component's name can't be empty."
                    break
                if comp_price_text is None:
                    component_updates.append(dataclasses.replace(component, name=comp_name))
                else:
                    try:
                        price = float(comp_price_text)
                    except ValueError:
                        error = f'"{comp_name}"\'s price must be a number.'
                        break
                    component_updates.append(dataclasses.replace(component, name=comp_name, manual_price=price))

        if error:
            st.error(error)
        else:
            _save_scenario(dataclasses.replace(
                scenario, label=label, start_date=start_date, duration_days=duration_days or None, places=places or None,
            ))
            _save_components(component_updates)
            # Collapses every component back to its plain-text display —
            # matches the node itself collapsing back to view mode below.
            for component in components:
                st.session_state.pop(f"comp_name_editing_{component.component_id}", None)

            if added:
                all_components = routes.load_cost_components(DB_DIR)
                new_component = routes.CostComponent(
                    component_id=_next_id(all_components, "component_id"), scenario_id=scenario.scenario_id,
                    name=new_comp_name,
                    cost_source="fixed" if new_comp_price is not None else "estimate",
                    manual_price=new_comp_price or 0.0,
                    budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=None,
                )
                routes.save_cost_components(all_components + [new_component], DB_DIR)
                # Stays open in edit mode — adding a component is a
                # reason to keep going, not a reason to close the node —
                # so only the just-added-component's own name/price
                # fields are cleared, ready for the next one. Bumping the
                # generation (see new_comp_gen_key above) gives those two
                # fields fresh keys next render, guaranteeing they show
                # blank rather than relying on a popped value taking
                # visible effect.
                st.session_state[new_comp_gen_key] = new_comp_gen + 1
                st.rerun()
            else:
                # Collapses the card back to view mode and flags it for
                # one green "saved" flash on the very next render — set
                # here since the expander's own key-backed state can
                # only be changed before it's instantiated again.
                st.session_state[f"node_expander_{scenario.scenario_id}"] = False
                st.session_state[f"future_just_saved_{scenario.scenario_id}"] = True
                st.session_state[f"future_editing_{scenario.scenario_id}"] = False
                st.rerun()
    elif cancelled:
        _clear_scenario_edit_widget_state(scenario.scenario_id, components)
        st.session_state[f"future_editing_{scenario.scenario_id}"] = False
        st.rerun()

    if not show_simple_price_ui:
        st.divider()
        _render_components_section(scenario, components, links_by_component, priceable_df, links_all)


def _render_node_title(label: str) -> None:
    """
    The node's label, truncated (with the full label as a native hover
    tooltip) when long — see TITLE_MAX_CHARS — inside a plain, self-styled
    div fixed to exactly 2 lines tall (rather than a keyed st.container:
    Streamlit's own wrapper div for those has a resize-observer-driven
    height that fights any CSS override of its own), so this area is
    always the same size whether the label is one short word or a long
    truncated one, keeping every node card the same height.
    """

    display, full = _truncated_title(label)
    tooltip_attr = f' title="{html.escape(full)}"' if full else ""
    st.markdown(
        f'<div style="height:2.6em;max-height:2.6em;line-height:1.3em;overflow:hidden;">'
        f"<strong{tooltip_attr}>{html.escape(display)}</strong></div>",
        unsafe_allow_html=True,
    )


def _render_scenario_card(
    scenario: routes.Scenario, cost: dict, components: list[routes.CostComponent],
    links_by_component: dict[int, list[int]], priceable_df, links_all: list[routes.TransactionLink],
) -> None:
    """
    One self-contained box: the scenario's label, its total cost (green
    — it's money), and a small ✕ delete share the top row, then an
    expander (its own label leads with the scenario's date, not a bare
    position number) whose own click-to-open/close IS the "click a node
    to see its details" interaction. Expanding shows a read-only view by
    default; the ✎ button switches that same spot into the editable
    form.
    """

    just_saved = st.session_state.pop(f"future_just_saved_{scenario.scenario_id}", False)
    card_key = f"node_card_{scenario.scenario_id}" + ("_justsaved" if just_saved else "")

    with st.container(key=card_key, border=True):
        top_cols = st.columns([3, 3, 1])
        with top_cols[0]:
            _render_node_title(scenario.label)
        top_cols[1].markdown(
            f"<span style='color:{MONEY_GREEN};font-weight:700;'>{_cost_label(cost)}</span>", unsafe_allow_html=True,
        )
        if top_cols[2].button("✕", key=f"node_delete_{scenario.scenario_id}", help="Delete this scenario"):
            _confirm_delete_scenario_dialog(scenario)

        if scenario.duration_days:
            date_part = _short_date_range(scenario.start_date, scenario.start_date + timedelta(days=scenario.duration_days))
        else:
            date_part = _short_date(scenario.start_date)
        title = f"{date_part} — {routes.SCENARIO_TYPES[scenario.type]}"
        with st.expander(title, key=f"node_expander_{scenario.scenario_id}"):
            if cost["unresolved_count"]:
                st.caption(f"⚠️ {cost['unresolved_count']} linked transaction(s) excluded (bank-pending or no exchange rate).")

            editing_key = f"future_editing_{scenario.scenario_id}"
            if st.session_state.get(editing_key, False):
                _render_scenario_edit(scenario, components, links_by_component, priceable_df, links_all)
            else:
                if st.button("✎ Edit", key=f"node_edit_{scenario.scenario_id}"):
                    st.session_state[editing_key] = True
                    st.rerun()
                _render_scenario_view(scenario, components, links_by_component, priceable_df)


# A freshly created scenario needs *some* type before the user has said
# anything — "daily_travel" (Destination) is the most general-purpose
# one, and is fully editable via _render_scenario_type_picker afterward.
DEFAULT_NEW_SCENARIO_TYPE = "daily_travel"
DEFAULT_NEW_SCENARIO_LABEL = "New scenario"


def _create_and_open_new_scenario(route: routes.Route, left: routes.Scenario | None, right: routes.Scenario | None) -> None:
    """
    Inserts exactly at the gap the clicked "+" represents: order_index is
    the midpoint between its two neighbors (or ORDER_INDEX_GAP below/above
    the one neighbor that exists, or a starting value if the route is
    still empty) — never recomputed for any other scenario, so this is a
    pure insert, not a reshuffle. Opens straight into edit mode since
    there's no upfront form — this is the only chance to name it, set its
    type, etc.
    """

    if left and right:
        new_order = (left.order_index + right.order_index) / 2
    elif left:
        new_order = left.order_index + routes.ORDER_INDEX_GAP
    elif right:
        new_order = right.order_index - routes.ORDER_INDEX_GAP
    else:
        new_order = routes.ORDER_INDEX_GAP

    if left:
        # Right after the previous node ends (its end date, if it has a
        # duration — otherwise the previous node's own start date).
        new_date = left.start_date + timedelta(days=left.duration_days) if left.duration_days else left.start_date
    elif right:
        new_date = right.start_date
    else:
        new_date = date.today()

    all_scenarios = routes.load_scenarios(DB_DIR)
    new_scenario_id = _next_id(all_scenarios, "scenario_id")
    new_scenario = routes.Scenario(
        scenario_id=new_scenario_id, route_id=route.route_id, order_index=new_order,
        type=DEFAULT_NEW_SCENARIO_TYPE, label=DEFAULT_NEW_SCENARIO_LABEL, start_date=new_date,
        duration_days=1 if DEFAULT_NEW_SCENARIO_TYPE in routes.TYPES_WITH_DURATION else None, places=None,
    )
    routes.save_scenarios(all_scenarios + [new_scenario], DB_DIR)

    # A single starter component (not a whole pre-filled set) so pricing
    # it is "add what you need," not "fill in 4 boxes immediately."
    all_components = routes.load_cost_components(DB_DIR)
    starter_name = routes.DEFAULT_COMPONENT_NAMES[DEFAULT_NEW_SCENARIO_TYPE][0]
    new_component = routes.CostComponent(
        component_id=_next_id(all_components, "component_id"), scenario_id=new_scenario_id,
        name=starter_name, cost_source="estimate", manual_price=0.0,
        budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=None,
    )
    routes.save_cost_components(all_components + [new_component], DB_DIR)

    st.session_state[f"node_expander_{new_scenario_id}"] = True
    st.session_state[f"future_editing_{new_scenario_id}"] = True
    st.rerun()


def _render_add_scenario_tile(route: routes.Route, left: routes.Scenario | None, right: routes.Scenario | None, standalone: bool = False) -> None:
    """
    A "+" living in the node sequence itself. standalone=True is the big
    inviting tile used only when the route has no scenarios yet;
    otherwise it's the sliver riding alongside its neighbor(s) — bigger
    and brighter than a passive placeholder, glowing further on hover.
    Keyed by its neighbors' ids so it's always exactly one "+" per gap,
    never two between the same pair of nodes.
    """

    left_id = left.scenario_id if left else 0
    right_id = right.scenario_id if right else 0
    variant = "standalone" if standalone else "sliver"
    with st.container(key=f"add_scenario_tile_{variant}_{route.route_id}_{left_id}_{right_id}", border=standalone):
        if st.button("➕", key=f"add_scenario_btn_{route.route_id}_{left_id}_{right_id}", help="Add a new scenario", use_container_width=True):
            _create_and_open_new_scenario(route, left, right)


# Nodes per fence-post row before wrapping to a new one — keeps a route
# with many scenarios from squeezing every card into one unreadably
# narrow row.
NODES_PER_ROW = 3


def _render_route_scenarios(
    route: routes.Route, scenarios_list: list[routes.Scenario], scenario_costs: list[dict],
    components_all: list[routes.CostComponent], links_by_component: dict[int, list[int]],
    priceable_df, links_all: list[routes.TransactionLink],
) -> None:
    """
    A fence-post row: +[node]+[node]+[node]+ — exactly one "+" in every
    gap (including the two ends), never two between the same pair. Wraps
    to a new fence-post row every NODES_PER_ROW nodes. With no scenarios
    yet there's nothing to attach to, so it falls back to one big
    standalone tile instead.

    Every row renders the *same* fixed set of column widths (one leading
    "+" slot plus NODES_PER_ROW [node, "+"] pairs), even a trailing row
    with fewer real nodes than that — st.columns() always stretches to
    fill its row, so a short row with fewer columns would otherwise
    stretch its few nodes far wider than the nodes in a full row above
    it. A row that has nothing for one of these slots (its own leading
    "+" on every row after the first, since that gap's "+" already
    rendered as the previous row's trailing one; or a node/plus pair past
    where this row's real nodes run out) just renders that slot empty —
    same width, no content — so every node lines up the same size on
    every row.
    """

    st.markdown(NODE_CARD_CSS, unsafe_allow_html=True)

    if not scenarios_list:
        columns = st.columns(3)
        with columns[0]:
            _render_add_scenario_tile(route, None, None, standalone=True)
        return

    row_widths = [PLUS_WIDTH] + [NODE_WIDTH, PLUS_WIDTH] * NODES_PER_ROW

    for row_start in range(0, len(scenarios_list), NODES_PER_ROW):
        row_items = list(zip(scenarios_list, scenario_costs))[row_start:row_start + NODES_PER_ROW]
        columns = st.columns(row_widths)

        with columns[0]:
            if row_start == 0:
                _render_add_scenario_tile(route, None, scenarios_list[0])

        for offset in range(NODES_PER_ROW):
            node_col, plus_col = columns[1 + offset * 2], columns[2 + offset * 2]
            if offset >= len(row_items):
                continue

            global_i = row_start + offset
            scenario, cost = row_items[offset]
            with node_col:
                comps = [c for c in components_all if c.scenario_id == scenario.scenario_id]
                _render_scenario_card(scenario, cost, comps, links_by_component, priceable_df, links_all)
            with plus_col:
                right_neighbor = scenarios_list[global_i + 1] if global_i + 1 < len(scenarios_list) else None
                _render_add_scenario_tile(route, scenario, right_neighbor)


def _render_route_detail(route: routes.Route) -> None:
    scenarios_list = sorted(
        [s for s in routes.load_scenarios(DB_DIR) if s.route_id == route.route_id],
        key=lambda s: s.order_index,
    )
    components_all = routes.load_cost_components(DB_DIR)
    links_all = routes.load_transaction_links(DB_DIR)
    priceable_df = routes.load_priceable_transactions(DB_DIR)

    links_by_component: dict[int, list[int]] = {}
    for link in links_all:
        links_by_component.setdefault(link.component_id, []).append(link.transaction_id)

    scenario_costs = []
    for scenario in scenarios_list:
        comps = [c for c in components_all if c.scenario_id == scenario.scenario_id]
        scenario_costs.append(routes.scenario_cost(comps, links_by_component, priceable_df))

    totals = routes.route_totals(scenario_costs)

    st.subheader(route.name)
    if route.notes:
        st.caption(route.notes)
    st.caption(f"{route.num_travelers} traveler(s)")

    # Budget/comfort/luxury estimates aren't shown yet — only what's
    # actually booked or paid (linked real transactions plus manual
    # prices on "fixed" components). The three-tier range will show once
    # the estimator that fills in "price unknown" components is built.
    st.metric("Booked / paid total", f"{totals['booked']:,.0f} NIS")

    unresolved_total = sum(c["unresolved_count"] for c in scenario_costs)
    if unresolved_total:
        st.caption(f"⚠️ {unresolved_total} linked transaction(s) across this route are excluded from actual costs (bank-pending or no exchange rate).")

    _render_edit_route_form(route)
    _render_estimate_prompt_section(route, scenarios_list, components_all, links_by_component, priceable_df)
    st.divider()

    _render_route_scenarios(route, scenarios_list, scenario_costs, components_all, links_by_component, priceable_df, links_all)


def main():
    st.title("Future")
    st.caption("Plan a route as a sequence of priced scenarios — the total is what's actually booked or paid so far.")

    routes_list = routes.load_routes(DB_DIR)

    # Applied here, before the selectbox below is instantiated — see the
    # comment in _render_add_route_form on why it can't just set
    # "future_route_selector" directly.
    pending_selection = st.session_state.pop("future_pending_route_selection", None)
    if pending_selection is not None:
        st.session_state["future_route_selector"] = pending_selection

    # A real route_id is always >= 1 (see _next_id), so 0 is a safe
    # sentinel for the "Add new route" pseudo-option living in the same
    # dropdown — picking it reveals the add-route form right below the
    # dropdown instead of the route detail, and it's the only option when
    # there are no routes yet.
    route_options = {r.route_id: r.name for r in routes_list}
    ADD_ROUTE_OPTION = 0
    select_options = list(route_options.keys()) + [ADD_ROUTE_OPTION]

    def _format_route_option(rid: int) -> str:
        return "➕ Add new route" if rid == ADD_ROUTE_OPTION else route_options[rid]

    selected_route_id = st.selectbox(
        "Route", options=select_options, format_func=_format_route_option, key="future_route_selector",
    )

    if selected_route_id == ADD_ROUTE_OPTION:
        _render_add_route_form()
    else:
        selected_route = next(r for r in routes_list if r.route_id == selected_route_id)
        _render_route_detail(selected_route)


main()
