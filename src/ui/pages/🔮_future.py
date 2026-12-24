import dataclasses
import html
import os
import sys
from contextlib import nullcontext
from datetime import date, timedelta
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import plotly.graph_objects as go
import streamlit as st

from src.domain import fx, routes, trajectories
from src.pipelines import ingestAll

# Overridable via SPOTON_DB_DIR so tests can point this at an isolated
# tmp_path instead of the real local db/.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))

DANGER_RED = "#A8433B"
MONEY_GREEN = "#47743E"

# Brief background flash on a just-saved node card: a pale sage, soft
# enough to sit behind the card's dark text.
SAVED_FLASH = "#CFE0C3"

# One color per Live Graph trajectory tier — a colorblind-safe
# categorical triple, reused across both graph views.
TIER_COLORS = {"basic": "#4A7EBB", "comfort": "#BD7E22", "luxury": "#B5506C"}

# The Actual line: deliberately outside the tier palette (dark brown, dashed)
# so it reads as ground truth rather than a fourth guess alongside the
# three projected tiers.
ACTUAL_COLOR = "#4A3B32"

# The already-booked part of the "Known vs. predicted" view: neutral brown,
# so it stays distinct from whichever tier color is stacked on top of it.
KNOWN_COLOR = "#5C463A"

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
# destructive action.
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
    0% {{ background-color: {SAVED_FLASH}; }}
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
    trajectories.build_trajectory_prompt) asking an LLM for a full
    per-location cumulative-spending trajectory (basic/comfort/luxury),
    grounded in this traveler's own real historical spending rather than
    generic travel-guide numbers. Computed and displayed in the same run
    as the click — deliberately no st.rerun() here, unlike most other Save
    buttons in this file: nothing else on the page reads route.travel_style,
    so there's nothing elsewhere that needs a fresh run to pick it up, and
    going through a rerun would mean the freshly generated prompt only
    ever appears via a session_state value written on the previous run,
    one extra round-trip a click doesn't need. Still stashed in
    session_state too, so it survives any later rerun triggered by
    something else on the page (same reasoning as the "just saved" flash
    flags elsewhere in this file) until it's regenerated or another route
    is selected.

    Below the prompt, a paste-back box takes the LLM's JSON reply and
    loads it via trajectories.parse_trajectory_json + save_trajectory_points_for_route
    — that's what feeds the Live Graph section rendered right after this one.
    """

    with st.expander("Live Graph — trajectory prompt"):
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
                "Save & generate trajectory prompt", key=f"estimate_prompt_generate_{route.route_id}", type="primary",
            )

        if generate:
            updated_route = dataclasses.replace(route, travel_style=travel_style)
            all_routes = routes.load_routes(DB_DIR)
            new_list = [updated_route if r.route_id == route.route_id else r for r in all_routes]
            routes.save_routes(new_list, DB_DIR)

            historical_df = routes.historical_spending_transactions(DB_DIR)
            prompt_text = trajectories.build_trajectory_prompt(
                updated_route, scenarios_list, components_all, links_by_component, priceable_df, historical_df,
                fx.load_cache(DB_DIR),
            )
            st.session_state[f"future_estimate_prompt_{route.route_id}"] = prompt_text

        prompt_text = st.session_state.get(f"future_estimate_prompt_{route.route_id}")
        if prompt_text:
            collapsed_key = f"future_estimate_prompt_collapsed_{route.route_id}"
            collapsed = st.session_state.get(collapsed_key, False)
            arrow_col, content_col = st.columns([1, 20])
            with arrow_col:
                st.button(
                    "▶" if collapsed else "▼", key=f"future_estimate_prompt_toggle_{route.route_id}",
                    help="Expand" if collapsed else "Collapse",
                    on_click=lambda k=collapsed_key: st.session_state.update({k: not st.session_state.get(k, False)}),
                )
            with content_col:
                if not collapsed:
                    st.code(prompt_text, language=None)

        st.divider()
        pasted_json = st.text_area(
            "Paste the LLM's JSON reply here",
            key=f"trajectory_paste_{route.route_id}", height=150,
            placeholder='{"basic": [...], "comfort": [...], "luxury": [...]}',
        )
        if st.button("Load trajectory", key=f"trajectory_load_{route.route_id}"):
            try:
                valid_scenario_ids = {s.scenario_id for s in scenarios_list}
                points = trajectories.parse_trajectory_json(pasted_json, route.route_id, valid_scenario_ids)
                trajectories.save_trajectory_points_for_route(route.route_id, points, DB_DIR)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.rerun()


def _render_live_graph_section(
    route: routes.Route, ordered_scenarios: list[routes.Scenario], components_all: list[routes.CostComponent],
    links_by_component: dict[int, list[int]], priceable_df, extra_rates,
) -> None:
    """
    The Live Graph: how this route's projected cumulative spending
    evolves over time, per tier (see trajectories.build_trajectory_prompt
    for how the LLM produces this data, loaded via the section above).
    Two views: the tiers' raw cumulative_spend as three lines, or one
    tier at a time broken into known (booked, computed independently by
    the app — see trajectories.known_cost_for_point) vs. predicted.
    """

    st.subheader("Live Graph")

    all_points = [p for p in trajectories.load_trajectory_points(DB_DIR) if p.route_id == route.route_id]
    if not all_points:
        st.info(
            "Generate a trajectory prompt above, run it through an LLM, and paste the JSON reply back in "
            "to see the Live Graph."
        )
        return

    view = st.radio(
        "View", ["Total cumulative spending", "Known vs. predicted"],
        key=f"live_graph_view_{route.route_id}", horizontal=True,
    )

    scenario_by_id = {s.scenario_id: s for s in ordered_scenarios}

    if view == "Total cumulative spending":
        fig = go.Figure()
        for tier in trajectories.TIERS:
            tier_points = sorted((p for p in all_points if p.tier == tier), key=lambda p: (p.date, p.seq))
            if not tier_points:
                continue
            fig.add_trace(go.Scatter(
                x=[trajectories.trajectory_point_display_date(p, scenario_by_id) for p in tier_points],
                y=[p.cumulative_spend for p in tier_points],
                mode="lines+markers", name=tier.capitalize(), line=dict(color=TIER_COLORS[tier]),
                text=[trajectories.format_hover_text(p) for p in tier_points],
                hovertemplate="%{text}<extra>" + tier.capitalize() + "</extra>",
            ))

        actual_points = trajectories.compute_actual_spending(ordered_scenarios, DB_DIR, extra_rates)
        if actual_points:
            hover = [
                f"<b>{p.label}</b><br>Actual cumulative spend: {p.cumulative_spend:,.0f} NIS<br>"
                f"This point: {p.point_spend:,.0f} NIS"
                for p in actual_points
            ]
            fig.add_trace(go.Scatter(
                x=[p.date for p in actual_points], y=[p.cumulative_spend for p in actual_points],
                mode="lines+markers", name="Actual", line=dict(color=ACTUAL_COLOR, dash="dash"),
                text=hover, hovertemplate="%{text}<extra>Actual</extra>",
            ))

        fig.update_layout(xaxis_title="Date", yaxis_title="Cumulative spend (NIS)", legend_title="Trajectory")
        st.plotly_chart(fig, use_container_width=True)
        return

    tier = st.selectbox(
        "Tier", trajectories.TIERS, index=trajectories.TIERS.index("comfort"),
        format_func=str.capitalize, key=f"live_graph_tier_{route.route_id}",
    )
    tier_points = sorted((p for p in all_points if p.tier == tier), key=lambda p: (p.date, p.seq))
    if not tier_points:
        st.info(f"No {tier} trajectory points loaded yet.")
        return

    # tier_points[0].cumulative_spend is inclusive of its own location_cost
    # (see build_trajectory_prompt's schema comment), so the gap between
    # them is spend already committed *before* this trajectory starts —
    # the same pre-existing baseline that makes the "Total cumulative
    # spending" view floor near it instead of 0. It's already paid for,
    # so it counts entirely as known, not predicted.
    running_known = tier_points[0].cumulative_spend - tier_points[0].location_cost
    running_predicted = 0.0
    cumulative_known, cumulative_predicted = [], []
    hover_known, hover_predicted = [], []
    for point in tier_points:
        known = trajectories.known_cost_for_point(
            point, ordered_scenarios, components_all, links_by_component, priceable_df, extra_rates,
        )
        predicted = max(point.location_cost - known, 0.0)
        running_known += known
        running_predicted += predicted
        cumulative_known.append(running_known)
        cumulative_predicted.append(running_predicted)
        hover_known.append(trajectories.format_hover_text(point, {"known": known}))
        hover_predicted.append(trajectories.format_hover_text(point, {"known": known, "predicted": predicted}))

    dates = [trajectories.trajectory_point_display_date(p, scenario_by_id) for p in tier_points]
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=dates, y=cumulative_known, mode="lines+markers", name="Known (booked)", stackgroup="one",
        line=dict(color=KNOWN_COLOR), text=hover_known, hovertemplate="%{text}<extra>Known</extra>",
    ))
    fig.add_trace(go.Scatter(
        x=dates, y=cumulative_predicted, mode="lines+markers", name="Predicted (estimated)", stackgroup="one",
        line=dict(color=TIER_COLORS[tier]), text=hover_predicted, hovertemplate="%{text}<extra>Predicted</extra>",
    ))
    # A stacked/filled trace (stackgroup) always fills down to the axis
    # baseline, so its geometry — not just autorange — pins the y-axis to
    # 0; rangemode has no effect here. Pin an explicit range around the
    # stack's own total (known+predicted) instead, with the same ~5%
    # padding Plotly's autorange applies, so this view floors near the
    # same point as the unstacked "Total cumulative spending" view.
    totals = [k + p for k, p in zip(cumulative_known, cumulative_predicted)]
    y_min, y_max = min(totals), max(totals)
    pad = (y_max - y_min) * 0.05
    fig.update_layout(
        xaxis_title="Date", yaxis_title="Cumulative spend (NIS)", legend_title=f"{tier.capitalize()} tier",
        yaxis=dict(range=[y_min - pad, y_max + pad]),
    )
    st.plotly_chart(fig, use_container_width=True)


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
        # Also resets it to "fixed" (Price field open, "Price unknown"
        # unchecked) — the fresh default for whichever type it's now
        # becoming, same as a newly created starter gets.
        old_defaults = routes.DEFAULT_COMPONENT_NAMES.get(scenario.type)
        new_defaults = routes.DEFAULT_COMPONENT_NAMES.get(type_)
        if (
            old_defaults and new_defaults and len(components) == 1
            and components[0].name == old_defaults[0]
            and components[0].manual_price == 0.0
            and components[0].researched_date is None
        ):
            _save_component(dataclasses.replace(components[0], name=new_defaults[0], cost_source="fixed"))
        elif type_ in routes.TYPES_WITH_SIMPLE_PRICE_UI and not components:
            # A simple-price scenario's price is always backed by exactly
            # one component (see _render_scenario_edit's simplified Price
            # field, which needs something to bind to) — create a blank
            # one if switching here left none at all, e.g. the starter had
            # already been deleted before switching types.
            all_components = routes.load_cost_components(DB_DIR)
            component = routes.CostComponent(
                component_id=_next_id(all_components, "component_id"), scenario_id=scenario.scenario_id,
                name=routes.DEFAULT_COMPONENT_NAMES[type_][0], cost_source="fixed", manual_price=0.0,
                budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=None,
            )
            routes.save_cost_components(all_components + [component], DB_DIR)

        st.session_state.pop(f"scn_enddate_{scenario.scenario_id}", None)
        st.rerun()


def _clear_scenario_edit_widget_state(scenario_id: int, components: list[routes.CostComponent] = ()) -> None:
    """Drops this scenario's own edit-view widget state (Label/dates/notes, and the simple-price UI's single Price field, if any) so re-entering edit mode later starts fresh from the saved data, not whatever was typed (and discarded) last time — see docs/decisions/2026-08-19. A Destination-type scenario's per-component price fields aren't included: each already saves itself immediately (see _render_component_controls), so there's nothing pending on them left to discard."""

    st.session_state.pop(_scenario_label_key(scenario_id), None)
    for key in (f"scn_date_{scenario_id}", f"scn_enddate_{scenario_id}", f"scn_places_{scenario_id}"):
        st.session_state.pop(key, None)
    # Bumps the generation rather than popping a fixed key — see
    # new_comp_gen_key in _render_scenario_edit for why that's the
    # reliable way to guarantee this field shows blank next time.
    st.session_state[f"new_comp_gen_{scenario_id}"] = st.session_state.get(f"new_comp_gen_{scenario_id}", 0) + 1
    for component in components:
        st.session_state.pop(f"comp_price_{component.component_id}", None)


# At most one scenario is ever being edited at a time (see
# _render_editing_scenario_section) — tracked as a single id rather than
# a flag per scenario, so there's no way for two to end up simultaneously
# "true" and no separate reconciliation pass needed to pick a winner.
EDITING_SCENARIO_ID_KEY = "future_editing_scenario_id"


def _editing_scenario_id() -> int | None:
    return st.session_state.get(EDITING_SCENARIO_ID_KEY)


def _start_editing_scenario(scenario_id: int, components_all: list[routes.CostComponent]) -> None:
    """
    Switches the single, globally-active edit target to scenario_id.
    Whatever scenario was previously active (if any, and if different)
    has its own unsaved edit-widget state discarded first — same as if
    its own Cancel had been clicked — so reopening it later starts fresh
    from the saved data rather than resurrecting abandoned, never-saved
    text (see docs/decisions/2026-08-19).
    """

    previous_id = _editing_scenario_id()
    if previous_id is not None and previous_id != scenario_id:
        previous_components = [c for c in components_all if c.scenario_id == previous_id]
        _clear_scenario_edit_widget_state(previous_id, previous_components)
    st.session_state[EDITING_SCENARIO_ID_KEY] = scenario_id


def _stop_editing_scenario() -> None:
    st.session_state[EDITING_SCENARIO_ID_KEY] = None


def _render_component_transaction_linker(component: routes.CostComponent, linked_ids: list[int], priceable_df, links_all: list[routes.TransactionLink]) -> None:
    """
    Collapsed into its own expander — collapsed by default when nothing
    is linked yet (now the common case, since a fresh component opens
    straight to its Price field rather than "Price unknown") so an
    unused search box and "No transactions linked yet." caption don't
    sit permanently expanded on every component; expanded by default the
    moment something *is* linked, so existing links stay visible without
    an extra click.
    """

    linked_df = priceable_df[priceable_df["transaction_id"].isin(linked_ids)]
    label = f"Linked transactions ({len(linked_df)})" if not linked_df.empty else "Link a transaction"

    with st.expander(label, expanded=not linked_df.empty):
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
    delete, the transaction linker, the "Price unknown" checkbox, and —
    once booked with nothing linked — a manual Price field, saved by its
    own small form right here rather than deferred to the scenario's
    shared Save button below: pricing a component is its own complete
    action (same as linking a transaction, or toggling the checkbox
    itself), not a scenario-level edit that needs to commit atomically
    alongside Label/dates/notes. Name is no longer edited here at all.
    Returns the component's current not_booked state, for the scenario
    form to decide whether to show a Price field of its own (only the
    simple-price UI's single component still needs one there).
    """

    with st.container(key=f"comp_card_{component.component_id}", border=True, gap="xsmall"):
        # Name and delete share a row (same pattern as the scenario
        # card's own title row) rather than the delete button floating
        # via absolute-position CSS over reserved top padding — one less
        # row of vertical space per component.
        name_col, delete_col = st.columns([5, 1])
        name_col.markdown(f"**{component.name}**")
        if delete_col.button("✕", key=f"comp_delete_{component.component_id}", help="Remove this component"):
            all_components = routes.load_cost_components(DB_DIR)
            routes.save_cost_components([c for c in all_components if c.component_id != component.component_id], DB_DIR)
            all_links = routes.load_transaction_links(DB_DIR)
            routes.save_transaction_links([l for l in all_links if l.component_id != component.component_id], DB_DIR)
            st.rerun()

        notbooked_key = f"comp_notbooked_{component.component_id}"
        not_booked = _component_not_booked(component)

        if not not_booked:
            _render_component_transaction_linker(component, linked_ids, priceable_df, links_all)
            if not linked_ids:
                # border=False: this form already sits inside comp_card_'s
                # own bordered container — a second nested border here is
                # just extra padding with nothing to delineate.
                with st.form(f"comp_price_form_{component.component_id}", border=False), st.container(gap="xsmall"):
                    # [2, 1] rather than a narrower split for "Save" —
                    # this card now lives in the (halved-width) right
                    # column of the edit layout, so a slimmer button
                    # column wraps its own label onto two lines.
                    price_col, save_col = st.columns([2, 1])
                    with price_col:
                        price_text = st.text_input(
                            "Price (NIS)", value=f"{component.manual_price:g}", key=f"comp_price_{component.component_id}",
                        )
                    with save_col:
                        submitted = st.form_submit_button(
                            "Save", key=f"comp_price_save_{component.component_id}", use_container_width=True,
                        )
                    if submitted:
                        try:
                            price = float(price_text)
                        except ValueError:
                            st.error("Price must be a number.")
                        else:
                            _save_component(dataclasses.replace(component, manual_price=price))
                            st.rerun()

        new_not_booked = st.checkbox("Price unknown", value=not_booked, key=notbooked_key)
        new_cost_source = "estimate" if new_not_booked else "fixed"
        if new_cost_source != component.cost_source:
            _save_component(dataclasses.replace(component, cost_source=new_cost_source))
            st.rerun()

        if not_booked:
            if component.researched_date:
                st.caption(f"Estimated {component.budget_cost:,.0f} / {component.comfort_cost:,.0f} / {component.luxury_cost:,.0f} NIS (as of {component.researched_date.isoformat()})")
            else:
                st.caption("To be estimated by Claude.")
        else:
            transactions_total, _ = routes.linked_transactions_total_nis(linked_ids, priceable_df, fx.load_cache(DB_DIR))
            st.caption(f"Linked: {transactions_total:,.2f} NIS + Price: {component.manual_price:,.2f} NIS = **{transactions_total + component.manual_price:,.2f} NIS**")

    return not_booked


def _render_simple_price_live_controls(component: routes.CostComponent, linked_ids: list[int], priceable_df, links_all: list[routes.TransactionLink]) -> bool:
    """
    A simple-price scenario (see routes.TYPES_WITH_SIMPLE_PRICE_UI, e.g.
    Flight, Ferry, or Other) is always backed by exactly one cost component (see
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
            transactions_total, _ = routes.linked_transactions_total_nis(linked_ids, priceable_df, fx.load_cache(DB_DIR))
            st.write(f"- {component.name}: {transactions_total + component.manual_price:,.2f} NIS")
        elif component.researched_date:
            st.write(f"- {component.name}: {component.budget_cost:,.0f} / {component.comfort_cost:,.0f} / {component.luxury_cost:,.0f} NIS")
        else:
            st.write(f"- {component.name}: to be estimated by Claude")


def _render_scenario_edit(scenario: routes.Scenario, components: list[routes.CostComponent], links_by_component: dict[int, list[int]], priceable_df, links_all: list[routes.TransactionLink]) -> None:
    """
    Two side-by-side columns rather than one long stack: the left column
    is "what this scenario is" (Type, Label, dates, Save/Cancel) — the
    part every scenario has regardless of type; the right column is
    "what it costs" (the live cost-component cards for Destination, or
    the single component's live checkbox/linker for a simple-price type)
    — the part that can genuinely run long once there are several
    components. Splitting them means the component list grows downward
    in its own column instead of pushing Save/Cancel (and everything
    else) below the fold. See EDIT_NODE_WIDTH — the centered edit card
    is widened specifically to give this two-column layout room.
    """

    left_col, right_col = st.columns(2)

    with left_col:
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
    # Ferry, Other) doesn't need the general "Cost components" list at all — no
    # Name field, no Add-a-component form — just one Price field (right
    # under Label below) backed by a single always-present cost component
    # (see _render_scenario_type_picker, which guarantees one exists).
    # Falls back to the general list if the scenario somehow already has
    # more than one component (e.g. extras added before switching type)
    # rather than hiding data the user already entered.
    show_simple_price_ui = scenario.type in routes.TYPES_WITH_SIMPLE_PRICE_UI and len(components) <= 1
    simple_component = components[0] if (show_simple_price_ui and components) else None

    if show_simple_price_ui:
        with right_col:
            simple_not_booked = (
                _render_simple_price_live_controls(
                    simple_component, links_by_component.get(simple_component.component_id, []), priceable_df, links_all,
                )
                if simple_component is not None else True
            )

    # The scenario's own fields live in their own form — its Save/Cancel
    # only ever commits Label/dates/notes (and, for a simple-price
    # scenario, that single Price field — still form-bound here, since
    # it needs to save atomically with the rest, unlike a Destination's
    # per-component prices, which each save immediately on their own —
    # see Cost components below, and _render_component_controls).
    # Destination and Other get their own, more natural field name for
    # what's otherwise the same Label field — "Destination name" reads
    # right for a place, "name" for a catch-all scenario — while Flight
    # and Ferry keep the generic "Label" (e.g. "fly to Cairns").
    label_text = {"daily_travel": "Destination name", "other": "name"}.get(scenario.type, "Label")

    # border=False: this form already sits inside the scenario card's own
    # bordered container (and, while being edited, inside the dedicated
    # centered section too) — a second nested border is just extra
    # padding with nothing left to delineate.
    with left_col, st.form(f"scenario_edit_form_{scenario.scenario_id}", border=False), st.container(gap="xsmall"):
        label = st.text_input(label_text, value=scenario.label, key=_scenario_label_key(scenario.scenario_id))

        simple_price_text = None
        show_simple_price_field = (
            show_simple_price_ui and simple_component is not None and not simple_not_booked
            and not links_by_component.get(simple_component.component_id, [])
        )
        if show_simple_price_field:
            # No manual Price field once a real transaction is linked —
            # its NIS total is already derived from that transaction (see
            # component_cost), so there's nothing left for the traveler to
            # type in; showing an editable box next to it would just
            # invite a redundant, easily-contradicting second number.
            simple_price_text = st.text_input(
                "Price (NIS)", value=f"{simple_component.manual_price:g}", key=f"comp_price_{simple_component.component_id}",
            )

        # A simple-price scenario (Flight, Ferry, Other) is a single
        # point in time — no end date to show at all, not even a
        # disabled one. has_duration stays False for all three either
        # way, so duration_days below still comes out None without
        # end_date needing to exist. When there IS an end date, it shares
        # a row with Start date instead of each taking its own.
        show_end_date = scenario.type not in routes.TYPES_WITH_SIMPLE_PRICE_UI
        date_col, enddate_col = st.columns(2) if show_end_date else (nullcontext(), None)

        with date_col:
            start_date = st.date_input(
                "Departure date" if scenario.type == "flight" else "Start date",
                value=scenario.start_date, key=f"scn_date_{scenario.scenario_id}",
            )
        if show_end_date:
            end_date_default = (
                scenario.start_date + timedelta(days=scenario.duration_days) if scenario.duration_days else scenario.start_date
            )
            with enddate_col:
                end_date = st.date_input(
                    "End date", value=end_date_default,
                    key=f"scn_enddate_{scenario.scenario_id}", disabled=not has_duration,
                    help=(
                        "For your own reference — doesn't affect any cost."
                        if has_duration else f"{routes.SCENARIO_TYPES[scenario.type]} scenarios don't track an end date."
                    ),
                )
        # Destination and Other drop the notes field entirely — anything
        # already stored (scenario.places) is left untouched rather than
        # wiped, since there's no field here to edit it through anymore.
        if scenario.type in ("daily_travel", "other"):
            places = scenario.places
        else:
            places = st.text_input("notes (optional)", value=scenario.places or "", key=f"scn_places_{scenario.scenario_id}")

        save_col, cancel_col = st.columns(2)
        saved = save_col.form_submit_button(
            "Save", key=f"scn_save_{scenario.scenario_id}", type="primary", use_container_width=True,
        )
        cancelled = cancel_col.form_submit_button(
            "Cancel", key=f"node_edit_cancel_{scenario.scenario_id}", use_container_width=True,
        )

    if saved:
        duration_days = (end_date - start_date).days if has_duration else None

        if not label:
            error = "Label can't be empty."
        elif duration_days is not None and duration_days < 0:
            error = "End date can't be before start date."
        else:
            error = None

        simple_price: float | None = None
        if error is None and simple_price_text is not None:
            try:
                simple_price = float(simple_price_text)
            except ValueError:
                error = "Price must be a number."

        if error:
            st.error(error)
        else:
            _save_scenario(dataclasses.replace(
                scenario, label=label, start_date=start_date, duration_days=duration_days or None, places=places or None,
            ))
            if simple_price is not None:
                _save_component(dataclasses.replace(simple_component, manual_price=simple_price))
            # Collapses the card back to view mode and flags it for one
            # green "saved" flash on the very next render — set here
            # since the expander's own key-backed state can only be
            # changed before it's instantiated again.
            st.session_state[f"node_expander_{scenario.scenario_id}"] = False
            st.session_state[f"future_just_saved_{scenario.scenario_id}"] = True
            _stop_editing_scenario()
            st.rerun()
    elif cancelled:
        _clear_scenario_edit_widget_state(scenario.scenario_id, components)
        _stop_editing_scenario()
        st.rerun()

    # Everything about this scenario's cost components — the live
    # checkbox/linker/price cards, and adding a new one — renders after
    # the scenario's own form, not inside it: see _render_component_controls
    # for why each of those already saves itself immediately, rather
    # than needing this scenario's Save button at all.
    if not show_simple_price_ui:
        with right_col:
            if components:
                st.markdown("**Cost components**")
                with st.container(gap="xsmall"):
                    for component in sorted(components, key=lambda c: c.component_id):
                        linked_ids = links_by_component.get(component.component_id, [])
                        _render_component_controls(component, linked_ids, priceable_df, links_all)

            with st.expander("+ Add a component"):
                with st.form(f"add_component_form_{scenario.scenario_id}", border=False), st.container(gap="xsmall"):
                    new_comp_name = st.text_input("New component name", key=new_comp_name_key)
                    new_comp_price_text = st.text_input("New component price (optional)", key=new_comp_price_key)
                    added = st.form_submit_button("Add component", use_container_width=True)

        if added:
            new_comp_price: float | None = None
            if not new_comp_name:
                error = "New component name can't be empty."
            else:
                error = None
                if new_comp_price_text:
                    try:
                        new_comp_price = float(new_comp_price_text)
                    except ValueError:
                        error = "New component's price must be a number."

            if error:
                st.error(error)
            else:
                all_components = routes.load_cost_components(DB_DIR)
                new_component = routes.CostComponent(
                    component_id=_next_id(all_components, "component_id"), scenario_id=scenario.scenario_id,
                    name=new_comp_name,
                    cost_source="fixed" if new_comp_price is not None else "estimate",
                    manual_price=new_comp_price or 0.0,
                    budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=None,
                )
                routes.save_cost_components(all_components + [new_component], DB_DIR)
                # Bumps the generation (see new_comp_gen_key above)
                # rather than popping the plain key, so this field
                # reliably shows blank next render instead of relying on
                # a popped value taking visible effect.
                st.session_state[new_comp_gen_key] = new_comp_gen + 1
                st.rerun()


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
    scenario: routes.Scenario, cost: dict, components_all: list[routes.CostComponent],
    links_by_component: dict[int, list[int]], priceable_df, links_all: list[routes.TransactionLink],
) -> None:
    """
    One self-contained box: the scenario's label, its total cost (green
    — it's money), and a small ✕ delete share the top row, then an
    expander (its own label leads with the scenario's date, not a bare
    position number) whose own click-to-open/close IS the "click a node
    to see its details" interaction. Expanding shows a read-only view by
    default; the ✎ button switches that same spot into the editable
    form. Takes every component in the route (not just this scenario's
    own) because switching which scenario is being edited needs to reach
    into whichever scenario was previously active — see
    _start_editing_scenario.
    """

    components = [c for c in components_all if c.scenario_id == scenario.scenario_id]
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

            if _editing_scenario_id() == scenario.scenario_id:
                _render_scenario_edit(scenario, components, links_by_component, priceable_df, links_all)
            else:
                if st.button("✎ Edit", key=f"node_edit_{scenario.scenario_id}"):
                    _start_editing_scenario(scenario.scenario_id, components_all)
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
    # it is "add what you need," not "fill in 4 boxes immediately." Starts
    # "fixed" (not "estimate") so its Price field is open right away —
    # "Price unknown" is something the user opts into, not the default.
    all_components = routes.load_cost_components(DB_DIR)
    starter_name = routes.DEFAULT_COMPONENT_NAMES[DEFAULT_NEW_SCENARIO_TYPE][0]
    new_component = routes.CostComponent(
        component_id=_next_id(all_components, "component_id"), scenario_id=new_scenario_id,
        name=starter_name, cost_source="fixed", manual_price=0.0,
        budget_cost=0.0, comfort_cost=0.0, luxury_cost=0.0, researched_date=None,
    )
    routes.save_cost_components(all_components + [new_component], DB_DIR)

    st.session_state[f"node_expander_{new_scenario_id}"] = True
    _start_editing_scenario(new_scenario_id, all_components + [new_component])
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

# How much wider than a normal node column the centered edit card gets —
# most of a full fence-post row's width (same total as row_widths below),
# with the small leftover split evenly into the two spacer columns on
# either side so it's actually centered, not pinned to one edge. Wide
# enough for the edit form's own internal two-column layout (see
# _render_scenario_edit) to have real room on each side, not just double
# a normal node.
EDIT_NODE_WIDTH = NODE_WIDTH * 3.5
EDIT_SPACER_WIDTH = 0.85


def _resolve_editing_scenario(scenarios_list: list[routes.Scenario]) -> routes.Scenario | None:
    """
    The one scenario (if any) currently in edit mode — looked up by the
    single active id from _editing_scenario_id (see
    _start_editing_scenario for why there's only ever one). None if
    nothing's being edited, or if the previously-active id no longer
    matches any scenario in this route (e.g. it was just deleted).
    """

    editing_id = _editing_scenario_id()
    if editing_id is None:
        return None
    return next((s for s in scenarios_list if s.scenario_id == editing_id), None)


def _render_editing_scenario_section(
    scenario: routes.Scenario, cost: dict, components_all: list[routes.CostComponent],
    links_by_component: dict[int, list[int]], priceable_df, links_all: list[routes.TransactionLink],
) -> None:
    """
    The scenario being edited, alone in its own row — double-width and
    horizontally centered via equal spacer columns on either side, with
    nothing else sharing the row — rather than squeezed into its normal
    fence-post slot, where its full edit form (Label, dates, every cost
    component) would force the card to stay slim and just grow tall.
    """

    _, center_col, _ = st.columns([EDIT_SPACER_WIDTH, EDIT_NODE_WIDTH, EDIT_SPACER_WIDTH])
    with center_col:
        _render_scenario_card(scenario, cost, components_all, links_by_component, priceable_df, links_all)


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

    Whichever scenario (if any) is currently being edited is pulled out
    of this grid and rendered in its own full-width centered row at
    EDIT_NODE_WIDTH (most of a full row's width) — see
    _render_editing_scenario_section — but *in place*: every row that
    came entirely before its row renders untouched above it, then the
    dedicated row, then every remaining scenario reflows into fresh
    NODES_PER_ROW rows below, starting right where it left off — rather
    than the edited scenario jumping to the very top of the whole grid
    regardless of where it actually sits in the route. Since it's simply
    absent from the list once removed, its former left/right neighbors
    become adjacent and the existing fence-post math naturally places a
    single "+" in the gap it left behind within each of those two
    sub-sequences — no per-neighbor special-casing needed. Reappearing
    in its normal slot (and the grid reflowing back to fill the gap)
    once editing ends is this same mechanism in reverse.
    """

    st.markdown(NODE_CARD_CSS, unsafe_allow_html=True)

    editing_scenario = _resolve_editing_scenario(scenarios_list)
    editing_cost = None
    dedicated_row_start = None
    if editing_scenario is not None:
        cost_by_id = {s.scenario_id: c for s, c in zip(scenarios_list, scenario_costs)}
        editing_cost = cost_by_id[editing_scenario.scenario_id]
        # The row the edited scenario originally fell in (rounded down to
        # a NODES_PER_ROW boundary) — everything in or after that row
        # reflows; everything before it is untouched by the removal.
        original_index = scenarios_list.index(editing_scenario)
        dedicated_row_start = (original_index // NODES_PER_ROW) * NODES_PER_ROW

        remaining = [
            (s, c) for s, c in zip(scenarios_list, scenario_costs) if s.scenario_id != editing_scenario.scenario_id
        ]
        scenarios_list = [s for s, _ in remaining]
        scenario_costs = [c for _, c in remaining]

    def _render_dedicated_row() -> None:
        if dedicated_row_start:  # there's at least one untouched row above it
            st.divider()
        _render_editing_scenario_section(
            editing_scenario, editing_cost, components_all, links_by_component, priceable_df, links_all,
        )
        st.divider()

    if not scenarios_list:
        if editing_scenario is not None:
            _render_dedicated_row()
        else:
            columns = st.columns(3)
            with columns[0]:
                _render_add_scenario_tile(route, None, None, standalone=True)
        return

    row_widths = [PLUS_WIDTH] + [NODE_WIDTH, PLUS_WIDTH] * NODES_PER_ROW
    dedicated_row_rendered = editing_scenario is None

    for row_start in range(0, len(scenarios_list), NODES_PER_ROW):
        if not dedicated_row_rendered and row_start == dedicated_row_start:
            _render_dedicated_row()
            dedicated_row_rendered = True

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
                _render_scenario_card(scenario, cost, components_all, links_by_component, priceable_df, links_all)
            with plus_col:
                right_neighbor = scenarios_list[global_i + 1] if global_i + 1 < len(scenarios_list) else None
                _render_add_scenario_tile(route, scenario, right_neighbor)

    # The edited scenario was in the last (possibly partial) row — the
    # loop above never reached a row_start equal to dedicated_row_start
    # because the list is now one item shorter, so render it here instead.
    if not dedicated_row_rendered:
        _render_dedicated_row()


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

    extra_rates = fx.load_cache(DB_DIR)
    scenario_costs = []
    for scenario in scenarios_list:
        comps = [c for c in components_all if c.scenario_id == scenario.scenario_id]
        scenario_costs.append(routes.scenario_cost(comps, links_by_component, priceable_df, extra_rates))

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
    _render_live_graph_section(route, scenarios_list, components_all, links_by_component, priceable_df, extra_rates)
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
