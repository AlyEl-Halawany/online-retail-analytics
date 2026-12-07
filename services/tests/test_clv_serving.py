"""The serving pass: same inputs, same numbers, nothing negative, nothing hidden."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from services.clv import serving


def _snapshot():
    """Six customers with different tenure, frequency and value."""
    rows = [
        ("C1", date(2010, 1, 5), date(2011, 11, 20), 12, 4800.0),
        ("C2", date(2010, 6, 1), date(2011, 12, 1), 3, 600.0),
        ("C3", date(2011, 2, 1), date(2011, 10, 1), 2, 250.0),
        ("C4", date(2009, 12, 9), date(2011, 12, 9), 20, 12000.0),
        ("C5", date(2011, 12, 9), date(2011, 12, 9), 1, 100.0),
        ("C6", None, None, 0, -50.0),  # credits only, no purchase date
    ]
    return pd.DataFrame(
        {
            "customer_key": [row[0] for row in rows],
            "first_order_date": [row[1] for row in rows],
            "last_order_date": [row[2] for row in rows],
            "frequency_orders": [row[3] for row in rows],
            "monetary_net": [row[4] for row in rows],
        }
    )


def test_scores_are_bounded_and_counted():
    scored = serving.score(_snapshot(), date(2011, 12, 9))
    frame = scored["frame"]
    assert scored["customers_scored"] + scored["customers_excluded"] == len(_snapshot())
    # C6 has no purchase date and C5 buys on the cutoff day itself, so both have
    # no usable tenure. They are excluded and counted, not given a zero.
    assert scored["customers_excluded"] == 2
    assert (frame["p_alive"] >= 0).all() and (frame["p_alive"] <= 1).all()
    assert (frame["clv_90d"] >= 0).all()
    assert frame["clv_90d"].notna().all()


def test_the_same_inputs_produce_the_same_numbers():
    first = serving.score(_snapshot(), date(2011, 12, 9))["frame"]["clv_90d"].to_numpy()
    second = serving.score(_snapshot(), date(2011, 12, 9))["frame"]["clv_90d"].to_numpy()
    assert (first == second).all()


def test_rows_are_the_shape_the_table_takes():
    rows = serving.rows(serving.score(_snapshot(), date(2011, 12, 9)))
    assert rows
    for row in rows:
        assert set(row) == {"customer_key", "expected_90d_value", "p_alive"}
        assert row["expected_90d_value"] >= 0
        assert 0 <= row["p_alive"] <= 1


def test_an_empty_snapshot_is_an_error_not_an_empty_table():
    with pytest.raises(ValueError):
        serving.score(pd.DataFrame(), date(2011, 12, 9))
