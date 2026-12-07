"""Claim a job, run it, record what happened.

The loop is deliberately boring, because the interesting behaviour is all in the
ledger:

* a job whose worker stops heartbeating is requeued by :func:`reclaim_expired`,
  with its attempt count intact, so a crashed worker costs one attempt and no
  lost work;
* a failure is classified (retryable or not) and either rescheduled with
  backoff or moved to a terminal state that the on-call page shows;
* the heartbeat runs on its own thread while the handler works, so a handler
  that is merely slow is not mistaken for a handler that is dead.

What is *not* here: killing a handler mid-flight. Python cannot safely stop a
thread, so the deadline is enforced where it can be: every analytical query a
handler runs carries the job's remaining budget and is interrupted at the
source. A handler that ignores the budget still cannot lie about its state,
because its lease expires and the ledger says so.
"""

from __future__ import annotations

import logging
import threading
import time
import traceback
from datetime import datetime, timezone
from typing import Callable

from api.db.store import Db
from api.guard.executor import LaneTimeout
from api.repositories import jobs as jobs_repo
from api.settings import Settings

from .handlers import HANDLERS, JobContext, PermanentJobError
from .scoring import RegistryScoreSource, RuleBasedScoreSource

LOG = logging.getLogger("worker")

#: How long a claim is good for without a heartbeat. The heartbeat fires at a
#: third of this, so two missed beats are tolerated before a job is reclaimed.
DEFAULT_LEASE_SECONDS = 120.0
HEARTBEAT_FRACTION = 3.0


class Runner:
    def __init__(
        self,
        db: Db,
        settings: Settings,
        *,
        worker_id: str | None = None,
        score_source=None,
        snapshot_fn: Callable[..., object] | None = None,
        handlers: dict | None = None,
        clock: Callable[[], datetime] | None = None,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
    ):
        self.db = db
        self.settings = settings
        self.worker_id = worker_id or settings.worker_id
        # The registry decides which version scores. Nothing is promoted on a
        # fresh install, so the rule source runs until a candidate wins its gate;
        # from then on the worker scores with the promoted model without a
        # restart and without a code change.
        self.score_source = score_source or RegistryScoreSource(db)
        self.snapshot_fn = snapshot_fn
        self.handlers = handlers or HANDLERS
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.lease_seconds = lease_seconds

    # -- one job -----------------------------------------------------------
    def run_once(self) -> dict | None:
        """Reclaim anything expired, then run the next runnable job."""
        reclaimed = jobs_repo.reclaim_expired(self.db, now=self.clock())
        for job_id in reclaimed:
            LOG.warning("reclaimed job %s after a lost lease", job_id)
        job = jobs_repo.claim(
            self.db,
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
            now=self.clock(),
        )
        if job is None:
            return None
        return self.execute(job)

    def run_job(self, job_id: str) -> dict:
        """Run one named job, retrying it first if it is in a terminal failure."""
        job = jobs_repo.maybe_get(self.db, job_id)
        if job is None:
            raise SystemExit(f"no job {job_id}")
        if job["status"] in (jobs_repo.FAILED, jobs_repo.DEAD_LETTER):
            job = jobs_repo.retry(self.db, job_id, actor=f"{self.worker_id}:cli", now=self.clock())
        claimed = jobs_repo.claim_by_id(
            self.db,
            job_id,
            worker_id=self.worker_id,
            lease_seconds=self.lease_seconds,
            now=self.clock(),
        )
        return self.execute(claimed)

    def execute(self, job: dict) -> dict:
        job_id = job["job_id"]
        started = time.monotonic()
        handler = self.handlers.get(job["kind"])
        stop_heartbeat = threading.Event()
        beat = threading.Thread(
            target=self._heartbeat_loop,
            args=(job_id, stop_heartbeat),
            name=f"heartbeat-{job_id}",
            daemon=True,
        )
        beat.start()
        deadline_at = started + self.lease_seconds

        def remaining() -> float:
            return max(0.0, deadline_at - time.monotonic())

        def log(level: str, message: str) -> None:
            jobs_repo.log(self.db, job_id, level, message, now=self.clock())
            LOG.info("[%s] %s", job_id, message)

        try:
            if handler is None:
                raise PermanentJobError(f"no handler for job kind {job['kind']!r}", "unknown_kind")
            ctx = JobContext(
                db=self.db,
                settings=self.settings,
                job=job,
                run_id=job_id,
                log=log,
                remaining=remaining,
                score_source=self.score_source,
                snapshot_fn=self.snapshot_fn,
                now=self.clock,
            )
            log("info", f"started {job['kind']} attempt {job['attempt']}/{job['max_attempts']}")
            result = handler(ctx)
            duration_ms = int((time.monotonic() - started) * 1000)
            rows_out = int(result.get("scores") or result.get("cells") or result.get("row_count") or 0)
            rows_in = int(result.get("customers") or result.get("facts") or 0)
            finished = jobs_repo.complete(
                self.db,
                job_id,
                now=self.clock(),
                rows_in=rows_in or None,
                rows_out=rows_out or None,
                result=result,
                duration_ms=duration_ms,
            )
            LOG.info("job %s succeeded in %sms", job_id, duration_ms)
            return finished
        except PermanentJobError as exc:
            jobs_repo.log(self.db, job_id, "error", str(exc), now=self.clock())
            return jobs_repo.fail(
                self.db,
                job_id,
                now=self.clock(),
                error=str(exc),
                error_class=exc.error_class,
                retryable=False,
            )
        except LaneTimeout as exc:
            jobs_repo.log(self.db, job_id, "error", str(exc), now=self.clock())
            return jobs_repo.fail(
                self.db, job_id, now=self.clock(), error=str(exc), error_class="timeout", retryable=True
            )
        except Exception as exc:  # noqa: BLE001 - a handler failure must be recorded
            detail = f"{type(exc).__name__}: {exc}"
            jobs_repo.log(self.db, job_id, "error", detail, now=self.clock())
            jobs_repo.log(
                self.db,
                job_id,
                "error",
                traceback.format_exc(limit=6)[-1800:],
                now=self.clock(),
            )
            LOG.exception("job %s failed", job_id)
            return jobs_repo.fail(
                self.db, job_id, now=self.clock(), error=detail, error_class="handler_error", retryable=True
            )
        finally:
            stop_heartbeat.set()

    def _heartbeat_loop(self, job_id: str, stop: threading.Event) -> None:
        interval = max(1.0, self.lease_seconds / HEARTBEAT_FRACTION)
        while not stop.wait(interval):
            try:
                jobs_repo.heartbeat(
                    self.db,
                    job_id,
                    worker_id=self.worker_id,
                    lease_seconds=self.lease_seconds,
                    now=self.clock(),
                )
            except Exception:  # pragma: no cover - a lost heartbeat is not fatal
                LOG.warning("heartbeat failed for %s", job_id)

    # -- forever -----------------------------------------------------------
    def run_forever(self, stop: threading.Event | None = None) -> None:
        stop = stop or threading.Event()
        while not stop.is_set():
            try:
                job = self.run_once()
            except Exception:  # pragma: no cover - the loop must survive a bad tick
                LOG.exception("worker tick failed")
                job = None
            if job is None:
                stop.wait(self.settings.worker_poll_seconds)


def embedded_runner(db: Db, settings: Settings) -> tuple[Runner, threading.Event, threading.Thread]:
    """The worker inside the API process, for a deployment with no Postgres.

    DuckDB allows one writer per file, so the API and the worker cannot be two
    processes on the file-backed path. They share a process, and the runner's
    thread is the only thing that writes read models, which keeps that
    single-writer property intact.
    """
    runner = Runner(db, settings)
    stop = threading.Event()
    thread = threading.Thread(target=runner.run_forever, args=(stop,), name="embedded-worker", daemon=True)
    return runner, stop, thread
