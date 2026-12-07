"""The analytical lane: where a query that scans facts is allowed to run.

Rules, in order, and every one of them is enforced here rather than trusted:

1. **A deadline.** The query gets a wall-clock budget. DuckDB has no statement
   timeout, so a watchdog thread interrupts the connection when the budget is
   spent; Postgres gets ``SET LOCAL statement_timeout``. A runaway query ends
   and the lane is freed, instead of a slot being held until someone notices.
2. **A row cap.** The result is truncated at the role's cap and the caller is
   told it was truncated, so a wide query degrades into a bounded answer instead
   of a memory spike in the web process.
3. **One connection per call.** Analytical work never shares a connection with
   the state store, and never holds one between requests.
4. **A slot.** The lane runs at most ``LANE_CAPACITY`` jobs and
   ``INTERACTIVE_LANE_CAPACITY`` interactive reads, admitted by
   :mod:`api.guard.admission`. Past that, callers are refused.

The handlers that use this are the worker's job handlers and the one bounded
read on the request path (a customer's full transaction history). Nothing else
in the app tier touches the fact table.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator

from cip.config import Paths
from cip.warehouse import duck


class LaneTimeout(Exception):
    """The deadline was spent. The query was interrupted, not abandoned."""


class LaneError(Exception):
    """The query failed. ``error_class`` is what the ledger records."""

    def __init__(self, message: str, error_class: str = "query_error"):
        super().__init__(message)
        self.error_class = error_class


@dataclass
class Result:
    """What a lane call returns: rows, and how complete they are."""

    columns: list[str]
    rows: list[tuple]
    truncated: bool
    row_cap: int
    duration_ms: int
    extra: dict = field(default_factory=dict)

    @property
    def count(self) -> int:
        return len(self.rows)

    def dicts(self) -> list[dict]:
        return [dict(zip(self.columns, row)) for row in self.rows]


@contextmanager
def deadline(seconds: float) -> Iterator[Callable[[], None]]:
    """A monotonic budget, and a way to ask whether it is spent."""
    started = time.monotonic()
    deadline_at = started + seconds

    def remaining() -> float:
        return max(0.0, deadline_at - time.monotonic())

    yield remaining


def _interrupting(con: Any, seconds: float):
    """Interrupt a DuckDB connection after ``seconds``, from another thread.

    ``duckdb`` exposes ``interrupt()``, which is the only way to stop a running
    query without killing the process. The timer is cancelled on the way out so
    a fast query never leaves a thread behind.
    """
    timer = threading.Timer(seconds, con.interrupt)
    timer.daemon = True
    timer.start()
    return timer


def run_duckdb(
    paths: Paths,
    sql: str,
    params: Iterable[Any] | None = None,
    *,
    timeout_seconds: float = 30.0,
    row_cap: int = 50_000,
) -> Result:
    """Run one analytical statement under a deadline and a row cap.

    The connection is opened and closed inside this call: no connection is
    pooled across requests, so one slow query cannot hold a session that the
    request path needs.
    """
    started = time.monotonic()
    con = duck.connect(paths)
    timer = None
    try:
        timer = _interrupting(con, timeout_seconds)
        try:
            cursor = con.execute(sql, list(params or []))
            columns = [description[0] for description in cursor.description or ()]
            # Fetch cap + 1 so truncation is a fact, not an inference from a
            # count that happens to equal the cap.
            rows = cursor.fetchmany(row_cap + 1)
        except Exception as exc:  # duckdb.InterruptException arrives here
            if _looks_interrupted(exc):
                raise LaneTimeout(
                    f"query exceeded its {timeout_seconds:g}s budget and was interrupted"
                ) from exc
            raise LaneError(f"{type(exc).__name__}: {exc}") from exc
    finally:
        if timer is not None:
            timer.cancel()
        try:
            con.close()
        except Exception:  # pragma: no cover - closing a broken connection
            pass
    truncated = len(rows) > row_cap
    return Result(
        columns=columns,
        rows=[tuple(row) for row in rows[:row_cap]],
        truncated=truncated,
        row_cap=row_cap,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _looks_interrupted(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    return "interrupt" in name or "interrupted" in text or "cancelled" in text


class Lane:
    """A bounded pool for interactive analytical reads.

    The worker does not use this: it runs one job at a time in its own process,
    so batch work is isolated from the request path by the operating system
    rather than by a semaphore.
    """

    def __init__(self, capacity: int):
        self._semaphore = threading.BoundedSemaphore(capacity)
        self.capacity = capacity

    @contextmanager
    def slot(self) -> Iterator[None]:
        if not self._semaphore.acquire(blocking=False):
            raise LaneError("analytical lane is full", error_class="lane_full")
        try:
            yield
        finally:
            self._semaphore.release()
