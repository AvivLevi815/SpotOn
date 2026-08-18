from datetime import datetime

import pytest

from src.db.validation import TransactionValidationError, validate_parsed_rows


def _valid_row(**overrides) -> dict:
    row = {
        "date": datetime(2026, 1, 1),
        "original_amount": 10.0,
        "original_currency": "ILS",
        "charged_amount": 10.0,
        "charged_currency": "ILS",
        "business_name": "STORE",
        "is_cash": False,
        "source_row_number": 5,
    }
    row.update(overrides)
    return row


def test_valid_rows_pass():
    validate_parsed_rows([_valid_row()])


def test_empty_rows_list_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([])


def test_missing_date_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(date="not-a-date")])


def test_non_numeric_original_amount_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(original_amount="10")])


def test_nan_charged_amount_is_allowed():
    # NaN is the CAL parser's deliberate marker for "not settled yet"
    # (see src/parsers/cal.py) — a genuinely unknown charged amount, not
    # invalid data, so this must not raise.
    validate_parsed_rows([_valid_row(charged_amount=float("nan"))])


def test_non_numeric_charged_amount_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(charged_amount="10")])


def test_nan_original_amount_still_raises():
    # Unlike charged_amount, original_amount has no "not settled yet"
    # case — a merchant amount is always known at purchase time.
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(original_amount=float("nan"))])


def test_empty_original_currency_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(original_currency="")])


def test_empty_charged_currency_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(charged_currency="  ")])


def test_empty_business_name_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(business_name="   ")])


def test_non_bool_is_cash_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(is_cash="False")])


def test_non_positive_source_row_number_raises():
    with pytest.raises(TransactionValidationError):
        validate_parsed_rows([_valid_row(source_row_number=0)])
