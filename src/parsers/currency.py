import re

# Every currency symbol/token actually observed in the CAL and Isracard
# sample files (see docs/decisions/2026-08-04 and the inspectRawData.py
# exploration). Unrecognized tokens must raise rather than be guessed at,
# since currency correctness directly affects financial totals.
SYMBOL_TO_CURRENCY = {
    "₪": "ILS",
    "$": "USD",
    "€": "EUR",
    "THB": "THB",
    "₫": "VND",
    "VND": "VND",
    "฿": "THB",
    "AED": "AED",
    # CAL's demonstrated pattern for less-common currencies (THB, AED) is
    # the plain ISO code in brackets, e.g. "[$THB]" — not a symbol — so
    # the same is assumed here for these five.
    "KRW": "KRW",
    "JPY": "JPY",
    "TWD": "TWD",
    "HKD": "HKD",
    "CNY": "CNY",
    "NZD": "NZD",
    "AUD": "AUD",
    "PHP": "PHP",
    # Won's and peso's symbols are unambiguous. "¥" is nominally shared by
    # JPY and CNY, but a real Isracard statement (isracard/2026/04.xlsx)
    # used it for transactions at BIC CAMERA and ENET — both Japan-only
    # merchants (BIC CAMERA has no stores outside Japan; ENET is a
    # Japan-specific pocket-wifi rental service) — so this is confirmed
    # from real evidence, not a guess. Deliberately still NOT adding a
    # "$"-prefixed form for TWD/HKD, or plain "$" for AUD (all ambiguous
    # with USD, already mapped to "$") without a real sample file to
    # confirm which currency a given statement means.
    "₩": "KRW",
    "₱": "PHP",
    "¥": "JPY",
}

_NUMBER_FORMAT_TOKEN_RE = re.compile(r"\[\$([^\]-]+)\]")


def currency_from_number_format(number_format: str) -> str:
    """
    Extract a currency code from a CAL Excel cell's number_format string,
    e.g. "[$₪] #,##0.00" -> "ILS", "[$THB] #,##0.00" -> "THB".
    """

    match = _NUMBER_FORMAT_TOKEN_RE.search(number_format or "")

    if not match:
        raise ValueError(
            f"No currency token found in number_format: {number_format!r}"
        )

    token = match.group(1)

    if token not in SYMBOL_TO_CURRENCY:
        raise ValueError(f"Unrecognized currency token: {token!r}")

    return SYMBOL_TO_CURRENCY[token]


def currency_from_symbol(symbol: str) -> str:
    """
    Look up a currency code from an Isracard currency column's plain-text
    symbol, e.g. "₪" -> "ILS", "฿" -> "THB".
    """

    symbol = (symbol or "").strip()

    if symbol not in SYMBOL_TO_CURRENCY:
        raise ValueError(f"Unrecognized currency symbol: {symbol!r}")

    return SYMBOL_TO_CURRENCY[symbol]
