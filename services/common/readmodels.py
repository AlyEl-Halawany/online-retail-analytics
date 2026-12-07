"""As_of read models the foundation does not have, built through its own views.

Two analyses need shapes the feature snapshot does not carry:

* **monthly revenue**, for the forecast. ``feature_snapshot`` is one row per
  customer; a revenue series is one row per month.
* **month-by-customer activity**, for cohort retention. The snapshot carries
  ``first_order_date`` and ``active_months`` but not *which* months, and a
  retention matrix needs the which.

This module is the only place in ``services/`` that touches a fact table, and it
touches it the way the foundation says to: ``cip.warehouse.duck``, over
``fact_current``, filtered by ``business_date <= as_of``. Every query here is a
pure function of ``(facts, as_of)``, which is the same contract the snapshot
has, so a service that reads one of these is still reading an ``as_of`` shape.

If the feature layer ever grows these two, this module should be deleted and the
services pointed at ``feature_snapshot``. That is written down in
``services/REPORT.md`` as a recommendation rather than done, because ``cip/``
belongs to the foundation workstream.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from cip.config import Paths
from cip.warehouse import duck

from .snapshots import month_end

#: Product sales and credits, price-valid, net. The same filter the snapshot
#: uses for ``monetary_net``, so the monthly series and the customer totals
#: reconcile: a month's net revenue is the sum of the customers' spend in it.
MONTHLY_SQL = """
SELECT
    business_month AS month,
    CAST(sum(CASE WHEN fact_kind = 'sale' THEN line_revenue ELSE 0 END) AS DECIMAL(18,4))
        AS sale_revenue,
    CAST(sum(CASE WHEN fact_kind = 'credit' THEN line_revenue ELSE 0 END) AS DECIMAL(18,4))
        AS credit_revenue,
    CAST(sum(line_revenue) AS DECIMAL(18,4)) AS net_revenue,
    count(DISTINCT CASE WHEN fact_kind = 'sale' THEN invoice_no END) AS sale_invoices,
    count(DISTINCT customer_key) AS customers,
    count(*) AS lines,
    min(business_date) AS first_date,
    max(business_date) AS last_date
FROM fact_current
WHERE is_product AND is_price_valid AND business_date <= ?
GROUP BY 1
ORDER BY 1
"""

ACTIVITY_SQL = """
SELECT DISTINCT customer_key, date_trunc('month', business_date) AS month
FROM fact_current
WHERE fact_kind = 'sale' AND is_product AND is_price_valid
  AND customer_key IS NOT NULL AND business_date <= ?
ORDER BY 1, 2
"""


def monthly_revenue(paths: Paths, as_of: date) -> pd.DataFrame:
    """One row per business month, with how much of that month was observed.

    ``days_observed`` is the point of this function. The extract ends on 9
    December 2011, so December 2011 has 9 days of data and 31 days in it. A
    series that does not carry that fact is a series that will be read as a
    decline.
    """
    con = duck.connect(paths)
    try:
        frame = con.execute(MONTHLY_SQL, [as_of]).fetch_df()
    finally:
        con.close()
    if frame.empty:
        return frame

    out = frame.copy()
    out["month"] = pd.to_datetime(out["month"]).dt.date
    out["first_date"] = pd.to_datetime(out["first_date"]).dt.date
    out["last_date"] = pd.to_datetime(out["last_date"]).dt.date
    for column in ("sale_revenue", "credit_revenue", "net_revenue"):
        out[column] = out[column].map(lambda v: float(v) if v is not None else 0.0)

    # Coverage is a property of the extract's window, not of a month's own sales
    # dates: a retailer with no orders on 30 January still has a complete
    # January. The window is the first and last business date in the whole fact
    # table at or before as_of.
    extract_min = min(out["first_date"])
    extract_max = min(max(out["last_date"]), as_of)

    rows = []
    for row in out.itertuples(index=False):
        start = row.month
        end = month_end(start)
        days_in_month = (end - start).days + 1
        observed_from = max(extract_min, start)
        observed_to = min(extract_max, end)
        days_observed = max(0, (observed_to - observed_from).days + 1)
        if observed_from == start and observed_to == end:
            status = "complete"
        elif observed_to >= start:
            status = "partial"
        else:
            status = "unobserved"
        rows.append(
            {
                "month": start,
                "month_end": end,
                "days_in_month": days_in_month,
                "days_observed": days_observed,
                "coverage": round(days_observed / days_in_month, 6),
                "status": status,
                "sale_revenue": round(row.sale_revenue, 4),
                "credit_revenue": round(row.credit_revenue, 4),
                "net_revenue": round(row.net_revenue, 4),
                "sale_invoices": int(row.sale_invoices),
                "customers": int(row.customers),
                "lines": int(row.lines),
            }
        )
    return pd.DataFrame(rows)


def cohort_activity(paths: Paths, as_of: date) -> pd.DataFrame:
    """``customer_key, month`` for every month a customer bought something."""
    con = duck.connect(paths)
    try:
        frame = con.execute(ACTIVITY_SQL, [as_of]).fetch_df()
    finally:
        con.close()
    if frame.empty:
        return frame
    frame["month"] = pd.to_datetime(frame["month"]).dt.date
    return frame.sort_values(["customer_key", "month"], kind="mergesort").reset_index(drop=True)
