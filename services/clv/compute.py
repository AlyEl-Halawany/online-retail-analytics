"""CLV: BG/NBD for frequency, Gamma-Gamma for value, evaluated on a holdout.

The defect being fixed
----------------------
The old model was a RandomForestRegressor over nine features whose target was
the next 90 days of spend, validated on a *random* fifth of the same window the
features came from. It reported R-squared 0.026, lost to a one-line trailing-spend
rule on MAE (GBP 595 against 584), saturated into a step function that gave the
two largest customers the identical prediction, and projected 90 days past the
end of the data where nothing could check it.

What this does instead
----------------------
* Features at ``T0 = as_of - horizon``, outcomes in ``(T0, as_of]``. A temporal
  holdout: nothing in the features can see the outcome window.
* Two probabilistic components, each fitted by maximum likelihood, each with a
  closed-form prediction and a stated assumption.
* Three points of comparison on the same customers: the model, a trailing-90-day
  heuristic, and a seasonal naive (the same window one year earlier).
* The winner is reported, whoever it is. If a baseline wins, that is the result.

Everything is read from the feature snapshot at three ``as_of`` dates - the
evaluation date, one horizon earlier, and one year earlier - so the whole
analysis is a pure function of the fact layer at those dates.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from models import bgnbd, gamma_gamma

from ..common.lineage import num

MODEL_VERSION = "clv-bgnbd-gg-v1"

#: 90 days, the horizon the old model claimed and the one the product asks about.
HORIZON_DAYS = 90


def _is_date(value) -> bool:
    return value is not None and not (isinstance(value, float) and value != value) and value == value


def _spearman(a: np.ndarray, b: np.ndarray) -> float | None:
    """Rank correlation without scipy.stats, on ranks with ties averaged."""
    a = pd.Series(a).rank(method="average").to_numpy()
    b = pd.Series(b).rank(method="average").to_numpy()
    if a.std() == 0 or b.std() == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def _metrics(prediction: np.ndarray, actual: np.ndarray) -> dict:
    prediction = np.asarray(prediction, dtype="float64")
    actual = np.asarray(actual, dtype="float64")
    error = prediction - actual
    return {
        "customers": int(len(actual)),
        "mae": num(np.mean(np.abs(error)), 2),
        "rmse": num(np.sqrt(np.mean(error**2)), 2),
        "spearman": num(_spearman(prediction, actual)),
        "predicted_total": num(prediction.sum(), 2),
        "actual_total": num(actual.sum(), 2),
        "bias_total": num(prediction.sum() - actual.sum(), 2),
        "bias_share": num(
            (prediction.sum() - actual.sum()) / actual.sum() if actual.sum() else None
        ),
        "top_decile_capture": num(_capture(prediction, actual)),
    }


def _capture(prediction: np.ndarray, actual: np.ndarray, share: float = 0.1) -> float | None:
    """Share of realised spend that lands in the model's top decile."""
    if len(prediction) < 10 or actual.sum() == 0:
        return None
    order = np.argsort(-prediction, kind="mergesort")
    k = max(1, int(round(len(prediction) * share)))
    return float(actual[order[:k]].sum() / actual.sum())


def build_inputs(
    train: pd.DataFrame,
    final: pd.DataFrame,
    earlier: pd.DataFrame,
    horizon: int,
    train_date: date,
) -> pd.DataFrame:
    """One row per customer in the training snapshot, with what happened next."""
    base = train[
        [
            "customer_key",
            "first_order_date",
            "last_order_date",
            "frequency_orders",
            "monetary_net",
            "revenue_last_90d",
        ]
    ].copy()
    base = base.rename(columns={"revenue_last_90d": "trailing_90d"})

    outcome = final[["customer_key", "frequency_orders", "monetary_net"]].rename(
        columns={"frequency_orders": "final_orders", "monetary_net": "final_monetary"}
    )
    frame = base.merge(outcome, on="customer_key", how="left")
    frame["final_orders"] = frame["final_orders"].fillna(0)
    frame["final_monetary"] = frame["final_monetary"].fillna(0.0)

    frame["actual_orders"] = (frame["final_orders"] - frame["frequency_orders"]).clip(lower=0)
    frame["actual_spend"] = (frame["final_monetary"] - frame["monetary_net"]).clip(lower=0)

    year_ago = earlier[["customer_key", "revenue_last_90d"]].rename(
        columns={"revenue_last_90d": "seasonal_naive"}
    )
    frame = frame.merge(year_ago, on="customer_key", how="left")
    frame["seasonal_naive"] = frame["seasonal_naive"].fillna(0.0)

    return features_at(frame, train_date)


def features_at(frame: pd.DataFrame, at: date) -> pd.DataFrame:
    """The BG/NBD inputs, from one snapshot at one date.

    ``x``, ``t_x``, ``T`` and ``mbar`` are a pure function of the snapshot and
    the cutoff date, which is why the holdout evaluation and the serving pass
    share this function instead of each having its own version of the arithmetic.
    """
    frame = frame.copy()
    frame["x"] = (frame["frequency_orders"] - 1).clip(lower=0).astype("float64")
    # A customer with no sale has no first purchase (credits and adjustments
    # only). They keep a null tenure and drop out below rather than being dated.
    frame["tenure_days"] = [
        (at - first).days if _is_date(first) else None for first in frame["first_order_date"]
    ]
    frame["t_x"] = [
        (last - first).days if _is_date(first) and _is_date(last) else None
        for first, last in zip(frame["first_order_date"], frame["last_order_date"])
    ]
    frame["T"] = pd.to_numeric(frame["tenure_days"], errors="coerce").astype("float64")
    frame["mbar"] = np.where(
        frame["frequency_orders"] > 0,
        frame["monetary_net"] / frame["frequency_orders"].replace(0, np.nan),
        0.0,
    )
    return frame


def compute(
    train: pd.DataFrame,
    final: pd.DataFrame,
    earlier: pd.DataFrame,
    as_of: date,
    horizon: int = HORIZON_DAYS,
) -> tuple[dict, pd.DataFrame]:
    train_date = as_of - timedelta(days=horizon)
    frame = build_inputs(train, final, earlier, horizon, train_date)
    usable = frame[(frame["T"] > 0) & frame["t_x"].notna()].copy()
    excluded = int(len(frame) - len(usable))

    frequency_fit = bgnbd.fit(usable["x"], usable["t_x"], usable["T"])
    repeat = usable[(usable["x"] >= 1) & (usable["mbar"] > 0)]
    value_fit = gamma_gamma.fit(repeat["x"], repeat["mbar"])

    usable["p_alive"] = bgnbd.probability_alive(frequency_fit, usable["x"], usable["t_x"], usable["T"])
    usable["expected_purchases"] = bgnbd.expected_purchases(
        frequency_fit, usable["x"], usable["t_x"], usable["T"], horizon
    )
    usable["expected_value"] = gamma_gamma.expected_value(value_fit, usable["x"], usable["mbar"])
    usable["clv_90d"] = usable["expected_purchases"] * usable["expected_value"]

    actual_spend = usable["actual_spend"].to_numpy(dtype="float64")
    evaluation = {
        "bgnbd_gamma_gamma": _metrics(usable["clv_90d"].to_numpy(dtype="float64"), actual_spend),
        "trailing_90d": _metrics(usable["trailing_90d"].to_numpy(dtype="float64"), actual_spend),
        "seasonal_naive": _metrics(usable["seasonal_naive"].to_numpy(dtype="float64"), actual_spend),
        "zero": _metrics(np.zeros_like(actual_spend), actual_spend),
    }
    winner = min(
        ("bgnbd_gamma_gamma", "trailing_90d", "seasonal_naive"),
        key=lambda name: evaluation[name]["mae"],
    )

    payload = {
        "as_of": str(as_of),
        "holdout": {
            "window": f"({as_of - timedelta(days=horizon)}, {as_of}]",
            "features_at": str(as_of - timedelta(days=horizon)),
            "horizon_days": horizon,
            "customers": int(len(usable)),
            "excluded_no_tenure": excluded,
            "actual_spend_total": num(actual_spend.sum(), 2),
            "customers_repurchasing": int((usable["actual_orders"] > 0).sum()),
            "repurchase_rate": num((usable["actual_orders"] > 0).mean()),
        },
        "frequency_model": {
            **{k: num(v, 8) if isinstance(v, float) else v for k, v in frequency_fit.as_dict().items()},
            "assumptions": [
                "transactions arrive as a Poisson process at a rate that is constant per customer",
                "the rate is Gamma-distributed across customers",
                "after each purchase a customer drops out with a constant probability, Beta-distributed",
                "the observation window starts at the customer's first purchase and ends at the cutoff",
            ],
        },
        "value_model": {
            **{k: num(v, 8) if isinstance(v, float) else v for k, v in value_fit.as_dict().items()},
            "assumptions": [
                "transaction values are Gamma-distributed around a per-customer mean",
                "the per-customer mean is Gamma-distributed across customers",
                "value is independent of the purchase rate",
                "a customer with one transaction carries no individual signal and gets the population prior",
            ],
        },
        "evaluation": evaluation,
        "winner": winner,
        "calibration": _calibration(usable),
        "assumption_checks": _assumption_checks(usable, value_fit),
        "notes": {
            "horizon": (
                "The point estimate is an expectation over 90 days, not a promise: it carries the "
                "model's uncertainty in the parameters and none of the uncertainty in the world."
            ),
            "baselines": (
                "trailing_90d is spend in the 90 days before the cutoff; seasonal_naive is spend in "
                "the same 90-day window one year earlier, which is the only baseline that sees Q4."
            ),
        },
    }

    table = usable[
        [
            "customer_key",
            "frequency_orders",
            "monetary_net",
            "x",
            "t_x",
            "T",
            "mbar",
            "p_alive",
            "expected_purchases",
            "expected_value",
            "clv_90d",
            "trailing_90d",
            "seasonal_naive",
            "actual_orders",
            "actual_spend",
        ]
    ].copy()
    for column in ("p_alive", "expected_purchases", "expected_value", "clv_90d"):
        table[column] = table[column].map(lambda v: num(v))
    table = table.sort_values(["clv_90d", "customer_key"], ascending=[False, True])
    return payload, table.reset_index(drop=True)


def _calibration(frame: pd.DataFrame, buckets: int = 10) -> list[dict]:
    """Predicted P(alive) against the share who actually came back.

    The one check that tells a reader whether the frequency model is describing
    this population: a well-calibrated decile should have roughly as many
    returning customers as it predicted.
    """
    ranked = frame.sort_values("p_alive", kind="mergesort").reset_index(drop=True)
    ranked["bucket"] = np.minimum((ranked.index * buckets) // max(len(ranked), 1), buckets - 1)
    out = []
    for bucket, group in ranked.groupby("bucket", observed=True):
        out.append(
            {
                "decile": int(bucket) + 1,
                "customers": int(len(group)),
                "predicted_alive": num(group["p_alive"].mean()),
                "actual_repurchase_rate": num((group["actual_orders"] > 0).mean()),
                "predicted_spend": num(group["clv_90d"].sum(), 2),
                "actual_spend": num(group["actual_spend"].sum(), 2),
            }
        )
    return out


def _assumption_checks(frame: pd.DataFrame, value_fit: gamma_gamma.GammaGammaFit) -> dict:
    """Which of the model's assumptions this dataset visibly breaks."""
    repeat = frame[frame["x"] >= 1]
    correlation = _spearman(repeat["x"].to_numpy(dtype="float64"), repeat["mbar"].to_numpy(dtype="float64"))
    same_day = int((repeat["t_x"] <= 0).sum())
    return {
        "value_independent_of_frequency": {
            "measured_spearman_x_vs_mean_value": num(correlation),
            "verdict": (
                "violated: repeat frequency and average order value move together, and Gamma-Gamma "
                "multiplies them as if they were independent"
                if correlation is not None and abs(correlation) > 0.1
                else "not visibly violated on this data"
            ),
        },
        "single_day_repeat_buyers": {
            "customers": same_day,
            "note": "a customer whose invoices all fall on one day has t_x = 0 and is unusable by the "
            "frequency model; they stay in the population through the prior, and they are counted here",
        },
        "stationarity": {
            "verdict": (
                "violated by construction: this retailer's revenue is concentrated in October and "
                "November, and the model has no seasonal term, so a Q4 holdout is the hardest case "
                "it will meet"
            ),
        },
        "independence_of_transactions": {
            "verdict": (
                "partly violated: invoices are baskets, not independent visits, and a wholesale "
                "customer placing one large order is not the same process as a retail customer "
                "placing twenty small ones"
            ),
        },
    }
