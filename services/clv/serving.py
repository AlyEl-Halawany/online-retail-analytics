"""Score every customer's next 90 days at one ``as_of``.

The artifact under ``outputs/clv/`` answers "how good is this model", on a
temporal holdout: features at as_of minus 90 days, outcomes in the window after
it. This module answers a different question - "what is this customer worth in
the next 90 days, today" - by fitting the same two models on the snapshot at
``as_of`` and predicting forward from it.

Both share ``compute.features_at``, so the inputs are the same arithmetic; what
differs is only which date the features are cut at and whether an outcome is
available. That is deliberate: a serving path that computed its own features
would drift from the one the backtest scored.

The fit is the same BG/NBD plus Gamma-Gamma the holdout evaluated. Nothing here
adds a model the artifact has not measured.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from models import bgnbd, gamma_gamma

from . import compute


def score(snapshot: pd.DataFrame, as_of: date, horizon: int = compute.HORIZON_DAYS) -> dict:
    """Fit on everything up to ``as_of`` and predict each customer's next window.

    Returns the per-customer frame, the two fits, and the count of customers the
    frequency model cannot use. Those customers are excluded and counted, never
    given a zero: a zero would read as "worth nothing", which is a different
    claim from "not estimable".
    """
    if snapshot.empty:
        raise ValueError("clv serving: the snapshot is empty")
    frame = compute.features_at(snapshot, as_of)
    usable = frame[(frame["T"] > 0) & frame["t_x"].notna()].copy()
    excluded = int(len(frame) - len(usable))
    if usable.empty:
        raise ValueError("clv serving: no customer has a usable tenure at this as_of")

    frequency_fit = bgnbd.fit(usable["x"], usable["t_x"], usable["T"])
    repeat = usable[(usable["x"] >= 1) & (usable["mbar"] > 0)]
    value_fit = gamma_gamma.fit(repeat["x"], repeat["mbar"])

    usable["p_alive"] = bgnbd.probability_alive(
        frequency_fit, usable["x"], usable["t_x"], usable["T"]
    )
    usable["expected_purchases"] = bgnbd.expected_purchases(
        frequency_fit, usable["x"], usable["t_x"], usable["T"], horizon
    )
    usable["expected_value"] = gamma_gamma.expected_value(value_fit, usable["x"], usable["mbar"])
    usable["clv_90d"] = usable["expected_purchases"] * usable["expected_value"]
    # A probability and a mean are both non-negative by construction; clamp so a
    # numerical edge cannot publish a negative value or a probability above one.
    usable["p_alive"] = usable["p_alive"].clip(0.0, 1.0)
    usable["clv_90d"] = usable["clv_90d"].clip(lower=0.0)

    return {
        "frame": usable,
        "frequency_fit": frequency_fit.as_dict(),
        "value_fit": value_fit.as_dict(),
        "customers_scored": int(len(usable)),
        "customers_excluded": excluded,
        "features_at": as_of.isoformat(),
        "horizon_days": int(horizon),
        "window": f"({as_of.isoformat()}, {(as_of + timedelta(days=horizon)).isoformat()}]",
    }


def rows(scored: dict) -> list[dict]:
    """The per-customer rows, ready for ``clv_customer``."""
    frame = scored["frame"]
    return [
        {
            "customer_key": str(row.customer_key),
            "expected_90d_value": float(row.clv_90d),
            "p_alive": float(row.p_alive),
        }
        for row in frame.itertuples(index=False)
        if np.isfinite(row.clv_90d) and np.isfinite(row.p_alive)
    ]
