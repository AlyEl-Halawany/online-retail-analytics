# 0003. The revenue forecast is the model that won a rolling-origin backtest

- Status: accepted
- Date: 2026-12-07
- Supersedes: the SARIMAX(1,1,1)(1,0,1,12) forecast the old repository shipped
- Code: `services/forecast/`, `pipelines/publish_forecast.py`, `pipelines/legacy_sarimax.py`
- Artifact: `outputs/forecast/as_of=2011-12-09/fs1__forecast-surface-v1.json`

## Context

The executive page needs a monthly revenue forecast with an interval, and the
business problem document asks for a next-quarter forecast inside plus or minus
15% of actual. The series is 25 monthly points, December 2009 to December 2011,
and the last one covers nine days. That is the whole of the evidence, and the
decision has to be made inside it rather than against a longer series that does
not exist.

The old repository shipped SARIMAX(1,1,1)(1,0,1,12) and published a 95% interval
for March 2012 that reached minus GBP 248,017 on the version fitted to all 25
months. A negative lower bound on revenue is not a wide interval, it is a broken
one. Its holdout accuracy was quoted as 13.8% and 15.5%; those numbers do not
reproduce on this series (see the SARIMAX row below).

So the question was not "which model is best in general" but "which of these
models has the smallest error on the months it has not seen, measured the same
way for all of them".

## Decision

**The production forecast is the model that won a rolling-origin backtest on
this series, and SARIMAX is a candidate that lost it.**

The winner is seasonal naive: next month is the same month last year. It is
fitted on the 24 complete months, scored at every origin from month 12 to month
23 with horizons 1 to 3, and published with an empirical 80% band built from its
own backtest errors at each horizon, truncated at zero.

The backtest design is identical for every in-process candidate: expanding
window, one step per month, every model sees exactly the same history at every
origin, and no model is scored on a month it was fitted on. There are 33
origin-horizon pairs per model (12 at horizon 1, 11 at horizon 2, 10 at horizon
3).

## The numbers

Rolling-origin backtest, as_of 2011-12-09, GBP net revenue by business month:

| Candidate | MAE | MAPE | Bias | h=1 MAPE | h=2 MAPE | h=3 MAPE |
|---|---|---|---|---|---|---|
| **seasonal naive** (published) | **69,594.86** | **10.06%** | -17,933.66 | 9.49% | 10.11% | 10.68% |
| trend + seasonal index | 75,255.08 | 10.88% | -20,952.01 | 9.30% | 11.48% | 12.10% |
| seasonal naive with drift | 78,836.32 | 11.03% | -40,479.22 | 9.53% | 11.04% | 12.83% |
| SARIMAX(1,1,1)(1,0,1,12) | not scored this way | 98.71% | - | 66.99% | 96.02% | 133.12% |

MAE by horizon, same order: seasonal naive 65,636.39 / 69,771.01 / 74,151.25;
trend + seasonal 64,413.65 / 78,807.63 / 84,356.99; drift 68,350.25 / 77,856.14 /
92,497.81; SARIMAX 677,530.15 / 1,019,392.00 / 1,899,784.69.

SARIMAX was scored differently and the difference matters. Refitting a seasonal
state-space model at 12 origins is a different exercise from evaluating a
closed-form rule, and `statsmodels` is a research dependency that is not on the
platform path. It was therefore scored once, on one origin, holding out the last
three complete months (September to November 2011), by
`pipelines/legacy_sarimax.py`. Seasonal naive on the same three months: 16.8%,
0.7% and 2.3%. The row is published in the artifact with that design stated
beside it rather than being dropped for being inconvenient.

## The published forecast

| Month | Point | 80% interval |
|---|---|---|
| 2011-12 | 758,024.37 | 639,719.44 - 826,193.06 |
| 2012-01 | 578,836.94 | 454,152.21 - 651,694.52 |
| 2012-02 | 499,447.90 | 370,252.13 - 580,436.64 |

The band is wide and it is shown wide. At horizon 1 it is plus or minus 12% of
the point; at horizon 3 it is plus or minus 21%. That width is the honest output
of 24 months, not a defect to be tuned away. It is also wider than the plus or
minus 15% the business problem document asked for at horizon 3, which is a fact
about the series, not about the model.

## The partial month

December 2011 is in the extract for nine of its 31 days, GBP 440,396.27. It is
**excluded from the fit**, not scaled. Scaling it to a full month by a flat
daily rate would produce GBP 1,516,920.49, which is an assumption dressed as
data: December is the seasonal peak and its trade is not spread evenly across
the month. The artifact carries the observed figure, the flat-rate figure and the
note that says why the second is not used. The forecast horizon therefore starts
at December 2011 as a *predicted* month, with the nine observed days shown beside
it so the reader can see the two.

## Rejected alternatives

- **SARIMAX(1,1,1)(1,0,1,12).** 67.0%, 96.0% and 133.1% absolute error on the
  three held-out months. Its 95% interval on the version fitted to all 25 months
  has lower bounds of minus 236,970.70, minus 375,377.05 and minus 448,031.19.
  Fitted on the 24 complete months the interval is positive and the points are
  higher, but the holdout error stands: the specification does not learn this
  series well enough to be published over a rule that beats it by an order of
  magnitude.
- **Seasonal naive with drift.** The drift term is a mean month-over-month
  change dominated by the seasonal cycle it is trying to correct for, so it
  double-counts the trend. Bias -40,479.22 against seasonal naive's -17,933.66,
  and worse at every horizon.
- **Trend plus seasonal index.** The best of the losers at horizon 1
  (64,413.65 against 65,636.39) and worse at horizons 2 and 3, where the
  log-linear trend extrapolates a growth rate that 24 months do not establish.
- **Prophet, exponential smoothing, a regression on the calendar.** Not run.
  They need either more history than 24 points or an exogenous series this
  warehouse does not hold, and adding them would not change a decision that a
  rule already won by 8% over the nearest alternative.

## Consequences

- The forecast is reproducible without any research dependency: the service
  imports numpy and pandas, and the SARIMAX numbers are read from
  `models/sarimax_holdout.json`, which `pipelines/legacy_sarimax.py` writes.
- The API serves the published run from `forecast_run` and `forecast_point`. It
  does not fit anything at request time, and a warehouse with no published run
  shows no forecast rather than a line through whatever history exists.
- The losing candidates travel in the artifact and in the API response with
  their own numbers, so the choice can be argued with by anyone reading the page.
- When the extract grows, the winner can change. The backtest decides, not this
  document: rerun the service and read the winner out of the artifact.

## The caveat

Twenty-four complete months, two Decembers and a nine-day final month support a
seasonal-naive projection with a wide empirical band. They do not support a model
that claims to know the next December better than the last one. Nothing in this
artifact can be validated against a realised value beyond the two seasonal cycles
in the file, and a 95% band is not estimable at this length, so it is not
published.
