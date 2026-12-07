"""Run the cohort retention analysis at one ``as_of`` and publish it."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from cip.config import FEATURE_SET_VERSION, Paths, paths as default_paths
from cip.storage.store import Store, open_store

from ..common import lineage, readmodels, snapshots
from . import compute

ASSUMPTIONS = (
    "A cohort is the calendar month of a customer's first product sale at or before as_of. "
    "First purchase, not first visit: there is no visit data in this extract.",
    "A customer counts as retained in period p if they have a product sale in the calendar "
    "month p months after their cohort month. Buying twice in that month counts once.",
    "A cell is observed only when the whole calendar month it refers to is inside the extract. "
    "The final month of the extract is partial, and its cells are reported but never aggregated.",
    "Censored cells carry no number. A zero there would claim knowledge of a month that has "
    "not happened in the data.",
    "The weighted aggregate pools customers; the unweighted aggregate averages cohorts. Both "
    "are published with the difference, because they answer different questions.",
    "Retention here is calendar-month based, so a customer who buys in month 1 and again in "
    "month 3 is retained at both. It is not a survival curve.",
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
        activity = readmodels.cohort_activity(paths, as_of)

        payload, cells, series = compute.compute(snapshot, activity, as_of)

        published = series[series["period"] > 0]
        payload["aggregate"] = {
            "weighted_mean_retention_periods_1_plus": _mean(
                [row.weighted for row in published.itertuples(index=False)]
            ),
            "unweighted_mean_retention_periods_1_plus": _mean(
                [row.unweighted for row in published.itertuples(index=False)]
            ),
            "weighted_minus_unweighted": _diff(published),
            "note": (
                "Mean over periods 1..n of the per-period figures, each computed over observed "
                "cohorts only. The two means differ because a small recent cohort and a large "
                "early one are weighted equally in the first and by customers in the second."
            ),
        }

        checks = [
            lineage.check(
                "recent_diagonal_flagged",
                all(cell["status"] != compute.OBSERVED for cell in payload["recent_diagonal"]),
                f"{len(payload['recent_diagonal'])} recent diagonal cells carry a state other than observed",
            ),
            lineage.check(
                "partial_month_flagged",
                sum(1 for m in payload["monthly_coverage"] if m["status"] == "partial") >= 1,
                f"{sum(1 for m in payload['monthly_coverage'] if m['status'] == 'partial')} partial "
                f"month(s), {sum(1 for m in payload['monthly_coverage'] if m['status'] == compute.OBSERVED)} "
                f"complete, {sum(1 for m in payload['monthly_coverage'] if m['status'] == compute.CENSORED)} "
                f"beyond as_of",
            ),
            lineage.check(
                "aggregates_use_observed_only",
                bool(cells.loc[cells["status"] == compute.CENSORED, "retention"].isna().all())
                and bool(cells.loc[cells["status"] == compute.OBSERVED, "retention"].notna().all()),
                f"{payload['cells']['observed']} observed, {payload['cells']['partial']} partial, "
                f"{payload['cells']['censored']} censored cells; no censored cell carries a number",
            ),
            lineage.check(
                "period_zero_complete",
                abs(float(payload["series"][0]["unweighted"]) - 1.0) < 1e-9,
                "period 0 is the whole cohort by construction",
            ),
        ]
        lineage.require(checks, "cohort")

        ctx = lineage.RunContext(
            service="cohort",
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
                "source": "feature_snapshot + fact_current(cohort activity)",
                "as_of": as_of.isoformat(),
                "feature_set_version": feature_set_version,
                "customers": int(len(snapshot)),
                "activity_rows": int(len(activity)),
                "fingerprint": lineage.fingerprint(
                    activity, ["customer_key", "month"]
                ),
            },
            tables={"cells": cells},
        )
    finally:
        if owned:
            store.close()


def _mean(values):
    clean = [float(v) for v in values if v is not None and v == v]
    return lineage.num(sum(clean) / len(clean)) if clean else None


def _diff(series) -> dict:
    pairs = [
        (row.weighted, row.unweighted)
        for row in series.itertuples(index=False)
        if row.weighted is not None
        and row.unweighted is not None
        and row.weighted == row.weighted
        and row.unweighted == row.unweighted
    ]
    if not pairs:
        return {"mean": None, "max_abs": None, "period_of_max_abs": None}
    diffs = [(w - u, p) for p, (w, u) in zip(series["period"], pairs)]
    worst = max(diffs, key=lambda item: abs(item[0]))
    return {
        "mean": lineage.num(sum(d for d, _ in diffs) / len(diffs)),
        "max_abs": lineage.num(abs(worst[0])),
        "period_of_max_abs": int(worst[1]),
    }
