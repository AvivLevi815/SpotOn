# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

SpotOn ingests personal financial data (credit card statement exports from CAL and Isracard) and normalizes it into a canonical transaction dataset, which is then tagged with a trip/project "phase" and summarized (e.g. total spend in NIS for a given phase). It has moved past initial scaffolding: parsing, storage, phase assignment, FX conversion, reporting, and a Streamlit upload/review UI are all implemented and tested.

## Commands

```bash
source .venv/bin/activate                      # Python 3.14 venv; deps in requirements.txt (no pyproject.toml)

python -m src.scripts.inspectRawData            # dump raw provider Excel structure (for building/debugging parsers)
python -m src.reports.phase_report <phase_id>   # print a phase's spend report (any phase, not just Thailand)
streamlit run src/ui/review_app.py              # the app: Home = per-phase totals/per-transaction review, Upload page = ingest/remove statements, Edit Phases page = rename/redate a phase

pytest                                          # run full test suite
pytest tests/test_fx.py                         # single test file
pytest tests/test_fx.py::test_name -v           # single test
```

There is no CLI/bulk ingestion path — `ingestAll.ingest(files=[...])` always takes an explicit file list and is only ever called by the Upload page, one file at a time. Run scripts as modules (`python -m ...`) from the repo root — each resolves paths via `Path(__file__).resolve().parents[N]`, which breaks if run any other way. The Streamlit pages are the exception (invoked via `streamlit run`) and each manually inserts the repo root onto `sys.path` for that reason — `src/ui/pages/upload.py` is one directory deeper than `src/ui/review_app.py`, so its `parents[N]` index differs.

## Architecture

**Pipeline (`src/pipelines/ingestAll.py`)**: the Upload page writes an uploaded file to `data/raw/<provider>/<year>/<month>.xlsx` (provider/month chosen explicitly in the UI, since there's no folder path to infer them from before the file is written) and calls `ingest(files=[that_path])` → provider is inferred from the directory name (`detect_provider`) → the file is parsed by a provider-specific parser → parsed rows are validated (`src/db/validation.py`) → each row gets a `project_id`/`phase_id` via `src/domain/phases.assign_phase` → results are merged into `db/transactions.csv` + `db/imports.csv` (`src/db/storage.py`) and written atomically. `ingest()` always takes an explicit file list — there's no discover-everything/bulk mode.

**Import supersession, not overwrite**: re-ingesting a statement for a `(provider_id, statement_period)` that was already imported doesn't delete or mutate old rows — it appends a new import and sets `superseded_by` on the old one. `storage.load_active_transactions()` / reports always filter to non-superseded, `status == "valid"` imports. This keeps a full audit trail of "what did the system believe before." A parser exception doesn't stop the run — that file's import row is recorded with `status="failed"` and an `error_message`, and other files still proceed.

**Hard deletion (the one exception to "never delete")**: the Upload page's "remove" action, only offered on currently-active imports, calls `ingestAll.remove_import()` — this hard-deletes that import's transaction rows via `storage.delete_import()` (unlike supersession, these rows are gone, not kept) but keeps the import's row in `imports.csv` with `status="deleted"` + `deleted_at`, and archives the raw file into `archive/<stem>_deleted_<timestamp>_<serial>.xlsx` via `archive_raw_file()`. Only active imports are removable: every re-upload for a `(provider, month)` overwrites the same path, so a superseded import's original file bytes are already gone by the time something replaces it — there's nothing distinct left to archive. See `docs/decisions/2026-08-17`.

**Canonical transaction model** (`src/db/schema.py`): fields are `original_amount`/`original_currency` (merchant currency) and `charged_amount`/`charged_currency` (card billing currency) — never `converted_*` — because the two can legitimately differ (e.g. a EUR purchase charged in USD). `source_row_number` traces every row back to its position in the raw provider file; parsers never generate IDs (that's storage's job, via `_next_id`). See `docs/decisions/2026-08-04` before touching this model or the parsers.

**Provider parsers** (`src/parsers/cal.py`, `isracard.py`): both scan for a Hebrew header row (`תאריך`/`בית עסק`) and read rows until the table ends. CAL is the tricky one: currency is read from the Excel cell's `number_format` string (e.g. `[$THB]`) via `src/parsers/currency.py`, not from the numeric value or from CAL's Hebrew section titles (a "charged in USD" section can still contain a non-USD original-currency transaction). Isracard reads currency from a plain-text symbol column instead. Both raise on any unrecognized currency token rather than guessing. CAL's `charged_amount` cell can be blank for two different reasons, distinguished via its remarks column: a domestic ILS fee row with nothing to convert (defaults `charged_amount` to `original_amount`) vs. a foreign-currency purchase CAL hasn't finished settling yet (encoded as `NaN` — genuinely unknown, not zero — which `fx.to_nis()` and `src/db/validation.py` both treat as a deliberate, allowed value, not invalid data). See `docs/decisions/2026-08-20`.

**Phases/projects** (`src/domain/phases.py`): `Project` → `Phase` is a two-level hierarchy (e.g. "2026 Trip" → "Thailand"), stored as CSVs under `db/` (not hardcoded — a review UI needs to create them at runtime). `assign_phase` checks a manual override table first (keyed by `(provider_id, statement_period, source_row_number)`, not `transaction_id`, since `transaction_id` is reassigned on every re-ingestion of a statement), then falls through to date-range matching against `phases_list` (first match wins, phases assumed non-overlapping). An override of `(project_id=0, phase_id=0)` explicitly means "unassigned," distinct from no override at all. This result is stamped onto `transactions.csv` at ingestion time, but that stamp is only a starting point, not the final word: `apply_overrides()` (used by both the UI and reports) recomputes the effective project_id/phase_id on every load — an override still wins outright, but absent one, phase membership is re-derived fresh from the *current* `phases_list`'s date ranges rather than trusting the stored value. This is what makes adding a new phase (or editing an existing one's date range) apply retroactively to already-ingested transactions without re-ingesting anything — see `docs/decisions/2026-08-18`. See `docs/decisions/2026-08-16` for why the override mechanism replaced an earlier per-phase include/exclude design.

**FX conversion** (`src/domain/fx.py`): a small hardcoded table of historical USD/ILS rates for the exact dates that occur in current data (fetched from ECB via frankfurter.dev, not a live-rate service). `to_nis()` converts `charged_amount` (what the card issuer actually charged), not `original_amount`. Lookup is exact `(currency, date)` match only — no interpolation/nearest-date fallback — so a missing rate returns `None` and is surfaced as "unresolved" rather than silently approximated or guessed.

**Reports/UI** (`src/reports/`, `src/ui/`): `phase_summary.py` (all phases at once) and `phase_report.py` (one phase, parameterized by `phase_id`, with currency-breakdown detail) both operate purely on the canonical, override-applied DataFrame — no provider-specific logic. `src/ui/review_app.py` (Home page) is the read/write surface for phase corrections: editing a transaction's phase in the table calls `phases.upsert_override` (last write wins, no override history) and reruns; each phase row's expander calls `phase_report()` on demand. `src/ui/pages/upload.py` is the only way to get data into the system — see the Pipeline section above. `src/ui/pages/edit_phases.py` lets a phase's name/project/dates be changed after the fact — since phase membership is recomputed from `phases_list` on every load (see `docs/decisions/2026-08-18`), a date change alone reallocates transactions with no re-ingestion needed, and rejects `start_date > end_date`. Both this page and the Home page's "Add a new phase" form call `widgets.clear_phase_row_widget_state()` after any save that can change a transaction's recomputed phase, to avoid a stale-widget-state bug — see `docs/decisions/2026-08-19`.

## Data layout (not committed to git)

`data/`, `db/`, and `archive/` are all git-ignored — the repo holds code, schemas, parsers, and pipelines only; raw statements, generated datasets, and archived deleted files are all local-only. Raw provider exports live under `data/raw/<provider>/<year>/<month>.xlsx`. `db/` holds the generated CSVs (`transactions.csv`, `imports.csv`, `projects.csv`, `phases.csv`, `phase_overrides.csv`). `archive/` holds raw files removed via the Upload page's "remove" action (not a whole-`db/` snapshot — that older mechanism was retired once import supersession made it redundant; see `docs/decisions/2026-08-17`). A fresh clone has none of this — `phases.ensure_seeded()` seeds `projects.csv`/`phases.csv` with the original hardcoded "2026 Trip"/"Thailand" values on first run so already-assigned `project_id=1`/`phase_id=1` data stays valid without a migration step.

## Decision logs

`docs/decisions/` contains dated logs of non-obvious design decisions and why they were made — read the relevant one before changing the area it covers:
- `docs/decisions/2026-08-04` — canonical transaction model, CAL currency detection, refund handling, ID ownership.
- `docs/decisions/2026-08-16` — phase override mechanism, project/phase moving from hardcoded to data-backed config.
- `docs/decisions/2026-08-17` — hard deletion of transactions on file removal, the reintroduced (narrower) `archive/`, why removal is active-imports-only.
- `docs/decisions/2026-08-18` — why phase date-range matching is recomputed on every load instead of trusting the value stamped at ingestion.
- `docs/decisions/2026-08-19` — a stale per-row Streamlit widget key was turning "add a phase" into a silent data-corrupting bug, not just a refresh problem; general lesson on `key`-bound widget state going stale when the "correct" value changes for reasons other than that widget being touched.
- `docs/decisions/2026-08-20` — a blank CAL `charged_amount` cell meant two different things (no conversion needed vs. not settled yet), both silently defaulted to 0; now distinguished via CAL's own remarks column, with "not settled yet" encoded as NaN and treated as unresolved rather than a real zero.
