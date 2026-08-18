import os
import sys
from pathlib import Path

# streamlit run adds this file's own directory (src/ui/) to sys.path, not the
# repo root, so `src.*` imports fail unless we add the root ourselves.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

from src.db import storage
from src.domain import phases
from src.pipelines import ingestAll
from src.reports import phase_summary

# Overridable via SPOTON_DB_DIR so tests can point this at an isolated
# tmp_path instead of the real local db/.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))

# Fixed palette cycled across whatever phases exist, so the UI generalizes
# to any number of phases rather than being hardcoded to "Thailand".
PALETTE = ["#F94144", "#F3722C", "#F9C74F", "#90BE6D", "#43AA8B", "#577590", "#277DA1"]
NO_PHASE_COLOR = "#B0B0B0"

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def _period_label(statement_period: str) -> str:
    year, month = statement_period.split("-")
    return f"{MONTH_NAMES[int(month) - 1]} {year}"


def _phase_color(phase_id: int, phases_list: list[phases.Phase]) -> str:
    """Palette color for phase_id, cycling if there are more phases than palette colors; a fixed gray for "No phase"."""

    if phase_id == 0:
        return NO_PHASE_COLOR

    phase_ids = sorted({p.phase_id for p in phases_list})
    if phase_id not in phase_ids:
        return NO_PHASE_COLOR

    return PALETTE[phase_ids.index(phase_id) % len(PALETTE)]


def _load_data(db_dir):
    """Loads active transactions with overrides overlaid and their provider_id/statement_period restored, sorted by date."""

    phases.ensure_seeded(db_dir)

    active_df = storage.load_active_transactions(db_dir)
    _, imports_df = storage.load(db_dir)
    phases_list = phases.load_phases(db_dir)
    overrides = phases.load_overrides(db_dir)

    effective_df = phases.apply_overrides(active_df, imports_df, overrides, phases_list)
    # apply_overrides drops provider_id/statement_period after using them
    # internally; the UI needs them again to write new overrides.
    effective_df = effective_df.merge(
        imports_df[["import_id", "provider_id", "statement_period"]],
        on="import_id",
        how="left",
    )
    effective_df = effective_df.sort_values("date").reset_index(drop=True)

    return effective_df, phases_list


def _render_summary(effective_df, phases_list):
    """Grand total + one row per phase."""

    summary = phase_summary.summarize_by_phase(effective_df, phases_list)

    st.metric("Total spent (assigned to a phase)", f"{summary['total_nis']:,.2f} NIS")
    if summary["unresolved_count"]:
        st.caption(f"{summary['unresolved_count']} transaction(s) excluded: no exchange rate available")

    if not summary["phases"]:
        return

    st.markdown("**By phase**")
    sorted_phases = sorted(summary["phases"], key=lambda p: p["start_date"], reverse=True)
    for phase_stat in sorted_phases:
        cols = st.columns([0.3, 3, 3, 2])
        color = _phase_color(phase_stat["phase_id"], phases_list)
        cols[0].markdown(f'<span style="color:{color};">●</span>', unsafe_allow_html=True)
        cols[1].write(phase_stat["name"])
        cols[2].write(f"{phase_stat['start_date'].isoformat()} – {phase_stat['end_date'].isoformat()}")
        total_label = f"{phase_stat['total_nis']:,.2f} NIS"
        if phase_stat["excluded_count"]:
            # Without this, a phase whose total looks "too low" gives no
            # visible clue that transactions are being silently dropped
            # for lacking a resolvable exchange rate — the grand-total
            # caption above only reports this in aggregate, not per phase.
            total_label += f" ⚠️ {phase_stat['excluded_count']} unresolved"
        cols[3].write(total_label)


MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Scopes font-size rules to just the month-picker buttons via Streamlit's
# key-based container CSS classes (st-key-<key>) — a supported, stable
# way to style specific widgets, not fragile DOM scraping. Every month
# button's wrapping container key starts with "monthbtn_"; the currently
# selected one additionally starts with "monthbtn_sel_", so it gets the
# larger/bolder rule on top of the shared one. Color comes from st.button's
# native type="primary" (theme accent) vs "secondary", not custom CSS, so
# it stays correct in both light and dark themes.
MONTH_PICKER_CSS = """
<style>
div[class*="st-key-monthbtn_"] button { font-size: 1rem; }
div[class*="st-key-monthbtn_sel_"] button { font-size: 1.5rem; font-weight: 700; }
</style>
"""


def _periods_by_year(available_periods: list[str]) -> dict[int, list[int]]:
    by_year: dict[int, list[int]] = {}
    for period in available_periods:
        year_str, month_str = period.split("-")
        by_year.setdefault(int(year_str), []).append(int(month_str))
    for months in by_year.values():
        months.sort()
    return by_year


def _render_month_picker(effective_df) -> str | None:
    """
    A year row («/» navigation, each disabled at its respective end)
    followed by a row of that year's available months — the selected
    month rendered larger and in the accent color via MONTH_PICKER_CSS —
    replacing an endless single list. The selection lives in
    st.session_state so it survives reruns (e.g. after editing a
    transaction's phase) instead of resetting on every interaction.
    """

    if effective_df.empty:
        return None

    available_periods = sorted(effective_df["date"].dt.strftime("%Y-%m").unique())
    by_year = _periods_by_year(available_periods)
    years = sorted(by_year.keys())

    if "review_year" not in st.session_state or st.session_state.review_year not in years:
        st.session_state.review_year = years[-1]
    year = st.session_state.review_year

    months_this_year = by_year[year]
    if "review_month" not in st.session_state or st.session_state.review_month not in months_this_year:
        st.session_state.review_month = months_this_year[-1]
    month = st.session_state.review_month

    st.markdown(MONTH_PICKER_CSS, unsafe_allow_html=True)

    col_prev, col_year, col_next = st.columns([1, 4, 1])
    with col_prev:
        if st.button("«", disabled=(year == years[0]), key="prev_year"):
            st.session_state.review_year = years[years.index(year) - 1]
            st.rerun()
    with col_year:
        st.markdown(f"<h3 style='text-align:center;margin:0;'>{year}</h3>", unsafe_allow_html=True)
    with col_next:
        if st.button("»", disabled=(year == years[-1]), key="next_year"):
            st.session_state.review_year = years[years.index(year) + 1]
            st.rerun()

    month_cols = st.columns(len(months_this_year))
    for col, m in zip(month_cols, months_this_year):
        is_selected = m == month
        with col:
            with st.container(key=f"monthbtn_{'sel' if is_selected else 'opt'}_{year}_{m}"):
                if st.button(
                    MONTH_ABBR[m - 1],
                    key=f"monthpick_{year}_{m}",
                    type="primary" if is_selected else "secondary",
                    use_container_width=True,
                ):
                    st.session_state.review_month = m
                    st.rerun()

    return f"{year}-{month:02d}"


def _render_transaction_rows(effective_df, phases_list):
    """One row per transaction with a phase selectbox; changing it writes an override immediately and reruns the page."""

    phase_options = {0: "No phase"}
    phase_options.update({p.phase_id: p.name for p in phases_list})
    option_ids = list(phase_options.keys())

    header = st.columns([1.5, 3.5, 2, 0.5, 2.5])
    header[0].markdown("**Date**")
    header[1].markdown("**Business**")
    header[2].markdown("**Charged**")
    header[3].markdown("")
    header[4].markdown("**Phase**")

    for _, row in effective_df.iterrows():
        cols = st.columns([1.5, 3.5, 2, 0.5, 2.5])
        cols[0].write(row["date"].date().isoformat())
        cols[1].write(row["business_name"])
        cols[2].write(f"{row['charged_amount']:.2f} {row['charged_currency']}")

        current_phase_id = int(row["phase_id"])
        color = _phase_color(current_phase_id, phases_list)
        cols[3].markdown(f'<span style="color:{color};">●</span>', unsafe_allow_html=True)

        default_index = option_ids.index(current_phase_id) if current_phase_id in option_ids else 0
        selected_phase_id = cols[4].selectbox(
            "phase",
            options=option_ids,
            index=default_index,
            format_func=lambda pid: phase_options[pid],
            key=f"phase_{row['transaction_id']}",
            label_visibility="collapsed",
        )

        if selected_phase_id != current_phase_id:
            target_project_id = 0
            if selected_phase_id != 0:
                target_project_id = next(
                    p.project_id for p in phases_list if p.phase_id == selected_phase_id
                )

            phases.upsert_override(
                DB_DIR,
                provider_id=int(row["provider_id"]),
                statement_period=row["statement_period"],
                source_row_number=int(row["source_row_number"]),
                project_id=target_project_id,
                phase_id=selected_phase_id,
            )
            st.rerun()


@st.dialog("Phase added")
def _render_phase_added_dialog(details: dict):
    # dismissible=True is the st.dialog default, so clicking outside the
    # modal (or the "X", or Escape) already closes it with no extra code.
    st.success(f"'{details['name']}' was added")
    st.write(f"**Project:** {details['project_name']}")
    st.write(f"**Dates:** {details['start_date']} → {details['end_date']}")


def _render_add_phase_form(phases_list):
    projects = phases.load_projects(DB_DIR)
    project_options = {p.project_id: p.name for p in projects}

    st.subheader("Add a new phase")

    if not project_options:
        st.info("Add a project first.")
        return

    with st.form("add_phase_form", clear_on_submit=True):
        name = st.text_input("Phase name", key="new_phase_name")
        project_id = st.selectbox(
            "Project", options=list(project_options.keys()),
            format_func=lambda pid: project_options[pid], key="new_phase_project_id",
        )
        start = st.date_input("Start date", key="new_phase_start")
        end = st.date_input("End date", key="new_phase_end")
        submitted = st.form_submit_button("Add phase")

        if submitted and name:
            next_phase_id = max((p.phase_id for p in phases_list), default=0) + 1
            new_phase = phases.Phase(
                phase_id=next_phase_id, project_id=project_id, name=name,
                start_date=start, end_date=end,
            )
            phases.save_phases(phases_list + [new_phase], DB_DIR)

            # Each transaction row's phase selectbox (key f"phase_{id}")
            # persists its selection across reruns independently of the
            # freshly recomputed phase_id it's given as `index=` — adding
            # a phase changes some rows' recomputed phase_id without the
            # widget's own remembered value following along. Left alone,
            # _render_transaction_rows would then see the widget's stale
            # value differ from the new phase_id, wrongly read that as
            # the user manually clearing the phase, and silently write a
            # (0, 0) "explicitly unassigned" override — corrupting
            # exactly the rows this new phase was meant to cover, and
            # requiring a full page reload (which wipes session_state) to
            # even notice the phase had changed. Deleting these widget
            # keys forces every row to reinitialize from the recomputed
            # value on the next rerun, so the new phase is reflected
            # immediately and correctly.
            for key in list(st.session_state.keys()):
                if key.startswith("phase_") and key.rsplit("_", 1)[-1].isdigit():
                    del st.session_state[key]

            # Stashed in session_state and shown after the rerun (rather
            # than inline here) so the success dialog survives the rerun
            # that clear_on_submit triggers to reset the form's fields.
            st.session_state["phase_added_details"] = {
                "name": new_phase.name,
                "project_name": project_options[project_id],
                "start_date": new_phase.start_date.isoformat(),
                "end_date": new_phase.end_date.isoformat(),
            }
            st.rerun()


def _render_add_project_form():
    projects = phases.load_projects(DB_DIR)

    st.subheader("Add a new project")

    with st.form("add_project_form"):
        name = st.text_input("Project name", key="new_project_name")
        start = st.date_input("Project start date", key="new_project_start")
        end = st.date_input("Project end date", key="new_project_end")
        submitted = st.form_submit_button("Add project")

        if submitted and name:
            next_project_id = max((p.project_id for p in projects), default=0) + 1
            new_project = phases.Project(
                project_id=next_project_id, name=name, start_date=start, end_date=end,
            )
            phases.save_projects(projects + [new_project], DB_DIR)
            st.success(f"Added project '{name}'")
            st.rerun()


def main():
    st.set_page_config(page_title="Phase Review", layout="wide")
    st.title("Transaction Phase Review")

    # Popped (not just read) so the dialog only opens once, right after
    # the rerun that follows a successful "Add phase" submit, and doesn't
    # reopen on every subsequent rerun of the page.
    if "phase_added_details" in st.session_state:
        _render_phase_added_dialog(st.session_state.pop("phase_added_details"))

    effective_df, phases_list = _load_data(DB_DIR)

    _render_summary(effective_df, phases_list)
    st.divider()

    selected_period = _render_month_picker(effective_df)
    if selected_period is None:
        st.caption("No active transactions yet.")
    else:
        month_df = effective_df[effective_df["date"].dt.strftime("%Y-%m") == selected_period]
        st.caption(f"{len(month_df)} transaction(s) in {_period_label(selected_period)}")
        _render_transaction_rows(month_df, phases_list)

    st.divider()
    _render_add_phase_form(phases_list)
    _render_add_project_form()


main()
