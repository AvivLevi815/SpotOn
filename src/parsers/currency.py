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
    "SGD": "SGD",
    # Won's and peso's symbols are unambiguous. Deliberately still NOT
    # adding a "$"-prefixed form for TWD/HKD, or plain "$" for AUD (all
    # ambiguous with USD, already mapped to "$") without a real sample
    # file to confirm which currency a given statement means. "¥" is
    # deliberately NOT mapped here — see resolve_yen_symbol() below: an
    # earlier version of this table mapped it straight to JPY based on
    # one real statement's evidence (BIC CAMERA/ENET, Japan-only
    # merchants), but a later real statement used "¥" for genuine Chinese
    # Yuan transactions, proving the symbol is actually ambiguous
    # per-statement, not resolvable by a single static mapping.
    "₩": "KRW",
    "₱": "PHP",
}

# Real-world ILS-per-unit magnitude for each currency "¥" might mean, used
# only to disambiguate via the issuer's own implied conversion rate — NOT
# for actual FX conversion (see src/domain/fx.py for that). JPY (~0.02
# ILS) and CNY (~0.43 ILS) differ by more than 10x, so a 3x tolerance
# band around each cleanly separates them with no overlap.
AMBIGUOUS_YEN_CANDIDATES = [
    ("JPY", 0.02),
    ("CNY", 0.43),
]

# Every currency code the app can recognize, for UI currency pickers
# (manual transaction entry, the amount-correction dialog) — a single
# source of truth derived from SYMBOL_TO_CURRENCY rather than a
# separately maintained list.
ALL_CURRENCIES = sorted(set(SYMBOL_TO_CURRENCY.values()))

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


def resolve_yen_symbol(original_amount: float, charged_amount: float, charged_currency: str) -> str:
    """
    Resolves a "¥" original-currency symbol to JPY or CNY using the
    issuer's own implied conversion rate (charged_amount /
    original_amount, only meaningful when charged in ILS) against each
    candidate's real-world magnitude in AMBIGUOUS_YEN_CANDIDATES. Raises
    rather than guessing if there's no ILS leg to compute a rate from, or
    if the rate doesn't clearly match either candidate.
    """

    if charged_currency != "ILS" or not original_amount:
        raise ValueError(
            "Cannot disambiguate '¥' between JPY and CNY: need a nonzero "
            f"original_amount and an ILS charged_amount to compute the "
            f"issuer's implied rate from (charged_currency={charged_currency!r}, "
            f"original_amount={original_amount!r})."
        )

    implied_rate = charged_amount / original_amount

    # A 3x band absorbs real rate movement/rounding but still cleanly
    # separates currencies whose magnitudes differ by 10x+, like JPY/CNY.
    for currency, expected_rate in AMBIGUOUS_YEN_CANDIDATES:
        if expected_rate / 3 <= implied_rate <= expected_rate * 3:
            return currency

    candidates = ", ".join(f"{c} (~{r})" for c, r in AMBIGUOUS_YEN_CANDIDATES)
    raise ValueError(
        f"'¥' implied rate ({implied_rate:.4f} ILS/unit) doesn't match any "
        f"known candidate's expected magnitude ({candidates}) — this "
        f"transaction's currency can't be resolved from the data available."
    )
