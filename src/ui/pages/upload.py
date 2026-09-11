import os
import sys
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import streamlit as st

from src.db import storage
from src.pipelines import ingestAll
from src.ui import replace_flow, widgets
from src.ui.replace_flow import PROVIDER_ID_LABELS, PROVIDER_LABELS

# Overridable via SPOTON_*_DIR so tests can point these at an isolated
# tmp_path instead of the real local data/db/archive.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))
RAW_DIR = Path(os.environ.get("SPOTON_RAW_DIR", str(ingestAll.RAW_DIR)))
ARCHIVE_DIR = Path(os.environ.get("SPOTON_ARCHIVE_DIR", str(ingestAll.ARCHIVE_DIR)))

# Official CAL/Isracard logos, sourced from Wikimedia Commons.
ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"
PROVIDER_LOGOS = {"cal": ASSETS_DIR / "cal_logo.png", "isracard": ASSETS_DIR / "isracard_logo.png"}
PROVIDER_ID_LOGOS = {
    provider_id: PROVIDER_LOGOS[name]
    for name, (provider_id, _) in ingestAll.PROVIDER_PARSERS.items()
}


def _target_path(provider: str, year: int, month: int) -> Path:
    """Same data/raw/<provider>/<year>/<month>.xlsx convention detect_provider/derive_statement_period rely on."""

    return RAW_DIR / provider / str(year) / f"{month:02d}.xlsx"


def _active_imports_for_period(statement_period: str):
    """Every currently-active import for statement_period, across all providers, for the pre-upload review list."""

    _, imports_df = storage.load(DB_DIR)
    active = imports_df[(imports_df["status"] == "valid") & imports_df["superseded_by"].isna()]
    return active[active["statement_period"] == statement_period]


@st.dialog("Remove this file?")
def _confirm_remove(import_row) -> None:
    # Cancel just dismisses (rerun with no action taken); Remove performs
    # the hard delete + archive, then dismisses. Either branch reruns to
    # close the modal.
    st.write(
        f"This will permanently delete every transaction from "
        f"**{import_row['raw_file']}** and move the raw file into `archive/`. "
        f"This cannot be undone."
    )
    col1, col2 = st.columns(2)
    if col1.button("Cancel"):
        st.rerun()
    if col2.button("Remove", type="primary"):
        ingestAll.remove_import(DB_DIR, RAW_DIR, ARCHIVE_DIR, int(import_row["import_id"]))
        st.success("Removed.")
        st.rerun()


def main():
    st.title("Upload a Statement")

    if replace_flow.has_pending_review():
        # The provider/year/month widgets below aren't rendered on this
        # run, so re-seed their session_state directly — otherwise
        # Streamlit drops it, and the form resets to today's date once
        # the review finishes (see start_replace's docstring).
        review = st.session_state["replace_review"]
        st.session_state["upload_provider"] = review["provider"]
        st.session_state["upload_month_year"] = review["year"]
        st.session_state["upload_month_month"] = review["month"]
        replace_flow.render_replace_review(DB_DIR)
        return

    ingestAll.ensure_directories(RAW_DIR)

    if "replace_error" in st.session_state:
        st.error(f"Replace failed: {st.session_state.pop('replace_error')}")

    with st.container(border=True):
        col_logo, col_select = st.columns([1, 4], vertical_alignment="center")
        with col_select:
            provider = st.selectbox(
                "Provider", options=list(PROVIDER_LABELS.keys()), format_func=lambda p: PROVIDER_LABELS[p],
                key="upload_provider",
            )
        with col_logo:
            st.image(str(PROVIDER_LOGOS[provider]), width=60)
            st.caption(f"({PROVIDER_LABELS[provider]})")

        year, month = widgets.select_year_month("upload_month")
        uploaded_file = st.file_uploader(
            "Statement file", type=["xlsx", "xls"], key=widgets.uploader_key("upload_file"),
        )

    statement_period = f"{year}-{month:02d}"
    target_path = _target_path(provider, year, month)

    st.subheader(f"Already on file for {statement_period}")
    existing = _active_imports_for_period(statement_period)

    if existing.empty:
        st.caption("Nothing on file for this month yet.")
    else:
        for _, row in existing.iterrows():
            with st.container(border=True):
                cols = st.columns([1, 3, 3, 1], vertical_alignment="center")
                provider_id = int(row["provider_id"])
                with cols[0]:
                    st.image(str(PROVIDER_ID_LOGOS[provider_id]), width=40)
                    st.caption(f"({PROVIDER_ID_LABELS[provider_id]})")
                cols[1].write(row["raw_file"])
                cols[2].write(row["imported_at"])
                if cols[3].button("✕", key=f"remove_{row['import_id']}"):
                    _confirm_remove(row)

    st.divider()

    provider_id = ingestAll.PROVIDER_PARSERS[provider][0]
    active_for_provider = existing[existing["provider_id"] == provider_id] if not existing.empty else existing

    # Only one primary action is ever offered: a plain "Confirm upload"
    # when there's nothing active yet for this provider/month (nothing to
    # replace), or "Replace" once there is — never both side by side.
    # Two adjacent buttons here previously let "Confirm upload" (a blind
    # overwrite, no carry-over) sit right next to "Replace" as an easy
    # habitual mis-click on top of an existing statement, silently
    # skipping the whole review step it was chosen for.
    if active_for_provider.empty:
        confirm_clicked = st.button("Confirm upload", type="primary", disabled=uploaded_file is None)
        if confirm_clicked:
            widgets.do_upload(target_path, uploaded_file, DB_DIR, RAW_DIR, "upload_file")
    else:
        replace_clicked = st.button(
            "Replace", type="primary", disabled=uploaded_file is None,
            help="Match this file's transactions against the currently active one for this provider/month "
                 "and review what carries over, instead of a blind overwrite.",
        )
        if replace_clicked:
            old_import_id = int(active_for_provider.iloc[0]["import_id"])
            replace_flow.start_replace(
                DB_DIR, RAW_DIR, "upload_file",
                provider, provider_id, year, month, statement_period,
                target_path, uploaded_file, old_import_id,
            )


main()
