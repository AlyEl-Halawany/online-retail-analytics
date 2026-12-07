"""Candidates that lost, carried into the artifact with their numbers.

A forecast that publishes only the winner cannot be argued with. The director
reading it is entitled to know what else was tried, what each one scored, and
why it was not chosen - in the artifact itself, next to the number, not in a
document nobody opens.

Two of the candidates are scored by ``compute.backtest`` in-process. The third,
SARIMAX, needs ``statsmodels``, which is a research dependency and is not on the
platform path; its numbers are produced once by ``pipelines/legacy_sarimax.py``
and committed as ``models/sarimax_holdout.json``. The service reads that file
and publishes it with the rest, labelled with the design that produced it.
"""

from __future__ import annotations

import json
from pathlib import Path

#: Where the SARIMAX holdout record lives. Committed, so the artifact is
#: reproducible without statsmodels installed.
SARIMAX_RECORD = Path(__file__).resolve().parents[2] / "models" / "sarimax_holdout.json"


def _why(name: str, mae: float, reference_mae: float) -> str:
    if mae > reference_mae:
        excess = (mae - reference_mae) / reference_mae
        return (
            f"rejected: backtest MAE {mae:,.2f} against seasonal naive's {reference_mae:,.2f}, "
            f"{excess:.1%} worse on the same origins"
        )
    return f"rejected: tied or beaten on MAE ({mae:,.2f} vs {reference_mae:,.2f}) but not chosen"


def rejected(models: dict, reference: str, winner: str) -> list[dict]:
    """Every candidate that is not the published model, with its own numbers."""
    reference_mae = models[reference]["mae"]
    out = []
    for name, summary in models.items():
        if name == winner:
            continue
        out.append(
            {
                "model": name,
                "specification": SPECIFICATIONS.get(name, ""),
                "design": "rolling origin, expanding window, horizons 1-3",
                "mae": summary["mae"],
                "mape": summary["mape"],
                "bias": summary["bias"],
                "origins": summary["origins"],
                "by_horizon": summary["by_horizon"],
                "verdict": _why(name, summary["mae"], reference_mae),
            }
        )
    sarimax = sarimax_candidate()
    if sarimax is not None:
        out.append(sarimax)
    return out


SPECIFICATIONS = {
    "seasonal_naive": "next month is the same month last year",
    "seasonal_naive_drift": "same month last year, plus the mean month-over-month change",
    "trend_seasonal": "12-month centred moving-average trend, log-linear extrapolation, "
    "multiplicative month index",
}


def sarimax_candidate(path: Path | None = None) -> dict | None:
    """The SARIMAX numbers, or ``None`` when the record has not been generated."""
    record_path = path or SARIMAX_RECORD
    if not record_path.exists():
        return None
    record = json.loads(record_path.read_text())
    holdout = record["holdout"]
    by_horizon = {
        str(row["h"]): {"mape": round(row["ape"] * 100, 2), "mae": round(abs(row["point"] - row["actual"]), 2)}
        for row in holdout
    }
    mape = sum(row["ape"] for row in holdout) / len(holdout) * 100
    naive_mape = sum(row["naive_ape"] for row in holdout) / len(holdout) * 100
    return {
        "model": "sarimax",
        "specification": record["specification"],
        "design": record["design"],
        "mae": round(sum(abs(row["point"] - row["actual"]) for row in holdout) / len(holdout), 2),
        "mape": round(mape, 2),
        "naive_mape_same_months": round(naive_mape, 2),
        "by_horizon": by_horizon,
        "holdout": holdout,
        "training_months": record["training_months"],
        "verdict": (
            f"rejected: {mape:.1f}% mean absolute error on the three held-out months against "
            f"seasonal naive's {naive_mape:.1f}% on the same months"
        ),
    }
