"""Parity between the two computation paths.

There are two of them, on purpose and by accident:

* the **product path**: facts -> ``feature_snapshot`` (cip) -> the worker's read
  models -> the API. This is what the screens show.
* the **service path**: facts and the same ``feature_snapshot`` -> ``services/rfm``
  and ``services/cohort`` -> JSON artifacts under ``outputs/``. This is what the
  memo, the ADR tables and the analysis prose quote.

They were written to answer the same questions from the same input, so they
should agree. Nothing checked that they did. This module does, on one ``as_of``,
and fails loudly with the numbers when they part company.

The check is deliberately cross-tier: ``cip`` is the foundation and does not
import the services anywhere else. The import is local to the functions here so
the dependency exists only where the comparison is made, and a foundation-only
install still runs the rest of the suite.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pandas as pd

from ..config import FEATURE_SET_VERSION, Paths, paths as default_paths
from ..queries import product
from ..storage.store import Store, open_store
from . import checks as quality

#: The one difference that is known, measured and accepted, and why.
#:
#: The two RFM implementations cut the quintiles differently: cip ranks and
#: splits the sorted column, the service interpolates an empirical quantile. On
#: the 2011-12-09 snapshot that moves 16 customers of 5,853 (0.27%) across a
#: boundary, and the segment revenue totals move with them. Nothing else about
#: the two paths differs: the population and every observed cohort cell agree
#: exactly.
#:
#: The product keeps cip's assignment, because that is the one every read model,
#: every historical ``segment_membership`` row and every pinned audience is built
#: from; switching would relabel those 16 customers under the same
#: ``segment_version``. The service artifact stays the analysis path. This pin is
#: what makes the disagreement visible instead of invisible: it is re-measured,
#: not widened, when either side changes.
PINNED_SEGMENT_DELTA = 16

PASS = quality.PASS
FAIL = quality.FAIL
SKIP = getattr(quality, "SKIP", "skip")

#: Columns ``services/common/snapshots.py`` reads. Kept identical so the service
#: path sees the same frame it would see when it runs on its own.
SNAPSHOT_COLUMNS = (
    "customer_key",
    "as_of",
    "feature_set_version",
    "segment",
    "rfm_score",
    "recency_days",
    "frequency_orders",
    "monetary_net",
    "avg_order_value",
    "trend_ratio",
    "distinct_products",
    "active_months",
    "return_rate",
)


def _money(value) -> str:
    amount = Decimal(str(value))
    sign = "-" if amount < 0 else ""
    return f"{sign}GBP {abs(amount):,.2f}"


def _load_snapshot(store: Store, as_of: date, version: str) -> pd.DataFrame:
    sql = (
        "SELECT " + ", ".join(SNAPSHOT_COLUMNS) + " FROM feature_snapshot "
        f"WHERE as_of = {store.placeholder} AND feature_set_version = {store.placeholder} "
        "ORDER BY customer_key"
    )
    return store.query_df(sql, [as_of, version])


def _segments(snapshot: pd.DataFrame, as_of: date) -> tuple[list[quality.CheckResult], dict]:
    from services.rfm import compute as rfm_compute

    payload, membership = rfm_compute.compute(snapshot.copy(), as_of)
    results: list[quality.CheckResult] = []

    population = payload.get("population", {})
    excluded = int(population.get("excluded_no_sale", 0))
    scored = int(len(membership))
    total = int(len(snapshot))
    ok = scored + excluded == total
    results.append(
        quality.CheckResult(
            name="parity.rfm.population",
            status=PASS if ok else FAIL,
            headline=(
                f"segment population: {scored:,} scored + {excluded:,} excluded "
                f"= {total:,} snapshot rows"
            ),
            expected=f"{total:,} rows accounted for",
            detail=[] if ok else [f"scored + excluded = {scored + excluded:,}, snapshot has {total:,}"],
        )
    )

    cip = (
        snapshot.groupby("segment", observed=True)
        .agg(customers=("customer_key", "size"), revenue=("monetary_net", "sum"))
        .reset_index()
    )
    svc = (
        membership.groupby("segment", observed=True)
        .agg(customers=("customer_key", "size"), revenue=("monetary_net", "sum"))
        .reset_index()
    )
    merged = cip.merge(svc, on="segment", how="outer", suffixes=("_cip", "_svc")).fillna(0)
    differing = merged[
        (merged["customers_cip"] != merged["customers_svc"])
        | ((merged["revenue_cip"] - merged["revenue_svc"]).abs() > Decimal("0.01"))
    ]
    detail = [
        (
            f"{row.segment}: cip {int(row.customers_cip):,} customers / "
            f"{_money(row.revenue_cip)}, services {int(row.customers_svc):,} / "
            f"{_money(row.revenue_svc)}"
        )
        for row in differing.sort_values("customers_cip", ascending=False).itertuples()
    ]
    moved = int((merged["customers_cip"] - merged["customers_svc"]).abs().sum()) // 2
    within_pin = moved <= PINNED_SEGMENT_DELTA
    if differing.empty:
        headline = (
            f"segment assignment: cip and services agree on {total:,} customers "
            f"across {len(merged)} segments"
        )
        detail = []
    else:
        share = moved / total * 100 if total else 0.0
        headline = (
            f"segment assignment: {len(differing)} of {len(merged)} segments differ by "
            f"{moved:,} customers ({share:.2f}%), pinned at {PINNED_SEGMENT_DELTA:,} "
            "(quantile cut method; the product keeps cip's assignment)"
        )
    results.append(
        quality.CheckResult(
            name="parity.rfm.segments",
            status=PASS if within_pin else FAIL,
            headline=headline,
            expected=(
                f"at most {PINNED_SEGMENT_DELTA:,} customers in a different segment, "
                "and none beyond that"
            ),
            detail=detail[:12]
            + (
                [f"exceeds the pin by {moved - PINNED_SEGMENT_DELTA:,} customers; "
                 "one of the two implementations changed"]
                if not within_pin
                else []
            ),
        )
    )
    return results, payload


def _cohorts(paths: Paths, snapshot: pd.DataFrame, as_of: date) -> list[quality.CheckResult]:
    from services.cohort import compute as cohort_compute
    from services.common import readmodels

    cip_matrix = product.cohort_matrix(paths, as_of)
    activity = readmodels.cohort_activity(paths, as_of)
    payload, cells, _series = cohort_compute.compute(snapshot.copy(), activity, as_of)

    results: list[quality.CheckResult] = []

    cip_population = int(cip_matrix.loc[cip_matrix["period"] == 0, "customers"].sum())
    svc_population = int(cells.loc[cells["period"] == 0, "cohort_size"].sum())
    ok = cip_population == svc_population
    results.append(
        quality.CheckResult(
            name="parity.cohort.population",
            status=PASS if ok else FAIL,
            headline=(
                f"cohort population: cip {cip_population:,} customers, "
                f"services {svc_population:,}"
            ),
            expected="the same customers in both matrices",
            detail=[] if ok else [f"difference {svc_population - cip_population:+,}"],
        )
    )

    left = cip_matrix.copy()
    left["cohort_month"] = pd.to_datetime(left["cohort_month"]).dt.date
    left = left.rename(columns={"customers": "cip"})
    right = cells[cells["status"] != "censored"].copy()
    right["cohort_month"] = pd.to_datetime(right["cohort_month"]).dt.date
    right = right.rename(columns={"active": "svc"})[
        ["cohort_month", "period", "svc", "cohort_size"]
    ]
    joined = left.merge(right, on=["cohort_month", "period"], how="outer")
    # A censored cell has no observation to compare, so a row that exists on one
    # side only is reported separately rather than counted as a disagreement.
    compared = joined.dropna(subset=["cip", "svc"])
    differing = compared[compared["cip"] != compared["svc"]]
    unpaired = joined[joined["cip"].isna() | joined["svc"].isna()]
    worst = 0 if differing.empty else int((differing["cip"] - differing["svc"]).abs().max())
    detail = [
        f"{row.cohort_month} period {int(row.period)}: cip {int(row.cip):,}, services {int(row.svc):,}"
        for row in differing.head(12).itertuples()
    ]
    if len(unpaired):
        detail.append(
            f"{len(unpaired)} cells exist on one side only (censored months are not "
            "observations, so these are reported and not counted as disagreements)"
        )
    results.append(
        quality.CheckResult(
            name="parity.cohort.cells",
            status=PASS if differing.empty else FAIL,
            headline=(
                f"cohort cells: {len(compared):,} compared, {len(differing):,} disagree"
                + (f", worst off by {worst:,}" if worst else "")
            ),
            expected="identical active customers in every observed cell",
            detail=detail,
        )
    )
    del payload
    return results


def run_parity(
    paths: Paths | None = None,
    store: Store | None = None,
    as_of: date | None = None,
    version: str = FEATURE_SET_VERSION,
) -> list[quality.CheckResult]:
    """Compare the product path against the service path at one ``as_of``."""
    owned = store is None
    paths = paths or default_paths()
    store = store or open_store(paths)
    try:
        if as_of is None:
            as_of = store.scalar("SELECT max(as_of) FROM feature_snapshot")
        if as_of is None:
            return [
                quality.CheckResult(
                    name="parity",
                    status=SKIP,
                    headline="no feature snapshot yet, so there is nothing to compare",
                    expected="a snapshot at one as_of",
                )
            ]
        # A datetime is an instance of date, and the driver returns the max of a
        # date column as one. The services compare business dates, so the value
        # has to arrive as a plain date or the comparison is Timestamp vs date.
        if isinstance(as_of, datetime):
            as_of = as_of.date()
        elif not isinstance(as_of, date):
            as_of = date.fromisoformat(str(as_of))
        snapshot = _load_snapshot(store, as_of, version)
        if snapshot.empty:
            return [
                quality.CheckResult(
                    name="parity",
                    status=SKIP,
                    headline=f"no snapshot rows for as_of {as_of} and {version}",
                    expected="a snapshot at one as_of",
                )
            ]
        segment_results, _payload = _segments(snapshot, as_of)
        return segment_results + _cohorts(paths, snapshot, as_of)
    finally:
        if owned:
            store.close()
