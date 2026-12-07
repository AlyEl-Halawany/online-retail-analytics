"""Run the revenue forecast at one ``as_of`` and publish it."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from cip.config import FEATURE_SET_VERSION, Paths, paths as default_paths
from cip.storage.store import Store, open_store

from ..common import lineage, readmodels
from . import candidates, compute

ASSUMPTIONS = (
    "Revenue is product sales net of credits on price-valid lines, by business month. Postage, "
    "fees and adjustments are excluded, as they are from every customer metric.",
    "Only complete months are fitted. A month the extract covers for nine days is reported and "
    "excluded, because scaling it to a month would be an assumption dressed as data.",
    "Seasonal naive is the reference: next December is last December until something beats it out "
    "of sample.",
    "Intervals are empirical, from the winning model's own backtest errors at that horizon, "
    "truncated at zero. They are not likelihood intervals and they do not claim to be.",
    "The horizon runs past the end of the data. Nothing in this artifact can be validated against "
    "a realised value, and the artifact says so rather than implying otherwise.",
)


def run(
    as_of: date,
    *,
    paths: Paths | None = None,
    store: Store | None = None,
    root: Path | None = None,
    feature_set_version: str = FEATURE_SET_VERSION,
) -> lineage.Artifact:
    paths = paths or default_paths()
    monthly = readmodels.monthly_revenue(paths, as_of)
    payload, table = compute.compute(monthly, as_of)

    baseline = payload["backtest"]["models"]["seasonal_naive"]
    winner = payload["backtest"]["models"][payload["backtest"]["winner"]]
    payload["feature_set_version"] = feature_set_version
    payload["backtest"]["rejected"] = candidates.rejected(
        payload["backtest"]["models"], payload["backtest"]["reference"], payload["backtest"]["winner"]
    )
    checks = [
        lineage.check(
            "partial_month_excluded",
            payload["series"]["complete_months"] == payload["series"]["months_total"] - len(
                payload["series"]["partial_months"]
            ),
            f"{payload['series']['complete_months']} complete, "
            f"{len(payload['series']['partial_months'])} partial",
        ),
        lineage.check(
            "reference_scored",
            baseline["origins"] > 0,
            f"seasonal naive scored on {baseline['origins']} origin-horizon pairs",
        ),
        lineage.check(
            "winner_is_scored",
            winner["origins"] > 0 and winner["mae"] <= baseline["mae"] + 1e-9,
            f"{payload['backtest']['winner']} MAE {winner['mae']} against reference {baseline['mae']}",
        ),
        lineage.check(
            "rejected_candidates_carried",
            len(payload["backtest"]["rejected"]) >= 2
            and any(entry["model"] == "sarimax" for entry in payload["backtest"]["rejected"]),
            f"{len(payload['backtest']['rejected'])} losing candidates published with their numbers, "
            "SARIMAX among them",
        ),
        lineage.check(
            "intervals_non_negative",
            all(
                row["low_80"] is None or row["low_80"] >= 0.0 for row in payload["forecast"]
            ),
            "every published lower bound is at or above zero",
        ),
        lineage.check(
            "forecast_is_after_the_data",
            all(row["h"] >= 1 for row in payload["forecast"]),
            f"{len(payload['forecast'])} horizons from the last complete month",
        ),
    ]
    lineage.require(checks, "forecast")

    ctx = lineage.RunContext(
        service="forecast",
        as_of=as_of,
        feature_set_version=feature_set_version,
        model_version=compute.MODEL_VERSION,
        root=root or (paths.root / "outputs"),
    )
    return lineage.write(
        ctx,
        payload=payload,
        assumptions=ASSUMPTIONS,
        checks=checks,
        inputs={
            "source": "fact_current via services.common.readmodels (monthly revenue)",
            "as_of": as_of.isoformat(),
            "feature_set_version": feature_set_version,
            "months": int(len(monthly)),
            "fingerprint": lineage.fingerprint(monthly, ["month", "net_revenue", "days_observed"]),
        },
        tables={"backtest": table},
    )
