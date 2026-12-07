from datetime import date, datetime

from src.db import storage
from src.domain import fx, phases, sub_phases
from src.pipelines import ingestAll


def _cal_section(business_name: str, date: datetime, amount: float = 10.0) -> dict:
    return {
        "rows": [
            {
                "date": date,
                "business_name": business_name,
                "original_amount": amount,
                "original_format": "[$₪] #,##0.00",
                "charged_amount": amount,
                "charged_format": "[$₪] #,##0.00",
            },
        ]
    }


def test_reingesting_same_files_creates_no_duplicate_active_transactions(
    tmp_path, make_cal_workbook, make_isracard_workbook,
):
    db_dir = tmp_path / "db"

    cal_path = make_cal_workbook(
        [_cal_section("CAL STORE", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )
    isracard_path = make_isracard_workbook(
        [{
            "date": "01.07.26",
            "business_name": "ISRACARD STORE",
            "original_amount": 20.0,
            "original_currency": "₪",
            "charged_amount": 20.0,
            "charged_currency": "₪",
        }],
        filename="isracard/2026/07.xlsx",
    )
    files = [cal_path, isracard_path]

    results_first = ingestAll.ingest(files=files, db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results_first)

    results_second = ingestAll.ingest(files=files, db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results_second)

    all_transactions, imports_df = storage.load(db_dir)
    active = storage.load_active_transactions(db_dir)

    assert len(all_transactions) == 4
    assert len(active) == 2
    assert len(imports_df) == 4
    assert (imports_df["status"] == "valid").all()


def test_reprocessing_one_statement_preserves_others(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"

    june_path = make_cal_workbook(
        [_cal_section("JUNE STORE", datetime(2026, 6, 15))],
        filename="cal/2026/06.xlsx",
    )
    july_path = make_cal_workbook(
        [_cal_section("JULY STORE V1", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )

    ingestAll.ingest(files=[june_path, july_path], db_dir=db_dir, raw_dir=tmp_path)

    # Re-write the July statement with different content, at the same path.
    make_cal_workbook(
        [_cal_section("JULY STORE V2", datetime(2026, 7, 2))],
        filename="cal/2026/07.xlsx",
    )

    results = ingestAll.ingest(files=[july_path], db_dir=db_dir, raw_dir=tmp_path)
    assert all(r.error is None for r in results)

    active = storage.load_active_transactions(db_dir)
    active_names = sorted(active["business_name"])

    assert active_names == ["JULY STORE V2", "JUNE STORE"]


def test_failed_import_leaves_prior_active_dataset_intact(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"

    july_path = make_cal_workbook(
        [_cal_section("JULY STORE V1", datetime(2026, 7, 1))],
        filename="cal/2026/07.xlsx",
    )
    ingestAll.ingest(files=[july_path], db_dir=db_dir, raw_dir=tmp_path)

    bad_path = make_cal_workbook(
        [{
            "rows": [
                {
                    "date": datetime(2026, 7, 2),
                    "business_name": "BROKEN ROW",
                    "original_amount": 10.0,
                    "original_format": "[$XXX] #,##0.00",
                    "charged_amount": 10.0,
                    "charged_format": "[$XXX] #,##0.00",
                },
            ]
        }],
        filename="cal/2026/07.xlsx",
    )

    results = ingestAll.ingest(files=[bad_path], db_dir=db_dir, raw_dir=tmp_path)

    assert len(results) == 1
    assert results[0].error is not None

    active = storage.load_active_transactions(db_dir)
    assert list(active["business_name"]) == ["JULY STORE V1"]

    _, imports_df = storage.load(db_dir)
    assert list(imports_df["status"]) == ["valid", "failed"]
    assert imports_df.iloc[1]["error_message"] is not None


# -- automatic FX rate fetching at ingest time -----------------------------

def _sgd_section(business_name: str, txn_date: datetime, amount: float = 20.0) -> dict:
    return {
        "rows": [
            {
                "date": txn_date,
                "business_name": business_name,
                "original_amount": amount,
                "original_format": "[$SGD] #,##0.00",
                "charged_amount": amount,
                "charged_format": "[$SGD] #,##0.00",
            },
        ]
    }


def test_ingest_fetches_and_caches_a_missing_exchange_rate(tmp_path, make_cal_workbook, monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])
    monkeypatch.setattr(fx, "_fetch_json", lambda url, timeout=5.0: {"date": "2026-09-05", "rates": {"ILS": 2.75}})

    db_dir = tmp_path / "db"
    sgd_path = make_cal_workbook([_sgd_section("SINGAPORE STORE", datetime(2026, 9, 5))], filename="cal/2026/09.xlsx")

    ingestAll.ingest(files=[sgd_path], db_dir=db_dir, raw_dir=tmp_path)

    assert fx.load_cache(db_dir) == [fx.ExchangeRate(currency="SGD", rate_date=date(2026, 9, 5), rate_to_ils=2.75)]


def test_ingest_succeeds_even_when_rate_fetch_fails(tmp_path, make_cal_workbook, monkeypatch):
    monkeypatch.setattr(fx, "EXCHANGE_RATES", [])

    def _raise(url, timeout=5.0):
        raise OSError("no network")

    monkeypatch.setattr(fx, "_fetch_json", _raise)

    db_dir = tmp_path / "db"
    sgd_path = make_cal_workbook([_sgd_section("SINGAPORE STORE", datetime(2026, 9, 5))], filename="cal/2026/09.xlsx")

    results = ingestAll.ingest(files=[sgd_path], db_dir=db_dir, raw_dir=tmp_path)

    assert all(r.error is None for r in results)
    active = storage.load_active_transactions(db_dir)
    assert list(active["business_name"]) == ["SINGAPORE STORE"]
    assert fx.load_cache(db_dir) == []


# -- auto sub-phase assignment at ingest time (plain upload & replace) ----

def _seed_phase_and_sub_phase(db_dir):
    phase = phases.Phase(
        phase_id=6, project_id=1, name="New Zealand", start_date=date(2026, 10, 6), end_date=date(2026, 12, 9),
    )
    phases.save_projects(
        [phases.Project(project_id=1, name="2026 Trip", start_date=date(2026, 10, 6), end_date=date(2026, 12, 9))],
        db_dir,
    )
    phases.save_phases([phase], db_dir)

    sub_phase = sub_phases.SubPhase(
        sub_phase_id=21, phase_id=6, name="Taranaki", start_date=date(2026, 10, 31), end_date=date(2026, 11, 2),
    )
    sub_phases.save_sub_phases([sub_phase], db_dir)
    return phase, sub_phase


def test_ingest_auto_assigns_sub_phase_for_a_new_row_in_range(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"
    _, sub_phase = _seed_phase_and_sub_phase(db_dir)

    nov_path = make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE", datetime(2026, 11, 1))],
        filename="cal/2026/11.xlsx",
    )

    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)

    active = storage.load_active_transactions(db_dir)
    source_row_number = int(active.iloc[0]["source_row_number"])

    overrides = sub_phases.load_sub_phase_overrides(db_dir)
    assert overrides == {(0, "2026-11", source_row_number): sub_phase.sub_phase_id}


def test_ingest_leaves_row_outside_any_sub_phase_unallocated(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"
    _seed_phase_and_sub_phase(db_dir)

    # In the New Zealand phase, but outside Taranaki's Oct 31 - Nov 2 range.
    nov_path = make_cal_workbook(
        [_cal_section("WELLINGTON STORE", datetime(2026, 11, 10))],
        filename="cal/2026/11.xlsx",
    )

    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)

    assert sub_phases.load_sub_phase_overrides(db_dir) == {}


def test_ingest_leaves_row_with_no_phase_unallocated(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"
    _seed_phase_and_sub_phase(db_dir)

    # Outside the New Zealand phase's own date range entirely.
    out_of_phase_path = make_cal_workbook(
        [_cal_section("JANUARY STORE", datetime(2026, 1, 1))],
        filename="cal/2026/01.xlsx",
    )

    ingestAll.ingest(files=[out_of_phase_path], db_dir=db_dir, raw_dir=tmp_path)

    assert sub_phases.load_sub_phase_overrides(db_dir) == {}


def test_replace_flow_auto_assigns_sub_phase_for_the_new_file(tmp_path, make_cal_workbook):
    """
    Covers the Replace screen: start_replace() in src/ui/replace_flow.py
    calls this exact ingestAll.ingest() path for the replacement file, so
    this should behave identically to a plain new upload.
    """

    db_dir = tmp_path / "db"
    _, sub_phase = _seed_phase_and_sub_phase(db_dir)

    nov_path = make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE V1", datetime(2026, 11, 1))],
        filename="cal/2026/11.xlsx",
    )
    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)

    # Replace with a same-shaped file at the same path/statement period —
    # exactly what the Replace screen does.
    make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE V2", datetime(2026, 11, 1), amount=15.0)],
        filename="cal/2026/11.xlsx",
    )
    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)

    active = storage.load_active_transactions(db_dir)
    assert list(active["business_name"]) == ["THE BACKYARD CAFE V2"]
    source_row_number = int(active.iloc[0]["source_row_number"])
    assert sub_phases.load_sub_phase_overrides(db_dir) == {(0, "2026-11", source_row_number): sub_phase.sub_phase_id}


def test_replace_flow_preserves_a_manual_sub_phase_allocation(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"
    phase, _ = _seed_phase_and_sub_phase(db_dir)

    # A second, real sub-phase under the same parent phase, standing in
    # for a deliberate manual pick that differs from what date-range
    # matching would otherwise choose. It must still belong to phase's
    # phase_id — an override pointing at a sub-phase of a *different*
    # phase, or at a deleted one, is stale and is expected to be
    # overwritten (see test_sub_phases.py's
    # test_auto_assign_sub_phases_overwrites_a_stale_allocation_from_a_different_phase).
    manual_pick = sub_phases.SubPhase(
        sub_phase_id=999, phase_id=phase.phase_id, name="Manual pick", start_date=None, end_date=None,
    )
    sub_phases.save_sub_phases(sub_phases.load_sub_phases(db_dir) + [manual_pick], db_dir)

    nov_path = make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE V1", datetime(2026, 11, 1))],
        filename="cal/2026/11.xlsx",
    )
    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)
    source_row_number = int(storage.load_active_transactions(db_dir).iloc[0]["source_row_number"])

    # User manually re-points this row at a different sub-phase than the
    # one auto-assignment picked.
    sub_phases.upsert_sub_phase_override(
        db_dir, provider_id=0, statement_period="2026-11", source_row_number=source_row_number, sub_phase_id=999,
    )

    make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE V2", datetime(2026, 11, 1), amount=15.0)],
        filename="cal/2026/11.xlsx",
    )
    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)

    assert sub_phases.load_sub_phase_overrides(db_dir) == {(0, "2026-11", source_row_number): 999}


def test_ingest_overwrites_a_stale_sub_phase_override_left_from_a_reused_statement_period(
    tmp_path, make_cal_workbook,
):
    """
    Regression test for a real-world case: this exact (provider_id,
    statement_period, source_row_number) key already had a sub-phase
    override from a much earlier ingest of this same statement_period,
    back when it held unrelated content under a different phase (e.g.
    the itinerary was later restructured). That override already
    displays as "no sub-phase" on screen (apply_sub_phase_overrides'
    referential-integrity check), but used to permanently block
    auto-assignment from ever filling in the correct sub-phase for this
    row again. It must now get overwritten with the correct match.
    """

    db_dir = tmp_path / "db"
    phase, sub_phase = _seed_phase_and_sub_phase(db_dir)

    nov_path = make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE V1", datetime(2026, 11, 1))],
        filename="cal/2026/11.xlsx",
    )
    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)
    source_row_number = int(storage.load_active_transactions(db_dir).iloc[0]["source_row_number"])

    # Simulate the real-world scenario: this exact key already carries a
    # stale override from a much earlier ingest, under an unrelated
    # phase that no longer has anything to do with this row.
    unrelated_phase_sub_phase = sub_phases.SubPhase(
        sub_phase_id=50, phase_id=999, name="Unrelated old phase", start_date=None, end_date=None,
    )
    sub_phases.save_sub_phases(sub_phases.load_sub_phases(db_dir) + [unrelated_phase_sub_phase], db_dir)
    sub_phases.upsert_sub_phase_override(
        db_dir, provider_id=0, statement_period="2026-11", source_row_number=source_row_number, sub_phase_id=50,
    )

    # Re-ingest (as a Replace would) — the stale override must not block
    # the correct sub-phase from being assigned this time.
    make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE V2", datetime(2026, 11, 1), amount=15.0)],
        filename="cal/2026/11.xlsx",
    )
    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)

    assert sub_phases.load_sub_phase_overrides(db_dir)[(0, "2026-11", source_row_number)] == sub_phase.sub_phase_id


def test_ingest_leaves_tied_overlapping_sub_phases_unallocated(tmp_path, make_cal_workbook):
    db_dir = tmp_path / "db"
    phase, _ = _seed_phase_and_sub_phase(db_dir)

    overlapping = sub_phases.SubPhase(
        sub_phase_id=22, phase_id=phase.phase_id,
        start_date=date(2026, 10, 31), end_date=date(2026, 11, 5), name="Overlap",
    )
    existing = sub_phases.load_sub_phases(db_dir)
    sub_phases.save_sub_phases(existing + [overlapping], db_dir)

    nov_path = make_cal_workbook(
        [_cal_section("THE BACKYARD CAFE", datetime(2026, 11, 1))],
        filename="cal/2026/11.xlsx",
    )
    ingestAll.ingest(files=[nov_path], db_dir=db_dir, raw_dir=tmp_path)

    assert sub_phases.load_sub_phase_overrides(db_dir) == {}
