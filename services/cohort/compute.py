"""Cohort retention with censoring made explicit.

The defect being fixed
----------------------
The extract stops on 9 December 2011. December 2011 is therefore nine days long,
and every cell that depends on it is deflated rather than low. The old matrix
divided by the cohort's period-zero count and drew the result, so the bottom
diagonal read as a collapse in retention when it was an artefact of where the
file ends: period 1 for the November 2011 cohort came out at 14.1% against a
21.2% average.

What this computes instead
--------------------------
Every cell carries one of three states:

``observed``
    The whole calendar month the cell refers to is inside the extract.
``partial``
    The month contains ``as_of``. The cell has *some* activity and is missing
    the rest of the month, so it is reported and never aggregated.
``censored``
    The month starts after ``as_of``. Nothing is known, and the cell carries no
    number at all rather than a zero.

Aggregates come in two flavours, both published:

``unweighted``
    The mean of the cohort retentions - what the old chart averaged, where a
    cohort of 28 counts as much as a cohort of 955.
``weighted``
    Pooled: the customers who came back over the customers who could have. This
    is the number that answers "what share of customers return", and it is the
    one a business decision should use.

The difference between them is computed per period and reported, because it is
large enough to matter and because publishing only one of them is how the two
got confused in the first place.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from ..common.lineage import num
from ..common.snapshots import month_end

MODEL_VERSION = "cohort-censored-v1"

OBSERVED, PARTIAL, CENSORED = "observed", "partial", "censored"


def month_start(value) -> date:
    """First day of the month a date falls in. NaT is not a date and is not given one."""
    stamp = pd.Timestamp(value)
    return date(int(stamp.year), int(stamp.month), 1)


def months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month)


def add_months(value: date, months: int) -> date:
    index = value.year * 12 + (value.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def cell_state(month: date, as_of: date) -> tuple[str, int, int]:
    """(state, days observed, days in month) for the month a cell refers to."""
    end = month_end(month)
    days_in_month = (end - month).days + 1
    if end <= as_of:
        return OBSERVED, days_in_month, days_in_month
    if month <= as_of < end:
        return PARTIAL, (as_of - month).days + 1, days_in_month
    return CENSORED, 0, days_in_month


def build_cells(
    snapshot: pd.DataFrame, activity: pd.DataFrame, as_of: date
) -> pd.DataFrame:
    """One row per (cohort, period) cell, including the cells with no activity.

    A cell with no returning customer is a real zero when its month is observed,
    and an unknown when it is not. Building the full grid - rather than only the
    cells a join happens to produce - is what keeps those two apart.

    The cohort month comes from the activity table, not from the snapshot's
    ``first_order_date``, and the two are not quite the same thing: the
    foundation's ``first_order_date`` is the first *sale* line, while this
    matrix counts only price-valid product sales. Taking the first month from
    the same rows the matrix counts is what makes period 0 equal 1.0 by
    construction instead of approximately.
    """
    firsts = (
        activity.groupby("customer_key", observed=True)["month"]
        .min()
        .rename("cohort_month")
        .reset_index()
    )
    cohorts = (
        firsts.groupby("cohort_month", observed=True)
        .size()
        .rename("cohort_size")
        .reset_index()
    )

    active = activity.merge(firsts, on="customer_key", how="inner")
    active["period"] = [
        months_between(cohort, month) for cohort, month in zip(active["cohort_month"], active["month"])
    ]
    active = active[active["period"] >= 0]
    counts = (
        active.groupby(["cohort_month", "period"], observed=True)["customer_key"]
        .nunique()
        .rename("active")
        .reset_index()
    )

    last_period = int(counts["period"].max()) if len(counts) else 0
    grid = pd.MultiIndex.from_product(
        [sorted(cohorts["cohort_month"]), range(0, last_period + 1)],
        names=["cohort_month", "period"],
    ).to_frame(index=False)
    cells = grid.merge(cohorts, on="cohort_month", how="left").merge(
        counts, on=["cohort_month", "period"], how="left"
    )
    cells["active"] = cells["active"].fillna(0).astype("int64")
    cells["month"] = [add_months(c, int(p)) for c, p in zip(cells["cohort_month"], cells["period"])]
    states = [cell_state(m, as_of) for m in cells["month"]]
    cells["status"] = [s[0] for s in states]
    cells["days_observed"] = [s[1] for s in states]
    cells["days_in_month"] = [s[2] for s in states]
    cells["retention"] = np.where(
        cells["status"] == CENSORED,
        np.nan,
        cells["active"] / cells["cohort_size"],
    )
    return cells


def aggregate(cells: pd.DataFrame) -> pd.DataFrame:
    """Per-period weighted and unweighted retention over observed cells only.

    ``observed_only`` is the published series. ``with_partial`` is computed
    beside it because the size of the censoring bias is exactly the difference,
    and a reader is entitled to see it rather than be told it is small.
    """
    rows = []
    for period, group in cells.groupby("period", observed=True):
        observed = group[group["status"] == OBSERVED]
        partial = group[group["status"] == PARTIAL]
        censored = group[group["status"] == CENSORED]

        unweighted = float(observed["retention"].mean()) if len(observed) else None
        weighted = (
            float(observed["active"].sum() / observed["cohort_size"].sum()) if len(observed) else None
        )

        with_partial = observed if not len(partial) else pd.concat([observed, partial])
        unweighted_all = float(with_partial["retention"].mean()) if len(with_partial) else None
        weighted_all = (
            float(with_partial["active"].sum() / with_partial["cohort_size"].sum())
            if len(with_partial)
            else None
        )

        rows.append(
            {
                "period": int(period),
                "cohorts_observed": int(len(observed)),
                "cohorts_partial": int(len(partial)),
                "cohorts_censored": int(len(censored)),
                "customers_at_risk": int(observed["cohort_size"].sum()),
                "customers_returned": int(observed["active"].sum()),
                "unweighted": unweighted,
                "weighted": weighted,
                "difference": (weighted - unweighted) if unweighted is not None else None,
                "unweighted_with_partial": unweighted_all,
                "weighted_with_partial": weighted_all,
            }
        )
    return pd.DataFrame(rows)


def compute(
    snapshot: pd.DataFrame, activity: pd.DataFrame, as_of: date
) -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    if snapshot.empty:
        raise ValueError("cohort: the snapshot is empty")
    if activity.empty:
        raise ValueError("cohort: no activity months at or before as_of")

    cells = build_cells(snapshot, activity, as_of)
    # The population of this matrix is the customers the activity table can
    # place in a month. Everyone else in the snapshot - credits and adjustments
    # only, or a sale with no valid price - has no first purchase here.
    members = set(activity["customer_key"].unique())
    base = snapshot[snapshot["customer_key"].isin(members)].reset_index(drop=True)
    excluded = int(len(snapshot) - len(base))
    series = aggregate(cells)

    single_invoice = int((base["frequency_orders"] == 1).sum())
    total = int(len(base))

    # The old headline: 100 minus month-1 retention, read as "never returns".
    # It counts a customer who returns in month 3 as a non-returner, so the
    # honest equivalent is the share of customers with exactly one invoice.
    period_one = series.loc[series["period"] == 1]
    headline_old = (
        100.0 * (1.0 - float(period_one["unweighted"].iloc[0])) if len(period_one) else None
    )
    headline_new = 100.0 * single_invoice / total

    matrix = cells.pivot_table(
        index="cohort_month", columns="period", values="retention", aggfunc="first"
    )
    status = cells.pivot_table(
        index="cohort_month", columns="period", values="status", aggfunc="first"
    )

    payload = {
        "as_of": str(as_of),
        "population": {
            "customers": total,
            "cohorts": int(cells["cohort_month"].nunique()),
            "periods": int(cells["period"].max()) + 1,
            "excluded_no_sale": excluded,
        },
        "cells": {
            "total": int(len(cells)),
            "observed": int((cells["status"] == OBSERVED).sum()),
            "partial": int((cells["status"] == PARTIAL).sum()),
            "censored": int((cells["status"] == CENSORED).sum()),
        },
        "series": [
            {
                "period": int(row.period),
                "cohorts_observed": int(row.cohorts_observed),
                "cohorts_partial": int(row.cohorts_partial),
                "cohorts_censored": int(row.cohorts_censored),
                "customers_at_risk": int(row.customers_at_risk),
                "customers_returned": int(row.customers_returned),
                "unweighted": num(row.unweighted),
                "weighted": num(row.weighted),
                "difference": num(row.difference),
                "unweighted_with_partial": num(row.unweighted_with_partial),
                "weighted_with_partial": num(row.weighted_with_partial),
            }
            for row in series.itertuples(index=False)
        ],
        "headline": {
            "old_claim": "78.8% of customers never make a second purchase",
            "old_construction": "100 - unweighted month-1 retention",
            "old_value_recomputed": num(headline_old, 2),
            "correct_construction": "share of customers with exactly one sale invoice",
            "single_invoice_customers": single_invoice,
            "single_invoice_share": num(headline_new / 100.0),
            "repeat_customers_share": num(1.0 - headline_new / 100.0),
        },
        "recent_diagonal": _diagonal(cells, as_of),
        "monthly_coverage": _coverage(cells),
        "matrix": {
            "cohorts": [str(c) for c in matrix.index],
            "periods": [int(p) for p in matrix.columns],
            "retention": [
                [num(v) for v in row] for row in matrix.to_numpy(dtype="float64").tolist()
            ],
            "status": [
                [str(v) for v in row] for row in status.to_numpy(dtype=object).tolist()
            ],
        },
    }

    long = cells.copy()
    long["cohort_month"] = long["cohort_month"].astype(str)
    long["month"] = long["month"].astype(str)
    long["retention"] = long["retention"].map(lambda v: num(v))
    long = long.sort_values(["cohort_month", "period"]).reset_index(drop=True)
    return payload, long, series


def _diagonal(cells: pd.DataFrame, as_of: date) -> list[dict]:
    """The three most recent diagonal cells, with what they would have read as.

    This is the evidence for the censoring claim: the same numbers the old chart
    plotted, beside the state that makes them unreadable.
    """
    out = []
    for cohort in sorted(cells["cohort_month"].unique())[-3:]:
        for period in range(1, 4):
            row = cells[(cells["cohort_month"] == cohort) & (cells["period"] == period)]
            if row.empty:
                continue
            item = row.iloc[0]
            if item["status"] == OBSERVED:
                continue
            out.append(
                {
                    "cohort_month": str(cohort),
                    "period": int(period),
                    "month": str(item["month"]),
                    "status": item["status"],
                    "retention_as_drawn": num(item["retention"]),
                    "days_observed": int(item["days_observed"]),
                    "days_in_month": int(item["days_in_month"]),
                    "as_of": str(as_of),
                }
            )
    return out


def _coverage(cells: pd.DataFrame) -> list[dict]:
    """How much of each calendar month the extract actually covers.

    ``unobserved`` is a month after ``as_of``: it appears in the grid because a
    cell refers to it, and it has no data at all.
    """
    months = (
        cells.groupby("month", observed=True)
        .agg(
            days_observed=("days_observed", "max"),
            days_in_month=("days_in_month", "max"),
            status=("status", "first"),
        )
        .reset_index()
        .sort_values("month")
    )
    return [
        {
            "month": str(row.month),
            "days_observed": int(row.days_observed),
            "days_in_month": int(row.days_in_month),
            "status": str(row.status),
            "complete": bool(row.status == OBSERVED),
        }
        for row in months.itertuples(index=False)
    ]
