# The application tier

The API, the authorization, the job system and the audit log for the retail
customer-intelligence platform. It sits on top of the foundation branch
(`feat/platform-foundation`): same warehouse, same Parquet facts, same
`feature_snapshot` table. It adds the part a person actually touches.

The design rule everything else follows: **the request path does no analytics.**
A request reads precomputed tables or it enqueues a job. There is no query on
the interactive path that scans the fact table.

```
api/      the service: routes, repositories, the guard, the audit log, the schema
worker/   the job handlers and the runner (python -m worker)
auth/     roles, the policy table, tokens, password hashing
```

## Running it

```bash
pip install fastapi pydantic uvicorn pyjwt argon2-cffi "psycopg[binary]" pytest httpx pyarrow
export DATABASE_URL=postgresql://user:pass@localhost:5432/cip
export APP_JWT_SECRET='something-long-and-random'
uvicorn api.app.main:create_app --factory
python -m worker                 # the worker loop, separately
```

Without `DATABASE_URL` the state store falls back to DuckDB on the foundation's
warehouse directory, and `APP_EMBEDDED_WORKER=1` runs the worker inside the API
process. That mode exists for a clone with no Docker, not for deployment: one
writer per DuckDB file is the whole reason the worker is normally a separate
process.

### Dependencies this branch needs added to the shared config

This branch may not edit `pyproject.toml`, so nothing here changes it. To run
the tier and its tests, the shared config needs:

| package | why |
| --- | --- |
| `fastapi`, `uvicorn` | the service |
| `pydantic` (v2) | request and response models |
| `pyjwt` | access tokens |
| `argon2-cffi` | password hashing |
| `psycopg[binary]` | Postgres driver (already in the foundation for the pipeline) |
| `pytest`, `httpx` | the test suite; `httpx` is what `fastapi.testclient` uses |

Nothing else is imported. There is no ORM, no migration tool and no task-queue
library: the job queue is a table, which is the point.

## The four roles

One tenant. Every role sees the same customers; what changes is how much of a
person and how much of the warehouse they may touch.

| role | customer-level rows | aggregates | jobs | export rows | concurrent jobs |
| --- | --- | --- | --- | --- | --- |
| `analyst` | yes | yes | rescore, cohort, quality sweep | 0 | 2 |
| `marketing_manager` | yes, scoped to their segments | yes | cohort, export | 250,000 | 2 |
| `executive` | no | yes | none | 0 | 1 |
| `admin` | yes | yes | all | 500,000 | 3 |

`GET /auth/policy` returns this table as data, and the limits below with it, so
a client never has to hardcode a number that lives on the server.

Authorization happens in exactly two places: `require(Action)` on the route
(sixteen lines in `api/app/deps.py`) and `Scope.require_customer_level` /
`Scope.allows_segments` inside `api/repositories/customers.py`. A customer-level
route that forgets its scope check is a bug you can see in one file, because
that is the only file customer data comes out of.

A customer outside a manager's segments answers **404, not 403**. A 403 would
confirm the customer exists, which is the thing the scope is meant to withhold.

## Endpoints

| method | path | what it answers |
| --- | --- | --- |
| POST | `/auth/token` | email + password to a bearer token |
| GET | `/auth/me` | who am I, what may I do, what are my limits |
| GET | `/auth/policy` | the whole role matrix |
| GET | `/customers/{id}/360` | identity, profile, scores, segments, recent activity, next action, basis |
| GET | `/customers/{id}/transactions` | the full line history, row-capped |
| POST | `/customers/{id}/links` | assert that two identities are the same person (admin) |
| GET | `/segments` | segment sizes and revenue, latest as_of |
| GET | `/segments/definitions` | which definition versions exist, with their rule hashes |
| GET | `/segments/cohort` | the retention triangle |
| GET | `/segments/{segment}/members` | members, customer-level and scoped |
| POST | `/jobs` | enqueue `rescore`, `cohort`, `export_audience`, `quality_sweep` |
| GET | `/jobs` | the ledger, filterable by status and kind |
| GET | `/jobs/{id}` | one job: every transition, its log tail, its rerun command |
| GET | `/jobs/dead-letter` | what exhausted its retries |
| POST | `/jobs/{id}/retry` | put a failed or dead-lettered job back (admin) |
| POST | `/jobs/{id}/cancel` | withdraw a queued job |
| GET | `/audit/events` | who viewed or exported what (admin) |
| GET | `/audit/verify` | recompute the hash chain (admin) |
| GET | `/exports`, `/exports/{id}` | export files and their manifests |
| POST | `/exports/{id}/verify` | re-checksum an export file (admin) |
| GET | `/audiences` | saved audiences: name, rule, rule version, anchor, sizes, drift |
| POST | `/audiences` | save a rule, anchored to the current scoring run |
| GET | `/audiences/{id}` | one audience with both evaluations and the drift |
| GET | `/audiences/{id}/members` | the members stored at the anchor, scoped |
| POST | `/audiences/{id}/simulate` | projected incremental revenue for an offer and channel |
| GET | `/audiences/{id}/simulations` | past simulations with their assumptions |
| GET | `/watchlists` | watchlists with their reasons and counts |
| POST | `/watchlists` | create a watchlist (a reason is required) |
| GET | `/watchlists/{id}/members` | the watched customers, scoped and audited |
| POST | `/watchlists/{id}/members` | add a customer, with an optional note |
| DELETE | `/watchlists/{id}/members/{customer_id}` | remove a customer |
| GET | `/executive/overview` | revenue, mix, concentration, forecast, movement, decisions |
| GET | `/admin/users` | users with roles and segment assignments |
| PATCH | `/admin/users/{user_id}` | change a role, an assignment or the active flag |
| GET | `/ops/oncall` | did last night's run work, and is the data fresh |
| GET | `/ops/freshness` | one row per materialised dataset |
| GET | `/ops/limits` | the guard's current numbers |
| POST | `/ops/kill-switch` | stop the analytical lane (admin) |
| GET | `/health` | liveness |

Every customer-level response carries a `basis` block: `as_of`, `model_version`,
`feature_set_version`, `run_id`, `computed_at`, `age_hours`, `sla_hours`,
`stale`, and the same for each dataset it drew on. A number on a screen without
its basis is a number nobody can defend in a meeting.

## Expensive-query protection: what was chosen and what it costs

The brief for this was "stop an expensive query from taking down the
interactive path". Four mechanisms, in the order they act:

1. **The request path reads only precomputed tables.** No endpoint runs a scan
   over facts. The expensive things (feature snapshot, scoring, the recent
   activity window, exports) are job handlers, and they run in the worker.
2. **A per-role job budget.** Each role has a row cap, a statement deadline and
   a concurrency limit for analytical work. The deadline is enforced by
   interrupting DuckDB from a timer thread (`api/guard/executor.py`), so a
   runaway query is *stopped*, not merely abandoned. Measured: a query that
   would take minutes is interrupted at its deadline (0.3s in the guard test)
   and the caller gets a 504 with the budget that was exceeded.
3. **A separate interactive lane.** The analytical lane has 6 slots and the
   interactive lane 4, with separate semaphores, so a full analytical lane
   cannot make a 360 wait. Proven by test: with the analytical lane saturated
   by wide reads, a 360 request still answers in under 500ms, and the wide read
   is refused in under 500ms rather than queued behind anything.
4. **A kill switch.** One admin call stops the analytical lane entirely while
   leaving the interactive path up.

What it costs, honestly:

* The in-process semaphore is per process. With N API replicas the effective
  concurrency is N × the limit. Making it global needs a database-side
  counter or a shared lease; that is a deliberate deferral, not an oversight.
* The per-role job quota is a `count(*)` on the ledger per submit, so each
  submission costs one indexed count. It is cheap, and it is also the reason
  the quota survives a restart, which a semaphore would not.
* The row cap **truncates** rather than streams: a request above the cap gets
  the first N rows and a `truncated` flag, not a paginated cursor. Streaming
  would be the better answer for a real export and is not what this branch does.
* Killing a query costs the work already done. For the analytical lane that is
  the right trade; for anything the request path needed it would not be, which
  is why the request path does not run queries that can be killed.

## The job system

`app_job` is both the queue and the record. A row says what ran, when, for which
`as_of`, under which attempt, how long it took, how many rows it produced, what
it produced, and why it failed. Statuses: `queued`, `running`, `succeeded`,
`failed` (permanent), `dead_letter` (retries exhausted), `cancelled`.

* **Claiming** is `SELECT ... FOR UPDATE SKIP LOCKED` on Postgres, so two
  workers never take the same job. Proven by test with three concurrent workers
  over six jobs: each job claimed exactly once.
* **Leases.** A running job heartbeats; a job whose lease expires goes back to
  `queued` with its attempt count intact, so a dead worker neither loses work
  nor gets unlimited retries.
* **Retries** back off 5s, 10s, 20s … capped at five minutes. A handler that
  knows retrying cannot help raises `PermanentJobError` and is failed
  immediately instead of burning its attempts.
* **The dead-letter path** is a status, not a folder: `GET /jobs/dead-letter`
  lists them and `POST /jobs/{id}/retry` puts one back with one more attempt
  allowed.
* **Idempotency.** An `Idempotency-Key` on submit returns the first job instead
  of creating a twin, and every handler replaces its own `as_of`'s rows rather
  than appending, so a retry after a partial write converges.
* **Visibility.** `GET /ops/oncall` answers the two questions an operator has
  in the morning: did last night's scoring run work (with its job id, duration
  and row counts) and is the data fresh (per dataset, against its SLA). A failed
  run is on that page with its log tail and its rerun command:
  `python -m worker --once --job-id <id>`.

## The audit log

Every customer-level read, every refusal, every export and every verification
writes one row: who, what, which resource, when, allowed or denied, why, the
request id and the basis. Two guards:

* **Postgres refuses mutation.** Triggers reject `UPDATE`, `DELETE` and
  `TRUNCATE` on `audit_event`. Proven by test.
* **A hash chain detects it anywhere.** Each row stores `prev_hash` and
  `row_hash`, so removing or editing a row breaks the chain at a known
  sequence number. `GET /audit/verify` recomputes it. On DuckDB the chain is
  the only guard, which is why it is not optional there. Proven by test: an
  edited row and a deleted row are both caught, and the chain survives eight
  concurrent writers.

An export also writes a manifest beside its CSV: row count, sha256, `as_of`,
segment version, the hash of the definition it was built from, and the run id.
A consumer pulls by manifest, so a half-written file is a missing manifest
rather than a campaign sent to the wrong people.

## Customer 360, and the two-identity problem

The 360 returns transactions, current scores, segment membership and a
recommended next action, each with its basis.

The hard part is that the same person can hold two customer ids. This tier does
not merge them. It has a surrogate `customer_id` and a `customer_identity` map
from source keys, plus an explicit `cid_unattributed` bucket for anonymous
demand. When two identities are linked (`identity_link`, with a method,
confidence, evidence and who asserted it), the 360 shows both, shows the link
and its evidence, and any combined total is labelled
`explicit_sum_of_identities` with the caveat that it must not be written back as
one customer. A proposed link is shown as proposed, not applied. Nothing merges
without a key.

## The interface with the analytics workstream

`api/contract/scoring.py` is the whole contract, in three types:

* **In:** `FeatureSnapshotRow` — the row the feature layer already writes.
* **Out:** `ScoreRow` — one number per customer, metric and model version, with
  `as_of`, `model_version`, `feature_set_version` and `run_id`.
* **How:** `ScoreSource`, a protocol with `describe()` and `score()`.

The default implementation is `worker.scoring.RuleBasedScoreSource`, which
derives its numbers from the snapshot's rule-based RFM fields and says so
(`source="rule"`). When the model workstream lands, it supplies a class with the
same two methods and the tier switches by configuration. Nothing in this branch
imports a model, assumes an artifact format or guesses a training loop.

## Tests

```bash
python -m pytest api/tests -q -m "not postgres"     # 85 tests, ~80s, no Docker
ORA_TEST_DATABASE_URL=postgresql://... python -m pytest api/tests -m postgres
```

The default suite runs the real thing against a temporary warehouse and a
DuckDB state store: real Parquet, real HTTP calls, real jobs. The Postgres suite
covers the four things only a server can prove: the triggers, the chain under
concurrent writers, `SKIP LOCKED` with several workers, and a rescore whose
output the API then serves.

## What is in this branch's CI and compose files

`api/ci/app-tier.yml` and `api/docker-compose.app-tier.yml` are written to be
copied into `.github/workflows/` and the repo root. They were **not executed in
this environment**: there is no Docker daemon here. What *was* executed is the
suite against a real Postgres 16 started locally, which is the part of the
compose file that matters. Treat the compose file and the workflow as reviewed
text, not as a proven pipeline.

## Saved audiences, and why drift is counted in customers

An audience is a **rule**, and its member list is that rule's evaluation at one
run. Creating one stores the rule, its human-readable rendering (generated from
the rule, so the sentence and the evaluation cannot disagree), a rule version
that hashes the rule with the segment and feature-set versions, the anchor run
and as_of, the size and revenue at the anchor, and the members themselves.

The members are stored because they cannot be recomputed: `customer_profile` is
replaced wholesale on every rescore, so what the rule selected on the 9th is not
derivable from today's tables. Storing them is what makes a pinned campaign
reproducible.

Drift is the difference between two evaluations of the same rule, so it is a
number of **customers**: `drift_customers = size_today - size_at_anchor`, with
`entered` and `left` computed as set differences against the stored members
rather than inferred from two totals. It is deliberately not a difference of
money: headcount and revenue can move in opposite directions, and a money diff
would hide the case that matters (the same number of people, different people).
`state` says what a campaign does with it: `pinned` keeps the anchor list,
`editable` follows the rule.

## Campaign simulation: an assumption table, not a model

There is no trained response model in this tier, and the endpoint does not
pretend there is. `expected_incremental_revenue` is the audience's net revenue
times a per-channel uplift times an offer multiplier, all read from a named,
versioned table in `api/repositories/simulation.py`. The response carries a
`model` block with `kind: "assumption"`, the whole table, the interval factors,
the confidence and the formula in words, so any figure can be recomputed by hand
from the response itself. That is exactly what the test does.

A stale basis is **refused**: `status: "refused"`, every number null, and the
reason in `warnings`. So is an audience that selects nobody and one whose revenue
is zero or unknown. A zero would read as a projection; a null reads as "ask
again tomorrow". Every simulation is stored with the assumptions and basis it
used, because a projection somebody acted on has to be recoverable.

## The executive view: composed, and null when it cannot be computed

`GET /executive/overview` reads `segment_daily`, `customer_profile`,
`data_freshness` and `app_job`. It touches no fact table and estimates nothing
except the forecast, which is labelled `kind: "naive_projection"` with its method
and its caveat.

Three fields need history: `change_since_last_run` needs two runs, `forecast`
needs three, and `decisions` lists only what the data shows. When history is
missing the field is null (or `available: false` with a reason), the reason is
repeated in `warnings`, and nothing is filled in. An empty `decisions` list is an
answer, not a failure.

## Watchlists

A named set of customers with a required reason, who added whom, and when.
Watchlists hold customer rows, so they take the customer scope: a
segment-scoped manager gets a 404 for a customer outside their segments, exactly
like the 360. Every read and every change is audited.

## Role administration

`GET /admin/users` and `PATCH /admin/users/{user_id}` are admin-only. A role
change is real on the next request because the principal is rebuilt from the
database on every call rather than trusted from the token, which the tests
assert by reusing the same token across a promotion. Two changes are refused
outright: an admin changing their own role, and deactivating themselves. The
"last active admin" count is the backstop for the day that rule is relaxed.

## One path change from the first cut

Export files moved from `/audiences` to `/exports`. `/audiences` now means the
saved rule, and a CSV with a manifest is a different object that happens to be
produced from one. The frontend adapts; the backend shape is the correct one.
