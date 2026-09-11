import json
import ssl
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import certifi
import pandas as pd

from src.db import storage
from src.db.schema import FX_RATE_CACHE_COLUMNS

FRANKFURTER_BASE_URL = "https://api.frankfurter.dev/v1"

# Python.org's macOS builds don't wire urllib into the system trust store,
# so a plain urlopen() fails with CERTIFICATE_VERIFY_FAILED even against a
# perfectly valid cert (reproduced against the real frankfurter.dev API
# while building this) — certifi's bundle sidesteps that, same fix as
# python.org's own "Install Certificates.command".
_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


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
    # Vietnam/Japan/Korea-phase backfill (2026-02-28 through 2026-08-17):
    # added after the Japan phase's total looked implausibly low —
    # investigation found 255 of 272 Japan-phase transactions were
    # genuinely charged in USD (CAL's dynamic currency conversion on JPY
    # purchases; implied JPY/USD rate matched real market levels) but had
    # no rate in this table, so to_nis() silently excluded them from the
    # total. Same real ECB-via-frankfurter.dev source and prior-business-
    # day weekend policy as above, just extended to cover every date that
    # actually appears in ingested transactions, not only Thailand's.
    ExchangeRate(currency="USD", rate_date=date(2026, 2, 28), rate_to_ils=3.1433),  # 2026-02-27 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 1), rate_to_ils=3.1433),  # 2026-02-27 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 2), rate_to_ils=3.0831),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 3), rate_to_ils=3.0971),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 4), rate_to_ils=3.0765),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 6), rate_to_ils=3.0928),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 9), rate_to_ils=3.111),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 11), rate_to_ils=3.1067),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 12), rate_to_ils=3.1135),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 13), rate_to_ils=3.1268),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 15), rate_to_ils=3.1268),  # 2026-03-13 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 16), rate_to_ils=3.119),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 17), rate_to_ils=3.0989),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 18), rate_to_ils=3.1026),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 21), rate_to_ils=3.1058),  # 2026-03-20 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 23), rate_to_ils=3.115),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 24), rate_to_ils=3.1294),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 25), rate_to_ils=3.1216),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 26), rate_to_ils=3.1284),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 27), rate_to_ils=3.1544),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 28), rate_to_ils=3.1544),  # 2026-03-27 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 29), rate_to_ils=3.1544),  # 2026-03-27 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 30), rate_to_ils=3.159),
    ExchangeRate(currency="USD", rate_date=date(2026, 3, 31), rate_to_ils=3.164),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 1), rate_to_ils=3.1301),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 2), rate_to_ils=3.1533),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 3), rate_to_ils=3.1533),  # 2026-04-02 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 4), rate_to_ils=3.1533),  # 2026-04-02 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 5), rate_to_ils=3.1533),  # 2026-04-02 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 6), rate_to_ils=3.1533),  # 2026-04-02 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 7), rate_to_ils=3.1462),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 9), rate_to_ils=3.0834),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 10), rate_to_ils=3.0492),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 11), rate_to_ils=3.0492),  # 2026-04-10 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 12), rate_to_ils=3.0492),  # 2026-04-10 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 13), rate_to_ils=3.0629),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 14), rate_to_ils=3.0159),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 15), rate_to_ils=3.0047),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 16), rate_to_ils=2.993),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 17), rate_to_ils=2.9891),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 18), rate_to_ils=2.9891),  # 2026-04-17 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 19), rate_to_ils=2.9891),  # 2026-04-17 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 20), rate_to_ils=2.9956),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 21), rate_to_ils=2.9916),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 22), rate_to_ils=3.0009),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 23), rate_to_ils=2.9962),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 25), rate_to_ils=2.9798),  # 2026-04-24 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 26), rate_to_ils=2.9798),  # 2026-04-24 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 27), rate_to_ils=2.9787),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 28), rate_to_ils=2.9896),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 29), rate_to_ils=2.9605),
    ExchangeRate(currency="USD", rate_date=date(2026, 4, 30), rate_to_ils=2.9527),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 1), rate_to_ils=2.9527),  # 2026-04-30 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 2), rate_to_ils=2.9527),  # 2026-04-30 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 3), rate_to_ils=2.9527),  # 2026-04-30 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 4), rate_to_ils=2.9616),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 5), rate_to_ils=2.9433),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 6), rate_to_ils=2.906),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 7), rate_to_ils=2.9076),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 8), rate_to_ils=2.9051),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 9), rate_to_ils=2.9051),  # 2026-05-08 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 11), rate_to_ils=2.9074),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 14), rate_to_ils=2.9053),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 16), rate_to_ils=2.922),  # 2026-05-15 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 18), rate_to_ils=2.9071),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 19), rate_to_ils=2.9166),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 20), rate_to_ils=2.9233),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 21), rate_to_ils=2.9159),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 22), rate_to_ils=2.8951),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 23), rate_to_ils=2.8951),  # 2026-05-22 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 24), rate_to_ils=2.8951),  # 2026-05-22 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 25), rate_to_ils=2.8898),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 26), rate_to_ils=2.8571),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 27), rate_to_ils=2.836),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 28), rate_to_ils=2.8368),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 29), rate_to_ils=2.8068),
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 30), rate_to_ils=2.8068),  # 2026-05-29 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 5, 31), rate_to_ils=2.8068),  # 2026-05-29 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 1), rate_to_ils=2.8155),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 2), rate_to_ils=2.8387),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 3), rate_to_ils=2.8662),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 4), rate_to_ils=2.8917),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 13), rate_to_ils=2.9207),  # 2026-06-12 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 14), rate_to_ils=2.9207),  # 2026-06-12 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 15), rate_to_ils=2.9113),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 16), rate_to_ils=2.9119),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 17), rate_to_ils=2.9207),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 18), rate_to_ils=2.9434),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 19), rate_to_ils=2.9622),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 20), rate_to_ils=2.9622),  # 2026-06-19 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 21), rate_to_ils=2.9622),  # 2026-06-19 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 22), rate_to_ils=2.9683),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 23), rate_to_ils=2.9969),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 24), rate_to_ils=2.9847),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 25), rate_to_ils=2.9759),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 26), rate_to_ils=2.9979),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 27), rate_to_ils=2.9979),  # 2026-06-26 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 28), rate_to_ils=2.9979),  # 2026-06-26 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 29), rate_to_ils=2.9758),
    ExchangeRate(currency="USD", rate_date=date(2026, 6, 30), rate_to_ils=2.9799),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 1), rate_to_ils=2.9781),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 2), rate_to_ils=3.0012),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 3), rate_to_ils=2.9989),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 4), rate_to_ils=2.9989),  # 2026-07-03 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 5), rate_to_ils=2.9989),  # 2026-07-03 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 6), rate_to_ils=3.0148),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 7), rate_to_ils=3.0261),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 8), rate_to_ils=3.0428),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 9), rate_to_ils=3.0247),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 10), rate_to_ils=3.0068),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 11), rate_to_ils=3.0068),  # 2026-07-10 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 12), rate_to_ils=3.0068),  # 2026-07-10 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 13), rate_to_ils=3.0256),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 14), rate_to_ils=3.0139),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 15), rate_to_ils=3.0007),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 16), rate_to_ils=3.0085),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 17), rate_to_ils=3.047),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 18), rate_to_ils=3.047),  # 2026-07-17 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 19), rate_to_ils=3.047),  # 2026-07-17 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 20), rate_to_ils=3.0464),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 21), rate_to_ils=3.0496),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 22), rate_to_ils=3.0636),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 23), rate_to_ils=3.0727),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 24), rate_to_ils=3.0541),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 26), rate_to_ils=3.0541),  # 2026-07-24 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 27), rate_to_ils=3.0373),
    ExchangeRate(currency="USD", rate_date=date(2026, 7, 29), rate_to_ils=3.0622),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 6), rate_to_ils=3.0128),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 7), rate_to_ils=3.0029),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 14), rate_to_ils=2.9496),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 15), rate_to_ils=2.9496),  # 2026-08-14 (prior business day)
    # Thailand 2/Australia-phase backfill (2026-08-17 through 2026-09-01):
    # added after a file replace brought in transactions dated past this
    # table's previous end (2026-08-15) — same gap as the earlier Japan-phase
    # backfill above, just further out. Same ECB-via-frankfurter.dev source
    # and prior-business-day weekend policy.
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 17), rate_to_ils=2.9513),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 18), rate_to_ils=2.992),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 19), rate_to_ils=2.9872),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 21), rate_to_ils=2.9846),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 22), rate_to_ils=2.9846),  # 2026-08-21 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 23), rate_to_ils=2.9846),  # 2026-08-21 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 24), rate_to_ils=2.9922),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 25), rate_to_ils=2.9824),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 26), rate_to_ils=2.9742),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 27), rate_to_ils=2.9742),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 28), rate_to_ils=2.9728),
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 29), rate_to_ils=2.9728),  # 2026-08-28 (prior business day)
    ExchangeRate(currency="USD", rate_date=date(2026, 8, 31), rate_to_ils=2.9878),
    ExchangeRate(currency="USD", rate_date=date(2026, 9, 1), rate_to_ils=3.0145),
    # AUD/ILS: only one AUD-charged transaction exists to date (2026-08-17).
    ExchangeRate(currency="AUD", rate_date=date(2026, 8, 17), rate_to_ils=2.1028),
]


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if hasattr(value, "to_pydatetime"):
        return value.to_pydatetime().date()
    return value


def get_rate_to_ils(currency: str, rate_date: date, extra_rates: tuple[ExchangeRate, ...] = ()) -> float | None:
    """
    Exact (currency, date) match only, against EXCHANGE_RATES plus
    whatever extra_rates the caller supplies (typically load_cache()'s
    result — rates fetched live at ingest time, see ensure_rates_cached).
    No interpolation or nearest-date fallback either way, so a missing
    rate is visible rather than silently approximated.
    """

    for rate in (*EXCHANGE_RATES, *extra_rates):
        if rate.currency == currency and rate.rate_date == rate_date:
            return rate.rate_to_ils

    return None


# ---------------------------------------------------------------------
# Local cache of rates fetched live from frankfurter.dev — see
# ensure_rates_cached(). Same source and (as verified against the real
# API) the same prior-business-day weekend behavior as EXCHANGE_RATES,
# just populated automatically instead of by hand.
# ---------------------------------------------------------------------

def load_cache(db_dir: Path) -> list[ExchangeRate]:
    """Every rate previously fetched and cached, or [] if db/fx_rate_cache.csv doesn't exist yet."""

    path = db_dir / "fx_rate_cache.csv"
    if not path.exists():
        return []

    df = pd.read_csv(path)
    return [
        ExchangeRate(
            currency=row.currency, rate_date=date.fromisoformat(row.rate_date), rate_to_ils=float(row.rate_to_ils),
        )
        for row in df.itertuples()
    ]


def _upsert_cache_row(db_dir: Path, currency: str, rate_date: date, rate_to_ils: float, source_date: date) -> None:
    """Overwrites any existing cached rate for this (currency, rate_date) — last write wins, same shape as amount_overrides.py's override table."""

    path = db_dir / "fx_rate_cache.csv"
    df = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=FX_RATE_CACHE_COLUMNS)

    is_same_key = (df["currency"] == currency) & (df["rate_date"] == rate_date.isoformat())
    df = df[~is_same_key]

    new_row = {
        "currency": currency,
        "rate_date": rate_date.isoformat(),
        "rate_to_ils": rate_to_ils,
        "source_date": source_date.isoformat(),
        "fetched_at": datetime.now().isoformat(),
    }
    df = pd.concat([df, pd.DataFrame([new_row], columns=FX_RATE_CACHE_COLUMNS)], ignore_index=True)

    db_dir.mkdir(parents=True, exist_ok=True)
    storage.atomic_write_csv(df, path)


def _fetch_json(url: str, timeout: float = 5.0) -> dict:
    """
    Bare urllib GET — kept separate from fetch_rate_from_frankfurter so
    tests can monkeypatch just the network boundary. Sets an explicit
    User-Agent because frankfurter.dev returns a 403 for urllib's default
    one ("Python-urllib/x.y") — reproduced directly against the real API
    while building this.
    """

    request = urllib.request.Request(url, headers={"User-Agent": "SpotOn/1.0"})
    with urllib.request.urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
        return json.loads(response.read())


def fetch_rate_from_frankfurter(currency: str, rate_date: date) -> tuple[float, date] | None:
    """
    Live-fetches the ECB reference rate for currency->ILS on rate_date
    from frankfurter.dev — the same source EXCHANGE_RATES was originally
    hand-populated from. Returns (rate_to_ils, source_date) — source_date
    is whatever date frankfurter.dev actually priced (it transparently
    substitutes the prior business day for a weekend/holiday request, and
    echoes back which date that was). Returns None — never raises — on
    any failure (network error, bad response, unresolvable date), so a
    failed fetch degrades to the existing "unresolved" behavior rather
    than blocking or crashing an ingest.
    """

    query = urllib.parse.urlencode({"base": currency, "symbols": "ILS"})
    url = f"{FRANKFURTER_BASE_URL}/{rate_date.isoformat()}?{query}"

    try:
        payload = _fetch_json(url)
        return float(payload["rates"]["ILS"]), date.fromisoformat(payload["date"])
    except Exception:
        return None


def ensure_rates_cached(db_dir: Path, rows: list[dict]) -> int:
    """
    For every (charged_currency, date) among rows that's non-ILS,
    non-pending (a NaN charged_amount has nothing to convert yet — see
    is_pending), and not already resolvable via EXCHANGE_RATES or the
    existing cache, fetches it from frankfurter.dev and persists any
    success into the cache. A single pair's fetch failing is silently
    skipped, not raised — this must never fail or block an ingest just
    because a rate couldn't be fetched (e.g. no network). Returns how
    many new rates were actually cached.
    """

    cached = load_cache(db_dir)
    known_keys = {(r.currency, r.rate_date) for r in (*EXCHANGE_RATES, *cached)}

    pairs: set[tuple[str, date]] = set()
    for row in rows:
        currency = row["charged_currency"]
        amount = row["charged_amount"]
        if currency == "ILS" or amount != amount:  # NaN check, see is_pending
            continue

        row_date = _as_date(row["date"])
        key = (currency, row_date)
        if key in known_keys:
            continue
        pairs.add(key)

    newly_cached = 0
    for currency, rate_date in pairs:
        result = fetch_rate_from_frankfurter(currency, rate_date)
        if result is None:
            continue

        rate_to_ils, source_date = result
        _upsert_cache_row(db_dir, currency, rate_date, rate_to_ils, source_date)
        newly_cached += 1

    return newly_cached


def is_pending(row) -> bool:
    """
    True if a transaction is unresolved specifically because its bank
    hasn't finished settling it yet (NaN charged_amount, set by the CAL
    parser — see src/parsers/cal.py), as opposed to unresolved for a
    different reason (e.g. a missing exchange rate for an otherwise-known
    charged_amount). Lets callers give the two cases distinct messaging.
    """

    charged_amount = row["charged_amount"]
    return charged_amount != charged_amount  # NaN != NaN


def to_nis(row, extra_rates: tuple[ExchangeRate, ...] = ()) -> float | None:
    """
    Converts a transaction's charged_amount to NIS. ILS-charged rows are
    already in NIS. Any other currency is converted using the historical
    rate for the charged currency on the transaction's date (see
    get_rate_to_ils for extra_rates) — this is what the card issuer
    actually charged, not a reconstruction from original_currency.
    Returns None (unresolved) if no rate is available, rather than
    guessing or mixing currencies. Also returns None if charged_amount
    itself is NaN — the CAL parser uses that for transactions its own
    statement marks as still settling, where the true charged amount
    isn't known yet (see src/parsers/cal.py), as opposed to a genuine
    zero charge.
    """

    charged_currency = row["charged_currency"]
    charged_amount = row["charged_amount"]

    if is_pending(row):
        return None

    if charged_currency == "ILS":
        return float(charged_amount)

    rate = get_rate_to_ils(charged_currency, _as_date(row["date"]), extra_rates)
    if rate is None:
        return None

    return float(charged_amount) * rate
