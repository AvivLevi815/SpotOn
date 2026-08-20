import pandas as pd
import pytest

from src.domain import amount_overrides


# -- load/upsert/delete round trip ---------------------------------------

def test_load_returns_empty_dict_when_file_missing(tmp_path):
    assert amount_overrides.load_amount_overrides(tmp_path) == {}


def test_upsert_and_load_round_trip(tmp_path):
    amount_overrides.upsert_amount_override(
        tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=71.23, charged_currency="AUD", note="settled",
    )

    result = amount_overrides.load_amount_overrides(tmp_path)

    assert result == {(0, "2026-09", 6): (71.23, "AUD", "settled")}


def test_note_is_optional(tmp_path):
    amount_overrides.upsert_amount_override(
        tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=71.23, charged_currency="AUD",
    )

    result = amount_overrides.load_amount_overrides(tmp_path)

    assert result == {(0, "2026-09", 6): (71.23, "AUD", None)}


def test_upsert_overwrites_existing_row_for_same_key(tmp_path):
    amount_overrides.upsert_amount_override(
        tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=71.23, charged_currency="AUD", note="first guess",
    )
    amount_overrides.upsert_amount_override(
        tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=72.10, charged_currency="AUD", note="bank confirmed",
    )

    result = amount_overrides.load_amount_overrides(tmp_path)

    assert result == {(0, "2026-09", 6): (72.10, "AUD", "bank confirmed")}


def test_upsert_keeps_rows_for_different_keys(tmp_path):
    amount_overrides.upsert_amount_override(
        tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=71.23, charged_currency="AUD",
    )
    amount_overrides.upsert_amount_override(
        tmp_path, provider_id=0, statement_period="2026-09", source_row_number=7,
        charged_amount=471.17, charged_currency="AUD",
    )

    result = amount_overrides.load_amount_overrides(tmp_path)

    assert set(result.keys()) == {(0, "2026-09", 6), (0, "2026-09", 7)}


def test_note_over_max_length_raises(tmp_path):
    with pytest.raises(ValueError):
        amount_overrides.upsert_amount_override(
            tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6,
            charged_amount=71.23, charged_currency="AUD", note="this note is way too long",
        )


def test_delete_removes_the_override(tmp_path):
    amount_overrides.upsert_amount_override(
        tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6,
        charged_amount=71.23, charged_currency="AUD",
    )

    amount_overrides.delete_amount_override(tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6)

    assert amount_overrides.load_amount_overrides(tmp_path) == {}


def test_delete_is_a_no_op_when_nothing_to_delete(tmp_path):
    amount_overrides.delete_amount_override(tmp_path, provider_id=0, statement_period="2026-09", source_row_number=6)

    assert amount_overrides.load_amount_overrides(tmp_path) == {}


# -- apply_amount_overrides: display-time overlay ------------------------

def _row(transaction_id, provider_id, statement_period, source_row_number, charged_amount, charged_currency):
    return {
        "transaction_id": transaction_id, "provider_id": provider_id, "statement_period": statement_period,
        "source_row_number": source_row_number, "charged_amount": charged_amount, "charged_currency": charged_currency,
    }


def test_apply_overlays_matching_override():
    df = pd.DataFrame([_row(1, 0, "2026-09", 6, float("nan"), "AUD")])
    overrides = {(0, "2026-09", 6): (71.23, "AUD", "settled")}

    result = amount_overrides.apply_amount_overrides(df, overrides)

    row = result.iloc[0]
    assert row["charged_amount"] == 71.23
    assert row["charged_currency"] == "AUD"
    assert bool(row["is_amount_overridden"]) is True
    assert row["amount_override_note"] == "settled"
    # The pre-overlay (parsed) value is preserved separately, since
    # transactions.csv itself was never modified by the correction — this
    # is what lets the UI show "what it originally was" next to revert.
    assert row["parsed_charged_amount"] != row["parsed_charged_amount"]  # NaN
    assert row["parsed_charged_currency"] == "AUD"


def test_apply_leaves_non_overridden_rows_untouched():
    df = pd.DataFrame([_row(1, 0, "2026-09", 6, 100.0, "ILS")])

    result = amount_overrides.apply_amount_overrides(df, amount_overrides={})

    row = result.iloc[0]
    assert row["charged_amount"] == 100.0
    assert row["charged_currency"] == "ILS"
    assert bool(row["is_amount_overridden"]) is False
    assert row["amount_override_note"] is None


def test_apply_can_change_currency_too():
    df = pd.DataFrame([_row(1, 0, "2026-09", 6, 100.0, "JPY")])
    overrides = {(0, "2026-09", 6): (12.5, "CNY", None)}

    result = amount_overrides.apply_amount_overrides(df, overrides)

    row = result.iloc[0]
    assert row["charged_amount"] == 12.5
    assert row["charged_currency"] == "CNY"


def test_apply_handles_no_transactions():
    df = pd.DataFrame(columns=["transaction_id", "provider_id", "statement_period", "source_row_number", "charged_amount", "charged_currency"])

    result = amount_overrides.apply_amount_overrides(df, amount_overrides={})

    assert result.empty
    assert "is_amount_overridden" in result.columns
    assert "amount_override_note" in result.columns
