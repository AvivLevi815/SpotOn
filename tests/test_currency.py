import pytest

from src.parsers.currency import (
    currency_from_number_format,
    currency_from_symbol,
    resolve_yen_symbol,
)


@pytest.mark.parametrize("code", ["KRW", "JPY", "TWD", "HKD", "CNY", "NZD", "AUD", "PHP", "SGD"])
def test_new_currencies_resolve_from_cal_style_bracket_code(code):
    assert currency_from_number_format(f"[${code}] #,##0.00") == code


def test_won_symbol_resolves_from_isracard_style_column():
    assert currency_from_symbol("₩") == "KRW"


def test_peso_symbol_resolves_from_isracard_style_column():
    assert currency_from_symbol("₱") == "PHP"


@pytest.mark.parametrize(("token", "expected"), [("€", "EUR"), ("AED", "AED")])
def test_euro_and_uae_dirham_were_already_supported(token, expected):
    # Explicitly requested again; confirms these predate this change
    # rather than silently skipping them.
    assert currency_from_symbol(token) == expected


def test_vnd_resolves_from_both_cal_and_isracard_styles():
    # CAL uses the plain code in brackets; Isracard uses the dong symbol
    # in its currency column — same currency, two different provider
    # conventions, both must resolve to VND.
    assert currency_from_number_format("[$VND] #,##0.00") == "VND"
    assert currency_from_symbol("₫") == "VND"


def test_resolve_yen_symbol_matches_real_jpy_transactions():
    # Real isracard/2026/04.xlsx rows (BIC CAMERA, ENET, ...): all imply
    # ~0.02 ILS/unit, matching JPY's expected magnitude.
    assert resolve_yen_symbol(original_amount=9097, charged_amount=182.46, charged_currency="ILS") == "JPY"
    assert resolve_yen_symbol(original_amount=40660, charged_amount=835.69, charged_currency="ILS") == "JPY"


def test_resolve_yen_symbol_matches_real_cny_transaction():
    # Reported real ingestion failure: a "¥" row whose implied rate
    # (0.4560 ILS/unit) matches CNY's expected magnitude, not JPY's —
    # this is genuinely a Chinese Yuan transaction, not a JPY one.
    assert resolve_yen_symbol(original_amount=100, charged_amount=45.60, charged_currency="ILS") == "CNY"


def test_resolve_yen_symbol_raises_when_rate_matches_neither_candidate():
    # 0.1 ILS/unit sits in the gap between JPY's band (up to ~0.06) and
    # CNY's band (from ~0.143) — matches neither.
    with pytest.raises(ValueError):
        resolve_yen_symbol(original_amount=100, charged_amount=10.0, charged_currency="ILS")


def test_resolve_yen_symbol_raises_when_not_charged_in_ils():
    # Without an ILS leg the ratio isn't a directly comparable rate, so it
    # can't be disambiguated — must not guess.
    with pytest.raises(ValueError):
        resolve_yen_symbol(original_amount=100, charged_amount=43.0, charged_currency="USD")


@pytest.mark.parametrize("ambiguous_symbol", ["NT$", "HK$", "A$", "¥"])
def test_ambiguous_symbols_are_not_guessed(ambiguous_symbol):
    # NT$/HK$/A$ overlap with USD's plain "$"; "¥" overlaps JPY/CNY (real
    # statements have used it for both — see resolve_yen_symbol) — none
    # of these are resolvable by plain symbol lookup without more
    # context, so they must fail loudly rather than silently resolve to
    # a guess.
    with pytest.raises(ValueError):
        currency_from_symbol(ambiguous_symbol)
