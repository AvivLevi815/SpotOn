import pytest

from src.parsers.currency import currency_from_number_format, currency_from_symbol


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


@pytest.mark.parametrize("ambiguous_symbol", ["NT$", "HK$", "A$"])
def test_ambiguous_symbols_are_not_guessed(ambiguous_symbol):
    # NT$/HK$/A$ overlap with USD's plain "$" — none of these are mapped
    # without a real sample file confirming which currency a given
    # statement actually means, so they must fail loudly rather than
    # silently resolve to a guess.
    with pytest.raises(ValueError):
        currency_from_symbol(ambiguous_symbol)
