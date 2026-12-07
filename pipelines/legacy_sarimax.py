"""Reproduce the old repository's SARIMAX numbers, so the correction is measured.

This is not part of any service. It exists to answer one question with a number
instead of a quotation: the old pipeline published a 95% interval for March 2012
that ran to minus GBP 248,017, and said seasonal naive beat its model on every
holdout month. Is that true of the series as this platform builds it?

It needs ``statsmodels``, which is in the research ``requirements.txt`` and not
in ``requirements-platform.txt``. It is deliberately not imported by anything a
service runs.

    python -m pipelines.legacy_sarimax --as-of 2011-12-09
"""

from __future__ import annotations

import argparse
import sys
import warnings
from datetime import date
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cip.config import paths as default_paths  # noqa: E402

ORDER = (1, 1, 1)
SEASONAL = (1, 0, 1, 12)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--as-of", default="2011-12-09")
    parser.add_argument(
        "--json-out",
        default=None,
        help="write the holdout comparison as JSON, for the forecast artifact",
    )
    args = parser.parse_args(argv)

    try:
        from statsmodels.tsa.statespace.sarimax import SARIMAX
    except ImportError:
        print("statsmodels is not installed; this reproduction needs the research requirements")
        return 2

    from services.common import readmodels

    as_of = date.fromisoformat(args.as_of)
    monthly = readmodels.monthly_revenue(default_paths(), as_of)
    complete = monthly[monthly["status"] == "complete"].reset_index(drop=True)
    partial = monthly[monthly["status"] == "partial"]

    print(f"complete months {len(complete)}  {complete['month'].iloc[0]} .. {complete['month'].iloc[-1]}")
    if len(partial):
        row = partial.iloc[0]
        print(
            f"partial month   {row['month']}  {int(row['days_observed'])} of {int(row['days_in_month'])} days"
            f"  GBP {row['net_revenue']:,.2f}"
        )

    warnings.filterwarnings("ignore")

    def fit_and_forecast(values, steps):
        model = SARIMAX(
            values,
            order=ORDER,
            seasonal_order=SEASONAL,
            enforce_stationarity=False,
            enforce_invertibility=False,
        ).fit(disp=False)
        forecast = model.get_forecast(steps=steps)
        mean = np.asarray(forecast.predicted_mean)
        interval = np.asarray(forecast.conf_int(alpha=0.05))
        return mean, interval

    # 1. The shipped specification: all 25 months including the nine-day one.
    shipped = monthly["net_revenue"].to_numpy(dtype="float64")
    mean, interval = fit_and_forecast(shipped, 3)
    print("\nwith the nine-day December (what the old pipeline shipped)")
    for index, (m, lo, hi) in enumerate(zip(mean, interval[:, 0], interval[:, 1]), start=1):
        print(f"  h={index}  point {m:>14,.2f}   95% [{lo:>14,.2f}, {hi:>14,.2f}]")

    # 2. The same specification on complete months only.
    mean2, interval2 = fit_and_forecast(complete["net_revenue"].to_numpy(dtype="float64"), 3)
    print("\ncomplete months only")
    for index, (m, lo, hi) in enumerate(zip(mean2, interval2[:, 0], interval2[:, 1]), start=1):
        print(f"  h={index}  point {m:>14,.2f}   95% [{lo:>14,.2f}, {hi:>14,.2f}]")

    # 3. Seasonal naive against the model on the last three complete months.
    values = complete["net_revenue"].to_numpy(dtype="float64")
    train, test = values[:-3], values[-3:]
    mean3, _ = fit_and_forecast(train, 3)
    naive = values[-15:-12]
    print("\nthree-month holdout (complete months only)")
    print(f"  {'month':<12} {'actual':>14} {'sarimax':>14} {'naive':>14} {'sarimax err':>12} {'naive err':>10}")
    holdout = []
    for offset in range(3):
        actual = test[offset]
        model_error = abs(mean3[offset] - actual) / actual
        naive_error = abs(naive[offset] - actual) / actual
        month = complete["month"].iloc[len(train) + offset]
        holdout.append(
            {
                "month": str(month),
                "h": offset + 1,
                "actual": float(actual),
                "point": float(mean3[offset]),
                "ape": float(model_error),
                "naive_point": float(naive[offset]),
                "naive_ape": float(naive_error),
            }
        )
        print(
            f"  {str(month):<12} {actual:>14,.2f} {mean3[offset]:>14,.2f} {naive[offset]:>14,.2f}"
            f" {model_error:>11.1%} {naive_error:>9.1%}"
        )

    if args.json_out:
        import json

        record = {
            "model": "sarimax",
            "specification": "SARIMAX(1,1,1)(1,0,1,12), no constant",
            "as_of": str(as_of),
            "design": (
                "one origin, three horizons: the last three complete months held out of the fit. "
                "Not a rolling-origin backtest, so it is not scored pair-for-pair with the "
                "rolling-origin table; the same series and the same held-out months."
            ),
            "training_months": int(len(train)),
            "holdout": holdout,
            "shipped_spec_95pct": [
                {
                    "h": index,
                    "point": float(m),
                    "low": float(lo),
                    "high": float(hi),
                    "training_months": int(len(shipped)),
                }
                for index, (m, lo, hi) in enumerate(zip(mean, interval[:, 0], interval[:, 1]), start=1)
            ],
            "complete_months_95pct": [
                {
                    "h": index,
                    "point": float(m),
                    "low": float(lo),
                    "high": float(hi),
                    "training_months": int(len(values)),
                }
                for index, (m, lo, hi) in enumerate(zip(mean2, interval2[:, 0], interval2[:, 1]), start=1)
            ],
            "generated_by": f"python -m pipelines.legacy_sarimax --as-of {as_of}",
        }
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(record, indent=2) + "\n")
        print(f"\nwrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
