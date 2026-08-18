import pytest

from src.parsers.currency import (
    currency_from_number_format,
    currency_from_symbol,
    verify_ambiguous_symbol_rate,
)


@pytest.mark.parametrize("code", ["KRW", "JPY", "TWD", "HKD", "CNY", "NZD", "AUD", "PHP"])
def test_new_currencies_resolve_from_cal_style_bracket_code(code):
    assert currency_from_number_format(f"[${code}] #,##0.00") == code


def test_won_symbol_resolves_from_isracard_style_column():
    assert currency_from_symbol("₩") == "KRW"


def test_peso_symbol_resolves_from_isracard_style_column():
    assert currency_from_symbol("₱") == "PHP"


def test_yen_symbol_resolves_to_jpy():
    # Confirmed from a real Isracard statement (isracard/2026/04.xlsx):
    # "¥" was used for BIC CAMERA and ENET, both Japan-only merchants —
    # real evidence, not a guess, despite ¥ nominally being shared with CNY.
    assert currency_from_symbol("¥") == "JPY"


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


def test_verify_ambiguous_symbol_rate_accepts_real_jpy_transactions():
    # Real isracard/2026/04.xlsx rows (BIC CAMERA, ENET, ...): all imply
    # ~0.02 ILS/unit, matching JPY's expected magnitude.
    verify_ambiguous_symbol_rate("¥", original_amount=9097, charged_amount=182.46, charged_currency="ILS")
    verify_ambiguous_symbol_rate("¥", original_amount=40660, charged_amount=835.69, charged_currency="ILS")


def test_verify_ambiguous_symbol_rate_rejects_cny_magnitude():
    # A rate matching CNY's real magnitude (~0.43 ILS/unit) under the "¥"
    # symbol means it probably isn't actually JPY this time.
    with pytest.raises(ValueError):
        verify_ambiguous_symbol_rate("¥", original_amount=100, charged_amount=43.0, charged_currency="ILS")


def test_verify_ambiguous_symbol_rate_ignores_non_ambiguous_symbols():
    # "₪" isn't in AMBIGUOUS_SYMBOL_EXPECTED_RATE at all, so any rate is a no-op.
    verify_ambiguous_symbol_rate("₪", original_amount=100, charged_amount=43.0, charged_currency="ILS")


def test_verify_ambiguous_symbol_rate_skips_when_not_charged_in_ils():
    # Without an ILS leg the ratio isn't a directly comparable rate, so it
    # can't be checked — must not raise.
    verify_ambiguous_symbol_rate("¥", original_amount=100, charged_amount=43.0, charged_currency="USD")


@pytest.mark.parametrize("ambiguous_symbol", ["NT$", "HK$", "A$"])
def test_ambiguous_symbols_are_not_guessed(ambiguous_symbol):
    # NT$/HK$/A$ overlap with USD's plain "$" — none of these are mapped
    # without a real sample file confirming which currency a given
    # statement actually means, so they must fail loudly rather than
    # silently resolve to a guess.
    with pytest.raises(ValueError):
        currency_from_symbol(ambiguous_symbol)
