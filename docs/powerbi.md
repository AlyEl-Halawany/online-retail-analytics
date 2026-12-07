# Power BI: the star schema, and how to load it

This is a route to a real `.pbix`, not a `.pbix`. The repository ships the data shaped for
Power BI and the instructions to build the report; the report file itself has to be built and
saved in Power BI Desktop, on Windows, because a `.pbix` is a binary container that only that
application writes. Anyone who tells you otherwise is handing you a file that will not open.

What is here:

```
exports/powerbi/
  fact_customer_score.csv    the fact table: one row per customer per scoring run
  fact_customer_activity.csv the customer 360: one row per customer per recent line
  dim_customer.csv
  dim_segment.csv
  dim_scoring_run.csv
  dim_metric.csv
  dim_date.csv
```

Regenerate the folder from the same read models the interface reads:

```
python scripts/load.py --source data/raw/online_retail_II.xlsx   # land, transform, write facts
# submit a rescore for the last business date; it writes customer_profile, customer_score
# and segment_daily. POST /jobs {"kind": "rescore", "as_of": "2011-12-09"} and let the
# worker run it, or run the queued job with `python -m worker --once`.
python scripts/export_powerbi.py                                  # writes exports/powerbi
```

The export reads `data/warehouse/state.duckdb` (override with `--db`) and the fact Parquet
under `data/warehouse/facts` (override with `--data-dir`), so it can be pointed at whatever
warehouse the worker wrote. Do not build this folder with `scripts/dev_server.py`: it seeds
the service's test fixtures, which is where the eight-row version of these CSVs came from.

## Grain

**`fact_customer_score` is one row per customer per scoring run.** A customer scored in three
runs has three rows, one per run. Nothing is aggregated on the way out: the segment totals on
the Segment explorer are sums of exactly these rows, so a number in Power BI and a number in
the interface are the same number arrived at the same way.

Columns: the RFM score, the monetary percentile, recency, frequency, net monetary value,
sales before returns, units, distinct products, active months, average order value, return
rate, plus the three foreign keys and the feature-set version that produced the row.
`monetary_net` is what the service calls net revenue and what the segment totals sum to.
`monetary_sales` is the same customer's revenue before returns, over every line type, and it
is there so the book can be reconciled against the extract's published sales figure.

## Keys and relationships

| Table | Key | Notes |
| --- | --- | --- |
| `fact_customer_score` | `customer_key` + `run_key` | the grain; unique together |
| `fact_customer_score` | `segment_key` | the segment the customer was in at that run |
| `fact_customer_score` | `date_key` | the run's as-of date, `YYYYMMDD` |
| `dim_customer` | `customer_key` | one row per customer |
| `dim_segment` | `segment_key` | slug of the segment name |
| `dim_scoring_run` | `run_key` | run id, with its model and feature-set versions |
| `dim_metric` | `metric_key` | what each measure is and its unit |
| `dim_date` | `date_key` | one row per calendar day between the first and last date in the data |
| `fact_customer_activity` | `customer_key` + `seq` | the grain of the second fact table; unique together |

In Power BI's Model view, create four many-to-one, single-direction relationships from
`fact_customer_score` to `dim_customer`, `dim_segment`, `dim_scoring_run` and `dim_date`. Add
two more from `fact_customer_activity` to `dim_customer` and `dim_date`, and none to
`dim_segment` or `dim_scoring_run`, which it does not carry. Mark `dim_date` as the date
table. `dim_metric` is a documentation table: it is not joined, because the fact table is
already wide, and joining it would multiply rows.

## The second fact table: recent activity

**`fact_customer_activity` is one row per customer per recent line**, at most twenty per
customer: the 20 most recent product lines by business date, invoice and line number, which is
what the customer 360 page shows under recent activity. It holds 103,773 rows across 5,876
customers, because a customer with fewer than twenty lines has fewer rows.

Columns: `customer_key`, `run_key`, `date_key` (YYYYMMDD of the line), `seq` (1 is the most
recent line for that customer), `fact_id` (the warehouse fact id, stable across runs),
`invoice_no`, `business_date`, `fact_kind` (`sale` or `credit`), `stock_code`, `description`,
`quantity`, `line_revenue`.

Keys: `customer_key` + `seq` is unique. Join it to `dim_customer` and `dim_date` and to
nothing else. Do not join it to `fact_customer_score`: both carry `customer_key`, so a direct
relationship would multiply every score row by up to twenty lines. Keep them on separate
pages, or put `dim_customer` between them.

It is a sample of recent lines, not a ledger. Its `line_revenue` sums to GBP 2,483,491.40,
which is not revenue: it holds at most twenty lines per customer and it includes credit lines
with negative revenue. Revenue comes from `fact_customer_score` and nowhere else.

## Loading it

1. Open Power BI Desktop. **Get data → Text/CSV**, pick each file in `exports/powerbi`, and
   choose **Transform Data** rather than Load on the first one so you can set types once.
2. Set `date_key` to Whole Number in the fact table and to Whole Number in `dim_date`;
   `dim_date[date]` to Date; every money column to Fixed Decimal Number; `return_rate` and
   `monetary_percentile` to Decimal Number.
3. **Close & Apply**, then open Model view and create the six relationships above.
4. Right-click `dim_date` → **Mark as date table** → `date`.

Alternatively use **Get data → Folder** on `exports/powerbi` and expand; the CSV route is
fewer clicks and gives you the type control you need on the first pass.

## Measures worth writing first

```dax
Customers scored = DISTINCTCOUNT ( fact_customer_score[customer_key] )

Net revenue = SUM ( fact_customer_score[monetary_net] )

Sales before returns = SUM ( fact_customer_score[monetary_sales] )

Returns and non-merchandise = [Sales before returns] - [Net revenue]

Revenue per customer =
DIVIDE ( [Net revenue], [Customers scored] )

Average recency days = AVERAGE ( fact_customer_score[recency_days] )

Share of revenue =
DIVIDE (
    [Net revenue],
    CALCULATE ( [Net revenue], ALLSELECTED ( dim_segment ) )
)
```

The last one is the share of the whole book, not of the current filter, which is what the
interface shows next to each segment's revenue.

## Rebuilding the same report

A page per question, in the interface's order:

- **Segments.** A table visual: `dim_segment[segment]` rows, with `[Customers scored]`,
  `[Net revenue]`, `[Share of revenue]`, average recency, average order value. Add a slicer
  on `dim_segment[segment]` and a bar chart of revenue by segment. Do not add a pie: the
  segments differ by two orders of magnitude and a pie hides that.
- **Customer book.** A table with `dim_customer[customer_key]`, segment, recency, frequency,
  monetary value. Add a card visual per measure if you want the headline figures the
  interface puts across the top.
- **Revenue over time.** A line chart with `dim_date[date]` on the axis and `[Net revenue]`.
- **Health.** A table from `dim_scoring_run` plus a card for the latest `as_of`.

Two things the interface shows that this export cannot: the revenue band on the trend, and
the cohort triangle with its censored cells. The band needs the interval columns the service
publishes for the scenario only, and the triangle needs `cohort_cell`, which is a second fact
table at a different grain (one row per as-of, cohort month and period). Adding it would make
this a two-fact model. It is deliberately left out rather than flattened into the customer
fact, because a cohort cell is not a customer row and pretending it is would produce a
retention number nobody could defend.

## What the numbers do not support

**Three revenue figures, one set of facts.** The warehouse reports revenue at three scopes,
and each one is the row below it with something taken away:

| Scope | Facts | Customers | Sales | Returns | Adjustments | Net |
| --- | --- | --- | --- | --- | --- | --- |
| Every fact in the warehouse | 1,033,036 | 5,942 identified, plus 235,151 facts with no customer id | 20,465,198.39 | -1,462,050.61 | -147,614.08 | 18,855,533.70 |
| Identified customers only | 797,885 | 5,942 | 17,374,804.27 | -1,084,812.98 | 0.00 | 16,289,991.29 |
| Identified customers, product lines only: the customer book | 794,223 | 5,876 | 17,068,567.97 | -709,953.43 | 0.00 | 16,358,614.54 |

The second row drops the 235,151 facts that carry no customer id, which is walk-in demand the
platform cannot attribute: 3,090,394.12 of sales, 377,237.63 of returns and all 147,614.08 of
the adjustments leave with them. The third row drops the non-merchandise lines, postage,
manual adjustments, fees and discounts: 306,236.30 of sales and 374,859.55 of returns, which
raises the net by 68,623.25 because those lines are net negative. Each row satisfies
sales + returns + adjustments = net.

**The product's headline is the book's net, GBP 16,358,614.54**, because it is the only figure
that is net of returns, attributed to a customer, and equal to the sum of the rows the
interface serves. GBP 17,374,804.27 is the same book's sales before returns; GBP 18,855,533.70
is a warehouse control total that includes walk-in demand with no customer.

Inside the file, `monetary_sales` sums to 17,331,255.98 and `monetary_net` to 16,358,614.54.
The GBP 43,548.29 gap between that and the 17,374,804.27 above is the sales of customers who
bought only non-merchandise, so they have no product fact and no row here.

That is also why the book holds 5,876 customers rather than 5,878. 26 customers bought only
postage, fees or adjustments, so they have no product fact and no row; 24 customers have
product facts but no valid sale, so they hold a row with zero sales and a net at or below
zero. 26 customers in the book net below zero, 23 of them from those 24 and 3 whose returns
outgrew their sales. That is a state the earlier analysis could not represent at all: it
deleted cancellations instead of netting them. Customer C12346 is the clearest case in the
file, GBP 77,556.46 of sales and GBP 169.36 of net after a single cancelled order.

`scripts/check.py` pins the first row of that table, not a rival number: 20,465,198.39 gross,
1,462,050.61 of cancellations, 147,614.08 of adjustments, 18,855,533.70 net, and 5,942
customer keys. Two things to read carefully there. Its net is the sum of every fact's line
revenue, so it includes the extract's five negative-price adjustment rows, -158,676.14, which
every revenue measure excludes; on the valid-price convention the same scope nets
19,014,209.84. And 5,942 is the count of identified customer keys, not of customers with a
sale: 5,878 of them ever bought, and that is the figure the earlier analysis published.

**The segments are the platform's rules, not the demo's.** The ten segments in
`dim_segment` are what `cip/features/snapshots.py` produces: champions, loyal,
potential_loyalist, new, promising, need_attention, cannot_lose, at_risk,
at_risk_low_value, hibernating. Names like `lost` and `at-risk-high` appear in the published
demo build and are fixtures; these rules never emit them, so a report built from this export
will not match the demo's counts.

- The export carries one run. With one run in the file, a trend line over `dim_date` is a
  single point, and Power BI will draw it as a dot. That is honest: the load scores one
  as_of, and a line needs two. A second run, written at a later as_of, would fill it in.
- `monetary_percentile` is the percentile of net monetary value within the run. It is not a
  probability and it is not a forecast.
- There is no campaign, cost or incremental-revenue column here. Campaign simulation is
  computed by the service from assumptions the user enters, not stored per customer, so it
  has no place in this fact table.
