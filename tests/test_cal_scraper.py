import math
from datetime import date

import httpx
import pytest

from src.scrapers import cal_scraper

# These tests cover only the parts of cal_scraper.py that don't require a
# real browser or the real CAL site: JSON normalization, date parsing, and
# HTTP-call error handling against synthetic responses. The login flow and
# the real request/response shapes are unverified against the live site —
# see the module docstring.


# -- amount sign + row normalization --------------------------------------

def test_normalize_completed_row_regular_charge_is_negative():
    raw = {
        "trnPurchaseDate": "2026-07-15", "merchantName": "  CAL STORE  ",
        "trnAmt": 42.5, "trnCurrencySymbol": "ILS", "trnTypeCode": "regular",
        "amtBeforeConvAndIndex": 42.5, "debCrdCurrencySymbol": "ILS",
    }
    row = cal_scraper._normalize_completed_row(raw)

    assert row["date"] == date(2026, 7, 15)
    assert row["business_name"] == "CAL STORE"
    assert row["original_amount"] == -42.5
    assert row["original_currency"] == "ILS"
    assert row["charged_amount"] == -42.5
    assert row["charged_currency"] == "ILS"
    assert row["is_cash"] is False


def test_normalize_completed_row_credit_type_is_positive():
    raw = {
        "trnPurchaseDate": "2026-07-15", "merchantName": "REFUND CO",
        "trnAmt": 10.0, "trnCurrencySymbol": "ILS", "trnTypeCode": "credit",
        "amtBeforeConvAndIndex": 10.0, "debCrdCurrencySymbol": "ILS",
    }
    row = cal_scraper._normalize_completed_row(raw)

    assert row["original_amount"] == 10.0
    assert row["charged_amount"] == -10.0  # amtBeforeConvAndIndex isn't sign-adjusted by trnTypeCode


def test_normalize_completed_row_missing_charged_amount_is_nan():
    raw = {
        "trnPurchaseDate": "2026-07-15", "merchantName": "STORE", "trnAmt": 5.0,
        "trnCurrencySymbol": "ILS", "trnTypeCode": "regular",
    }
    row = cal_scraper._normalize_completed_row(raw)

    assert math.isnan(row["charged_amount"])
    # Falls back to original currency when no charged-currency field.
    assert row["charged_currency"] == "ILS"


def test_normalize_pending_row_charged_amount_is_always_nan():
    raw = {
        "trnPurchaseDate": "2026-07-20", "merchantName": "PENDING STORE",
        "trnAmt": 15.0, "trnCurrencySymbol": "USD", "trnTypeCode": "regular",
    }
    row = cal_scraper._normalize_pending_row(raw)

    assert row["original_amount"] == -15.0
    assert row["original_currency"] == "USD"
    assert math.isnan(row["charged_amount"])
    assert row["charged_currency"] == "USD"


# -- date parsing -----------------------------------------------------------

def test_parse_cal_date_iso_string():
    assert cal_scraper._parse_cal_date("2026-07-15T00:00:00") == date(2026, 7, 15)


def test_parse_cal_date_plain_iso_date():
    assert cal_scraper._parse_cal_date("2026-07-15") == date(2026, 7, 15)


def test_parse_cal_date_unrecognized_format_raises():
    with pytest.raises(cal_scraper.CalScraperError):
        cal_scraper._parse_cal_date("not-a-date")


# -- API headers --------------------------------------------------------

def test_api_headers_include_token_and_site_id():
    headers = cal_scraper._api_headers("abc123")

    assert headers["Authorization"] == "CALAuthScheme abc123"
    assert headers["X-Site-Id"] == cal_scraper.X_SITE_ID


# -- API response parsing (synthetic transport, no real network) -----------

def _client_with_response(json_body: dict, status_code: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=json_body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_completed_transactions_flattens_debit_dates():
    payload = {
        "result": {
            "bankAccounts": [
                {
                    "debitDates": [
                        {"transactions": [{"id": 1}, {"id": 2}]},
                        {"transactions": [{"id": 3}]},
                    ],
                },
            ],
        },
    }
    client = _client_with_response(payload)

    rows = cal_scraper._fetch_completed_transactions(client, {}, "card-1", 2026, 7)

    assert [r["id"] for r in rows] == [1, 2, 3]


def test_fetch_completed_transactions_missing_bank_accounts_raises():
    client = _client_with_response({"result": {}})

    with pytest.raises(cal_scraper.CalScraperError):
        cal_scraper._fetch_completed_transactions(client, {}, "card-1", 2026, 7)


def test_fetch_pending_transactions_flattens_auth_details():
    payload = {
        "result": {
            "cardsList": [
                {"authDetalisList": [{"id": 1}]},
                {"authDetalisList": [{"id": 2}]},
            ],
        },
    }
    client = _client_with_response(payload)

    rows = cal_scraper._fetch_pending_transactions(client, {}, "card-1")

    assert [r["id"] for r in rows] == [1, 2]


def test_fetch_pending_transactions_missing_cards_list_raises():
    client = _client_with_response({"result": {}})

    with pytest.raises(cal_scraper.CalScraperError):
        cal_scraper._fetch_pending_transactions(client, {}, "card-1")
