# ADR 0001: Postgres for identity and state, Parquet over DuckDB for facts

Status: accepted
Date: 2026-12-07

## Context

The platform answers four query shapes over 1,033,036 facts and 5,876 customer
snapshots:

1. **Customer lookup**, one customer, one `as_of`. On the request path.
2. **Segment drill-down**, the top 50 customers in one segment. On the request
   path.
3. **Cohort matrix**, first purchase month against months since, 325 cells.
4. **Full rescore**, every customer, every metric, one pass over all facts.

Shapes 1 and 2 are small, indexed reads that must stay in the low milliseconds
while other work happens. Shapes 3 and 4 scan the whole fact table and must not
contend with them.

The constraint that decided the split is not speed. It is that facts are
append-only and rebuildable from the raw extract, while customer state and
snapshots are mutable, must be written transactionally, and are read by
concurrent requests. A single-writer columnar file and a multi-reader
transactional table have different failure modes, and putting both kinds of data
in one of them means compromising one.

## Measurements

Both engines were measured on the same data, on the same machine, five runs
after a warm-up, median reported. `scripts/bench.py`; raw results in
`docs/bench/bench-duck.json` and `docs/bench/bench-postgres.json`.

| query | Postgres 16 | DuckDB 1.5 over Parquet | rows |
| --- | --- | --- | --- |
| customer lookup | **0.35 ms** | 0.69 ms | 1 |
| segment drill-down (50) | **0.71 ms** | 1.44 ms | 50 |
| segment summary | 1.33 ms | **0.85 ms** | 10 |
| cohort matrix | **368 ms** (mirrored table) | 690 ms (Parquet) | 325 |
| full rescore | **744 ms** (mirrored table) | 837 ms (Parquet) | 5,876 |

Cost of the Postgres option for the fact table, measured, not estimated:

| | Parquet + DuckDB | Postgres |
| --- | --- | --- |
| fact storage (1,033,036 rows) | 45 MB (26 columns) | 97 MB (10 columns, mirrored) |
| load time | 0 (it is the fact table) | 20.05 s to mirror |
| second copy to keep in sync | no | yes |

The DuckDB numbers include opening a connection and reading Parquet metadata on
every call; the Postgres numbers do not include the mirror load, because that is
a one-time cost per rebuild.

## Decision

**Postgres owns identity, state and snapshots.** `dim_customer`, `invoice`,
`customer_state`, `customer_product_state`, `customer_month_state`,
`fact_link`, `feature_snapshot`, and the load bookkeeping (`load_batch`,
`job_run`, `transform_stat`). These are small, mutable, transactional, and read
by concurrent requests.

**Parquet owns facts.** `fact` is written as one Parquet partition per business
month under `warehouse/facts/`, queried by DuckDB. Append-only, rebuildable from
the raw extract, cheap to copy, and scanned only by jobs that are allowed to take
a second.

**Snapshots are the contract between them.** A request never scans facts. It
reads `feature_snapshot` by `(customer_key, as_of, feature_set_version)` in
Postgres. Facts are scanned only to build the next snapshot, or by an analytical
query that has already accepted a scan.

## Why not put facts in Postgres, given the scan numbers favour it

The mirrored table is faster on both scans, by 1.1x on the rescore and 1.9x on
the cohort. That is real, and it is not enough to justify the copy:

- The mirror is 97 MB for 10 of the 26 columns. The full fact table in Postgres
  would be several hundred MB, rewritten on every load, on the same disk and the
  same write-ahead log as the transactional tables that requests depend on.
- It would be a second copy of data that already exists, with its own way of
  going stale. The Parquet files *are* the fact table; the mirror would be a
  cache nobody owns.
- 744 ms and 690 ms are both off the request path. The difference between them
  does not change what the product can do.

Revisit this if a rescore ever has to run inside a request. Then the mirror is
the answer, and the numbers above say what it costs.

## Consequences

- Two engines in one process. `cip.storage.Store` hides the difference behind
  `placeholder`, `query_df` and `copy_df`; SQL that must run on both avoids
  engine-specific functions (see `cip/queries/product.py`, where the cohort
  period is computed with `date_part` arithmetic rather than DuckDB's
  `date_diff`).
- Tests run on DuckDB alone. Only the Postgres path is gated behind
  `ORA_TEST_DATABASE_URL`, because it is the only place the engines differ in a
  way that can break a load: how a DataFrame crosses the wire (COPY, NULLs,
  `Decimal`, dates).
- Money crosses that boundary as `Decimal` quantised to 4 places and is cast
  explicitly in SQL. Without that, the two feature modes disagree in the last
  digit and the equality test fails for a reason that has nothing to do with
  incremental logic.
