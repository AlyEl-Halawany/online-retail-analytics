"""Run the RFM analysis at one ``as_of`` and publish it."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from cip.config import FEATURE_SET_VERSION, Paths, paths as default_paths
from cip.storage.store import Store, open_store

from ..common import lineage, snapshots
from . import compute

ASSUMPTIONS = (
    "The population is every customer with at least one product sale on or before as_of, "
    "as the feature snapshot defines it; customers whose only activity is postage or an "
    "adjustment are not customers of this analysis.",
    "Monetary is net of credits (monetary_net): a cancellation reduces the customer's "
    "spend whether or not it can be tied to the invoice it reverses (ADR 0002).",
    "Frequency is distinct sale invoices, not lines and not units.",
    "Recency is as_of minus the last sale date, in days, so it is reproducible from the "
    "business dates and does not move when the load runs.",
    "Quintiles are cut on the value distribution, not on row rank. Equal values always get "
    "equal scores, so bucket widths are only 20% when the values allow it.",
    "The ten segment rules are the foundation's, unchanged, so a label can only move for a "
    "reason in this document.",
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
    owned = store is None
    store = store or open_store(paths)
    try:
        snapshots.ensure(paths, store, as_of, feature_set_version)
        snapshot = snapshots.load(store, as_of, feature_set_version)
        if snapshot.empty:
            raise ValueError(f"rfm: no feature_snapshot rows at as_of={as_of}")

        payload, membership = compute.compute(snapshot, as_of)

        checks = [
            lineage.check(
                "coverage",
                payload["coverage"]["unassigned"] == 0 and not payload["coverage"]["unknown_labels"],
                f"{payload['coverage']['customers']:,} customers, "
                f"{payload['coverage']['unassigned']} unassigned, "
                f"{payload['coverage']['segments_used']} segments used",
            ),
            lineage.check(
                "order_independence",
                payload["stability"]["this_rule"]["customers_moved_any_score"] == 0,
                "a shuffled copy of the input produces identical scores",
            ),
            lineage.check(
                "bucket_monotonicity",
                _monotonic(snapshot, payload),
                "each score bucket's value range does not overlap the next one's",
            ),
            lineage.check(
                "revenue_reconciles",
                abs(sum(s["revenue_net"] for s in payload["segments"]) - payload["population"]["revenue_net"])
                < 1.0,
                "segment revenue sums to population revenue",
            ),
        ]
        lineage.require(checks, "rfm")

        ctx = lineage.RunContext(
            service="rfm",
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
                "feature_set_version": feature_set_version,
                "rows": int(len(snapshot)),
                "fingerprint": lineage.fingerprint(
                    snapshot, ["customer_key", "recency_days", "frequency_orders", "monetary_net"]
                ),
            },
            tables={"membership": membership},
        )
    finally:
        if owned:
            store.close()


def _monotonic(snapshot, payload) -> bool:
    """Bucket ranges must not overlap: a higher score is a strictly higher value."""
    for name, column, higher_is_better in compute.DIMENSIONS:
        values = snapshot[column].astype("float64")
        scored = compute.score(snapshot)
        frame = scored.assign(_value=values)
        ranges = {
            int(bucket): (group["_value"].min(), group["_value"].max())
            for bucket, group in frame.groupby(f"rfm_{name}_score", observed=True)
        }
        keys = sorted(ranges)
        for lower, upper in zip(keys, keys[1:]):
            if higher_is_better and ranges[upper][0] < ranges[lower][1]:
                return False
            if not higher_is_better and ranges[upper][1] > ranges[lower][0]:
                return False
    return True
