# Read models from the real load

Everything here was dumped from `data/warehouse/state.duckdb` and the fact Parquet after a
real load of the UCI Online Retail II workbook on 2026-12-07. `src/api/mock/dataset.ts` is the
only reader: it types these files and the modules beside it serve the screens from them. No
number on a screen is written by hand in TypeScript, and no file here is edited by hand.

| | |
| --- | --- |
| Source rows | 1,067,371 |
| Facts written | 1,033,036 |
| Business window | 2009-12-01 to 2011-12-09 (25 months, last one partial: 9 of 31 days) |
| Customers in the book | 5,876 |
| Scoring run | `run-bootstrap-0001`, as_of 2011-12-09, `rfm-rules-1`, feature set `fs1` |
| Segment version | `rfm:fs1`, rules hash `a20a20b1...408afabc` |
| Quality checks | 16 passed, 0 failed, 0 skipped |

Money is a decimal string in every file, exactly as the warehouse holds it (four decimal
places, no rounding). Dates are ISO. Nothing is rounded, scaled or interpolated.

## Files

**`segments.json`** (10 rows). One row per segment, straight out of `segment_daily`:
`as_of`, `segment_version`, `segment`, `customers`, `revenue_net`, `avg_order_value`, `run_id`,
`computed_at`, plus a `revenue_share` computed here as revenue over the book's total. The
top level carries `total_customers` and `total_revenue_net`. `derived_from_facts.by_segment`
adds each segment's non-merchandise sales, which `segment_daily` does not store.

**`cohorts.json`** (25 cohorts, 325 cells, 25 pooled periods). `cells[]` is
`{cohort_month, period, customers}` from `cip.queries.product.COHORT_SQL`: a customer is
retained in period p when they have a product sale in the p-th month after their first one.
`cohorts[]` gives each cohort's size. `pooled[]` gives `{period, at_risk, retained,
retention}` where at_risk is the number of customers in cohorts that can still be observed at
that period, so the headline is weighted rather than a mean of columns. `partial_month` says
the last month covers 9 of 31 days; the counts are raw, not scaled to a full month.

**`revenue.json`** (25 months). Per month: `sales` (every sale line, all line types),
`product_sales`, `returns_product` (negative), `net` (product lines with returns netted),
`non_product_sales`, `customers`, `invoices`, `facts`, `partial`. `totals` is the whole
window: sales 17,374,804.27, product sales 17,068,567.97, returns -709,953.43, net
16,358,614.54.

**`health.json`**. `load_batch` (batch id, source sha256, rows read, facts written, business
range), `job_runs`, `feature_runs` (mode, customers, duration), `freshness` (one row per
materialised dataset with its run id and row count), `transform_stats` (the ten transforms
with rows in, rows out, dropped, flagged), and `quality_checks` (all 16, with headline,
expected value and detail).

**`runs.json`**. The segment definition with its rules hash, the scoring runs with their
score row counts, and the metrics the scorer emits.

**`customers.json`** (5,876 rows, all of them). One row per customer: identity and country,
first and last order date, recency, frequency, `monetary_net`, `monetary_sales`,
`monetary_gross`, `credit_value`, `credit_lines`, units, distinct products, active months,
average order value, return rate, tenure, the two 90-day revenue windows and their ratio, the
three RFM sub-scores and the combined score, `monetary_percentile`, the segment, when they
entered it, and the run and feature-set version that produced the row. `totals` at the top:
net 16,358,614.54, sales 17,331,255.98 (the difference to `revenue.json` is the 26 customers
who bought only non-merchandise and so have no row here).

## What the mock had that the read models do not

- **`value90`** (p10/p50/p90 expected 90-day value per customer and per segment). There is no
  lifetime-value model in the warehouse, so there is nothing to serve. `trend_ratio` is the
  only forward-looking column and it is null when a customer has no prior 90-day window.
- **`changeVsPrevRun`** per segment. One scoring run, so there is no previous run to diff.
- **`confidence`** flags (`catch-all`, `small-sample`). No such field; `segment_definition`
  carries the rules hash so a definition can be pinned instead.
- **Forecast band, scenario points, retired SARIMAX series.** No model output is stored.
  `revenue.json` holds actuals only.
- **Censored cohort cells.** The mock scaled the partial month to a full month and marked the
  cell. The real cells are raw counts with a `partial_month` note; presenting them is a
  frontend decision, not something baked into the data.
- **`singleInvoiceShare`.** Derivable from `customers.json` as the share with
  `frequency_orders == 1`.
- The mock's window is 2024-12 to 2026-12. The real window is 2009-12 to 2011-12.
- The mock's segment ids are `champions`, `loyal`, `potential-loyalists`, `new-customers`,
  `promising`, `at-risk-high`, `at-risk-low`, `lost`, `hibernating`, `needs-attention`. The
  real taxonomy is `champions`, `loyal`, `potential_loyalist`, `new`, `promising`,
  `need_attention`, `cannot_lose`, `at_risk`, `at_risk_low_value`, `hibernating`.

## What the read models have that the mock did not

- `segment_version` and `rules_hash` on the definition, `entered_at` and `is_current` on the
  membership.
- `monetary_sales` next to `monetary_net`, plus `monetary_gross`, `credit_value`,
  `credit_lines`, `return_rate`, `units`, `distinct_products`, `active_months`, `tenure_days`,
  `revenue_last_90d`, `revenue_prior_90d`, `trend_ratio`.
- The RFM sub-scores separately (`rfm_recency_score`, `rfm_frequency_score`,
  `rfm_monetary_score`) and the population percentile of net value.
- The load's own provenance: source sha256, ten transform stats, four freshness rows, the
  feature run's duration, and the 16 quality checks.
- Real customer ids (`cid_C12346`), countries, and first and last order dates.

## Not in this folder

`customer_recent_activity` (103,773 rows, the 20 most recent lines per customer) is in the
state database and was left out because of its size. `audience`, `audience_member`,
`watchlist`, `campaign_simulation` and `audit_event` are empty: no user has acted on this
warehouse yet.

## Attribution

The transactions behind these read models are the **Online Retail II** dataset from the UCI
Machine Learning Repository (dataset 502), by Daqing Chen, licensed
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), DOI
[10.24432/C5CG6D](https://doi.org/10.24432/C5CG6D):
<https://archive.ics.uci.edu/dataset/502/online+retail+ii>

Everything in this folder is derived from it: cleaned, typed, deduplicated and aggregated into
the segment, cohort, revenue, retention and value read models the demo serves. Those changes are
this project's, not the authors', and the authors do not endorse this use.
