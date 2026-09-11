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


# -- real table coverage --------------------------------------------------
# Not monkeypatched: these check the actual committed EXCHANGE_RATES table
# has no gaps for dates transactions are known to occur on, the same kind
# of silent-exclusion regression documented in the Japan-phase backfill
# comment in fx.py — a phase's total looks fine (no exception) but quietly
# excludes every transaction past the table's last covered date.

def test_real_table_covers_thailand_2_and_australia_phase_dates():
    for day in [17, 18, 19, 21, 22, 23, 24, 25, 26, 27, 28, 29, 31]:
        assert fx.get_rate_to_ils("USD", date(2026, 8, day)) is not None, f"missing USD rate for 2026-08-{day}"
    assert fx.get_rate_to_ils("USD", date(2026, 9, 1)) is not None


def test_get_rate_to_ils_exact_date_match_only(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [
        fx.ExchangeRate(currency="USD", rate_date=date(2026, 2, 1), rate_to_ils=3.7),
    ])

    assert fx.get_rate_to_ils("USD", date(2026, 2, 1)) == 3.7
    assert fx.get_rate_to_ils("USD", date(2026, 2, 2)) is None
    assert fx.get_rate_to_ils("EUR", date(2026, 2, 1)) is None


# -- extra_rates: cache-provided rates supplement the static table --------

def test_get_rate_to_ils_falls_back_to_extra_rates(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])
    extra = (fx.ExchangeRate(currency="SGD", rate_date=date(2026, 9, 5), rate_to_ils=2.75),)

    assert fx.get_rate_to_ils("SGD", date(2026, 9, 5), extra) == 2.75
    assert fx.get_rate_to_ils("SGD", date(2026, 9, 6), extra) is None


def test_to_nis_uses_extra_rates(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])
    extra = (fx.ExchangeRate(currency="SGD", rate_date=date(2026, 9, 5), rate_to_ils=2.75),)

    assert fx.to_nis(_row("SGD", 10.0, day=5, month=9), extra) == 27.5


# -- load_cache / _upsert_cache_row: round trip ---------------------------

def test_load_cache_returns_empty_list_when_file_missing(tmp_path):
    assert fx.load_cache(tmp_path) == []


def test_upsert_and_load_cache_round_trip(tmp_path):
    fx._upsert_cache_row(tmp_path, "SGD", date(2026, 9, 5), 2.75, date(2026, 9, 5))

    result = fx.load_cache(tmp_path)

    assert result == [fx.ExchangeRate(currency="SGD", rate_date=date(2026, 9, 5), rate_to_ils=2.75)]


def test_upsert_cache_row_overwrites_same_key(tmp_path):
    fx._upsert_cache_row(tmp_path, "SGD", date(2026, 9, 5), 2.75, date(2026, 9, 5))
    fx._upsert_cache_row(tmp_path, "SGD", date(2026, 9, 5), 2.80, date(2026, 9, 5))

    result = fx.load_cache(tmp_path)

    assert result == [fx.ExchangeRate(currency="SGD", rate_date=date(2026, 9, 5), rate_to_ils=2.80)]


# -- fetch_rate_from_frankfurter: network boundary, always mocked ---------

def test_fetch_rate_from_frankfurter_returns_rate_and_source_date(monkeypatch):
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: {"date": "2026-09-04", "rates": {"ILS": 2.75}})

    result = fx.fetch_rate_from_frankfurter("SGD", date(2026, 9, 5))

    assert result == (2.75, date(2026, 9, 4))


def test_fetch_rate_from_frankfurter_returns_none_on_network_error(monkeypatch):
    def _raise(url, timeout=5.0):
        raise OSError("network unreachable")

    monkeypatch.setattr(fx, "_fetch_json", _raise)

    assert fx.fetch_rate_from_frankfurter("SGD", date(2026, 9, 5)) is None


def test_fetch_rate_from_frankfurter_returns_none_on_unexpected_payload(monkeypatch):
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: {"date": "2026-09-04", "rates": {}})

    assert fx.fetch_rate_from_frankfurter("SGD", date(2026, 9, 5)) is None


# -- ensure_rates_cached ---------------------------------------------------

def _txn_row(currency, amount, day, month=9, year=2026):
    return {"charged_currency": currency, "charged_amount": amount, "date": datetime(year, month, day)}


def test_ensure_rates_cached_fetches_and_persists_missing_rate(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: {"date": "2026-09-05", "rates": {"ILS": 2.75}})

    count = fx.ensure_rates_cached(tmp_path, [_txn_row("SGD", 10.0, 5)])

    assert count == 1
    assert fx.load_cache(tmp_path) == [fx.ExchangeRate(currency="SGD", rate_date=date(2026, 9, 5), rate_to_ils=2.75)]


def test_ensure_rates_cached_skips_ils_rows(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: calls.append(url) or {"date": "2026-09-05", "rates": {"ILS": 1.0}})

    fx.ensure_rates_cached(tmp_path, [_txn_row("ILS", 10.0, 5)])

    assert calls == []


def test_ensure_rates_cached_skips_pending_rows(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: calls.append(url) or {"date": "2026-09-05", "rates": {"ILS": 1.0}})

    fx.ensure_rates_cached(tmp_path, [_txn_row("USD", float("nan"), 5)])

    assert calls == []


def test_ensure_rates_cached_skips_pairs_already_resolvable(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [
        fx.ExchangeRate(currency="USD", rate_date=date(2026, 9, 5), rate_to_ils=3.0),
    ])
    calls = []
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: calls.append(url) or {"date": "2026-09-05", "rates": {"ILS": 1.0}})

    fx.ensure_rates_cached(tmp_path, [_txn_row("USD", 10.0, 5)])

    assert calls == []


def test_ensure_rates_cached_tolerates_fetch_failure_without_raising(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])

    def _raise(url, timeout=5.0):
        raise OSError("network unreachable")

    monkeypatch.setattr(fx, "_fetch_json", _raise)

    count = fx.ensure_rates_cached(tmp_path, [_txn_row("SGD", 10.0, 5)])

    assert count == 0
    assert fx.load_cache(tmp_path) == []


def test_ensure_rates_cached_deduplicates_same_currency_date_pair(tmp_path, monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])
    calls = []
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: calls.append(url) or {"date": "2026-09-05", "rates": {"ILS": 2.75}})

    count = fx.ensure_rates_cached(tmp_path, [_txn_row("SGD", 10.0, 5), _txn_row("SGD", 20.0, 5)])

    assert count == 1
    assert len(calls) == 1
