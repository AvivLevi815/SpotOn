from pathlib import Path

import pandas as pd
import pytest

from src.db.schema import IMPORT_FILE_COLUMNS, TRANSACTION_COLUMNS
from src.pipelines import ingestAll

RAW_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"


@pytest.mark.skipif(not RAW_DIR.exists(), reason="No local data/raw directory present")
def test_ingest_all_real_files_smoke():
    ingestAll.main()

    transactions_path = ingestAll.DB_DIR / "transactions.csv"
    import_files_path = ingestAll.DB_DIR / "import_files.csv"

    assert transactions_path.exists()
    assert import_files_path.exists()

    transactions_df = pd.read_csv(transactions_path)
    import_files_df = pd.read_csv(import_files_path)

    assert len(transactions_df) > 0
    assert list(transactions_df.columns) == TRANSACTION_COLUMNS
    assert not transactions_df[[
        "transaction_id",
        "date",
        "original_amount",
        "original_currency",
        "charged_amount",
        "charged_currency",
        "business_name",
        "import_file_id",
        "source_row_number",
    ]].isnull().any().any()

    assert len(import_files_df) > 0
    assert list(import_files_df.columns) == IMPORT_FILE_COLUMNS
    assert set(import_files_df["provider_id"]) <= {0, 1}
