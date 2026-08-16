from datetime import datetime
from pathlib import Path
import shutil

from src.db import storage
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

# Temporary defaults for canonical fields with no data source yet
# (project/phase classification, credit-card enum). Applied explicitly
# here rather than inside the provider-specific parsers.
PROJECT_ID_DEFAULT = 0
PHASE_ID_DEFAULT = 0
PHASE_CONFIDENCE_DEFAULT = 0.0


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------

def ensure_directories() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)


def archive_existing_db() -> None:
    """
    Moves the current db folder into archive/db_YYYY-MM-DD_NNN.
    """

    if not DB_DIR.exists():
        return

    today = datetime.now().strftime("%Y-%m-%d")

    serial = 1
    while True:
        candidate = ARCHIVE_DIR / f"db_{today}_{serial:03d}"
        if not candidate.exists():
            break
        serial += 1

    shutil.move(str(DB_DIR), str(candidate))


def create_empty_db() -> None:
    DB_DIR.mkdir(parents=True, exist_ok=True)


def discover_raw_files() -> list[Path]:
    supported_suffixes = {
        ".csv",
        ".xlsx",
        ".xls",
        ".json",
    }

    files = []

    for file in RAW_DIR.rglob("*"):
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


def parse_file(file: Path) -> tuple[int, list[dict]]:
    provider = detect_provider(file)
    provider_id, parse_fn = PROVIDER_PARSERS[provider]

    print(f"Parsing [{provider}] {file.relative_to(ROOT)}")

    rows = parse_fn(file)

    for row in rows:
        row["project_id"] = PROJECT_ID_DEFAULT
        row["phase_id"] = PHASE_ID_DEFAULT
        row["phase_confidence"] = PHASE_CONFIDENCE_DEFAULT
        row["credit_card_enum"] = provider_id

    return provider_id, rows


# ---------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------

def main():

    ensure_directories()

    print("Discovering raw files...")

    files = discover_raw_files()

    print(f"Found {len(files)} files.")

    if len(files) == 0:
        raise RuntimeError(f"No input files found under {RAW_DIR}")

    archive_existing_db()

    create_empty_db()

    parsed_by_file = {file: parse_file(file) for file in files}

    print("Building canonical dataset...")

    transactions_df, import_files_df = storage.build_dataset(parsed_by_file, RAW_DIR)

    print("Saving canonical dataset...")

    storage.save(transactions_df, import_files_df, DB_DIR)

    print("Ingestion complete.")


if __name__ == "__main__":
    main()
