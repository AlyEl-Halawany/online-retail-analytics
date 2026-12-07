# Scheduling contract for the worker workstream

The four services in `services/` are callable units. They do not own a queue, a
retry policy or a DAG - that is `worker/`, and this file is the contract it needs
rather than a second scheduler in this branch.

## The unit of work

```
python -m pipelines.run_service <rfm|cohort|clv|forecast|all> --as-of YYYY-MM-DD
```

- `--as-of` is a **business date**, never a wall clock. Two runs with the same
  `--as-of` are the same computation.
- Exit `0` when every requested service published, `1` when any refused. A
  service refuses (raises) rather than publishing a failing run, so a non-zero
  exit means nothing new reached an output directory.
- `--root` moves the artifact root; it defaults to `$ORA_DATA_DIR/outputs`.

## What a run guarantees

| property | how |
| --- | --- |
| idempotent for a given `as_of` | artifact path is keyed by `(service, as_of, feature_set_version, model_version)`; a re-run overwrites with the same `payload_hash` |
| auditable | every artifact carries `run_id`, `as_of`, `feature_set_version`, `model_version`, an input fingerprint, the assumptions, and the checks it passed |
| retry-safe | nothing is appended to a shared table; the only append is one line per run in `<service>/runs.jsonl` |
| order of operations | `rfm`, `cohort` and `clv` need a feature snapshot at their `as_of` and build it if missing; `forecast` needs only the fact layer. They are independent of each other and can run in any order or in parallel. |

## Nightly shape

```
features (foundation)  ->  rfm  ->  cohort  ->  clv  ->  forecast  ->  exports
```

Only `clv` writes to the state store beyond its artifacts: it materialises the
feature snapshot at `as_of - 90d` and `as_of - 365d` through the foundation's
full rebuild, which resets `customer_state`. If the nightly chain also runs an
incremental snapshot, run the incremental one **after** `clv`, or pass it a
`since` that matches the state the last rebuild left.

## What an alert should read

A failed run leaves the previous artifact in place, so the product keeps serving
the last good number and the artifact's `computed_at` says how old it is. That is
the intended degradation: a stale number with a date beats a fresh number nobody
computed.

Alert on:

- no successful run for a service by the time its output is due;
- a `payload_hash` that changed without a `model_version` or
  `feature_set_version` change (a definition moved without a version bump);
- a run that exits 1 - the error line names the failing check.
