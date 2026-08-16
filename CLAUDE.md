# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

SpotOn ingests personal financial data (currently credit card statement exports from CAL and Isracard, plus a calendar export) and normalizes it into a canonical transaction dataset for financial analysis. The project is in early scaffolding stages — the pipeline entry points exist but the parsing/storage logic is mostly placeholders.

## Environment

- Python 3.14, virtualenv at `.venv/` (created via standard `venv`, not Poetry/uv).
- No `requirements.txt`/`pyproject.toml` yet — dependencies currently installed ad hoc into `.venv`: `pandas`, `openpyxl`, `numpy`. Activate with `source .venv/bin/activate` before running scripts.
- Run scripts as modules from repo root so the `parents[N]`-based path resolution in each script resolves correctly, e.g.:
  ```
  .venv/bin/python -m src.pipelines.ingestAll
  .venv/bin/python -m src.scripts.inspectRawData
  ```

## Data layout (not committed to git)

`data/` is git-ignored entirely. Raw provider exports live under `data/raw/<provider>/<year>/<month>.xlsx`, e.g. `data/raw/cal/2026/03.xlsx`, `data/raw/isracard/2025/12.xlsx`. Provider is inferred from the directory name (see `detect_provider` in `src/pipelines/ingestAll.py`), so new raw files must be dropped under a directory named after their provider.

## Architecture

- `src/pipelines/ingestAll.py` — the main ingestion pipeline. Flow: discover raw files under `data/raw/` → archive the existing `db/` directory (timestamped, into `archive/`) → create a fresh `db/` → parse each file (provider-specific parser, currently a placeholder) → merge into a canonical dataset → save. The `CanonicalDataset`/`dataset.merge`/`dataset.save` calls are commented-out placeholders for work not yet implemented; `src/db/`, `src/parsers/`, `src/archive/` are empty directories reserved for that work.
- `src/scripts/inspectRawData.py` — exploratory tool for understanding provider Excel formats before writing parsers. Locates the first `.xlsx`/`.xls` file per provider, then dumps sheet names, shapes, first 20 rows, and rows matching Hebrew financial keywords (עסקאות/חיוב/דולר/תאריך/סכום/בית עסק). Also inspects raw `openpyxl` cell `number_format` strings, since CAL encodes currency in cell formatting rather than as a plain value (see Decision Log).
- `docs/decisions/` — dated decision logs recording canonical-model and parsing design decisions. **Read `docs/decisions/2026-08-04` before touching the transaction schema or provider parsers** — it documents non-obvious constraints future parsing work must honor:
  - Canonical fields are `original_amount`/`original_currency` and `charged_amount`/`charged_currency` (not `converted_*`) because the merchant currency and the credit-card billing currency can differ.
  - CAL currency must be read from Excel cell number-format metadata via `openpyxl` (e.g. `[$THB]`), never inferred from the numeric value alone or from CAL's Hebrew section headers (a "charged in USD" section can still contain a non-USD original transaction).
  - `transaction_type` is intentionally ignored for now.
  - Refunds are kept as negative transactions, not filtered out.
  - Parsers must not generate record IDs — that's the storage layer's responsibility.
  - Every transaction must carry `source_row_number` for traceability back to the original provider file.
  - Raw financial files and generated datasets are local-only and must never be committed; the repo holds code, schemas, parsers, and pipelines only.

`main.py` is an unused PyCharm scaffold file, not part of the pipeline.
