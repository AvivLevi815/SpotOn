from datetime import date, datetime

import pytest

from src.db import storage
from src.db.validation import TransactionValidationError
from src.domain import phases
from src.pipelines import ingestAll


def test_add_manual_transaction_persists_expected_fields(tmp_path):
    ingestAll.add_manual_transaction(
        tmp_path, date=datetime(2026, 2, 1), business_name="Street food cash", amount=150.0,
        currency="THB", is_cash=True, project_id=1, phase_id=2,
    )

    active_df = storage.load_active_transactions(tmp_path)
    assert len(active_df) == 1
    row = active_df.iloc[0]

    assert row["business_name"] == "Street food cash"
    assert row["date"] == datetime(2026, 2, 1)
    # No separate merchant-vs-billing currency for a hand-recorded amount.
    assert row["original_amount"] == 150.0
    assert row["original_currency"] == "THB"
    assert row["charged_amount"] == 150.0
    assert row["charged_currency"] == "THB"
    assert bool(row["is_cash"]) is True
    assert row["project_id"] == 1
    assert row["phase_id"] == 2
    # Explicitly chosen by the user, not date-matched, so full confidence.
    assert row["phase_confidence"] == 1.0
    assert row["credit_card_enum"] == ingestAll.MANUAL_PROVIDER_ID


def test_add_manual_transaction_creates_its_own_import(tmp_path):
    ingestAll.add_manual_transaction(
        tmp_path, date=datetime(2026, 2, 1), business_name="Street food cash", amount=150.0,
        currency="THB", is_cash=True, project_id=1, phase_id=2,
    )

    _, imports_df = storage.load(tmp_path)
    assert len(imports_df) == 1
    import_row = imports_df.iloc[0]

    assert import_row["provider_id"] == ingestAll.MANUAL_PROVIDER_ID
    assert import_row["statement_period"] == "manual"
    assert import_row["status"] == "valid"


def test_two_manual_transactions_never_supersede_each_other(tmp_path):
    # Every manual entry shares the same statement_period ("manual"), so
    # source_row_number (the transaction's own id) is what has to keep
    # them from colliding on the same override key or superseding one
    # another the way two same-statement-period imports normally would.
    ingestAll.add_manual_transaction(
        tmp_path, date=datetime(2026, 2, 1), business_name="First", amount=10.0,
        currency="ILS", is_cash=True, project_id=1, phase_id=1,
    )
    ingestAll.add_manual_transaction(
        tmp_path, date=datetime(2026, 2, 2), business_name="Second", amount=20.0,
        currency="ILS", is_cash=True, project_id=1, phase_id=1,
    )

    active_df = storage.load_active_transactions(tmp_path)
    assert len(active_df) == 2
    assert set(active_df["source_row_number"]) == {1, 2}

    _, imports_df = storage.load(tmp_path)
    assert len(imports_df) == 2
    assert imports_df["superseded_by"].isna().all()


def test_add_manual_transaction_rejects_invalid_row(tmp_path):
    with pytest.raises(TransactionValidationError):
        ingestAll.add_manual_transaction(
            tmp_path, date=datetime(2026, 2, 1), business_name="", amount=150.0,
            currency="THB", is_cash=True, project_id=1, phase_id=2,
        )


def test_manual_transaction_can_be_individually_overridden(tmp_path):
    # apply_overrides recomputes non-overridden rows from phases_list by
    # date (see docs/decisions/2026-08-18), so "Second" needs a real
    # phase whose range covers its date to stay assigned once "First"'s
    # override is applied — otherwise both would just be unassigned.
    phases.save_phases([
        phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26)),
    ], tmp_path)

    ingestAll.add_manual_transaction(
        tmp_path, date=datetime(2026, 2, 1), business_name="First", amount=10.0,
        currency="ILS", is_cash=True, project_id=1, phase_id=1,
    )
    ingestAll.add_manual_transaction(
        tmp_path, date=datetime(2026, 2, 2), business_name="Second", amount=20.0,
        currency="ILS", is_cash=True, project_id=1, phase_id=1,
    )

    active_df = storage.load_active_transactions(tmp_path)
    first_row = active_df[active_df["business_name"] == "First"].iloc[0]

    phases.upsert_override(
        tmp_path, provider_id=ingestAll.MANUAL_PROVIDER_ID, statement_period="manual",
        source_row_number=int(first_row["source_row_number"]), project_id=0, phase_id=0,
    )

    _, imports_df = storage.load(tmp_path)
    phases_list = phases.load_phases(tmp_path)
    overrides = phases.load_overrides(tmp_path)
    effective_df = phases.apply_overrides(active_df, imports_df, overrides, phases_list)

    resolved = {row["business_name"]: row["phase_id"] for _, row in effective_df.iterrows()}
    # Only the overridden one changed; the other manual entry is untouched.
    assert resolved["First"] == 0
    assert resolved["Second"] == 1
