"""The published CLV model, and one customer's place in it.

Two reads over the CLV tables, both precomputed:

* :func:`run` - the model block: what was fitted, on which window, how it scored
  on a holdout, what it lost to, and the caveat. This is what the executive page
  and the 360 header show, so a number on screen can be argued with.
* :func:`customer` - one customer's expected 90-day value and probability alive
  at the newest published as_of.

Nothing is fitted here. A customer with no published row is ``available: false``
with the reason, never a zero: zero is a claim that the customer is worth
nothing, and "not estimable" is a different statement.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from ..db.store import Db, as_date

#: What the served model is. The name is the claim: fitted BG/NBD for frequency,
#: Gamma-Gamma for value, judged on a temporal holdout against named baselines.
KIND = "temporal_holdout_bgnbd_gamma_gamma"

NO_RUN = (
    "no CLV model has been published: run the CLV service at an as_of and "
    "pipelines.publish_clv to write clv_run and clv_customer"
)


def _money(value) -> str | None:
    if value is None:
        return None
    return str(Decimal(str(value)).quantize(Decimal("0.0001")))


def _timestamp(value) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def latest_as_of(db: Db) -> date | None:
    row = db.one("SELECT max(as_of) AS as_of FROM clv_run")
    if row is None or row["as_of"] is None:
        return None
    return as_date(row["as_of"])


def run(db: Db, as_of: date | None = None) -> dict:
    """The model block, as published."""
    if as_of is None:
        as_of = latest_as_of(db)
    if as_of is None:
        return {"available": False, "kind": KIND, "reason": NO_RUN}
    row = db.one("SELECT * FROM clv_run WHERE as_of = " + db.placeholder, [as_of])
    if row is None:
        return {
            "available": False,
            "kind": KIND,
            "reason": f"no CLV model has been published for as_of {as_of.isoformat()}",
        }
    evaluation = row["evaluation"]
    return {
        "available": True,
        "kind": KIND,
        "as_of": as_of.isoformat(),
        "model": row["model"],
        "model_version": row["model_version"],
        "feature_set_version": row["feature_set_version"],
        "training_window": {
            "features_at": row["features_at"],
            "horizon_days": int(row["horizon_days"]),
            "customers_scored": int(row["customers_scored"]),
            "customers_excluded_no_tenure": int(row["customers_excluded"]),
        },
        "holdout": {
            "window": row["holdout_window"],
            "customers": int(row["holdout_customers"]),
            "method": (
                "temporal holdout: features at as_of minus the horizon, outcomes in the "
                "window after it, so nothing in the features can see the outcome"
            ),
        },
        "backtest": {
            "mae": _money(row["backtest_mae"]),
            "rmse": _money(row["backtest_rmse"]),
            "spearman": None if row["backtest_spearman"] is None else float(row["backtest_spearman"]),
            "top_decile_capture": (
                None if row["backtest_capture"] is None else float(row["backtest_capture"])
            ),
            "bias_share": (
                None if row["backtest_bias_share"] is None else float(row["backtest_bias_share"])
            ),
            "baseline_model": row["baseline_model"],
            "baseline_mae": _money(row["baseline_mae"]),
        },
        "candidates": json.loads(evaluation) if isinstance(evaluation, str) else evaluation,
        "caveat": row["caveat"],
        "run_id": row["run_id"],
        "computed_at": _timestamp(row["computed_at"]),
    }


def customer(db: Db, customer_id: str, as_of: date | None = None) -> dict:
    """One customer's expected 90-day value and probability alive."""
    model = run(db, as_of)
    if not model.get("available"):
        return {"available": False, "customer_id": customer_id, "reason": model["reason"]}
    target = as_of or date.fromisoformat(model["as_of"])
    row = db.one(
        "SELECT expected_90d_value, p_alive FROM clv_customer WHERE as_of = "
        + db.placeholder
        + " AND customer_id = "
        + db.placeholder,
        [target, customer_id],
    )
    if row is None:
        return {
            "available": False,
            "customer_id": customer_id,
            "as_of": model["as_of"],
            "reason": (
                "this customer has no published CLV row at this as_of: either they had no "
                "usable tenure at the cutoff or they are not in the scored population. "
                "That is unknown, not zero."
            ),
            "model": model["model"],
            "model_version": model["model_version"],
        }
    return {
        "available": True,
        "customer_id": customer_id,
        "as_of": model["as_of"],
        "expected_90d_value": _money(row["expected_90d_value"]),
        "p_alive": float(row["p_alive"]),
        "unit": "GBP",
        "horizon_days": model["training_window"]["horizon_days"],
        "model": model["model"],
        "model_version": model["model_version"],
        "backtest": model["backtest"],
        "caveat": model["caveat"],
    }
