"""The four query shapes the product actually has.

These are the queries the ADR measures. They are written once here so the
benchmark, the tests and (later) the API read the same SQL rather than three
near-copies that drift.

1. **Customer lookup** — one customer, one as_of. A primary-key read.
2. **Segment drill-down** — the customers in one segment, ranked. An index read
   over the precomputed snapshot.
3. **Cohort view** — first purchase month against months since, a self-join
   that produces a 25 by 25 matrix.
4. **Full rescore** — every customer, every metric, one pass over all facts.

1 and 2 belong in Postgres: they are small, indexed and on the request path.
3 and 4 are scans and belong in the columnar engine, where they cannot contend
with a page load.
"""

from __future__ import annotations

from datetime import date

from ..config import FEATURE_SET_VERSION, Paths
from ..storage.store import Store
from ..warehouse import duck

LOOKUP_SQL = """
SELECT customer_key, as_of, segment, rfm_score, recency_days, frequency_orders,
       monetary_net, avg_order_value, distinct_products, return_rate, trend_ratio
FROM feature_snapshot
WHERE customer_key = {p} AND as_of = {p} AND feature_set_version = {p}
"""

DRILLDOWN_SQL = """
SELECT customer_key, segment, rfm_score, monetary_net, recency_days, frequency_orders
FROM feature_snapshot
WHERE as_of = {p} AND feature_set_version = {p} AND segment = {p}
ORDER BY monetary_net DESC, customer_key
LIMIT {p}
"""

SEGMENT_SUMMARY_SQL = """
SELECT segment, count(*) AS customers, sum(monetary_net) AS revenue
FROM feature_snapshot
WHERE as_of = {p} AND feature_set_version = {p}
GROUP BY 1 ORDER BY 3 DESC
"""

COHORT_SQL = """
WITH firsts AS (
    SELECT customer_key, min(business_date) AS first_date
    FROM {source}
    WHERE fact_kind = 'sale' AND is_product AND is_price_valid
      AND customer_key IS NOT NULL AND business_date <= ?
    GROUP BY 1
), activity AS (
    SELECT DISTINCT customer_key, date_trunc('month', business_date) AS month
    FROM {source}
    WHERE fact_kind = 'sale' AND is_product AND is_price_valid
      AND customer_key IS NOT NULL AND business_date <= ?
)
SELECT date_trunc('month', f.first_date) AS cohort_month,
       CAST((date_part('year', a.month) - date_part('year', f.first_date)) * 12
            + (date_part('month', a.month) - date_part('month', f.first_date))
            AS INTEGER) AS period,
       count(DISTINCT a.customer_key) AS customers
FROM firsts f
JOIN activity a ON a.customer_key = f.customer_key
WHERE a.month >= date_trunc('month', f.first_date)
GROUP BY 1, 2
ORDER BY 1, 2
"""

RESCORE_SQL = """
SELECT
    customer_key,
    count(DISTINCT CASE WHEN fact_kind = 'sale' THEN invoice_no END) AS orders,
    CAST(coalesce(sum(CASE WHEN fact_kind = 'sale' AND is_price_valid THEN line_revenue END), 0)
        AS DECIMAL(18,4)) AS monetary_gross,
    CAST(coalesce(sum(CASE WHEN is_price_valid THEN line_revenue END), 0)
        AS DECIMAL(18,4)) AS monetary_net,
    min(CASE WHEN fact_kind = 'sale' THEN business_date END) AS first_order_date,
    max(CASE WHEN fact_kind = 'sale' THEN business_date END) AS last_order_date,
    count(DISTINCT stock_code) AS distinct_products,
    count(DISTINCT business_month) AS active_months
FROM {source}
WHERE customer_key IS NOT NULL AND is_product AND business_date <= ?
GROUP BY customer_key
"""


def customer_lookup(store: Store, customer_key: str, as_of: date, version: str = FEATURE_SET_VERSION):
    sql = LOOKUP_SQL.format(p=store.placeholder)
    return store.query_df(sql, [customer_key, as_of, version])


def segment_drilldown(
    store: Store,
    segment: str,
    as_of: date,
    limit: int = 50,
    version: str = FEATURE_SET_VERSION,
):
    sql = DRILLDOWN_SQL.format(p=store.placeholder)
    return store.query_df(sql, [as_of, version, segment, limit])


def segment_summary(store: Store, as_of: date, version: str = FEATURE_SET_VERSION):
    sql = SEGMENT_SUMMARY_SQL.format(p=store.placeholder)
    return store.query_df(sql, [as_of, version])


def cohort_matrix(paths: Paths, as_of: date):
    con = duck.connect(paths)
    try:
        return con.execute(COHORT_SQL.format(source="fact_current"), [as_of, as_of]).fetch_df()
    finally:
        con.close()


def full_rescore(paths: Paths, as_of: date):
    con = duck.connect(paths)
    try:
        return con.execute(RESCORE_SQL.format(source="fact_current"), [as_of]).fetch_df()
    finally:
        con.close()


def cohort_matrix_from_table(store: Store, as_of: date):
    """The same cohort view against a table in the state database.

    Used only by the benchmark: it is how the Postgres-only option is measured
    on identical data rather than argued about.
    """
    sql = COHORT_SQL.format(source="fact_mirror").replace("?", store.placeholder)
    return store.query_df(sql, [as_of, as_of])


def full_rescore_from_table(store: Store, as_of: date):
    sql = RESCORE_SQL.format(source="fact_mirror").replace("?", store.placeholder)
    return store.query_df(sql, [as_of])
