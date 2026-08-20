from pathlib import Path

import pytest

from src.db import storage
from src.db.schema import IMPORT_COLUMNS, TRANSACTION_COLUMNS
from src.pipelines import ingestAll

RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"


@pytest.mark.skipif(not RAW_DIR.exists(), reason="No local data/raw directory present")
def test_ingest_all_real_files_smoke(tmp_path):
    db_dir = tmp_path / "db"

    files = ingestAll.discover_raw_files(RAW_DIR)
    results = ingestAll.ingest(files=files, db_dir=db_dir)
    assert all(r.error is None for r in results)

    transactions_df, imports_df = storage.load(db_dir)
    active_df = storage.load_active_transactions(db_dir)

    assert len(active_df) > 0
    assert list(transactions_df.columns) == TRANSACTION_COLUMNS
    # charged_amount is deliberately excluded: NaN there marks a real CAL
    # transaction still settling, whose charged amount isn't known yet
    # (see src/parsers/cal.py) — not missing/invalid data.
    assert not transactions_df[[
        "transaction_id",
        "date",
        "original_amount",
        "original_currency",
        "charged_currency",
        "business_name",
        "import_id",
        "source_row_number",
    ]].isnull().any().any()

    assert len(imports_df) > 0
    assert list(imports_df.columns) == IMPORT_COLUMNS
    assert set(imports_df["provider_id"]) <= {0, 1}
    assert (imports_df["status"] == "valid").all()
