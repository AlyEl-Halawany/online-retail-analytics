"""The only way a service reads customer data: the foundation's as_of snapshot.

``feature_snapshot`` is keyed by ``(customer_key, as_of, feature_set_version)``
and is a pure function of facts with ``business_date <= as_of`` (ADR 0001). A
service never reads a fact table for a customer-level number; it reads the
snapshot for the date it is publishing.

Two things this module owns:

* **Canonical order.** Rows come back sorted by ``customer_key``. A service that
  depends on row order is a service whose answer depends on the query plan, and
  the audit found exactly that defect in the old scorer.
* **Decimal to float at the boundary, once.** The snapshot carries money as
  ``NUMERIC``. It is converted here, in one place, so two services cannot round
  the same customer's spend differently.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from cip.config import FEATURE_SET_VERSION, Paths
from cip.features import snapshots as feature_snapshots
from cip.storage.store import Store

MONEY_COLUMNS = (
    "monetary_net",
    "monetary_gross",
    "credit_value",
    "avg_order_value",
    "revenue_last_90d",
    "revenue_prior_90d",
)

#: Columns a service may rely on. Anything else is a new feature and a new
#: ``feature_set_version``, which is a decision, not an import.
SERVICE_COLUMNS = (
    "customer_key",
    "as_of",
    "feature_set_version",
    "country",
    "first_order_date",
    "last_order_date",
    "recency_days",
    "frequency_orders",
    "monetary_net",
    "avg_order_value",
    "revenue_last_90d",
    "revenue_prior_90d",
    "credit_lines",
    "return_rate",
    "rfm_score",
    "segment",
)


def load(
    store: Store,
    as_of: date,
    feature_set_version: str = FEATURE_SET_VERSION,
) -> pd.DataFrame:
    """Read one snapshot, in canonical order, with money as float."""
    placeholders = ", ".join([store.placeholder] * 3)
    del placeholders  # the three parameters are bound positionally below
    sql = (
        "SELECT " + ", ".join(SERVICE_COLUMNS) + " FROM feature_snapshot "
        f"WHERE as_of = {store.placeholder} AND feature_set_version = {store.placeholder}"
    )
    frame = store.query_df(sql, [as_of, feature_set_version])
    return _tidy(frame)


def ensure(
    paths: Paths,
    store: Store,
    as_of: date,
    feature_set_version: str = FEATURE_SET_VERSION,
) -> bool:
    """Materialise the snapshot at ``as_of`` if it is not there yet.

    Returns True when it had to build one. Building is the foundation's own
    full rebuild, so it is idempotent for a given ``as_of``: it deletes the rows
    for that key and writes them again from the same facts.
    """
    existing = store.scalar(
        "SELECT count(*) FROM feature_snapshot WHERE as_of = "
        f"{store.placeholder} AND feature_set_version = {store.placeholder}",
        [as_of, feature_set_version],
    )
    if existing:
        return False
    feature_snapshots.snapshot(paths, store, as_of, "full")
    return True


def _tidy(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        return frame
    out = frame.copy()
    for column in MONEY_COLUMNS:
        if column in out.columns:
            out[column] = pd.to_numeric(out[column].map(_float), errors="coerce")
    for column in ("first_order_date", "last_order_date"):
        if column in out.columns:
            out[column] = pd.to_datetime(out[column]).dt.date
    for column in ("recency_days", "frequency_orders", "credit_lines"):
        if column in out.columns:
            out[column] = pd.to_numeric(out[column], errors="coerce").astype("Int64")
    return out.sort_values("customer_key", kind="mergesort").reset_index(drop=True)


def _float(value):
    if value is None or value is pd.NA:
        return None
    return float(value)


def months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month)


def add_months(value: date, months: int) -> date:
    """First day of the month ``months`` after ``value``'s month."""
    index = value.year * 12 + (value.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def month_end(value: date) -> date:
    return add_months(value, 1) - timedelta(days=1)
