# 0004. CLV is BG/NBD plus Gamma-Gamma, served as a ranking with its holdout error

- Status: accepted
- Date: 2026-12-07
- Code: `services/clv/`, `models/bgnbd.py`, `models/gamma_gamma.py`, `pipelines/publish_clv.py`
- Artifact: `outputs/clv/as_of=2011-12-09/fs1__clv-bgnbd-gg-v1.json`
- Served by: `clv_run` and `clv_customer` (`api/sql/clv_schema.sql`), `GET /executive/clv`, and the `clv` field of `/executive/overview` and `/customers/{id}/360`

## Context

The interface needs two numbers per customer: the value expected in the next 90
days, and the probability the customer is still alive. Both are model outputs,
and a model output on a page is worth exactly as much as the evidence that it
beats the obvious alternatives. So the model is fitted, judged on a temporal
holdout against named baselines, and served with that judgement attached.

The history is short: 25 months of transactions. Anything that needs long
history is out of reach, and the honest question is not "what is the best CLV
model" but "is this model better than last quarter's spend, on customers it has
not seen".

## Decision

Frequency is BG/NBD: purchases arrive as a Poisson process whose rate is
Gamma-distributed across customers, with dropout after each purchase at a
Beta-distributed probability. Value is Gamma-Gamma: transaction values are
Gamma-distributed around a per-customer mean, with that mean Gamma-distributed
across customers. Expected 90-day value is expected purchases times expected
value. `p_alive` is the BG/NBD posterior probability that the customer has not
dropped out.

**It is served as a ranking, not as a budget figure.** The holdout says it orders
customers better than every baseline, and it under-states the population's spend
by about a third. Both facts are in the payload; the second is why the caveat
says what it says.

## The holdout

Temporal holdout: features cut at 2011-09-10, outcomes measured in the 90 days
that follow, evaluated on 5,256 customers of whom 2,289 repurchased (43.6%). 24
customers had no usable tenure and are excluded and counted, not given a zero.
Nothing in the features can see the outcome window.

| Candidate | MAE (GBP) | RMSE | Spearman | Top-decile capture | Bias |
|---|---|---|---|---|---|
| **BG/NBD + Gamma-Gamma** | **383.15** | 2,021.01 | **0.566** | **60.0%** | -35.9% |
| trailing 90-day spend | 410.64 | 2,160.65 | 0.476 | 56.3% | -33.9% |
| same quarter last year | 458.91 | 1,635.61 | 0.408 | 56.7% | +12.1% |
| zero | 522.70 | 3,215.08 | - | 11.8% | -100% |

Predicted total spend 1,759,967.27 against an actual 2,747,326.52. The model wins
on MAE, on rank correlation and on top-decile capture; it loses to the seasonal
baseline on RMSE, because that baseline is biased upward by about 12% and RMSE
punishes a large population bias less than it punishes being right on average and
wrong per customer.

## Rejected alternatives

- **Trailing 90-day spend.** The strongest baseline and the one the model has to
  beat: MAE 410.64, Spearman 0.476. It is a good rule, and the model beats it by
  6.7% on MAE and by 9 points of rank correlation. That margin, not the model's
  name, is why the model is served.
- **Same quarter last year.** MAE 458.91. It carries seasonality the model does
  not have, which is why its bias is positive rather than negative, and it is
  still the worst ranking of the three.
- **Zero.** Included so the page can never claim a model beats nothing without
  showing what nothing scores.
- **Pareto/NBD, a gradient-boosted regressor, a survival model.** Not run. The
  first is a variant of the same likelihood with no evidence it would help at
  this length; the second and third need either features the snapshot does not
  carry or history these 25 months do not contain, and neither would change a
  decision that a published, inspectable model already wins on.

## Measured violations of the model's assumptions

Measured and published rather than assumed away:

- **Frequency and value are not independent.** Spearman between repeat frequency
  and mean order value is 0.192. Gamma-Gamma multiplies the two as if they were
  independent, which overstates frequent buyers and understates infrequent big
  spenders.
- **Transactions are not independent.** An invoice is a basket, not a visit, and
  a wholesale customer placing one large order is not the same process as a
  retail customer placing twenty small ones.
- **Stationarity is violated by construction.** Revenue concentrates in October
  and November, the model has no seasonal term, and a Q4 holdout is the hardest
  case it will meet. This is the direct cause of the -35.9% bias.
- **Single-day repeat buyers.** 68 customers have every invoice on one day, so
  `t_x` is zero and the frequency model cannot use them. They stay in the
  population through the prior and are counted in the artifact.

## How it is served

Two tables in `api/sql/clv_schema.sql`, applied by `api.db.store.Db.apply_schema`
right after the app schema, in their own file so this workstream never edits
`app_schema.sql`:

- `clv_run` - one row per as_of: model, model_version, feature_set_version, the
  features date and horizon, customers scored and excluded, holdout window and
  size, MAE, RMSE, Spearman, top-decile capture, bias share, the baseline and its
  MAE, every candidate as JSON, the caveat, the run id.
- `clv_customer` - one row per scored customer: expected 90-day value and
  `p_alive`.

The per-customer numbers come from a fit on the snapshot at `as_of`
(`services/clv/serving.py`), which shares `compute.features_at` with the holdout
so the two cannot drift. The model block comes from the artifact. At 2011-12-09
that is 5,852 customers scored and 24 excluded.

A customer with no published row reads `available: false` with the reason. That
is deliberate: zero would say the customer is worth nothing, and "not estimable"
is a different claim.

## Consequences and limits

- The number is a ranking device. Ordering customers by expected 90-day value is
  supported by the holdout; sizing a budget from the sum of those values is not,
  because the sum is 36% low.
- The 360 shows `p_alive` beside the value, and both carry the model version and
  the backtest error, so a reader can see what the number is worth.
- The identity mapping prefers `customer_identity` and falls back to the
  documented surrogate derivation from the source key. Locally the identity table
  was empty, so every row took the fallback; in a deployment where scoring has
  written identities, the keys resolve through them.
- When the extract grows or a seasonal feature lands, the winner can change.
  Rerun the service and the publish step; the holdout decides, not this document.
