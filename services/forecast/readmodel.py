"""The forecast projected into the two tables the API reads.

The artifact under ``outputs/`` is the record of the run. The request path
cannot read a JSON file in a warehouse directory, so the same run is written
into the app-tier state as one ``forecast_run`` row and one ``forecast_point``
row per horizon. Nothing is recomputed on the request path: the API reads what
the forecast run published, and a missing row means no forecast, not a guess.

This module is pure: it turns the artifact payload into rows. Writing them is
``pipelines/publish_forecast.py``.
"""

from __future__ import annotations

READ_MODEL_VERSION = "forecast-readmodel-v1"


def run_row(payload: dict, run_id: str | None = None, computed_at=None) -> dict:
    backtest = payload["backtest"]
    winner = backtest["winner"]
    summary = backtest["models"][winner]
    series = payload["series"]
    forecast = payload["forecast"]
    return {
        "as_of": payload["as_of"],
        "target_month_end": max(row["month"] for row in forecast),
        "model": winner,
        "model_version": payload["model_version"],
        "feature_set_version": payload["feature_set_version"],
        "training_start": series["first_month"],
        "training_end": series["last_complete_month"],
        "training_months": series["complete_months"],
        "interval_method": (
            "empirical 80% band from the winner's own backtest errors at that horizon, "
            "truncated at zero"
        ),
        "backtest_method": backtest["design"],
        "backtest_origins": summary["origins"],
        "backtest_mae": summary["mae"],
        "backtest_mape": summary["mape"],
        "backtest_bias": summary["bias"],
        "caveat": payload["caveat"],
        "rejected": payload["backtest"]["rejected"],
        "run_id": run_id,
        "computed_at": computed_at,
    }


def point_rows(payload: dict) -> list[dict]:
    rows = []
    for row in payload["forecast"]:
        rows.append(
            {
                "as_of": payload["as_of"],
                "horizon": int(row["h"]),
                "target_month": row["month"],
                "point": row["point"],
                "low_80": row["low_80"],
                "high_80": row["high_80"],
            }
        )
    return rows


def read_model(payload: dict, run_id: str | None = None, computed_at=None) -> dict:
    return {
        "run": run_row(payload, run_id=run_id, computed_at=computed_at),
        "points": point_rows(payload),
        "version": READ_MODEL_VERSION,
    }
