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
from src.reports import phase_report, phase_summary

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

    effective_df = phases.apply_overrides(active_df, imports_df, overrides)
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
    """Grand total + one row per phase, each with an on-demand expander for the detailed phase_report() breakdown."""

    summary = phase_summary.summarize_by_phase(effective_df, phases_list)

    st.metric("Total spent (assigned to a phase)", f"{summary['total_nis']:,.2f} NIS")
    if summary["unresolved_count"]:
        st.caption(f"{summary['unresolved_count']} transaction(s) excluded: no exchange rate available")

    if not summary["phases"]:
        return

    st.markdown("**By phase**")
    for phase_stat in summary["phases"]:
        cols = st.columns([0.3, 3, 3, 2])
        color = _phase_color(phase_stat["phase_id"], phases_list)
        cols[0].markdown(f'<span style="color:{color};">●</span>', unsafe_allow_html=True)
        cols[1].write(phase_stat["name"])
        cols[2].write(f"{phase_stat['start_date'].isoformat()} – {phase_stat['end_date'].isoformat()}")
        cols[3].write(f"{phase_stat['total_nis']:,.2f} NIS")

        # Detailed per-currency breakdown, computed on demand rather than
        # for every phase up front — the only place this level of detail
        # is reachable now that there's no CLI workflow to run it from.
        with st.expander(f"Details: {phase_stat['name']}"):
            detail = phase_report.phase_report(DB_DIR, phase_stat["phase_id"])
            st.write(f"Unresolved: {detail['excluded_count']}")
            st.write("By original currency:")
            st.json(detail["totals_by_original_currency"])
            st.write("By charged currency:")
            st.json(detail["totals_by_charged_currency"])


def _select_month(effective_df) -> str | None:
    """
    Renders a slider over every "YYYY-MM" that actually occurs in
    effective_df (chronological, defaulting to the most recent), rather
    than an endless single list — returns the selected period, or None if
    there are no transactions at all.
    """

    if effective_df.empty:
        return None

    available_periods = sorted(effective_df["date"].dt.strftime("%Y-%m").unique())

    if len(available_periods) == 1:
        st.caption(_period_label(available_periods[0]))
        return available_periods[0]

    return st.select_slider(
        "Month", options=available_periods, value=available_periods[-1],
        format_func=_period_label,
    )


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


def _render_add_phase_form(phases_list):
    projects = phases.load_projects(DB_DIR)
    project_options = {p.project_id: p.name for p in projects}

    st.subheader("Add a new phase")

    if not project_options:
        st.info("Add a project first.")
        return

    with st.form("add_phase_form"):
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
            st.success(f"Added phase '{name}'")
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

    effective_df, phases_list = _load_data(DB_DIR)

    _render_summary(effective_df, phases_list)
    st.divider()

    selected_period = _select_month(effective_df)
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
