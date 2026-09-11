from datetime import date, datetime

import pandas as pd
import pytest

from src.domain import fx, phases
from src.reports import phase_summary


@pytest.fixture
def two_phases() -> list[phases.Phase]:
    return [
        phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=date(2026, 1, 16), end_date=date(2026, 2, 26)),
        phases.Phase(phase_id=2, project_id=1, name="Japan", start_date=date(2026, 6, 1), end_date=date(2026, 6, 15)),
    ]


@pytest.fixture
def effective_df() -> pd.DataFrame:
    return pd.DataFrame([
        # Thailand, resolvable (ILS needs no rate).
        {"transaction_id": 1, "phase_id": 1, "charged_amount": 100.0, "charged_currency": "ILS", "date": datetime(2026, 2, 1)},
        # Thailand, unresolvable (no USD rate populated).
        {"transaction_id": 2, "phase_id": 1, "charged_amount": 10.0, "charged_currency": "USD", "date": datetime(2026, 2, 1)},
        # Japan, resolvable.
        {"transaction_id": 3, "phase_id": 2, "charged_amount": 50.0, "charged_currency": "ILS", "date": datetime(2026, 6, 1)},
        # Unassigned: must be excluded from every total.
        {"transaction_id": 4, "phase_id": 0, "charged_amount": 999.0, "charged_currency": "ILS", "date": datetime(2026, 1, 1)},
    ])


@pytest.fixture(autouse=True)
def no_exchange_rates(monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])


def test_unassigned_rows_are_excluded_from_every_total(effective_df, two_phases):
    summary = phase_summary.summarize_by_phase(effective_df, two_phases)

    assert summary["total_nis"] == pytest.approx(150.0)  # 100 (Thailand) + 50 (Japan), not 999


def test_per_phase_breakdown(effective_df, two_phases):
    summary = phase_summary.summarize_by_phase(effective_df, two_phases)
    by_name = {p["name"]: p for p in summary["phases"]}

    assert by_name["Thailand"]["total_nis"] == pytest.approx(100.0)
    assert by_name["Thailand"]["included_count"] == 1
    assert by_name["Thailand"]["excluded_count"] == 1
    assert by_name["Thailand"]["start_date"] == date(2026, 1, 16)
    assert by_name["Thailand"]["end_date"] == date(2026, 2, 26)

    assert by_name["Japan"]["total_nis"] == pytest.approx(50.0)
    assert by_name["Japan"]["included_count"] == 1
    assert by_name["Japan"]["excluded_count"] == 0


def test_unresolved_transaction_counted_but_not_summed(effective_df, two_phases):
    summary = phase_summary.summarize_by_phase(effective_df, two_phases)

    assert summary["unresolved_count"] == 1
    # The USD row is unresolved for lacking a rate, not for being pending.
    assert summary["pending_count"] == 0
    assert phase_summary.summarize_by_phase(effective_df, two_phases)["phases"][0]["pending_count"] == 0


def test_pending_transaction_counted_distinctly_from_rate_unresolved(two_phases):
    df = pd.DataFrame([
        # Thailand, unresolvable for lacking a rate.
        {"transaction_id": 1, "phase_id": 1, "charged_amount": 10.0, "charged_currency": "USD", "date": datetime(2026, 2, 1)},
        # Thailand, unresolvable because the bank hasn't settled it yet.
        {"transaction_id": 2, "phase_id": 1, "charged_amount": float("nan"), "charged_currency": "AUD", "date": datetime(2026, 2, 2)},
    ])

    summary = phase_summary.summarize_by_phase(df, two_phases)

    assert summary["unresolved_count"] == 2
    assert summary["pending_count"] == 1
    thailand = next(p for p in summary["phases"] if p["name"] == "Thailand")
    assert thailand["excluded_count"] == 2
    assert thailand["pending_count"] == 1


def test_extra_rates_resolves_a_transaction_the_static_table_misses(effective_df, two_phases):
    # transaction_id 2 (Thailand, USD) is unresolved against the static
    # table (monkeypatched empty by no_exchange_rates); a cache-provided
    # rate — what fx.load_cache(db_dir) would return after
    # ensure_rates_cached fetched it at ingest time — must resolve it too.
    extra_rates = (fx.ExchangeRate(currency="USD", rate_date=date(2026, 2, 1), rate_to_ils=3.7),)

    summary = phase_summary.summarize_by_phase(effective_df, two_phases, extra_rates)

    assert summary["total_nis"] == pytest.approx(100.0 + 37.0 + 50.0)
    assert summary["unresolved_count"] == 0


def test_phase_with_no_transactions_reports_zero(two_phases):
    empty_df = pd.DataFrame(columns=["transaction_id", "phase_id", "charged_amount", "charged_currency", "date"])

    summary = phase_summary.summarize_by_phase(empty_df, two_phases)

    assert summary["total_nis"] == 0.0
    by_name = {p["name"]: p for p in summary["phases"]}
    assert by_name["Thailand"]["total_nis"] == 0.0
    assert by_name["Thailand"]["included_count"] == 0
