#!/usr/bin/env python
"""Measure the four query shapes on the real data, on both storage options.

    python scripts/bench.py --as-of 2011-12-09 --out docs/bench-postgres.json

The point is that the numbers in the ADR are measurements, not adjectives. Each
query runs five times after a warm-up and the median is reported. The benchmark
mirrors the fact table into the state database so the Postgres-only option is
measured on identical data rather than argued about.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cip.config import FEATURE_SET_VERSION, paths as default_paths  # noqa: E402
from cip.features import snapshots  # noqa: E402
from cip.queries import product  # noqa: E402
from cip.storage.store import open_store  # noqa: E402
from cip.warehouse import duck  # noqa: E402

RUNS = 5


def timeit(fn, runs: int = RUNS) -> dict:
    fn()  # warm
    samples = []
    for _ in range(runs):
        started = time.perf_counter()
        result = fn()
        samples.append((time.perf_counter() - started) * 1000)
    return {
        "median_ms": round(statistics.median(samples), 2),
        "min_ms": round(min(samples), 2),
        "max_ms": round(max(samples), 2),
        "rows": int(len(result)) if hasattr(result, "__len__") else None,
    }


def mirror_facts(paths, store) -> dict:
    """Copy the fact table into the state database, in batches.

    Only the columns the four queries need, because the benchmark is measuring
    the query shapes and not the cost of moving data once.
    """
    con = duck.connect(paths)
    started = time.perf_counter()
    store.execute("DROP TABLE IF EXISTS fact_mirror")
    store.execute(
        "CREATE TABLE fact_mirror ("
        "customer_key TEXT, invoice_no TEXT, stock_code TEXT, fact_kind TEXT, "
        "business_date DATE, business_month TEXT, quantity BIGINT, "
        "line_revenue NUMERIC(18,4), is_product BOOLEAN, is_price_valid BOOLEAN)"
    )
    months = [
        row[0]
        for row in con.execute(
            "SELECT DISTINCT business_month FROM fact_current ORDER BY 1"
        ).fetchall()
    ]
    total = 0
    for month in months:
        frame = con.execute(
            "SELECT customer_key, invoice_no, stock_code, fact_kind, business_date, "
            "business_month, quantity, line_revenue, is_product, is_price_valid "
            "FROM fact_current WHERE business_month = ?",
            [month],
        ).fetch_df()
        total += store.copy_df(
            "fact_mirror",
            frame,
            [
                "customer_key",
                "invoice_no",
                "stock_code",
                "fact_kind",
                "business_date",
                "business_month",
                "quantity",
                "line_revenue",
                "is_product",
                "is_price_valid",
            ],
        )
    con.close()
    store.execute(
        "CREATE INDEX IF NOT EXISTS fact_mirror_customer ON fact_mirror (customer_key)"
    )
    return {"rows": total, "load_ms": round((time.perf_counter() - started) * 1000, 1)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default="2011-12-09")
    parser.add_argument("--out", required=True)
    parser.add_argument("--skip-mirror", action="store_true")
    args = parser.parse_args(argv)

    as_of = date.fromisoformat(args.as_of)
    p = default_paths()
    store = open_store(p)
    engine = store.engine

    existing = store.query_df(
        "SELECT count(*) AS n FROM feature_snapshot WHERE as_of = "
        + store.placeholder
        + " AND feature_set_version = "
        + store.placeholder,
        [as_of, FEATURE_SET_VERSION],
    ).iloc[0]["n"]
    if not existing:
        print(f"building snapshot at {as_of} ...", flush=True)
        snapshots.snapshot(p, store, as_of, mode="full")

    sample = store.query_df(
        "SELECT customer_key, segment FROM feature_snapshot WHERE as_of = "
        + store.placeholder
        + " AND feature_set_version = "
        + store.placeholder
        + " ORDER BY monetary_net DESC LIMIT 1",
        [as_of, FEATURE_SET_VERSION],
    ).iloc[0]

    results: dict = {"engine": engine, "as_of": str(as_of), "queries": {}}

    results["queries"]["customer_lookup"] = timeit(
        lambda: product.customer_lookup(store, sample["customer_key"], as_of)
    )
    results["queries"]["segment_drilldown"] = timeit(
        lambda: product.segment_drilldown(store, sample["segment"], as_of, limit=50)
    )
    results["queries"]["segment_summary"] = timeit(
        lambda: product.segment_summary(store, as_of)
    )
    results["queries"]["cohort_matrix_parquet"] = timeit(
        lambda: product.cohort_matrix(p, as_of)
    )
    results["queries"]["full_rescore_parquet"] = timeit(
        lambda: product.full_rescore(p, as_of)
    )

    if not args.skip_mirror:
        print("mirroring facts into the state database ...", flush=True)
        results["mirror"] = mirror_facts(p, store)
        results["queries"]["cohort_matrix_table"] = timeit(
            lambda: product.cohort_matrix_from_table(store, as_of)
        )
        results["queries"]["full_rescore_table"] = timeit(
            lambda: product.full_rescore_from_table(store, as_of)
        )

    Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
