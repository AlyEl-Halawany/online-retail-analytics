"""Export the read models as a star schema for Power BI.

Two fact tables and five dimensions, written as UTF-8 CSVs into ``exports/powerbi``. The grain
of the scoring fact is one row per customer per scoring run; the activity fact is one row per
customer per recent line. Nothing is aggregated on the way out: a report that sums a
pre-aggregated table is a report nobody can audit, and the segment totals in the interface are
sums of exactly these rows.

The source is the same file-backed DuckDB the service reads, so the numbers here are the
numbers the screens show. To regenerate against a real load:

    python scripts/load.py --source data/raw/online_retail_II.xlsx
    python scripts/export_powerbi.py

In a deployment this reads the warehouse the worker writes; only the SQL would change.

The fact table carries revenue twice, and the two columns answer different questions.
``monetary_net`` is the customer's product revenue with returns netted out: it is what the
service calls net revenue and what the segment totals sum to. ``monetary_sales`` is what the
customer bought before any of it came back, over every line type, so a reader can reconcile
the book against the extract's published sales figure and see the returns and the
non-merchandise lines that separate the two.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402

from cip.config import Paths  # noqa: E402
from cip.warehouse import duck as fact_duck  # noqa: E402

ZERO = Decimal("0.0000")


def fact_paths(data_dir: str) -> Paths:
    """The fact warehouse for a data root, the same layout scripts/load.py writes."""
    root = Path(data_dir)
    return Paths(root=root, landing=root / "landing", warehouse=root / "warehouse")


def sales_by_customer(data_dir: str, as_of: date) -> dict[str, Decimal]:
    """What each customer bought up to ``as_of``, before returns, over every line type.

    Sale facts only, so a credit does not net the sale it reverses, and every line type,
    so postage and adjustments are counted here even though they are held out of product
    revenue. This is the figure the extract's published revenue reconciles to.
    """
    con = fact_duck.connect(fact_paths(data_dir))
    try:
        rows = con.execute(
            "SELECT customer_key, CAST(coalesce(sum(line_revenue), 0) AS DECIMAL(18,4)) "
            "FROM fact_current WHERE customer_key IS NOT NULL AND fact_kind = 'sale' "
            "AND is_price_valid AND business_date <= ? GROUP BY 1",
            [as_of],
        ).fetchall()
    finally:
        con.close()
    return {key: value for key, value in rows}


def source_key(customer_id: str) -> str:
    """The warehouse's customer key behind an app-tier surrogate id."""
    return customer_id[4:] if customer_id.startswith("cid_") else customer_id


def write_csv(path: Path, header: list[str], rows: list[tuple]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)
    return len(rows)


def segment_key(segment: str) -> str:
    return (segment or "").strip().lower().replace(" ", "_")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(ROOT / "data" / "warehouse" / "state.duckdb"))
    parser.add_argument("--out", default=str(ROOT / "exports" / "powerbi"))
    parser.add_argument(
        "--data-dir",
        default=str(ROOT / "data"),
        help="root the fact warehouse hangs off (default: data/)",
    )
    args = parser.parse_args(argv)
    database = duckdb.connect(args.db, read_only=True)
    out = Path(args.out)

    profiles = database.execute(
        "select customer_id, as_of, country, first_order_date, last_order_date, recency_days,"
        " frequency_orders, monetary_net, units, distinct_products, active_months,"
        " avg_order_value, return_rate, feature_set_version, run_id"
        " from customer_profile order by as_of, customer_id"
    ).fetchall()
    scores = database.execute(
        "select customer_id, as_of, metric, value, percentile, unit, model_version, run_id"
        " from customer_score order by as_of, customer_id, metric"
    ).fetchall()
    memberships = database.execute(
        "select customer_id, segment, segment_version, as_of, is_current, run_id"
        " from segment_membership order by as_of, customer_id"
    ).fetchall()
    definitions = database.execute(
        "select segment_version, name, rules_hash, as_of from segment_definition"
    ).fetchall()
    freshness = database.execute(
        "select dataset, as_of, refreshed_at, run_id, model_version, feature_set_version,"
        " sla_hours, row_count from data_freshness order by dataset"
    ).fetchall()

    # metric name -> column suffix, pivoted so a report author gets one column per score
    pivoted: dict[tuple[str, date], dict[str, float]] = {}
    percentiles: dict[tuple[str, date], dict[str, float]] = {}
    units: dict[str, str] = {}
    for customer_id, as_of, metric, value, percentile, unit, _model, _run in scores:
        pivoted.setdefault((customer_id, as_of), {})[metric] = value
        percentiles.setdefault((customer_id, as_of), {})[metric] = percentile
        units.setdefault(metric, unit or "")

    segment_by_customer: dict[tuple[str, date], str] = {}
    for customer_id, segment, _version, as_of, _current, _run in memberships:
        segment_by_customer[(customer_id, as_of)] = segment

    # ---- dim_customer -------------------------------------------------------
    customers: dict[str, tuple] = {}
    for customer_id, as_of, country, first_order, last_order, *_rest in profiles:
        existing = customers.get(customer_id)
        if existing is None:
            customers[customer_id] = (customer_id, country, first_order, last_order)
        else:
            customers[customer_id] = (
                customer_id,
                existing[1],
                min(filter(None, [existing[2], first_order])),
                max(filter(None, [existing[3], last_order])),
            )
    n = write_csv(
        out / "dim_customer.csv",
        ["customer_key", "country", "first_order_date", "last_order_date"],
        sorted(customers.values()),
    )
    print(f"dim_customer.csv            {n:>6} rows")

    # ---- dim_segment --------------------------------------------------------
    segment_rows: dict[str, tuple] = {}
    for _customer_id, segment, version, _as_of, _current, _run in memberships:
        segment_rows.setdefault(segment, (segment_key(segment), segment, version))
    for version, name, rules_hash, _as_of in definitions:
        for segment, (_key, _name, seg_version) in list(segment_rows.items()):
            if seg_version == version:
                segment_rows[segment] = (segment_key(segment), segment, f"{version}/{rules_hash}")
    n = write_csv(
        out / "dim_segment.csv",
        ["segment_key", "segment", "segment_version"],
        sorted(segment_rows.values()),
    )
    print(f"dim_segment.csv             {n:>6} rows")

    # ---- dim_scoring_run ----------------------------------------------------
    runs: dict[str, tuple] = {}
    for _cid, as_of, _country, _f, _l, *_rest in profiles:
        run_id = _rest[-1]
        runs.setdefault(run_id, (run_id, as_of, _rest[-2], len([p for p in profiles if p[-1] == run_id])))
    run_rows = []
    for dataset, as_of, refreshed_at, run_id, model_version, feature_set_version, sla_hours, row_count in freshness:
        runs.setdefault(
            run_id,
            (run_id, as_of, feature_set_version, row_count),
        )
    for run_id, (rid, as_of, feature_set_version, customers_scored) in runs.items():
        model_version = next((row[4] for row in freshness if row[3] == run_id), "")
        run_rows.append((rid, as_of, model_version, feature_set_version, customers_scored))
    n = write_csv(
        out / "dim_scoring_run.csv",
        ["run_key", "as_of", "model_version", "feature_set_version", "customers_scored"],
        sorted(run_rows),
    )
    print(f"dim_scoring_run.csv         {n:>6} rows")

    # ---- dim_metric ---------------------------------------------------------
    metric_rows = [
        (metric, units.get(metric, ""), "score" if metric.startswith("rfm") else "measure")
        for metric in sorted(units)
    ]
    n = write_csv(out / "dim_metric.csv", ["metric_key", "metric", "unit", "kind"], metric_rows)
    print(f"dim_metric.csv              {n:>6} rows")

    # ---- dim_date -----------------------------------------------------------
    dates: list[date] = []
    for row in profiles:
        for value in (row[1], row[3], row[4]):
            if isinstance(value, date):
                dates.append(value)
    start, end = min(dates), max(dates)
    calendar = []
    day = start
    while day <= end:
        calendar.append(
            (
                int(day.strftime("%Y%m%d")),
                day.isoformat(),
                day.year,
                day.month,
                day.strftime("%B"),
                f"{day.year}-Q{(day.month - 1) // 3 + 1}",
                day.strftime("%a"),
            )
        )
        day += timedelta(days=1)
    n = write_csv(
        out / "dim_date.csv",
        ["date_key", "date", "year", "month", "month_name", "quarter", "weekday"],
        calendar,
    )
    print(f"dim_date.csv                {n:>6} rows")

    # ---- fact_customer_score ------------------------------------------------
    sales_cache: dict[date, dict[str, Decimal]] = {}
    fact = []
    for row in profiles:
        (
            customer_id, as_of, _country, _first, _last, recency, frequency, monetary,
            units_sold, products, active_months, aov, return_rate, feature_set_version, run_id,
        ) = row
        metrics = pivoted.get((customer_id, as_of), {})
        percentile = percentiles.get((customer_id, as_of), {})
        if as_of not in sales_cache:
            sales_cache[as_of] = sales_by_customer(args.data_dir, as_of)
        sales = sales_cache[as_of].get(source_key(customer_id), ZERO)
        fact.append(
            (
                customer_id,
                run_id,
                segment_key(segment_by_customer.get((customer_id, as_of), "")),
                int(as_of.strftime("%Y%m%d")),
                feature_set_version,
                metrics.get("rfm_score"),
                percentile.get("monetary_net"),
                recency,
                frequency,
                monetary,
                sales,
                units_sold,
                products,
                active_months,
                aov,
                return_rate,
            )
        )
    n = write_csv(
        out / "fact_customer_score.csv",
        [
            "customer_key", "run_key", "segment_key", "date_key", "feature_set_version",
            "rfm_score", "monetary_percentile", "recency_days", "frequency_orders", "monetary_net",
            "monetary_sales", "units", "distinct_products", "active_months", "avg_order_value",
            "return_rate",
        ],
        fact,
    )
    print(f"fact_customer_score.csv     {n:>6} rows")

    # ---- fact_customer_activity ---------------------------------------------
    # The 20 most recent product lines per customer, as the 360 view reads them.
    # A second fact table at a different grain: one row per customer per line,
    # not one row per customer. It joins to dim_customer and dim_date and to
    # nothing else; joining it to the score fact multiplies both.
    activity = database.execute(
        "select customer_id, seq, fact_id, invoice_no, business_date, fact_kind, stock_code,"
        " description, quantity, line_revenue, run_id"
        " from customer_recent_activity order by customer_id, seq"
    ).fetchall()
    lines = []
    for (
        customer_id,
        seq,
        fact_id,
        invoice_no,
        business_date,
        fact_kind,
        stock_code,
        description,
        quantity,
        line_revenue,
        run_id,
    ) in activity:
        day = business_date.date() if hasattr(business_date, "date") else business_date
        lines.append(
            (
                customer_id,
                run_id,
                int(day.strftime("%Y%m%d")),
                seq,
                fact_id,
                invoice_no,
                day.isoformat(),
                fact_kind,
                stock_code,
                description,
                quantity,
                line_revenue,
            )
        )
    n = write_csv(
        out / "fact_customer_activity.csv",
        [
            "customer_key", "run_key", "date_key", "seq", "fact_id", "invoice_no",
            "business_date", "fact_kind", "stock_code", "description", "quantity",
            "line_revenue",
        ],
        lines,
    )
    print(f"fact_customer_activity.csv  {n:>6} rows")

    database.close()
    print(f"\nwritten to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
