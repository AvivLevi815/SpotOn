from datetime import date, datetime

from src.domain import fx


def _row(charged_currency: str, charged_amount: float, day: int = 1, month: int = 2, year: int = 2026) -> dict:
    return {
        "charged_currency": charged_currency,
        "charged_amount": charged_amount,
        "date": datetime(year, month, day),
    }


def test_ils_charged_row_returns_charged_amount_unchanged():
    assert fx.to_nis(_row("ILS", 100.0)) == 100.0


def test_foreign_currency_with_rate_converts(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [
        fx.ExchangeRate(currency="USD", rate_date=date(2026, 2, 1), rate_to_ils=3.7),
    ])

    assert fx.to_nis(_row("USD", 10.0)) == 37.0


def test_foreign_currency_without_rate_is_unresolved(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])

    assert fx.to_nis(_row("USD", 10.0)) is None


def test_nan_charged_amount_is_unresolved_even_for_ils():
    # NaN marks a CAL transaction still settling (see src/parsers/cal.py)
    # whose true charged amount isn't known yet — must not be treated as
    # a real 0/NaN ILS amount just because "ILS" skips the rate lookup.
    assert fx.to_nis(_row("ILS", float("nan"))) is None


def test_nan_charged_amount_is_unresolved_for_foreign_currency(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [
        fx.ExchangeRate(currency="AUD", rate_date=date(2026, 2, 1), rate_to_ils=2.1),
    ])

    assert fx.to_nis(_row("AUD", float("nan"))) is None


def test_get_rate_to_ils_exact_date_match_only(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [
        fx.ExchangeRate(currency="USD", rate_date=date(2026, 2, 1), rate_to_ils=3.7),
    ])

    assert fx.get_rate_to_ils("USD", date(2026, 2, 1)) == 3.7
    assert fx.get_rate_to_ils("USD", date(2026, 2, 2)) is None
    assert fx.get_rate_to_ils("EUR", date(2026, 2, 1)) is None
