from datetime import date, datetime

import pandas as pd
import pytest

from src.domain import amount_overrides, phases, routes, statement_replace


# -- match_transactions ---------------------------------------------------

def _txn_row(source_row_number, day, business_name="STORE", amount=10.0, currency="ILS", transaction_id=None):
    return {
        "source_row_number": source_row_number,
        "date": datetime(2026, 7, day),
        "original_amount": amount,
        "original_currency": currency,
        "business_name": business_name,
        "transaction_id": transaction_id if transaction_id is not None else source_row_number,
    }


def test_match_transactions_pairs_identical_rows():
    old_rows = pd.DataFrame([_txn_row(1, 1, "A"), _txn_row(2, 2, "B")])
    new_rows = pd.DataFrame([_txn_row(1, 1, "A", transaction_id=11), _txn_row(2, 2, "B", transaction_id=12)])

    result = statement_replace.match_transactions(old_rows, new_rows)

    assert len(result.matched) == 2
    assert result.new_only == []
    assert result.missing == []
    matched_pairs = {(old["source_row_number"], new["transaction_id"]) for old, new in result.matched}
    assert matched_pairs == {(1, 11), (2, 12)}


def test_match_transactions_flags_brand_new_row():
    old_rows = pd.DataFrame([_txn_row(1, 1, "A")])
    new_rows = pd.DataFrame([_txn_row(1, 1, "A", transaction_id=11), _txn_row(2, 5, "NEW STORE", transaction_id=12)])

    result = statement_replace.match_transactions(old_rows, new_rows)

    assert len(result.matched) == 1
    assert len(result.new_only) == 1
    assert result.new_only[0]["business_name"] == "NEW STORE"
    assert result.missing == []


def test_match_transactions_flags_missing_row():
    old_rows = pd.DataFrame([_txn_row(1, 1, "A"), _txn_row(2, 2, "GONE")])
    new_rows = pd.DataFrame([_txn_row(1, 1, "A", transaction_id=11)])

    result = statement_replace.match_transactions(old_rows, new_rows)

    assert len(result.matched) == 1
    assert result.new_only == []
    assert len(result.missing) == 1
    assert result.missing[0]["business_name"] == "GONE"


def test_match_transactions_pairs_duplicates_positionally():
    # Two identical coffee purchases same day/amount/merchant on both
    # sides must pair 1:1, not both collide onto one new row leaving the
    # other stranded as both new_only and missing.
    old_rows = pd.DataFrame([_txn_row(1, 1, "COFFEE"), _txn_row(2, 1, "COFFEE")])
    new_rows = pd.DataFrame([
        _txn_row(1, 1, "COFFEE", transaction_id=11), _txn_row(2, 1, "COFFEE", transaction_id=12),
    ])

    result = statement_replace.match_transactions(old_rows, new_rows)

    assert len(result.matched) == 2
    assert result.new_only == []
    assert result.missing == []


def test_match_transactions_settled_amount_shows_as_new_and_missing():
    # Exact-match tradeoff: a charged_amount settling between statements
    # doesn't affect the key (original_amount/currency, not charged), but
    # a genuinely different original_amount (e.g. a currency mismatch)
    # would not match, and correctly surfaces as new + missing.
    old_rows = pd.DataFrame([_txn_row(1, 1, "STORE", amount=10.0)])
    new_rows = pd.DataFrame([_txn_row(1, 1, "STORE", amount=12.5, transaction_id=11)])

    result = statement_replace.match_transactions(old_rows, new_rows)

    assert result.matched == []
    assert len(result.new_only) == 1
    assert len(result.missing) == 1


# -- suggested_state --------------------------------------------------------

@pytest.fixture
def seeded_phase(tmp_path):
    project = phases.Project(project_id=1, name="Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
    phase = phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 7, 1), end_date=date(2026, 7, 31))
    phases.save_projects([project], tmp_path)
    phases.save_phases([phase], tmp_path)
    return tmp_path


def test_suggested_state_uses_plain_date_match_when_no_override(seeded_phase):
    old_row = _txn_row(5, 15, "STORE")

    result = statement_replace.suggested_state(seeded_phase, provider_id=0, statement_period="2026-07", old_row=old_row)

    assert result.project_id == 1
    assert result.phase_id == 1
    assert result.is_phase_overridden is False
    assert result.is_amount_overridden is False


def test_suggested_state_prefers_explicit_phase_override(seeded_phase):
    phases.upsert_override(seeded_phase, provider_id=0, statement_period="2026-07", source_row_number=5, project_id=0, phase_id=0)
    old_row = _txn_row(5, 15, "STORE")

    result = statement_replace.suggested_state(seeded_phase, provider_id=0, statement_period="2026-07", old_row=old_row)

    assert (result.project_id, result.phase_id) == (0, 0)
    assert result.is_phase_overridden is True


def test_suggested_state_surfaces_amount_override(seeded_phase):
    amount_overrides.upsert_amount_override(
        seeded_phase, provider_id=0, statement_period="2026-07", source_row_number=5,
        charged_amount=71.23, charged_currency="AUD", note="settled",
    )
    old_row = _txn_row(5, 15, "STORE")

    result = statement_replace.suggested_state(seeded_phase, provider_id=0, statement_period="2026-07", old_row=old_row)

    assert result.is_amount_overridden is True
    assert result.charged_amount == 71.23
    assert result.charged_currency == "AUD"
    assert result.amount_note == "settled"


# -- finalize_replace ---------------------------------------------------

def test_finalize_replace_skips_phase_override_matching_natural_default(seeded_phase):
    new_row = _txn_row(5, 15, "STORE", transaction_id=101)
    decision = statement_replace.RowDecision(
        new_row=pd.Series(new_row), old_transaction_id=1,
        chosen_project_id=1, chosen_phase_id=1,
    )

    statement_replace.finalize_replace(seeded_phase, provider_id=0, statement_period="2026-07", decisions=[decision])

    assert phases.load_overrides(seeded_phase) == {}


def test_finalize_replace_writes_phase_override_that_diverges_from_natural(seeded_phase):
    new_row = _txn_row(5, 15, "STORE", transaction_id=101)
    decision = statement_replace.RowDecision(
        new_row=pd.Series(new_row), old_transaction_id=1,
        chosen_project_id=0, chosen_phase_id=0,
    )

    statement_replace.finalize_replace(seeded_phase, provider_id=0, statement_period="2026-07", decisions=[decision])

    assert phases.load_overrides(seeded_phase) == {(0, "2026-07", 5): (0, 0)}


def test_finalize_replace_writes_amount_override_when_chosen(seeded_phase):
    new_row = _txn_row(5, 15, "STORE", transaction_id=101)
    decision = statement_replace.RowDecision(
        new_row=pd.Series(new_row), old_transaction_id=1,
        chosen_project_id=1, chosen_phase_id=1,
        chosen_charged_amount=71.23, chosen_charged_currency="AUD", chosen_amount_note="settled",
    )

    statement_replace.finalize_replace(seeded_phase, provider_id=0, statement_period="2026-07", decisions=[decision])

    assert amount_overrides.load_amount_overrides(seeded_phase) == {(0, "2026-07", 5): (71.23, "AUD", "settled")}


def test_finalize_replace_repoints_transaction_links_for_matched_rows(seeded_phase):
    routes.save_transaction_links([routes.TransactionLink(link_id=1, component_id=9, transaction_id=1)], seeded_phase)

    new_row = _txn_row(5, 15, "STORE", transaction_id=101)
    decision = statement_replace.RowDecision(
        new_row=pd.Series(new_row), old_transaction_id=1,
        chosen_project_id=1, chosen_phase_id=1,
    )

    statement_replace.finalize_replace(seeded_phase, provider_id=0, statement_period="2026-07", decisions=[decision])

    links = routes.load_transaction_links(seeded_phase)
    assert len(links) == 1
    assert links[0].transaction_id == 101
    assert links[0].component_id == 9


def test_finalize_replace_leaves_links_untouched_for_new_only_rows(seeded_phase):
    routes.save_transaction_links([routes.TransactionLink(link_id=1, component_id=9, transaction_id=1)], seeded_phase)

    new_row = _txn_row(2, 6, "NEW STORE", transaction_id=202)
    decision = statement_replace.RowDecision(
        new_row=pd.Series(new_row), old_transaction_id=None,
        chosen_project_id=1, chosen_phase_id=1,
    )

    statement_replace.finalize_replace(seeded_phase, provider_id=0, statement_period="2026-07", decisions=[decision])

    links = routes.load_transaction_links(seeded_phase)
    assert links[0].transaction_id == 1
