from datetime import datetime

import pytest

from src.parsers import cal


def test_single_ils_table(make_cal_workbook):
    path = make_cal_workbook([
        {
            "rows": [
                {
                    "date": datetime(2026, 2, 28),
                    "business_name": "AIRBNB * HM2B59B83M",
                    "original_amount": 663.9,
                    "original_format": "[$₪] #,##0.00",
                    "charged_amount": 663.9,
                    "charged_format": "[$₪] #,##0.00",
                    "category": "תיירות",
                },
                {
                    "date": datetime(2026, 2, 27),
                    "business_name": "SUPERMARKET",
                    "original_amount": 100.0,
                    "original_format": "[$₪] #,##0.00",
                    "charged_amount": 100.0,
                    "charged_format": "[$₪] #,##0.00",
                    "category": "מזון",
                },
            ]
        }
    ])

    records = cal.parse(path)

    assert len(records) == 2
    first = records[0]
    assert first["business_name"] == "AIRBNB * HM2B59B83M"
    assert first["date"] == datetime(2026, 2, 28)
    assert first["original_amount"] == 663.9
    assert first["original_currency"] == "ILS"
    assert first["charged_amount"] == 663.9
    assert first["charged_currency"] == "ILS"
    assert first["is_cash"] is False
    assert first["source_row_number"] > 0


def test_multi_table_with_foreign_currency_section(make_cal_workbook):
    path = make_cal_workbook([
        {
            "rows": [
                {
                    "date": datetime(2026, 2, 28),
                    "business_name": "ILS PURCHASE",
                    "original_amount": 50.0,
                    "original_format": "[$₪] #,##0.00",
                    "charged_amount": 50.0,
                    "charged_format": "[$₪] #,##0.00",
                },
            ],
        },
        {
            "section_title": "עסקאות שחויבו בדולר",
            "rows": [
                {
                    "date": datetime(2026, 3, 1),
                    "business_name": "MEETCARRENT.COM",
                    "original_amount": 9095.0,
                    "original_format": "[$THB] #,##0.00",
                    "charged_amount": 913.89,
                    "charged_format": "[$₪] #,##0.00",
                },
                {
                    "date": datetime(2026, 3, 2),
                    "business_name": "AIRALO",
                    "original_amount": 4.0,
                    "original_format": "[$$] #,##0.00",
                    "charged_amount": 4.0,
                    "charged_format": "[$$] #,##0.00",
                },
            ],
        },
    ])

    records = cal.parse(path)

    assert len(records) == 3

    thb_row = next(r for r in records if r["business_name"] == "MEETCARRENT.COM")
    assert thb_row["original_currency"] == "THB"
    assert thb_row["charged_currency"] == "ILS"
    assert thb_row["original_amount"] == 9095.0
    assert thb_row["charged_amount"] == 913.89

    usd_row = next(r for r in records if r["business_name"] == "AIRALO")
    assert usd_row["original_currency"] == "USD"
    assert usd_row["charged_currency"] == "USD"


def test_missing_charged_amount_defaults_to_zero(make_cal_workbook):
    path = make_cal_workbook([
        {
            "rows": [
                {
                    "date": datetime(2026, 2, 28),
                    "business_name": "דמי כרטיס בנק הפועלים מסטר",
                    "original_amount": 22.29,
                    "original_format": "[$₪] #,##0.00",
                    "charged_amount": None,
                    "transaction_type": "דמי חבר",
                },
            ]
        }
    ])

    records = cal.parse(path)

    assert len(records) == 1
    assert records[0]["charged_amount"] == 0.0
    assert records[0]["charged_currency"] == "ILS"


def test_footer_and_separator_rows_excluded(make_cal_workbook):
    path = make_cal_workbook([
        {
            "rows": [
                {
                    "date": datetime(2026, 2, 28),
                    "business_name": "STORE",
                    "original_amount": 10.0,
                    "original_format": "[$₪] #,##0.00",
                    "charged_amount": 10.0,
                    "charged_format": "[$₪] #,##0.00",
                },
            ]
        }
    ])

    records = cal.parse(path)

    assert len(records) == 1
    assert records[0]["business_name"] == "STORE"


def test_unrecognized_currency_token_raises(make_cal_workbook):
    path = make_cal_workbook([
        {
            "rows": [
                {
                    "date": datetime(2026, 2, 28),
                    "business_name": "STORE",
                    "original_amount": 10.0,
                    "original_format": "[$XXX] #,##0.00",
                    "charged_amount": 10.0,
                    "charged_format": "[$XXX] #,##0.00",
                },
            ]
        }
    ])

    with pytest.raises(ValueError):
        cal.parse(path)
