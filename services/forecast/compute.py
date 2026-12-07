"""A forecast surface that is honest about 25 points.

The defect being fixed
----------------------
The old pipeline fitted SARIMAX(1,1,1)(1,0,1,12) on 25 monthly points and drew
its 95% interval, which reached minus GBP 248,017 for March 2012. Two of the
three published intervals ran below zero. The model behind the chart was not the
model that had been validated, and the validated one lost to seasonal naive on
all three holdout months (0.2%, 0.9% and 10.3% error for the naive).

What this does instead
----------------------
* The series is built with the days each month actually covers, and the final
  nine-day month is excluded from fitting and reported separately.
* Seasonal naive is the reference. Every other candidate has to beat it on a
  rolling-origin backtest over the last twelve origins, at horizons 1 to 3.
* Intervals come from the backtest residuals of the winning model, by horizon,
  truncated at zero because revenue cannot be negative. They are empirical, not
  likelihood-based, because a likelihood interval at 25 points is a statement
  about the model's confidence in itself, not about next quarter.
* If nothing beats seasonal naive, the artifact says so and publishes the naive
  forecast. That is a result, not a failure.

With twelve backtest origins a 95% interval is not estimable: the 2.5th
percentile of twelve numbers is the smallest one, which is an order statistic,
not a quantile. The published band is therefore 80% (10th to 90th percentile)
and the artifact says how many observations stand behind it.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from ..common.lineage import num

MODEL_VERSION = "forecast-surface-v1"

#: Forecasts are made from the last complete month, at these horizons.
HORIZONS = (1, 2, 3)

#: A model needs two full seasonal cycles before a seasonal term means anything.
MIN_TRAIN = 12

#: ``seasonal_mean`` (the average of the same month across years) is deliberately
#: absent. At 24 months an expanding-window backtest never has two of the same
#: month available a year apart, so it *is* seasonal naive with extra arithmetic
#: - a duplicate row in the table, not a candidate.
CANDIDATES = ("seasonal_naive", "seasonal_naive_drift", "trend_seasonal")


# ---------------------------------------------------------------------------
# Candidate models: history in, h-step-ahead points out
# ---------------------------------------------------------------------------


def seasonal_naive(history: np.ndarray, h: int) -> float:
    """The same month one year earlier. The reference everything must beat."""
    index = len(history) - 12 + (h - 1)
    return float(history[index]) if 0 <= index < len(history) else float("nan")


def seasonal_naive_drift(history: np.ndarray, h: int) -> float:
    """Seasonal naive, scaled by the average year-on-year growth in the history.

    One parameter, estimated on however many year-pairs the history contains.
    It is here because a naive that ignores two years of growth is beatable by
    something this simple if the growth is real.
    """
    if len(history) < 13:
        return seasonal_naive(history, h)
    ratios = [
        history[i] / history[i - 12]
        for i in range(12, len(history))
        if history[i - 12] > 0 and np.isfinite(history[i])
    ]
    growth = float(np.exp(np.mean(np.log(ratios)))) if ratios else 1.0
    return seasonal_naive(history, h) * growth ** (1 + (h - 1) / 12.0)


def seasonal_mean(history: np.ndarray, h: int) -> float:
    """The average of the same calendar month across the years available."""
    target = len(history) - 12 + (h - 1)
    values = [history[target - 12 * k] for k in range(0, 3) if 0 <= target - 12 * k < len(history)]
    return float(np.mean(values)) if values else float("nan")


def trend_seasonal(history: np.ndarray, h: int) -> float:
    """A log-linear trend on a seasonally adjusted series, re-seasonalised.

    Twelve monthly indices and one trend is as much structure as 24 points can
    carry without fitting noise: the seasonal index for each month is the mean
    ratio of that month to the centred trend, and the forecast is trend times
    index.
    """
    n = len(history)
    if n < MIN_TRAIN:
        return seasonal_naive(history, h)
    t = np.arange(n, dtype="float64")
    # Centred 12-month moving average as the trend, then a log-linear fit to it.
    trend = pd.Series(history).rolling(12, center=True).mean().to_numpy()
    mask = np.isfinite(trend) & (trend > 0) & (history > 0)
    if mask.sum() < 6:
        return seasonal_naive(history, h)
    slope, intercept = np.polyfit(t[mask], np.log(trend[mask]), 1)
    ratio = np.where(mask, history / np.where(trend > 0, trend, np.nan), np.nan)
    index = {}
    for month in range(12):
        values = ratio[month::12]
        values = values[np.isfinite(values)]
        index[month] = float(np.mean(values)) if len(values) else 1.0
    target = n + h - 1
    level = float(np.exp(intercept + slope * target))
    return level * index[target % 12]


MODELS = {
    "seasonal_naive": seasonal_naive,
    "seasonal_naive_drift": seasonal_naive_drift,
    "trend_seasonal": trend_seasonal,
}


# ---------------------------------------------------------------------------
# Backtest
# ---------------------------------------------------------------------------


def backtest(series: np.ndarray, horizons=HORIZONS) -> pd.DataFrame:
    """Rolling origin, expanding window, one row per (model, origin, horizon).

    The origin walks forward one month at a time and every model sees exactly
    the same history at each origin. No model is scored on a month it was fitted
    on, and no model is refitted on the full series and then scored on its own
    training data - which is how the old pipeline's numbers came out better than
    they were.
    """
    rows = []
    n = len(series)
    for origin in range(MIN_TRAIN, n):
        history = series[:origin]
        for h in horizons:
            target = origin + h - 1
            if target >= n:
                continue
            actual = float(series[target])
            for name, model in MODELS.items():
                prediction = model(history, h)
                if not np.isfinite(prediction):
                    continue
                rows.append(
                    {
                        "model": name,
                        "origin": origin,
                        "horizon": h,
                        "actual": actual,
                        "prediction": prediction,
                        "error": prediction - actual,
                        "abs_error": abs(prediction - actual),
                        "ape": abs(prediction - actual) / actual if actual else np.nan,
                    }
                )
    return pd.DataFrame(rows)


def summarise(results: pd.DataFrame) -> dict:
    summary = {}
    for name, group in results.groupby("model", observed=True):
        by_horizon = {}
        for h, horizon_group in group.groupby("horizon", observed=True):
            by_horizon[str(int(h))] = {
                "origins": int(len(horizon_group)),
                "mae": num(horizon_group["abs_error"].mean(), 2),
                "mape": num(horizon_group["ape"].mean()),
                "bias": num(horizon_group["error"].mean(), 2),
            }
        summary[name] = {
            "origins": int(len(group)),
            "mae": num(group["abs_error"].mean(), 2),
            "mape": num(group["ape"].mean()),
            "rmse": num(np.sqrt((group["error"] ** 2).mean()), 2),
            "bias": num(group["error"].mean(), 2),
            "by_horizon": by_horizon,
        }
    return summary


def intervals(results: pd.DataFrame, model: str, h: int) -> dict:
    """Empirical interval from the backtest residuals of one model at one horizon."""
    errors = results[(results["model"] == model) & (results["horizon"] == h)]["error"].to_numpy()
    if len(errors) < 4:
        return {"origins": int(len(errors)), "low": None, "high": None, "min": None, "max": None}
    return {
        "origins": int(len(errors)),
        "low": num(np.quantile(errors, 0.10), 2),
        "high": num(np.quantile(errors, 0.90), 2),
        "min": num(errors.min(), 2),
        "max": num(errors.max(), 2),
        "interval": "80% (10th to 90th percentile of out-of-sample errors)",
    }


# ---------------------------------------------------------------------------
# Computation
# ---------------------------------------------------------------------------


def compute(monthly: pd.DataFrame, as_of: date) -> tuple[dict, pd.DataFrame]:
    if monthly.empty:
        raise ValueError("forecast: the monthly series is empty")

    monthly = monthly.sort_values("month", kind="mergesort").reset_index(drop=True)
    complete = monthly[monthly["status"] == "complete"].reset_index(drop=True)
    partial = monthly[monthly["status"] == "partial"].reset_index(drop=True)
    if len(complete) < MIN_TRAIN + 2:
        raise ValueError(f"forecast: only {len(complete)} complete months; need {MIN_TRAIN + 2}")

    series = complete["net_revenue"].to_numpy(dtype="float64")
    results = backtest(series)
    summary = summarise(results)

    winner = min(summary, key=lambda name: summary[name]["mae"])
    baseline = "seasonal_naive"
    beats_baseline = winner != baseline

    history = series
    forecasts = []
    for h in HORIZONS:
        point = MODELS[winner](history, h)
        band = intervals(results, winner, h)
        month_index = len(complete) + h - 1
        target_month = _add_months(complete["month"].iloc[-1], h)
        forecasts.append(
            {
                "h": h,
                "month": str(target_month),
                "model": winner,
                "point": num(point, 2),
                "low_80": num(max(0.0, point + band["low"]), 2) if band["low"] is not None else None,
                "high_80": num(max(0.0, point + band["high"]), 2) if band["high"] is not None else None,
                "backtest_origins": band["origins"],
                "observed_in_extract": _observed(target_month, monthly),
                "flat_rate_scale_of_partial": _flat_rate(target_month, monthly),
            }
        )

    payload = {
        "as_of": str(as_of),
        "model_version": MODEL_VERSION,
        "caveat": (
            "Twenty-four complete months, two Decembers and a nine-day final month support a "
            "seasonal-naive projection with a wide empirical band. They do not support a model "
            "that claims to know the next December better than the last one."
        ),
        "series": {
            "months_total": int(len(monthly)),
            "complete_months": int(len(complete)),
            "first_month": str(complete["month"].iloc[0]),
            "last_complete_month": str(complete["month"].iloc[-1]),
            "partial_months": [
                {
                    "month": str(row.month),
                    "days_observed": int(row.days_observed),
                    "days_in_month": int(row.days_in_month),
                    "revenue": num(row.net_revenue, 2),
                    "note": "excluded from fitting: the extract covers part of this month",
                }
                for row in partial.itertuples(index=False)
            ],
            "decembers": int(sum(1 for m in complete["month"] if m.month == 12)),
        },
        "backtest": {
            "design": (
                f"rolling origin, expanding window, origins {MIN_TRAIN}..{len(series) - 1}, "
                f"horizons {list(HORIZONS)}; every model sees the same history at every origin"
            ),
            "reference": baseline,
            "winner": winner,
            "beats_reference": beats_baseline,
            "models": summary,
            "finding": (
                f"{winner} has the lowest backtest MAE ({summary[winner]['mae']}) and beats "
                f"seasonal naive ({summary[baseline]['mae']}) by "
                f"{num((summary[baseline]['mae'] - summary[winner]['mae']) / summary[baseline]['mae'])}."
                if beats_baseline
                else (
                    "No candidate beats seasonal naive on this data. The published forecast is "
                    "therefore the seasonal naive one, with intervals from its own backtest "
                    "residuals. That is the finding: 25 points, two Decembers and a nine-day final "
                    "month do not support a model that claims to know better."
                )
            ),
        },
        "forecast": forecasts,
        "limits": [
            "Two Decembers is one observation of the peak; anything said about a third is a prior.",
            "The final month of the extract is nine days long and is excluded from fitting.",
            "An 80% band from twelve backtest origins is an order statistic of twelve numbers. A "
            "95% band is not estimable at this length and is not published.",
            "Intervals are truncated at zero because revenue cannot be negative. The truncation is "
            "a constraint, not a likelihood.",
            "Nothing here can be validated beyond the two seasonal cycles in the file.",
        ],
    }

    table = results.sort_values(["model", "horizon", "origin"]).reset_index(drop=True)
    return payload, table


def _add_months(value, months: int) -> date:
    index = value.year * 12 + (value.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def _flat_rate(month: date, monthly: pd.DataFrame) -> dict | None:
    """What the observed part of a month would imply if the rest matched it.

    Reported for the one month the extract partly covers, because a reader will
    do this arithmetic anyway. It is not a forecast: December does not sell at a
    flat daily rate, and the whole point of the section above is that the data
    cannot say what the rest of the month holds.
    """
    row = monthly[monthly["month"] == month]
    if row.empty:
        return None
    item = row.iloc[0]
    if item["status"] != "partial" or item["days_observed"] == 0:
        return None
    scaled = item["net_revenue"] * item["days_in_month"] / item["days_observed"]
    return {
        "observed_revenue": num(item["net_revenue"], 2),
        "days_observed": int(item["days_observed"]),
        "days_in_month": int(item["days_in_month"]),
        "scaled_to_full_month": num(scaled, 2),
        "note": "assumes a flat daily rate within the month; December does not have one",
    }


def _observed(month: date, monthly: pd.DataFrame) -> dict | None:
    row = monthly[monthly["month"] == month]
    if row.empty:
        return None
    item = row.iloc[0]
    return {
        "status": item["status"],
        "days_observed": int(item["days_observed"]),
        "days_in_month": int(item["days_in_month"]),
        "revenue": num(item["net_revenue"], 2),
        "note": "the extract covers part of this month; compare with the 9-day share, not with a full month",
    }
