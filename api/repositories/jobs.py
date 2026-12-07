"""The job ledger: one table that is both the queue and the record.

Statuses and what each one promises:

``queued``       waiting, with ``next_attempt_at`` saying when it may be claimed.
``running``      claimed by a worker holding a lease until ``lease_until``.
``succeeded``    terminal, with ``rows_in``, ``rows_out``, ``result``, duration.
``failed``       terminal and permanent: the handler said retrying will not help.
``dead_letter``  terminal: retried ``max_attempts`` times and still failing.
``cancelled``    terminal: withdrawn before it ran.

A job whose lease expires without a heartbeat goes back to ``queued`` with its
attempt count intact, so a worker that dies mid-job does not lose the work and
does not get unlimited retries either. Both terminal failure states are visible
on ``GET /ops/oncall``: a job that failed is not allowed to be quiet.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from ..db.store import Db, as_date, as_utc
from . import Conflict, NotFound
from . import ops

QUEUED = "queued"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
DEAD_LETTER = "dead_letter"
CANCELLED = "cancelled"

TERMINAL = (SUCCEEDED, FAILED, DEAD_LETTER, CANCELLED)
ACTIVE = (QUEUED, RUNNING)

#: Retry backoff: 5s, 10s, 20s, ... capped at five minutes. Short enough that a
#: transient lock clears within a shift, long enough that a broken handler does
#: not spin.
BACKOFF_BASE_SECONDS = 5.0
BACKOFF_CAP_SECONDS = 300.0


def _row(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    out["payload"] = json.loads(out["payload"]) if out.get("payload") else {}
    out["result"] = json.loads(out["result"]) if out.get("result") else None
    for key in ("enqueued_at", "next_attempt_at", "started_at", "finished_at", "lease_until", "updated_at"):
        out[key] = as_utc(out.get(key))
    out["as_of"] = as_date(out.get("as_of"))
    return out


def enqueue(
    db: Db,
    *,
    kind: str,
    payload: dict,
    as_of: date | None,
    requested_by: str | None,
    now: datetime,
    max_attempts: int = 3,
    priority: int = 100,
    idempotency_key: str | None = None,
) -> dict:
    """Put one job on the queue.

    ``idempotency_key`` makes a submission safe to repeat: the second submit
    returns the first job instead of creating a twin. That matters for the
    nightly chain, where a retried HTTP call must not queue a second rescore.
    """
    if idempotency_key:
        existing = db.one(
            "SELECT * FROM app_job WHERE idempotency_key = " + db.placeholder,
            [idempotency_key],
        )
        if existing is not None:
            return _row(existing)
    job_id = f"job-{uuid.uuid4().hex[:20]}"
    db.execute(
        "INSERT INTO app_job (job_id, kind, status, priority, payload, as_of, requested_by, "
        "idempotency_key, enqueued_at, next_attempt_at, attempt, max_attempts, updated_at) "
        "VALUES (" + ", ".join([db.placeholder] * 13) + ")",
        [
            job_id,
            kind,
            QUEUED,
            int(priority),
            json.dumps(payload, default=str),
            as_of,
            requested_by,
            idempotency_key,
            now,
            now,
            0,
            int(max_attempts),
            now,
        ],
    )
    _event(db, job_id, QUEUED, f"enqueued by {requested_by or 'system'}", now)
    return get(db, job_id)


def get(db: Db, job_id: str) -> dict:
    row = db.one("SELECT * FROM app_job WHERE job_id = " + db.placeholder, [job_id])
    if row is None:
        raise NotFound("job", job_id)
    return _row(row)


def maybe_get(db: Db, job_id: str) -> dict | None:
    return _row(db.one("SELECT * FROM app_job WHERE job_id = " + db.placeholder, [job_id]))


def list_jobs(
    db: Db,
    *,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 50,
) -> list[dict]:
    clauses, params = [], []
    if status:
        clauses.append("status = " + db.placeholder)
        params.append(status)
    if kind:
        clauses.append("kind = " + db.placeholder)
        params.append(kind)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(int(limit))
    rows = db.query(
        "SELECT * FROM app_job" + where + " ORDER BY enqueued_at DESC LIMIT " + db.placeholder,
        params,
    )
    return [_row(row) for row in rows]


def count_inflight(db: Db, *, user_id: str | None = None) -> int:
    """Queued plus running, optionally for one user.

    This is what the admission guard counts for job slots: a query rather than a
    semaphore, so the limit holds across every API process and across restarts.
    """
    if user_id is None:
        value = db.scalar("SELECT count(*) FROM app_job WHERE status IN ('queued', 'running')")
    else:
        value = db.scalar(
            "SELECT count(*) FROM app_job WHERE status IN ('queued', 'running') "
            "AND requested_by = " + db.placeholder,
            [user_id],
        )
    return int(value or 0)


def claim(db: Db, *, worker_id: str, lease_seconds: float, now: datetime) -> dict | None:
    """Take the next runnable job, or return None.

    Postgres gets ``FOR UPDATE SKIP LOCKED`` so two workers never take the same
    row. DuckDB has no row locks, so the in-process transaction lock in
    :meth:`api.db.store.Db.tx` serialises it instead, which is sufficient because
    the file-backed path runs one worker.
    """
    with db.tx():
        suffix = " FOR UPDATE SKIP LOCKED" if db.engine == "postgres" else ""
        candidate = db.one(
            "SELECT job_id FROM app_job WHERE status = 'queued' AND next_attempt_at <= "
            + db.placeholder
            + " ORDER BY priority, next_attempt_at LIMIT 1" + suffix,
            [now],
        )
        if candidate is None:
            return None
        job_id = candidate["job_id"]
        lease_until = now + timedelta(seconds=lease_seconds)
        updated = db.execute_rowcount(
            "UPDATE app_job SET status = 'running', attempt = attempt + 1, started_at = "
            + db.placeholder
            + ", claimed_by = " + db.placeholder
            + ", lease_until = " + db.placeholder
            + ", updated_at = " + db.placeholder
            + " WHERE job_id = " + db.placeholder
            + " AND status = 'queued'",
            [now, worker_id, lease_until, now, job_id],
        )
        # Row counts are not portable (DuckDB reports -1 for an UPDATE), so the
        # claim is confirmed by reading the row back rather than by trusting a
        # count. Postgres also gets the row lock above, so this is belt and
        # braces there and the only check that works here.
        claimed = db.one(
            "SELECT status, claimed_by FROM app_job WHERE job_id = " + db.placeholder, [job_id]
        )
        if claimed is None or claimed["status"] != RUNNING or claimed["claimed_by"] != worker_id:
            return None
        _event(db, job_id, RUNNING, f"claimed by {worker_id}", now)
    return get(db, job_id)


def claim_by_id(
    db: Db, job_id: str, *, worker_id: str, lease_seconds: float, now: datetime
) -> dict:
    """Claim one named job, for ``python -m worker --once --job-id``.

    This is what the on-call page's rerun command calls: it takes that one job
    and nothing else, so a rerun cannot accidentally pick up the queue.
    """
    with db.tx():
        updated = db.execute_rowcount(
            "UPDATE app_job SET status = 'running', attempt = attempt + 1, started_at = "
            + db.placeholder
            + ", claimed_by = " + db.placeholder
            + ", lease_until = " + db.placeholder
            + ", updated_at = " + db.placeholder
            + " WHERE job_id = " + db.placeholder
            + " AND status = 'queued'",
            [now, worker_id, now + timedelta(seconds=lease_seconds), now, job_id],
        )
        claimed = db.one(
            "SELECT status, claimed_by FROM app_job WHERE job_id = " + db.placeholder, [job_id]
        )
        if claimed is None:
            raise NotFound("job", job_id)
        if claimed["status"] != RUNNING or claimed["claimed_by"] != worker_id:
            job = maybe_get(db, job_id)
            raise Conflict(f"job {job_id} is {job['status']}, not queued")
        _event(db, job_id, RUNNING, f"claimed by {worker_id}", now)
    return get(db, job_id)


def heartbeat(db: Db, job_id: str, *, worker_id: str, lease_seconds: float, now: datetime) -> None:
    db.execute(
        "UPDATE app_job SET lease_until = " + db.placeholder
        + ", updated_at = " + db.placeholder
        + " WHERE job_id = " + db.placeholder
        + " AND claimed_by = " + db.placeholder,
        [now + timedelta(seconds=lease_seconds), now, job_id, worker_id],
    )


def reclaim_expired(db: Db, *, now: datetime) -> list[str]:
    """Return jobs whose worker stopped heartbeating to the queue."""
    rows = db.query(
        "SELECT job_id, attempt, max_attempts FROM app_job WHERE status = 'running' "
        "AND lease_until IS NOT NULL AND lease_until < " + db.placeholder,
        [now],
    )
    reclaimed = []
    for row in rows:
        exhausted = int(row["attempt"]) >= int(row["max_attempts"])
        status = DEAD_LETTER if exhausted else QUEUED
        db.execute(
            "UPDATE app_job SET status = " + db.placeholder
            + ", claimed_by = NULL, lease_until = NULL, next_attempt_at = " + db.placeholder
            + ", finished_at = " + db.placeholder
            + ", error = " + db.placeholder
            + ", error_class = 'lease_expired', updated_at = " + db.placeholder
            + " WHERE job_id = " + db.placeholder,
            [
                status,
                now,
                now if exhausted else None,
                "the worker holding this job stopped heartbeating",
                now,
                row["job_id"],
            ],
        )
        _event(
            db,
            row["job_id"],
            status,
            "lease expired; " + ("attempts exhausted, dead-lettered" if exhausted else "requeued"),
            now,
        )
        reclaimed.append(row["job_id"])
    return reclaimed


def complete(
    db: Db,
    job_id: str,
    *,
    now: datetime,
    rows_in: int | None = None,
    rows_out: int | None = None,
    result: dict | None = None,
    duration_ms: int | None = None,
) -> dict:
    job = get(db, job_id)
    if job["status"] in TERMINAL:
        raise Conflict(f"job {job_id} is already {job['status']}")
    db.execute(
        "UPDATE app_job SET status = " + db.placeholder
        + ", finished_at = " + db.placeholder
        + ", rows_in = " + db.placeholder
        + ", rows_out = " + db.placeholder
        + ", result = " + db.placeholder
        + ", duration_ms = " + db.placeholder
        + ", claimed_by = NULL, lease_until = NULL, error = NULL, error_class = NULL, "
        "updated_at = " + db.placeholder
        + " WHERE job_id = " + db.placeholder,
        [
            SUCCEEDED,
            now,
            rows_in,
            rows_out,
            json.dumps(result or {}, default=str),
            duration_ms,
            now,
            job_id,
        ],
    )
    _event(db, job_id, SUCCEEDED, "completed", now)
    return get(db, job_id)


def fail(
    db: Db,
    job_id: str,
    *,
    now: datetime,
    error: str,
    error_class: str = "error",
    retryable: bool = True,
) -> dict:
    """Record a failure and decide whether it gets another attempt."""
    job = get(db, job_id)
    if job["status"] in TERMINAL:
        raise Conflict(f"job {job_id} is already {job['status']}")
    attempt = int(job["attempt"])
    max_attempts = int(job["max_attempts"])
    if retryable and attempt < max_attempts:
        delay = min(BACKOFF_BASE_SECONDS * (2 ** max(0, attempt - 1)), BACKOFF_CAP_SECONDS)
        db.execute(
            "UPDATE app_job SET status = " + db.placeholder
            + ", next_attempt_at = " + db.placeholder
            + ", claimed_by = NULL, lease_until = NULL, error = " + db.placeholder
            + ", error_class = " + db.placeholder
            + ", updated_at = " + db.placeholder
            + " WHERE job_id = " + db.placeholder,
            [QUEUED, now + timedelta(seconds=delay), error, error_class, now, job_id],
        )
        _event(
            db,
            job_id,
            QUEUED,
            f"attempt {attempt}/{max_attempts} failed ({error_class}); retrying in {delay:.0f}s",
            now,
        )
    else:
        status = DEAD_LETTER if retryable else FAILED
        db.execute(
            "UPDATE app_job SET status = " + db.placeholder
            + ", finished_at = " + db.placeholder
            + ", claimed_by = NULL, lease_until = NULL, error = " + db.placeholder
            + ", error_class = " + db.placeholder
            + ", updated_at = " + db.placeholder
            + " WHERE job_id = " + db.placeholder,
            [status, now, error, error_class, now, job_id],
        )
        _event(
            db,
            job_id,
            status,
            f"attempt {attempt}/{max_attempts} failed ({error_class}); "
            + ("retries exhausted, dead-lettered" if retryable else "permanent failure"),
            now,
        )
    return get(db, job_id)


def retry(db: Db, job_id: str, *, actor: str, now: datetime) -> dict:
    """Put a failed or dead-lettered job back on the queue, by hand."""
    job = get(db, job_id)
    if job["status"] not in (FAILED, DEAD_LETTER):
        raise Conflict(
            f"job {job_id} is {job['status']}; only failed or dead-lettered jobs can be retried"
        )
    max_attempts = max(int(job["max_attempts"]), int(job["attempt"]) + 1)
    db.execute(
        "UPDATE app_job SET status = " + db.placeholder
        + ", next_attempt_at = " + db.placeholder
        + ", max_attempts = " + db.placeholder
        + ", finished_at = NULL, claimed_by = NULL, lease_until = NULL, updated_at = "
        + db.placeholder
        + " WHERE job_id = " + db.placeholder,
        [QUEUED, now, max_attempts, now, job_id],
    )
    _event(db, job_id, QUEUED, f"requeued by {actor}", now)
    return get(db, job_id)


def cancel(db: Db, job_id: str, *, actor: str, now: datetime) -> dict:
    job = get(db, job_id)
    if job["status"] in TERMINAL:
        raise Conflict(f"job {job_id} is already {job['status']}")
    db.execute(
        "UPDATE app_job SET status = " + db.placeholder
        + ", finished_at = " + db.placeholder
        + ", updated_at = " + db.placeholder
        + " WHERE job_id = " + db.placeholder,
        [CANCELLED, now, now, job_id],
    )
    _event(db, job_id, CANCELLED, f"cancelled by {actor}", now)
    return get(db, job_id)


def log(db: Db, job_id: str, level: str, message: str, *, now: datetime) -> None:
    seq = int(
        db.scalar(
            "SELECT coalesce(max(seq), 0) + 1 FROM job_log WHERE job_id = " + db.placeholder,
            [job_id],
        )
        or 1
    )
    db.execute(
        "INSERT INTO job_log (job_id, seq, ts, level, message) VALUES ("
        + ", ".join([db.placeholder] * 5)
        + ")",
        [job_id, seq, now, level, message[:4000]],
    )


def log_tail(db: Db, job_id: str, limit: int = 50) -> list[dict]:
    return ops.job_log_tail(db, job_id, limit)


def events(db: Db, job_id: str) -> list[dict]:
    rows = db.query(
        "SELECT seq, ts, status, message FROM app_job_event WHERE job_id = " + db.placeholder
        + " ORDER BY seq",
        [job_id],
    )
    for row in rows:
        row["ts"] = as_utc(row["ts"])
    return rows


def _event(db: Db, job_id: str, status: str, message: str | None, now: datetime) -> None:
    seq = int(
        db.scalar(
            "SELECT coalesce(max(seq), 0) + 1 FROM app_job_event WHERE job_id = "
            + db.placeholder,
            [job_id],
        )
        or 1
    )
    db.execute(
        "INSERT INTO app_job_event (job_id, seq, ts, status, message) VALUES ("
        + ", ".join([db.placeholder] * 5)
        + ")",
        [job_id, seq, now, status, message],
    )
