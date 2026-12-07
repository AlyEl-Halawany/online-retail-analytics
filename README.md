# Ledger: customer intelligence for a retail book

One product, two halves: a FastAPI service that scores 5,876 customers from two years of
transactions, and a React interface that answers the three questions a retention team
actually asks: who is worth keeping, what an audience is worth, and whether the numbers
on screen can be trusted.

![Segment explorer, dark](web/docs/screenshots/segments-dark-1440.png)

| | |
|---|---|
| Customers scored | 5,876, from 1,033,036 facts written of 1,067,371 source rows |
| Revenue in the book | GBP 17.4M of sales, GBP 16,358,614.54 net of returns, over 25 months (Dec 2009 – Dec 2011) |
| Screens | 10, each with a light and a dark theme, at 1440 and 420 px |
| Tests | 48 frontend unit tests in 4 files (`npm test`), plus the service's own suites. The 4 Playwright end-to-end specs are local only (`npm run e2e`) and two of them still address the old navigation |

The data is UCI's [Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii)
dataset, by Daqing Chen, licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
DOI [10.24432/C5CG6D](https://doi.org/10.24432/C5CG6D). Everything this demo serves is
derived from it; the cleaning and the read models are this project's, and the authors do
not endorse this use.

---

## Run it

**The interface on fixtures**: no database, no service, every screen populated:

```bash
cd web
npm install
npm run dev            # http://localhost:5173
```

The app talks to a typed fixture layer that serves the load's own read models unless
`VITE_API_BASE` is set, so a reviewer with no Postgres still sees the whole product on the real
numbers.

**The service against seeded data**: real endpoints, small dataset:

```bash
pip install -r requirements-platform.txt
python scripts/dev_server.py --port 8099
```

That builds a file-backed DuckDB from the service's own test fixtures, seeds the read
models, and serves the real routers on `http://127.0.0.1:8099`. Point the interface at it:

```bash
cd web
VITE_API_BASE=http://127.0.0.1:8099 \
VITE_API_EMAIL=analyst@example.com \
VITE_API_PASSWORD=correct-horse-battery \
npm run dev
```

The three variables are the whole live configuration: the base URL, and the account the
interface signs in as. Without them the interface serves the mock and every screen works.
With them, a screen whose endpoints the service does not answer says so instead of falling
back to fixtures. `scripts/dev_server.py` prints the accounts it seeded, one per role.

**The whole product against the full extract**, in one command per stage:

```bash
mkdir -p data/raw && unzip online+retail+ii.zip -d data/raw
docker compose up --build
```

That starts Postgres, lands the 1,067,371 raw rows, builds the read models, runs the
check suite, and only then starts the API on `:8000`, the worker, and the interface on
`:5173`. The loader exits non-zero if a check fails, so nothing is served from a load that
did not reconcile. The first account is `analyst@example.com` /
`correct-horse-battery` unless `APP_BOOTSTRAP_EMAIL` and `APP_BOOTSTRAP_PASSWORD` say
otherwise. `docker compose down -v` starts again from nothing.

The no-Docker path below is the one CI runs on every push. The container path is
documented and reviewed, and it has not been run end to end: no Docker daemon was
available where this was built. Treat the container path as the intended route and the
command sequence below as the one that is exercised.

**Without Docker**, the same order, one process per step, on DuckDB and then on Postgres:

```bash
pip install -r requirements-platform.txt -r requirements-api.txt

# 1. land the extract: facts, and nothing else
python scripts/load.py --source data/raw/online_retail_II.xlsx

# 2. populate the read models and create the first account
APP_BOOTSTRAP_EMAIL=analyst@example.com \
APP_BOOTSTRAP_PASSWORD=correct-horse-battery \
python scripts/bootstrap.py                 # --as-of defaults to the latest fact date
                                            # --skip-forecast skips fitting and publishing the forecast

# 3. check it: 20 checks, including the two-paths comparison below
python scripts/check.py

# 4. serve it
uvicorn api.app.main:create_app --factory --port 8000     # API
python -m worker                                          # only when DATABASE_URL is Postgres
cd web && VITE_API_BASE=http://localhost:8000 \
  VITE_API_EMAIL=analyst@example.com \
  VITE_API_PASSWORD=correct-horse-battery npm run dev
```

Those two variables are the ones the compose path sets, so the account is
`analyst@example.com` / `correct-horse-battery` on both routes and step 4 can sign in.
Leave them unset and `scripts/bootstrap.py` creates `admin@example.com` with a generated
password that it prints once, storing only the hash.

Step 2 is the step that did not exist. A load writes facts and stops, so before
`scripts/bootstrap.py` a freshly loaded database served empty segments, empty cohorts and
no customer profiles until someone knew the job kinds and posted them by hand. The script
enqueues `rescore` and then `cohort` through the same job ledger the API uses, waits for
each in this process, fits and publishes the forecast, creates the first account, and
prints what is in every read model. Its exit status is the product's: 0 only when the read
models are populated.

**Static build** for GitHub Pages, served from `/online-retail-analytics/`:

```bash
cd web && npm run build:pages     # writes dist/, including the 404.html fallback
```

### Two paths, one set of numbers

Segments and cohorts are computed twice: once by the foundation (`cip`) for the read
models the product serves, and once by `services/rfm` and `services/cohort` for the
artifacts the analysis quotes. `cip/quality/parity.py` compares them on the same `as_of`
and runs inside `scripts/check.py`, so it is not optional.

On the 2011-12-09 snapshot the cohort matrix agrees exactly: same 5,852 customers, all 325
cells identical. Segments differ by 16 customers of 5,853 (0.27%) because the two
implementations cut quintiles differently, ranking against interpolating. That difference
is pinned in the check, printed with its numbers on every run, and it fails if it grows.

The product keeps the foundation's assignment. Every read model, every historical
`segment_membership` row and every pinned audience is built from it under
`segment_version = rfm:fs1`, so switching would relabel those 16 customers without
changing the version. The service artifact remains the analysis path, and the check is
what stops the two from drifting apart silently.

---

## What is in the repository

| | |
|---|---|
| `api/` | The service: routers, repositories, authorization, the guarded analytical lane, the job ledger, the audit chain |
| `web/` | The interface: React 19, TypeScript strict, CSS Modules over two token layers |
| `cip/` | Ingestion, cleaning and the batch jobs that produce the facts and read models |
| `docs/` | Architecture decisions, the audit that shaped the rebuild, and the screenshots |

`web/DESIGN.md` states the interface's rules  -  one ground, hairlines instead of
containers, monospace for every label and number, no cards, no stat tiles  -  and why each
one is there.

---

## Where this came from

This platform is what the first analysis turned into. The original notebooks and the Dash
dashboard that read them are no longer in the working tree; they are kept, unchanged, at
[`v1-original-analysis`](https://github.com/alyelhalawany/online-retail-analytics/tree/v1-original-analysis)
on the same repository. Everything below is what that work established, now served by the
service and the interface in this tree.

The original analysis reproduces from the tag, which carries its own requirements file,
its notebooks and its dashboard. These commands put its environment in place:

```bash
git clone https://github.com/AlyEl-Halawany/online-retail-analytics.git
cd online-retail-analytics
git checkout v1-original-analysis
pip install -r requirements.txt
```

---

## Analysis

### Revenue is highly concentrated

Clear seasonal spike every Oct–Nov (Christmas gifting demand). Top 20% of customers drive **77% of revenue**. Revenue drops sharply in Jan — inventory and staffing plans need to be set before November, not during it.

---

### RFM Segmentation — who your customers actually are

Each dot is a customer. Position = recency vs frequency. Size = total spend. Colour = segment.

Champions cluster top-left (frequent, recent). The long tail bottom-right is customers who bought once and disappeared — the biggest retention problem.

| Segment | Customers | Revenue | Avg Spend |
|---|---|---|---|
| Champions | 1,297 (22%) | GBP 11.9M (68%) | GBP 9,144 |
| Loyal Customers | 1,754 (30%) | GBP 4.1M (23%) | GBP 2,322 |
| At Risk - Low Value | 915 (16%) | GBP 454K (3%) | GBP 496 |
| Promising | 106 (2%) | GBP 124K (1%) | GBP 1,172 |
| Hibernating | 732 (12%) | GBP 168K (1%) | GBP 229 |

---

### Revenue Forecasting — the model that won the backtest

**The production forecast is the model that won a rolling-origin backtest on this series, and SARIMAX is a candidate that lost it.** The winner is seasonal naive, fitted on the 24 complete months (Dec 2009 – Nov 2011) and scored at every origin from month 12 to month 23 with horizons 1–3.

| Candidate | Backtest MAE | MAPE | h=1 | h=2 | h=3 |
|---|---|---|---|---|---|
| **Seasonal naive** (published) | **GBP 69,595** | **10.1%** | 9.5% | 10.1% | 10.7% |
| Trend + seasonal index | GBP 75,255 | 10.9% | 9.3% | 11.5% | 12.1% |
| Seasonal naive with drift | GBP 78,836 | 11.0% | 9.5% | 11.0% | 12.8% |
| SARIMAX(1,1,1)(1,0,1,12) | - | 98.7% | 67.0% | 96.0% | 133.1% |

**Forecast:** December 2011 GBP 758,024 (80% interval 639,719 – 826,193), January 2012 GBP 578,837 (454,152 – 651,695), February 2012 GBP 499,448 (370,252 – 580,436). The interval is wide because 24 months is a short series: plus or minus 12% at one month, 21% at three.

**Partial month:** December 2011 is nine days of data and is excluded from the fit rather than scaled to a full month; scaling it would assume December's trade is spread evenly across a seasonal peak. It appears in the horizon as a predicted month with the nine observed days shown beside it.

The SARIMAX numbers above are from one origin holding out September–November 2011 (`pipelines/legacy_sarimax.py`), not a rolling-origin backtest, and the design is stated wherever they are shown. The 13.8% and 15.5% holdout figures this section used to quote do not reproduce under the shipped specification on this series. Full reasoning, the rejected alternatives and the caveat: `docs/adr/0003-forecast-model-choice.md`.

---

### Cohort Retention — where customers drop off

Each row = a group of customers acquired in the same month. Values = % who came back.

**The critical finding:** 78.8% of customers never make a second purchase. Month 0 → 1 is the single largest drop in the entire dataset. Customers who survive month 1 tend to stay — retention stabilises at ~18-22% through months 2–12.

---

## Key Findings

| Finding | Number |
|---|---|
| Revenue concentration | Top 20% of customers → 77% of revenue |
| Month 1 retention | Only **21.2%** of customers return after their first purchase |
| Champion avg spend | GBP 9,144 per customer (vs GBP 229 for Hibernating) |
| Seasonal swing | November is GBP 728K above the February baseline |
| At-risk revenue | GBP 4.5M from customers who used to buy but have gone quiet |

---

## What the Data Suggests

**1. Win back lapsing Loyal Customers first.**  
1,754 customers averaged 5.8 orders historically but haven't bought in ~6 months. That's GBP 4.1M in historical spend. A personalised reactivation campaign with a 15% conversion rate recovers ~GBP 350K.

**2. Protect Champions — don't discount them.**  
1,297 customers generate 68% of revenue. They buy without price incentives. Early access and recognition cost far less than replacing them.

**3. Fix the first-purchase drop-off.**  
A 30-day onboarding sequence (welcome → tips at day 7 → recommendation at day 21) targeting the Month 0→1 cliff is the highest-ROI CRM action available. Improving first-to-second purchase conversion from 21% to 30% adds ~500 retained customers per year without any extra acquisition spend.

---

## Stack

**The service** is FastAPI and pydantic, with PyJWT for tokens, argon2-cffi for passwords
and scipy for the BG/NBD and forecast maths. The churn fit is numpy, in
`worker/training.py`. That is `requirements-api.txt` on top of `requirements-platform.txt`.

**The warehouse** is Parquet over DuckDB for facts and for state when there is no server
(`pyarrow`, `duckdb`), and Postgres 16 behind `DATABASE_URL` for identity, state and
snapshots (`psycopg`). `requirements.txt` is still the research stack the legacy pipelines
need: `pipelines/legacy_sarimax.py` imports statsmodels, and neither product suite does.

**The interface** is React 19 with TypeScript in strict mode, Vite, react-router-dom 7 and
d3-array, d3-scale, d3-shape and d3-time for the charts, CSS Modules over two token layers.
The tests are vitest with Testing Library, and Playwright for the end-to-end specs.

---

## Limitations

These are the ones that are true today, with the numbers where there are numbers.

**Two paths, and they disagree by 16 customers.** Segments are computed by the foundation
and again by `services/rfm`. On the 2011-12-09 snapshot 16 customers of 5,853 (0.27%) land
in a different segment because the two cut quintiles differently, and segment revenue moves
with them. The product serves the foundation's assignment; the difference is pinned in
`scripts/check.py`, so it cannot grow without the suite going red. The cohort matrix agrees
exactly.

**CLV ranks better than it sizes.** BG/NBD with Gamma-Gamma has
the lowest holdout MAE of the candidates (383.15 against 410.64 for trailing-90 and 458.91
for seasonal naive) and captures 60.0% of actual spend in its top decile. It also
under-predicts the book by 36% over a 90-day holdout (GBP 1,759,967 predicted against
2,747,327 actual), its RMSE is worse than seasonal naive (2,021 against 1,636), and three
of its assumptions fail on this data: a Q4 holdout against a model with no seasonal term,
invoices treated as independent visits, and repeat frequency correlated with order value
at 0.19. The service serves it: `GET /executive/clv` returns the model block, `clv` is a
field on the executive overview and on every customer, and customer 360 shows the expected
90-day value beside the model that produced it, labelled ranked not sized. Its numbers
order customers; they never size a budget.

**The forecast is short and wide.** It is fitted on 24 complete months, the winner is a
seasonal naive rather than anything structural, and the 80% band runs about
+/-12% at one month and +/-21% at three. Backtest MAE 69,594.86, the same as its own
reference. It has no exogenous inputs: no price, no marketing, no competitor.

**The model layer is one family on one target, and it only moves when someone asks.** The
registry trains a single logistic regression on 90-day churn; there is no second family,
and no value model, because BG/NBD already answers value. A candidate exists only because
someone enqueued a `train_model` job: nothing schedules one, no timer retrains anything, so
a promoted model keeps scoring until a person runs the trainer again. Drift is measured,
PSI over every input feature and over the predictions against the window the promoted model
was trained on, and served at `GET /models/drift`; it is a reading, not a control, and it
never stops scoring and never triggers a retrain. When nothing is promoted, scores fall
back to the rule-based RFM signal under a constant `model_version` (`rfm-rules-1`).

**Watchlists raise no alerts.** A watchlist is a named list of customers with a reason.
`GET /watchlists` returns rules with empty alert fields and `setAlertState` answers 501
saying why. Nothing computes an alert, and the screen says so rather than inventing one.

**Credit matching is content-based, and most of it is not exact.** Only 34.8% of the 17,586
credit lines tie to a specific sale line on customer, code, quantity and price. 51.5% match
on customer and code but not quantity, 1.3% on quantity but not price, and 12.4% match
nothing at all. Only the exact tier may move a sale line's status; every tier reduces
revenue.

**Anonymous demand is unattributed.** 8,752 invoices carry no customer id, and GBP
2,574,124.18 of product revenue has nobody to attribute it to.

**The last month is partial.** The extract ends 2011-12-09, so December 2011 is 9 days of a
31-day month. Any month-over-month comparison that includes it is wrong.

**The Power BI exports are a dump, not a feed.** `exports/powerbi/*.csv` and
`scripts/export_powerbi.py` read the state database once and write CSVs. Nothing refreshes
them, and once they leave the repository nothing says how old they are.

**The container path has not been run.** The compose file and both Dockerfiles are
reviewed, not executed: no Docker daemon was available where they were written. The
no-Docker sequence in "Run it" is the one CI exercises on every push.

**The audit log records reads, not risk.** Every customer read, refusal and export is
recorded and hash-chained, but there is no notion of a high-value customer in it, so "who
looked at the biggest accounts" is a query against `customer_profile`, not a report the
product has.

**No margin, no marketing, no visits.** Revenue is quantity times price, so high revenue is
not high profit. Nothing records which campaign a customer received. There is no visit
data, only invoices, so first purchase is not first visit.

**One retailer.** All of it describes a UK online gift retailer in 2009 to 2011. Revenue
concentration and Q4 seasonality are ordinary in that business; the numbers should not be
assumed to generalise to another.

---

## Platform foundation (W0)

The Power BI report is untouched by this work; the notebooks and the Dash app live at the
tag (see "Where this came from"), not in this tree.
This section documents a separate layer underneath them: a warehouse that can be
rebuilt from the raw extract, checked against the numbers it publishes, and
queried by the product.

```
data/raw/            the extract, as downloaded (not committed)
data/platform/
  landing/           one CSV per source sheet, hashed, never edited
  warehouse/facts/   Parquet, one partition per business month
  warehouse/state.duckdb  state and snapshots when running without Postgres
```

### Clone to a loaded database

With Docker, one command builds the image, starts Postgres, lands the extract,
builds the fact table and the feature snapshot, and runs the check suite. The
container exits non-zero if any check fails.

```bash
git clone https://github.com/AlyEl-Halawany/online-retail-analytics
cd online-retail-analytics
mkdir -p data/raw && unzip online+retail+ii.zip -d data/raw   # the UCI extract
docker compose up --build loader
```

Without Docker, the same path runs on DuckDB alone (no server, no `psycopg`):

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-platform.txt
python scripts/load.py --as-of 2011-12-09     # land, transform, load facts, snapshot
python scripts/check.py --as-of 2011-12-09    # 16 checks, numbers in the output
pytest tests -m "not postgres"                # unit + equality proof
python scripts/bench.py --as-of 2011-12-09 --out bench.json
```

`DATABASE_URL` selects Postgres for state and snapshots; without it the state
database is DuckDB. Facts are Parquet either way (see
`docs/adr/0001-storage-split.md`).

Every push runs three jobs: the ingest and check suite above, the api and service
suites (`pytest -q api/tests -m "not postgres"` and `pytest -q services/tests`),
and the interface's unit tests (`npm ci` and `npm test` in `web/`). Six api tests
are marked `postgres` and deselected in CI, because each needs a scratch Postgres
server and a loaded warehouse of its own; they run by hand with
`ORA_TEST_DATABASE_URL` set. The Playwright pass is not in CI yet: two of its four
tests still address the previous navigation (`data-testid="rail"`, `nav-budget`,
`nav-simulation`, `nav-health`), which the read-model fixtures replaced, so it
stays a local `npm run e2e` until the spec is updated.

### What it produces, measured

One load of the real extract (1,067,371 rows, 25 months, 2009-12 to 2011-12).
Cold, projecting 1.07 million rows straight out of the xlsx, it takes roughly 75
to 100 seconds depending on the machine, nearly all of it the projection; against
an extract already landed as Parquet it is about 22 seconds. The figures below are
the same either way:

| figure | value |
| --- | --- |
| source rows | 1,067,371 |
| facts written | 1,033,036 |
| duplicate rows collapsed into an `occurrences` count | 34,335 |
| invoices | 53,628 |
| customers | 5,942 identified keys: 5,878 ever bought, 5,876 have product facts |
| gross revenue | GBP 20,465,198.39 |
| credits | GBP -1,462,050.61 |
| bookkeeping adjustments | GBP -147,614.08 |
| **ledger net, every row** | **GBP 18,855,533.70** |
| net on valid prices only | GBP 19,014,209.84 |

`scripts/check.py` asserts every one of those numbers, and fails with the actual
value beside the expected one. The two net figures differ by the extract's five
negative-price adjustment rows, GBP -158,676.14, which every revenue measure
excludes and the ledger total includes.

### Three scopes, one set of facts

The warehouse reports revenue at three scopes, and each one is the row below it
with something taken away:

| Scope | Facts | Customers | Sales | Returns | Adjustments | Net |
| --- | --- | --- | --- | --- | --- | --- |
| Every fact in the warehouse | 1,033,036 | 5,942 identified, plus 235,151 facts with no customer id | 20,465,198.39 | -1,462,050.61 | -147,614.08 | 18,855,533.70 |
| Identified customers only | 797,885 | 5,942 | 17,374,804.27 | -1,084,812.98 | 0.00 | 16,289,991.29 |
| Identified customers, product lines only: the customer book | 794,223 | 5,876 | 17,068,567.97 | -709,953.43 | 0.00 | 16,358,614.54 |

The second row drops the 235,151 facts that carry no customer id, which is walk-in
demand the platform cannot attribute: 3,090,394.12 of sales, 377,237.63 of returns
and all 147,614.08 of the adjustments leave with them. The third row drops the
non-merchandise lines, postage, manual adjustments, fees and discounts: 306,236.30
of sales and 374,859.55 of returns, which raises the net by 68,623.25 because those
lines are net negative. Each row satisfies sales + returns + adjustments = net.

**The product's headline is the book's net, GBP 16,358,614.54**, because it is the
only figure that is net of returns, attributed to a customer, and equal to the sum
of the rows the interface serves. GBP 17,374,804.27 is the same book's sales before
returns; GBP 18,855,533.70 is a warehouse control total that includes walk-in demand
with no customer. `docs/powerbi.md` carries the same table, because the Power BI
export has to reconcile to the same facts.

### Two corrections to the earlier profile

**Anonymous invoices: 8,752, not 2,922.** The earlier figure counted invoices
where *every* line was a product sale with no `CustomerID`. The number of
invoices in the extract with no customer attached is 8,752, and they carry
235,151 facts and GBP 2,574,124.18 of revenue. No invoice mixes anonymous and
identified lines, so the narrower count was not wrong about what it measured, it
was answering a different question. The check suite pins 8,752 and separately
asserts that zero invoices mix the two, so the narrower reading cannot come back.

**Non-product codes.** The earlier profile listed 15 codes as non-merchandise.
Classification here is by rule, not by list: a merchandise code is five digits
optionally followed by up to three letters (`85099B`), plus a named table for
postage, discounts, samples, bank charges, Amazon fees and gift vouchers. That
reclassifies 5,980 facts and GBP 833,941.87 out of product revenue, and leaves
180 facts on codes nobody has named yet, kept, excluded from revenue, and
reported by code so a human can promote them. The 15-code list was too short;
this is the correction, not a difference of opinion.

### Credits, and why 34.8% is not a failure rate

A cancellation is its own invoice with a `C` prefix and **no pointer to the sale
it cancels**. Stripping the prefix resolves zero of the 17,586 credit lines. The
loader matches them on content, in four tiers:

| tier | rule | credit lines | share |
| --- | --- | --- | --- |
| `exact` | same customer, stock code, quantity and price, within 365 days | 6,116 | 34.8% |
| `quantity` | same customer, stock code and quantity, price differs | 221 | 1.3% |
| `price` | same customer and stock code, quantity differs | 9,061 | 51.5% |
| `none` | nothing in the extract matches | 2,188 | 12.4% |

34.8% is the share of cancellations the data lets us tie to a *specific* sale
line, and only that tier is allowed to move a sale line's status. The other
65.2% are cancellations whose original line is missing from the extract or was
typed differently. They still reduce the customer's revenue, because a credit is
a credit, but a wrong pointer is worse than no pointer, so they are not allowed
to touch a specific sale.

Credit lag (matched credits against the sale date): p50 12 days, p90 103 days,
p99 362 days, max 707 days, and 11.24% arrive more than 90 days after the sale.
That is why every feature is keyed by `as_of` and why a snapshot is never
rewritten: a customer's revenue at 2011-06-30 legitimately changes when a
cancellation from 2010 lands.

### Design notes

- `docs/adr/0001-storage-split.md`: Postgres for identity, state and snapshots;
  Parquet over DuckDB for facts. Both options measured on the four product
  queries; the numbers are in the ADR and in `docs/bench/`.
- `docs/adr/0002-restatement-semantics.md`: append-only facts, `business_date`
  versus `recorded_at`, and what a restatement is.
- `docs/runbook.md`: the page for whoever holds the pager: the nightly order and
  what each step leaves behind when it fails, freshness breaches, backfill and
  the `clv` state reset, dead-letter recovery, a parity failure, and restore.
- `cip/ingest/transforms.py`: every dirtiness rule is a named transform that
  reports rows in, rows out, rows dropped and rows flagged. The published row
  counts depend on their order, which is why the order is a tuple and not a
  pipeline someone edits in place.
- `tests/test_equality.py`: an incremental snapshot recomputed from the state of
  an earlier `as_of` is byte-for-byte equal to a full rebuild, dtypes included.

---

## Scoring model: training, the promotion gate, and drift

The worker scores customers with whichever model version the registry has
promoted, and falls back to the rule-based RFM source when nothing is promoted.
Promotion is a data change: no code change, no restart.

**The target is 90-day churn risk.** Not value: BG/NBD already answers the value
question in the analytics workstream, and a second value model would put two
different numbers for the same thing on one screen.

```bash
# fit a candidate, backtest it on the latest snapshot, promote it only if it wins
python -m worker --once --job-id <id>      # kind: train_model, as_of: 2011-09-09
```

- **The model** is logistic regression on eight `feature_snapshot` features,
  fitted with numpy, deterministic to the last digit.
- **The split is time-based**: the holdout is the latest snapshot whose 90-day
  label window closes inside the warehouse. Earlier snapshots train, the latest
  is held out, and a snapshot whose window runs past the end of the data is
  excluded rather than labelled.
- **The gate** is `auc - incumbent_auc >= 0.01` and `auc >= 0.55` on the same
  holdout rows, against the rule-based source's churn signal. A candidate that
  fails is registered as `rejected` with the reason and the delta; the incumbent
  keeps scoring. Too little history registers `insufficient_history` and fits
  nothing.
- **Drift** is the population stability index of every input feature and of the
  predictions, computed on every scoring run against the fixed reference window
  the promoted model was trained on. Below 0.10 `ok`, 0.10-0.25 `watch`, at or
  above 0.25 `alert`. Stored per run, served by `GET /models/drift`, and never a
  reason to stop serving scores.

| Endpoint | What it answers |
| --- | --- |
| `GET /models` | what is live, what was tried, the gate, the latest drift |
| `GET /models/promoted` | the version tonight's scores will carry |
| `GET /models/{version}` | metrics, incumbent, gate, decision, coefficients |
| `GET /models/drift` | latest PSI reading with its thresholds and meaning |
| `GET /models/drift/history` | the series |
| `POST /models/{version}/promote` | promote a version that won its gate (ops admin, audited) |

`docs/adr/0005-churn-model-and-promotion-gate.md` has the reasoning, the gate's
numbers and what the drift bands mean.
