import os
import sys
from datetime import date, datetime
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import streamlit as st

from src.domain import phases
from src.parsers import currency as currency_module
from src.pipelines import ingestAll

# Overridable via SPOTON_DB_DIR so tests can point this at an isolated
# tmp_path instead of the real local db/.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))


def main():
    st.title("Add a Transaction")
    st.caption("For cash spending or anything a card statement never captured.")

    # Stashed in session_state and shown after the rerun that follows a
    # successful save (rather than inline right before it), since
    # st.success() called immediately before st.rerun() in the same run
    # never actually reaches the browser — the rerun aborts that render
    # pass first. Popped so it only shows once, not on every later rerun.
    if "transaction_added_message" in st.session_state:
        st.success(st.session_state.pop("transaction_added_message"))

    phases.ensure_seeded(DB_DIR)
    phases_list = phases.load_phases(DB_DIR)
    projects = phases.load_projects(DB_DIR)
    project_names = {p.project_id: p.name for p in projects}

    # A phase always belongs to exactly one project — the rest of the app
    # (the Home page's phase dropdown, phase overrides) always derives
    # project_id from whichever phase is chosen rather than picking them
    # independently, so this matches that instead of allowing a
    # project/phase combination nothing else in the app would produce.
    phase_choices = {(0, 0): "No phase"}
    phase_choices.update({
        (p.project_id, p.phase_id): f"{project_names.get(p.project_id, '?')} — {p.name}"
        for p in phases_list
    })

    with st.form("add_transaction_form", clear_on_submit=True):
        txn_date = st.date_input("Date", value=date.today(), key="new_txn_date")
        business_name = st.text_input("Business name", key="new_txn_business_name")

        col_amount, col_currency = st.columns(2)
        with col_amount:
            amount = st.number_input("Amount", min_value=0.0, step=0.01, format="%.2f", key="new_txn_amount")
        with col_currency:
            currency_code = st.selectbox(
                "Currency", options=currency_module.ALL_CURRENCIES,
                index=currency_module.ALL_CURRENCIES.index("ILS"), key="new_txn_currency",
            )

        is_cash = st.checkbox("Cash", value=True, help="Uncheck if this was actually charged to a card but missing from its statement.", key="new_txn_is_cash")

        phase_key = st.selectbox(
            "Project — Phase", options=list(phase_choices.keys()),
            format_func=lambda k: phase_choices[k], key="new_txn_phase",
        )

        submitted = st.form_submit_button("Add transaction", type="primary")

        if submitted and not business_name:
            st.error("Business name can't be empty.")
        elif submitted and amount <= 0:
            st.error("Amount must be greater than 0.")
        else:
            if submitted:
                project_id, phase_id = phase_key
                ingestAll.add_manual_transaction(
                    DB_DIR,
                    date=datetime.combine(txn_date, datetime.min.time()),
                    business_name=business_name,
                    amount=float(amount),
                    currency=currency_code,
                    is_cash=is_cash,
                    project_id=project_id,
                    phase_id=phase_id,
                )
                st.session_state["transaction_added_message"] = (
                    f"Added {amount:.2f} {currency_code} — {business_name}."
                )
                st.rerun()


main()
