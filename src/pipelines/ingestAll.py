from datetime import datetime
from pathlib import Path
import shutil

# ---------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]

RAW_DIR = ROOT / "data" / "raw"
DB_DIR = ROOT / "db"
ARCHIVE_DIR = ROOT / "archive"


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
    """
    Temporary implementation.

    Later this should be replaced by a provider registry.
    """

    parts = [p.lower() for p in file.parts]

    if "cal" in parts:
        return "cal"

    if "isracard" in parts:
        return "isracard"

    raise ValueError(f"Unknown provider for file: {file}")


def parse_file(file: Path):
    """
    Placeholder.

    Eventually:
        parser = get_parser(provider)
        return parser.parse(file)
    """

    provider = detect_provider(file)

    print(f"Parsing [{provider}] {file.relative_to(ROOT)}")

    return None


def save_dataset():
    """
    Placeholder.

    Eventually:
        dataset.save(DB_DIR)
    """

    print("Saving canonical dataset...")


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

    # dataset = CanonicalDataset()

    for file in files:

        parsed = parse_file(file)

        # dataset.merge(parsed)

    save_dataset()

    print("Ingestion complete.")


if __name__ == "__main__":
    main()