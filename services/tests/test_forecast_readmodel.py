"""The read model is a projection of the artifact, and it keeps the losers."""

from __future__ import annotations

import json
from pathlib import Path

from services.forecast import candidates, readmodel


def _payload(**overrides):
    payload = {
        "as_of": "2011-12-09",
        "model_version": "forecast-surface-v1",
        "feature_set_version": "fs1",
        "caveat": "twenty-four complete months support a wide band and nothing narrower",
        "series": {
            "first_month": "2009-12-01",
            "last_complete_month": "2011-11-01",
            "complete_months": 24,
        },
        "backtest": {
            "design": "rolling origin, expanding window, horizons 1-3",
            "reference": "seasonal_naive",
            "winner": "seasonal_naive",
            "models": {
                "seasonal_naive": {
                    "mae": 69594.86,
                    "mape": 0.100595,
                    "bias": -17933.66,
                    "origins": 33,
                    "by_horizon": {"1": {"mae": 65636.39, "mape": 0.094935, "origins": 12}},
                },
                "trend_seasonal": {
                    "mae": 75255.08,
                    "mape": 0.108755,
                    "bias": -20952.01,
                    "origins": 33,
                    "by_horizon": {"1": {"mae": 64413.65, "mape": 0.093022, "origins": 12}},
                },
            },
            "rejected": [],
        },
        "forecast": [
            {"h": 1, "month": "2011-12-01", "point": 758024.37, "low_80": 639719.44, "high_80": 826193.06},
            {"h": 2, "month": "2012-01-01", "point": 578836.94, "low_80": 454152.21, "high_80": 651694.52},
        ],
    }
    payload.update(overrides)
    return payload


def test_run_row_carries_the_specification_and_the_training_window():
    payload = _payload()
    payload["backtest"]["rejected"] = candidates.rejected(
        payload["backtest"]["models"], "seasonal_naive", "seasonal_naive"
    )
    row = readmodel.run_row(payload, run_id="run-1")
    assert row["model"] == "seasonal_naive"
    assert row["model_version"] == "forecast-surface-v1"
    assert row["training_start"] == "2009-12-01"
    assert row["training_end"] == "2011-11-01"
    assert row["training_months"] == 24
    assert row["backtest_mae"] == 69594.86
    assert row["target_month_end"] == "2012-01-01"


def test_points_are_one_row_per_horizon():
    points = readmodel.point_rows(_payload())
    assert [point["horizon"] for point in points] == [1, 2]
    assert points[0]["target_month"] == "2011-12-01"


def test_the_loser_is_published_with_its_own_numbers():
    payload = _payload()
    rejected = candidates.rejected(
        payload["backtest"]["models"], "seasonal_naive", "seasonal_naive"
    )
    assert [entry["model"] for entry in rejected] == ["trend_seasonal", "sarimax"]
    loser = rejected[0]
    assert loser["mae"] == 75255.08
    assert loser["by_horizon"]["1"]["mape"] == 0.093022
    assert "8.1% worse" in loser["verdict"]


def test_sarimax_is_read_from_the_committed_record():
    record = Path(candidates.SARIMAX_RECORD)
    assert record.exists(), "models/sarimax_holdout.json is what the artifact quotes"
    entry = candidates.sarimax_candidate()
    assert entry["model"] == "sarimax"
    assert entry["by_horizon"]["1"]["mape"] > 50
    assert "one origin" in entry["design"]


def test_the_record_is_json_with_the_holdout_it_claims():
    record = json.loads(Path(candidates.SARIMAX_RECORD).read_text())
    assert len(record["holdout"]) == 3
    assert record["holdout"][0]["h"] == 1
    assert record["holdout"][0]["ape"] > record["holdout"][0]["naive_ape"]
