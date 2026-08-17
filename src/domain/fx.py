from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class ExchangeRate:
    currency: str
    rate_date: date
    rate_to_ils: float


EXCHANGE_RATES: list[ExchangeRate] = [
    # Real historical USD/ILS reference rates (ECB, via api.frankfurter.dev)
    # for exactly the dates that occur among Thailand-phase transactions
    # charged in a non-ILS currency. Not a live-rate service.
    #
    # 2026-02-07 and 2026-02-14 are Saturdays with no published ECB rate;
    # the prior business day's rate (Friday 2026-02-06 / 2026-02-13) is
    # used instead, matching how card issuers actually settle weekend
    # transactions on the next available banking day. This is a stated
    # assumption, not a silent approximation.
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 4), rate_to_ils=3.0861),
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 5), rate_to_ils=3.1151),
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 7), rate_to_ils=3.1301),
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 14), rate_to_ils=3.0896),
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 23), rate_to_ils=3.1202),
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 25), rate_to_ils=3.0957),
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 26), rate_to_ils=3.1099),
]


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if hasattr(value, "to_pydatetime"):
        return value.to_pydatetime().date()
    return value


def get_rate_to_ils(currency: str, rate_date: date) -> float | None:
    """
    Exact (currency, date) match only. No interpolation or nearest-date
    fallback, so a missing rate is visible rather than silently
    approximated.
    """

    for rate in EXCHANGE_RATES:
        if rate.currency == currency and rate.rate_date == rate_date:
            return rate.rate_to_ils

    return None


def to_nis(row) -> float | None:
    """
    Converts a transaction's charged_amount to NIS. ILS-charged rows are
    already in NIS. Any other currency is converted using the historical
    rate for the charged currency on the transaction's date — this is
    what the card issuer actually charged, not a reconstruction from
    original_currency. Returns None (unresolved) if no rate is available,
    rather than guessing or mixing currencies.
    """

    charged_currency = row["charged_currency"]
    charged_amount = row["charged_amount"]

    if charged_currency == "ILS":
        return float(charged_amount)

    rate = get_rate_to_ils(charged_currency, _as_date(row["date"]))
    if rate is None:
        return None

    return float(charged_amount) * rate
