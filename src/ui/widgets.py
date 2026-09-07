import time
from datetime import date
from pathlib import Path

import streamlit as st

from src.pipelines import cal_fetch, ingestAll

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def select_year_month(key_prefix: str, default: date | None = None) -> tuple[int, int]:
    """
    Year (number, defaults to the current year) + month (name) picker —
    no day, since only year/month ever matter for a statement's identity.
    """

    default = default or date.today()

    col_year, col_month = st.columns(2)
    with col_year:
        year = st.number_input(
            "Year", min_value=2000, max_value=default.year + 1,
            value=default.year, step=1, key=f"{key_prefix}_year",
        )
    with col_month:
        month = st.selectbox(
            "Month", options=list(range(1, 13)), format_func=lambda m: MONTH_NAMES[m - 1],
            index=default.month - 1, key=f"{key_prefix}_month",
        )

    return int(year), int(month)


def uploader_key(base_key: str) -> str:
    """Current versioned key for the file_uploader at base_key — pair with bump_uploader_key() to reset it after a successful upload."""

    version = st.session_state.get(f"{base_key}__version", 0)
    return f"{base_key}_{version}"


def bump_uploader_key(base_key: str) -> None:
    """Advances base_key's version so its file_uploader gets a fresh, empty widget instance on the next render."""

    st.session_state[f"{base_key}__version"] = st.session_state.get(f"{base_key}__version", 0) + 1


def clear_phase_row_widget_state() -> None:
    """
    Deletes every transaction row's phase selectbox state (key
    f"phase_{transaction_id}" in review_app.py's transaction table).

    Each such selectbox persists its selection in session_state across
    reruns independently of the freshly recomputed phase_id it's given as
    `index=` — adding or editing a phase (its dates, in particular)
    changes some rows' recomputed phase_id without the widget's own
    remembered value following along. Left alone, the transaction table
    would then see the widget's stale value differ from the new
    phase_id, wrongly read that as the user manually clearing the phase,
    and silently write a (0, 0) "explicitly unassigned" override —
    corrupting exactly the rows the phase change was meant to affect.
    Session state is shared across every page in a multipage app, so
    this must run after ANY save that can change a transaction's
    recomputed phase — not just from the page that renders the table.
    """

    for key in list(st.session_state.keys()):
        if key.startswith("phase_") and key.rsplit("_", 1)[-1].isdigit():
            del st.session_state[key]


def do_upload(target_path: Path, uploaded_file, db_dir: Path, raw_dir: Path, uploader_key_base: str) -> None:
    """
    Writes uploaded_file's bytes to target_path and ingests just that one
    file, via a running spinner then a green checkmark (or a red error,
    left visible for a retry) using st.status. Only on success: clears
    the file_uploader at uploader_key_base back to empty, pauses briefly
    so the checkmark is visible, then reruns — which also closes any
    popover this was called from, since popover-open state resets on
    rerun.
    """

    with st.status("Uploading and ingesting...", state="running") as status:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(uploaded_file.getvalue())

        result = ingestAll.ingest(files=[target_path], db_dir=db_dir, raw_dir=raw_dir)[0]

        if result.error:
            status.update(label=f"Ingestion failed: {result.error}", state="error")
            return

        status.update(label=f"Ingested {target_path.name} successfully.", state="complete")

    bump_uploader_key(uploader_key_base)
    time.sleep(1)
    st.rerun()


def do_cal_fetch(db_dir: Path) -> None:
    """
    Manual "Fetch CAL now" action — always runs (unlike the once/day
    automatic check in cal_fetch.maybe_auto_fetch, a UI-triggered click is
    never throttled), via the same running/error/complete st.status shape
    as do_upload(). Also records today's fetch date on success, so it
    correctly suppresses a redundant automatic attempt later the same
    day.
    """

    with st.status("Logging into CAL and checking for new transactions...", state="running") as status:
        try:
            result = cal_fetch.run_cal_fetch(db_dir=db_dir)
        except cal_fetch.CalCredentialsMissingError:
            status.update(label="No CAL credentials saved — set them on the CAL Settings page first.", state="error")
            return
        except Exception as exc:
            status.update(label=f"CAL fetch failed: {exc}", state="error")
            return

        cal_fetch.record_fetch_date(db_dir=db_dir)
        status.update(
            label=f"Added {result.inserted_count} new transaction(s) "
                  f"({result.skipped_existing_count} already on file).",
            state="complete",
        )

    time.sleep(1)
    st.rerun()
