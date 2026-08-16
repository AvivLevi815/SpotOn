from pathlib import Path

from src.db import storage, validation
from src.domain import phases
from src.parsers import cal, isracard

# ---------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[2]

RAW_DIR = ROOT / "data" / "raw"
DB_DIR = ROOT / "db"

# ---------------------------------------------------------------------
# Provider registry: provider name -> (provider_id, parse_fn)
# ---------------------------------------------------------------------

PROVIDER_PARSERS = {
    "cal": (0, cal.parse),
    "isracard": (1, isracard.parse),
}

# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def ensure_directories(raw_dir: Path = RAW_DIR) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)


def discover_raw_files(raw_dir: Path = RAW_DIR) -> list[Path]:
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


def parse_and_validate_file(file: Path) -> storage.ParsedFileResult:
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
        project_id, phase_id, phase_confidence = phases.assign_phase(provider_id, statement_period, row)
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


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def ingest(
    files: list[Path] | None = None,
    db_dir: Path = DB_DIR,
    raw_dir: Path = RAW_DIR,
) -> list[storage.ParsedFileResult]:
    ensure_directories(raw_dir)

    if files is None:
        print("Discovering raw files...")

        files = discover_raw_files(raw_dir)

        print(f"Found {len(files)} files.")

        if len(files) == 0:
            raise RuntimeError(f"No input files found under {raw_dir}")

    results = [parse_and_validate_file(file) for file in files]

    for result in results:
        status = "failed" if result.error else "valid"
        print(f"[{status}] {result.file.relative_to(raw_dir)}")

    existing_transactions_df, existing_imports_df = storage.load(db_dir)

    transactions_df, imports_df = storage.merge(
        results, existing_transactions_df, existing_imports_df, raw_dir
    )

    storage.save(transactions_df, imports_df, db_dir)

    print("Ingestion complete.")

    return results


def main():
    ingest()


if __name__ == "__main__":
    main()
