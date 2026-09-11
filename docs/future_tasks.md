# Future Tasks

Backlog of known rough edges — not urgent, not yet scheduled, but worth fixing when there's time. Add an entry when something is deliberately deferred rather than fixed on the spot; remove an entry once it's done (the git history is the record of when/why).

## A pending-transaction amount correction doesn't trigger a rate fetch

`fx.ensure_rates_cached()` (called at ingest time — see `CLAUDE.md`'s FX conversion section) skips any row that's `fx.is_pending` (a CAL transaction not yet settled, `charged_amount` is `NaN`), since there's nothing to convert yet. If that transaction is later corrected via the Home page's "✎" amount-override dialog (`review_app.py::_render_edit_amount_dialog`) to a foreign currency on a date with no cached rate, it'll still show unresolved — that dialog writes straight to `amount_overrides.csv` and never goes through `ensure_rates_cached`. Small fix (call it there too, same one-line pattern used in `ingestAll.py`), just not done yet since it hasn't caused a reported problem the way the ingest-time gap did.
