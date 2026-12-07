"""Feature snapshots: RFM and the CLV inputs, keyed by customer, as_of and version.

The invariant everything rests on:

    a snapshot at ``as_of`` is a pure function of facts whose ``business_date``
    is on or before ``as_of``.

That is what makes an incremental recompute safe rather than merely faster. If
a snapshot depended on when a fact was *loaded*, recomputing it later would
change history; because it depends only on the business date, the same as_of
always produces the same rows, whether it was computed once from everything or
twenty-five times from a month at a time.

``as_of`` is not decoration. Credits arrive a median of 12 days after the sale
they reverse, p90 is 103 days and the tail runs to 707, so a snapshot taken at
90 days is materially different from one taken at 400. The snapshot key carries
the date for exactly that reason.

Incremental path: ``customer_state`` holds the mergeable aggregates through the
previous as_of; the new run folds in facts in ``(previous as_of, as_of]``. Two
things are deliberately *not* stored, because they are not mergeable and
pretending otherwise is how an incremental path quietly drifts:

* trailing-window revenue, recomputed from facts over the window every time;
* distinct products and active months, kept as set-membership tables rather
  than as counts, so a customer's second purchase of the same product does not
  inflate a distinct count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd

from ..config import FEATURE_SET_VERSION, Paths
from ..storage.store import Store
from ..warehouse import duck

ZERO = Decimal("0.0000")

AGGREGATE_COLUMNS = (
    "customer_key",
    "orders",
    "monetary_net",
    "monetary_gross",
    "credit_value",
    "units",
    "first_order_date",
    "last_order_date",
    "credit_lines",
)

SNAPSHOT_COLUMNS = (
    "customer_key",
    "as_of",
    "feature_set_version",
    "country",
    "first_order_date",
    "last_order_date",
    "recency_days",
    "frequency_orders",
    "monetary_net",
    "monetary_gross",
    "credit_value",
    "units",
    "avg_order_value",
    "tenure_days",
    "active_months",
    "distinct_products",
    "credit_lines",
    "return_rate",
    "revenue_last_90d",
    "revenue_prior_90d",
    "trend_ratio",
    "rfm_recency_score",
    "rfm_frequency_score",
    "rfm_monetary_score",
    "rfm_score",
    "segment",
)


@dataclass
class SnapshotResult:
    frame: pd.DataFrame
    as_of: date
    mode: str
    customers: int
    window_from: date | None
    duration_ms: int


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

_AGG_SQL = """
SELECT
    customer_key,
    count(DISTINCT CASE WHEN fact_kind = 'sale' THEN invoice_no END) AS orders,
    CAST(coalesce(sum(CASE WHEN is_price_valid THEN line_revenue END), 0) AS DECIMAL(18,4))
        AS monetary_net,
    CAST(coalesce(sum(CASE WHEN fact_kind = 'sale' AND is_price_valid THEN line_revenue END), 0)
        AS DECIMAL(18,4)) AS monetary_gross,
    CAST(coalesce(sum(CASE WHEN fact_kind = 'credit' AND is_price_valid THEN line_revenue END), 0)
        AS DECIMAL(18,4)) AS credit_value,
    coalesce(sum(quantity), 0) AS units,
    min(CASE WHEN fact_kind = 'sale' THEN business_date END) AS first_order_date,
    max(CASE WHEN fact_kind = 'sale' THEN business_date END) AS last_order_date,
    count(DISTINCT CASE WHEN fact_kind = 'credit' THEN invoice_no END) AS credit_lines
FROM fact_current
WHERE customer_key IS NOT NULL
  AND is_product
  AND business_date <= ?
  {window}
GROUP BY customer_key
"""

_WINDOW = "AND business_date > ?"


def aggregate(paths: Paths, until: date, since: date | None = None) -> pd.DataFrame:
    """Aggregate product facts for one customer set over one date range."""
    con = duck.connect(paths)
    try:
        sql = _AGG_SQL.format(window=_WINDOW if since else "")
        params = [until, since] if since else [until]
        frame = con.execute(sql, params).fetch_df()
    finally:
        con.close()
    return frame


def trailing_windows(paths: Paths, as_of: date) -> pd.DataFrame:
    """Revenue in the last 90 days and the 90 before that.

    Always read from facts: a window is not a mergeable aggregate, and storing
    it would make the incremental path disagree with a full rebuild as soon as
    a customer's older orders aged out of the window.
    """
    start_prior = as_of - timedelta(days=180)
    start_recent = as_of - timedelta(days=90)
    con = duck.connect(paths)
    try:
        frame = con.execute(
            """
            SELECT customer_key,
                CAST(coalesce(sum(CASE WHEN business_date > ? THEN line_revenue END), 0)
                    AS DECIMAL(18,4)) AS revenue_last_90d,
                CAST(coalesce(sum(CASE WHEN business_date > ? AND business_date <= ? THEN line_revenue END), 0)
                    AS DECIMAL(18,4)) AS revenue_prior_90d
            FROM fact_current
            WHERE customer_key IS NOT NULL AND is_product AND is_price_valid
              AND fact_kind = 'sale'
              AND business_date <= ? AND business_date > ?
            GROUP BY customer_key
            """,
            [start_recent, start_prior, start_recent, as_of, start_prior],
        ).fetch_df()
    finally:
        con.close()
    return frame


def product_membership(paths: Paths, until: date, since: date | None = None) -> pd.DataFrame:
    con = duck.connect(paths)
    try:
        sql = (
            "SELECT DISTINCT customer_key, stock_code FROM fact_current "
            "WHERE customer_key IS NOT NULL AND is_product AND fact_kind = 'sale' "
            "AND business_date <= ? "
            + ("AND business_date > ?" if since else "")
        )
        frame = con.execute(sql, [until, since] if since else [until]).fetch_df()
    finally:
        con.close()
    return frame


def month_membership(paths: Paths, until: date, since: date | None = None) -> pd.DataFrame:
    con = duck.connect(paths)
    try:
        sql = (
            "SELECT DISTINCT customer_key, business_month FROM fact_current "
            "WHERE customer_key IS NOT NULL AND is_product AND fact_kind = 'sale' "
            "AND business_date <= ? "
            + ("AND business_date > ?" if since else "")
        )
        frame = con.execute(sql, [until, since] if since else [until]).fetch_df()
    finally:
        con.close()
    return frame


# ---------------------------------------------------------------------------
# Derivation (shared by both modes, so they cannot drift)
# ---------------------------------------------------------------------------


def derive(frame: pd.DataFrame, as_of: date, version: str) -> pd.DataFrame:
    out = frame.copy()
    out["as_of"] = as_of
    out["feature_set_version"] = version

    last = pd.to_datetime(out["last_order_date"])
    first = pd.to_datetime(out["first_order_date"])
    out["recency_days"] = (pd.Timestamp(as_of) - last).dt.days.astype("Int64")
    out["tenure_days"] = (last - first).dt.days.astype("Int64")
    # Store the two dates as dates. Both modes must agree on the dtype as well
    # as the value, or the equality test compares object against datetime64 and
    # reports a difference that is not one.
    out["first_order_date"] = first.dt.date
    out["last_order_date"] = last.dt.date
    out["frequency_orders"] = out["orders"].astype("int64")
    out["units"] = out["units"].astype("int64")
    out["credit_lines"] = out["credit_lines"].astype("int64")

    orders = out["frequency_orders"].replace(0, pd.NA)
    # Money crosses the engine boundary as a Decimal built from its shortest
    # representation, so a float64 that survived a driver conversion cannot
    # introduce a rounding difference between the two modes.
    for column in ("monetary_net", "monetary_gross", "credit_value",
                   "revenue_last_90d", "revenue_prior_90d"):
        out[column] = [_decimal(v) for v in out[column]]
    out["avg_order_value"] = [
        (_decimal(m) / Decimal(int(o))).quantize(Decimal("0.0001")) if pd.notna(o) else None
        for m, o in zip(out["monetary_net"], orders)
    ]
    out["return_rate"] = [
        round(float(c) / float(o), 6) if pd.notna(o) else None
        for c, o in zip(out["credit_lines"], orders)
    ]
    out["trend_ratio"] = [
        round(float(a) / float(b), 6) if b else None
        for a, b in zip(out["revenue_last_90d"], out["revenue_prior_90d"])
    ]

    scored = _score_rfm(out)
    return scored


def _score_rfm(frame: pd.DataFrame) -> pd.DataFrame:
    """Quintile scores that do not depend on row order.

    The audit found the old scorer breaking ties by position, which moved 11.4%
    of customers' F scores between two runs on identical data. Ranking with
    ``method='average'`` before cutting makes the score a function of the value
    and the population, not of the order the rows arrived in.
    """
    out = frame.copy()
    if out.empty:
        for column in (
            "rfm_recency_score",
            "rfm_frequency_score",
            "rfm_monetary_score",
            "rfm_score",
        ):
            out[column] = pd.Series(dtype="int64")
        out["segment"] = pd.Series(dtype="object")
        return out

    def quintile(series: pd.Series, *, higher_is_better: bool) -> pd.Series:
        values = series.astype("float64")
        # A customer with no purchase yet has no recency; score them as the
        # least recent rather than dropping them out of the population.
        values = values.fillna(values.max() if values.notna().any() else 0.0)
        ranks = values.rank(method="average", pct=True)
        buckets = np.ceil(ranks * 5).clip(1, 5).astype("int64")
        if not higher_is_better:
            buckets = 6 - buckets
        return buckets

    out["rfm_recency_score"] = quintile(out["recency_days"], higher_is_better=False)
    out["rfm_frequency_score"] = quintile(out["frequency_orders"], higher_is_better=True)
    out["rfm_monetary_score"] = quintile(out["monetary_net"], higher_is_better=True)
    out["rfm_score"] = (
        out["rfm_recency_score"] * 100
        + out["rfm_frequency_score"] * 10
        + out["rfm_monetary_score"]
    )
    out["segment"] = [
        _segment(int(r), int(f), int(m))
        for r, f, m in zip(
            out["rfm_recency_score"],
            out["rfm_frequency_score"],
            out["rfm_monetary_score"],
        )
    ]
    return out


def _segment(r: int, f: int, m: int) -> str:
    """Ten ordered rules, first match wins, and no catch-all.

    The old rules left 84 customers unmatched because the fall-through was
    'Needs Attention' with a condition attached. Every combination lands in a
    named segment here.
    """
    if r >= 4 and f >= 4 and m >= 4:
        return "champions"
    if r >= 4 and f >= 3:
        return "loyal"
    if r >= 4 and f <= 2 and m >= 3:
        return "potential_loyalist"
    if r >= 4 and f == 1:
        return "new"
    if r == 3 and f >= 3:
        return "promising"
    if r == 3 and m >= 3:
        return "need_attention"
    if r <= 2 and f >= 4 and m >= 4:
        return "cannot_lose"
    if r <= 2 and f >= 3:
        return "at_risk"
    if r <= 2 and m >= 3:
        return "at_risk_low_value"
    if r <= 2:
        return "hibernating"
    return "need_attention"


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


def read_state(store: Store) -> pd.DataFrame:
    return store.query_df(
        "SELECT customer_key, through_date, orders, monetary_net, monetary_gross, "
        "credit_value, units, first_order_date, last_order_date, credit_lines "
        "FROM customer_state"
    )


def write_state(store: Store, frame: pd.DataFrame, as_of: date) -> None:
    payload = frame[list(AGGREGATE_COLUMNS)].copy()
    payload["through_date"] = as_of
    payload["updated_at"] = pd.Timestamp.utcnow().tz_localize(None)
    store.insert_df(
        "customer_state",
        payload,
        [
            "customer_key",
            "through_date",
            "orders",
            "monetary_net",
            "monetary_gross",
            "credit_value",
            "units",
            "first_order_date",
            "last_order_date",
            "credit_lines",
            "updated_at",
        ],
        on_conflict="(customer_key) DO UPDATE SET "
        "through_date = EXCLUDED.through_date, orders = EXCLUDED.orders, "
        "monetary_net = EXCLUDED.monetary_net, monetary_gross = EXCLUDED.monetary_gross, "
        "credit_value = EXCLUDED.credit_value, units = EXCLUDED.units, "
        "first_order_date = EXCLUDED.first_order_date, last_order_date = EXCLUDED.last_order_date, "
        "credit_lines = EXCLUDED.credit_lines, updated_at = EXCLUDED.updated_at",
    )


def reset_state(store: Store) -> None:
    for table in ("customer_state", "customer_product_state", "customer_month_state"):
        store.execute(f"DELETE FROM {table}")


# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------


def full_snapshot(
    paths: Paths, store: Store, as_of: date, version: str = FEATURE_SET_VERSION
) -> SnapshotResult:
    import time

    started = time.perf_counter()
    aggregated = aggregate(paths, as_of)
    reset_state(store)
    write_state(store, aggregated, as_of)
    _write_membership(store, product_membership(paths, as_of), month_membership(paths, as_of))
    frame = _assemble(paths, store, aggregated, as_of, since=None)
    elapsed = int((time.perf_counter() - started) * 1000)
    return SnapshotResult(frame, as_of, "full", len(frame), None, elapsed)


def incremental_snapshot(
    paths: Paths,
    store: Store,
    as_of: date,
    since: date,
    version: str = FEATURE_SET_VERSION,
) -> SnapshotResult:
    import time

    started = time.perf_counter()
    state = read_state(store)
    if state.empty:
        return full_snapshot(paths, store, as_of, version)
    stale = state[state["through_date"].astype(str).str.slice(0, 10) != str(since)]
    if len(stale):
        raise ValueError(
            f"state is not at {since}: {len(stale):,} of {len(state):,} rows have a different "
            "through_date. An incremental run must start from the as_of the state was built at."
        )

    new = aggregate(paths, as_of, since)
    merged = _merge(state, new)

    write_state(store, merged, as_of)
    _write_membership(
        store,
        product_membership(paths, as_of, since),
        month_membership(paths, as_of, since),
        incremental=True,
    )
    frame = _assemble(paths, store, merged, as_of, since=since)
    elapsed = int((time.perf_counter() - started) * 1000)
    return SnapshotResult(frame, as_of, "incremental", len(frame), since, elapsed)


def _merge(state: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Sum the mergeable aggregates, take the extremes, keep every customer.

    A customer with no new facts keeps its state; a customer who appears for
    the first time in the window is added with the state's zeros.
    """
    state = state.copy()
    new = new.copy()
    for column in ("orders", "credit_lines", "units"):
        state[column] = state[column].astype("int64")
    merged = state.merge(new, on="customer_key", how="outer", suffixes=("_s", "_n"))
    for column in ("orders", "credit_lines", "units"):
        merged[column] = merged[f"{column}_s"].fillna(0).astype("int64") + merged[
            f"{column}_n"
        ].fillna(0).astype("int64")
    for column in ("monetary_net", "monetary_gross", "credit_value"):
        merged[column] = [
            _decimal(a) + _decimal(b)
            for a, b in zip(merged[f"{column}_s"], merged[f"{column}_n"])
        ]
    for column in ("first_order_date", "last_order_date"):
        merged[column] = [
            _min_date(a, b) if column == "first_order_date" else _max_date(a, b)
            for a, b in zip(merged[f"{column}_s"], merged[f"{column}_n"])
        ]
    return merged[
        [
            "customer_key",
            "orders",
            "monetary_net",
            "monetary_gross",
            "credit_value",
            "units",
            "first_order_date",
            "last_order_date",
            "credit_lines",
        ]
    ]


def _decimal(value) -> Decimal:
    """Money is Decimal everywhere; a missing side of an outer join is zero."""
    if value is None or (isinstance(value, float) and value != value) or pd.isna(value):
        return ZERO
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _min_date(a, b):
    values = [_comparable_date(v) for v in (a, b) if v is not None and v == v]
    return min(values) if values else None


def _max_date(a, b):
    values = [_comparable_date(v) for v in (a, b) if v is not None and v == v]
    return max(values) if values else None


def _comparable_date(value):
    """One type for the merge.

    The two engines hand dates back differently: DuckDB through pandas gives a
    Timestamp, Postgres through the driver gives a datetime.date, and Python
    refuses to order those against each other. The state read is the Postgres
    side of this merge, so both sides are lifted to Timestamp first.
    """
    return value if isinstance(value, pd.Timestamp) else pd.Timestamp(value)


def _write_membership(store: Store, products: pd.DataFrame, months: pd.DataFrame, incremental: bool = False) -> None:
    if not incremental:
        store.execute("DELETE FROM customer_product_state")
        store.execute("DELETE FROM customer_month_state")
    if not products.empty:
        store.insert_df(
            "customer_product_state",
            products,
            ["customer_key", "stock_code"],
            on_conflict="(customer_key, stock_code) DO NOTHING",
        )
    if not months.empty:
        store.insert_df(
            "customer_month_state",
            months,
            ["customer_key", "business_month"],
            on_conflict="(customer_key, business_month) DO NOTHING",
        )


def _assemble(
    paths: Paths,
    store: Store,
    aggregated: pd.DataFrame,
    as_of: date,
    since: date | None,
) -> pd.DataFrame:
    """Join the aggregates, the windows, the membership counts and the profile."""
    trailing = trailing_windows(paths, as_of)
    products = store.query_df(
        "SELECT customer_key, count(*) AS distinct_products FROM customer_product_state "
        "GROUP BY 1"
    )
    months = store.query_df(
        "SELECT customer_key, count(*) AS active_months FROM customer_month_state GROUP BY 1"
    )
    profile = store.query_df("SELECT customer_key, country FROM dim_customer")

    frame = aggregated.merge(trailing, on="customer_key", how="left")
    frame = frame.merge(products, on="customer_key", how="left")
    frame = frame.merge(months, on="customer_key", how="left")
    frame = frame.merge(profile, on="customer_key", how="left")
    frame["revenue_last_90d"] = frame["revenue_last_90d"].fillna(ZERO)
    frame["revenue_prior_90d"] = frame["revenue_prior_90d"].fillna(ZERO)
    frame["distinct_products"] = frame["distinct_products"].fillna(0).astype("int64")
    frame["active_months"] = frame["active_months"].fillna(0).astype("int64")
    derived = derive(frame, as_of, FEATURE_SET_VERSION)
    return derived[list(SNAPSHOT_COLUMNS)].sort_values("customer_key").reset_index(drop=True)


def write_snapshot(store: Store, frame: pd.DataFrame) -> int:
    store.execute(
        "DELETE FROM feature_snapshot WHERE as_of = "
        + store.placeholder
        + " AND feature_set_version = "
        + store.placeholder,
        [frame["as_of"].iloc[0], frame["feature_set_version"].iloc[0]],
    )
    return store.insert_df("feature_snapshot", frame, list(SNAPSHOT_COLUMNS))


def record_run(store: Store, result: SnapshotResult) -> None:
    import uuid

    store.execute(
        "INSERT INTO feature_run (run_id, as_of, feature_set_version, mode, customers, "
        "window_from, duration_ms, computed_at) VALUES ("
        + ", ".join([store.placeholder] * 8)
        + ")",
        [
            f"feat-{uuid.uuid4().hex[:20]}",
            result.as_of,
            FEATURE_SET_VERSION,
            result.mode,
            result.customers,
            result.window_from,
            result.duration_ms,
            pd.Timestamp.utcnow().tz_localize(None).to_pydatetime(),
        ],
    )


def snapshot(paths: Paths, store: Store, as_of: date, mode: str, since: date | None = None):
    """Compute and persist a snapshot. ``mode`` is ``full`` or ``incremental``."""
    if mode == "full":
        result = full_snapshot(paths, store, as_of)
    elif mode == "incremental":
        if since is None:
            raise ValueError("incremental snapshots need the previous as_of")
        result = incremental_snapshot(paths, store, as_of, since)
    else:
        raise ValueError(f"unknown mode {mode!r}")
    write_snapshot(store, result.frame)
    record_run(store, result)
    return result
