import os
import sys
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
from src.ui import replace_flow, widgets
from src.ui.replace_flow import PROVIDER_LABELS

# Overridable via SPOTON_*_DIR so tests can point these at an isolated
# tmp_path instead of the real local data/db/archive.
DB_DIR = Path(os.environ.get("SPOTON_DB_DIR", str(ingestAll.DB_DIR)))
RAW_DIR = Path(os.environ.get("SPOTON_RAW_DIR", str(ingestAll.RAW_DIR)))
ARCHIVE_DIR = Path(os.environ.get("SPOTON_ARCHIVE_DIR", str(ingestAll.ARCHIVE_DIR)))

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


def _target_path(provider: str, year: int, month: int) -> Path:
    return RAW_DIR / provider / str(year) / f"{month:02d}.xlsx"


def _default_add_month(provider_id: int) -> date:
    """
    Today's date if provider_id has nothing on file yet, otherwise the
    month right after its most recent active statement — the common case
    is uploading the next month in sequence, so defaulting to that saves
    a resetting the year/month picker every time.
    """

    active = _active_imports_by_provider(provider_id)
    if active.empty:
        return date.today()

    latest_year, latest_month = (int(part) for part in active.iloc[0]["statement_period"].split("-"))
    if latest_month == 12:
        return date(latest_year + 1, 1, 1)
    return date(latest_year, latest_month + 1, 1)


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


def _render_add_card(provider: str, provider_id: int) -> None:
    with st.container(border=True):
        st.markdown("**+ Add statement**")
        st.caption("Upload a new month")

        with st.popover("➕ Upload", use_container_width=True):
            year, month = widgets.select_year_month(f"add_month_{provider}", _default_add_month(provider_id))
            uploader_base = f"add_file_{provider}"
            uploaded_file = st.file_uploader(
                "File", type=["xlsx", "xls"], key=widgets.uploader_key(uploader_base),
            )

            if st.button(
                "Confirm upload", key=f"add_confirm_{provider}",
                disabled=uploaded_file is None, type="primary",
            ):
                target_path = _target_path(provider, year, month)
                # Clears this picker's widget state so it recomputes fresh
                # from _default_add_month() next time it's opened —
                # otherwise Streamlit keeps today's now-stale value forever
                # (a keyed widget's session_state wins over any later
                # value=/index= once set), and the default would never
                # actually advance past the first file ever uploaded this
                # session. Same class of issue as docs/decisions/2026-08-19.
                st.session_state.pop(f"add_month_{provider}_year", None)
                st.session_state.pop(f"add_month_{provider}_month", None)
                widgets.do_upload(target_path, uploaded_file, DB_DIR, RAW_DIR, uploader_base)


def _render_file_card(provider: str, row) -> None:
    with st.container(border=True):
        st.markdown(f"**{_period_label(row['statement_period'])}**")
        st.caption(row["raw_file"])
        st.caption(f"Imported {row['imported_at'][:10]}")

        col1, col2 = st.columns(2)

        with col1:
            with st.popover("➕ Replace", use_container_width=True):
                st.write(f"Replace the {_period_label(row['statement_period'])} statement")
                st.caption(
                    "Matches this file's transactions against the current one and lets you "
                    "review what carries over, instead of a blind overwrite."
                )
                uploader_base = f"replace_file_{row['import_id']}"
                uploaded_file = st.file_uploader(
                    "File", type=["xlsx", "xls"], key=widgets.uploader_key(uploader_base),
                )
                if st.button(
                    "Replace", key=f"replace_confirm_{row['import_id']}",
                    disabled=uploaded_file is None, type="primary",
                ):
                    year, month = row["statement_period"].split("-")
                    target_path = _target_path(provider, int(year), int(month))
                    replace_flow.start_replace(
                        DB_DIR, RAW_DIR, uploader_base,
                        provider, int(row["provider_id"]), int(year), int(month), row["statement_period"],
                        target_path, uploaded_file, int(row["import_id"]),
                    )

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
                    _render_add_card(provider, provider_id)
                else:
                    _render_file_card(provider, payload)


def main():
    st.title("Your Statements")

    if replace_flow.has_pending_review():
        replace_flow.render_replace_review(DB_DIR)
        return

    ingestAll.ensure_directories(RAW_DIR)

    if "replace_error" in st.session_state:
        st.error(f"Replace failed: {st.session_state.pop('replace_error')}")

    for provider, (provider_id, _) in ingestAll.PROVIDER_PARSERS.items():
        _render_provider_section(provider, provider_id)
        st.divider()


main()
