# Power BI: the star schema, and how to load it

This is a route to a real `.pbix`, not a `.pbix`. The repository ships the data shaped for
Power BI and the instructions to build the report; the report file itself has to be built and
saved in Power BI Desktop, on Windows, because a `.pbix` is a binary container that only that
application writes. Anyone who tells you otherwise is handing you a file that will not open.

What is here:

```
exports/powerbi/
  fact_customer_score.csv    the fact table
  dim_customer.csv
  dim_segment.csv
  dim_scoring_run.csv
  dim_metric.csv
  dim_date.csv
```

Regenerate the folder from the same read models the interface reads:

```
python scripts/dev_server.py --root . --port 8099    # seeds data/warehouse/state.duckdb
python scripts/export_powerbi.py                     # writes exports/powerbi
```

The first command starts the development server; it is the thing that builds the warehouse
from the fixtures. Stop it once the export has run. In a deployment, point
`scripts/export_powerbi.py --db` at the warehouse the worker writes and only the SQL in the
script changes.

## Grain

**`fact_customer_score` is one row per customer per scoring run.** A customer scored in three
runs has three rows, one per run. Nothing is aggregated on the way out: the segment totals on
the Segment explorer are sums of exactly these rows, so a number in Power BI and a number in
the interface are the same number arrived at the same way.

Columns: the RFM score, the monetary percentile, recency, frequency, net monetary value,
units, distinct products, active months, average order value, return rate, plus the three
foreign keys and the feature-set version that produced the row.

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

In Power BI's Model view, create four many-to-one, single-direction relationships from the
fact table to `dim_customer`, `dim_segment`, `dim_scoring_run` and `dim_date`. Mark
`dim_date` as the date table. `dim_metric` is a documentation table: it is not joined, because
the fact table is already wide, and joining it would multiply rows.

## Loading it

1. Open Power BI Desktop. **Get data → Text/CSV**, pick each file in `exports/powerbi`, and
   choose **Transform Data** rather than Load on the first one so you can set types once.
2. Set `date_key` to Whole Number in the fact table and to Whole Number in `dim_date`;
   `dim_date[date]` to Date; every money column to Fixed Decimal Number; `return_rate` and
   `monetary_percentile` to Decimal Number.
3. **Close & Apply**, then open Model view and create the four relationships above.
4. Right-click `dim_date` → **Mark as date table** → `date`.

Alternatively use **Get data → Folder** on `exports/powerbi` and expand; the CSV route is
fewer clicks and gives you the type control you need on the first pass.

## Measures worth writing first

```dax
Customers scored = DISTINCTCOUNT ( fact_customer_score[customer_key] )

Net revenue = SUM ( fact_customer_score[monetary_net] )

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

- The export carries one run. With one run in the file, a trend line over `dim_date` is a
  single point, and Power BI will draw it as a dot. That is honest: the fixtures hold one
  scoring run, and a line needs two.
- `monetary_percentile` is the percentile of net monetary value within the run. It is not a
  probability and it is not a forecast.
- There is no campaign, cost or incremental-revenue column here. Campaign simulation is
  computed by the service from assumptions the user enters, not stored per customer, so it
  has no place in this fact table.
