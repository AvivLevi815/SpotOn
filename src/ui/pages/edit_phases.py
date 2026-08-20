import os
import sys
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import streamlit as st

from src.domain import phases
from src.pipelines import ingestAll
from src.ui import widgets

# Overridable via SPOTON_DB_DIR so tests can point this at an isolated
# tmp_path instead of the real local db/.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))


def main():
    st.title("Edit Phases")

    # Stashed in session_state and shown after the rerun that follows a
    # successful save (rather than inline right before it), since
    # st.success() called immediately before st.rerun() in the same run
    # never actually reaches the browser — the rerun aborts that render
    # pass first. Popped so it only shows once, not on every later rerun.
    if "phase_edited_message" in st.session_state:
        st.success(st.session_state.pop("phase_edited_message"))

    phases.ensure_seeded(DB_DIR)
    phases_list = phases.load_phases(DB_DIR)
    projects = phases.load_projects(DB_DIR)
    project_options = {p.project_id: p.name for p in projects}

    if not phases_list:
        st.info("No phases yet — add one from the Home page first.")
        return

    phase_options = {p.phase_id: p.name for p in phases_list}
    # Outside the form so switching phases reruns immediately and the
    # fields below refresh to that phase's own current values — a form's
    # contents only re-evaluate their displayed defaults on submit.
    selected_phase_id = st.selectbox(
        "Phase", options=list(phase_options.keys()), format_func=lambda pid: phase_options[pid],
        key="edit_phase_selector",
    )
    selected_phase = next(p for p in phases_list if p.phase_id == selected_phase_id)

    # Keyed by phase id so switching phases always seeds fresh from that
    # phase's own values rather than carrying over another phase's
    # in-progress edits via a stale, reused widget key.
    with st.form(f"edit_phase_form_{selected_phase_id}"):
        name = st.text_input("Phase name", value=selected_phase.name, key=f"edit_phase_name_{selected_phase_id}")
        project_id = st.selectbox(
            "Project", options=list(project_options.keys()),
            format_func=lambda pid: project_options[pid],
            index=list(project_options.keys()).index(selected_phase.project_id),
            key=f"edit_phase_project_{selected_phase_id}",
        )
        start = st.date_input("Start date", value=selected_phase.start_date, key=f"edit_phase_start_{selected_phase_id}")
        end = st.date_input("End date", value=selected_phase.end_date, key=f"edit_phase_end_{selected_phase_id}")
        submitted = st.form_submit_button("Save changes", type="primary")

        if submitted and name and start > end:
            st.error("Start date must be on or before end date.")
        elif submitted and name:
            dates_changed = start != selected_phase.start_date or end != selected_phase.end_date
            updated_phase = phases.Phase(
                phase_id=selected_phase_id, project_id=project_id, name=name,
                start_date=start, end_date=end,
            )
            updated_list = [updated_phase if p.phase_id == selected_phase_id else p for p in phases_list]
            phases.save_phases(updated_list, DB_DIR)

            if dates_changed:
                # Transaction phase assignment is recomputed fresh from
                # phases_list on every load (see docs/decisions/2026-08-18),
                # so changing a phase's dates alone already reallocates
                # transactions accordingly — no re-ingestion needed. But
                # the review page's per-row phase selectboxes cache their
                # own prior value across reruns (session_state is shared
                # across every page in this app), so without this they'd
                # misread the reallocation as a manual user edit and
                # silently overwrite it — see docs/decisions/2026-08-19.
                widgets.clear_phase_row_widget_state()

            st.session_state["phase_edited_message"] = f"'{name}' updated."
            st.rerun()


main()
