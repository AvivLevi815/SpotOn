import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.db import storage, validation
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.domain import fx, phases, sub_phases
from src.parsers import cal, isracard

# ---------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[2]

RAW_DIR = ROOT / "data" / "raw"
DB_DIR = ROOT / "db"
ARCHIVE_DIR = ROOT / "archive"

# ---------------------------------------------------------------------
# Provider registry: provider name -> (provider_id, parse_fn)
# ---------------------------------------------------------------------

PROVIDER_PARSERS = {
    "cal": (0, cal.parse),
    "isracard": (1, isracard.parse),
}

# Not in PROVIDER_PARSERS: manual entries have no file to parse and
# aren't discovered by detect_provider()/ingest() — they're created
# directly via add_manual_transaction().
MANUAL_PROVIDER_ID = 2


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def ensure_directories(raw_dir: Path = RAW_DIR) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)


def discover_raw_files(raw_dir: Path = RAW_DIR) -> list[Path]:
    """All provider files under raw_dir with a supported extension, sorted for deterministic ordering."""

    supported_suffixes = {
        ".csv",
        ".xlsx",
        ".xls",
        ".json",
    }

    files = []

    for file in raw_dir.rglob("*"):
        if file.is_file() and file.suffix.lower() in supported_suffixes:
            files.append(file)

    return sorted(files)


def detect_provider(file: Path) -> str:
    """Provider name inferred from a "cal"/"isracard" path component in file's location."""

    parts = [p.lower() for p in file.parts]

    if "cal" in parts:
        return "cal"

    if "isracard" in parts:
        return "isracard"

    raise ValueError(f"Unknown provider for file: {file}")


def derive_statement_period(file: Path) -> str:
    """
    Statement identity comes from the raw file's path
    (data/raw/<provider>/<year>/<month>.xlsx), never from dates found
    inside the file: CAL's own multi-currency tables mix dates across
    month boundaries, so in-file dates aren't a reliable statement key.
    """

    year = file.parent.name
    month = file.stem

    if not (year.isdigit() and month.isdigit()):
        raise ValueError(f"Cannot derive statement period from path: {file}")

    return f"{year}-{int(month):02d}"


def parse_and_validate_file(file: Path, phase_config: phases.PhaseConfig) -> storage.ParsedFileResult:
    """Parses, validates, and phase-assigns one file; any failure is captured as a ParsedFileResult.error, not raised."""

    provider = detect_provider(file)
    provider_id, parse_fn = PROVIDER_PARSERS[provider]
    statement_period = derive_statement_period(file)

    try:
        rows = parse_fn(file)
        validation.validate_parsed_rows(rows)
    except Exception as exc:
        return storage.ParsedFileResult(
            file=file,
            provider_id=provider_id,
            statement_period=statement_period,
            rows=None,
            error=str(exc),
        )

    for row in rows:
        project_id, phase_id, phase_confidence = phases.assign_phase(
            provider_id, statement_period, row, phase_config
        )
        row["project_id"] = project_id
        row["phase_id"] = phase_id
        row["phase_confidence"] = phase_confidence
        row["credit_card_enum"] = provider_id

    return storage.ParsedFileResult(
        file=file,
        provider_id=provider_id,
        statement_period=statement_period,
        rows=rows,
        error=None,
    )


def archive_raw_file(file: Path, archive_dir: Path) -> Path:
    """
    Moves file into archive_dir renamed with a deletion timestamp and a
    collision-avoiding serial number, so a removed raw file's original
    bytes stay recoverable rather than being lost outright.
    """

    archive_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    serial = 1
    while True:
        candidate = archive_dir / f"{file.stem}_deleted_{timestamp}_{serial:03d}{file.suffix}"
        if not candidate.exists():
            break
        serial += 1

    shutil.move(str(file), str(candidate))
    return candidate


def remove_import(db_dir: Path, raw_dir: Path, archive_dir: Path, import_id: int) -> None:
    """
    Hard-deletes import_id's transactions (storage.delete_import) and, if
    it was the currently-active import for its raw file, archives that
    file too. A superseded import's raw file was already overwritten by
    whatever replaced it, so there's nothing distinct left to archive for
    those — only the active case has real bytes still on disk.
    """

    _, imports_df = storage.load(db_dir)
    import_row = imports_df.loc[imports_df["import_id"] == import_id].iloc[0]

    is_active = import_row["status"] == "valid" and pd.isna(import_row["superseded_by"])
    raw_file_path = raw_dir / import_row["raw_file"]

    storage.delete_import(db_dir, import_id)

    if is_active and raw_file_path.exists():
        archive_raw_file(raw_file_path, archive_dir)


def add_manual_transaction(
    db_dir: Path,
    date: datetime,
    business_name: str,
    amount: float,
    currency: str,
    is_cash: bool,
    project_id: int,
    phase_id: int,
) -> None:
    """
    Records a transaction with no provider statement behind it — cash
    spending, or anything a card statement never captured. Gets its own
    import row (provider_id=MANUAL_PROVIDER_ID) so it participates in
    the same active-transactions/removal machinery as a parsed
    statement's rows, without pretending to be one: statement_period is
    the constant "manual" rather than a real "YYYY-MM" (so it can never
    collide with a real statement the Upload page might be showing —
    that page looks up active imports by exactly that kind of string),
    and source_row_number is the transaction's own id (globally unique,
    so no two manual entries ever collide on the same override key).

    original_amount/currency and charged_amount/currency are set to the
    same value: there's no separate merchant-vs-billing-currency
    distinction for something recorded by hand, only what was actually
    paid. project_id/phase_id are exactly what the caller passed in —
    not run through assign_phase()'s date-range matching, since the
    whole point is the user is choosing them explicitly — with
    phase_confidence=1.0, the same as an explicit phase override.
    """

    transactions_df, imports_df = storage.load(db_dir)

    transaction_id = storage.next_id(transactions_df, "transaction_id")
    import_id = storage.next_id(imports_df, "import_id")

    row = {
        "project_id": project_id,
        "phase_id": phase_id,
        "phase_confidence": 1.0,
        "transaction_id": transaction_id,
        "date": date,
        "original_amount": amount,
        "original_currency": currency,
        "charged_amount": amount,
        "charged_currency": currency,
        "business_name": business_name,
        "is_cash": is_cash,
        "import_id": import_id,
        "credit_card_enum": MANUAL_PROVIDER_ID,
        "source_row_number": transaction_id,
    }
    validation.validate_parsed_rows([row])

    import_row = {
        "import_id": import_id,
        "provider_id": MANUAL_PROVIDER_ID,
        "statement_period": "manual",
        "raw_file": f"manual-{transaction_id}",
        "imported_at": datetime.now().isoformat(),
        "status": "valid",
        "error_message": pd.NA,
        "superseded_by": pd.NA,
        "deleted_at": pd.NA,
    }

    transactions_df = pd.concat(
        [transactions_df, pd.DataFrame([row], columns=TRANSACTION_COLUMNS)], ignore_index=True,
    )
    imports_df = pd.concat(
        [imports_df, pd.DataFrame([import_row], columns=IMPORT_COLUMNS)], ignore_index=True,
    )

    storage.save(transactions_df, imports_df, db_dir)
    fx.ensure_rates_cached(db_dir, [row])


# ---------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------

def ingest(
    files: list[Path],
    db_dir: Path = DB_DIR,
    raw_dir: Path = RAW_DIR,
) -> list[storage.ParsedFileResult]:
    """Parses/validates/phase-assigns each file and merges the results into db_dir via supersession."""

    ensure_directories(raw_dir)

    phase_config = phases.load_phase_config(db_dir)
    results = [parse_and_validate_file(file, phase_config) for file in files]

    for result in results:
        status = "failed" if result.error else "valid"
        print(f"[{status}] {result.file.relative_to(raw_dir)}")

    existing_transactions_df, existing_imports_df = storage.load(db_dir)

    transactions_df, imports_df = storage.merge(
        results, existing_transactions_df, existing_imports_df, raw_dir
    )

    storage.save(transactions_df, imports_df, db_dir)

    # Auto-allocate newly-ingested rows to a matching sub-phase (covers
    # both a plain upload and the Replace flow, since both call this
    # function) — see sub_phases.auto_assign_sub_phases for the matching
    # rule and why this can't just be folded into assign_phase above.
    sub_phases.auto_assign_sub_phases(db_dir, results, sub_phases.load_sub_phases(db_dir))

    # Best-effort: fetch any exchange rates this batch needs that neither
    # fx.EXCHANGE_RATES nor the existing cache already cover, so a report
    # rendered right after doesn't show these rows as unresolved just
    # because the rate table hasn't caught up to today's date yet. Never
    # raises — a network failure here must not fail the ingest itself.
    new_rows = [row for result in results for row in (result.rows or [])]
    fx.ensure_rates_cached(db_dir, new_rows)

    return results
