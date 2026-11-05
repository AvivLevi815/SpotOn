from datetime import date, datetime

import pandas as pd

from src.db import storage
from src.domain import phases, sub_phases


def _parent_phase(start=date(2026, 1, 16), end=date(2026, 2, 26)) -> phases.Phase:
    return phases.Phase(phase_id=1, project_id=1, name="Thailand", start_date=start, end_date=end)


# -- load/save round trip, including all four null-date combinations ----

def test_load_sub_phases_returns_empty_list_when_file_missing(tmp_path):
    assert sub_phases.load_sub_phases(tmp_path) == []


def test_save_and_load_round_trip_both_dates(tmp_path):
    sp = sub_phases.SubPhase(
        sub_phase_id=1, phase_id=1, name="Bangkok", start_date=date(2026, 1, 16), end_date=date(2026, 1, 20),
    )
    sub_phases.save_sub_phases([sp], tmp_path)
    assert sub_phases.load_sub_phases(tmp_path) == [sp]


def test_save_and_load_round_trip_no_dates(tmp_path):
    sp = sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None)
    sub_phases.save_sub_phases([sp], tmp_path)
    assert sub_phases.load_sub_phases(tmp_path) == [sp]


def test_save_and_load_round_trip_start_only(tmp_path):
    sp = sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=date(2026, 1, 16), end_date=None)
    sub_phases.save_sub_phases([sp], tmp_path)
    assert sub_phases.load_sub_phases(tmp_path) == [sp]


def test_save_and_load_round_trip_end_only(tmp_path):
    sp = sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=date(2026, 1, 20))
    sub_phases.save_sub_phases([sp], tmp_path)
    assert sub_phases.load_sub_phases(tmp_path) == [sp]


# -- validate_dates -------------------------------------------------------

def test_validate_dates_allows_no_dates():
    assert sub_phases.validate_dates(_parent_phase(), None, None) is None


def test_validate_dates_allows_start_only_within_range():
    assert sub_phases.validate_dates(_parent_phase(), date(2026, 1, 20), None) is None


def test_validate_dates_allows_end_only_within_range():
    assert sub_phases.validate_dates(_parent_phase(), None, date(2026, 2, 1)) is None


def test_validate_dates_allows_both_within_range():
    assert sub_phases.validate_dates(_parent_phase(), date(2026, 1, 20), date(2026, 2, 1)) is None


def test_validate_dates_allows_start_equal_to_parent_start():
    assert sub_phases.validate_dates(_parent_phase(), date(2026, 1, 16), None) is None


def test_validate_dates_allows_end_equal_to_parent_end():
    assert sub_phases.validate_dates(_parent_phase(), None, date(2026, 2, 26)) is None


def test_validate_dates_rejects_start_before_parent_start():
    error = sub_phases.validate_dates(_parent_phase(), date(2026, 1, 1), None)
    assert error is not None


def test_validate_dates_rejects_end_after_parent_end():
    error = sub_phases.validate_dates(_parent_phase(), None, date(2026, 3, 1))
    assert error is not None


def test_validate_dates_rejects_start_after_end():
    error = sub_phases.validate_dates(_parent_phase(), date(2026, 2, 1), date(2026, 1, 20))
    assert error is not None


def test_validate_dates_never_mutates_parent():
    parent = _parent_phase()
    sub_phases.validate_dates(parent, date(2026, 1, 1), date(2026, 3, 1))
    assert parent.start_date == date(2026, 1, 16)
    assert parent.end_date == date(2026, 2, 26)


# -- override CRUD: last write wins, delete-to-revert ----------------------

def test_load_sub_phase_overrides_returns_empty_dict_when_file_missing(tmp_path):
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_upsert_and_load_round_trip(tmp_path):
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=5, sub_phase_id=1,
    )
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 5): 1}


def test_upsert_overwrites_existing_row_for_same_key(tmp_path):
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=5, sub_phase_id=1,
    )
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=5, sub_phase_id=2,
    )
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 5): 2}


def test_delete_sub_phase_override_removes_row(tmp_path):
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=5, sub_phase_id=1,
    )
    sub_phases.delete_sub_phase_override(tmp_path, provider_id=0, statement_period="2026-01", source_row_number=5)
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_delete_sub_phase_override_is_a_noop_when_missing(tmp_path):
    sub_phases.delete_sub_phase_override(tmp_path, provider_id=0, statement_period="2026-01", source_row_number=5)
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


# -- apply_sub_phase_overrides: referential integrity, recompute-on-load ---

def test_apply_sub_phase_overrides_handles_no_transactions():
    effective_df = pd.DataFrame(columns=["provider_id", "statement_period", "source_row_number", "phase_id"])
    result = sub_phases.apply_sub_phase_overrides(effective_df, {}, [])
    assert result.empty
    assert "sub_phase_id" in result.columns


def test_apply_sub_phase_overrides_resolves_to_zero_when_no_override():
    effective_df = pd.DataFrame([
        {"provider_id": 0, "statement_period": "2026-01", "source_row_number": 1, "phase_id": 1},
    ])
    result = sub_phases.apply_sub_phase_overrides(effective_df, {}, [])
    assert result.iloc[0]["sub_phase_id"] == 0


def test_apply_sub_phase_overrides_resolves_matching_override():
    sub_phase = sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None)
    effective_df = pd.DataFrame([
        {"provider_id": 0, "statement_period": "2026-01", "source_row_number": 1, "phase_id": 1},
    ])
    overrides = {(0, "2026-01", 1): 1}
    result = sub_phases.apply_sub_phase_overrides(effective_df, overrides, [sub_phase])
    assert result.iloc[0]["sub_phase_id"] == 1


def test_apply_sub_phase_overrides_falls_back_to_zero_for_dangling_sub_phase_id():
    # The override points at sub_phase_id=1, but it's no longer in
    # sub_phases_list (e.g. it was deleted) — must not crash and must
    # not require the override row itself to have been touched.
    effective_df = pd.DataFrame([
        {"provider_id": 0, "statement_period": "2026-01", "source_row_number": 1, "phase_id": 1},
    ])
    overrides = {(0, "2026-01", 1): 1}
    result = sub_phases.apply_sub_phase_overrides(effective_df, overrides, [])
    assert result.iloc[0]["sub_phase_id"] == 0


def test_apply_sub_phase_overrides_falls_back_to_zero_when_transaction_moved_to_a_different_phase():
    # The sub-phase still exists, but its parent phase_id no longer
    # matches the transaction's freshly recomputed effective phase_id —
    # e.g. the parent phase's own dates were edited and the transaction
    # moved to a different phase (or out of any phase).
    sub_phase = sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None)
    effective_df = pd.DataFrame([
        {"provider_id": 0, "statement_period": "2026-01", "source_row_number": 1, "phase_id": 2},
    ])
    overrides = {(0, "2026-01", 1): 1}
    result = sub_phases.apply_sub_phase_overrides(effective_df, overrides, [sub_phase])
    assert result.iloc[0]["sub_phase_id"] == 0


# -- delete_sub_phase: non-destructive to everything but sub_phases.csv ---

def test_delete_sub_phase_removes_it_and_purges_matching_overrides(tmp_path):
    sub_phases.save_sub_phases([
        sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None),
        sub_phases.SubPhase(sub_phase_id=2, phase_id=1, name="Chiang Mai", start_date=None, end_date=None),
    ], tmp_path)
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=1, sub_phase_id=1,
    )
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=2, sub_phase_id=2,
    )

    sub_phases.delete_sub_phase(tmp_path, 1)

    remaining = sub_phases.load_sub_phases(tmp_path)
    assert [sp.sub_phase_id for sp in remaining] == [2]
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 2): 2}


def test_delete_sub_phase_never_creates_or_touches_transactions_csv(tmp_path):
    sub_phases.save_sub_phases([
        sub_phases.SubPhase(sub_phase_id=1, phase_id=1, name="Bangkok", start_date=None, end_date=None),
    ], tmp_path)

    sub_phases.delete_sub_phase(tmp_path, 1)

    assert sub_phases.load_sub_phases(tmp_path) == []
    assert not (tmp_path / "transactions.csv").exists()
    assert not (tmp_path / "phases.csv").exists()


# -- auto_assign_transactions_in_range -------------------------------------

def _tx_row(source_row_number, day, phase_id=1, sub_phase_id=0, statement_period="2026-01"):
    return {
        "provider_id": 0,
        "statement_period": statement_period,
        "source_row_number": source_row_number,
        "phase_id": phase_id,
        "sub_phase_id": sub_phase_id,
        "date": datetime(2026, 1, day),
    }


def _new_sub_phase(start, end, phase_id=1, sub_phase_id=5):
    return sub_phases.SubPhase(
        sub_phase_id=sub_phase_id, phase_id=phase_id, name="Bangkok", start_date=start, end_date=end,
    )


def test_auto_assign_assigns_unassigned_in_range_transaction_in_the_right_phase(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    effective_df = pd.DataFrame([_tx_row(1, 15)])

    count = sub_phases.auto_assign_transactions_in_range(tmp_path, sub_phase, effective_df)

    assert count == 1
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 1): 5}


def test_auto_assign_leaves_already_allocated_transaction_untouched(tmp_path):
    # Transition-day case: the transaction is already allocated to
    # another sub-phase, so this new sub-phase must not steal it — the
    # user resolves the ambiguity by hand.
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    effective_df = pd.DataFrame([_tx_row(1, 15, sub_phase_id=99)])

    count = sub_phases.auto_assign_transactions_in_range(tmp_path, sub_phase, effective_df)

    assert count == 0
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_skips_transaction_outside_date_range(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    effective_df = pd.DataFrame([_tx_row(1, 25)])

    count = sub_phases.auto_assign_transactions_in_range(tmp_path, sub_phase, effective_df)

    assert count == 0
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_skips_transaction_in_a_different_phase(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20), phase_id=1)
    effective_df = pd.DataFrame([_tx_row(1, 15, phase_id=2)])

    count = sub_phases.auto_assign_transactions_in_range(tmp_path, sub_phase, effective_df)

    assert count == 0
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_noops_when_start_date_missing(tmp_path):
    sub_phase = _new_sub_phase(None, date(2026, 1, 20))
    effective_df = pd.DataFrame([_tx_row(1, 15)])

    count = sub_phases.auto_assign_transactions_in_range(tmp_path, sub_phase, effective_df)

    assert count == 0
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_noops_when_end_date_missing(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), None)
    effective_df = pd.DataFrame([_tx_row(1, 15)])

    count = sub_phases.auto_assign_transactions_in_range(tmp_path, sub_phase, effective_df)

    assert count == 0
    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_inclusive_boundaries(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    effective_df = pd.DataFrame([
        _tx_row(1, 10),
        _tx_row(2, 20),
    ])

    count = sub_phases.auto_assign_transactions_in_range(tmp_path, sub_phase, effective_df)

    assert count == 2


# -- match_sub_phase --------------------------------------------------------

def test_match_sub_phase_returns_zero_when_no_phase_assigned():
    sp = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    assert sub_phases.match_sub_phase(0, date(2026, 1, 15), [sp]) == 0


def test_match_sub_phase_returns_zero_when_no_sub_phase_covers_the_date():
    sp = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    assert sub_phases.match_sub_phase(1, date(2026, 1, 25), [sp]) == 0


def test_match_sub_phase_returns_zero_for_a_different_phase():
    sp = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20), phase_id=1)
    assert sub_phases.match_sub_phase(2, date(2026, 1, 15), [sp]) == 0


def test_match_sub_phase_matches_inclusive_boundaries():
    sp = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    assert sub_phases.match_sub_phase(1, date(2026, 1, 10), [sp]) == sp.sub_phase_id
    assert sub_phases.match_sub_phase(1, date(2026, 1, 20), [sp]) == sp.sub_phase_id


def test_match_sub_phase_skips_candidates_missing_either_date():
    no_start = _new_sub_phase(None, date(2026, 1, 20), sub_phase_id=1)
    no_end = _new_sub_phase(date(2026, 1, 10), None, sub_phase_id=2)
    assert sub_phases.match_sub_phase(1, date(2026, 1, 15), [no_start, no_end]) == 0


def test_match_sub_phase_picks_earliest_start_date_on_overlap():
    earlier = _new_sub_phase(date(2026, 1, 1), date(2026, 1, 20), sub_phase_id=1)
    later = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 25), sub_phase_id=2)
    assert sub_phases.match_sub_phase(1, date(2026, 1, 15), [earlier, later]) == 1
    assert sub_phases.match_sub_phase(1, date(2026, 1, 15), [later, earlier]) == 1


def test_match_sub_phase_leaves_unassigned_on_tied_earliest_start_date():
    tied_a = _new_sub_phase(date(2026, 1, 1), date(2026, 1, 20), sub_phase_id=1)
    tied_b = _new_sub_phase(date(2026, 1, 1), date(2026, 1, 25), sub_phase_id=2)
    assert sub_phases.match_sub_phase(1, date(2026, 1, 15), [tied_a, tied_b]) == 0


# -- auto_assign_sub_phases (ingest-time hook) ------------------------------

def _parsed_result(provider_id, statement_period, rows, error=None):
    return storage.ParsedFileResult(
        file=None, provider_id=provider_id, statement_period=statement_period, rows=rows, error=error,
    )


def _row(source_row_number, day, phase_id=1):
    return {
        "source_row_number": source_row_number,
        "phase_id": phase_id,
        "date": datetime(2026, 1, day),
    }


def test_auto_assign_sub_phases_writes_an_allocation_for_a_matching_row(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    results = [_parsed_result(0, "2026-01", [_row(1, 15)])]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [sub_phase])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 1): sub_phase.sub_phase_id}


def test_auto_assign_sub_phases_leaves_unmatched_row_unallocated(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    results = [_parsed_result(0, "2026-01", [_row(1, 25)])]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [sub_phase])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_sub_phases_leaves_phaseless_row_unallocated(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    results = [_parsed_result(0, "2026-01", [_row(1, 15, phase_id=0)])]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [sub_phase])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_sub_phases_skips_failed_results(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    results = [_parsed_result(0, "2026-01", None, error="boom")]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [sub_phase])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {}


def test_auto_assign_sub_phases_never_overwrites_a_still_valid_existing_allocation(tmp_path):
    # A manual (or prior) allocation for this key must win outright, even
    # if a different sub-phase would otherwise match by date — mirrors
    # assign_phase()'s override-wins-outright rule. "Still valid" means
    # the allocated sub-phase belongs to the row's current phase, exactly
    # the check apply_sub_phase_overrides() makes at display time.
    manual_pick = _new_sub_phase(None, None, phase_id=1, sub_phase_id=99)
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=1, sub_phase_id=99,
    )
    date_matched = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20), sub_phase_id=5)
    results = [_parsed_result(0, "2026-01", [_row(1, 15)])]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [manual_pick, date_matched])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 1): 99}


def test_auto_assign_sub_phases_overwrites_a_stale_allocation_from_a_different_phase(tmp_path):
    # The existing allocation points at a sub-phase that no longer
    # belongs to this row's current phase (e.g. this exact
    # (provider_id, statement_period, source_row_number) key previously
    # held unrelated content under a different phase before the
    # statement_period was reused, or the sub-phase's own parent phase
    # changed). apply_sub_phase_overrides() already treats it as "no
    # sub-phase" on screen, so it must not block a fresh, correct match.
    stale = _new_sub_phase(date(2026, 1, 1), date(2026, 1, 31), phase_id=2, sub_phase_id=99)
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=1, sub_phase_id=99,
    )
    correct = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20), phase_id=1, sub_phase_id=5)
    results = [_parsed_result(0, "2026-01", [_row(1, 15, phase_id=1)])]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [stale, correct])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 1): 5}


def test_auto_assign_sub_phases_overwrites_an_allocation_pointing_at_a_deleted_sub_phase(tmp_path):
    # sub_phase_id=99 was deleted (no longer in sub_phases_list at all) —
    # dangling, same category as a phase mismatch: already invisible on
    # screen, must not block a fresh match.
    sub_phases.upsert_sub_phase_override(
        tmp_path, provider_id=0, statement_period="2026-01", source_row_number=1, sub_phase_id=99,
    )
    correct = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20), phase_id=1, sub_phase_id=5)
    results = [_parsed_result(0, "2026-01", [_row(1, 15, phase_id=1)])]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [correct])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {(0, "2026-01", 1): 5}


def test_auto_assign_sub_phases_handles_multiple_rows_in_one_write(tmp_path):
    sub_phase = _new_sub_phase(date(2026, 1, 10), date(2026, 1, 20))
    results = [_parsed_result(0, "2026-01", [_row(1, 15), _row(2, 25), _row(3, 12)])]

    sub_phases.auto_assign_sub_phases(tmp_path, results, [sub_phase])

    assert sub_phases.load_sub_phase_overrides(tmp_path) == {
        (0, "2026-01", 1): sub_phase.sub_phase_id,
        (0, "2026-01", 3): sub_phase.sub_phase_id,
    }
