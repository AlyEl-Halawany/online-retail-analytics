"""Run the CLV analysis at one ``as_of`` and publish it."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from cip.config import FEATURE_SET_VERSION, Paths, paths as default_paths
from cip.storage.store import Store, open_store

from ..common import lineage, snapshots
from . import compute

ASSUMPTIONS = (
    "Features come from the feature snapshot at as_of minus the horizon; outcomes come from the "
    "snapshot at as_of. The two windows do not overlap, which is the whole point of a temporal "
    "holdout.",
    "A transaction is an invoice. The extract has no basket line that means anything at customer "
    "level that an invoice does not.",
    "Spend is net of credits, so a return reduces the customer's value in the window it is "
    "recorded, not the window of the sale it reverses.",
    "The model's expectation is a mean over 90 days. It is not a promise about any one customer, "
    "and it carries no uncertainty in the world outside the model.",
    "Customers with no usable tenure (first purchase on or after the cutoff) are excluded and "
    "counted, not given a zero.",
)


def run(
    as_of: date,
    *,
    paths: Paths | None = None,
    store: Store | None = None,
    root: Path | None = None,
    feature_set_version: str = FEATURE_SET_VERSION,
    horizon: int = compute.HORIZON_DAYS,
) -> lineage.Artifact:
    paths = paths or default_paths()
    owned = store is None
    store = store or open_store(paths)
    try:
        train_as_of = as_of - timedelta(days=horizon)
        year_ago = as_of - timedelta(days=365)
        built = {
            str(d): snapshots.ensure(paths, store, d, feature_set_version)
            for d in (as_of, train_as_of, year_ago)
        }
        final = snapshots.load(store, as_of, feature_set_version)
        train = snapshots.load(store, train_as_of, feature_set_version)
        earlier = snapshots.load(store, year_ago, feature_set_version)
        if train.empty or final.empty:
            raise ValueError("clv: a snapshot is empty; check the as_of dates")

        payload, table = compute.compute(train, final, earlier, as_of, horizon)
        payload["inputs"] = {
            "snapshots_built": built,
            "train_customers": int(len(train)),
            "final_customers": int(len(final)),
        }

        evaluation = payload["evaluation"]
        model = evaluation["bgnbd_gamma_gamma"]
        best_baseline = min(
            ("trailing_90d", "seasonal_naive"), key=lambda name: evaluation[name]["mae"]
        )
        payload["verdict"] = {
            "winner": payload["winner"],
            "model_beats_best_baseline": payload["winner"] == "bgnbd_gamma_gamma",
            "best_baseline": best_baseline,
            "model_mae": model["mae"],
            "best_baseline_mae": evaluation[best_baseline]["mae"],
            "statement": (
                "The probabilistic model has the lowest mean absolute error on the holdout."
                if payload["winner"] == "bgnbd_gamma_gamma"
                else (
                    f"{best_baseline} beats the model on mean absolute error "
                    f"({evaluation[best_baseline]['mae']} against {model['mae']}). "
                    "The model is published as the ranking and P(alive) source, not as the "
                    "best point estimate."
                )
            ),
        }

        checks = [
            lineage.check(
                "temporal_holdout",
                train_as_of < as_of,
                f"features at {train_as_of}, outcomes in ({train_as_of}, {as_of}]",
            ),
            lineage.check(
                "fits_converged",
                payload["frequency_model"]["converged"] and payload["value_model"]["converged"],
                f"bgnbd {payload['frequency_model']['iterations']} iterations, "
                f"gamma-gamma {payload['value_model']['iterations']} iterations",
            ),
            lineage.check(
                "probabilities_in_range",
                all(
                    0.0 <= row["predicted_alive"] <= 1.0 and 0.0 <= row["actual_repurchase_rate"] <= 1.0
                    for row in payload["calibration"]
                ),
                "every calibration decile is a probability",
            ),
            lineage.check(
                "no_negative_predictions",
                bool((table["clv_90d"] >= 0).all()),
                "expected value is non-negative for every customer",
            ),
            lineage.check(
                "baselines_on_same_population",
                evaluation["trailing_90d"]["customers"] == evaluation["bgnbd_gamma_gamma"]["customers"]
                == evaluation["seasonal_naive"]["customers"],
                f"{model['customers']:,} customers scored by every method",
            ),
        ]
        lineage.require(checks, "clv")

        ctx = lineage.RunContext(
            service="clv",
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
                "source": "feature_snapshot",
                "as_of": as_of.isoformat(),
                "train_as_of": train_as_of.isoformat(),
                "year_ago_as_of": year_ago.isoformat(),
                "feature_set_version": feature_set_version,
                "rows": int(len(train)),
                "fingerprint": lineage.fingerprint(
                    train, ["customer_key", "frequency_orders", "monetary_net", "first_order_date"]
                ),
            },
            tables={"scores": table},
        )
    finally:
        if owned:
            store.close()
