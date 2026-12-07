# Runbook

For whoever holds the pager. Every command here exists in the tree; nothing in
this page is aspirational.

## Open these first

| what | where | what it answers |
| --- | --- | --- |
| on-call page | `GET /ops/oncall` | did last night's scoring run, and is anything stale |
| freshness | `GET /ops/freshness` | one row per read model: `as_of`, `refreshed_at`, SLA, age, status |
| queue | `GET /jobs?status=failed`, `GET /jobs/dead-letter` | what broke and what gave up |
| one job | `GET /jobs/{job_id}` | attempt, max_attempts, last error, events |
| limits | `GET /ops/limits` | whether the kill switch is on and how many jobs are in flight |

`/ops/oncall` leads with the two questions that matter: was there a successful
`rescore` after `scoring_deadline_hour` (default 06:00 local), and which
datasets are past their SLA. It prints the rerun command for each failure.

## The nightly order, and what each step leaves behind

```
load  ->  rescore  ->  cohort  ->  clv  ->  forecast  ->  exports
```

**load** (`scripts/load.py`) writes facts and stops. If it fails part-way, no
fact is half-written: a batch is recorded in `load_batch` only after its facts
land, and a re-run of the same file is a no-op because the batch is keyed by the
file's sha256. What it leaves on failure: nothing new. Re-run it.

**rescore** (`worker/handlers.py::handle_rescore`) writes `feature_snapshot`,
`customer_score`, `customer_profile`, `segment_membership`, `segment_daily`,
`customer_recent_activity`, then freshness **last**. That order is deliberate: a
run that dies half-way leaves the old freshness row in place, so the page keeps
saying the data is stale instead of claiming a success it did not have. If it
fails: the read models may hold a partial write for that `as_of`. Re-run the
job; it rewrites its own key.

**cohort** (`handle_cohort`) rewrites `cohort_cell` for one `as_of` and then its
freshness row. Failure leaves the previous matrix in place; re-run.

**clv** (`python -m pipelines.run_service clv --as-of ...`) publishes an
artifact and writes nothing to the read models, but it materialises feature
snapshots at `as_of - 90d` and `as_of - 365d` through the foundation's **full**
rebuild, and a full rebuild **resets `customer_state`**. See the backfill
section before running it next to an incremental rescore.

**forecast** (`pipelines/publish_forecast.py`) deletes and reinserts
`forecast_run` and `forecast_point` for its `as_of`. A failure between the two
deletes leaves the executive page without a forecast, which it reports as
unavailable rather than as zero. Re-run it.

**exports** (`handle_export_audience`) writes the CSV, writes the manifest
beside it, records the `audience_export` row, and appends an `audit_event`. The
row comes after the files, so a failure in between leaves files with no record.
`verify_export` is the reconciliation: it re-hashes the file and records `ok`,
`missing_file` or `mismatch:<hash>` on the row. Retry the job; the file is
written from the audience, never appended to.

## A freshness breach

Status comes from `data_freshness`: `STALE` when `refreshed_at` is older than
`sla_hours`, `UNKNOWN` when the dataset has no row at all. Defaults
(`api/settings.py`): `customer_score` 36h, `customer_profile` 36h,
`segment_daily` 36h, `cohort_cell` 192h. `customer_recent_activity` has no SLA
and never reports stale.

Work in this order, per dataset:

1. `GET /jobs?status=failed` and `GET /jobs/dead-letter`. A failed rescore is the
   usual cause and its error is the diagnosis.
2. `GET /ops/oncall`. If there has been no successful `rescore` since the
   deadline, the problem is upstream of every dataset and you do not need to
   check them one by one.
3. Check the snapshot the read models are built from:
   `SELECT count(*) FROM feature_snapshot WHERE as_of = '<date>'`. Zero rows
   means the feature step produced nothing, and the job log says why.
4. Check the facts behind it: `SELECT count(*), max(business_date) FROM fact`
   through DuckDB over the warehouse. If the Parquet is missing or the volume is
   not mounted, no job will fix that; the loader has to run.
5. Check that a worker is running at all (`python -m worker`, or the `worker`
   service in compose). A queued job that never starts looks exactly like a
   broken pipeline on every page.
6. Check the kill switch: `GET /ops/limits`. If it is on, analytical jobs are
   refused by admission and the log says `kill_switch`. Turning it off is
   `POST /ops/kill-switch` with the flag.

A stale `cohort_cell` on its own is almost never an incident: it has an 8-day
SLA because it only moves when a cohort does.

## Replay and backfill

Facts are append-only and keyed by content, so there is no such thing as
rewriting history: a replay either adds nothing or adds a new batch for a source
file you had not loaded before.

To backfill a date range:

1. **Facts.** Re-run `scripts/load.py --source <file>`. If the sha256 is already
   in `load_batch`, it prints "already loaded" and writes nothing. If it is a new
   file, it loads it and re-derives credit matching over the whole current fact
   view.
2. **Snapshots.** For each `as_of` in the range, run a **full** rebuild:
   `POST /jobs {"kind": "rescore", "as_of": "<date>", "payload": {"mode": "full"}}`.
   A full rebuild resets `customer_state` and rewrites `feature_snapshot` for
   that key, so do the range in ascending order and finish on the latest date.
   An **incremental** rebuild (`"mode": "incremental"`, `payload.since` = the
   previous `as_of`) is only valid when the state it reads is the state that
   `since` produced. Do not mix the two within one range.
3. **CLV resets the state.** `services/clv` materialises snapshots at
   `as_of - 90d` and `as_of - 365d` through the same full rebuild. If a nightly
   chain runs both, run the incremental rescore **after** clv, or give it a
   `since` that matches what clv left behind. Otherwise the incremental run
   starts from a state that belongs to a different date and the equality
   property the tests rely on no longer holds for that run.
4. **Read models.** The rescore job rewrites scores, profiles, segments and
   activity for its `as_of`; the cohort job rewrites the matrix. Re-run both for
   every date you rebuilt.
5. **Check.** `python scripts/check.py`. It fails loudly with numbers, and it
   includes the parity comparison between the two computation paths.

`scripts/bootstrap.py` enqueues a rescore and a cohort with an idempotency key
of `bootstrap:<kind>:<as_of>`, so running it twice returns the first run's jobs
and does not redo them. For a deliberate replay, post the jobs yourself (no
idempotency key) or use a new `as_of`.

## A dead-lettered job

A job dead-letters when its attempts are exhausted or its failure is not
retryable. Two ways back:

```
GET  /jobs/dead-letter
POST /jobs/{job_id}/retry          # requeues with one more attempt allowed
python -m worker --once --job-id <job_id>    # the command /ops/oncall prints
```

The retry path is `api/repositories/jobs.py::retry`, which refuses anything that
is not `failed` or `dead_letter`. After a retry, watch `GET /jobs/{job_id}`: the
status goes `queued`, then `running`, and `attempt` increments. If it fails again
with the same error class, the input is wrong, not the worker: `PermanentJobError`
(`error_class` `permanent`, `bad_request`, `empty_input`, `empty_output`) is
raised precisely where a retry cannot help.

## When the parity check fails

`scripts/check.py` runs `cip/quality/parity.py`, which compares the segments and
cohorts the product serves (foundation, `cip`) with the ones `services/rfm` and
`services/cohort` publish as artifacts, on the same `as_of`.

- Cohorts must match exactly: same population, every observed cell.
- Segments are **pinned at 16 customers of 5,853 (0.27%)**. That is the measured
  consequence of two different quintile cut methods, not a bug being ignored.
- The check fails when the difference grows past the pin.

If it fails: read the detail lines, which name each segment with both counts and
both revenue totals. Then find out which side moved: `git log -p
cip/features/snapshots.py` for the product path, `git log -p
services/rfm/compute.py` for the artifact path. Re-measure, and change
`PINNED_SEGMENT_DELTA` deliberately with the new number and the reason. Do not
widen the pin to make the suite green: the pin exists so the difference is
visible, and widening it is how it stops being.

The product keeps the foundation's assignment. Every read model, every
`segment_membership` row and every pinned audience is built from it under
`segment_version = rfm:fs1`; switching would relabel customers under the same
version.

## Restore

The state database is the only thing that has to be restored; everything else is
derived.

```
pg_dump  -Fc -d "$DATABASE_URL" -f cip.dump
pg_restore -d "$DATABASE_URL" --clean --if-exists cip.dump
```

There is no restore script in the repository, and no automated backup.

**What is not in the database, and what that costs:**

| not in the dump | rebuild with | cost |
| --- | --- | --- |
| the raw extract (`data/raw/`) | download it again from UCI | minutes |
| landing CSVs and fact Parquet (`$ORA_DATA_DIR`) | `python scripts/load.py --source ...` | about a minute on the full extract |
| audience export files and manifests (`$APP_EXPORT_DIR`) | re-run the `export_audience` job per audience | seconds each, but the bytes are gone: the audit row and the checksum survive, the file does not |
| service artifacts (`$ORA_DATA_DIR/outputs`) | `python -m pipelines.run_service <service> --as-of ...` | seconds to a minute |
| the web build (`web/dist`) | `npm run build` | seconds |

After a restore, in this order: `python scripts/check.py` (facts and read
models reconcile), then `GET /audit/verify` (the hash chain re-walks), then
`GET /ops/freshness` (every dataset has a row). A restored database whose audit
chain does not verify is a database you cannot answer questions about, and that
is worth knowing before anyone signs in.
