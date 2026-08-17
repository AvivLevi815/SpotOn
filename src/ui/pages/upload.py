import datetime as dt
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

# Overridable via SPOTON_*_DIR so tests can point these at an isolated
# tmp_path instead of the real local data/db/archive.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))
RAW_DIR = Path(os.environ.get("SPOTON_RAW_DIR", str(ingestAll.RAW_DIR)))
ARCHIVE_DIR = Path(os.environ.get("SPOTON_ARCHIVE_DIR", str(ingestAll.ARCHIVE_DIR)))

PROVIDER_LABELS = {"cal": "CAL", "isracard": "Isracard"}
PROVIDER_ID_LABELS = {
    provider_id: PROVIDER_LABELS[name]
    for name, (provider_id, _) in ingestAll.PROVIDER_PARSERS.items()
}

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

    ingestAll.ensure_directories(RAW_DIR)

    with st.container(border=True):
        col_logo, col_select = st.columns([1, 4], vertical_alignment="center")
        with col_select:
            provider = st.selectbox(
                "Provider", options=list(PROVIDER_LABELS.keys()), format_func=lambda p: PROVIDER_LABELS[p],
            )
        with col_logo:
            st.image(str(PROVIDER_LOGOS[provider]), width=60)
            st.caption(f"({PROVIDER_LABELS[provider]})")

        month_date = st.date_input("Statement month (pick any day in the target month)", value=dt.date.today())
        uploaded_file = st.file_uploader("Statement file", type=["xlsx", "xls"])

    year, month = month_date.year, month_date.month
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

    confirm_clicked = st.button("Confirm upload", type="primary", disabled=uploaded_file is None)
    if confirm_clicked:
        with st.status("Uploading and ingesting...", state="running") as status:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_bytes(uploaded_file.getvalue())

            result = ingestAll.ingest(files=[target_path], db_dir=DB_DIR, raw_dir=RAW_DIR)[0]

            if result.error:
                status.update(label=f"Ingestion failed: {result.error}", state="error")
            else:
                status.update(label=f"Ingested {target_path.name} successfully.", state="complete")


main()
