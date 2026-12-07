"""The published forecast, read from the tables the forecast run wrote.

The executive page asks three questions about revenue: what do we expect next
month, how wide is that, and what is it based on. This module answers all three
from ``forecast_run`` and ``forecast_point``, which the forecast service writes
at each ``as_of``.

Nothing is fitted here and nothing is extrapolated here. If those tables have no
row, the answer is ``available: false`` with the reason - not a line drawn
through whatever history happens to be in the state. That rule is the whole
point of the module: a director can trace the number to a run, a model version
and a backtest, and a page with no forecast says so.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from ..db.store import Db, as_date

#: What the served forecast is. The name is the claim: the model below won a
#: rolling-origin backtest on this series, and the losers are in ``rejected``.
KIND = "rolling_origin_backtest_winner"

#: Said when the tables are empty, so the reader knows what to run rather than
#: assuming the warehouse has no history.
NO_FORECAST = (
    "no forecast has been published: run the forecast service at an as_of and "
    "pipelines.publish_forecast to write forecast_run and forecast_point"
)


def _money(value) -> str | None:
    if value is None:
        return None
    return str(Decimal(str(value)).quantize(Decimal("0.0001")))


def latest_as_of(db: Db) -> date | None:
    row = db.one("SELECT max(as_of) AS as_of FROM forecast_run")
    if row is None or row["as_of"] is None:
        return None
    return as_date(row["as_of"])


def read(db: Db, as_of: date | None = None) -> dict:
    """The forecast published for ``as_of``, or the newest one published."""
    if as_of is None:
        as_of = latest_as_of(db)
    if as_of is None:
        return {"available": False, "kind": KIND, "reason": NO_FORECAST}

    run = db.one(
        "SELECT * FROM forecast_run WHERE as_of = " + db.placeholder,
        [as_of],
    )
    if run is None:
        return {
            "available": False,
            "kind": KIND,
            "reason": f"no forecast has been published for as_of {as_of.isoformat()}",
        }

    points = db.query(
        "SELECT horizon, target_month, point, low_80, high_80 FROM forecast_point "
        "WHERE as_of = " + db.placeholder + " ORDER BY horizon",
        [as_of],
    )
    if not points:
        return {
            "available": False,
            "kind": KIND,
            "reason": f"forecast_run {as_of.isoformat()} has no horizons",
        }

    rejected = run["rejected"]
    return {
        "available": True,
        "kind": KIND,
        "as_of": as_of.isoformat(),
        "target_month": run["target_month_end"],
        "model": run["model"],
        "model_version": run["model_version"],
        "feature_set_version": run["feature_set_version"],
        "training_window": {
            "start": run["training_start"],
            "end": run["training_end"],
            "complete_months": int(run["training_months"]),
        },
        "interval_method": run["interval_method"],
        "backtest": {
            "method": run["backtest_method"],
            "origins": int(run["backtest_origins"]),
            "mae": _money(run["backtest_mae"]),
            "mape": float(run["backtest_mape"]),
            "bias": _money(run["backtest_bias"]),
        },
        "points": [
            {
                "horizon": int(row["horizon"]),
                "target_month": row["target_month"],
                "point": _money(row["point"]),
                "low_80": _money(row["low_80"]),
                "high_80": _money(row["high_80"]),
            }
            for row in points
        ],
        "rejected": json.loads(rejected) if isinstance(rejected, str) else rejected,
        "caveat": run["caveat"],
        "run_id": run["run_id"],
        # ISO 8601 with the T and the offset. ``str()`` on a datetime emits a
        # space where the T belongs, and a timestamp in a non-standard shape is
        # the kind of thing a reader should not have to notice.
        "computed_at": (
            run["computed_at"].isoformat()
            if hasattr(run["computed_at"], "isoformat")
            else run["computed_at"]
        ),
    }
