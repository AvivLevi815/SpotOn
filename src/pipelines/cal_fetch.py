import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from src.db import storage, validation
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import cal_credentials, phases
from src.pipelines.ingestAll import CAL_SCRAPE_PROVIDER_ID, DB_DIR

LOCK_FILE_NAME = ".cal_fetch.lock"
STATE_FILE_NAME = "cal_fetch_state.json"


@dataclass
class FetchResult:
    statement_period: str
    inserted_count: int
    skipped_existing_count: int
    import_id: int | None  # None when inserted_count is 0 (nothing changed, no import touched)


class FetchInProgressError(RuntimeError):
    pass


@contextmanager
def _fetch_lock(db_dir: Path):
    """
    Guards the load-mutate-save critical section below against two fetches
    racing (the once/day auto-check and a manual "Fetch now" click landing
    close together) — nothing in storage.py itself locks against that.
    Fails fast rather than blocking/retrying: on a single local instance a
    stuck lock more likely means a crashed prior run than genuine
    contention, and this is a UI-triggered action, not something that
    should hang.
    """

    db_dir.mkdir(parents=True, exist_ok=True)
    lock_path = db_dir / LOCK_FILE_NAME

    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise FetchInProgressError("A CAL fetch is already in progress.")

    os.close(fd)
    try:
        yield
    finally:
        lock_path.unlink(missing_ok=True)


def _content_key(row: dict) -> tuple:
    """
    (date, business_name, charged_amount) — the same "same date, amount,
    business" identity used for cross-source duplicate detection in
    ingestAll.parse_and_validate_file(). Known limitation shared with that
    code: a transaction that was pending (charged_amount unresolved) on an
    earlier fetch and has since settled won't match its own earlier self
    by this key, since charged_amount changes once settled — it would be
    inserted again as a second row. Not solved here; an accepted gap, not
    an oversight.
    """

    row_date = row["date"]
    if isinstance(row_date, datetime):
        row_date = row_date.date()

    return row_date, row["business_name"], row["charged_amount"]


def _active_content_keys(transactions_df: pd.DataFrame, imports_df: pd.DataFrame) -> set[tuple]:
    active_ids = imports_df.loc[
        (imports_df["status"] == "valid") & imports_df["superseded_by"].isna(), "import_id",
    ]
    active = transactions_df[transactions_df["import_id"].isin(active_ids)]

    return {_content_key(row) for row in active.to_dict("records")}


def _next_source_row_number(transactions_df: pd.DataFrame, imports_df: pd.DataFrame, statement_period: str) -> int:
    """
    One past the current max source_row_number ever used for
    (CAL_SCRAPE_PROVIDER_ID, statement_period) — CAL's live data has no
    stable "row number" the way a statement file does, so this is just an
    identity for the override system, assigned once at insert time and
    never reused or renumbered afterward (rows inserted by this pipeline
    are never touched again).
    """

    period_import_ids = imports_df.loc[
        (imports_df["provider_id"] == CAL_SCRAPE_PROVIDER_ID) & (imports_df["statement_period"] == statement_period),
        "import_id",
    ]
    period_rows = transactions_df[transactions_df["import_id"].isin(period_import_ids)]

    if period_rows.empty:
        return 1
    return int(period_rows["source_row_number"].max()) + 1


def _find_or_create_import(imports_df: pd.DataFrame, statement_period: str) -> tuple[int, pd.DataFrame]:
    """
    Reuses the currently-active CAL-scrape import for statement_period if
    one exists (so repeated same-day/same-month fetches grow one import
    rather than creating a new one each time), otherwise creates it.
    Mirrors add_manual_transaction()'s import-row shape (no real raw file
    behind it — raw_file is a descriptive sentinel, not a path).
    """

    existing = imports_df[
        (imports_df["provider_id"] == CAL_SCRAPE_PROVIDER_ID)
        & (imports_df["statement_period"] == statement_period)
        & (imports_df["status"] == "valid")
        & imports_df["superseded_by"].isna()
    ]
    if not existing.empty:
        return int(existing.iloc[0]["import_id"]), imports_df

    import_id = storage.next_id(imports_df, "import_id")
    new_import_row = {
        "import_id": import_id,
        "provider_id": CAL_SCRAPE_PROVIDER_ID,
        "statement_period": statement_period,
        "raw_file": f"cal-scrape-{statement_period}",
        "imported_at": datetime.now().isoformat(),
        "status": "valid",
        "error_message": pd.NA,
        "superseded_by": pd.NA,
        "deleted_at": pd.NA,
    }
    imports_df = pd.concat([imports_df, pd.DataFrame([new_import_row], columns=IMPORT_COLUMNS)], ignore_index=True)

    return import_id, imports_df


def fetch_and_ingest(
    statement_period: str, scraped_rows: list[dict], db_dir: Path = DB_DIR,
) -> FetchResult:
    """
    Inserts only the scraped_rows not already present among currently
    active transactions — matched on (date, business_name,
    charged_amount) regardless of source, so a transaction already
    covered by a real statement upload is correctly recognized and
    skipped, not just one from an earlier scrape run. An existing row is
    never modified or removed. All rows inserted for a given
    statement_period share one import row (CAL_SCRAPE_PROVIDER_ID),
    created on first use and reused by every later fetch for that period.

    scraped_rows must already be in the same row-dict shape
    src/parsers/cal.py produces (date, business_name, original_amount,
    original_currency, charged_amount, charged_currency, is_cash) — this
    function doesn't know or care whether they came from a real scrape or
    a test fixture.
    """

    with _fetch_lock(db_dir):
        transactions_df, imports_df = storage.load(db_dir)

        existing_keys = _active_content_keys(transactions_df, imports_df)
        new_rows = [row for row in scraped_rows if _content_key(row) not in existing_keys]
        skipped_count = len(scraped_rows) - len(new_rows)

        if not new_rows:
            return FetchResult(
                statement_period=statement_period,
                inserted_count=0,
                skipped_existing_count=skipped_count,
                import_id=None,
            )

        phase_config = phases.load_phase_config(db_dir)
        import_id, imports_df = _find_or_create_import(imports_df, statement_period)

        next_source_row_number = _next_source_row_number(transactions_df, imports_df, statement_period)
        next_transaction_id = storage.next_id(transactions_df, "transaction_id")

        assembled_rows = []
        for row in new_rows:
            source_row_number = next_source_row_number
            next_source_row_number += 1

            project_id, phase_id, phase_confidence = phases.assign_phase(
                CAL_SCRAPE_PROVIDER_ID, statement_period,
                {"date": row["date"], "source_row_number": source_row_number}, phase_config,
            )

            assembled_rows.append({
                "project_id": project_id,
                "phase_id": phase_id,
                "phase_confidence": phase_confidence,
                "transaction_id": next_transaction_id,
                "date": row["date"],
                "original_amount": row["original_amount"],
                "original_currency": row["original_currency"],
                "charged_amount": row["charged_amount"],
                "charged_currency": row["charged_currency"],
                "business_name": row["business_name"],
                "is_cash": row.get("is_cash", False),
                "import_id": import_id,
                "credit_card_enum": CAL_SCRAPE_PROVIDER_ID,
                "source_row_number": source_row_number,
            })
            next_transaction_id += 1

        validation.validate_parsed_rows(assembled_rows)

        transactions_df = pd.concat(
            [transactions_df, pd.DataFrame(assembled_rows, columns=TRANSACTION_COLUMNS)], ignore_index=True,
        )
        transactions_df["import_id"] = transactions_df["import_id"].astype("Int64")

        storage.save(transactions_df, imports_df, db_dir)

        return FetchResult(
            statement_period=statement_period,
            inserted_count=len(assembled_rows),
            skipped_existing_count=skipped_count,
            import_id=import_id,
        )


class CalCredentialsMissingError(RuntimeError):
    pass


def run_cal_fetch(db_dir: Path = DB_DIR) -> FetchResult:
    """
    The real thing: logs into CAL with saved credentials, fetches the
    current month's transactions, and merges in whatever's new via
    fetch_and_ingest(). Raises CalCredentialsMissingError if no
    credentials are saved yet (see the CAL Settings page), or whatever
    cal_scraper.CalScraperError the login/fetch itself raises.
    """

    from src.scrapers import cal_scraper

    credentials = cal_credentials.get_credentials()
    if credentials is None:
        raise CalCredentialsMissingError("No CAL credentials saved — set them on the CAL Settings page first.")

    username, password = credentials
    scraped_rows = cal_scraper.fetch_current_month_transactions(username, password)

    statement_period = date.today().strftime("%Y-%m")
    return fetch_and_ingest(statement_period, scraped_rows, db_dir=db_dir)


def maybe_auto_fetch(db_dir: Path = DB_DIR) -> FetchResult | None:
    """
    Runs run_cal_fetch() at most once per calendar day, tracked via a
    small persisted marker (db/cal_fetch_state.json) rather than
    st.session_state — Streamlit reruns the whole app script on every
    interaction, not just on startup, so an in-memory flag can't
    distinguish "the app just started today" from "the user clicked
    something." Returns None without fetching if today's automatic fetch
    already ran, or if no credentials are saved yet. A manual "Fetch now"
    run also calls record_fetch_date() so it correctly suppresses a later
    redundant automatic attempt the same day.
    """

    if cal_credentials.get_credentials() is None:
        return None

    if _last_recorded_fetch_date(db_dir) == date.today().isoformat():
        return None

    result = run_cal_fetch(db_dir)
    record_fetch_date(db_dir)
    return result


def record_fetch_date(db_dir: Path = DB_DIR, today: date | None = None) -> None:
    db_dir.mkdir(parents=True, exist_ok=True)
    state_path = db_dir / STATE_FILE_NAME
    state_path.write_text(json.dumps({"last_auto_fetch_date": (today or date.today()).isoformat()}))


def _last_recorded_fetch_date(db_dir: Path) -> str | None:
    state_path = db_dir / STATE_FILE_NAME
    if not state_path.exists():
        return None
    try:
        return json.loads(state_path.read_text()).get("last_auto_fetch_date")
    except json.JSONDecodeError:
        return None
