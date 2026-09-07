from datetime import date, datetime

import pytest

from src.domain import cal_credentials, phases
from src.pipelines import cal_fetch
from src.scrapers import cal_scraper


def _seed_phase(tmp_path):
    phases.save_projects(
        [phases.Project(project_id=1, name="Trip", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))],
        tmp_path,
    )
    phases.save_phases(
        [phases.Phase(phase_id=1, project_id=1, name="Australia", start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))],
        tmp_path,
    )


# -- run_cal_fetch ----------------------------------------------------------

def test_run_cal_fetch_raises_when_no_credentials_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(cal_credentials, "get_credentials", lambda: None)

    with pytest.raises(cal_fetch.CalCredentialsMissingError):
        cal_fetch.run_cal_fetch(db_dir=tmp_path)


def test_run_cal_fetch_scrapes_and_merges(tmp_path, monkeypatch):
    _seed_phase(tmp_path)
    monkeypatch.setattr(cal_credentials, "get_credentials", lambda: ("aviv", "hunter2"))

    scraped = [{
        "date": datetime.today(), "business_name": "STORE", "original_amount": 10.0,
        "original_currency": "ILS", "charged_amount": 10.0, "charged_currency": "ILS", "is_cash": False,
    }]
    captured_creds = {}

    def fake_fetch(username, password):
        captured_creds["value"] = (username, password)
        return scraped

    monkeypatch.setattr(cal_scraper, "fetch_current_month_transactions", fake_fetch)

    result = cal_fetch.run_cal_fetch(db_dir=tmp_path)

    assert captured_creds["value"] == ("aviv", "hunter2")
    assert result.inserted_count == 1
    assert result.statement_period == date.today().strftime("%Y-%m")


# -- maybe_auto_fetch ---------------------------------------------------

def test_maybe_auto_fetch_skips_when_no_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(cal_credentials, "get_credentials", lambda: None)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("should not scrape without credentials")

    monkeypatch.setattr(cal_scraper, "fetch_current_month_transactions", fail_if_called)

    assert cal_fetch.maybe_auto_fetch(db_dir=tmp_path) is None


def test_maybe_auto_fetch_skips_when_already_run_today(tmp_path, monkeypatch):
    monkeypatch.setattr(cal_credentials, "get_credentials", lambda: ("aviv", "hunter2"))
    cal_fetch.record_fetch_date(db_dir=tmp_path)

    def fail_if_called(*args, **kwargs):
        raise AssertionError("should not scrape again the same day")

    monkeypatch.setattr(cal_scraper, "fetch_current_month_transactions", fail_if_called)

    assert cal_fetch.maybe_auto_fetch(db_dir=tmp_path) is None


def test_maybe_auto_fetch_runs_and_records_when_due(tmp_path, monkeypatch):
    _seed_phase(tmp_path)
    monkeypatch.setattr(cal_credentials, "get_credentials", lambda: ("aviv", "hunter2"))
    monkeypatch.setattr(cal_scraper, "fetch_current_month_transactions", lambda u, p: [])

    result = cal_fetch.maybe_auto_fetch(db_dir=tmp_path)

    assert result is not None
    assert result.inserted_count == 0

    # A second call the same day must not scrape again.
    monkeypatch.setattr(
        cal_scraper, "fetch_current_month_transactions",
        lambda u, p: (_ for _ in ()).throw(AssertionError("should not scrape twice same day")),
    )
    assert cal_fetch.maybe_auto_fetch(db_dir=tmp_path) is None


# -- record_fetch_date round trip ----------------------------------------

def test_record_fetch_date_round_trips(tmp_path):
    assert cal_fetch._last_recorded_fetch_date(tmp_path) is None

    cal_fetch.record_fetch_date(db_dir=tmp_path, today=date(2026, 9, 7))

    assert cal_fetch._last_recorded_fetch_date(tmp_path) == "2026-09-07"
