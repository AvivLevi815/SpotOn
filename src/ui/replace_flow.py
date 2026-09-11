from pathlib import Path

import streamlit as st

from src.db import storage
from src.domain import amount_overrides, phases, statement_replace
from src.parsers import currency as currency_module
from src.pipelines import ingestAll
from src.ui import widgets

CURRENCY_OPTIONS = currency_module.ALL_CURRENCIES

# Shared across every page offering a "Replace" action (currently the
# Upload page and the Files page's per-file popover) so both present the
# same provider labels and, more importantly, run the exact same
# ingest-then-review logic — see docs/future_tasks.md's "two independent
# replace implementations" entry for why this module exists.
PROVIDER_LABELS = {"cal": "CAL", "isracard": "Isracard"}
PROVIDER_ID_LABELS = {
    provider_id: PROVIDER_LABELS[name]
    for name, (provider_id, _) in ingestAll.PROVIDER_PARSERS.items()
}


def start_replace(
    db_dir: Path, raw_dir: Path, uploader_key_base: str,
    provider: str, provider_id: int, year: int, month: int, statement_period: str,
    target_path: Path, uploaded_file, old_import_id: int,
) -> None:
    """
    Ingests uploaded_file exactly like a plain upload (the new import
    supersedes old_import_id via the usual ingestAll.ingest() path), then
    matches the old import's rows against the new one's and stashes the
    result into session_state for render_replace_review() to render on
    the next run. Unlike do_upload(), errors are surfaced inline rather
    than via st.status, since this always reruns into the review section
    (or an error) rather than staying on the plain upload form.

    provider/year/month are carried along purely so a caller with a
    persistent provider/year/month picker (the Upload page) can restore
    them onto those widgets' session_state once the review is done —
    Streamlit drops a keyed widget's session_state on any run that
    doesn't render it, which the review section's run doesn't, and would
    otherwise silently reset such a picker back to today's date.
    """

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(uploaded_file.getvalue())

    result = ingestAll.ingest(files=[target_path], db_dir=db_dir, raw_dir=raw_dir)[0]
    if result.error:
        st.session_state["replace_error"] = result.error
        st.rerun()
        return

    transactions_df, imports_df = storage.load(db_dir)
    active = imports_df[
        (imports_df["status"] == "valid") & imports_df["superseded_by"].isna()
        & (imports_df["provider_id"] == provider_id) & (imports_df["statement_period"] == statement_period)
    ]
    new_import_id = int(active.iloc[0]["import_id"])

    old_rows = transactions_df[transactions_df["import_id"] == old_import_id]
    new_rows = transactions_df[transactions_df["import_id"] == new_import_id]
    match = statement_replace.match_transactions(old_rows, new_rows)

    st.session_state["replace_review"] = {
        "provider": provider,
        "provider_id": provider_id,
        "year": year,
        "month": month,
        "statement_period": statement_period,
        "matched": match.matched,
        "new_only": match.new_only,
        "missing": match.missing,
    }
    widgets.bump_uploader_key(uploader_key_base)
    st.rerun()


def has_pending_review() -> bool:
    return "replace_review" in st.session_state


def _format_amount(row) -> str:
    charged_amount = row["charged_amount"]
    if charged_amount != charged_amount:  # NaN: not yet settled, see fx.is_pending
        return f"pending {row['charged_currency']}"
    return f"{charged_amount:.2f} {row['charged_currency']}"


def render_replace_review(db_dir: Path) -> None:
    """
    Inline (not modal) review section for an in-progress replace, kept
    open across reruns via session_state["replace_review"] until
    "Finish review" or "Skip" — a scrollable multi-row editable list
    doesn't fit st.dialog's sizing, unlike this codebase's other,
    single-row dialogs. Ingestion already happened in start_replace();
    this only adds/edits phase and amount overrides (and re-points
    cost-component links) on top, via statement_replace.finalize_replace.
    """

    review = st.session_state["replace_review"]
    provider_id = review["provider_id"]
    statement_period = review["statement_period"]

    st.subheader("Review replacement")
    st.caption(f"{PROVIDER_ID_LABELS[provider_id]} — {statement_period}")

    phases_list = phases.load_phases(db_dir)
    phase_options = {0: "No phase"}
    phase_options.update({p.phase_id: p.name for p in phases_list})
    option_ids = list(phase_options.keys())

    def _phase_selectbox(cols_target, default_phase_id: int, widget_key: str) -> tuple[int, int]:
        default_index = option_ids.index(default_phase_id) if default_phase_id in option_ids else 0
        chosen_phase_id = cols_target.selectbox(
            "Phase", options=option_ids, index=default_index,
            format_func=lambda pid: phase_options[pid], key=widget_key,
        )
        chosen_project_id = 0
        if chosen_phase_id != 0:
            chosen_project_id = next(p.project_id for p in phases_list if p.phase_id == chosen_phase_id)
        return chosen_project_id, chosen_phase_id

    decisions = []

    if review["matched"]:
        st.markdown("**Matched — carried over from the old file**")
        for old_row, new_row in review["matched"]:
            suggested = statement_replace.suggested_state(db_dir, provider_id, statement_period, old_row)
            new_tx_id = int(new_row["transaction_id"])

            with st.container(border=True):
                cols = st.columns([2, 2, 2])
                cols[0].write(new_row["date"].date().isoformat())
                cols[0].write(f"**{new_row['business_name']}**")
                cols[0].caption(_format_amount(new_row))

                chosen_project_id, chosen_phase_id = _phase_selectbox(cols[1], suggested.phase_id, f"replace_phase_{new_tx_id}")

                apply_amount = cols[2].checkbox(
                    "Apply amount correction", value=suggested.is_amount_overridden,
                    key=f"replace_amount_apply_{new_tx_id}",
                )
                chosen_amount = chosen_currency = chosen_note = None
                if apply_amount:
                    parsed_amount = new_row["charged_amount"]
                    parsed_default = 0.0 if parsed_amount != parsed_amount else float(parsed_amount)
                    default_amount = suggested.charged_amount if suggested.charged_amount is not None else parsed_default
                    default_currency = suggested.charged_currency or new_row["charged_currency"]
                    if default_currency not in CURRENCY_OPTIONS:
                        default_currency = CURRENCY_OPTIONS[0]

                    chosen_amount = cols[2].number_input(
                        "Charged amount", value=float(default_amount), step=0.01, format="%.2f",
                        key=f"replace_amount_value_{new_tx_id}",
                    )
                    chosen_currency = cols[2].selectbox(
                        "Currency", options=CURRENCY_OPTIONS, index=CURRENCY_OPTIONS.index(default_currency),
                        key=f"replace_amount_currency_{new_tx_id}",
                    )
                    chosen_note = cols[2].text_input(
                        "Note", value=suggested.amount_note or "",
                        max_chars=amount_overrides.MAX_NOTE_LENGTH, key=f"replace_amount_note_{new_tx_id}",
                    )

            decisions.append(statement_replace.RowDecision(
                new_row=new_row, old_transaction_id=int(old_row["transaction_id"]),
                chosen_project_id=chosen_project_id, chosen_phase_id=chosen_phase_id,
                chosen_charged_amount=float(chosen_amount) if chosen_amount is not None else None,
                chosen_charged_currency=chosen_currency,
                chosen_amount_note=(chosen_note or None) if apply_amount else None,
            ))

    if review["new_only"]:
        st.markdown("**New — not seen before**")
        for new_row in review["new_only"]:
            new_tx_id = int(new_row["transaction_id"])
            with st.container(border=True):
                cols = st.columns([2, 2])
                cols[0].write(new_row["date"].date().isoformat())
                cols[0].write(f"**{new_row['business_name']}**")
                # Shown so the user has something to go on when deciding
                # a phase for a row the system has never seen before —
                # without it, this row is just a date and a name.
                cols[0].caption(_format_amount(new_row))

                chosen_project_id, chosen_phase_id = _phase_selectbox(
                    cols[1], int(new_row["phase_id"]), f"replace_phase_{new_tx_id}",
                )

            decisions.append(statement_replace.RowDecision(
                new_row=new_row, old_transaction_id=None,
                chosen_project_id=chosen_project_id, chosen_phase_id=chosen_phase_id,
            ))

    if review["missing"]:
        st.markdown("**No longer present** — was on file before, not found in the new file")
        for old_row in review["missing"]:
            with st.container(border=True):
                st.write(f"{old_row['date'].date().isoformat()} — **{old_row['business_name']}**")

    col1, col2 = st.columns(2)
    if col1.button("Finish review", type="primary"):
        statement_replace.finalize_replace(db_dir, provider_id, statement_period, decisions)
        del st.session_state["replace_review"]
        st.rerun()
    if col2.button("Skip (keep auto-assigned)"):
        del st.session_state["replace_review"]
        st.rerun()
