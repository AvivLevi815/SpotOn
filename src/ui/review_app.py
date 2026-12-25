import os
import sys
from pathlib import Path

# streamlit run adds this file's own directory (src/ui/) to sys.path, not the
# repo root, so `src.*` imports fail unless we add the root ourselves.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st

from src.db import storage
from src.domain import amount_overrides, fx, phases, sub_phases
from src.parsers import currency as currency_module
from src.pipelines import ingestAll
from src.reports import phase_summary
from src.ui import widgets

# Overridable via SPOTON_DB_DIR so tests can point this at an isolated
# tmp_path instead of the real local db/.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))

# Fixed palette cycled across whatever phases exist, so the UI generalizes
# to any number of phases rather than being hardcoded to "Thailand".
PALETTE = ["#C45C7A", "#4A7EBB", "#BD7E22", "#7E64B8", "#6F9130", "#9C4F8F", "#1F8F86"]
NO_PHASE_COLOR = "#B5A89C"

# Every currency code the app can already recognize, for the manual
# amount-correction dialog's currency picker.
CURRENCY_OPTIONS = currency_module.ALL_CURRENCIES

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

    amount_override_map = amount_overrides.load_amount_overrides(db_dir)
    effective_df = amount_overrides.apply_amount_overrides(effective_df, amount_override_map)

    sub_phases_list = sub_phases.load_sub_phases(db_dir)
    sub_phase_override_map = sub_phases.load_sub_phase_overrides(db_dir)
    effective_df = sub_phases.apply_sub_phase_overrides(effective_df, sub_phase_override_map, sub_phases_list)

    effective_df = effective_df.sort_values("date").reset_index(drop=True)

    return effective_df, phases_list, sub_phases_list


def _render_summary(effective_df, phases_list, db_dir):
    """Grand total + one row per phase."""

    extra_rates = fx.load_cache(db_dir)
    summary = phase_summary.summarize_by_phase(effective_df, phases_list, extra_rates)

    st.metric("Total spent (assigned to a phase)", f"{summary['total_nis']:,.2f} NIS")
    if summary["unresolved_count"]:
        st.caption(f"{summary['unresolved_count']} transaction(s) excluded: {_unresolved_reason(summary['pending_count'], summary['unresolved_count'])}")

    if not summary["phases"]:
        return

    st.markdown("**By phase**")
    sorted_phases = sorted(summary["phases"], key=lambda p: p["start_date"], reverse=True)
    cards = st.container(key="phase_cards")
    for phase_stat in sorted_phases:
        cols = cards.container(key=f"phasecard_{phase_stat['phase_id']}").columns([0.3, 3, 3, 2])
        color = _phase_color(phase_stat["phase_id"], phases_list)
        cols[0].markdown(f'<span style="color:{color};">●</span>', unsafe_allow_html=True)
        cols[1].write(phase_stat["name"])
        cols[2].write(f"{phase_stat['start_date'].isoformat()} – {phase_stat['end_date'].isoformat()}")
        total_label = f"{phase_stat['total_nis']:,.2f} NIS"
        if phase_stat["excluded_count"]:
            # Without this, a phase whose total looks "too low" gives no
            # visible clue that transactions are being silently dropped —
            # either still processed by the bank or lacking a resolvable
            # exchange rate — the grand-total caption above only reports
            # this in aggregate, not per phase.
            other_count = phase_stat["excluded_count"] - phase_stat["pending_count"]
            parts = []
            if phase_stat["pending_count"]:
                parts.append(f"{phase_stat['pending_count']} processed by the bank")
            if other_count:
                parts.append(f"{other_count} unresolved")
            total_label += " ⚠️ " + ", ".join(parts)
        cols[3].write(total_label)


def _unresolved_reason(pending_count: int, unresolved_count: int) -> str:
    """Wording for the grand-total caption: distinguishes bank-pending transactions from a missing exchange rate, or both when mixed."""

    if pending_count == unresolved_count:
        return "processed by the bank"
    if pending_count == 0:
        return "no exchange rate available"
    return f"{pending_count} processed by the bank, {unresolved_count - pending_count} with no exchange rate available"


MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Scopes font-size/dimming rules to just the month-picker buttons via
# Streamlit's key-based container CSS classes (st-key-<key>) — a
# supported, stable way to style specific widgets, not fragile DOM
# scraping. Every month button's wrapping container key starts with
# "monthbtn_"; the currently selected one additionally contains "_sel_",
# so it gets the larger/bolder rule on top of the shared one. A month
# with no data for the active phase filter additionally contains
# "_empty_", getting the dimmed rule regardless of selected state — a
# month can be both "currently viewed" and "empty for this filter" at
# once if the filter changed after landing on it. Selected-state color
# comes from st.button's native type="primary" (theme accent) vs
# "secondary", not custom CSS, so it stays correct in both light and
# dark themes.
MONTH_PICKER_CSS = """
<style>
div[class*="st-key-monthbtn_"] button { font-size: 1rem; }
div[class*="st-key-monthbtn_sel_"] button { font-size: 1.5rem; font-weight: 700; }
div[class*="st-key-monthbtn_"][class*="_empty_"] button { opacity: 0.35; filter: grayscale(70%); }
</style>
"""

# Phone layout. Below 640px Streamlit stacks every column full-width, which
# turned one phase into four lines and one transaction into seven. These
# rules rearrange the same columns into compact cards instead, using the
# same st-key-<key> container hooks as MONTH_PICKER_CSS. Everything is
# inside the media query, so the laptop layout is untouched.
PHONE_CSS = """
<style>
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"] { padding-top: 3.5rem; }
  [data-testid="stMainBlockContainer"] h1 { font-size: 1.6rem; padding: 0.5rem 0; }

  .st-key-phase_cards, .st-key-txn_cards { gap: 0.5rem; }
  div[class*="st-key-phasecard_"], div[class*="st-key-txncard_"] {
    border: 1px solid #E6D5C5; border-radius: 0.75rem; padding: 0.6rem 0.75rem;
  }
  div[class*="st-key-phasecard_"] [data-testid="stHorizontalBlock"],
  div[class*="st-key-txncard_"] [data-testid="stHorizontalBlock"] {
    display: grid; gap: 0.1rem 0.5rem; align-items: center;
  }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"],
  div[class*="st-key-txncard_"] [data-testid="stColumn"],
  .st-key-month_row [data-testid="stColumn"],
  .st-key-year_row [data-testid="stColumn"] { width: auto; min-width: 0; }
  div[class*="st-key-phasecard_"] p, div[class*="st-key-txncard_"] p { margin: 0; overflow-wrap: anywhere; }
  div[class*="st-key-phasecard_"] [data-testid="stMarkdownContainer"],
  div[class*="st-key-txncard_"] [data-testid="stMarkdownContainer"] { margin-bottom: 0; }

  div[class*="st-key-phasecard_"] [data-testid="stHorizontalBlock"] {
    grid-template: "dot name total" "dot dates dates" / 0.8rem minmax(0, 1fr) fit-content(55%);
  }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"]:nth-child(1) { grid-area: dot; align-self: start; }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"]:nth-child(2) { grid-area: name; }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"]:nth-child(2) p,
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(2) p { font-weight: 600; }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"]:nth-child(3) { grid-area: dates; opacity: 0.75; }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"]:nth-child(3) p { font-size: 0.85rem; }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"]:nth-child(4) { grid-area: total; }
  div[class*="st-key-phasecard_"] [data-testid="stColumn"]:nth-child(4) p,
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(3) p { text-align: right; width: 100%; }

  .st-key-year_row [data-testid="stHorizontalBlock"] { display: grid; grid-template-columns: 3rem 1fr 3rem; align-items: center; }
  .st-key-month_row [data-testid="stHorizontalBlock"] { display: grid; grid-template-columns: repeat(4, 1fr); gap: 0.5rem; }
  .st-key-month_row div[class*="st-key-monthbtn_"] button { font-size: 1rem; padding: 0.25rem; }

  .st-key-txn_header { display: none; }
  div[class*="st-key-txncard_"] [data-testid="stHorizontalBlock"] {
    grid-template: "biz biz amount edit" "date date date edit" "dot phase sub sub" / 0.8rem minmax(0, 1fr) minmax(0, 0.8fr) 2.75rem;
  }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(1) { grid-area: date; opacity: 0.75; }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(1) p { font-size: 0.85rem; }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(2) { grid-area: biz; }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(3) { grid-area: amount; }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(4) { grid-area: edit; }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(5) { grid-area: dot; }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(6) { grid-area: phase; padding-top: 0.3rem; }
  div[class*="st-key-txncard_"] [data-testid="stColumn"]:nth-child(7) { grid-area: sub; padding-top: 0.3rem; }
}
</style>
"""

# Sentinel selectbox option value for "no phase filter" — distinct from
# phase_id 0, which means "No phase" (unassigned) and is a real,
# selectable filter target in its own right (e.g. to review transactions
# nothing has been assigned to yet).
PHASE_FILTER_ALL = "all"


def _periods_by_year(available_periods: list[str]) -> dict[int, list[int]]:
    by_year: dict[int, list[int]] = {}
    for period in available_periods:
        year_str, month_str = period.split("-")
        by_year.setdefault(int(year_str), []).append(int(month_str))
    for months in by_year.values():
        months.sort()
    return by_year


def _render_phase_filter(phases_list) -> int | None:
    """"By phase" filter above the month picker. Returns the selected phase_id, 0 for "No phase", or None for "All phases" (no filtering)."""

    options = {PHASE_FILTER_ALL: "All phases", 0: "No phase"}
    options.update({p.phase_id: p.name for p in phases_list})

    selected = st.selectbox(
        "By phase", options=list(options.keys()), format_func=lambda k: options[k],
        key="review_phase_filter",
    )

    return None if selected == PHASE_FILTER_ALL else selected


def _year_has_periods(year: int, periods: set[str]) -> bool:
    return any(period.startswith(f"{year}-") for period in periods)


def _render_month_picker(effective_df, phase_filter: int | None) -> str | None:
    """
    A year row («/» navigation, each disabled at its respective end)
    followed by a row of that year's available months — the selected
    month rendered larger and in the accent color via MONTH_PICKER_CSS —
    replacing an endless single list. The selection lives in
    st.session_state so it survives reruns (e.g. after editing a
    transaction's phase) instead of resetting on every interaction.

    The set of years/months shown is always every one with data across
    the whole dataset, regardless of phase_filter — filtering here only
    disables and dims whichever of those have no data for the selected
    phase, rather than removing them, so the calendar's shape doesn't
    shift under the user as they switch filters and the current
    position (year/month) is never reset by a filter change.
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

    if phase_filter is None:
        periods_with_phase_data = set(available_periods)
    else:
        phase_df = effective_df[effective_df["phase_id"] == phase_filter]
        periods_with_phase_data = set(phase_df["date"].dt.strftime("%Y-%m").unique())

    st.markdown(MONTH_PICKER_CSS, unsafe_allow_html=True)

    col_prev, col_year, col_next = st.container(key="year_row").columns([1, 4, 1])
    with col_prev:
        at_start = year == years[0]
        prev_year = None if at_start else years[years.index(year) - 1]
        prev_disabled = at_start or not _year_has_periods(prev_year, periods_with_phase_data)
        if st.button("«", disabled=prev_disabled, key="prev_year"):
            st.session_state.review_year = prev_year
            st.rerun()
    with col_year:
        year_color = "" if _year_has_periods(year, periods_with_phase_data) else f"color:{NO_PHASE_COLOR};"
        st.markdown(f"<h3 style='text-align:center;margin:0;{year_color}'>{year}</h3>", unsafe_allow_html=True)
    with col_next:
        at_end = year == years[-1]
        next_year = None if at_end else years[years.index(year) + 1]
        next_disabled = at_end or not _year_has_periods(next_year, periods_with_phase_data)
        if st.button("»", disabled=next_disabled, key="next_year"):
            st.session_state.review_year = next_year
            st.rerun()

    month_cols = st.container(key="month_row").columns(len(months_this_year))
    for col, m in zip(month_cols, months_this_year):
        is_selected = m == month
        has_phase_data = f"{year}-{m:02d}" in periods_with_phase_data
        with col:
            container_key = f"monthbtn_{'sel' if is_selected else 'opt'}_{'full' if has_phase_data else 'empty'}_{year}_{m}"
            with st.container(key=container_key):
                if st.button(
                    MONTH_ABBR[m - 1],
                    key=f"monthpick_{year}_{m}",
                    type="primary" if is_selected else "secondary",
                    use_container_width=True,
                    disabled=not has_phase_data,
                ):
                    st.session_state.review_month = m
                    st.rerun()

    return f"{year}-{month:02d}"


@st.dialog("Edit charged amount")
def _render_edit_amount_dialog(row):
    transaction_id = int(row["transaction_id"])
    provider_id = int(row["provider_id"])
    statement_period = row["statement_period"]
    source_row_number = int(row["source_row_number"])

    st.write(f"**{row['business_name']}** — {row['date'].date().isoformat()}")

    charged_amount = row["charged_amount"]
    # NaN (a bank-pending transaction, see fx.is_pending) isn't a usable
    # number_input default — starting the field at 0 is clearer than
    # showing "nan" and still lets the user enter the now-known amount.
    default_amount = 0.0 if charged_amount != charged_amount else float(charged_amount)
    default_currency = row["charged_currency"] if row["charged_currency"] in CURRENCY_OPTIONS else CURRENCY_OPTIONS[0]

    # Keyed by transaction_id so opening this dialog for a different row
    # always seeds fresh instead of carrying over another row's
    # in-progress edit via a stale, reused widget key.
    with st.form(f"edit_amount_form_{transaction_id}"):
        amount = st.number_input(
            "Charged amount", value=default_amount, step=0.01, format="%.2f",
            key=f"edit_amount_value_{transaction_id}",
        )
        currency_code = st.selectbox(
            "Currency", options=CURRENCY_OPTIONS, index=CURRENCY_OPTIONS.index(default_currency),
            key=f"edit_amount_currency_{transaction_id}",
        )
        note = st.text_input(
            f"Note (up to {amount_overrides.MAX_NOTE_LENGTH} characters)",
            value=row["amount_override_note"] or "",
            max_chars=amount_overrides.MAX_NOTE_LENGTH,
            key=f"edit_amount_note_{transaction_id}",
        )
        save_clicked = st.form_submit_button("Save", type="primary")

    if row["is_amount_overridden"]:
        # Reverting just deletes the correction row — transactions.csv's
        # parsed value was never touched, so there's no separate
        # "original" to restore from; only ever the one it always was.
        st.caption(f"Original: `{row['parsed_charged_amount']:.2f} {row['parsed_charged_currency']}`")
        if st.button("Revert to original value", key=f"edit_amount_revert_{transaction_id}"):
            amount_overrides.delete_amount_override(DB_DIR, provider_id, statement_period, source_row_number)
            st.rerun()

    if save_clicked:
        amount_overrides.upsert_amount_override(
            DB_DIR, provider_id, statement_period, source_row_number,
            charged_amount=float(amount), charged_currency=currency_code, note=note or None,
        )
        st.rerun()


def _render_transaction_rows(effective_df, phases_list, sub_phases_list):
    """One row per transaction with a phase selectbox; changing it writes an override immediately and reruns the page."""

    phase_options = {0: "No phase"}
    phase_options.update({p.phase_id: p.name for p in phases_list})
    option_ids = list(phase_options.keys())

    header = st.container(key="txn_header").columns([1.3, 3, 1.8, 0.5, 0.5, 2.4, 2.0])
    header[0].markdown("**Date**")
    header[1].markdown("**Business**")
    header[2].markdown("**Charged**")
    header[3].markdown("")
    header[4].markdown("")
    header[5].markdown("**Phase**")
    header[6].markdown("**Sub-phase**")

    cards = st.container(key="txn_cards")
    for _, row in effective_df.iterrows():
        cols = cards.container(key=f"txncard_{row['transaction_id']}").columns([1.3, 3, 1.8, 0.5, 0.5, 2.4, 2.0])
        cols[0].write(row["date"].date().isoformat())
        cols[1].write(row["business_name"])

        charged_label = f"{row['charged_amount']:.2f} {row['charged_currency']}"
        if row["is_amount_overridden"]:
            charged_label += " ✎"
        cols[2].write(charged_label)
        if row["is_amount_overridden"] and row["amount_override_note"]:
            cols[2].caption(row["amount_override_note"])

        if cols[3].button("✎", key=f"edit_amount_btn_{row['transaction_id']}", help="Edit charged amount"):
            _render_edit_amount_dialog(row)

        current_phase_id = int(row["phase_id"])
        color = _phase_color(current_phase_id, phases_list)
        cols[4].markdown(f'<span style="color:{color};">●</span>', unsafe_allow_html=True)

        default_index = option_ids.index(current_phase_id) if current_phase_id in option_ids else 0
        selected_phase_id = cols[5].selectbox(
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
            # Deliberately no clear_sub_phase_row_widget_state() call here:
            # a phase change only ever moves a row's effective sub_phase_id
            # toward 0 (see sub_phases.apply_sub_phase_overrides's
            # phase-mismatch fallback), and 0 is already this selectbox's
            # own fallback when its cached value stops being a valid
            # option, so it's self-healing without an explicit clear.
            st.rerun()

        current_sub_phase_id = int(row["sub_phase_id"])
        if current_phase_id == 0:
            cols[6].write("—")
        else:
            sub_phase_options = {0: "No sub-phase"}
            sub_phase_options.update({
                sp.sub_phase_id: sp.name for sp in sub_phases_list if sp.phase_id == current_phase_id
            })
            sub_phase_option_ids = list(sub_phase_options.keys())
            sub_default_index = (
                sub_phase_option_ids.index(current_sub_phase_id)
                if current_sub_phase_id in sub_phase_option_ids else 0
            )
            selected_sub_phase_id = cols[6].selectbox(
                "sub-phase",
                options=sub_phase_option_ids,
                index=sub_default_index,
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

        if submitted and name and start > end:
            st.error("Start date must be on or before end date.")
        elif submitted and name:
            next_phase_id = max((p.phase_id for p in phases_list), default=0) + 1
            new_phase = phases.Phase(
                phase_id=next_phase_id, project_id=project_id, name=name,
                start_date=start, end_date=end,
            )
            phases.save_phases(phases_list + [new_phase], DB_DIR)
            widgets.clear_phase_row_widget_state()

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
    st.html(PHONE_CSS)  # style-only st.html takes no space on the page
    st.title("Transaction Phase Review")

    # Popped (not just read) so the dialog only opens once, right after
    # the rerun that follows a successful "Add phase" submit, and doesn't
    # reopen on every subsequent rerun of the page.
    if "phase_added_details" in st.session_state:
        _render_phase_added_dialog(st.session_state.pop("phase_added_details"))

    effective_df, phases_list, sub_phases_list = _load_data(DB_DIR)

    _render_summary(effective_df, phases_list, DB_DIR)
    st.divider()

    phase_filter = _render_phase_filter(phases_list)

    selected_period = _render_month_picker(effective_df, phase_filter)
    if selected_period is None:
        st.caption("No active transactions yet.")
    else:
        month_df = effective_df[effective_df["date"].dt.strftime("%Y-%m") == selected_period]
        if phase_filter is not None:
            month_df = month_df[month_df["phase_id"] == phase_filter]
        st.caption(f"{len(month_df)} transaction(s) in {_period_label(selected_period)}")
        _render_transaction_rows(month_df, phases_list, sub_phases_list)

    st.divider()
    _render_add_phase_form(phases_list)
    _render_add_project_form()


main()
