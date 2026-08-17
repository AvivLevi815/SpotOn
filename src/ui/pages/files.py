import os
import sys
import time
from datetime import date
from pathlib import Path

# Streamlit executes each page under pages/ as its own top-level script run
# (review_app.py's sys.path fix doesn't carry over), so this needs its own
# copy — one directory deeper here, hence parents[3] instead of parents[2].
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import pandas as pd
import streamlit as st

from src.db import storage
from src.pipelines import ingestAll

# Overridable via SPOTON_*_DIR so tests can point these at an isolated
# tmp_path instead of the real local data/db/archive.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))
RAW_DIR = Path(os.environ.get("SPOTON_RAW_DIR", str(ingestAll.RAW_DIR)))
ARCHIVE_DIR = Path(os.environ.get("SPOTON_ARCHIVE_DIR", str(ingestAll.ARCHIVE_DIR)))

PROVIDER_LABELS = {"cal": "CAL", "isracard": "Isracard"}

# Official CAL/Isracard logos, sourced from Wikimedia Commons.
ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"
PROVIDER_LOGOS = {"cal": ASSETS_DIR / "cal_logo.png", "isracard": ASSETS_DIR / "isracard_logo.png"}

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]

CARDS_PER_ROW = 3


def _period_label(statement_period: str) -> str:
    year, month = statement_period.split("-")
    return f"{MONTH_NAMES[int(month) - 1]} {year}"


def _active_imports_by_provider(provider_id: int) -> pd.DataFrame:
    """Every currently-active import for provider_id, newest statement_period first."""

    _, imports_df = storage.load(DB_DIR)
    active = imports_df[
        (imports_df["provider_id"] == provider_id)
        & (imports_df["status"] == "valid")
        & imports_df["superseded_by"].isna()
    ]
    return active.sort_values("statement_period", ascending=False)


def _do_upload(provider: str, year: int, month: int, uploaded_file) -> None:
    """
    Writes the uploaded bytes to the standard data/raw path and ingests
    just that one file, showing a spinner while it runs and a green
    checkmark on success. Only on success does it pause briefly and then
    rerun — a rerun resets popover-open state, so this is what actually
    closes the "+ Add"/"Replace" popover; on failure it stays open so the
    error and the file picker remain visible for a retry.
    """

    target_path = RAW_DIR / provider / str(year) / f"{month:02d}.xlsx"

    with st.status("Uploading and ingesting...", state="running") as status:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(uploaded_file.getvalue())

        result = ingestAll.ingest(files=[target_path], db_dir=DB_DIR, raw_dir=RAW_DIR)[0]

        if result.error:
            status.update(label=f"Ingestion failed: {result.error}", state="error")
            return

        status.update(label=f"Ingested {target_path.name} successfully.", state="complete")

    time.sleep(1)
    st.rerun()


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


def _render_add_card(provider: str) -> None:
    with st.container(border=True):
        st.markdown("**+ Add statement**")
        st.caption("Upload a new month")

        with st.popover("➕ Upload", use_container_width=True):
            month_date = st.date_input(
                "Statement month (pick any day in the target month)",
                value=date.today(), key=f"add_month_{provider}",
            )
            uploaded_file = st.file_uploader("File", type=["xlsx", "xls"], key=f"add_file_{provider}")

            if st.button(
                "Confirm upload", key=f"add_confirm_{provider}",
                disabled=uploaded_file is None, type="primary",
            ):
                _do_upload(provider, month_date.year, month_date.month, uploaded_file)


def _render_file_card(provider: str, row) -> None:
    with st.container(border=True):
        st.markdown(f"**{_period_label(row['statement_period'])}**")
        st.caption(row["raw_file"])
        st.caption(f"Imported {row['imported_at'][:10]}")

        col1, col2 = st.columns(2)

        with col1:
            with st.popover("➕ Replace", use_container_width=True):
                st.write(f"Replace the {_period_label(row['statement_period'])} statement")
                uploaded_file = st.file_uploader(
                    "File", type=["xlsx", "xls"], key=f"replace_file_{row['import_id']}",
                )
                if st.button(
                    "Confirm upload", key=f"replace_confirm_{row['import_id']}",
                    disabled=uploaded_file is None, type="primary",
                ):
                    year, month = row["statement_period"].split("-")
                    _do_upload(provider, int(year), int(month), uploaded_file)

        with col2:
            if st.button("✕ Remove", key=f"remove_{row['import_id']}", use_container_width=True):
                _confirm_remove(row)


def _render_provider_section(provider: str, provider_id: int) -> None:
    st.image(str(PROVIDER_LOGOS[provider]), width=50)
    st.caption(f"({PROVIDER_LABELS[provider]})")

    active = _active_imports_by_provider(provider_id)
    # The leading "add" card plus one card per active file, laid out in a
    # fixed-width grid so older files fall onto later rows (scroll down).
    cards = [("add", None)] + [("file", row) for _, row in active.iterrows()]

    for start in range(0, len(cards), CARDS_PER_ROW):
        row_cards = cards[start:start + CARDS_PER_ROW]
        cols = st.columns(CARDS_PER_ROW)

        for col, (kind, payload) in zip(cols, row_cards):
            with col:
                if kind == "add":
                    _render_add_card(provider)
                else:
                    _render_file_card(provider, payload)


def main():
    st.title("Your Statements")

    ingestAll.ensure_directories(RAW_DIR)

    for provider, (provider_id, _) in ingestAll.PROVIDER_PARSERS.items():
        _render_provider_section(provider, provider_id)
        st.divider()


main()
