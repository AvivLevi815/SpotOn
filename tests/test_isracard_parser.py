from datetime import datetime

import pytest

from src.parsers import isracard


def test_header_offset_and_basic_row(make_isracard_workbook):
    path = make_isracard_workbook([
        {
            "date": "16.11.25",
            "business_name": "HOTEL AT BOOKING.COM",
            "original_amount": 1395.0,
            "original_currency": "₪",
            "charged_amount": 1395.0,
            "charged_currency": "₪",
            "voucher": "359814274",
            "extra": 'אתר חו"ל',
        }
    ])

    records = isracard.parse(path)

    assert len(records) == 1
    record = records[0]
    assert record["business_name"] == "HOTEL AT BOOKING.COM"
    assert record["date"] == datetime(2025, 11, 16)
    assert record["original_amount"] == 1395.0
    assert record["original_currency"] == "ILS"
    assert record["charged_amount"] == 1395.0
    assert record["charged_currency"] == "ILS"
    assert record["is_cash"] is False
    assert record["source_row_number"] > 0


def test_foreign_currency_row(make_isracard_workbook):
    path = make_isracard_workbook([
        {
            "date": "11.02.26",
            "business_name": "BAYA",
            "original_amount": 23250.0,
            "original_currency": "฿",
            "charged_amount": 2378.45,
            "charged_currency": "₪",
        }
    ])

    records = isracard.parse(path)

    assert len(records) == 1
    assert records[0]["original_currency"] == "THB"
    assert records[0]["charged_currency"] == "ILS"


def test_totals_and_footer_rows_excluded(make_isracard_workbook):
    path = make_isracard_workbook([
        {
            "date": "16.11.25",
            "business_name": "HOTEL",
            "original_amount": 100.0,
            "original_currency": "₪",
            "charged_amount": 100.0,
            "charged_currency": "₪",
        }
    ])

    records = isracard.parse(path)

    assert len(records) == 1
    assert records[0]["business_name"] == "HOTEL"


def test_yen_symbol_with_cny_magnitude_rate_resolves_to_cny(make_isracard_workbook):
    # "¥" is genuinely ambiguous between JPY and CNY. A rate matching
    # CNY's real magnitude (~0.43 ILS/unit, not JPY's ~0.02) means this
    # row is a real Chinese Yuan transaction — a reported real ingestion
    # case, not a hypothetical — and must resolve accordingly end-to-end,
    # not just in the isolated currency-module unit test.
    path = make_isracard_workbook([
        {
            "date": "16.11.25",
            "business_name": "SOME STORE",
            "original_amount": 100.0,
            "original_currency": "¥",
            "charged_amount": 43.0,
            "charged_currency": "₪",
        }
    ])

    records = isracard.parse(path)

    assert len(records) == 1
    assert records[0]["original_currency"] == "CNY"


def test_yen_symbol_with_unresolvable_rate_raises(make_isracard_workbook):
    # A "¥" rate matching neither JPY's nor CNY's expected magnitude
    # can't be resolved from the data available and must raise rather
    # than guessing, end-to-end. 0.1 ILS/unit sits in the gap between
    # JPY's band (up to ~0.06) and CNY's band (from ~0.143).
    path = make_isracard_workbook([
        {
            "date": "16.11.25",
            "business_name": "SOME STORE",
            "original_amount": 100.0,
            "original_currency": "¥",
            "charged_amount": 10.0,
            "charged_currency": "₪",
        }
    ])

    with pytest.raises(ValueError):
        isracard.parse(path)


def test_unrecognized_currency_symbol_raises(make_isracard_workbook):
    path = make_isracard_workbook([
        {
            "date": "16.11.25",
            "business_name": "HOTEL",
            "original_amount": 100.0,
            "original_currency": "XX",
            "charged_amount": 100.0,
            "charged_currency": "₪",
        }
    ])

    with pytest.raises(ValueError):
        isracard.parse(path)
