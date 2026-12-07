# 0004. The churn model, its promotion gate, and drift

- Status: accepted
- Date: 2026-12-07
- Code: `worker/model.py`, `worker/training.py`, `worker/drift.py`, `api/repositories/models.py`, `api/repositories/model_view.py`, `api/app/routes/models.py`
- DDL: `api/sql/model_schema.sql` and its Postgres twin
- Endpoints: `GET /models`, `GET /models/promoted`, `GET /models/{version}`, `GET /models/drift`, `GET /models/drift/history`, `POST /models/{version}/promote`

## Context

The worker scored with `RULE_MODEL_VERSION = "rfm-rules-1"`, a literal in
`worker/scoring.py`, and the numbers behind it were the feature layer's RFM
fields. That is a defensible default for a tier whose model workstream had not
landed, but it is not a model: nothing was trained, nothing was validated,
nothing recorded what the numbers were worth, and changing them meant editing
code and redeploying.

Three questions had no answer, and this decision is the answer to each:

1. What is the model, and what does it predict?
2. What has to be true before a new model replaces the one that is scoring?
3. How would anyone know that the model has stopped describing the customers it
   is scoring?

## Decision

**The model predicts 90-day churn risk, and it scores only if it beats the
incumbent on data it has not seen.**

### The target is churn, not value

Churn risk over the next 90 days: the probability that a customer who was buying
at the snapshot's `as_of` buys nothing in the 90 days after it.

Value was the other candidate and it was rejected for a reason that is about this
product rather than about modelling. The analytics workstream serves BG/NBD for
customer lifetime value, and a second value model in the application tier would
put two different numbers for "what is this customer worth" on the same screen.
Two answers to one question is worse than one answer and a gap, because the
reader cannot tell which one to believe.

Churn is also where the rule-based source is weakest. Its segments are
recency-based, so its churn signal is a hard yes or no from a recency band, and
it cannot separate a customer who is drifting from a customer who was never
engaged. A fitted model has something to add there. If this choice is wrong, it
is wrong in one place: `TARGET_CHURN_90D` in `api/repositories/models.py`.

### The model

Logistic regression on eight numeric features, all of them from the
foundation's `feature_snapshot`, none of them recomputed here:

`recency_days`, `frequency_orders`, `log_monetary_net`, `avg_order_value`,
`distinct_products`, `active_months`, `return_rate`, `trend_ratio`.

Fitted by gradient descent on standardised features, 500 iterations, learning
rate 0.5, L2 1e-4, numpy only. There is no random seed to fix because there is no
randomness: the same rows produce the same coefficients, so the same snapshot
produces the same version name and a rerun of a training job is idempotent
rather than a second candidate.

Why not gradient boosting, which would probably score better? Because the tier
has numpy and not scikit-learn, and a hand-written boosted ensemble is a research
project with a maintenance cost, not an application-tier deliverable. A linear
model whose coefficients can be printed and read is also the easier thing to
defend in a review: `recency_days` carries a weight of +3.24 on standardised
inputs and every other feature is within ±0.17, which is what a churn model
should look like on this data.

### The split is time-based

The holdout is the **latest usable snapshot**. Everything before it is training.
Never a random split: the same customer appears in consecutive snapshots, so a
random split puts a customer's June row in training and their September row in
the holdout, and the backtest then measures memorisation as much as prediction.

A snapshot is *usable* only if its 90-day label window closes inside the data.
With facts through 2011-12-09, that means `as_of` on or before 2011-09-10. A
snapshot whose window runs past the end of the warehouse is **censored** and
excluded: a label you cannot observe is not a label, and treating "no purchase
yet because the data stops" as "churned" would teach the model to predict the
edge of the extract.

### The gate

A candidate is promoted only if **both** hold on the holdout:

| Condition | Value | Why |
| --- | --- | --- |
| `auc - incumbent_auc >= min_gain` | 0.01 | a model that is not measurably better is churn, not progress |
| `auc >= min_auc` | 0.55 | a gain over a bad incumbent is not enough on its own |

The incumbent is scored on the **same holdout rows**: the rule-based source's
churn signal is `1` for a customer in `at_risk`, `at_risk_low_value`,
`hibernating` or `cannot_lose`, and `0` otherwise. Like-for-like, or the
comparison is meaningless.

A candidate that fails either condition is registered with `decision =
rejected`, the reason in words with both AUCs and the delta in it, and the
incumbent keeps scoring. The gate that made the call is stored on the row, so
the threshold can be read six months later without reading this file.

There is one more refusal, and it is about evidence rather than quality: if there
are fewer than two usable snapshots, or fewer than 200 training rows, or fewer
than 50 holdout rows, **nothing is fitted**. The registry records
`insufficient_history` with the reason, `metrics` and `artifact` are null, and
the API says so. A model that cannot be validated is not a model, and the honest
place to say that is the payload rather than a default.

### Promotion is a data change, not a deploy

`RegistryScoreSource` reads `model_version` for the promoted row on every run
and scores with that artifact. Nothing is promoted on a fresh install, so the
rule source runs and the tier behaves exactly as it did. From the first
promotion, the worker writes scores under the new version with no code change and
no restart. `POST /models/{version}/promote` exists for the case where a winner
was trained with `promote=False`, and it cannot be used to override the gate:
`models.promote` refuses any version whose own verdict was not `promoted`.

On Postgres a trigger refuses to change a verdict once written. A decision that
can be edited afterwards is not a decision.

### Drift

Every scoring run computes the population stability index of each input feature
and of the predictions, against the **fixed** reference window recorded when the
promoted model was trained: the reference's deciles and shares for each feature,
fixed tenths for the probability.

Fixed, not rolling. A rolling reference moves with the data and reports "no
drift" forever, which is the failure mode that makes drift monitoring useless.

| PSI | Status | Meaning |
| --- | --- | --- |
| < 0.10 | `ok` | the scored population looks like the training window |
| 0.10 - 0.25 | `watch` | inputs have moved; scores are still served, read with care |
| >= 0.25 | `alert` | the model is being asked about people it was not trained on |

The reading is stored per `(model_version, as_of)`, replaced rather than appended
on a rerun, and served by `GET /models/drift` with the thresholds and what they
mean. Drift never blocks scoring: a warning that stops the pipeline gets
disabled, and then nobody is watching. The run's own result carries the reading,
so an operator sees it in the job ledger without a second call.

A share of exactly zero makes PSI infinite, so both shares are floored at 1e-6.
That caps the penalty from an emptied bin at a finite number and is stated in the
stored thresholds.

## The numbers from the run

There is no extract in this clone, so no production backtest exists yet; the
first real run's numbers will be in `model_version` where the API serves them.
What was measured is the trainer end to end on a controlled frame: 900 training
rows across three snapshots, 300 holdout rows in the latest, a 5% label noise,
and a population where recency is the true driver.

| Run | Candidate AUC | Incumbent AUC | Delta | Decision |
| --- | --- | --- | --- | --- |
| Candidate loses (label unrelated to features, related to the rule's segment) | 0.5568 | 0.9148 | -0.3580 | rejected, incumbent stays |
| Candidate wins (label is recency) | 0.9387 | 0.5140 | +0.4247 | promoted |

Drift on the promoted model, against its training reference:

| Population | Max feature PSI | Prediction PSI | Status |
| --- | --- | --- | --- |
| A fresh draw from the same generator | 0.0950 (`frequency_orders`) | 0.0114 | ok |
| The same customers with recency moved +90 days | 4.0551 (`recency_days`) | 4.0606 | alert |

The 0.0950 is not zero and should not be read as one: the reference is built on
the training snapshots and compared against the holdout snapshot, which is a
different set of customers by construction. It is one reading short of the watch
band, which is a fair description of how much a nine-month-old reference can
disagree with today's book before anything has actually gone wrong.

## Consequences

- The worker's scoring path now depends on the registry: `RegistryScoreSource`
  reads `model_version` on every run. A registry that has never seen a model
  returns the rule source, so the default behaviour is unchanged.
- Scores carry the version that produced them, and the rule-based rows stay in
  `customer_score` under `rfm-rules-1`, so a customer's page shows both what the
  rules said and what the model said instead of one overwriting the other.
- `train_model` is a job kind. An analyst may commission it; a marketing manager
  may not, because a promotion changes what every score means.
- A retrain is due when drift is `alert`, or on a schedule. Nothing retrains
  automatically yet, and saying so is better than a cron line nobody has watched
  run.
