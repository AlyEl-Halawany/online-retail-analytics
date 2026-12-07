"""Cohort retention: the censoring must be carried, not smoothed over."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from services.cohort import compute


def _frame(customers, first_dates, frequency=1):
    return pd.DataFrame(
        {
            "customer_key": customers,
            "first_order_date": first_dates,
            "last_order_date": first_dates,
            "frequency_orders": [frequency] * len(customers),
            "monetary_net": [100.0] * len(customers),
        }
    )


def test_cell_states_follow_the_extract_window():
    observed, days, total = compute.cell_state(date(2011, 10, 1), date(2011, 12, 9))
    assert observed == compute.OBSERVED and days == total == 31

    partial, days, total = compute.cell_state(date(2011, 12, 1), date(2011, 12, 9))
    assert partial == compute.PARTIAL and days == 9 and total == 31

    censored, days, total = compute.cell_state(date(2012, 1, 1), date(2011, 12, 9))
    assert censored == compute.CENSORED and days == 0 and total == 31


def test_censored_cells_carry_no_number():
    # An old cohort stretches the grid out to eleven periods, so the recent
    # cohort's later cells refer to months that have not happened in the data.
    snapshot = _frame(
        ["A", "B", "Z"], [date(2011, 11, 3), date(2011, 11, 4), date(2011, 1, 5)]
    )
    activity = pd.DataFrame(
        {
            "customer_key": ["A", "B", "A", "Z", "Z"],
            "month": [
                date(2011, 11, 1),
                date(2011, 11, 1),
                date(2011, 12, 1),
                date(2011, 1, 1),
                date(2011, 12, 1),
            ],
        }
    )
    payload, cells, _ = compute.compute(snapshot, activity, date(2011, 12, 9))
    censored = cells[cells["status"] == compute.CENSORED]
    assert len(censored) > 0
    assert censored["retention"].isna().all()

    partial = cells[cells["status"] == compute.PARTIAL]
    assert len(partial) >= 1
    assert partial["retention"].notna().all()


def test_partial_cells_are_excluded_from_the_aggregate():
    """The 9-day December must not enter the published per-period figures."""
    snapshot = _frame(["A", "B"], [date(2011, 11, 3), date(2011, 11, 4)])
    activity = pd.DataFrame(
        {
            "customer_key": ["A", "B", "A"],
            "month": [date(2011, 11, 1), date(2011, 11, 1), date(2011, 12, 1)],
        }
    )
    payload, _, series = compute.compute(snapshot, activity, date(2011, 12, 9))
    period_one = series[series["period"] == 1].iloc[0]
    # Only the November cohort is observed at period 1, and it is partial, so
    # the observed aggregate has nothing to average and must not fall back to it.
    assert period_one["cohorts_observed"] == 0
    assert pd.isna(period_one["weighted"])
    assert period_one["weighted_with_partial"] == pytest.approx(0.5)


def test_weighted_and_unweighted_are_both_reported():
    snapshot = _frame(
        ["A", "B", "C", "D"],
        [date(2011, 9, 1), date(2011, 9, 2), date(2011, 10, 1), date(2011, 10, 2)],
    )
    activity = pd.DataFrame(
        {
            "customer_key": ["A", "B", "C", "D", "A"],
            "month": [
                date(2011, 9, 1),
                date(2011, 9, 1),
                date(2011, 10, 1),
                date(2011, 10, 1),
                date(2011, 10, 1),
            ],
        }
    )
    payload, _, series = compute.compute(snapshot, activity, date(2011, 12, 9))
    period_one = series[series["period"] == 1].iloc[0]
    # September cohort: 2 customers, 1 returned. October cohort: 2 customers,
    # none returned yet. Unweighted = mean(0.5, 0.0) = 0.25, pooled = 1/4.
    assert period_one["unweighted"] == pytest.approx(0.25)
    assert period_one["weighted"] == pytest.approx(0.25)
    assert "difference" in series.columns


def test_period_zero_is_the_whole_cohort():
    snapshot = _frame(["A", "B"], [date(2011, 1, 5), date(2011, 2, 6)])
    activity = pd.DataFrame(
        {
            "customer_key": ["A", "B", "A"],
            "month": [date(2011, 1, 1), date(2011, 2, 1), date(2011, 3, 1)],
        }
    )
    _, _, series = compute.compute(snapshot, activity, date(2011, 12, 9))
    assert series.iloc[0]["period"] == 0
    assert series.iloc[0]["unweighted"] == pytest.approx(1.0)
