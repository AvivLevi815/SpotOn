import os
import sys
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import streamlit as st

from src.db import storage
from src.domain import phases, sub_phases
from src.pipelines import ingestAll
from src.ui import widgets

# Overridable via SPOTON_DB_DIR so tests can point this at an isolated
# tmp_path instead of the real local db/.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))


def _load_effective_transactions(db_dir: Path):
    """
    Active transactions with phase and sub-phase overrides applied, plus
    provider_id/statement_period restored so new allocations can be
    written. Self-contained rather than imported from review_app.py —
    pages in this codebase don't share render/load helpers across files
    (see edit_phases.py, which does its own thing too).
    """

    active_df = storage.load_active_transactions(db_dir)
    _, imports_df = storage.load(db_dir)
    phases_list = phases.load_phases(db_dir)
    overrides = phases.load_overrides(db_dir)

    effective_df = phases.apply_overrides(active_df, imports_df, overrides, phases_list)
    effective_df = effective_df.merge(
        imports_df[["import_id", "provider_id", "statement_period"]],
        on="import_id",
        how="left",
    )

    sub_phases_list = sub_phases.load_sub_phases(db_dir)
    sub_phase_override_map = sub_phases.load_sub_phase_overrides(db_dir)
    effective_df = sub_phases.apply_sub_phase_overrides(effective_df, sub_phase_override_map, sub_phases_list)

    return effective_df.sort_values("date").reset_index(drop=True)


@st.dialog("Delete sub-phase?")
def _confirm_delete_sub_phase_dialog(sub_phase: sub_phases.SubPhase) -> None:
    st.write(
        f"Delete **{sub_phase.name}**? Transactions allocated to it simply "
        f"become unallocated — nothing about them, the parent phase, or any "
        f"other sub-phase is changed."
    )
    col_cancel, col_delete = st.columns(2)
    if col_cancel.button("Cancel", key=f"cancel_delete_subphase_{sub_phase.sub_phase_id}", use_container_width=True):
        st.rerun()
    if col_delete.button(
        "Delete", key=f"confirm_delete_subphase_{sub_phase.sub_phase_id}", type="primary", use_container_width=True,
    ):
        sub_phases.delete_sub_phase(DB_DIR, sub_phase.sub_phase_id)
        widgets.clear_sub_phase_row_widget_state()
        st.session_state["subphase_deleted_message"] = f"'{sub_phase.name}' deleted."
        st.rerun()


def _sorted_by_start_date_desc(sub_phases_list: list) -> list:
    """Newest start date first, oldest at the bottom — a sub-phase with no start date at all sorts last, since there's no date to rank it by."""

    dated = sorted((sp for sp in sub_phases_list if sp.start_date is not None), key=lambda sp: sp.start_date, reverse=True)
    undated = [sp for sp in sub_phases_list if sp.start_date is None]
    return dated + undated


def _render_sub_phase_list(phase_sub_phases: list) -> None:
    if not phase_sub_phases:
        st.caption("No sub-phases yet for this phase.")
        return

    for sp in phase_sub_phases:
        cols = st.columns([3, 3, 1])
        cols[0].write(sp.name)
        start_label = sp.start_date.isoformat() if sp.start_date else "—"
        end_label = sp.end_date.isoformat() if sp.end_date else "—"
        cols[1].write(f"{start_label} → {end_label}")
        if cols[2].button("Delete", key=f"delete_subphase_{sp.sub_phase_id}"):
            _confirm_delete_sub_phase_dialog(sp)


def _render_add_sub_phase_form(selected_phase: phases.Phase, all_sub_phases: list) -> None:
    st.subheader("Add a new sub-phase")

    with st.form("add_subphase_form", clear_on_submit=True):
        name = st.text_input("Sub-phase name", key="new_subphase_name")
        start = st.date_input("Start date (optional)", value=None, key="new_subphase_start")
        end = st.date_input("End date (optional)", value=None, key="new_subphase_end")
        submitted = st.form_submit_button("Add sub-phase")

        error = sub_phases.validate_dates(selected_phase, start, end) if submitted and name else None

        if submitted and name and error:
            st.error(error)
        elif submitted and name:
            next_id = max((sp.sub_phase_id for sp in all_sub_phases), default=0) + 1
            new_sub_phase = sub_phases.SubPhase(
                sub_phase_id=next_id, phase_id=selected_phase.phase_id, name=name,
                start_date=start, end_date=end,
            )
            sub_phases.save_sub_phases(all_sub_phases + [new_sub_phase], DB_DIR)

            # Auto-assignment only fires here, at creation, and only when
            # both dates are set — never on an edit of an existing
            # sub-phase's dates (see sub_phases.auto_assign_transactions_in_range).
            assigned_count = 0
            if start is not None and end is not None:
                effective_df = _load_effective_transactions(DB_DIR)
                assigned_count = sub_phases.auto_assign_transactions_in_range(DB_DIR, new_sub_phase, effective_df)

            # Required, not just hygiene, here: auto-assignment can flip
            # many rows' sub_phase_id from 0 to a real id in one bulk
            # write the user never touched via those rows' own
            # selectboxes — see widgets.clear_sub_phase_row_widget_state's
            # docstring for why that specifically needs clearing.
            widgets.clear_sub_phase_row_widget_state()

            message = f"'{name}' added."
            if assigned_count:
                message += (
                    f" {assigned_count} transaction(s) in range were auto-assigned to it — "
                    f"check any transition days shared with another sub-phase, which were left untouched."
                )
            st.session_state["subphase_added_message"] = message
            st.rerun()


def _render_edit_sub_phase_form(selected_phase: phases.Phase, phase_sub_phases: list) -> None:
    if not phase_sub_phases:
        return

    st.subheader("Edit a sub-phase")

    sub_phase_options = {sp.sub_phase_id: sp.name for sp in phase_sub_phases}
    # Outside the form so switching sub-phases reruns immediately and the
    # fields below refresh to that sub-phase's own current values.
    selected_sub_phase_id = st.selectbox(
        "Sub-phase", options=list(sub_phase_options.keys()), format_func=lambda spid: sub_phase_options[spid],
        key="edit_subphase_selector",
    )
    selected_sub_phase = next(sp for sp in phase_sub_phases if sp.sub_phase_id == selected_sub_phase_id)

    # Keyed by sub_phase_id so switching selection always seeds fresh
    # rather than carrying over another sub-phase's in-progress edit via
    # a stale, reused widget key.
    with st.form(f"edit_subphase_form_{selected_sub_phase_id}"):
        name = st.text_input(
            "Sub-phase name", value=selected_sub_phase.name, key=f"edit_subphase_name_{selected_sub_phase_id}",
        )
        start = st.date_input(
            "Start date (optional)", value=selected_sub_phase.start_date,
            key=f"edit_subphase_start_{selected_sub_phase_id}",
        )
        end = st.date_input(
            "End date (optional)", value=selected_sub_phase.end_date,
            key=f"edit_subphase_end_{selected_sub_phase_id}",
        )
        submitted = st.form_submit_button("Save changes", type="primary")

        error = sub_phases.validate_dates(selected_phase, start, end) if submitted and name else None

        if submitted and name and error:
            st.error(error)
        elif submitted and name:
            all_sub_phases = sub_phases.load_sub_phases(DB_DIR)
            updated_sub_phase = sub_phases.SubPhase(
                sub_phase_id=selected_sub_phase_id, phase_id=selected_phase.phase_id, name=name,
                start_date=start, end_date=end,
            )
            updated_list = [
                updated_sub_phase if sp.sub_phase_id == selected_sub_phase_id else sp for sp in all_sub_phases
            ]
            # No auto-(re)assignment and no widget-state clearing here:
            # unlike creation, editing a sub-phase's dates never changes
            # any transaction's allocation — allocation is override-only,
            # not recomputed from a sub-phase's date range.
            sub_phases.save_sub_phases(updated_list, DB_DIR)

            st.session_state["subphase_edited_message"] = f"'{name}' updated."
            st.rerun()


def _render_allocate_transactions(selected_phase: phases.Phase, phase_sub_phases: list) -> None:
    st.subheader("Allocate transactions")

    effective_df = _load_effective_transactions(DB_DIR)
    phase_df = effective_df[effective_df["phase_id"] == selected_phase.phase_id]

    if phase_df.empty:
        st.caption("No transactions in this phase yet.")
        return

    sub_phase_options = {0: "—"}
    sub_phase_options.update({sp.sub_phase_id: sp.name for sp in phase_sub_phases})
    option_ids = list(sub_phase_options.keys())

    header = st.columns([1.3, 3, 1.8, 2.4])
    header[0].markdown("**Date**")
    header[1].markdown("**Business**")
    header[2].markdown("**Charged**")
    header[3].markdown("**Sub-phase**")

    for _, row in phase_df.iterrows():
        cols = st.columns([1.3, 3, 1.8, 2.4])
        cols[0].write(row["date"].date().isoformat())
        cols[1].write(row["business_name"])
        cols[2].write(f"{row['charged_amount']:.2f} {row['charged_currency']}")

        current_sub_phase_id = int(row["sub_phase_id"])
        default_index = option_ids.index(current_sub_phase_id) if current_sub_phase_id in option_ids else 0
        # Same key namespace (f"subphase_{transaction_id}") as the Review
        # App's own sub-phase selectbox — session_state is shared across
        # every page in this app, so this is intentional, not incidental.
        selected_sub_phase_id = cols[3].selectbox(
            "sub-phase",
            options=option_ids,
            index=default_index,
            format_func=lambda spid: sub_phase_options[spid],
            key=f"subphase_{row['transaction_id']}",
            label_visibility="collapsed",
        )

        if selected_sub_phase_id != current_sub_phase_id:
            if selected_sub_phase_id == 0:
                sub_phases.delete_sub_phase_override(
                    DB_DIR,
                    provider_id=int(row["provider_id"]),
                    statement_period=row["statement_period"],
                    source_row_number=int(row["source_row_number"]),
                )
            else:
                sub_phases.upsert_sub_phase_override(
                    DB_DIR,
                    provider_id=int(row["provider_id"]),
                    statement_period=row["statement_period"],
                    source_row_number=int(row["source_row_number"]),
                    sub_phase_id=selected_sub_phase_id,
                )
            st.rerun()


def main():
    st.title("Manage Sub-Phases")

    # Popped (not just read), and stashed the same way review_app.py and
    # edit_phases.py do, since a bare st.success() called right before
    # st.rerun() in the same run never reaches the browser.
    for key in ("subphase_added_message", "subphase_edited_message", "subphase_deleted_message"):
        if key in st.session_state:
            st.success(st.session_state.pop(key))

    phases.ensure_seeded(DB_DIR)
    # Newest start date first — phases.csv's own row order doesn't follow
    # start_date, so without this the dropdown's default (index 0, since
    # none is passed below) would just be whatever phase happened to be
    # seeded or added first, not the one most relevant to a trip in
    # progress (its furthest-out, most-recently-started phase).
    phases_list = sorted(phases.load_phases(DB_DIR), key=lambda p: p.start_date, reverse=True)

    if not phases_list:
        st.info("No phases yet — add one from the Home page first.")
        return

    phase_options = {p.phase_id: p.name for p in phases_list}
    # Outside any form so switching phase immediately refreshes the
    # sub-phase list and every form's displayed defaults below.
    selected_phase_id = st.selectbox(
        "Phase", options=list(phase_options.keys()), format_func=lambda pid: phase_options[pid],
        key="manage_subphases_phase_selector",
    )
    selected_phase = next(p for p in phases_list if p.phase_id == selected_phase_id)

    all_sub_phases = sub_phases.load_sub_phases(DB_DIR)
    phase_sub_phases = _sorted_by_start_date_desc([sp for sp in all_sub_phases if sp.phase_id == selected_phase_id])

    st.subheader(f"Sub-phases in {selected_phase.name}")
    _render_sub_phase_list(phase_sub_phases)

    st.divider()
    _render_add_sub_phase_form(selected_phase, all_sub_phases)

    st.divider()
    _render_edit_sub_phase_form(selected_phase, phase_sub_phases)

    st.divider()
    _render_allocate_transactions(selected_phase, phase_sub_phases)


main()
