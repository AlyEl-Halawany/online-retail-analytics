# Analytics and model layer: what was built, what it proves, and what it assumes

Branch `feat/analytics`, cut from `feat/platform-foundation` (commit `aedd2ed`).
Everything here is new code beside the notebooks and the Dash app; nothing in
`cip/`, `notebooks/`, `app/`, `api/`, `worker/`, `pyproject` or the CI workflow
was touched.

Read against the UCI Online Retail II extract, loaded through the foundation's
own loader: 1,067,371 source rows, 1,033,036 facts, 2009-12-01 to 2011-12-09,
16 quality checks passing. The foundation reproduced the audit's numbers exactly
(6,116 exact credit matches, 221 quantity-only, 9,061 price-only, 2,188
unmatched), which is the point at which the rest of this work can be trusted to
be standing on something real.

---

## 1. What is here

```
services/common/     lineage (run tags, payload hash, ledger), snapshot reads,
                     the two as_of read models the foundation does not have
services/rfm/        deterministic quantile scoring, complete segment rules
services/cohort/     retention with observed / partial / censored cells
services/clv/        BG/NBD + Gamma-Gamma, temporal holdout, three baselines
services/forecast/   forecast surface, seasonal naive as the reference
models/              bgnbd.py, gamma_gamma.py - no I/O, testable against a simulation
pipelines/           run_service.py (on demand), SCHEDULING.md (contract for worker/)
services/tests/      29 tests, 6 of them against the real warehouse
```

Run it:

```bash
export ORA_DATA_DIR=$PWD/data/platform
python scripts/load.py --source data/raw/online_retail_II.xlsx
python -m pipelines.run_service all --as-of 2011-12-09
python -m pytest services/tests -q
```

Every service reads the feature snapshot at its `as_of` (building it through the
foundation's own full rebuild if it is missing), writes one JSON artifact plus
its tables under `$ORA_DATA_DIR/outputs/<service>/as_of=<date>/`, and appends one
line per run to a `runs.jsonl` ledger.

### The lineage contract

Every artifact carries `service`, `as_of`, `feature_set_version`,
`model_version`, `run_id`, `computed_at`, the assumptions it rests on, the checks
it ran on itself, an input fingerprint, and a `payload_hash`.

The hash covers the payload and excludes `run_id` and `computed_at`: two runs of
the same computation are the same computation. Floats are rounded to 6 decimal
places before hashing, and that rounding is the determinism boundary - stated
rather than implied, because without it a determinism test measures the BLAS
kernel instead of the analysis.

Idempotency for a given `as_of` falls out of the same design: the artifact path
is keyed by `(service, as_of, feature_set_version, model_version)`, so a re-run
overwrites the same file with the same hash. `test_rerunning_for_the_same_as_of_
reproduces_the_same_payload` asserts the hash matches and the run id does not.

---

## 2. The four analyses

### 2.1 RFM: deterministic quantile scoring

**The rule.** Sort the population's values, take the empirical quantiles at
0.2/0.4/0.6/0.8 by linear interpolation, and score a customer as
`1 + the number of cut points strictly below their value` (recency inverted).
Equal values always get equal scores, whatever row they arrived in.

**The cost of that rule, stated.** Buckets cannot all be 20% wide when values
tie. Frequency buckets come out 1,619 / 945 / 1,148 / 1,024 / 1,117 - a third of
the base has exactly one invoice. Unequal buckets are visible in the artifact
(`bucket_sizes`); an unstable label is not. That is the trade being made.

**Proven by test.** Shuffling the input moves 0 scores and 0 segments
(`test_shuffle_does_not_move_a_score`), and the membership table is byte-identical
after a shuffle (`test_membership_is_identical_after_a_shuffle`).

**Measured on this data.** The old scorer, reproduced exactly and run on the same
frame, moves 1,316 of 5,853 F scores (22.5%) and 520 segments (8.9%) on the same
shuffle. The audit measured 1,270 (21.6%) and 673 (11.4%) on its own population
of 5,878 with gross monetary; the difference is the population (the foundation
nets credits and excludes 23 customers whose only facts are credits) and the tie
structure, not the defect. The defect reproduces.

**Result.** 5,853 customers, 10 segments, every customer assigned, no unknown
labels. Champions 1,257 customers, GBP 11.29M, 69.0% of net revenue. At Risk
502 (GBP 521k) and At Risk - Low Value 282 (GBP 337k).

### 2.2 Cohort retention: censoring made explicit

Every cell carries `observed`, `partial` or `censored`, plus the days it covers.
Censored cells carry **no number** - not a zero. The published aggregates use
observed cells only; the same aggregate computed with partial cells is published
beside it so the size of the bias is visible rather than asserted.

**Measured.**

| | value |
| --- | --- |
| month-1 retention, unweighted (what the old chart plotted) | 21.29% |
| month-1 retention, weighted / pooled | 23.34% |
| difference, mean over periods 1+ | +2.42 points |
| difference, largest (period 11) | +4.96 points |
| cells | 300 observed, 25 partial, 300 censored |
| partial month | 2011-12, 9 of 31 days |

The three diagonal cells the audit named reproduce: November 2011 cohort at
period 1 reads 14.14% (audit: 14.1%), October 2011 at period 2 reads 15.84%
(audit: 15.8%) - both `partial`, both excluded from every aggregate.

**The headline correction.** "78.8% of customers never make a second purchase" is
`100 - month-1 retention`, which counts a customer who returns in month three as
a non-returner. Recomputed on this data it gives 78.71%; the honest number is the
share with exactly one invoice: **27.65%** (1,618 of 5,852). The problem is real
but it is a quarter of the base, not four fifths.

### 2.3 CLV: BG/NBD and Gamma-Gamma on a temporal holdout

Features at `2011-09-10`, outcomes in `(2011-09-10, 2011-12-09]`, 5,256
customers. Both components fitted by maximum likelihood from a fixed start with
fixed bounds; both converged.

Fitted: `r=0.585, alpha=48.99, a=0.240, b=3.903` (frequency);
`p=3.130, q=3.644, gamma=306.45`, prior mean transaction value GBP 362.80
(value).

**Measured, on the same 5,256 customers:**

| method | MAE | RMSE | Spearman | bias (total) | top-decile capture |
| --- | --- | --- | --- | --- | --- |
| BG/NBD + Gamma-Gamma | **383.15** | 2,021.01 | **0.566** | -35.9% | **60.0%** |
| trailing 90-day heuristic | 410.64 | 2,160.65 | 0.476 | -33.9% | 56.3% |
| seasonal naive (same window a year earlier) | 458.91 | **1,635.61** | 0.408 | +12.1% | 56.7% |
| predict zero | 522.70 | 3,215.08 | - | -100% | 11.8% |

**The honest verdict, which is not a clean win.** The model has the lowest MAE
and the best rank correlation. It loses on RMSE to seasonal naive and it
under-predicts the window total by 36% - it has no seasonal term and the holdout
is October to December, the quarter this retailer earns its year in. The
published verdict in the artifact says exactly that rather than "the model wins".
The model's real contribution is `P(alive)` and a ranking that is not a
disguised historical total; its point estimate should not be read as a revenue
number.

**Calibration, and where it breaks.** Decile 1: predicted alive 0.31, actual
repurchase 0.27. Decile 10: predicted alive 1.00, actual repurchase **0.20**.
P(alive) is badly miscalibrated at the top: the customers the model is most
certain about are the big historical buyers, and a third of them did not come
back inside a quarter. That is published in the artifact (`calibration`) rather
than smoothed away, because it is the most useful thing in it.

**Assumptions, and which this data violates.**

- *Purchase rate constant per customer* - violated: revenue is concentrated in
  October and November, and there is no seasonal term.
- *Value independent of frequency* - violated, measured: Spearman between repeat
  frequency and mean order value is 0.192, and Gamma-Gamma multiplies the two as
  if they were independent.
- *Dropout only after a transaction* - violated in reality (customers lapse
  without buying again) and untestable here: there is no cancellation event.
- *Transactions are independent* - partly violated: an invoice is a basket, and
  a wholesale customer is not twenty retail customers.
- *Gamma mixing* - untested, and untestable at this size.

### 2.4 Revenue forecast: a surface that says what it does not know

24 complete months, two Decembers, one nine-day final month excluded from fitting
and reported beside the forecast. Rolling-origin backtest, expanding window,
origins 12 to 23, horizons 1 to 3: 33 origin-horizon pairs, every model seeing
the same history at every origin.

| model | MAE | MAPE | bias |
| --- | --- | --- | --- |
| **seasonal naive (reference)** | **69,594.86** | **10.06%** | -17,933.66 |
| trend + seasonal index | 75,255.08 | 10.88% | -20,952.01 |
| seasonal naive with drift | 78,836.32 | 11.03% | -40,479.22 |

**Nothing beats seasonal naive on this data. That is the finding, and the
artifact publishes the naive forecast because of it** - `beats_reference: false`
in the payload, with the sentence a reader needs in `backtest.finding`. The
published numbers: December 2011 GBP 758,024 (80% band 639,719-826,193), January
2012 GBP 591,821, February 2012 GBP 512,383.

**Where the intervals come from.** The 10th to 90th percentile of the winning
model's own out-of-sample errors at each horizon, truncated at zero. With twelve
backtest origins a 95% band is not estimable - the 2.5th percentile of twelve
numbers is the smallest of them, an order statistic, not a quantile - so no 95%
band is published. That is the whole reason the old band reached minus GBP
248,017: a likelihood interval at 25 points is a statement about the model's
confidence in itself.

**The old model, reproduced.** `python -m pipelines.legacy_sarimax --as-of
2011-12-09` refits SARIMAX(1,1,1)(1,0,1,12) on this platform's series. On all 25
months including the nine-day December: point forecasts GBP 353k, 313k, 371k with
95% intervals whose lower bounds are -236,971, -375,377 and -448,031. On the 24
complete months: GBP 1.32M, 1.48M, 1.54M, every interval positive. Same
specification, one month of input, a factor of four in the answer - which is what
"the model has no stable level" means in practice. On the last three complete
months it scores 67.0%, 96.0% and 133.1% error against seasonal naive's 16.8%,
0.7% and 2.3%. (statsmodels is needed for this script only; it is in the research
requirements, not the platform ones.)

**One measured anomaly worth a decision.** The nine observed days of December
2011 hold GBP 440,396. At a flat daily rate that implies GBP 1.52M for the month,
against a naive forecast of GBP 758k and GBP 570k for the whole of December 2010.
Either early December 2011 was exceptional or the naive is badly low for it. The
data cannot settle which, and the artifact carries both numbers side by side
(`flat_rate_scale_of_partial`) with the assumption stated rather than choosing.

---

## 3. Corrections: what the old repo said, and what it should say

| # | Old | Corrected | Where it comes from |
| --- | --- | --- | --- |
| 1 | RFM segments move on row order: 1,270 F scores and 673 segments (11.4%) on a shuffle | 0 by construction; the old defect reproduces at 1,316 and 520 on this population | `rfm` payload `stability` |
| 2 | "78.8% of customers never make a second purchase" | 27.65% have exactly one invoice; 72.35% buy again | `cohort` payload `headline` |
| 3 | Month-1 retention 21.2% (unweighted mean over cohorts) | 21.29% unweighted, **23.34% pooled**; publish both, they differ by 2 to 5 points per period | `cohort` payload `aggregate` |
| 4 | Retention diagonal reads as a collapse (Nov-11 cohort period 1 = 14.1%) | that cell is `partial` - 9 of 31 days - and is excluded; censored cells carry no number | `cohort` payload `recent_diagonal` |
| 5 | CLV R-squared 0.026, MAE GBP 595, losing to a GBP 584 heuristic on a random split of the outcome window | temporal holdout: model MAE 383.15, trailing-90 410.64, seasonal naive 458.91; the model wins MAE and loses RMSE and aggregate bias | `clv` payload `evaluation` |
| 6 | Two largest customers both scored GBP 55,974.45 from historical spend of GBP 313k and GBP 529k | a fitted probabilistic model with a closed-form expectation; no two customers share a prediction unless their histories and parameters do | `clv` `scores` table |
| 7 | Forecast 95% intervals reaching minus GBP 248,017 (Mar-12) | reproduced on this series: the same specification gives lower bounds of -236,971, -375,377 and -448,031. No interval below zero is published; bands are 80% empirical, truncated at zero | `pipelines/legacy_sarimax.py`, `forecast` payload `forecast` |
| 8 | SARIMAX beat by seasonal naive on every holdout month | reproduced: SARIMAX errors of 67.0%, 96.0% and 133.1% against seasonal naive's 16.8%, 0.7% and 2.3% on the last three complete months; and no candidate beats naive on the 33-pair rolling backtest | `pipelines/legacy_sarimax.py`, `forecast` payload `backtest` |
| 9 | "GBP 4.5M of at-risk revenue" | At Risk GBP 521k + At Risk - Low Value GBP 337k = GBP 858k on the foundation's net-of-credits measure | `rfm` payload `segments` |
| 10 | Segment table covering 4,804 of 5,878 customers, 1,074 silently dropped | 10 segments, every customer assigned, coverage asserted as a check | `rfm` payload `coverage` |
| 11 | December 2011 revenue read as a 9% decline | December 2011 is a nine-day month; the monthly series carries `days_observed` and the forecast excludes it | `forecast` payload `series` |

---

## 4. Proven by test, measured, assumed

**Proven by test** (29 tests, `python -m pytest services/tests -q`):

- RFM output is invariant to row order, and the legacy scorer is not.
- Every RFM customer lands in a named segment; ties get equal scores.
- Cohort cells carry the right state; censored cells carry no number; partial
  cells are excluded from the published aggregate; period 0 is 1.0.
- The BG/NBD closed-form likelihood equals a double numerical integral over the
  same two mixing densities (to 1e-6, for x = 0, 1, 3, 6).
- Expected purchases match a 20,000-customer simulation of the same model within
  6%; P(alive) matches the simulated share within 3%.
- The Gamma-Gamma expectation equals the posterior integral; a single-purchase
  customer gets the prior mean.
- A fit recovers parameters it was simulated from.
- The forecast is deterministic, the reference is scored, the partial month is
  excluded, and no interval is negative.
- Every artifact carries its four tags and its assumptions; a re-run for the same
  `as_of` reproduces the payload hash.

**Measured** (in the artifacts, reproducible from a clone with the extract):
every number in section 2 and section 3.

**Assumed, and labelled as such in the artifacts:**

- An invoice is a transaction, and net-of-credits spend is the monetary measure.
- Calendar-month retention, not survival; a customer who returns in month 3 is
  retained at month 3 and not at month 2.
- The population is customers with at least one product sale; 23 customers whose
  only facts are credits are excluded and counted.
- 90 days is the CLV horizon because it is the horizon the old model claimed.
- Forecast intervals are empirical and 80%; nothing beyond two seasonal cycles is
  validated.

---

## 5. Gaps and decisions for the owner

1. **One dependency to add.** `requirements-platform.txt` has no `scipy`. The
   models need `scipy.special` (gamma functions, `hyp1f1`, `gammaincinv`,
   `roots_legendre`) and `scipy.optimize` (L-BFGS-B). `numpy` arrives with pandas;
   `scipy` does not. I did not edit the file, per the brief. Everything else runs
   on what is already declared.
2. **Two read models live in `services/`, not `cip/`.** The feature snapshot is
   one row per customer; the forecast needs one row per month and the cohort
   matrix needs customer-by-month activity. Both are built in
   `services/common/readmodels.py` from `fact_current` through
   `cip.warehouse.duck`, with the same `business_date <= as_of` contract the
   snapshot has. This is the only place my code touches a fact table. If the
   foundation workstream agrees, both belong in `cip/features/` and the module
   should be deleted; I did not put them there because `cip/` is not mine.
3. **The training snapshot has a side effect.** The CLV service materialises the
   feature snapshot at `as_of - 90 days` (and one at `as_of - 365` for the
   seasonal naive baseline) through the foundation's full rebuild. That rebuild
   resets `customer_state`, so an incremental run that expects to start from a
   later date will need to be told. It is idempotent for a given `as_of`, and the
   artifact records which snapshots it had to build (`inputs.snapshots_built`).
4. **Scheduling is a contract, not a scheduler.** `pipelines/SCHEDULING.md`
   states what the worker needs from these services (exit codes, idempotency,
   `--as-of`, what a failed run means). Building the DAG is the worker
   workstream's, so there is no second orchestrator here.
5. **The CLV model should not be the revenue number.** It wins MAE and rank
   correlation and loses RMSE and aggregate bias to seasonal naive on a Q4
   holdout. If the product needs a 90-day revenue number, the honest choice on
   this data is the seasonal baseline with the model's ranking; that is a product
   decision, not a modelling one, and the artifact now contains the evidence for
   it.
6. **The December 2011 anomaly needs a decision.** The nine observed days imply
   GBP 1.52M at a flat daily rate against a GBP 758k naive forecast. Somebody who
   knows the business should say which is closer before the December number is
   shown on a screen.
